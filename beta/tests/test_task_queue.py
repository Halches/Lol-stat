"""Проверки приоритетов, ограничения и отмены фоновых задач."""

from concurrent.futures import CancelledError, wait
import json
from threading import Event
import unittest
from unittest.mock import patch

from desktop.task_queue import (
    QueueExecutor, QueueFull, TaskQueue, shared_queue_state, shutdown_shared_queue,
)


TIMEOUT = 3


class QueueTestCase(unittest.TestCase):
    def block(self, submit):
        started = Event()
        release = Event()

        def task():
            started.set()
            if not release.wait(TIMEOUT * 3):
                raise TimeoutError("Задача не была разблокирована")

        self.addCleanup(release.set)
        return submit(task), started, release


class TaskQueueTests(QueueTestCase):
    def queue(self, workers=1, pending=8, reserved=0):
        queue = TaskQueue(workers, pending, reserved)
        self.addCleanup(queue.shutdown, wait=True)
        return queue

    def test_priority_then_fifo(self):
        queue = self.queue()
        _, started, release = self.block(lambda task: queue.submit("блокировка", task))
        self.assertTrue(started.wait(TIMEOUT))
        order = []
        handles = [
            queue.submit(name, lambda value=name: order.append(value), priority=priority)
            for name, priority in (("первая", 30), ("фон", 70), ("импорт", 0), ("вторая", 30))
        ]
        release.set()
        for handle in handles:
            handle.result(TIMEOUT)
        self.assertEqual(order, ["импорт", "первая", "вторая", "фон"])

    def test_reserved_worker_and_pending_slot_keep_import_available(self):
        queue = self.queue(workers=2, pending=1, reserved=1)
        running, started, release = self.block(lambda task: queue.submit("сеть", task))
        self.assertTrue(started.wait(TIMEOUT))
        waiting = queue.submit("фоновая", lambda: 1)
        with self.assertRaises(QueueFull):
            queue.submit("лишняя", lambda: 2)
        imported = queue.submit("импорт", lambda: 3, priority=0)
        self.assertEqual(imported.result(TIMEOUT), 3)
        self.assertFalse(running.done())
        self.assertFalse(waiting.done())
        release.set()
        self.assertEqual(waiting.result(TIMEOUT), 1)

    def test_key_reuse_and_replacement_work_at_pending_limit(self):
        queue = self.queue(pending=1)
        _, started, release = self.block(lambda task: queue.submit("сеть", task))
        self.assertTrue(started.wait(TIMEOUT))
        touched = Event()
        previous = queue.submit(("аккаунт", "ключ"), touched.set)
        duplicate = queue.submit(("аккаунт", "ключ"), lambda: "дубликат")
        self.assertIs(duplicate, previous)

        replacement = queue.submit(("аккаунт", "ключ"), lambda: "новая", replace=True)
        with self.assertRaises(CancelledError):
            previous.result(TIMEOUT)
        self.assertEqual(wait([previous], timeout=TIMEOUT).done, {previous})
        release.set()
        self.assertEqual(replacement.result(TIMEOUT), "новая")
        self.assertFalse(touched.is_set())

    def test_running_replacement_keeps_new_key_when_old_task_finishes(self):
        queue = self.queue(workers=2)
        old, old_started, old_release = self.block(lambda task: queue.submit("ключ", task))
        self.assertTrue(old_started.wait(TIMEOUT))
        new, new_started, new_release = self.block(
            lambda task: queue.submit("ключ", task, replace=True)
        )
        self.assertTrue(new_started.wait(TIMEOUT))
        self.assertFalse(old.cancel())
        old_release.set()
        old.result(TIMEOUT)
        self.assertIs(queue.submit("ключ", lambda: None), new)
        new_release.set()
        new.result(TIMEOUT)

    def test_group_cancellation_frees_waiting_capacity_preserves_running_and_other_groups(self):
        queue = self.queue(pending=2)
        running, started, release = self.block(
            lambda task: queue.submit("готовится", task, group="матч")
        )
        self.assertTrue(started.wait(TIMEOUT))
        waiting = queue.submit("ожидает", lambda: 1, group="матч")
        other = queue.submit("другая", lambda: 2, group="драфт")
        notified = []
        waiting.add_done_callback(lambda handle: notified.append(wait([handle], timeout=0).done))
        self.assertEqual(queue.cancel_group("матч"), 1)
        self.assertEqual(notified, [{waiting}])
        self.assertTrue(waiting.cancelled())
        self.assertTrue(running.running())
        replacement = queue.submit("ожидает", lambda: 3, group="матч")
        release.set()
        self.assertEqual(other.result(TIMEOUT), 2)
        self.assertEqual(replacement.result(TIMEOUT), 3)

    def test_direct_cancellation_frees_slot_and_notifies_waiters(self):
        queue = self.queue(pending=1)
        _, started, release = self.block(lambda task: queue.submit("в работе", task))
        self.assertTrue(started.wait(TIMEOUT))
        waiting = queue.submit("ожидает", lambda: 1)
        self.assertTrue(waiting.cancel())
        self.assertEqual(wait([waiting], timeout=TIMEOUT).done, {waiting})
        replacement = queue.submit("ожидает", lambda: 2)
        release.set()
        self.assertEqual(replacement.result(TIMEOUT), 2)

    def test_shutdown_drains_tasks_when_cancellation_is_disabled(self):
        queue = self.queue()
        _, started, release = self.block(lambda task: queue.submit("в работе", task))
        self.assertTrue(started.wait(TIMEOUT))
        waiting = queue.submit("ожидает", lambda: 1)
        queue.shutdown(wait=False, cancel_futures=False)
        with self.assertRaises(RuntimeError):
            queue.submit("поздняя", lambda: None)
        release.set()
        self.assertEqual(waiting.result(TIMEOUT), 1)

    def test_state_contains_counts_without_identifiers_or_error_text(self):
        queue = self.queue(pending=2)
        _, started, release = self.block(
            lambda task: queue.submit(("учётная запись", "token:123"), task, group="личная")
        )
        self.assertTrue(started.wait(TIMEOUT))
        cancelled = queue.submit("отмена", lambda: 1)
        self.assertTrue(cancelled.cancel())

        def fail():
            raise ValueError("token:456")

        failed = queue.submit("ошибка", fail)
        waiting = queue.submit("ожидает", lambda: 2)
        with self.assertRaises(QueueFull):
            queue.submit("отклонена", lambda: None)
        state = queue.state()
        self.assertEqual(
            (state["running"], state["pending"], state["cancelled"], state["rejected"]), (1, 2, 1, 1),
        )
        for private in ("учётная запись", "token:", "личная", "ожидает"):
            self.assertNotIn(private, json.dumps(state, ensure_ascii=False))
        release.set()
        with self.assertRaisesRegex(ValueError, "token:456"):
            failed.result(TIMEOUT)
        self.assertEqual(waiting.result(TIMEOUT), 2)
        queue.shutdown(wait=True)
        self.assertEqual(queue.state()["failed"], 1)
        self.assertEqual(queue.state()["completed"], 2)


