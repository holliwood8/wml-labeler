"""VideoManager: exact frames from the original video file, as JPEG.

Frames are read with OpenCV straight from the file the project points at (.avi, .mp4, .mov, .mkv,
.wmv ...): nothing is converted, and frame ``i`` is always the file's frame ``i``. The browser
plays by asking for the frames ahead of the playhead.

OpenCV is the reader because it is the one that was exact on every format tried (PyAV came back one
frame early on H.264 in .avi; starting an ffmpeg program per frame takes a third of a second).
``probe`` still checks each video when it is added: a frame reached by jumping must be the frame
reached by reading from the start.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from pathlib import Path

import cv2
import numpy as np

#: how far into a video ``probe`` checks, against reading from the start, that jumping lands on the right frame
PROBE_AT = (1, 17, 40, 150, 333, 599)
#: reading back from frame i in a file that cannot be jumped in, the frames before i are kept too
RUN_BACK = 40
#: an asked-for frame this close ahead of the reader is reached by reading on, keeping the frames between
READ_ON = 32


class OpenVideo:
    """One opened video. A decoder is not safe to read from two requests at once: ``frame`` takes a lock.

    ``exact`` is what ``probe`` found: True, jumping to a frame gives that frame. False (MPEG program
    streams, some damaged files), it does not, so a frame is only ever reached by reading on from the
    one before, starting again at the beginning to go back: slower, and always the right frame."""

    def __init__(self, video_path: str, exact: bool = True) -> None:
        if not Path(video_path).exists():
            raise FileNotFoundError(video_path)
        self.path = str(video_path)
        self.exact = exact
        self.cap = cv2.VideoCapture(self.path)
        if not self.cap.isOpened():
            raise ValueError("it is not a video this program can read")
        self.n_frames = int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT))
        self.fps = float(self.cap.get(cv2.CAP_PROP_FPS) or 0) or 30.0
        self.width = int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        self.height = int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        self._next = 0          # the frame the next plain read() returns
        self._lock = threading.Lock()
        self.one_at_a_time = threading.Lock()   # VideoManager: one run of reads at a time when not exact

    def _go(self, idx: int) -> None:
        """Make frame ``idx`` the one the next read() returns."""
        if idx == self._next:
            return
        if self.exact:
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            return
        if self._next < 0 or idx < self._next:      # back: from the beginning again
            self.cap.release()
            self.cap = cv2.VideoCapture(self.path)
            self._next = 0
        while self._next < idx:
            if not self.cap.grab():
                self._next = -1
                raise IndexError(idx)
            self._next += 1

    def _read(self, idx: int) -> np.ndarray:
        self._go(idx)
        ok, img = self.cap.read()
        self._next = idx + 1 if ok else -1
        if not ok or img is None:
            raise IndexError(idx)
        return img

    def frame(self, idx: int) -> np.ndarray:
        """Frame ``idx`` as BGR. Reading on from the last frame is a plain read; anything else jumps."""
        with self._lock:
            return self._read(idx)

    def stamp(self) -> float:
        """The file's own time, in ms, of the frame just read."""
        return float(self.cap.get(cv2.CAP_PROP_POS_MSEC))

    def behind(self, idx: int) -> bool:
        """Would reaching ``idx`` mean starting from the beginning again?"""
        return not self.exact and (self._next < 0 or idx < self._next)

    def just_before(self, idx: int) -> int:
        """Where to start reading to reach ``idx``: the reader's own place when ``idx`` is a little
        ahead of it (so the frames between are read on, not jumped over), else ``idx`` itself."""
        return self._next if 0 <= self._next < idx <= self._next + READ_ON else idx

    def run(self, start: int, end: int, each) -> None:
        """Frames ``start`` to ``end`` (included), read in one go: ``each(i, picture)`` for every one."""
        with self._lock:
            for i in range(start, end + 1):
                each(i, self._read(i))

    def close(self) -> None:
        with self._lock:
            self.cap.release()


def frame_size(video_path: str) -> tuple[int, int]:
    """(width, height) of a video's picture, without reading a frame."""
    v = OpenVideo(video_path)
    try:
        return v.width, v.height
    finally:
        v.close()


def probe(video_path: str) -> dict:
    """What a video is (frames, rate, size), checked: the count is one that can be read to its end, and
    ``exact`` says whether jumping to a frame gives the same picture as reading up to it."""
    v = OpenVideo(video_path)
    try:
        n = v.n_frames
        try:  # a container can announce more frames than it holds: the last one must be readable
            if n <= 0:
                raise IndexError(0)
            v.frame(n - 1)
        except IndexError:
            n = _count(video_path)
        if n <= 0:
            raise ValueError("it has no frames")
        exact = _jumps_exactly(video_path, v, n)
        if not exact:           # such a file's own count is a guess from its length: count what can be read
            n = _count(video_path)
        return {"n_frames": n, "fps": v.fps, "width": v.width, "height": v.height, "exact": exact}
    finally:
        v.close()


