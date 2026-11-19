"""Risk engine v1, tested on dummy data only (no downloads, no live APIs)."""
import asyncio
import csv
import gzip
from datetime import date, datetime, timedelta, timezone

import pytest

from app import pricing, risk, transfer
from app.config import Settings
from app.data.airports import AIRPORTS
from app.engine import SplicerEngine
from app.models import FlightOffer, SearchRequest
from app.ontime import DelayStats
from app.providers.flights import MockFlightProvider
from app.providers.services import MockInsuranceProvider, MockOnTimeProvider
from app.store import LocalStore, PredictionLog
from app.waypoints import InMemoryWaypointRepository, MockRouteGraph
from app.weather import NEUTRAL, DayRisk, StaticForecast, WeatherTable, classify, worst
from scripts.build_transfer_waits import build as build_waits
from scripts.build_weather import build as build_weather

S = Settings()
DAY = date.today() + timedelta(days=30)
T0 = datetime(2030, 1, 15, 14, 0, tzinfo=timezone.utc)


def leg(o, d, dep_min, dur, num="XN1"):
    dep = T0 + timedelta(minutes=dep_min)
    return FlightOffer(id=f"{o}{d}{dep_min}", origin=o, destination=d, carrier_code="XN", carrier_name="N",
                       flight_number=num, departs_at=dep, arrives_at=dep + timedelta(minutes=dur),
                       departs_local="", arrives_local="", duration_minutes=dur, price_cents=10000)


def stats(cancelled=0.01, late=(0.20, 0.12, 0.08, 0.06, 0.04, 0.025, 0.012, 0.006)):
    return DelayStats(basis="XN1 test route", level="flight", period="Jan 2030", n=500,
                      cancelled=cancelled, diverted=0.0, late=late)


def facts_only():
    return transfer.TransferData(waits=transfer.DATA / "missing.csv.gz", hubs=transfer.DATA / "missing.csv")


# ------------------------------------------------------------------ transfer time

def test_transfer_is_built_from_its_parts():
    data = facts_only()
    hub = AIRPORTS["ORD"]
    l1, l2 = leg("LHR", "ORD", 0, 540), leg("ORD", "DFW", 900, 150)
    with_bag = transfer.estimate(data, l1, l2, hub, "GB", "US", checked_bag=True, nationality="IN")
    labels = [p.label for p in with_bag.parts]
    assert labels == ["Getting off the plane", "Passport control", "Collecting your bags",
                      "Getting to departures", "Check-in closes before ticket 2 leaves"]
    assert with_bag.parts[0].typical == 20                       # long-haul: wide-body
    assert with_bag.parts[-1].typical == 45                      # ticket 2 is domestic
    assert with_bag.typical == 20 + 30 + 25 + 15 + 45
    assert with_bag.slow > with_bag.typical

    # Domestic arrival, carry-on only: no passport control, no bags, security instead of check-in.
    l1d = leg("LAX", "ORD", 0, 240)
    light = transfer.estimate(data, l1d, l2, hub, "US", "US", checked_bag=False, nationality="US")
    assert [p.label for p in light.parts] == ["Getting off the plane", "Getting to departures", "Security and boarding"]
    assert light.typical < with_bag.typical


