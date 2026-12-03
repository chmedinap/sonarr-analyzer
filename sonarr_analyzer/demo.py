"""
Public demo mode (SONARR_ANALYZER_DEMO=1): a made-up Sonarr library, so the demo never
talks to a real Sonarr. Only the raw Sonarr data is invented; every number the app
shows still comes from the real analysis code (run_analysis on a FakeSonarr).

`python -m sonarr_analyzer.demo` runs before the web app on every start: it refuses a
data directory with real data, otherwise wipes the demo's and generates it again.
"""

import math
import random
import secrets
import sys
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from sonarr_analyzer import config
from sonarr_analyzer.analysis import run_analysis
from sonarr_analyzer.auth import UserManager
from sonarr_analyzer.security import TokenManager
from sonarr_analyzer.storage import DATE_FORMAT, HistoryDatabase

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
ADJECTIVES = tuple(
    "Amber Hollow Quiet Copper Glass Paper Velvet Northern Salt Brass Gentle Restless Silver "
    "Distant Crooked Painted Sunken Wandering Patient Borrowed Second Tidal Rusted Woven "
    "Kindred".split()
)
NOUNS = tuple(
    "Harbor Orchard Meridian Lighthouse Atlas Foundry Garden Signal Archive Bridge Ledger "
    "Compass Lantern Quarry Canal Observatory Greenhouse Ferry Workshop Almanac Parish Terrace "
    "Telegraph Mill".split()
)
PLACES = tuple(
    "Wexmoor,Calder Bay,Port Ellery,Thistlewick,Marrowdale,Linden Cross,Oxbury,Fenwick Hill,"
    "Saltmarsh,Ravensholm,Brindle,Kestrel Point".split(",")
)
PLACE_SUFFIXES = tuple("Station Files Nights Diaries Society Rescue Line Club".split())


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
    episodes: int  # at the latest analysis
    # Its year in the demo, in weeks since the first analysis
    added: int = 0
    removed: Optional[int] = None
    reencoded: Optional[int] = None  # the week its H.264 files became HEVC
    gained: int = 0  # episodes added during the year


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
    return f"{rng.choice(ADJECTIVES)} {_plural(rng.choice(NOUNS))}"


def _plural(noun: str) -> str:
    if noun.endswith("y"):
        return noun[:-1] + "ies"
    if noun.endswith(("s", "sh", "ch", "x")):
        return noun + "es"
    return noun + "s"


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

    def __init__(
        self,
        series: List[DemoSeries],
        disk_total_gb: float,
        other_gb: float,
        previous: Optional["FakeSonarr"] = None,
    ):
        self.series = series
        self.disk_total_gb = disk_total_gb
        self.other_gb = other_gb
        # Reuse the files of series that haven't changed since `previous` (the analysis before)
        before = {s.id: s for s in previous.series} if previous else {}
        self._files = {
            s.id: previous._files[s.id] if before.get(s.id) == s else episode_files(s)
            for s in series
        }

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


# ---------------------------------------------------------------------------
# A year of history
# ---------------------------------------------------------------------------

WEEKS = 52  # the history spans a year, the latest analysis a couple of hours ago
EVERY_WEEKS = 2  # weekly took ~22 s to seed on a Mac; keep startup short on a small server
MANUAL_SHARE = 0.2  # the rest look scheduled


@dataclass(frozen=True)
class Profile:
    """One demo instance and how its library changes over the year."""

    name: str
    seed: int
    start_series: int  # at the first analysis, including the ones deleted later
    end_series: int  # at the latest analysis
    removed: int  # series deleted during the year
    reencoded: int  # H.264 series re-encoded to HEVC in one batch
    remuxes: int  # huge 4K remuxes added during the year: the obvious outliers
    other_gb: float  # non-library data on the library's disk
    free_end_gb: float  # free space at the latest analysis (sets the disk size)
    runtime: Optional[Tuple[float, float]] = None  # episode length override, minutes


PROFILES = (
    Profile("media-server", 11, 380, 580, 6, 15, 3, other_gb=6000, free_end_gb=7000),
    Profile("anime", 23, 90, 170, 3, 12, 1, other_gb=900, free_end_gb=250, runtime=(22, 25)),
)


