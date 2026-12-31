"""Gated Tier 2 probabilistic lenses and explicit lore tags. No type codes stored."""

from __future__ import annotations

import math
import re
from typing import Any

import numpy as np
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ...models import Participant, PsychLoreTag, PsychTier2Lens, new_id, now_utc
from .observables import SnapshotCoding, nfc

LENSES = ("mbti_axes", "socionics_dich", "eysenck_quadrant")
BADGE_EXPERIMENTAL = "experimental"
BADGE_LOW = "low_contrast"
TIER2_CAVEAT = "Экспериментальная проекция. Это не тип личности."
LOW_DIFF = "недостаточно различий"
MBTI_AXES = ("EI", "SN", "TF", "JP")
SOCIONICS_AXES = ("extra_intro", "logic_ethics", "intuition_sensing", "rational_irrational")
TYPE_TOKEN = re.compile(
    r"\b(INTJ|INTP|ENTJ|ENTP|INFJ|INFP|ENFJ|ENFP|ISTJ|ISFJ|ESTJ|ESFJ|ISTP|ISFP|ESTP|ESFP)\b",
    re.IGNORECASE,
)
QUADRA_TOKEN = re.compile(r"\b(alpha|beta|gamma|delta|альфа|бета|гамма|дельта)\b", re.IGNORECASE)
LORE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "mbti",
        re.compile(
            r"\b(INTJ|INTP|ENTJ|ENTP|INFJ|INFP|ENFJ|ENFP|ISTJ|ISFJ|ESTJ|ESFJ|ISTP|ISFP|ESTP|ESFP)\b",
            re.IGNORECASE,
        ),
    ),
    ("enneagram", re.compile(r"\b([1-9]w[1-9]|тип\s*[1-9]|эннеатип\s*[1-9])\b", re.IGNORECASE)),
    (
        "socionics",
        re.compile(
            r"\b(ILE|SEI|ESE|LII|EIE|LSI|SLE|IEI|SEE|ILI|LIE|ESI|LSE|EII|IEE|SLI|"
            r"ИЛЭ|СЭИ|ЭСЭ|ЛИИ|ЭИЭ|ЛСИ|СЛЭ|ИЭИ|СЭЭ|ИЛИ|ЛИЭ|ЭСИ|ЛСЭ|ЭИИ|ИЭЭ|СЛИ)\b"
        ),
    ),
    (
        "psychosophy",
        re.compile(r"\b([1-4][ЛЭФИлэфи]{0}|ВЛФЭ|ФВЛЭ|ЛВФЭ)\b"),
    ),
)
SELF_MARK = re.compile(r"\b(я|мне|мой|моя|моё)\b", re.IGNORECASE)


def _softmax(scores: list[float]) -> list[float]:
    arr = np.asarray(scores, dtype=float)
    arr = arr - float(np.max(arr))
    exp = np.exp(arr)
    total = float(np.sum(exp))
    if total <= 0:
        return [1.0 / len(scores)] * len(scores)
    return [float(value / total) for value in exp]


def _entropy(probs: list[float]) -> tuple[float, float]:
    cleaned = [max(p, 1e-12) for p in probs]
    total = sum(cleaned)
    cleaned = [p / total for p in cleaned]
    entropy = -sum(p * math.log(p) for p in cleaned)
    max_h = math.log(len(cleaned)) if len(cleaned) > 1 else 1.0
    return entropy, entropy / max_h if max_h else 0.0


def _axis_posterior(positive: float, negative: float) -> dict[str, float]:
    probs = _softmax([positive, negative])
    return {"pos": probs[0], "neg": probs[1]}


def _family_rate(
    density_by_person: dict[str, dict[str, float]], person_id: str, family_id: str
) -> float:
    return float(density_by_person.get(person_id, {}).get(family_id) or 0.0)


