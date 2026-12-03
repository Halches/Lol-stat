"""Ограниченная очередь фоновых задач настольного приложения."""

from bisect import insort_right
from collections.abc import Callable, Hashable
from concurrent.futures import Future
from dataclasses import dataclass
from functools import partial
import logging
from threading import Condition, Lock, Thread, current_thread
from weakref import ref


_logger = logging.getLogger(__name__)
_WORKERS = 6
_MAX_PENDING = 64
_RESERVED_WORKERS = 1


class QueueFull(OSError):
    """Исчерпан лимит задач, ожидающих запуска."""


@dataclass(eq=False)
class _ExecutorGroup:
    name: Hashable | None
    limit: int | None
    closed: bool = False


@dataclass(eq=False)
class _Task:
    key: Hashable
    work: Callable
    priority: int
    group: Hashable | None
    future: Future
    cancel_notified: bool = False


class TaskQueue:
    """Общий пул с очередью по приоритету и резервом для приоритетов до нуля."""

    def __init__(self, max_workers=_WORKERS, max_pending=_MAX_PENDING, reserved_workers=_RESERVED_WORKERS):
        if not 0 <= reserved_workers < max_workers:
            raise ValueError("В пуле должен оставаться хотя бы один общий поток")
        if max_pending < 1:
            raise ValueError("Лимит очереди должен быть положительным")
        self._condition = Condition()
        self._max_pending = max_pending
        self._reserved_workers = reserved_workers
        self._pending: list[_Task] = []
        self._running: set[_Task] = set()
        self._keyed: dict[Hashable, _Task] = {}
        self._closed = False
        self._counts = {"completed": 0, "failed": 0, "cancelled": 0, "rejected": 0}
        self._workers = tuple(
            Thread(
                target=self._worker, args=(index < reserved_workers,),
                name=f"LoLHelper-task-{index + 1}", daemon=True,
            )
            for index in range(max_workers)
        )
        for worker in self._workers:
            worker.start()

    def submit(self, key, work, *, priority=50, group=None, replace=False):
        """Ставит задачу в очередь. Без replace активный ключ возвращает прежний Future."""
        if not callable(work):
            raise TypeError("Задача должна быть вызываемым объектом")
        if not isinstance(priority, int):
            raise TypeError("Приоритет должен быть целым числом")

        with self._condition:
            if self._closed or isinstance(group, _ExecutorGroup) and group.closed:
                raise RuntimeError("Очередь фоновых задач закрыта")
            previous = self._keyed.get(key)
            if previous is not None and not replace:
                return previous.future
            replacing_pending = previous is not None and previous in self._pending
            self._check_capacity(priority, previous if replacing_pending else None)
            if replacing_pending:
                self._remove_pending(previous)
            future = Future()
            task = _Task(key, work, priority, group, future)
            future.add_done_callback(partial(self._forget_if_cancelled, ref(self), ref(task)))
            self._keyed[key] = task
            insort_right(self._pending, task, key=lambda queued: queued.priority)
            self._condition.notify_all()

        if replacing_pending:
            self._finish_cancel(previous)
        return future

    def cancel_group(self, group):
        """Отменяет ожидающие задачи группы. Начатые операции завершаются штатно."""
        with self._condition:
            tasks = self._take_pending(lambda task: task.group == group)
        for task in tasks:
            self._finish_cancel(task)
        return len(tasks)

    def shutdown(self, wait=False, *, cancel_futures=True):
        """Запрещает новые задачи и при необходимости отменяет ожидающие."""
        with self._condition:
            self._closed = True
            tasks = self._take_pending(lambda _: True) if cancel_futures else []
            self._condition.notify_all()
        for task in tasks:
            self._finish_cancel(task)
        if wait and current_thread() not in self._workers:
            for worker in self._workers:
                worker.join()

    def state(self):
        """Снимок лимитов и счётчиков для локального API."""
        with self._condition:
            return {
                "started": True,
                "closed": self._closed,
                "workers": len(self._workers),
                "reservedWorkers": self._reserved_workers,
                "maxPending": self._max_pending + 1,
                "maxRegularPending": self._max_pending,
                "pending": len(self._pending),
                "running": len(self._running),
                **self._counts,
            }

    def _check_capacity(self, priority, replaced):
        # Одно место сверх обычного лимита доступно только срочным задачам.
        pending = len(self._pending) - (replaced is not None)
        if pending < self._max_pending:
            return
        if pending == self._max_pending and (
            priority <= 0
            or any(task.priority <= 0 for task in self._pending if task is not replaced)
        ):
            return
        self._counts["rejected"] += 1
        raise QueueFull("Очередь фоновых задач заполнена")

    def _forget_key(self, task):
        if self._keyed.get(task.key) is task:
            del self._keyed[task.key]

    def _remove_pending(self, task):
        self._pending.remove(task)
        self._forget_key(task)
        self._counts["cancelled"] += 1

    def _take_pending(self, predicate):
        tasks = [task for task in self._pending if predicate(task)]
        for task in tasks:
            self._remove_pending(task)
        self._condition.notify_all()
        return tasks

    @staticmethod
    def _forget_if_cancelled(queue_ref, task_ref, future):
        if not future.cancelled():
            return
        queue, task = queue_ref(), task_ref()
        if queue is None or task is None:
            return
        with queue._condition:
            if task in queue._pending:
                queue._remove_pending(task)
                queue._condition.notify_all()
            if not task.cancel_notified:
                # Future.cancel() сам не уведомляет concurrent.futures.wait.
                task.cancel_notified = True
                future.set_running_or_notify_cancel()

    @staticmethod
    def _finish_cancel(task):
        try:
            task.future.cancel()
        except BaseException:
            _logger.exception("Ошибка в обработчике отмены фоновой задачи")

    def _next_task(self, reserved):
        for task in self._pending:
            if reserved and task.priority > 0:
                break
            limit = task.group.limit if isinstance(task.group, _ExecutorGroup) else None
            if limit is None or sum(running.group is task.group for running in self._running) < limit:
                return task
        return None

    def _worker(self, reserved):
        while True:
            with self._condition:
                while (task := self._next_task(reserved)) is None:
                    if self._closed and (not self._pending or reserved and self._pending[0].priority > 0):
                        return
                    self._condition.wait()
                self._pending.remove(task)
                if not task.future.set_running_or_notify_cancel():
                    task.cancel_notified = True
                    self._forget_key(task)
                    self._counts["cancelled"] += 1
                    self._condition.notify_all()
                    continue
                self._running.add(task)
            self._execute(task)
            del task

    def _execute(self, task):
        error = None
        result = None
        try:
            result = task.work()
        except BaseException as caught:
            error = caught
        with self._condition:
            self._forget_key(task)
            self._counts["failed" if error is not None else "completed"] += 1
        try:
            if error is None:
                task.future.set_result(result)
            else:
                task.future.set_exception(error)
        except BaseException:
            _logger.exception("Ошибка в обработчике завершения фоновой задачи")
        finally:
            with self._condition:
                self._running.remove(task)
                self._condition.notify_all()

    def _shutdown_group(self, group, wait, cancel_futures):
        with self._condition:
            group.closed = True
            tasks = self._take_pending(lambda task: task.group is group) if cancel_futures else []
        for task in tasks:
            self._finish_cancel(task)
        if wait and current_thread() not in self._workers:
            with self._condition:
                self._condition.wait_for(
                    lambda: not any(task.group is group for task in self._pending)
                    and not any(task.group is group for task in self._running)
                )


