from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import (
    Conversation,
    CorpusSnapshot,
    Message,
    MessageRevision,
    SnapshotMessageRevision,
)

KNOWN = "KNOWN"
UNKNOWN = "UNKNOWN"
NOT_APPLICABLE = "NOT_APPLICABLE"


def utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


@dataclass(frozen=True)
class RevisionAvailability:
    revision_id: str
    message_id: str
    event_at: datetime
    evidence_available_at: datetime | None
    status: str
    lower_bound_at: datetime
    upper_bound_at: datetime | None
    basis: str
    provenance: dict[str, Any]


@dataclass(frozen=True)
class AsOfSnapshot:
    snapshot_id: str
    prediction_time: datetime
    rows: list[tuple[Message, MessageRevision]]
    support_start_at: datetime | None
    support_end_at: datetime | None
    max_input_available_at: datetime | None
    revision_ids: list[str]


@dataclass(frozen=True)
class SnapshotAvailability:
    snapshot_id: str
    input_availability_status: str
    max_input_available_at: datetime | None
    support_start_at: datetime | None
    support_end_at: datetime | None
    retrospective_observed_by: datetime | None
    revision_ids: list[str]
    unknown_revision_ids: list[str]


def revision_availability(session: Session, revision_id: str) -> RevisionAvailability:
    row = session.execute(
        select(MessageRevision, Message, Conversation)
        .join(Message, Message.id == MessageRevision.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(MessageRevision.id == revision_id)
    ).one_or_none()
    if row is None:
        raise LookupError("message revision not found")
    revision, message, conversation = row
    return _revision_availability(revision, message, conversation)


def _revision_availability(
    revision: MessageRevision,
    message: Message,
    conversation: Conversation,
) -> RevisionAvailability:
    event_at = utc(message.resolved_timestamp)
    if event_at is None:
        raise ValueError("message is missing its resolved event timestamp")
    edited_at = utc(revision.edited_at)
    first_observed_at = utc(revision.created_at)

    if edited_at is not None:
        evidence_available_at = max(event_at, edited_at)
        status = KNOWN
        basis = "source_native_edit_timestamp"
        lower_bound_at = evidence_available_at
        upper_bound_at = evidence_available_at
    elif (
        conversation.platform == "telegram"
        and revision.revision_number == 1
        and revision.revision_kind == "original"
        and not message.source_tombstone
    ):
        # Telegram JSON exposes edit timestamps. For an original revision with no
        # edit marker, the exported text can be replayed from the send event.
        evidence_available_at = event_at
        status = KNOWN
        basis = "telegram_json_no_edit_marker"
        lower_bound_at = event_at
        upper_bound_at = event_at
    else:
        # Other current import formats cannot establish when the exported text
        # became the text visible in the source. The ingestion timestamp is only
        # an upper bound on when this system first observed that revision.
        evidence_available_at = None
        status = UNKNOWN
        basis = "source_revision_time_not_observable"
        lower_bound_at = event_at
        upper_bound_at = first_observed_at

    return RevisionAvailability(
        revision_id=revision.id,
        message_id=message.id,
        event_at=event_at,
        evidence_available_at=evidence_available_at,
        status=status,
        lower_bound_at=lower_bound_at,
        upper_bound_at=upper_bound_at,
        basis=basis,
        provenance={
            "platform": conversation.platform,
            "revision_number": revision.revision_number,
            "revision_kind": revision.revision_kind,
            "edited_at": edited_at.isoformat() if edited_at else None,
            "first_observed_at": first_observed_at.isoformat() if first_observed_at else None,
            "basis": basis,
            "lower_bound_at": lower_bound_at.isoformat(),
            "upper_bound_at": upper_bound_at.isoformat() if upper_bound_at else None,
        },
    )


def snapshot_as_of(
    session: Session,
    snapshot_id: str,
    prediction_time: datetime,
) -> AsOfSnapshot:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None:
        raise LookupError("corpus snapshot not found")
    prediction_at = utc(prediction_time)
    if prediction_at is None:
        raise ValueError("prediction_time is required for as-of resolution")

    selected = list(
        session.execute(
            select(Message, MessageRevision, Conversation)
            .join(
                SnapshotMessageRevision,
                SnapshotMessageRevision.message_id == Message.id,
            )
            .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(
                SnapshotMessageRevision.snapshot_id == snapshot.id,
                Message.resolved_timestamp <= prediction_at,
            )
            .order_by(Message.resolved_timestamp, Message.id)
        )
    )
    if not selected:
        return AsOfSnapshot(
            snapshot_id=snapshot.id,
            prediction_time=prediction_at,
            rows=[],
            support_start_at=None,
            support_end_at=None,
            max_input_available_at=None,
            revision_ids=[],
        )

    selected_revision_numbers = {
        message.id: revision.revision_number for message, revision, _conversation in selected
    }
    messages = {
        message.id: (message, conversation)
        for message, _revision, conversation in selected
    }
    candidates: dict[str, list[tuple[MessageRevision, RevisionAvailability]]] = {
        message_id: [] for message_id in messages
    }
    for revision in session.scalars(
        select(MessageRevision)
        .where(MessageRevision.message_id.in_(messages))
        .order_by(MessageRevision.message_id, MessageRevision.revision_number)
    ):
        if revision.revision_number > selected_revision_numbers[revision.message_id]:
            continue
        message, conversation = messages[revision.message_id]
        availability = _revision_availability(revision, message, conversation)
        candidates[revision.message_id].append((revision, availability))

    resolved_rows: list[tuple[Message, MessageRevision]] = []
    resolved_availability: list[RevisionAvailability] = []
    for message, _selected_revision, _conversation in selected:
        revisions = candidates[message.id]
        unknown = [
            availability.revision_id
            for _revision, availability in revisions
            if availability.status != KNOWN
        ]
        if unknown:
            raise ValueError(
                "predictive as-of analysis is blocked by unknown revision availability: "
                + ", ".join(unknown)
            )
        eligible = [
            (revision, availability)
            for revision, availability in revisions
            if availability.evidence_available_at is not None
            and availability.evidence_available_at <= prediction_at
        ]
        if not eligible:
            raise ValueError(
                "predictive as-of analysis cannot reconstruct historical text for message "
                f"{message.id} at {prediction_at.isoformat()}"
            )
        revision, availability = max(
            eligible,
            key=lambda item: (item[0].revision_number, item[0].id),
        )
        resolved_rows.append((message, revision))
        resolved_availability.append(availability)

    support = [availability.event_at for availability in resolved_availability]
    inputs = [
        availability.evidence_available_at
        for availability in resolved_availability
        if availability.evidence_available_at is not None
    ]
    return AsOfSnapshot(
        snapshot_id=snapshot.id,
        prediction_time=prediction_at,
        rows=resolved_rows,
        support_start_at=min(support),
        support_end_at=max(support),
        max_input_available_at=max(inputs),
        revision_ids=[revision.id for _message, revision in resolved_rows],
    )


def snapshot_availability(session: Session, snapshot_id: str) -> SnapshotAvailability:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None:
        raise LookupError("corpus snapshot not found")
    statement = (
        select(
            MessageRevision.id.label("revision_id"),
            Message.resolved_timestamp.label("resolved_timestamp"),
            MessageRevision.edited_at.label("edited_at"),
            MessageRevision.created_at.label("created_at"),
            MessageRevision.revision_number.label("revision_number"),
            MessageRevision.revision_kind.label("revision_kind"),
            Message.source_tombstone.label("source_tombstone"),
            Conversation.platform.label("platform"),
        )
        .join(
            SnapshotMessageRevision,
            SnapshotMessageRevision.message_id == Message.id,
        )
        .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(SnapshotMessageRevision.snapshot_id == snapshot.id)
        .order_by(Message.resolved_timestamp, Message.id)
        .execution_options(stream_results=True, yield_per=2000)
    )
    revision_ids: list[str] = []
    unknown: list[str] = []
    support_start: datetime | None = None
    support_end: datetime | None = None
    max_exact_input: datetime | None = None
    max_observed_bound: datetime | None = None

    for row in session.execute(statement):
        event_at = utc(row.resolved_timestamp)
        if event_at is None:
            raise ValueError("message is missing its resolved event timestamp")
        edited_at = utc(row.edited_at)
        first_observed_at = utc(row.created_at)
        revision_ids.append(row.revision_id)

        if support_start is None or event_at < support_start:
            support_start = event_at
        if support_end is None or event_at > support_end:
            support_end = event_at

        if edited_at is not None:
            evidence_available_at: datetime | None = max(event_at, edited_at)
            upper_bound_at: datetime | None = evidence_available_at
            is_known = True
        elif (
            row.platform == "telegram"
            and row.revision_number == 1
            and row.revision_kind == "original"
            and not row.source_tombstone
        ):
            evidence_available_at = event_at
            upper_bound_at = event_at
            is_known = True
        else:
            evidence_available_at = None
            upper_bound_at = first_observed_at
            is_known = False

        if not is_known:
            unknown.append(row.revision_id)
        elif evidence_available_at is not None and (
            max_exact_input is None or evidence_available_at > max_exact_input
        ):
            max_exact_input = evidence_available_at

        if upper_bound_at is not None and (
            max_observed_bound is None or upper_bound_at > max_observed_bound
        ):
            max_observed_bound = upper_bound_at

    if not revision_ids:
        return SnapshotAvailability(
            snapshot_id=snapshot.id,
            input_availability_status=KNOWN,
            max_input_available_at=None,
            support_start_at=None,
            support_end_at=None,
            retrospective_observed_by=utc(snapshot.created_at),
            revision_ids=[],
            unknown_revision_ids=[],
        )
    return SnapshotAvailability(
        snapshot_id=snapshot.id,
        input_availability_status=KNOWN if not unknown else UNKNOWN,
        max_input_available_at=max_exact_input if not unknown else None,
        support_start_at=support_start,
        support_end_at=support_end,
        retrospective_observed_by=(
            max_observed_bound if max_observed_bound is not None else utc(snapshot.created_at)
        ),
        revision_ids=revision_ids,
        unknown_revision_ids=unknown,
    )


def retrospective_fit_scope(
    availability: SnapshotAvailability,
    *,
    computed_at: datetime,
    fit_applicable: bool = True,
) -> dict[str, Any]:
    fit_known = fit_applicable and availability.input_availability_status == KNOWN
    return {
        "mode": "RETROSPECTIVE_SNAPSHOT",
        "prediction_time": None,
        "input_availability_status": availability.input_availability_status,
        "max_input_available_at": (
            availability.max_input_available_at.isoformat()
            if availability.max_input_available_at
            else None
        ),
        "fit_availability_status": (
            KNOWN
            if fit_known
            else NOT_APPLICABLE
            if not fit_applicable
            else UNKNOWN
        ),
        "max_fit_available_at": (
            availability.max_input_available_at.isoformat()
            if fit_known and availability.max_input_available_at
            else None
        ),
        "support_start_at": (
            availability.support_start_at.isoformat()
            if availability.support_start_at
            else None
        ),
        "support_end_at": (
            availability.support_end_at.isoformat() if availability.support_end_at else None
        ),
        "computed_at": utc(computed_at).isoformat(),
        "retrospective_observed_by": (
            availability.retrospective_observed_by.isoformat()
            if availability.retrospective_observed_by
            else None
        ),
        "unknown_revision_ids": availability.unknown_revision_ids,
        "predictive_eligible": False,
        "predictive_reason": (
            "full_snapshot_fit_uses_future_relative_to_earlier_events"
            if fit_applicable
            else "full_snapshot_dependency_uses_future_relative_to_earlier_events"
        ),
    }


def feature_available_at(
    *,
    input_status: str,
    input_available_at: datetime | None,
    fit_status: str,
    fit_available_at: datetime | None,
) -> tuple[str, datetime | None]:
    if input_status != KNOWN:
        return UNKNOWN, None
    input_at = utc(input_available_at)
    if input_at is None:
        return UNKNOWN, None
    if fit_status == NOT_APPLICABLE:
        return KNOWN, input_at
    if fit_status != KNOWN:
        return UNKNOWN, None
    fit_at = utc(fit_available_at)
    if fit_at is None:
        return UNKNOWN, None
    return KNOWN, max(input_at, fit_at)
