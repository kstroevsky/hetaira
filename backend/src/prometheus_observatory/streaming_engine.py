"""Reusable Streaming Engine v2 substrate.

Scalar Order-A keyset scans, two-class resume guards, dual-dialect Core bulk
writes, audited sketches, and a per-batch runtime budget watchdog.
"""

from __future__ import annotations

import platform
import resource
import time
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from typing import Any

import numpy as np
from sqlalchemy import Select, and_, delete, insert, select
from sqlalchemy.orm import Session

from .availability import utc
from .models import (
    Annotation,
    AnnotationReview,
    AnnotationSetAnnotation,
    Conversation,
    CorpusSnapshot,
    DerivationEdge,
    DiscourseRelation,
    EpistemicObservation,
    Message,
    MessageRevision,
    Participant,
    PropositionMention,
    PropositionRelation,
    ResponseRelation,
    SnapshotMessageRevision,
    Span,
    StanceObservation,
    Utterance,
)
from .snapshot_scan import SnapshotCursor, after_snapshot_cursor
from .text import normalize_text

DEFAULT_BULK_CHUNK_SIZE = 500
CLASS_A_RUN_SCOPED_CHILD_MODELS = (
    DiscourseRelation,
    ResponseRelation,
    DerivationEdge,
    PropositionRelation,
)
CLASS_A_ANNOTATION_CHILD_MODELS = (
    AnnotationReview,
    AnnotationSetAnnotation,
    PropositionMention,
    StanceObservation,
    EpistemicObservation,
)


class StreamingBudgetExceeded(RuntimeError):
    """Raised when a STREAMING producer crosses an in-process budget cap."""

    def __init__(self, reason: str, snapshot: dict[str, Any]) -> None:
        super().__init__(f"streaming budget exceeded: {reason}")
        self.reason = reason
        self.snapshot = snapshot


@dataclass(frozen=True, slots=True)
class SnapshotScalarRow:
    corpus_id: str
    snapshot_id: str
    message_id: str
    revision_id: str
    conversation_id: str
    sender_id: str | None
    sender_id_raw: str | None
    resolved_timestamp: datetime
    sent_at: datetime
    text_nfc: str
    text_hash: str
    reply_to_external_id: str | None
    external_id: str
    message_type: str
    sequence_index: int


def process_max_rss_bytes() -> int:
    raw = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    return raw if platform.system() == "Darwin" else raw * 1024


def snapshot_scalar_rows_statement(
    *,
    corpus_id: str,
    snapshot_id: str,
    cursor: SnapshotCursor | None,
    include_text: bool = True,
) -> Select[Any]:
    """Order-A keyset page: messages index seek plus composite ownership joins.

    Direct SQL ``MessageRevision.message_id == Message.id`` (and folded variants
    such as CASE/NULLIF) make PostgreSQL 18 abandon
    ``ix_messages_conversation_resolved_id``. The statement therefore projects
    ``MessageRevision.message_id`` as the final column so callers can reject a
    crafted snapshot membership whose revision belongs to another message.
    ``iter_snapshot_scalar_batches`` drops those rows and advances the keyset
    cursor on the last raw fetched row.
    """

    frozen_revision_id = (
        select(SnapshotMessageRevision.revision_id)
        .where(
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            SnapshotMessageRevision.message_id == Message.id,
        )
        .correlate(Message)
        .scalar_subquery()
    )
    columns: list[Any] = [
        Message.id,
        MessageRevision.id,
        Message.conversation_id,
        Message.sender_id,
        Participant.id,
        Message.resolved_timestamp,
        Message.sent_at,
        Message.reply_to_external_id,
        Message.external_id,
        Message.message_type,
        MessageRevision.text_hash,
    ]
    if include_text:
        columns.append(MessageRevision.text)
    columns.append(MessageRevision.message_id)
    corpus_owned = (
        select(Conversation.id)
        .where(
            Conversation.id == Message.conversation_id,
            Conversation.corpus_id == corpus_id,
        )
        .correlate(Message)
        .exists()
    )
    statement = (
        select(*columns)
        .select_from(Message)
        .join(MessageRevision, MessageRevision.id == frozen_revision_id)
        .outerjoin(
            Participant,
            and_(
                Participant.id == Message.sender_id,
                Participant.corpus_id == corpus_id,
            ),
        )
        .where(corpus_owned)
    )
    if cursor is not None:
        statement = statement.where(after_snapshot_cursor(cursor))
    return statement.order_by(
        Message.conversation_id,
        Message.resolved_timestamp,
        Message.id,
    )


