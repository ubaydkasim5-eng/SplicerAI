import asyncio
import csv
import gzip
from datetime import datetime, timezone

from app import risk
from app.data.airports import AIRPORTS
from app.models import Carrier, FlightOffer, RiskLevel
from app.ontime import DelayTable, HistoricalOnTimeProvider, lookup

T0 = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)


def table(tmp_path, rows):
    path = tmp_path / "ontime.csv.gz"
    with gzip.open(path, "wt", newline="") as f:
        w = csv.writer(f)
        w.writerow(["# BTS on-time 2025-09-01..2026-08-31, 1000 flights"])
        w.writerow(["key", "n", "cancelled", "diverted", "late_15", "late_30", "late_45", "late_60",
                    "late_90", "late_120", "late_180", "late_240"])
        for r in rows:
            w.writerow(r)
    return DelayTable(path)


def offer(num="AA1248", o="DFW", d="JFK", carrier="AA", stops=0, via=None, final=None, hour="07"):
    return FlightOffer(id="x", origin=o, destination=d, carrier_code=carrier, carrier_name="American",
                       flight_number=num, departs_at=T0, arrives_at=T0, departs_local=f"2026-12-14T{hour}:00",
                       arrives_local="2026-12-14T12:00", duration_minutes=200, stops=stops, via=via or [],
                       price_cents=100, carriers=[Carrier(code=carrier, name="American")], final_flight=final)


ROWS = [
    ["flight|AA|1248|DFW|JFK", 400, 8, 2, 100, 60, 40, 30, 20, 12, 6, 2],
    ["route|AA|DFW|JFK", 3000, 60, 10, 800, 500, 350, 250, 150, 90, 40, 15],
    ["route|AA|ORD|JFK", 2000, 30, 5, 400, 250, 160, 110, 60, 35, 15, 5],
    ["any|*|DFW|JFK", 5000, 90, 15, 1200, 800, 500, 350, 200, 120, 50, 20],
    ["airport|DFW", 90000, 1800, 200, 20000, 13000, 9000, 6500, 4000, 2500, 1000, 400],
]


def test_lookup_prefers_the_exact_flight_then_falls_back(tmp_path):
    t = table(tmp_path, ROWS)
    assert t.period == "Sep 2025 to Aug 2026"
    s = lookup(t, offer())
    assert s.level == "flight" and s.n == 400 and abs(s.on_time_rate - (1 - 0.25 - 0.02 - 0.005)) < 1e-9
    assert lookup(t, offer(num="AA9999")).level == "route"
    # A ticket with a stop: the flight landing at the connection is the last segment, from ORD.
    s = lookup(t, offer(num="AA100", stops=1, via=["ORD"], final="AA555"))
    assert s.level == "route" and s.basis.endswith("ORD-JFK")


def test_international_flights_never_borrow_us_history(tmp_path):
    p = HistoricalOnTimeProvider(table=table(tmp_path, ROWS), airports=AIRPORTS)
    rate, stats = asyncio.run(p.history(offer(num="EK222", o="DFW", d="DXB", carrier="EK")))
    assert stats is None and rate == 0.78
    rate, stats = asyncio.run(p.history(offer()))
    assert stats is not None and stats.level == "flight"


def test_risk_from_history_is_the_chance_of_missing_the_connection(tmp_path):
    s = lookup(table(tmp_path, ROWS), offer())
    # 90 min MCT; 3 h layover leaves 90 min of slack: 5% arrive >90 late, 2.5% cancelled/diverted.
    a = risk.assess(180, 90, s.on_time_rate, s)
    assert abs(a.miss_chance - 0.075) < 1e-3
    assert a.level == RiskLevel.medium and 50 <= a.score <= 74
    assert "AA1248 DFW-JFK" in a.history and "400 flights" in a.history
    # Overnight stop: only cancellations really matter.
    long = risk.assess(20 * 60, 90, s.on_time_rate, s)
    assert long.level == RiskLevel.low and long.miss_chance < 0.03
    # Tight connection stays high risk whatever the history says.
    assert risk.assess(100, 90, s.on_time_rate, s).level == RiskLevel.high
    # Monotonic: more slack never raises the miss chance.
    chances = [risk.assess(90 + b, 90, s.on_time_rate, s).miss_chance for b in range(0, 600, 15)]
    assert chances == sorted(chances, reverse=True)


def test_without_history_the_old_score_is_used(tmp_path):
    a = risk.assess(240, 90, 0.78)
    assert a.miss_chance is None and a.history is None
