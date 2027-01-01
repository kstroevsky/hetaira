"""Catchphrases, rituals, stories, echo reuse, and lexical lifecycle."""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from ..models import (
    Conversation,
    CorpusSnapshot,
    Message,
    MessageRevision,
    Participant,
    SnapshotMessageFact,
    SnapshotMessageRevision,
)
from ..models_tone import SnapshotToneFact
from ..shared_rules.own_words import own_text
from ..snapshot_facts import OWN_WORDS_COLUMNS, _as_utc
from ..text import text_hash
from .cues import detect_echo, has_cue
from .tokens import nfc, split_tokens, word_tokens

_LINK = ("http://", "https://", "www.")

REMEMBER = ("помнишь", "помните", "а помнишь, как", "как тогда")


def _rows(session: Session, corpus_id: str, snapshot_id: str) -> list[dict[str, Any]]:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        return []
    statement = (
        select(
            Message.id,
            Participant.id,
            Message.sent_at,
            Message.raw_metadata["source_sender_name"].as_string(),
            MessageRevision.text,
            SnapshotToneFact.talk_id,
            SnapshotToneFact.activity_day,
            SnapshotToneFact.cues,
            SnapshotToneFact.next_message_id,
            SnapshotMessageFact.is_forwarded,
            SnapshotMessageFact.message_id,
            *OWN_WORDS_COLUMNS,
        )
        .select_from(SnapshotMessageRevision)
        .join(Message, Message.id == SnapshotMessageRevision.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
        .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageRevision.snapshot_id)
        .outerjoin(
            Participant,
            (Participant.id == Message.sender_id) & (Participant.corpus_id == corpus_id),
        )
        .outerjoin(
            SnapshotToneFact,
            (SnapshotToneFact.message_id == Message.id)
            & (SnapshotToneFact.snapshot_id == snapshot_id)
            & (SnapshotToneFact.corpus_id == corpus_id),
        )
        .outerjoin(
            SnapshotMessageFact,
            and_(
                SnapshotMessageFact.snapshot_id == snapshot_id,
                SnapshotMessageFact.message_id == Message.id,
                SnapshotMessageFact.revision_id == SnapshotMessageRevision.revision_id,
            ),
        )
        .where(
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            CorpusSnapshot.corpus_id == corpus_id,
            Conversation.corpus_id == corpus_id,
            MessageRevision.message_id == Message.id,
        )
        .order_by(Message.conversation_id, Message.sent_at, Message.id)
        .execution_options(yield_per=1000)
    )
    output: list[dict[str, Any]] = []
    for item in session.execute(statement):
        (
            message_id,
            sender_id,
            sent_at,
            source_sender_name,
            body,
            talk_id,
            activity_day,
            cues,
            next_message_id,
            fact_forwarded,
            fact_message_id,
            forwarded_from,
            forwarded_from_id,
            spans,
            spans_of,
        ) = item
        forwarded = bool(forwarded_from or forwarded_from_id)
        if fact_message_id is not None:
            forwarded = bool(fact_forwarded or forwarded)
        if not isinstance(spans, list) or spans_of != text_hash(body or ""):
            spans = ()
        own = nfc(own_text(body or "", forwarded=forwarded, spans=spans))
        tokens = split_tokens(own)
        quote_spans = [(token.start, token.end) for token in tokens if token.kind == "quote"]
        source_name = str(source_sender_name or "").casefold()
        source_parts = {part for part in source_name.split() if part}
        lemmas = []
        for token in word_tokens(tokens):
            if any(token.start >= left and token.end <= right for left, right in quote_spans):
                continue
            surface = token.text.casefold()
            if any(marker in surface for marker in _LINK) or any(
                marker in own.casefold()[max(0, token.start - 8) : token.end + 8]
                for marker in _LINK
            ):
                continue
            lemma = (token.lemma or token.text).casefold()
            if lemma in source_parts or surface in source_parts:
                continue
            lemmas.append(lemma)
        output.append(
            {
                "message_id": message_id,
                "sender_id": sender_id,
                "sent_at": _as_utc(sent_at),
                "own": own,
                "lemmas": lemmas,
                "talk_id": talk_id,
                "activity_day": activity_day,
                "cues": int(cues or 0),
                "next_message_id": next_message_id,
                "forwarded": forwarded,
                "source_sender_name": source_sender_name,
            }
        )
    return output


