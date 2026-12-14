"""The desktop icon: made once with ``wml-labeler --desktop-icon``, it opens the labeler on a double click.

The icon runs ``wml-labeler --from-icon``, which never needs a terminal:

- the labeler already runs on this computer: the browser opens on it;
- it does not: it starts in the background (its log in ``<labels folder>/labeler.log``), keeps running
  until the computer is restarted or logged out, and the browser opens once it answers;
- the port is used by another program, or the labeler does not start: a window says so.

Linux gets a ``.desktop`` file (desktop and applications list), Windows a shortcut, macOS a ``.command`` file.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

TITLE = "wml-labeler"
PORT = 8770          # the icon always uses this port, so a second double click finds the first labeler
START_TIMEOUT_S = 40


def running(port: int = PORT, timeout: float = 1.5) -> str:
    """``ours`` (a labeler answers on the port), ``free`` (nothing answers) or ``other`` (another program does)."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/info", timeout=timeout) as r:
            doc = json.loads(r.read() or b"{}")
        return "ours" if isinstance(doc, dict) and "projects_root" in doc else "other"
    except urllib.error.HTTPError:
        return "other"
    except (OSError, ValueError):
        import socket

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            return "other" if s.connect_ex(("127.0.0.1", port)) == 0 else "free"


def say(message: str, error: bool = True) -> None:
    """A window with the message, whatever the system; the terminal too, when there is one."""
    print(f"{TITLE}: {message}", file=sys.stderr)
    try:
        if sys.platform == "win32":
            import ctypes

            ctypes.windll.user32.MessageBoxW(0, message, TITLE, 0x10 if error else 0x40)
        elif sys.platform == "darwin":
            script = f'display dialog {json.dumps(message)} with title {json.dumps(TITLE)} buttons {{"OK"}} default button 1'
            subprocess.run(["osascript", "-e", script], check=False, capture_output=True)
        elif shutil.which("zenity") and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            subprocess.run(["zenity", "--error" if error else "--info", f"--title={TITLE}", "--width=480", "--no-markup",
                            f"--text={message}"], check=False)  # fmt: skip
        elif shutil.which("notify-send"):
            subprocess.run(["notify-send", TITLE, message], check=False)
    except Exception:  # noqa: BLE001, S110 -- the message is on the terminal already
        pass


