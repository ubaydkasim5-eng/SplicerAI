"""Build passport-control wait times from CBP Airport Wait Times (free, US government).

Input:  CSV exports from https://awt.cbp.gov ("Export to CSV"), one file per airport
        and date range. Columns used:
          airport   AirportCode
          hour      HourRange (e.g. "0600 - 0700")
          citizen   UsaPassengerAverageWait
          visitor   NonUsaPassengerAverageWait
        (Older report layouts with "US Citizen Average Wait Time" etc. also work.)
Output: app/data/transfer_waits.csv.gz

Each row of the export is one airport, terminal, day and hour. For every
airport + hour + traveller group we keep:
  typical  median of the hourly average waits      (a normal day)
  slow     90th percentile of those averages       (a bad but plausible day)
plus an all-hours row per airport and group as a fallback.

Usage:
  python scripts/build_transfer_waits.py exports/*.csv
"""
import argparse
import csv
import gzip
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "app" / "data" / "transfer_waits.csv.gz"
MIN_ROWS = 10


def _col(header, *needles):
    low = [h.lower().strip() for h in header]
    for i, h in enumerate(low):
        if all(n in h for n in needles):
            return header[i]
    return None


def _exact(header, name):
    return next((c for c in header if c.strip().lower() == name.lower()), None)


def _num(v):
    try:
        return float(str(v).strip())
    except ValueError:
        return None


def _pct(vals, q):
    vals = sorted(vals)
    if not vals:
        return None
    k = (len(vals) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(vals) - 1)
    return vals[lo] + (vals[hi] - vals[lo]) * (k - lo)


def build(paths, out: Path) -> int:
    waits = defaultdict(list)
    for path in paths:
        with open(path, newline="", encoding="utf-8-sig") as f:
            r = csv.DictReader(f)
            h = r.fieldnames or []
            # Current awt.cbp.gov "Export to CSV" headers first, then the older report layout.
            airport = _exact(h, "AirportCode") or _col(h, "airport")
            hour = _exact(h, "HourRange") or _col(h, "hour")
            citizen = _exact(h, "UsaPassengerAverageWait") or _col(h, "us citizen", "average")
            visitor = (_exact(h, "NonUsaPassengerAverageWait") or _col(h, "non us", "average")
                       or _col(h, "non-us", "average"))
            if not (airport and hour and citizen and visitor):
                raise SystemExit(f"{path}: could not find airport/hour/citizen/visitor columns in {h}")
            for row in r:
                code = (row[airport] or "").strip().upper()[:3]
                m = re.match(r"\s*(\d{1,2})", row[hour] or "")
                if not code or not m:
                    continue
                hh = int(m.group(1)) % 24
                for group, col in (("citizen", citizen), ("visitor", visitor)):
                    v = _num(row[col])
                    if v is None:
                        continue
                    waits[(code, f"{hh:02d}", group)].append(v)
                    waits[(code, "*", group)].append(v)
    out.parent.mkdir(parents=True, exist_ok=True)
    kept = 0
    with gzip.open(out, "wt", newline="") as f:
        w = csv.writer(f)
        w.writerow(["key", "typical", "slow", "n"])
        for (code, hh, group), vals in sorted(waits.items()):
            if len(vals) < MIN_ROWS:
                continue
            typical, slow = round(_pct(vals, 0.5)), round(_pct(vals, 0.9))
            w.writerow([f"imm|{code}|{hh}|{group}", typical, max(typical, slow), len(vals)])
            kept += 1
    print(f"wrote {out} ({kept} keys)", file=sys.stderr)
    return kept


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args()
    build([Path(p) for p in a.files], Path(a.out))


if __name__ == "__main__":
    main()
