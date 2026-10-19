"""
Tests for codec normalisation, runtime parsing and disk usage.
"""

import pytest

from sonarr_analyzer.media import library_disk_usage, normalize_codec, parse_runtime_minutes

TB = 1024**4


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("x265", "HEVC"),
        ("h265", "HEVC"),
        ("HEVC", "HEVC"),
        ("x264", "H.264"),
        ("h264", "H.264"),
        ("AV1", "AV1"),
        ("XviD", "XviD"),
        ("", "Unknown"),
        (None, "Unknown"),
        ("SomethingNew", "SomethingNew"),
    ],
)
def test_normalize_codec(raw, expected):
    assert normalize_codec(raw) == expected


@pytest.mark.parametrize(
    "raw, minutes",
    [
        ("48:24", 48.4),
        ("1:02:03", 62.05),
        ("00:00", None),
        ("", None),
        (None, None),
        ("abc", None),
        ("1:2:3:4", None),
    ],
)
def test_parse_runtime_minutes(raw, minutes):
    result = parse_runtime_minutes(raw)
    assert result == (pytest.approx(minutes) if minutes else None)


def _disk(path, free_tb, total_tb):
    return {"path": path, "freeSpace": int(free_tb * TB), "totalSpace": int(total_tb * TB)}


# Shape of a real Sonarr v4 response: system mounts plus one disk per library volume
REAL_DISKS = [
    _disk("/", 0.70, 0.89),
    _disk("/config", 0.70, 0.89),
    _disk("/Volumes/halo/MediaServer/Series", 2.41, 7.28),
    _disk("/Volumes/moonloop/MediaServer/Series", 1.21, 18.19),
    _disk("/Volumes/signify/MediaServer/Series", 6.67, 10.91),
]


def test_only_disks_with_root_folders_count():
    roots = [
        {"path": "/Volumes/signify/MediaServer/Series/TVSeries"},
        {"path": "/Volumes/signify/MediaServer/Series/AnimeSeries"},
        {"path": "/Volumes/moonloop/MediaServer/Series/TVSeries/"},
    ]
    usage = library_disk_usage(REAL_DISKS, roots)
    # signify counted once despite two root folders; "/", "/config" and halo excluded
    assert usage.paths == [
        "/Volumes/moonloop/MediaServer/Series",
        "/Volumes/signify/MediaServer/Series",
    ]
    assert usage.total_bytes == int(18.19 * TB) + int(10.91 * TB)
    assert usage.free_bytes == int(1.21 * TB) + int(6.67 * TB)


def test_root_folder_on_system_disk_falls_back_to_root_mount():
    usage = library_disk_usage(REAL_DISKS, [{"path": "/tv"}])
    assert usage.paths == ["/"]


def test_prefix_must_match_a_path_boundary():
    disks = [_disk("/", 1, 2), _disk("/mnt/tv", 3, 4)]
    usage = library_disk_usage(disks, [{"path": "/mnt/tv2/Series"}])
    assert usage.paths == ["/"]


def test_windows_paths():
    disks = [_disk("C:\\", 1, 2), _disk("D:\\", 3, 4)]
    usage = library_disk_usage(disks, [{"path": "d:\\TV Shows"}])
    assert usage.paths == ["D:\\"]


def test_no_root_folders_means_unknown():
    assert library_disk_usage(REAL_DISKS, []) is None
