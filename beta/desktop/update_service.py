"""Проверка выпусков GitHub, установка и откат без командной оболочки."""
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4
from .app_version import VERSION

REPO = "Halches/Lol-stat"
RELEASES_URL = f"https://github.com/{REPO}/releases"
REPO_API = f"https://api.github.com/repos/{REPO}"
API_URL = REPO_API + "/releases"
WORKFLOW_ID = 394296016  # .github/workflows/app.yml, Halches/Lol-stat
BOUND_TRANSACTION = "LOLHELPER_INSTALL_SHA256"
ASSET_NAME = "LoLHelper.exe"
CHECK_SECONDS = 15 * 60
MAX_DOWNLOAD = 512 * 1024 * 1024


class UpdateError(Exception):
    pass


def current_version():
    return VERSION


def version_number(tag):
    if type(tag) is not str or len(tag) > 48:
        return None
    match = re.fullmatch(r"v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", str(tag))
    return tuple(map(int, match.groups())) if match else None


def release_asset_url(tag, name):
    return f"{RELEASES_URL}/download/{tag}/{name}"


class GitHubRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urlsplit(newurl)
        if (req.full_url.startswith(REPO_API + "/") or parsed.scheme != "https"
                or parsed.netloc not in {"release-assets.githubusercontent.com", "objects.githubusercontent.com"}):
            raise UpdateError("Неожиданное перенаправление GitHub.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_download(url, timeout=15):
    if not url.startswith((REPO_API + "/", RELEASES_URL + "/download/")):
        raise UpdateError("Неизвестный источник обновления.")
    return build_opener(GitHubRedirect).open(Request(url, headers={"User-Agent": "LoLHelper-Updater/1",
                                        "Accept": "application/vnd.github+json" if url.startswith(REPO_API) else "*/*",
                                        "X-GitHub-Api-Version": "2022-11-28"}), timeout=timeout)


@dataclass(frozen=True)
class Release:
    version: str
    title: str
    notes: str
    published: str
    url: str
    download: str | None
    size: int
    digest: str | None
    checksum_url: str | None
    commit: str = ""


def parse_release(raw):
    if not isinstance(raw, dict) or raw.get("draft") or raw.get("prerelease"):
        return None
    tag = raw.get("tag_name")
    if version_number(tag) is None:
        return None
    assets = raw.get("assets", [])
    assets = assets if isinstance(assets, list) else []
    asset = next((a for a in assets if isinstance(a, dict) and a.get("name") == ASSET_NAME
                  and a.get("state", "uploaded") == "uploaded"), {})
    url = asset.get("browser_download_url")
    url = url if url == release_asset_url(tag, ASSET_NAME) else None
    size = asset.get("size", 0)
    size = size if type(size) is int and 0 < size <= MAX_DOWNLOAD else 0
    digest = asset.get("digest", "")
    digest = digest[7:].lower() if isinstance(digest, str) and re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest) else None
    checksums = release_asset_url(tag, "SHA256SUMS.txt")
    checksum_url = next((checksums for a in assets if isinstance(a, dict)
                         and a.get("name") == "SHA256SUMS.txt" and a.get("browser_download_url") == checksums), None)
    return Release(tag, str(raw.get("name") or tag), str(raw.get("body") or "Описание выпуска пока не добавлено."),
                   str(raw.get("published_at") or "")[:10], f"{RELEASES_URL}/tag/{tag}",
                   url if size else None, size, digest, checksum_url, raw.get("target_commitish", ""))


def fetch_releases():
    releases = {}
    # Service tags such as voices and silero must not hide application releases.
    for page in range(1, 4):
        with open_download(f"{API_URL}?per_page=30&page={page}") as response:
            payload = response.read(2_000_001)
        if len(payload) > 2_000_000:
            raise UpdateError("Слишком большой ответ GitHub.")
        rows = json.loads(payload)
        if not isinstance(rows, list):
            raise UpdateError("GitHub вернул неожиданный ответ.")
        for raw in rows:
            release = parse_release(raw)
            if release:
                releases[release.version] = release
        if len(releases) >= 3 or len(rows) < 30:
            break
    return sorted(releases.values(), key=lambda r: version_number(r.version), reverse=True)[:3]


def note_excerpt(text, limit=650, lines=9):
    text = text.strip()
    preview = "\n".join(text.splitlines()[:lines])[:limit].rstrip()
    shortened = preview != text
    return preview + ("…" if shortened else ""), shortened


