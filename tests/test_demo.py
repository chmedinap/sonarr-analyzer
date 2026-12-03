"""
Tests for the public demo's made-up library (sonarr_analyzer.demo).
"""

from datetime import datetime, timedelta

import pandas as pd
import pytest

from sonarr_analyzer import config, demo
from sonarr_analyzer.analysis import METRIC_PER_MINUTE, run_analysis
from sonarr_analyzer.auth import UserManager
from sonarr_analyzer.demo import PROFILES, FakeSonarr, library_at, make_library, seed_history
from sonarr_analyzer.overview import load_overview
from sonarr_analyzer.security import TokenManager
from sonarr_analyzer.storage import HistoryDatabase
from sonarr_analyzer.ui.library import staleness_warning

N = 600


@pytest.fixture(scope="module")
def library():
    return make_library(N, seed=7)


@pytest.fixture(scope="module")
def result(library):
    return run_analysis(FakeSonarr(library, disk_total_gb=30_000, other_gb=4_000))


def test_demo_mode_is_off_unless_set(monkeypatch):
    monkeypatch.delenv("SONARR_ANALYZER_DEMO", raising=False)
    assert not config.demo_enabled()
    monkeypatch.setenv("SONARR_ANALYZER_DEMO", "0")
    assert not config.demo_enabled()
    monkeypatch.setenv("SONARR_ANALYZER_DEMO", "1")
    assert config.demo_enabled()


def test_runs_through_the_real_analysis(result):
    assert result.failed_series == []
    assert len(result.analysis_df) == N
    assert result.stats["metric"] == METRIC_PER_MINUTE
    assert result.stats["outlier_count"] > 0
    assert result.candidate_count > 0 and result.recoverable_gb > 0
    library_gb = result.analysis_df["total_size_gb"].sum()
    assert result.disk.total_gb == pytest.approx(30_000)
    assert result.disk.free_gb == pytest.approx(30_000 - 4_000 - library_gb)


def test_series_statistics_match_their_files(library):
    fake = FakeSonarr(library, disk_total_gb=30_000, other_gb=0)
    for s in fake.get_series()[:20]:
        files = fake.get_episode_files(s["id"])
        assert s["statistics"]["episodeFileCount"] == len(files)
        assert s["statistics"]["sizeOnDisk"] == sum(f["size"] for f in files)


def _shares(values: pd.Series, bins, labels) -> dict:
    return pd.cut(values, bins, labels=labels).value_counts(normalize=True).to_dict()


def _close(actual: dict, expected: dict, tol: float = 0.10) -> None:
    for key, share in expected.items():
        assert actual.get(key, 0) == pytest.approx(share, abs=tol), key


def test_shape_follows_the_calibration(result):
    df = result.analysis_df
    _close(
        df["primary_codec"].value_counts(normalize=True).to_dict(),
        {"HEVC": 0.655, "H.264": 0.31, "AV1": 0.03, "XviD": 0.005},
    )
    _close(df["status"].value_counts(normalize=True).to_dict(), {"continuing": 0.25, "ended": 0.75})
    _close(
        _shares(df["episode_count"], [0, 10, 25, 60, 150, 10_000], list("abcde")),
        {"a": 0.365, "b": 0.335, "c": 0.175, "d": 0.085, "e": 0.04},
    )
    _close(
        _shares(df["mb_per_min"], [0, 5, 10, 20, 40, 10_000], list("abcde")),
        {"a": 0.025, "b": 0.155, "c": 0.515, "d": 0.24, "e": 0.065},
    )
    runtime = (df["total_minutes"] / df["episode_count"]).mean()
    assert 36 <= runtime <= 46


def test_titles_are_unique(library):
    titles = [s.title for s in library]
    assert len(set(titles)) == len(titles)


def test_plural_titles_read_right():
    assert [demo._plural(n) for n in ("Ferry", "Parish", "Compass", "Lantern")] == [
        "Ferries",
        "Parishes",
        "Compasses",
        "Lanterns",
    ]


def test_same_seed_same_library():
    a = FakeSonarr(make_library(50, seed=3), disk_total_gb=1000, other_gb=0)
    b = FakeSonarr(make_library(50, seed=3), disk_total_gb=1000, other_gb=0)
    c = FakeSonarr(make_library(50, seed=4), disk_total_gb=1000, other_gb=0)
    assert a.get_series() == b.get_series()
    assert a.get_episode_files(1) == b.get_episode_files(1)
    assert a.get_series() != c.get_series()


# ---------------------------------------------------------------------------
# A year of history (Task 2)
# ---------------------------------------------------------------------------

NOW = datetime(2026, 12, 3, 14, 30)
USER = 1


@pytest.fixture(scope="module")
def history(tmp_path_factory):
    db = HistoryDatabase(str(tmp_path_factory.mktemp("demo") / "history.db"))
    seed_history(db, USER, NOW)
    return db


@pytest.fixture(scope="module")
def overviews(history):
    return {p.name: load_overview(history, USER, p.name) for p in PROFILES}


def test_two_instances_with_a_year_of_analyses(overviews):
    assert set(overviews) == {"media-server", "anime"}
    for ov in overviews.values():
        first, last = pd.Timestamp(ov.dates[-1]), pd.Timestamp(ov.dates[0])
        assert (last - first).days >= 330
        assert len(ov.dates) >= 20


