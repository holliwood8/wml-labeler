"""The local web server: projects, videos, behaviours, labels, frames, the CSV export.

laras-labeler's server without its machine learning. What is left is what hand labelling needs:

    /api/projects ...                         list, create, open (behaviours + videos)
    /api/projects/{pid}/videos ...            add by path (the file stays where it is), remove
    /api/projects/{pid}/behaviors ...         add, edit, remove
    /api/projects/{pid}/labels/{vid}          the bouts of a video: read, write, clear a range
    /api/projects/{pid}/frame/{vid}/{i}.jpg   frame i of the original file
    /api/projects/{pid}/labels.csv, .xlsx     every bout of the project, one row each
    /api/update                               is there a newer version; get it
    /api/browse                               this computer's folders and videos, for "Add videos"

Labels are laras-labeler's: one row per (frame, track, behaviour) in labels/<video>.parquet, value 1
= Happening. Here everything is on track 0 with value 1, and a bout is a run of consecutive frames.
"""

from __future__ import annotations

import contextlib
import csv
import io
import os
import string
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import quote

from fastapi import Body, FastAPI, HTTPException, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import __version__, folders, update
from .config import Settings
from .labels import LabelStore
from .project import VIDEO_EXTS, ProjectStore, tmp_beside
from .video import VideoManager

_IMMUTABLE = {"Cache-Control": "private, max-age=86400, immutable"}
_SRC_MISSING = "the video file is not where it was (moved, renamed, or its drive is not connected)"
TRACK = 0        # one lane of labels per behaviour: laras-labeler's track 0
HAPPENING = 1    # laras-labeler's value for "the behaviour is happening"
#: keys the page uses itself, which a behaviour cannot take
RESERVED_KEYS = set(" lL[]")
#: the export's columns: laras-labeler's, then the folder the video is in (two videos can share a file name),
#: and what the video is, when it was added as part of a folder: participant, session, trial, view, group
#: which file the labels were made on: its frames, frame rate, picture and size. Whoever reads the labels
#: later can check theirs is the same file, so that a frame number means the same picture.
FINGERPRINT = ["video_frames", "video_fps", "video_width", "video_height", "video_bytes"]
COLUMNS = [*LabelStore.EXPORT_COLS, "behavior_code", "video_folder", *folders.FIELDS, *FINGERPRINT]
#: one row per video of the project, also one with no label: finished "yes" with 0 labels means it was
#: watched and nothing was there
VIDEO_COLUMNS = ["video_id", "video", "video_folder", *folders.FIELDS, *FINGERPRINT, "labels", "finished"]
#: the copies of the labels the labeler keeps up to date in each project's folder
SAVED_COPY = "labels.csv"
SAVED_VIDEOS = "videos.csv"
#: the folder "Save a copy beside the videos" makes in the videos' own folder
BESIDE = "wml-labels"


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


class Folder(BaseModel):
    """A folder to look into, with the person's corrections of what its levels are (None: propose)."""
    path: str = Field(min_length=1)
    root_role: str | None = ""
    roles: list[str] | None = None
    from_names: bool = True


class Finished(BaseModel):
    finished: bool


class Confirm(BaseModel):
    """A request that changes this computer says so in JSON, which another web site's page cannot send here."""
    confirm: bool


class Lane(BaseModel):
    """One behaviour's bouts on a video, whole: what Undo puts back."""
    behavior_id: int
    bouts: list[list[int]]


