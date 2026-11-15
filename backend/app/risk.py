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
"""
from .models import RiskAssessment, RiskLevel

FULL_BUFFER_MINUTES = 120
TIGHT_BUFFER_MINUTES = 30
UNRELIABLE_ON_TIME_RATE = 0.65


def assess(layover_minutes: int, mct_minutes: int, on_time_rate: float) -> RiskAssessment:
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
