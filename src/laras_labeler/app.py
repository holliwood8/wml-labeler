"""The local web server: projects, videos, behaviours, labels, frames, the CSV export.

laras-labeler's server without its machine learning. What is left is what hand labelling needs:

    /api/projects ...                         list, create, open (behaviours + videos)
    /api/projects/{pid}/videos ...            add by path (the file stays where it is), remove
    /api/projects/{pid}/behaviors ...         add, edit, remove
    /api/projects/{pid}/labels/{vid}          the bouts of a video: read, write, clear a range
    /api/projects/{pid}/frame/{vid}/{i}.jpg   frame i of the original file
    /api/projects/{pid}/labels.csv            every bout of the project, one row each
    /api/browse                               this computer's folders and videos, for "Add videos"

Labels are laras-labeler's: one row per (frame, track, behaviour) in labels/<video>.parquet, value 1
= Happening. Here everything is on track 0 with value 1, and a bout is a run of consecutive frames.
"""

from __future__ import annotations

import csv
import io
import os
import string
import sys
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import __version__
from .config import Settings
from .labels import LabelStore
from .project import VIDEO_EXTS, ProjectStore
from .video import VideoManager

_IMMUTABLE = {"Cache-Control": "private, max-age=86400, immutable"}
_SRC_MISSING = "the video file is not where it was (moved, renamed, or its drive is not connected)"
TRACK = 0        # one lane of labels per behaviour: laras-labeler's track 0
HAPPENING = 1    # laras-labeler's value for "the behaviour is happening"
#: keys the page uses itself, which a behaviour cannot take
RESERVED_KEYS = set(" lL[]")


class NewProject(BaseModel):
    name: str = Field(min_length=1, max_length=80)

    @field_validator("name")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("a project needs a name")
        return v


class NewVideos(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=500)


class BehaviorIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    key: str | None = Field(default=None, max_length=1)

    @field_validator("name")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("a behaviour needs a name")
        return v

    @field_validator("key")
    @classmethod
    def _key(cls, v: str | None) -> str | None:
        if not v or not v.strip():
            return None
        if v in RESERVED_KEYS:
            raise ValueError(f"the key {v!r} is already used by the page (space, l, [ and ] are)")
        return v.lower()


class Span(BaseModel):
    behavior_id: int
    start: int = Field(ge=0)
    end: int = Field(ge=0)   # half-open: the frame after the last


class Lane(BaseModel):
    """One behaviour's bouts on a video, whole: what Undo puts back."""
    behavior_id: int
    bouts: list[list[int]]


