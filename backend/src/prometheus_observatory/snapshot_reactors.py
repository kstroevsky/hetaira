"""Rows of ``snapshot_message_reactors``: who put a reaction on which message."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, insert, select
from sqlalchemy.orm import Session

from .excluded_people import excluded_participants, list_excluded_ids
from .models import (
    CorpusSnapshot,
    Message,
    Participant,
    ParticipantIdentity,
    SnapshotMessageObservation,
    SnapshotMessageReactor,
    SnapshotMessageRevision,
    SnapshotReactionEvent,
)
from .reactions import Reactor, extract_reactors, normalize_reactions, reactions_hash

BATCH = 1000


@dataclass(frozen=True, slots=True)
class BackfillResult:
    messages_with_names: int
    rows: int


class _People:
    """Find the participant for a Telegram number, or for a name that only one person has."""

    def __init__(
        self,
        session: Session,
        corpus_id: str,
        platform: str | None = None,
        source_namespace: str | None = None,
    ) -> None:
        statement = (
            select(
                ParticipantIdentity.external_id,
                ParticipantIdentity.participant_id,
                Participant.display_name,
            )
            .join(Participant, Participant.id == ParticipantIdentity.participant_id)
            .where(
                ParticipantIdentity.corpus_id == corpus_id, Participant.corpus_id == corpus_id
            )
            .order_by(ParticipantIdentity.external_id, ParticipantIdentity.id)
        )
        if platform is not None:
            statement = statement.where(ParticipantIdentity.platform == platform)
        if source_namespace is not None:
            statement = statement.where(ParticipantIdentity.source_namespace == source_namespace)
        self.excluded = list_excluded_ids(session)
        self._participants: dict[str, str] = {}
        names: defaultdict[str, set[str]] = defaultdict(set)
        for external_id, participant_id, name in session.execute(statement):
            self._participants.setdefault(external_id, participant_id)
            names[name.strip().casefold()].add(external_id)
        self._by_name = {name: next(iter(ids)) for name, ids in names.items() if len(ids) == 1}

    def find(self, reactor: Reactor) -> tuple[str, str | None] | None:
        """Number and participant, or nothing when the person is unknown or excluded.

        A name without a number is not stored: later nobody could take that person out.
        """
        external_id = reactor.external_id or self._by_name.get((reactor.name or "").casefold())
        if external_id is None or external_id in self.excluded:
            return None
        return external_id, self._participants.get(external_id)


def _insert(session: Session, rows: list[dict[str, Any]]) -> None:
    for start in range(0, len(rows), BATCH):
        session.execute(insert(SnapshotMessageReactor), rows[start : start + BATCH])


def _insert_events(session: Session, rows: list[dict[str, Any]]) -> None:
    for start in range(0, len(rows), BATCH):
        session.execute(insert(SnapshotReactionEvent), rows[start : start + BATCH])


def _snapshot_scope(session: Session, snapshot_id: str) -> tuple[str, dict[str, str]]:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None:
        raise LookupError("snapshot not found")
    revisions = {
        message_id: revision_id
        for message_id, revision_id in session.execute(
            select(
                SnapshotMessageRevision.message_id, SnapshotMessageRevision.revision_id
            ).where(SnapshotMessageRevision.snapshot_id == snapshot_id)
        )
    }
    return snapshot.corpus_id, revisions


def _observation_counts(session: Session, snapshot_id: str) -> dict[tuple[str, str], int]:
    counts: dict[tuple[str, str], int] = {}
    for message_id, reactions in session.execute(
        select(
            SnapshotMessageObservation.message_id, SnapshotMessageObservation.reactions
        ).where(SnapshotMessageObservation.snapshot_id == snapshot_id)
    ):
        for item in reactions or []:
            key = item.get("emoji") if isinstance(item, dict) else None
            if not key:
                continue
            counts[(message_id, str(key))] = int(item.get("count") or 0)
    return counts


def _listed_counts(rows: Iterable[Mapping[str, Any]]) -> Counter[tuple[str, str]]:
    return Counter((str(row["message_id"]), str(row["reaction_key"])) for row in rows)


def _fill_scope(
    session: Session, snapshot_id: str, rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    if not rows:
        return []
    corpus_id, revisions = _snapshot_scope(session, snapshot_id)
    listed = _listed_counts(rows)
    totals = _observation_counts(session, snapshot_id)
    filled: list[dict[str, Any]] = []
    for row in rows:
        revision_id = revisions.get(row["message_id"])
        if revision_id is None:
            continue
        key = (row["message_id"], row["reaction_key"])
        names_listed = listed[key]
        filled.append(
            {
                **row,
                "snapshot_id": snapshot_id,
                "corpus_id": corpus_id,
                "revision_id": revision_id,
                "names_listed": names_listed,
                "names_total": totals.get(key, names_listed),
            }
        )
    return filled


def sync_reaction_events(session: Session, snapshot_id: str) -> None:
    """Replace derived event rows for one snapshot from observations and named reactors."""
    corpus_id, revisions = _snapshot_scope(session, snapshot_id)
    session.execute(
        delete(SnapshotReactionEvent)
        .where(SnapshotReactionEvent.snapshot_id == snapshot_id)
        .execution_options(synchronize_session=False)
    )
    listed = Counter(
        (message_id, reaction_key)
        for message_id, reaction_key in session.execute(
            select(
                SnapshotMessageReactor.message_id, SnapshotMessageReactor.reaction_key
            ).where(SnapshotMessageReactor.snapshot_id == snapshot_id)
        )
    )
    totals = _observation_counts(session, snapshot_id)
    keys = set(listed) | set(totals)
    rows: list[dict[str, Any]] = []
    for message_id, reaction_key in sorted(keys):
        revision_id = revisions.get(message_id)
        if revision_id is None:
            continue
        names_listed = listed[(message_id, reaction_key)]
        names_total = totals.get((message_id, reaction_key), names_listed)
        rows.append(
            {
                "snapshot_id": snapshot_id,
                "message_id": message_id,
                "reaction_key": reaction_key,
                "corpus_id": corpus_id,
                "revision_id": revision_id,
                "names_listed": names_listed,
                "names_total": names_total,
                "grounding_bits": 0,
                "time_slice": "all",
            }
        )
    _insert_events(session, rows)


def refresh_reactor_counts(session: Session, snapshot_id: str) -> None:
    """Recompute names_listed / names_total after a person purge."""
    rows = [
        dict(row)
        for row in session.execute(
            select(SnapshotMessageReactor.__table__).where(
                SnapshotMessageReactor.snapshot_id == snapshot_id
            )
        ).mappings()
    ]
    filled = _fill_scope(session, snapshot_id, rows)
    session.execute(
        delete(SnapshotMessageReactor)
        .where(SnapshotMessageReactor.snapshot_id == snapshot_id)
        .execution_options(synchronize_session=False)
    )
    _insert(session, filled)
    sync_reaction_events(session, snapshot_id)


def _rows(
    snapshot_id: str, reactors_by_message: Mapping[str, Iterable[Reactor]], people: _People
) -> list[dict[str, Any]]:
    rows: dict[tuple[str, str, str], dict[str, Any]] = {}
    for message_id, reactors in reactors_by_message.items():
        for reactor in reactors:
            found = people.find(reactor)
            if found is None:
                continue
            external_id, participant_id = found
            row = {
                "snapshot_id": snapshot_id,
                "message_id": message_id,
                "reaction_key": reactor.reaction_key,
                "reactor_external_id": external_id,
                "participant_id": participant_id,
                "reacted_at": reactor.reacted_at,
                "source": reactor.source,
                "export_index": reactor.export_index,
                "may_be_withdrawn": reactor.may_be_withdrawn,
            }
            key = (message_id, reactor.reaction_key, external_id)
            # The same person by number and by name: the number carries the time.
            if key not in rows or reactor.external_id:
                rows[key] = row
    return list(rows.values())


def write_reactors(
    session: Session,
    snapshot: CorpusSnapshot,
    reactors_by_message: Mapping[str, Iterable[Reactor]],
    *,
    platform: str,
    source_namespace: str,
) -> None:
    """Store the people named in this import. The caller commits."""
    people = _People(session, snapshot.corpus_id, platform, source_namespace)
    rows = _fill_scope(
        session, snapshot.id, _rows(snapshot.id, reactors_by_message, people)
    )
    _insert(session, rows)
    sync_reaction_events(session, snapshot.id)


def copy_reactors(
    session: Session,
    source_snapshot_id: str,
    target_snapshot_id: str,
    messages: Mapping[str, str],
    participants: Mapping[str, str] | None = None,
) -> None:
    """Copy rows for ``messages`` (old id to new id); ``participants`` maps people the same way."""
    if not messages:
        sync_reaction_events(session, target_snapshot_id)
        return
    excluded = list_excluded_ids(session)
    columns = SnapshotMessageReactor.__table__.columns
    rows = []
    for row in session.execute(
        select(*columns).where(columns.snapshot_id == source_snapshot_id)
    ).mappings():
        if row["message_id"] not in messages or row["reactor_external_id"] in excluded:
            continue
        copied = {**row, "snapshot_id": target_snapshot_id}
        copied["message_id"] = messages[row["message_id"]]
        if participants is not None:
            copied["participant_id"] = participants.get(row["participant_id"] or "")
        rows.append(copied)
    _insert(session, _fill_scope(session, target_snapshot_id, rows))
    sync_reaction_events(session, target_snapshot_id)


def backfill_reactors(session: Session, corpus_id: str) -> BackfillResult:
    """Fill archives imported earlier from the raw messages they already hold, and commit.

    A message keeps the raw data of its first import. The names go only into snapshots where the
    message has the same reactions as in that data.
    """
    people = _People(session, corpus_id)
    hidden = excluded_participants(session, corpus_id)
    with_names: set[str] = set()
    written = 0
    for snapshot_id in session.scalars(
        select(CorpusSnapshot.id)
        .where(CorpusSnapshot.corpus_id == corpus_id)
        .order_by(CorpusSnapshot.created_at, CorpusSnapshot.id)
    ).all():
        filled = set(
            session.scalars(
                select(SnapshotMessageReactor.message_id)
                .where(SnapshotMessageReactor.snapshot_id == snapshot_id)
                .distinct()
            )
        )
        statement = (
            select(
                Message.id,
                Message.sender_id,
                Message.sent_at,
                Message.source_local_timestamp,
                Message.raw_metadata["reactions"],
                SnapshotMessageObservation.reactions_hash,
            )
            .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
            .outerjoin(
                SnapshotMessageObservation,
                (SnapshotMessageObservation.message_id == Message.id)
                & (SnapshotMessageObservation.snapshot_id == snapshot_id),
            )
            .where(SnapshotMessageRevision.snapshot_id == snapshot_id)
            .order_by(Message.id)
        )
        found: dict[str, list[Reactor]] = {}
        for message_id, sender_id, sent_at, local, raw, observed_hash in session.execute(statement):
            if sender_id in hidden:
                continue
            reactors = extract_reactors(raw, sent_at=sent_at, local=local, source="raw_metadata")
            if not reactors:
                continue
            with_names.add(message_id)
            same = observed_hash is None or observed_hash == reactions_hash(
                normalize_reactions(raw)
            )
            if same and message_id not in filled:
                found[message_id] = reactors
        rows = _fill_scope(session, snapshot_id, _rows(snapshot_id, found, people))
        _insert(session, rows)
        written += len(rows)
        sync_reaction_events(session, snapshot_id)
    session.commit()
    return BackfillResult(messages_with_names=len(with_names), rows=written)


def reaction_names(session: Session, snapshot_id: str) -> dict[str, int]:
    """How many reactions a snapshot has, and how many of them have a name."""
    named = Counter(
        session.scalars(
            select(SnapshotMessageReactor.message_id).where(
                SnapshotMessageReactor.snapshot_id == snapshot_id,
                SnapshotMessageReactor.may_be_withdrawn.is_(False),
            )
        )
    )
    result = {"total": 0, "named": 0, "messages": 0, "messages_all_named": 0}
    for message_id, reactions in session.execute(
        select(
            SnapshotMessageObservation.message_id, SnapshotMessageObservation.reactions
        ).where(
            SnapshotMessageObservation.snapshot_id == snapshot_id,
            SnapshotMessageObservation.reactions_hash != reactions_hash([]),
        )
    ):
        total = sum(item.get("count", 0) for item in reactions or [])
        if not total:
            continue
        known = min(named[message_id], total)
        result["total"] += total
        result["named"] += known
        result["messages"] += 1
        result["messages_all_named"] += known == total
    return result
