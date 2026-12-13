"""Без сети, установки, обращения к игре или пользовательским файлам."""
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.request import Request

from ci import release_gate as gate
from desktop import update_service as service


SHA = "a" * 40
HEAD = "b" * 40
TREE = "c" * 40
DIGEST = "a" * 64
REPO = {"full_name": gate.REPO}
TAG = "v3.1.0"


class BuildProof(TestCase):
    def setUp(self):
        self.release = service.parse_release({"tag_name": TAG, "target_commitish": SHA})
        self.ref = {"ref": "refs/tags/" + TAG, "object": {"type": "commit", "sha": SHA}}
        self.status = {"context": "LoLHelper/app.yml/" + TAG, "state": "success", "description": DIGEST,
                       "creator": {"login": "github-actions[bot]", "id": 41898282},
                       "target_url": f"https://github.com/{gate.REPO}/actions/runs/123"}
        self.run = {"id": 123, "workflow_id": 394296016, "path": ".github/workflows/app.yml",
                    "event": "push", "repository": REPO, "head_repository": REPO, "head_branch": "main",
                    "head_sha": SHA, "conclusion": "success"}
        self.job = {"run_id": 123, "name": f"LoLHelper {TAG} {DIGEST}", "conclusion": "success"}

    def check(self):
        with patch.object(service, "github_record", side_effect=[self.ref, [self.status], self.run, {"jobs": [self.job]}]):
            service.confirm_build(self.release, DIGEST)

    def test_trusted_build_and_invalid_metadata(self):
        self.check()
        for obj, fields in [(self.run, dict(id=345, workflow_id=300, event="pull_request", head_sha=HEAD,
                                            path=".github/workflows/update.yml", head_branch="dev",
                                            head_repository={"full_name": "fork"}, conclusion="skipped")),
                            (self.ref, dict(ref="refs/tags/other", object={"sha": TREE, "type": "commit"})),
                            (self.status, dict(context="another", state="failure", description="0"*64, creator={},
                                               target_url="https://example.org/actions/runs/123")),
                            (self.job, dict(run_id=222, name="another", conclusion="failure"))]:
            for key, val in fields.items():
                with self.subTest(field=key), patch.dict(obj, {key: val}), self.assertRaises(service.UpdateError):
                    self.check()

    def test_missing_actions_record_never_downloads_executable(self):
        with patch.object(service, "github_record", side_effect=OSError()), patch.object(service, "open_download") as op:
            with self.assertRaisesRegex(service.UpdateError, "повторите|Повторите"):
                service.confirm_build(self.release, DIGEST)
            op.assert_not_called()

    def test_only_asset_redirects(self):
        redirect = service.GitHubRedirect()
        asset = Request(service.release_asset_url(TAG, service.ASSET_NAME))
        target = "https://release-assets.githubusercontent.com/example"
        self.assertEqual(redirect.redirect_request(asset, None, 302, "", {}, target).full_url, target)
        for source, url in [(asset, "http://release-assets.githubusercontent.com/file"),
                            (asset, "https://example.com/file"), (Request(service.API_URL), target)]:
            with self.assertRaises(service.UpdateError):
                redirect.redirect_request(source, None, 302, "", {}, url)


class Transaction(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.folder = root / "cache" / ("a"*32) / ("install-" + "b"*32)
        self.folder.mkdir(parents=True)
        self.path = self.folder / "transaction.json"
        self.target = root / "old.exe"
        self.target.write_bytes(b"MZold")
        helper = self.folder / "installer.exe"
        helper.write_bytes(self.target.read_bytes())
        candidate = self.folder / "new.exe"
        candidate.write_bytes(b"MZnew")
        self.data = dict(folder=str(self.folder), candidate=str(candidate), previous=service.file_digest(helper),
                         parent_pid=235, target=str(self.target), args=[], size=5, version=TAG,
                         digest=service.file_digest(candidate))
        for obj in (patch.object(service, "parent_image", return_value=self.target),
                    patch.object(service, "update_root", return_value=root / "cache"),
                    patch.object(service.sys, "executable", str(helper)), patch.object(service.sys, "frozen", True, create=True)):
            obj.start()
            self.addCleanup(obj.stop)

    def write(self):
        self.path.write_bytes(json.dumps(self.data).encode())
        return sha256(self.path.read_bytes()).hexdigest()

    def test_bound_to_folder_application_version_and_parent(self):
        digest = self.write()
        self.assertEqual(service.validated_transaction(self.path, digest), self.data)
        for entry in ({"version": "v2.0.0"}, {"version": service.VERSION}, {"args": ["other"]}, {"parent_pid": -1},
                      {"candidate": str(self.target)}, {"folder": ".."}, {"previous": DIGEST}, {"target": "other.exe"}):
            with self.subTest(entry=list(entry)), patch.dict(self.data, entry):
                changed = self.write()
                for binding in (digest, changed):
                    with self.assertRaises(service.UpdateError):
                        service.validated_transaction(self.path, binding)
        with patch.dict(os.environ, {service.BOUND_TRANSACTION: self.write()}), patch.object(service, "wait_for_parent",
                side_effect=lambda pid, folder: (folder / "cancel").touch()), patch.object(service, "replace_and_restart") as launch:
            self.assertEqual(service.apply_update(self.path), 1)
            launch.assert_not_called()
        self.assertEqual(self.target.read_bytes(), b"MZold")

    def test_bad_path_cannot_write_error_or_receipt(self):
        self.assertEqual(service.apply_update(self.target), 1)
        self.assertFalse((self.target.parent / "error.txt").exists())
        with patch.object(service.sys, "argv", ["helper", "--update-receipt", str(self.folder)]), \
                patch.object(service.sys, "executable", str(self.target)):
            self.write()
            service.confirm_startup()
            self.assertFalse((self.folder / "started").exists())
            # Описание транзакции старого клиента 3.0.19.
            self.data.pop("previous")
            self.data["version"] = service.VERSION
            self.write()
            service.confirm_startup()
            self.assertTrue((self.folder / "started").is_file())


class Workflow(TestCase):
    def test_exact_pr_and_artifact(self):
        pr = dict(merge_commit_sha=SHA, merged_at=True, base=dict(ref="main", repo=REPO),
                  head=dict(sha=HEAD, repo=REPO, ref="test"))
        run = dict(head_sha=HEAD, head_branch="test", event="pull_request", path=gate.PR_WORKFLOW,
                   head_repository=REPO, repository=REPO, conclusion="success", status="completed", id=10, run_attempt=2)
        artifact = dict(id=22, name=f"LoLHelper-{TREE}-2", expired=False, digest="sha256:"+DIGEST,
                        workflow_run=dict(head_sha=HEAD, id=10))

        def query(_path):
            return next(responses)

        responses = iter([[pr], {"workflow_runs": [run]}, {"artifacts": [artifact]}])
        self.assertEqual(gate.source(SHA, TREE, query), {"run": 10, "artifact": 22})
        for obj, fields in [(pr, dict(merge_commit_sha=HEAD, merged_at=None)),
                            (run, dict(head_sha=SHA, conclusion="failure", path="other", event="workflow_dispatch")),
                            (artifact, dict(name="other", expired=True, digest="", workflow_run=dict(head_sha=SHA, id=1)))]:
            for key, val in fields.items():
                with self.subTest(field=key), patch.dict(obj, {key: val}), self.assertRaises((ValueError, StopIteration)):
                    responses = iter([[pr], {"workflow_runs": [run]}, {"artifacts": [artifact]}])
                    gate.source(SHA, TREE, query)