class QueueExecutorTests(QueueTestCase):
    def setUp(self):
        shutdown_shared_queue(wait=True)
        self.addCleanup(shutdown_shared_queue, wait=True)

    def test_pool_is_lazy_and_executor_shutdown_leaves_other_executor_alive(self):
        first = QueueExecutor(max_workers=1, group="снимок")
        second = QueueExecutor(max_workers=1, group="снимок")
        self.assertFalse(shared_queue_state()["started"])
        _, started, release = self.block(first.submit)
        self.assertTrue(started.wait(TIMEOUT))
        waiting = first.submit(lambda: "первая")
        first.shutdown(wait=False, cancel_futures=True)
        with self.assertRaises(CancelledError):
            waiting.result(TIMEOUT)
        with self.assertRaises(RuntimeError):
            first.submit(lambda: None)
        received = second.submit(lambda *, group: group, group="аргумент")
        self.assertEqual(received.result(TIMEOUT), "аргумент")
        self.assertTrue(shared_queue_state()["started"])
        release.set()

    def test_priority_override_keeps_work_in_one_serial_group(self):
        executor = QueueExecutor(max_workers=1, priority=5)
        _, started, release = self.block(executor.submit)
        self.assertTrue(started.wait(TIMEOUT))
        order = []
        snapshot = executor.submit(lambda: order.append("снимок"))
        imported = executor.submit_priority(0, lambda: order.append("импорт"))
        witness = QueueExecutor(priority=0).submit(lambda: tuple(order))
        self.assertEqual(witness.result(TIMEOUT), ())
        release.set()
        imported.result(TIMEOUT)
        snapshot.result(TIMEOUT)
        self.assertEqual(order, ["импорт", "снимок"])

    def test_priority_override_reaches_reserved_worker_with_all_general_workers_busy(self):
        state = shared_queue_state()
        general_count = state["workers"] - state["reservedWorkers"]
        bulk = QueueExecutor(max_workers=general_count)
        for _ in range(general_count):
            _, started, _ = self.block(bulk.submit)
            self.assertTrue(started.wait(TIMEOUT))

        reading = QueueExecutor(priority=5)
        regular = reading.submit(lambda: None)
        imported = reading.submit_priority(0, lambda *, priority: priority, priority="аргумент")
        self.assertEqual(imported.result(TIMEOUT), "аргумент")
        self.assertFalse(regular.done())

    def test_shutdown_shared_queue_cancels_queued_work_and_allows_a_new_pool(self):
        executor = QueueExecutor(max_workers=1)
        running, started, release = self.block(executor.submit)
        self.assertTrue(started.wait(TIMEOUT))
        waiting = executor.submit(lambda: None)
        executor.shutdown(wait=False, cancel_futures=False)
        self.assertFalse(waiting.done())
        shutdown_shared_queue(wait=False)
        self.assertTrue(waiting.cancelled())
        self.assertFalse(shared_queue_state()["started"])
        release.set()
        running.result(TIMEOUT)
        self.assertEqual(QueueExecutor().submit(lambda: "новый пул").result(TIMEOUT), "новый пул")

    def test_queue_overload_uses_result_error_and_submit_can_be_patched(self):
        queue = TaskQueue(max_workers=1, max_pending=1, reserved_workers=0)
        self.addCleanup(queue.shutdown, wait=True)
        executor = QueueExecutor(max_workers=1)
        with patch("desktop.task_queue._get_shared_queue", return_value=queue):
            _, started, release = self.block(executor.submit)
            self.assertTrue(started.wait(TIMEOUT))
            pending = executor.submit_keyed(("профиль", "сборка"), lambda: 1)
            self.assertIs(executor.submit_keyed(("профиль", "сборка"), lambda: 2), pending)
            overloaded = executor.submit(lambda: 3)
            with self.assertRaises(QueueFull):
                overloaded.result(TIMEOUT)
            with patch.object(executor, "submit", return_value=pending):
                self.assertIs(executor.submit(lambda: None), pending)
            release.set()
            self.assertEqual(pending.result(TIMEOUT), 1)
