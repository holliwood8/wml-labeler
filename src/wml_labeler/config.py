"""Runtime settings: what the command line passes in for this process."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass
class Settings:
    projects_root: Path
    host: str = "127.0.0.1"
    port: int = 8760
    frame_cache_size: int = 600
    jpeg_quality: int = 85
    update_check: bool = True   # may the labeler ask the repository whether a newer version exists
