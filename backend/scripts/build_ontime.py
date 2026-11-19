"""Build the US delay table from BTS on-time data (free, US government).

Input:  monthly BTS "Reporting Carrier On-Time Performance" zips
        (https://transtats.bts.gov/PREZIP/On_Time_Reporting_Carrier_On_Time_Performance_1987_present_YYYY_M.zip)
Output: app/data/ontime_us.csv.gz, one row per key with how often the flight
        arrived more than N minutes late, was cancelled or diverted.

Keys, most specific first (the app falls back down this list):
  flight   carrier|number|origin|dest          e.g. AA|2341|DFW|JFK
  number   *|number|origin|dest                regional flights report under the
                                               operating airline (OO, YX...), so match
                                               the flight number on any carrier too
  hour     carrier|origin|dest|dep hour        AA|DFW|JFK|07
  route    carrier|origin|dest
  any      *|origin|dest
  airport  origin (all departures)

Usage:
  python scripts/build_ontime.py 2025-9 2026-8          # downloads missing months
  python scripts/build_ontime.py 2025-9 2026-8 --no-download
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
RAW = ROOT / "data" / "raw" / "bts"
OUT = ROOT / "app" / "data" / "ontime_us.csv.gz"
URL = "https://transtats.bts.gov/PREZIP/On_Time_Reporting_Carrier_On_Time_Performance_1987_present_{y}_{m}.zip"

# Arrival delay thresholds, minutes. Counts are of flights arriving later than each.
THRESHOLDS = [15, 30, 45, 60, 90, 120, 180, 240]
MIN_FLIGHTS = 8          # keep a key only with at least this many scheduled flights


def months(start: str, end: str):
    y, m = map(int, start.split("-"))
    ey, em = map(int, end.split("-"))
    while (y, m) <= (ey, em):
        yield y, m
        m += 1
        if m == 13:
            y, m = y + 1, 1


def fetch(y: int, m: int, download: bool) -> Path:
    path = RAW / f"bts_{y}_{m}.zip"
    if not path.exists() or path.stat().st_size == 0:
        if not download:
            raise SystemExit(f"missing {path}")
        RAW.mkdir(parents=True, exist_ok=True)
        print(f"downloading {y}-{m:02d}", file=sys.stderr)
        urllib.request.urlretrieve(URL.format(y=y, m=m), path)
    return path


class Tally:
    __slots__ = ("n", "cancelled", "diverted", "late")

    def __init__(self):
        self.n = 0
        self.cancelled = 0
        self.diverted = 0
        self.late = [0] * len(THRESHOLDS)

    def add(self, cancelled: bool, diverted: bool, delay):
        self.n += 1
        if cancelled:
            self.cancelled += 1
            return
        if diverted:
            self.diverted += 1
            return
        if delay is None:
            return
        for i, t in enumerate(THRESHOLDS):
            if delay > t:
                self.late[i] += 1
            else:
                break


def build(paths, out: Path):
    tallies = defaultdict(Tally)
    first = last = None
    rows = 0
    for path in paths:
        with zipfile.ZipFile(path) as z:
            name = next(n for n in z.namelist() if n.endswith(".csv"))
            with z.open(name) as raw:
                reader = csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8", newline=""))
                for r in reader:
                    rows += 1
                    day = r["FlightDate"]
                    first = day if first is None or day < first else first
                    last = day if last is None or day > last else last
                    carrier = (r["IATA_CODE_Reporting_Airline"] or r["Reporting_Airline"]).strip()
                    number = r["Flight_Number_Reporting_Airline"].strip()
                    o, d = r["Origin"].strip(), r["Dest"].strip()
                    hour = (r["CRSDepTime"].strip().zfill(4))[:2]
                    cancelled = r["Cancelled"].startswith("1")
                    diverted = r["Diverted"].startswith("1")
                    try:
                        delay = float(r["ArrDelay"]) if r["ArrDelay"] else None
                    except ValueError:
                        delay = None
                    for key in (
                        f"flight|{carrier}|{number}|{o}|{d}",
                        f"number|*|{number}|{o}|{d}",
                        f"hour|{carrier}|{o}|{d}|{hour}",
                        f"route|{carrier}|{o}|{d}",
                        f"any|*|{o}|{d}",
                        f"airport|{o}",
                    ):
                        tallies[key].add(cancelled, diverted, delay)
        print(f"{path.name}: {rows:,} flights so far, {len(tallies):,} keys", file=sys.stderr)

    out.parent.mkdir(parents=True, exist_ok=True)
    kept = 0
    with gzip.open(out, "wt", newline="") as f:
        w = csv.writer(f)
        w.writerow([f"# BTS on-time {first}..{last}, {rows} flights"])
        w.writerow(["key", "n", "cancelled", "diverted"] + [f"late_{t}" for t in THRESHOLDS])
        for key in sorted(tallies):
            t = tallies[key]
            if t.n < MIN_FLIGHTS:
                continue
            w.writerow([key, t.n, t.cancelled, t.diverted] + t.late)
            kept += 1
    print(f"wrote {out} ({kept:,} keys, {out.stat().st_size / 1e6:.1f} MB) covering {first}..{last}",
          file=sys.stderr)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("start", help="first month, YYYY-M")
    ap.add_argument("end", help="last month, YYYY-M")
    ap.add_argument("--no-download", action="store_true")
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args()
    paths = [fetch(y, m, not a.no_download) for y, m in months(a.start, a.end)]
    build(paths, Path(a.out))


if __name__ == "__main__":
    main()
