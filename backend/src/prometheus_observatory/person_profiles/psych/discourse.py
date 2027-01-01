"""Schwartz, MFQ-2, and liberty-talk discourse hits with Unicode codepoint spans."""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ...models import Participant, PsychDiscourseCount, PsychDiscourseHit, new_id, now_utc
from ..gate import BOOTSTRAP_90, day_bootstrap_interval, seed_bytes
from .observables import SnapshotCoding, nfc

SCHWARTZ10 = {
    "self_direction": ("свобода", "самостоятельн", "выбор"),
    "stimulation": ("новизна", "риск", "интересн"),
    "hedonism": ("удовольствие", "наслажд", "приятн"),
    "achievement": ("успех", "достиж", "цель"),
    "power": ("власть", "статус", "контрол"),
    "security": ("безопасность", "защит", "стабильн"),
    "conformity": ("порядок", "правил", "послуш"),
    "tradition": ("традиция", "обычай", "ритуал"),
    "benevolence": ("помощь", "забот", "поддерж"),
    "universalism": ("равенство", "справедлив", "природ"),
}
SCHWARTZ19 = {
    **SCHWARTZ10,
    "face": ("лицо", "репутац", "имидж"),
    "humility": ("скромн", "смирен"),
    "universalism_nature": ("природ", "эколог"),
    "universalism_concern": ("мир во всем", "права человек"),
    "universalism_tolerance": ("терпим", "принят"),
    "benevolence_caring": ("забот",),
    "benevolence_dependability": ("надежн", "можно положиться"),
    "self_direction_thought": ("думаю сам", "своё мнение"),
    "self_direction_action": ("сам реш", "по-своему"),
}
MFQ2 = {
    "care": ("забота", "страда", "защитить слаб"),
    "equality": ("равенство", "одинаков прав"),
    "proportionality": ("заслуга", "по заслугам", "пропорцион"),
    "loyalty": ("верность", "свои люди", "предател"),
    "authority": ("авторитет", "уважать старш", "иерарх"),
    "purity": ("чистота", "оскверн", "свят"),
}
LIBERTY = {
    "liberty": ("свобода", "независимость", "выбор"),
    "coercion": ("принуждение", "заставляют", "нельзя иначе"),
}
SCHEMES = {
    "schwartz10": SCHWARTZ10,
    "schwartz19": SCHWARTZ19,
    "mfq2": MFQ2,
    "liberty_talk": LIBERTY,
}
DISCOURSE_MSG_FLOOR = 20
DISCOURSE_DAY_FLOOR = 10


def _compile_scheme(scheme: dict[str, tuple[str, ...]]) -> dict[str, re.Pattern[str]]:
    compiled: dict[str, re.Pattern[str]] = {}
    for label, stems in scheme.items():
        parts = [re.escape(nfc(stem)) for stem in stems]
        compiled[label] = re.compile("|".join(parts), re.IGNORECASE)
    return compiled


_COMPILED = {name: _compile_scheme(scheme) for name, scheme in SCHEMES.items()}


def _mentions_other(text: str, names: dict[str, str], speaker_id: str) -> bool:
    lowered = nfc(text).lower()
    for person_id, name in names.items():
        if person_id == speaker_id or not name:
            continue
        if nfc(name).lower() in lowered:
            return True
    return False


def extract_discourse_hits(
    session: Session, coding: SnapshotCoding
) -> list[dict[str, Any]]:
    names = {
        row.id: row.display_name or ""
        for row in session.execute(
            select(Participant).where(Participant.corpus_id == coding.corpus_id)
        ).scalars()
    }
    hits: list[dict[str, Any]] = []
    for turn in coding.turns:
        own = nfc(turn.own)
        original = nfc(turn.text)
        about_other = _mentions_other(original, names, turn.participant_id)
        source = "other" if about_other else "self"
        for scheme, patterns in _COMPILED.items():
            for label, pattern in patterns.items():
                for match in pattern.finditer(original):
                    start, end = match.start(), match.end()
                    span = original[start:end]
                    if span.lower() not in own.lower() and nfc(span) not in own:
                        continue
                    hits.append(
                        {
                            "participant_id": turn.participant_id,
                            "message_id": turn.message_id,
                            "revision_id": turn.revision_id,
                            "span_start": start,
                            "span_end": end,
                            "scheme": scheme,
                            "label": label,
                            "source": source,
                            "day": turn.day,
                        }
                    )
    hits.sort(
        key=lambda item: (
            item["participant_id"],
            item["message_id"],
            item["span_start"],
            item["scheme"],
            item["label"],
        )
    )
    return hits


