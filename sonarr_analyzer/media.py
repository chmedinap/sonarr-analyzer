"""
Helpers for Sonarr media metadata: codec names, runtimes and disk usage.
"""

import re
from dataclasses import dataclass
from typing import Dict, List, Optional

# Sonarr reports encoder or format names ("x265", "h265", "HEVC"); group them by codec
_CODEC_ALIASES = {
    "x265": "HEVC",
    "h265": "HEVC",
    "hevc": "HEVC",
    "x264": "H.264",
    "h264": "H.264",
    "avc": "H.264",
    "av1": "AV1",
    "vp9": "VP9",
    "xvid": "XviD",
    "divx": "DivX",
    "mpeg2": "MPEG-2",
    "mpeg-2": "MPEG-2",
    "mpeg2video": "MPEG-2",
    "vc1": "VC-1",
    "vc-1": "VC-1",
}

# Modern codecs: a series already in one of these is a re-encode *target*, not a source
EFFICIENT_CODECS = frozenset({"HEVC", "AV1"})


def normalize_codec(name: Optional[str]) -> str:
    if not name or not str(name).strip():
        return "Unknown"
    key = str(name).strip().lower()
    return _CODEC_ALIASES.get(key, str(name).strip())


def parse_runtime_minutes(runtime: Optional[str]) -> Optional[float]:
    """Sonarr runTime ("48:24" = mm:ss, "1:02:03" = h:mm:ss) to minutes."""
    if not runtime:
        return None
    parts = str(runtime).strip().split(":")
    if len(parts) not in (2, 3) or not all(p.isdigit() for p in parts):
        return None
    seconds = 0
    for part in parts:
        seconds = seconds * 60 + int(part)
    return seconds / 60 if seconds > 0 else None


@dataclass
class DiskUsage:
    """Combined size of the disks that hold the library's root folders."""

    total_bytes: int
    free_bytes: int
    paths: List[str]

    @property
    def total_gb(self) -> float:
        return self.total_bytes / 1024**3

    @property
    def free_gb(self) -> float:
        return self.free_bytes / 1024**3


def _norm_path(path: str) -> str:
    p = (path or "").replace("\\", "/").rstrip("/") or "/"
    # Windows paths are case-insensitive
    return p.lower() if re.match(r"^[A-Za-z]:", p) else p


def library_disk_usage(disks: List[Dict], root_folders: List[Dict]) -> Optional[DiskUsage]:
    """
    Map each root folder to the disk that holds it (longest matching mount path) and
    sum those disks, so unrelated mounts such as "/" or "/config" are not counted.
    """
    chosen: Dict[str, Dict] = {}
    for root in root_folders:
        root_path = _norm_path(root.get("path", ""))
        best, best_len = None, -1
        for disk in disks:
            disk_path = _norm_path(disk.get("path", ""))
            contains = (
                disk_path == "/" or root_path == disk_path or root_path.startswith(disk_path + "/")
            )
            if contains and len(disk_path) > best_len:
                best, best_len = disk, len(disk_path)
        if best is not None:
            chosen[_norm_path(best.get("path", ""))] = best
    if not chosen:
        return None
    return DiskUsage(
        total_bytes=sum(int(d.get("totalSpace") or 0) for d in chosen.values()),
        free_bytes=sum(int(d.get("freeSpace") or 0) for d in chosen.values()),
        paths=sorted(d.get("path", "") for d in chosen.values()),
    )