def _as_utc_required(value: datetime, *, field: str, message_id: str) -> datetime:
    normalized = utc(value)
    if normalized is None:
        raise ValueError(f"message {message_id} is missing {field}")
    return normalized


def iter_snapshot_scalar_batches(
    session: Session,
    *,
    corpus_id: str,
    snapshot_id: str,
    batch_size: int,
    cursor: SnapshotCursor | None = None,
    include_text: bool = True,
    sequence_index_start: int = 0,
    sequence_conversation_id: str | None = None,
) -> Iterator[list[SnapshotScalarRow]]:
    """Yield bounded Order-A pages with zero ORM hydration and no raw_metadata."""

    if batch_size < 1:
        raise ValueError("batch_size must be positive")
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        raise LookupError("snapshot not found for corpus")
    next_sequence = sequence_index_start
    active_conversation = sequence_conversation_id
    current_cursor = cursor
    while True:
        statement = snapshot_scalar_rows_statement(
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            cursor=current_cursor,
            include_text=include_text,
        ).limit(batch_size)
        raw_rows = session.execute(statement).all()
        if not raw_rows:
            return
        last_raw = raw_rows[-1]
        current_cursor = SnapshotCursor.from_values(
            conversation_id=last_raw[2],
            resolved_timestamp=_as_utc_required(
                last_raw[5],
                field="resolved_timestamp",
                message_id=last_raw[0],
            ),
            message_id=last_raw[0],
        )
        batch: list[SnapshotScalarRow] = []
        for raw in raw_rows:
            (
                message_id,
                revision_id,
                conversation_id,
                sender_id_raw,
                participant_id,
                resolved_timestamp,
                sent_at,
                reply_to_external_id,
                external_id,
                message_type,
                text_hash,
                *tail,
            ) = raw
            revision_message_id = tail[-1]
            if revision_message_id != message_id:
                continue
            if active_conversation != conversation_id:
                active_conversation = conversation_id
                next_sequence = 0
            text_nfc = normalize_text(tail[0] if include_text else "")
            batch.append(
                SnapshotScalarRow(
                    corpus_id=corpus_id,
                    snapshot_id=snapshot_id,
                    message_id=message_id,
                    revision_id=revision_id,
                    conversation_id=conversation_id,
                    sender_id=participant_id,
                    sender_id_raw=sender_id_raw,
                    resolved_timestamp=_as_utc_required(
                        resolved_timestamp,
                        field="resolved_timestamp",
                        message_id=message_id,
                    ),
                    sent_at=_as_utc_required(
                        sent_at, field="sent_at", message_id=message_id
                    ),
                    text_nfc=text_nfc,
                    text_hash=text_hash,
                    reply_to_external_id=reply_to_external_id,
                    external_id=external_id,
                    message_type=message_type,
                    sequence_index=next_sequence,
                )
            )
            next_sequence += 1
        if batch:
            yield batch
        if len(raw_rows) < batch_size:
            return


def load_revision_texts(
    session: Session,
    *,
    corpus_id: str,
    snapshot_id: str,
    revision_ids: Collection[str],
) -> dict[str, str]:
    if not revision_ids:
        return {}
    rows = session.execute(
        select(MessageRevision.id, MessageRevision.text)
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
        .where(
            Conversation.corpus_id == corpus_id,
            MessageRevision.id.in_(sorted(set(revision_ids))),
        )
    )
    return {revision_id: normalize_text(text) for revision_id, text in rows}


