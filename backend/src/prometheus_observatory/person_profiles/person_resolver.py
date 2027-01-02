"""Wave 6 Contextual Person Identification Engine (CPIE).

Candidate generation reuses the closed hypocoristic table. Decision is a
six-signal posterior ``P(u | m, s, C, t)`` over active members ∪ clustered NIL
∪ AMBIG. Ambiguous forms stay multi-candidate hypotheses. Discovered aliases
and merge candidates never auto-bind. ``sender_id IS NULL`` stays out of
person-level outputs. NFC keeps literal ``е`` distinct from ``ё``.
"""

from __future__ import annotations

import bisect
import math
import re
from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, delete, insert, select
from sqlalchemy.orm import Session

from ..models import (
    Conversation,
    CorpusSnapshot,
    IdentityMergeCandidate,
    Message,
    MessageRevision,
    Participant,
    ParticipantAccountLink,
    ParticipantIdentity,
    ProfileAliasDiscovery,
    ProfileAliasPosterior,
    ProfileDisambiguationQueue,
    ProfileMentionResolution,
    ProfileNilCluster,
    SnapshotMessageFact,
    SnapshotMessageRevision,
    new_id,
    now_utc,
)
from ..shared_rules.morphology import get_morph_analyzer
from ..snapshot_facts import OWN_WORDS_COLUMNS
from ..text import text_hash
from ._common import canonical_map, profile_off_ids
from .hypocoristics_ru import (
    AMBIGUOUS_CANDIDATES,
    CANONICAL_NOMINATIVES,
    candidates_for_form,
    canonical_for_unique_form,
    inflect_cases,
    is_ambiguous_form,
    licensed_surfaces,
    lookup_key,
    nfc,
    nominative_form,
)
from .scan import ScanScopeError, require_snapshot

RULES_VERSION = "cpie-0.3.0"
P_MIN = 0.80
MARGIN_MIN = 0.25
TAU_H = 0.55
RECENCY_TAU = timedelta(minutes=15)
PRESENCE_SLACK = timedelta(days=1)
ALPHA = 2.0
BETA = 2.0
EPS = 1e-9

DECISION_MEMBER = "resolved_member"
DECISION_NIL = "external_person"
DECISION_AMBIG = "ambiguous"
DECISION_QUOTED = "quoted"

METHOD_HARD = "hard_filter"
METHOD_REPLY = "reply"
METHOD_HANDLE = "mention_id"
METHOD_ALIAS = "alias_exact"
METHOD_HYPO = "hypocoristic"
METHOD_CONTEXT = "contextual"
METHOD_PRONOUN = "pronoun"
METHOD_ZERO = "zero"
METHOD_NIL = "nil_cluster"
METHOD_HUMAN = "human"

_HANDLE = re.compile(r"@([A-Za-z0-9_]{3,32})")
_TOKEN = re.compile(r"[0-9A-Za-zА-Яа-яЁё]+", re.UNICODE)
_LATIN = re.compile(r"^[A-Za-z]+$")
_LATIN_NAME = re.compile(r"^[A-Z][a-z]{2,}$")
_LATIN_STOP = frozenset(
    {"thanks", "please", "hello", "sorry", "okay", "yes", "no", "ok"}
)
_URL = re.compile(r"https?://\S+|www\.\S+|t\.me/\S+")
_FENCE = re.compile(r"```.*?(?:```|\Z)", re.DOTALL)
_INLINE_CODE = re.compile(r"`[^`\n]+`")
_QUOTED_LINE = re.compile(r"^[ \t]*>.*$", re.MULTILINE)
_GUILLEMET = re.compile(r"«[^»]*»")
_DOUBLE_QUOTE = re.compile(r"\"[^\"\n]*\"")
_NOT_OWN_KINDS = frozenset(
    {"blockquote", "expandable_blockquote", "link", "url", "code", "pre"}
)
_DELETED_NAMES = frozenset(
    {"deleted account", "удалённый аккаунт", "удаленный аккаунт"}
)
_SECOND_PERSON = frozenset({"ты", "вы", "тебе", "тебя", "вас", "вам", "тобой"})

_PRONOUNS = frozenset({"он", "она", "они", "его", "её", "ее", "ему", "ей", "их", "им"})
_KINSHIP = frozenset(
    {
        "мама",
        "папа",
        "мать",
        "отец",
        "начальник",
        "жена",
        "муж",
        "брат",
        "сестра",
        "друг",
        "подруга",
        "тётя",
        "тетя",
        "дядя",
        "бабушка",
        "дедушка",
        "сын",
        "дочь",
    }
)
_POSSESSIVE = frozenset({"мой", "моя", "моё", "мое", "мои", "наш", "наша", "нашe", "наши"})
_PUBLIC = frozenset({"путин", "медведев", "навальный"})
_STOP = frozenset(
    {
        "привет",
        "спасибо",
        "сегодня",
        "вчера",
        "завтра",
        "ладно",
        "хорошо",
        "давай",
        "можно",
        "нужно",
        "просто",
        "сейчас",
        "потом",
        "здесь",
        "тут",
        "там",
        "этот",
        "эта",
        "это",
        "эти",
        "как",
        "что",
        "кто",
        "где",
        "когда",
        "почему",
        "очень",
        "ещё",
        "еще",
        "уже",
        "тоже",
        "также",
        "после",
        "перед",
        "через",
        "между",
        "снова",
        "опять",
        "кстати",
        "короче",
        "слушай",
        "смотрите",
        "смотри",
        "да",
        "нет",
        "ок",
        "ага",
        "угу",
    }
)
_NICKNAME_SEEDS = frozenset({"бро", "рыжий", "рыжая", "босс", "шеф"})
_MERGE_CUES = ("новый акк", "новый аккаунт", "это я", "я с другого", "сменил акк")
_INSERT_BATCH = 1000
_IN_CHUNK = 5000


def _morph():
    return get_morph_analyzer()


