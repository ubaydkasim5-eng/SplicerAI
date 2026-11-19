"""Moat features on dummy data: trip check-ins, outcomes, splice-win memory."""
import asyncio
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import transfer
from app.config import Settings
from app.data.airports import AIRPORTS
from app.engine import SplicerEngine
from app.models import FlightOffer, SearchRequest
from app.outcomes import FlightStatus, OutcomeChecker, StaticFlightStatus, judge
from app.planner import Pass1Planner
from app.providers.flights import MockFlightProvider
from app.providers.services import MockInsuranceProvider, MockOnTimeProvider
from app.store import LocalStore, PredictionLog
from app.trips import ObservedTransfers, TripError, TripLog
from app.waypoints import InMemoryWaypointRepository, MockRouteGraph
from app.wins import SpliceWins

S = Settings()
DAY = date.today() + timedelta(days=30)
LAND = datetime(2030, 1, 15, 14, 0, tzinfo=timezone.utc)


def leg(id, o, d, dep, dur, num):
    return FlightOffer(id=id, origin=o, destination=d, carrier_code=num[:2], carrier_name="N", flight_number=num,
                       departs_at=dep, arrives_at=dep + timedelta(minutes=dur),
                       departs_local=dep.strftime("%Y-%m-%dT%H:%M"), arrives_local="", duration_minutes=dur,
                       price_cents=10000)


def legs(i=0):
    l1 = leg(f"a{i}", "LHR", "ORD", LAND - timedelta(minutes=540), 540, "BA295")
    l2 = leg(f"b{i}", "ORD", "DFW", LAND + timedelta(minutes=300), 150, "AA100")
    return [l1, l2]


def new_trip(log, i=0, nationality="IN", bag=True):
    return log.create(legs(i), None, f"itin{i}", bag, nationality, "US", international=True)


# ------------------------------------------------------------------ check-ins

def test_trip_steps_and_credit():
    log = TripLog(LocalStore(":memory:"), credit_cents=500)
    tid = new_trip(log)
    t = log.get(tid)
    assert [s["step"] for s in t["steps"]] == ["landed", "passport_done", "bags_done", "at_departures",
                                              "through_security"]
    base = LAND.timestamp()
    log.record_step(tid, "landed", base + 300)
    log.record_step(tid, "passport_done", base + 300 + 40 * 60)
    assert log.get(tid)["credit"] == 0
    t = log.record_step(tid, "bags_done", base + 300 + 65 * 60)
    assert t["credit"] == 5.0                                   # three steps earns the credit
    with pytest.raises(TripError):
        log.record_step(tid, "passport_done", base + 300 + 90 * 60)   # can't come after bags
    with pytest.raises(TripError):
        log.record_step(tid, "at_departures", base + 3 * 86400)       # long after the connection
    domestic = log.create(legs(9), None, "x", False, "US", "US", international=False)
    assert [s["step"] for s in log.get(domestic)["steps"]] == ["landed", "at_departures", "through_security"]


def test_observed_times_replace_estimates_once_there_are_enough():
    store = LocalStore(":memory:")
    log = TripLog(store)
    base = LAND.timestamp()
    for i in range(6):
        tid = new_trip(log, i)
        log.record_step(tid, "landed", base)
        log.record_step(tid, "passport_done", base + (50 + i) * 60)     # 50..55 min queues
        log.record_step(tid, "bags_done", base + (50 + i + 20) * 60)
    obs = ObservedTransfers(store, min_trips=5)
    hit = obs.get("ORD", "passport", "visitor")
    assert hit and 52 <= hit.typical <= 53 and hit.n == 6
    assert obs.get("ORD", "passport", "citizen") is None             # nobody in that lane yet
    data = transfer.TransferData(waits=transfer.DATA / "none.csv.gz", hubs=transfer.DATA / "none.csv", observed=obs)
    l1, l2 = legs()
    est = transfer.estimate(data, l1, l2, AIRPORTS["ORD"], "GB", "US", True, "IN")
    parts = {p.label: p for p in est.parts}
    assert parts["Passport control"].typical == hit.typical
    assert parts["Collecting your bags"].typical == 20
    assert "Splicer travellers" in est.basis


# ------------------------------------------------------------------ outcomes

def trip_row(transfer_minutes=150):
    l1, l2 = legs()
    return {"leg1_arrives_utc": l1.arrives_at.isoformat(), "leg2_departs_utc": l2.departs_at.isoformat(),
            "transfer_minutes": transfer_minutes}


def test_judging_outcomes_from_flight_status():
    row = trip_row()
    flew = FlightStatus("departed")
    assert judge(row, FlightStatus("cancelled"), flew)[0] == "ticket1_cancelled"
    assert judge(row, FlightStatus("arrived", LAND), FlightStatus("cancelled"))[0] == "ticket2_cancelled"
    assert judge(row, FlightStatus("arrived", LAND + timedelta(minutes=30)), flew)[0] == "completed"
    late = judge(row, FlightStatus("arrived", LAND + timedelta(minutes=200)), flew)
    assert late[0] == "missed_connection" and "200 min late" in late[1]
    assert judge(row, FlightStatus("departed"), flew) is None          # ticket 1 not landed yet


