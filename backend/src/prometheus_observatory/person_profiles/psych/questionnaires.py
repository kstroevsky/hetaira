"""Consent lifecycle and Russian questionnaire scoring with bands."""

from __future__ import annotations

from typing import Any

import numpy as np
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ...excluded_people import excluded_participants
from ...models import (
    Participant,
    PersonConsent,
    PsychQuestionnaire,
    TraitResult,
    new_id,
    now_utc,
)

INSTRUMENTS = ("bfi2_ru", "hexaco_ru", "pvq_ru", "pvqrr_ru", "ipip50_ru")
ITEM_COUNTS = {
    "bfi2_ru": 60,
    "hexaco_ru": 60,
    "pvq_ru": 40,
    "pvqrr_ru": 57,
    "ipip50_ru": 50,
}
PUBLISHED_ALPHA = {
    "bfi2_ru": 0.80,
    "hexaco_ru": 0.78,
    "pvq_ru": 0.72,
    "pvqrr_ru": 0.74,
    "ipip50_ru": 0.79,
}
Z_BAND = 1.645

# IPIP-50 Factor Markers: + keyed unless listed reverse. Order E, A, C, ES, I cycling.
# Official reverse keys: E 6/16/26/36/46; A 2/12/22/32; C 8/18/28/38;
# ES 4/14/24/29/34/39/44/49; I 10/20/30.
IPIP_REVERSE = frozenset(
    {
        6, 16, 26, 36, 46,
        2, 12, 22, 32,
        8, 18, 28, 38,
        4, 14, 24, 29, 34, 39, 44, 49,
        10, 20, 30,
    }
)
LIKERT_HIGH = {
    "bfi2_ru": 5,
    "hexaco_ru": 5,
    "pvq_ru": 6,
    "pvqrr_ru": 6,
    "ipip50_ru": 5,
}
IPIP_SCALES = {
    "extraversion": tuple(range(1, 51, 5)),
    "agreeableness": tuple(range(2, 51, 5)),
    "conscientiousness": tuple(range(3, 51, 5)),
    "emotional_stability": tuple(range(4, 51, 5)),
    "intellect": tuple(range(5, 51, 5)),
}
# BFI-2 60 published domain/facet key (Soto & John 2017). R = reverse.
BFI2_FACETS = {
    "sociability": (1, 16, 31, 46),
    "assertiveness": (6, 21, 36, 51),
    "energy_level": (11, 26, 41, 56),
    "compassion": (2, 17, 32, 47),
    "respectfulness": (7, 22, 37, 52),
    "trust": (12, 27, 42, 57),
    "organization": (3, 18, 33, 48),
    "productiveness": (8, 23, 38, 53),
    "responsibility": (13, 28, 43, 58),
    "anxiety": (4, 19, 34, 49),
    "depression": (9, 24, 39, 54),
    "emotional_volatility": (14, 29, 44, 59),
    "intellectual_curiosity": (10, 25, 40, 55),
    "aesthetic_sensitivity": (5, 20, 35, 50),
    "creative_imagination": (15, 30, 45, 60),
}
BFI2_DOMAINS = {
    "extraversion": (1, 6, 11, 16, 21, 26, 31, 36, 41, 46, 51, 56),
    "agreeableness": (2, 7, 12, 17, 22, 27, 32, 37, 42, 47, 52, 57),
    "conscientiousness": (3, 8, 13, 18, 23, 28, 33, 38, 43, 48, 53, 58),
    "negative_emotionality": (4, 9, 14, 19, 24, 29, 34, 39, 44, 49, 54, 59),
    "open_mindedness": (5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55, 60),
}
BFI2_REVERSE = frozenset(
    {
        3, 4, 5, 8, 9, 11, 12, 16, 17, 22, 23, 24, 25, 26, 28, 29, 30, 31,
        36, 37, 42, 44, 45, 47, 48, 49, 50, 51, 55, 58,
    }
)
# HEXACO-PI-R 60 published facet key (Ashton & Lee).
HEXACO60_FACETS = {
    "sincerity": (6, 30, 54),
    "fairness": (12, 36, 60),
    "greed_avoidance": (18, 42),
    "modesty": (24, 48),
    "fearfulness": (5, 29, 53),
    "anxiety": (11, 35),
    "dependence": (17, 41),
    "sentimentality": (23, 47, 59),
    "social_self_esteem": (4, 28, 52),
    "social_boldness": (10, 34, 58),
    "sociability": (16, 40),
    "liveliness": (22, 46),
    "forgiveness": (3, 27),
    "gentleness": (9, 33, 51),
    "flexibility": (15, 39, 57),
    "patience": (21, 45),
    "organization": (2, 26),
    "diligence": (8, 32),
    "perfectionism": (14, 38, 50),
    "prudence": (20, 44, 56),
    "aesthetic_appreciation": (1, 25),
    "inquisitiveness": (7, 31),
    "creativity": (13, 37, 49),
    "unconventionality": (19, 43, 55),
}
HEXACO60_REVERSE = frozenset(
    {
        30, 12, 60, 42, 24, 48, 53, 35, 41, 59, 28, 52, 10, 46, 9, 15, 57,
        21, 26, 32, 14, 20, 44, 56, 1, 31, 49, 19, 55,
    }
)
HEXACO60_DOMAINS = {
    "honesty_humility": (6, 12, 18, 24, 30, 36, 42, 48, 54, 60),
    "emotionality": (5, 11, 17, 23, 29, 35, 41, 47, 53, 59),
    "extraversion": (4, 10, 16, 22, 28, 34, 40, 46, 52, 58),
    "agreeableness": (3, 9, 15, 21, 27, 33, 39, 45, 51, 57),
    "conscientiousness": (2, 8, 14, 20, 26, 32, 38, 44, 50, 56),
    "openness": (1, 7, 13, 19, 25, 31, 37, 43, 49, 55),
}
# HEXACO-PI-R 100 published facet key.
HEXACO100_FACETS = {
    "sincerity": (6, 30, 54, 78),
    "fairness": (12, 36, 60, 84),
    "greed_avoidance": (18, 42, 66, 90),
    "modesty": (24, 48, 72, 96),
    "fearfulness": (5, 29, 53, 77),
    "anxiety": (11, 35, 59, 83),
    "dependence": (17, 41, 65, 89),
    "sentimentality": (23, 47, 71, 95),
    "social_self_esteem": (4, 28, 52, 76),
    "social_boldness": (10, 34, 58, 82),
    "sociability": (16, 40, 64, 88),
    "liveliness": (22, 46, 70, 94),
    "forgiveness": (3, 27, 51, 75),
    "gentleness": (9, 33, 57, 81),
    "flexibility": (15, 39, 63, 87),
    "patience": (21, 45, 69, 93),
    "organization": (2, 26, 50, 74),
    "diligence": (8, 32, 56, 80),
    "perfectionism": (14, 38, 62, 86),
    "prudence": (20, 44, 68, 92),
    "aesthetic_appreciation": (1, 25, 49, 73),
    "inquisitiveness": (7, 31, 55, 79),
    "creativity": (13, 37, 61, 85),
    "unconventionality": (19, 43, 67, 91),
    "altruism": (97, 98, 99, 100),
}
HEXACO100_REVERSE = frozenset(
    {
        6, 54, 12, 36, 84, 42, 66, 90, 72, 96, 29, 77, 35, 59, 41, 89, 95,
        52, 76, 10, 82, 16, 70, 94, 51, 75, 9, 15, 63, 87, 50, 74, 56, 80,
        38, 20, 21, 44, 92, 93, 1, 25, 55, 79, 13, 85, 19, 91, 99, 100,
    }
)
HEXACO100_DOMAINS = {
    "honesty_humility": (6, 12, 18, 24, 30, 36, 42, 48, 54, 60, 66, 72, 78, 84, 90, 96),
    "emotionality": (5, 11, 17, 23, 29, 35, 41, 47, 53, 59, 65, 71, 77, 83, 89, 95),
    "extraversion": (4, 10, 16, 22, 28, 34, 40, 46, 52, 58, 64, 70, 76, 82, 88, 94),
    "agreeableness": (3, 9, 15, 21, 27, 33, 39, 45, 51, 57, 63, 69, 75, 81, 87, 93),
    "conscientiousness": (2, 8, 14, 20, 26, 32, 38, 44, 50, 56, 62, 68, 74, 80, 86, 92),
    "openness": (1, 7, 13, 19, 25, 31, 37, 43, 49, 55, 61, 67, 73, 79, 85, 91),
}
PVQ_SCALES = {
    "self_direction": (1, 11, 22, 34),
    "stimulation": (6, 15, 30),
    "hedonism": (10, 26, 37),
    "achievement": (4, 13, 24, 32),
    "power": (2, 17, 39),
    "security": (5, 14, 21, 31, 35),
    "conformity": (7, 16, 28, 36),
    "tradition": (9, 20, 25, 38),
    "benevolence": (12, 18, 27, 33),
    "universalism": (3, 8, 19, 23, 29, 40),
}
PVQRR_SCALES = {
    "self_direction_thought": (1, 23, 39),
    "self_direction_action": (16, 30, 56),
    "stimulation": (10, 28, 43),
    "hedonism": (3, 36, 46),
    "achievement": (17, 32, 48),
    "power_dominance": (6, 29, 41),
    "power_resources": (12, 20, 44),
    "face": (9, 24, 49),
    "security_personal": (13, 26, 53),
    "security_societal": (2, 35, 50),
    "tradition": (18, 33, 40),
    "conformity_rules": (15, 31, 42),
    "conformity_interpersonal": (4, 22, 51),
    "humility": (7, 38, 54),
    "universalism_nature": (8, 21, 45),
    "universalism_concern": (5, 37, 52),
    "universalism_tolerance": (14, 34, 57),
    "benevolence_care": (11, 25, 47),
    "benevolence_dependability": (19, 27, 55),
}