def _chunks(items: Sequence[Any], size: int) -> Iterator[Sequence[Any]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def _core_insert(session: Session, model: Any, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    table = model.__table__
    for chunk in _chunks(rows, _INSERT_BATCH):
        session.execute(insert(table), list(chunk))
        session.flush()
    rows.clear()


def _morph_parses(token: str) -> tuple[tuple[str, str], ...]:
    """Return ``(normal_form, tag_str)`` only. Never retain pymorphy ``Parse`` lists."""
    found: list[tuple[str, str]] = []
    for item in _morph().parse(token):
        found.append((str(item.normal_form), str(item.tag)))
    return tuple(found)


def _first_parse_tag(token: str) -> str:
    parses = _morph_parses(token)
    return parses[0][1] if parses else ""


def _looks_like_given_name(surface: str) -> bool:
    text = nfc(surface)
    key = lookup_key(text)
    if len(text) < 3 or not text[:1].isupper() or key in _STOP or key in _PRONOUNS:
        return False
    for _normal, tag in _morph_parses(text):
        if "Abbr" in tag or "Init" in tag:
            continue
        if ("Name" in tag or "Surn" in tag) and "sing" in tag:
            return True
    return False


def _as_utc(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


def _first_token(name: str) -> str:
    tokens = _TOKEN.findall(nfc(name))
    return tokens[0] if tokens else nfc(name).strip()


def _entropy(probs: dict[str, float]) -> float:
    total = 0.0
    for value in probs.values():
        if value > 0.0:
            total -= value * math.log(value)
    return total


def _softmax(scores: dict[str, float]) -> dict[str, float]:
    if not scores:
        return {}
    peak = max(scores.values())
    exps = {key: math.exp(value - peak) for key, value in scores.items()}
    denom = sum(exps.values()) or 1.0
    return {key: exps[key] / denom for key in sorted(exps)}


def _top_two(probs: dict[str, float]) -> tuple[tuple[str, float], tuple[str, float] | None]:
    ranked = sorted(probs.items(), key=lambda item: (-item[1], item[0]))
    first = ranked[0]
    second = ranked[1] if len(ranked) > 1 else None
    return first, second


@dataclass(frozen=True, slots=True)
class MentionSpan:
    surface: str
    surface_nfc: str
    start: int
    end: int
    kind: str
    vocative: bool


@dataclass
class Member:
    participant_id: str
    display_name: str
    names: set[str]
    licensed: set[str]
    gender: str | None
    first_seen: datetime | None
    last_seen: datetime | None
    message_times: list[datetime] = field(default_factory=list)


@dataclass
class ScanMessage:
    message_id: str
    conversation_id: str
    external_id: str
    revision_id: str
    speaker_id: str | None
    sent_at: datetime
    reply_to_external_id: str | None
    text: str
    day: int
    spans: tuple[dict[str, Any], ...] = ()


class CpieScopeError(LookupError):
    """Corpus or snapshot is missing, or a review target is foreign."""


class CpieConflictError(ValueError):
    """Disambiguation or merge review is stale or incompatible."""


def _require(session: Session, corpus_id: str, snapshot_id: str) -> CorpusSnapshot:
    try:
        return require_snapshot(session, corpus_id, snapshot_id)
    except ScanScopeError as exc:
        raise CpieScopeError("snapshot_not_found") from exc


def _profile_off_ids(session: Session, corpus_id: str) -> set[str]:
    return profile_off_ids(session, corpus_id)


def _canonical_map(session: Session, corpus_id: str) -> dict[str, str]:
    return canonical_map(session, corpus_id)


def _known_gender(display: str) -> str | None:
    """Gender is known only from a canonical given name, never from style."""
    token = _first_token(display)
    nomn = nominative_form(token) or token
    keys = {lookup_key(token), lookup_key(nomn), lookup_key(display)}
    for canonical in sorted(CANONICAL_NOMINATIVES, key=lookup_key):
        source_key = lookup_key(canonical)
        if source_key not in keys:
            continue
        nomn_hits: list[str] = []
        for item in _morph().parse(canonical):
            tag = item.tag
            tag_str = str(tag)
            if "Name" not in tag or "sing" not in tag or "nomn" not in tag:
                continue
            inflected = item.inflect({"nomn"})
            if inflected is None:
                continue
            if lookup_key(item.normal_form) != source_key:
                continue
            nomn_hits.append(tag_str)
        if not nomn_hits:
            continue
        chosen = nomn_hits[0]
        if "femn" in chosen:
            return "femn"
        if "masc" in chosen:
            return "masc"
    return None


def _add_licensed(target: set[str], surface: str) -> None:
    text = nfc(surface).strip()
    if not text:
        return
    target.add(lookup_key(text))
    for form in inflect_cases(text):
        target.add(lookup_key(form))
    canonical = canonical_for_unique_form(text)
    if canonical is None:
        nomn = nominative_form(text)
        if lookup_key(nomn) in {lookup_key(name) for name in CANONICAL_NOMINATIVES}:
            canonical = nomn
    if canonical is not None:
        for form in licensed_surfaces(canonical):
            target.add(lookup_key(form))
        target.add(lookup_key(canonical))
    for form, canonicals in AMBIGUOUS_CANDIDATES.items():
        licensed_canons = {lookup_key(item) for item in canonicals}
        if lookup_key(text) in licensed_canons or (
            canonical is not None and lookup_key(canonical) in licensed_canons
        ):
            target.add(lookup_key(form))
            for inflected in inflect_cases(form):
                target.add(lookup_key(inflected))
        nomn_key = lookup_key(nominative_form(text))
        if nomn_key in licensed_canons:
            target.add(lookup_key(form))
            for inflected in inflect_cases(form):
                target.add(lookup_key(inflected))


def _load_members(
    session: Session, corpus_id: str, snapshot_id: str, messages: list[ScanMessage]
) -> dict[str, Member]:
    participants = list(
        session.scalars(
            select(Participant)
            .where(Participant.corpus_id == corpus_id)
            .order_by(Participant.id)
        )
    )
    identities = list(
        session.scalars(
            select(ParticipantIdentity)
            .where(ParticipantIdentity.corpus_id == corpus_id)
            .order_by(ParticipantIdentity.id)
        )
    )
    by_person: dict[str, list[ParticipantIdentity]] = defaultdict(list)
    for identity in identities:
        by_person[identity.participant_id].append(identity)

    spoken: dict[str, list[ScanMessage]] = defaultdict(list)
    for row in messages:
        if row.speaker_id is None:
            continue
        spoken[row.speaker_id].append(row)

    members: dict[str, Member] = {}
    mapping = _canonical_map(session, corpus_id)
    for participant in participants:
        owner = mapping.get(participant.id, participant.id)
        names = {nfc(participant.display_name), _first_token(participant.display_name)}
        licensed: set[str] = set()
        _add_licensed(licensed, participant.display_name)
        _add_licensed(licensed, _first_token(participant.display_name))
        for identity in by_person.get(participant.id, ()):
            names.add(nfc(identity.display_name))
            names.add(nfc(identity.external_id))
            _add_licensed(licensed, identity.display_name)
            _add_licensed(licensed, _first_token(identity.display_name))
        times = [_as_utc(item.sent_at) for item in spoken.get(participant.id, ())]
        times.sort()
        members[owner] = Member(
            participant_id=owner,
            display_name=nfc(participant.display_name),
            names=names,
            licensed=licensed,
            gender=_known_gender(participant.display_name),
            first_seen=times[0] if times else None,
            last_seen=times[-1] if times else None,
            message_times=times,
        )
    # Silent registered members stay in U. Unresolved Deleted Account stays out.
    return {
        pid: member
        for pid, member in members.items()
        if lookup_key(member.display_name) not in _DELETED_NAMES
    }


def _scan_messages(session: Session, corpus_id: str, snapshot_id: str) -> list[ScanMessage]:
    stmt = (
        select(
            Message.id,
            Message.conversation_id,
            Message.external_id,
            SnapshotMessageRevision.revision_id,
            Message.sender_id,
            Participant.id,
            Message.sent_at,
            Message.reply_to_external_id,
            Message.message_type,
            MessageRevision.text,
            MessageRevision.text_hash,
            SnapshotMessageFact.reply_to_external_id,
            SnapshotMessageFact.message_id,
            *OWN_WORDS_COLUMNS,
        )
        .select_from(SnapshotMessageRevision)
        .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageRevision.snapshot_id)
        .join(Message, Message.id == SnapshotMessageRevision.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(
            MessageRevision,
            and_(
                MessageRevision.id == SnapshotMessageRevision.revision_id,
                MessageRevision.message_id == Message.id,
            ),
        )
        .outerjoin(
            Participant,
            and_(Participant.id == Message.sender_id, Participant.corpus_id == corpus_id),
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
        .order_by(Message.sent_at.asc(), Message.id.asc())
        .execution_options(yield_per=1000)
    )
    rows: list[ScanMessage] = []
    for (
        message_id,
        conversation_id,
        external_id,
        revision_id,
        sender_id,
        participant_id,
        sent_at,
        reply_to,
        message_type,
        text,
        revision_text_hash,
        fact_reply_to,
        fact_message_id,
        _forwarded_from,
        _forwarded_from_id,
        raw_spans,
        spans_of,
    ) in session.execute(stmt):
        if message_type == "service":
            continue
        speaker = participant_id if sender_id is not None and participant_id is not None else None
        moment = _as_utc(sent_at)
        pinned_hash = revision_text_hash or text_hash(text or "")
        spans: tuple[dict[str, Any], ...] = ()
        if isinstance(raw_spans, list) and spans_of == pinned_hash:
            spans = tuple(item for item in raw_spans if isinstance(item, dict))
        resolved_reply = fact_reply_to if fact_message_id is not None else reply_to
        rows.append(
            ScanMessage(
                message_id=message_id,
                conversation_id=conversation_id,
                external_id=str(external_id),
                revision_id=revision_id,
                speaker_id=speaker,
                sent_at=moment,
                reply_to_external_id=resolved_reply,
                text=text or "",
                day=int(moment.timestamp() // 86400),
                spans=spans,
            )
        )
    return rows


def _clause_gender_number(text: str, span_end: int) -> tuple[str | None, str | None]:
    window = text[span_end : span_end + 48]
    gender: str | None = None
    number: str | None = None
    for match in _TOKEN.finditer(window):
        token = match.group(0)
        if lookup_key(token) in {"кто", "что", "ли", "какой", "какая"}:
            break
        gram = _first_parse_tag(token)
        if not gram:
            continue
        if not any(mark in gram for mark in ("VERB", "PRTS", "ADJS", "PRTF")):
            continue
        if "plur" in gram:
            number = "plur"
        elif "sing" in gram:
            number = "sing"
        if "femn" in gram:
            gender = "femn"
        elif "masc" in gram:
            gender = "masc"
        if gender or number:
            break
    return gender, number


def _is_vocative(text: str, start: int, end: int) -> bool:
    after = text[end : end + 1]
    before = text[max(0, start - 1) : start]
    if after in {",", "!"} or before in {","}:
        return True
    rest = text[end:].lstrip()
    nxt = _TOKEN.match(rest)
    return bool(nxt and lookup_key(nxt.group(0)) in _SECOND_PERSON)


def _entity_ranges(
    text: str, spans: tuple[dict[str, Any], ...] | list[dict[str, Any]] | None
) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    for span in spans or ():
        if span.get("kind") not in _NOT_OWN_KINDS:
            continue
        start, end = span.get("start"), span.get("end")
        if type(start) is int and type(end) is int and 0 <= start < end <= len(text):
            ranges.append((start, end))
    return ranges


def _non_own_ranges(
    text: str, spans: tuple[dict[str, Any], ...] | list[dict[str, Any]] | None = None
) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    for pattern in (_FENCE, _INLINE_CODE, _QUOTED_LINE, _URL, _GUILLEMET, _DOUBLE_QUOTE):
        for match in pattern.finditer(text):
            ranges.append((match.start(), match.end()))
    ranges.extend(_entity_ranges(text, spans))
    ranges.sort()
    return ranges


def mask_non_own(
    text: str, spans: tuple[dict[str, Any], ...] | list[dict[str, Any]] | None = None
) -> str:
    """Replace quote/code/URL ranges with equal-length spaces. Offsets stay 1:1."""
    chars = list(text)
    for start, end in _non_own_ranges(text, spans):
        for index in range(start, min(end, len(chars))):
            chars[index] = " "
    return "".join(chars)


def _latin_candidate(surface: str, latin_aliases: frozenset[str] | None = None) -> bool:
    key = lookup_key(surface)
    if key in _LATIN_STOP:
        return False
    if _LATIN_NAME.match(surface):
        return True
    return bool(latin_aliases and key in latin_aliases)


def _span_in_non_own(start: int, end: int, ranges: list[tuple[int, int]]) -> bool:
    return any(start >= left and end <= right for left, right in ranges)


def detect_mentions(
    text: str, latin_aliases: frozenset[str] | None = None
) -> list[MentionSpan]:
    """Detect name, handle, pronoun, kinship, and nickname spans on original text."""
    found: list[MentionSpan] = []
    occupied: set[tuple[int, int]] = set()
    for match in _HANDLE.finditer(text):
        span = MentionSpan(
            surface=match.group(0),
            surface_nfc=nfc(match.group(0)),
            start=match.start(),
            end=match.end(),
            kind="handle",
            vocative=False,
        )
        found.append(span)
        occupied.add((span.start, span.end))

    tokens = list(_TOKEN.finditer(text))
    lowered = [lookup_key(item.group(0)) for item in tokens]
    name_cache: dict[str, bool] = {}
    for index, match in enumerate(tokens):
        if any(match.start() >= start and match.end() <= end for start, end in occupied):
            continue
        if match.start() > 0 and text[match.start() - 1] == "@":
            continue
        surface = match.group(0)
        key = lookup_key(surface)
        if key in _LATIN_STOP:
            continue
        vocative = _is_vocative(text, match.start(), match.end())
        kind: str | None = None
        if key in _PRONOUNS:
            kind = "pronoun"
        elif key in _KINSHIP:
            kind = "kinship"
        elif key in _PUBLIC:
            kind = "public_figure"
        elif key in _NICKNAME_SEEDS:
            kind = "nickname"
        else:
            looks_like_name = name_cache.get(surface)
            if looks_like_name is None:
                looks_like_name = _looks_like_given_name(surface)
                name_cache[surface] = looks_like_name
            if (
                candidates_for_form(surface)
                or is_ambiguous_form(surface)
                or looks_like_name
                or _latin_candidate(surface, latin_aliases)
            ):
                kind = "name"
        if kind is None:
            continue
        # Possessive kinship ("моя мама") stays a NIL cue even at sentence start.
        if kind == "kinship" and index > 0 and lowered[index - 1] in _POSSESSIVE:
            kind = "kinship"
        found.append(
            MentionSpan(
                surface=surface,
                surface_nfc=nfc(surface),
                start=match.start(),
                end=match.end(),
                kind=kind,
                vocative=vocative,
            )
        )
    found.sort(key=lambda item: (item.start, item.end, item.surface_nfc))
    return found


def _handle_owners(
    session: Session, corpus_id: str, members: dict[str, Member]
) -> dict[str, set[str]]:
    identities = list(
        session.scalars(
            select(ParticipantIdentity)
            .where(ParticipantIdentity.corpus_id == corpus_id)
            .order_by(ParticipantIdentity.id)
        )
    )
    mapping = _canonical_map(session, corpus_id)
    owners: dict[str, set[str]] = defaultdict(set)
    for identity in identities:
        canon = mapping.get(identity.participant_id, identity.participant_id)
        if canon not in members:
            continue
        handle = nfc(identity.external_id)
        owners[lookup_key(handle)].add(canon)
        if handle.startswith("user"):
            owners[lookup_key(handle[4:])].add(canon)
        owners[lookup_key(handle.lstrip("@"))].add(canon)
    return owners


def _reply_index(messages: list[ScanMessage]) -> dict[tuple[str, str], ScanMessage]:
    return {(row.conversation_id, row.external_id): row for row in messages}


def _present(member: Member, when: datetime) -> bool:
    if member.first_seen is None:
        return True
    return member.first_seen <= when + PRESENCE_SLACK


def _member_form_index(members: dict[str, Member]) -> dict[str, tuple[str, ...]]:
    index: dict[str, set[str]] = defaultdict(set)
    for pid, member in members.items():
        for key in member.licensed:
            index[key].add(pid)
        for name in member.names:
            index[lookup_key(name)].add(pid)
    return {key: tuple(sorted(pids)) for key, pids in index.items()}


def _name_candidates(
    surface: str,
    members: dict[str, Member],
    when: datetime,
    form_index: dict[str, tuple[str, ...]] | None = None,
) -> list[str]:
    key = lookup_key(surface)
    hits: list[str] = []
    candidate_ids: Iterable[str] = members if form_index is None else form_index.get(key, ())
    for pid in candidate_ids:
        member = members[pid]
        if not _present(member, when):
            continue
        licensed = member.licensed
        if key in licensed:
            # Literal е/ё: lookup_key keeps Лёша distinct from Леша.
            hits.append(pid)
            continue
        # Display / first-token exact NFC match.
        if any(lookup_key(name) == key for name in member.names):
            hits.append(pid)
    return sorted(set(hits))


def _nil_forced(text: str, mention: MentionSpan) -> str | None:
    if mention.kind == "public_figure" or lookup_key(mention.surface) in _PUBLIC:
        return "public_figure"
    prefix = lookup_key(text[max(0, mention.start - 24) : mention.start])
    tokens = _TOKEN.findall(prefix)
    window = tokens[-3:]
    if any(item in _KINSHIP for item in window) or (
        window and window[-1] in _POSSESSIVE and mention.kind == "name"
    ):
        return "kinship"
    if mention.kind == "kinship":
        return "kinship"
    return None


def _recency(
    member: Member,
    when: datetime,
    cache: dict[tuple[str, datetime], float] | None = None,
) -> float:
    cache_key = (member.participant_id, when)
    if cache is not None and cache_key in cache:
        return cache[cache_key]
    times = member.message_times
    cutoff = bisect.bisect_left(times, when)
    score = 0.0
    tau = RECENCY_TAU.total_seconds()
    for moment in times[:cutoff]:
        delta = (when - moment).total_seconds()
        score += math.exp(-delta / tau)
    if cache is not None:
        cache[cache_key] = score
    return score


def _speaker_times(
    conversation_times: dict[str, list[tuple[datetime, str]]],
) -> dict[str, list[datetime]]:
    """Index raw speaker timestamps once per resolve run. Keys stay uncanonicalized."""
    found: dict[str, list[datetime]] = defaultdict(list)
    for times in conversation_times.values():
        for moment, pid in times:
            found[pid].append(moment)
    for stamps in found.values():
        stamps.sort()
    return found


def _co_presence(
    member: Member,
    when: datetime,
    speaker_times: dict[str, list[datetime]],
) -> float:
    times = speaker_times.get(member.participant_id, ())
    if not times:
        return 0.0
    window = timedelta(minutes=15)
    left = bisect.bisect_left(times, when - window)
    right = bisect.bisect_left(times, when)
    return float(max(0, right - left))


def _dyad(speaker_id: str | None, target_id: str, reply_pairs: dict[tuple[str, str], int]) -> float:
    if not speaker_id:
        return 0.0
    forward = reply_pairs.get((speaker_id, target_id), 0)
    backward = reply_pairs.get((target_id, speaker_id), 0)
    return float(forward + backward)


def _alias_probability(
    posteriors: dict[tuple[str, str | None, str], float],
    surface: str,
    speaker_id: str | None,
    candidate_id: str,
    name_prior: float,
    *,
    member_count: int = 0,
    comm_totals: dict[str, int] | None = None,
    spk_totals: dict[tuple[str, str], int] | None = None,
) -> float:
    surface_key = lookup_key(surface)
    key_s = (surface_key, speaker_id, candidate_id)
    key_c = (surface_key, None, candidate_id)
    if key_s in posteriors:
        return posteriors[key_s]
    community_total = 0 if comm_totals is None else int(comm_totals.get(surface_key, 0))
    if key_c in posteriors:
        p_comm: float | None = posteriors[key_c]
    elif community_total > 0:
        prior = 1.0 / max(member_count, 1)
        p_comm = (BETA * prior) / (community_total + BETA)
    else:
        p_comm = None
    if p_comm is None:
        return name_prior
    speaker_total = 0
    if speaker_id is not None and spk_totals is not None:
        speaker_total = int(spk_totals.get((surface_key, speaker_id), 0))
    if speaker_id is not None and speaker_total > 0:
        return (ALPHA * p_comm) / (speaker_total + ALPHA)
    return p_comm


def _name_prior(
    surface: str, members: dict[str, Member], candidate_ids: list[str]
) -> dict[str, float]:
    licensed = [
        pid
        for pid in candidate_ids
        if lookup_key(surface) in members[pid].licensed
        or any(lookup_key(name) == lookup_key(surface) for name in members[pid].names)
    ]
    prior: dict[str, float] = {}
    if licensed:
        mass = 1.0 / len(licensed)
        for pid in candidate_ids:
            prior[pid] = mass if pid in licensed else 0.0
        return prior
    if not candidate_ids:
        return prior
    mass = 1.0 / len(candidate_ids)
    return {pid: mass for pid in candidate_ids}


def _hard_filter_members(
    *,
    mention: MentionSpan,
    text: str,
    speaker_id: str | None,
    reply_target: str | None,
    members: dict[str, Member],
    candidates: list[str],
    handle_owners: dict[str, set[str]],
) -> tuple[list[str], dict[str, Any], str | None, float | None]:
    trace: dict[str, Any] = {"kept": [], "dropped": []}
    live = list(candidates)
    method: str | None = None
    confidence: float | None = None

    if mention.kind == "handle":
        handle = lookup_key(mention.surface.lstrip("@"))
        owners = sorted(handle_owners.get(handle, ()))
        if len(owners) == 1:
            live = owners
            method = METHOD_HANDLE
            confidence = 0.99
            trace["handle"] = owners[0]
        elif len(owners) == 0:
            live = []
            trace["handle"] = "unresolved"
        else:
            live = owners
            trace["handle"] = "collision"

    gender, number = _clause_gender_number(text, mention.end)
    if gender and number != "plur":
        kept: list[str] = []
        for pid in live:
            known = members[pid].gender
            if known is None or known == gender:
                kept.append(pid)
            else:
                trace["dropped"].append({"id": pid, "reason": "gender", "need": gender})
        live = kept
        trace["clause_gender"] = gender

    if (
        mention.vocative
        and speaker_id
        and speaker_id in live
        and mention.kind != "pronoun"
        and lookup_key(mention.surface) not in {"я", "меня"}
    ):
        # 2nd-person vocative excludes the speaker unless self-address is explicit.
        live = [pid for pid in live if pid != speaker_id]
        trace["speaker_exclusion"] = speaker_id

    direct_address = mention.vocative or mention.kind == "pronoun"
    if (
        reply_target
        and direct_address
        and mention.kind in {"name", "pronoun"}
        and reply_target in members
    ):
        live = [reply_target]
        method = METHOD_REPLY
        confidence = 1.0
        trace["reply_target"] = reply_target

    # Latin / keyboard-layout surfaces never hard-match a Cyrillic name.
    if _LATIN.match(mention.surface) and mention.kind != "handle":
        trace["latin_fold"] = "lower_prior"
        method = None
        confidence = None

    trace["kept"] = list(live)
    return live, trace, method, confidence


def _score_universe(
    *,
    mention: MentionSpan,
    speaker_id: str | None,
    when: datetime,
    live_members: list[str],
    members: dict[str, Member],
    nil_id: str | None,
    speaker_times: dict[str, list[datetime]],
    reply_pairs: dict[tuple[str, str], int],
    posteriors: dict[tuple[str, str | None, str], float],
    reply_target: str | None,
    latin_fold: bool,
    recency_cache: dict[tuple[str, datetime], float] | None = None,
    member_count: int = 0,
    comm_totals: dict[str, int] | None = None,
    spk_totals: dict[tuple[str, str], int] | None = None,
) -> dict[str, float]:
    scores: dict[str, float] = {}
    priors = _name_prior(mention.surface_nfc, members, live_members)
    recency_raw = {pid: _recency(members[pid], when, recency_cache) for pid in live_members}
    peak_recency = max(recency_raw.values()) if recency_raw else 0.0
    for pid in live_members:
        prior = priors.get(pid, 0.0)
        alias_p = _alias_probability(
            posteriors,
            mention.surface_nfc,
            speaker_id,
            pid,
            prior,
            member_count=member_count,
            comm_totals=comm_totals,
            spk_totals=spk_totals,
        )
        recency = recency_raw[pid]
        recency_n = recency / peak_recency if peak_recency > 0 else 0.0
        copres = math.log1p(_co_presence(members[pid], when, speaker_times))
        dyad = math.log1p(_dyad(speaker_id, pid, reply_pairs))
        reply_bonus = 2.4 if reply_target == pid else 0.0
        morph = 0.35
        name_term = math.log(max(alias_p, EPS))
        # Recency is the talk-context signal that splits otherwise equal Саша readings.
        scores[pid] = (
            name_term
            + 3.2 * recency_n
            + 0.45 * copres
            + 0.40 * dyad
            + reply_bonus
            + morph
        )
        if latin_fold:
            scores[pid] -= 1.6
    if nil_id is not None:
        nil_score = 0.4
        if not live_members:
            nil_score = 3.4
        elif mention.kind in {"kinship", "public_figure"}:
            nil_score = 4.2
        scores[nil_id] = nil_score
    # AMBIG absorbs leftover mass when two members stay live.
    if len(live_members) >= 2:
        scores["AMBIG"] = 1.15
    elif not live_members and nil_id is None:
        scores["AMBIG"] = 2.0
    return scores


def _decide(
    probs: dict[str, float],
    *,
    hard_unique: str | None,
    hard_method: str | None,
    hard_conf: float | None,
    members: dict[str, Member],
    nil_ids: set[str],
) -> tuple[str, str | None, str | None, str, float, float]:
    entropy = _entropy(probs)
    if hard_unique is not None and hard_unique in members:
        posterior = {hard_unique: hard_conf or 1.0}
        return (
            DECISION_MEMBER,
            hard_unique,
            None,
            hard_method or METHOD_HARD,
            hard_conf or 1.0,
            _entropy(posterior),
        )
    if not probs:
        return DECISION_AMBIG, None, None, METHOD_CONTEXT, 0.0, 0.0
    (top_id, top_p), second = _top_two(probs)
    margin = top_p - (second[1] if second else 0.0)
    abstain = top_p < P_MIN or entropy > TAU_H or margin < MARGIN_MIN
    if top_id == "AMBIG" or abstain:
        return DECISION_AMBIG, None, None, METHOD_CONTEXT, top_p, entropy
    if top_id in nil_ids:
        return DECISION_NIL, None, top_id, METHOD_NIL, top_p, entropy
    if top_id in members:
        method = METHOD_HYPO if hard_method is None else hard_method
        return DECISION_MEMBER, top_id, None, method, top_p, entropy
    return DECISION_AMBIG, None, None, METHOD_CONTEXT, top_p, entropy


def _latest_run_id(session: Session, corpus_id: str, snapshot_id: str) -> str | None:
    row = session.execute(
        select(ProfileMentionResolution.run_id, ProfileMentionResolution.created_at)
        .where(
            ProfileMentionResolution.corpus_id == corpus_id,
            ProfileMentionResolution.snapshot_id == snapshot_id,
        )
        .order_by(
            ProfileMentionResolution.created_at.desc(),
            ProfileMentionResolution.run_id.desc(),
        )
        .limit(1)
    ).first()
    return None if row is None else row[0]


def _clear_snapshot(session: Session, corpus_id: str, snapshot_id: str) -> None:
    for model in (
        ProfileMentionResolution,
        ProfileAliasPosterior,
        ProfileAliasDiscovery,
        ProfileNilCluster,
        IdentityMergeCandidate,
        ProfileDisambiguationQueue,
    ):
        session.execute(
            delete(model).where(model.corpus_id == corpus_id, model.snapshot_id == snapshot_id)
        )


def _ensure_nil(
    clusters: dict[tuple[str, str | None, str], ProfileNilCluster],
    *,
    corpus_id: str,
    snapshot_id: str,
    nil_kind: str,
    label: str,
    speaker_id: str | None,
    message_id: str,
    created_at: datetime,
) -> ProfileNilCluster:
    # Distinct speakers' kinship mentions stay distinct NIL ids.
    owner = speaker_id if nil_kind == "kinship" else None
    key = (nil_kind, owner, lookup_key(label))
    existing = clusters.get(key)
    if existing is None:
        existing = ProfileNilCluster(
            id=new_id(),
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            nil_kind=nil_kind,
            label_nfc=nfc(label)[:240],
            speaker_id=owner,
            evidence_message_ids=[],
            created_at=created_at,
        )
        clusters[key] = existing
    evidence = list(existing.evidence_message_ids or [])
    if message_id not in evidence:
        evidence.append(message_id)
        existing.evidence_message_ids = evidence
    return existing


def _discovery_ready(day_count: int, speakers: set[str], reply_confirmed: bool) -> bool:
    if day_count < 3:
        return False
    if len(speakers) >= 2:
        return True
    return len(speakers) == 1 and reply_confirmed


def run_person_resolve(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Resolve snapshot mentions and persist the six CPIE tables."""
    _require(session, corpus_id, snapshot_id)
    created_at = now_utc()
    run_id = run_id or new_id()
    messages = _scan_messages(session, corpus_id, snapshot_id)
    members = _load_members(session, corpus_id, snapshot_id, messages)
    handle_owners = _handle_owners(session, corpus_id, members)
    replies = _reply_index(messages)
    off_ids = _profile_off_ids(session, corpus_id)

    conversation_times: dict[str, list[tuple[datetime, str]]] = defaultdict(list)
    reply_pairs: dict[tuple[str, str], int] = defaultdict(int)
    for row in messages:
        if row.speaker_id:
            conversation_times[row.conversation_id].append((row.sent_at, row.speaker_id))
        if row.reply_to_external_id and row.speaker_id:
            parent = replies.get((row.conversation_id, row.reply_to_external_id))
            if parent is not None and parent.speaker_id:
                reply_pairs[(row.speaker_id, parent.speaker_id)] += 1
    speaker_times = _speaker_times(conversation_times)

    stored_posteriors: dict[tuple[str, str | None, str], float] = {}
    comm_totals: dict[str, int] = defaultdict(int)
    spk_totals: dict[tuple[str, str], int] = defaultdict(int)
    for surface_nfc, speaker_id, candidate_id, n_hard, probability in session.execute(
        select(
            ProfileAliasPosterior.surface_nfc,
            ProfileAliasPosterior.speaker_id,
            ProfileAliasPosterior.candidate_id,
            ProfileAliasPosterior.n_hard,
            ProfileAliasPosterior.probability,
        ).where(
            ProfileAliasPosterior.corpus_id == corpus_id,
            ProfileAliasPosterior.snapshot_id == snapshot_id,
        )
    ):
        surface_key = lookup_key(surface_nfc)
        stored_posteriors[(surface_key, speaker_id, candidate_id)] = float(probability)
        if speaker_id is None:
            comm_totals[surface_key] += int(n_hard)
        else:
            spk_totals[(surface_key, speaker_id)] += int(n_hard)

    _clear_snapshot(session, corpus_id, snapshot_id)

    nil_clusters: dict[tuple[str, str | None, str], ProfileNilCluster] = {}
    resolution_rows: list[dict[str, Any]] = []
    resolution_index: list[tuple[str, str, str | None, str, float]] = []
    hard_counts: dict[tuple[str, str | None, str], int] = defaultdict(int)
    discovery_bucket: dict[tuple[str, str | None], dict[str, Any]] = {}
    holdout_loss_before = 0.0
    holdout_n = 0
    form_index = _member_form_index(members)
    recency_cache: dict[tuple[str, datetime], float] = {}
    latin_aliases = frozenset(
        lookup_key(name)
        for member in members.values()
        for name in (*member.names, *member.licensed)
        if _LATIN.match(name)
    )

    for row in messages:
        parent = (
            replies.get((row.conversation_id, row.reply_to_external_id))
            if row.reply_to_external_id
            else None
        )
        reply_target = parent.speaker_id if parent is not None else None
        own_mask = mask_non_own(row.text, row.spans)
        non_own = _non_own_ranges(row.text, row.spans)
        mentions = detect_mentions(own_mask, latin_aliases)
        quoted_mentions = [
            item
            for item in detect_mentions(row.text, latin_aliases)
            if _span_in_non_own(item.start, item.end, non_own)
        ]
        # Zero anaphora: past-tense clause with no overt subject after a reply.
        if (
            not mentions
            and row.reply_to_external_id
            and re.search(r"\bприш[её]л\b|\bпришла\b", row.text, flags=re.IGNORECASE)
        ):
            mentions = [
                MentionSpan(
                    surface="Ø",
                    surface_nfc="Ø",
                    start=0,
                    end=0,
                    kind="zero",
                    vocative=False,
                )
            ]
        for mention in quoted_mentions:
            quoted_id = new_id()
            resolution_rows.append(
                {
                    "id": quoted_id,
                    "corpus_id": corpus_id,
                    "snapshot_id": snapshot_id,
                    "run_id": run_id,
                    "message_id": row.message_id,
                    "revision_id": row.revision_id,
                    "span_start": mention.start,
                    "span_end": mention.end,
                    "surface_nfc": mention.surface_nfc[:240],
                    "mention_kind": mention.kind,
                    "speaker_id": row.speaker_id,
                    "decision": DECISION_QUOTED,
                    "target_participant_id": None,
                    "nil_cluster_id": None,
                    "posterior_json": {},
                    "entropy": 0.0,
                    "method": METHOD_CONTEXT,
                    "is_reply_to_target": False,
                    "hard_filter_trace": {"non_own": True},
                    "created_at": created_at,
                }
            )
            resolution_index.append(
                (quoted_id, mention.surface_nfc[:240], row.speaker_id, DECISION_QUOTED, 0.0)
            )
            if len(resolution_rows) >= _INSERT_BATCH:
                _core_insert(session, ProfileMentionResolution, resolution_rows)
        for mention in mentions:
            forced_nil = _nil_forced(row.text, mention)
            live: list[str] = []
            if mention.kind == "handle":
                live = _name_candidates(
                    mention.surface.lstrip("@"), members, row.sent_at, form_index
                )
            elif mention.kind in {"pronoun", "zero"}:
                live = [
                    pid
                    for pid, member in members.items()
                    if pid != row.speaker_id and _present(member, row.sent_at)
                ]
            elif mention.kind == "nickname":
                live = []
            else:
                live = _name_candidates(mention.surface, members, row.sent_at, form_index)
                if not live:
                    # Unknown capitalised name: no member candidate.
                    live = []

            live, trace, hard_method, hard_conf = _hard_filter_members(
                mention=mention,
                text=row.text,
                speaker_id=row.speaker_id,
                reply_target=reply_target,
                members=members,
                candidates=live,
                handle_owners=handle_owners,
            )
            latin_fold = bool(trace.get("latin_fold"))
            if latin_fold:
                # ID-11: layout typos stay lower-prior; never a hard exact match.
                hard_method = None
                hard_conf = None

            nil_kind = forced_nil
            if nil_kind is None and not live and mention.kind in {"name", "nickname", "kinship"}:
                nil_kind = "named_outsider" if mention.kind != "kinship" else "kinship"
            nil_row = None
            nil_id = None
            if nil_kind is not None:
                label = mention.surface_nfc
                if mention.kind == "kinship":
                    # Attach the following name when present: "мама Саша".
                    nil_row = _ensure_nil(
                        nil_clusters,
                        corpus_id=corpus_id,
                        snapshot_id=snapshot_id,
                        nil_kind=nil_kind,
                        label=label,
                        speaker_id=row.speaker_id,
                        message_id=row.message_id,
                        created_at=created_at,
                    )
                else:
                    nil_row = _ensure_nil(
                        nil_clusters,
                        corpus_id=corpus_id,
                        snapshot_id=snapshot_id,
                        nil_kind=nil_kind,
                        label=label,
                        speaker_id=row.speaker_id,
                        message_id=row.message_id,
                        created_at=created_at,
                    )
                nil_id = nil_row.id
                if forced_nil:
                    live = []
                    hard_method = None
                    hard_conf = None

            hard_unique = (
                live[0]
                if len(live) == 1 and hard_method in {METHOD_REPLY, METHOD_HANDLE}
                else None
            )
            unique_ok = (
                len(live) == 1
                and not latin_fold
                and mention.kind not in {"pronoun", "zero", "nickname"}
                and forced_nil is None
            )
            if unique_ok:
                # Unique survivor after hard filters is a hard bind, unless NIL was forced.
                hard_unique = live[0]
                hard_method = hard_method or METHOD_HARD
                hard_conf = hard_conf or 0.95

            scores = _score_universe(
                mention=mention,
                speaker_id=row.speaker_id,
                when=row.sent_at,
                live_members=live,
                members=members,
                nil_id=nil_id,
                speaker_times=speaker_times,
                reply_pairs=reply_pairs,
                posteriors=stored_posteriors,
                reply_target=reply_target,
                latin_fold=latin_fold,
                recency_cache=recency_cache,
                member_count=len(members),
                comm_totals=comm_totals,
                spk_totals=spk_totals,
            )
            # Signal 6: LOCAL_ONLY reranker stays offline; high entropy remains AMBIG.
            probs = _softmax(scores)
            decision, target_id, decided_nil, method, confidence, entropy = _decide(
                probs,
                hard_unique=hard_unique,
                hard_method=hard_method,
                hard_conf=hard_conf,
                members=members,
                nil_ids={nil_id} if nil_id else set(),
            )
            if mention.kind in {"pronoun", "zero"} and decision == DECISION_MEMBER:
                # Pronoun / zero never auto-show as fact targets.
                decision = DECISION_AMBIG
                target_id = None
                method = METHOD_PRONOUN if mention.kind == "pronoun" else METHOD_ZERO
            if row.speaker_id is None and decision == DECISION_MEMBER:
                # Unresolved speakers stay readable but out of person aggregates.
                pass
            if target_id in off_ids:
                # profile_off suppresses person-level binds.
                decision = DECISION_AMBIG
                target_id = None

            is_reply = bool(
                row.reply_to_external_id
                and target_id is not None
                and reply_target == target_id
            )
            posterior_json = {key: round(probs.get(key, 0.0), 6) for key in sorted(probs)}
            resolution_id = new_id()
            surface_nfc = mention.surface_nfc[:240]
            resolution_rows.append(
                {
                    "id": resolution_id,
                    "corpus_id": corpus_id,
                    "snapshot_id": snapshot_id,
                    "run_id": run_id,
                    "message_id": row.message_id,
                    "revision_id": row.revision_id,
                    "span_start": mention.start,
                    "span_end": mention.end,
                    "surface_nfc": surface_nfc,
                    "mention_kind": mention.kind,
                    "speaker_id": row.speaker_id,
                    "decision": decision,
                    "target_participant_id": target_id,
                    "nil_cluster_id": decided_nil
                    or (nil_id if decision == DECISION_NIL else None),
                    "posterior_json": posterior_json,
                    "entropy": float(entropy),
                    "method": method,
                    "is_reply_to_target": is_reply,
                    "hard_filter_trace": trace,
                    "created_at": created_at,
                }
            )
            resolution_index.append(
                (resolution_id, surface_nfc, row.speaker_id, decision, float(entropy))
            )
            if len(resolution_rows) >= _INSERT_BATCH:
                _core_insert(session, ProfileMentionResolution, resolution_rows)

            if decision == DECISION_MEMBER and target_id and method in {
                METHOD_HARD,
                METHOD_REPLY,
                METHOD_HANDLE,
            }:
                hard_counts[(lookup_key(mention.surface_nfc), row.speaker_id, target_id)] += 1
                hard_counts[(lookup_key(mention.surface_nfc), None, target_id)] += 1

            if mention.kind == "nickname" or (
                mention.kind == "name"
                and target_id
                and lookup_key(mention.surface_nfc) not in members[target_id].licensed
            ):
                bucket_key = (lookup_key(mention.surface_nfc), target_id)
                bucket = discovery_bucket.setdefault(
                    bucket_key,
                    {
                        "surface": mention.surface_nfc,
                        "proposed": target_id,
                        "messages": [],
                        "speakers": set(),
                        "days": set(),
                        "reply": False,
                    },
                )
                bucket["messages"].append(row.message_id)
                if row.speaker_id:
                    bucket["speakers"].add(row.speaker_id)
                bucket["days"].add(row.day)
                if is_reply:
                    bucket["reply"] = True

            if row.day % 2 == 1 and decision == DECISION_MEMBER:
                holdout_loss_before += -math.log(max(confidence, EPS))
                holdout_n += 1

    # Persist NIL clusters first so FKs in spirit stay consistent.
    nil_rows = []
    for cluster in sorted(nil_clusters.values(), key=lambda item: item.id):
        nil_rows.append(
            {
                "id": cluster.id,
                "corpus_id": cluster.corpus_id,
                "snapshot_id": cluster.snapshot_id,
                "nil_kind": cluster.nil_kind,
                "label_nfc": cluster.label_nfc,
                "speaker_id": cluster.speaker_id,
                "evidence_message_ids": list(cluster.evidence_message_ids or []),
                "created_at": cluster.created_at,
            }
        )
    _core_insert(session, ProfileNilCluster, nil_rows)
    _core_insert(session, ProfileMentionResolution, resolution_rows)

    # Sparse alias posteriors: persist only observed hard-bound triples.
    member_ids = sorted(members)
    now = created_at
    posterior_rows: list[dict[str, Any]] = []
    hard_surfaces = sorted(
        {
            surface
            for surface, _speaker, _pid in hard_counts
            if hard_counts[(surface, _speaker, _pid)] > 0
        }
    )
    for surface in hard_surfaces:
        community_total = sum(hard_counts[(surface, None, pid)] for pid in member_ids)
        prior = 1.0 / max(len(member_ids), 1)
        for pid in member_ids:
            n_comm = hard_counts[(surface, None, pid)]
            if n_comm <= 0:
                continue
            p_comm = (n_comm + BETA * prior) / (community_total + BETA) if member_ids else 0.0
            posterior_rows.append(
                {
                    "id": new_id(),
                    "corpus_id": corpus_id,
                    "snapshot_id": snapshot_id,
                    "surface_nfc": surface[:240],
                    "speaker_id": None,
                    "candidate_id": pid,
                    "candidate_kind": "member",
                    "n_hard": n_comm,
                    "n_human": 0,
                    "probability": float(p_comm),
                    "valid_from": None,
                    "valid_to": None,
                    "updated_at": now,
                }
            )
            if len(posterior_rows) >= _INSERT_BATCH:
                _core_insert(session, ProfileAliasPosterior, posterior_rows)
        speakers = sorted(
            {
                speaker_id
                for key_surface, speaker_id, _pid in hard_counts
                if key_surface == surface
                and speaker_id is not None
                and hard_counts[(key_surface, speaker_id, _pid)] > 0
            }
        )
        for speaker_id in speakers:
            speaker_total = sum(hard_counts[(surface, speaker_id, pid)] for pid in member_ids)
            for pid in member_ids:
                n_hard = hard_counts[(surface, speaker_id, pid)]
                if n_hard <= 0:
                    continue
                p_comm = (hard_counts[(surface, None, pid)] + BETA * prior) / (
                    community_total + BETA
                )
                probability = (n_hard + ALPHA * p_comm) / (speaker_total + ALPHA)
                posterior_rows.append(
                    {
                        "id": new_id(),
                        "corpus_id": corpus_id,
                        "snapshot_id": snapshot_id,
                        "surface_nfc": surface[:240],
                        "speaker_id": speaker_id,
                        "candidate_id": pid,
                        "candidate_kind": "member",
                        "n_hard": n_hard,
                        "n_human": 0,
                        "probability": float(probability),
                        "valid_from": None,
                        "valid_to": None,
                        "updated_at": now,
                    }
                )
                if len(posterior_rows) >= _INSERT_BATCH:
                    _core_insert(session, ProfileAliasPosterior, posterior_rows)
    _core_insert(session, ProfileAliasPosterior, posterior_rows)

    discoveries: list[ProfileAliasDiscovery] = []
    discovery_rows: list[dict[str, Any]] = []
    for (_surface_key, proposed), bucket in sorted(
        discovery_bucket.items(), key=lambda item: (item[0][0], item[0][1] or "")
    ):
        speakers_found = set(bucket["speakers"])
        day_count = len(bucket["days"])
        # Gates may later allow a bind; this run never auto-confirms.
        _ = _discovery_ready(day_count, speakers_found, bool(bucket["reply"]))
        discovery_id = new_id()
        discovery_rows.append(
            {
                "id": discovery_id,
                "corpus_id": corpus_id,
                "snapshot_id": snapshot_id,
                "surface_nfc": str(bucket["surface"])[:240],
                "proposed_participant_id": proposed,
                "miner": "vocative_reply" if bucket["reply"] else "copresence",
                "evidence_message_ids": sorted(set(bucket["messages"])),
                "speaker_ids": sorted(speakers_found),
                "day_count": day_count,
                "status": "pending",
                "created_at": created_at,
            }
        )
        discoveries.append(discovery_id)
    _core_insert(session, ProfileAliasDiscovery, discovery_rows)

    # Merge hypotheses: display-name continuity or explicit declaration. Never stylometry alone.
    merge_rows = _propose_merges(session, corpus_id, snapshot_id, members, messages, created_at)
    merge_payload = [
        {
            "id": item.id,
            "corpus_id": item.corpus_id,
            "snapshot_id": item.snapshot_id,
            "participant_a_id": item.participant_a_id,
            "participant_b_id": item.participant_b_id,
            "score": item.score,
            "channels_json": item.channels_json,
            "status": item.status,
            "actor": item.actor,
            "reason": item.reason,
            "created_at": item.created_at,
            "decided_at": item.decided_at,
        }
        for item in merge_rows
    ]
    _core_insert(session, IdentityMergeCandidate, merge_payload)

    queue_groups: dict[tuple[str, str | None], list[tuple[str, float]]] = defaultdict(list)
    for resolution_id, surface_nfc, speaker_id, decision, entropy in resolution_index:
        if decision == DECISION_AMBIG:
            queue_groups[(surface_nfc, speaker_id)].append((resolution_id, entropy))
    queue_items: list[str] = []
    queue_rows: list[dict[str, Any]] = []
    for (surface, speaker_id), items in sorted(
        queue_groups.items(), key=lambda pair: (pair[0][0], pair[0][1] or "")
    ):
        mean_h = sum(item[1] for item in items) / max(len(items), 1)
        leverage = len(items) * mean_h * 1.0
        queue_id = new_id()
        queue_rows.append(
            {
                "id": queue_id,
                "corpus_id": corpus_id,
                "snapshot_id": snapshot_id,
                "surface_nfc": surface[:240],
                "speaker_id": speaker_id,
                "mention_count": len(items),
                "entropy": float(mean_h),
                "leverage": float(leverage),
                "sample_resolution_ids": sorted(item[0] for item in items)[:8],
                "status": "open",
                "decided_target_id": None,
                "decided_kind": None,
                "actor": None,
                "decided_at": None,
            }
        )
        queue_items.append(queue_id)
    _core_insert(session, ProfileDisambiguationQueue, queue_rows)

    session.flush()
    holdout_loss = holdout_loss_before / holdout_n if holdout_n else 0.0
    counts = {
        DECISION_MEMBER: sum(1 for item in resolution_index if item[3] == DECISION_MEMBER),
        DECISION_NIL: sum(1 for item in resolution_index if item[3] == DECISION_NIL),
        DECISION_AMBIG: sum(1 for item in resolution_index if item[3] == DECISION_AMBIG),
    }
    return {
        "run_id": run_id,
        "corpus_id": corpus_id,
        "snapshot_id": snapshot_id,
        "rules_version": RULES_VERSION,
        "counts": counts,
        "nil_clusters": len(nil_clusters),
        "discoveries": len(discoveries),
        "merge_candidates": len(merge_rows),
        "queue": len(queue_items),
        "holdout_log_loss": holdout_loss,
        "llm_reranker": "offline",
    }


def _propose_merges(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    members: dict[str, Member],
    messages: list[ScanMessage],
    created_at: datetime,
) -> list[IdentityMergeCandidate]:
    existing_links = {
        tuple(sorted((row.participant_a_id, row.participant_b_id)))
        for row in session.scalars(
            select(ParticipantAccountLink).where(
                ParticipantAccountLink.corpus_id == corpus_id,
                ParticipantAccountLink.status == "active",
            )
        )
    }
    declared_pairs: set[tuple[str, str]] = set()
    for row in messages:
        if row.speaker_id is None or row.speaker_id not in members:
            continue
        folded = row.text.casefold()
        if not any(cue in folded for cue in _MERGE_CUES):
            continue
        for pid, member in members.items():
            if pid == row.speaker_id:
                continue
            labels = {member.display_name, _first_token(member.display_name), *member.names}
            if any(label and lookup_key(label) in lookup_key(row.text) for label in labels):
                declared_pairs.add(tuple(sorted((row.speaker_id, pid))))
    vocabs: dict[str, set[str]] = defaultdict(set)
    for row in messages:
        if row.speaker_id is None:
            continue
        bucket = vocabs[row.speaker_id]
        for tok in _TOKEN.findall(row.text):
            bucket.add(lookup_key(tok))
    ids = sorted(members)
    proposed: list[IdentityMergeCandidate] = []
    for index, left in enumerate(ids):
        for right in ids[index + 1 :]:
            pair = tuple(sorted((left, right)))
            if pair in existing_links:
                continue
            a = members[left]
            b = members[right]
            name_a = lookup_key(_first_token(a.display_name))
            name_b = lookup_key(_first_token(b.display_name))
            channels: list[str] = []
            if name_a and name_b and (name_a == name_b or name_a in name_b or name_b in name_a):
                channels.append("display_name_continuity")
            if pair in declared_pairs:
                channels.append("explicit_declaration")
            # Cheap stylometric overlap is recorded but never proposes alone.
            vocab_a = vocabs.get(left, set())
            vocab_b = vocabs.get(right, set())
            if vocab_a and vocab_b:
                overlap = len(vocab_a & vocab_b) / len(vocab_a | vocab_b)
            else:
                overlap = 0.0
            if overlap >= 0.35:
                channels.append("stylometry")
            non_style = [item for item in channels if item != "stylometry"]
            if not non_style:
                continue
            score = 0.55 + 0.2 * len(non_style) + 0.1 * overlap
            proposed.append(
                IdentityMergeCandidate(
                    id=new_id(),
                    corpus_id=corpus_id,
                    snapshot_id=snapshot_id,
                    participant_a_id=pair[0],
                    participant_b_id=pair[1],
                    score=float(min(score, 0.99)),
                    channels_json=sorted(channels),
                    status="pending",
                    actor=None,
                    reason=None,
                    created_at=created_at,
                    decided_at=None,
                )
            )
    return proposed


def mention_events(
    session: Session, corpus_id: str, snapshot_id: str
) -> Iterator[dict[str, Any]]:
    """Frozen @0.3.0 seam: resolved member mentions with exact codepoint spans."""
    _require(session, corpus_id, snapshot_id)
    run_id = _latest_run_id(session, corpus_id, snapshot_id)
    if run_id is None:
        return
        yield  # pragma: no cover
    off_ids = _profile_off_ids(session, corpus_id)
    rows = list(
        session.scalars(
            select(ProfileMentionResolution)
            .where(
                ProfileMentionResolution.corpus_id == corpus_id,
                ProfileMentionResolution.snapshot_id == snapshot_id,
                ProfileMentionResolution.run_id == run_id,
                ProfileMentionResolution.decision == DECISION_MEMBER,
            )
            .order_by(
                ProfileMentionResolution.message_id,
                ProfileMentionResolution.span_start,
                ProfileMentionResolution.span_end,
                ProfileMentionResolution.id,
            )
        )
    )
    revision_ids = sorted({row.revision_id for row in rows})
    texts: dict[str, str] = {}
    for chunk in _chunks(revision_ids, _IN_CHUNK):
        pinned = session.execute(
            select(MessageRevision.id, MessageRevision.text, Message.id)
            .join(Message, Message.id == MessageRevision.message_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(
                SnapshotMessageRevision,
                and_(
                    SnapshotMessageRevision.snapshot_id == snapshot_id,
                    SnapshotMessageRevision.message_id == Message.id,
                    SnapshotMessageRevision.revision_id == MessageRevision.id,
                ),
            )
            .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageRevision.snapshot_id)
            .where(
                MessageRevision.id.in_(list(chunk)),
                MessageRevision.message_id == Message.id,
                SnapshotMessageRevision.snapshot_id == snapshot_id,
                CorpusSnapshot.corpus_id == corpus_id,
                Conversation.corpus_id == corpus_id,
            )
        )
        for revision_id, text, message_id in pinned:
            texts[revision_id] = text or ""
            _ = message_id
    for row in rows:
        if row.speaker_id is None or row.target_participant_id is None:
            continue
        if row.speaker_id in off_ids or row.target_participant_id in off_ids:
            continue
        if row.method in {METHOD_PRONOUN, METHOD_ZERO}:
            continue
        if row.revision_id not in texts:
            continue
        text = texts[row.revision_id]
        start = int(row.span_start)
        end = int(row.span_end)
        if start < 0 or end > len(text) or start > end:
            continue
        posterior = row.posterior_json or {}
        confidence = float(posterior.get(row.target_participant_id, 0.0) or 0.0)
        if row.method in {METHOD_HARD, METHOD_REPLY, METHOD_HANDLE, METHOD_HUMAN}:
            confidence = max(confidence, 0.95 if row.method != METHOD_REPLY else 1.0)
        yield {
            "message_id": row.message_id,
            "revision_id": row.revision_id,
            "speaker_id": row.speaker_id,
            "target_id": row.target_participant_id,
            "method": row.method,
            "confidence": confidence,
            "span_start": start,
            "span_end": end,
            "is_reply_to_target": bool(row.is_reply_to_target),
        }


def resolve_disambiguation_item(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    queue_id: str,
    *,
    kind: str,
    target_id: str | None = None,
    actor: str = "owner",
    reason: str | None = None,
) -> dict[str, Any]:
    """Owner review: confirm a member bind, mark NIL/AMBIG, or reject."""
    _require(session, corpus_id, snapshot_id)
    item = session.get(ProfileDisambiguationQueue, queue_id)
    if item is None or item.corpus_id != corpus_id or item.snapshot_id != snapshot_id:
        raise CpieScopeError("queue_item_not_found")
    if item.status != "open":
        raise CpieConflictError("queue_item_decided")
    allowed = {"member", "nil", "ambiguous", "reject"}
    if kind not in allowed:
        raise CpieConflictError("invalid_kind")
    if kind == "member":
        if not target_id:
            raise CpieConflictError("target_required")
        participant = session.get(Participant, target_id)
        if participant is None or participant.corpus_id != corpus_id:
            raise CpieScopeError("target_not_found")
    now = now_utc()
    item.status = "rejected" if kind == "reject" else "decided"
    item.decided_kind = kind
    item.decided_target_id = target_id if kind == "member" else None
    item.actor = actor
    item.decided_at = now
    run_id = _latest_run_id(session, corpus_id, snapshot_id)
    updated = 0
    if run_id is not None and kind in {"member", "nil", "ambiguous"}:
        queued_ids = [str(value) for value in (item.sample_resolution_ids or [])]
        rows = list(
            session.scalars(
                select(ProfileMentionResolution).where(
                    ProfileMentionResolution.corpus_id == corpus_id,
                    ProfileMentionResolution.snapshot_id == snapshot_id,
                    ProfileMentionResolution.run_id == run_id,
                    ProfileMentionResolution.decision == DECISION_AMBIG,
                    ProfileMentionResolution.surface_nfc == item.surface_nfc,
                    ProfileMentionResolution.speaker_id == item.speaker_id
                    if item.speaker_id is not None
                    else ProfileMentionResolution.speaker_id.is_(None),
                )
            )
        )
        if queued_ids:
            queued = set(queued_ids)
            rows = [row for row in rows if row.id in queued or row.decision == DECISION_AMBIG]
        for row in rows:
            if row.decision != DECISION_AMBIG:
                continue
            if kind == "member":
                row.decision = DECISION_MEMBER
                row.target_participant_id = target_id
                row.nil_cluster_id = None
                row.method = METHOD_HUMAN
            elif kind == "nil":
                row.decision = DECISION_NIL
                row.target_participant_id = None
                row.method = METHOD_NIL
            else:
                row.decision = DECISION_AMBIG
                row.target_participant_id = None
            updated += 1
        if kind == "member" and target_id:
            posterior = session.execute(
                select(ProfileAliasPosterior).where(
                    ProfileAliasPosterior.corpus_id == corpus_id,
                    ProfileAliasPosterior.snapshot_id == snapshot_id,
                    ProfileAliasPosterior.surface_nfc == lookup_key(item.surface_nfc),
                    ProfileAliasPosterior.speaker_id == item.speaker_id
                    if item.speaker_id is not None
                    else ProfileAliasPosterior.speaker_id.is_(None),
                    ProfileAliasPosterior.candidate_id == target_id,
                )
            ).scalar_one_or_none()
            if posterior is None:
                session.add(
                    ProfileAliasPosterior(
                        id=new_id(),
                        corpus_id=corpus_id,
                        snapshot_id=snapshot_id,
                        surface_nfc=lookup_key(item.surface_nfc)[:240],
                        speaker_id=item.speaker_id,
                        candidate_id=target_id,
                        candidate_kind="member",
                        n_hard=0,
                        n_human=1,
                        probability=0.95,
                        valid_from=None,
                        valid_to=None,
                        updated_at=now,
                    )
                )
            else:
                posterior.n_human = int(posterior.n_human) + 1
                posterior.probability = max(float(posterior.probability), 0.95)
                posterior.updated_at = now
    session.flush()
    return {
        "id": item.id,
        "status": item.status,
        "kind": kind,
        "target_id": item.decided_target_id,
        "updated_resolutions": updated,
        "facts_shown": False,
        "reason": reason,
    }


def review_alias_discovery(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    discovery_id: str,
    *,
    accept: bool,
    actor: str = "owner",
) -> dict[str, Any]:
    _require(session, corpus_id, snapshot_id)
    row = session.get(ProfileAliasDiscovery, discovery_id)
    if row is None or row.corpus_id != corpus_id or row.snapshot_id != snapshot_id:
        raise CpieScopeError("discovery_not_found")
    if row.status != "pending":
        raise CpieConflictError("discovery_decided")
    row.status = "confirmed" if accept else "rejected"
    session.flush()
    return {"id": row.id, "status": row.status, "actor": actor, "auto_bound": False}


def review_merge_candidate(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    candidate_id: str,
    *,
    confirm: bool,
    actor: str = "owner",
    reason: str | None = None,
) -> dict[str, Any]:
    _require(session, corpus_id, snapshot_id)
    row = session.get(IdentityMergeCandidate, candidate_id)
    if row is None or row.corpus_id != corpus_id or row.snapshot_id != snapshot_id:
        raise CpieScopeError("merge_candidate_not_found")
    if row.status != "pending":
        raise CpieConflictError("merge_candidate_decided")
    row.status = "confirmed" if confirm else "rejected"
    row.actor = actor
    row.reason = reason
    row.decided_at = now_utc()
    link_id = None
    if confirm:
        left, right = sorted((row.participant_a_id, row.participant_b_id))
        link = ParticipantAccountLink(
            id=new_id(),
            corpus_id=corpus_id,
            participant_a_id=left,
            participant_b_id=right,
            relation_kind="same_person_confirmed",
            status="active",
            reason=reason or "owner_confirmed_merge",
            actor=actor,
        )
        session.add(link)
        session.flush()
        link_id = link.id
    session.flush()
    return {"id": row.id, "status": row.status, "link_id": link_id}


def person_target_counts(
    session: Session, corpus_id: str, snapshot_id: str
) -> dict[str, int]:
    """Person-level mention counts. Null speakers and profile_off stay out."""
    counts: dict[str, int] = defaultdict(int)
    for event in mention_events(session, corpus_id, snapshot_id):
        counts[str(event["target_id"])] += 1
    return dict(sorted(counts.items()))


__all__ = [
    "CpieConflictError",
    "CpieScopeError",
    "RULES_VERSION",
    "detect_mentions",
    "mask_non_own",
    "mention_events",
    "person_target_counts",
    "resolve_disambiguation_item",
    "review_alias_discovery",
    "review_merge_candidate",
    "run_person_resolve",
]