def start_server(projects_root: Path, port: int = PORT) -> tuple[subprocess.Popen, Path]:
    """The labeler in the background, outliving the icon's own process; its output goes to the log."""
    projects_root.mkdir(parents=True, exist_ok=True)
    log = projects_root / "labeler.log"
    handle = log.open("ab")
    handle.write(f"\n---- started by the desktop icon, {time.strftime('%Y-%m-%d %H:%M:%S')} ----\n".encode())
    handle.flush()
    cmd = [sys.executable, "-m", "wml_labeler.cli", str(projects_root), "--port", str(port), "--no-browser"]
    kw: dict = {"stdout": handle, "stderr": subprocess.STDOUT, "stdin": subprocess.DEVNULL}
    if sys.platform == "win32":
        kw["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000  # detached, own group, no console window
    else:
        kw["start_new_session"] = True
    return subprocess.Popen(cmd, **kw), log


def _tail(path: Path, lines: int = 12) -> str:
    try:
        return "\n".join(path.read_text(errors="replace").splitlines()[-lines:])
    except OSError:
        return "(no log)"


def launch(projects_root: Path, port: int = PORT, *, probe=running, start=start_server, browser=webbrowser.open,
           tell=say, sleep=time.sleep, timeout_s: float = START_TIMEOUT_S) -> int:  # fmt: skip
    """What a double click does; 0 when the page is open."""
    url = f"http://127.0.0.1:{port}/"
    state = probe(port)
    if state == "ours":
        browser(url)
        return 0
    if state == "other":
        tell(f"The labeler can't start: port {port} is used by another program on this computer.\n\n"
             "Restart the computer and double-click the icon again.")  # fmt: skip
        return 1
    proc, log = start(projects_root, port)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        sleep(0.3)
        if probe(port) == "ours":
            browser(url)
            return 0
        if proc.poll() is not None:
            tell(f"The labeler stopped while starting.\n\nThe end of its log ({log}):\n\n{_tail(log)}\n\n"
                 "Please send this message to the person who set the labeler up.")  # fmt: skip
            return 1
    tell(f"The labeler didn't answer within {int(timeout_s)} seconds. Try the icon again in a minute.\n\n"
         f"The end of its log ({log}):\n\n{_tail(log)}")  # fmt: skip
    return 1


# ---------------------------------------------------------------- making the icon
def _program() -> str:
    """The installed ``wml-labeler`` program, by its full path (an icon has no PATH to search)."""
    found = shutil.which("wml-labeler")
    here = Path(sys.argv[0])
    if here.name.lower().startswith("wml-labeler") and here.exists():
        return str(here.absolute())
    if found:
        return str(Path(found).absolute())
    raise RuntimeError("the wml-labeler program was not found: install it first (uv tool install …)")


def desktop_dir() -> Path:
    if sys.platform.startswith("linux") and shutil.which("xdg-user-dir"):
        out = subprocess.run(["xdg-user-dir", "DESKTOP"], capture_output=True, text=True, check=False).stdout.strip()
        if out and Path(out) != Path.home():
            return Path(out)
    if sys.platform == "win32":
        one = Path(os.environ.get("OneDrive", "")) / "Desktop"  # where Windows keeps it when OneDrive backs it up
        if os.environ.get("OneDrive") and one.is_dir():
            return one
    return Path.home() / "Desktop"


def install_icon(projects_root: Path | None = None, *, desktop: Path | None = None, program: str | None = None,
                 platform: str = sys.platform) -> list[Path]:  # fmt: skip
    """Put the icon on the desktop (and, on Linux, in the applications list). Returns the files written.
    ``projects_root`` is given only when the labels live somewhere other than the default folder."""
    program = program or _program()
    desktop = desktop or desktop_dir()
    desktop.mkdir(parents=True, exist_ok=True)
    args = ([str(projects_root)] if projects_root else []) + ["--from-icon"]
    made: list[Path] = []
    if platform == "win32":
        link = desktop / "wml-labeler.lnk"
        quoted = " ".join(f'"{a}"' if " " in a else a for a in args)
        ps = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:WML_LNK); $s.TargetPath = $env:WML_EXE; "
              "$s.Arguments = $env:WML_ARGS; $s.WindowStyle = 7; $s.Description = 'Mark behaviours in videos'; $s.Save()")  # fmt: skip
        env = {**os.environ, "WML_LNK": str(link), "WML_EXE": program, "WML_ARGS": quoted}
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True, env=env)
        made.append(link)
    elif platform == "darwin":
        cmd = desktop / "wml-labeler.command"
        line = " ".join(_sh(a) for a in [program, *args])
        cmd.write_text(f"#!/bin/sh\n# Opens the labeler. Made by: wml-labeler --desktop-icon\nexec {line}\n")
        cmd.chmod(0o755)
        made.append(cmd)
    else:
        icons = Path.home() / ".local" / "share" / "icons"
        icons.mkdir(parents=True, exist_ok=True)
        icon = icons / "wml-labeler.svg"
        shutil.copyfile(Path(__file__).with_name("icon.svg"), icon)
        exec_line = " ".join(_desktop_quote(a) for a in [program, *args])
        text = ("[Desktop Entry]\nType=Application\nVersion=1.0\nName=wml-labeler\n"
                "Comment=Mark when behaviours start and end in videos\n"
                f"Exec={exec_line}\nIcon={icon}\nTerminal=false\nCategories=Science;\nStartupNotify=false\n")  # fmt: skip
        apps = Path.home() / ".local" / "share" / "applications"
        apps.mkdir(parents=True, exist_ok=True)
        for where in (apps, desktop):
            entry = where / "wml-labeler.desktop"
            entry.write_text(text)
            entry.chmod(0o755)
            made.append(entry)
        if shutil.which("gio"):  # GNOME runs a desktop file only once it is marked as trusted
            subprocess.run(["gio", "set", str(desktop / "wml-labeler.desktop"), "metadata::trusted", "true"],
                           check=False, capture_output=True)  # fmt: skip
    return made


def _sh(arg: str) -> str:
    import shlex

    return shlex.quote(arg)


def _desktop_quote(arg: str) -> str:
    """One argument of a .desktop Exec line: quoted, with the characters that format reserves escaped."""
    esc = arg.replace("\\", "\\\\").replace('"', '\\"').replace("`", "\\`").replace("$", "\\$").replace("%", "%%")
    return f'"{esc}"'