@lru_cache(maxsize=None)
def _timeline(profile: Profile) -> Tuple[DemoSeries, ...]:
    """Every series the instance ever had, as it is at the end, with its year's events."""
    rng = random.Random(profile.seed)
    series = make_library(profile.end_series + profile.removed, profile.seed)
    if profile.runtime:
        series = [replace(s, runtime_min=rng.uniform(*profile.runtime)) for s in series]
    rng.shuffle(series)
    initial, newcomers = series[: profile.start_series], series[profile.start_series :]
    gone = initial[: profile.removed]
    kept = initial[profile.removed :]

    events: Dict[int, Dict] = {s.id: {} for s in series}
    for s in gone:
        events[s.id]["removed"] = rng.randint(8, WEEKS - 4)
    for s in newcomers:
        events[s.id]["added"] = rng.randint(1, WEEKS)
    for s in newcomers[: profile.remuxes]:
        # Short series: a long one at remux bitrates would be a terabyte jump in the chart
        mb, episodes = rng.uniform(70, 110), rng.randint(6, 24)
        events[s.id].update(codec="x265", resolution=2160, mb_per_min=mb, episodes=episodes)
    batch = rng.randint(WEEKS // 2, WEEKS - 6)
    hevc = [s for s in kept if s.codec == "x265"]
    for s in rng.sample(hevc, profile.reencoded):
        events[s.id]["reencoded"] = batch
    for s in kept:
        if s.status == "continuing" and s.episodes > 2:
            events[s.id]["gained"] = rng.randint(1, min(16, s.episodes - 1))
    return tuple(replace(s, **events[s.id]) for s in sorted(series, key=lambda s: s.id))


def library_at(profile: Profile, week: int) -> List[DemoSeries]:
    """The instance's library `week` weeks after the first analysis (WEEKS = the latest)."""
    library = []
    for s in _timeline(profile):
        if s.added > week or (s.removed is not None and s.removed <= week):
            continue
        s = replace(s, episodes=s.episodes - round(s.gained * (1 - week / WEEKS)))
        if s.reencoded is not None and week < s.reencoded:
            s = replace(s, codec="h264", mb_per_min=s.mb_per_min * 2)
        library.append(s)
    return library


def _library_gb(series: List[DemoSeries]) -> float:
    return sum(f["size"] for s in series for f in episode_files(s)) / GB


def seed_history(db: HistoryDatabase, user_id: int, now: datetime) -> None:
    """Save a year of analyses for every profile, the latest about two hours before `now`."""
    latest = now.replace(second=0, microsecond=0) - timedelta(hours=2)
    for profile in PROFILES:
        rng = random.Random(profile.seed)
        disk_gb = _library_gb(library_at(profile, WEEKS)) + profile.other_gb + profile.free_end_gb
        fake = None
        for week in range(0, WEEKS + 1, EVERY_WEEKS):
            fake = FakeSonarr(library_at(profile, week), disk_gb, profile.other_gb, fake)
            result = run_analysis(fake, max_workers=1)
            # A real run takes seconds (one request per series), not the fake's milliseconds
            result.duration_s = 1 + len(fake.series) / 100 * rng.uniform(0.8, 1.4)
            manual = rng.random() < MANUAL_SHARE
            db.save_result(
                user_id,
                result,
                (latest - timedelta(weeks=WEEKS - week)).strftime(DATE_FORMAT),
                profile.name,
                source="manual" if manual else "scheduled",
                triggered_by="demo" if manual else None,
            )


# ---------------------------------------------------------------------------
# Startup: guard and seed
# ---------------------------------------------------------------------------

MARKER = ".demo"  # in the data directory: everything there is the demo's to delete
DEMO_USER = "demo"
# Never contacted (.invalid can't resolve); the instances just need a saved connection
FAKE_URL = "http://sonarr.invalid:8989"


class RealDataError(Exception):
    """The data directory holds something the demo didn't create."""


def _demo_files() -> List[Path]:
    dbs = [config.users_db_path(), config.tokens_db_path(), config.history_db_path()]
    files = [Path(db + suffix) for db in dbs for suffix in ("", "-journal", "-wal", "-shm")]
    return files + [Path(config.master_key_path())]


def prepare(now: datetime) -> None:
    """
    Wipe and regenerate the demo's data in the data directory, dated up to `now`.
    Raises RealDataError, before touching anything, unless the directory is empty or
    carries the demo's marker.
    """
    data = config.data_dir()
    data.mkdir(parents=True, exist_ok=True)
    marker = data / MARKER
    if any(data.iterdir()) and not marker.exists():
        raise RealDataError(
            f"{data.resolve()} is not demo data: demo mode only starts on an empty data directory "
            "or one it created. Never point SONARR_ANALYZER_DEMO=1 at a real install."
        )
    # Marker first: if seeding fails halfway, the next start may still clean up
    marker.write_text("Sonarr Analyzer demo data: deleted and regenerated on every start.\n")
    for path in _demo_files():
        path.unlink(missing_ok=True)

    users = UserManager(config.users_db_path())
    # Nobody signs in with it: the web app enters as this user, and the API is off
    ok, message = users.create_user(DEMO_USER, secrets.token_urlsafe(32))
    if not ok:
        raise RuntimeError(message)
    user_id = users.get_user_by_username(DEMO_USER)["id"]
    tokens = TokenManager(config.tokens_db_path(), config.master_key_path())
    for profile in PROFILES:
        ok, message = tokens.save_token(user_id, FAKE_URL, secrets.token_hex(16), profile.name)
        if not ok:
            raise RuntimeError(message)
    seed_history(HistoryDatabase(config.history_db_path()), user_id, now)


def main() -> int:
    if not config.demo_enabled():
        print("This only runs in demo mode (SONARR_ANALYZER_DEMO=1).", file=sys.stderr)
        return 1
    try:
        tls = config.tls_mode()
    except ValueError:
        tls = "invalid"
    if tls != "none":
        # The edge terminates TLS; the demo serves plain HTTP on loopback
        print("Demo mode needs SONARR_ANALYZER_TLS=none (or unset).", file=sys.stderr)
        return 1
    try:
        prepare(datetime.now())
    except RealDataError as e:
        print(f"Demo mode refused to start: {e}", file=sys.stderr)
        return 1
    names = ", ".join(p.name for p in PROFILES)
    print(f"Demo data ready: user '{DEMO_USER}', instances {names}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
