"""Day floors, reliability, and deterministic day permutation."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence

OFTEN_FLOOR = 20  # share >= 0.25
USUAL_FLOOR = 40  # 0.05 <= share < 0.25
RARE_FLOOR = 80  # share < 0.05

__all__ = [
    "OFTEN_FLOOR",
    "RARE_FLOOR",
    "USUAL_FLOOR",
    "day_floor",
    "permute_days",
    "reliability",
]


def day_floor(share: float) -> int:
    if share >= 0.25:
        return OFTEN_FLOOR
    if share >= 0.05:
        return USUAL_FLOOR
    return RARE_FLOOR


def reliability(day_count: int, rho1: float) -> float:
    """R(D) = D*rho1 / (1 + (D-1)*rho1). Gate is R(D) >= 0.70."""
    if day_count <= 0:
        return 0.0
    return (day_count * rho1) / (1 + (day_count - 1) * rho1)


def permute_days(days: Sequence[int], seed: bytes) -> list[int]:
    """Deterministic Fisher–Yates shuffle. ``seed`` is SHA-256 bytes."""
    items = list(days)
    material = seed if seed else hashlib.sha256(b"").digest()
    for counter, index in enumerate(range(len(items) - 1, 0, -1)):
        block = hashlib.sha256(material + counter.to_bytes(8, "big")).digest()
        swap_at = int.from_bytes(block[:8], "big") % (index + 1)
        items[index], items[swap_at] = items[swap_at], items[index]
    return items
