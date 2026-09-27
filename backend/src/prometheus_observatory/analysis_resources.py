from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import Settings, get_settings
from .models import CorpusSnapshot, MessageRevision, SnapshotMessageRevision


class ExecutionClass(StrEnum):
    STREAMING = "STREAMING"
    MATRIX = "MATRIX"
    SMALL_N_RESEARCH = "SMALL-N RESEARCH"


@dataclass(frozen=True, slots=True)
class ResourceProfile:
    execution_class: ExecutionClass
    peak_memory_strategy: str
    output_rows_per_message_estimate: int
    bounded_state: dict[str, Any]


SMALL_N_PROFILE = ResourceProfile(
    execution_class=ExecutionClass.SMALL_N_RESEARCH,
    peak_memory_strategy=(
        "Corpus-scale rows, pair sets, fitted arrays, or dense intermediates may be materialized; "
        "execution is refused above the configured research cap."
    ),
    output_rows_per_message_estimate=4,
    bounded_state={},
)


PROFILES: dict[str, ResourceProfile] = {
    "human-annotation": ResourceProfile(
        execution_class=ExecutionClass.SMALL_N_RESEARCH,
        peak_memory_strategy=(
            "The annotation workflow samples a bounded selected set before human review; "
            "the selected-set size is used as the effective input for the research cap."
        ),
        output_rows_per_message_estimate=4,
        bounded_state={"annotation_target_max": 1_200},
    ),
    "deterministic-foundation": SMALL_N_PROFILE,
    "reasoning-graph": SMALL_N_PROFILE,
    "semantic-identity": SMALL_N_PROFILE,
    "interaction-dynamics": SMALL_N_PROFILE,
    "semantic-state-dynamics": SMALL_N_PROFILE,
    "network-sequence-dynamics": SMALL_N_PROFILE,
    "statistical-synthesis": SMALL_N_PROFILE,
    "experimental-information-affect": SMALL_N_PROFILE,
    "observatory-overview": SMALL_N_PROFILE,
    "stance-trajectories": SMALL_N_PROFILE,
    "outcome-events": SMALL_N_PROFILE,
    "knowledge-flow": SMALL_N_PROFILE,
    "specification-family-evaluation": ResourceProfile(
        execution_class=ExecutionClass.SMALL_N_RESEARCH,
        peak_memory_strategy=(
            "Evaluation materializes the predeclared finite specification family and supplied "
            "member outcomes; effective input is the bounded family membership."
        ),
        output_rows_per_message_estimate=2,
        bounded_state={},
    ),
    "reference-drift-repeat": ResourceProfile(
        execution_class=ExecutionClass.SMALL_N_RESEARCH,
        peak_memory_strategy=(
            "Repeat annotation operates on an explicitly selected bounded annotation-unit set; "
            "effective input is the selected repeat set."
        ),
        output_rows_per_message_estimate=4,
        bounded_state={},
    ),
    "recovery-laboratory": ResourceProfile(
        execution_class=ExecutionClass.SMALL_N_RESEARCH,
        peak_memory_strategy=(
            "Synthetic recovery simulations materialize arrays declared by the scenario and its "
            "fixed repetition schedule; snapshot membership is only an execution anchor."
        ),
        output_rows_per_message_estimate=2,
        bounded_state={},
    ),
    "recovery-contract-freeze": ResourceProfile(
        execution_class=ExecutionClass.SMALL_N_RESEARCH,
        peak_memory_strategy=(
            "Contract freezing materializes only the explicitly supplied development reports and "
            "their compact metrics before canonical serialization."
        ),
        output_rows_per_message_estimate=1,
        bounded_state={},
    ),
    "linguistic-analysis": ResourceProfile(
        execution_class=ExecutionClass.STREAMING,
        peak_memory_strategy=(
            "Keyset-paginated frozen-snapshot batches; coreference history is capped at 200 "
            "mentions and local-parser requests are capped at 32 messages."
        ),
        output_rows_per_message_estimate=6,
        bounded_state={"mention_history": 200, "local_parser_batch": 32},
    ),
    "conversation-graph": ResourceProfile(
        execution_class=ExecutionClass.STREAMING,
        peak_memory_strategy=(
            "Keyset-paginated frozen-snapshot batches with a bounded candidate history window."
        ),
        output_rows_per_message_estimate=8,
        bounded_state={"candidate_history_max": 200},
    ),
}