def test_every_dashboard_number_has_data(overviews):
    for name, ov in overviews.items():
        assert ov.trend is not None and ov.trend.gb_per_month > 0, name
        assert ov.runway is not None and ov.runway_with_reencode is not None, name
        assert ov.candidate_count and ov.recoverable_gb, name
        assert ov.latest["outlier_count"] > 0, name
        assert ov.other_gb is not None, name


def test_anime_fills_up_first(overviews):
    assert overviews["anime"].runway.date < overviews["media-server"].runway.date
    assert overviews["media-server"].runway.months > 6


def test_storage_sometimes_drops(overviews):
    for name, ov in overviews.items():
        sizes = ov.trends.sort_values("analysis_date")["total_storage_gb"]
        assert (sizes.diff() < 0).any(), name


def test_compare_shows_new_and_removed_series(history, overviews):
    ov = overviews["media-server"]
    cmp = history.compare_dates(USER, ov.dates[-1], ov.dates[0], "media-server")
    assert {"new", "removed", "existing"} <= set(cmp["status"])


def test_latest_analysis_is_fresh(overviews):
    for ov in overviews.values():
        age = NOW - pd.Timestamp(ov.dates[0]).to_pydatetime()
        assert timedelta(0) < age < timedelta(days=1)
        assert staleness_warning(ov, now=NOW) is None


def test_both_sources_appear(overviews):
    sources = set(overviews["media-server"].trends["source"])
    assert sources == {"scheduled", "manual"}


def test_timeline_is_deterministic():
    profile = PROFILES[0]
    assert library_at(profile, 10) == library_at(profile, 10)
    assert library_at(profile, 10) != library_at(profile, 40)


# ---------------------------------------------------------------------------
# Guard and seed (Task 3)
# ---------------------------------------------------------------------------


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    path = tmp_path / "data"
    monkeypatch.setenv("SONARR_ANALYZER_DATA_DIR", str(path))
    monkeypatch.setenv("SONARR_ANALYZER_DEMO", "1")
    return path


@pytest.fixture
def seeded(monkeypatch):
    """Replace the slow history seeding with a recorder: the guard tests only need the calls."""
    calls = []
    monkeypatch.setattr(demo, "seed_history", lambda db, user_id, now: calls.append(now))
    return calls


def _snapshot(path):
    return {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in sorted(path.iterdir())}


def test_seeds_an_empty_data_dir(data_dir):
    demo.prepare(NOW)
    users = UserManager(config.users_db_path()).list_users()
    assert [u["username"] for u in users] == ["demo"]
    tokens = TokenManager(config.tokens_db_path(), config.master_key_path())
    instances = tokens.list_instances(users[0]["id"])
    assert sorted(i["instance_name"] for i in instances) == ["anime", "media-server"]
    ok, saved, _ = tokens.load_token(users[0]["id"], "anime")
    assert ok and saved["sonarr_url"] == "http://sonarr.invalid:8989"
    db = HistoryDatabase(config.history_db_path())
    assert all(load_overview(db, users[0]["id"], p.name).has_data for p in PROFILES)
    assert (data_dir / ".demo").exists()


def test_reseeds_its_own_data_with_new_dates(data_dir, seeded):
    demo.prepare(NOW)
    demo.prepare(NOW + timedelta(days=1))
    assert seeded == [NOW, NOW + timedelta(days=1)]
    assert [u["username"] for u in UserManager(config.users_db_path()).list_users()] == ["demo"]


def test_refuses_real_data_and_touches_nothing(data_dir, seeded):
    data_dir.mkdir()
    UserManager(config.users_db_path()).create_user("alice", "password123")
    HistoryDatabase(config.history_db_path())
    before = _snapshot(data_dir)
    with pytest.raises(demo.RealDataError):
        demo.prepare(NOW)
    assert _snapshot(data_dir) == before
    assert seeded == []


def test_main_refuses_without_demo_mode(data_dir, seeded, monkeypatch, capsys):
    monkeypatch.setenv("SONARR_ANALYZER_DEMO", "0")
    assert demo.main() == 1
    assert "SONARR_ANALYZER_DEMO" in capsys.readouterr().err
    assert not data_dir.exists()


def test_main_reports_real_data(data_dir, seeded, capsys):
    data_dir.mkdir()
    (data_dir / "users.db").write_bytes(b"real")
    assert demo.main() == 1
    assert "not demo data" in capsys.readouterr().err


def test_main_never_prints_the_password(data_dir, seeded, monkeypatch, capsys):
    monkeypatch.setattr(demo.secrets, "token_urlsafe", lambda n: "s3cret-demo-password")
    assert demo.main() == 0
    out = capsys.readouterr()
    assert "s3cret" not in out.out + out.err


def test_demo_mode_turns_off_the_api_and_the_in_app_scheduler(monkeypatch):
    monkeypatch.setenv("SONARR_ANALYZER_DEMO", "1")
    monkeypatch.setenv("SONARR_ANALYZER_SCHEDULER", "1")
    monkeypatch.setenv("SONARR_ANALYZER_API", "1")
    assert not config.api_enabled()
    assert not config.in_app_scheduler_enabled()


@pytest.mark.parametrize("tls", ["self-signed", "bogus"])
def test_main_refuses_tls_in_demo_mode(data_dir, seeded, monkeypatch, capsys, tls):
    monkeypatch.setenv("SONARR_ANALYZER_TLS", tls)
    assert demo.main() == 1
    assert "SONARR_ANALYZER_TLS" in capsys.readouterr().err
    assert not data_dir.exists() and seeded == []
