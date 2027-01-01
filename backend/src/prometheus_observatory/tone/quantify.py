"""FORM-03/03b census shares and FORM-18 adjusted quantification.

Published tone shares come from the census. Classify-and-count cue shares are a
method-page diagnostic only. A single message never receives a computed badge
(FORM-01 / DEF-10).
"""

from __future__ import annotations

import hashlib
from typing import Any

import numpy as np

from .census import form03_prevalence, part_share_allowed

FORM18_DRAWS = 4_000
FORM01_NOTE = "одному сообщению ярлык тона не ставится"


def _clip01(value: float) -> float:
    return float(min(1.0, max(0.0, value)))


def rogan_gladen(p_raw: float, sensitivity: float, specificity: float) -> float | None:
    """FORM-18 adjusted count: ``(p_raw + c - 1) / (s + c - 1)`` clipped to [0, 1]."""
    denom = sensitivity + specificity - 1.0
    if denom <= 0:
        return None
    return _clip01((p_raw + specificity - 1.0) / denom)


def classify_and_count(marked: int, total: int) -> dict[str, Any]:
    """Raw cue or model share. Diagnostic only; never a published census share."""
    if total <= 0:
        return {
            "method": "classify_and_count",
            "p_raw": None,
            "published": False,
            "role": "method_page_diagnostic",
        }
    return {
        "method": "classify_and_count",
        "p_raw": marked / total,
        "marked": int(marked),
        "total": int(total),
        "published": False,
        "role": "method_page_diagnostic",
        "note": "сырая доля классификатора не является долей переписи",
    }


def adjusted_count(
    p_raw: float,
    sensitivity: float,
    specificity: float,
) -> dict[str, Any]:
    """ACC / Rogan–Gladen correction of a classify-and-count share."""
    p_adj = rogan_gladen(p_raw, sensitivity, specificity)
    return {
        "method": "adjusted_count",
        "p_raw": float(p_raw),
        "sensitivity": float(sensitivity),
        "specificity": float(specificity),
        "p_adj": p_adj,
        "published": False,
        "role": "method_page_diagnostic",
    }


def probabilistic_classify_and_count(probabilities: list[float]) -> dict[str, Any]:
    if not probabilities:
        return {
            "method": "pcc",
            "p_raw": None,
            "published": False,
            "role": "method_page_diagnostic",
        }
    clipped = [_clip01(float(item)) for item in probabilities]
    return {
        "method": "pcc",
        "p_raw": float(sum(clipped) / len(clipped)),
        "n": len(clipped),
        "published": False,
        "role": "method_page_diagnostic",
    }


def pacc(
    probabilities: list[float],
    sensitivity: float,
    specificity: float,
) -> dict[str, Any]:
    """Probabilistic adjusted classify-and-count."""
    raw = probabilistic_classify_and_count(probabilities)
    p_raw = raw["p_raw"]
    p_adj = None if p_raw is None else rogan_gladen(float(p_raw), sensitivity, specificity)
    return {
        "method": "pacc",
        "p_raw": p_raw,
        "p_adj": p_adj,
        "sensitivity": float(sensitivity),
        "specificity": float(specificity),
        "published": False,
        "role": "method_page_diagnostic",
    }


def _beta_draws(successes: float, trials: float, rng: np.random.Generator, size: int) -> np.ndarray:
    a = max(successes, 0.0) + 0.5
    b = max(trials - successes, 0.0) + 0.5
    return rng.beta(a, b, size=size)