def create_app(settings: Settings, store: ProjectStore) -> FastAPI:
    app = FastAPI(title="laras-labeler lite", version=__version__)
    vm = VideoManager(store, settings.frame_cache_size, settings.jpeg_quality)
    labels = LabelStore(store)

    # The page is one file and changes with every update: never let the browser keep an old copy.
    @app.middleware("http")
    async def _no_cache_page(request, call_next):
        response = await call_next(request)
        if not request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    def _proj(pid: str):
        p = store.get(pid)
        if p is None:
            raise HTTPException(404, f"no project {pid!r}")
        return p

    def _video(pid: str, vid: str):
        p = _proj(pid)
        v = p.video(vid)
        if v is None:
            raise HTTPException(404, f"no video {vid!r} in this project")
        return p, v

    def _behavior(p, bid: int) -> dict:
        b = next((x for x in p.behaviors if x["id"] == bid), None)
        if b is None:
            raise HTTPException(404, f"no behaviour {bid}")
        return b

    def _counts(pid: str, vid: str) -> int:
        return sum(len(runs) for runs in labels.get_runs(pid, vid, TRACK).values())

    def _video_out(pid: str, v: dict) -> dict:
        return {**{k: v[k] for k in ("video_id", "video_path", "n_frames", "fps", "width", "height")},
                "name": Path(v["video_path"]).name, "missing": not Path(v["video_path"]).exists(), "exact": v.get("exact", True),
                "bouts": _counts(pid, v["video_id"])}

    # ---- projects ----
    @app.get("/api/info")
    def info():
        return {"version": __version__, "projects_root": str(store.root), "home": str(Path.home())}

    @app.get("/api/projects")
    def list_projects():
        return [{"pid": p.pid, "name": p.name, "videos": len(p.videos)} for p in store.list()]

    @app.post("/api/projects")
    def create_project(body: NewProject):
        if any(p.name.lower() == body.name.lower() for p in store.list()):
            raise HTTPException(409, f"there is already a project named {body.name!r}")
        p = store.create(body.name)
        return {"pid": p.pid, "name": p.name}

    @app.get("/api/projects/{pid}")
    def get_project(pid: str):
        p = _proj(pid)
        # A project carried from another computer points at that computer's paths: look for the
        # files by name where they were found before, so a moved project just opens.
        try:
            for r in p.relink_media().get("relinked", []):
                vm.forget(pid, r["video_id"])
        except Exception:  # noqa: BLE001, S110 -- never let the search stop a project from opening
            pass
        return {"pid": p.pid, "name": p.name, "behaviors": p.behaviors,
                "videos": [_video_out(pid, v) for v in p.videos]}

    @app.post("/api/projects/{pid}/media/relink")
    def relink_media(pid: str, body: dict = Body(...)):  # noqa: B008
        """The videos moved: look under ``root`` for files with the same names and point the project at them."""
        p = _proj(pid)
        root = Path(str(body.get("root") or "").strip()).expanduser()
        if not str(body.get("root") or "").strip() or not root.is_dir():
            raise HTTPException(400, f"not a folder on this computer: {root}")
        r = p.relink_media(root)
        for item in r["relinked"]:
            vm.forget(pid, item["video_id"])
        return {"found": len(r["relinked"]), "still_missing": r["n_missing"]}

    # ---- videos ----
    @app.post("/api/projects/{pid}/videos")
    def add_videos(pid: str, body: NewVideos):
        """Add videos by their path on this computer. They are read where they are, never copied."""
        p = _proj(pid)
        added, skipped = [], []
        for path in body.paths:
            try:
                entry = p.add_video(Path(path).expanduser())
                added.append(_video_out(pid, entry))
            except ValueError as e:
                skipped.append({"path": path, "why": str(e)})
        return {"added": added, "skipped": skipped}

    @app.delete("/api/projects/{pid}/videos/{vid}")
    def remove_video(pid: str, vid: str):
        p, _ = _video(pid, vid)
        p.remove_video(vid)
        vm.forget(pid, vid)
        labels.forget(pid, vid)
        return {"ok": True}

    @app.get("/api/projects/{pid}/frame/{vid}/{idx}.jpg")
    def frame(pid: str, vid: str, idx: int, w: int | None = None):
        _video(pid, vid)
        try:
            data = vm.frame_jpeg(pid, vid, idx, max(160, min(w, 4096)) if w else None)
        except FileNotFoundError:
            raise HTTPException(404, _SRC_MISSING) from None
        except IndexError:
            raise HTTPException(404, f"no frame {idx}") from None
        except Exception as e:  # noqa: BLE001 -- a frame the decoder cannot read
            raise HTTPException(500, f"frame {idx} could not be read: {e}") from None
        return Response(content=data, media_type="image/jpeg", headers=_IMMUTABLE)

    # ---- behaviours ----
    @app.post("/api/projects/{pid}/behaviors")
    def add_behavior(pid: str, body: BehaviorIn):
        p = _proj(pid)
        if any(b["name"].lower() == body.name.lower() for b in p.behaviors):
            raise HTTPException(409, f"there is already a behaviour named {body.name!r}")
        try:
            return p.add_behavior(body.name, body.color, body.key)
        except ValueError:
            raise HTTPException(409, f"the key {body.key!r} is already another behaviour's") from None

    @app.put("/api/projects/{pid}/behaviors/{bid}")
    def edit_behavior(pid: str, bid: int, body: BehaviorIn):
        p = _proj(pid)
        b = _behavior(p, bid)
        if any(x["name"].lower() == body.name.lower() and x["id"] != bid for x in p.behaviors):
            raise HTTPException(409, f"there is already a behaviour named {body.name!r}")
        if body.key and any(x.get("key") == body.key and x["id"] != bid for x in p.behaviors):
            raise HTTPException(409, f"the key {body.key!r} is already another behaviour's")
        if body.color and any((x.get("color") or "").lower() == body.color.lower() and x["id"] != bid for x in p.behaviors):
            raise HTTPException(409, "that colour is already another behaviour's")
        b["name"], b["key"] = body.name, body.key
        if body.color:
            b["color"] = body.color
        p.save()
        return b

    @app.delete("/api/projects/{pid}/behaviors/{bid}")
    def delete_behavior(pid: str, bid: int, force: bool = False):
        """Remove a behaviour. One that has labels is only removed with ``force`` (its labels go with it)."""
        p = _proj(pid)
        _behavior(p, bid)
        n = sum(len(labels.get_runs(pid, v["video_id"], TRACK, bid).get(bid, [])) for v in p.videos)
        if n and not force:
            raise HTTPException(409, f"{n} label{'s' if n != 1 else ''} use this behaviour")
        labels.delete_behavior(pid, bid)
        p.delete_behavior(bid)
        return {"ok": True, "labels_removed": n}

    # ---- labels ----
    def _bouts(pid: str, vid: str) -> dict:
        """{behaviour id: [[start, end), ...]} of the Happening runs, every behaviour of the project present."""
        p = store.get(pid)
        runs = labels.get_runs(pid, vid, TRACK)
        return {str(b["id"]): [[s, e] for s, e, val in runs.get(b["id"], []) if val == HAPPENING] for b in p.behaviors}

    def _check_span(p, v: dict, behavior_id: int, start: int, end: int) -> None:
        _behavior(p, behavior_id)
        if end <= start:
            raise HTTPException(400, "a label ends after it starts")
        if end > v["n_frames"]:
            raise HTTPException(400, f"the video has {v['n_frames']} frames")

    @app.get("/api/projects/{pid}/labels/{vid}")
    def get_labels(pid: str, vid: str):
        _video(pid, vid)
        return _bouts(pid, vid)

    @app.put("/api/projects/{pid}/labels/{vid}")
    def put_labels(pid: str, vid: str, spans: list[Span]):
        """Mark ranges as Happening. A range touching or overlapping a bout of the same behaviour joins it."""
        p, v = _video(pid, vid)
        for s in spans:
            _check_span(p, v, s.behavior_id, s.start, s.end)
        labels.put_spans(pid, vid, [{"behavior_id": s.behavior_id, "track": TRACK, "start": s.start, "end": s.end,
                                     "value": HAPPENING} for s in spans])
        return _bouts(pid, vid)

    @app.delete("/api/projects/{pid}/labels/{vid}")
    def delete_labels(pid: str, vid: str, behavior: int, start: int, end: int):
        """Clear a behaviour's labels on the frames [start, end)."""
        p, _v = _video(pid, vid)
        _behavior(p, behavior)
        labels.delete_range(pid, vid, behavior, TRACK, start, end)
        return _bouts(pid, vid)

    @app.put("/api/projects/{pid}/labels/{vid}/lane")
    def put_lane(pid: str, vid: str, lane: Lane):
        """Replace ALL of one behaviour's bouts on a video (moving a bout's edge, Undo, Redo)."""
        p, v = _video(pid, vid)
        for s, e in lane.bouts:
            _check_span(p, v, lane.behavior_id, s, e)
        labels.delete_range(pid, vid, lane.behavior_id, TRACK, 0, v["n_frames"])
        labels.put_spans(pid, vid, [{"behavior_id": lane.behavior_id, "track": TRACK, "start": s, "end": e,
                                     "value": HAPPENING} for s, e in lane.bouts])
        return _bouts(pid, vid)

    @app.get("/api/projects/{pid}/labels.csv")
    def labels_csv(pid: str):
        """Every label of the project, one row per bout: the video, the behaviour, where it starts and ends
        (frames, half-open, and seconds). laras-labeler's export columns, so its tools read the file."""
        proj = _proj(pid)
        rows = [r for r in labels.export_bouts(pid, positives_only=True) if r["track"] == TRACK + 1]
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=LabelStore.EXPORT_COLS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
        fname = "".join(c if c.isalnum() or c in "-_." else "_" for c in f"{proj.name or pid}-labels.csv")
        return Response(content=buf.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{fname}"', "Cache-Control": "no-cache"})

    # ---- this computer's folders, for the "Add videos" window ----
    def _places() -> list[dict]:
        home = Path.home()
        out = [{"name": "Home", "path": str(home)}]
        for name in ("Desktop", "Documents", "Downloads", "Videos", "Movies"):
            if (home / name).is_dir():
                out.append({"name": name, "path": str(home / name)})
        if sys.platform == "win32":
            out += [{"name": f"{d}:", "path": f"{d}:\\"} for d in string.ascii_uppercase if Path(f"{d}:\\").exists()]
        else:
            for base in ("/Volumes", "/media", "/mnt", f"/media/{os.environ.get('USER', '')}"):
                b = Path(base)
                try:
                    out += [{"name": d.name, "path": str(d)} for d in sorted(b.iterdir()) if d.is_dir() and not d.name.startswith(".")]
                except OSError:
                    pass
        seen, places = set(), []
        for x in out:
            if x["path"] not in seen:
                seen.add(x["path"])
                places.append(x)
        return places

    @app.get("/api/browse")
    def browse(path: str = ""):
        """A folder's sub-folders and videos (never anything else of it), and the usual places to start from."""
        here = Path(path).expanduser() if path.strip() else Path.home()
        if not here.is_dir():
            raise HTTPException(404, f"not a folder on this computer: {here}")
        folders, videos = [], []
        try:
            for e in sorted(here.iterdir(), key=lambda x: x.name.lower()):
                if e.name.startswith((".", "$")):
                    continue
                try:
                    if e.is_dir():
                        folders.append(e.name)
                    elif e.suffix.lower() in VIDEO_EXTS:
                        videos.append({"name": e.name, "path": str(e), "mb": round(e.stat().st_size / 1e6, 1)})
                except OSError:
                    continue
        except PermissionError:
            raise HTTPException(403, f"this folder cannot be opened: {here}") from None
        parent = str(here.parent) if here.parent != here else None
        return {"path": str(here), "parent": parent, "folders": folders, "videos": videos, "places": _places()}

    web = Path(__file__).parent / "web"
    app.mount("/", StaticFiles(directory=str(web), html=True), name="web")
    return app
