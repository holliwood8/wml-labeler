"""On-disk project store.

A project is a directory under the projects root:

    <projects_root>/<pid>/
      ├── project.json        manifest (name, behaviors, videos)
      └── labels/<video_id>.parquet

Videos are referenced by path, never copied. The layout is laras-labeler's, so a project made here
opens in the full laras-labeler too.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import unicodedata
from datetime import UTC, datetime
from pathlib import Path

from .video import frame_size, probe

SCHEMA_VERSION = 1

# What a new project starts with: the behaviours of the walkway study, each with its number key.
# They are only a start: the page's "Edit behaviours" adds, renames, recolours and removes them.
DEFAULT_BEHAVIORS = [
    ("walking", "#2a78d6"), ("standing", "#7f8c9a"), ("sitting", "#8e6bbf"), ("reaching", "#e0a32e"),
    ("grasping", "#d1342f"), ("hand flapping", "#2fa37a"), ("rocking", "#d66aa8"), ("other", "#a0835a"),
]
VIDEO_EXTS = {".mp4", ".avi", ".mov", ".mkv", ".mpg", ".mpeg", ".webm", ".wmv", ".m4v"}

# a behaviour added without a colour takes the first of these not in use
_PALETTE = ["#e8a33d", "#7fb069", "#b07cc6", "#5fb0a8", "#d4c256",
            "#c98a5e", "#8fd0c4", "#a0d468", "#c9a0dc", "#b8a88a"]
# hue bands (degrees) kept free for the Happening blue / Not-happening red when generating past the palette
_RESERVED_HUES = [(195, 235), (340, 360), (0, 15)]


def _generated_colors():
    """Endless sequence of distinct colors after the palette runs out: golden-angle hue steps at the
    palette's muted saturation/lightness, skipping the reserved hue bands. Deterministic."""
    import colorsys
    i = 0
    while True:
        hue = (20 + i * 137.508) % 360
        # alternate lightness so neighbors in the sequence differ in more than hue
        light = (0.62, 0.52, 0.72)[(i // 3) % 3]
        i += 1
        if any(lo <= hue < hi for lo, hi in _RESERVED_HUES):
            continue
        r, g, b = colorsys.hls_to_rgb(hue / 360, light, 0.45)
        yield f"#{round(r * 255):02x}{round(g * 255):02x}{round(b * 255):02x}"


def pick_color(used) -> str:
    """First palette color not in `used`, else the first unused generated one. Case-insensitive."""
    used = {c.lower() for c in used if c}
    for c in _PALETTE:
        if c not in used:
            return c
    return next(c for c in _generated_colors() if c not in used)


def slugify(s: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9._-]+", "-", s.strip()).strip("-._").lower()
    return s or "item"


def code_of(name: str, taken: set[str] = frozenset()) -> str:
    """A behaviour's fixed text id from the name it was created with: lowercase letters, digits and
    hyphens (``Hand flapping`` -> ``hand-flapping``), as Wilson Motor Lab writes its behaviours' ids, and
    not one of ``taken``."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    base = re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-") or "behaviour"
    code, i = base, 2
    while code in taken:
        code, i = f"{base}-{i}", i + 1
    return code


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# Requests and background jobs (ROI lookups, feature pre-warm) save the same project at the same time.
# Two plain write_text calls on one file interleave into a torn file -- a shorter write over a longer
# one leaves the longer one's tail -- and project.json stops parsing, so the project won't open. Each
# save writes a temp file beside the target and renames it over (atomic on POSIX and Windows), and
# the lock keeps saves in order so the last one written is the newest state.
_SAVE_LOCK = threading.Lock()


def tmp_beside(path: Path) -> Path:
    """A scratch file next to ``path`` (same drive, so renaming it over ``path`` is one step)."""
    return path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")


def replace_atomic(tmp: Path, path: Path, attempts: int = 10) -> None:
    """Put ``tmp`` in the place of ``path`` in one step: a reader sees the old file or the new, never half."""
    for attempt in range(attempts):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:   # Windows: a reader holds the target open for a moment
            if attempt == attempts - 1:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(0.05)


def write_json_atomic(path: Path, obj) -> None:
    tmp = tmp_beside(path)
    with _SAVE_LOCK:
        tmp.write_text(json.dumps(obj, indent=2))
        replace_atomic(tmp, path)


class Project:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.manifest: dict = json.loads((path / "project.json").read_text())
        changed = self._dedupe_colors()   # projects from before colors were kept unique
        if self._give_codes() or changed:
            self.save()

    # --- identity ---
    @property
    def pid(self) -> str:
        return self.path.name

    @property
    def name(self) -> str:
        return self.manifest.get("name", self.pid)

    @property
    def behaviors(self) -> list[dict]:
        return self.manifest.setdefault("behaviors", [])

    @property
    def videos(self) -> list[dict]:
        return self.manifest.setdefault("videos", [])

    def video(self, video_id: str) -> dict | None:
        return next((v for v in self.videos if v["video_id"] == video_id), None)

    def save(self) -> None:
        write_json_atomic(self.path / "project.json", self.manifest)

    # --- videos ---
    def add_video(self, video_path: str | Path, video_id: str | None = None, extra: dict | None = None) -> dict:
        """Add one video. ``video_id`` and ``extra`` come with a video added as part of a folder: an id
        made from where it is in the folder, and what it is (``fields``, ``rel``, ``source_root``)."""
        video_path = str(Path(video_path))
        if any(v["video_path"] == video_path for v in self.videos):
            raise ValueError("video already added")
        if not Path(video_path).is_file():
            raise ValueError(f"no such file: {video_path}")
        stem = video_id or slugify(Path(video_path).stem)
        existing = {v["video_id"] for v in self.videos}
        vid, i = stem, 2
        while vid in existing:
            vid, i = f"{stem}-{i}", i + 1
        try:
            info = probe(video_path)
        except Exception as e:  # noqa: BLE001 -- not a video, or one the reader cannot open
            raise ValueError(f"{Path(video_path).name} could not be read as a video ({e})") from None
        entry = {
            "video_id": vid,
            "video_path": video_path,
            "slp_path": None,       # laras-labeler's field for the pose file: never set here
            "n_frames": info["n_frames"],
            "fps": info["fps"],
            "width": info["width"],
            "height": info["height"],
            "has_poses": False,
            "exact": info["exact"],  # False: the file cannot be jumped in, and is read from its beginning
            "size_bytes": Path(video_path).stat().st_size,   # with the four above: which file the labels were made on
            **(extra or {}),
        }
        self.videos.append(entry)
        self.save()
        return entry

    # --- media relocation -------------------------------------------------------------------
    # A project references its video/.slp by absolute path and never copies them (see the module
    # docstring). That is right for a 40GB share, and wrong the moment the project moves: carry a
    # project to another machine — a different OS, a different mount point, a colleague's laptop —
    # and every one of those paths is a dead absolute path from someone else's filesystem. The
    # labels, features and models are all still perfectly good; only the pointer to the pixels is
    # stale. So the fix is to re-point, not to re-import: match the files by name under a root the
    # user names, and rewrite the manifest.
    MEDIA_KEYS = ("video_path",)
    _MEDIA_EXTS = VIDEO_EXTS
    _SCAN_LIMIT = 300_000   # files; a lab share can be enormous and we must not hang on it
    _SCAN_DEPTH = 8

    @property
    def media_roots(self) -> list[str]:
        """Folders to search for a clip's files, newest first. Persisted, so a project only has to be
        pointed at its media once per machine."""
        return self.manifest.setdefault("media_roots", [])

    def media_status(self) -> dict:
        """Which clips can find their files on THIS machine and which cannot."""
        missing = []
        for v in self.videos:
            gone = sorted({Path(v[k]).name for k in self.MEDIA_KEYS
                           if v.get(k) and not Path(v[k]).exists()})
            if gone:
                missing.append({"video_id": v["video_id"], "files": gone})
        return {"total": len(self.videos), "missing": missing,
                "n_missing": len(missing), "media_roots": list(self.media_roots)}

    def _index_media(self, root: Path) -> dict[str, list[Path]]:
        """basename -> every media-ish file of that name under `root`, shallow ones first."""
        found: dict[str, list[Path]] = {}
        n = 0
        stack = [(root, 0)]
        while stack:
            d, depth = stack.pop(0)
            try:
                entries = list(d.iterdir())
            except OSError:
                continue
            for e in entries:
                if n >= self._SCAN_LIMIT:
                    return found
                try:
                    if e.is_dir():
                        if depth < self._SCAN_DEPTH and not e.name.startswith("."):
                            stack.append((e, depth + 1))
                        continue
                except OSError:
                    continue
                if e.suffix.lower() in self._MEDIA_EXTS:
                    n += 1
                    found.setdefault(e.name.lower(), []).append(e)   # case-insensitive: SMB/exFAT shares are
        return found

    @staticmethod
    def _folders(path: str) -> list[str]:
        """The folder names of a path from this or any other system, nearest first."""
        return [x.lower() for x in re.split(r"[\\/]+", path) if x][-2::-1]

    def _pick(self, video: dict, candidates: list[Path], taken: set[str], shared_name: bool) -> Path | None:
        """The file a missing video now is, among the files of its name, or None when that cannot be told.

        Two videos can have the same file name (``patient01/walk.mp4``, ``patient02/walk.mp4``), so the
        name alone is not enough: the folders above the file are compared with those it had, nearest
        first. A file another video already points at is never given to a second one, a tie is left
        alone, and the picture must be the size the video had."""
        was = self._folders(video["video_path"])

        def alike(c: Path) -> int:
            n = 0
            for a, b in zip(was, self._folders(str(c)), strict=False):
                if a != b:
                    break
                n += 1
            return n

        scored = sorted(((alike(c), c) for c in candidates if str(c) not in taken), key=lambda x: -x[0])
        if not scored or (len(scored) > 1 and scored[0][0] == scored[1][0]):
            return None
        score, best = scored[0]
        if shared_name and score == 0:      # nothing but the name says which of the videos this file is
            return None
        try:
            size = frame_size(str(best))
        except Exception:  # noqa: BLE001 -- not readable: not the video
            return None
        if video.get("width") and size != (video["width"], video["height"]):
            return None
        return best

    def relink_media(self, root: str | Path | None = None) -> dict:
        """Re-point clips whose files are missing at copies found under `root` (and under any root
        already remembered, plus this project's own media/ dir).

        Matching is by file name, then by the folders the file is in (see ``_pick``): a video is only
        re-pointed when one file is clearly it. A path that still resolves is left alone, so this is
        safe to call on every project open and safe to re-run.
        """
        roots: list[Path] = []
        if root:
            roots.append(Path(root).expanduser())
        roots.append(self.path / "media")
        roots += [Path(r) for r in self.media_roots]
        seen, ordered = set(), []
        for r in roots:
            rs = str(r)
            if rs not in seen and r.is_dir():
                seen.add(rs)
                ordered.append(r)

        before = self.media_status()
        if not before["missing"]:
            # nothing to do, but still remember an explicitly-given root for next time
            if root and Path(root).expanduser().is_dir():
                self._remember_root(root)
                self.save()
            return {**before, "relinked": [], "still_missing": [], "searched": [str(r) for r in ordered]}

        index: dict[str, list[Path]] = {}
        for r in ordered:
            for name, found in self._index_media(r).items():
                index.setdefault(name, [])
                index[name] += [f for f in found if f not in index[name]]

        base = lambda path: re.split(r"[\\/]+", path)[-1].lower()
        gone = [v for v in self.videos if v.get("video_path") and not Path(v["video_path"]).exists()]
        claims: dict[str, int] = {}
        for v in gone:
            claims[base(v["video_path"])] = claims.get(base(v["video_path"]), 0) + 1
        taken = {v["video_path"] for v in self.videos if v not in gone}
        relinked, hit_root = [], False
        # A video added as part of a folder knows where it was inside it: if the folder shown now (or a
        # folder inside it of the old one's name) has a file at that same place, that is the video.
        for v in list(gone) if root else []:
            was = Path(v.get("source_root") or "x").name
            for top in (Path(root).expanduser(), Path(root).expanduser() / was):
                hit = top / v["rel"] if v.get("rel") else None
                if hit is not None and hit.is_file() and str(hit) not in taken:
                    v["video_path"], v["source_root"] = str(hit), str(top)
                    taken.add(str(hit))
                    gone.remove(v)
                    hit_root = True
                    relinked.append({"video_id": v["video_id"], "video_path": str(hit)})
                    break
        for v in gone:
            name = base(v["video_path"])
            hit = self._pick(v, index.get(name, []), taken, claims[name] > 1)
            if hit is not None:
                v["video_path"] = str(hit)
                taken.add(str(hit))
                hit_root = True
                relinked.append({"video_id": v["video_id"], "video_path": str(hit)})

        if root and hit_root:
            self._remember_root(root)
        if relinked or (root and hit_root):
            self.save()
        after = self.media_status()
        return {**after, "relinked": relinked, "still_missing": after["missing"],
                "searched": [str(r) for r in ordered]}

    def _remember_root(self, root: str | Path) -> None:
        r = str(Path(root).expanduser())
        roots = self.media_roots
        if r in roots:
            roots.remove(r)
        roots.insert(0, r)
        del roots[8:]

    def remove_video(self, video_id: str) -> bool:
        """Drop a video from the project, with its labels. The video file is never touched, wherever it is."""
        v = self.video(video_id)
        if v is None:
            return False
        self.manifest["videos"] = [x for x in self.videos if x["video_id"] != video_id]
        self.save()
        lab = self.path / "labels" / f"{video_id}.parquet"
        if lab.is_file():
            lab.unlink()
        return True

    # --- behaviors (stable id; labels keyed by id survive rename/recolor) ---
    # A behaviour is a number (``id``, what the label files hold) and a text id (``code``). Both are
    # given once, when it is made, and are never changed and never given to another behaviour, not
    # after a rename and not after it is removed: a number or a code read in an old export always
    # means the behaviour it meant then. Only ``name``, ``color`` and ``key`` can be edited.
    def _next_behavior_id(self) -> int:
        return max(max((b["id"] for b in self.behaviors), default=-1) + 1, int(self.manifest.get("next_behavior_id", 0)))

    def _codes_used(self) -> set[str]:
        return {b["code"] for b in self.behaviors if b.get("code")} | set(self.manifest.get("retired_codes", []))

    def _give_codes(self) -> bool:
        """Projects from before behaviours had a code: each takes it from its name now. True if any did."""
        changed = False
        for b in self.behaviors:
            if not b.get("code"):
                b["code"] = code_of(str(b.get("name", "")), self._codes_used())
                changed = True
        nxt = max((b["id"] for b in self.behaviors), default=-1) + 1
        if int(self.manifest.get("next_behavior_id", 0)) < nxt:
            self.manifest["next_behavior_id"] = nxt
            changed = True
        return changed

    def _colors_in_use(self, except_bid: int | None = None) -> set[str]:
        return {b["color"].lower() for b in self.behaviors if b.get("color") and b["id"] != except_bid}

    def _dedupe_colors(self) -> bool:
        """Give every behavior after the first holder of a color a fresh one. True if anything changed."""
        seen: set[str] = set()
        changed = False
        for b in self.behaviors:
            c = (b.get("color") or "").lower()
            if not c or c in seen:
                b["color"] = pick_color(seen | self._colors_in_use())
                changed = True
            seen.add(b["color"].lower())
        return changed

    def add_behavior(self, name: str, color: str | None = None, key: str | None = None) -> dict:
        if key and any(b.get("key") == key for b in self.behaviors):
            raise ValueError("duplicate hotkey")
        used = self._colors_in_use()
        b = {
            "id": self._next_behavior_id(),
            "code": code_of(name, self._codes_used()),
            "name": name,
            # colors never repeat within a project: a requested color that is taken (e.g. an import) is replaced
            "color": color if color and color.lower() not in used else pick_color(used),
            "key": key,
        }
        self.behaviors.append(b)
        self.manifest["next_behavior_id"] = b["id"] + 1
        self.save()
        return b

    def update_behavior(self, bid: int, **fields) -> dict:
        b = next((x for x in self.behaviors if x["id"] == bid), None)
        if b is None:
            raise KeyError(bid)
        key = fields.get("key")
        if key and any(x.get("key") == key and x["id"] != bid for x in self.behaviors):
            raise ValueError("duplicate hotkey")
        color = fields.get("color")
        if color and color.lower() in self._colors_in_use(except_bid=bid):
            raise ValueError("color already used by another behavior")
        for k, v in fields.items():
            if v is not None and k not in ("id", "code"):
                b[k] = v
        self.save()
        return b

    def delete_behavior(self, bid: int) -> None:
        gone = [b for b in self.behaviors if b["id"] == bid]
        self.manifest["retired_codes"] = sorted(set(self.manifest.get("retired_codes", [])) | {b["code"] for b in gone if b.get("code")})
        self.manifest["next_behavior_id"] = self._next_behavior_id()   # its number is not given again either
        self.behaviors[:] = [b for b in self.behaviors if b["id"] != bid]
        self.save()


class ProjectStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self._cache: dict[str, Project] = {}
        for d in sorted(root.iterdir()):
            if (d / "project.json").exists():
                self._cache[d.name] = Project(d)

    def _rescan(self) -> None:
        """Pick up project folders that appeared since startup. Dropping a project folder into the
        projects root is how a project moves between machines, and having to restart the server
        before the app would admit it existed made that look like it had not worked."""
        try:
            entries = sorted(self.root.iterdir())
        except OSError:
            return
        for d in entries:
            if d.name in self._cache:
                continue
            try:
                if (d / "project.json").exists():
                    self._cache[d.name] = Project(d)
            except (OSError, ValueError):
                continue        # a half-copied folder: ignore it now, pick it up next time

    def list(self) -> list[Project]:
        self._rescan()
        return list(self._cache.values())

    def get(self, pid: str) -> Project | None:
        p = self._cache.get(pid)
        if p is None:
            self._rescan()
            p = self._cache.get(pid)
        return p

    def create(self, name: str, pid: str | None = None) -> Project:
        base = pid or slugify(name)
        pid, i = base, 2
        while pid in self._cache or (self.root / pid).exists():
            pid, i = f"{base}-{i}", i + 1
        path = self.root / pid
        (path / "labels").mkdir(parents=True)
        manifest = {
            "schema_version": SCHEMA_VERSION,
            "name": name,
            "created": _now(),
            "behaviors": [{"id": i, "name": n, "color": c, "key": str(i + 1)} for i, (n, c) in enumerate(DEFAULT_BEHAVIORS)],
            "videos": [],
        }
        write_json_atomic(path / "project.json", manifest)
        proj = Project(path)
        self._cache[pid] = proj
        return proj
