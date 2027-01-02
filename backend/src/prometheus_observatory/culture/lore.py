"""Shared lore moments: concentration plus later back-references. No person labels."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Conversation, CorpusSnapshot, Message, SnapshotMessageObservation
from .lineages import CultureRow, map_own_span_to_body, scan_snapshot_rows

REMEMBER = ("помнишь", "помните", "а помнишь, как", "как тогда")
_LORE_MIN = 6.0
_BACKREF_MONTHS = 2
_RARE = 0.02
_EVIDENCE_CAP = 10


def _reaction_counts(session: Session, corpus_id: str, snapshot_id: str) -> dict[str, int]:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        return {}
    statement = (
        select(SnapshotMessageObservation.message_id, SnapshotMessageObservation.reactions)
        .join(Message, Message.id == SnapshotMessageObservation.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageObservation.snapshot_id)
        .where(
            SnapshotMessageObservation.snapshot_id == snapshot_id,
            CorpusSnapshot.corpus_id == corpus_id,
            Conversation.corpus_id == corpus_id,
        )
    )
    counts: dict[str, int] = {}
    for message_id, reactions in session.execute(statement):
        total = 0
        if isinstance(reactions, list):
            for item in reactions:
                if isinstance(item, dict):
                    total += int(item.get("count") or item.get("n") or 1)
                else:
                    total += 1
        counts[message_id] = total
    return counts


def _month_key(day: int) -> tuple[int, int]:
    moment = date.fromordinal(day)
    return moment.year, moment.month


def _origin_span(origin: CultureRow) -> tuple[int, int] | None:
    if origin.spans:
        return origin.spans[0][0], origin.spans[-1][1]
    return map_own_span_to_body(origin.body, origin.own, 0, len(origin.own))


def compute_lore_moments(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    rows: Sequence[CultureRow] | None = None,
) -> list[dict[str, Any]]:
    if rows is None:
        rows = scan_snapshot_rows(session, corpus_id, snapshot_id)
    if not rows:
        return []
    reactions = _reaction_counts(session, corpus_id, snapshot_id)
    by_ext: dict[tuple[str, str], CultureRow] = {
        (row.conversation_id, row.external_id): row for row in rows
    }
    lemma_df: dict[str, int] = defaultdict(int)
    lemma_index: dict[str, list[int]] = defaultdict(list)
    lemma_sets: list[set[str]] = []
    own_folds: list[str] = []
    for index, row in enumerate(rows):
        lemmas = set(row.lemmas)
        lemma_sets.append(lemmas)
        own_folds.append(row.own.casefold())
        for lemma in lemmas:
            lemma_df[lemma] += 1
            lemma_index[lemma].append(index)
    n = max(len(rows), 1)
    reply_index: dict[str, list[int]] = defaultdict(list)
    reply_sets: dict[str, set[int]] = defaultdict(set)
    index_of = {row.message_id: index for index, row in enumerate(rows)}
    for row in rows:
        if not row.reply_to_external_id:
            continue
        parent = by_ext.get((row.conversation_id, row.reply_to_external_id))
        if parent is not None:
            child_index = index_of[row.message_id]
            reply_index[parent.message_id].append(child_index)
            reply_sets[parent.message_id].add(child_index)

    cards: list[dict[str, Any]] = []
    for origin_index, origin in enumerate(rows):
        if origin.forwarded or not origin.own:
            continue
        origin_lemmas = lemma_sets[origin_index]
        origin_fold = own_folds[origin_index]
        rare = [lemma for lemma in origin_lemmas if lemma_df[lemma] / n <= _RARE]
        lookup = rare or [lemma for lemma in origin_lemmas if len(lemma) >= 5]
        candidate_ids: set[int] = set(reply_index.get(origin.message_id, []))
        for lemma in lookup:
            candidate_ids.update(lemma_index.get(lemma, []))
        quote_replies = 0
        remember_matches = 0
        later_returns = 0
        backref_count = 0
        backrefs: list[dict[str, Any]] = []
        months: set[tuple[int, int]] = set()
        talks: set[str] = set()
        later_speakers: dict[str, set[str]] = defaultdict(set)
        origin_replies = reply_sets.get(origin.message_id, set())
        for index in sorted(candidate_ids):
            later = rows[index]
            if later.sent_at <= origin.sent_at:
                continue
            folded = own_folds[index]
            quoted = (
                bool(origin.own)
                and origin_fold in folded
                and later.message_id != origin.message_id
            )
            remember = any(marker in folded for marker in REMEMBER)
            later_lemmas = lemma_sets[index]
            shared = [lemma for lemma in rare if lemma in later_lemmas]
            referent = quoted or bool(shared)
            echo = len(shared) >= 2 or (
                len(rare) == 1 and rare[0] in later_lemmas and len(rare[0]) >= 5
            )
            reply_later = index in origin_replies
            after_30 = later.sent_at >= origin.sent_at + timedelta(days=30)
            other_speaker = (
                later.sender_id is not None
                and origin.sender_id is not None
                and later.sender_id != origin.sender_id
            ) or (origin.sender_id is None and later.sender_id is not None)
            if reply_later and after_30 and referent:
                quote_replies += 1
            if remember and referent:
                remember_matches += 1
            if later.talk_id != origin.talk_id and other_speaker and (quoted or echo):
                later_returns += 1
            if referent:
                for lemma in shared:
                    if later.sender_id is not None:
                        later_speakers[lemma].add(later.sender_id)
            is_backref = after_30 and referent and (quoted or echo or remember or reply_later)
            if is_backref:
                backref_count += 1
                months.add(_month_key(later.activity_day))
                talks.add(later.talk_id)
                if len(backrefs) < _EVIDENCE_CAP:
                    backrefs.append(
                        {
                            "message_id": later.message_id,
                            "revision_id": later.revision_id,
                            "talk_id": later.talk_id,
                        }
                    )
        epithet = 0
        origin_people = {origin.sender_id} if origin.sender_id else set()
        for lemma, speakers in later_speakers.items():
            if len(speakers - origin_people) >= 2 and lemma_df[lemma] / n <= _RARE:
                epithet = 1
                break
        score = (
            3 * quote_replies
            + 2 * remember_matches
            + 2 * epithet
            + 1 * later_returns
        )
        if score < _LORE_MIN or len(months) < _BACKREF_MONTHS:
            continue
        mapped_span = _origin_span(origin)
        span_start = None if mapped_span is None else mapped_span[0]
        span_end = None if mapped_span is None else mapped_span[1]
        cards.append(
            {
                "message_id": origin.message_id,
                "revision_id": origin.revision_id,
                "talk_id": origin.talk_id,
                "lore_score": float(score),
                "backref_count": backref_count,
                "state": "indexed",
                "evidence": {
                    "origin": {
                        "message_id": origin.message_id,
                        "revision_id": origin.revision_id,
                        "span_start": span_start,
                        "span_end": span_end,
                    },
                    "quote_replies_after_30d": quote_replies,
                    "remember_matches": remember_matches,
                    "epithet_or_nickname_origin": epithet,
                    "later_returns_by_other": later_returns,
                    "backref_months": len(months),
                    "backref_talks": len(talks),
                    "backrefs": backrefs,
                    "reaction_count": reactions.get(origin.message_id, 0),
                    "sender_unresolved": origin.sender_id is None,
                    "sender_profile_off": origin.profile_off,
                },
            }
        )
    cards.sort(key=lambda item: (item["message_id"],))
    return cards
