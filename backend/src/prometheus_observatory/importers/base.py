from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Protocol


@dataclass(slots=True)
class NormalizedAttachment:
    path: str
    media_type: str | None = None
    caption: str | None = None
    metadata: dict = field(default_factory=dict)


@dataclass(slots=True)
class NormalizedMessage:
    external_id: str
    sender_external_id: str | None
    sender_name: str
    sent_at: datetime
    source_local_timestamp: str
    source_timezone_assumption: str | None
    resolution_confidence: float
    text: str
    reply_to_external_id: str | None = None
    message_type: str = "message"
    edited_at: datetime | None = None
    tombstone: bool = False
    metadata: dict = field(default_factory=dict)
    attachments: list[NormalizedAttachment] = field(default_factory=list)


@dataclass(slots=True)
class NormalizedConversation:
    external_id: str
    title: str
    platform: str
    messages: list[NormalizedMessage]
    warnings: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ObservationBoundaryMetadata:
    export_cutoff_at: datetime | None = None
    export_cutoff_basis: str | None = None
    export_cutoff_trustworthy: bool = False
    starts_mid_conversation: bool | None = None
    starts_mid_conversation_basis: str | None = None
    starts_mid_conversation_trustworthy: bool = False
    end_at_cutoff: bool | None = None
    end_at_cutoff_basis: str | None = None
    end_at_cutoff_trustworthy: bool = False


@dataclass(slots=True)
class MembershipEventMetadata:
    participant_external_id: str
    action: str
    occurred_at: datetime
    source_order: int
    source_external_id: str | None = None


@dataclass(slots=True)
class MembershipHistoryMetadata:
    complete_and_trustworthy: bool = False
    basis: str | None = None
    coverage_start_at: datetime | None = None
    coverage_end_at: datetime | None = None
    initial_member_external_ids: list[str] = field(default_factory=list)
    events: list[MembershipEventMetadata] = field(default_factory=list)


@dataclass(slots=True)
class ConversationMetadata:
    external_id: str
    title: str
    platform: str
    source_namespace: str
    warnings: list[str] = field(default_factory=list)
    observation_boundary: ObservationBoundaryMetadata = field(
        default_factory=ObservationBoundaryMetadata
    )
    membership_history: MembershipHistoryMetadata = field(
        default_factory=MembershipHistoryMetadata
    )


class ConversationParser(Protocol):
    def metadata(self, path: Path) -> ConversationMetadata: ...

    def iter_messages(self, path: Path) -> Iterator[NormalizedMessage]: ...
