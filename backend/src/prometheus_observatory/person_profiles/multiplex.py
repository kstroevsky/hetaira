"""Five-layer multiplex graph for one corpus snapshot.

Layers stay separate: reply, co-presence, reaction-semantics, talk-about, and
calibrated stance. Role signatures are dated snapshot positions with volume
caveats. Quartile type names are never written.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import igraph as ig
import numpy as np
from sqlalchemy import delete, inspect, select
from sqlalchemy.orm import Session

from chat_rules.messages import ChatMessage

from ..excluded_people import excluded_participants
from ..identity import CONFIRMED_LINKS, active_linked_clusters
from ..models import (
    Conversation,
    CorpusSnapshot,
    Message,
    MessageRevision,
    MultiplexPairEdge,
    MultiplexRoleSignature,
    Participant,
    PersonProfileSettings,
    PortraitTrial,
    SnapshotMessageReactor,
    SnapshotMessageRevision,
    SnapshotReactionEvent,
    new_id,
)
from ..profiles.resolver import mention_events
from ..shared_rules.own_words import activity_day, quietest_hour
from ..shared_rules.talks import group_talks
from ..tone.reactions import (
    ReactionPairContext,
    build_reaction_pair_context,
    pair_semantics,
)
from ..tone.stance import (
    StanceSnapshotContext,
    build_stance_snapshot_context,
    pair_signs,
)
from ..tone.voice import owner_readings

SEAM_VERSION = "tone-to-profiles@0.3.0"
LAYER_REPLY = "reply"
LAYER_COPRESENCE = "copresence"
LAYER_REACTION = "reaction"
LAYER_TALK_ABOUT = "talk_about"
LAYER_STANCE = "stance"
LAYERS = (
    LAYER_REPLY,
    LAYER_COPRESENCE,
    LAYER_REACTION,
    LAYER_TALK_ABOUT,
    LAYER_STANCE,
)
HARD_POS = frozenset({"хорошо"})
HARD_NEG = frozenset({"плохо"})
FORBIDDEN_ROLE_WORDS = (
    "брокер",
    "broker",
    "лидер",
    "leader",
    "коалиция",
    "coalition",
)
SIGNATURE_KEYS = (
    "multiplex_degree",
    "layer_overlap",
    "versatility",
    "participation",
)
LITTLE_DATA_DAYS = 5
LITTLE_DATA_MESSAGES = 8


class MultiplexScopeError(LookupError):
    """Corpus or snapshot is missing, foreign, or a person id is out of scope."""


@dataclass(frozen=True, slots=True)
class _Msg:
    message_id: str
    conversation_id: str
    external_id: str
    revision_id: str
    sender_id: str | None
    sent_at: datetime
    reply_to: str | None
    text: str


def _as_utc(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


def require_snapshot(session: Session, corpus_id: str, snapshot_id: str) -> CorpusSnapshot:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        raise MultiplexScopeError("snapshot_not_found")
    return snapshot


def require_participant(session: Session, corpus_id: str, participant_id: str) -> Participant:
    person = session.get(Participant, participant_id)
    if person is None or person.corpus_id != corpus_id:
        raise MultiplexScopeError("participant_not_found")
    return person


def _canonical_map(session: Session, corpus_id: str) -> dict[str, str]:
    clusters = active_linked_clusters(session, corpus_id, kinds=CONFIRMED_LINKS)
    return {pid: min(members) for pid, members in clusters.items()}


def _canon(mapping: dict[str, str], participant_id: str | None) -> str | None:
    if participant_id is None:
        return None
    return mapping.get(participant_id, participant_id)


def _cluster_members(session: Session, corpus_id: str) -> dict[str, tuple[str, ...]]:
    mapping = _canonical_map(session, corpus_id)
    buckets: dict[str, set[str]] = defaultdict(set)
    people = session.execute(
        select(Participant.id).where(Participant.corpus_id == corpus_id)
    ).scalars()
    for participant_id in people:
        canon = mapping.get(participant_id, participant_id)
        buckets[canon].add(participant_id)
        buckets[canon].add(canon)
    return {canon: tuple(sorted(members)) for canon, members in buckets.items()}


def _raw_members(
    clusters: dict[str, tuple[str, ...]], canonical_id: str
) -> tuple[str, ...]:
    return clusters.get(canonical_id, (canonical_id,))


def _profile_off_ids(session: Session, corpus_id: str) -> set[str]:
    rows = session.execute(
        select(PersonProfileSettings.participant_id).where(
            PersonProfileSettings.corpus_id == corpus_id,
            PersonProfileSettings.profile_off.is_(True),
        )
    ).all()
    return {row[0] for row in rows}


def _reserved_ids(session: Session, corpus_id: str, snapshot_id: str) -> set[str]:
    rows = session.execute(
        select(PortraitTrial.participant_id).where(
            PortraitTrial.corpus_id == corpus_id,
            PortraitTrial.snapshot_id == snapshot_id,
            PortraitTrial.state == "reserved",
        )
    ).scalars()
    return set(rows)


def suppressed_ids(session: Session, corpus_id: str, snapshot_id: str) -> frozenset[str]:
    hidden = set(excluded_participants(session, corpus_id))
    hidden.update(_profile_off_ids(session, corpus_id))
    hidden.update(_reserved_ids(session, corpus_id, snapshot_id))
    mapping = _canonical_map(session, corpus_id)
    extra = {_canon(mapping, item) for item in hidden}
    hidden.update(item for item in extra if item)
    return frozenset(hidden)


def _table_exists(session: Session, name: str) -> bool:
    return bool(inspect(session.connection()).has_table(name))


def _load_messages(session: Session, corpus_id: str, snapshot_id: str) -> list[_Msg]:
    require_snapshot(session, corpus_id, snapshot_id)
    mapping = _canonical_map(session, corpus_id)
    hidden = suppressed_ids(session, corpus_id, snapshot_id)
    resolved = {
        row[0]
        for row in session.execute(
            select(Participant.id).where(Participant.corpus_id == corpus_id)
        )
    }
    statement = (
        select(
            Message.id,
            Message.conversation_id,
            Message.external_id,
            MessageRevision.id,
            Message.sender_id,
            Message.sent_at,
            Message.reply_to_external_id,
            MessageRevision.text,
            Message.message_type,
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
        .order_by(Message.sent_at.asc(), Message.id.asc())
    )
    rows: list[_Msg] = []
    for item in session.execute(statement):
        (
            message_id,
            conversation_id,
            external_id,
            revision_id,
            sender_id,
            sent_at,
            reply_to,
            text,
            message_type,
        ) = item
        if message_type == "service":
            continue
        sender = sender_id if sender_id in resolved else None
        sender = _canon(mapping, sender)
        if sender is not None and sender in hidden:
            sender = None
        rows.append(
            _Msg(
                message_id=message_id,
                conversation_id=conversation_id,
                external_id=str(external_id),
                revision_id=revision_id,
                sender_id=sender,
                sent_at=_as_utc(sent_at),
                reply_to=reply_to,
                text=text or "",
            )
        )
    return rows


def _hour_zero(rows: Iterable[_Msg]) -> int:
    counts = [0] * 24
    for row in rows:
        if row.sender_id is not None:
            counts[row.sent_at.hour] += 1
    return quietest_hour(counts)


def _visible_people(rows: Iterable[_Msg]) -> list[str]:
    return sorted({row.sender_id for row in rows if row.sender_id is not None})


def _person_days(rows: Iterable[_Msg], h0: int) -> dict[str, set[int]]:
    days: dict[str, set[int]] = defaultdict(set)
    for row in rows:
        if row.sender_id is None:
            continue
        days[row.sender_id].add(activity_day(row.sent_at, h0))
    return days


def _person_volume(rows: Iterable[_Msg]) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for row in rows:
        if row.sender_id is None:
            continue
        counts[row.sender_id] += 1
    return counts


def _edge_payload(
    *,
    src_id: str,
    dst_id: str,
    layer: str,
    weight: float,
    n_events: int,
    n_days: int,
    unresolved_mass: float = 0.0,
    sign: int | None = None,
    sign_basis: str | None = None,
    state: str = "shown",
) -> dict[str, Any]:
    return {
        "src_id": src_id,
        "dst_id": dst_id,
        "layer": layer,
        "weight": float(weight),
        "n_events": int(n_events),
        "n_days": int(n_days),
        "unresolved_mass": float(unresolved_mass),
        "sign": sign,
        "sign_basis": sign_basis,
        "state": state,
    }


def _build_l1(rows: list[_Msg], h0: int) -> list[dict[str, Any]]:
    by_external = {(row.conversation_id, row.external_id): row for row in rows}
    counts: dict[tuple[str, str], int] = defaultdict(int)
    days: dict[tuple[str, str], set[int]] = defaultdict(set)
    for row in rows:
        if row.sender_id is None or not row.reply_to:
            continue
        target = by_external.get((row.conversation_id, row.reply_to))
        if target is None or target.sender_id is None:
            continue
        if row.sender_id == target.sender_id:
            continue
        key = (row.sender_id, target.sender_id)
        counts[key] += 1
        days[key].add(activity_day(row.sent_at, h0))
    edges = []
    for (src_id, dst_id), n_events in sorted(counts.items()):
        edges.append(
            _edge_payload(
                src_id=src_id,
                dst_id=dst_id,
                layer=LAYER_REPLY,
                weight=float(n_events),
                n_events=n_events,
                n_days=len(days[(src_id, dst_id)]),
            )
        )
    return edges


def _talk_index(rows: list[_Msg]) -> dict[str, str]:
    by_external = {(row.conversation_id, row.external_id): row.message_id for row in rows}
    messages = [
        ChatMessage(
            id=row.message_id,
            sender=row.sender_id,
            at=row.sent_at,
            text="",
            reply_to=(
                by_external.get((row.conversation_id, row.reply_to)) if row.reply_to else None
            ),
            topic=row.conversation_id,
            forwarded=False,
        )
        for row in rows
    ]
    mapping: dict[str, str] = {}
    for talk in group_talks(messages):
        for message_id in talk.message_ids:
            mapping[message_id] = talk.id
    return mapping


def _build_l2(rows: list[_Msg], h0: int) -> list[dict[str, Any]]:
    talk_of = _talk_index(rows)
    talk_people: dict[str, set[str]] = defaultdict(set)
    talk_days: dict[tuple[str, str, str], set[int]] = defaultdict(set)
    person_talk_days: dict[tuple[str, str], set[int]] = defaultdict(set)
    for row in rows:
        if row.sender_id is None:
            continue
        talk_id = talk_of.get(row.message_id, row.message_id)
        talk_people[talk_id].add(row.sender_id)
        day = activity_day(row.sent_at, h0)
        person_talk_days[(talk_id, row.sender_id)].add(day)
    talks_of: dict[tuple[str, str], set[str]] = defaultdict(set)
    days_of: dict[tuple[str, str], set[int]] = defaultdict(set)
    for talk_id, people in talk_people.items():
        ordered = sorted(people)
        for index, left in enumerate(ordered):
            for right in ordered[index + 1 :]:
                talks_of[(left, right)].add(talk_id)
                shared_days = person_talk_days[(talk_id, left)] | person_talk_days[(talk_id, right)]
                days_of[(left, right)].update(shared_days)
                talk_days[(talk_id, left, right)].update(shared_days)
    edges = []
    for (left, right), talks in sorted(talks_of.items()):
        n_events = len(talks)
        n_days = len(days_of[(left, right)])
        weight = float(n_events) + (float(n_days) / 1000.0)
        for src_id, dst_id in ((left, right), (right, left)):
            edges.append(
                _edge_payload(
                    src_id=src_id,
                    dst_id=dst_id,
                    layer=LAYER_COPRESENCE,
                    weight=weight,
                    n_events=n_events,
                    n_days=n_days,
                )
            )
    return edges


def _l3_available(session: Session, corpus_id: str, snapshot_id: str) -> bool:
    if not _table_exists(session, "snapshot_message_reactors"):
        return False
    if not _table_exists(session, "snapshot_reaction_events"):
        return False
    reactors = session.execute(
        select(SnapshotMessageReactor.snapshot_id)
        .where(
            SnapshotMessageReactor.corpus_id == corpus_id,
            SnapshotMessageReactor.snapshot_id == snapshot_id,
        )
        .limit(1)
    ).first()
    events = session.execute(
        select(SnapshotReactionEvent.snapshot_id)
        .where(
            SnapshotReactionEvent.corpus_id == corpus_id,
            SnapshotReactionEvent.snapshot_id == snapshot_id,
        )
        .limit(1)
    ).first()
    return reactors is not None or events is not None


def _named_reaction_pairs(
    session: Session, corpus_id: str, snapshot_id: str, hidden: frozenset[str]
) -> set[tuple[str, str]]:
    mapping = _canonical_map(session, corpus_id)
    sender_of = {
        row[0]: _canon(mapping, row[1])
        for row in session.execute(
            select(Message.id, Message.sender_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(
                SnapshotMessageRevision,
                (SnapshotMessageRevision.message_id == Message.id)
                & (SnapshotMessageRevision.snapshot_id == snapshot_id),
            )
            .where(
                SnapshotMessageRevision.snapshot_id == snapshot_id,
                Conversation.corpus_id == corpus_id,
            )
        )
    }
    pairs: set[tuple[str, str]] = set()
    for row in session.scalars(
        select(SnapshotMessageReactor).where(
            SnapshotMessageReactor.corpus_id == corpus_id,
            SnapshotMessageReactor.snapshot_id == snapshot_id,
        )
    ):
        reactor = _canon(mapping, row.participant_id)
        author = sender_of.get(row.message_id)
        if reactor is None or author is None or reactor == author:
            continue
        if reactor in hidden or author in hidden:
            continue
        pairs.add((reactor, author))
    return pairs


def _build_l3(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    hidden: frozenset[str],
    h0: int,
    rows: list[_Msg],
    context: ReactionPairContext | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    if not _l3_available(session, corpus_id, snapshot_id):
        return "unavailable", []
    days = _person_days(rows, h0)
    clusters = _cluster_members(session, corpus_id)
    edges = []
    named_pairs = sorted(_named_reaction_pairs(session, corpus_id, snapshot_id, hidden))
    reaction_context = context or build_reaction_pair_context(session, corpus_id, snapshot_id)
    for reactor_id, author_id in named_pairs:
        n_named = 0
        state = "shown"
        for src_raw in _raw_members(clusters, reactor_id):
            for dst_raw in _raw_members(clusters, author_id):
                if src_raw == dst_raw:
                    continue
                payload = pair_semantics(
                    session,
                    corpus_id,
                    snapshot_id,
                    src_raw,
                    dst_raw,
                    context=reaction_context,
                )
                named = int(payload.get("n_named") or 0)
                if named <= 0 or payload.get("state") == "profile_off":
                    continue
                n_named += named
                state = str(payload.get("state") or state)
        if n_named <= 0:
            continue
        n_days = len(days.get(reactor_id, set()) & days.get(author_id, set())) or len(
            days.get(reactor_id, set())
        )
        edges.append(
            _edge_payload(
                src_id=reactor_id,
                dst_id=author_id,
                layer=LAYER_REACTION,
                weight=float(n_named),
                n_events=n_named,
                n_days=n_days,
                state=state,
            )
        )
    return "available", edges


def _build_l4(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    hidden: frozenset[str],
    h0: int,
    rows: list[_Msg],
) -> list[dict[str, Any]]:
    mapping = _canonical_map(session, corpus_id)
    day_of = {row.message_id: activity_day(row.sent_at, h0) for row in rows}
    counts: dict[tuple[str, str], int] = defaultdict(int)
    days: dict[tuple[str, str], set[int]] = defaultdict(set)
    for event in mention_events(session, corpus_id, snapshot_id):
        speaker = _canon(mapping, event.get("speaker_id"))
        target = _canon(mapping, event.get("target_id"))
        if speaker is None or target is None or speaker == target:
            continue
        if speaker in hidden or target in hidden:
            continue
        if event.get("is_reply_to_target"):
            continue
        key = (speaker, target)
        counts[key] += 1
        day = day_of.get(str(event.get("message_id")))
        if day is not None:
            days[key].add(day)
    edges = []
    for (src_id, dst_id), n_events in sorted(counts.items()):
        edges.append(
            _edge_payload(
                src_id=src_id,
                dst_id=dst_id,
                layer=LAYER_TALK_ABOUT,
                weight=float(n_events),
                n_events=n_events,
                n_days=len(days[(src_id, dst_id)]),
            )
        )
    return edges


def _hard_readings_exist(session: Session, corpus_id: str, snapshot_id: str) -> bool:
    readings = owner_readings(session, corpus_id, snapshot_id, "tone_of_thing")
    for value in readings.values():
        label = str(
            value.get("label")
            or value.get("value")
            or value.get("stance")
            or value.get("evaluation")
            or ""
        )
        if label in HARD_POS or label in HARD_NEG:
            return True
    return False


def _interacting_pairs(rows: list[_Msg]) -> set[tuple[str, str]]:
    by_external = {(row.conversation_id, row.external_id): row for row in rows}
    pairs: set[tuple[str, str]] = set()
    previous: dict[str, _Msg] = {}
    for row in rows:
        prior = previous.get(row.conversation_id)
        previous[row.conversation_id] = row
        if row.sender_id is None:
            continue
        if row.reply_to:
            target = by_external.get((row.conversation_id, row.reply_to))
            if target is not None and target.sender_id and target.sender_id != row.sender_id:
                pairs.add((row.sender_id, target.sender_id))
        if prior is not None and prior.sender_id and prior.sender_id != row.sender_id:
            pairs.add((row.sender_id, prior.sender_id))
    return pairs


def _build_l5(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    hidden: frozenset[str],
    rows: list[_Msg],
    h0: int,
    context: StanceSnapshotContext | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    if not _hard_readings_exist(session, corpus_id, snapshot_id):
        return "unavailable", []
    days = _person_days(rows, h0)
    clusters = _cluster_members(session, corpus_id)
    edges = []
    stance_context = context or build_stance_snapshot_context(session, corpus_id, snapshot_id)
    for src_id, dst_id in sorted(_interacting_pairs(rows)):
        if src_id in hidden or dst_id in hidden:
            continue
        hard_pos = 0
        hard_neg = 0
        weak_pos = 0
        weak_neg = 0
        unresolved = 0
        state = "ok"
        for src_raw in _raw_members(clusters, src_id):
            for dst_raw in _raw_members(clusters, dst_id):
                if src_raw == dst_raw:
                    continue
                payload = pair_signs(
                    session,
                    corpus_id,
                    snapshot_id,
                    src_raw,
                    dst_raw,
                    context=stance_context,
                )
                hard_pos += int(payload.get("hard_pos") or 0)
                hard_neg += int(payload.get("hard_neg") or 0)
                weak_pos += int(payload.get("weak_pos") or 0)
                weak_neg += int(payload.get("weak_neg") or 0)
                unresolved += int(payload.get("unresolved") or 0)
                if payload.get("state") == "ok":
                    state = "ok"
        _folded_weak = weak_pos + weak_neg
        if hard_pos <= 0 and hard_neg <= 0:
            continue
        if hard_pos > hard_neg:
            sign = 1
        elif hard_neg > hard_pos:
            sign = -1
        else:
            sign = 0
        n_events = hard_pos + hard_neg
        n_days = len(days.get(src_id, set()) & days.get(dst_id, set())) or 1
        edges.append(
            _edge_payload(
                src_id=src_id,
                dst_id=dst_id,
                layer=LAYER_STANCE,
                weight=float(n_events),
                n_events=n_events,
                n_days=n_days,
                unresolved_mass=float(unresolved),
                sign=sign,
                sign_basis="hard",
                state=state,
            )
        )
    return "available", edges


def _layer_graph(
    people: list[str], edges: list[dict[str, Any]], *, directed: bool
) -> ig.Graph:
    graph = ig.Graph(directed=directed)
    graph.add_vertices(people)
    index = {name: i for i, name in enumerate(people)}
    seen: set[tuple[str, str]] = set()
    payload = []
    weights = []
    for edge in edges:
        src_id, dst_id = edge["src_id"], edge["dst_id"]
        if src_id not in index or dst_id not in index or src_id == dst_id:
            continue
        key = (src_id, dst_id) if directed else tuple(sorted((src_id, dst_id)))
        if key in seen:
            continue
        seen.add(key)
        payload.append((index[src_id], index[dst_id]))
        weights.append(float(edge["weight"]))
    if payload:
        graph.add_edges(payload)
        graph.es["weight"] = weights
    return graph


def _neighbours(graph: ig.Graph, vertex: int) -> set[int]:
    return set(graph.neighbors(vertex, mode="all"))


def _jaccard(left: set[int], right: set[int]) -> float:
    if not left and not right:
        return 0.0
    union = left | right
    if not union:
        return 0.0
    return len(left & right) / len(union)


def _participation(degrees: list[float]) -> float:
    total = float(sum(degrees))
    if total <= 0.0:
        return 0.0
    shares = np.asarray(degrees, dtype=float) / total
    return float(1.0 - np.sum(shares * shares))


def _versatility(degrees: list[float]) -> float:
    layers = len(degrees)
    if layers <= 1:
        return 0.0
    total = float(sum(degrees))
    if total <= 0.0:
        return 0.0
    shares = np.asarray(degrees, dtype=float) / total
    return float((layers / (layers - 1.0)) * (1.0 - np.sum(shares * shares)))


def _forbidden(payload: Any) -> bool:
    blob = str(payload).casefold()
    return any(word in blob for word in FORBIDDEN_ROLE_WORDS)


def _build_signatures(
    *,
    corpus_id: str,
    snapshot_id: str,
    people: list[str],
    edges_by_layer: dict[str, list[dict[str, Any]]],
    available_layers: list[str],
    days_of: dict[str, set[int]],
    volume_of: dict[str, int],
) -> list[dict[str, Any]]:
    graphs = {
        layer: _layer_graph(
            people,
            edges_by_layer.get(layer, []),
            directed=layer != LAYER_COPRESENCE,
        )
        for layer in available_layers
    }
    signatures: list[dict[str, Any]] = []
    volumes = [volume_of.get(person, 0) for person in people]
    median_volume = float(np.median(volumes)) if volumes else 0.0
    for person in people:
        days = len(days_of.get(person, set()))
        volume = int(volume_of.get(person, 0))
        degrees = []
        neighbour_sets: list[set[int]] = []
        for layer in available_layers:
            graph = graphs[layer]
            vertex = graph.vs.find(name=person).index
            degrees.append(float(graph.degree(vertex)))
            neighbour_sets.append(_neighbours(graph, vertex))
        overlap_scores = []
        for i, left in enumerate(neighbour_sets):
            for right in neighbour_sets[i + 1 :]:
                overlap_scores.append(_jaccard(left, right))
        values = {
            "multiplex_degree": float(sum(degrees)),
            "layer_overlap": float(np.mean(overlap_scores)) if overlap_scores else 0.0,
            "versatility": _versatility(degrees),
            "participation": _participation(degrees),
        }
        state = "shown"
        caveat = None
        if days < LITTLE_DATA_DAYS or volume < LITTLE_DATA_MESSAGES:
            state = "little_data"
            caveat = "мало дней или сообщений в этом снимке"
        elif volume < median_volume:
            caveat = "объём ниже медианы снимка"
        evidence = {
            "snapshot_id": snapshot_id,
            "corpus_id": corpus_id,
            "dated": True,
            "layers": list(available_layers),
            "days": days,
            "messages": volume,
            "volume_caveat": caveat,
            "seam": SEAM_VERSION,
        }
        counter = {
            "volume": "высокая степень может отражать объём, а не устойчивую позицию",
            "missing_layers": [
                layer for layer in LAYERS if layer not in available_layers
            ],
        }
        if _forbidden(evidence) or _forbidden(counter) or _forbidden(values):
            raise RuntimeError("forbidden role label leaked into multiplex signatures")
        for key in SIGNATURE_KEYS:
            signatures.append(
                {
                    "participant_id": person,
                    "signature_key": key,
                    "value": values[key],
                    "low": values[key],
                    "high": values[key],
                    "days": days,
                    "state": state,
                    "evidence": evidence,
                    "counter": counter,
                }
            )
    signatures.sort(key=lambda item: (item["participant_id"], item["signature_key"]))
    return signatures


def _replace_rows(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    run_id: str,
    edges: list[dict[str, Any]],
    signatures: list[dict[str, Any]],
) -> None:
    session.execute(
        delete(MultiplexPairEdge).where(
            MultiplexPairEdge.corpus_id == corpus_id,
            MultiplexPairEdge.snapshot_id == snapshot_id,
        )
    )
    session.execute(
        delete(MultiplexRoleSignature).where(
            MultiplexRoleSignature.corpus_id == corpus_id,
            MultiplexRoleSignature.snapshot_id == snapshot_id,
        )
    )
    for edge in edges:
        session.add(
            MultiplexPairEdge(
                id=new_id(),
                corpus_id=corpus_id,
                snapshot_id=snapshot_id,
                run_id=run_id,
                src_id=edge["src_id"],
                dst_id=edge["dst_id"],
                layer=edge["layer"],
                weight=edge["weight"],
                n_events=edge["n_events"],
                n_days=edge["n_days"],
                unresolved_mass=edge["unresolved_mass"],
                sign=edge["sign"],
                sign_basis=edge["sign_basis"],
                state=edge["state"],
            )
        )
    for item in signatures:
        session.add(
            MultiplexRoleSignature(
                id=new_id(),
                corpus_id=corpus_id,
                snapshot_id=snapshot_id,
                run_id=run_id,
                participant_id=item["participant_id"],
                signature_key=item["signature_key"],
                value=item["value"],
                low=item["low"],
                high=item["high"],
                days=item["days"],
                state=item["state"],
                evidence=item["evidence"],
                counter=item["counter"],
            )
        )
    session.flush()


def build_multiplex(session: Session, corpus_id: str, snapshot_id: str) -> dict[str, Any]:
    """Build L1–L5 edges and dated role signatures for one snapshot."""
    require_snapshot(session, corpus_id, snapshot_id)
    rows = _load_messages(session, corpus_id, snapshot_id)
    hidden = suppressed_ids(session, corpus_id, snapshot_id)
    h0 = _hour_zero(rows)
    people = _visible_people(rows)
    days_of = _person_days(rows, h0)
    volume_of = _person_volume(rows)
    l1 = _build_l1(rows, h0)
    l2 = _build_l2(rows, h0)
    reaction_context = (
        build_reaction_pair_context(session, corpus_id, snapshot_id)
        if _l3_available(session, corpus_id, snapshot_id)
        else None
    )
    stance_context = (
        build_stance_snapshot_context(session, corpus_id, snapshot_id)
        if _hard_readings_exist(session, corpus_id, snapshot_id)
        else None
    )
    l3_state, l3 = _build_l3(
        session, corpus_id, snapshot_id, hidden, h0, rows, context=reaction_context
    )
    l4 = _build_l4(session, corpus_id, snapshot_id, hidden, h0, rows)
    l5_state, l5 = _build_l5(
        session, corpus_id, snapshot_id, hidden, rows, h0, context=stance_context
    )
    layer_states = {
        LAYER_REPLY: "available",
        LAYER_COPRESENCE: "available",
        LAYER_REACTION: l3_state,
        LAYER_TALK_ABOUT: "available",
        LAYER_STANCE: l5_state,
    }
    edges_by_layer = {
        LAYER_REPLY: l1,
        LAYER_COPRESENCE: l2,
        LAYER_REACTION: l3,
        LAYER_TALK_ABOUT: l4,
        LAYER_STANCE: l5,
    }
    available = [layer for layer in LAYERS if layer_states[layer] == "available"]
    edges = [edge for layer in LAYERS for edge in edges_by_layer[layer]]
    edges.sort(key=lambda item: (item["layer"], item["src_id"], item["dst_id"]))
    signatures = _build_signatures(
        corpus_id=corpus_id,
        snapshot_id=snapshot_id,
        people=people,
        edges_by_layer=edges_by_layer,
        available_layers=available,
        days_of=days_of,
        volume_of=volume_of,
    )
    run_id = new_id()
    _replace_rows(session, corpus_id, snapshot_id, run_id, edges, signatures)
    return {
        "run_id": run_id,
        "corpus_id": corpus_id,
        "snapshot_id": snapshot_id,
        "seam": SEAM_VERSION,
        "layer_states": layer_states,
        "edges": len(edges),
        "signatures": len(signatures),
        "people": people,
    }


def _visible_on_read(session: Session, corpus_id: str, snapshot_id: str) -> frozenset[str]:
    return suppressed_ids(session, corpus_id, snapshot_id)


def list_pair_edges(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    src_id: str | None = None,
    dst_id: str | None = None,
) -> list[dict[str, Any]]:
    require_snapshot(session, corpus_id, snapshot_id)
    hidden = _visible_on_read(session, corpus_id, snapshot_id)
    if src_id is not None:
        require_participant(session, corpus_id, src_id)
    if dst_id is not None:
        require_participant(session, corpus_id, dst_id)
    statement = select(MultiplexPairEdge).where(
        MultiplexPairEdge.corpus_id == corpus_id,
        MultiplexPairEdge.snapshot_id == snapshot_id,
    )
    if src_id is not None:
        statement = statement.where(MultiplexPairEdge.src_id == src_id)
    if dst_id is not None:
        statement = statement.where(MultiplexPairEdge.dst_id == dst_id)
    rows = list(
        session.scalars(
            statement.order_by(
                MultiplexPairEdge.layer,
                MultiplexPairEdge.src_id,
                MultiplexPairEdge.dst_id,
            )
        )
    )
    payload = []
    for row in rows:
        if row.src_id in hidden or row.dst_id in hidden:
            continue
        payload.append(
            {
                "src_id": row.src_id,
                "dst_id": row.dst_id,
                "layer": row.layer,
                "weight": row.weight,
                "n_events": row.n_events,
                "n_days": row.n_days,
                "unresolved_mass": row.unresolved_mass,
                "sign": row.sign,
                "sign_basis": row.sign_basis,
                "state": row.state,
            }
        )
    return payload


def list_role_signatures(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    participant_id: str | None = None,
) -> list[dict[str, Any]]:
    require_snapshot(session, corpus_id, snapshot_id)
    hidden = _visible_on_read(session, corpus_id, snapshot_id)
    if participant_id is not None:
        require_participant(session, corpus_id, participant_id)
        if participant_id in hidden:
            return []
    statement = select(MultiplexRoleSignature).where(
        MultiplexRoleSignature.corpus_id == corpus_id,
        MultiplexRoleSignature.snapshot_id == snapshot_id,
    )
    if participant_id is not None:
        statement = statement.where(MultiplexRoleSignature.participant_id == participant_id)
    rows = list(
        session.scalars(
            statement.order_by(
                MultiplexRoleSignature.participant_id,
                MultiplexRoleSignature.signature_key,
            )
        )
    )
    payload = []
    for row in rows:
        if row.participant_id in hidden:
            continue
        item = {
            "participant_id": row.participant_id,
            "signature_key": row.signature_key,
            "value": row.value,
            "low": row.low,
            "high": row.high,
            "days": row.days,
            "state": row.state,
            "evidence": row.evidence,
            "counter": row.counter,
        }
        if _forbidden(item):
            continue
        payload.append(item)
    return payload
