"""Price alerts, flight-change watcher, stopover kit, convenience score (dummy data only)."""
import asyncio
from datetime import date, datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app import convenience, stopover
from app.alerts import AlertRunner, FareHistory, WatchList, best_splice, should_notify
from app.config import Settings
from app.data.airports import AIRPORTS
from app.engine import SplicerEngine
from app.models import FlightOffer, SearchRequest
from app.notify import Notifier
from app.outcomes import FlightStatus, StaticFlightStatus
from app.providers.flights import MockFlightProvider
from app.providers.services import MockInsuranceProvider, MockOnTimeProvider
from app.schedule_watch import ScheduleWatcher, judge_change
from app.store import LocalStore
from app.trips import TripLog
from app.visa import VisaChecker
from app.wins import SpliceWins
from app.waypoints import InMemoryWaypointRepository, MockRouteGraph

S = Settings()
DAY = date.today() + timedelta(days=30)
# A fixed time of day (14:00 UTC = 08:00 at the -6 h stop) so stop types don't depend on when tests run.
LAND = (datetime.now(timezone.utc) + timedelta(days=10)).replace(hour=14, minute=0, second=0, microsecond=0)


def engine():
    return SplicerEngine(S, InMemoryWaypointRepository(S, graph=MockRouteGraph()), MockFlightProvider(),
                         MockOnTimeProvider(), MockInsuranceProvider())


def leg(id, o, d, dep, dur, num, off_h=0):
    tz = timezone(timedelta(hours=off_h))
    return FlightOffer(id=id, origin=o, destination=d, carrier_code=num[:2], carrier_name=num[:2] + " Air",
                       flight_number=num, departs_at=dep, arrives_at=dep + timedelta(minutes=dur),
                       departs_local=dep.astimezone(tz).isoformat(),
                       arrives_local=(dep + timedelta(minutes=dur)).astimezone(tz).isoformat(),
                       duration_minutes=dur, price_cents=10000)


def trip_legs(layover_min=240):
    l1 = leg("a", "LHR", "ORD", LAND - timedelta(minutes=540), 540, "BA295", -6)
    l2 = leg("b", "ORD", "DFW", LAND + timedelta(minutes=layover_min), 150, "AA100", -6)
    return [l1, l2]


def make_trip(log, layover=240, email="t@example.com"):
    return log.create(trip_legs(layover), None, "it1", True, "IN", "US", international=True, email=email)


# ------------------------------------------------------------------ convenience score

def test_convenience_scores_every_splice_with_reasons():
    res = asyncio.run(engine().search(SearchRequest(origin="BOS", destination="ATH", departure_date=DAY,
                                                    checked_bag=True, nationality="US")))
    its = res.outbound.itineraries
    assert its and all(i.convenience for i in its)
    for i in its:
        c = i.convenience
        assert 0 <= c.score <= 100 and c.score == 100 - sum(f.points for f in c.factors) or c.score == 0
        assert c.label == convenience.label_for(c.score)
        assert any("Check in again" in f.label for f in c.factors)          # every self-transfer
        assert any("bag" in f.label for f in c.factors)                     # asked for a checked bag


def test_next_day_night_is_not_counted_as_hassle():
    res = asyncio.run(engine().search(SearchRequest(origin="BOS", destination="ATH", departure_date=DAY)))
    nd = [i for i in res.outbound.itineraries if i.stop_nights == 1]
    assert nd
    for i in nd:
        time_factor = next(f for f in i.convenience.factors if "longer than the regular" in f.label)
        hours = i.convenience.extra_minutes / 60
        assert time_factor.points <= round(min(1.5 * max(hours - 10, 0), 20)) + 1
        assert any("Hotel night" in f.label for f in i.convenience.factors)


# ------------------------------------------------------------------ price alerts

