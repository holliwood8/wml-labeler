"""Adding a whole folder: find its videos, and work out what the folders mean.

A study's videos usually sit in folders that say what each one is::

    gait study/                 the folder chosen           (the study)
      P01/                      first level of folders      participant
        visit1/                 second level                session
          trial_02/             third level                 trial
            frontal.mp4         the video                   (view: frontal)

Any part can be missing, and the folder chosen can be any of them: one participant's folder, one
trial's, or a folder of loose videos whose names say it all (``P01_trial02_frontal.mp4``). ``scan``
looks at the names and at how deep the videos are, and proposes what each level is. It is a proposal:
the page shows it, with examples, and the person corrects it before anything is added.

What a video is then travels with it (``fields``: participant, session, trial, view, group), into the
project's file and into every export, as columns of their own.
"""

from __future__ import annotations

import re
from pathlib import Path

from .project import VIDEO_EXTS, slugify

#: what a level of folders can be, outermost first. "group" is any other folder worth keeping (a
#: condition, a site); "ignore" is one that says nothing (``videos/``, ``raw/``).
ROLES = ("participant", "session", "trial")
CHOICES = (*ROLES, "group", "ignore")
FIELDS = (*ROLES, "view", "group")
MAX_VIDEOS, MAX_DEPTH = 3000, 6

_NAMES = {
    "participant": r"(?:p|pt|pat|patient|participant|sub|subj|subject|s|id|child|case|ctrl|control)[-_ ]?\d+[a-z]?",
    "session": r"(?:ses|sess|session|visit|day|v|d|week|wk|tp|timepoint)[-_ ]?\d+|(?:pre|post|baseline|followup|follow-up)(?:[-_ ]?\d+)?",
    "trial": r"(?:trial|tr|t|run|take|walk|rep|pass|block|task)[-_ ]?\d+[a-z]?",
}
_VIEW = r"cam(?:era)?[-_ ]?\w{1,3}|frontal|front|sagittal|lateral|side|back|rear|top|overhead|left|right"
_SAYS_NOTHING = {"video", "videos", "raw", "data", "recordings", "media", "clips", "mp4", "avi"}


def role_of(name: str) -> str | None:
    """What a folder's (or a piece of a file's) name says it is, or None."""
    for role, pattern in _NAMES.items():
        if re.fullmatch(pattern, name.strip(), re.IGNORECASE):
            return role
    return None


def find_videos(root: Path) -> list[Path]:
    """Every video under ``root``, in order, hidden folders left out."""
    out: list[Path] = []
    stack = [(root, 0)]
    while stack:
        d, depth = stack.pop()
        try:
            entries = sorted(d.iterdir(), key=lambda e: e.name.lower())
        except OSError:
            continue
        for e in entries:
            if e.name.startswith((".", "$")):
                continue
            try:
                if e.is_dir():
                    if depth < MAX_DEPTH:
                        stack.append((e, depth + 1))
                elif e.suffix.lower() in VIDEO_EXTS:
                    out.append(e)
            except OSError:
                continue
        if len(out) > MAX_VIDEOS:
            raise ValueError(f"there are more than {MAX_VIDEOS} videos in this folder: add it a part at a time")
    return sorted(out, key=lambda p: [x.lower() for x in p.relative_to(root).parts])


def guess(root_name: str, levels: list[list[str]], root_is: str | None = "") -> tuple[str | None, list[str]]:
    """(what the chosen folder itself is, what each level of folders inside it is).

    Names decide where they can (most of a level's folders are called like participants: it is the
    participants). Where they do not, position does: the levels left are, from the outside in,
    participant, session, trial, the deepest being the trial when there are too few to be all three."""
    root = role_of(root_name) if root_is == "" else (root_is if root_is in ROLES else None)
    k = len(levels)
    left = list(ROLES[ROLES.index(root) + 1:]) if root else list(ROLES)
    if k == 0:
        roles = []
    elif k >= len(left):
        roles = ["group"] * (k - len(left)) + left
    elif k == 1:
        roles = [left[-1] if root else left[0]]
    else:
        roles = [left[0], *left[1:][-(k - 1):]]
    sure = [False] * k
    for i, names in enumerate(levels):
        said = [role_of(n) for n in names]
        for role in ROLES:
            if role != root and said.count(role) > 0.6 * len(names):
                roles[i], sure[i] = role, True
        if not sure[i] and all(n.lower() in _SAYS_NOTHING for n in names):
            roles[i], sure[i] = "ignore", True
    for role in ROLES:      # a role belongs to one level: the one whose names said so, else the deepest
        at = [i for i, r in enumerate(roles) if r == role]
        keep = next((i for i in reversed(at) if sure[i]), at[-1] if at else None)
        for i in at:
            if i != keep:
                roles[i] = "group"
    return root, roles


