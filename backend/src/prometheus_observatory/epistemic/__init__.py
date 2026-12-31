"""Shared Anti-Barnum challenge packets and cognitive-forcing reviews."""

from .barnum import (
    BARNUM_SHARE_THRESHOLD,
    BARNUM_SPECIFICITY_THRESHOLD,
    barnum_specificity,
    compute_base_rate,
    split_half_score,
)
from .packets import (
    SEAM_KEYS,
    EpistemicScopeError,
    build_challenge_packet,
    challenge_packet,
    get_packet,
)
from .reviews import (
    CognitiveForcingError,
    calibration_summary,
    latest_review_status,
    record_review,
    review_history,
)

__all__ = [
    "BARNUM_SHARE_THRESHOLD",
    "BARNUM_SPECIFICITY_THRESHOLD",
    "CognitiveForcingError",
    "EpistemicScopeError",
    "SEAM_KEYS",
    "barnum_specificity",
    "build_challenge_packet",
    "calibration_summary",
    "challenge_packet",
    "compute_base_rate",
    "get_packet",
    "latest_review_status",
    "record_review",
    "review_history",
    "split_half_score",
]
