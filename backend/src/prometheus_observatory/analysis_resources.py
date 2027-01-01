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
    output_rows_per_input_estimate: int
    bounded_state: dict[str, Any]
    requires_explicit_effective_input: bool = False


SMALL_N_PROFILE = ResourceProfile(
    execution_class=ExecutionClass.SMALL_N_RESEARCH,
    peak_memory_strategy=(
        "Corpus-scale rows, pair sets, fitted arrays, or dense intermediates may be materialized; "
        "execution is refused above the configured research cap."
    ),
    output_rows_per_input_estimate=4,
    bounded_state={},
)


PROFILES: dict[str, ResourceProfile] = {
    "human-annotation": ResourceProfile(
        execution_class=ExecutionClass.SMALL_N_RESEARCH,
        peak_memory_strategy=(
            "The annotation workflow samples a bounded selected set before human review; "
            "the selected-set size is used as the effective input for the research cap."
        ),
        output_rows_per_input_estimate=4,
        bounded_state={"annotation_target_max": 1_200},
    ),
    "deterministic-foundation": ResourceProfile(
        execution_class=ExecutionClass.MATRIX,
        peak_memory_strategy=(
            "Keyset-paginated frozen-snapshot pages of 250 messages with Core bulk inserts of "
            "1,000; snapshot-wide scan-row and first-span maps remain resident for reciprocity "
            "and stance joins. Execution is refused above the configured matrix cap of 100,000 "
            "messages until out-of-core streaming and a 1M gate proof exist."
        ),
        output_rows_per_input_estimate=6,
        bounded_state={"scan_batch": 250, "insert_batch": 1_000},
    ),
    "reasoning-graph": ResourceProfile(
        execution_class=ExecutionClass.MATRIX,
        peak_memory_strategy=(
            "Yield-per scans of 250 foundation propositions and conversation-graph rows with "
            "Core bulk inserts of 1,000; argument-component lists remain snapshot-scoped after "
            "the mention pass. Execution is refused above the configured matrix cap of 100,000 "
            "messages until out-of-core streaming and a 1M gate proof exist."
        ),
        output_rows_per_input_estimate=4,
        bounded_state={"scan_batch": 250, "insert_batch": 1_000},
    ),
    "semantic-identity": ResourceProfile(
        execution_class=ExecutionClass.MATRIX,
        peak_memory_strategy=(
            "Yield-per scans of 250 propositions with a bounded prior-proposition window of 50 "
            "and at most 5 candidates per proposition or concept; identity GROUP BY remains a "
            "global aggregation after the mention pass. Execution is refused above the "
            "configured matrix cap of 100,000 messages until out-of-core streaming and a 1M "
            "gate proof exist."
        ),
        output_rows_per_input_estimate=4,
        bounded_state={
            "scan_batch": 250,
            "insert_batch": 1_000,
            "prior_proposition_window": 50,
            "maximum_candidates_per_proposition": 5,
            "prior_concept_window": 50,
            "maximum_candidates_per_concept": 5,
        },
    ),
    "interaction-dynamics": ResourceProfile(
        execution_class=ExecutionClass.MATRIX,
        peak_memory_strategy=(
            "Yield-per scans of 1,000 messages with Core bulk inserts, but snapshot-wide message "
            "maps, dyadic event lists, and fitted arrays remain materialized; execution is "
            "refused above the configured matrix cap of 100,000 messages."
        ),
        output_rows_per_input_estimate=4,
        bounded_state={"scan_batch": 1_000, "insert_batch": 1_000},
    ),
    "semantic-state-dynamics": SMALL_N_PROFILE,
    "network-sequence-dynamics": SMALL_N_PROFILE,
    "statistical-synthesis": ResourceProfile(
        execution_class=ExecutionClass.MATRIX,
        peak_memory_strategy=(
            "Yield-per scans of 1,000 messages with Core bulk inserts, but snapshot-wide message "
            "maps, reply-event lists, and Monte Carlo sufficient statistics remain materialized; "
            "execution is refused above the configured matrix cap of 100,000 messages."
        ),
        output_rows_per_input_estimate=3,
        bounded_state={"scan_batch": 1_000, "insert_batch": 1_000},
    ),
    "experimental-information-affect": SMALL_N_PROFILE,
    "observatory-overview": ResourceProfile(
        execution_class=ExecutionClass.STREAMING,
        peak_memory_strategy=(
            "Streamed frozen-snapshot SQL scans (yield_per=1000) with bounded lexical vocabulary "
            "(50,000), deterministic latency reservoir (20,000), and bounded episode-window "
            "sampling (1,500 windows)."
        ),
        output_rows_per_input_estimate=1,
        bounded_state={
            "lexical_vocab_max": 50_000,
            "latency_reservoir_max": 20_000,
            "semantic_windows_max": 1_500,
        },
    ),
    "stance-trajectories": ResourceProfile(
        execution_class=ExecutionClass.MATRIX,
        peak_memory_strategy=(
            "Yield-per scans of 1,000 stance and identity rows with Core bulk inserts of 1,000; "
            "grouping by (channel, holder, comparison_key) still spans the snapshot after the "
            "event pass. Execution is refused above the configured matrix cap of 100,000 "
            "messages until out-of-core streaming and a 1M gate proof exist."
        ),
        output_rows_per_input_estimate=3,
        bounded_state={"scan_batch": 1_000, "insert_batch": 1_000},
    ),
    "outcome-events": ResourceProfile(
        execution_class=ExecutionClass.MATRIX,
        peak_memory_strategy=(
            "Yield-per scans of 250 foundation and identity rows with Core bulk inserts of 1,000; "
            "discovery still joins snapshot membership and pins a completed identity run. "
            "Execution is refused above the configured matrix cap of 100,000 messages until "
            "out-of-core streaming and a 1M gate proof exist."
        ),
        output_rows_per_input_estimate=3,
        bounded_state={"scan_batch": 250, "insert_batch": 1_000},
    ),
    "knowledge-flow": ResourceProfile(
        execution_class=ExecutionClass.MATRIX,
        peak_memory_strategy=(
            "Yield-per scans of 1,000 identity and opportunity rows with Core bulk inserts of "
            "1,000; OpportunitySet construction remains snapshot-wide and identity groups span "
            "conversations. Execution is refused above the configured matrix cap of 100,000 "
            "messages until out-of-core streaming and a 1M gate proof exist."
        ),
        output_rows_per_input_estimate=3,
        bounded_state={"scan_batch": 1_000, "insert_batch": 1_000},
    ),
    "negative-control": ResourceProfile(
        execution_class=ExecutionClass.SMALL_N_RESEARCH,
        peak_memory_strategy=(
            "Negative controls consume a frozen population manifest and either a bounded set of "
            "knowledge events or an already-materialized production control artifact."
        ),
        output_rows_per_input_estimate=2,
        bounded_state={},
        requires_explicit_effective_input=True,
    ),
    "specification-family-evaluation": ResourceProfile(
        execution_class=ExecutionClass.SMALL_N_RESEARCH,
        peak_memory_strategy=(
            "Evaluation materializes the predeclared finite specification family and supplied "
            "member outcomes; effective input is the bounded family membership."
        ),
        output_rows_per_input_estimate=2,
        bounded_state={},
        requires_explicit_effective_input=True,
    ),
    "reference-drift-repeat": ResourceProfile(
        execution_class=ExecutionClass.SMALL_N_RESEARCH,
        peak_memory_strategy=(
            "Repeat annotation operates on an explicitly selected bounded annotation-unit set; "
            "effective input is the selected repeat set."
        ),
        output_rows_per_input_estimate=4,
        bounded_state={},
        requires_explicit_effective_input=True,
    ),
    "recovery-laboratory": ResourceProfile(
        execution_class=ExecutionClass.SMALL_N_RESEARCH,
        peak_memory_strategy=(
            "Synthetic recovery simulations materialize arrays declared by the scenario and its "
            "fixed repetition schedule; snapshot membership is only an execution anchor."
        ),
        output_rows_per_input_estimate=2,
        bounded_state={},
        requires_explicit_effective_input=True,
    ),
    "recovery-contract-freeze": ResourceProfile(
        execution_class=ExecutionClass.SMALL_N_RESEARCH,
        peak_memory_strategy=(
            "Contract freezing materializes only the explicitly supplied development reports and "
            "their compact metrics before canonical serialization."
        ),
        output_rows_per_input_estimate=1,
        bounded_state={},
        requires_explicit_effective_input=True,
    ),
    "recovery-held-out-manifest-evaluation": ResourceProfile(
        execution_class=ExecutionClass.SMALL_N_RESEARCH,
        peak_memory_strategy=(
            "Held-out manifest aggregation consumes the finite scenario-report set frozen into "
            "the recovery contract; each simulation member is resource-checked separately."
        ),
        output_rows_per_input_estimate=2,
        bounded_state={},
        requires_explicit_effective_input=True,
    ),
    "linguistic-analysis": ResourceProfile(
        execution_class=ExecutionClass.STREAMING,
        peak_memory_strategy=(
            "Keyset-paginated frozen-snapshot batches; coreference history is capped at 200 "
            "mentions and local-parser requests are capped at 32 messages."
        ),
        output_rows_per_input_estimate=6,
        bounded_state={"mention_history": 200, "local_parser_batch": 32},
    ),
    "conversation-graph": ResourceProfile(
        execution_class=ExecutionClass.STREAMING,
        peak_memory_strategy=(
            "Keyset-paginated frozen-snapshot batches with a bounded candidate history window."
        ),
        output_rows_per_input_estimate=8,
        bounded_state={"candidate_history_max": 200},
    ),
}