def test_recorded_passport_waits_beat_estimates(tmp_path):
    export = tmp_path / "cbp.csv"
    with open(export, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Airport", "Terminal", "Date", "Hour", "US Citizen Average Wait Time", "Non US Average Wait Time"])
        for day in range(1, 21):
            w.writerow(["ORD", "Terminal 5", f"1/{day}/2030", "0800 - 0900", 10 + day % 3, 40 + day])
    out = tmp_path / "waits.csv.gz"
    assert build_waits([export], out) > 0
    data = transfer.TransferData(waits=out, hubs=transfer.DATA / "missing.csv")
    hub = AIRPORTS["ORD"]
    l1 = leg("LHR", "ORD", -540, 540)          # lands 14:00 UTC = 08:00 Chicago
    l2 = leg("ORD", "DFW", 300, 150)
    visitor = transfer.estimate(data, l1, l2, hub, "GB", "US", False, "IN")
    citizen = transfer.estimate(data, l1, l2, hub, "GB", "US", False, "US")
    imm_v = next(p for p in visitor.parts if p.label == "Passport control")
    imm_c = next(p for p in citizen.parts if p.label == "Passport control")
    assert 50 <= imm_v.typical <= 52 and imm_v.slow >= imm_v.typical
    assert imm_c.typical <= 12
    assert "passport control around 08:00" in visitor.basis


# ------------------------------------------------------------------ chain model

def chain(layover=300, day=None, next_day=False, s1=None, s2=None, recovery=None):
    data = facts_only()
    est = transfer.estimate(data, leg("LHR", "ORD", 0, 540), leg("ORD", "DFW", 900, 150), AIRPORTS["ORD"],
                            "GB", "US", True, "IN")
    return risk.assess_chain(layover, 150, est, 0.75, s1 or stats(), 0.8, s2 or stats(), day=day,
                             recovery_options=recovery, next_day=next_day, destination_city="Dallas")


def test_more_time_means_a_safer_trip():
    chances = [chain(layover=l).completion_chance for l in (200, 250, 300, 400, 600)]
    assert chances == sorted(chances)
    assert chain(layover=150).grade == "D"            # less than 30 min to spare after the transfer


def test_both_tickets_count():
    safe = chain(s2=stats(cancelled=0.001))
    shaky = chain(s2=stats(cancelled=0.08))
    assert shaky.completion_chance < safe.completion_chance
    assert any("Ticket 2 is cancelled" in r for r in shaky.reasons)


def test_grades_follow_completion_chance():
    assert risk.grade_for(0.97) == "A" and risk.grade_for(0.93) == "B"
    assert risk.grade_for(0.90) == "C" and risk.grade_for(0.80) == "D"
    r = chain(layover=600)
    assert r.grade == risk.grade_for(r.completion_chance)
    assert r.score == round(100 * r.completion_chance)
    assert r.transfer_steps and r.transfer_minutes == sum(s.minutes for s in r.transfer_steps)


def test_bad_days_make_both_tickets_fail_together():
    # Same average day either way; the correlated version puts the trouble on the same days.
    spread = DayRisk(p_bad=0.10, late_mult_bad=4.0, cancel_mult_bad=6.0)
    same_day = chain(layover=260, day=spread).completion_chance
    independent = chain(layover=260, day=NEUTRAL).completion_chance
    assert same_day != independent
    # A worse month lowers the chance.
    january = DayRisk(month_late_mult=1.6, month_cancel_mult=2.0, note="January is rough")
    assert chain(day=january).completion_chance < chain().completion_chance
    assert "January is rough" in chain(day=january).reasons


def test_next_day_stop_is_much_safer_than_same_day():
    same = chain(layover=260)
    nxt = chain(layover=18 * 60, next_day=True)
    assert nxt.completion_chance > same.completion_chance


def test_recovery_options_are_explained():
    assert any("5 later flights to Dallas" in r for r in chain(recovery=5).reasons)
    assert any("costly" in r for r in chain(recovery=1).reasons)
    assert chain(recovery=0).recovery_options == 0


def test_no_history_uses_cautious_industry_curve():
    est = transfer.estimate(facts_only(), leg("LHR", "ORD", 0, 540), leg("ORD", "DFW", 900, 150),
                            AIRPORTS["ORD"], "GB", "US", True, "IN")
    r = risk.assess_chain(300, 150, est, 0.78, None, 0.78, None)
    assert 0.5 < r.completion_chance < 1
    assert r.history.startswith("Industry-average")


# ------------------------------------------------------------------ weather

def test_metar_conditions():
    assert classify("+TSRA") == "thunderstorm"
    assert classify("FZRA") == "freezing_rain"
    assert classify("-SN BR") == "snow"
    assert classify("BR", visibility_miles=0.5) == "low_visibility"
    assert classify("", wind_kt=10, gust_kt=40) == "high_wind"
    assert classify("-RA") == "rain"
    assert classify("") == "clear"
    assert worst(["rain", "snow", "clear"]) == "snow"


def dummy_weather(tmp_path, airports=("ORD",)):
    """Thirty January days per airport: five snowy disrupted days, the rest calm. Plus a calm July."""
    bts = tmp_path / "bts.csv"
    asos_files = []
    with open(bts, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["FlightDate", "Origin", "Dest", "ArrDelay", "Cancelled", "Diverted"])
        for ap in airports:
            other = "XXX"     # a made-up airport, so each test airport only sees its own days
            path = tmp_path / f"{ap}.csv"
            asos_files.append(path)
            with open(path, "w", newline="") as g:
                wx = csv.writer(g)
                wx.writerow(["station", "valid", "wxcodes", "vsby", "sknt", "gust"])
                for month in [f"{m:02d}" for m in range(1, 13)]:
                    for dd in range(1, 29):
                        day = f"2030-{month}-{dd:02d}"
                        snowy = month in ("01", "12", "02") and dd <= 5
                        for i in range(20):
                            late = 120 if (snowy and i < 8) else (70 if i == 0 and month == "01" else 5)
                            w.writerow([day, other, ap, late, "0.00", "0.00"])
                            cancelled = "1.00" if (snowy and i < 5) else "0.00"
                            w.writerow([day, ap, other, "", cancelled, "0.00"])
                        wx.writerow([ap, f"{day} 12:00", "-SN" if snowy else "", "3", "10", "M"])
    out = tmp_path / "weather.csv.gz"
    build_weather([bts], asos_files, out, airports=set(airports))
    return WeatherTable(out)


def test_weather_table_from_dummy_records(tmp_path):
    t = dummy_weather(tmp_path)
    jan = t.day(AIRPORTS["ORD"], date(2031, 1, 10))
    jul = t.day(AIRPORTS["ORD"], date(2031, 7, 10))
    assert jan.source == "season" and abs(jan.p_bad - 5 / 28) < 1e-3
    assert jan.late_mult_bad > 1 and jan.cancel_mult_bad > 1
    assert jan.month_late_mult > 1 > jul.month_late_mult
    assert t.day(AIRPORTS["ORD"], date(2031, 2, 10)).month_late_mult > 1 > jul.month_late_mult
    assert jul.p_bad == 0
    assert "January" in (jan.note or "")
    # Snow in the forecast: most snowy days here were bad.
    snow = t.day(AIRPORTS["ORD"], date(2031, 1, 10), forecast="snow")
    assert snow.source == "forecast" and snow.p_bad > jan.p_bad
    assert t.p_bad_given("ORD", "clear") == pytest.approx(0.0)
    # No data for an airport: nothing invented.
    assert t.day(AIRPORTS["LHR"], date(2031, 1, 10)) == NEUTRAL


def test_missing_weather_table_is_neutral(tmp_path):
    t = WeatherTable(tmp_path / "nope.csv.gz")
    assert t.day(AIRPORTS["ORD"], date(2031, 1, 10), forecast="snow") == NEUTRAL


# ------------------------------------------------------------------ pricing

def test_savings_share_fee_matches_the_pricing_doc():
    s = Settings(fee_mode="savings_share")
    same = lambda c: c  # noqa: E731  USD trip
    fee = pricing.fee_cents(s, tickets_cents=120000, savings_cents=40000, tickets=2, usd_to=same)
    # $6 order fees + 1% fare + 3% card + 15% of $400, grossed up for card fees on the fee itself.
    assert 11000 <= fee <= 11800
    assert pricing.fee_cents(s, 120000, 10000, 2, same) < fee          # smaller saving, smaller fee
    assert pricing.fee_cents(Settings(), 120000, 40000, 2, same) == 0   # launch: flat $0


def test_minimum_saving_rule():
    s = Settings(min_savings_after_fee_usd=50, min_savings_after_fee_usd_domestic=25, min_savings_after_fee_pct=0.10)
    same = lambda c: c  # noqa: E731
    assert pricing.min_after_fee_cents(s, 160000, False, same) == 16000   # 10% of $1,600 beats $50
    assert pricing.min_after_fee_cents(s, 20000, True, same) == 2500      # $25 domestic beats 10% of $200
    assert pricing.active(s) and not pricing.active(Settings())


# ------------------------------------------------------------------ prediction log + full search

def test_prediction_log_round_trip():
    log = PredictionLog(LocalStore(":memory:"))
    engine = SplicerEngine(S, InMemoryWaypointRepository(S, graph=MockRouteGraph()), MockFlightProvider(),
                           MockOnTimeProvider(), MockInsuranceProvider(), predictions=log)
    res = asyncio.run(engine.search(SearchRequest(origin="BOS", destination="ATH", departure_date=DAY,
                                                  checked_bag=True, nationality="US")))
    its = res.outbound.itineraries
    assert its
    for it in its:
        r = it.risk
        assert r.grade in "ABCD" and 0 < r.completion_chance <= 1
        assert r.transfer_steps and r.recovery_options is not None
        assert set(r.factors) >= {"ticket1_late", "ticket2_cancel", "p_bad_day"}
    rows = log.store.execute("SELECT COUNT(*), COUNT(DISTINCT search_id) FROM predictions")[0]
    assert rows[0] == len(its)
    first = its[0]
    assert log.mark_unlocked(first.id) == 1
    assert log.mark_unlocked(first.id) == 0                     # only once
    assert log.record_outcome(first.id, "completed") == 1
    cal = log.calibration()
    assert cal and cal[0]["trips"] == 1 and cal[0]["actual"] == 1.0


def test_forecast_snow_lowers_the_chance(tmp_path):
    repo = InMemoryWaypointRepository(S, graph=MockRouteGraph())

    def run(weather=None, forecast=None):
        eng = SplicerEngine(S, repo, MockFlightProvider(), MockOnTimeProvider(), MockInsuranceProvider(),
                            weather=weather, forecast=forecast)
        return asyncio.run(eng.search(SearchRequest(origin="SEA", destination="MIA", departure_date=DAY)))

    calm = run().outbound.itineraries
    assert calm
    hubs = sorted({it.waypoint.iata for it in calm})
    wt = dummy_weather(tmp_path, hubs)
    seasonal = run(wt).outbound.itineraries
    snow = StaticForecast({(h, DAY + timedelta(days=d)): "snow" for h in hubs for d in (0, 1, 2)})
    stormy = run(wt, snow).outbound.itineraries
    by_id = lambda its: {i.id: i for i in its}  # noqa: E731
    s_by, f_by = by_id(seasonal), by_id(stormy)
    same_day = [i for i in calm if i.stop_nights == 0 and i.id in s_by and i.id in f_by]
    assert same_day
    for it in same_day:
        assert f_by[it.id].risk.completion_chance < s_by[it.id].risk.completion_chance
        assert "snow" in (f_by[it.id].risk.weather or "")


def test_current_cbp_export_layout(tmp_path):
    export = tmp_path / "ORD_2026-08.csv"
    with open(export, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["AirportCode", "AirportName", "AverageWait", "FlightDate", "HourRange", "MaxWait",
                    "NonUsaPassengerAverageWait", "TerminalName", "UsaPassengerAverageWait"])
        for day in range(1, 16):
            w.writerow(["ORD", "Chicago O'Hare", 20, f"2026-08-{day:02d}", "1500 - 1600", 60, 35 + day % 4, "Terminal 5", 15])
    out = tmp_path / "waits.csv.gz"
    assert build_waits([export], out) == 4
    data = transfer.TransferData(waits=out, hubs=transfer.DATA / "missing.csv")
    t, s, basis = data.passport_wait("ORD", 15, "visitor")
    assert 35 <= t <= 38 and s >= t and "15:00" in basis
