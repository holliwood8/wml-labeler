"""The server, end to end, on a small video whose every frame says which frame it is."""

from __future__ import annotations

import csv
import io
import subprocess

import cv2
import imageio_ffmpeg
import numpy as np
import pytest
from fastapi.testclient import TestClient

from wml_labeler.app import create_app
from wml_labeler.config import Settings
from wml_labeler.project import DEFAULT_BEHAVIORS, ProjectStore

N, H, W, BITS = 90, 64, 96, 8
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
    for name, codec in FORMATS.items():
        subprocess.run([ffmpeg, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", "30", "-i", "-",
                        *codec, str(d / name)], input=numbered().tobytes(), check=True)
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


def test_labels_survive_a_restart_and_the_csv_has_a_row_per_label(tmp_path, videos):
    root = tmp_path / "projects"
    client = TestClient(create_app(Settings(projects_root=root), ProjectStore(root)))
    pid, (a, b) = project(client, videos, ("walk_frontal.mp4", "walk_sagittal.avi"))
    client.put(f"/api/projects/{pid}/labels/{a}", json=[{"behavior_id": 0, "start": 30, "end": 60}])
    client.put(f"/api/projects/{pid}/labels/{b}", json=[{"behavior_id": 5, "start": 0, "end": 15}])
    client = TestClient(create_app(Settings(projects_root=root), ProjectStore(root)))   # a fresh start on the same folder
    assert client.get(f"/api/projects/{pid}/labels/{a}").json()["0"] == [[30, 60]]
    r = client.get(f"/api/projects/{pid}/labels.csv")
    assert "attachment" in r.headers["content-disposition"] and "Gait_study-labels.csv" in r.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(r.text)))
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
    assert client.put(f"{base}/0", json={"name": "walk", "key": "w"}).json() == {"id": 0, "name": "walk", "color": DEFAULT_BEHAVIORS[0][1], "key": "w"}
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
    assert r["folders"] == ["sub"] and [v["name"] for v in r["videos"]] == sorted(FORMATS, key=str.lower)
    assert r["parent"] == str(d.parent) and r["places"][0]["name"] == "Home"
    assert client.get("/api/browse", params={"path": str(d / "nope")}).status_code == 404
    assert client.get("/api/browse").status_code == 200   # no path: the home folder


def test_the_page_is_served_and_never_cached(client):
    r = client.get("/")
    assert r.status_code == 200 and "wml-labeler" in r.text and r.headers["cache-control"] == "no-cache"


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