_TONE_STREAMING_PROFILE = ResourceProfile(
    execution_class=ExecutionClass.STREAMING,
    peak_memory_strategy=(
        "On-demand tone facts and derived tone artifacts scan frozen-snapshot scalar tuples "
        "with composite corpus/snapshot ownership; 1M–2M archives degrade to partial/bounded "
        "and keep the previous done watermark."
    ),
    output_rows_per_input_estimate=2,
    bounded_state={
        "tone_batch_messages": 2_000,
        "degrade_at_messages": 1_000_000,
        "hard_cap_messages": 2_000_000,
    },
)
for _tone_run_type in (
    "tone-foundation",
    "tone-census",
    "tone-signs",
    "tone-phrases",
    "tone-arcs",
    "tone-follow-ups",
    "tone-change",
    "tone-reactions",
    "tone-lsm",
    "tone-lifecycle",
    "tone-voices",
    "tone-frames",
    "tone-chills",
    "tone-shapes",
    "tone-shifts",
    "tone-stickers",
    "tone-cascades",
):
    PROFILES[_tone_run_type] = _TONE_STREAMING_PROFILE


# Person/psych pipelines persist PersonProfileRun / PsychRun rows, not AnalysisRun.run_type.
# Keep them out of PROFILES so test_every_analysis_run_type_has_a_resource_profile stays an
# exact AnalysisRun equality check, matching the tone coverage-anchor convention.
NON_ANALYSIS_RUN_PROFILES: dict[str, ResourceProfile] = {
    "person-profile": ResourceProfile(
        execution_class=ExecutionClass.SMALL_N_RESEARCH,
        peak_memory_strategy=(
            "Person-profile F-1 materializes the full snapshot scan tuple before computing "
            "habit measures; execution stays SMALL-N RESEARCH until a 100k–1M streaming gate "
            "passes."
        ),
        output_rows_per_input_estimate=2,
        bounded_state={"scan_yield": 1_000},
    ),
    "psych-profile": ResourceProfile(
        execution_class=ExecutionClass.SMALL_N_RESEARCH,
        peak_memory_strategy=(
            "Psych profiles materialize snapshot scans plus person-day and pair intermediates; "
            "pair work is not yet a bounded STREAMING or MATRIX implementation."
        ),
        output_rows_per_input_estimate=4,
        bounded_state={"scan_yield": 1_000},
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
        effective_input_count: int | None = None,
        effective_input_unit: str | None = None,
        effective_input_basis: str | None = None,
    ) -> dict[str, Any]:
        profile = self._profile(run_type, include_encoder=include_encoder)
        message_count, text_codepoints = self._input_size(snapshot.id)
        if selected_messages is not None and effective_input_count is not None:
            raise ValueError("selected_messages and effective_input_count are mutually exclusive")
        if effective_input_count is not None:
            if effective_input_count < 0:
                raise ValueError("effective input count must be non-negative")
            if not effective_input_unit or not effective_input_basis:
                raise ValueError(
                    "effective input unit and basis are required with effective_input_count"
                )
            effective_inputs = effective_input_count
            input_unit = effective_input_unit
            input_basis = effective_input_basis
            effective_text_codepoints = 0
        elif selected_messages is not None:
            if selected_messages < 0 or selected_messages > message_count:
                raise ValueError("selected message estimate must be within snapshot membership")
            effective_inputs = selected_messages
            input_unit = "messages"
            input_basis = "selected_snapshot_membership_with_snapshot_text_upper_bound"
            effective_text_codepoints = text_codepoints
        else:
            if profile.requires_explicit_effective_input:
                raise ValueError(
                    f"{run_type} requires an explicit effective input count, unit, and basis"
                )
            effective_inputs = message_count
            input_unit = "messages"
            input_basis = "frozen_snapshot_membership_and_revision_text"
            effective_text_codepoints = text_codepoints

        configured_caps: dict[str, Any]
        allowed = True
        refusal_reason: str | None = None
        if profile.execution_class == ExecutionClass.SMALL_N_RESEARCH:
            cap_key = "max_input_messages" if input_unit == "messages" else "max_input_units"
            configured_caps = {cap_key: self.settings.analysis_small_n_max_messages}
            if effective_inputs > self.settings.analysis_small_n_max_messages:
                allowed = False
                refusal_reason = (
                    f"{run_type} is registered as SMALL-N RESEARCH and the effective input has "
                    f"{effective_inputs:,} {input_unit}, above the configured cap of "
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
            cap_key = "max_matrix_messages" if input_unit == "messages" else "max_matrix_units"
            configured_caps = {cap_key: self.settings.analysis_matrix_max_messages}
            if effective_inputs > self.settings.analysis_matrix_max_messages:
                allowed = False
                refusal_reason = (
                    f"{run_type} matrix input has {effective_inputs:,} {input_unit}, above the "
                    f"configured cap of {self.settings.analysis_matrix_max_messages:,}."
                )

        estimated_output_rows = effective_inputs * profile.output_rows_per_input_estimate
        estimated_output_bytes = estimated_output_rows * 1_024
        return {
            "execution_class": profile.execution_class.value,
            "allowed": allowed,
            "refusal_reason": refusal_reason,
            "snapshot_id": snapshot.id,
            "snapshot_manifest_hash": snapshot.manifest_hash,
            "estimated_input": {
                "units": effective_inputs,
                "unit": input_unit,
                "messages": effective_inputs if input_unit == "messages" else None,
                "snapshot_messages": message_count,
                "text_codepoints": effective_text_codepoints,
                "text_bytes_upper_bound": effective_text_codepoints * 4,
                "basis": input_basis,
            },
            "estimated_output": {
                "rows": estimated_output_rows,
                "rows_per_input_assumption": profile.output_rows_per_input_estimate,
                "input_unit": input_unit,
                "rows_per_message_assumption": (
                    profile.output_rows_per_input_estimate if input_unit == "messages" else None
                ),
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
                output_rows_per_input_estimate=10,
                bounded_state={"candidate_history_max": 200},
            )
        try:
            return PROFILES[run_type]
        except KeyError:
            try:
                return NON_ANALYSIS_RUN_PROFILES[run_type]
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
