import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def _isolated_cwd(tmp_path, monkeypatch):
    """
    Run every test from its own temporary directory, so tests that open databases by
    relative path (e.g. "test_users_temp.db") never write into the repository.
    """
    monkeypatch.chdir(tmp_path)
