"""F-5 pairs, trajectory path, community contributions, and P-18 stories.

Reads snapshot-pinned ``person_message_facts`` and ``own_text()``. Unresolved
senders, ``profile_off``, and W-7 reserved holdouts never enter person returns.
Period trajectories use Kitagawa common-support decomposition and Manski bounds.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta
from fractions import Fraction
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from chat_rules.questions import URL

from ..excluded_people import excluded_participants
from ..identity import CONFIRMED_LINKS, active_linked_clusters
from ..investigations import StratumInput, compute_comparison_result
from ..models import (
    Conversation,
    CorpusSnapshot,
    Message,
    MessageRevision,
    Participant,
    PersonMessageFact,
    PersonProfileSettings,
    PortraitTrial,
    SnapshotMessageRevision,
)
from ..person_rules.days import day_floor
from ..shared_rules.morphology import get_morph_analyzer, lemma_pos, nfc_casefold
from ..shared_rules.own_words import own_text
from ._common import canonical_map
from .gate import KIND_QUESTION, KIND_REPLY
from .message_facts import own_words_of
from .scan import ArchiveScan, ScanRow, ScanScopeError, as_utc, scan_snapshot

STORY_GAP = timedelta(minutes=5)
PAIR_MIN_DAYS = 30
CONTRIB_MIN_DAYS = 5
PATH_MIN_DAYS = 8
STORY_MIN_WORDS = 40
STORY_MIN_PAST = 3
COINAGE_OTHERS = 3
COINAGE_LATER_DAYS = 3
_WORD = re.compile(r"\w+", re.UNICODE)
_DATE = re.compile(r"\b\d{1,2}[./-]\d{1,2}(?:[./-]\d{2,4})?\b")
_FIRST_PERSON_WINDOW = 4


class StoriesScopeError(LookupError):
    """Missing or foreign corpus, snapshot, or participant."""


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text or "")


def _require_scope(
    session: Session, corpus_id: str, snapshot_id: str, participant_id: str
) -> Participant:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        raise StoriesScopeError("snapshot_not_found")
    participant = session.get(Participant, participant_id)
    if participant is None or participant.corpus_id != corpus_id:
        raise StoriesScopeError("participant_not_found")
    return participant


def _profile_off(session: Session, corpus_id: str, participant_id: str) -> bool:
    row = session.execute(
        select(PersonProfileSettings.profile_off).where(
            PersonProfileSettings.corpus_id == corpus_id,
            PersonProfileSettings.participant_id == participant_id,
        )
    ).first()
    return bool(row is not None and row[0])


def _reserved(session: Session, corpus_id: str, snapshot_id: str, participant_id: str) -> bool:
    row = session.execute(
        select(PortraitTrial.id).where(
            PortraitTrial.corpus_id == corpus_id,
            PortraitTrial.snapshot_id == snapshot_id,
            PortraitTrial.participant_id == participant_id,
            PortraitTrial.state == "reserved",
        )
    ).first()
    return row is not None


def _canonical_map(session: Session, corpus_id: str) -> dict[str, str]:
    return canonical_map(session, corpus_id)


def _canon(mapping: dict[str, str], participant_id: str | None) -> str | None:
    if participant_id is None:
        return None
    return mapping.get(participant_id, participant_id)


def _expand_hidden_partners(
    session: Session, corpus_id: str, mapping: dict[str, str], hidden: set[str]
) -> set[str]:
    clusters = active_linked_clusters(session, corpus_id, kinds=CONFIRMED_LINKS)
    expanded = set(hidden)
    for participant_id in hidden:
        expanded.add(_canon(mapping, participant_id) or participant_id)
        members = clusters.get(participant_id)
        if not members:
            continue
        expanded.update(members)
        for member in members:
            expanded.add(_canon(mapping, member) or member)
    return expanded


def _suppressed_payload(
    corpus_id: str, snapshot_id: str, participant_id: str, reason: str
) -> dict[str, Any]:
    return {
        "corpus_id": corpus_id,
        "snapshot_id": snapshot_id,
        "participant_id": participant_id,
        "reason": reason,
        "pairs": [],
        "path": None,
        "contributions": [],
        "stories": [],
        "findings": [],
    }


def _span_ref(row: ScanRow, own: str) -> dict[str, Any]:
    text = _nfc(row.text)
    start = text.find(own) if own else 0
    if start < 0:
        start = 0
    end = min(len(text), start + max(len(own), 1 if text else 0))
    if end <= start:
        end = min(len(text), start + 1) if text else 0
    return {
        "message_id": row.message_id,
        "revision_id": row.revision_id,
        "span_start": start,
        "span_end": end,
    }


def _load_joined(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    archive_scan: ArchiveScan | None = None,
) -> list[tuple[PersonMessageFact, ScanRow]]:
    try:
        scan = archive_scan if archive_scan is not None else scan_snapshot(
            session, corpus_id, snapshot_id
        )
    except ScanScopeError as exc:
        raise StoriesScopeError("snapshot_not_found") from exc
    if scan.corpus_id != corpus_id or scan.snapshot_id != snapshot_id:
        raise StoriesScopeError("snapshot_not_found")
    facts = {
        fact.message_id: fact
        for fact in session.execute(
            select(PersonMessageFact).where(
                PersonMessageFact.corpus_id == corpus_id,
                PersonMessageFact.snapshot_id == snapshot_id,
            )
        ).scalars()
    }
    joined: list[tuple[PersonMessageFact, ScanRow]] = []
    for row in scan.rows:
        fact = facts.get(row.message_id)
        if fact is None:
            continue
        if fact.corpus_id != corpus_id or fact.snapshot_id != snapshot_id:
            continue
        joined.append((fact, row))
    joined.sort(key=lambda item: (as_utc(item[1].sent_at), item[1].message_id))
    return joined


def _reply_targets(
    session: Session, corpus_id: str, snapshot_id: str, rows: list[ScanRow]
) -> dict[str, str | None]:
    by_ext = {(row.conversation_id, row.external_id): row for row in rows}
    targets: dict[str, str | None] = {}
    for row in rows:
        if not row.reply_to_external_id:
            targets[row.message_id] = None
            continue
        parent = by_ext.get((row.conversation_id, row.reply_to_external_id))
        targets[row.message_id] = parent.sender_id if parent is not None else None
    # Composite isolation: confirm revisions stay pinned to this snapshot.
    pinned = {
        item[0]
        for item in session.execute(
            select(SnapshotMessageRevision.message_id)
            .join(Message, Message.id == SnapshotMessageRevision.message_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(
                MessageRevision,
                (MessageRevision.id == SnapshotMessageRevision.revision_id)
                & (MessageRevision.message_id == Message.id),
            )
            .where(
                SnapshotMessageRevision.snapshot_id == snapshot_id,
                Conversation.corpus_id == corpus_id,
            )
        ).all()
    }
    return {mid: sender for mid, sender in targets.items() if mid in pinned}


def _morph_parse(token: str, cache: dict[str, Any] | None = None) -> Any:
    if cache is not None:
        cached = cache.get(token)
        if cached is not None:
            return cached
    parsed = get_morph_analyzer().parse(token)
    if cache is not None:
        cache[token] = parsed
    return parsed


def _known_lemma(
    token: str,
    *,
    cache: dict[str, bool] | None = None,
    parse_cache: dict[str, Any] | None = None,
) -> bool:
    if cache is not None and token in cache:
        return cache[token]
    parsed = _morph_parse(token, parse_cache)
    known = bool(parsed and parsed[0].is_known)
    if cache is not None:
        cache[token] = known
    return known


def _story_turns(
    rows: list[tuple[PersonMessageFact, ScanRow]],
) -> list[list[tuple[PersonMessageFact, ScanRow]]]:
    turns: list[list[tuple[PersonMessageFact, ScanRow]]] = []
    current: list[tuple[PersonMessageFact, ScanRow]] = []
    for item in rows:
        _fact, row = item
        if row.sender_id is None or row.is_forwarded:
            if current:
                turns.append(current)
                current = []
            continue
        if not current:
            current = [item]
            continue
        prev = current[-1][1]
        same = prev.sender_id == row.sender_id
        close = as_utc(row.sent_at) - as_utc(prev.sent_at) <= STORY_GAP
        if same and close:
            current.append(item)
        else:
            turns.append(current)
            current = [item]
    if current:
        turns.append(current)
    return turns


def _first_person_past_verbs(
    text: str, parse_cache: dict[str, Any] | None = None
) -> int:
    tokens = _WORD.findall(_nfc(text))
    count = 0
    for index, token in enumerate(tokens):
        folded = token.casefold()
        _lemma, pos = lemma_pos(nfc_casefold(folded))
        if pos != "VERB":
            continue
        parsed_rows = _morph_parse(folded, parse_cache)
        parsed = parsed_rows[0] if parsed_rows else None
        if parsed is None or parsed.tag.POS != "VERB" or "past" not in parsed.tag:
            continue
        start = max(0, index - _FIRST_PERSON_WINDOW)
        window = tokens[start : index + _FIRST_PERSON_WINDOW + 1]
        if any(item.casefold() == "я" for item in window):
            count += 1
    return count


def _turn_is_story(
    turn: list[tuple[PersonMessageFact, ScanRow]],
    parse_cache: dict[str, Any] | None = None,
) -> bool:
    if any(row.is_forwarded for _fact, row in turn):
        return False
    own = " ".join(own_words_of(row) for _fact, row in turn)
    text = _nfc(own)
    words = _WORD.findall(text)
    if len(words) < STORY_MIN_WORDS:
        return False
    return _first_person_past_verbs(text, parse_cache) >= STORY_MIN_PAST


def _story_dates_and_links(turn: list[tuple[PersonMessageFact, ScanRow]]) -> dict[str, Any]:
    dates = sorted({as_utc(row.sent_at).date().isoformat() for _fact, row in turn})
    links: list[str] = []
    evidence: list[dict[str, Any]] = []
    for _fact, row in turn:
        own = own_text(
            row.text,
            forwarded=row.is_forwarded,
            spans=row.spans if isinstance(row.spans, list) else (),
        ) or own_words_of(row)
        evidence.append(_span_ref(row, own))
        for match in URL.finditer(_nfc(row.text)):
            href = match.group(0)
            parsed = urlparse(href if "://" in href else f"https://{href}")
            host = parsed.netloc or href
            if host and host not in links:
                links.append(host)
        for match in _DATE.finditer(_nfc(own)):
            stamp = match.group(0)
            if stamp not in dates:
                dates.append(stamp)
    return {"dates": dates, "links": links, "evidence": evidence}


def _half_year(moment) -> str:
    utc = as_utc(moment)
    half = 1 if utc.month <= 6 else 2
    return f"{utc.year:04d}-H{half}"


def _month_key(moment) -> str:
    utc = as_utc(moment)
    return f"{utc.year:04d}-{utc.month:02d}"


def _talk_size_band(size: int) -> str:
    if size <= 2:
        return "talk_small"
    if size <= 5:
        return "talk_mid"
    return "talk_large"


def _day_band(moment: Any) -> str:
    return "weekend" if as_utc(moment).weekday() >= 5 else "weekday"


def _hour_band(moment: Any) -> str:
    hour = as_utc(moment).hour
    if hour < 12:
        return "morning"
    if hour < 18:
        return "afternoon"
    return "evening"


def _path_stratum_key(fact: PersonMessageFact, row: ScanRow, talk_sizes: dict[str, int]) -> str:
    size = talk_sizes.get(fact.talk_id, 1)
    return f"{_talk_size_band(size)}|{_day_band(row.sent_at)}|{_hour_band(row.sent_at)}"


def _fraction_number(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(Fraction(text))
    except (ValueError, ZeroDivisionError):
        try:
            return float(text)
        except ValueError:
            return None


def _kitagawa_path(
    early: dict[str, list[int]], late: dict[str, list[int]]
) -> dict[str, Any] | None:
    """Each mapping value is [eligible, confirmed, unresolved] for one real stratum."""
    if not early or not late:
        return None

    def strata(rows: dict[str, list[int]]) -> list[StratumInput]:
        out: list[StratumInput] = []
        for key in sorted(rows):
            eligible, confirmed, unresolved = rows[key]
            if eligible <= 0:
                continue
            confirmed = min(confirmed, eligible)
            unresolved = min(unresolved, max(0, eligible - confirmed))
            out.append(
                StratumInput(
                    stratum_key=key,
                    label=key,
                    eligible=eligible,
                    confirmed=confirmed,
                    unresolved=unresolved,
                )
            )
        return out

    before = strata(early)
    after = strata(late)
    if not before or not after:
        return None
    try:
        result, _warnings = compute_comparison_result(before, after)
    except Exception as exc:
        return {
            "available": False,
            "reason": "kitagawa_failed",
            "error_type": type(exc).__name__,
        }
    return result


@dataclass(slots=True)
class F5SnapshotScan:
    """Snapshot-level F5 inputs shared across participants and portrait GET."""

    corpus_id: str
    snapshot_id: str
    mapping: dict[str, str]
    hidden_partners: set[str]
    joined: list[tuple[PersonMessageFact, ScanRow]]
    rows: list[ScanRow]
    targets: dict[str, str | None]
    resolved: list[tuple[PersonMessageFact, ScanRow, str]]
    answers_by_question: dict[str, set[str]]
    answer_rows: list[tuple[PersonMessageFact, ScanRow, str]]
    first_use: dict[str, tuple[int, str, ScanRow, PersonMessageFact]]
    later_users: dict[str, dict[str, set[int]]]
    forwarded_tokens: set[str]
    first_seen: dict[str, Any]
    last_seen: dict[str, Any]
    person_tokens: dict[str, set[str]]
    person_days: dict[str, set[int]]
    replies_received: dict[str, int]
    month_activity: dict[str, dict[str, list[int]]]
    archive_end: Any
    talk_sizes: dict[str, int]
    parent_id_by_message: dict[str, str | None]
    own_rows_by_person: dict[str, list[tuple[PersonMessageFact, ScanRow]]]


def load_f5_scan(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    archive_scan: ArchiveScan | None = None,
) -> F5SnapshotScan:
    """Load snapshot-wide F5 facts once for reuse across people and portraits."""
    mapping = _canonical_map(session, corpus_id)
    hidden_partners = set(excluded_participants(session, corpus_id))
    hidden_partners.update(
        session.scalars(
            select(PersonProfileSettings.participant_id).where(
                PersonProfileSettings.corpus_id == corpus_id,
                PersonProfileSettings.profile_off.is_(True),
            )
        )
    )
    hidden_partners.update(
        session.scalars(
            select(PortraitTrial.participant_id).where(
                PortraitTrial.corpus_id == corpus_id,
                PortraitTrial.snapshot_id == snapshot_id,
                PortraitTrial.state == "reserved",
            )
        )
    )
    hidden_partners = _expand_hidden_partners(
        session, corpus_id, mapping, hidden_partners
    )
    joined = _load_joined(session, corpus_id, snapshot_id, archive_scan)
    rows = [row for _fact, row in joined]
    targets = _reply_targets(session, corpus_id, snapshot_id, rows)
    resolved: list[tuple[PersonMessageFact, ScanRow, str]] = []
    for fact, row in joined:
        sender = _canon(mapping, row.sender_id)
        if sender is None:
            continue
        resolved.append((fact, row, sender))

    answers_by_question: dict[str, set[str]] = defaultdict(set)
    question_ids = {
        row.message_id
        for fact, row, _sender in resolved
        if fact.kinds & KIND_QUESTION
    }
    by_ext = {(row.conversation_id, row.external_id): row for _fact, row, _sender in resolved}
    parent_id_by_message: dict[str, str | None] = {}
    answer_rows: list[tuple[PersonMessageFact, ScanRow, str]] = []
    own_rows_by_person: dict[str, list[tuple[PersonMessageFact, ScanRow]]] = defaultdict(list)
    for fact, row, sender in resolved:
        own_rows_by_person[sender].append((fact, row))
        parent_id = None
        if row.reply_to_external_id:
            parent = by_ext.get((row.conversation_id, row.reply_to_external_id))
            if parent is not None:
                parent_id = parent.message_id
        parent_id_by_message[row.message_id] = parent_id
        if parent_id in question_ids and fact.kinds & KIND_REPLY:
            answers_by_question[parent_id].add(sender)
            answer_rows.append((fact, row, sender))

    first_use: dict[str, tuple[int, str, ScanRow, PersonMessageFact]] = {}
    later_users: dict[str, dict[str, set[int]]] = defaultdict(lambda: defaultdict(set))
    known_lemma_cache: dict[str, bool] = {}
    morph_parse_cache: dict[str, Any] = {}
    forwarded_tokens: set[str] = set()
    first_seen: dict[str, Any] = {}
    last_seen: dict[str, Any] = {}
    person_tokens: dict[str, set[str]] = defaultdict(set)
    person_days: dict[str, set[int]] = defaultdict(set)
    replies_received: dict[str, int] = defaultdict(int)
    month_activity: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))
    talk_sizes: dict[str, int] = defaultdict(int)
    for fact, row, sender in resolved:
        talk_sizes[fact.talk_id] += 1
        first_seen.setdefault(sender, row.sent_at)
        last_seen[sender] = row.sent_at
        person_days[sender].add(fact.day)
        own = _nfc(own_words_of(row)).casefold()
        tokens = _WORD.findall(own)
        person_tokens[sender].update(tokens)
        partner = _canon(mapping, targets.get(row.message_id))
        if partner:
            replies_received[partner] += 1
        month_activity[sender][_month_key(row.sent_at)].append(fact.own_words)
        long_tokens = [tok for tok in tokens if len(tok) >= 4]
        if row.is_forwarded:
            forwarded_tokens.update(long_tokens)
            continue
        for token in long_tokens:
            if _known_lemma(
                token, cache=known_lemma_cache, parse_cache=morph_parse_cache
            ):
                continue
            if token not in first_use:
                first_use[token] = (fact.day, sender, row, fact)
            else:
                origin_day, origin_sender, _origin_row, _origin_fact = first_use[token]
                if sender != origin_sender and fact.day > origin_day:
                    later_users[token][sender].add(fact.day)

    archive_end = max((row.sent_at for _f, row, _s in resolved), default=None)
    return F5SnapshotScan(
        corpus_id=corpus_id,
        snapshot_id=snapshot_id,
        mapping=mapping,
        hidden_partners=hidden_partners,
        joined=joined,
        rows=rows,
        targets=targets,
        resolved=resolved,
        answers_by_question=dict(answers_by_question),
        answer_rows=answer_rows,
        first_use=first_use,
        later_users=later_users,
        forwarded_tokens=forwarded_tokens,
        first_seen=first_seen,
        last_seen=last_seen,
        person_tokens=person_tokens,
        person_days=person_days,
        replies_received=replies_received,
        month_activity=month_activity,
        archive_end=archive_end,
        talk_sizes=dict(talk_sizes),
        parent_id_by_message=parent_id_by_message,
        own_rows_by_person=dict(own_rows_by_person),
    )


def _coerce_f5_scan(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    scan: F5SnapshotScan | ArchiveScan | None,
) -> F5SnapshotScan:
    if isinstance(scan, F5SnapshotScan):
        if scan.corpus_id != corpus_id or scan.snapshot_id != snapshot_id:
            raise StoriesScopeError("snapshot_not_found")
        return scan
    archive_scan = scan if isinstance(scan, ArchiveScan) else None
    if archive_scan is not None and (
        archive_scan.corpus_id != corpus_id or archive_scan.snapshot_id != snapshot_id
    ):
        raise StoriesScopeError("snapshot_not_found")
    return load_f5_scan(session, corpus_id, snapshot_id, archive_scan)


def compute_f5_profile(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    participant_id: str,
    scan: F5SnapshotScan | ArchiveScan | None = None,
) -> dict[str, Any]:
    """Return F-5 pairs, path, contributions, and P-18 stories for one person."""
    _require_scope(session, corpus_id, snapshot_id, participant_id)
    if _profile_off(session, corpus_id, participant_id):
        return _suppressed_payload(corpus_id, snapshot_id, participant_id, "profile_off")
    if participant_id in excluded_participants(session, corpus_id):
        return _suppressed_payload(corpus_id, snapshot_id, participant_id, "excluded")
    if _reserved(session, corpus_id, snapshot_id, participant_id):
        return _suppressed_payload(corpus_id, snapshot_id, participant_id, "reserved")

    loaded = _coerce_f5_scan(session, corpus_id, snapshot_id, scan)
    mapping = loaded.mapping
    canonical = _canon(mapping, participant_id) or participant_id
    hidden_partners = loaded.hidden_partners
    targets = loaded.targets
    resolved = loaded.resolved

    own_rows = list(loaded.own_rows_by_person.get(canonical, ()))
    own_days = {fact.day for fact, _row in own_rows}

    # --- P-13 pairs ---
    pair_days: dict[str, set[int]] = defaultdict(set)
    pair_words: dict[str, list[int]] = defaultdict(list)
    pair_evidence: dict[str, list[dict[str, Any]]] = defaultdict(list)
    usual_words = [fact.own_words for fact, _row in own_rows if fact.own_words > 0]
    usual_median = sorted(usual_words)[len(usual_words) // 2] if usual_words else 0
    for fact, row in own_rows:
        partner = _canon(mapping, targets.get(row.message_id))
        if partner is None or partner == canonical or partner in hidden_partners:
            continue
        pair_days[partner].add(fact.day)
        pair_words[partner].append(fact.own_words)
        if len(pair_evidence[partner]) < 3:
            pair_evidence[partner].append(_span_ref(row, own_words_of(row)))

    pairs: list[dict[str, Any]] = []
    for partner in sorted(pair_days):
        days = len(pair_days[partner])
        words = pair_words[partner]
        median_words = sorted(words)[len(words) // 2] if words else 0
        # Negative pair effects stay hidden.
        if median_words < usual_median:
            continue
        state = "shown" if days >= PAIR_MIN_DAYS else "little_data"
        pairs.append(
            {
                "partner_id": partner,
                "days": days,
                "median_own_words": median_words,
                "wording": "слова",
                "share_hidden": True,
                "state": state,
                "evidence": pair_evidence[partner],
            }
        )

    # --- P-15 contributions ---
    answers_by_question = loaded.answers_by_question
    answer_rows = loaded.answer_rows
    unique_answers: list[dict[str, Any]] = []
    for fact, row, sender in answer_rows:
        if sender != canonical:
            continue
        parent_id = loaded.parent_id_by_message.get(row.message_id)
        if parent_id and answers_by_question.get(parent_id) == {canonical}:
            unique_answers.append(
                {
                    "kind": "unique_answer",
                    "state": "shown",
                    "evidence": [_span_ref(row, own_words_of(row))],
                    "day": fact.day,
                }
            )

    first_use = loaded.first_use
    later_users = loaded.later_users
    forwarded_tokens = loaded.forwarded_tokens
    coinages: list[dict[str, Any]] = []
    for token, (_origin_day, origin_sender, origin_row, origin_fact) in sorted(first_use.items()):
        if origin_sender != canonical:
            continue
        if token in forwarded_tokens:
            continue
        others = later_users.get(token, {})
        later_days = set()
        for days in others.values():
            later_days.update(days)
        if len(others) < COINAGE_OTHERS or len(later_days) < COINAGE_LATER_DAYS:
            continue
        expected = None
        total_msgs = len(resolved)
        own_msgs = len(own_rows)
        if total_msgs:
            expected = own_msgs / total_msgs
        coinages.append(
            {
                "kind": "lexical_coinage",
                "label": "Впервые в архиве встретилось здесь",
                "token": token,
                "later_people": len(others),
                "later_days": len(later_days),
                "expected_share": expected,
                "state": "shown",
                "evidence": [_span_ref(origin_row, own_words_of(origin_row))],
                "day": origin_fact.day,
            }
        )

    contributions = unique_answers + coinages
    if len(own_days) < CONTRIB_MIN_DAYS and contributions:
        for item in contributions:
            item["state"] = "little_data"

    # --- P-16 path ---
    arrivals: dict[str, Any] = {}
    first_seen = loaded.first_seen
    last_seen = loaded.last_seen
    person_tokens = loaded.person_tokens
    replies_received = loaded.replies_received
    month_activity = loaded.month_activity

    cohort_key = _half_year(first_seen[canonical]) if canonical in first_seen else ""
    cohort = [
        pid
        for pid, moment in first_seen.items()
        if _half_year(moment) == cohort_key
    ]
    own_vocab = person_tokens.get(canonical, set())
    distances: list[float] = []
    for pid in cohort:
        other = person_tokens.get(pid, set())
        union = own_vocab | other
        if not union:
            continue
        distances.append(1.0 - (len(own_vocab & other) / len(union)))
    language_distance = (
        sorted(distances)[len(distances) // 2] if distances else None
    )
    centre_values = [replies_received.get(pid, 0) for pid in cohort]
    centre_median = (
        sorted(centre_values)[len(centre_values) // 2] if centre_values else 0
    )
    archive_end = loaded.archive_end
    left = False
    if archive_end is not None and canonical in last_seen:
        left = (as_utc(archive_end) - as_utc(last_seen[canonical])).days >= 30

    months = sorted(month_activity.get(canonical, {}))
    trajectory: list[dict[str, Any]] = []
    for month in months:
        words = month_activity[canonical][month]
        trajectory.append(
            {
                "period": month,
                "messages": len(words),
                "own_words": sum(words),
            }
        )
    kitagawa = None
    own_day_keys = sorted(own_days)
    if len(own_day_keys) >= 2:
        split_day = own_day_keys[len(own_day_keys) // 2]
        talk_sizes = loaded.talk_sizes
        early_strata: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
        late_strata: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
        for fact, row, sender in resolved:
            if sender != canonical:
                continue
            key = _path_stratum_key(fact, row, talk_sizes)
            bucket = early_strata if fact.day < split_day else late_strata
            bucket[key][0] += 1
            if fact.kinds & KIND_REPLY:
                bucket[key][1] += 1
        kitagawa = _kitagawa_path(dict(early_strata), dict(late_strata))

    path_state = "shown" if len(own_days) >= max(PATH_MIN_DAYS, day_floor(0.2)) else "little_data"
    path = {
        "arrival": as_utc(first_seen[canonical]).date().isoformat()
        if canonical in first_seen
        else None,
        "cohort": cohort_key,
        "language_distance": language_distance,
        "centre_replies": replies_received.get(canonical, 0),
        "cohort_centre_median": centre_median,
        "leaving_observed": left,
        "leaving_forecast": None,
        "trajectory": trajectory,
        "kitagawa": kitagawa,
        "manski": None
        if (
            not kitagawa
            or (
                isinstance(kitagawa, dict)
                and (
                    kitagawa.get("available") is False
                    or kitagawa.get("reason") == "kitagawa_failed"
                )
            )
        )
        else {
            "lower": _fraction_number(
                (kitagawa.get("missingness_bounds") or {}).get("diff_lower")
            ),
            "upper": _fraction_number(
                (kitagawa.get("missingness_bounds") or {}).get("diff_upper")
            ),
        },
        "state": path_state,
        "evidence": [_span_ref(row, own_words_of(row)) for _fact, row in own_rows[:3]],
    }
    arrivals["cohort_size"] = len(cohort)

    # --- P-18 stories ---
    stories: list[dict[str, Any]] = []
    story_parse_cache: dict[str, Any] = {}
    for turn in _story_turns(own_rows):
        if not _turn_is_story(turn, story_parse_cache):
            continue
        meta = _story_dates_and_links(turn)
        stories.append(
            {
                "kind": "story",
                "dates": meta["dates"],
                "links": meta["links"],
                "evidence": meta["evidence"],
                "state": "shown",
            }
        )

    findings: list[dict[str, Any]] = []
    shown_pairs = [item for item in pairs if item["state"] == "shown"]
    if shown_pairs:
        findings.append(
            {
                "id": f"pair:{canonical}",
                "kind": "pair",
                "state": "shown",
                "payload": {"pairs": len(shown_pairs)},
                "evidence": shown_pairs[0]["evidence"],
            }
        )
    if path_state == "shown":
        findings.append(
            {
                "id": f"path:{canonical}",
                "kind": "path",
                "state": "shown",
                "payload": path,
                "evidence": path["evidence"],
            }
        )
    shown_contrib = [item for item in contributions if item["state"] == "shown"]
    if shown_contrib:
        findings.append(
            {
                "id": f"contrib:{canonical}",
                "kind": "contribution",
                "state": "shown",
                "payload": {"count": len(shown_contrib)},
                "evidence": shown_contrib[0]["evidence"],
            }
        )
    if stories:
        findings.append(
            {
                "id": f"story:{canonical}",
                "kind": "story",
                "state": "shown",
                "payload": {"count": len(stories)},
                "evidence": stories[0]["evidence"],
            }
        )

    return {
        "corpus_id": corpus_id,
        "snapshot_id": snapshot_id,
        "participant_id": participant_id,
        "canonical_id": canonical,
        "reason": None,
        "pairs": pairs,
        "path": path,
        "contributions": contributions,
        "stories": stories,
        "findings": findings,
        "own_days": len(own_days),
        "unresolved_excluded": True,
    }


__all__ = [
    "PAIR_MIN_DAYS",
    "STORY_GAP",
    "F5SnapshotScan",
    "StoriesScopeError",
    "compute_f5_profile",
    "load_f5_scan",
]