class ConsentError(ValueError):
    """Consent or questionnaire input is missing or incompatible."""


def _require_participant(session: Session, corpus_id: str, participant_id: str) -> Participant:
    participant = session.get(Participant, participant_id)
    if participant is None or participant.corpus_id != corpus_id:
        raise ConsentError("participant_not_found")
    return participant


def grant_consent(
    session: Session,
    corpus_id: str,
    participant_id: str,
    *,
    purpose: str = "questionnaire",
    text_version: str = "v1",
    given_via: str = "local_html",
) -> dict[str, Any]:
    _require_participant(session, corpus_id, participant_id)
    row = PersonConsent(
        id=new_id(),
        corpus_id=corpus_id,
        participant_id=participant_id,
        purpose=purpose[:60],
        text_version=text_version[:40],
        given_via=given_via[:40],
        given_at=now_utc(),
        withdrawn_at=None,
    )
    session.add(row)
    session.flush()
    return {
        "id": row.id,
        "corpus_id": corpus_id,
        "participant_id": participant_id,
        "purpose": row.purpose,
        "text_version": row.text_version,
        "given_via": row.given_via,
        "withdrawn_at": None,
    }


def withdraw_consent(
    session: Session, corpus_id: str, participant_id: str, consent_id: str
) -> dict[str, Any]:
    _require_participant(session, corpus_id, participant_id)
    row = session.get(PersonConsent, consent_id)
    if (
        row is None
        or row.corpus_id != corpus_id
        or row.participant_id != participant_id
    ):
        raise ConsentError("consent_not_found")
    row.withdrawn_at = now_utc()
    session.execute(
        delete(PsychQuestionnaire).where(
            PsychQuestionnaire.corpus_id == corpus_id,
            PsychQuestionnaire.consent_id == consent_id,
        )
    )
    session.execute(
        delete(TraitResult).where(
            TraitResult.corpus_id == corpus_id,
            TraitResult.consent_id == consent_id,
        )
    )
    session.flush()
    return {
        "id": row.id,
        "withdrawn_at": row.withdrawn_at.isoformat() if row.withdrawn_at else None,
        "suppressed": True,
    }