def expected_digest(release):
    if release.digest:
        return release.digest
    if release.checksum_url:
        with open_download(release.checksum_url) as response:
            payload = response.read(65_537)
        if len(payload) <= 65_536:
            for line in payload.decode("utf-8").splitlines():
                parts = line.split()
                if len(parts) == 2 and parts[1].lstrip("*") == ASSET_NAME and re.fullmatch(r"[a-fA-F0-9]{64}", parts[0]):
                    return parts[0].lower()
    raise UpdateError("У выпуска нет контрольной суммы. Откройте выпуск на GitHub.")


def github_record(endpoint):
    with open_download(REPO_API + endpoint) as response:
        payload = response.read(1_000_001)
    if len(payload) > 1_000_000:
        raise UpdateError("Слишком большой ответ о сборке.")
    return json.loads(payload)


def confirm_build(release, digest):
    """Сверка двух источников на GitHub. Приватный токен и архив CI клиенту не нужны."""
    tag, commit = release.version, release.commit
    if not (version_number(tag) and tag.startswith("v") and isinstance(commit, str)
            and re.fullmatch("[a-f0-9]{40}", commit) and re.fullmatch("[a-f0-9]{64}", digest)):
        raise UpdateError("В выпуске нет точных сведений о сборке.")
    try:
        ref = github_record(f"/git/ref/tags/{tag}")
        if ref["ref"] != "refs/tags/" + tag or ref["object"]["type"] != "commit" or ref["object"]["sha"] != commit:
            raise UpdateError("Тег обновления не соответствует коммиту.")
        records = github_record(f"/commits/{commit}/statuses?per_page=100")
        # Берём только последнюю запись с этим именем, даже при отмене прежней проверки.
        record = next(r for r in records if r["context"] == "LoLHelper/app.yml/" + tag)
        match = re.fullmatch(f"https://github.com/{REPO}/actions/runs/([1-9][0-9]{{0,19}})", record["target_url"])
        if not (match and record["state"] == "success" and record["description"] == digest
                and record["creator"]["login"] == "github-actions[bot]" and record["creator"]["id"] == 41898282):
            raise UpdateError("Контрольная сумма выпуска расходится с подтверждением GitHub Actions.")
        run_id = match[1]
        run = github_record("/actions/runs/" + run_id)
        if not (run["id"] == int(run_id) and run["workflow_id"] == WORKFLOW_ID
                and run["path"] == ".github/workflows/app.yml" and run["event"] in ("push", "workflow_dispatch")
                and run["repository"]["full_name"] == run["head_repository"]["full_name"] == REPO
                and run["head_branch"] == "main" and run["head_sha"] == commit and run["conclusion"] == "success"):
            raise UpdateError("Выпуск не подтверждён штатной сборкой основной ветки.")
        jobs = github_record(f"/actions/runs/{run_id}/jobs")["jobs"]
        if not any(j["name"] == f"LoLHelper {tag} {digest}" and j["conclusion"] == "success"
                   and j["run_id"] == run["id"] for j in jobs):
            raise UpdateError("В проверках сборки нет подтверждения этого файла.")
    except (OSError, URLError, ValueError, TypeError, KeyError, StopIteration, RecursionError) as error:
        raise UpdateError("GitHub не вернул подтверждение сборки. Файл не установлен. "
                          "Повторите позже или откройте выпуск на GitHub.") from error


def verify_file(path, digest, size):
    if type(size) is not int or not 0 < size <= MAX_DOWNLOAD or Path(path).stat().st_size != size:
        raise UpdateError("Размер обновления не совпадает с выпуском.")
    with Path(path).open("rb") as file:
        if file.read(2) != b"MZ":
            raise UpdateError("Полученный файл не является Windows-приложением.")
        file.seek(0)
        actual = sha256_stream(file)
    if Path(path).stat().st_size != size or actual != digest:
        raise UpdateError("Проверка файла обновления не пройдена. Скачайте его повторно.")


def update_root():
    return Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "LoLHelper" / "updates"


def download_release(release, progress=lambda _got, _total: None):
    if not release.download or release.download != release_asset_url(release.version, ASSET_NAME):
        raise UpdateError("Файл обновления для Windows пока не опубликован.")
    if not version_number(release.version) or version_number(release.version) <= version_number(VERSION):
        raise UpdateError("Установка более старой или той же версии недоступна.")
    digest = expected_digest(release)
    confirm_build(release, digest)
    folder = update_root() / uuid4().hex
    folder.mkdir(parents=True)
    target = folder / "new.exe"
    partial = folder / "new.part"
    try:
        got = 0
        with open_download(release.download, timeout=30) as response, partial.open("xb") as file:
            while chunk := response.read(256 * 1024):
                got += len(chunk)
                if got > release.size or got > MAX_DOWNLOAD:
                    raise UpdateError("Размер обновления не совпадает с выпуском.")
                file.write(chunk)
                progress(got, release.size)
        verify_file(partial, digest, release.size)
        partial.replace(target)
        return {"folder": str(folder), "candidate": str(target), "digest": digest,
                "size": release.size, "version": release.version}
    except Exception:
        partial.unlink(missing_ok=True)
        raise


