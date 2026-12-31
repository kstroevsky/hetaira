from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .importers.base import MembershipHistoryMetadata, ObservationBoundaryMetadata
from .importers.service import PARSERS
from .models import (
    Conversation,
    Corpus,
    CorpusSnapshot,
    ImportRun,
    Message,
    ObservationWindow,
    SnapshotMessageRevision,
    SourceArtifact,
    SourceCompletenessProfile,
    new_id,
)

OBSERVATION_PROFILE_VERSION = "source-completeness-v3"
KNOWN = "KNOWN"
UNKNOWN = "UNKNOWN"
UNAVAILABLE = "UNAVAILABLE"


@dataclass(frozen=True)
class ObservationArtifacts:
    window: ObservationWindow
    profile: SourceCompletenessProfile


@dataclass(frozen=True)
class SourceContext:
    snapshot: CorpusSnapshot
    import_run: ImportRun
    artifact: SourceArtifact | None


class ObservationCompletenessService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def build_snapshot(
        self, corpus_id: str, *, snapshot_id: str | None = None
    ) -> list[ObservationArtifacts]:
        snapshot = self._snapshot(corpus_id, snapshot_id)
        conversation_ids = list(
            self.session.scalars(
                select(Message.conversation_id)
                .join(
                    SnapshotMessageRevision,
                    SnapshotMessageRevision.message_id == Message.id,
                )
                .where(SnapshotMessageRevision.snapshot_id == snapshot.id)
                .distinct()
                .order_by(Message.conversation_id)
            )
        )
        return [self.build(snapshot.id, conversation_id) for conversation_id in conversation_ids]

    def build(self, snapshot_id: str, conversation_id: str) -> ObservationArtifacts:
        existing = self.session.scalar(
            select(SourceCompletenessProfile).where(
                SourceCompletenessProfile.snapshot_id == snapshot_id,
                SourceCompletenessProfile.conversation_id == conversation_id,
                SourceCompletenessProfile.profile_version == OBSERVATION_PROFILE_VERSION,
            )
        )
        if existing is not None:
            window = self.session.get(ObservationWindow, existing.observation_window_id)
            if window is None:
                raise RuntimeError("source completeness profile is missing its observation window")
            return ObservationArtifacts(window=window, profile=existing)

        snapshot = self.session.get(CorpusSnapshot, snapshot_id)
        if snapshot is None:
            raise LookupError("corpus snapshot not found")
        conversation = self.session.get(Conversation, conversation_id)
        if conversation is None:
            raise LookupError("conversation not found")
        if conversation.corpus_id != snapshot.corpus_id:
            raise ValueError("conversation does not belong to the selected snapshot corpus")

        messages = list(
            self.session.scalars(
                select(Message)
                .join(
                    SnapshotMessageRevision,
                    SnapshotMessageRevision.message_id == Message.id,
                )
                .where(
                    SnapshotMessageRevision.snapshot_id == snapshot.id,
                    Message.conversation_id == conversation.id,
                )
                .order_by(Message.resolved_timestamp, Message.id)
            )
        )
        if not messages:
            raise ValueError("conversation is not present in the selected snapshot")

        source = self._source_context(snapshot, conversation.id)
        (
            source_evidence,
            source_warnings,
            boundary_metadata,
            membership_metadata,
        ) = self._source_evidence(source)
        lineage = self._source_lineage(snapshot, conversation, source)
        observed_start = messages[0].resolved_timestamp
        observed_end = messages[-1].resolved_timestamp
        boundary, boundary_warnings = self._window_boundary(
            observed_end=observed_end,
            metadata=boundary_metadata,
        )
        source_warnings = [*source_warnings, *boundary_warnings]
        lineage = {
            **lineage,
            "observation_boundary": boundary["source_evidence"],
        }
        export_cutoff_at = boundary["export_cutoff_at"]
        export_cutoff_status = boundary["export_cutoff_status"]
        starts_mid_conversation = boundary["starts_mid_conversation"]
        starts_mid_conversation_status = boundary["starts_mid_conversation_status"]
        end_at_cutoff = boundary["end_at_cutoff"]
        end_at_cutoff_status = boundary["end_at_cutoff_status"]
        censor_at = boundary["censor_at"]
        censor_basis = boundary["censor_basis"]
        prior_history_status = boundary["prior_history_status"]

        window_payload = {
            "snapshot_id": snapshot.id,
            "conversation_id": conversation.id,
            "profile_version": OBSERVATION_PROFILE_VERSION,
            "source_snapshot_id": source.snapshot.id if source else None,
            "source_import_run_id": source.import_run.id if source else None,
            "source_artifact_id": source.artifact.id if source and source.artifact else None,
            "observed_start_at": self._iso(observed_start),
            "observed_end_at": self._iso(observed_end),
            "export_cutoff_at": self._iso(export_cutoff_at),
            "export_cutoff_status": export_cutoff_status,
            "starts_mid_conversation": starts_mid_conversation,
            "starts_mid_conversation_status": starts_mid_conversation_status,
            "end_at_cutoff": end_at_cutoff,
            "end_at_cutoff_status": end_at_cutoff_status,
            "censor_at": self._iso(censor_at),
            "censor_basis": censor_basis,
            "prior_history_status": prior_history_status,
            "source_lineage": lineage,
        }
        window = ObservationWindow(
            id=new_id(),
            snapshot_id=snapshot.id,
            conversation_id=conversation.id,
            profile_version=OBSERVATION_PROFILE_VERSION,
            source_snapshot_id=source.snapshot.id if source else None,
            source_import_run_id=source.import_run.id if source else None,
            source_artifact_id=source.artifact.id if source and source.artifact else None,
            observed_start_at=observed_start,
            observed_end_at=observed_end,
            export_cutoff_at=export_cutoff_at,
            export_cutoff_status=export_cutoff_status,
            starts_mid_conversation=starts_mid_conversation,
            starts_mid_conversation_status=starts_mid_conversation_status,
            end_at_cutoff=end_at_cutoff,
            end_at_cutoff_status=end_at_cutoff_status,
            censor_at=censor_at,
            censor_basis=censor_basis,
            prior_history_status=prior_history_status,
            source_lineage=lineage,
            content_hash=self._hash(window_payload),
        )
        self.session.add(window)
        self.session.flush()

        dimensions = self._dimensions(
            messages,
            platform=source.import_run.platform if source else None,
            source_evidence=source_evidence,
            membership_metadata=membership_metadata,
            observed_start=observed_start,
            observed_end=observed_end,
        )
        profile_payload = {
            "observation_window_hash": window.content_hash,
            "snapshot_id": snapshot.id,
            "conversation_id": conversation.id,
            "profile_version": OBSERVATION_PROFILE_VERSION,
            **dimensions,
            "source_warnings": source_warnings,
        }
        profile = SourceCompletenessProfile(
            id=new_id(),
            observation_window_id=window.id,
            snapshot_id=snapshot.id,
            conversation_id=conversation.id,
            profile_version=OBSERVATION_PROFILE_VERSION,
            source_warnings=source_warnings,
            content_hash=self._hash(profile_payload),
            **dimensions,
        )
        self.session.add(profile)
        self.session.flush()
        return ObservationArtifacts(window=window, profile=profile)

    def payload(self, profile_id: str) -> dict[str, Any]:
        profile = self.session.get(SourceCompletenessProfile, profile_id)
        if profile is None:
            raise LookupError("source completeness profile not found")
        window = self.session.get(ObservationWindow, profile.observation_window_id)
        if window is None:
            raise RuntimeError("source completeness profile is missing its observation window")
        return {
            "window": {
                "id": window.id,
                "snapshot_id": window.snapshot_id,
                "conversation_id": window.conversation_id,
                "profile_version": window.profile_version,
                "source_snapshot_id": window.source_snapshot_id,
                "source_import_run_id": window.source_import_run_id,
                "source_artifact_id": window.source_artifact_id,
                "observed_start_at": window.observed_start_at,
                "observed_end_at": window.observed_end_at,
                "export_cutoff_at": window.export_cutoff_at,
                "export_cutoff_status": window.export_cutoff_status,
                "starts_mid_conversation": window.starts_mid_conversation,
                "starts_mid_conversation_status": window.starts_mid_conversation_status,
                "end_at_cutoff": window.end_at_cutoff,
                "end_at_cutoff_status": window.end_at_cutoff_status,
                "censor_at": window.censor_at,
                "censor_basis": window.censor_basis,
                "prior_history_status": window.prior_history_status,
                "source_lineage": window.source_lineage,
                "content_hash": window.content_hash,
            },
            "profile": {
                "id": profile.id,
                "observation_window_id": profile.observation_window_id,
                "snapshot_id": profile.snapshot_id,
                "conversation_id": profile.conversation_id,
                "profile_version": profile.profile_version,
                "missing_reply_targets": profile.missing_reply_targets,
                "tombstone_evidence": profile.tombstone_evidence,
                "unknown_senders": profile.unknown_senders,
                "join_leave_event_coverage": profile.join_leave_event_coverage,
                "reaction_coverage": profile.reaction_coverage,
                "edit_coverage": profile.edit_coverage,
                "timestamp_confidence": profile.timestamp_confidence,
                "source_warnings": profile.source_warnings,
                "content_hash": profile.content_hash,
            },
        }

    def _source_context(
        self, snapshot: CorpusSnapshot, conversation_id: str
    ) -> SourceContext | None:
        cursor: CorpusSnapshot | None = snapshot
        seen: set[str] = set()
        while cursor is not None:
            if cursor.id in seen:
                raise RuntimeError("corpus snapshot ancestry contains a cycle")
            seen.add(cursor.id)
            import_run = self.session.scalar(
                select(ImportRun)
                .where(
                    ImportRun.snapshot_id == cursor.id,
                    ImportRun.conversation_id == conversation_id,
                    ImportRun.status == "completed",
                )
                .order_by(ImportRun.completed_at.desc(), ImportRun.id.desc())
            )
            if import_run is not None:
                artifact = self.session.scalar(
                    select(SourceArtifact).where(SourceArtifact.snapshot_id == cursor.id)
                )
                return SourceContext(snapshot=cursor, import_run=import_run, artifact=artifact)
            cursor = (
                self.session.get(CorpusSnapshot, cursor.parent_snapshot_id)
                if cursor.parent_snapshot_id
                else None
            )
        return None

    def _source_evidence(
        self, source: SourceContext | None
    ) -> tuple[
        dict[str, Any],
        list[str],
        ObservationBoundaryMetadata | None,
        MembershipHistoryMetadata | None,
    ]:
        if source is None:
            return {}, ["source_lineage_unknown_for_selected_conversation"], None, None
        warnings = list(source.import_run.warnings or [])
        path = Path(source.import_run.object_path)
        checkpoint = source.import_run.checkpoint or {}
        is_merged_json = source.import_run.media_type == "application/json" and (
            checkpoint.get("import_mode") == "merged_export" or "merge_manifest" in checkpoint
        )
        parser = PARSERS["telegram"] if is_merged_json else PARSERS.get(source.import_run.platform)
        if parser is None:
            return (
                {},
                [*warnings, "source_parser_unavailable_for_completeness_profile"],
                None,
                None,
            )
        if not path.exists():
            return (
                {},
                [*warnings, "source_artifact_missing_for_completeness_profile"],
                None,
                None,
            )

        metadata = parser.metadata(path)

        reply_targets: list[str] = []
        tombstone_count = 0
        edited_count = 0
        reaction_message_count = 0
        reaction_total = 0
        service_event_count = 0
        source_record_count = 0
        for item in parser.iter_messages(path):
            source_record_count += 1
            if item.reply_to_external_id:
                reply_targets.append(item.reply_to_external_id)
            tombstone_count += int(item.tombstone)
            merged_edited = False
            if is_merged_json:
                raw_source = item.metadata.get("source")
                merge_meta = (
                    raw_source.get("hetaira_merge") if isinstance(raw_source, dict) else None
                )
                rev_count = merge_meta.get("revision_count") if isinstance(merge_meta, dict) else 0
                merged_edited = (
                    isinstance(rev_count, int)
                    and not isinstance(rev_count, bool)
                    and rev_count > 1
                )
            edited_count += int(item.edited_at is not None or merged_edited)
            reactions = item.metadata.get("reactions")
            if isinstance(reactions, list) and reactions:
                reaction_message_count += 1
                for reaction in reactions:
                    if isinstance(reaction, dict):
                        count = reaction.get("count", 1)
                        reaction_total += count if isinstance(count, int) else 1
                    else:
                        reaction_total += 1
            if item.message_type == "service" or (
                isinstance(item.metadata.get("source"), dict)
                and item.metadata["source"].get("action") is not None
            ):
                service_event_count += 1
        return (
            {
                "source_record_count": source_record_count,
                "reply_targets": reply_targets,
                "tombstone_count": tombstone_count,
                "edited_count": edited_count,
                "reaction_message_count": reaction_message_count,
                "reaction_total": reaction_total,
                "service_event_count": service_event_count,
            },
            list(dict.fromkeys([*warnings, *metadata.warnings])),
            metadata.observation_boundary,
            metadata.membership_history,
        )

    @classmethod
    def _window_boundary(
        cls,
        *,
        observed_end: datetime,
        metadata: ObservationBoundaryMetadata | None,
    ) -> tuple[dict[str, Any], list[str]]:
        warnings: list[str] = []
        observed_end_utc = cls._aware(observed_end)
        export_cutoff_at: datetime | None = None
        export_cutoff_status = UNKNOWN
        censor_at = observed_end
        censor_basis = "LAST_OBSERVED_EVENT_CONSERVATIVE"

        source_evidence: dict[str, Any] = {
            "export_cutoff": {"status": UNKNOWN},
            "starts_mid_conversation": {"status": UNKNOWN},
            "end_at_cutoff": {"status": UNKNOWN},
        }
        if metadata is not None and metadata.export_cutoff_trustworthy:
            cutoff = metadata.export_cutoff_at
            basis = metadata.export_cutoff_basis
            if cutoff is None or not basis:
                warnings.append("trustworthy_export_cutoff_missing_value_or_basis")
            else:
                cutoff_utc = cls._aware(cutoff)
                if cutoff_utc < observed_end_utc:
                    warnings.append("documented_export_cutoff_precedes_observed_end")
                else:
                    stored_cutoff = cls._match_datetime_representation(cutoff_utc, observed_end)
                    export_cutoff_at = stored_cutoff
                    export_cutoff_status = KNOWN
                    censor_at = stored_cutoff
                    censor_basis = "TRUSTWORTHY_DOCUMENTED_EXPORT_CUTOFF"
                    source_evidence["export_cutoff"] = {
                        "status": KNOWN,
                        "at": cls._iso(cutoff_utc),
                        "basis": basis,
                    }

        starts_mid_conversation = None
        starts_mid_conversation_status = UNKNOWN
        if metadata is not None and metadata.starts_mid_conversation_trustworthy:
            if (
                metadata.starts_mid_conversation is None
                or not metadata.starts_mid_conversation_basis
            ):
                warnings.append("trustworthy_start_boundary_missing_value_or_basis")
            else:
                starts_mid_conversation = metadata.starts_mid_conversation
                starts_mid_conversation_status = KNOWN
                source_evidence["starts_mid_conversation"] = {
                    "status": KNOWN,
                    "value": starts_mid_conversation,
                    "basis": metadata.starts_mid_conversation_basis,
                }

        end_at_cutoff = None
        end_at_cutoff_status = UNKNOWN
        if metadata is not None and metadata.end_at_cutoff_trustworthy:
            if metadata.end_at_cutoff is None or not metadata.end_at_cutoff_basis:
                warnings.append("trustworthy_end_boundary_missing_value_or_basis")
            elif export_cutoff_status != KNOWN:
                warnings.append("end_at_cutoff_requires_trustworthy_export_cutoff")
            else:
                end_at_cutoff = metadata.end_at_cutoff
                end_at_cutoff_status = KNOWN
                source_evidence["end_at_cutoff"] = {
                    "status": KNOWN,
                    "value": end_at_cutoff,
                    "basis": metadata.end_at_cutoff_basis,
                }

        prior_history_status = (
            "COMPLETE"
            if starts_mid_conversation_status == KNOWN and starts_mid_conversation is False
            else "UNKNOWN_LEFT_TRUNCATION"
        )
        return (
            {
                "export_cutoff_at": export_cutoff_at,
                "export_cutoff_status": export_cutoff_status,
                "starts_mid_conversation": starts_mid_conversation,
                "starts_mid_conversation_status": starts_mid_conversation_status,
                "end_at_cutoff": end_at_cutoff,
                "end_at_cutoff_status": end_at_cutoff_status,
                "censor_at": censor_at,
                "censor_basis": censor_basis,
                "prior_history_status": prior_history_status,
                "source_evidence": source_evidence,
            },
            warnings,
        )

    def _dimensions(
        self,
        messages: list[Message],
        *,
        platform: str | None,
        source_evidence: dict[str, Any],
        membership_metadata: MembershipHistoryMetadata | None,
        observed_start: datetime,
        observed_end: datetime,
    ) -> dict[str, dict[str, Any]]:
        external_ids = {message.external_id for message in messages}
        source_available = bool(source_evidence)
        reply_supported = None if platform is None else platform in {"telegram", "telegram_html"}
        tombstone_supported = None if platform is None else platform == "telegram"
        reaction_supported = (
            None if platform is None else platform in {"telegram", "telegram_html"}
        )
        edit_supported = None if platform is None else platform == "telegram"

        if source_available and reply_supported is True:
            reply_targets = source_evidence["reply_targets"]
            missing = [target for target in reply_targets if target not in external_ids]
            missing_reply_targets = {
                "status": KNOWN,
                "explicit_reply_reference_count": len(reply_targets),
                "missing_target_count": len(missing),
                "missing_target_external_ids": sorted(set(missing)),
                "basis": "source_native_reply_references_resolved_against_snapshot",
            }
        else:
            missing_reply_targets = self._unobserved_dimension(
                UNKNOWN if reply_supported is None or reply_supported else UNAVAILABLE,
                (
                    "source evidence unavailable"
                    if reply_supported
                    else (
                        "source format unknown"
                        if reply_supported is None
                        else "source format has no reply structure"
                    )
                ),
            )

        tombstone_evidence = self._count_dimension(
            source_available,
            tombstone_supported,
            source_evidence.get("tombstone_count"),
            "explicit_source_tombstones_only",
            "source format has no explicit tombstone structure",
        )
        reaction_coverage = self._count_dimension(
            source_available,
            reaction_supported,
            source_evidence.get("reaction_message_count"),
            "source_native_reaction_markup",
            "source format has no reaction structure",
            extra={"reaction_total": source_evidence.get("reaction_total", 0)},
        )
        edit_coverage = self._count_dimension(
            source_available,
            edit_supported,
            source_evidence.get("edited_count"),
            "source_native_edit_timestamp",
            "source format has no edit structure",
        )

        join_leave_event_coverage = self._membership_coverage(
            messages,
            platform=platform,
            source_available=source_available,
            source_evidence=source_evidence,
            metadata=membership_metadata,
            observed_start=observed_start,
            observed_end=observed_end,
        )

        unknown_count = sum(message.sender_id is None for message in messages)
        user_messages = [message for message in messages if message.message_type == "message"]
        unresolved_user_count = sum(message.sender_id is None for message in user_messages)
        unknown_senders = {
            "status": KNOWN,
            "message_count": len(messages),
            "unknown_sender_count": unknown_count,
            "unknown_sender_fraction": unknown_count / len(messages),
            "user_message_count": len(user_messages),
            "unresolved_user_sender_count": unresolved_user_count,
            "basis": "snapshot_message_sender_resolution",
        }

        confidences = [float(message.resolution_confidence) for message in messages]
        confidence_counts = Counter(f"{value:.6g}" for value in confidences)
        assumptions = Counter(
            message.source_timezone_assumption or "SOURCE_TIMESTAMP_EXPLICIT_OR_UNSPECIFIED"
            for message in messages
        )
        timestamp_confidence = {
            "status": KNOWN,
            "message_count": len(messages),
            "minimum": min(confidences),
            "mean": sum(confidences) / len(confidences),
            "maximum": max(confidences),
            "below_full_confidence_count": sum(value < 1.0 for value in confidences),
            "by_confidence": dict(sorted(confidence_counts.items())),
            "timezone_assumptions": dict(sorted(assumptions.items())),
            "basis": "snapshot_message_timestamp_resolution",
        }
        return {
            "missing_reply_targets": missing_reply_targets,
            "tombstone_evidence": tombstone_evidence,
            "unknown_senders": unknown_senders,
            "join_leave_event_coverage": join_leave_event_coverage,
            "reaction_coverage": reaction_coverage,
            "edit_coverage": edit_coverage,
            "timestamp_confidence": timestamp_confidence,
        }

    @classmethod
    def _membership_coverage(
        cls,
        messages: list[Message],
        *,
        platform: str | None,
        source_available: bool,
        source_evidence: dict[str, Any],
        metadata: MembershipHistoryMetadata | None,
        observed_start: datetime,
        observed_end: datetime,
    ) -> dict[str, Any]:
        service_count = source_evidence.get("service_event_count") if source_available else None
        if metadata is None or not metadata.complete_and_trustworthy:
            if platform in {"telegram", "telegram_html"} and source_available:
                return {
                    "status": UNKNOWN,
                    "service_event_count": service_count,
                    "basis": "service_events_preserved_but_join_leave_semantics_not_normalized",
                    "reason": (
                        "membership-event completeness cannot be established from current "
                        "parser output"
                    ),
                }
            if platform in {"telegram", "telegram_html"}:
                return cls._unobserved_dimension(UNKNOWN, "source evidence unavailable")
            if platform is None:
                return cls._unobserved_dimension(
                    UNKNOWN, "source format and lineage are unknown"
                )
            return cls._unobserved_dimension(
                UNAVAILABLE, "source format has no normalized membership-event structure"
            )

        if not source_available:
            return cls._unobserved_dimension(
                UNKNOWN, "declared membership history cannot be verified without source evidence"
            )
        if (
            not metadata.basis
            or metadata.coverage_start_at is None
            or metadata.coverage_end_at is None
        ):
            return cls._unobserved_dimension(
                UNKNOWN, "trustworthy membership history is missing basis or coverage bounds"
            )

        start = cls._aware(metadata.coverage_start_at)
        end = cls._aware(metadata.coverage_end_at)
        if start > end:
            return cls._unobserved_dimension(
                UNKNOWN, "trustworthy membership history has an invalid coverage interval"
            )
        initial_external_ids = list(metadata.initial_member_external_ids)
        if any(not item for item in initial_external_ids) or len(initial_external_ids) != len(
            set(initial_external_ids)
        ):
            return cls._unobserved_dimension(
                UNKNOWN, "trustworthy membership history has invalid initial member identities"
            )

        source_orders = [event.source_order for event in metadata.events]
        if any(order < 0 for order in source_orders) or len(source_orders) != len(
            set(source_orders)
        ):
            return cls._unobserved_dimension(
                UNKNOWN, "trustworthy membership history requires unique nonnegative source order"
            )
        normalized_events = sorted(
            metadata.events,
            key=lambda event: (cls._aware(event.occurred_at), event.source_order),
        )
        active = set(initial_external_ids)
        for event in normalized_events:
            event_at = cls._aware(event.occurred_at)
            if event.action not in {"JOIN", "LEAVE"} or not event.participant_external_id:
                return cls._unobserved_dimension(
                    UNKNOWN, "trustworthy membership history contains an invalid event"
                )
            if event_at < start or event_at > end:
                return cls._unobserved_dimension(
                    UNKNOWN, "trustworthy membership event falls outside declared coverage"
                )
            if event.action == "JOIN":
                if event.participant_external_id in active:
                    return cls._unobserved_dimension(
                        UNKNOWN, "trustworthy membership history contains an inconsistent join"
                    )
                active.add(event.participant_external_id)
            else:
                if event.participant_external_id not in active:
                    return cls._unobserved_dimension(
                        UNKNOWN, "trustworthy membership history contains an inconsistent leave"
                    )
                active.remove(event.participant_external_id)

        resolved_by_external: dict[str, str] = {}
        conflicts: set[str] = set()
        for message in messages:
            external_id = message.raw_metadata.get("sender_external_id")
            if not isinstance(external_id, str) or not external_id or message.sender_id is None:
                continue
            prior = resolved_by_external.get(external_id)
            if prior is not None and prior != message.sender_id:
                conflicts.add(external_id)
            else:
                resolved_by_external[external_id] = message.sender_id
        for external_id in conflicts:
            resolved_by_external.pop(external_id, None)

        all_external_ids = set(initial_external_ids) | {
            event.participant_external_id for event in normalized_events
        }
        unresolved = sorted(all_external_ids - set(resolved_by_external))
        serialized_events = [
            {
                "participant_external_id": event.participant_external_id,
                "participant_id": resolved_by_external.get(event.participant_external_id),
                "action": event.action,
                "occurred_at": cls._iso(cls._aware(event.occurred_at)),
                "source_order": event.source_order,
                "source_external_id": event.source_external_id,
            }
            for event in normalized_events
        ]
        return {
            "status": KNOWN,
            "basis": metadata.basis,
            "coverage_start_at": cls._iso(start),
            "coverage_end_at": cls._iso(end),
            "covers_observation_window": (
                start <= cls._aware(observed_start) and end >= cls._aware(observed_end)
            ),
            "initial_members": [
                {
                    "participant_external_id": external_id,
                    "participant_id": resolved_by_external.get(external_id),
                }
                for external_id in sorted(initial_external_ids)
            ],
            "events": serialized_events,
            "event_count": len(serialized_events),
            "unresolved_member_external_ids": unresolved,
            "unresolved_member_reference_count": len(unresolved),
            "tie_policy": "membership_events_require_strictly_pre_event_timestamp",
        }

    @staticmethod
    def _count_dimension(
        source_available: bool,
        supported: bool | None,
        count: int | None,
        basis: str,
        unavailable_reason: str,
        *,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if supported is None:
            return ObservationCompletenessService._unobserved_dimension(
                UNKNOWN, "source format and lineage are unknown"
            )
        if not supported:
            return ObservationCompletenessService._unobserved_dimension(
                UNAVAILABLE, unavailable_reason
            )
        if not source_available:
            return ObservationCompletenessService._unobserved_dimension(
                UNKNOWN, "source evidence unavailable"
            )
        return {
            "status": KNOWN,
            "evidenced_count": int(count or 0),
            "basis": basis,
            **(extra or {}),
        }

    @staticmethod
    def _unobserved_dimension(status: str, reason: str) -> dict[str, Any]:
        return {"status": status, "evidenced_count": None, "reason": reason}

    def _source_lineage(
        self,
        selected_snapshot: CorpusSnapshot,
        conversation: Conversation,
        source: SourceContext | None,
    ) -> dict[str, Any]:
        if source is None:
            return {
                "status": UNKNOWN,
                "selected_snapshot_id": selected_snapshot.id,
                "conversation_id": conversation.id,
                "reason": "no completed source import found in snapshot ancestry",
            }
        return {
            "status": KNOWN,
            "selected_snapshot_id": selected_snapshot.id,
            "conversation_id": conversation.id,
            "source_snapshot_id": source.snapshot.id,
            "source_import_run_id": source.import_run.id,
            "source_artifact_id": source.artifact.id if source.artifact else None,
            "source_hash": source.import_run.source_hash,
            "platform": source.import_run.platform,
            "source_namespace": source.import_run.source_namespace,
            "original_name": source.import_run.original_name,
            "inherited_from_ancestor": source.snapshot.id != selected_snapshot.id,
        }

    def _snapshot(self, corpus_id: str, snapshot_id: str | None) -> CorpusSnapshot:
        corpus = self.session.get(Corpus, corpus_id)
        if corpus is None:
            raise LookupError("corpus not found")
        snapshot = (
            self.session.get(CorpusSnapshot, snapshot_id)
            if snapshot_id
            else self.session.scalar(
                select(CorpusSnapshot)
                .where(CorpusSnapshot.corpus_id == corpus.id)
                .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
            )
        )
        if snapshot is None:
            raise LookupError("corpus snapshot not found")
        if snapshot.corpus_id != corpus.id:
            raise ValueError("selected snapshot does not belong to the corpus")
        return snapshot

    @staticmethod
    def _iso(value: datetime | None) -> str | None:
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC).isoformat()

    @staticmethod
    def _aware(value: datetime) -> datetime:
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)

    @staticmethod
    def _match_datetime_representation(value: datetime, reference: datetime) -> datetime:
        if reference.tzinfo is None:
            return value.astimezone(UTC).replace(tzinfo=None)
        return value.astimezone(reference.tzinfo)

    @staticmethod
    def _hash(payload: dict[str, Any]) -> str:
        encoded = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
        return hashlib.sha256(encoded).hexdigest()