def create_app(settings: Settings, store: ProjectStore) -> FastAPI:
    app = FastAPI(title="wml-labeler", version=__version__)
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
                "fields": v.get("fields") or {}, "rel": v.get("rel"), "finished": bool(v.get("finished")),
                "bouts": _counts(pid, v["video_id"])}

    # ---- projects ----
    @app.get("/api/info")
    def info():
        return {"version": __version__, "commit": update.installed()["commit"], "projects_root": str(store.root),
                "home": str(Path.home()), "saved_copy": SAVED_COPY}

    @app.post("/api/open-folder")
    def open_folder(body: Confirm, pid: str = ""):
        """Show the labels folder (or one project's) in the system's file window."""
        folder = _proj(pid).path if pid else store.root
        if not body.confirm:
            raise HTTPException(400, "not confirmed")
        try:
            if sys.platform == "win32":
                os.startfile(str(folder))
            else:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(folder)],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # fmt: skip
        except OSError as e:
            raise HTTPException(500, f"the folder could not be opened ({e}); it is {folder}") from None
        return {"ok": True, "folder": str(folder)}

    # ---- updating ----
    @app.get("/api/update")
    def update_status(fresh: bool = False):
        """This version and whether there is a newer one. ``fresh`` asks the repository now."""
        return {**update.status(fresh=fresh, ask=settings.update_check), "version": __version__,
                "log": update.log_tail(store.root)}

    @app.post("/api/update")
    def update_now(body: Confirm):
        """Get the newer version: a script upgrades the labeler once it has stopped, and starts it again."""
        stop = getattr(app.state, "stop", None)
        if not body.confirm or stop is None:
            raise HTTPException(400, "the labeler cannot be updated from here")
        st = update.status(ask=False)
        if not st["can_update"]:
            raise HTTPException(400, st["why"] or "the labeler cannot update itself here")
        try:
            update.start(store.root, settings.port)
        except (OSError, RuntimeError) as e:
            raise HTTPException(500, f"the update could not start: {e}") from None
        threading.Timer(0.5, stop).start()     # after this answer has left
        return {"ok": True, "was": st["commit"]}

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
        _keep_copy(pid)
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

    def _scan(body: Folder) -> dict:
        root = Path(body.path).expanduser()
        if not root.is_dir():
            raise HTTPException(400, f"not a folder on this computer: {root}")
        try:
            return folders.scan(root, body.root_role, body.roles, body.from_names)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None

    @app.post("/api/scan")
    def scan_folder(body: Folder):
        """What a folder holds and what it seems to be (one trial, one participant, a whole study), before
        anything is added. Asked again with corrections, it answers with them applied."""
        return _scan(body)

    @app.post("/api/projects/{pid}/folders")
    def add_folder(pid: str, body: Folder):
        """Add every video of a folder, each with what it is. A video already in the project is left as
        it is, so adding the same folder again later only adds what is new in it."""
        p = _proj(pid)
        found = _scan(body)
        have = {v["video_path"] for v in p.videos}
        added, skipped, already = [], [], 0
        for v in found["videos"]:
            if v["path"] in have:
                already += 1
                continue
            try:
                entry = p.add_video(v["path"], v["video_id"], {"fields": v["fields"], "rel": v["rel"], "source_root": found["root"]})
                added.append(_video_out(pid, entry))
            except ValueError as e:
                skipped.append({"path": v["path"], "why": str(e)})
        return {"added": added, "skipped": skipped, "already": already}

    @app.put("/api/projects/{pid}/videos/{vid}/finished")
    def set_finished(pid: str, vid: str, body: Finished):
        """Mark a video as labelled to the end (or not yet). With no label, that says nothing was there."""
        p, v = _video(pid, vid)
        v["finished"] = body.finished
        p.save()
        _keep_copy(pid)
        return _video_out(pid, v)

    @app.delete("/api/projects/{pid}/videos/{vid}")
    def remove_video(pid: str, vid: str):
        p, _ = _video(pid, vid)
        p.remove_video(vid)
        vm.forget(pid, vid)
        labels.forget(pid, vid)
        _keep_copy(pid)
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
        _keep_copy(pid)
        return b

    @app.delete("/api/projects/{pid}/behaviors/{bid}")
    def delete_behavior(pid: str, bid: int, force: bool = False):
        """Remove a behaviour. One that has labels is only removed with ``force`` (its labels go with it)."""
        p = _proj(pid)
        _behavior(p, bid)
        n = sum(len(labels.get_runs(pid, v["video_id"], TRACK, bid).get(bid, [])) for v in p.videos)
        if n and not force:
            raise HTTPException(409, f"{n} label{'s use' if n != 1 else ' uses'} this behaviour")
        labels.delete_behavior(pid, bid)
        p.delete_behavior(bid)
        _keep_copy(pid)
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
        _keep_copy(pid)
        return _bouts(pid, vid)

    @app.delete("/api/projects/{pid}/labels/{vid}")
    def delete_labels(pid: str, vid: str, behavior: int, start: int, end: int):
        """Clear a behaviour's labels on the frames [start, end)."""
        p, _v = _video(pid, vid)
        _behavior(p, behavior)
        labels.delete_range(pid, vid, behavior, TRACK, start, end)
        _keep_copy(pid)
        return _bouts(pid, vid)

    @app.put("/api/projects/{pid}/labels/{vid}/lane")
    def put_lane(pid: str, vid: str, lane: Lane):
        """Replace ALL of one behaviour's bouts on a video (moving a bout's edge, Undo, Redo)."""
        p, v = _video(pid, vid)
        for s, e in lane.bouts:
            _check_span(p, v, lane.behavior_id, s, e)
        labels.replace_lane(pid, vid, lane.behavior_id, TRACK, v["n_frames"],
                            [{"behavior_id": lane.behavior_id, "track": TRACK, "start": s, "end": e, "value": HAPPENING}
                             for s, e in lane.bouts])  # fmt: skip
        _keep_copy(pid)
        return _bouts(pid, vid)

    def _rows(pid: str) -> list[dict]:
        """Every label of the project, one row per bout: laras-labeler's export columns, so its tools
        read the file, and the folder each video is in."""
        videos = {v["video_id"]: v for v in _proj(pid).videos}
        code = {int(b["id"]): b.get("code", "") for b in _proj(pid).behaviors}
        about = {vid: _about(v) for vid, v in videos.items()}
        return [{**r, "behavior_code": code.get(int(r["behavior_id"]), ""), **about.get(r["video_id"], {})}
                for r in labels.export_bouts(pid, positives_only=True) if r["track"] == TRACK + 1]

    def _about(v: dict) -> dict:
        """Where a video is, what it is, and which file it is."""
        path = Path(v["video_path"])
        if v.get("size_bytes") is None:        # a video added before its size was kept: now, if the file is there
            with contextlib.suppress(OSError):
                v["size_bytes"] = path.stat().st_size
        return {"video_folder": str(path.parent), **(v.get("fields") or {}),
                "video_frames": v["n_frames"], "video_fps": round(float(v["fps"]), 4), "video_width": v["width"],
                "video_height": v["height"], "video_bytes": v.get("size_bytes", "")}

    def _video_rows(pid: str) -> list[dict]:
        """Every video of the project, one row each, with how many labels it has and whether it is finished."""
        return [{"video_id": v["video_id"], "video": Path(v["video_path"]).name, **_about(v),
                 "labels": _counts(pid, v["video_id"]), "finished": "yes" if v.get("finished") else "no"}
                for v in _proj(pid).videos]

    def _as_csv(columns: list[str], rows: list[dict]) -> bytes:
        """Rows as CSV. It starts with the mark Excel needs to read accents (é, ñ, ü) correctly."""
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
        return buf.getvalue().encode("utf-8-sig")

    def _csv(pid: str) -> bytes:
        return _as_csv(COLUMNS, _rows(pid))

    def _write(path: Path, data: bytes) -> None:
        tmp = tmp_beside(path)
        tmp.write_bytes(data)
        try:
            os.replace(tmp, path)
        except OSError:
            tmp.unlink(missing_ok=True)
            raise

    def _keep_copy(pid: str) -> None:
        """After every change, write the project's labels to ``labels.csv`` in its folder: a copy anyone
        can read, there without having to remember to export. Never lets a change fail: a copy that
        cannot be written now (it is open in Excel, which locks it) is written at the next change."""
        with labels.lock:
            for name, make in ((SAVED_COPY, lambda: _csv(pid)), (SAVED_VIDEOS, lambda: _as_csv(VIDEO_COLUMNS, _video_rows(pid)))):
                with contextlib.suppress(Exception):
                    _write(_proj(pid).path / name, make())

    # ---- a copy beside the videos, when asked: the labels then travel with the videos ----
    def _homes(pid: str) -> dict[str, list[dict]]:
        """The folders the project's videos are in, each with its videos: the folder that was added
        whole, or for a video added on its own, the folder it is in."""
        out: dict[str, list[dict]] = {}
        for v in _proj(pid).videos:
            out.setdefault(str(v.get("source_root") or Path(v["video_path"]).parent), []).append(v)
        return out

    @app.get("/api/projects/{pid}/beside")
    def beside(pid: str):
        """Where "Save a copy beside the videos" would write, before it does."""
        return [{"folder": str(Path(home) / BESIDE), "videos": len(vs), "there": Path(home).is_dir()} for home, vs in _homes(pid).items()]

    @app.post("/api/projects/{pid}/beside")
    def save_beside(pid: str, body: Confirm):
        """Write the labels of each folder's videos into ``wml-labels`` in that folder: two small files
        named for the project. Nothing else there is touched, and it only happens when asked."""
        if not body.confirm:
            raise HTTPException(400, "not confirmed")
        rows, vrows, out = _rows(pid), _video_rows(pid), []
        for home, vs in _homes(pid).items():
            ids, dest = {v["video_id"] for v in vs}, Path(home) / BESIDE
            entry = {"folder": str(dest), "videos": len(vs), "labels": sum(r["video_id"] in ids for r in rows)}
            try:
                if not Path(home).is_dir():
                    raise OSError("this folder is not there now (a drive that is not connected?)")
                dest.mkdir(exist_ok=True)
                _write(dest / f"{pid}-{SAVED_COPY}", _as_csv(COLUMNS, [r for r in rows if r["video_id"] in ids]))
                _write(dest / f"{pid}-{SAVED_VIDEOS}", _as_csv(VIDEO_COLUMNS, [r for r in vrows if r["video_id"] in ids]))
                entry["ok"] = True
            except OSError as e:
                entry.update(ok=False, why=e.strerror or str(e))
            out.append(entry)
        return out

    def _attachment(pid: str, ext: str) -> dict:
        """The download's name: the project's and the day's, so yesterday's export is told from today's.
        A plain-letters name for every browser, and the real one (any alphabet) for those that read it."""
        name = f"{_proj(pid).name or pid}-labels-{time.strftime('%Y-%m-%d')}.{ext}"
        name = "".join(c if c.isalnum() or c in "-_." else "_" for c in name)
        plain = "".join(c if c.isascii() else "_" for c in name)
        return {"Content-Disposition": f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(name)}", "Cache-Control": "no-cache"}

    @app.get("/api/projects/{pid}/labels.csv")
    def labels_csv(pid: str):
        return Response(content=_csv(pid), media_type="text/csv; charset=utf-8", headers=_attachment(pid, "csv"))

    @app.get("/api/projects/{pid}/labels.xlsx")
    def labels_xlsx(pid: str):
        """The same rows as an Excel workbook: numbers stay numbers whatever the computer's language."""
        from openpyxl import Workbook

        wb = Workbook(write_only=True)
        ws = wb.create_sheet("labels")
        ws.append(COLUMNS)
        for r in _rows(pid):
            ws.append([r.get(c, "") for c in COLUMNS])
        ws = wb.create_sheet("videos")
        ws.append(VIDEO_COLUMNS)
        for r in _video_rows(pid):
            ws.append([r.get(c, "") for c in VIDEO_COLUMNS])
        buf = io.BytesIO()
        wb.save(buf)
        return Response(content=buf.getvalue(), headers=_attachment(pid, "xlsx"),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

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

    def _refresh_copies() -> None:
        """At start: every project's labels.csv and videos.csv as this version writes them. After an
        update the copies then have its new columns at once, not only after the next change."""
        with contextlib.suppress(Exception):     # never a reason not to start
            for p in store.list():
                _keep_copy(p.pid)

    threading.Thread(target=_refresh_copies, daemon=True, name="copies").start()

    web = Path(__file__).parent / "web"
    app.mount("/", StaticFiles(directory=str(web), html=True), name="web")
    return app