def cronbach_alpha(matrix: np.ndarray) -> float | None:
    if matrix.ndim != 2 or matrix.shape[0] < 2 or matrix.shape[1] < 2:
        return None
    item_vars = np.var(matrix, axis=0, ddof=1)
    total_var = float(np.var(np.sum(matrix, axis=1), ddof=1))
    if total_var <= 0:
        return None
    k = matrix.shape[1]
    alpha = (k / (k - 1.0)) * (1.0 - float(np.sum(item_vars)) / total_var)
    if not np.isfinite(alpha):
        return None
    return float(max(0.0, min(0.999, alpha)))


def mcdonald_omega(matrix: np.ndarray) -> float | None:
    """McDonald's ω_total. Single-respondent / N<30 inputs are unidentified."""
    values = np.asarray(matrix, dtype=float)
    if values.ndim != 2 or values.shape[0] < 30:
        raise ValueError("mcdonald_omega_unidentified_single_respondent")
    if values.shape[1] < 2:
        raise ValueError("mcdonald_omega_unidentified_single_respondent")
    if not np.all(np.isfinite(values)):
        return None
    corr = np.corrcoef(values, rowvar=False)
    if corr.ndim != 2 or not np.all(np.isfinite(corr)):
        return None
    eigenvalues, eigenvectors = np.linalg.eigh(corr)
    lead = int(np.argmax(eigenvalues))
    eigenvalue = float(eigenvalues[lead])
    if eigenvalue <= 0.0:
        return None
    loadings = eigenvectors[:, lead] * np.sqrt(eigenvalue)
    if float(np.sum(loadings)) < 0.0:
        loadings = -loadings
    uniqueness = np.clip(1.0 - np.square(loadings), 0.0, None)
    loading_sum = float(np.sum(loadings))
    denom = loading_sum * loading_sum + float(np.sum(uniqueness))
    if denom <= 0.0:
        return None
    omega = (loading_sum * loading_sum) / denom
    if not np.isfinite(omega):
        return None
    return float(max(0.0, min(0.999, omega)))


