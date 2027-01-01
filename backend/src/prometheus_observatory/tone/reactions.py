"""FORM-19 four-level reaction semantics, grounding bits, and reaction glosses.

Secondary engine. No static emoji-to-valence table. Census bits 4–5 never assign
move ``z``. Unresolved reactors stay out of person and dyad layers.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from chat_rules.messages import ChatMessage
from prometheus_observatory.excluded_people import excluded_participants
from prometheus_observatory.models import (
    Annotation,
    AnnotationSet,
    AnnotationUnit,
    Conversation,
    Corpus,
    CorpusSnapshot,
    GoldJudgmentAnnotation,
    GoldTaskJudgment,
    Message,
    MessageRevision,
    Participant,
    SnapshotMessageObservation,
    SnapshotMessageReactor,
    SnapshotMessageRevision,
)
from prometheus_observatory.models_profiles import PersonProfileSettings, PortraitTrial
from prometheus_observatory.models_tone import (
    ReactionGlossEntry,
    SnapshotReactionEvent,
    SnapshotToneFact,
)
from prometheus_observatory.person_rules.days import permute_days
from prometheus_observatory.shared_rules.own_words import activity_day, own_text, quietest_hour
from prometheus_observatory.shared_rules.talks import group_talks
from prometheus_observatory.snapshot_reactors import reaction_names, sync_reaction_events
from prometheus_observatory.text import normalize_text

MOVES: tuple[str, ...] = (
    "backchannel",
    "laugh_along",
    "support",
    "agree",
    "close",
    "ironize",
    "affiliate",
    "unclear",
)
MOVE_INDEX = {name: index for index, name in enumerate(MOVES)}
ALPHA_0: tuple[int, ...] = (4, 2, 2, 2, 2, 1, 2, 5)
ALPHA_SUM = 20
KAPPA_GRID: tuple[int, ...] = (5, 10, 20, 40)
COMMUNITY_NAMED_FLOOR = 40
PERSON_NAMED_FLOOR = 20
PERSON_TALK_FLOOR = 10
PERSON_DAY_FLOOR = 10
DYAD_NAMED_FLOOR = 20
MAX_GLOSS_EVIDENCE = 10
SEAM_VERSION = "tone-to-profiles@0.3.0"

# Frozen cue bits for snapshot_tone_facts.cues (tone-cues-ru@0.2.0, PLAN §2.3 order).
_FROZEN_CUE_BITS: dict[str, int] = {
    "laugh": 0,
    "smile": 1,
    "echo": 2,
    "play_words": 3,
    "deadpan": 4,
    "thanks": 5,
    "sorry": 6,
    "support": 7,
    "care": 8,
    "welcome": 9,
    "sharp_you": 10,
    "sharp_deny": 11,
    "argue": 12,
    "weak_no": 13,
    "soften": 14,
    "repair_ask": 15,
    "shout": 16,
    "swear": 17,
    "feeling": 18,
    "ellipsis": 19,
    "elong": 20,
    "dimin": 21,
    "codeswitch": 22,
    "hedge": 23,
    "quote_voice": 24,
}
CUE_BITS: dict[str, int] = dict(_FROZEN_CUE_BITS)
_HAS_CUE = None
try:
    from prometheus_observatory.tone.cues import CUE_BITS as _IMPORTED_CUE_BITS
    from prometheus_observatory.tone.cues import has_cue as _IMPORTED_HAS_CUE
except ImportError:
    _IMPORTED_CUE_BITS = None
    _IMPORTED_HAS_CUE = None
else:
    if isinstance(_IMPORTED_CUE_BITS, dict) and "laugh" in _IMPORTED_CUE_BITS:
        CUE_BITS = dict(_IMPORTED_CUE_BITS)
        _HAS_CUE = _IMPORTED_HAS_CUE

# Grounding bits 0..15 (PLAN §1.6). Bits 4–5 never assign z.
BIT_NEXT_LAUGH = 0
BIT_NEXT_ECHO = 1
BIT_NEXT_SHARP = 2
BIT_SELF_REPLY = 3
BIT_CENSUS_KEY = 4
BIT_CENSUS_STANCE = 5
BIT_QUOTATION = 6
BIT_OWNER_GLOSS = 7
BIT_OWNER_MOVE = 8
BIT_NEXT_SUPPORT = 9
BIT_NEXT_AGREE = 10
BIT_NEXT_CLOSE = 11
BIT_NEXT_MISSING = 12
BIT_STICKER_ONLY = 13
BIT_TEXT_THEN_STICKER = 14
BIT_REPLY_TO_STICKER = 15

# Frozen Level-3 unnormalized scores s(z|φ) = exp(w_z · φ).
_L3_INTERCEPT = {
    "backchannel": 0.4,
    "laugh_along": 0.0,
    "support": 0.0,
    "agree": 0.0,
    "close": 0.1,
    "ironize": -0.6,
    "affiliate": 0.0,
    "unclear": 0.8,
}
_L3_WEIGHTS: dict[str, tuple[float, float, float, float, float, float]] = {
    "backchannel": (-0.4, -0.2, -0.6, 0.3, -0.2, -0.3),
    "laugh_along": (1.2, 0.2, -0.8, 0.6, 0.1, -0.8),
    "support": (-0.3, -0.2, -0.5, 0.1, -0.2, -0.5),
    "agree": (-0.2, -0.1, -0.7, 0.1, -0.1, -0.5),
    "close": (-0.1, 0.0, -0.3, 0.0, 0.0, -0.2),
    "ironize": (0.3, 0.8, 0.2, 0.2, 0.7, -0.4),
    "affiliate": (0.2, 0.9, -0.3, 0.1, 0.4, -0.5),
    "unclear": (-0.2, -0.2, 0.3, -0.1, 0.0, 0.9),
}

_LAUGH = re.compile(
    r"(?:ахах|хаха|ору|ржу|\blol\b|😂|🤣|😆)",
    re.IGNORECASE,
)
_SHARP = re.compile(r"(?:бред|чушь|не согласен|не ври|с чего ты взял)", re.IGNORECASE)
_SUPPORT = re.compile(r"(?:спасибо|благодар|держись|обнима)", re.IGNORECASE)
_AGREE = re.compile(r"(?:ладно|ты прав|согласен|давай не будем)", re.IGNORECASE)
_CLOSE = re.compile(r"(?:пока|спокойной ночи|до связи|ок)$", re.IGNORECASE)
_ACK = re.compile(r"^(?:ок|ага|угу|понял[аи]?|ясно|хорошо)[\s!.]*$", re.IGNORECASE)
_WORD = re.compile(r"[0-9A-Za-zА-Яа-яЁё]+")
_QUOTE = re.compile(r"[«»\"„“]")
_SHORT_ACK_MAX = 24

_WARM_MOVES = frozenset({"backchannel", "laugh_along", "support", "agree", "affiliate"})
_IRON_MOVES = frozenset({"ironize"})
_ADV_MOVES = frozenset({"close"})


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def half_year_slice(moment: datetime) -> str:
    utc = _as_utc(moment)
    half = "H1" if utc.month <= 6 else "H2"
    return f"{utc.year}-{half}"


def _bit(bits: int, index: int) -> bool:
    return bool(bits & (1 << index))


def _set_bit(bits: int, index: int) -> int:
    return bits | (1 << index)


def _cue_on(cues: int, name: str) -> bool:
    if _HAS_CUE is not None:
        return bool(_HAS_CUE(cues, name))
    return bool(cues & (1 << CUE_BITS[name]))


def _has_laugh(text: str, cues: int | None) -> bool:
    if cues is not None:
        return _cue_on(cues, "laugh")
    return bool(_LAUGH.search(text))


def _has_sharp(text: str, cues: int | None) -> bool:
    if cues is not None:
        return any(_cue_on(cues, name) for name in ("sharp_you", "sharp_deny", "argue"))
    return bool(_SHARP.search(text))


def _has_support(text: str, cues: int | None) -> bool:
    if cues is not None:
        return any(_cue_on(cues, name) for name in ("thanks", "support", "care"))
    return bool(_SUPPORT.search(text))


def _has_agree(text: str, cues: int | None) -> bool:
    if cues is not None and _cue_on(cues, "soften"):
        return True
    return bool(_AGREE.search(text))


def _is_short_ack(text: str) -> bool:
    stripped = text.strip()
    return bool(stripped) and len(stripped) <= _SHORT_ACK_MAX and bool(_ACK.match(stripped))


def _tokens(text: str) -> list[str]:
    return [token.casefold() for token in _WORD.findall(normalize_text(text))]


def _is_echo(original: str, answer: str, next_cues: int | None = None) -> bool:
    if next_cues is not None and _cue_on(next_cues, "echo"):
        return True
    left, right = _tokens(original), _tokens(answer)
    if not left or not right or len(answer) > len(original):
        return False
    shared = set(left) & set(right)
    if len(shared) < 1:
        return False
    if len(shared) < 2 and not any(len(token) >= 6 for token in shared):
        return False
    return (len(shared) / max(len(set(right)), 1)) >= 0.5


def _is_sticker(meta: Mapping[str, Any] | None, text: str) -> bool:
    payload = meta or {}
    source = payload.get("source") if isinstance(payload.get("source"), Mapping) else payload
    media = str(source.get("media_type") or payload.get("media_type") or "")
    path = str(source.get("file") or payload.get("file") or "")
    if "sticker" in media.casefold() or path.casefold().endswith((".tgs", ".webm", ".webp")):
        return True
    if source.get("sticker_emoji") or payload.get("sticker_emoji"):
        return True
    return not _tokens(text) and bool(path)


def _quote_present(text: str, meta: Mapping[str, Any] | None) -> bool:
    if _QUOTE.search(text):
        return True
    spans = (meta or {}).get("spans")
    if isinstance(spans, list):
        return any(
            isinstance(span, Mapping)
            and span.get("kind") in {"blockquote", "expandable_blockquote"}
            for span in spans
        )
    return False


def _require_snapshot(session: Session, corpus_id: str, snapshot_id: str) -> CorpusSnapshot:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        raise ValueError("snapshot not found")
    return snapshot


def _require_participant(session: Session, corpus_id: str, participant_id: str) -> Participant:
    person = session.get(Participant, participant_id)
    if person is None or person.corpus_id != corpus_id:
        raise ValueError("participant not found")
    return person


def _profile_off(session: Session, corpus_id: str, participant_id: str) -> bool:
    if participant_id in excluded_participants(session, corpus_id):
        return True
    row = session.scalar(
        select(PersonProfileSettings).where(
            PersonProfileSettings.corpus_id == corpus_id,
            PersonProfileSettings.participant_id == participant_id,
        )
    )
    return bool(row is not None and row.profile_off)


def _profile_off_ids(session: Session, corpus_id: str) -> set[str]:
    off_ids = {
        str(item)
        for item in session.scalars(
            select(PersonProfileSettings.participant_id).where(
                PersonProfileSettings.corpus_id == corpus_id,
                PersonProfileSettings.profile_off.is_(True),
            )
        )
    }
    return off_ids | set(excluded_participants(session, corpus_id))


def _reserved_ids(session: Session, corpus_id: str, snapshot_id: str) -> set[str]:
    return {
        str(item)
        for item in session.scalars(
            select(PortraitTrial.participant_id).where(
                PortraitTrial.corpus_id == corpus_id,
                PortraitTrial.snapshot_id == snapshot_id,
                PortraitTrial.state == "reserved",
            )
        )
    }


def _participant_ids(session: Session, corpus_id: str) -> set[str]:
    return {
        str(item)
        for item in session.scalars(
            select(Participant.id).where(Participant.corpus_id == corpus_id)
        )
    }


@dataclass(frozen=True, slots=True)
class _Msg:
    message_id: str
    conversation_id: str
    sender_id: str | None
    sent_at: datetime
    text: str
    own: str
    reply_to_external_id: str | None
    external_id: str
    revision_id: str
    meta: dict[str, Any]
    sticker: bool


def _load_messages(session: Session, corpus_id: str, snapshot_id: str) -> dict[str, _Msg]:
    rows = session.execute(
        select(
            Message.id,
            Message.conversation_id,
            Participant.id,
            Message.sent_at,
            Message.external_id,
            Message.reply_to_external_id,
            Message.raw_metadata,
            MessageRevision.id,
            MessageRevision.text,
        )
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(
            CorpusSnapshot,
            (CorpusSnapshot.id == snapshot_id) & (CorpusSnapshot.corpus_id == corpus_id),
        )
        .join(
            SnapshotMessageRevision,
            (SnapshotMessageRevision.message_id == Message.id)
            & (SnapshotMessageRevision.snapshot_id == snapshot_id),
        )
        .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
        .outerjoin(
            Participant,
            (Participant.id == Message.sender_id) & (Participant.corpus_id == corpus_id),
        )
        .where(
            Conversation.corpus_id == corpus_id,
            MessageRevision.message_id == Message.id,
        )
        .order_by(Message.sent_at, Message.id)
    )
    found: dict[str, _Msg] = {}
    for (
        message_id,
        conversation_id,
        sender_id,
        sent_at,
        external_id,
        reply_to,
        raw_metadata,
        revision_id,
        text,
    ) in rows:
        meta = dict(raw_metadata or {})
        forwarded = bool(meta.get("forwarded_from"))
        own = own_text(text or "", forwarded=forwarded, spans=meta.get("spans") or ())
        found[message_id] = _Msg(
            message_id=message_id,
            conversation_id=conversation_id,
            sender_id=sender_id,
            sent_at=_as_utc(sent_at),
            text=text or "",
            own=own,
            reply_to_external_id=reply_to,
            external_id=external_id,
            revision_id=revision_id,
            meta=meta,
            sticker=_is_sticker(meta, own),
        )
    return found


def _facts(
    session: Session, corpus_id: str, snapshot_id: str
) -> dict[str, SnapshotToneFact]:
    return {
        row.message_id: row
        for row in session.scalars(
            select(SnapshotToneFact)
            .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotToneFact.snapshot_id)
            .where(
                SnapshotToneFact.corpus_id == corpus_id,
                SnapshotToneFact.snapshot_id == snapshot_id,
                CorpusSnapshot.corpus_id == corpus_id,
            )
        )
    }


def _talks_and_days(
    messages: Mapping[str, _Msg], facts: Mapping[str, SnapshotToneFact]
) -> tuple[dict[str, str], dict[str, int], dict[str, str | None]]:
    talk_of: dict[str, str] = {}
    day_of: dict[str, int] = {}
    next_of: dict[str, str | None] = {}
    hour_counts = [0] * 24
    for message in messages.values():
        if message.sender_id is not None:
            hour_counts[message.sent_at.hour] += 1
    h0 = quietest_hour(hour_counts)
    by_conv: dict[str, list[_Msg]] = defaultdict(list)
    ext_to_id: dict[tuple[str, str], str] = {}
    for message in messages.values():
        by_conv[message.conversation_id].append(message)
        ext_to_id[(message.conversation_id, message.external_id)] = message.message_id
        day_of[message.message_id] = activity_day(message.sent_at, h0)
    for conv_id, group in by_conv.items():
        chat_messages = [
            ChatMessage(
                id=item.message_id,
                sender=item.sender_id,
                at=item.sent_at,
                text=item.own,
                reply_to=(
                    ext_to_id.get((conv_id, item.reply_to_external_id))
                    if item.reply_to_external_id
                    else None
                ),
            )
            for item in group
        ]
        for talk in group_talks(chat_messages):
            for message_id in talk.message_ids:
                talk_of[message_id] = talk.id
            ordered = [messages[mid] for mid in talk.message_ids]
            for index, item in enumerate(ordered):
                nxt = None
                for later in ordered[index + 1 :]:
                    if later.own.strip() or later.sticker:
                        nxt = later.message_id
                        break
                next_of[item.message_id] = nxt
    if facts:
        for message_id, fact in facts.items():
            talk_of[message_id] = fact.talk_id
            day_of[message_id] = fact.activity_day
            next_of[message_id] = None if fact.next_turn_missing else fact.next_message_id
    return talk_of, day_of, next_of


def _evidence_belongs(session: Session, corpus_id: str, evidence: object) -> bool:
    if not isinstance(evidence, list) or not evidence:
        return False
    for span in evidence:
        if not isinstance(span, Mapping):
            return False
        message_id = span.get("message_id")
        revision_id = span.get("revision_id")
        found = session.execute(
            select(Message.id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(MessageRevision, MessageRevision.message_id == Message.id)
            .where(
                Conversation.corpus_id == corpus_id,
                Message.id == message_id,
                MessageRevision.id == revision_id,
                MessageRevision.message_id == Message.id,
            )
        ).first()
        if found is None:
            return False
    return True


def _corpus_revision_pairs(session: Session, corpus_id: str) -> set[tuple[str, str]]:
    return {
        (str(message_id), str(revision_id))
        for message_id, revision_id in session.execute(
            select(Message.id, MessageRevision.id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(MessageRevision, MessageRevision.message_id == Message.id)
            .where(
                Conversation.corpus_id == corpus_id,
                MessageRevision.message_id == Message.id,
            )
        )
    }


def _evidence_belongs_pairs(pairs: set[tuple[str, str]], evidence: object) -> bool:
    if not isinstance(evidence, list) or not evidence:
        return False
    for span in evidence:
        if not isinstance(span, Mapping):
            return False
        message_id = span.get("message_id")
        revision_id = span.get("revision_id")
        if not isinstance(message_id, str) or not isinstance(revision_id, str):
            return False
        if (message_id, revision_id) not in pairs:
            return False
    return True


def _active_glosses(
    session: Session, corpus_id: str
) -> tuple[dict[str, ReactionGlossEntry], dict[tuple[str, str], ReactionGlossEntry]]:
    community: dict[str, ReactionGlossEntry] = {}
    personal: dict[tuple[str, str], ReactionGlossEntry] = {}
    rows = list(
        session.scalars(
            select(ReactionGlossEntry).where(
                ReactionGlossEntry.corpus_id == corpus_id,
                ReactionGlossEntry.status == "active",
            )
        )
    )
    if not rows:
        return community, personal
    pairs = _corpus_revision_pairs(session, corpus_id)
    people = _participant_ids(session, corpus_id)
    for row in rows:
        if not _evidence_belongs_pairs(pairs, row.evidence):
            continue
        if row.participant_id is None:
            community[row.sign_key] = row
            continue
        if row.participant_id not in people:
            continue
        personal[(row.sign_key, row.participant_id)] = row
    return community, personal


def _census_bits(
    session: Session, corpus_id: str, snapshot_id: str
) -> tuple[set[str], set[str]]:
    key_done: set[str] = set()
    stance_done: set[str] = set()
    units = list(
        session.execute(
            select(AnnotationUnit.id, AnnotationUnit.object_id)
            .join(AnnotationSet, AnnotationSet.id == AnnotationUnit.annotation_set_id)
            .where(
                AnnotationSet.corpus_id == corpus_id,
                AnnotationSet.snapshot_id == snapshot_id,
            )
        )
    )
    if not units:
        return key_done, stance_done
    unit_ids = [unit_id for unit_id, _object_id in units]
    object_of = {unit_id: object_id for unit_id, object_id in units}
    for unit_id, task, _status in session.execute(
        select(GoldTaskJudgment.unit_id, GoldTaskJudgment.task, GoldTaskJudgment.status).where(
            GoldTaskJudgment.unit_id.in_(unit_ids),
            GoldTaskJudgment.status != "NOT_ANNOTATED",
        )
    ):
        message_id = object_of.get(unit_id)
        if message_id is None:
            continue
        if task == "tone_key":
            key_done.add(message_id)
        if task in {"tone_to_person", "tone_of_thing"}:
            stance_done.add(message_id)
    return key_done, stance_done


def _owner_moves(
    session: Session, corpus_id: str, snapshot_id: str
) -> dict[tuple[str, str, str], str]:
    found: dict[tuple[str, str, str], str] = {}
    for annotation in session.scalars(
        select(Annotation)
        .join(CorpusSnapshot, CorpusSnapshot.id == Annotation.snapshot_id)
        .where(
            Annotation.snapshot_id == snapshot_id,
            CorpusSnapshot.corpus_id == corpus_id,
            Annotation.kind == "tone_reaction_move",
            Annotation.superseded_by.is_(None),
        )
    ):
        value = annotation.value if isinstance(annotation.value, dict) else {}
        move = str(value.get("move") or value.get("answer") or "")
        if move not in MOVE_INDEX:
            continue
        message_id = str(value.get("message_id") or annotation.object_id)
        reaction_key = str(value.get("reaction_key") or "")
        reactor = str(
            value.get("reactor_external_id")
            or value.get("participant_id")
            or value.get("reactor_id")
            or ""
        )
        if message_id and reaction_key and reactor:
            found[(message_id, reaction_key, reactor)] = move
    judgments = session.execute(
        select(GoldTaskJudgment, Annotation)
        .join(GoldJudgmentAnnotation, GoldJudgmentAnnotation.judgment_id == GoldTaskJudgment.id)
        .join(Annotation, Annotation.id == GoldJudgmentAnnotation.annotation_id)
        .join(AnnotationUnit, AnnotationUnit.id == GoldTaskJudgment.unit_id)
        .join(AnnotationSet, AnnotationSet.id == AnnotationUnit.annotation_set_id)
        .where(
            AnnotationSet.snapshot_id == snapshot_id,
            AnnotationSet.corpus_id == corpus_id,
            GoldTaskJudgment.task == "tone_reaction_move",
            GoldTaskJudgment.status != "NOT_ANNOTATED",
            Annotation.superseded_by.is_(None),
        )
    )
    for judgment, annotation in judgments:
        value = annotation.value if isinstance(annotation.value, dict) else {}
        provenance = judgment.provenance if isinstance(judgment.provenance, dict) else {}
        move = str(value.get("move") or value.get("answer") or "")
        if move not in MOVE_INDEX:
            continue
        message_id = str(provenance.get("message_id") or annotation.object_id)
        reaction_key = str(provenance.get("reaction_key") or value.get("reaction_key") or "")
        reactor = str(
            provenance.get("reactor_external_id")
            or provenance.get("participant_id")
            or value.get("reactor_external_id")
            or ""
        )
        if message_id and reaction_key and reactor:
            found[(message_id, reaction_key, reactor)] = move
    return found


def _next_message(
    messages: Mapping[str, _Msg], next_of: Mapping[str, str | None], message_id: str
) -> _Msg | None:
    nxt = next_of.get(message_id)
    return messages.get(nxt) if nxt else None


def compute_grounding_bits(
    *,
    target: _Msg,
    nxt: _Msg | None,
    previous: _Msg | None,
    facts: Mapping[str, SnapshotToneFact],
    community_gloss: ReactionGlossEntry | None,
    personal_gloss: ReactionGlossEntry | None,
    owner_move: bool,
    census_key: bool,
    census_stance: bool,
) -> int:
    bits = 0
    target_fact = facts.get(target.message_id)
    next_fact = facts.get(nxt.message_id) if nxt is not None else None
    next_cues = next_fact.cues if next_fact is not None else None
    next_text = nxt.own if nxt is not None else ""
    other_resolved = (
        nxt is not None and nxt.sender_id is not None and nxt.sender_id != target.sender_id
    )
    self_reply = nxt is not None and nxt.sender_id is not None and nxt.sender_id == target.sender_id
    if other_resolved and _has_laugh(next_text, next_cues):
        bits = _set_bit(bits, BIT_NEXT_LAUGH)
    if nxt is not None and _is_echo(target.own, next_text, next_cues):
        bits = _set_bit(bits, BIT_NEXT_ECHO)
    if other_resolved and _has_sharp(next_text, next_cues):
        bits = _set_bit(bits, BIT_NEXT_SHARP)
    if self_reply:
        bits = _set_bit(bits, BIT_SELF_REPLY)
    if census_key:
        bits = _set_bit(bits, BIT_CENSUS_KEY)
    if census_stance:
        bits = _set_bit(bits, BIT_CENSUS_STANCE)
    target_cues = target_fact.cues if target_fact is not None else None
    if _quote_present(target.own, target.meta) or (
        target_cues is not None and _cue_on(target_cues, "quote_voice")
    ):
        bits = _set_bit(bits, BIT_QUOTATION)
    if community_gloss is not None or personal_gloss is not None:
        bits = _set_bit(bits, BIT_OWNER_GLOSS)
    if owner_move:
        bits = _set_bit(bits, BIT_OWNER_MOVE)
    if nxt is not None and _has_support(next_text, next_cues):
        bits = _set_bit(bits, BIT_NEXT_SUPPORT)
    if nxt is not None and _has_agree(next_text, next_cues):
        bits = _set_bit(bits, BIT_NEXT_AGREE)
    closer = nxt is not None and (
        bool(_CLOSE.search(next_text.strip())) or (nxt.sticker and not nxt.own.strip())
    )
    if closer:
        bits = _set_bit(bits, BIT_NEXT_CLOSE)
    if nxt is None:
        bits = _set_bit(bits, BIT_NEXT_MISSING)
    if target.sticker and not _tokens(target.own):
        bits = _set_bit(bits, BIT_STICKER_ONLY)
    if (
        target.sticker
        and previous is not None
        and previous.sender_id == target.sender_id
        and previous.own.strip()
        and (target.sent_at - previous.sent_at) <= timedelta(seconds=60)
    ):
        bits = _set_bit(bits, BIT_TEXT_THEN_STICKER)
    if (
        target.sticker
        and nxt is not None
        and nxt.own.strip()
        and nxt.reply_to_external_id == target.external_id
    ):
        bits = _set_bit(bits, BIT_REPLY_TO_STICKER)
    return bits


def populate_reaction_grounding_bits(
    session: Session, corpus_id: str, snapshot_id: str
) -> int:
    """Write frozen bits 0..15 and half-year ``time_slice`` on snapshot reaction events."""
    _require_snapshot(session, corpus_id, snapshot_id)
    events = list(
        session.scalars(
            select(SnapshotReactionEvent).where(
                SnapshotReactionEvent.corpus_id == corpus_id,
                SnapshotReactionEvent.snapshot_id == snapshot_id,
            )
        )
    )
    if not events:
        sync_reaction_events(session, snapshot_id)
        events = list(
            session.scalars(
                select(SnapshotReactionEvent).where(
                    SnapshotReactionEvent.corpus_id == corpus_id,
                    SnapshotReactionEvent.snapshot_id == snapshot_id,
                )
            )
        )
    messages = _load_messages(session, corpus_id, snapshot_id)
    facts = _facts(session, corpus_id, snapshot_id)
    _talk_of, _day_of, next_of = _talks_and_days(messages, facts)
    community, personal = _active_glosses(session, corpus_id)
    census_key, census_stance = _census_bits(session, corpus_id, snapshot_id)
    owner = _owner_moves(session, corpus_id, snapshot_id)
    reactors = list(
        session.scalars(
            select(SnapshotMessageReactor).where(
                SnapshotMessageReactor.corpus_id == corpus_id,
                SnapshotMessageReactor.snapshot_id == snapshot_id,
            )
        )
    )
    named_by_event: dict[tuple[str, str], list[SnapshotMessageReactor]] = defaultdict(list)
    for row in reactors:
        named_by_event[(row.message_id, row.reaction_key)].append(row)
    ordered = sorted(messages.values(), key=lambda item: (item.sent_at, item.message_id))
    previous_of: dict[str, _Msg] = {}
    last_in_conv: dict[str, _Msg] = {}
    for item in ordered:
        prev = last_in_conv.get(item.conversation_id)
        if prev is not None:
            previous_of[item.message_id] = prev
        last_in_conv[item.conversation_id] = item
    updated = 0
    for event in events:
        target = messages.get(event.message_id)
        if target is None:
            continue
        nxt = _next_message(messages, next_of, event.message_id)
        named = named_by_event.get((event.message_id, event.reaction_key), [])
        owner_move = any(
            (event.message_id, event.reaction_key, row.reactor_external_id) in owner
            or (
                row.participant_id is not None
                and (event.message_id, event.reaction_key, row.participant_id) in owner
            )
            for row in named
        )
        personal_hit = next(
            (
                personal[(event.reaction_key, row.participant_id)]
                for row in named
                if row.participant_id and (event.reaction_key, row.participant_id) in personal
            ),
            None,
        )
        bits = compute_grounding_bits(
            target=target,
            nxt=nxt,
            previous=previous_of.get(event.message_id),
            facts=facts,
            community_gloss=community.get(event.reaction_key),
            personal_gloss=personal_hit,
            owner_move=owner_move,
            census_key=event.message_id in census_key,
            census_stance=event.message_id in census_stance,
        )
        session.execute(
            update(SnapshotReactionEvent)
            .where(
                SnapshotReactionEvent.snapshot_id == snapshot_id,
                SnapshotReactionEvent.message_id == event.message_id,
                SnapshotReactionEvent.reaction_key == event.reaction_key,
                SnapshotReactionEvent.corpus_id == corpus_id,
            )
            .values(grounding_bits=bits, time_slice=half_year_slice(target.sent_at))
        )
        updated += 1
    session.flush()
    return updated


def _gloss_move(gloss: str) -> str | None:
    text = gloss.strip().casefold()
    if text in MOVE_INDEX:
        return text
    for move in MOVES:
        if move in text:
            return move
    return None


def assign_reaction_move(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    message_id: str,
    reaction_key: str,
    reactor_external_id: str,
    participant_id: str | None = None,
    grounding_bits: int | None = None,
) -> str:
    """Assign exactly one move with the frozen six-step precedence."""
    _require_snapshot(session, corpus_id, snapshot_id)
    owner = _owner_moves(session, corpus_id, snapshot_id)
    reading = owner.get((message_id, reaction_key, reactor_external_id))
    if reading is None and participant_id:
        reading = owner.get((message_id, reaction_key, participant_id))
    if reading is not None:
        return reading
    community, personal = _active_glosses(session, corpus_id)
    if participant_id:
        personal_row = personal.get((reaction_key, participant_id))
        if personal_row is not None:
            if personal_row.ironic_flag:
                return "ironize"
            mapped = _gloss_move(personal_row.gloss)
            if mapped is not None:
                return mapped
    community_row = community.get(reaction_key)
    if community_row is not None and community_row.ironic_flag:
        return "ironize"
    bits = grounding_bits
    if bits is None:
        event = session.get(
            SnapshotReactionEvent,
            {
                "snapshot_id": snapshot_id,
                "message_id": message_id,
                "reaction_key": reaction_key,
            },
        )
        bits = (
            0
            if event is None or event.corpus_id != corpus_id
            else int(event.grounding_bits)
        )
    return _move_from_text_bits(session, corpus_id, snapshot_id, message_id, bits)


def _next_turn_text(
    session: Session, corpus_id: str, snapshot_id: str, message_id: str
) -> tuple[str, int | None]:
    messages = _load_messages(session, corpus_id, snapshot_id)
    facts = _facts(session, corpus_id, snapshot_id)
    _talk_of, _day_of, next_of = _talks_and_days(messages, facts)
    nxt = _next_message(messages, next_of, message_id)
    if nxt is None:
        return "", None
    fact = facts.get(nxt.message_id)
    return nxt.own, None if fact is None else fact.cues


def _move_from_bits(bits: int, next_text: str, next_cues: int | None) -> str:
    # Bits 4–5 are ignored here on purpose (DEF-11, REJ-03).
    if _bit(bits, BIT_NEXT_LAUGH):
        return "laugh_along"
    if _bit(bits, BIT_SELF_REPLY) and _has_laugh(next_text, next_cues):
        return "laugh_along"
    if _bit(bits, BIT_NEXT_SUPPORT):
        return "support"
    if _bit(bits, BIT_NEXT_AGREE):
        return "agree"
    if _bit(bits, BIT_NEXT_CLOSE):
        return "close"
    if _bit(bits, BIT_NEXT_ECHO):
        return "affiliate"
    if (
        _bit(bits, BIT_SELF_REPLY)
        and _is_short_ack(next_text)
        and not _has_sharp(next_text, next_cues)
        and not _has_laugh(next_text, next_cues)
        and not _bit(bits, BIT_NEXT_SHARP)
        and not _bit(bits, BIT_NEXT_LAUGH)
    ):
        return "backchannel"
    return "unclear"


def _move_from_text_bits(
    session: Session, corpus_id: str, snapshot_id: str, message_id: str, bits: int
) -> str:
    next_text, next_cues = ("", None)
    if _bit(bits, BIT_SELF_REPLY):
        next_text, next_cues = _next_turn_text(session, corpus_id, snapshot_id, message_id)
    return _move_from_bits(bits, next_text, next_cues)


def _assign_move_loaded(
    *,
    message_id: str,
    reaction_key: str,
    reactor_external_id: str,
    participant_id: str | None,
    grounding_bits: int,
    owner: Mapping[tuple[str, str, str], str],
    community: Mapping[str, ReactionGlossEntry],
    personal: Mapping[tuple[str, str], ReactionGlossEntry],
    messages: Mapping[str, _Msg],
    facts: Mapping[str, SnapshotToneFact],
    next_of: Mapping[str, str | None],
) -> str:
    reading = owner.get((message_id, reaction_key, reactor_external_id))
    if reading is None and participant_id:
        reading = owner.get((message_id, reaction_key, participant_id))
    if reading is not None:
        return reading
    if participant_id:
        personal_row = personal.get((reaction_key, participant_id))
        if personal_row is not None:
            if personal_row.ironic_flag:
                return "ironize"
            mapped = _gloss_move(personal_row.gloss)
            if mapped is not None:
                return mapped
    community_row = community.get(reaction_key)
    if community_row is not None and community_row.ironic_flag:
        return "ironize"
    next_text, next_cues = ("", None)
    if _bit(grounding_bits, BIT_SELF_REPLY):
        nxt = _next_message(messages, next_of, message_id)
        if nxt is not None:
            next_text = nxt.own
            fact = facts.get(nxt.message_id)
            next_cues = None if fact is None else fact.cues
    return _move_from_bits(grounding_bits, next_text, next_cues)


def _level0() -> list[float]:
    return [alpha / ALPHA_SUM for alpha in ALPHA_0]


def _posterior(counts: Sequence[int]) -> list[float]:
    total = sum(counts)
    denom = ALPHA_SUM + total
    return [(ALPHA_0[i] + counts[i]) / denom for i in range(8)]


def _dm_loglik(counts: Sequence[int], alpha: Sequence[float]) -> float:
    n = sum(counts)
    a0 = sum(alpha)
    value = math.lgamma(a0) - math.lgamma(a0 + n)
    for count, weight in zip(counts, alpha, strict=True):
        value += math.lgamma(count + weight) - math.lgamma(weight)
    return value


def _choose_kappa(
    people_counts: Sequence[Sequence[int]], community_pi: Sequence[float]
) -> int:
    best_kappa = KAPPA_GRID[0]
    best_score = float("-inf")
    for kappa in KAPPA_GRID:
        alpha = [kappa * share for share in community_pi]
        score = sum(_dm_loglik(counts, alpha) for counts in people_counts if sum(counts))
        if score > best_score:
            best_score = score
            best_kappa = kappa
    return best_kappa


def _shrink(counts: Sequence[int], prior: Sequence[float], kappa: int) -> list[float]:
    total = sum(counts)
    denom = total + kappa
    return [(counts[i] + kappa * prior[i]) / denom for i in range(8)]


def _phi(bits: int) -> tuple[int, int, int, int, int, int]:
    return (
        int(_bit(bits, BIT_NEXT_LAUGH)),
        int(_bit(bits, BIT_NEXT_ECHO)),
        int(_bit(bits, BIT_NEXT_SHARP)),
        int(_bit(bits, BIT_SELF_REPLY)),
        int(_bit(bits, BIT_QUOTATION)),
        int(_bit(bits, BIT_NEXT_MISSING)),
    )


def _likelihood(bits: int) -> list[float]:
    phi = _phi(bits)
    scores = []
    for move in MOVES:
        weight = _L3_INTERCEPT[move] + sum(
            coeff * flag for coeff, flag in zip(_L3_WEIGHTS[move], phi, strict=True)
        )
        scores.append(math.exp(weight))
    total = sum(scores)
    return [score / total for score in scores]


def _level3(prior: Sequence[float], bits: int) -> list[float]:
    like = _likelihood(bits)
    raw = [prior[i] * like[i] for i in range(8)]
    total = sum(raw) or 1.0
    return [value / total for value in raw]


def _project(pi: Sequence[float]) -> tuple[float, float, float]:
    p_warm = sum(pi[MOVE_INDEX[move]] for move in _WARM_MOVES)
    p_iron = sum(pi[MOVE_INDEX[move]] for move in _IRON_MOVES)
    p_adv = sum(pi[MOVE_INDEX[move]] for move in _ADV_MOVES)
    return p_warm, p_iron, p_adv


@dataclass(slots=True)
class _NamedEvent:
    message_id: str
    reaction_key: str
    reactor_external_id: str
    participant_id: str | None
    author_id: str | None
    bits: int
    time_slice: str
    talk_id: str
    activity_day: int
    move: str
    names_listed: int
    names_total: int


def _named_events(
    session: Session, corpus_id: str, snapshot_id: str
) -> tuple[list[_NamedEvent], dict[str, _Msg]]:
    messages = _load_messages(session, corpus_id, snapshot_id)
    facts = _facts(session, corpus_id, snapshot_id)
    talk_of, day_of, next_of = _talks_and_days(messages, facts)
    events = {
        (row.message_id, row.reaction_key): row
        for row in session.scalars(
            select(SnapshotReactionEvent).where(
                SnapshotReactionEvent.corpus_id == corpus_id,
                SnapshotReactionEvent.snapshot_id == snapshot_id,
            )
        )
    }
    owner = _owner_moves(session, corpus_id, snapshot_id)
    community, personal = _active_glosses(session, corpus_id)
    named: list[_NamedEvent] = []
    for row in session.scalars(
        select(SnapshotMessageReactor).where(
            SnapshotMessageReactor.corpus_id == corpus_id,
            SnapshotMessageReactor.snapshot_id == snapshot_id,
        )
    ):
        target = messages.get(row.message_id)
        event = events.get((row.message_id, row.reaction_key))
        bits = int(event.grounding_bits) if event is not None else 0
        slice_name = (
            event.time_slice
            if event is not None and event.time_slice != "all"
            else half_year_slice(target.sent_at)
            if target is not None
            else "all"
        )
        move = _assign_move_loaded(
            message_id=row.message_id,
            reaction_key=row.reaction_key,
            reactor_external_id=row.reactor_external_id,
            participant_id=row.participant_id,
            grounding_bits=bits,
            owner=owner,
            community=community,
            personal=personal,
            messages=messages,
            facts=facts,
            next_of=next_of,
        )
        named.append(
            _NamedEvent(
                message_id=row.message_id,
                reaction_key=row.reaction_key,
                reactor_external_id=row.reactor_external_id,
                participant_id=row.participant_id,
                author_id=target.sender_id if target is not None else None,
                bits=bits,
                time_slice=slice_name,
                talk_id=talk_of.get(row.message_id, row.message_id),
                activity_day=day_of.get(row.message_id, 0),
                move=move,
                names_listed=row.names_listed,
                names_total=row.names_total,
            )
        )
    return named, messages


def _count_moves(events: Iterable[_NamedEvent]) -> list[int]:
    counts = [0] * 8
    for event in events:
        counts[MOVE_INDEX[event.move]] += 1
    return counts


def _manski_bounds(counts: Sequence[int], unnamed: int) -> dict[str, dict[str, float]]:
    named_n = sum(counts)
    total = named_n + max(unnamed, 0)
    bounds: dict[str, dict[str, float]] = {}
    for index, move in enumerate(MOVES):
        if total <= 0:
            bounds[move] = {"lower": 0.0, "upper": 1.0}
            continue
        bounds[move] = {
            "lower": counts[index] / total,
            "upper": (counts[index] + max(unnamed, 0)) / total,
        }
    return bounds


def _community_state(
    named: Sequence[_NamedEvent], reaction_key: str, time_slice: str | None
) -> tuple[int, list[float], list[int], str | None, str]:
    resolved = [
        event
        for event in named
        if event.reaction_key == reaction_key and event.participant_id is not None
    ]
    usable = [event for event in resolved if event.move != "unclear"]
    if time_slice:
        sliced = [event for event in usable if event.time_slice == time_slice]
        if len(sliced) >= COMMUNITY_NAMED_FLOOR:
            counts = _count_moves(
                event
                for event in resolved
                if event.time_slice == time_slice
            )
            return 1, _posterior(counts), counts, None, time_slice
    if len(usable) < COMMUNITY_NAMED_FLOOR:
        counts = _count_moves(resolved)
        return 0, _level0(), counts, "мало данных сообщества", "all"
    counts = _count_moves(resolved)
    return 1, _posterior(counts), counts, None, "all"


def community_reaction_cards(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    reaction_key: str | None = None,
    time_slice: str | None = None,
) -> dict[str, Any]:
    """Community Level 0/1 cards. Always reports named/total. Never ranks people."""
    _require_snapshot(session, corpus_id, snapshot_id)
    named, _messages = _named_events(session, corpus_id, snapshot_id)
    coverage = reaction_names(session, snapshot_id)
    keys = sorted({event.reaction_key for event in named})
    if reaction_key is not None:
        keys = [reaction_key] if reaction_key in keys or reaction_key else keys
        if reaction_key not in {event.reaction_key for event in named}:
            observations = session.scalars(
                select(SnapshotMessageObservation)
                .join(
                    CorpusSnapshot,
                    CorpusSnapshot.id == SnapshotMessageObservation.snapshot_id,
                )
                .where(
                    SnapshotMessageObservation.snapshot_id == snapshot_id,
                    CorpusSnapshot.corpus_id == corpus_id,
                )
            )
            present = any(
                isinstance(item, dict) and item.get("emoji") == reaction_key
                for row in observations
                for item in (row.reactions or [])
            )
            if present:
                keys = [reaction_key]
    missing_kind = 0
    for row in session.scalars(
        select(SnapshotMessageObservation)
        .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageObservation.snapshot_id)
        .where(
            SnapshotMessageObservation.snapshot_id == snapshot_id,
            CorpusSnapshot.corpus_id == corpus_id,
        )
    ):
        for item in row.reactions or []:
            if isinstance(item, dict) and item.get("kind_missing"):
                missing_kind += int(item.get("count") or 0)
    cards = []
    for key in keys:
        level, pi, counts, note, used_slice = _community_state(named, key, time_slice)
        key_named = sum(
            1
            for event in named
            if event.reaction_key == key and event.participant_id is not None
        )
        key_total = 0
        unnamed = 0
        for event_row in session.scalars(
            select(SnapshotReactionEvent).where(
                SnapshotReactionEvent.corpus_id == corpus_id,
                SnapshotReactionEvent.snapshot_id == snapshot_id,
                SnapshotReactionEvent.reaction_key == key,
            )
        ):
            key_total += event_row.names_total
            unnamed += max(0, event_row.names_total - event_row.names_listed)
        cards.append(
            {
                "reaction_key": key,
                "level": level,
                "posterior": {MOVES[i]: pi[i] for i in range(8)},
                "named_counts": {MOVES[i]: counts[i] for i in range(8)},
                "named": key_named,
                "total": key_total,
                "unnamed": unnamed,
                "manski": _manski_bounds(counts, unnamed),
                "time_slice": used_slice,
                "note": note,
                "coverage": f"Telegram назвал {key_named} из {key_total} реакций",
            }
        )
    cards.sort(key=lambda card: (-int(card["named"]), str(card["reaction_key"])))
    return {
        "level": 0 if all(card["level"] == 0 for card in cards) or not cards else 1,
        "cards": cards,
        "named": coverage["named"],
        "total": coverage["total"],
        "coverage": f"Telegram назвал {coverage['named']} из {coverage['total']} реакций",
        "kind_missing": missing_kind,
        "seam": SEAM_VERSION,
    }


def _person_minima(events: Sequence[_NamedEvent]) -> tuple[int, int, int]:
    named = [event for event in events if event.participant_id is not None]
    talks = {event.talk_id for event in named}
    days = {event.activity_day for event in named}
    return len(named), len(talks), len(days)


def _day_split_personal(
    events: Sequence[_NamedEvent], community_pi: Sequence[float], seed: bytes
) -> bool:
    days = sorted({event.activity_day for event in events})
    if len(days) < 2:
        return False
    shuffled = permute_days(days, seed)
    cut = max(1, len(shuffled) // 2)
    first = set(shuffled[:cut])
    train = [event for event in events if event.activity_day in first]
    test = [event for event in events if event.activity_day not in first]
    if not train or not test:
        return False
    train_counts = _count_moves(train)
    person_pi = _shrink(train_counts, community_pi, 10)
    community_score = 0.0
    person_score = 0.0
    for event in test:
        index = MOVE_INDEX[event.move]
        community_score += math.log(max(community_pi[index], 1e-12))
        person_score += math.log(max(person_pi[index], 1e-12))
    return person_score > community_score


def _person_reactions_from_named(
    named: Sequence[_NamedEvent],
    coverage: Mapping[str, int],
    corpus_id: str,
    snapshot_id: str,
    participant_id: str,
) -> dict[str, Any]:
    mine = [event for event in named if event.participant_id == participant_id]
    if coverage["named"] == 0:
        return {"reason": "names_missing", "items": []}
    uses, talks, days = _person_minima(mine)
    if uses < PERSON_NAMED_FLOOR or talks < PERSON_TALK_FLOOR or days < PERSON_DAY_FLOOR:
        return {"reason": "too_few_uses", "items": []}
    keys = sorted({event.reaction_key for event in mine})
    items = []
    visible = False
    for key in keys:
        level, community_pi, _counts, note, used_slice = _community_state(named, key, None)
        person_events = [event for event in mine if event.reaction_key == key]
        people_counts = []
        by_person: dict[str, list[_NamedEvent]] = defaultdict(list)
        for event in named:
            if event.reaction_key == key and event.participant_id is not None:
                by_person[event.participant_id].append(event)
        for group in by_person.values():
            people_counts.append(_count_moves(group))
        kappa = _choose_kappa(people_counts, community_pi if level else _level0())
        prior = community_pi if level else _level0()
        counts = _count_moves(person_events)
        pi = _shrink(counts, prior, kappa)
        seed = hashlib.sha256(f"{corpus_id}:{snapshot_id}:{participant_id}:{key}".encode()).digest()
        personal = (
            _day_split_personal(person_events, prior, seed) if len(person_events) >= 2 else False
        )
        owner_iron = [
            event
            for event in person_events
            if _bit(event.bits, BIT_OWNER_MOVE) and event.move == "ironize"
        ]
        owner_reads = [event for event in person_events if _bit(event.bits, BIT_OWNER_MOVE)]
        if owner_reads and (len(owner_iron) / len(owner_reads)) > 0.25:
            personal = True
        if personal:
            visible = True
        live = [MOVES[i] for i, value in enumerate(pi) if value >= 0.08]
        if owner_reads and (len(owner_iron) / len(owner_reads)) > 0.25 and "ironize" not in live:
            live.append("ironize")
        items.append(
            {
                "reaction_key": key,
                "level": 2 if personal and level >= 0 else 1,
                "posterior": {MOVES[i]: pi[i] for i in range(8)},
                "named_counts": {MOVES[i]: counts[i] for i in range(8)},
                "kappa": kappa,
                "uses": len(person_events),
                "talks": len({event.talk_id for event in person_events}),
                "days": len({event.activity_day for event in person_events}),
                "live_moves": live,
                "time_slice": used_slice,
                "note": None if personal else "личных различий не видно",
                "community_note": note,
            }
        )
    if not visible:
        return {"reason": "no_difference_visible", "items": []}
    return {
        "reason": None,
        "items": items,
        "named": coverage["named"],
        "total": coverage["total"],
        "coverage": f"Telegram назвал {coverage['named']} из {coverage['total']} реакций",
        "seam": SEAM_VERSION,
    }


def person_reactions(
    session: Session, corpus_id: str, snapshot_id: str, participant_id: str
) -> dict[str, Any]:
    """Level-2/3 person statements, or a frozen refusal reason."""
    _require_snapshot(session, corpus_id, snapshot_id)
    _require_participant(session, corpus_id, participant_id)
    if _profile_off(session, corpus_id, participant_id):
        return {"reason": "profile_off", "items": []}
    named, _messages = _named_events(session, corpus_id, snapshot_id)
    coverage = reaction_names(session, snapshot_id)
    return _person_reactions_from_named(
        named, coverage, corpus_id, snapshot_id, participant_id
    )


_PROFILE_OFF_PAIR = {
    "level": 0,
    "p_warm": 0.0,
    "p_iron": 0.0,
    "p_adv": 0.0,
    "n_named": 0,
    "state": "profile_off",
}


@dataclass(slots=True)
class ReactionPairContext:
    """Request-scoped named-event index for in-memory ``pair_semantics`` scoring."""

    corpus_id: str
    snapshot_id: str
    participant_ids: frozenset[str]
    profile_off_ids: frozenset[str]
    hidden_ids: frozenset[str]
    named: list[_NamedEvent]
    messages: dict[str, _Msg]
    coverage: dict[str, int]
    pair_named: dict[tuple[str, str], list[_NamedEvent]]
    reactor_events: dict[str, list[_NamedEvent]]


def build_reaction_pair_context(
    session: Session, corpus_id: str, snapshot_id: str
) -> ReactionPairContext:
    """Load ownership, hide-sets, and named reaction events once per snapshot."""
    _require_snapshot(session, corpus_id, snapshot_id)
    participant_ids = frozenset(_participant_ids(session, corpus_id))
    profile_off_ids = frozenset(_profile_off_ids(session, corpus_id))
    hidden_ids = frozenset(profile_off_ids | _reserved_ids(session, corpus_id, snapshot_id))
    named, messages = _named_events(session, corpus_id, snapshot_id)
    coverage = reaction_names(session, snapshot_id)
    pair_named: dict[tuple[str, str], list[_NamedEvent]] = defaultdict(list)
    reactor_events: dict[str, list[_NamedEvent]] = defaultdict(list)
    for event in named:
        if event.participant_id is None:
            continue
        reactor_events[event.participant_id].append(event)
        if event.author_id is None:
            continue
        pair_named[(event.participant_id, event.author_id)].append(event)
    return ReactionPairContext(
        corpus_id=corpus_id,
        snapshot_id=snapshot_id,
        participant_ids=participant_ids,
        profile_off_ids=profile_off_ids,
        hidden_ids=hidden_ids,
        named=named,
        messages=messages,
        coverage=dict(coverage),
        pair_named=dict(pair_named),
        reactor_events=dict(reactor_events),
    )


def _score_pair_semantics(
    *,
    named: Sequence[_NamedEvent],
    messages: Mapping[str, _Msg],
    coverage: Mapping[str, int],
    corpus_id: str,
    snapshot_id: str,
    reactor_id: str,
    author_id: str,
    dyad: Sequence[_NamedEvent] | None = None,
    reactor_events: Sequence[_NamedEvent] | None = None,
) -> dict[str, Any]:
    if dyad is None:
        dyad = [
            event
            for event in named
            if event.participant_id == reactor_id and event.author_id == author_id
        ]
    n_named = len(dyad)
    if reactor_events is None:
        reactor_events = [event for event in named if event.participant_id == reactor_id]
    uses, talks, days = _person_minima(reactor_events)
    author_resolved = (
        all(
            messages.get(event.message_id) is not None
            and messages[event.message_id].sender_id == author_id
            for event in dyad
        )
        if dyad
        else False
    )
    person_ready = (
        uses >= PERSON_NAMED_FLOOR
        and talks >= PERSON_TALK_FLOOR
        and days >= PERSON_DAY_FLOOR
    )
    if n_named >= DYAD_NAMED_FLOOR and author_resolved and person_ready:
        acc = [0.0] * 8
        for event in dyad:
            _level, community_pi, _counts, _note, _slice = _community_state(
                named, event.reaction_key, event.time_slice
            )
            person_counts = _count_moves(
                item
                for item in reactor_events
                if item.reaction_key == event.reaction_key
            )
            people_counts = []
            by_person: dict[str, list[_NamedEvent]] = defaultdict(list)
            for item in named:
                if item.reaction_key == event.reaction_key and item.participant_id is not None:
                    by_person[item.participant_id].append(item)
            for group in by_person.values():
                people_counts.append(_count_moves(group))
            prior_base = community_pi if _level else _level0()
            kappa = _choose_kappa(people_counts, prior_base)
            prior = _shrink(person_counts, prior_base, kappa)
            mixed = _level3(prior, event.bits)
            for index in range(8):
                acc[index] += mixed[index]
        pi = [value / n_named for value in acc]
        p_warm, p_iron, p_adv = _project(pi)
        return {
            "level": 3,
            "p_warm": p_warm,
            "p_iron": p_iron,
            "p_adv": p_adv,
            "n_named": n_named,
            "state": "dyad",
        }
    if person_ready:
        card = _person_reactions_from_named(
            named, coverage, corpus_id, snapshot_id, reactor_id
        )
        if card.get("reason") is None and card.get("items"):
            dyad_keys = {event.reaction_key for event in dyad}
            item = next(
                (
                    row
                    for row in card["items"]
                    if not dyad_keys or row["reaction_key"] in dyad_keys
                ),
                card["items"][0],
            )
            pi_map = item["posterior"]
            pi = [float(pi_map[move]) for move in MOVES]
            p_warm, p_iron, p_adv = _project(pi)
            return {
                "level": 2,
                "p_warm": p_warm,
                "p_iron": p_iron,
                "p_adv": p_adv,
                "n_named": n_named,
                "state": "person",
            }
    keys = [event.reaction_key for event in dyad] or [
        event.reaction_key for event in reactor_events
    ]
    key = keys[0] if keys else None
    if key is None:
        pi = _level0()
        level = 0
        state = "prior"
    else:
        level, pi, _counts, _note, _slice = _community_state(named, key, None)
        state = "community" if level else "prior"
    p_warm, p_iron, p_adv = _project(pi)
    return {
        "level": level,
        "p_warm": p_warm,
        "p_iron": p_iron,
        "p_adv": p_adv,
        "n_named": n_named,
        "state": state,
    }


def pair_semantics(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    reactor_id: str,
    author_id: str,
    *,
    context: ReactionPairContext | None = None,
) -> dict[str, Any]:
    """Dyadic reaction semantics with pooling back to Level 2/1/0."""
    if context is not None:
        if context.corpus_id != corpus_id or context.snapshot_id != snapshot_id:
            raise ValueError("snapshot not found")
        if (
            reactor_id not in context.participant_ids
            or author_id not in context.participant_ids
        ):
            raise ValueError("participant not found")
        if reactor_id in context.profile_off_ids or author_id in context.profile_off_ids:
            return dict(_PROFILE_OFF_PAIR)
        return _score_pair_semantics(
            named=context.named,
            messages=context.messages,
            coverage=context.coverage,
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            reactor_id=reactor_id,
            author_id=author_id,
            dyad=context.pair_named.get((reactor_id, author_id), ()),
            reactor_events=context.reactor_events.get(reactor_id, ()),
        )
    _require_snapshot(session, corpus_id, snapshot_id)
    _require_participant(session, corpus_id, reactor_id)
    _require_participant(session, corpus_id, author_id)
    if _profile_off(session, corpus_id, reactor_id) or _profile_off(
        session, corpus_id, author_id
    ):
        return dict(_PROFILE_OFF_PAIR)
    named, messages = _named_events(session, corpus_id, snapshot_id)
    coverage = reaction_names(session, snapshot_id)
    return _score_pair_semantics(
        named=named,
        messages=messages,
        coverage=coverage,
        corpus_id=corpus_id,
        snapshot_id=snapshot_id,
        reactor_id=reactor_id,
        author_id=author_id,
    )


def pair_semantics_batch(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    pairs: Sequence[tuple[str, str]] | None = None,
    *,
    context: ReactionPairContext | None = None,
) -> dict[tuple[str, str], dict[str, Any]]:
    """Score directed pairs from one request-scoped reaction context."""
    ctx = context or build_reaction_pair_context(session, corpus_id, snapshot_id)
    if pairs is None:
        people = sorted(ctx.participant_ids)
        pairs = [(src, dst) for src in people for dst in people if src != dst]
    return {
        (src, dst): pair_semantics(
            session, corpus_id, snapshot_id, src, dst, context=ctx
        )
        for src, dst in pairs
    }


def _validate_evidence(evidence: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if not evidence:
        raise ValueError("evidence required")
    if len(evidence) > MAX_GLOSS_EVIDENCE:
        raise ValueError("at most 10 evidence spans")
    cleaned: list[dict[str, Any]] = []
    for span in evidence:
        message_id = span.get("message_id")
        revision_id = span.get("revision_id")
        start = span.get("start_codepoint")
        end = span.get("end_codepoint")
        if not isinstance(message_id, str) or not isinstance(revision_id, str):
            raise ValueError("evidence span needs message_id and revision_id")
        if type(start) is not int or type(end) is not int or start < 0 or end <= start:
            raise ValueError("evidence span needs a half-open codepoint range")
        cleaned.append(
            {
                "message_id": message_id,
                "revision_id": revision_id,
                "start_codepoint": start,
                "end_codepoint": end,
            }
        )
    return cleaned


def _validate_sign_key(sign_key: str) -> str:
    key = sign_key.strip()
    if not key or len(key) > 120:
        raise ValueError("invalid reaction key")
    return key


def create_reaction_gloss(
    session: Session,
    corpus_id: str,
    *,
    sign_key: str,
    gloss: str,
    evidence: Sequence[Mapping[str, Any]],
    participant_id: str | None = None,
    ironic_flag: bool = False,
    valid_from: datetime | None = None,
    valid_to: datetime | None = None,
) -> ReactionGlossEntry:
    if session.get(Corpus, corpus_id) is None:
        raise ValueError("corpus not found")
    if participant_id is not None:
        _require_participant(session, corpus_id, participant_id)
    key = _validate_sign_key(sign_key)
    spans = _validate_evidence(evidence)
    if not _evidence_belongs(session, corpus_id, spans):
        raise ValueError("evidence span is outside the corpus")
    existing = session.scalar(
        select(ReactionGlossEntry).where(
            ReactionGlossEntry.corpus_id == corpus_id,
            ReactionGlossEntry.sign_key == key,
            ReactionGlossEntry.status == "active",
            ReactionGlossEntry.participant_id.is_(None)
            if participant_id is None
            else ReactionGlossEntry.participant_id == participant_id,
        )
    )
    if existing is not None:
        return supersede_reaction_gloss(
            session,
            corpus_id,
            existing.id,
            gloss=gloss,
            evidence=spans,
            ironic_flag=ironic_flag,
            valid_from=valid_from,
            valid_to=valid_to,
        )
    row = ReactionGlossEntry(
        id=str(uuid4()),
        corpus_id=corpus_id,
        sign_key=key,
        gloss=gloss,
        valid_from=valid_from,
        valid_to=valid_to,
        participant_id=participant_id,
        ironic_flag=ironic_flag,
        evidence=spans,
        supersedes_id=None,
        status="active",
    )
    session.add(row)
    session.flush()
    return row


def supersede_reaction_gloss(
    session: Session,
    corpus_id: str,
    gloss_id: str,
    *,
    gloss: str,
    evidence: Sequence[Mapping[str, Any]],
    ironic_flag: bool | None = None,
    valid_from: datetime | None = None,
    valid_to: datetime | None = None,
) -> ReactionGlossEntry:
    current = session.get(ReactionGlossEntry, gloss_id)
    if current is None or current.corpus_id != corpus_id:
        raise ValueError("gloss not found")
    spans = _validate_evidence(evidence)
    if not _evidence_belongs(session, corpus_id, spans):
        raise ValueError("evidence span is outside the corpus")
    current.status = "superseded"
    session.flush()
    row = ReactionGlossEntry(
        id=str(uuid4()),
        corpus_id=corpus_id,
        sign_key=current.sign_key,
        gloss=gloss,
        valid_from=valid_from if valid_from is not None else current.valid_from,
        valid_to=valid_to if valid_to is not None else current.valid_to,
        participant_id=current.participant_id,
        ironic_flag=current.ironic_flag if ironic_flag is None else ironic_flag,
        evidence=spans,
        supersedes_id=current.id,
        status="active",
    )
    session.add(row)
    session.flush()
    return row


from .cascades import cascades as cascades  # noqa: E402,F401  frozen @0.3.0 seam