def _ngrams(lemmas: list[str], n_max: int = 4) -> list[tuple[str, ...]]:
    grams: list[tuple[str, ...]] = []
    for size in range(1, n_max + 1):
        for index in range(len(lemmas) - size + 1):
            grams.append(tuple(lemmas[index : index + size]))
    return grams


def _other_follow_turns(
    rows: list[dict[str, Any]], index: int, limit: int = 3
) -> list[dict[str, Any]]:
    origin = rows[index]
    found: list[dict[str, Any]] = []
    for later in rows[index + 1 :]:
        if origin.get("talk_id") and later.get("talk_id") != origin.get("talk_id"):
            break
        if later["sender_id"] is None or later["sender_id"] == origin["sender_id"]:
            continue
        found.append(later)
        if len(found) >= limit:
            break
    return found


def _has_other_laughter(rows: list[dict[str, Any]], index: int) -> bool:
    return any(has_cue(item["cues"], "laugh") for item in _other_follow_turns(rows, index, 3))


def _scan_rows(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    rows: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    if rows is None:
        return _rows(session, corpus_id, snapshot_id)
    return rows


def catchphrases(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    rows: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """FORM-08 phrase biography."""
    rows = [
        row
        for row in _scan_rows(session, corpus_id, snapshot_id, rows)
        if not row["forwarded"]
    ]
    uses: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)
    laugh_follow = 0
    follow_total = 0
    index_by_id = {row["message_id"]: index for index, row in enumerate(rows)}
    for index, row in enumerate(rows):
        follow = _other_follow_turns(rows, index, 3)
        if follow:
            follow_total += 1
            if any(has_cue(item["cues"], "laugh") for item in follow):
                laugh_follow += 1
        for gram in set(_ngrams(row["lemmas"])):
            uses[gram].append(row)
    lam = (laugh_follow / follow_total) if follow_total else 0.0
    cards: list[dict[str, Any]] = []
    for gram, hits in uses.items():
        if len(hits) < 5:
            continue
        hits = sorted(hits, key=lambda item: (item["sent_at"], item["message_id"]))
        runs: list[list[dict[str, Any]]] = []
        current: list[dict[str, Any]] = []
        last_day = None
        for hit in hits:
            day = hit["activity_day"]
            if last_day is not None and day is not None and day - last_day > 21:
                if current:
                    runs.append(current)
                current = [hit]
            else:
                current.append(hit)
            last_day = day if day is not None else last_day
        if current:
            runs.append(current)
        returns = 0
        people = {hit["sender_id"] for hit in hits if hit["sender_id"] is not None}
        for index in range(1, len(runs)):
            starter = runs[index][0]["sender_id"]
            previous_last = runs[index - 1][-1]["sender_id"]
            if starter is not None and starter != previous_last:
                returns += 1
        if returns < 2 or len(people) < 3:
            continue
        laugh_uses = 0
        for hit in hits:
            hit_index = index_by_id.get(hit["message_id"])
            if hit_index is not None and _has_other_laughter(rows, hit_index):
                laugh_uses += 1
        score = (laugh_uses + 10 * lam) / (len(hits) + 10)
        cards.append(
            {
                "phrase": " ".join(gram),
                "uses": len(hits),
                "people": len(people),
                "returns_by_other": returns,
                "score": score,
            }
        )
    cards.sort(key=lambda item: (-item["score"], item["phrase"]))
    return cards


def rituals(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    rows: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """FORM-15 basics: phrase on ≥8 days by ≥2 people."""
    rows = [
        row
        for row in _scan_rows(session, corpus_id, snapshot_id, rows)
        if not row["forwarded"]
    ]
    uses: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        for gram in set(_ngrams(row["lemmas"], 3)):
            uses[gram].append(row)
    cards = []
    for gram, hits in uses.items():
        days = {hit["activity_day"] for hit in hits if hit["activity_day"] is not None}
        people = {hit["sender_id"] for hit in hits if hit["sender_id"] is not None}
        if len(days) < 8 or len(people) < 2:
            continue
        hours = [hit["sent_at"].hour for hit in hits]
        fullest = max(set(hours), key=hours.count) if hours else 0
        share = hours.count(fullest) / len(hours)
        cards.append(
            {
                "phrase": " ".join(gram),
                "days": len(days),
                "people": len(people),
                "fullest_hour": fullest,
                "slot_share": share,
            }
        )
    cards.sort(key=lambda item: (-item["days"], item["phrase"]))
    return cards


def stories(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    rows: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """FORM-16 remember-cues and older talks."""
    rows = _scan_rows(session, corpus_id, snapshot_id, rows)
    lemma_df: dict[str, int] = defaultdict(int)
    for row in rows:
        for lemma in set(row["lemmas"]):
            lemma_df[lemma] += 1
    n = max(len(rows), 1)
    found = []
    for row in rows:
        folded = row["own"].casefold()
        if not any(marker in folded for marker in REMEMBER):
            continue
        rare = [lemma for lemma in set(row["lemmas"]) if lemma_df[lemma] / n <= 0.001]
        best = None
        best_score = 0.0
        for older in rows:
            if older["sent_at"] > row["sent_at"] - timedelta(days=30):
                continue
            shared = [lemma for lemma in rare if lemma in set(older["lemmas"])]
            if len(shared) < 2:
                continue
            score = sum(1.0 / lemma_df[lemma] for lemma in shared)
            if score > best_score:
                best_score = score
                best = older
        found.append(
            {
                "message_id": row["message_id"],
                "older_message_id": None if best is None else best["message_id"],
                "score": best_score,
            }
        )
    return found


def echo_pairs(session: Session, corpus_id: str, snapshot_id: str) -> list[dict[str, Any]]:
    """FORM-07 echo pairs inside talks."""
    rows = _rows(session, corpus_id, snapshot_id)
    lemma_df: dict[str, int] = defaultdict(int)
    for row in rows:
        for lemma in set(row["lemmas"]):
            lemma_df[lemma] += 1
    pairs = []
    previous = None
    for row in rows:
        if previous is not None:
            echo, question = detect_echo(
                row["own"],
                previous["own"],
                lemma_df=lemma_df,
                message_count=max(len(rows), 1),
            )
            if echo or question:
                pairs.append(
                    {
                        "message_id": row["message_id"],
                        "prior_message_id": previous["message_id"],
                        "echo": echo,
                        "echo_question": question,
                    }
                )
        previous = row
    return pairs


def lexical_lifecycle(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    rows: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """FORM-21: newcomer vs old-member share. Descriptive, never a tone change."""
    rows = [
        row
        for row in _scan_rows(session, corpus_id, snapshot_id, rows)
        if row["sender_id"] is not None
    ]
    first_seen: dict[str, Any] = {}
    for row in rows:
        sender = row["sender_id"]
        if sender not in first_seen:
            first_seen[sender] = row["sent_at"]
    if not first_seen:
        return []
    ordered = sorted(first_seen.values())
    cutoff = ordered[len(ordered) // 2]
    newcomers = {person for person, moment in first_seen.items() if moment >= cutoff}
    uses: dict[str, dict[str, int]] = defaultdict(lambda: {"new": 0, "old": 0})
    for row in rows:
        bucket = "new" if row["sender_id"] in newcomers else "old"
        for lemma in set(row["lemmas"]):
            uses[lemma][bucket] += 1
    cards = []
    for lemma, counts in uses.items():
        total = counts["new"] + counts["old"]
        if total < 5:
            continue
        cards.append(
            {
                "lemma": lemma,
                "newcomer_share": counts["new"] / total,
                "old_member_share": counts["old"] / total,
                "uses": total,
                "label": "состав участников",
            }
        )
    cards.sort(key=lambda item: (-item["uses"], item["lemma"]))
    return cards[:200]


def person_phrase_uses(
    session: Session, corpus_id: str, snapshot_id: str, participant_id: str
) -> list[dict[str, Any]]:
    rows = [
        row
        for row in _rows(session, corpus_id, snapshot_id)
        if row["sender_id"] == participant_id
    ]
    counts: dict[str, int] = defaultdict(int)
    for row in rows:
        for lemma in set(row["lemmas"]):
            counts[lemma] += 1
    return [{"lemma": lemma, "uses": count} for lemma, count in sorted(counts.items())]
