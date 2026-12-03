"""
Public demo mode (SONARR_ANALYZER_DEMO=1): a made-up Sonarr library, so the demo never
talks to a real Sonarr. Only the raw Sonarr data is invented; every number the app
shows still comes from the real analysis code (run_analysis on a FakeSonarr).
"""

import math
import random
from dataclasses import dataclass
from typing import Dict, List, Sequence, Tuple

MB = 1024**2
GB = 1024**3

# Shape of a real ~700-series library. Every option's last item is its share of series.
# Codec: Sonarr's name and median MB/minute, so older codecs come out bigger and the
# re-encode estimates have work to do.
CODECS = (("x265", 14.0, 0.655), ("h264", 21.0, 0.31), ("AV1", 13.0, 0.03), ("XviD", 8.0, 0.005))
MB_PER_MIN_SPREAD = 0.4  # sigma of the log-normal around each codec's median
RESOLUTIONS = ((720, 0.6, 0.15), (1080, 1.0, 0.75), (2160, 2.0, 0.10))  # size factor
EPISODE_BUCKETS = (
    (1, 10, 0.365),
    (11, 25, 0.335),
    (26, 60, 0.175),
    (61, 150, 0.085),
    (151, 400, 0.04),
)
RUNTIMES = ((22, 24, 0.3), (42, 48, 0.5), (55, 62, 0.2))  # minutes; averages ~41
DECADES = ((1980, 0.013), (1990, 0.063), (2000, 0.088), (2010, 0.227), (2020, 0.609))
CONTINUING = 0.25
LAST_YEAR = 2026
SEASON_LENGTH = 10

# Invented words and places, so titles don't name real shows
ADJECTIVES = (
    "Amber",
    "Hollow",
    "Quiet",
    "Copper",
    "Glass",
    "Paper",
    "Velvet",
    "Northern",
    "Salt",
    "Brass",
    "Gentle",
    "Restless",
    "Silver",
    "Distant",
    "Crooked",
    "Painted",
    "Sunken",
    "Wandering",
    "Patient",
    "Borrowed",
    "Second",
    "Tidal",
    "Rusted",
    "Woven",
    "Kindred",
)
NOUNS = (
    "Harbor",
    "Orchard",
    "Meridian",
    "Lighthouse",
    "Atlas",
    "Foundry",
    "Garden",
    "Signal",
    "Archive",
    "Bridge",
    "Ledger",
    "Compass",
    "Lantern",
    "Quarry",
    "Canal",
    "Observatory",
    "Greenhouse",
    "Ferry",
    "Workshop",
    "Almanac",
    "Parish",
    "Terrace",
    "Telegraph",
    "Mill",
)
PLACES = (
    "Wexmoor",
    "Calder Bay",
    "Port Ellery",
    "Thistlewick",
    "Marrowdale",
    "Linden Cross",
    "Oxbury",
    "Fenwick Hill",
    "Saltmarsh",
    "Ravensholm",
    "Brindle",
    "Kestrel Point",
)
PLACE_SUFFIXES = ("Station", "Files", "Nights", "Diaries", "Society", "Rescue", "Line", "Club")


@dataclass
class DemoSeries:
    """One series as the demo models it; its episode files are derived from these fields."""

    id: int
    title: str
    year: int
    status: str
    codec: str  # Sonarr's videoCodec name, e.g. "x265"
    resolution: int
    runtime_min: float
    mb_per_min: float
    episodes: int


def _pick(rng: random.Random, options: Sequence[Tuple]) -> Tuple:
    """One of `options`, weighted by each option's last item."""
    return rng.choices(options, weights=[o[-1] for o in options])[0]


def _title(rng: random.Random) -> str:
    form = rng.random()
    if form < 0.4:
        return f"The {rng.choice(ADJECTIVES)} {rng.choice(NOUNS)}"
    if form < 0.7:
        return f"{rng.choice(PLACES)} {rng.choice(PLACE_SUFFIXES)}"
    if form < 0.85:
        return f"{rng.choice(NOUNS)} of {rng.choice(PLACES)}"
    return f"{rng.choice(ADJECTIVES)} {rng.choice(NOUNS)}s"