def _annotation_ids_for_tail(
    session: Session,
    run_id: str,
    *,
    keep_annotation_ids: Collection[str] | None,
    delete_annotation_ids: Collection[str] | None,
    source_message_ids: Collection[str] | None,
) -> list[str]:
    statement = select(Annotation.id).where(Annotation.run_id == run_id)
    if delete_annotation_ids is not None:
        if not delete_annotation_ids:
            return []
        statement = statement.where(Annotation.id.in_(sorted(set(delete_annotation_ids))))
    if source_message_ids is not None:
        if not source_message_ids:
            return []
        statement = statement.where(Annotation.object_id.in_(sorted(set(source_message_ids))))
    if keep_annotation_ids:
        statement = statement.where(Annotation.id.not_in(sorted(set(keep_annotation_ids))))
    return list(session.scalars(statement))


def delete_uncheckpointed_run_tail(
    session: Session,
    run_id: str,
    *,
    keep_annotation_ids: Collection[str] | None = None,
    delete_annotation_ids: Collection[str] | None = None,
    source_message_ids: Collection[str] | None = None,
    delete_orphan_run_edges: bool = True,
) -> dict[str, int]:
    """Class A: delete this run's uncheckpointed rows, children before parents.

    Never touches shared ``Utterance`` / ``Span`` tables.
    """

    if (
        keep_annotation_ids is None
        and delete_annotation_ids is None
        and source_message_ids is None
    ):
        raise ValueError(
            "Class A delete-tail requires keep_annotation_ids, "
            "delete_annotation_ids, or source_message_ids"
        )
    annotation_ids = _annotation_ids_for_tail(
        session,
        run_id,
        keep_annotation_ids=keep_annotation_ids,
        delete_annotation_ids=delete_annotation_ids,
        source_message_ids=source_message_ids,
    )
    deleted: dict[str, int] = {}
    if annotation_ids:
        for model in CLASS_A_RUN_SCOPED_CHILD_MODELS:
            if not hasattr(model, "annotation_id"):
                continue
            result = session.execute(
                delete(model).where(
                    model.run_id == run_id,
                    model.annotation_id.in_(annotation_ids),
                )
            )
            deleted[model.__tablename__] = int(result.rowcount or 0)
        for model in CLASS_A_ANNOTATION_CHILD_MODELS:
            result = session.execute(
                delete(model).where(model.annotation_id.in_(annotation_ids))
            )
            deleted[model.__tablename__] = int(result.rowcount or 0)
        session.execute(
            Annotation.__table__.update()
            .where(Annotation.id.in_(annotation_ids))
            .values(superseded_by=None)
        )
        result = session.execute(
            delete(Annotation).where(
                Annotation.run_id == run_id,
                Annotation.id.in_(annotation_ids),
            )
        )
        deleted[Annotation.__tablename__] = int(result.rowcount or 0)
        if delete_orphan_run_edges:
            result = session.execute(
                delete(DerivationEdge).where(
                    DerivationEdge.run_id == run_id,
                    DerivationEdge.target_type == "annotation",
                    DerivationEdge.target_id.in_(annotation_ids),
                )
            )
            deleted[DerivationEdge.__tablename__] = deleted.get(
                DerivationEdge.__tablename__, 0
            ) + int(result.rowcount or 0)
    session.flush()
    return deleted


def guard_existing_utterances(session: Session, revision_id: str) -> list[Utterance]:
    """Class B: reuse utterances keyed by revision_id; never delete on resume."""

    return list(
        session.scalars(select(Utterance).where(Utterance.revision_id == revision_id))
    )


def guard_existing_spans(
    session: Session,
    revision_id: str,
    start_codepoint: int,
    end_codepoint: int,
) -> Span | None:
    """Class B: reuse spans keyed by (revision_id, start_codepoint, end_codepoint)."""

    return session.scalar(
        select(Span).where(
            Span.revision_id == revision_id,
            Span.start_codepoint == start_codepoint,
            Span.end_codepoint == end_codepoint,
        )
    )