def test_notify_rule():
    assert not should_notify(None, 100, None)
    assert not should_notify(90, 100, None)
    assert should_notify(120, 100, None)
    assert not should_notify(130, 100, 120)        # not $20 better
    assert should_notify(141, 100, 120)
    assert should_notify(600, 100, 500) and not should_notify(540, 100, 500)   # 10% when bigger


def test_watch_due_schedule_and_limits():
    w = WatchList(LocalStore(":memory:"), max_per_email=2)
    today = date(2030, 1, 1)
    near = w.add("A@x.com", "sea", "mia", date(2030, 1, 20), 100, today=today)
    far = w.add("a@x.com", "SEA", "MIA", date(2030, 6, 1), 100, today=today)
    assert near["email"] == "a@x.com" and near["origin"] == "SEA"
    try:
        w.add("a@x.com", "SEA", "MIA", date(2030, 6, 2), 100, today=today)
        raise AssertionError("limit not enforced")
    except Exception as e:
        assert "up to 2" in str(e)
    now = 1_000_000.0
    assert {x["id"] for x in w.due(now, today)} == {near["id"], far["id"]}
    w.checked(near["id"], 50, False, 100)
    w.checked(far["id"], 50, False, 100)
    later = w.store.execute("SELECT MAX(last_checked_at) FROM watches")[0][0]
    assert w.due(later + 25 * 3600, today) == [w.due(later + 25 * 3600, today)[0]]
    assert {x["id"] for x in w.due(later + 25 * 3600, today)} == {near["id"]}     # far: every 3 days
    assert {x["id"] for x in w.due(later + 73 * 3600, today)} == {near["id"], far["id"]}
    assert w.due(later, date(2030, 7, 1)) == []                                    # dates passed: retired
    assert not w.get(near["id"])["active"]


def test_alert_runner_emails_once_then_only_when_better():
    store = LocalStore(":memory:")
    eng = engine()
    watches, hist, note = WatchList(store), FareHistory(store), Notifier(store)
    w = watches.add("me@x.com", "SEA", "MIA", DAY, 20)
    runner = AlertRunner(eng, watches, hist, note, budget=100, per_check=30, public_url="https://splicer.test")
    out = asyncio.run(runner.run())
    assert out["checked"] == 1 and out["alerts"] == 1
    msg = note.messages("price_alert")[0]
    assert msg["to"] == "me@x.com" and "SEA → MIA" in msg["subject"] and f"/alerts/{w['id']}" in msg["body"]
    assert "How easy:" in msg["body"]
    # Same prices next day: no repeat email.
    store.execute("UPDATE watches SET last_checked_at=0")
    out = asyncio.run(runner.run())
    assert out["checked"] == 1 and out["alerts"] == 0
    st = hist.stats("SEA", "MIA")
    assert st["checks"] == 2 and st["by_days_ahead"][1]["splice_found_share"] == 1.0 and st["top_hubs"]


def test_alert_runner_respects_budget():
    store = LocalStore(":memory:")
    watches = WatchList(store, max_per_email=9)
    for i in range(3):
        watches.add(f"{i}@x.com", "SEA", "MIA", DAY, 20)
    runner = AlertRunner(engine(), watches, FareHistory(store), Notifier(store), budget=60, per_check=30,
                         public_url="x")
    out = asyncio.run(runner.run())
    assert out["checked"] + out["skipped_budget"] == 3 and out["requests"] <= 60


# ------------------------------------------------------------------ schedule changes

def _trip(log, **kw):
    tid = make_trip(log, **kw)
    return tid, log.all_rows()[-1]


