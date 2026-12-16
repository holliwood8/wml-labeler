"""One labeler per labels folder.

A labeler keeps each video's labels in memory and writes the whole table back on every change. Two
labelers on one folder (the desktop icon and a terminal, or two people on a shared drive) would each
write over what the other saved. So a labeler takes the folder when it starts and holds it until it
stops, in two ways, because no single one works everywhere:

- a lock on ``.wml-labeler.lock``, which the system itself releases when the labeler stops, however
  it stops. It always works on a computer's own drive; network drives may ignore it;
- a note, ``.wml-labeler.json``, saying which computer holds the folder, rewritten every half minute.
  A note from another computer that is still fresh means the folder is in use there.
"""

from __future__ import annotations

import atexit
import contextlib
import errno
import getpass
import json
import os
import socket
import sys
import threading
import time
from pathlib import Path

BEAT_S = 30
FRESH_S = 90


class FolderInUse(Exception):
    """The labels folder is another labeler's. ``url`` is its page when it runs on this computer."""

    def __init__(self, folder: Path, holder: dict, here: bool) -> None:
        self.folder, self.holder, self.here = folder, holder, here
        self.url = f"http://127.0.0.1:{holder['port']}/" if here and holder.get("port") else None
        super().__init__(self.message())

    def message(self) -> str:
        if self.here:
            where = f": open  {self.url}" if self.url else "."
            return f"A labeler is already running on this computer with the labels folder {self.folder}{where}"
        who = " by ".join(x for x in (self.holder.get("host"), self.holder.get("user")) if x) or "another computer"
        return (f"The labels folder {self.folder} is in use on {who}.\n"
                "  Two labelers cannot work in the same folder at once: one would write over the other's labels.\n"
                "  Wait until the other one is closed (or, if it stopped without closing properly, two minutes) and try again.")  # fmt: skip


class FolderLock:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._file = None
        self._note = folder / ".wml-labeler.json"
        self._stop = threading.Event()

    def _read(self) -> dict:
        try:
            doc = json.loads(self._note.read_text())
            return doc if isinstance(doc, dict) else {}
        except (OSError, ValueError):
            return {}

    def _fresh(self, note: dict) -> bool:
        return abs(time.time() - float(note.get("time") or 0)) < FRESH_S

    def acquire(self, port: int | None = None) -> None:
        """Take the folder, or raise FolderInUse."""
        self.folder.mkdir(parents=True, exist_ok=True)
        host = socket.gethostname()
        f = (self.folder / ".wml-labeler.lock").open("a+b")
        try:
            if sys.platform == "win32":
                import msvcrt

                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except OSError as e:
            if e.errno in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK, errno.EDEADLK):
                f.close()
                note = self._read()
                raise FolderInUse(self.folder, note, note.get("host", host) == host) from None
            locked = False      # a drive that has no locks: the note alone decides
        note = self._read()
        if self._fresh(note) and (note.get("host") != host or not locked):
            f.close()
            raise FolderInUse(self.folder, note, note.get("host") == host)
        self._file = f
        try:
            user = getpass.getuser()
        except Exception:  # noqa: BLE001 -- no user name on this system: the note goes without
            user = ""
        self._mine = {"host": host, "user": user, "pid": os.getpid(), "port": port}
        self._beat()
        threading.Thread(target=self._keep, daemon=True).start()
        atexit.register(self.release)

    def _beat(self) -> None:
        with contextlib.suppress(OSError):
            tmp = self._note.with_name(f"{self._note.name}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps({**self._mine, "time": time.time()}))
            os.replace(tmp, self._note)

    def _keep(self) -> None:
        while not self._stop.wait(BEAT_S):
            self._beat()

    def release(self) -> None:
        if self._file is None:
            return
        self._stop.set()
        if self._read().get("pid") == os.getpid():
            with contextlib.suppress(OSError):
                self._note.unlink()
        with contextlib.suppress(OSError):
            self._file.close()
        self._file = None