def bulk_insert_chunks(
    session: Session,
    table: Any,
    rows: Sequence[Mapping[str, Any]],
    *,
    chunk_size: int = DEFAULT_BULK_CHUNK_SIZE,
) -> int:
    """Dual-dialect Core multi-row insert. Compatible with SQLite and PostgreSQL 18."""

    if chunk_size < 1:
        raise ValueError("chunk_size must be positive")
    if not rows:
        return 0
    inserted = 0
    target = table.__table__ if hasattr(table, "__table__") else table
    for start in range(0, len(rows), chunk_size):
        chunk = [dict(row) for row in rows[start : start + chunk_size]]
        session.execute(insert(target).values(chunk))
        inserted += len(chunk)
    return inserted


class AlgorithmRReservoir:
    """Deterministic Algorithm-R reservoir using seeded PCG64."""

    algorithm = "algorithm_r"
    version = 1

    def __init__(self, capacity: int, seed: int) -> None:
        if capacity < 1:
            raise ValueError("capacity must be positive")
        self.capacity = int(capacity)
        self.seed = int(seed)
        self._rng = np.random.Generator(np.random.PCG64(self.seed))
        self._items: list[Any] = []
        self.n_seen = 0

    def offer(self, item: Any) -> None:
        self.n_seen += 1
        if len(self._items) < self.capacity:
            self._items.append(item)
            return
        slot = int(self._rng.integers(0, self.n_seen))
        if slot < self.capacity:
            self._items[slot] = item

    def sample(self) -> list[Any]:
        return list(self._items)

    def manifest(self) -> dict[str, Any]:
        return {
            "algorithm": self.algorithm,
            "version": self.version,
            "capacity": self.capacity,
            "seed": self.seed,
            "n_seen": self.n_seen,
            "sample_size": len(self._items),
            "sampled": self.n_seen > len(self._items),
            "error_bound": {
                "kind": "uniform_inclusion",
                "probability": min(1.0, self.capacity / self.n_seen) if self.n_seen else 1.0,
            },
        }


class SpaceSavingSketch:
    """Space-Saving heavy hitters with published ε = 1 / capacity frequency bound."""

    algorithm = "space_saving"
    version = 1

    def __init__(self, capacity: int) -> None:
        if capacity < 1:
            raise ValueError("capacity must be positive")
        self.capacity = int(capacity)
        self.n_updates = 0
        self._counters: dict[str, tuple[int, int]] = {}

    @property
    def epsilon(self) -> float:
        return 1.0 / self.capacity

    def offer(self, key: str, count: int = 1) -> None:
        if count < 0:
            raise ValueError("count cannot be negative")
        if count == 0:
            return
        self.n_updates += count
        current = self._counters.get(key)
        if current is not None:
            stored, error = current
            self._counters[key] = (stored + count, error)
            return
        if len(self._counters) < self.capacity:
            self._counters[key] = (count, 0)
            return
        min_key = min(self._counters, key=lambda item: (self._counters[item][0], item))
        min_count, _min_error = self._counters.pop(min_key)
        self._counters[key] = (min_count + count, min_count)

    def estimate(self, key: str) -> tuple[int, int]:
        stored = self._counters.get(key)
        if stored is None:
            min_count = min((count for count, _error in self._counters.values()), default=0)
            return (0, min_count)
        return stored

    def items(self) -> list[tuple[str, int, int]]:
        return [
            (key, count, error)
            for key, (count, error) in sorted(
                self._counters.items(), key=lambda item: (-item[1][0], item[0])
            )
        ]

    def checkpoint(self) -> dict[str, Any]:
        min_counter = min((count for count, _error in self._counters.values()), default=0)
        return {
            "algorithm": self.algorithm,
            "version": self.version,
            "capacity": self.capacity,
            "n_updates": self.n_updates,
            "epsilon": self.epsilon,
            "error_bound": {
                "kind": "relative_frequency_upper",
                "value": self.epsilon,
                "min_counter": min_counter,
                "min_counter_bound": self.n_updates // self.capacity,
            },
            "counters": [
                {"key": key, "count": count, "error": error}
                for key, count, error in sorted(
                    ((key, count, error) for key, (count, error) in self._counters.items()),
                    key=lambda item: item[0],
                )
            ],
        }

    @classmethod
    def from_checkpoint(cls, payload: Mapping[str, Any]) -> SpaceSavingSketch:
        if payload.get("algorithm") != cls.algorithm:
            raise ValueError("space-saving checkpoint algorithm mismatch")
        sketch = cls(int(payload["capacity"]))
        sketch.n_updates = int(payload.get("n_updates", 0))
        for row in payload.get("counters", []):
            sketch._counters[str(row["key"])] = (int(row["count"]), int(row["error"]))
        return sketch