def test_checker_records_outcomes_but_never_overrides_the_traveller():
    store = LocalStore(":memory:")
    log, preds = TripLog(store), PredictionLog(store)
    ok, late, answered = new_trip(log, 1), new_trip(log, 2), new_trip(log, 3)
    log.report_outcome(answered, "completed", "made it", predictions=preds)
    answers = {("BA295", "LHR"): FlightStatus("arrived", LAND + timedelta(minutes=10)),
               ("AA100", "ORD"): FlightStatus("departed")}
    checker = OutcomeChecker(log, preds, StaticFlightStatus(answers))
    counts = asyncio.run(checker.run(now=LAND + timedelta(hours=12)))
    assert counts == {"checked": 2, "recorded": 2, "pending": 0}
    assert log.get(ok)["outcome"] == "completed" and log.get(ok)["outcome_source"] == "flight_status"
    assert log.get(answered)["outcome_source"] == "traveller"
    # Too early: ticket 2 hasn't left yet, nothing is checked.
    fresh = LocalStore(":memory:")
    log2 = TripLog(fresh)
    new_trip(log2, 4)
    assert asyncio.run(OutcomeChecker(log2, PredictionLog(fresh), StaticFlightStatus(answers))
                       .run(now=LAND))["checked"] == 0


# ------------------------------------------------------------------ splice-win memory

def test_wins_rank_and_losers_drop_out():
    w = SpliceWins(LocalStore(":memory:"), loser_after=3)
    for _ in range(3):
        w.record("DFW", "DEL", 12, ["IST", "DOH", "FRA"], {"IST": 22.0})
    w.record("DFW", "DEL", 12, ["DOH"], {"DOH": 30.0})
    ranked = w.winners("DFW", "DEL", 12)
    assert [h for h, *_ in ranked] == ["IST", "DOH"]            # 3/3 beats 1/4
    assert w.losers("DFW", "DEL") == {"FRA"}
    assert [h for h, *_ in w.winners("DFW", "DEL", 6)] == ["IST", "DOH"]   # other months fall back
    assert w.winners("DFW", "BOM", 12) == []


def test_planner_tries_past_winners_first_and_skips_losers():
    repo = InMemoryWaypointRepository(S, graph=MockRouteGraph())
    o, d = AIRPORTS["SEA"], AIRPORTS["MIA"]
    plain = Pass1Planner(S, repo).plan(o, d, DAY, None)
    plain_codes = [c.waypoint.airport.iata for c in plain]
    w = SpliceWins(LocalStore(":memory:"), loser_after=1)
    winner, loser = plain_codes[-1], plain_codes[0]
    w.record("SEA", "MIA", DAY.month, [winner, loser], {winner: 18.0})
    planned = Pass1Planner(S, repo, wins=w).plan(o, d, DAY, None)
    assert planned[0].waypoint.airport.iata == winner and planned[0].selected_by == "past_winner"
    assert loser not in [c.waypoint.airport.iata for c in planned]


def test_engine_records_wins_after_each_search():
    w = SpliceWins(LocalStore(":memory:"))
    eng = SplicerEngine(S, InMemoryWaypointRepository(S, graph=MockRouteGraph()), MockFlightProvider(),
                        MockOnTimeProvider(), MockInsuranceProvider(), wins=w)
    res = asyncio.run(eng.search(SearchRequest(origin="SEA", destination="MIA", departure_date=DAY)))
    won = {it.waypoint.iata for it in res.outbound.itineraries}
    assert won and {h for h, *_ in w.winners("SEA", "MIA", DAY.month)} >= won


# ------------------------------------------------------------------ API

def test_unlock_creates_a_trip_page(monkeypatch):
    monkeypatch.setenv("SPLICER_STORE_PATH", ":memory:")
    monkeypatch.setenv("SPLICER_FLIGHT_PROVIDER", "mock")
    from app.main import app
    with TestClient(app) as client:
        res = client.get("/api/search", params={"origin": "SEA", "destination": "MIA",
                                                "departure_date": DAY.isoformat()}).json()
        it = res["outbound"]["itineraries"][0]
        out = client.post("/api/unlock", json={"leg_offer_ids": [l["id"] for l in it["legs"]],
                                               "payment_method": "pm_mock_ok", "checked_bag": True,
                                               "nationality": "US"}).json()
        tid = out["trip_id"]
        assert tid
        trip = client.get(f"/api/trips/{tid}").json()
        assert trip["hub"] == it["waypoint"]["iata"] and trip["checked_bag"]
        assert [s["step"] for s in trip["steps"]][0] == "landed"
        early = client.post(f"/api/trips/{tid}/steps", json={"step": "landed"})
        assert early.status_code == 409                       # flight is weeks away
        done = client.post(f"/api/trips/{tid}/outcome", json={"outcome": "completed"}).json()
        assert done["outcome"] == "completed" and done["outcome_source"] == "traveller"
        assert client.get("/api/trips/nope").status_code == 404
        rec = client.get("/api/track-record").json()
        assert rec["trips"] == 1 and rec["trips_with_outcome"] == 1
