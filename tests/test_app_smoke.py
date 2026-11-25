"""
Smoke test: drive the whole Streamlit app against a fake Sonarr.
Catches crashes from Streamlit/pandas/plotly upgrades on every page.
"""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).parent.parent / "app.py")

SERIES = [{"id": i, "title": f"Show {i}", "year": 2020, "status": "continuing"} for i in range(1, 21)]


class FakeResponse:
    def __init__(self, data):
        self.status_code = 200
        self.headers = {}
        self._data = data

    def json(self):
        return self._data

    def raise_for_status(self):
        pass


def fake_get(*args, **kwargs):
    url = args[-1] if isinstance(args[-1], str) else kwargs["url"]
    if url.endswith("/system/status"):
        return FakeResponse({"appName": "Sonarr", "version": "4"})
    if url.endswith("/series"):
        return FakeResponse(SERIES)
    sid = kwargs["params"]["seriesId"]
    size = 5_000_000_000 if sid == 20 else 500_000_000  # show 20 is an outlier
    return FakeResponse([
        {"id": sid * 100 + e, "seriesId": sid, "size": size, "seasonNumber": 1,
         "relativePath": f"S01/e{e}.mkv", "quality": {"quality": {"name": "HD-1080p"}}}
        for e in range(3)
    ])


class TestAppSmoke(unittest.TestCase):
    def setUp(self):
        self.old_cwd = os.getcwd()
        self.tmp = tempfile.TemporaryDirectory()
        os.chdir(self.tmp.name)  # app writes to ./data
        self.patches = [mock.patch("requests.get", fake_get), mock.patch("requests.Session.get", fake_get)]
        for p in self.patches:
            p.start()
        self.at = AppTest.from_file(APP, default_timeout=60)

    def tearDown(self):
        for p in self.patches:
            p.stop()
        os.chdir(self.old_cwd)
        self.tmp.cleanup()

    def run_ok(self):
        self.at.run()
        self.assertEqual(len(self.at.exception), 0, [e.value for e in self.at.exception])
        self.assertEqual(len(self.at.error), 0, [e.value for e in self.at.error])

    def click(self, label):
        next(b for b in self.at.button if b.label == label).click()
        self.run_ok()

    def go(self, page):
        self.at.sidebar.radio[0].set_value(page)
        self.run_ok()

    def test_full_flow(self):
        at = self.at
        self.run_ok()
        at.text_input[0].input("admin")
        at.text_input[1].input("password123")
        at.text_input[2].input("password123")
        self.click("Create Admin Account")

        at.text_input[0].input("admin")
        at.text_input[1].input("password123")
        self.click("Login")
        self.go("🏠 Dashboard")

        self.go("🔑 Configuration")
        at.text_input[1].input("http://sonarr:8989")
        at.text_input[2].input("key")
        self.click("🔌 Test Connection")
        self.click("💾 Save Instance")

        self.go("🔍 Analysis")
        for _ in range(3):  # forecast needs 3 analyses; dates are per second
            self.click("🚀 Run Analysis")
            time.sleep(1.1)
        outliers = next(m for m in at.metric if m.label == "Outliers")
        self.assertEqual(outliers.value, "1")

        self.go("🏠 Dashboard")
        self.go("📈 Historical Data")
        self.click("🔄 Compare")
        self.click("📊 Show Trend")
        self.click("📥 Export History to CSV")

        self.go("⏰ Scheduler")
        self.click("💾 Save Schedule")
        self.click("▶️ Run Now")

        self.go("👥 User Management")
        at.text_input(key="new_user_username").input("viewer")
        at.text_input(key="new_user_password").input("password123")
        self.click("Create User")
        self.go("👤 My Profile")


if __name__ == "__main__":
    unittest.main()