class OnlineMoments:
    """Chan–Golub–LeVeque / Pébay numerically stable streaming moments."""

    algorithm = "online_moments"
    version = 1

    def __init__(self) -> None:
        self.n = 0
        self.mean = 0.0
        self.m2 = 0.0

    def update(self, value: float) -> None:
        self.n += 1
        delta = float(value) - self.mean
        self.mean += delta / self.n
        delta2 = float(value) - self.mean
        self.m2 += delta * delta2

    def merge(self, other: OnlineMoments) -> None:
        if other.n == 0:
            return
        if self.n == 0:
            self.n = other.n
            self.mean = other.mean
            self.m2 = other.m2
            return
        n_a = self.n
        n_b = other.n
        n = n_a + n_b
        delta = other.mean - self.mean
        self.mean = self.mean + delta * n_b / n
        self.m2 = self.m2 + other.m2 + delta * delta * n_a * n_b / n
        self.n = n

    @property
    def variance(self) -> float | None:
        if self.n < 2:
            return None
        return self.m2 / (self.n - 1)

    @property
    def population_variance(self) -> float | None:
        if self.n < 1:
            return None
        return self.m2 / self.n

    def checkpoint(self) -> dict[str, Any]:
        return {
            "algorithm": self.algorithm,
            "version": self.version,
            "n": self.n,
            "mean": self.mean,
            "m2": self.m2,
            "variance": self.variance,
        }

    @classmethod
    def from_checkpoint(cls, payload: Mapping[str, Any]) -> OnlineMoments:
        moments = cls()
        moments.n = int(payload["n"])
        moments.mean = float(payload["mean"])
        moments.m2 = float(payload["m2"])
        return moments


@dataclass(slots=True)
class _StratumStats:
    n_resolved: int = 0
    y_resolved: int = 0
    n_unresolved: int = 0
    n_censored: int = 0

    @property
    def n_observed(self) -> int:
        return self.n_resolved + self.n_unresolved

    def manski_lower(self) -> Fraction | None:
        if self.n_observed == 0:
            return None
        return Fraction(self.y_resolved, self.n_observed)

    def manski_upper(self) -> Fraction | None:
        if self.n_observed == 0:
            return None
        return Fraction(self.y_resolved + self.n_unresolved, self.n_observed)

    def resolved_rate(self) -> Fraction | None:
        if self.n_resolved == 0:
            return None
        return Fraction(self.y_resolved, self.n_resolved)