def _hexaco_length(answers: list[Any] | dict[str, Any]) -> int:
    if isinstance(answers, dict):
        keys = []
        for key in answers:
            try:
                keys.append(int(key))
            except (TypeError, ValueError):
                continue
        highest = max(keys) if keys else 0
        return 100 if highest > 60 or len(answers) > 60 else 60
    length = len(list(answers))
    if length in {60, 100}:
        return length
    raise ConsentError("answer_count_mismatch")


def _as_answers(instrument: str, answers: list[Any] | dict[str, Any]) -> list[int]:
    expected = _hexaco_length(answers) if instrument == "hexaco_ru" else ITEM_COUNTS[instrument]
    high = LIKERT_HIGH[instrument]
    if isinstance(answers, dict):
        values = [answers.get(str(i), answers.get(i)) for i in range(1, expected + 1)]
    else:
        values = list(answers)
    if len(values) != expected:
        raise ConsentError("answer_count_mismatch")
    parsed: list[int] = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, int) or value < 1 or value > high:
            raise ConsentError("answer_out_of_range")
        parsed.append(value)
    return parsed


def _score_keyed(
    answers: list[int], items: tuple[int, ...], reverse: frozenset[int], high: int
) -> tuple[float, float]:
    scored = []
    for item in items:
        raw = answers[item - 1]
        value = (high + 1 - raw) if item in reverse else raw
        scored.append(float(value))
    arr = np.asarray(scored, dtype=float)
    mean = float(np.mean(arr)) if arr.size else 0.0
    sd = float(np.std(arr, ddof=1) if arr.size > 1 else 0.0)
    return mean, sd


def _bands(score: float, sd: float, alpha: float) -> dict[str, float]:
    sem = sd * math_sqrt(max(0.0, 1.0 - alpha))
    half = Z_BAND * sem
    return {"score": score, "low": score - half, "high": score + half, "sem": sem}


def math_sqrt(value: float) -> float:
    return float(np.sqrt(value))


def score_instrument(instrument: str, answers: list[Any] | dict[str, Any]) -> dict[str, Any]:
    if instrument not in INSTRUMENTS:
        raise ConsentError("unknown_instrument")
    parsed = _as_answers(instrument, answers)
    high = LIKERT_HIGH[instrument]
    alpha = PUBLISHED_ALPHA[instrument]
    scores: dict[str, float] = {}
    bands: dict[str, dict[str, float]] = {}
    raw_means: dict[str, float] | None = None
    if instrument == "ipip50_ru":
        for name, items in IPIP_SCALES.items():
            score, sd = _score_keyed(parsed, items, IPIP_REVERSE, 5)
            scores[name] = score
            bands[name] = _bands(score, sd if sd > 0 else 1.0, alpha)
    elif instrument == "bfi2_ru":
        for name, items in {**BFI2_DOMAINS, **BFI2_FACETS}.items():
            score, sd = _score_keyed(parsed, items, BFI2_REVERSE, 5)
            scores[name] = score
            bands[name] = _bands(score, sd if sd > 0 else 1.0, alpha)
    elif instrument == "hexaco_ru":
        if len(parsed) == 100:
            scales = {**HEXACO100_DOMAINS, **HEXACO100_FACETS}
            reverse = HEXACO100_REVERSE
        else:
            scales = {**HEXACO60_DOMAINS, **HEXACO60_FACETS}
            reverse = HEXACO60_REVERSE
        for name, items in scales.items():
            score, sd = _score_keyed(parsed, items, reverse, 5)
            scores[name] = score
            bands[name] = _bands(score, sd if sd > 0 else 1.0, alpha)
    else:
        scales = PVQ_SCALES if instrument == "pvq_ru" else PVQRR_SCALES
        raw_means = {}
        mrat = float(np.mean(np.asarray(parsed, dtype=float)))
        for name, items in scales.items():
            raw_mean, sd = _score_keyed(parsed, items, frozenset(), high)
            raw_means[name] = raw_mean
            centered = raw_mean - mrat
            scores[name] = centered
            bands[name] = _bands(centered, sd if sd > 0 else 1.0, alpha)
    payload: dict[str, Any] = {
        "instrument": instrument,
        "scores": scores,
        "bands": bands,
        "alpha_used": alpha,
        "answers": parsed,
    }
    if raw_means is not None:
        payload["raw_means"] = raw_means
        payload["mrat"] = float(np.mean(np.asarray(parsed, dtype=float)))
    return payload


