"""
Hot Job Scorer — computes urgency_score and determines if a job is "hot".

Urgency formula combines three signals:
  1. fit_score    — how good the job is for Devadatta (0-100, from Claude)
  2. applicant_count — lower = less competition = more urgent
  3. posted_hours_ago — newer = more urgent (decays linearly over 72 hours)

Final score range: ~0–3.0 (higher = act faster)
Hot threshold: applicant_count ≤ hot_applicant_max AND posted_hours_ago ≤ hot_hours_max
"""

from __future__ import annotations

import math


def urgency_score(
    fit_score: int,
    applicant_count: int,
    posted_hours_ago: float,
) -> float:
    """
    Compute urgency score. Higher = apply first.

    fit_score: 0-100
    applicant_count: -1 if unknown (treated as 50)
    posted_hours_ago: -1 if unknown (treated as 48)
    """
    if applicant_count < 0:
        applicant_count = 50    # moderate unknown competition
    if posted_hours_ago < 0:
        posted_hours_ago = 48   # assume middle-aged

    # Applicant factor: log scale. 5 applicants → high, 200+ → low
    # log(5+2) ≈ 1.95, log(200+2) ≈ 5.31
    applicant_factor = 1.0 / math.log(applicant_count + 2)

    # Recency factor: 1.0 at 0h, 0.0 at 72h, capped at 0
    recency_factor = max(0.0, 1.0 - (posted_hours_ago / 72.0))

    # Combined — fit is the multiplier so a bad-fit hot job still ranks lower
    score = (fit_score / 100.0) * applicant_factor * (1.0 + recency_factor)
    return round(score, 4)


def is_hot(
    applicant_count: int,
    posted_hours_ago: float,
    hot_applicant_max: int = 25,
    hot_hours_max: float = 48.0,
) -> bool:
    """
    A job is HOT if it was posted recently AND has few applicants.
    These get Easy Applied immediately, ahead of the regular queue.
    """
    if applicant_count < 0 or posted_hours_ago < 0:
        return False
    return applicant_count <= hot_applicant_max and posted_hours_ago <= hot_hours_max


def classify(
    fit_score: int,
    applicant_count: int,
    posted_hours_ago: float,
    fit_threshold: int = 68,
    hot_applicant_max: int = 25,
    hot_hours_max: float = 48.0,
) -> str:
    """
    Returns priority tier for a job:
      "hot"      — few applicants, fresh, good fit → apply immediately
      "warm"     — good fit, reasonable competition
      "cold"     — low fit or too many applicants → email/LinkedIn outreach only
      "skip"     — below fit threshold
    """
    if fit_score < fit_threshold:
        return "skip"
    if is_hot(applicant_count, posted_hours_ago, hot_applicant_max, hot_hours_max):
        return "hot"
    if applicant_count <= 100 or applicant_count < 0:
        return "warm"
    return "cold"
