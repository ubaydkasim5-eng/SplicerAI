"""Warn travellers when an airline changes a flight on a booked splice.

Run daily (cron, or a Render cron job). Looks up both flights of every trip in
the next SPLICER_SCHEDULE_CHECK_DAYS days (default 60) and compares the
airline's current schedule with the one booked. Needs AERODATABOX_API_KEY.

Usage:
  python -m scripts.watch_schedules
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings  # noqa: E402
from app.notify import Notifier  # noqa: E402
from app.outcomes import AeroDataBoxStatus  # noqa: E402
from app.schedule_watch import ScheduleWatcher  # noqa: E402
from app.store import LocalStore  # noqa: E402
from app.trips import TripLog  # noqa: E402


def main():
    s = get_settings()
    if not s.aerodatabox_api_key:
        raise SystemExit("Set AERODATABOX_API_KEY in backend/.env to watch flight schedules.")
    store = LocalStore(s.store_path)
    watcher = ScheduleWatcher(TripLog(store), AeroDataBoxStatus(s.aerodatabox_api_key),
                              Notifier(store, s.resend_api_key, s.email_from), s.public_url,
                              s.schedule_check_days)
    print(asyncio.run(watcher.run()))


if __name__ == "__main__":
    main()
