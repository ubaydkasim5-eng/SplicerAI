"""Build the season / bad-day / weather table (app/data/weather_us.csv.gz).

Inputs (both free):
  * BTS on-time monthly zips, the same files build_ontime.py uses (data/raw/bts/)
  * Airport weather reports (METAR/ASOS) from the Iowa Environmental Mesonet archive,
    one CSV per airport (data/raw/asos/<IATA>.csv). --download fetches them:
    https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py

How it works, per airport:
  1. For every day: share of arrivals more than 60 min late, share of departures
     cancelled, and a disruption rate combining both.
  2. A day is "bad" when its disruption rate is at least twice the airport's normal
     rate (and at least 20%).
  3. Per month: how often days are bad, how much worse late arrivals and
     cancellations are on bad days, and how the month compares with the year.
  4. Each day gets its worst reported weather (thunderstorm, freezing rain, snow,
     low visibility, strong wind, rain, clear). Per condition: how often a day with
     that weather turned out bad, per airport and nationally.

Usage:
  python scripts/build_weather.py 2025-9 2026-8 --airports ORD,DFW,JFK --download
  python scripts/build_weather.py 2025-9 2026-8 --no-download
"""
import argparse
import csv
import gzip
import io
import sys
import urllib.request
import zipfile
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.weather import classify, worst  # noqa: E402
from scripts.build_ontime import fetch, months  # noqa: E402

RAW_ASOS = ROOT / "data" / "raw" / "asos"
OUT = ROOT / "app" / "data" / "weather_us.csv.gz"
ASOS_URL = ("https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py?station={station}"
            "&data=wxcodes&data=vsby&data=sknt&data=gust&year1={y1}&month1={m1}&day1=1"
            "&year2={y2}&month2={m2}&day2=1&tz=Etc/UTC&format=onlycomma&latlon=no&missing=M&trace=T")
LATE = 60
BAD_FACTOR, BAD_FLOOR = 2.0, 0.20
MIN_FLIGHTS_PER_DAY = 10


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


class Day:
    __slots__ = ("arr", "late", "arr_cancel", "dep", "dep_cancel")

    def __init__(self):
        self.arr = self.late = self.arr_cancel = self.dep = self.dep_cancel = 0

    @property
    def flights(self):
        return self.arr + self.dep

    @property
    def disruption(self):
        return (self.late + self.arr_cancel + self.dep_cancel) / self.flights if self.flights else 0.0


def read_bts(paths, airports=None):
    """{(airport, 'YYYY-MM-DD'): Day} from BTS rows."""
    days = defaultdict(Day)

    def rows(path):
        if path.suffix == ".zip":
            with zipfile.ZipFile(path) as z:
                name = next(n for n in z.namelist() if n.endswith(".csv"))
                with z.open(name) as raw:
                    yield from csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8", newline=""))
        else:
            with open(path, newline="") as f:
                yield from csv.DictReader(f)

    for path in paths:
        for r in rows(Path(path)):
            day, o, d = r["FlightDate"], r["Origin"].strip(), r["Dest"].strip()
            cancelled = r["Cancelled"].startswith("1")
            diverted = r["Diverted"].startswith("1")
            delay = _f(r.get("ArrDelay"))
            if airports is None or o in airports:
                x = days[(o, day)]
                x.dep += 1
                x.dep_cancel += cancelled
            if airports is None or d in airports:
                x = days[(d, day)]
                x.arr += 1
                if cancelled or diverted:
                    x.arr_cancel += 1
                elif delay is not None and delay > LATE:
                    x.late += 1
    return days


def read_asos(paths):
    """{(airport, 'YYYY-MM-DD'): worst condition} from IEM ASOS CSVs (station = FAA code)."""
    found = defaultdict(set)
    for path in paths:
        with open(path, newline="") as f:
            for r in csv.DictReader(line for line in f if not line.startswith("#")):
                station = (r.get("station") or "").strip().upper()
                valid = (r.get("valid") or "")[:10]
                if not station or not valid:
                    continue
                found[(station, valid)].add(classify(r.get("wxcodes") if r.get("wxcodes") != "M" else "",
                                                     _f(r.get("vsby")), _f(r.get("sknt")), _f(r.get("gust"))))
    return {k: worst(v) for k, v in found.items()}


