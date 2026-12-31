"""Cognitive and epistemic style observables. Need for Cognition is not scored."""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from .observables import CodedTurn, SnapshotCoding, nfc

COG_FAMILIES = (
    "cog_analytic",
    "cog_complexity",
    "cog_hedge",
    "cog_certain",
    "cog_concession",
    "cog_source",
)
_ANALYTIC = re.compile(
    r"\b(потому что|следовательно|поэтому|если|значит|вывод)\b", re.IGNORECASE
)
_CONCESSION = re.compile(r"\b(однако|хотя|тем не менее|с другой стороны)\b", re.IGNORECASE)
_SOURCE = re.compile(r"\b(источник|согласно|по данным|как пишет)\b", re.IGNORECASE)
_DIFFERENTIATE = re.compile(r"\b(с одной стороны|с другой|однако|но)\b", re.IGNORECASE)
_INTEGRATE = re.compile(r"\b(вместе с тем|в целом|учитывая оба)\b", re.IGNORECASE)


def _complexity(turn: CodedTurn) -> float | None:
    if turn.word_count < 40:
        return None
    text = nfc(turn.own)
    score = 1.0
    if _DIFFERENTIATE.search(text):
        score += 1.0
    if _INTEGRATE.search(text):
        score += 1.0
    return score


def extract_cognitive_day_rows(coding: SnapshotCoding) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for person_id in sorted(coding.by_person):
        by_day: dict[int, list[CodedTurn]] = defaultdict(list)
        for turn in coding.by_person[person_id]:
            by_day[turn.day].append(turn)
        for day in sorted(by_day):
            turns = by_day[day]
            n = len(turns)
            analytic = sum(1 for turn in turns if _ANALYTIC.search(nfc(turn.own)))
            hedges = sum(1 for turn in turns if "hedge" in turn.acts)
            certain = sum(1 for turn in turns if "certain" in turn.acts)
            concession = sum(1 for turn in turns if _CONCESSION.search(nfc(turn.own)))
            source = sum(1 for turn in turns if _SOURCE.search(nfc(turn.own)))
            complex_turns = [turn for turn in turns if turn.word_count >= 40]
            complexity_k = 0
            complexity_n = len(complex_turns)
            for turn in complex_turns:
                value = _complexity(turn)
                if value is not None and value >= 2.0:
                    complexity_k += 1
            families = {
                "cog_analytic": (analytic, n),
                "cog_complexity": (complexity_k, complexity_n),
                "cog_hedge": (hedges, n),
                "cog_certain": (certain, n),
                "cog_concession": (concession, n),
                "cog_source": (source, n),
            }
            unresolved = turns[0].unresolved_nearby if turns else 0
            for family_id, (k, denom) in families.items():
                rows.append(
                    {
                        "participant_id": person_id,
                        "family_id": family_id,
                        "day": day,
                        "k": int(k),
                        "n": int(denom),
                        "n_unresolved": int(unresolved),
                        "value": (k / denom) if denom else None,
                    }
                )
    return rows
