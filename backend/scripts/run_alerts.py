"""Check watched routes and email price alerts.

Run once or twice a day (cron, or a Render cron job). Each watched route is
re-searched with a lean search (SPLICER_ALERT_REQUESTS_PER_CHECK paid requests,
default 30) and the whole run stops at SPLICER_ALERT_REQUEST_BUDGET (default 300).
Routes are checked daily inside two months of departure, every three days
further out. Without RESEND_API_KEY, alerts wait in the outbox table.

Usage:
  python -m scripts.run_alerts
  python -m scripts.run_alerts --budget 100
"""
import argparse
import asyncio
import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.alerts import AlertRunner  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.main import build_services  # noqa: E402

LEAN = dict(pass2_hubs=8, exploration_hubs=2, hub_slots=3, winner_slots=3)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--budget", type=int, help="paid requests for this run")
    args = ap.parse_args()
    s = get_settings()
    s = replace(s, max_requests_per_direction=s.alert_requests_per_check, **LEAN)
    svc = build_services(s)
    if not svc["live"]:
        print("Note: no live flight provider configured; checking against simulated prices.")
    runner = AlertRunner(svc["engine"], svc["watches"], svc["history"], svc["notifier"],
                         budget=args.budget or s.alert_request_budget, per_check=s.alert_requests_per_check,
                         public_url=s.public_url)
    out = asyncio.run(runner.run())
    out["email"] = svc["notifier"].name
    print(out)


if __name__ == "__main__":
    main()