def clean_environment():
    env = {key: value for key, value in os.environ.items() if not key.startswith(("_PYI", "_MEI"))}
    env.pop(BOUND_TRANSACTION, None)
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def check_transaction_folder(folder):
    root = update_root().resolve()
    if (folder.resolve() != folder or folder.parent.parent != root
            or not re.fullmatch("[a-f0-9]{32}", folder.parent.name)
            or not re.fullmatch("install-[a-f0-9]{32}", folder.name)):
        raise UpdateError("Неверный каталог установки.")


def file_digest(path):
    with Path(path).open("rb") as file:
        return sha256_stream(file)


def sha256_stream(file):
    hasher = sha256()
    for chunk in iter(lambda: file.read(1024 * 1024), b""):
        hasher.update(chunk)
    return hasher.hexdigest()


def launch_installer(download):
    if not getattr(sys, "frozen", False):
        raise UpdateError("Установка доступна в собранном EXE. Из исходников откройте выпуск на GitHub.")
    target = Path(sys.executable).resolve()
    folder = Path(download["folder"]).resolve() / ("install-" + uuid4().hex)
    check_transaction_folder(folder)
    if (Path(download["candidate"]).resolve() != folder.parent / "new.exe"
            or not version_number(download["version"]) or version_number(download["version"]) <= version_number(VERSION)):
        raise UpdateError("Установка этого файла недоступна.")
    folder.mkdir()
    verify_file(download["candidate"], download["digest"], download["size"])
    # Check permissions before closing the old application.
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".lolhelper-write-", delete=True):
        pass
    helper = folder / "installer.exe"
    shutil.copy2(sys.executable, helper)
    candidate = folder / "new.exe"
    shutil.copy2(download["candidate"], candidate)
    manifest = dict(download, folder=str(folder), candidate=str(candidate), target=str(target), completionRequired=True,
                    parent_pid=os.getpid(), previous=file_digest(target), args=[])
    manifest_path = folder / "transaction.json"
    payload = json.dumps(manifest, ensure_ascii=False).encode("utf-8")
    manifest_path.write_bytes(payload)
    env = clean_environment()
    env[BOUND_TRANSACTION] = sha256(payload).hexdigest()
    if file_digest(helper) != manifest["previous"]:
        raise UpdateError("Не удалось подтвердить копию установщика.")
    process = subprocess.Popen([str(helper), "--apply-update", str(manifest_path)], env=env,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for _ in range(300):
        if (folder / "ready").exists():
            return folder
        if process.poll() is not None:
            error = folder / "error.txt"
            raise UpdateError(error.read_text(encoding="utf-8") if error.exists() else "Не удалось запустить установку.")
        time.sleep(.1)
    (folder / "cancel").touch()
    raise UpdateError("Установка не ответила. Приложение продолжает работать; попробуйте ещё раз.")


def wait_for_parent(pid, folder, seconds=120):
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x00100000, False, pid)
    if not handle:
        if ctypes.get_last_error() == 87:  # The process has already exited.
            return
        raise UpdateError("Не удалось дождаться закрытия программы.")
    try:
        for _ in range(seconds * 4):
            if (folder / "cancel").exists():
                raise UpdateError("Установка отменена.")
            if kernel.WaitForSingleObject(handle, 250) == 0:
                return
        raise UpdateError("Приложение ещё открыто. Закройте его и повторите обновление.")
    finally:
        kernel.CloseHandle(handle)


