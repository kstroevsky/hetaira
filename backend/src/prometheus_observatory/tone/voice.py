"""FORM-22 voice kinds and FORM-23 irony-collision candidates.

Voice labels describe a snapshot message revision. They never print a FORM-01
tone badge. Person aggregates drop ``sender_id IS NULL``.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import delete, insert, select
from sqlalchemy.orm import Session

from chat_rules.messages import ChatMessage

from ..models import (
    Annotation,
    AnnotationSet,
    AnnotationUnit,
    Conversation,
    CorpusSnapshot,
    GoldJudgmentAnnotation,
    GoldTaskJudgment,
    Message,
    MessageRevision,
    Participant,
    SnapshotMessageRevision,
)
from ..models_tone import SnapshotIronyPair, SnapshotToneFact, SnapshotVoiceFact
from ..shared_rules.own_words import own_text
from ..shared_rules.talks import group_talks
from ..snapshot_facts import OWN_WORDS_COLUMNS, _as_utc
from ..text import text_hash
from .cues import detect_cues, detect_echo, has_cue
from .tokens import nfc, split_tokens, word_tokens

VERIFIED_ANNOTATION_STATUSES = frozenset(
    {"accepted", "verified", "final", "confirmed", "reviewed"}
)
_BULK_INSERT_BATCH = 1000


def _bulk_insert(session: Session, model: type, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    table = model.__table__
    for start in range(0, len(rows), _BULK_INSERT_BATCH):
        session.execute(insert(table).values(rows[start : start + _BULK_INSERT_BATCH]))


def _orm_row_dict(row: Any) -> dict[str, Any]:
    return {column.key: getattr(row, column.key) for column in row.__table__.columns}


VOICE_KINDS = (
    "self",
    "forwarded",
    "quoted",
    "mimic",
    "meme_cliche",
    "register_shift",
    "unclear",
)
_FORMAL = ("уважаемый", "прошу", "с уважением")
_QUOTE = re.compile(r"«([^»]+)»|\"([^\"]+)\"|“([^”]+)”")
_TY = re.compile(r"\bты\b", re.IGNORECASE)
_VY = re.compile(r"\bвы\b", re.IGNORECASE)
_JOKE = frozenset({"в шутку", "оба чтения возможны"})
_LITERAL = frozenset({"всерьёз"})


@dataclass(frozen=True, slots=True)
class _Row:
    message_id: str
    revision_id: str
    conversation_id: str
    sent_at: datetime
    sender_id: str | None
    text: str
    own: str
    forwarded: bool
    spans: tuple[Any, ...]
    reply_to: str | None
    external_id: str


def _snapshot_ok(session: Session, corpus_id: str, snapshot_id: str) -> bool:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    return snapshot is not None and snapshot.corpus_id == corpus_id


def _resolved_senders(session: Session, corpus_id: str) -> set[str]:
    return set(
        session.scalars(select(Participant.id).where(Participant.corpus_id == corpus_id))
    )


def _forwarded(forwarded_from: Any, forwarded_from_id: Any) -> bool:
    return bool(
        (isinstance(forwarded_from, str) and forwarded_from)
        or (isinstance(forwarded_from_id, str) and forwarded_from_id)
    )


def _own(body: str, forwarded: bool, spans: Any, spans_of: Any) -> str:
    if not isinstance(spans, list) or spans_of != text_hash(body):
        spans = ()
    return own_text(body, forwarded=forwarded, spans=spans)


def load_rows(session: Session, corpus_id: str, snapshot_id: str) -> list[_Row]:
    if not _snapshot_ok(session, corpus_id, snapshot_id):
        return []
    resolved = _resolved_senders(session, corpus_id)
    statement = (
        select(
            Message.id,
            MessageRevision.id,
            Message.conversation_id,
            Message.sent_at,
            Message.sender_id,
            Message.external_id,
            Message.reply_to_external_id,
            MessageRevision.text,
            *OWN_WORDS_COLUMNS,
        )
        .select_from(SnapshotMessageRevision)
        .join(Message, Message.id == SnapshotMessageRevision.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
        .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageRevision.snapshot_id)
        .where(
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            CorpusSnapshot.corpus_id == corpus_id,
            Conversation.corpus_id == corpus_id,
            MessageRevision.message_id == Message.id,
        )
        .order_by(Message.conversation_id, Message.sent_at, Message.id)
    )
    rows: list[_Row] = []
    for item in session.execute(statement):
        (
            message_id,
            revision_id,
            conversation_id,
            sent_at,
            sender_id,
            external_id,
            reply_to,
            body,
            forwarded_from,
            forwarded_from_id,
            spans,
            spans_of,
        ) = item
        body = nfc(body or "")
        forwarded = _forwarded(forwarded_from, forwarded_from_id)
        span_tuple = tuple(spans) if isinstance(spans, list) else ()
        sender = sender_id if sender_id in resolved else None
        rows.append(
            _Row(
                message_id=message_id,
                revision_id=revision_id,
                conversation_id=conversation_id,
                sent_at=_as_utc(sent_at),
                sender_id=sender,
                text=body,
                own=nfc(_own(body, forwarded, spans, spans_of)),
                forwarded=forwarded,
                spans=span_tuple,
                reply_to=reply_to,
                external_id=str(external_id),
            )
        )
    return rows


def owner_readings(
    session: Session, corpus_id: str, snapshot_id: str, task: str
) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    if not _snapshot_ok(session, corpus_id, snapshot_id):
        return found
    judgments = session.execute(
        select(GoldTaskJudgment, AnnotationUnit, Annotation)
        .join(AnnotationUnit, AnnotationUnit.id == GoldTaskJudgment.unit_id)
        .join(AnnotationSet, AnnotationSet.id == GoldTaskJudgment.annotation_set_id)
        .join(
            GoldJudgmentAnnotation,
            GoldJudgmentAnnotation.judgment_id == GoldTaskJudgment.id,
        )
        .join(Annotation, Annotation.id == GoldJudgmentAnnotation.annotation_id)
        .where(
            AnnotationSet.corpus_id == corpus_id,
            AnnotationSet.snapshot_id == snapshot_id,
            GoldTaskJudgment.task == task,
            GoldTaskJudgment.status == "PRESENT",
        )
    )
    for _judgment, unit, annotation in judgments:
        value = annotation.value if isinstance(annotation.value, dict) else {}
        found[unit.object_id] = value
    extras = session.scalars(
        select(Annotation)
        .join(CorpusSnapshot, CorpusSnapshot.id == Annotation.snapshot_id)
        .where(
            Annotation.snapshot_id == snapshot_id,
            CorpusSnapshot.corpus_id == corpus_id,
            Annotation.kind == task,
            Annotation.superseded_by.is_(None),
            Annotation.status.in_(tuple(sorted(VERIFIED_ANNOTATION_STATUSES))),
        )
    )
    for annotation in extras:
        if annotation.object_id not in found:
            value = annotation.value if isinstance(annotation.value, dict) else {}
            found[annotation.object_id] = value
    return found


def _quote_span(row: _Row) -> tuple[int, int] | None:
    for span in row.spans:
        if not isinstance(span, dict):
            continue
        if span.get("kind") not in {"blockquote", "expandable_blockquote"}:
            continue
        start, end = span.get("start"), span.get("end")
        if type(start) is int and type(end) is int and 0 <= start < end <= len(row.text):
            return start, end
    match = _QUOTE.search(row.text)
    if match:
        return match.start(), match.end()
    return None


def _token_cover(row: _Row, span: tuple[int, int] | None) -> float:
    tokens = word_tokens(split_tokens(row.text))
    if not tokens or span is None:
        return 0.0
    start, end = span
    covered = sum(1 for token in tokens if token.start >= start and token.end <= end)
    return covered / len(tokens)


def _talks(rows: list[_Row]) -> dict[str, str]:
    by_external = {(row.conversation_id, row.external_id): row.message_id for row in rows}
    messages = [
        ChatMessage(
            id=row.message_id,
            sender=row.sender_id,
            at=row.sent_at,
            text=row.own,
            reply_to=(
                by_external.get((row.conversation_id, row.reply_to)) if row.reply_to else None
            ),
            topic=row.conversation_id,
            forwarded=row.forwarded,
        )
        for row in rows
    ]
    talk_of: dict[str, str] = {}
    for talk in group_talks(messages):
        for message_id in talk.message_ids:
            talk_of[message_id] = talk.id
    return talk_of


def _catchphrase_keys(rows: list[_Row]) -> dict[str, set[str]]:
    uses: dict[tuple[str, ...], list[_Row]] = defaultdict(list)
    for row in rows:
        if row.forwarded or row.sender_id is None:
            continue
        lemmas = tuple(
            token.lemma or token.text.casefold()
            for token in word_tokens(split_tokens(row.own))
        )
        for index in range(len(lemmas) - 1):
            uses[lemmas[index : index + 2]].append(row)
    keys: dict[str, set[str]] = defaultdict(set)
    for gram, hits in uses.items():
        people = {hit.sender_id for hit in hits if hit.sender_id}
        if len(people) < 3 or len(hits) < 3:
            continue
        ordered = sorted(hits, key=lambda item: (item.sent_at, item.message_id))
        first_id = ordered[0].message_id
        label = " ".join(gram)
        for hit in ordered:
            if hit.message_id != first_id:
                keys[hit.message_id].add(label)
    return keys


def classify_voice(
    row: _Row,
    *,
    owner: dict[str, Any] | None,
    prior: _Row | None,
    last_twenty: list[str],
    catchphrases: set[str],
) -> dict[str, Any]:
    span = _quote_span(row)
    quote_start = span[0] if span else None
    quote_end = span[1] if span else None
    if owner:
        kind = str(owner.get("voice_kind") or owner.get("label") or owner.get("value") or "")
        if kind in VOICE_KINDS:
            return {
                "voice_kind": kind,
                "voice_basis": "owner",
                "quote_start": quote_start,
                "quote_end": quote_end,
                "state": "ok",
            }
    if row.forwarded or (row.text and not row.own.strip() and row.forwarded):
        return {
            "voice_kind": "forwarded",
            "voice_basis": "forward",
            "quote_start": quote_start,
            "quote_end": quote_end,
            "state": "ok",
        }
    quoted = _token_cover(row, span) >= 0.5
    cues = detect_cues(row.own)
    mimic = False
    if prior is not None and prior.sender_id and prior.sender_id != row.sender_id:
        echo, _question = detect_echo(row.own, prior.own)
        play = bool(cues.names & {"laugh", "echo", "play_words", "deadpan"})
        mimic = echo and play
    meme = bool(catchphrases)
    recent_ty = any(_TY.search(text) for text in last_twenty)
    register = bool(_VY.search(row.own) and recent_ty) or any(
        phrase in row.own.casefold() for phrase in _FORMAL
    )
    fires = [quoted, mimic, meme, register]
    if sum(1 for flag in fires if flag) >= 2:
        kind, basis = "unclear", "collision"
    elif quoted:
        kind, basis = "quoted", "quote"
    elif mimic:
        kind, basis = "mimic", "echo"
    elif meme:
        kind, basis = "meme_cliche", "catchphrase"
    elif register:
        kind, basis = "register_shift", "register"
    else:
        kind, basis = "self", "default"
    return {
        "voice_kind": kind,
        "voice_basis": basis,
        "quote_start": quote_start,
        "quote_end": quote_end,
        "state": "ok",
    }


def _classified(
    session: Session, corpus_id: str, snapshot_id: str
) -> tuple[list[_Row], dict[str, dict[str, Any]]]:
    rows = load_rows(session, corpus_id, snapshot_id)
    owners = owner_readings(session, corpus_id, snapshot_id, "tone_voice")
    catch = _catchphrase_keys(rows)
    by_sender: dict[str, list[str]] = defaultdict(list)
    talk_of = _talks(rows)
    classified: dict[str, dict[str, Any]] = {}
    last_by_talk: dict[str, _Row] = {}
    for row in rows:
        talk_id = talk_of.get(row.message_id, row.conversation_id)
        prior = last_by_talk.get(talk_id)
        history = by_sender[row.sender_id][-20:] if row.sender_id else []
        classified[row.message_id] = classify_voice(
            row,
            owner=owners.get(row.message_id),
            prior=prior,
            last_twenty=history,
            catchphrases=catch.get(row.message_id, set()),
        )
        last_by_talk[talk_id] = row
        if row.sender_id:
            by_sender[row.sender_id].append(row.own)
    return rows, classified


def snapshot_voice_facts(session: Session, corpus_id: str, snapshot_id: str) -> int:
    if not _snapshot_ok(session, corpus_id, snapshot_id):
        return 0
    rows, classified = _classified(session, corpus_id, snapshot_id)
    session.execute(
        delete(SnapshotVoiceFact).where(
            SnapshotVoiceFact.snapshot_id == snapshot_id,
            SnapshotVoiceFact.corpus_id == corpus_id,
        )
    )
    fact_rows = []
    for row in rows:
        payload = classified[row.message_id]
        fact_rows.append(
            _orm_row_dict(
                SnapshotVoiceFact(
                    snapshot_id=snapshot_id,
                    message_id=row.message_id,
                    corpus_id=corpus_id,
                    revision_id=row.revision_id,
                    voice_kind=payload["voice_kind"],
                    voice_basis=payload["voice_basis"],
                    quote_start=payload["quote_start"],
                    quote_end=payload["quote_end"],
                    state=payload["state"],
                )
            )
        )
    _bulk_insert(session, SnapshotVoiceFact, fact_rows)
    session.flush()
    return len(rows)


def message_voices(
    session: Session, corpus_id: str, snapshot_id: str, message_ids: list[str]
) -> dict[str, dict[str, Any]]:
    if not _snapshot_ok(session, corpus_id, snapshot_id):
        return {}
    wanted = [item for item in message_ids if isinstance(item, str)]
    stored = {
        row.message_id: row
        for row in session.scalars(
            select(SnapshotVoiceFact).where(
                SnapshotVoiceFact.snapshot_id == snapshot_id,
                SnapshotVoiceFact.corpus_id == corpus_id,
                SnapshotVoiceFact.message_id.in_(wanted or [""]),
            )
        )
    }
    if len(stored) < len(set(wanted)):
        _rows, classified = _classified(session, corpus_id, snapshot_id)
    else:
        classified = {
            message_id: {
                "voice_kind": row.voice_kind,
                "voice_basis": row.voice_basis,
                "quote_start": row.quote_start,
                "quote_end": row.quote_end,
                "state": row.state,
            }
            for message_id, row in stored.items()
        }
    result: dict[str, dict[str, Any]] = {}
    for message_id in wanted:
        payload = classified.get(message_id)
        if payload is None:
            continue
        result[message_id] = {
            "voice_kind": payload["voice_kind"],
            "voice_basis": payload["voice_basis"],
            "quote_start": payload["quote_start"],
            "quote_end": payload["quote_end"],
            "state": payload["state"],
        }
    return result


def person_voice_counts(
    session: Session, corpus_id: str, snapshot_id: str
) -> dict[str, dict[str, int]]:
    """Person-level voice counts. Unresolved senders stay out."""
    rows = load_rows(session, corpus_id, snapshot_id)
    voices = message_voices(
        session, corpus_id, snapshot_id, [row.message_id for row in rows]
    )
    counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    by_id = {row.message_id: row for row in rows}
    for message_id, payload in voices.items():
        sender = by_id[message_id].sender_id
        if sender is None:
            continue
        counts[sender][payload["voice_kind"]] += 1
    return {person: dict(sorted(kinds.items())) for person, kinds in sorted(counts.items())}


def _play_or_joke(cues_mask: int | None, owner_key: dict[str, Any] | None) -> tuple[bool, bool]:
    label = ""
    if owner_key:
        label = str(owner_key.get("label") or owner_key.get("value") or owner_key.get("key") or "")
    joked = label in _JOKE
    play = False
    if cues_mask is not None:
        play = any(has_cue(cues_mask, name) for name in ("laugh", "echo", "play_words", "deadpan"))
    return joked, play


def _literal_uptake(row: _Row, prior: _Row, cues_mask: int | None) -> bool:
    cues = detect_cues(row.own) if cues_mask is None else None
    names = cues.names if cues is not None else set()
    if cues_mask is not None:
        names = {
            name
            for name in ("repair_ask", "sharp_you", "sharp_deny", "argue")
            if has_cue(cues_mask, name)
        }
    if names & {"repair_ask", "sharp_you", "sharp_deny", "argue"}:
        return True
    if "?" in row.own:
        prior_lemmas = {
            token.lemma or token.text.casefold()
            for token in word_tokens(split_tokens(prior.own))
        }
        now_lemmas = {
            token.lemma or token.text.casefold()
            for token in word_tokens(split_tokens(row.own))
        }
        if prior_lemmas & now_lemmas:
            return True
    return False


def _repair_outcome(
    first: _Row,
    second: _Row,
    third: _Row | None,
    later: list[_Row],
    facts: dict[str, SnapshotToneFact],
) -> str:
    second_cues = detect_cues(second.own)
    third_cues = detect_cues(third.own) if third is not None else None
    if (
        third is not None
        and third.sender_id == first.sender_id
        and third_cues
        and third_cues.names & {"play_words", "laugh", "soften"}
    ):
        sharp_later = any(
            detect_cues(item.own).names & {"sharp_you", "sharp_deny"} for item in later
        )
        if not sharp_later:
            return "clarified"
    if "laugh" in second_cues.names or (third_cues and "laugh" in third_cues.names):
        return "laughed_off"
    if any(detect_cues(item.own).names & {"sharp_you", "sharp_deny"} for item in later):
        return "escalated"
    if third is None and not later:
        return "unresolved"
    fact = facts.get(second.message_id)
    if fact is not None and fact.next_turn_missing:
        return "froze"
    return "unresolved"


def snapshot_irony_pairs(session: Session, corpus_id: str, snapshot_id: str) -> int:
    if not _snapshot_ok(session, corpus_id, snapshot_id):
        return 0
    rows = load_rows(session, corpus_id, snapshot_id)
    talk_of = _talks(rows)
    keys = owner_readings(session, corpus_id, snapshot_id, "tone_key")
    facts = {
        row.message_id: row
        for row in session.scalars(
            select(SnapshotToneFact).where(
                SnapshotToneFact.snapshot_id == snapshot_id,
                SnapshotToneFact.corpus_id == corpus_id,
            )
        )
    }
    by_talk: dict[str, list[_Row]] = defaultdict(list)
    for row in rows:
        by_talk[talk_of.get(row.message_id, row.conversation_id)].append(row)
    session.execute(
        delete(SnapshotIronyPair).where(
            SnapshotIronyPair.snapshot_id == snapshot_id,
            SnapshotIronyPair.corpus_id == corpus_id,
        )
    )
    written = 0
    pair_rows: list[dict[str, Any]] = []
    for talk_rows in by_talk.values():
        ordered = sorted(talk_rows, key=lambda item: (item.sent_at, item.message_id))
        for index, first in enumerate(ordered[:-1]):
            second = ordered[index + 1]
            if (
                first.sender_id is None
                or second.sender_id is None
                or first.sender_id == second.sender_id
            ):
                continue
            fact = facts.get(first.message_id)
            joked, play = _play_or_joke(
                fact.cues if fact is not None else None, keys.get(first.message_id)
            )
            if not joked and not play:
                play = bool(
                    detect_cues(first.own).names & {"laugh", "echo", "play_words", "deadpan"}
                )
            if not joked and not play:
                continue
            second_fact = facts.get(second.message_id)
            if not _literal_uptake(
                second, first, second_fact.cues if second_fact is not None else None
            ):
                continue
            third = ordered[index + 2] if index + 2 < len(ordered) else None
            later = ordered[index + 2 :]
            owner_collision = None
            first_key = keys.get(first.message_id)
            second_key = keys.get(second.message_id)
            if first_key and second_key:
                first_label = str(
                    first_key.get("label") or first_key.get("value") or first_key.get("key") or ""
                )
                second_label = str(
                    second_key.get("label")
                    or second_key.get("value")
                    or second_key.get("key")
                    or ""
                )
                owner_collision = first_label in _JOKE and second_label in _LITERAL
            outcome = _repair_outcome(first, second, third, later, facts)
            pair_rows.append(
                _orm_row_dict(
                    SnapshotIronyPair(
                        snapshot_id=snapshot_id,
                        message_id=first.message_id,
                        next_message_id=second.message_id,
                        corpus_id=corpus_id,
                        revision_id=first.revision_id,
                        candidate=True,
                        owner_collision=owner_collision,
                        repair_outcome=outcome,
                        state="ok",
                    )
                )
            )
            written += 1
    _bulk_insert(session, SnapshotIronyPair, pair_rows)
    session.flush()
    return written