def above(root: Path, root_role: str | None) -> dict[str, str]:
    """What the folders ABOVE the chosen one say: choosing one trial's folder inside ``P02/visit1/``
    still makes it P02's, visit1's. Only names that say so plainly count, and only outer roles."""
    out: dict[str, str] = {}
    outer = list(ROLES[: ROLES.index(root_role)]) if root_role in ROLES else list(ROLES)
    for folder in list(root.parents)[:3]:
        role = role_of(folder.name)
        if role in outer:
            out[role] = folder.name
            outer = outer[: outer.index(role)]
    return out


def fields_of(root_name: str, root_role: str | None, roles: list[str], rel: Path, from_names: bool = True,
              known: dict | None = None) -> dict:  # fmt: skip
    """What one video is, from the folders it is in and (``from_names``) from its own name."""
    out: dict[str, str] = dict(known or {})
    groups: list[str] = []
    if root_role in ROLES:
        out[root_role] = root_name
    for i, folder in enumerate(rel.parts[:-1]):
        role = roles[i] if i < len(roles) else "group"
        if role in ROLES:
            out.setdefault(role, folder)
        elif role == "group":
            groups.append(folder)
    if from_names:
        for piece in re.split(r"[_\-. ]+", rel.stem):
            role = role_of(piece)
            if role and role not in out:
                out[role] = piece
            elif re.fullmatch(_VIEW, piece, re.IGNORECASE) and "view" not in out:
                out["view"] = piece
    if groups:
        out["group"] = "/".join(groups)
    return out


def scan(root: Path, root_role: str | None = "", roles: list[str] | None = None, from_names: bool = True) -> dict:
    """What is in a folder and what it seems to be. ``root_role`` and ``roles`` are the person's
    corrections of the proposal ("" / None: propose)."""
    videos = find_videos(root)
    if not videos:
        raise ValueError("there are no videos in this folder or in the folders inside it")
    rels = [v.relative_to(root) for v in videos]
    depth = max(len(r.parts) - 1 for r in rels)
    levels = [sorted({r.parts[i] for r in rels if len(r.parts) - 1 > i}, key=str.lower) for i in range(depth)]
    g_root, g_roles = guess(root.name, levels, root_role)
    if root_role == "":
        root_role = g_root
    if roles is None or len(roles) != depth or any(r not in CHOICES for r in roles):
        roles = g_roles
    if root_role not in ROLES:
        root_role = None
    known = above(root, root_role)
    # a video's id says where it is from the participant down, so two folders added apart never clash
    lead = [known[r] for r in ROLES if r in known] + ([root.name] if root_role else [])
    out_videos, used = [], set()
    for v, rel in zip(videos, rels, strict=True):
        vid = base = slugify("-".join([*lead, *rel.with_suffix("").parts]))
        i = 2
        while vid in used:
            vid, i = f"{base}-{i}", i + 1
        used.add(vid)
        out_videos.append({"path": str(v), "rel": rel.as_posix(), "name": v.name, "video_id": vid,
                           "fields": fields_of(root.name, root_role, roles, rel, from_names, known)})
    count = {f: len({v["fields"][f] for v in out_videos if f in v["fields"]}) for f in FIELDS}
    # sessions and trials are counted per participant: three people with two visits each is six sessions
    for i, role in enumerate(ROLES[1:], 1):
        count[role] = len({tuple(v["fields"].get(r) for r in ROLES[: i + 1]) for v in out_videos if role in v["fields"]})
    named = any(set(fields_of(root.name, root_role, roles, r, True)) != set(fields_of(root.name, root_role, roles, r, False)) for r in rels)
    kind = root_role or ("trial" if depth == 0 and count["participant"] <= 1 and count["trial"] <= 1 and len(videos) > 1 and not named
                         else "videos" if depth == 0 else "study")
    return {"root": str(root), "root_name": root.name, "root_role": root_role, "kind": kind, "n_videos": len(videos),
            "levels": [{"role": roles[i], "n": len(names), "examples": names[:4]} for i, names in enumerate(levels)],
            "above": known, "count": count, "names_say_something": named, "from_names": from_names, "videos": out_videos}
