"""Module D: deterministic risk evaluation & badging.

score = 60 * min(1, buffer / 120) + 40 * on_time_rate          (0..100)

  buffer        = layover minus self-transfer MCT, in minutes
  on_time_rate  = historical on-time rate of the inbound (Leg 1) flight

  score >= 75            -> low     (green)
  50 <= score < 75       -> medium  (yellow)
  score < 50             -> high    (red)

Two overrides keep the badge honest at the extremes: a buffer under 30 minutes is
always high risk, and an inbound flight on time less than 65% of the time can
never be rated low.

With real delay history (US flights, from BTS) the score answers the question
directly instead: what share of the time did the inbound flight arrive later
than the buffer, or get cancelled or diverted?

  score = 100 - 5 * miss%       low <= 5% miss, medium <= 10%, high above
"""
from typing import Optional

from .models import RiskAssessment, RiskLevel

LOW_MISS = 0.05
MEDIUM_MISS = 0.10

FULL_BUFFER_MINUTES = 120
TIGHT_BUFFER_MINUTES = 30
UNRELIABLE_ON_TIME_RATE = 0.65


def assess(layover_minutes: int, mct_minutes: int, on_time_rate: float, stats=None) -> RiskAssessment:
    if stats is not None:
        return _from_history(layover_minutes, mct_minutes, stats)
    buffer = layover_minutes - mct_minutes
    otp = max(0.0, min(1.0, on_time_rate))
    score = round(60 * max(0.0, min(1.0, buffer / FULL_BUFFER_MINUTES)) + 40 * otp)

    if score >= 75:
        level = RiskLevel.low
    elif score >= 50:
        level = RiskLevel.medium
    else:
        level = RiskLevel.high

    reasons = []
    if buffer < TIGHT_BUFFER_MINUTES:
        level = RiskLevel.high
        reasons.append(f"Only {buffer} min beyond the {mct_minutes} min minimum connection time")
    elif buffer < FULL_BUFFER_MINUTES:
        reasons.append(f"{buffer} min buffer beyond the {mct_minutes} min minimum connection time")
    else:
        reasons.append(f"Ample {buffer} min buffer beyond minimum connection time")

    if otp < UNRELIABLE_ON_TIME_RATE:
        if level == RiskLevel.low:
            level = RiskLevel.medium
        reasons.append(f"Inbound flight is on time only {otp:.0%} of the time")
    elif otp >= 0.85:
        reasons.append(f"Inbound flight is on time {otp:.0%} of the time")
    else:
        reasons.append(f"Inbound flight on-time rate {otp:.0%}")

    # Keep the published score inside the band of the final badge.
    if level == RiskLevel.high:
        score = min(score, 49)
    elif level == RiskLevel.medium:
        score = min(score, 74)

    return RiskAssessment(
        level=level, score=score, buffer_minutes=buffer, on_time_rate=round(otp, 3), reasons=reasons
    )


def _from_history(layover_minutes: int, mct_minutes: int, stats) -> RiskAssessment:
    """Risk from how often the inbound flight has actually been too late (or not flown at all)."""
    buffer = layover_minutes - mct_minutes
    miss = stats.miss_chance(buffer)
    score = max(0, min(100, round(100 - 500 * miss)))
    level = RiskLevel.low if miss <= LOW_MISS else RiskLevel.medium if miss <= MEDIUM_MISS else RiskLevel.high
    if buffer < TIGHT_BUFFER_MINUTES:
        level = RiskLevel.high

    pct = _pct(miss)
    cancel = stats.cancelled + stats.diverted
    reasons = []
    if buffer < TIGHT_BUFFER_MINUTES:
        reasons.append(f"Only {buffer} min beyond the {mct_minutes} min minimum connection time")
    else:
        reasons.append(f"{_dur(buffer)} to spare beyond the {mct_minutes} min minimum connection time")
    what = f"more than {_dur(buffer)} late, cancelled or diverted" if buffer <= 6 * 60 else "cancelled or diverted"
    reasons.append(f"{stats.basis}: {what} on {pct} of {stats.n:,} flights ({stats.period})")
    if cancel >= 0.02:
        reasons.append(f"Cancelled or diverted on {_pct(cancel)} of flights")
    reasons.append(f"On time (within 15 min) {stats.on_time_rate:.0%} of the time")
    if stats.level in ("route", "any", "airport"):
        reasons.append("No history for this exact flight number, so this uses the route's record")

    if level == RiskLevel.high:
        score = min(score, 49)
    elif level == RiskLevel.medium:
        score = min(max(score, 50), 74)
    else:
        score = max(score, 75)
    return RiskAssessment(
        level=level, score=score, buffer_minutes=buffer, on_time_rate=round(stats.on_time_rate, 3),
        reasons=reasons, miss_chance=round(miss, 4),
        history=f"{stats.basis}, {stats.n:,} flights, {stats.period}",
    )


def _pct(x: float) -> str:
    if x < 0.01:
        return "under 1%"
    return f"{x:.0%}" if x >= 0.095 else f"{x:.1%}".replace(".0%", "%")


def _dur(minutes: int) -> str:
    if minutes < 120:
        return f"{minutes} min"
    h = minutes / 60
    return f"{h:.0f} h" if h < 48 else f"{h / 24:.0f} days"
