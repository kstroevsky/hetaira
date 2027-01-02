"""Phrase genealogy lineages over snapshot time. Own words only; NFC; е ≠ ё."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from chat_rules.messages import ChatMessage
from chat_rules.own_words import FENCE, INLINE_CODE, NOT_OWN, QUOTED_LINE
from chat_rules.questions import URL
from chat_rules.talks import group_talks

from ..excluded_people import excluded_participants
from ..models import (
    Conversation,
    CorpusSnapshot,
    Message,
    MessageRevision,
    Participant,
    SnapshotMessageRevision,
)
from ..models_profiles import PersonProfileSettings
from ..shared_rules.own_words import activity_day, own_text, quietest_hour
from ..snapshot_facts import OWN_WORDS_COLUMNS, _as_utc
from ..text import text_hash
from ..tone.tokens import is_diminutive, nfc, split_tokens, word_tokens

RULES_VERSION = "culture-memory@0.1.0"
_STOP = frozenset(
    {
        "и",
        "в",
        "на",
        "не",
        "что",
        "это",
        "я",
        "ты",
        "мы",
        "он",
        "она",
        "они",
        "а",
        "но",
        "же",
        "бы",
        "ли",
        "то",
        "как",
        "у",
        "к",
        "с",
        "по",
        "за",
        "из",
        "от",
        "до",
        "для",
        "о",
        "об",
        "про",
        "да",
        "нет",
    }
)
_LINK = ("http://", "https://", "www.")
_MIN_USES = 4
_MIN_PEOPLE = 2
_MIN_TALKS = 2
_EVIDENCE_CAP = 10
_JACCARD = 0.72
_DIMIN_SUFFIX = (
    "оньк",
    "еньк",
    "очк",
    "ечк",
    "ушк",
    "юшк",
    "ышк",
    "ишк",
    "чик",
    "ик",
    "ок",
    "ек",
)
@dataclass(frozen=True, slots=True)
class CultureRow:
    message_id: str
    revision_id: str
    conversation_id: str
    external_id: str
    sender_id: str | None
    sent_at: datetime
    reply_to_external_id: str | None
    body: str
    own: str
    lemmas: tuple[str, ...]
    spans: tuple[tuple[int, int, str], ...]
    forwarded: bool
    activity_day: int
    talk_id: str
    profile_off: bool


def profile_off_ids(session: Session, corpus_id: str) -> set[str]:
    rows = session.execute(
        select(PersonProfileSettings.participant_id).where(
            PersonProfileSettings.corpus_id == corpus_id,
            PersonProfileSettings.profile_off.is_(True),
        )
    )
    return {row[0] for row in rows}


def live_participant_ids(session: Session, corpus_id: str) -> set[str]:
    hidden = hidden_person_ids(session, corpus_id)
    live = set(
        session.scalars(select(Participant.id).where(Participant.corpus_id == corpus_id))
    )
    return live - hidden


def hidden_person_ids(session: Session, corpus_id: str) -> set[str]:
    return profile_off_ids(session, corpus_id) | set(excluded_participants(session, corpus_id))


def person_visible(
    sender_id: str | None,
    hidden: set[str],
    live: set[str] | None = None,
) -> bool:
    if sender_id is None or sender_id in hidden:
        return False
    return live is None or sender_id in live


def _yo_fold(text: str) -> str:
    return nfc(text).casefold().replace("ё", "е")


def culture_lemma(surface: str, lemma: str | None) -> str:
    """Keep literal е/ё. Accept a pymorphy lemma only when it preserves that split."""
    written = nfc(surface).casefold()
    if not lemma:
        return written
    parsed = nfc(lemma).casefold()
    if _yo_fold(written) == _yo_fold(parsed) and written != parsed:
        return written
    if ("ё" in written) != ("ё" in parsed):
        return written
    return parsed


def map_own_span_to_body(
    body: str, own: str, start: int, end: int
) -> tuple[int, int] | None:
    """Map an own-text codepoint span onto ``body``. ``None`` means unmapped."""
    body_nfc = nfc(body or "")
    own_nfc = nfc(own or "")
    if start < 0 or end < start or end > len(own_nfc):
        return None
    found = body_nfc.find(own_nfc)
    if found >= 0:
        return found + start, found + end
    piece = own_nfc[start:end]
    if piece:
        found = body_nfc.find(piece)
        if found >= 0:
            return found, found + len(piece)
    return None


def _mask_equal(text: str, start: int, end: int) -> str:
    return text[:start] + (" " * (end - start)) + text[end:]


def masked_own_text(
    text: str, *, forwarded: bool = False, spans: Iterable[Any] | None = ()
) -> str:
    """Mask non-own regions with equal-length spaces so offsets stay 1:1 with ``text``."""
    source = nfc(text or "")
    if forwarded:
        return " " * len(source)
    masked = source
    ranges: list[tuple[int, int]] = []
    for span in spans or ():
        if not isinstance(span, Mapping) or span.get("kind") not in NOT_OWN:
            continue
        start, end = span.get("start"), span.get("end")
        if type(start) is int and type(end) is int and 0 <= start < end <= len(masked):
            ranges.append((start, end))
    for start, end in sorted(ranges, reverse=True):
        masked = _mask_equal(masked, start, end)
    for pattern in (FENCE, INLINE_CODE, QUOTED_LINE, URL):
        pieces: list[str] = []
        cursor = 0
        for match in pattern.finditer(masked):
            pieces.append(masked[cursor : match.start()])
            pieces.append(" " * (match.end() - match.start()))
            cursor = match.end()
        pieces.append(masked[cursor:])
        masked = "".join(pieces)
    return masked


def scan_snapshot_rows(session: Session, corpus_id: str, snapshot_id: str) -> list[CultureRow]:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        return []
    off = profile_off_ids(session, corpus_id)
    statement = (
        select(
            Message.id,
            SnapshotMessageRevision.revision_id,
            Message.conversation_id,
            Message.external_id,
            Message.sender_id,
            Participant.id,
            Message.sent_at,
            Message.reply_to_external_id,
            MessageRevision.text,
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
    raw: list[dict[str, Any]] = []
    hour_counts = [0] * 24
    for item in session.execute(statement):
        (
            message_id,
            revision_id,
            conversation_id,
            external_id,
            sender_id,
            scoped_sender,
            sent_at,
            reply_to,
            body,
            forwarded_from,
            forwarded_from_id,
            spans,
            spans_of,
        ) = item
        resolved = scoped_sender if sender_id is not None and scoped_sender == sender_id else None
        forwarded = bool(forwarded_from or forwarded_from_id)
        if not isinstance(spans, list) or spans_of != text_hash(body or ""):
            spans = ()
        body_nfc = nfc(body or "")
        own = nfc(own_text(body_nfc, forwarded=forwarded, spans=spans))
        masked = masked_own_text(body_nfc, forwarded=forwarded, spans=spans)
        tokens = split_tokens(masked)
        quote_spans = [(token.start, token.end) for token in tokens if token.kind == "quote"]
        lemmas: list[str] = []
        lemma_spans: list[tuple[int, int, str]] = []
        for token in word_tokens(tokens):
            if any(token.start >= left and token.end <= right for left, right in quote_spans):
                continue
            surface = token.text.casefold()
            window = masked.casefold()[max(0, token.start - 8) : token.end + 8]
            linked = any(marker in surface for marker in _LINK) or any(
                marker in window for marker in _LINK
            )
            if linked:
                continue
            lemma = culture_lemma(token.text, token.lemma)
            lemmas.append(lemma)
            lemma_spans.append((token.start, token.end, lemma))
        moment = _as_utc(sent_at)
        if resolved is not None:
            hour_counts[moment.hour] += 1
        raw.append(
            {
                "message_id": message_id,
                "revision_id": revision_id,
                "conversation_id": conversation_id,
                "external_id": str(external_id),
                "sender_id": resolved,
                "sent_at": moment,
                "reply_to_external_id": reply_to,
                "body": body_nfc,
                "own": own,
                "lemmas": tuple(lemmas),
                "spans": tuple(lemma_spans),
                "forwarded": forwarded,
                "profile_off": bool(resolved is not None and resolved in off),
            }
        )
    h0 = quietest_hour(hour_counts)
    talks = _assign_talks(raw)
    rows = [
        CultureRow(
            message_id=item["message_id"],
            revision_id=item["revision_id"],
            conversation_id=item["conversation_id"],
            external_id=item["external_id"],
            sender_id=item["sender_id"],
            sent_at=item["sent_at"],
            reply_to_external_id=item["reply_to_external_id"],
            body=item["body"],
            own=item["own"],
            lemmas=item["lemmas"],
            spans=item["spans"],
            forwarded=item["forwarded"],
            activity_day=activity_day(item["sent_at"], h0),
            talk_id=talks[item["message_id"]],
            profile_off=item["profile_off"],
        )
        for item in raw
    ]
    raw.clear()
    return rows


def _assign_talks(raw: list[dict[str, Any]]) -> dict[str, str]:
    by_conv: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in raw:
        by_conv[item["conversation_id"]].append(item)
    talk_of: dict[str, str] = {}
    for items in by_conv.values():
        ext_to_id = {item["external_id"]: item["message_id"] for item in items}
        messages = [
            ChatMessage(
                id=item["message_id"],
                sender=item["sender_id"],
                at=item["sent_at"],
                text=item["own"],
                reply_to=ext_to_id.get(item["reply_to_external_id"] or ""),
                forwarded=item["forwarded"],
            )
            for item in items
        ]
        for talk in group_talks(messages):
            for message_id in talk.message_ids:
                talk_of[message_id] = talk.id
    return talk_of


def _char_trigrams(text: str) -> set[str]:
    folded = nfc(text).casefold()
    if len(folded) < 3:
        return {folded} if folded else set()
    return {folded[index : index + 3] for index in range(len(folded) - 2)}


def _jaccard(left: str, right: str) -> float:
    a = _char_trigrams(left)
    b = _char_trigrams(right)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _collapse_elong(text: str) -> str:
    if not text:
        return text
    out = [text[0]]
    for char in text[1:]:
        if char != out[-1]:
            out.append(char)
    return "".join(out)


def _diminutive_base(word: str) -> str:
    folded = nfc(word).casefold()
    if not is_diminutive(folded):
        return folded
    for suffix in _DIMIN_SUFFIX:
        if folded.endswith(suffix) and len(folded) - len(suffix) >= 3:
            return folded[: -len(suffix)]
    return folded


def _diminutive_pair(left: str, right: str) -> bool:
    left_parts = left.split(" ")
    right_parts = right.split(" ")
    if left_parts[1:] != right_parts[1:]:
        return False
    head_l, head_r = left_parts[0], right_parts[0]
    if head_l == head_r:
        return False
    if not (is_diminutive(head_l) or is_diminutive(head_r)):
        return False
    base_l = _diminutive_base(head_l)
    base_r = _diminutive_base(head_r)
    return base_l == base_r or base_l == head_r.casefold() or base_r == head_l.casefold()


def _yo_incompatible(left: str, right: str) -> bool:
    folded_left = nfc(left).casefold()
    folded_right = nfc(right).casefold()
    if folded_left == folded_right:
        return False
    return folded_left.replace("ё", "е") == folded_right.replace("ё", "е")


def _variant_link(left: str, right: str) -> bool:
    if left == right:
        return True
    if _yo_incompatible(left, right):
        return False
    if _jaccard(left, right) >= _JACCARD:
        return True
    if _collapse_elong(left) == _collapse_elong(right) and left != right:
        return True
    return _diminutive_pair(left, right)


def _candidate_variant_pairs(keys: list[str]) -> set[tuple[str, str]]:
    buckets: dict[str, list[str]] = defaultdict(list)
    trigram_df: dict[str, int] = defaultdict(int)
    key_grams: list[tuple[str, tuple[str, ...]]] = []
    for key in keys:
        buckets["e:" + _collapse_elong(key)].append(key)
        head, _, rest = key.partition(" ")
        buckets["d:" + _diminutive_base(head) + "|" + rest].append(key)
        grams = tuple(_char_trigrams(key))
        key_grams.append((key, grams))
        for gram in grams:
            trigram_df[gram] += 1
    rare_cut = max(2, len(keys) // 8)
    for key, grams in key_grams:
        rare = [gram for gram in grams if trigram_df[gram] <= rare_cut]
        chosen = rare or sorted(grams)[:2]
        for gram in chosen:
            buckets["t:" + gram].append(key)
    del key_grams
    pairs: set[tuple[str, str]] = set()
    for group in buckets.values():
        uniq = sorted(set(group))
        if len(uniq) < 2 or len(uniq) > 40:
            continue
        for index, left in enumerate(uniq):
            for right in uniq[index + 1 :]:
                pairs.add((left, right))
    return pairs


def _ngrams(row: CultureRow, n_max: int = 4) -> list[tuple[str, int, int]]:
    grams: list[tuple[str, int, int]] = []
    spans = row.spans
    for size in range(1, n_max + 1):
        for index in range(len(spans) - size + 1):
            lemmas = [spans[index + offset][2] for offset in range(size)]
            if size == 1 and (lemmas[0].casefold() in _STOP or len(lemmas[0]) < 4):
                continue
            key = " ".join(lemmas)
            if len(key) > 160:
                continue
            grams.append((key, spans[index][0], spans[index + size - 1][1]))
    return grams


def _half_life(daily: dict[int, int], peak_day: int, peak: int) -> int | None:
    if peak <= 0:
        return None
    threshold = peak / 2.0
    later = sorted(day for day in daily if day > peak_day)
    for day in later:
        window = sum(daily.get(day + offset, 0) for offset in range(7))
        if window <= threshold:
            return day - peak_day
    return None


def _lifecycle(
    *,
    first_day: int,
    last_day: int,
    snapshot_last: int,
    peak_day: int,
    peak: int,
    daily: dict[int, int],
    adopters: int,
) -> str:
    silent_gap = 21
    revived = False
    days = sorted(daily)
    for index in range(1, len(days)):
        if days[index] - days[index - 1] > silent_gap and days[index] > peak_day:
            revived = True
            break
    recent = sum(count for day, count in daily.items() if day >= snapshot_last - 13)
    earlier = sum(count for day, count in daily.items() if day < snapshot_last - 13)
    if revived and recent > 0:
        return "revived"
    if peak_day <= last_day and recent * 2 <= max(peak, 1) and snapshot_last - peak_day >= 14:
        return "fading"
    if adopters >= 3 and (last_day - first_day) >= 14 and earlier > 0:
        return "established"
    return "emerging"


def visible_adopters(
    sender_ids: set[str | None],
    *,
    hidden: set[str],
    live: set[str],
    profile_off_rows: set[str],
) -> list[str]:
    blocked = hidden | profile_off_rows
    return sorted(
        person
        for person in sender_ids
        if person_visible(person, blocked, live)
    )


def compute_phrase_lineages(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    rows: Sequence[CultureRow] | None = None,
) -> list[dict[str, Any]]:
    scanned = (
        scan_snapshot_rows(session, corpus_id, snapshot_id) if rows is None else rows
    )
    rows = [row for row in scanned if not row.forwarded and row.own]
    if not rows:
        return []
    hidden = hidden_person_ids(session, corpus_id)
    live = live_participant_ids(session, corpus_id)
    snapshot_last = max(row.activity_day for row in rows)
    interned: dict[str, str] = {}

    def intern(value: str) -> str:
        found = interned.get(value)
        if found is None:
            interned[value] = value
            return value
        return found

    speaker_index: dict[str, int] = {}
    talk_index: dict[str, int] = {}

    def _bit(index_map: dict[str, int], value: str) -> int:
        found = index_map.get(value)
        if found is None:
            found = len(index_map)
            index_map[value] = found
        return 1 << found

    key_count: dict[str, int] = defaultdict(int)
    key_speakers: dict[str, int] = defaultdict(int)
    key_talks: dict[str, int] = defaultdict(int)
    for row in rows:
        seen: set[str] = set()
        for key, _start, _end in _ngrams(row):
            key = intern(key)
            if key in seen:
                continue
            seen.add(key)
            key_count[key] += 1
            if row.sender_id is not None:
                key_speakers[key] |= _bit(speaker_index, row.sender_id)
            key_talks[key] |= _bit(talk_index, row.talk_id)
    keys = sorted(key_count)
    parent = {key: key for key in keys}
    members_of: dict[str, set[str]] = {}

    def find(key: str) -> str:
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    def cluster_members(root: str) -> set[str]:
        found = members_of.get(root)
        return found if found is not None else {root}

    for left, right in sorted(_candidate_variant_pairs(keys)):
        if not _variant_link(left, right):
            continue
        root_l, root_r = find(left), find(right)
        if root_l == root_r:
            continue
        left_members = cluster_members(root_l)
        right_members = cluster_members(root_r)
        if any(
            _yo_incompatible(member_l, member_r)
            for member_l in left_members
            for member_r in right_members
        ):
            continue
        keep, drop = (root_l, root_r) if root_l < root_r else (root_r, root_l)
        parent[drop] = keep
        members_of[keep] = left_members | right_members
        members_of.pop(drop, None)
    clusters: dict[str, list[str]] = defaultdict(list)
    for key in keys:
        clusters[find(key)].append(key)

    candidate_clusters: dict[str, list[str]] = {}
    candidate_keys: set[str] = set()
    for root, members in clusters.items():
        members = sorted(members)
        count_sum = sum(key_count[key] for key in members)
        speakers_bits = 0
        talks_bits = 0
        for key in members:
            speakers_bits |= key_speakers[key]
            talks_bits |= key_talks[key]
        if (
            count_sum < _MIN_USES
            or speakers_bits.bit_count() < _MIN_PEOPLE
            or talks_bits.bit_count() < _MIN_TALKS
        ):
            continue
        candidate_clusters[root] = members
        candidate_keys.update(members)
    del key_count, key_speakers, key_talks, clusters, speaker_index, talk_index

    uses: dict[str, list[tuple[CultureRow, int, int]]] = defaultdict(list)
    if candidate_keys:
        for row in rows:
            seen_keys: set[str] = set()
            for key, start, end in _ngrams(row):
                key = interned.get(key, key)
                if key not in candidate_keys or key in seen_keys:
                    continue
                seen_keys.add(key)
                uses[key].append((row, start, end))

    cards: list[dict[str, Any]] = []
    for root, members in candidate_clusters.items():
        hits: list[tuple[CultureRow, int, int, str]] = []
        seen_msg: set[str] = set()
        for key in members:
            for row, start, end in uses[key]:
                if row.message_id in seen_msg:
                    continue
                seen_msg.add(row.message_id)
                hits.append((row, start, end, key))
        hits.sort(key=lambda item: (item[0].sent_at, item[0].message_id))
        if len(hits) < _MIN_USES:
            continue
        people = {row.sender_id for row, *_ in hits if row.sender_id is not None}
        talks = {row.talk_id for row, *_ in hits}
        if len(people) < _MIN_PEOPLE or len(talks) < _MIN_TALKS:
            continue
        origin_row, origin_start, origin_end, _origin_key = hits[0]
        origin_person = origin_row.sender_id
        if not person_visible(origin_person, hidden, live) or origin_row.profile_off:
            origin_person = None
        daily: dict[int, int] = defaultdict(int)
        for row, *_ in hits:
            daily[row.activity_day] += 1
        peak_day = min(daily, key=lambda day: (-daily[day], day))
        peak = daily[peak_day]
        first_day = hits[0][0].activity_day
        last_day = hits[-1][0].activity_day
        adopters = visible_adopters(
            {row.sender_id for row, *_ in hits},
            hidden=hidden,
            live=live,
            profile_off_rows={
                row.sender_id
                for row, *_ in hits
                if row.profile_off and row.sender_id
            },
        )
        origin_talk = origin_row.talk_id
        cross_talks = sorted(talk for talk in talks if talk != origin_talk)
        evidence_spans = [
            {
                "message_id": row.message_id,
                "revision_id": row.revision_id,
                "start": start,
                "end": end,
            }
            for row, start, end, _key in hits[:_EVIDENCE_CAP]
        ]
        phrase_key = members[0] if root not in members else root
        if len(phrase_key) > 160:
            phrase_key = phrase_key[:160]
        cards.append(
            {
                "phrase_key": phrase_key,
                "variant_keys": members,
                "origin_message_id": origin_row.message_id,
                "origin_revision_id": origin_row.revision_id,
                "origin_span_start": origin_start,
                "origin_span_end": origin_end,
                "origin_participant_id": origin_person,
                "state_lifecycle": _lifecycle(
                    first_day=first_day,
                    last_day=last_day,
                    snapshot_last=snapshot_last,
                    peak_day=peak_day,
                    peak=peak,
                    daily=dict(daily),
                    adopters=len(adopters),
                ),
                "peak_day": peak_day,
                "evidence": {
                    "uses": len(hits),
                    "adopters": adopters,
                    "adopter_count": len(adopters),
                    "unresolved_uses": sum(1 for row, *_ in hits if row.sender_id is None),
                    "profile_off_uses": sum(1 for row, *_ in hits if row.profile_off),
                    "talks": len(talks),
                    "cross_talk_spread": len(cross_talks),
                    "lifespan_days": last_day - first_day,
                    "half_life_days": _half_life(dict(daily), peak_day, peak),
                    "first_day": first_day,
                    "last_day": last_day,
                    "spans": evidence_spans,
                },
            }
        )
    cards.sort(key=lambda item: item["phrase_key"])
    return cards