class AnalysisResourceService:
    def __init__(self, session: Session, settings: Settings | None = None) -> None:
        self.session = session
        self.settings = settings or get_settings()

    def preflight(
        self,
        snapshot: CorpusSnapshot,
        run_type: str,
        *,
        batch_size: int | None = None,
        window_size: int | None = None,
        include_encoder: bool | None = None,
        selected_messages: int | None = None,
    ) -> dict[str, Any]:
        profile = self._profile(run_type, include_encoder=include_encoder)
        message_count, text_codepoints = self._input_size(snapshot.id)
        if selected_messages is not None:
            if selected_messages < 0 or selected_messages > message_count:
                raise ValueError("selected message estimate must be within snapshot membership")
            effective_messages = selected_messages
        else:
            effective_messages = message_count

        configured_caps: dict[str, Any]
        allowed = True
        refusal_reason: str | None = None
        if profile.execution_class == ExecutionClass.SMALL_N_RESEARCH:
            configured_caps = {
                "max_input_messages": self.settings.analysis_small_n_max_messages,
            }
            if effective_messages > self.settings.analysis_small_n_max_messages:
                allowed = False
                refusal_reason = (
                    f"{run_type} is registered as SMALL-N RESEARCH and the frozen input has "
                    f"{effective_messages:,} messages, above the configured cap of "
                    f"{self.settings.analysis_small_n_max_messages:,}. Reduce the frozen input "
                    "with an explicit sampling/population manifest or use a bounded implementation."
                )
        elif profile.execution_class == ExecutionClass.STREAMING:
            configured_caps = {
                "max_batch_messages": self.settings.analysis_streaming_max_batch_size,
                "max_rss_mib": self.settings.analysis_streaming_max_rss_mib,
                "max_elapsed_seconds": self.settings.analysis_streaming_max_elapsed_seconds,
                "max_result_bytes": self.settings.analysis_streaming_max_result_bytes,
                **profile.bounded_state,
            }
            if (
                batch_size is not None
                and batch_size > self.settings.analysis_streaming_max_batch_size
            ):
                allowed = False
                refusal_reason = (
                    f"{run_type} batch_size={batch_size:,} exceeds the configured STREAMING "
                    f"batch cap of {self.settings.analysis_streaming_max_batch_size:,}."
                )
            if (
                allowed
                and window_size is not None
                and "candidate_history_max" in profile.bounded_state
                and window_size > int(profile.bounded_state["candidate_history_max"])
            ):
                allowed = False
                refusal_reason = (
                    f"{run_type} window_size={window_size:,} exceeds its bounded history cap of "
                    f"{int(profile.bounded_state['candidate_history_max']):,}."
                )
        else:
            configured_caps = {
                "max_matrix_messages": self.settings.analysis_matrix_max_messages,
            }
            if effective_messages > self.settings.analysis_matrix_max_messages:
                allowed = False
                refusal_reason = (
                    f"{run_type} matrix input has {effective_messages:,} messages, above the "
                    f"configured cap of {self.settings.analysis_matrix_max_messages:,}."
                )

        estimated_output_rows = (
            effective_messages * profile.output_rows_per_message_estimate
        )
        estimated_output_bytes = estimated_output_rows * 1_024
        return {
            "execution_class": profile.execution_class.value,
            "allowed": allowed,
            "refusal_reason": refusal_reason,
            "snapshot_id": snapshot.id,
            "snapshot_manifest_hash": snapshot.manifest_hash,
            "estimated_input": {
                "messages": effective_messages,
                "snapshot_messages": message_count,
                "text_codepoints": text_codepoints,
                "text_bytes_upper_bound": text_codepoints * 4,
                "basis": "frozen_snapshot_membership_and_revision_text",
            },
            "estimated_output": {
                "rows": estimated_output_rows,
                "rows_per_message_assumption": profile.output_rows_per_message_estimate,
                "bytes": estimated_output_bytes,
                "bytes_per_row_assumption": 1_024,
                "basis": "conservative_registry_heuristic",
            },
            "peak_memory_strategy": profile.peak_memory_strategy,
            "configured_resource_caps": configured_caps,
            "bounded_state": profile.bounded_state,
            "benchmark_status": (
                "scale_gate_required"
                if profile.execution_class == ExecutionClass.STREAMING
                else "cap_enforced"
            ),
        }

    def require_allowed(
        self,
        snapshot: CorpusSnapshot,
        run_type: str,
        **kwargs: Any,
    ) -> dict[str, Any]:
        preflight = self.preflight(snapshot, run_type, **kwargs)
        if not preflight["allowed"]:
            raise ValueError(str(preflight["refusal_reason"]))
        return preflight

    def _profile(self, run_type: str, *, include_encoder: bool | None) -> ResourceProfile:
        if run_type == "conversation-graph" and include_encoder:
            return ResourceProfile(
                execution_class=ExecutionClass.SMALL_N_RESEARCH,
                peak_memory_strategy=(
                    "The deterministic baseline is bounded, but the encoder challenger currently "
                    "materializes corpus-scale embedding inputs/features; the combined run is "
                    "capped."
                ),
                output_rows_per_message_estimate=10,
                bounded_state={"candidate_history_max": 200},
            )
        try:
            return PROFILES[run_type]
        except KeyError as error:
            raise ValueError(f"unknown analysis run type: {run_type}") from error

    def _input_size(self, snapshot_id: str) -> tuple[int, int]:
        message_count, text_codepoints = self.session.execute(
            select(
                func.count(SnapshotMessageRevision.id),
                func.coalesce(func.sum(func.length(MessageRevision.text)), 0),
            )
            .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
            .where(SnapshotMessageRevision.snapshot_id == snapshot_id)
        ).one()
        return int(message_count or 0), int(text_codepoints or 0)