def form18_adjusted_prevalence(
    *,
    p_raw: float,
    sensitivity_hits: int,
    sensitivity_n: int,
    specificity_hits: int,
    specificity_n: int,
    seed: str = "form18",
    draws: int = FORM18_DRAWS,
) -> dict[str, Any]:
    """FORM-18 with Monte Carlo / Beta uncertainty on lottery s and c."""
    material = int(hashlib.sha256(seed.encode()).hexdigest()[:16], 16)
    rng = np.random.default_rng(material)
    s_draws = _beta_draws(sensitivity_hits, sensitivity_n, rng, draws)
    c_draws = _beta_draws(specificity_hits, specificity_n, rng, draws)
    adjusted: list[float] = []
    for sensitivity, specificity in zip(s_draws, c_draws, strict=True):
        value = rogan_gladen(p_raw, float(sensitivity), float(specificity))
        if value is not None:
            adjusted.append(value)
    if not adjusted:
        return {
            "method": "form18",
            "p_raw": float(p_raw),
            "p_adj": None,
            "p_adj_median": None,
            "p_adj_p05": None,
            "p_adj_p95": None,
            "published": False,
            "role": "method_page_diagnostic",
            "reason": "sensitivity_plus_specificity_not_above_one",
        }
    array = np.asarray(adjusted, dtype=float)
    p05, median, p95 = np.quantile(array, [0.05, 0.50, 0.95])
    point_s = (sensitivity_hits + 0.5) / (sensitivity_n + 1.0) if sensitivity_n >= 0 else 0.5
    point_c = (specificity_hits + 0.5) / (specificity_n + 1.0) if specificity_n >= 0 else 0.5
    return {
        "method": "form18",
        "p_raw": float(p_raw),
        "sensitivity": float(point_s),
        "specificity": float(point_c),
        "p_adj": rogan_gladen(p_raw, float(point_s), float(point_c)),
        "p_adj_median": float(median),
        "p_adj_p05": float(p05),
        "p_adj_p95": float(p95),
        "draws": int(len(adjusted)),
        "published": False,
        "role": "method_page_diagnostic",
        "note": "опубликованные доли тона берутся из переписи FORM-03 / FORM-03b",
    }


def calibration_corrected_share(
    raw_probabilities: list[float],
    calibrated_probabilities: list[float],
    *,
    sensitivity: float,
    specificity: float,
) -> dict[str, Any]:
    """Compare raw vs calibrated aggregate guesses; still not a census share."""
    raw = pacc(raw_probabilities, sensitivity, specificity)
    calibrated = pacc(calibrated_probabilities, sensitivity, specificity)
    return {
        "method": "calibration_correction",
        "raw": raw,
        "calibrated": calibrated,
        "published": False,
        "role": "method_page_diagnostic",
    }


def manski_unresolved_bounds(
    marked: int,
    unmarked: int,
    unresolved: int,
) -> dict[str, Any]:
    """FORM-03b: unresolved is never imputed as zero."""
    total = marked + unmarked + unresolved
    if total <= 0:
        return {
            "manski_lower": None,
            "manski_upper": None,
            "unresolved": 0,
            "imputed_as_zero": False,
        }
    return {
        "manski_lower": marked / total,
        "manski_upper": (marked + unresolved) / total,
        "unresolved": int(unresolved),
        "unresolved_share": unresolved / total,
        "imputed_as_zero": False,
        "silence_is_consensus": False,
    }


def census_share(
    cells: dict[str, dict[str, int]],
    *,
    seed: str = "form03",
    reading_count: int | None = None,
) -> dict[str, Any]:
    """Published FORM-03 / FORM-03b share. Classify-and-count is not used."""
    result = form03_prevalence(cells, seed=seed)
    allowed = True if reading_count is None else part_share_allowed(reading_count)
    return {
        **result,
        "method": "form03",
        "published": bool(allowed and result.get("primary_median") is not None),
        "part_share_allowed": allowed,
        "source": "census",
        "classify_and_count_used": False,
    }


def single_message_badge(_message_id: str, _guess: Any = None) -> dict[str, Any]:
    """FORM-01: never attach a computed tone label to one message."""
    return {
        "badge": None,
        "allowed": False,
        "reason": FORM01_NOTE,
        "form": "FORM-01",
    }