def compute_tier2_rows(
    coding: SnapshotCoding,
    density_rows: list[dict[str, Any]],
    *,
    tier2_on: bool,
) -> list[dict[str, Any]]:
    if not tier2_on:
        return []
    shown_axes: dict[str, int] = {}
    rates: dict[str, dict[str, float]] = {}
    for row in density_rows:
        person_id = row["participant_id"]
        rates.setdefault(person_id, {})
        if row.get("mu_eb") is not None:
            rates[person_id][row["family_id"]] = float(row["mu_eb"])
        if row.get("state") == "shown":
            shown_axes[person_id] = shown_axes.get(person_id, 0) + 1
    rows: list[dict[str, Any]] = []
    for person_id in sorted(coding.by_person):
        ready = shown_axes.get(person_id, 0) >= 3
        energy = _family_rate(rates, person_id, "energy_rate")
        questions = _family_rate(rates, person_id, "cur_questions")
        hedge = _family_rate(rates, person_id, "anx_hedge")
        thanks = _family_rate(rates, person_id, "comp_thanks")
        direct = _family_rate(rates, person_id, "assert_direct")
        breadth = _family_rate(rates, person_id, "cur_breadth")
        payloads = {
            "mbti_axes": {
                "axes": {
                    "EI": _axis_posterior(energy, 1.0 - min(energy / 20.0, 1.0)),
                    "SN": _axis_posterior(1.0 - questions, questions),
                    "TF": _axis_posterior(direct, thanks),
                    "JP": _axis_posterior(direct, hedge),
                },
                "drivers": ["energy_rate", "cur_questions", "assert_direct", "comp_thanks"],
                "caveat": TIER2_CAVEAT,
            },
            "socionics_dich": {
                "dichotomies": {
                    "extra_intro": _axis_posterior(energy, 1.0),
                    "logic_ethics": _axis_posterior(direct, thanks),
                    "intuition_sensing": _axis_posterior(breadth, 1.0),
                    "rational_irrational": _axis_posterior(direct, hedge),
                },
                "drivers": ["energy_rate", "comp_thanks", "cur_breadth"],
                "caveat": TIER2_CAVEAT,
            },
            "eysenck_quadrant": {
                "axes": {
                    "extraversion": _axis_posterior(energy, 1.0),
                    "negative_emotionality": _axis_posterior(hedge, 1.0 - min(hedge, 1.0)),
                },
                "label": "историческая карта темпераментов, не диагноз",
                "caveat": TIER2_CAVEAT,
            },
        }
        for lens, payload in payloads.items():
            blob = str(payload)
            if TYPE_TOKEN.search(blob) or (lens == "socionics_dich" and "quadra" in blob.lower()):
                raise RuntimeError("tier2_type_code_forbidden")
            if "quadra" in payload:
                raise RuntimeError("socionics_quadra_forbidden")
            probs: list[float] = []
            if lens == "mbti_axes":
                for axis in payload["axes"].values():
                    probs.extend([axis["pos"], axis["neg"]])
            elif lens == "socionics_dich":
                for axis in payload["dichotomies"].values():
                    probs.extend([axis["pos"], axis["neg"]])
            else:
                for axis in payload["axes"].values():
                    probs.extend([axis["pos"], axis["neg"]])
            entropy, entropy_norm = _entropy(probs)
            state = "little_data" if not ready else "shown"
            badge = BADGE_LOW if entropy_norm >= 0.85 else BADGE_EXPERIMENTAL
            if entropy_norm >= 0.85:
                payload = dict(payload)
                payload["note"] = LOW_DIFF
            rows.append(
                {
                    "participant_id": person_id,
                    "lens": lens,
                    "payload": payload,
                    "entropy": entropy,
                    "entropy_norm": entropy_norm,
                    "state": state,
                    "badge": badge,
                }
            )
    return rows


def extract_lore_tags(session: Session, coding: SnapshotCoding) -> list[dict[str, Any]]:
    names = {
        row.id: row.display_name
        for row in session.execute(
            select(Participant).where(Participant.corpus_id == coding.corpus_id)
        ).scalars()
    }
    tags: list[dict[str, Any]] = []
    for turn in coding.turns:
        original = nfc(turn.text)
        own = nfc(turn.own)
        for system, pattern in LORE_PATTERNS:
            for match in pattern.finditer(original):
                span = original[match.start() : match.end()]
                if span not in own and span.lower() not in own.lower():
                    continue
                self_talk = bool(SELF_MARK.search(own))
                target_id = turn.participant_id
                attribution = "self_disclosed" if self_talk else "peer_attributed"
                if not self_talk:
                    for person_id, name in names.items():
                        if person_id != turn.participant_id and name and name in original:
                            target_id = person_id
                            attribution = "peer_attributed"
                            break
                    else:
                        continue
                tags.append(
                    {
                        "participant_id": target_id,
                        "message_id": turn.message_id,
                        "revision_id": turn.revision_id,
                        "span_start": match.start(),
                        "span_end": match.end(),
                        "system": system,
                        "tag": match.group(0)[:40],
                        "attribution": attribution,
                        "said_at": turn.sent_at,
                        "state": "shown",
                    }
                )
    tags.sort(
        key=lambda item: (
            item["participant_id"],
            item["message_id"],
            item["span_start"],
            item["system"],
            item["tag"],
        )
    )
    return tags


def replace_tier2_and_lore(
    session: Session,
    *,
    corpus_id: str,
    snapshot_id: str,
    run_id: str,
    lenses: list[dict[str, Any]],
    lore: list[dict[str, Any]],
) -> tuple[int, int]:
    session.execute(
        delete(PsychTier2Lens).where(
            PsychTier2Lens.corpus_id == corpus_id, PsychTier2Lens.run_id == run_id
        )
    )
    session.execute(
        delete(PsychLoreTag).where(
            PsychLoreTag.corpus_id == corpus_id, PsychLoreTag.run_id == run_id
        )
    )
    stamp = now_utc()
    for row in lenses:
        session.add(
            PsychTier2Lens(
                id=new_id(),
                corpus_id=corpus_id,
                created_at=stamp,
                run_id=run_id,
                snapshot_id=snapshot_id,
                participant_id=row["participant_id"],
                lens=row["lens"],
                payload=row["payload"],
                entropy=row["entropy"],
                entropy_norm=row["entropy_norm"],
                state=row["state"],
                badge=row["badge"],
            )
        )
    for row in lore:
        session.add(
            PsychLoreTag(
                id=new_id(),
                corpus_id=corpus_id,
                created_at=stamp,
                run_id=run_id,
                snapshot_id=snapshot_id,
                participant_id=row["participant_id"],
                message_id=row["message_id"],
                revision_id=row["revision_id"],
                span_start=row["span_start"],
                span_end=row["span_end"],
                system=row["system"],
                tag=row["tag"],
                attribution=row["attribution"],
                said_at=row["said_at"],
                state=row["state"],
            )
        )
    session.flush()
    return len(lenses), len(lore)