def make_series(rng: random.Random, series_id: int, title: str) -> DemoSeries:
    codec, median, _ = _pick(rng, CODECS)
    if codec == "XviD":
        resolution, factor = 480, 1.0
    else:
        resolution, factor, _ = _pick(rng, RESOLUTIONS)
    low, high, _ = _pick(rng, EPISODE_BUCKETS)
    rt_low, rt_high, _ = _pick(rng, RUNTIMES)
    decade, _ = _pick(rng, DECADES)
    return DemoSeries(
        id=series_id,
        title=title,
        year=min(decade + rng.randint(0, 9), LAST_YEAR),
        status="continuing" if rng.random() < CONTINUING else "ended",
        codec=codec,
        resolution=resolution,
        runtime_min=rng.uniform(rt_low, rt_high),
        mb_per_min=rng.lognormvariate(math.log(median), MB_PER_MIN_SPREAD) * factor,
        episodes=rng.randint(low, high),
    )


def make_library(count: int, seed: int) -> List[DemoSeries]:
    """`count` series with unique invented titles; the same seed gives the same library."""
    rng = random.Random(seed)
    titles: List[str] = []
    seen = set()
    while len(titles) < count:
        title = _title(rng)
        if title not in seen:
            seen.add(title)
            titles.append(title)
    return [make_series(rng, i + 1, title) for i, title in enumerate(titles)]


def _runtime_str(minutes: float) -> str:
    """Sonarr's mediaInfo.runTime: "mm:ss", or "h:mm:ss" from an hour."""
    hours, rest = divmod(int(round(minutes * 60)), 3600)
    mins, secs = divmod(rest, 60)
    return f"{hours}:{mins:02d}:{secs:02d}" if hours else f"{mins}:{secs:02d}"


def episode_files(series: DemoSeries) -> List[Dict]:
    """Sonarr /episodefile records. Each episode varies a little, the same way every time."""
    quality = "DVD" if series.resolution == 480 else f"WEBDL-{series.resolution}p"
    files = []
    for i in range(series.episodes):
        rng = random.Random(series.id * 100_003 + i)
        runtime = series.runtime_min * rng.uniform(0.95, 1.05)
        size = int(series.mb_per_min * runtime * rng.uniform(0.9, 1.1) * MB)
        season, episode = divmod(i, SEASON_LENGTH)
        files.append(
            {
                "id": series.id * 10_000 + i,
                "seriesId": series.id,
                "seasonNumber": season + 1,
                "relativePath": f"Season {season + 1:02d}/S{season + 1:02d}E{episode + 1:02d}.mkv",
                "size": size,
                "quality": {"quality": {"name": quality, "resolution": series.resolution}},
                "mediaInfo": {"videoCodec": series.codec, "runTime": _runtime_str(runtime)},
            }
        )
    return files


class FakeSonarr:
    """
    Stands in for SonarrClient with the four calls run_analysis makes. The library sits
    on one disk of `disk_total_gb`, which also holds `other_gb` of non-library data.
    """

    ROOT = "/data/tv"

    def __init__(self, series: List[DemoSeries], disk_total_gb: float, other_gb: float):
        self.series = series
        self.disk_total_gb = disk_total_gb
        self.other_gb = other_gb
        self._files = {s.id: episode_files(s) for s in series}

    def get_series(self) -> List[Dict]:
        return [
            {
                "id": s.id,
                "title": s.title,
                "year": s.year,
                "status": s.status,
                "statistics": {
                    "episodeFileCount": len(self._files[s.id]),
                    "sizeOnDisk": sum(f["size"] for f in self._files[s.id]),
                },
            }
            for s in self.series
        ]

    def get_episode_files(self, series_id: int) -> List[Dict]:
        return self._files[series_id]

    def get_disk_space(self) -> List[Dict]:
        used = sum(f["size"] for files in self._files.values() for f in files)
        total = int(self.disk_total_gb * GB)
        free = max(0, total - int(self.other_gb * GB) - used)
        return [{"path": "/data", "totalSpace": total, "freeSpace": free}]

    def get_root_folders(self) -> List[Dict]:
        return [{"path": self.ROOT}]
