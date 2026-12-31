"""F3 dated community attributes. Numbers and caveats only; never quartile role names."""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import UTC, datetime
from statistics import mean, pstdev
from typing import Any

import igraph as ig
from sqlalchemy import delete
from sqlalchemy.orm import Session

from ..identity import CONFIRMED_LINKS, active_linked_clusters
from ..models import (
    ProfileCommunityAttribute,
    new_id,
)
from ..shared_rules.own_words import activity_day, quietest_hour
from .scan import scan_snapshot

BURT_MIN_NEIGHBOURS = 3
BURT_MIN_DAYS = 20
TIE_MIN_PARTNERS = 5
CORE_MIN_MESSAGES = 200
FORBIDDEN_ROLE_WORDS = (
    "брокер",
    "broker",
    "mediator",
    "медиатор",
    "структурный медиатор",
    "хаб",
    "лидер",
)

MEASURE_ACTIVITY = "activity_days"
MEASURE_TENURE = "tenure_days"
MEASURE_BURST = "burstiness"
MEASURE_BURT = "burt_constraint"
MEASURE_CORE = "coreness"
MEASURE_TIE = "tie_strength"
MEASURE_RECIP = "reciprocity"


def _as_utc(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


def _canonical_map(session: Session, corpus_id: str) -> dict[str, str]:
    clusters = active_linked_clusters(session, corpus_id, kinds=CONFIRMED_LINKS)
    return {pid: min(members) for pid, members in clusters.items()}


def _canon(mapping: dict[str, str], participant_id: str) -> str:
    return mapping.get(participant_id, participant_id)


def _forbidden(payload: Any) -> bool:
    blob = str(payload).casefold()
    return any(word in blob for word in FORBIDDEN_ROLE_WORDS)


def _hour_counts(rows: tuple) -> list[int]:
    counts = [0] * 24
    for row in rows:
        if row.sender_id is not None:
            counts[row.sent_at.hour] += 1
    return counts


def _build_reply_graph(
    rows: tuple, mapping: dict[str, str]
) -> tuple[
    ig.Graph,
    dict[str, int],
    dict[tuple[str, str], int],
    dict[str, set[int]],
    dict[tuple[str, str], datetime],
]:
    by_external: dict[tuple[str, str], str] = {}
    sender_of: dict[str, str] = {}
    days_of: dict[str, set[int]] = defaultdict(set)
    times_of: dict[str, list[datetime]] = defaultdict(list)
    h0 = quietest_hour(_hour_counts(rows))
    for row in rows:
        by_external[(row.conversation_id, row.external_id)] = row.message_id
        if row.sender_id is None:
            continue
        sender = _canon(mapping, row.sender_id)
        sender_of[row.message_id] = sender
        days_of[sender].add(activity_day(row.sent_at, h0))
        times_of[sender].append(row.sent_at)

    weights: dict[tuple[str, str], int] = defaultdict(int)
    directed: dict[tuple[str, str], int] = defaultdict(int)
    last_pair: dict[tuple[str, str], datetime] = {}
    people = sorted({sender for sender in sender_of.values()})
    for row in rows:
        if row.sender_id is None or not row.reply_to_external_id:
            continue
        src = sender_of.get(row.message_id)
        target_message = by_external.get((row.conversation_id, row.reply_to_external_id))
        dst = sender_of.get(target_message) if target_message else None
        if src is None or dst is None or src == dst:
            continue
        directed[(src, dst)] += 1
        edge = tuple(sorted((src, dst)))
        weights[edge] += 1
        stamp = _as_utc(row.sent_at)
        previous = last_pair.get(edge)
        if previous is None or stamp > previous:
            last_pair[edge] = stamp

    graph = ig.Graph()
    graph.add_vertices(people)
    index = {name: i for i, name in enumerate(people)}
    edges = []
    edge_weights = []
    for (left, right), weight in sorted(weights.items()):
        if left in index and right in index:
            edges.append((index[left], index[right]))
            edge_weights.append(weight)
    if edges:
        graph.add_edges(edges)
        graph.es["weight"] = edge_weights
    return graph, index, directed, days_of, last_pair


def _burt_constraint(graph: ig.Graph, vertex: int) -> float | None:
    if graph.vcount() == 0:
        return None
    values = graph.constraint(weights="weight" if "weight" in graph.es.attributes() else None)
    value = values[vertex]
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    return float(value)


def compute_community_attributes(
    session: Session, corpus_id: str, snapshot_id: str, run_id: str
) -> list[ProfileCommunityAttribute]:
    scan = scan_snapshot(session, corpus_id, snapshot_id)
    session.execute(
        delete(ProfileCommunityAttribute).where(
            ProfileCommunityAttribute.corpus_id == corpus_id,
            ProfileCommunityAttribute.snapshot_id == snapshot_id,
            ProfileCommunityAttribute.run_id == run_id,
        )
    )
    mapping = _canonical_map(session, corpus_id)
    graph, index, directed, days_of, last_pair = _build_reply_graph(scan.rows, mapping)
    h0 = quietest_hour(_hour_counts(scan.rows))
    stamps = [_as_utc(row.sent_at) for row in scan.rows]
    snapshot_start = min(stamps) if stamps else None
    snapshot_end = max(stamps) if stamps else None

    messages_of: dict[str, int] = defaultdict(int)
    times_of: dict[str, list[datetime]] = defaultdict(list)
    resolved_messages = 0
    for row in scan.rows:
        if row.sender_id is None:
            continue
        person = _canon(mapping, row.sender_id)
        messages_of[person] += 1
        times_of[person].append(row.sent_at)
        resolved_messages += 1

    neighbours: dict[str, set[str]] = defaultdict(set)
    for (src, dst), _count in directed.items():
        neighbours[src].add(dst)
        neighbours[dst].add(src)

    written: list[ProfileCommunityAttribute] = []

    def add(
        participant_id: str,
        measure: str,
        value: float | None,
        *,
        cases: int | None,
        days: int | None,
        state: str,
        payload: dict[str, Any] | None = None,
        about: str | None = None,
    ) -> None:
        blob = payload or {}
        if _forbidden(blob) or _forbidden(measure):
            raise RuntimeError("quartile_role_label_forbidden")
        row = ProfileCommunityAttribute(
            id=new_id(),
            corpus_id=corpus_id,
            run_id=run_id,
            snapshot_id=snapshot_id,
            participant_id=participant_id,
            measure=measure,
            period="snapshot",
            value=value,
            cases=cases,
            days=days,
            state=state,
            payload=blob,
            about_participant_id=about,
        )
        session.add(row)
        written.append(row)

    coreness = graph.coreness() if graph.vcount() else []
    people = sorted(messages_of)
    for person in people:
        days = len(days_of.get(person, ()))
        cases = messages_of[person]
        stamps = sorted(times_of[person])
        tenure = 0.0
        if len(stamps) >= 2:
            tenure = (stamps[-1] - stamps[0]).total_seconds() / 86400.0
        gaps = [
            (stamps[i] - stamps[i - 1]).total_seconds()
            for i in range(1, len(stamps))
        ]
        burst = None
        if len(gaps) >= 2 and mean(gaps) > 0:
            burst = pstdev(gaps) / mean(gaps)
        volume_caveat = {
            "volume_caveat": True,
            "messages": cases,
            "activity_days": days,
            "note": "position follows archive volume; not a role name",
        }
        add(
            person,
            MEASURE_ACTIVITY,
            float(days),
            cases=cases,
            days=days,
            state="shown" if days else "too_few",
            payload=volume_caveat,
        )
        add(
            person,
            MEASURE_TENURE,
            float(tenure),
            cases=cases,
            days=days,
            state="shown" if days else "too_few",
            payload={"day_floor": 1, **volume_caveat},
        )
        add(
            person,
            MEASURE_BURST,
            burst,
            cases=len(gaps),
            days=days,
            state="shown" if burst is not None else "too_few",
            payload={"definition": "cv_inter_message_gap", **volume_caveat},
        )

        n_size = len(neighbours.get(person, ()))
        burt_state = "shown"
        burt_value = None
        if person in index and n_size >= BURT_MIN_NEIGHBOURS and days >= BURT_MIN_DAYS:
            burt_value = _burt_constraint(graph, index[person])
            if burt_value is None:
                burt_state = "too_few"
        else:
            burt_state = "too_few"
        add(
            person,
            MEASURE_BURT,
            burt_value,
            cases=n_size,
            days=days,
            state=burt_state,
            payload={
                "neighbourhood": n_size,
                "day_floor": BURT_MIN_DAYS,
                "graph": "undirected_reply",
                **volume_caveat,
            },
        )

        core_value = float(coreness[index[person]]) if person in index and coreness else None
        if resolved_messages < CORE_MIN_MESSAGES:
            core_state = "too_few"
            core_value = None
        else:
            core_state = "shown" if person in index and days >= 1 else "too_few"
        add(
            person,
            MEASURE_CORE,
            core_value,
            cases=cases,
            days=days,
            state=core_state,
            payload={
                "k_core": core_value,
                "resolved_messages": resolved_messages,
                "message_floor": CORE_MIN_MESSAGES,
                **volume_caveat,
            },
        )

        partners = sorted(neighbours.get(person, ()))
        strong = mid = weak = 0
        recip_hits = 0
        freq_values = [
            directed.get((person, other), 0) + directed.get((other, person), 0)
            for other in partners
        ]
        max_freq = max(freq_values, default=1) or 1
        for other in partners:
            freq = directed.get((person, other), 0) + directed.get((other, person), 0)
            freq_norm = freq / max_freq
            recency_norm = 0.0
            edge = tuple(sorted((person, other)))
            last_at = last_pair.get(edge)
            if last_at is not None and snapshot_end is not None and snapshot_start is not None:
                age = (snapshot_end - last_at).total_seconds()
                horizon = max((snapshot_end - snapshot_start).total_seconds(), 1.0)
                recency_norm = max(0.0, min(1.0, 1.0 - (age / horizon)))
            mutual = directed.get((person, other), 0) and directed.get((other, person), 0)
            reciprocity = 1.0 if mutual else 0.0
            if reciprocity:
                recip_hits += 1
            strength = 0.4 * freq_norm + 0.3 * recency_norm + 0.3 * reciprocity
            if strength >= 0.6:
                strong += 1
            elif strength >= 0.3:
                mid += 1
            else:
                weak += 1
        tie_state = "shown" if len(partners) >= TIE_MIN_PARTNERS else "too_few"
        add(
            person,
            MEASURE_TIE,
            float(strong),
            cases=len(partners),
            days=days,
            state=tie_state,
            payload={
                "strong": strong,
                "mid": mid,
                "weak": weak,
                "partner_floor": TIE_MIN_PARTNERS,
                "no_partner_ranking": True,
                **volume_caveat,
            },
        )
        recip_value = (recip_hits / len(partners)) if partners else None
        add(
            person,
            MEASURE_RECIP,
            recip_value,
            cases=len(partners),
            days=days,
            state="shown" if partners else "too_few",
            payload={"mutual_partners": recip_hits, **volume_caveat},
        )
        _ = h0

    session.flush()
    return written


__all__ = [
    "FORBIDDEN_ROLE_WORDS",
    "MEASURE_BURT",
    "MEASURE_CORE",
    "compute_community_attributes",
]
