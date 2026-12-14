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

#: how far into a video ``probe`` checks that jumping lands on the right frame
PROBE_AT = (1, 17, 40)


class OpenVideo:
    """One opened video. A decoder is not safe to read from two requests at once: ``frame`` takes a lock."""

    def __init__(self, video_path: str) -> None:
        if not Path(video_path).exists():
            raise FileNotFoundError(video_path)
        self.path = str(video_path)
        self.cap = cv2.VideoCapture(self.path)
        if not self.cap.isOpened():
            raise ValueError("it is not a video this program can read")
        self.n_frames = int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT))
        self.fps = float(self.cap.get(cv2.CAP_PROP_FPS) or 0) or 30.0
        self.width = int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        self.height = int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        self._next = 0          # the frame the next plain read() returns
        self._lock = threading.Lock()

    def frame(self, idx: int) -> np.ndarray:
        """Frame ``idx`` as BGR. Reading on from the last frame is a plain read; anything else jumps."""
        with self._lock:
            if idx != self._next:
                self.cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, img = self.cap.read()
            self._next = idx + 1 if ok else -1
            if not ok or img is None:
                raise IndexError(idx)
            return img

    def close(self) -> None:
        with self._lock:
            self.cap.release()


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
        exact = True
        seq = cv2.VideoCapture(video_path)
        try:
            at, wanted = 0, {i for i in PROBE_AT if i < n}
            while wanted and at <= max(wanted):
                ok, img = seq.read()
                if not ok:
                    break
                if at in wanted and not _same(img, v.frame(at)):
                    exact = False
                at += 1
        finally:
            seq.release()
        return {"n_frames": n, "fps": v.fps, "width": v.width, "height": v.height, "exact": exact}
    finally:
        v.close()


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
                ov = self._open[key] = OpenVideo(self._entry(pid, vid)["video_path"])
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
        data = encode_jpeg(self._get(pid, vid).frame(idx), self._quality, max_width)
        with self._lock:
            self._frames[key] = data
            self._frames.move_to_end(key)
            while len(self._frames) > self._cap:
                self._frames.popitem(last=False)
        return data