class StreamingKitagawaManski:
    """Stratum sufficient statistics for Kitagawa decomposition and Manski bounds."""

    algorithm = "streaming_kitagawa_manski"
    version = 1

    def __init__(self) -> None:
        self._periods: dict[str, dict[str, _StratumStats]] = {
            "earlier": {},
            "later": {},
        }

    def observe(
        self,
        period: str,
        stratum: str,
        *,
        outcome: int | None,
        unresolved: bool = False,
        censored: bool = False,
    ) -> None:
        if period not in self._periods:
            raise ValueError("period must be 'earlier' or 'later'")
        stats = self._periods[period].setdefault(stratum, _StratumStats())
        if censored:
            stats.n_censored += 1
            stats.n_unresolved += 1
            return
        if unresolved or outcome is None:
            stats.n_unresolved += 1
            return
        if outcome not in {0, 1}:
            raise ValueError("resolved outcome must be 0 or 1")
        stats.n_resolved += 1
        stats.y_resolved += int(outcome)

    def _period_totals(self, period: str) -> tuple[int, int, int]:
        rows = self._periods[period].values()
        n_resolved = sum(item.n_resolved for item in rows)
        y_resolved = sum(item.y_resolved for item in rows)
        n_unresolved = sum(item.n_unresolved for item in rows)
        return n_resolved, y_resolved, n_unresolved

    def manski_bounds(self) -> dict[str, Any]:
        earlier_n, earlier_y, earlier_u = self._period_totals("earlier")
        later_n, later_y, later_u = self._period_totals("later")
        earlier_obs = earlier_n + earlier_u
        later_obs = later_n + later_u
        if earlier_obs == 0 or later_obs == 0:
            return {
                "status": "unavailable",
                "reason": "empty_period",
                "diff_lower": None,
                "diff_upper": None,
            }
        earlier_lower = Fraction(earlier_y, earlier_obs)
        earlier_upper = Fraction(earlier_y + earlier_u, earlier_obs)
        later_lower = Fraction(later_y, later_obs)
        later_upper = Fraction(later_y + later_u, later_obs)
        diff_lower = later_lower - earlier_upper
        diff_upper = later_upper - earlier_lower
        return {
            "status": "available",
            "earlier_lower": earlier_lower,
            "earlier_upper": earlier_upper,
            "later_lower": later_lower,
            "later_upper": later_upper,
            "diff_lower": diff_lower,
            "diff_upper": diff_upper,
            "method": "manski_worst_best_case_v1",
        }

    def kitagawa(self) -> dict[str, Any]:
        earlier = self._periods["earlier"]
        later = self._periods["later"]
        common = sorted(
            key
            for key in earlier
            if key in later
            and earlier[key].n_resolved > 0
            and later[key].n_resolved > 0
        )
        dropped_earlier = sorted(key for key in earlier if key not in common)
        dropped_later = sorted(key for key in later if key not in common)
        if not common:
            return {
                "status": "unavailable",
                "reason": "no_common_support",
                "common_strata": [],
                "dropped_earlier_strata": dropped_earlier,
                "dropped_later_strata": dropped_later,
            }
        n_earlier = sum(earlier[key].n_resolved for key in common)
        n_later = sum(later[key].n_resolved for key in common)
        y_earlier = sum(earlier[key].y_resolved for key in common)
        y_later = sum(later[key].y_resolved for key in common)
        pooled_earlier = Fraction(y_earlier, n_earlier)
        pooled_later = Fraction(y_later, n_later)
        within = Fraction(0)
        composition = Fraction(0)
        details: list[dict[str, Any]] = []
        for key in common:
            before = earlier[key]
            after = later[key]
            weight_before = Fraction(before.n_resolved, n_earlier)
            weight_after = Fraction(after.n_resolved, n_later)
            rate_before = Fraction(before.y_resolved, before.n_resolved)
            rate_after = Fraction(after.y_resolved, after.n_resolved)
            within_k = ((weight_before + weight_after) / 2) * (rate_after - rate_before)
            composition_k = ((rate_before + rate_after) / 2) * (weight_after - weight_before)
            within += within_k
            composition += composition_k
            details.append(
                {
                    "stratum": key,
                    "n_earlier": before.n_resolved,
                    "n_later": after.n_resolved,
                    "rate_earlier": rate_before,
                    "rate_later": rate_after,
                    "within_contribution": within_k,
                    "composition_contribution": composition_k,
                }
            )
        total = pooled_later - pooled_earlier
        if within + composition != total:
            raise RuntimeError("Kitagawa exact rational identity failed")
        return {
            "status": "available",
            "common_strata": details,
            "dropped_earlier_strata": dropped_earlier,
            "dropped_later_strata": dropped_later,
            "pooled_earlier": pooled_earlier,
            "pooled_later": pooled_later,
            "within_context_change": within,
            "composition_change": composition,
            "total_common_change": total,
        }

    def summarize(self) -> dict[str, Any]:
        return {
            "algorithm": self.algorithm,
            "version": self.version,
            "kitagawa": self.kitagawa(),
            "manski": self.manski_bounds(),
        }