def test_judge_change_levels():
    log = TripLog(LocalStore(":memory:"))
    _, t = _trip(log, layover=240)
    needed = t["transfer_minutes"] or 120
    arr = datetime.fromisoformat(t["leg1_arrives_utc"])
    dep = datetime.fromisoformat(t["leg2_departs_utc"])
    assert judge_change(t, FlightStatus("scheduled", scheduled_arrival=arr + timedelta(minutes=10)), None) is None
    ok = judge_change(t, FlightStatus("scheduled", scheduled_arrival=arr + timedelta(minutes=30)), None)
    assert ok["severity"] == "changed"
    tight_shift = 240 - needed - 30
    tight = judge_change(t, FlightStatus("scheduled", scheduled_arrival=arr + timedelta(minutes=tight_shift)), None)
    assert tight["severity"] == "tight"
    broken = judge_change(t, None, FlightStatus("scheduled", scheduled_departure=dep - timedelta(minutes=200)))
    assert broken["severity"] == "broken" and "Ticket 2" in broken["message"]
    assert judge_change(t, FlightStatus("cancelled"), None)["kind"] == "ticket1_cancelled"


def test_watcher_alerts_once_and_emails():
    store = LocalStore(":memory:")
    log = TripLog(store)
    tid, t = _trip(log, layover=240)
    arr = datetime.fromisoformat(t["leg1_arrives_utc"])
    status = StaticFlightStatus({("BA295", "LHR"): FlightStatus("scheduled",
                                                               scheduled_arrival=arr + timedelta(hours=3))})
    note = Notifier(store)
    w = ScheduleWatcher(log, status, note, "https://splicer.test")
    out = asyncio.run(w.run())
    assert out == {"trips": 1, "alerts": 1, "emailed": 1, "no_data": 0}
    view = log.get(tid)
    assert view["alerts"][0]["severity"] == "broken" and len(view["alerts"][0]["options"]) == 3
    assert "BA Air" in view["alerts"][0]["options"][0]
    msg = note.messages("schedule_change")[0]
    assert msg["subject"].startswith("Action needed") and f"/trip/{tid}" in msg["body"]
    assert asyncio.run(w.run())["alerts"] == 0                  # same situation: no repeat
    # Trips outside the window are left alone
    assert ScheduleWatcher(log, status, note, days_ahead=5).upcoming(datetime.now(timezone.utc)) == []


# ------------------------------------------------------------------ stopover kit

def test_stopover_kit_next_day_and_verified_counts():
    store = LocalStore(":memory:")
    log = TripLog(store)
    tid = make_trip(log, layover=20 * 60)
    other = make_trip(log, layover=20 * 60)
    log.report_outcome(other, "completed")
    view = log.get(tid)
    hub = AIRPORTS["ORD"]
    kit = stopover.build(view, hub, "US", VisaChecker(), log.verified_stops("ORD", "IN"), {}, 1, "123")
    assert kit["kind"] == "next_day" and kit["nights"] >= 1
    assert kit["hotel"] and "aid=123" in kit["hotel"]["search_url"] and "checkin=" in kit["hotel"]["search_url"]
    assert "1 Splicer traveller with a IN passport" in kit["entry"]["verified"]
    assert kit["bags"] and "hotel" in kit["bags"]
    assert any("Be back" in s["label"] for s in kit["timeline"])
    assert kit["timeline"][1]["note"].startswith("2 h")          # domestic ticket 2


def test_stopover_kit_same_day_has_no_hotel():
    log = TripLog(LocalStore(":memory:"))
    view = log.get(make_trip(log, layover=300))
    kit = stopover.build(view, AIRPORTS["ORD"], "MX", VisaChecker(), {"completed": 0}, {})
    assert kit["kind"] == "same_day" and kit["hotel"] is None
    assert kit["timeline"][1]["note"].startswith("3 h")          # international ticket 2
    assert "check-in desk" in kit["bags"]


# ------------------------------------------------------------------ API

