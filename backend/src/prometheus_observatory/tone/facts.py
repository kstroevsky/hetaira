"""PIPE-03 / PIPE-04 tone facts. One scalar pass, composite corpus+snapshot isolation."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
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
from ..models_tone import SnapshotSignUse, SnapshotToneFact
from ..shared_rules.own_words import activity_day, own_text, quietest_hour
from ..shared_rules.talks import group_talks
from ..snapshot_facts import OWN_WORDS_COLUMNS, _as_utc
from ..text import text_hash
from .cues import CODEBOOK_VERSION, CUE_VERSION, detect_cues, play_cue_bits
from .tokens import SIGN_VERSION, nfc, split_tokens

BEFORE_QUESTION = "вопрос"
BEFORE_FUNNY = "смешное"
BEFORE_UNPLEASANT = "неприятное"
BEFORE_ARGUE = "спор"
BEFORE_ORDINARY = "обычное"
BEFORE_NOT_REPLY = "не ответ"

AFTER_LAUGH = "смех"
AFTER_WARM = "тепло"
AFTER_ARGUE = "спор"
AFTER_REPAIR = "переспрос"
AFTER_ORDINARY = "обычный ответ"
AFTER_NONE = "никто не ответил"

BULK_INSERT_BATCH = 1000

_SIGN_KIND = {
    "bracket": "bracket",
    "laugh": "laugh",
    "emoji": "emoji",
    "custom_emoji": "custom_emoji",
    "dot": "dot",
    "ellipsis": "ellipsis",
    "elong": "elong",
    "dimin": "dimin",
    "codeswitch": "codeswitch",
    "word": "word",
    "quote": "echo",
}


def bulk_insert_rows(session: Session, model: type, rows: list[dict[str, Any]]) -> None:
    """Chunked Core multi-row INSERT. Callers set every column so SQLite and PG18 match."""
    if not rows:
        return
    table = model.__table__
    for start in range(0, len(rows), BULK_INSERT_BATCH):
        session.execute(insert(table).values(rows[start : start + BULK_INSERT_BATCH]))


def orm_row_dict(row: Any) -> dict[str, Any]:
    return {column.key: getattr(row, column.key) for column in row.__table__.columns}


@dataclass(frozen=True, slots=True)
class _ScanRow:
    message_id: str
    revision_id: str
    conversation_id: str
    sent_at: datetime
    sender_id: str | None
    message_type: str
    external_id: str
    reply_to_external_id: str | None
    text: str
    forwarded: bool
    own: str
    chat_id: str


def _forwarded(forwarded_from: str | None, forwarded_from_id: str | None) -> bool:
    return bool(forwarded_from or forwarded_from_id)


def _own_from_row(
    body: str,
    forwarded_from: Any,
    forwarded_from_id: Any,
    spans: Any,
    spans_of: Any,
) -> str:
    forwarded = _forwarded(
        forwarded_from if isinstance(forwarded_from, str) else None,
        forwarded_from_id if isinstance(forwarded_from_id, str) else None,
    )
    if not isinstance(spans, list) or spans_of != text_hash(body):
        spans = ()
    return own_text(body, forwarded=forwarded, spans=spans)


def _scan_statement(corpus_id: str, snapshot_id: str):
    return (
        select(
            Message.id,
            MessageRevision.id,
            Message.conversation_id,
            Message.sent_at,
            Participant.id,
            Message.message_type,
            Message.external_id,
            Message.reply_to_external_id,
            MessageRevision.text,
            Conversation.external_id,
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
        .where(
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            CorpusSnapshot.corpus_id == corpus_id,
            Conversation.corpus_id == corpus_id,
            MessageRevision.message_id == Message.id,
        )
        .order_by(Message.conversation_id, Message.sent_at, Message.id)
        .execution_options(yield_per=1000)
    )


def _load_rows(session: Session, corpus_id: str, snapshot_id: str) -> list[_ScanRow]:
    rows: list[_ScanRow] = []
    for item in session.execute(_scan_statement(corpus_id, snapshot_id)):
        (
            message_id,
            revision_id,
            conversation_id,
            sent_at,
            sender_id,
            message_type,
            external_id,
            reply_to,
            body,
            chat_id,
            forwarded_from,
            forwarded_from_id,
            spans,
            spans_of,
        ) = item
        forwarded = _forwarded(
            forwarded_from if isinstance(forwarded_from, str) else None,
            forwarded_from_id if isinstance(forwarded_from_id, str) else None,
        )
        own = _own_from_row(body or "", forwarded_from, forwarded_from_id, spans, spans_of)
        rows.append(
            _ScanRow(
                message_id=message_id,
                revision_id=revision_id,
                conversation_id=conversation_id,
                sent_at=_as_utc(sent_at),
                sender_id=sender_id,
                message_type=message_type or "message",
                external_id=external_id,
                reply_to_external_id=reply_to,
                text=nfc(body or ""),
                forwarded=forwarded,
                own=nfc(own),
                chat_id=str(chat_id),
            )
        )
    return rows


def _target_present_ids(session: Session, corpus_id: str, snapshot_id: str) -> set[str]:
    present: set[str] = set()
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
            GoldTaskJudgment.task == "tone_of_thing",
            GoldTaskJudgment.status == "PRESENT",
        )
    )
    for _judgment, unit, annotation in judgments:
        value = annotation.value or {}
        start = value.get("target_start")
        end = value.get("target_end")
        if type(start) is int and type(end) is int:
            present.add(unit.object_id)
    return present


def _before_class(prior: CueResultLike | None, is_reply: bool) -> str:
    if prior is None and not is_reply:
        return BEFORE_NOT_REPLY
    if prior is None:
        return BEFORE_ORDINARY
    if prior.after_question:
        return BEFORE_QUESTION
    if prior.cue_class == "play" or "laugh" in prior.names:
        return BEFORE_FUNNY
    if prior.cue_class == "sharp":
        return BEFORE_UNPLEASANT if "argue" not in prior.names else BEFORE_ARGUE
    if "argue" in prior.names:
        return BEFORE_ARGUE
    return BEFORE_ORDINARY


@dataclass(frozen=True, slots=True)
class CueResultLike:
    cue_class: str
    names: frozenset[str]
    after_question: bool


def _after_class(nxt: CueResultLike | None, missing: bool) -> str:
    if missing or nxt is None:
        return AFTER_NONE
    if "laugh" in nxt.names:
        return AFTER_LAUGH
    if nxt.cue_class == "act" or "smile" in nxt.names or "thanks" in nxt.names:
        return AFTER_WARM
    if nxt.cue_class == "sharp" or "argue" in nxt.names:
        return AFTER_ARGUE
    if "repair_ask" in nxt.names:
        return AFTER_REPAIR
    return AFTER_ORDINARY


def _place(start: int, length: int) -> str:
    if start <= 0:
        return "start"
    if start + 1 >= length:
        return "end"
    return "mid"


def build_tone_facts(session: Session, corpus_id: str, snapshot_id: str) -> int:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        return 0
    rows = _load_rows(session, corpus_id, snapshot_id)
    hour_counts = [0] * 24
    for row in rows:
        if row.sender_id is not None:
            hour_counts[row.sent_at.astimezone(UTC).hour] += 1
    h0 = quietest_hour(hour_counts)

    by_external: dict[tuple[str, str], str] = {
        (row.conversation_id, row.external_id): row.message_id for row in rows
    }
    chat_messages = [
        ChatMessage(
            id=row.message_id,
            sender=row.sender_id,
            at=row.sent_at,
            text=row.own,
            reply_to=(
                by_external.get((row.conversation_id, row.reply_to_external_id))
                if row.reply_to_external_id
                else None
            ),
            topic=row.conversation_id,
            forwarded=row.forwarded,
        )
        for row in rows
    ]
    talks = group_talks(chat_messages)
    talk_of = {message_id: talk.id for talk in talks for message_id in talk.message_ids}

    lemma_df: Counter[str] = Counter()
    tokens_of: dict[str, list] = {}
    for row in rows:
        tokens = split_tokens(row.own)
        tokens_of[row.message_id] = tokens
        seen = {(token.lemma or token.key) for token in tokens if token.kind in {"word", "laugh"}}
        lemma_df.update(seen)
    message_count = max(len(rows), 1)

    cue_of: dict[str, Any] = {}
    like_of: dict[str, CueResultLike] = {}
    prior_own: dict[str, str] = {}
    by_id = {row.message_id: row for row in rows}
    previous_in_talk: dict[str, str | None] = {}
    next_in_talk: dict[str, str | None] = {}
    talk_members: dict[str, list[str]] = defaultdict(list)
    for row in rows:
        talk_members[talk_of.get(row.message_id, row.message_id)].append(row.message_id)
    for members in talk_members.values():
        for index, message_id in enumerate(members):
            previous_in_talk[message_id] = members[index - 1] if index else None
            next_in_talk[message_id] = members[index + 1] if index + 1 < len(members) else None

    for row in rows:
        prior_id = previous_in_talk.get(row.message_id)
        prior_text = by_id[prior_id].own if prior_id else None
        prior_own[row.message_id] = prior_text or ""
        if row.forwarded or not row.own:
            cue_of[row.message_id] = None
            like_of[row.message_id] = CueResultLike("none", frozenset(), False)
            continue
        result = detect_cues(
            row.own,
            prior_text=prior_text,
            is_reply=bool(row.reply_to_external_id),
            lemma_df=dict(lemma_df),
            message_count=message_count,
        )
        cue_of[row.message_id] = result
        like_of[row.message_id] = CueResultLike(
            result.cue_class,
            result.names,
            row.own.strip().endswith("?") or "repair_ask" in result.names,
        )

    targets = _target_present_ids(session, corpus_id, snapshot_id)
    session.execute(
        delete(SnapshotToneFact).where(
            SnapshotToneFact.snapshot_id == snapshot_id,
            SnapshotToneFact.corpus_id == corpus_id,
        )
    )
    session.execute(
        delete(SnapshotSignUse).where(
            SnapshotSignUse.snapshot_id == snapshot_id,
            SnapshotSignUse.corpus_id == corpus_id,
        )
    )

    written = 0
    fact_rows: list[dict[str, Any]] = []
    sign_rows: list[dict[str, Any]] = []
    for row in rows:
        result = cue_of[row.message_id]
        prior_id = previous_in_talk.get(row.message_id)
        nxt_id = next_in_talk.get(row.message_id)
        missing = nxt_id is None
        prior_like = like_of.get(prior_id) if prior_id else None
        nxt_like = like_of.get(nxt_id) if nxt_id else None
        nxt_row = by_id.get(nxt_id) if nxt_id else None
        gap = None
        if nxt_row is not None:
            gap = int((nxt_row.sent_at - row.sent_at).total_seconds())
        answers_id = None
        answers_basis = None
        if row.reply_to_external_id:
            answers_id = by_external.get((row.conversation_id, row.reply_to_external_id))
            answers_basis = "reply" if answers_id else None
        elif prior_id:
            answers_id = prior_id
            answers_basis = "talk"
        if row.forwarded or result is None:
            fact = SnapshotToneFact(
                snapshot_id=snapshot_id,
                message_id=row.message_id,
                revision_id=row.revision_id,
                corpus_id=corpus_id,
                cue_version=CUE_VERSION,
                codebook_version=CODEBOOK_VERSION,
                cues=0,
                cue_class="none",
                talk_id=talk_of.get(row.message_id, row.message_id),
                activity_day=activity_day(row.sent_at, h0),
                answers_message_id=answers_id,
                answers_basis=answers_basis,
                next_message_id=nxt_id,
                next_gap_seconds=gap,
                next_turn_missing=missing,
                before_class=_before_class(prior_like, bool(row.reply_to_external_id)),
                after_class=_after_class(nxt_like, missing),
                feeling=None,
                feeling_whose=None,
                feeling_negated=None,
                ellipsis=False,
                elong=False,
                dimin=False,
                codeswitch=False,
                deadpan_candidate=False,
                target_present=row.message_id in targets,
            )
        else:
            fact = SnapshotToneFact(
                snapshot_id=snapshot_id,
                message_id=row.message_id,
                revision_id=row.revision_id,
                corpus_id=corpus_id,
                cue_version=CUE_VERSION,
                codebook_version=CODEBOOK_VERSION,
                cues=result.cues,
                cue_class=result.cue_class,
                talk_id=talk_of.get(row.message_id, row.message_id),
                activity_day=activity_day(row.sent_at, h0),
                answers_message_id=answers_id,
                answers_basis=answers_basis,
                next_message_id=nxt_id,
                next_gap_seconds=gap,
                next_turn_missing=missing,
                before_class=_before_class(prior_like, bool(row.reply_to_external_id)),
                after_class=_after_class(nxt_like, missing),
                feeling=result.feeling.feeling,
                feeling_whose=result.feeling.whose,
                feeling_negated=result.feeling.negated,
                ellipsis=result.ellipsis,
                elong=result.elong,
                dimin=result.dimin,
                codeswitch=result.codeswitch,
                deadpan_candidate=result.deadpan_candidate,
                target_present=row.message_id in targets,
            )
        fact_rows.append(orm_row_dict(fact))
        written += 1
        if row.forwarded or not row.own:
            continue
        ordinals: dict[str, int] = defaultdict(int)
        for token in tokens_of[row.message_id]:
            sign_kind = _SIGN_KIND.get(token.kind)
            if sign_kind is None:
                continue
            key = token.key[:120]
            ordinal = ordinals[key]
            ordinals[key] += 1
            sign_rows.append(
                orm_row_dict(
                    SnapshotSignUse(
                        snapshot_id=snapshot_id,
                        message_id=row.message_id,
                        sign_key=key,
                        ordinal=ordinal,
                        corpus_id=corpus_id,
                        revision_id=row.revision_id,
                        sign_kind=sign_kind,
                        place=_place(token.start, len(row.own)),
                        run_length=max(1, token.end - token.start),
                        start_codepoint=token.start,
                        end_codepoint=token.end,
                        sign_version=SIGN_VERSION,
                    )
                )
            )
    bulk_insert_rows(session, SnapshotToneFact, fact_rows)
    bulk_insert_rows(session, SnapshotSignUse, sign_rows)
    session.flush()
    return written


_PLAY_CUES_IN_CHUNK = 5_000


def play_cues(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    message_ids: list[str],
) -> dict[str, dict[str, bool]]:
    """Seam ``tone.facts.play_cues``. Reads single bits, never ``cue_class`` or ``smile``."""
    if not message_ids:
        return {}
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        return {}
    unique_ids = list(dict.fromkeys(message_ids))
    found: dict[str, dict[str, bool]] = {}
    for offset in range(0, len(unique_ids), _PLAY_CUES_IN_CHUNK):
        chunk = unique_ids[offset : offset + _PLAY_CUES_IN_CHUNK]
        rows = session.execute(
            select(SnapshotToneFact.message_id, SnapshotToneFact.cues)
            .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotToneFact.snapshot_id)
            .join(Message, Message.id == SnapshotToneFact.message_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(
                SnapshotToneFact.snapshot_id == snapshot_id,
                SnapshotToneFact.corpus_id == corpus_id,
                CorpusSnapshot.corpus_id == corpus_id,
                Conversation.corpus_id == corpus_id,
                SnapshotToneFact.message_id.in_(chunk),
            )
        )
        for message_id, mask in rows:
            found[message_id] = play_cue_bits(int(mask))
    empty = {"laugh": False, "echo": False, "play_words": False, "deadpan": False}
    return {message_id: found.get(message_id, dict(empty)) for message_id in message_ids}
