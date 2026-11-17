"""Visa v0: can this passport enter the split-point country?

A self-transfer almost always means passing immigration at the split point
(bags must be collected and re-checked), and a stopover certainly does, so the
traveller needs the right to ENTER that country, not just transit it.

Data: passport-index-dataset (github.com/ilyankou/passport-index-dataset, MIT),
tidy ISO-2 file in app/data/visa_requirements.csv. It describes tourist entry
and does not model transit-without-visa exemptions, so results are a screen,
not a guarantee. Swap in Sherpa or IATA Timatic behind `VisaChecker` later.
"""
import csv
from pathlib import Path
from typing import Dict, Optional, Tuple

from .models import VisaCheck, VisaStatus

DATA = Path(__file__).parent / "data" / "visa_requirements.csv"


class VisaChecker:
    source = "passport-index dataset (v0 screen)"

    def __init__(self, path: Optional[Path] = None):
        self._rules: Dict[Tuple[str, str], str] = {}
        p = path or DATA
        if p.exists():
            with open(p, newline="", encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    self._rules[(r["Passport"].upper(), r["Destination"].upper())] = r["Requirement"].strip().lower()

    def check(self, nationality: Optional[str], country: str) -> VisaCheck:
        if not nationality:
            return VisaCheck(status=VisaStatus.unknown, requirement=None,
                             note="Add your nationality to check entry rules at the stop")
        nat, country = nationality.upper(), country.upper()
        if nat == country:
            return VisaCheck(status=VisaStatus.ok, requirement="citizen", note="Home country")
        req = self._rules.get((nat, country))
        if req is None:
            return VisaCheck(status=VisaStatus.unknown, requirement=None,
                             note=f"No entry rule on file for {nat} passports in {country}; check before booking")
        if req in ("visa free", "-1") or req.isdigit():
            days = f" up to {req} days" if req.isdigit() else ""
            return VisaCheck(status=VisaStatus.ok, requirement=req, note=f"Visa-free entry{days}")
        if req in ("eta", "e-visa", "visa on arrival"):
            label = {"eta": "an electronic travel authorisation (ETA)", "e-visa": "an e-visa",
                     "visa on arrival": "a visa on arrival"}[req]
            return VisaCheck(status=VisaStatus.action, requirement=req, note=f"Needs {label} for the stop")
        if req in ("visa required", "no admission", "covid ban"):
            return VisaCheck(status=VisaStatus.blocked, requirement=req,
                             note="Visa required to leave the airport and re-check bags here")
        return VisaCheck(status=VisaStatus.unknown, requirement=req, note=f"Entry rule: {req}")