def _ratio(a, b):
    return round(a / b, 3) if b > 0 else 1.0


def build(bts_paths, asos_paths, out: Path, airports=None) -> int:
    days = read_bts(bts_paths, airports)
    weather = read_asos(asos_paths) if asos_paths else {}
    by_airport = defaultdict(list)
    for (ap, day), x in days.items():
        if x.flights >= MIN_FLIGHTS_PER_DAY:
            by_airport[ap].append((day, x))

    rows = []
    cond_counts = defaultdict(lambda: [0, 0])          # (airport|*, condition) -> [days, bad days]
    for ap, items in sorted(by_airport.items()):
        arr = sum(x.arr for _, x in items)
        dep = sum(x.dep for _, x in items)
        year_late = sum(x.late for _, x in items) / arr if arr else 0
        year_cancel = sum(x.dep_cancel for _, x in items) / dep if dep else 0
        normal = sum(x.disruption for _, x in items) / len(items)
        threshold = max(BAD_FLOOR, BAD_FACTOR * normal)
        months_ = defaultdict(list)
        for day, x in items:
            bad = x.disruption >= threshold
            months_[day[5:7]].append((x, bad))
            cond = weather.get((ap, day))
            if cond:
                for key in (ap, "*"):
                    c = cond_counts[(key, cond)]
                    c[0] += 1
                    c[1] += bad
        for mm, xs in sorted(months_.items()):
            a = sum(x.arr for x, _ in xs) or 1
            d = sum(x.dep for x, _ in xs) or 1
            m_late = sum(x.late for x, _ in xs) / a
            m_cancel = sum(x.dep_cancel for x, _ in xs) / d
            bad = [x for x, b in xs if b]
            if bad:
                ba, bd = sum(x.arr for x in bad) or 1, sum(x.dep for x in bad) or 1
                late_b = _ratio(sum(x.late for x in bad) / ba, m_late)
                cancel_b = _ratio(sum(x.dep_cancel for x in bad) / bd, m_cancel)
            else:
                late_b = cancel_b = 1.0
            rows.append([f"month|{ap}|{mm}", round(len(bad) / len(xs), 4), late_b, cancel_b,
                         _ratio(m_late, year_late), _ratio(m_cancel, year_cancel), len(xs)])
    for (key, cond), (n, bad) in sorted(cond_counts.items()):
        if n >= 3:
            rows.append([f"cond|{key}|{cond}", round(bad / n, 4), "", "", "", "", n])

    out.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(out, "wt", newline="") as f:
        w = csv.writer(f)
        w.writerow(["key", "p_bad", "late_mult_bad", "cancel_mult_bad", "month_late_mult", "month_cancel_mult", "days"])
        w.writerows(rows)
    print(f"wrote {out} ({len(rows)} rows, {len(by_airport)} airports)", file=sys.stderr)
    return len(rows)


def fetch_asos(station: str, start: str, end: str) -> Path:
    path = RAW_ASOS / f"{station}.csv"
    if not path.exists():
        RAW_ASOS.mkdir(parents=True, exist_ok=True)
        (y1, m1), (y2, m2) = map(int, start.split("-")), map(int, end.split("-"))
        m2 += 1
        if m2 == 13:
            y2, m2 = y2 + 1, 1
        print(f"downloading weather for {station}", file=sys.stderr)
        urllib.request.urlretrieve(ASOS_URL.format(station=station, y1=y1, m1=m1, y2=y2, m2=m2), path)
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("start", help="first month, YYYY-M")
    ap.add_argument("end", help="last month, YYYY-M")
    ap.add_argument("--airports", help="comma-separated IATA codes (default: every airport in the BTS data)")
    ap.add_argument("--no-download", action="store_true")
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args()
    airports = set(a.airports.upper().split(",")) if a.airports else None
    bts = [fetch(y, m, not a.no_download) for y, m in months(a.start, a.end)]
    if airports and not a.no_download:
        asos = [fetch_asos(s, a.start, a.end) for s in sorted(airports)]
    else:
        asos = sorted(RAW_ASOS.glob("*.csv")) if RAW_ASOS.exists() else []
    build(bts, asos, Path(a.out), airports)


if __name__ == "__main__":
    main()