def _jumps_exactly(video_path: str, v: OpenVideo, n: int) -> bool:
    """Does jumping to a frame give that frame? Two checks, on the picture and on the file's own time of it
    (the time still tells frames apart when nothing moves in the picture):

    - near the start, a frame jumped to against the same frame read up to from the beginning;
    - further in, where reading from the beginning would take too long, a frame jumped to against the
      same frame reached by jumping a little before it and reading on. A jump that lands wrong lands
      differently from different places."""
    half = 500.0 / v.fps
    seq = cv2.VideoCapture(video_path)
    try:
        at, wanted = 0, {i for i in PROBE_AT if i < n}
        while wanted and at <= max(wanted):
            ok, img = seq.read()
            if not ok:
                return False
            if at in wanted:
                t = float(seq.get(cv2.CAP_PROP_POS_MSEC))
                if not _same(img, v.frame(at)) or abs(v.stamp() - t) > half:
                    return False
            at += 1
    finally:
        seq.release()
    for k in sorted({n // 4, n // 2, 3 * n // 4, n - 3}):
        if k <= max(PROBE_AT) or k >= n:
            continue
        try:
            direct = v.frame(k)
            t = v.stamp()
            v.frame(k - 9)
            for i in range(k - 8, k):
                v.frame(i)
            if not _same(direct, v.frame(k)) or abs(v.stamp() - t) > half:
                return False
        except IndexError:
            return False
    return True


def _same(a: np.ndarray, b: np.ndarray) -> bool:
    return a.shape == b.shape and float(np.abs(a.astype(np.int16) - b.astype(np.int16)).mean()) < 1.0


def _count(video_path: str) -> int:
    """The frames a file really holds, by going through it (only when its own count cannot be trusted)."""
    cap, n = cv2.VideoCapture(video_path), 0
    try:
        while cap.grab():
            n += 1
    finally:
        cap.release()
    return n


def encode_jpeg(img: np.ndarray, quality: int = 85, max_width: int | None = None) -> bytes:
    if max_width and img.shape[1] > max_width:
        img = cv2.resize(img, (max_width, round(img.shape[0] * max_width / img.shape[1])), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise ValueError("the frame could not be turned into a picture")
    return buf.tobytes()


class VideoManager:
    def __init__(self, store, frame_cache_size: int = 600, jpeg_quality: int = 85) -> None:
        self.store = store  # ProjectStore
        self._open: dict[tuple[str, str], OpenVideo] = {}
        self._frames: OrderedDict[tuple, bytes] = OrderedDict()
        self._cap = frame_cache_size
        self._quality = jpeg_quality
        self._lock = threading.Lock()

    def _entry(self, pid: str, vid: str) -> dict:
        proj = self.store.get(pid)
        entry = proj.video(vid) if proj else None
        if entry is None:
            raise KeyError(f"{pid}/{vid}")
        return entry

    def _get(self, pid: str, vid: str) -> OpenVideo:
        key = (pid, vid)
        with self._lock:
            ov = self._open.get(key)
            if ov is None:
                entry = self._entry(pid, vid)
                ov = self._open[key] = OpenVideo(entry["video_path"], entry.get("exact", True))
        return ov

    def forget(self, pid: str, vid: str) -> None:
        """Drop the opened file and its cached frames (the video was removed, or its file moved)."""
        with self._lock:
            ov = self._open.pop((pid, vid), None)
            for k in [k for k in self._frames if k[0] == pid and k[1] == vid]:
                del self._frames[k]
        if ov is not None:
            ov.close()

    def frame_jpeg(self, pid: str, vid: str, idx: int, max_width: int | None = None) -> bytes:
        key = (pid, vid, idx, max_width)
        with self._lock:
            hit = self._frames.get(key)
            if hit is not None:
                self._frames.move_to_end(key)
                return hit
        if idx < 0 or idx >= self._entry(pid, vid)["n_frames"]:
            raise IndexError(idx)
        ov = self._get(pid, vid)
        # The page asks for many frames at once, one request each, and they do not arrive in order.
        # Served as they come, every request that is not the reader's next frame is a jump in the file
        # (back to a keyframe, then decoding forward): several times slower than reading on, and too
        # slow to play on a modest computer. So one read at a time per video, and a read keeps every
        # frame it passes: the requests for those find them here.
        with ov.one_at_a_time:
            with self._lock:
                hit = self._frames.get(key)
            if hit is not None:
                return hit
            got = {}
            if ov.exact:
                start = ov.just_before(idx)
            else:   # cannot be jumped in: read from its beginning to go back, keeping the frames leading up
                start = max(0, idx - RUN_BACK) if ov.behind(idx) else idx
            ov.run(start, idx, lambda i, img: got.__setitem__(i, encode_jpeg(img, self._quality, max_width)))
        with self._lock:
            for i, data in got.items():
                self._frames[(pid, vid, i, max_width)] = data
                self._frames.move_to_end((pid, vid, i, max_width))
            while len(self._frames) > self._cap:
                self._frames.popitem(last=False)
        return got[idx]