def replace_and_restart(manifest, *, launch=None):
    """Transaction is also tested with ordinary files and a fake launcher."""
    target = Path(manifest["target"])
    candidate = Path(manifest["candidate"])
    backup = Path(manifest["folder"]) / "previous.exe"
    verify_file(candidate, manifest["digest"], manifest["size"])
    # Stage on the target volume: the update cache and portable EXE can be on
    # different drives (e.g. LocalAppData on C: and the application on W:).
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".lolhelper-update-", suffix=".exe", delete=False) as file:
        staged = Path(file.name)
    try:
        shutil.copy2(candidate, staged)
        verify_file(staged, manifest["digest"], manifest["size"])
        if (Path(manifest["folder"]) / "cancel").exists():
            raise UpdateError("Установка отменена.")
        previous = file_digest(target)
        if previous != manifest.get("previous", previous):
            raise UpdateError("Исходное приложение изменилось.")
        shutil.copy2(target, backup)
        if file_digest(backup) != previous:
            raise UpdateError("Резервная копия не прошла проверку.")
        # PyInstaller's bootstrap may briefly hold the EXE after the UI exits.
        for attempt in range(120):
            try:
                os.replace(staged, target)
                break
            except PermissionError:
                if attempt == 119:
                    raise UpdateError("Файл приложения занят. Предыдущая версия сохранена.")
                time.sleep(.5)
        process = None
        try:
            verify_file(target, manifest["digest"], manifest["size"])
            process = (launch or subprocess.Popen)([str(target),
                                                   "--update-receipt", manifest["folder"]],
                                                  env=clean_environment(), cwd=str(target.parent))
            if launch is None:
                for _ in range(300):
                    if (Path(manifest["folder"]) / "started").exists():
                        return
                    if process.poll() is not None:
                        raise UpdateError("Новая версия завершилась при запуске.")
                    time.sleep(.1)
                raise UpdateError("Новая версия не подтвердила запуск.")
        except Exception:
            if launch is None and process is not None and process.poll() is None:
                subprocess.run([str(Path(os.environ["SystemRoot"]) / "System32/taskkill.exe"), "/PID", str(process.pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            shutil.copy2(backup, staged)
            if file_digest(staged) != previous:
                raise UpdateError("Не удалось подтвердить резервную копию.")
            for attempt in range(120):
                try:
                    os.replace(staged, target)
                    break
                except PermissionError:
                    if attempt == 119:
                        raise UpdateError(f"Не удалось восстановить EXE. Предыдущая версия сохранена: {backup}")
                    time.sleep(.5)
            raise UpdateError("Новая версия не запустилась. Восстановлена предыдущая версия.") from None
    finally:
        staged.unlink(missing_ok=True)


def transaction_bytes(folder):
    check_transaction_folder(folder)
    path = folder / "transaction.json"
    if path.resolve() != path:
        raise UpdateError("Неверный файл установки.")
    with path.open("rb") as file:
        payload = file.read(32769)
    if len(payload) > 32768:
        raise UpdateError("Слишком большой файл установки.")
    return payload


def cleanup_updates():
    """Удаляем лишь проверенные копии завершённых обновлений этого EXE."""
    root = update_root()
    target = Path(sys.executable).resolve()
    result = {"status": "done", "removed": 0, "bytes": 0, "skipped": 0}
    if root.resolve() != root or target.is_relative_to(root):
        return dict(result, status="skipped")
    completed = []
    for folder in root.glob("*/install-*"):
        try:
            check_transaction_folder(folder)
            receipt = folder / "started"
            if (not receipt.is_file() or receipt.resolve() != receipt or receipt.stat().st_size > 2048
                    or any((folder / name).exists() for name in ("cancel", "error.txt"))):
                continue
            manifest = json.loads(transaction_bytes(folder))
            # У старых установщиков не было отметки complete. Пока не истёк
            # интервал подтверждения запуска, их файлы тоже могут быть заняты.
            if not (folder / "complete").is_file() and (
                    manifest.get("completionRequired") or time.time() - receipt.stat().st_mtime < 40):
                continue
            started = json.loads(receipt.read_bytes())
            if (not isinstance(started, dict) or started.get("version") != manifest["version"]
                    or Path(manifest["target"]) != target or Path(manifest["folder"]) != folder
                    or Path(manifest["candidate"]) != folder / "new.exe"
                    or not version_number(manifest["version"]) or version_number(manifest["version"]) > version_number(VERSION)
                    or not all(re.fullmatch("[a-f0-9]{64}", manifest[key]) for key in ("digest", "previous"))):
                continue
            completed.append((receipt.stat().st_mtime_ns, folder, manifest))
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, UpdateError):
            result["skipped"] += 1
    keep_backup = True
    for _, folder, manifest in sorted(completed, reverse=True):
        for path, field in ((folder / "previous.exe", "previous"), (folder / "installer.exe", "previous"),
                            (folder / "new.exe", "digest"), (folder.parent / "new.exe", "digest")):
            try:
                if not path.is_file():
                    continue
                if path.resolve() != path or file_digest(path) != manifest[field]:
                    result["skipped"] += 1
                    continue
                if path.name == "previous.exe" and keep_backup:
                    keep_backup = False
                    continue
                size = path.stat().st_size
                path.unlink()
                result["removed"] += 1
                result["bytes"] += size
            except OSError:
                result["skipped"] += 1
    return result


def confirm_startup():
    if "--update-receipt" not in sys.argv:
        return
    try:
        folder = Path(sys.argv[sys.argv.index("--update-receipt") + 1])
        manifest = json.loads(transaction_bytes(folder))
        if (manifest["version"] == VERSION and Path(manifest["target"]) == Path(sys.executable).resolve()
                and Path(manifest["folder"]) == folder and Path(manifest["candidate"]) == folder / "new.exe"):
            with (folder / "started").open("x", encoding="utf-8") as receipt:
                json.dump({"pid": os.getpid(), "version": VERSION}, receipt)
    except (OSError, ValueError, TypeError, KeyError, IndexError, RecursionError, UpdateError):
        pass


def parent_image(pid):
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                   ctypes.POINTER(wintypes.DWORD)]
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        raise UpdateError("Исходный процесс недоступен.")
    try:
        length = wintypes.DWORD(32768)
        image = ctypes.create_unicode_buffer(length.value)
        if not kernel.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(length)):
            raise UpdateError("Не удалось подтвердить исходный процесс.")
        return Path(image.value).resolve()
    finally:
        kernel.CloseHandle(handle)