def test_api_watches_trip_kit_rating(monkeypatch):
    monkeypatch.setenv("SPLICER_STORE_PATH", ":memory:")
    monkeypatch.setenv("SPLICER_FLIGHT_PROVIDER", "mock")
    from app.main import app
    with TestClient(app) as client:
        w = client.post("/api/watches", json={"email": "a@b.co", "origin": "sea", "destination": "MIA",
                                              "departure_date": DAY.isoformat(), "min_saving": 50}).json()
        assert w["active"] and w["origin"] == "SEA"
        assert client.post(f"/api/watches/{w['id']}/stop").json()["active"] is False
        assert client.post("/api/watches", json={"email": "a@b.co", "origin": "ZZZ", "destination": "MIA",
                                                 "departure_date": DAY.isoformat()}).status_code == 422
        assert client.get("/api/fare-history", params={"origin": "SEA", "destination": "MIA"}).json()["checks"] == 0
        res = client.get("/api/search", params={"origin": "SEA", "destination": "MIA",
                                                "departure_date": DAY.isoformat()}).json()
        it = res["outbound"]["itineraries"][0]
        assert it["convenience"]["label"] in ("Easy", "Manageable", "Tiring", "Hard")
        out = client.post("/api/unlock", json={"leg_offer_ids": [l["id"] for l in it["legs"]],
                                               "payment_method": "pm_mock_ok", "nationality": "US",
                                               "email": "trav@x.com"}).json()
        trip = client.get(f"/api/trips/{out['trip_id']}").json()
        assert trip["has_email"] and trip["stopover"]["hub"] == it["waypoint"]["iata"]
        assert trip["stopover"]["checklist"]
        rated = client.post(f"/api/trips/{out['trip_id']}/rating", json={"rating": 4}).json()
        assert rated["stop_rating"] == 4 and rated["stopover"]
        assert client.post(f"/api/trips/{out['trip_id']}/rating", json={"rating": 9}).status_code == 422


# ------------------------------------------------------------------ 0-10 ratings

def test_safety_out_of_ten_matches_grades_and_colours():
    from app import risk, scores
    for i in range(0, 1001):
        chance = i / 1000
        grade = risk.grade_for(chance)
        s = scores.safety(chance, None, 0, grade)
        tone = scores.safety_band(s)[0]
        assert tone == {"A": "green", "B": "lime", "C": "amber", "D": "red"}[grade], (chance, s, grade)
    assert scores.safety(0.99, None, 0, "D") == 4.9              # tight connection forced to D: shown red
    assert scores.safety(None, None, 82) == 8.2                   # older heuristic path


def test_search_results_carry_ratings():
    res = asyncio.run(engine().search(SearchRequest(origin="SEA", destination="MIA", departure_date=DAY)))
    it = res.outbound.itineraries[0]
    d = it.model_dump()
    assert 0 <= d["risk"]["safety"] <= 10 and d["risk"]["safety_tone"] in ("green", "lime", "amber", "red")
    assert d["convenience"]["ease"] == round(it.convenience.score / 10, 1) and d["convenience"]["ease_tone"]


# ------------------------------------------------------------------ finding new splices

def test_losers_expire_so_cities_get_retried():
    import time as _t
    w = SpliceWins(LocalStore(":memory:"), loser_after=3, loser_window_days=45)
    for _ in range(3):
        w.record("DFW", "HYD", 2, ["FRA"], {})
    assert w.losers("DFW", "HYD") == {"FRA"}
    assert w.losers("DFW", "HYD", now=_t.time() + 46 * 86400) == set()     # 46 days on: try it again
    w.record("DFW", "HYD", 3, ["FRA"], {"FRA": 12.0})
    assert w.losers("DFW", "HYD") == set()                                 # ever won: never a loser


def test_exploration_rotates_to_cities_not_tried_for_longest():
    from app.planner import Pass1Planner
    s = Settings(pass2_hubs=6, exploration_hubs=3, winner_slots=0)
    store = LocalStore(":memory:")
    w = SpliceWins(store, loser_after=99)
    planner = Pass1Planner(s, InMemoryWaypointRepository(s), None, None, w)
    first = {c.waypoint.airport.iata for c in planner.plan(AIRPORTS["JFK"], AIRPORTS["DEL"], DAY, None)
             if c.selected_by == "exploration"}
    assert len(first) == 3
    w.record("JFK", "DEL", DAY.month, first, {})          # those three were just priced, no win
    second = {c.waypoint.airport.iata for c in planner.plan(AIRPORTS["JFK"], AIRPORTS["DEL"], DAY, None)
              if c.selected_by == "exploration"}
    assert len(second) == 3 and not (first & second)       # next search explores different cities