def score_questionnaire(
    session: Session,
    corpus_id: str,
    participant_id: str,
    consent_id: str,
    instrument: str,
    answers: list[Any] | dict[str, Any],
) -> dict[str, Any]:
    _require_participant(session, corpus_id, participant_id)
    if participant_id in excluded_participants(session, corpus_id):
        raise ConsentError("participant_excluded")
    consent = session.get(PersonConsent, consent_id)
    if (
        consent is None
        or consent.corpus_id != corpus_id
        or consent.participant_id != participant_id
        or consent.withdrawn_at is not None
    ):
        raise ConsentError("consent_required")
    scored = score_instrument(instrument, answers)
    existing = session.execute(
        select(PsychQuestionnaire).where(
            PsychQuestionnaire.consent_id == consent_id,
            PsychQuestionnaire.instrument == instrument,
        )
    ).scalar_one_or_none()
    stamp = now_utc()
    if existing is None:
        existing = PsychQuestionnaire(
            id=new_id(),
            corpus_id=corpus_id,
            created_at=stamp,
            consent_id=consent_id,
            participant_id=participant_id,
            instrument=instrument,
            answers=scored["answers"],
            scores=scored["scores"],
            alpha_used=scored["alpha_used"],
            bands=scored["bands"],
        )
        session.add(existing)
    else:
        existing.answers = scored["answers"]
        existing.scores = scored["scores"]
        existing.alpha_used = scored["alpha_used"]
        existing.bands = scored["bands"]
    trait = session.execute(
        select(TraitResult).where(
            TraitResult.consent_id == consent_id,
            TraitResult.instrument == instrument,
        )
    ).scalar_one_or_none()
    if trait is None:
        session.add(
            TraitResult(
                id=new_id(),
                corpus_id=corpus_id,
                consent_id=consent_id,
                participant_id=participant_id,
                instrument=instrument,
                answers=scored["answers"],
                scores=scored["scores"],
            )
        )
    else:
        trait.answers = scored["answers"]
        trait.scores = scored["scores"]
    session.flush()
    return {
        "id": existing.id,
        "consent_id": consent_id,
        "participant_id": participant_id,
        "instrument": instrument,
        "scores": scored["scores"],
        "bands": scored["bands"],
        "alpha_used": scored["alpha_used"],
        **(
            {"raw_means": scored["raw_means"], "mrat": scored["mrat"]}
            if "raw_means" in scored
            else {}
        ),
    }


def read_questionnaires(
    session: Session, corpus_id: str, participant_id: str
) -> list[dict[str, Any]]:
    _require_participant(session, corpus_id, participant_id)
    consents = {
        row.id: row
        for row in session.execute(
            select(PersonConsent).where(
                PersonConsent.corpus_id == corpus_id,
                PersonConsent.participant_id == participant_id,
            )
        ).scalars()
    }
    rows = []
    for item in session.execute(
        select(PsychQuestionnaire).where(
            PsychQuestionnaire.corpus_id == corpus_id,
            PsychQuestionnaire.participant_id == participant_id,
        )
    ).scalars():
        consent = consents.get(item.consent_id)
        if consent is None or consent.withdrawn_at is not None:
            continue
        rows.append(
            {
                "id": item.id,
                "instrument": item.instrument,
                "scores": item.scores,
                "bands": item.bands,
                "alpha_used": item.alpha_used,
            }
        )
    rows.sort(key=lambda item: item["instrument"])
    return rows
