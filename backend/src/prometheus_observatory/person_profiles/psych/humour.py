"""Martin humour-style acts. Off until tone play cues and named reactors exist."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...models import SnapshotMessageReactor, SnapshotToneFact
from ...tone.facts import play_cues
from ...tone.reactions import person_reactions
from ...tone.signs import build_sign_snapshot_index, person_expression
from .observables import CodedTurn, SnapshotCoding

HUMOUR_FAMILIES = (
    "hum_affiliative",
    "hum_aggressive",
    "hum_self_defeating",
    "hum_self_enhancing",
)


def tone_facts_present(session: Session, corpus_id: str, snapshot_id: str) -> bool:
    count = session.execute(
        select(func.count())
        .select_from(SnapshotToneFact)
        .where(
            SnapshotToneFact.corpus_id == corpus_id,
            SnapshotToneFact.snapshot_id == snapshot_id,
        )
    ).scalar_one()
    return int(count or 0) > 0


def named_reactors_present(session: Session, corpus_id: str, snapshot_id: str) -> bool:
    count = session.execute(
        select(func.count())
        .select_from(SnapshotMessageReactor)
        .where(
            SnapshotMessageReactor.corpus_id == corpus_id,
            SnapshotMessageReactor.snapshot_id == snapshot_id,
            SnapshotMessageReactor.participant_id.is_not(None),
        )
    ).scalar_one()
    return int(count or 0) > 0


def humour_gate(session: Session, corpus_id: str, snapshot_id: str) -> str:
    if not tone_facts_present(session, corpus_id, snapshot_id):
        return "off"
    if not named_reactors_present(session, corpus_id, snapshot_id):
        return "off"
    return "on"


def extract_humour_day_rows(
    session: Session, coding: SnapshotCoding
) -> tuple[list[dict[str, Any]], str]:
    gate = humour_gate(session, coding.corpus_id, coding.snapshot_id)
    rows: list[dict[str, Any]] = []
    play_map: dict[str, dict[str, bool]] = {}
    if gate == "on":
        play_map = play_cues(
            session,
            coding.corpus_id,
            coding.snapshot_id,
            [turn.message_id for turn in coding.turns],
        )
        # Consume tone person surfaces so humour stays aligned with named reactions.
        sign_index = build_sign_snapshot_index(
            session, coding.corpus_id, coding.snapshot_id
        )
        for person_id in sorted(coding.by_person):
            person_expression(
                session,
                coding.corpus_id,
                coding.snapshot_id,
                person_id,
                limit=1,
                index=sign_index,
            )
            person_reactions(session, coding.corpus_id, coding.snapshot_id, person_id)
    for person_id in sorted(coding.by_person):
        by_day: dict[int, list[CodedTurn]] = defaultdict(list)
        for turn in coding.by_person[person_id]:
            by_day[turn.day].append(turn)
        for day in sorted(by_day):
            turns = by_day[day]
            n = len(turns)
            affil = 0
            aggr = 0
            self_def = 0
            self_enh = 0
            for turn in turns:
                play = play_map.get(turn.message_id) or {}
                laughed = bool(play.get("laugh") or play.get("play_words"))
                if "humour_affiliative" in turn.acts or laughed:
                    affil += 1
                if "humour_aggressive" in turn.acts:
                    aggr += 1
                if "hedge" in turn.acts and laughed:
                    self_def += 1
                if laughed and "warm_reply" in turn.acts:
                    self_enh += 1
            families = {
                "hum_affiliative": (affil, n),
                "hum_aggressive": (aggr, n),
                "hum_self_defeating": (self_def, n),
                "hum_self_enhancing": (self_enh, n),
            }
            unresolved = turns[0].unresolved_nearby if turns else 0
            for family_id, (k, denom) in families.items():
                rows.append(
                    {
                        "participant_id": person_id,
                        "family_id": family_id,
                        "day": day,
                        "k": int(k) if gate == "on" else 0,
                        "n": int(denom) if gate == "on" else 0,
                        "n_unresolved": int(unresolved),
                        "value": ((k / denom) if denom else None) if gate == "on" else None,
                    }
                )
    return rows, gate
