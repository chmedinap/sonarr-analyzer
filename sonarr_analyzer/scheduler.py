"""
Background scheduler: runs due analyses in a daemon thread, independent of page loads.
"""

import logging
import os
import threading
import time
from datetime import datetime
from typing import Optional, Tuple

from sonarr_analyzer import config
from sonarr_analyzer.analysis import MODE_FULL, run_analysis
from sonarr_analyzer.auth import UserManager
from sonarr_analyzer.security import TokenManager
from sonarr_analyzer.sonarr_client import DEFAULT_TIMEOUT, SonarrClient, SonarrError
from sonarr_analyzer.storage import DATE_FORMAT, HistoryDatabase

logger = logging.getLogger(__name__)

DEFAULT_POLL_SECONDS = 60


class Scheduler:
    def __init__(
        self,
        history_db: HistoryDatabase,
        token_manager: TokenManager,
        poll_seconds: int = DEFAULT_POLL_SECONDS,
        timeout: int = DEFAULT_TIMEOUT,
        user_manager: Optional[UserManager] = None,
    ):
        self.history_db = history_db
        self.token_manager = token_manager
        # Used to skip schedules of deleted or deactivated users
        self.user_manager = user_manager
        self.poll_seconds = poll_seconds
        self.timeout = timeout
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="analysis-scheduler", daemon=True)
        self._thread.start()
        logger.info("Scheduler started (poll every %ss)", self.poll_seconds)

    def stop(self, timeout: Optional[float] = None) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout)

    def run_forever(self) -> None:
        """Run the polling loop in the calling thread until stop() is called."""
        logger.info("Scheduler running (poll every %ss)", self.poll_seconds)
        self._loop()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.run_due()
            except Exception:
                logger.exception("Scheduler tick failed")
            self._stop.wait(self.poll_seconds)

    def run_due(self, now: Optional[datetime] = None) -> int:
        """Run every schedule that is due. Returns how many were run."""
        ran = 0
        for schedule in self.history_db.claim_due_schedules(now):
            user_id = int(schedule["user_id"])
            if not self._user_active(user_id):
                logger.info("Skipping schedule of inactive user %s", user_id)
                continue
            self.run_one(user_id, schedule["instance_name"], schedule.get("mode"))
            ran += 1
        return ran

    def _user_active(self, user_id: int) -> bool:
        if self.user_manager is None:
            return True
        user = self.user_manager.get_user(user_id)
        return user is not None and user["is_active"]

    def run_one(
        self, user_id: int, instance_name: str, mode: Optional[str] = None
    ) -> Tuple[bool, str]:
        """
        Analyse one instance, save it to history and record the outcome on its schedule.
        `mode` defaults to the schedule's own mode ("full" if there is no schedule).
        """
        if mode is None:
            schedule = self.history_db.get_schedule(user_id, instance_name) or {}
            mode = schedule.get("mode") or MODE_FULL
        started = time.perf_counter()
        ok, message = self._analyse(user_id, instance_name, mode)
        self.history_db.record_schedule_result(
            user_id,
            instance_name,
            ok,
            None if ok else message,
            duration_s=time.perf_counter() - started,
        )
        if ok:
            logger.info("Scheduled analysis for user %s / %s: %s", user_id, instance_name, message)
        else:
            logger.warning(
                "Scheduled analysis for user %s / %s failed: %s", user_id, instance_name, message
            )
        return ok, message

    def _analyse(self, user_id: int, instance_name: str, mode: str) -> Tuple[bool, str]:
        ok, creds, msg = self.token_manager.load_token(user_id, instance_name)
        if not ok:
            return False, msg
        try:
            with SonarrClient(creds["sonarr_url"], creds["api_token"], self.timeout) as client:
                result = run_analysis(client, mode=mode)
        except SonarrError as e:
            return False, str(e)
        except Exception as e:
            logger.exception("Unexpected error in scheduled analysis")
            return False, f"Unexpected error: {e}"

        if result.failed_series:
            # A partial library would show up in history as a fake storage drop
            return False, (
                f"Could not fetch {len(result.failed_series)} series "
                f"({', '.join(result.failed_series[:3])}…); analysis not saved"
            )
        return self.history_db.save_result(
            user_id,
            result,
            datetime.now().strftime(DATE_FORMAT),
            instance_name,
            source="scheduled",
        )


def main() -> None:
    """Entry point for a dedicated scheduler process: `python -m sonarr_analyzer.scheduler`."""
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if config.demo_enabled():
        logger.info("Demo mode: no scheduled analyses")
        return
    scheduler = Scheduler(
        HistoryDatabase(config.history_db_path()),
        TokenManager(config.tokens_db_path(), config.master_key_path()),
        poll_seconds=config.scheduler_poll_seconds(),
        user_manager=UserManager(config.users_db_path()),
    )
    scheduler.run_forever()


if __name__ == "__main__":
    main()