class BudgetWatchdog:
    """Enforce RSS, elapsed, and result-byte caps after every batch."""

    def __init__(
        self,
        *,
        max_rss_mib: int,
        max_elapsed_seconds: float,
        max_result_bytes: int,
        clock: Any | None = None,
        rss_sampler: Any | None = None,
    ) -> None:
        if max_rss_mib < 1 or max_elapsed_seconds <= 0 or max_result_bytes < 1:
            raise ValueError("budget caps must be positive")
        self.max_rss_mib = int(max_rss_mib)
        self.max_elapsed_seconds = float(max_elapsed_seconds)
        self.max_result_bytes = int(max_result_bytes)
        self._clock = clock or time.monotonic
        self._rss_sampler = rss_sampler or process_max_rss_bytes
        self.started_at = float(self._clock())
        self.result_bytes = 0
        self.batches = 0
        self.rss_mib_high_water = 0.0
        self.stop_reason: str | None = None

    def add_result_bytes(self, nbytes: int) -> None:
        if nbytes < 0:
            raise ValueError("result byte increment cannot be negative")
        self.result_bytes += int(nbytes)

    def snapshot(self) -> dict[str, Any]:
        elapsed = float(self._clock()) - self.started_at
        rss_mib = self._rss_sampler() / (1024 * 1024)
        self.rss_mib_high_water = max(self.rss_mib_high_water, rss_mib)
        return {
            "rss_mib_high_water": self.rss_mib_high_water,
            "elapsed_seconds": elapsed,
            "result_bytes": self.result_bytes,
            "batches": self.batches,
            "stop_reason": self.stop_reason,
            "max_rss_mib": self.max_rss_mib,
            "max_elapsed_seconds": self.max_elapsed_seconds,
            "max_result_bytes": self.max_result_bytes,
        }

    def check(self, *, result_bytes: int | None = None) -> dict[str, Any]:
        if result_bytes is not None:
            self.result_bytes = int(result_bytes)
        self.batches += 1
        state = self.snapshot()
        reason: str | None = None
        if state["rss_mib_high_water"] > self.max_rss_mib:
            reason = "rss"
        elif state["elapsed_seconds"] > self.max_elapsed_seconds:
            reason = "elapsed"
        elif state["result_bytes"] > self.max_result_bytes:
            reason = "result_bytes"
        if reason is not None:
            self.stop_reason = reason
            state["stop_reason"] = reason
            raise StreamingBudgetExceeded(reason, state)
        return state


def conversation_sequence_map(
    session: Session,
    *,
    corpus_id: str,
    snapshot_id: str,
    conversation_id: str,
) -> dict[str, int]:
    """Assign Order-A sequence indices for one conversation without per-row COUNT."""

    rows = session.execute(
        select(Message.id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(
            SnapshotMessageRevision,
            and_(
                SnapshotMessageRevision.snapshot_id == snapshot_id,
                SnapshotMessageRevision.message_id == Message.id,
            ),
        )
        .where(
            Conversation.corpus_id == corpus_id,
            Message.conversation_id == conversation_id,
        )
        .order_by(Message.resolved_timestamp, Message.id)
    )
    return {message_id: index for index, (message_id,) in enumerate(rows)}