def extract_discourse_counts(
    coding: SnapshotCoding,
    hits: list[dict[str, Any]],
    *,
    run_id: str,
) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for hit in hits:
        grouped[(hit["participant_id"], hit["scheme"], hit["label"])].append(hit)
    rows: list[dict[str, Any]] = []
    for person_id in sorted(coding.by_person):
        person_days = {turn.day: 0 for turn in coding.by_person[person_id]}
        for (pid, scheme, label), items in grouped.items():
            if pid != person_id:
                continue
            messages = {item["message_id"] for item in items}
            days = {item["day"] for item in items}
            day_pairs = []
            by_day_hits: dict[int, int] = defaultdict(int)
            by_day_n: dict[int, int] = defaultdict(int)
            for turn in coding.by_person[person_id]:
                by_day_n[turn.day] += 1
            for item in items:
                by_day_hits[item["day"]] += 1
            for day in sorted(person_days):
                day_pairs.append((by_day_hits.get(day, 0), max(by_day_n.get(day, 0), 1)))
            seed = seed_bytes(run_id, person_id, f"discourse:{scheme}:{label}")
            _point, low, high = day_bootstrap_interval(
                day_pairs, seed=seed, draws=BOOTSTRAP_90, middle=0.90
            )
            if len(messages) < DISCOURSE_MSG_FLOOR or len(days) < DISCOURSE_DAY_FLOOR:
                state = "little_data"
            else:
                state = "shown"
            evidence = [
                {"message_id": item["message_id"], "revision_id": item["revision_id"]}
                for item in items[:3]
            ]
            rows.append(
                {
                    "participant_id": person_id,
                    "scheme": scheme,
                    "label": label,
                    "messages": len(messages),
                    "days": len(days),
                    "low": low,
                    "high": high,
                    "state": state,
                    "evidence": evidence,
                }
            )
    rows.sort(key=lambda item: (item["participant_id"], item["scheme"], item["label"]))
    return rows


def visible_discourse_hits(
    hits: list[dict[str, Any]], *, moral_discourse_others_on: bool
) -> list[dict[str, Any]]:
    if moral_discourse_others_on:
        return list(hits)
    return [hit for hit in hits if hit.get("source") != "other"]


def visible_discourse_counts(
    coding: SnapshotCoding,
    hits: list[dict[str, Any]],
    *,
    run_id: str,
    moral_discourse_others_on: bool,
) -> list[dict[str, Any]]:
    visible = visible_discourse_hits(
        hits, moral_discourse_others_on=moral_discourse_others_on
    )
    return extract_discourse_counts(coding, visible, run_id=run_id)


def replace_discourse(
    session: Session,
    *,
    corpus_id: str,
    snapshot_id: str,
    run_id: str,
    hits: list[dict[str, Any]],
    counts: list[dict[str, Any]],
) -> tuple[int, int]:
    session.execute(
        delete(PsychDiscourseHit).where(
            PsychDiscourseHit.corpus_id == corpus_id, PsychDiscourseHit.run_id == run_id
        )
    )
    session.execute(
        delete(PsychDiscourseCount).where(
            PsychDiscourseCount.corpus_id == corpus_id,
            PsychDiscourseCount.run_id == run_id,
        )
    )
    stamp = now_utc()
    for hit in hits:
        session.add(
            PsychDiscourseHit(
                id=new_id(),
                corpus_id=corpus_id,
                created_at=stamp,
                run_id=run_id,
                snapshot_id=snapshot_id,
                participant_id=hit["participant_id"],
                message_id=hit["message_id"],
                revision_id=hit["revision_id"],
                span_start=hit["span_start"],
                span_end=hit["span_end"],
                scheme=hit["scheme"],
                label=hit["label"],
                source=hit["source"],
                day=hit["day"],
            )
        )
    for row in counts:
        session.add(
            PsychDiscourseCount(
                id=new_id(),
                corpus_id=corpus_id,
                created_at=stamp,
                run_id=run_id,
                snapshot_id=snapshot_id,
                participant_id=row["participant_id"],
                scheme=row["scheme"],
                label=row["label"],
                messages=row["messages"],
                days=row["days"],
                low=row["low"],
                high=row["high"],
                state=row["state"],
                evidence=row["evidence"],
            )
        )
    session.flush()
    return len(hits), len(counts)
