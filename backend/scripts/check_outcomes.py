"""Fill in what happened to unlocked trips, from flight-status data.

Run a few times a day (for example from cron). Needs AERODATABOX_API_KEY in
backend/.env. Travellers' own "did you make it?" answers are never overwritten.

Usage:
  python -m scripts.check_outcomes
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings  # noqa: E402
from app.outcomes import AeroDataBoxStatus, OutcomeChecker  # noqa: E402
from app.store import LocalStore, PredictionLog  # noqa: E402
from app.trips import TripLog  # noqa: E402


def main():
    s = get_settings()
    if not s.aerodatabox_api_key:
        raise SystemExit("Set AERODATABOX_API_KEY in backend/.env to check flight outcomes.")
    store = LocalStore(s.store_path)
    checker = OutcomeChecker(TripLog(store), PredictionLog(store), AeroDataBoxStatus(s.aerodatabox_api_key))
    print(asyncio.run(checker.run()))


if __name__ == "__main__":
    main()
