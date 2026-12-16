"""`wml-labeler` entry point: start the local server and open the browser on it."""

from __future__ import annotations

import argparse
import signal
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

import uvicorn

from .config import Settings
from .project import ProjectStore


def _free_port(host: str, preferred: int) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, preferred))
            return preferred
        except OSError:
            s.bind((host, 0))
            return s.getsockname()[1]


def _open_when_ready(host: str, port: int) -> None:
    url = f"http://{host}:{port}/"
    for _ in range(100):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex((host, port)) == 0:
                webbrowser.open(url)
                return
        time.sleep(0.1)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(
        prog="wml-labeler",
        description="Mark when behaviours start and end in videos. Opens in the web browser; everything stays on this computer.")
    ap.add_argument("projects_root", nargs="?", default=None,
                    help="the folder the labels are kept in (created on first run; default ~/behavior-labels)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=0, help="0 = pick one (8770 when it is free)")
    ap.add_argument("--no-browser", action="store_true", help="do not open the web browser")
    ap.add_argument("--desktop-icon", action="store_true",
                    help="put an icon on the desktop that opens the labeler on a double click, then stop")
    ap.add_argument("--no-update-check", action="store_true",
                    help="never ask the internet whether a newer version exists (the Update button then only checks when clicked)")
    ap.add_argument("--from-icon", action="store_true", help=argparse.SUPPRESS)  # what the desktop icon runs
    ap.add_argument("--start-background", action="store_true", help=argparse.SUPPRESS)  # what an update restarts with
    args = ap.parse_args(argv)

    given = Path(args.projects_root).expanduser().absolute() if args.projects_root else None
    projects_root = given or Path("~/behavior-labels").expanduser()
    if args.desktop_icon:
        from .desktop import install_icon

        try:
            made = install_icon(given)
        except Exception as e:  # noqa: BLE001 -- said plainly: the reader is not a programmer
            raise SystemExit(f"\n  The icon could not be made: {e}\n  You can still start the labeler by typing  wml-labeler\n") from None
        print("\n  Done. There is now a 'wml-labeler' icon on your desktop: double-click it to open the labeler.")
        if sys.platform.startswith("linux"):
            print("  (If Ubuntu asks the first time, right-click the icon and choose 'Allow Launching'.)")
        for f in made:
            print(f"    {f}")
        print()
        return
    if args.from_icon:
        from .desktop import launch, say

        try:
            raise SystemExit(launch(projects_root))
        except SystemExit:
            raise
        except Exception as e:  # noqa: BLE001 -- from an icon a traceback would vanish: say it in a window
            say(f"The labeler couldn't start: {type(e).__name__}: {e}")
            raise SystemExit(1) from None
    if args.start_background:
        from .desktop import PORT, start_server

        start_server(projects_root, args.port or PORT)
        return
    port = args.port or _free_port(args.host, 8770)
    from .lock import FolderInUse, FolderLock

    lock = FolderLock(projects_root)
    try:  # one labeler per labels folder: a second would write over the first one's labels
        lock.acquire(port)
    except FolderInUse as e:
        if e.url:   # it is on this computer: that one is the labeler, show it
            print(f"\n  {e.message()}\n")
            if not args.no_browser:
                webbrowser.open(e.url)
            return
        raise SystemExit(f"\n  {e.message()}\n") from None
    settings = Settings(projects_root=projects_root, host=args.host, port=port, update_check=not args.no_update_check)
    store = ProjectStore(projects_root)

    from .app import create_app

    app = create_app(settings, store)
    if not args.no_browser:
        threading.Thread(target=_open_when_ready, args=(args.host, port), daemon=True).start()
    print(f"\n  The labeler is running. If the browser did not open, go to  http://{args.host}:{port}/")
    print(f"  Labels are kept in  {projects_root}")
    print("  Leave this window open while you label. To stop: close it, or press Ctrl+C.\n")
    server = uvicorn.Server(uvicorn.Config(app, host=args.host, port=port, log_level="warning"))
    app.state.stop = lambda: setattr(server, "should_exit", True)   # an update stops the labeler to replace it
    # uvicorn shuts down on a stop signal, then sends the signal on: make that an ordinary exit, so the
    # folder is given back properly
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        server.run()
    finally:
        lock.release()


if __name__ == "__main__":
    main()
