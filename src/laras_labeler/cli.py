"""`laras-labeler-lite` entry point: start the local server and open the browser on it."""

from __future__ import annotations

import argparse
import socket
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
        prog="laras-labeler-lite",
        description="Mark when behaviours start and end in videos. Opens in the web browser; everything stays on this computer.")
    ap.add_argument("projects_root", nargs="?", default="~/behavior-labels",
                    help="the folder the labels are kept in (created on first run; default ~/behavior-labels)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=0, help="0 = pick one (8770 when it is free)")
    ap.add_argument("--no-browser", action="store_true", help="do not open the web browser")
    args = ap.parse_args(argv)

    projects_root = Path(args.projects_root).expanduser()
    port = args.port or _free_port(args.host, 8770)
    settings = Settings(projects_root=projects_root, host=args.host, port=port)
    store = ProjectStore(projects_root)

    from .app import create_app

    app = create_app(settings, store)
    if not args.no_browser:
        threading.Thread(target=_open_when_ready, args=(args.host, port), daemon=True).start()
    print(f"\n  The labeler is running. If the browser did not open, go to  http://{args.host}:{port}/")
    print(f"  Labels are kept in  {projects_root}")
    print("  Leave this window open while you label. To stop: close it, or press Ctrl+C.\n")
    uvicorn.run(app, host=args.host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
