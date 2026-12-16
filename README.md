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
web browser. It never changes, moves, copies or deletes your videos, and it sends nothing about you,
your videos or your labels over the internet. The one thing it asks the internet is whether a newer
version of itself exists (see [Getting a newer version](#getting-a-newer-version)).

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

### Adding a whole folder

Instead of ticking videos one by one, go to a folder in **＋ Add videos…** and click **Add this whole
folder…**. Every video in it, and in the folders inside it, is added. The folder can be one trial's,
one participant's, or the whole study's:

```
Gait study/            ← choose this for the whole study
  P01/                 ← or this for one participant
    visit1/
      trial_02/        ← or this for one trial
        frontal.mp4
        sagittal.mp4
```

Before anything is added, the labeler shows what it made of the folders: which level is the
participants, which the sessions, which the trials, with examples. It reads this from the folders'
names (`P01`, `visit1`, `trial_02`) and from how they sit inside each other, and, for loose videos,
from the videos' own names (`P01_trial02_frontal.mp4`). **Check it, and correct it there if it read
them wrong.** Not every level has to exist.

What it settles on is saved with every label: the export has `participant`, `session`, `trial` and
`view` columns, and the video list on the page is grouped by participant. If videos are added to the
folder later, add the same folder again: only the new ones are added.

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
Save button to remember. The bottom of the page says which folder your labels are kept in.

### Changing the list of behaviours

Click **Edit behaviours…** to rename a behaviour, change its colour or key, add a new one or remove
one.

- **Removing a behaviour deletes every label made with it**, in all the videos of the project. The
  labeler asks you once more before it does, and it cannot be undone.
- Each behaviour has a **fixed id**, shown in grey beside it: a number and a short name
  (`5 · hand-flapping`). It is given when the behaviour is made and never changes, also when you
  rename the behaviour, and it is never given to another behaviour, also after this one is removed.
  The saved files use it, so the same behaviour is recognised in every export.
- Renaming is for correcting a name. To mark something different, add a new behaviour instead of
  renaming an old one.
- Working with other people on the same study? Agree on the list first, and add behaviours with the
  same names, so everyone's fixed ids match.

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

Click **⬇ Export** then **Labels for Excel (.xlsx)**. A file named after the project and the day
(`Gait_study-labels-2026-12-16.xlsx`) is saved to your Downloads folder. It has one line per label:

| Column | Meaning |
|---|---|
| `video` | the video file's name |
| `behavior` | the behaviour's name, as it is now |
| `behavior_code`, `behavior_id` | the behaviour's fixed id, as a short name and as a number: the same in every export, also after a rename |
| `start_sec`, `end_sec`, `duration_sec` | when it starts and ends, and how long it lasts, in seconds |
| `start_frame`, `end_frame`, `n_frames` | the same in video pictures (frames), counted from 0. `end_frame` is the first frame after the label |
| `video_folder` | the folder the video is in. Two videos can have the same file name (`patient01/walk.mp4`, `patient02/walk.mp4`): this tells them apart |
| `participant`, `session`, `trial`, `view`, `group` | what the video is, for videos added as a whole folder (see *Adding a whole folder*); empty for a level the folders do not have |
| `video_frames`, `video_fps`, `video_width`, `video_height`, `video_bytes` | which file the label was made on: how many pictures it has, how many a second, the picture's size and the file's size. Whoever uses the labels later can check they have the same file |

The other columns (`video_id`, `track`, `target`, `object`, `value`, `source`, …) are kept so the file
has the same layout as Lara's Labeler's; here they can be ignored.

The file holds every video of the project that has labels, and you can export as often as you like:
each export is the complete, current list. **This file is what you send to whoever analyses the
labels.** It contains file names, folder names and times only, no pictures. (If a file or folder name
identifies a patient, so does this file.)

The Excel file has a second sheet, **videos**: one line for every video of the project, also those
with no label, with how many labels each has and whether it is **finished** (see below).

**Labels as CSV** in the same menu gives the label list as plain text, for analysis programs.

### Finished videos

When you have labelled a video to its end, tick **Finished** beside the video's name. A ✓ then shows
in the list of videos, so you see what is left to do. It also answers a question the labels alone
cannot: a finished video with no labels means *watched, and none of the behaviours happened*, while
an unfinished one with no labels just has not been done yet. Untick it if you go back to the video.

### Keeping the labels with the videos

If you will hand the videos' folder to someone (on a drive, or a shared folder), the labels can go
with it: **⬇ Export** then **Save a copy beside the videos**. The labeler shows where it will write
and asks first. It then makes a folder named `wml-labels` inside the videos' folder, with two small
files named after the project (`gait-study-labels.csv` and `gait-study-videos.csv`). The videos are
not touched. It is a copy of the labels as they are at that moment: do it again after labelling more.
For a folder you added whole, the copy goes at the top of that folder; for a video added on its own,
into the folder it is in. On a folder you are only allowed to read, the labeler says it could not
save: use Export instead.

You do not have to export to have this list: the labeler keeps a copy, `labels.csv`, in each project's
folder and rewrites it after every change (see *Where the labels live* below).

## 5. Good to know

- **Where the labels live.** In a folder called `behavior-labels` in your home folder, one subfolder
  per project. The bottom of the labeler's page shows the folder, and **Open this folder** shows it in
  a window. In each project's folder:
  - `labels.csv` is the complete, current list of that project's labels, rewritten after every
    change. It opens in Excel. Look at it or copy it whenever you like; do not edit it (the labeler
    writes over it).
  - `videos.csv` is the list of that project's videos, kept the same way: one line each, with how
    many labels it has and whether it is finished.
  - `labels/` and `project.json` are the labeler's own working files. Leave them as they are.

  **To back up your work, copy the `behavior-labels` folder.** Nothing is written beside your
  videos unless you ask for it with **Save a copy beside the videos**.
- **Keeping the labels somewhere else** (a drive that is backed up, say): make the icon with that
  folder, `wml-labeler "D:\gait labels" --desktop-icon`, or start the labeler from a terminal with
  `wml-labeler "D:\gait labels"`.
- **One labeler per labels folder.** If the folder is on a shared drive, only one person can label in
  it at a time: a second labeler says the folder is in use and does not start, so nobody's labels are
  written over. To label at the same time, each person uses their own folder.
- **If you move or rename your videos,** the labeler says it cannot find them and shows **Find the
  videos…**. Point it at the folder they are in now. Your labels are kept.
- **Remove video…** takes a video and its labels out of the project. The video file itself is never
  deleted.
- <a id="getting-a-newer-version"></a>**Getting a newer version.** When there is one, the **Update**
  button at the top of the page turns yellow and says **⬆ Update available**. Click it, then **Update
  now**. The labeler stops, updates, starts again and the page comes back, in about a minute. It needs
  the internet; your labels and videos are not touched. Clicking **Update** at any time checks there
  and then. (To know, the labeler asks GitHub at most once an hour which version is the newest. Nothing
  else is sent. To switch even that off, start it with `wml-labeler --no-update-check`: the button
  then only checks when you click it.) By hand, in a terminal: `uv tool upgrade wml-labeler`, then
  restart the computer.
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
| "The labels folder … is in use on …" | Someone else has the labeler open on the same folder (a shared drive). Wait until they have closed it, or use a folder of your own. If nobody has it open, wait two minutes and try again. |
| The update "did not work" | Usually no internet. Nothing is lost and the labeler still works. Try again later; the file `update.log` in your labels folder says what happened. |
| After **Find the videos…** some are "still missing" | Two of your videos have the same file name and the labeler could not tell which is which. Point it at the folder that holds their folders (the one with `patient01`, `patient02`, … in it), keeping those folder names as they were. |
| "… could not be read as a video" | The file is damaged or is not a video. Try opening it in a video player. |
| "This video's format cannot be jumped around in…" | Some formats (`.mpg`, `.mpeg`) can only be read from the beginning. Labels are exact, but going back in a long video is slow. A copy of the video saved as `.mp4` is fast. |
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
- `folders.py` reads a folder for what it is (participant / session / trial levels, by name then by
  position). Each video keeps its `fields`, its place in the folder (`rel`) and the folder
  (`source_root`) in `project.json`; a moved folder is found again by `rel`.
- Frames are decoded from the original video with OpenCV and sent to the page as JPEGs, so no video
  is ever converted or copied. The tests check that frame numbers are exact on seven container and
  codec combinations.
- Labels are stored per video as Parquet, in the same per-frame layout as Lara's Labeler, so a
  project opens there too (`labels.py` is its file, plus a lock, saves that replace the file in one
  step, and `replace_lane`). After every change the project's bouts are also written to `labels.csv`.
- One labeler per labels folder: `lock.py`. Updating from the page: `update.py` (`git ls-remote`
  against the commit recorded at install, then `uv tool upgrade` from a script once the server has
  stopped). **Whatever is on `main` is what collaborators get when they click Update.**

## Credit and licence

Based on [Lara's Labeler](https://github.com/talmolab/laras-labeler) by the Talmo Lab at the Salk
Institute, from which the label store, the project layout and the look come. BSD 3-Clause, the same
licence as the original; see [LICENSE](LICENSE).
