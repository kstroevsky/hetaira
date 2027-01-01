"""Rahim conflict-mode acts and politeness counts. `)` is not a politeness score."""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from .observables import CodedTurn, SnapshotCoding, nfc

CONFLICT_FAMILIES = (
    "conf_integrating",
    "conf_obliging",
    "conf_dominating",
    "conf_avoiding",
    "conf_compromising",
    "polite_please",
    "repair_act",
)
_PLEASE = re.compile(r"\b(пожалуйста|будьте добры|прошу вас)\b", re.IGNORECASE)
_INTEGRATE = re.compile(r"\b(давай вместе|разберёмся|разберемся|оба варианта)\b", re.IGNORECASE)
_OBLIGE = re.compile(r"\b(как скажешь|уступлю|ладно тебе|хорошо, сделаю)\b", re.IGNORECASE)
_DOMINATE = re.compile(r"\b(делай так|я настаиваю|должно быть так)\b", re.IGNORECASE)
_AVOID = re.compile(r"\b(не будем об этом|проехали|сменим тему)\b", re.IGNORECASE)
_COMPROMISE = re.compile(r"\b(компромисс|пополам|давай среднее)\b", re.IGNORECASE)


def extract_conflict_day_rows(coding: SnapshotCoding) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for person_id in sorted(coding.by_person):
        by_day: dict[int, list[CodedTurn]] = defaultdict(list)
        for turn in coding.by_person[person_id]:
            by_day[turn.day].append(turn)
        for day in sorted(by_day):
            turns = by_day[day]
            conflict_turns = [turn for turn in turns if "conflict" in turn.acts]
            n_conflict = len(conflict_turns)
            n_turns = len(turns)
            families = {
                "conf_integrating": (
                    sum(1 for turn in conflict_turns if _INTEGRATE.search(nfc(turn.own))),
                    n_conflict,
                ),
                "conf_obliging": (
                    sum(1 for turn in conflict_turns if _OBLIGE.search(nfc(turn.own))),
                    n_conflict,
                ),
                "conf_dominating": (
                    sum(1 for turn in conflict_turns if _DOMINATE.search(nfc(turn.own))),
                    n_conflict,
                ),
                "conf_avoiding": (
                    sum(
                        1
                        for turn in conflict_turns
                        if _AVOID.search(nfc(turn.own)) or "withdraw" in turn.acts
                    ),
                    n_conflict,
                ),
                "conf_compromising": (
                    sum(1 for turn in conflict_turns if _COMPROMISE.search(nfc(turn.own))),
                    n_conflict,
                ),
                "polite_please": (
                    sum(1 for turn in turns if _PLEASE.search(nfc(turn.own))),
                    n_turns,
                ),
                "repair_act": (
                    sum(1 for turn in turns if "repair" in turn.acts),
                    n_turns,
                ),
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
