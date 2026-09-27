from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Conversation, Message, MessageRevision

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
