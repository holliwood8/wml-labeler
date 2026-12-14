# wml-labeler

Mark, by hand, when each behaviour starts and ends in a video, and save the list as a spreadsheet.

You open a video, play it, and press a key when a behaviour starts and again when it ends. The
labels appear as coloured bars on a timeline under the video, where you can correct them. When you
are done, one click saves every label as a CSV file that opens in Excel.

It is built on [Lara's Labeler](https://github.com/talmolab/laras-labeler) from the
Talmo Lab. It keeps the hand labelling and leaves out everything else: no pose tracking, no
training, no automatic predictions. It needs no graphics card and no accounts, and it works on
Windows, macOS and Linux.

**Your videos stay on your computer.** The labeler runs on your own machine and shows itself in your
web browser, but nothing is sent over the internet. It never changes, moves or copies your videos.

---

## 1. Install (once)

You need an internet connection for this part only. It takes about five minutes.

### Step 1: open a terminal

A terminal is a window where you type a command and press Enter.

- **Windows:** press the Windows key, type `PowerShell`, press Enter.
- **macOS:** press Cmd+Space, type `Terminal`, press Enter.
- **Linux (Ubuntu):** press Ctrl+Alt+T.

To paste into a terminal use right-click and Paste (on Ubuntu, Ctrl+Shift+V).

### Step 2: install `uv`

`uv` is the free tool that downloads the labeler and everything it needs. Paste the line for your
computer and press Enter.

Windows:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

macOS and Linux:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

When it finishes, **close the terminal and open a new one**. This matters: the new window is the
one that knows about `uv`.

### Step 3: install the labeler

Paste this and press Enter:

```bash
uv tool install git+https://github.com/holliwood8/wml-labeler
```

It is finished when you see a line that says `Installed 1 executable: wml-labeler`.

If it says `git` is missing: on Windows install [Git for Windows](https://git-scm.com/download/win)
(accept every default), on macOS click Install in the window that appears, on Ubuntu run
`sudo apt install git`. Then open a new terminal and repeat step 3.

### Step 4: put the icon on your desktop

Paste this and press Enter:

```bash
wml-labeler --desktop-icon
```

A **wml-labeler** icon appears on your desktop. You can close the terminal: you will not need it
again.

On Ubuntu, the first time, the icon may show a small cross or open as text. Right-click it and
choose **Allow Launching**. This is needed once.

## 2. Start the labeler (every time)

**Double-click the wml-labeler icon on your desktop.** After a few seconds your web browser opens on
the labeler.

- The labeler keeps running quietly in the background until the computer is restarted or you log
  out. Closing the browser tab does not stop it and never loses anything: your labels are saved as
  you make them. Double-click the icon again to get the page back.
- On Windows a small black window may flash for a moment when you double-click. That is normal.
- On macOS the icon is a file called `wml-labeler.command`; double-clicking it also opens a Terminal
  window, which you can close once the browser has opened.

**Without the icon:** open a terminal, type `wml-labeler` and press Enter. Started this way, the
labeler stops when you close the terminal window.

## 3. Label a video

### The first time

1. Type a name for your project (for example the name of the study) and click **Create project**.
   A project is simply a group of videos that share the same list of behaviours.
2. Click **＋ Add videos…**. Go to the folder that holds your videos, tick the ones you want and
   click **Add videos**. Most video files work (`.mp4`, `.avi`, `.mov`, `.mkv`, `.wmv`, …).

### Marking a behaviour

Each behaviour has a key, shown on its button under the video. To begin with:

| Key | Behaviour | Key | Behaviour |
|---|---|---|---|
| `1` | walking | `5` | grasping |
| `2` | standing | `6` | hand flapping |
| `3` | sitting | `7` | rocking |
| `4` | reaching | `8` | other |

1. Press **Space** to play the video.
2. When a behaviour starts, press its key. Its button lights up.
3. When the behaviour ends, press the same key again. A coloured bar appears on the timeline.

Two behaviours can be marked at the same time (walking and hand flapping, for example): each has its
own row on the timeline.

You can also draw a label directly: drag with the mouse along a behaviour's row on the timeline.

To be precise about where a behaviour starts or ends, pause and step one picture at a time with the
**←** and **→** keys (hold **Shift** to jump one second).

### Correcting a label

- **Select it:** click its bar on the timeline, or its line in the list on the right.
- **Move its start or end:** drag the edge of the bar. Or go to the right moment in the video and
  press `[` to set the start there, `]` to set the end there.
- **Delete it:** select it and press **Delete**.
- **Changed your mind:** **Ctrl+Z** undoes the last change, **Ctrl+Shift+Z** brings it back.

Everything is saved as you go. The top of the page says **✓ Saved** after each change. There is no
Save button to remember.

### Changing the list of behaviours

Click **Edit behaviours…** to rename a behaviour, change its colour or key, add a new one or remove
one. Removing a behaviour that already has labels asks you first, because its labels go with it.

### All the keys

| Key | What it does |
|---|---|
| `1` … `8` (the key on the button) | start / end that behaviour |
| Space | play / pause |
| ← → | one picture back / forward |
| Shift + ← → | one second back / forward |
| Home / End | start / end of the video |
| ↑ ↓ | select the previous / next label |
| `[` `]` | set the selected label's start / end to the current moment |
| L | play the selected label over and over (L again to stop) |
| Delete | delete the selected label |
| Esc | cancel a label you started, or deselect |
| Ctrl+Z, Ctrl+Shift+Z | undo, redo |
| Mouse wheel on the timeline | zoom in and out (Shift + wheel moves sideways; double-click the ruler to see the whole video again) |

The **Help** button in the labeler shows this list too.

## 4. Get your labels out

Click **⬇ Export** then **Labels (CSV)**. A file is saved to your Downloads folder. It opens in
Excel and has one line per label:

| Column | Meaning |
|---|---|
| `video` | the video file's name |
| `behavior` | the behaviour |
| `start_sec`, `end_sec`, `duration_sec` | when it starts and ends, and how long it lasts, in seconds |
| `start_frame`, `end_frame`, `n_frames` | the same in video pictures (frames), counted from 0. `end_frame` is the first frame after the label |

The other columns (`track`, `target`, `object`, `value`, `source`, …) are kept so the file has the
same layout as Lara's Labeler's; here they are always the same and can be ignored.

The file holds every video of the project, and you can export as often as you like: each export is
the complete, current list. **This CSV file is what you send to whoever analyses the labels.** It
contains file names and times only, no pictures.

## 5. Good to know

- **Where the labels live.** In a folder called `behavior-labels` in your home folder, one subfolder
  per project. To back up your work, copy that folder. To keep the labels somewhere else (a shared
  drive, say), make the icon with that folder, `wml-labeler "D:\gait labels" --desktop-icon`, or start the labeler
  from a terminal with `wml-labeler "D:\gait labels"`.
- **If you move or rename your videos,** the labeler says it cannot find them and shows **Find the
  videos…**. Point it at the folder they are in now. Your labels are kept.
- **Remove video…** takes a video and its labels out of the project. The video file itself is never
  deleted.
- **Getting a newer version:** `uv tool upgrade wml-labeler`, then restart the computer so the icon
  opens the new version.
- **Removing the labeler:** `uv tool uninstall wml-labeler` (your labels stay in
  `behavior-labels`).

## 6. If something goes wrong

| What you see | What to do |
|---|---|
| `wml-labeler: command not found` (or "not recognized") | Close the terminal, open a new one and try again. If it still fails, run `uv tool update-shell`, then open a new terminal. |
| `uv: command not found` | Step 2 did not finish, or the terminal was not reopened. Repeat step 2 and open a new terminal. |
| The page says it cannot connect | The labeler is not running (the computer was restarted, or the terminal was closed). Double-click the icon again. |
| Double-clicking the icon does nothing (Ubuntu) | Right-click the icon and choose **Allow Launching**, then double-click again. |
| A window says the port is used by another program | Restart the computer and double-click the icon again. |
| "… could not be read as a video" | The file is damaged or is not a video. Try opening it in a video player. |
| "In this video's format, jumping around can show a picture one frame off" | Labels still work, but a start or end may be one picture off in that file. A copy of the video saved as `.mp4` does not have the problem. |
| A video plays slowly | Very large videos are heavy. Lower the speed, or step with the arrow keys; labels are exact either way. |

---

## For developers

```bash
git clone https://github.com/holliwood8/wml-labeler
cd wml-labeler
uv sync
uv run pytest
uv run wml-labeler /path/to/labels --no-browser --port 8770
```

- `src/wml_labeler/app.py` is the FastAPI server, `web/index.html` the whole page.
- Frames are decoded from the original video with OpenCV and sent to the page as JPEGs, so no video
  is ever converted or copied. The tests check that frame numbers are exact on seven container and
  codec combinations.
- Labels are stored per video as Parquet, in the same per-frame layout as Lara's Labeler
  (`labels.py` is unchanged from it).

## Credit and licence

Based on [Lara's Labeler](https://github.com/talmolab/laras-labeler) by the Talmo Lab at the Salk
Institute, from which the label store, the project layout and the look come. BSD 3-Clause, the same
licence as the original; see [LICENSE](LICENSE).
