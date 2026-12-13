"""Допуск к выпуску только проверенного Windows-файла из PR того же репозитория."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

REPO = "Halches/Lol-stat"
PR_WORKFLOW = ".github/workflows/desktop-pr.yml"


def require(condition, detail="Проверка происхождения сборки не пройдена"):
    if not condition:
        raise ValueError(detail)


def api(path):
    return json.loads(subprocess.check_output(["gh", "api", f"repos/{REPO}/{path}"]))


def source(sha, tree, query=api):
    require(re.fullmatch("[0-9a-f]{40}", sha) and re.fullmatch("[0-9a-f]{40}", tree))
    accepted = [pr for pr in query(f"commits/{sha}/pulls")
                if pr["merge_commit_sha"] == sha and pr["merged_at"] and pr["base"]["ref"] == "main"
                and pr["base"]["repo"]["full_name"] == REPO and (pr["head"]["repo"] or {}).get("full_name") == REPO]
    require(len(accepted) == 1, "Нужен слитый PR основной ветки этого проекта")
    head = accepted[0]["head"]["sha"]
    require(re.fullmatch("[0-9a-f]{40}", head))
    runs = query(f"actions/workflows/desktop-pr.yml/runs?event=pull_request&head_sha={head}&per_page=30")
    run = next(r for r in runs["workflow_runs"] if r["head_sha"] == head and r["event"] == "pull_request"
               and r["head_repository"]["full_name"] == r["repository"]["full_name"] == REPO
               and r["path"] == PR_WORKFLOW and r["head_branch"] == accepted[0]["head"]["ref"])
    require(run["conclusion"] == "success" and run["status"] == "completed", "Последняя проверка PR не прошла")
    run_id = int(run["id"])
    name = f"LoLHelper-{tree}-{int(run['run_attempt'])}"
    assets = query(f"actions/runs/{run_id}/artifacts")["artifacts"]
    matches = [a for a in assets if a["name"] == name and not a["expired"]
               and a["workflow_run"]["head_sha"] == head and a["workflow_run"]["id"] == run_id
               and re.fullmatch("sha256:[0-9a-f]{64}", a.get("digest", ""))]
    require(len(matches) == 1, "Для итогового дерева нет проверенного артефакта PR")
    return {"run": run_id, "artifact": int(matches[0]["id"])}


def verify(folder):
    require({p.name for p in folder.iterdir()} == {"LoLHelper.exe", "SHA256SUMS.txt"})
    exe = folder / "LoLHelper.exe"
    require(not any(p.is_symlink() for p in folder.iterdir()) and 0 < exe.stat().st_size <= 512 * 1024**2)
    with exe.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    require((folder / "SHA256SUMS.txt").read_text(encoding="ascii").strip() == f"{digest}  LoLHelper.exe")
    version = re.search(r'^VERSION = "(v\d+\.\d+\.\d+)"$', Path("beta/desktop/app_version.py").read_text("utf8"), re.M)[1]
    notes = Path("beta/RELEASE_NOTES.txt").read_bytes()
    require(notes.decode("utf8").splitlines()[0] == "LoL Helper " + version)
    return {"digest": digest, "version": version, "notes": hashlib.sha256(notes).hexdigest()}


if __name__ == "__main__":
    require(os.environ["GITHUB_REPOSITORY"] == REPO and os.environ["GITHUB_REF"] == "refs/heads/main")
    if sys.argv[1] == "source":
        current = subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], text=True).strip()
        outputs = source(os.environ["GITHUB_SHA"], current)
    else:
        outputs = verify(Path("candidate"))
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf8") as stream:
        for key, value in outputs.items():
            print(f"{key}={value}", file=stream)