_shared_lock = Lock()
_shared_queue = None


def _get_shared_queue():
    global _shared_queue
    with _shared_lock:
        if _shared_queue is None:
            _shared_queue = TaskQueue()
        return _shared_queue


def shared_queue_state():
    """Возвращает состояние общего пула без запуска фоновых потоков."""
    with _shared_lock:
        queue = _shared_queue
    if queue is not None:
        return queue.state()
    return {
        "started": False,
        "closed": False,
        "workers": _WORKERS,
        "reservedWorkers": _RESERVED_WORKERS,
        "maxPending": _MAX_PENDING + 1,
        "maxRegularPending": _MAX_PENDING,
        "pending": 0,
        "running": 0,
        "completed": 0,
        "failed": 0,
        "cancelled": 0,
        "rejected": 0,
    }


def shutdown_shared_queue(wait=False):
    """Закрывает пул приложения. Следующий экземпляр приложения создаст новый пул."""
    global _shared_queue
    with _shared_lock:
        queue, _shared_queue = _shared_queue, None
    if queue is not None:
        queue.shutdown(wait=wait)


class QueueExecutor:
    """Интерфейс исполнителя с собственным лимитом в общем пуле."""

    def __init__(self, max_workers=None, thread_name_prefix="", *, priority=50, group=None):
        if max_workers is not None and max_workers < 1:
            raise ValueError("Лимит исполнителя должен быть положительным")
        self._lock = Lock()
        self._queue = None
        self._priority = priority
        self._group = _ExecutorGroup(group if group is not None else thread_name_prefix, max_workers)

    def submit(self, fn, /, *args, **kwargs):
        return self.submit_priority(self._priority, fn, *args, **kwargs)

    def submit_priority(self, priority, fn, /, *args, **kwargs):
        """Использует заданный приоритет с тем же лимитом исполнителя."""
        return self._submit(object(), fn, args, kwargs, priority=priority)

    def submit_keyed(self, key, fn, /, *args, replace=False, **kwargs):
        """Повторно использует ключ в рамках этого исполнителя."""
        return self._submit((self._group, key), fn, args, kwargs, priority=self._priority, replace=replace)

    def _submit(self, key, fn, args, kwargs, *, priority, replace=False):
        work = partial(fn, *args, **kwargs)
        with self._lock:
            if self._group.closed:
                raise RuntimeError("Исполнитель фоновых задач закрыт")
            if self._queue is None:
                self._queue = _get_shared_queue()
            queue = self._queue
        try:
            return queue.submit(key, work, priority=priority, group=self._group, replace=replace)
        except QueueFull as error:
            future = Future()
            future.set_exception(error.with_traceback(None))
            return future

    def shutdown(self, wait=False, *, cancel_futures=True):
        with self._lock:
            queue = self._queue
            if queue is None:
                self._group.closed = True
                return
        queue._shutdown_group(self._group, wait, cancel_futures)

