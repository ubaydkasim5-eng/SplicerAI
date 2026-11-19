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


# ------------------------------------------------------------------ whole-trip model (v1)
#
# Chance the trip works = ticket 1 arrives in time  x  ticket 2 operates,
# worked out separately for a normal day and a bad (disrupted) day at the
# connection airport and then blended, because on a bad day both tickets tend
# to fail together.
#
#   ticket 1 fails: cancelled or diverted, or lands later than
#                   (layover - time the transfer needs)
#   ticket 2 fails: cancelled
#
# The transfer is checked against a typical day (85% weight) and a slow day
# (15% weight: long passport queue, slow bags).

GRADE_A, GRADE_B, GRADE_C = 0.96, 0.92, 0.85
SLOW_SHARE = 0.15
DEFAULT_CANCEL = 0.015          # industry-wide cancellation share, when no history exists
DEFAULT_TAIL_MINUTES = 55       # with no history: lateness past 15 min fades by e every 55 min
TIGHT_SLACK = 30


class _Fallback:
    """Delay curve for a flight with no history, from its on-time rate alone."""

    def __init__(self, on_time_rate: float):
        self.cancelled = DEFAULT_CANCEL
        self.diverted = 0.0
        self.p15 = max(0.0, min(1.0, 1 - on_time_rate - DEFAULT_CANCEL))

    def late_over(self, minutes: float) -> float:
        import math
        if minutes <= 15:
            return self.p15 + (0.5 - self.p15) * max(0.0, (15 - minutes) / 15) if self.p15 < 0.5 else self.p15
        return self.p15 * math.exp(-(minutes - 15) / DEFAULT_TAIL_MINUTES)


def grade_for(chance: float) -> str:
    return "A" if chance >= GRADE_A else "B" if chance >= GRADE_B else "C" if chance >= GRADE_C else "D"


def _late(curve, slack: float) -> float:
    return 1.0 if slack <= 0 else curve.late_over(slack)


def assess_chain(
    layover_minutes: int,
    mct_minutes: int,
    transfer,                      # transfer.TransferEstimate
    leg1_on_time: float,
    leg1_stats,                    # ontime.DelayStats or None
    leg2_on_time: float,
    leg2_stats,
    day=None,                      # weather.DayRisk
    recovery_options: Optional[int] = None,
    hours_to_next: Optional[float] = None,
    next_day: bool = False,
    destination_city: str = "your destination",
) -> RiskAssessment:
    from .weather import NEUTRAL
    day = day or NEUTRAL
    c1 = leg1_stats or _Fallback(leg1_on_time)
    c2 = leg2_stats or _Fallback(leg2_on_time)
    cancel1 = c1.cancelled + c1.diverted
    cancel2 = c2.cancelled

    slack_typ = layover_minutes - transfer.typical
    slack_slow = layover_minutes - transfer.slow
    late = (1 - SLOW_SHARE) * _late(c1, slack_typ) + SLOW_SHARE * _late(c1, slack_slow)

    def leg1_ok(late_m: float, cancel_m: float) -> float:
        return 1 - min(1.0, cancel1 * cancel_m + late * late_m)

    def leg2_ok(cancel_m: float) -> float:
        return 1 - min(1.0, cancel2 * cancel_m)

    ml, mc = day.month_late_mult, day.month_cancel_mult
    lb, cb = day.late_mult_bad, day.cancel_mult_bad
    ln, cn = day.normal_mult(lb), day.normal_mult(cb)
    p = day.p_bad
    if next_day:
        # Ticket 2 flies on another day: a storm on arrival day doesn't also hit it.
        ok1 = p * leg1_ok(ml * lb, mc * cb) + (1 - p) * leg1_ok(ml * ln, mc * cn)
        chance = ok1 * leg2_ok(mc)
        fail1, fail2 = 1 - ok1, 1 - leg2_ok(mc)
    else:
        chance = (p * leg1_ok(ml * lb, mc * cb) * leg2_ok(mc * cb)
                  + (1 - p) * leg1_ok(ml * ln, mc * cn) * leg2_ok(mc * cn))
        fail1 = 1 - (p * leg1_ok(ml * lb, mc * cb) + (1 - p) * leg1_ok(ml * ln, mc * cn))
        fail2 = 1 - (p * leg2_ok(mc * cb) + (1 - p) * leg2_ok(mc * cn))
    chance = max(0.0, min(1.0, chance))

    grade = grade_for(chance)
    if slack_typ < TIGHT_SLACK:
        grade = "D"
    level = {"A": RiskLevel.low, "B": RiskLevel.low, "C": RiskLevel.medium, "D": RiskLevel.high}[grade]

    # Reasons, biggest driver first.
    drivers = []
    late_part = late * ml
    if slack_typ < TIGHT_SLACK:
        drivers.append((1.0, f"Only {max(0, slack_typ)} min to spare after the {transfer.typical} min the transfer takes"))
    else:
        drivers.append((late_part, f"{_dur(slack_typ)} to spare after the {_dur(transfer.typical)} the transfer takes; "
                                   f"ticket 1 lands later than that {_pct(late_part)} of the time"))
    if cancel1 >= 0.01:
        drivers.append((cancel1 * mc, f"Ticket 1 is cancelled or diverted on {_pct(cancel1)} of flights"))
    if cancel2 >= 0.01:
        drivers.append((cancel2 * mc, f"Ticket 2 is cancelled on {_pct(cancel2)} of flights"))
    if day.note:
        drivers.append((p * 0.5 + max(0.0, ml - 1) * 0.1 + 0.02, day.note))
    reasons = [r for _, r in sorted(drivers, key=lambda t: -t[0])][:3]
    if recovery_options is not None:
        if recovery_options >= 3:
            reasons.append(f"If you miss ticket 2: {recovery_options} later flights to {destination_city} within 24 h")
        elif recovery_options > 0:
            reasons.append(f"If you miss ticket 2: only {recovery_options} later flight{'s' if recovery_options > 1 else ''} "
                           f"to {destination_city} within 24 h, so a miss is costly")
        elif hours_to_next is not None:
            reasons.append(f"If you miss ticket 2: the next flight to {destination_city} we saw is "
                           f"{round(hours_to_next)} h later, so a miss is costly")
        else:
            reasons.append(f"If you miss ticket 2: no later flight to {destination_city} within 24 h, so a miss is costly")
    basis = (leg1_stats.basis + f", {leg1_stats.n:,} flights, {leg1_stats.period}") if leg1_stats else \
        "Industry-average delays (no flight history for this route yet)"

    from .models import TransferStep
    buffer = layover_minutes - mct_minutes
    return RiskAssessment(
        level=level,
        score=round(chance * 100),
        buffer_minutes=buffer,
        on_time_rate=round(leg1_on_time, 3),
        reasons=reasons,
        miss_chance=round(1 - chance, 4),
        history=basis,
        grade=grade,
        completion_chance=round(chance, 4),
        transfer_minutes=transfer.typical,
        transfer_steps=[TransferStep(label=s.label, minutes=s.typical, slow_minutes=s.slow) for s in transfer.parts],
        recovery_options=recovery_options,
        weather=day.note,
        factors={
            "ticket1_late": round(late, 4), "ticket1_cancel": round(cancel1, 4), "ticket2_cancel": round(cancel2, 4),
            "ticket1_fail": round(fail1, 4), "ticket2_fail": round(fail2, 4), "p_bad_day": round(p, 4),
            "slack_typical": slack_typ, "slack_slow": slack_slow,
        },
    )
