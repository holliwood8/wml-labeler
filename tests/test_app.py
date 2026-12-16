"""The server, end to end, on a small video whose every frame says which frame it is."""

from __future__ import annotations

import csv
import io
import json
import subprocess
import sys
import threading
import time

import cv2
import imageio_ffmpeg
import numpy as np
import pytest
from fastapi.testclient import TestClient

from wml_labeler.app import create_app
from wml_labeler.config import Settings
from wml_labeler.project import DEFAULT_BEHAVIORS, ProjectStore

N, H, W, BITS = 90, 64, 96, 8
LONG = 250   # frames of the videos that cannot be jumped in (their fault shows further in than 90)
#: one file per format a lab is likely to have: name -> how ffmpeg encodes it
FORMATS = {
    "walk_frontal.mp4": ["-c:v", "libx264", "-pix_fmt", "yuv420p"],
    "walk_sagittal.avi": ["-c:v", "mjpeg", "-q:v", "3"],                  # a camera's own .avi
    "raw.avi": ["-c:v", "rawvideo", "-pix_fmt", "yuyv422"],              # uncompressed
    "h264.avi": ["-c:v", "libx264", "-pix_fmt", "yuv420p"],              # the one PyAV read a frame early
    "bframes.mkv": ["-c:v", "libx264", "-bf", "3", "-g", "60", "-pix_fmt", "yuv420p"],
    "phone.mov": ["-c:v", "libx264", "-pix_fmt", "yuv420p"],
    "player.wmv": ["-c:v", "wmv2", "-b:v", "2M"],                        # a screen capture of a player
}
#: formats that cannot be jumped in: the labeler must notice, and still give the right frames
NO_JUMP = {"camcorder.mpg": ["-c:v", "mpeg2video", "-q:v", "3", "-g", "15", "-bf", "2"]}