def validated_transaction(path, binding):
    folder = path.parent
    if not (getattr(sys, "frozen", False) and path.name == "transaction.json"
            and Path(sys.executable).resolve() == folder / "installer.exe" and binding):
        raise UpdateError("Запуск установщика не подтверждён.")
    payload = transaction_bytes(folder)
    if sha256(payload).hexdigest() != binding:
        raise UpdateError("Описание установки изменено.")
    manifest = json.loads(payload)
    target, candidate, pid = Path(manifest["target"]), Path(manifest["candidate"]), manifest["parent_pid"]
    if (Path(manifest["folder"]) != folder or candidate != folder / "new.exe" or candidate.resolve() != candidate
            or target.suffix.lower() != ".exe" or target.is_relative_to(update_root().resolve())
            or type(pid) is not int or not 0 < pid < 2**32 or target != parent_image(pid)
            or manifest.get("args") != [] or not version_number(manifest["version"])
            or version_number(manifest["version"]) <= version_number(VERSION)
            or file_digest(sys.executable) != manifest["previous"] or file_digest(target) != manifest["previous"]
            or any((folder / marker).exists() for marker in ("ready", "started", "cancel", "complete", "previous.exe"))):
        raise UpdateError("Эта операция установки недопустима.")
    verify_file(candidate, manifest["digest"], manifest["size"])
    return manifest


def apply_update(manifest_path):
    folder = Path(manifest_path).parent
    try:
        manifest = validated_transaction(Path(manifest_path), os.environ.pop(BOUND_TRANSACTION, ""))
    except Exception:
        # До подтверждения назначения нельзя писать в каталог из командной строки.
        return 1
    parent_closed = False
    try:
        (folder / "ready").touch(exist_ok=False)
        wait_for_parent(manifest["parent_pid"], folder)
        parent_closed = True
        if (folder / "cancel").exists():
            raise UpdateError("Установка отменена.")
        replace_and_restart(manifest)
        try:
            (folder / "complete").touch(exist_ok=False)
        except OSError:
            # Успешный запуск не отменяем из-за сбоя обслуживания кэша.
            pass
        return 0
    except Exception as error:
        detail = str(error) if isinstance(error, UpdateError) else "Не удалось завершить обновление."
        try:
            with (folder / "error.txt").open("x", encoding="utf-8") as file:
                file.write(detail)
            if (parent_closed and not (folder / "cancel").exists()
                    and file_digest(manifest["target"]) == manifest["previous"]):
                subprocess.Popen([manifest["target"], "--update-failed", str(folder)], env=clean_environment(),
                                 cwd=str(Path(manifest["target"]).parent))
        except OSError:
            pass
        return 1


def last_update_error():
    if "--update-failed" in sys.argv:
        try:
            folder = Path(sys.argv[sys.argv.index("--update-failed") + 1])
            check_transaction_folder(folder)
            path = folder / "error.txt"
            if path.resolve() == path:
                with path.open(encoding="utf-8") as file:
                    return file.read(600)
        except (OSError, IndexError, ValueError, UpdateError):
            pass
    return None
