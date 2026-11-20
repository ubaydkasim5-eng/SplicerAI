"""Traveller-facing 0-10 ratings for safety (risk) and ease (convenience).

Safety is built from the chance the whole trip fails. A plain "chance x 10"
would be misleading: 85% sounds like 8.5/10, but it means 1 trip in 7 breaks.
So failure chance is mapped through anchors that line up with the grades:

  fails  0%  -> 10
  fails  4%  ->  8    grade A from here up   green  "Very likely to work"
  fails  8%  ->  7    grade B                lime   "Likely to work"
  fails 15%  ->  5    grade C                amber  "Some risk"
  fails 50%+ ->  0    grade D below 5        red    "Risky"

Older risk paths without a failure chance (round-trip splits on the heuristic
model) use their 0-100 score / 10, whose bands already line up (75+ low risk).

Ease is the convenience score / 10:
  8+ green Easy, 6.5+ lime Manageable, 5+ amber Tiring, below 5 red Hard.
"""
from typing import Optional, Tuple

_ANCHORS = ((0.0, 10.0), (0.04, 8.0), (0.08, 7.0), (0.15, 5.0), (0.50, 0.0))


def safety_from_failure(f: float) -> float:
    f = min(max(f, 0.0), 1.0)
    for (f0, s0), (f1, s1) in zip(_ANCHORS, _ANCHORS[1:]):
        if f <= f1:
            return round(s0 + (s1 - s0) * (f - f0) / (f1 - f0), 1)
    return 0.0


GRADE_CAP = {"A": 10.0, "B": 7.9, "C": 6.9, "D": 4.9}   # a grade can be lowered by other rules (tight slack)


def safety(completion_chance: Optional[float], miss_chance: Optional[float], score: int,
           grade: Optional[str] = None) -> float:
    if completion_chance is not None:
        return min(safety_from_failure(1 - completion_chance), GRADE_CAP.get(grade or "A", 10.0))
    if miss_chance is not None:
        return safety_from_failure(miss_chance)
    return round(score / 10, 1)


def safety_band(rating: float) -> Tuple[str, str]:
    if rating >= 8:
        return "green", "Very likely to work"
    if rating >= 7:
        return "lime", "Likely to work"
    if rating >= 5:
        return "amber", "Some risk"
    return "red", "Risky"


def ease_band(rating: float) -> Tuple[str, str]:
    if rating >= 8:
        return "green", "Easy"
    if rating >= 6.5:
        return "lime", "Manageable"
    if rating >= 5:
        return "amber", "Tiring"
    return "red", "Hard"