def numbered(n: int = N) -> np.ndarray:
    """Frames whose left-to-right blocks spell the frame's number in binary (white = 1)."""
    out = np.zeros((n, H, W, 3), np.uint8)
    for i in range(n):
        for b in range(BITS):
            if i >> b & 1:
                out[i, :, b * (W // BITS):(b + 1) * (W // BITS)] = 255
    return out


def read_number(jpeg: bytes) -> int:
    img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE).astype(float)
    step = img.shape[1] / BITS
    return sum(1 << b for b in range(BITS) if img[:, round(b * step + step * 0.25):round(b * step + step * 0.75)].mean() > 127)


@pytest.fixture(scope="module")
def videos(tmp_path_factory):
    d = tmp_path_factory.mktemp("videos")
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    paths = {}
    for name, codec in {**FORMATS, **NO_JUMP}.items():
        n = LONG if name in NO_JUMP else N
        subprocess.run([ffmpeg, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", "30", "-i", "-",
                        *codec, str(d / name)], input=numbered(n).tobytes(), check=True)
        paths[name] = d / name
    (d / "notes.txt").write_text("not a video")
    (d / "walk_footfalls.csv").write_text("a,b\n1,2\n")
    return d, paths


@pytest.fixture()
def client(tmp_path):
    root = tmp_path / "projects"
    return TestClient(create_app(Settings(projects_root=root), ProjectStore(root)))


def project(client, videos, names=("walk_frontal.mp4",)):
    _d, paths = videos
    pid = client.post("/api/projects", json={"name": "Gait study"}).json()["pid"]
    r = client.post(f"/api/projects/{pid}/videos", json={"paths": [str(paths[n]) for n in names]}).json()
    assert not r["skipped"]
    return pid, [v["video_id"] for v in r["added"]]


def test_a_new_project_has_the_study_behaviours_and_no_videos(client):
    assert client.get("/api/projects").json() == []
    assert client.post("/api/projects", json={"name": "   "}).status_code == 422
    pid = client.post("/api/projects", json={"name": "Gait study"}).json()["pid"]
    assert client.post("/api/projects", json={"name": "gait STUDY"}).status_code == 409
    p = client.get(f"/api/projects/{pid}").json()
    assert [b["name"] for b in p["behaviors"]] == [n for n, _ in DEFAULT_BEHAVIORS]
    assert [b["key"] for b in p["behaviors"]] == [str(i + 1) for i in range(len(DEFAULT_BEHAVIORS))]
    assert p["videos"] == []
    assert client.get("/api/projects/nope").status_code == 404


def test_videos_are_added_where_they_are_and_what_is_not_a_video_is_refused(client, videos):
    d, paths = videos
    pid = client.post("/api/projects", json={"name": "p"}).json()["pid"]
    r = client.post(f"/api/projects/{pid}/videos", json={"paths": [str(paths["walk_frontal.mp4"]), str(d / "notes.txt"), str(d / "gone.mp4")]}).json()
    assert [v["name"] for v in r["added"]] == ["walk_frontal.mp4"] and len(r["skipped"]) == 2
    v = r["added"][0]
    assert (v["n_frames"], v["width"], v["height"], v["missing"], v["bouts"]) == (N, W, H, False, 0)
    again = client.post(f"/api/projects/{pid}/videos", json={"paths": [str(paths["walk_frontal.mp4"])]}).json()
    assert not again["added"] and "already" in again["skipped"][0]["why"]
    assert paths["walk_frontal.mp4"].is_file() and not list(d.glob("*.parquet")) and not list(d.glob("*.json"))   # nothing is written beside the videos


@pytest.mark.parametrize("name", list(FORMATS))
def test_frame_i_is_the_files_frame_i_in_any_order(client, videos, name):
    pid, (vid,) = project(client, videos, (name,))
    v = client.get(f"/api/projects/{pid}").json()["videos"][0]
    assert (v["n_frames"], v["width"], v["height"], v["exact"]) == (N, W, H, True) and abs(v["fps"] - 30) < 0.01
    for i in (0, 57, 3, 89, 58, 59, 60, 31, 30, 1, 2):   # jumps back and forth, and runs read straight on
        r = client.get(f"/api/projects/{pid}/frame/{vid}/{i}.jpg")
        assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
        assert read_number(r.content) == i
    assert client.get(f"/api/projects/{pid}/frame/{vid}/{N}.jpg").status_code == 404
    assert client.get(f"/api/projects/{pid}/frame/{vid}/-1.jpg").status_code == 404


@pytest.mark.parametrize("name", list(FORMATS))
def test_frames_asked_for_together_are_read_in_one_pass_and_each_is_the_right_one(client, videos, name, monkeypatch):
    """The page asks for the frames ahead all at once. Each must still be its own frame, and the file
    must be read on through them, not jumped in once per request (too slow to play on a laptop)."""
    from concurrent.futures import ThreadPoolExecutor

    from wml_labeler import video

    jumps = []
    go = video.OpenVideo._go
    monkeypatch.setattr(video.OpenVideo, "_go", lambda self, idx: (jumps.append(idx) if idx != self._next else None, go(self, idx))[1])
    pid, (vid,) = project(client, videos, (name,))
    get = lambda i: client.get(f"/api/projects/{pid}/frame/{vid}/{i}.jpg").content
    jumps.clear()                                   # adding the video looked at a few frames of its own
    asked = [10, 13, 11, 12, 16, 14, 15, 19, 17, 18, 22, 20, 21, 25, 23, 24]   # as they arrive: not in order
    assert [read_number(get(i)) for i in asked] == asked
    assert len(jumps) <= 1, f"the file was jumped in at {jumps} for one run of frames"
    together = [44, 41, 40, 43, 42, 47, 45, 46, 49, 48, 50, 53, 52, 51, 54, 55]
    with ThreadPoolExecutor(6) as pool:
        assert [read_number(g) for g in pool.map(get, together)] == together


def test_a_wide_frame_is_sent_smaller_when_asked(tmp_path, client):
    big = tmp_path / "big.avi"
    out = cv2.VideoWriter(str(big), cv2.VideoWriter_fourcc(*"MJPG"), 30, (640, 360))
    for _ in range(5):
        out.write(np.full((360, 640, 3), 90, np.uint8))
    out.release()
    pid = client.post("/api/projects", json={"name": "p"}).json()["pid"]
    vid = client.post(f"/api/projects/{pid}/videos", json={"paths": [str(big)]}).json()["added"][0]["video_id"]
    size = lambda q: cv2.imdecode(np.frombuffer(client.get(f"/api/projects/{pid}/frame/{vid}/2.jpg{q}").content, np.uint8), 1).shape[:2]
    assert size("") == (360, 640) and size("?w=320") == (180, 320) and size("?w=9999") == (360, 640) and size("?w=10") == (90, 160)


def test_labels_join_when_they_touch_and_rows_are_replaced_whole(client, videos):
    pid, (vid,) = project(client, videos)
    url = f"/api/projects/{pid}/labels/{vid}"
    assert client.get(url).json() == {str(i): [] for i in range(len(DEFAULT_BEHAVIORS))}
    got = client.put(url, json=[{"behavior_id": 0, "start": 10, "end": 20}, {"behavior_id": 0, "start": 20, "end": 30}, {"behavior_id": 5, "start": 15, "end": 25}]).json()
    assert got["0"] == [[10, 30]] and got["5"] == [[15, 25]]   # two behaviours at once are fine
    assert client.put(url, json=[{"behavior_id": 0, "start": 40, "end": 40}]).status_code == 400
    assert client.put(url, json=[{"behavior_id": 0, "start": 80, "end": N + 1}]).status_code == 400
    assert client.put(url, json=[{"behavior_id": 99, "start": 1, "end": 2}]).status_code == 404
    assert client.delete(url, params={"behavior": 0, "start": 15, "end": 20}).json()["0"] == [[10, 15], [20, 30]]
    lane = client.put(f"{url}/lane", json={"behavior_id": 0, "bouts": [[2, 5], [50, 60]]}).json()
    assert lane["0"] == [[2, 5], [50, 60]] and lane["5"] == [[15, 25]]
    assert client.get(f"/api/projects/{pid}").json()["videos"][0]["bouts"] == 3


def test_a_behaviours_number_and_text_id_are_given_once_and_never_change_or_come_back(tmp_path, videos):
    root = tmp_path / "projects"
    client = TestClient(create_app(Settings(projects_root=root), ProjectStore(root)))
    pid, (vid,) = project(client, videos)
    base = f"/api/projects/{pid}/behaviors"
    beh = lambda: {b["id"]: b for b in client.get(f"/api/projects/{pid}").json()["behaviors"]}
    # the study's behaviours start with Wilson Motor Lab's own ids
    assert [b["code"] for b in beh().values()] == ["walking", "standing", "sitting", "reaching", "grasping", "hand-flapping", "rocking", "other"]
    client.put(f"/api/projects/{pid}/labels/{vid}", json=[{"behavior_id": 5, "start": 10, "end": 20}])
    assert client.put(f"{base}/5", json={"name": "Flapping (hands)", "key": "6"}).json()["code"] == "hand-flapping"   # renamed: same id
    row = next(csv.DictReader(io.StringIO(client.get(f"/api/projects/{pid}/labels.csv").content.decode("utf-8-sig"))))
    assert (row["behavior"], row["behavior_id"], row["behavior_code"]) == ("Flapping (hands)", "5", "hand-flapping")
    new = client.post(base, json={"name": "Toe walking"}).json()
    assert (new["id"], new["code"]) == (8, "toe-walking")
    assert client.post(base, json={"name": "Hand flapping"}).json()["code"] == "hand-flapping-2"     # the name is free again, the id is not
    assert client.delete(f"{base}/8").status_code == 200
    again = client.post(base, json={"name": "Toe walking"}).json()
    assert (again["id"], again["code"]) == (10, "toe-walking-2")        # neither the number 8 nor its id is given to another
    assert client.post(base, json={"name": "Étirement / 伸展"}).json()["code"] == "etirement"
    client = TestClient(create_app(Settings(projects_root=root), ProjectStore(root)))   # a fresh start keeps all of it
    assert {i: b["code"] for i, b in beh().items() if i >= 5} == {5: "hand-flapping", 6: "rocking", 7: "other", 9: "hand-flapping-2", 10: "toe-walking-2", 11: "etirement"}


def test_a_project_from_before_text_ids_gets_them_from_its_names(tmp_path):
    root = tmp_path / "projects"
    store = ProjectStore(root)
    pid = store.create("Old study").pid
    path = root / pid / "project.json"
    doc = json.loads(path.read_text())
    doc.pop("next_behavior_id", None)
    doc["behaviors"] = [{"id": 0, "name": "Walking", "color": "#2a78d6", "key": "1"}, {"id": 3, "name": "walking!", "color": "#7f8c9a", "key": "2"}]
    path.write_text(json.dumps(doc))
    client = TestClient(create_app(Settings(projects_root=root), ProjectStore(root)))
    assert [(b["id"], b["code"]) for b in client.get(f"/api/projects/{pid}").json()["behaviors"]] == [(0, "walking"), (3, "walking-2")]
    assert json.loads(path.read_text())["behaviors"][1]["code"] == "walking-2"      # written down, not worked out each time
    assert client.post(f"/api/projects/{pid}/behaviors", json={"name": "Sitting"}).json()["id"] == 4


def test_labels_survive_a_restart_and_the_csv_has_a_row_per_label(tmp_path, videos):
    root = tmp_path / "projects"
    client = TestClient(create_app(Settings(projects_root=root), ProjectStore(root)))
    pid, (a, b) = project(client, videos, ("walk_frontal.mp4", "walk_sagittal.avi"))
    client.put(f"/api/projects/{pid}/labels/{a}", json=[{"behavior_id": 0, "start": 30, "end": 60}])
    client.put(f"/api/projects/{pid}/labels/{b}", json=[{"behavior_id": 5, "start": 0, "end": 15}])
    client = TestClient(create_app(Settings(projects_root=root), ProjectStore(root)))   # a fresh start on the same folder
    assert client.get(f"/api/projects/{pid}/labels/{a}").json()["0"] == [[30, 60]]
    r = client.get(f"/api/projects/{pid}/labels.csv")
    assert "attachment" in r.headers["content-disposition"] and f"Gait_study-labels-{time.strftime('%Y-%m-%d')}.csv" in r.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert [(x["video"], x["behavior"], x["start_frame"], x["end_frame"], x["start_sec"], x["end_sec"], x["duration_sec"]) for x in rows] == [
        ("walk_frontal.mp4", "walking", "30", "60", "1.0", "2.0", "1.0"), ("walk_sagittal.avi", "hand flapping", "0", "15", "0.0", "0.5", "0.5")]


def test_behaviours_are_added_renamed_and_removed_only_with_their_labels_when_asked(client, videos):
    pid, (vid,) = project(client, videos)
    base = f"/api/projects/{pid}/behaviors"
    new = client.post(base, json={"name": "jumping", "key": "j"}).json()
    assert new["id"] == len(DEFAULT_BEHAVIORS) and new["key"] == "j" and new["color"].startswith("#")
    assert client.post(base, json={"name": "Jumping"}).status_code == 409           # the name is taken
    assert client.post(base, json={"name": "spinning", "key": "1"}).status_code == 409   # the key is taken
    assert client.post(base, json={"name": "spinning", "key": " "}).json()["key"] is None
    assert client.post(base, json={"name": "looping", "key": "l"}).status_code == 422    # the page's own key
    assert client.put(f"{base}/0", json={"name": "walk", "key": "w"}).json() == {"id": 0, "code": "walking", "name": "walk", "color": DEFAULT_BEHAVIORS[0][1], "key": "w"}
    client.put(f"/api/projects/{pid}/labels/{vid}", json=[{"behavior_id": 0, "start": 1, "end": 9}])
    assert client.delete(f"{base}/0").status_code == 409                              # it has a label
    assert client.delete(f"{base}/0", params={"force": True}).json()["labels_removed"] == 1
    p = client.get(f"/api/projects/{pid}").json()
    assert "walk" not in [b["name"] for b in p["behaviors"]] and p["videos"][0]["bouts"] == 0
    assert client.delete(f"{base}/1").json()["labels_removed"] == 0


def test_removing_a_video_keeps_its_file_and_a_moved_one_is_found_again(client, videos, tmp_path):
    _d, paths = videos
    moved = tmp_path / "elsewhere" / "deep"
    moved.mkdir(parents=True)
    copy = tmp_path / "walk_copy.mp4"
    copy.write_bytes(paths["walk_frontal.mp4"].read_bytes())
    pid = client.post("/api/projects", json={"name": "p"}).json()["pid"]
    vid = client.post(f"/api/projects/{pid}/videos", json={"paths": [str(copy)]}).json()["added"][0]["video_id"]
    client.put(f"/api/projects/{pid}/labels/{vid}", json=[{"behavior_id": 2, "start": 3, "end": 8}])
    assert read_number(client.get(f"/api/projects/{pid}/frame/{vid}/7.jpg").content) == 7
    copy.rename(moved / copy.name)
    assert client.get(f"/api/projects/{pid}").json()["videos"][0]["missing"] is True
    assert client.post(f"/api/projects/{pid}/media/relink", json={"root": str(tmp_path / "nowhere")}).status_code == 400
    assert client.post(f"/api/projects/{pid}/media/relink", json={"root": str(tmp_path / "elsewhere")}).json() == {"found": 1, "still_missing": 0}
    p = client.get(f"/api/projects/{pid}").json()
    assert p["videos"][0]["missing"] is False and p["videos"][0]["bouts"] == 1   # the labels came through the move
    assert read_number(client.get(f"/api/projects/{pid}/frame/{vid}/12.jpg").content) == 12
    assert client.delete(f"/api/projects/{pid}/videos/{vid}").json() == {"ok": True}
    assert (moved / copy.name).is_file() and client.get(f"/api/projects/{pid}").json()["videos"] == []


def test_the_folder_window_shows_folders_and_videos_only(client, videos):
    d, _ = videos
    (d / "sub").mkdir(exist_ok=True)
    (d / ".hidden").mkdir(exist_ok=True)
    r = client.get("/api/browse", params={"path": str(d)}).json()
    assert r["folders"] == ["sub"] and [v["name"] for v in r["videos"]] == sorted({**FORMATS, **NO_JUMP}, key=str.lower)
    assert r["parent"] == str(d.parent) and r["places"][0]["name"] == "Home"
    assert client.get("/api/browse", params={"path": str(d / "nope")}).status_code == 404
    assert client.get("/api/browse").status_code == 200   # no path: the home folder


def test_the_page_is_served_and_never_cached(client):
    r = client.get("/")
    assert r.status_code == 200 and "wml-labeler" in r.text and r.headers["cache-control"] == "no-cache"


# ---------------------------------------------------------------- what must never lose or mix up work
def test_a_video_that_cannot_be_jumped_in_is_noticed_and_still_gives_the_right_frames(client, videos):
    pid, (vid,) = project(client, videos, ("camcorder.mpg",))
    v = client.get(f"/api/projects/{pid}").json()["videos"][0]
    assert v["exact"] is False and v["n_frames"] == LONG   # counted, not the file's own guess
    for i in (0, 200, 57, 199, 198, 249, 3, 120, 121, 119):   # back and forth: back means from the beginning again
        assert read_number(client.get(f"/api/projects/{pid}/frame/{vid}/{i}.jpg").content) == i
    assert client.get(f"/api/projects/{pid}/frame/{vid}/{LONG}.jpg").status_code == 404


def test_changes_made_at_the_same_moment_are_all_kept(tmp_path, videos):
    root = tmp_path / "projects"
    client = TestClient(create_app(Settings(projects_root=root), ProjectStore(root)))
    pid, (vid,) = project(client, videos)
    url = f"/api/projects/{pid}/labels/{vid}"
    for _ in range(8):
        for b in range(8):
            client.put(f"{url}/lane", json={"behavior_id": b, "bouts": []})
        go = lambda b: client.put(f"{url}/lane", json={"behavior_id": b, "bouts": [[10 + b, 60 + b]]})
        threads = [threading.Thread(target=go, args=(b,)) for b in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        on_disk = TestClient(create_app(Settings(projects_root=root), ProjectStore(root))).get(url).json()
        assert on_disk == {str(b): [[10 + b, 60 + b]] for b in range(8)}
    assert not list((root / pid / "labels").glob(".*"))   # no half-written file is left behind


def test_removing_a_video_never_deletes_its_file_even_inside_the_labels_folder(tmp_path, videos):
    _d, paths = videos
    root = tmp_path / "projects"
    client = TestClient(create_app(Settings(projects_root=root), ProjectStore(root)))
    pid = client.post("/api/projects", json={"name": "p"}).json()["pid"]
    inside = root / pid / "videos" / "clip.mp4"
    inside.parent.mkdir()
    inside.write_bytes(paths["walk_frontal.mp4"].read_bytes())
    vid = client.post(f"/api/projects/{pid}/videos", json={"paths": [str(inside)]}).json()["added"][0]["video_id"]
    assert client.delete(f"/api/projects/{pid}/videos/{vid}").json() == {"ok": True}
    assert inside.is_file()


def test_two_videos_of_the_same_name_are_told_apart_when_they_move(client, videos, tmp_path):
    _d, paths = videos
    a, b = tmp_path / "data" / "patient01" / "walk.mp4", tmp_path / "data" / "patient02" / "walk.mp4"
    for f, src in ((a, "walk_frontal.mp4"), (b, "phone.mov")):
        f.parent.mkdir(parents=True)
        f.write_bytes(paths[src].read_bytes())
    pid = client.post("/api/projects", json={"name": "p"}).json()["pid"]
    va, vb = (v["video_id"] for v in client.post(f"/api/projects/{pid}/videos", json={"paths": [str(a), str(b)]}).json()["added"])
    client.put(f"/api/projects/{pid}/labels/{va}", json=[{"behavior_id": 0, "start": 1, "end": 5}])
    client.put(f"/api/projects/{pid}/labels/{vb}", json=[{"behavior_id": 1, "start": 50, "end": 70}])
    rows = list(csv.DictReader(io.StringIO(client.get(f"/api/projects/{pid}/labels.csv").content.decode("utf-8-sig"))))
    assert [(r["video"], r["video_folder"]) for r in rows] == [("walk.mp4", str(a.parent)), ("walk.mp4", str(b.parent))]
    (tmp_path / "data").rename(tmp_path / "moved")
    assert client.post(f"/api/projects/{pid}/media/relink", json={"root": str(tmp_path / "moved")}).json() == {"found": 2, "still_missing": 0}
    now = {v["video_id"]: v["video_path"] for v in client.get(f"/api/projects/{pid}").json()["videos"]}
    assert now == {va: str(tmp_path / "moved" / "patient01" / "walk.mp4"), vb: str(tmp_path / "moved" / "patient02" / "walk.mp4")}
    # put in one folder under one name, nothing says which video the file is: neither is pointed at it
    (tmp_path / "moved").rename(tmp_path / "gone")
    flat = tmp_path / "flat"
    flat.mkdir()
    (flat / "walk.mp4").write_bytes(paths["walk_frontal.mp4"].read_bytes())
    assert client.post(f"/api/projects/{pid}/media/relink", json={"root": str(flat)}).json() == {"found": 0, "still_missing": 2}


def test_the_export_has_any_alphabet_in_its_name_and_excel_reads_its_accents(tmp_path, videos):
    from openpyxl import load_workbook

    _d, paths = videos
    root = tmp_path / "projects"
    client = TestClient(create_app(Settings(projects_root=root), ProjectStore(root)))
    pid = client.post("/api/projects", json={"name": "Študija hoje 步态"}).json()["pid"]
    vid = client.post(f"/api/projects/{pid}/videos", json={"paths": [str(paths["walk_frontal.mp4"])]}).json()["added"][0]["video_id"]
    bid = client.post(f"/api/projects/{pid}/behaviors", json={"name": "balancé"}).json()["id"]
    client.put(f"/api/projects/{pid}/labels/{vid}", json=[{"behavior_id": bid, "start": 3, "end": 9}])
    r = client.get(f"/api/projects/{pid}/labels.csv")
    day = time.strftime("%Y-%m-%d")
    assert r.status_code == 200 and r.content.startswith(b"\xef\xbb\xbf") and "balancé" in r.content.decode("utf-8-sig")
    assert f'filename="_tudija_hoje___-labels-{day}.csv"' in r.headers["content-disposition"]
    assert "filename*=UTF-8''%C5%A0tudija_hoje_%E6%AD%A5%E6%80%81-labels-" in r.headers["content-disposition"]
    x = client.get(f"/api/projects/{pid}/labels.xlsx")
    sheet = list(load_workbook(io.BytesIO(x.content)).active.values)
    row = dict(zip(sheet[0], sheet[1], strict=True))
    assert (row["video"], row["behavior"], row["start_frame"], row["end_frame"], row["start_sec"]) == ("walk_frontal.mp4", "balancé", 3, 9, 0.1)
    # the copy kept in the project's folder is the export, after every change
    copy = root / pid / "labels.csv"
    assert copy.read_bytes() == r.content
    client.put(f"/api/projects/{pid}/labels/{vid}/lane", json={"behavior_id": bid, "bouts": []})
    assert len(copy.read_text(encoding="utf-8-sig").splitlines()) == 1


def test_a_labels_folder_is_one_labelers_at_a_time(tmp_path):
    from wml_labeler.lock import FolderInUse, FolderLock

    mine = FolderLock(tmp_path)
    mine.acquire(8770)
    with pytest.raises(FolderInUse) as e:      # a second labeler on this computer is sent to the first
        FolderLock(tmp_path).acquire(9999)
    assert e.value.here and e.value.url == "http://127.0.0.1:8770/"
    code = "import sys; from pathlib import Path; from wml_labeler.lock import FolderLock, FolderInUse\ntry: FolderLock(Path(sys.argv[1])).acquire(1)\nexcept FolderInUse: sys.exit(7)"
    assert subprocess.run([sys.executable, "-c", code, str(tmp_path)], check=False).returncode == 7   # another program too
    mine.release()
    # held on another computer (a shared drive): refused while its note is fresh, taken once it is old
    note = tmp_path / ".wml-labeler.json"
    note.write_text(json.dumps({"host": "ward-pc-3", "user": "ana", "pid": 1, "port": 8770, "time": time.time()}))
    with pytest.raises(FolderInUse) as e:
        FolderLock(tmp_path).acquire(8770)
    assert not e.value.here and e.value.url is None and "ward-pc-3 by ana" in e.value.message()
    note.write_text(json.dumps({"host": "ward-pc-3", "pid": 1, "time": time.time() - 600}))
    again = FolderLock(tmp_path)
    again.acquire(8770)
    again.release()
    assert not note.exists()


# ---------------------------------------------------------------- a whole folder
def tree(top, videos, files):
    _d, paths = videos
    for f in files:
        (top / f).parent.mkdir(parents=True, exist_ok=True)
        (top / f).write_bytes(paths["walk_frontal.mp4"].read_bytes())
    return top


def test_a_folder_is_read_for_what_it_is_a_study_a_participant_a_trial_or_loose_videos(tmp_path, videos, client):
    study = tree(tmp_path / "Gait study", videos, [f"{p}/{v}/{t}/{c}.mp4" for p in ("P01", "P02") for v in ("visit1", "visit2")
                                                    for t in ("trial_01", "trial_02") for c in ("frontal", "sagittal")])
    scan = lambda path, **kw: client.post("/api/scan", json={"path": str(path), **kw}).json()
    r = scan(study)
    assert (r["kind"], r["root_role"], [x["role"] for x in r["levels"]], r["n_videos"]) == ("study", None, ["participant", "session", "trial"], 16)
    assert r["count"] == {"participant": 2, "session": 4, "trial": 8, "view": 2, "group": 0}
    assert r["videos"][0] == {"path": str(study / "P01/visit1/trial_01/frontal.mp4"), "rel": "P01/visit1/trial_01/frontal.mp4", "name": "frontal.mp4",
                              "video_id": "p01-visit1-trial_01-frontal", "fields": {"participant": "P01", "session": "visit1", "trial": "trial_01", "view": "frontal"}}
    # one participant's folder, and one trial's: the folders above say whose
    r = scan(study / "P02")
    assert (r["kind"], [x["role"] for x in r["levels"]], r["videos"][0]["fields"]["participant"]) == ("participant", ["session", "trial"], "P02")
    r = scan(study / "P02" / "visit2" / "trial_01")
    assert (r["kind"], r["levels"], r["above"]) == ("trial", [], {"session": "visit2", "participant": "P02"})
    assert r["videos"][1] == {"path": str(study / "P02/visit2/trial_01/sagittal.mp4"), "rel": "sagittal.mp4", "name": "sagittal.mp4", "video_id": "p02-visit2-trial_01-sagittal",
                              "fields": {"session": "visit2", "participant": "P02", "trial": "trial_01", "view": "sagittal"}}
    # loose videos whose names say it; names that say nothing; folders that say nothing
    flat = tree(tmp_path / "flat", videos, ["P01_T1_front.mp4", "P01_T2_front.mp4", "P02_T1_front.mp4"])
    r = scan(flat)
    assert r["kind"] == "videos" and r["names_say_something"] and r["videos"][2]["fields"] == {"participant": "P02", "trial": "T1", "view": "front"}
    assert scan(flat, from_names=False)["videos"][2]["fields"] == {}
    named = tree(tmp_path / "people", videos, ["anna/walk1/a.mp4", "anna/walk2/a.mp4", "ben/walk1/a.mp4"])
    assert [x["role"] for x in scan(named)["levels"]] == ["participant", "trial"]            # by position: outermost, deepest
    odd = tree(tmp_path / "odd", videos, ["videos/S01/x.mp4", "videos/S02/x.mp4"])
    assert [x["role"] for x in scan(odd)["levels"]] == ["ignore", "participant"]
    # the person's corrections win
    r = scan(named, root_role="none", roles=["group", "session"])
    assert r["videos"][0]["fields"] == {"session": "walk1", "group": "anna"}
    assert client.post("/api/scan", json={"path": str(tmp_path / "nowhere")}).status_code == 400
    (tmp_path / "empty").mkdir()
    assert "no videos" in client.post("/api/scan", json={"path": str(tmp_path / "empty")}).json()["detail"]


def test_a_folder_is_added_whole_its_structure_is_in_the_export_and_it_is_found_again_when_moved(tmp_path, videos, client):
    study = tree(tmp_path / "Gait study", videos, [f"{p}/{t}/walk.mp4" for p in ("P01", "P02") for t in ("trial_01", "trial_02")])
    pid = client.post("/api/projects", json={"name": "p"}).json()["pid"]
    r = client.post(f"/api/projects/{pid}/folders", json={"path": str(study)}).json()
    assert [v["video_id"] for v in r["added"]] == ["p01-trial_01-walk", "p01-trial_02-walk", "p02-trial_01-walk", "p02-trial_02-walk"]
    assert r["added"][3]["fields"] == {"participant": "P02", "trial": "trial_02"} and not r["skipped"] and r["already"] == 0
    # adding the folder again adds only what is new in it
    tree(study, videos, ["P03/trial_01/walk.mp4"])
    again = client.post(f"/api/projects/{pid}/folders", json={"path": str(study)}).json()
    assert [v["video_id"] for v in again["added"]] == ["p03-trial_01-walk"] and again["already"] == 4
    client.put(f"/api/projects/{pid}/labels/p02-trial_02-walk", json=[{"behavior_id": 0, "start": 3, "end": 9}])
    client.put(f"/api/projects/{pid}/labels/p01-trial_01-walk", json=[{"behavior_id": 1, "start": 0, "end": 4}])
    rows = list(csv.DictReader(io.StringIO(client.get(f"/api/projects/{pid}/labels.csv").content.decode("utf-8-sig"))))
    assert [(x["participant"], x["session"], x["trial"], x["video"], x["behavior"]) for x in rows] == [
        ("P01", "", "trial_01", "walk.mp4", "standing"), ("P02", "", "trial_02", "walk.mp4", "walking")]
    # five videos all called walk.mp4, moved (and the folder renamed): each is found by its place in the folder
    study.rename(tmp_path / "Gait study 2026")
    assert all(v["missing"] for v in client.get(f"/api/projects/{pid}").json()["videos"])
    assert client.post(f"/api/projects/{pid}/media/relink", json={"root": str(tmp_path / "Gait study 2026")}).json() == {"found": 5, "still_missing": 0}
    now = {v["video_id"]: v["video_path"] for v in client.get(f"/api/projects/{pid}").json()["videos"]}
    assert now["p02-trial_02-walk"] == str(tmp_path / "Gait study 2026" / "P02" / "trial_02" / "walk.mp4")
    assert client.get(f"/api/projects/{pid}/labels/p02-trial_02-walk").json()["0"] == [[3, 9]]


# ---------------------------------------------------------------- updating
def test_the_export_says_which_file_each_label_was_made_on_and_lists_every_video_finished_or_not(tmp_path, videos):
    root = tmp_path / "projects"
    client = TestClient(create_app(Settings(projects_root=root), ProjectStore(root)))
    pid, (a, b) = project(client, videos, ("walk_frontal.mp4", "walk_sagittal.avi"))
    client.put(f"/api/projects/{pid}/labels/{a}", json=[{"behavior_id": 0, "start": 30, "end": 60}])
    table = lambda data: list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
    row = table(client.get(f"/api/projects/{pid}/labels.csv").content)[0]
    size = str(videos[1]["walk_frontal.mp4"].stat().st_size)
    assert [row[c] for c in ("video_frames", "video_fps", "video_width", "video_height", "video_bytes")] == [str(N), "30.0", str(W), str(H), size]
    # a video with no label has a row too, and a tick says whether it was watched to its end
    assert client.put(f"/api/projects/{pid}/videos/{b}/finished", json={"finished": True}).json()["finished"] is True
    vids = table((root / pid / "videos.csv").read_bytes())
    assert [(v["video"], v["labels"], v["finished"], v["video_frames"]) for v in vids] == [("walk_frontal.mp4", "1", "no", str(N)), ("walk_sagittal.avi", "0", "yes", str(N))]
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(client.get(f"/api/projects/{pid}/labels.xlsx").content))
    assert wb.sheetnames == ["labels", "videos"] and [r[-1].value for r in wb["videos"].iter_rows(min_row=2)] == ["no", "yes"]
    client = TestClient(create_app(Settings(projects_root=root), ProjectStore(root)))   # the tick is kept
    assert [v["finished"] for v in client.get(f"/api/projects/{pid}").json()["videos"]] == [False, True]
    assert client.put(f"/api/projects/{pid}/videos/nope/finished", json={"finished": True}).status_code == 404


def test_the_saved_copies_are_written_again_at_start_so_an_update_shows_in_them_at_once(tmp_path, videos):
    root = tmp_path / "projects"
    client = TestClient(create_app(Settings(projects_root=root), ProjectStore(root)))
    pid, (vid,) = project(client, videos)
    client.put(f"/api/projects/{pid}/labels/{vid}", json=[{"behavior_id": 0, "start": 30, "end": 60}])
    (root / pid / "labels.csv").write_text("video,behavior\nwalk_frontal.mp4,walking\n")      # as an older version left it
    (root / pid / "videos.csv").unlink()
    create_app(Settings(projects_root=root), ProjectStore(root))
    for _ in range(100):
        if (root / pid / "videos.csv").is_file() and "video_frames" in (root / pid / "labels.csv").read_text():
            break
        time.sleep(0.05)
    assert "video_frames" in (root / pid / "labels.csv").read_text().splitlines()[0] and (root / pid / "videos.csv").is_file()


def test_a_copy_is_saved_beside_the_videos_only_when_asked_each_folder_with_its_own_videos(tmp_path, videos, client):
    study = tree(tmp_path / "Gait study", videos, ["P01/walk.mp4", "P02/walk.mp4"])
    alone = tree(tmp_path / "elsewhere", videos, ["extra.mp4"])
    pid = client.post("/api/projects", json={"name": "Étude"}).json()["pid"]
    ids = [v["video_id"] for v in client.post(f"/api/projects/{pid}/folders", json={"path": str(study)}).json()["added"]]
    client.post(f"/api/projects/{pid}/videos", json={"paths": [str(alone / "extra.mp4")]})
    client.put(f"/api/projects/{pid}/labels/{ids[1]}", json=[{"behavior_id": 0, "start": 5, "end": 9}])
    assert not (study / "wml-labels").exists() and not (alone / "wml-labels").exists()      # labelling writes nothing there
    assert [(x["folder"], x["videos"], x["there"]) for x in client.get(f"/api/projects/{pid}/beside").json()] == [(str(study / "wml-labels"), 2, True), (str(alone / "wml-labels"), 1, True)]
    assert client.post(f"/api/projects/{pid}/beside", json={"confirm": False}).status_code == 400
    done = client.post(f"/api/projects/{pid}/beside", json={"confirm": True}).json()
    assert [(x["ok"], x["videos"], x["labels"]) for x in done] == [(True, 2, 1), (True, 1, 0)]
    table = lambda path: list(csv.DictReader(io.StringIO(path.read_bytes().decode("utf-8-sig"))))
    assert sorted(f.name for f in (study / "wml-labels").iterdir()) == [f"{pid}-labels.csv", f"{pid}-videos.csv"]
    assert [(r["participant"], r["start_frame"]) for r in table(study / "wml-labels" / f"{pid}-labels.csv")] == [("P02", "5")]
    assert [r["video"] for r in table(study / "wml-labels" / f"{pid}-videos.csv")] == ["walk.mp4", "walk.mp4"]
    assert [r["video"] for r in table(alone / "wml-labels" / f"{pid}-videos.csv")] == ["extra.mp4"]      # not the study's videos
    assert sorted(f.name for f in study.iterdir()) == ["P01", "P02", "wml-labels"]          # nothing else was touched
    # a folder that is gone (a drive not connected) is said, and the others still get their copy
    (alone / "extra.mp4").unlink(); (alone / "wml-labels" / f"{pid}-labels.csv").unlink(); (alone / "wml-labels" / f"{pid}-videos.csv").unlink()
    (alone / "wml-labels").rmdir(); alone.rmdir()
    done = client.post(f"/api/projects/{pid}/beside", json={"confirm": True}).json()
    assert [x["ok"] for x in done] == [True, False] and "not there" in done[1]["why"]


def test_the_update_says_what_it_knows_and_only_asks_the_internet_when_allowed(tmp_path, monkeypatch):
    from wml_labeler import update

    root = tmp_path / "projects"
    app = create_app(Settings(projects_root=root, update_check=False), ProjectStore(root))
    client = TestClient(app)
    asked = []
    monkeypatch.setattr(update, "newest", lambda url, branch, timeout=12: (asked.append(url), "b" * 40)[1])
    monkeypatch.setattr(update, "_last", {})
    # a developer's copy: nothing to compare, nothing asked
    monkeypatch.setattr(update, "installed", lambda: {"commit": None, "url": None, "branch": None, "tool": False})
    r = client.get("/api/update").json()
    assert not r["available"] and not r["can_update"] and "developer" in r["why"] and not asked
    assert client.post("/api/update", json={"confirm": True}).status_code == 400
    # an installed copy: asked only on a click when checks are off, and a different commit is an update
    monkeypatch.setattr(update, "installed", lambda: {"commit": "a" * 40, "url": "https://github.com/x/y", "branch": None, "tool": True})
    monkeypatch.setattr(update, "find_uv", lambda: "/bin/uv")
    assert client.get("/api/update").json()["checked"] is False and not asked
    r = client.get("/api/update", params={"fresh": True}).json()
    assert asked == ["https://github.com/x/y"] and r["available"] and r["can_update"] and r["newest"] == "b" * 40
    # updating hands over to the script and stops the labeler
    started, stopped = [], threading.Event()
    monkeypatch.setattr(update, "start", lambda folder, port: started.append((folder, port)))
    app.state.stop = stopped.set
    assert client.post("/api/update", json={"confirm": True}).json() == {"ok": True, "was": "a" * 40}
    assert started == [(root, 8760)] and stopped.wait(3)
    assert client.post("/api/update", json={}).status_code == 422   # only a deliberate request does it


def test_the_update_script_waits_upgrades_and_starts_the_labeler_again(tmp_path):
    from wml_labeler import update

    sh = update.script(tmp_path / "my labels", 8770, 4321, "/home/a b/.local/bin/uv", "/opt/t/wml-labeler", windows=False)
    assert "kill -0 4321" in sh and "'/home/a b/.local/bin/uv' tool upgrade wml-labeler" in sh
    assert f"/opt/t/wml-labeler '{tmp_path / 'my labels'}' --port 8770 --start-background" in sh
    assert sh.index("kill -0") < sh.index("tool upgrade") < sh.index("--start-background")
    ps = update.script(tmp_path, 8770, 4321, r"C:\Users\O'Neil\.local\bin\uv.exe", r"C:\t\wml-labeler.exe", windows=True)
    assert "Wait-Process -Id 4321" in ps and r"& 'C:\Users\O''Neil\.local\bin\uv.exe' tool upgrade wml-labeler" in ps
    assert "--port 8770 --start-background" in ps


# ---------------------------------------------------------------- the desktop icon
def test_the_icon_opens_a_running_labeler_starts_one_that_is_not_and_says_why_it_cannot(tmp_path):
    from wml_labeler import desktop

    opened, told, started = [], [], []

    class Proc:
        def __init__(self, code=None):
            self.code = code

        def poll(self):
            return self.code

    kw = {"browser": opened.append, "tell": lambda m, error=True: told.append(m), "sleep": lambda s: None}
    # already running: only the browser opens
    assert desktop.launch(tmp_path, probe=lambda p: "ours", start=lambda *a: started.append(a), **kw) == 0
    assert opened == ["http://127.0.0.1:8770/"] and not started and not told
    # not running: it is started, and the browser opens once it answers
    answers = iter(["free", "free", "ours"])
    start = lambda root, port: (started.append(root), (Proc(), tmp_path / "labeler.log"))[1]
    assert desktop.launch(tmp_path, probe=lambda p: next(answers), start=start, **kw) == 0
    assert started == [tmp_path] and len(opened) == 2 and not told
    # another program has the port; the labeler stops while starting
    assert desktop.launch(tmp_path, probe=lambda p: "other", start=start, **kw) == 1 and "another program" in told[-1]
    (tmp_path / "labeler.log").write_text("boom: no such thing\n")
    stop = lambda root, port: (Proc(1), tmp_path / "labeler.log")
    assert desktop.launch(tmp_path, probe=lambda p: "free", start=stop, **kw) == 1 and "boom" in told[-1]
    assert len(opened) == 2


def test_the_icon_files_for_each_system(tmp_path, monkeypatch):
    from wml_labeler import desktop

    monkeypatch.setenv("HOME", str(tmp_path))
    desk = tmp_path / "Desktop"
    made = desktop.install_icon(desktop=desk, program="/opt/my tools/wml-labeler", platform="linux")
    assert [f.name for f in made] == ["wml-labeler.desktop"] * 2 and made[1].parent == desk
    text = made[1].read_text()
    assert 'Exec="/opt/my tools/wml-labeler" "--from-icon"' in text and "Terminal=false" in text
    assert made[1].stat().st_mode & 0o111 and (tmp_path / ".local/share/icons/wml-labeler.svg").is_file()
    # a labels folder of one's own is carried by the icon
    made = desktop.install_icon(tmp_path / "gait labels", desktop=desk, program="/bin/wml-labeler", platform="linux")
    assert f'"{tmp_path / "gait labels"}" "--from-icon"' in made[1].read_text()
    mac = desktop.install_icon(desktop=desk, program="/opt/my tools/wml-labeler", platform="darwin")
    assert mac[0].name == "wml-labeler.command" and "exec '/opt/my tools/wml-labeler' --from-icon" in mac[0].read_text()
    assert mac[0].stat().st_mode & 0o111
