"""Updating the labeler from the page: is there a newer version, and get it.

The labeler is installed with ``uv tool install git+https://github.com/...``, which records the
commit it was built from. "Is there a newer one" asks the repository for the commit its branch is at
now (``git ls-remote``, or GitHub's API when there is no git): the only time the labeler talks to the
internet, and all it sends is that question.

Getting it is ``uv tool upgrade wml-labeler``. A program cannot replace its own files while it runs
(on Windows they are locked), so the labeler hands the job to a small script and stops: the script
waits for it to be gone, upgrades, and starts the labeler again on the same folder and port. The page
waits for it to answer again and reloads.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from importlib import metadata
from pathlib import Path

NAME = "wml-labeler"
CHECK_EVERY_S = 3600
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
_lock = threading.Lock()
_last: dict = {}


def installed() -> dict:
    """Where this copy came from: ``commit`` and ``url`` (a git install), ``branch`` when one was asked
    for, and ``tool``: it is a ``uv tool`` install, the kind that can update itself."""
    out = {"commit": None, "url": None, "branch": None, "tool": (Path(sys.prefix) / "uv-receipt.toml").is_file()}
    try:
        doc = json.loads(metadata.distribution(NAME).read_text("direct_url.json") or "{}")
    except Exception:  # noqa: BLE001 -- not installed as a package (run from a folder of source)
        return out
    vcs = doc.get("vcs_info") or {}
    if vcs.get("vcs") == "git":
        out.update(commit=vcs.get("commit_id"), url=doc.get("url"), branch=vcs.get("requested_revision"))
    return out


def find_uv() -> str | None:
    found = shutil.which("uv")
    if found:
        return found
    exe = "uv.exe" if sys.platform == "win32" else "uv"
    home = Path.home()
    for d in (home / ".local" / "bin", home / ".cargo" / "bin", Path(sys.prefix).parent.parent / "bin"):
        if (d / exe).is_file():
            return str(d / exe)
    return None


def program() -> str | None:
    """This install's own ``wml-labeler`` program (an update restarts the labeler with it)."""
    d = Path(sys.executable).parent
    for name in ("wml-labeler.exe", "wml-labeler"):
        if (d / name).is_file():
            return str(d / name)
    return shutil.which(NAME)


def newest(url: str, branch: str | None, timeout: float = 12) -> str:
    """The commit the repository's branch (its main one, unless another was installed) is at now."""
    ref = branch or "HEAD"
    git = shutil.which("git")
    if git:
        r = subprocess.run([git, "ls-remote", url, ref], capture_output=True, text=True, timeout=timeout, check=False,
                           stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})  # fmt: skip
        if r.returncode == 0 and r.stdout.split():
            return r.stdout.split()[0]
    if "github.com/" in url:
        repo = url.split("github.com/", 1)[1].removesuffix(".git").strip("/")
        req = urllib.request.Request(f"https://api.github.com/repos/{repo}/commits/{ref}",
                                     headers={"Accept": "application/vnd.github.sha", "User-Agent": NAME})  # fmt: skip
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            sha = resp.read().decode().strip()
        if len(sha) == 40:
            return sha
    raise OSError("the repository did not answer")


def status(fresh: bool = False, ask: bool = True) -> dict:
    """What the page shows: this version, whether a newer one exists, and whether it can be got from here.
    The repository is asked at most once an hour unless ``fresh``; with ``ask`` False, never."""
    here = installed()
    out = {"commit": here["commit"], "newest": None, "available": False, "can_update": False, "checked": False, "why": ""}
    if not here["commit"] or not here["url"]:
        out["why"] = "This copy was not installed from the repository (a developer's copy): update it with git."
        return out
    if not here["tool"]:
        out["why"] = "This copy was not installed with 'uv tool install', so it cannot update itself."
    elif not find_uv():
        out["why"] = "The 'uv' program was not found, so the labeler cannot update itself."
    else:
        out["can_update"] = True
    with _lock:
        if fresh or (ask and time.time() - _last.get("at", 0) > CHECK_EVERY_S):
            try:
                _last.update(at=time.time(), newest=newest(here["url"], here["branch"]), error="")
            except Exception as e:  # noqa: BLE001 -- no internet, no answer: said on the page
                _last.update(at=time.time(), newest=None, error=str(e) or type(e).__name__)
        if _last.get("at"):
            out.update(checked=True, newest=_last.get("newest"))
            if _last.get("error"):
                out["why"] = "Could not ask whether there is a newer version (is this computer on the internet?)."
            out["available"] = bool(out["newest"]) and out["newest"] != here["commit"]
    return out


def log_tail(folder: Path, lines: int = 15) -> str:
    try:
        return "\n".join((folder / "update.log").read_text(errors="replace").splitlines()[-lines:])
    except OSError:
        return ""


def script(folder: Path, port: int, pid: int, uv: str, prog: str, windows: bool) -> str:
    """The script that takes over: wait for labeler ``pid`` to stop, upgrade, start the labeler again."""
    log = str(folder / "update.log")
    if windows:
        q = lambda x: "'" + str(x).replace("'", "''") + "'"
        return "\n".join([
            f"Wait-Process -Id {pid} -Timeout 60 -ErrorAction SilentlyContinue",
            "Start-Sleep -Seconds 1",
            f"\"---- update, $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ----\" | Out-File -Append -Encoding utf8 {q(log)}",
            f"& {q(uv)} tool upgrade {NAME} *>&1 | Out-File -Append -Encoding utf8 {q(log)}",
            f"& {q(prog)} {q(folder)} --port {port} --start-background *>&1 | Out-File -Append -Encoding utf8 {q(log)}",
            "Remove-Item -LiteralPath $PSCommandPath -ErrorAction SilentlyContinue", ""])  # fmt: skip
    q = shlex.quote
    return "\n".join([
        "#!/bin/sh",
        f"i=0; while kill -0 {pid} 2>/dev/null && [ $i -lt 300 ]; do sleep 0.2; i=$((i+1)); done",
        f"exec >> {q(log)} 2>&1",
        'echo "---- update, $(date "+%Y-%m-%d %H:%M:%S") ----"',
        f"{q(uv)} tool upgrade {NAME}",
        f"{q(prog)} {q(str(folder))} --port {port} --start-background",
        'rm -f "$0"', ""])  # fmt: skip


def start(folder: Path, port: int) -> None:
    """Hand the update to the script. The caller then stops the labeler; the script does the rest."""
    uv, prog = find_uv(), program()
    if not uv or not prog:
        raise RuntimeError("the labeler cannot update itself here: 'uv' or its own program was not found")
    windows = sys.platform == "win32"
    fd, path = tempfile.mkstemp(prefix="wml-labeler-update-", suffix=".ps1" if windows else ".sh")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(script(folder, port, os.getpid(), uv, prog, windows))
    kw: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "cwd": str(Path.home())}
    if windows:
        cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", path]
        kw["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000  # detached, own group, no console window
    else:
        cmd = ["/bin/sh", path]
        kw["start_new_session"] = True
    subprocess.Popen(cmd, **kw)