def test_memory_that_looked_dear_is_deprioritised_not_banned():
    from app.fx import FxRates
    from app.planner import Pass1Planner
    from app.store import FareMemory
    store = LocalStore(":memory:")
    mem = FareMemory(store, FxRates())
    def obs(o, d, cents):
        mem.record([FlightOffer(id=f"{o}{d}", origin=o, destination=d, carrier_code="X", carrier_name="X",
                                flight_number="X1", departs_at=datetime(2030, 1, 1, tzinfo=timezone.utc),
                                arrives_at=datetime(2030, 1, 1, 5, tzinfo=timezone.utc), departs_local="",
                                arrives_local="", duration_minutes=300, price_cents=cents)], DAY, 1)
    obs("JFK", "LHR", 60000); obs("LHR", "DEL", 70000)     # remembered: dearer than the regular fare
    s = Settings(pass2_hubs=40, exploration_hubs=0)        # enough slots for everything
    plan = Pass1Planner(s, InMemoryWaypointRepository(s), mem, None).plan(
        AIRPORTS["JFK"], AIRPORTS["DEL"], DAY, baseline_usd_pp=100000)
    assert "LHR" in [c.waypoint.airport.iata for c in plan]          # room to spare: still tried
    tight = Settings(pass2_hubs=6, exploration_hubs=0)
    plan = Pass1Planner(tight, InMemoryWaypointRepository(tight), mem, None).plan(
        AIRPORTS["JFK"], AIRPORTS["DEL"], DAY, baseline_usd_pp=100000)
    assert "LHR" not in [c.waypoint.airport.iata for c in plan]      # slots are tight: others go first


def test_scout_route_picking():
    from scripts.scout_routes import pick_routes
    store = LocalStore(":memory:")
    WatchList(store).add("a@x.com", "DFW", "HYD", DAY, 100)
    FareHistory(store)
    store.execute("INSERT INTO fare_history (ts, source, origin, destination, depart_on, days_ahead, currency) "
                  "VALUES (strftime('%s','now'), 'search', 'IAH', 'BOM', ?, 30, 'USD')", (DAY.isoformat(),))
    routes = pick_routes(store, 10, date.today())
    assert routes[0][:2] == ("DFW", "HYD") and ("IAH", "BOM", DAY) in routes


# ------------------------------------------------------------------ real saving / best overall

def test_real_saving_prices_risk_hassle_and_time():
    from app import value as valuation
    res = asyncio.run(engine().search(SearchRequest(origin="BOS", destination="ATH", departure_date=DAY,
                                                    checked_bag=True, nationality="US")))
    its = res.outbound.itineraries
    assert its and all(i.value for i in its)
    for i in its:
        v = i.value
        assert v.real_saving == round(v.saving - v.risk_cost - v.hassle_cost - v.time_cost, 2)
        assert v.risk_cost >= 0 and v.hassle_cost > 0          # every self-transfer has some hassle
        assert v.effective_price >= i.spliced_price
    night = [i for i in its if i.convenience.airport_night]
    for i in night:
        assert any("Overnight wait" in f.label for f in i.convenience.factors)
    assert not any(i.convenience.airport_night for i in its if i.stop_nights >= 1)
    # Time is priced once: the time part of the ease score is not counted again as hassle.
    i = its[0]
    pts = sum(f.points for f in i.convenience.factors) - i.convenience.time_points
    assert abs(i.value.hassle_cost - pts * 3.0 * 1) < 0.02


def test_nearby_airports_are_on_by_default():
    assert SearchRequest(origin="DFW", destination="HYD", departure_date=DAY).nearby is True
