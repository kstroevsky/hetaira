"""Wave 4/5 closed-table alias index and Track B target resolver.

Confirmed account links only. ``sender_id IS NULL`` stays out of person-level
bindings. Ambiguous hypocoristics and multi-candidate collisions abstain until
Wave 11 CPIE lands. First unique hit wins; message volume never breaks a tie.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..identity import CONFIRMED_LINKS, active_linked_clusters
from ..models import (
    Conversation,
    CorpusSnapshot,
    Message,
    Participant,
    ParticipantIdentity,
    ProfileAliasBinding,
    SnapshotMessageRevision,
    new_id,
)
from .hypocoristics_ru import (
    candidates_for_form,
    canonical_for_unique_form,
    inflect_cases,
    is_ambiguous_form,
    is_canonical_nominative,
    licensed_surfaces,
    lookup_key,
    nfc,
    nominative_form,
)
from .scan import ScanScopeError, require_snapshot

_HANDLE = re.compile(r"@([A-Za-z0-9_]{5,32})")
_TOKEN = re.compile(r"[0-9A-Za-zА-Яа-яЁё]+", re.UNICODE)

METHOD_DIRECT_REPLY = "direct_reply"
METHOD_AT_MENTION = "at_mention"
METHOD_NAME_VOCATIVE = "name_vocative"
METHOD_THIRD_PERSON = "third_person_name"
METHOD_HYPOCORISTIC = "hypocoristic"
METHOD_ALIAS_EXACT = "alias_exact"

CONF_REPLY = 1.00
CONF_MENTION = 0.99
CONF_DISPLAY = 0.95
CONF_OBSERVED = 0.90
CONF_ROSTER = 0.85
CONF_HYPO = 0.80


@dataclass(frozen=True, slots=True)
class AliasHit:
    participant_id: str
    surface_nfc: str
    kind: str
    confidence: float
    method: str


@dataclass(frozen=True, slots=True)
class Resolution:
    target_id: str | None
    method: str | None
    confidence: float
    address_span_start: int | None
    address_span_end: int | None
    audience: str | None
    abstain_reason: str | None


def _canonical_map(session: Session, corpus_id: str) -> dict[str, str]:
    clusters = active_linked_clusters(session, corpus_id, kinds=CONFIRMED_LINKS)
    mapping: dict[str, str] = {}
    for participant_id, members in clusters.items():
        mapping[participant_id] = min(members)
    return mapping


def _canonical(mapping: dict[str, str], participant_id: str) -> str:
    return mapping.get(participant_id, participant_id)


def _participants(session: Session, corpus_id: str) -> list[Participant]:
    return list(
        session.scalars(
            select(Participant)
            .where(Participant.corpus_id == corpus_id)
            .order_by(Participant.id)
        )
    )


def _identities(session: Session, corpus_id: str) -> list[ParticipantIdentity]:
    return list(
        session.scalars(
            select(ParticipantIdentity)
            .where(ParticipantIdentity.corpus_id == corpus_id)
            .order_by(ParticipantIdentity.id)
        )
    )


def _observed_names(
    session: Session, corpus_id: str, snapshot_id: str
) -> dict[str, set[str]]:
    rows = session.execute(
        select(Message.sender_id, Message.raw_metadata)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(
            SnapshotMessageRevision,
            SnapshotMessageRevision.message_id == Message.id,
        )
        .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageRevision.snapshot_id)
        .where(
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            CorpusSnapshot.corpus_id == corpus_id,
            Conversation.corpus_id == corpus_id,
            Message.sender_id.is_not(None),
        )
    )
    observed: dict[str, set[str]] = defaultdict(set)
    for sender_id, metadata in rows:
        if sender_id is None:
            continue
        payload = metadata or {}
        source_name = payload.get("source_sender_name")
        if isinstance(source_name, str) and source_name.strip():
            observed[sender_id].add(nfc(source_name.strip()))
    return observed


def _first_token(name: str) -> str:
    tokens = _TOKEN.findall(nfc(name))
    return tokens[0] if tokens else nfc(name).strip()


def build_alias_bindings(
    session: Session, corpus_id: str, snapshot_id: str
) -> list[ProfileAliasBinding]:
    """Replace snapshot-scoped alias bindings from confirmed participants."""
    require_snapshot(session, corpus_id, snapshot_id)
    session.execute(
        delete(ProfileAliasBinding).where(
            ProfileAliasBinding.corpus_id == corpus_id,
            ProfileAliasBinding.snapshot_id == snapshot_id,
        )
    )
    mapping = _canonical_map(session, corpus_id)
    observed = _observed_names(session, corpus_id, snapshot_id)
    identities = _identities(session, corpus_id)
    identity_by_person: dict[str, list[ParticipantIdentity]] = defaultdict(list)
    for identity in identities:
        identity_by_person[identity.participant_id].append(identity)

    written: list[ProfileAliasBinding] = []
    seen: set[tuple[str, str, str]] = set()

    def add(participant_id: str, surface: str, kind: str) -> None:
        surface_nfc = nfc(surface).strip()
        if not surface_nfc:
            return
        key = (participant_id, surface_nfc, kind)
        if key in seen:
            return
        seen.add(key)
        row = ProfileAliasBinding(
            id=new_id(),
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            participant_id=participant_id,
            surface_nfc=surface_nfc[:240],
            kind=kind,
        )
        session.add(row)
        written.append(row)

    for participant in _participants(session, corpus_id):
        owner = participant.id
        add(owner, participant.display_name, "display_name")
        first = _first_token(participant.display_name)
        if first:
            add(owner, first, "display_name")
        for identity in identity_by_person.get(owner, ()):
            add(owner, identity.display_name, "identity_display")
            add(owner, identity.external_id, "roster_alias")
            handle = identity.external_id
            if handle.startswith("user"):
                add(owner, handle, "roster_alias")
        for name in observed.get(owner, ()):
            add(owner, name, "observed_name")
            token = _first_token(name)
            if token:
                add(owner, token, "observed_name")
        licensed_from = {_first_token(participant.display_name), nfc(participant.display_name)}
        licensed_from.update(observed.get(owner, ()))
        for identity in identity_by_person.get(owner, ()):
            licensed_from.add(_first_token(identity.display_name))
        for name in licensed_from:
            if not name or is_ambiguous_form(name):
                continue
            source_canon = canonical_for_unique_form(name) or nominative_form(name) or name
            for surface in licensed_surfaces(name):
                if is_canonical_nominative(surface) and lookup_key(surface) not in {
                    lookup_key(name),
                    lookup_key(source_canon),
                }:
                    continue
                add(owner, surface, "hypocoristic")
            for surface in inflect_cases(name):
                if is_canonical_nominative(surface) and lookup_key(surface) not in {
                    lookup_key(name),
                    lookup_key(source_canon),
                }:
                    continue
                add(owner, surface, "case_form")
        _ = mapping  # confirmed clusters used at resolve time
    session.flush()
    return written


def _load_bindings(
    session: Session, corpus_id: str, snapshot_id: str
) -> list[ProfileAliasBinding]:
    rows = list(
        session.scalars(
            select(ProfileAliasBinding).where(
                ProfileAliasBinding.corpus_id == corpus_id,
                ProfileAliasBinding.snapshot_id == snapshot_id,
            )
        )
    )
    if rows:
        return rows
    return build_alias_bindings(session, corpus_id, snapshot_id)


def _index_bindings(
    bindings: list[ProfileAliasBinding], mapping: dict[str, str]
) -> dict[str, list[AliasHit]]:
    index: dict[str, list[AliasHit]] = defaultdict(list)
    confidence = {
        "display_name": CONF_DISPLAY,
        "identity_display": CONF_DISPLAY,
        "observed_name": CONF_OBSERVED,
        "roster_alias": CONF_ROSTER,
        "hypocoristic": CONF_HYPO,
        "case_form": CONF_HYPO,
        "group_nickname": 0.75,
    }
    method = {
        "display_name": METHOD_ALIAS_EXACT,
        "identity_display": METHOD_ALIAS_EXACT,
        "observed_name": METHOD_ALIAS_EXACT,
        "roster_alias": METHOD_AT_MENTION,
        "hypocoristic": METHOD_HYPOCORISTIC,
        "case_form": METHOD_HYPOCORISTIC,
        "group_nickname": METHOD_ALIAS_EXACT,
    }
    for row in bindings:
        key = lookup_key(row.surface_nfc)
        index[key].append(
            AliasHit(
                participant_id=_canonical(mapping, row.participant_id),
                surface_nfc=row.surface_nfc,
                kind=row.kind,
                confidence=confidence.get(row.kind, CONF_ROSTER),
                method=method.get(row.kind, METHOD_ALIAS_EXACT),
            )
        )
    return index


def _unique_hit(hits: list[AliasHit]) -> AliasHit | None:
    owners = {hit.participant_id for hit in hits}
    if len(owners) != 1:
        return None
    return max(hits, key=lambda item: item.confidence)


def _display_equals(
    session: Session, corpus_id: str, snapshot_id: str, surface: str
) -> str | None:
    """Ambiguous form resolves only when exactly one display/observed name equals it."""
    key = nfc(surface)
    owners: set[str] = set()
    mapping = _canonical_map(session, corpus_id)
    for participant in _participants(session, corpus_id):
        display = nfc(participant.display_name)
        first = nfc(_first_token(participant.display_name))
        if display == key or first == key:
            owners.add(_canonical(mapping, participant.id))
    for sender_id, names in _observed_names(session, corpus_id, snapshot_id).items():
        if any(nfc(name) == key or nfc(_first_token(name)) == key for name in names):
            owners.add(_canonical(mapping, sender_id))
    if len(owners) != 1:
        return None
    return next(iter(owners))


def lookup_surface(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    surface: str,
    *,
    speaker_id: str | None = None,
) -> AliasHit | None:
    """Resolve one surface. Abstain on ambiguity, collision, or speaker self-hit."""
    surface_nfc = nfc(surface).strip()
    if not surface_nfc:
        return None
    mapping = _canonical_map(session, corpus_id)
    speaker_canon = _canonical(mapping, speaker_id) if speaker_id else None
    if is_ambiguous_form(surface_nfc):
        owner = _display_equals(session, corpus_id, snapshot_id, surface_nfc)
        if owner is None or owner == speaker_canon:
            return None
        return AliasHit(owner, surface_nfc, "display_name", CONF_DISPLAY, METHOD_ALIAS_EXACT)
    bindings = _load_bindings(session, corpus_id, snapshot_id)
    index = _index_bindings(bindings, mapping)
    hits = [
        hit
        for hit in index.get(lookup_key(surface_nfc), ())
        if hit.participant_id != speaker_canon
    ]
    unique = _unique_hit(hits)
    if unique is not None:
        return unique
    # A gendered canonical nominative never expands onto another name's case forms.
    if is_canonical_nominative(surface_nfc):
        return None
    # Case / hypocoristic expansion of the query surface.
    expanded: list[AliasHit] = []
    query_yo = "ё" in lookup_key(surface_nfc)
    query_nomn = nominative_form(surface_nfc)
    for form in inflect_cases(surface_nfc):
        if is_ambiguous_form(form):
            continue
        if ("ё" in lookup_key(form)) != query_yo:
            continue
        if is_canonical_nominative(form) and lookup_key(form) not in {
            lookup_key(surface_nfc),
            lookup_key(query_nomn),
        }:
            continue
        expanded.extend(
            hit
            for hit in index.get(lookup_key(form), ())
            if hit.participant_id != speaker_canon
        )
    return _unique_hit(expanded)


def _reply_target(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    conversation_id: str,
    reply_to_external_id: str | None,
) -> str | None:
    if not reply_to_external_id:
        return None
    row = session.execute(
        select(Message.sender_id, Participant.id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(
            SnapshotMessageRevision,
            SnapshotMessageRevision.message_id == Message.id,
        )
        .outerjoin(
            Participant,
            (Participant.id == Message.sender_id) & (Participant.corpus_id == corpus_id),
        )
        .where(
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            Conversation.corpus_id == corpus_id,
            Message.conversation_id == conversation_id,
            Message.external_id == reply_to_external_id,
        )
    ).first()
    if row is None:
        return None
    sender_id, participant_id = row
    if sender_id is None or participant_id is None:
        return None
    mapping = _canonical_map(session, corpus_id)
    return _canonical(mapping, participant_id)


def _mention_targets(
    session: Session, corpus_id: str, text: str
) -> list[tuple[str, int, int]]:
    identities = _identities(session, corpus_id)
    by_external: dict[str, set[str]] = defaultdict(set)
    mapping = _canonical_map(session, corpus_id)
    for identity in identities:
        by_external[nfc(identity.external_id)].add(_canonical(mapping, identity.participant_id))
        by_external[lookup_key(identity.external_id)].add(
            _canonical(mapping, identity.participant_id)
        )
    found: list[tuple[str, int, int]] = []
    for match in _HANDLE.finditer(text):
        handle = match.group(1)
        owners = by_external.get(nfc(handle)) or by_external.get(lookup_key(handle)) or set()
        if len(owners) == 1:
            found.append((next(iter(owners)), match.start(), match.end()))
    return found


def _name_spans(text: str) -> list[tuple[str, int, int, bool]]:
    """Return (surface, start, end, vocative) for capitalised name-like tokens."""
    spans: list[tuple[str, int, int, bool]] = []
    for match in _TOKEN.finditer(text):
        surface = match.group(0)
        if match.start() > 0 and text[match.start() - 1] == "@":
            continue
        if not nfc(surface)[:1].isupper():
            continue
        after = text[match.end() : match.end() + 1]
        before = text[max(0, match.start() - 1) : match.start()]
        vocative = after in {",", "!"} or before in {","} or match.start() == 0
        spans.append((surface, match.start(), match.end(), vocative))
    return spans


def resolve_track_b_target(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    speaker_id: str,
    conversation_id: str,
    reply_to_external_id: str | None,
    text: str,
) -> Resolution:
    """Resolve a Track B addressee. Abstain rather than guess."""
    body = nfc(text)
    mapping = _canonical_map(session, corpus_id)
    speaker_canon = _canonical(mapping, speaker_id)

    reply_id = _reply_target(
        session, corpus_id, snapshot_id, conversation_id, reply_to_external_id
    )
    if reply_id is not None and reply_id != speaker_canon:
        return Resolution(
            target_id=reply_id,
            method=METHOD_DIRECT_REPLY,
            confidence=CONF_REPLY,
            address_span_start=None,
            address_span_end=None,
            audience="direct_to_target",
            abstain_reason=None,
        )

    mentions = [
        item
        for item in _mention_targets(session, corpus_id, body)
        if item[0] != speaker_canon
    ]
    mention_owners = {item[0] for item in mentions}
    if len(mention_owners) == 1:
        owner, start, end = mentions[0]
        return Resolution(
            target_id=owner,
            method=METHOD_AT_MENTION,
            confidence=CONF_MENTION,
            address_span_start=start,
            address_span_end=end,
            audience="direct_to_target",
            abstain_reason=None,
        )
    if len(mention_owners) > 1:
        return Resolution(None, None, 0.0, None, None, None, "multi_mention")

    vocative_hits: list[tuple[AliasHit, int, int]] = []
    third_hits: list[tuple[AliasHit, int, int]] = []
    abstain_ambiguous = False
    for surface, start, end, vocative in _name_spans(body):
        if is_ambiguous_form(surface) and _display_equals(
            session, corpus_id, snapshot_id, surface
        ) is None:
            abstain_ambiguous = True
            continue
        hit = lookup_surface(
            session, corpus_id, snapshot_id, surface, speaker_id=speaker_id
        )
        if hit is None:
            if is_ambiguous_form(surface) or len(candidates_for_form(surface)) > 1:
                abstain_ambiguous = True
            continue
        if vocative:
            vocative_hits.append((hit, start, end))
        else:
            third_hits.append((hit, start, end))

    def _unique_named(
        items: list[tuple[AliasHit, int, int]], method: str, audience: str
    ) -> Resolution | None:
        owners = {item[0].participant_id for item in items}
        if len(owners) != 1:
            return None
        hit, start, end = items[0]
        return Resolution(
            target_id=hit.participant_id,
            method=method if hit.method != METHOD_HYPOCORISTIC else METHOD_HYPOCORISTIC,
            confidence=hit.confidence,
            address_span_start=start,
            address_span_end=end,
            audience=audience,
            abstain_reason=None,
        )

    if vocative_hits:
        resolved = _unique_named(vocative_hits, METHOD_NAME_VOCATIVE, "direct_to_target")
        if resolved is not None:
            return resolved
        return Resolution(None, None, 0.0, None, None, None, "vocative_collision")
    if third_hits:
        resolved = _unique_named(third_hits, METHOD_THIRD_PERSON, "about_absent")
        if resolved is not None:
            return resolved
        return Resolution(None, None, 0.0, None, None, None, "name_collision")
    if abstain_ambiguous:
        return Resolution(None, None, 0.0, None, None, None, "ambiguous_form")
    return Resolution(None, None, 0.0, None, None, None, "no_target")


def ensure_bindings(session: Session, corpus_id: str, snapshot_id: str) -> None:
    try:
        require_snapshot(session, corpus_id, snapshot_id)
    except ScanScopeError:
        raise
    existing = session.execute(
        select(ProfileAliasBinding.id)
        .where(
            ProfileAliasBinding.corpus_id == corpus_id,
            ProfileAliasBinding.snapshot_id == snapshot_id,
        )
        .limit(1)
    ).first()
    if existing is None:
        build_alias_bindings(session, corpus_id, snapshot_id)


__all__ = [
    "AliasHit",
    "Resolution",
    "build_alias_bindings",
    "ensure_bindings",
    "lookup_surface",
    "resolve_track_b_target",
]
