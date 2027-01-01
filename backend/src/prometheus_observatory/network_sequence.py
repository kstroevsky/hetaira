from __future__ import annotations

import hashlib
import itertools
import json
import math
from collections import Counter, defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import igraph as ig
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from sqlalchemy import and_, insert, or_, select
from sqlalchemy.orm import Session, aliased

from .analysis_resources import AnalysisResourceService
from .analyzer import DeterministicAnalyzer
from .availability import retrospective_fit_scope, snapshot_availability
from .config import get_settings
from .fit_eligibility import (
    computational_guard,
    eligibility_check,
    optimization_diagnostics,
    recovery_gated_fit_eligibility,
)
from .hypothesis_families import (
    HypothesisFamily,
    HypothesisMember,
    adjust_family_p_values,
    correction_spec,
    make_hypothesis_family,
)
from .models import (
    AnalysisRun,
    AnalysisTask,
    AnalyticalArtifact,
    Annotation,
    Conversation,
    Corpus,
    CorpusSnapshot,
    DependencyFingerprint,
    DerivationEdge,
    Message,
    MessageRevision,
    Participant,
    PropositionMention,
    PropositionRelation,
    ResponseRelation,
    RiskSet,
    SegmentationMembership,
    SegmentationRun,
    SnapshotMessageRevision,
    Span,
    Utterance,
    new_id,
)
from .null_models import RECEIVER_GOF_VERSION, RECEIVER_NULL_VERSION, NullModelEngine
from .object_store import ContentAddressedStore
from .opportunities import OpportunityService
from .populations import PopulationManifestService, PopulationMember
from .reasoning_graph import ReasoningGraphService
from .recovery_bindings import validated_engine_recovery_binding
from .segmentation import SnapshotSegmentationService
from .selectors import select_analytical_artifact
from .shared_rules import native_accel
from .validity import provisional_validity_report

ANALYSIS_VERSION = "network-sequence-dynamics@0.14.0"
NETWORK_POPULATION_SELECTOR_VERSION = "network-sequence-message-population@1"
COMMUNITY_RECOVERY_ENGINE = "community"
COMMUNITY_LINEAGE_POLICY_VERSION = "community-lineage-policy@0.1.0"
SCALAR_SCAN_BATCH = 500
CORE_INSERT_BATCH = 1000
DELTA_TEMPORAL_MOTIF_VERSION = (
    "delta-temporal-motifs-paranjape-benson-leskovec-wsdm2017@0.1.0"
)
HAWKES_EXPONENTIAL_VERSION = "hawkes-exponential-ozaki-laub-taimre-pollett@0.1.0"


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _core_insert(session: Session, model: Any, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    stamped_at = datetime.now(UTC)
    prepared = []
    for row in rows:
        item = dict(row)
        item.setdefault("id", new_id())
        item.setdefault("created_at", stamped_at)
        prepared.append(item)
    for start in range(0, len(prepared), CORE_INSERT_BATCH):
        session.execute(insert(model), prepared[start : start + CORE_INSERT_BATCH])


def _timestamp_seconds(value: Any) -> float:
    if isinstance(value, datetime):
        return _as_utc(value).timestamp()
    return float(value)


def count_delta_temporal_motifs(
    events: Sequence[Any],
    delta_seconds: float,
) -> dict[str, Any]:
    """Count 3-edge δ-temporal motifs (Paranjape–Benson–Leskovec WSDM 2017).

    An instance is an ordered triple of distinct temporal edges whose last-minus-first
    timestamp is at most ``delta_seconds``. Motif identity is the chronological
    sequence of directed edges after canonical node relabeling by first appearance.
    """
    if delta_seconds < 0:
        raise ValueError("delta_seconds must be non-negative")
    parsed: list[tuple[float, int, str, str]] = []
    for index, event in enumerate(events):
        if isinstance(event, dict):
            source = str(event["source"] if "source" in event else event["u"])
            target = str(event["target"] if "target" in event else event["v"])
            timestamp = event["timestamp"] if "timestamp" in event else event["t"]
        else:
            source, target, timestamp = event
            source = str(source)
            target = str(target)
        parsed.append((_timestamp_seconds(timestamp), index, source, target))
    parsed.sort(key=lambda item: (item[0], item[1]))
    counts: dict[str, int] = defaultdict(int)
    instance_count = 0
    event_count = len(parsed)
    for left in range(event_count):
        t_left = parsed[left][0]
        for mid in range(left + 1, event_count):
            if parsed[mid][0] - t_left > delta_seconds:
                break
            for right in range(mid + 1, event_count):
                if parsed[right][0] - t_left > delta_seconds:
                    break
                nodes: dict[str, int] = {}

                def _label(node: str, mapping: dict[str, int] = nodes) -> int:
                    if node not in mapping:
                        mapping[node] = len(mapping)
                    return mapping[node]

                signature = tuple(
                    (_label(parsed[position][2]), _label(parsed[position][3]))
                    for position in (left, mid, right)
                )
                key = "|".join(f"{src}->{dst}" for src, dst in signature)
                counts[key] += 1
                instance_count += 1
    return {
        "status": "available",
        "version": DELTA_TEMPORAL_MOTIF_VERSION,
        "delta_seconds": float(delta_seconds),
        "event_count": event_count,
        "instance_count": instance_count,
        "motif_counts": dict(sorted(counts.items())),
        "registered_static_motif_path": False,
        "estimand": "bounded_window_delta_temporal_three_edge_motifs",
    }


def _finite_hawkes_parameter(name: str, value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite real number") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite")
    return number


def hawkes_exponential_loglik_and_intensity(
    timestamps: Sequence[Any],
    mu: float,
    alpha: float,
    beta: float,
) -> dict[str, Any]:
    """O(N) exponential-kernel Hawkes likelihood and intensity (Ozaki 1979; Laub et al.)."""
    mu = _finite_hawkes_parameter("mu", mu)
    alpha = _finite_hawkes_parameter("alpha", alpha)
    beta = _finite_hawkes_parameter("beta", beta)
    if mu <= 0 or beta <= 0:
        raise ValueError("mu and beta must be positive")
    if alpha < 0:
        raise ValueError("alpha must be non-negative")
    try:
        times = np.asarray([_timestamp_seconds(item) for item in timestamps], dtype=float)
    except (TypeError, ValueError) as exc:
        raise ValueError("timestamps must be finite real numbers") from exc
    if times.size == 0:
        return {
            "status": "unavailable",
            "reason": "empty_event_sequence",
            "version": HAWKES_EXPONENTIAL_VERSION,
            "log_likelihood": None,
            "intensity": [],
        }
    if not np.all(np.isfinite(times)):
        raise ValueError("timestamps must be finite")
    if np.any(np.diff(times) < 0):
        raise ValueError("timestamps must be sorted in non-decreasing order")
    intensity, log_likelihood = _hawkes_intensity_and_loglik(times, mu, alpha, beta)
    if (not np.all(np.isfinite(intensity))) or np.any(intensity <= 0):
        raise ValueError("hawkes intensity must be finite and positive")
    if not math.isfinite(log_likelihood):
        raise ValueError("hawkes log-likelihood must be finite")
    return {
        "status": "available",
        "version": HAWKES_EXPONENTIAL_VERSION,
        "kernel": "exponential",
        "mu": mu,
        "alpha": alpha,
        "beta": beta,
        "log_likelihood": log_likelihood,
        "intensity": intensity.tolist(),
        "registered_moment_baseline_path": False,
    }


def _python_hawkes_intensity_and_loglik(
    times: np.ndarray,
    mu: float,
    alpha: float,
    beta: float,
) -> tuple[np.ndarray, float]:
    intensity = np.empty(times.size, dtype=float)
    recursive_sum = 0.0
    intensity[0] = mu
    for index in range(1, times.size):
        recursive_sum = math.exp(-beta * (times[index] - times[index - 1])) * (
            1.0 + recursive_sum
        )
        intensity[index] = mu + alpha * recursive_sum
    horizon = float(times[-1])
    if not math.isfinite(horizon):
        raise ValueError("horizon must be finite")
    compensator = mu * horizon + (alpha / beta) * float(
        np.sum(1.0 - np.exp(-beta * (horizon - times)))
    )
    log_likelihood = float(np.sum(np.log(intensity)) - compensator)
    if not math.isfinite(compensator):
        raise ValueError("hawkes log-likelihood must be finite")
    return intensity, log_likelihood


def _hawkes_intensity_and_loglik(
    times: np.ndarray,
    mu: float,
    alpha: float,
    beta: float,
) -> tuple[np.ndarray, float]:
    """Prefer the native Hawkes kernel; keep the production Python path otherwise."""
    horizon = float(times[-1])
    if (
        native_accel.native_available()
        and times.size
        and float(times[0]) >= 0.0
        and math.isfinite(horizon)
        and horizon >= 0.0
    ):
        try:
            log_likelihood, intensity = native_accel.hawkes_exp_loglik(
                times, mu, alpha, beta, horizon
            )
            return intensity, float(log_likelihood)
        except (native_accel.NativeAccelError, ValueError):
            pass
    return _python_hawkes_intensity_and_loglik(times, mu, alpha, beta)


def _native_transitive_triads(edge_set: set[tuple[str, str]]) -> int | None:
    if not native_accel.native_available():
        return None
    nodes = sorted({node for edge in edge_set for node in edge})
    index = {node: position for position, node in enumerate(nodes)}
    try:
        indptr, indices = native_accel.edges_to_csr(
            len(nodes),
            [(index[left], index[right]) for left, right in sorted(edge_set)],
        )
        transitive, _cyclic = native_accel.directed_triads_csr(indptr, indices, len(nodes))
    except (native_accel.NativeAccelError, ValueError):
        return None
    return int(transitive)


def _maximum_overlap_assignment(matrix: list[list[int]]) -> list[tuple[int, int]]:
    """Return a deterministic maximum-weight assignment for a rectangular overlap matrix."""
    if not matrix or not matrix[0]:
        return []
    row_count = len(matrix)
    column_count = len(matrix[0])
    if any(len(row) != column_count for row in matrix):
        raise ValueError("overlap matrix must be rectangular")
    size = max(row_count, column_count)
    max_weight = max(max(row) for row in matrix)
    costs = [
        [
            max_weight
            - (matrix[row][column] if row < row_count and column < column_count else 0)
            for column in range(size)
        ]
        for row in range(size)
    ]
    row_potential = [0] * (size + 1)
    column_potential = [0] * (size + 1)
    matched_row = [0] * (size + 1)
    previous_column = [0] * (size + 1)
    for row in range(1, size + 1):
        matched_row[0] = row
        column = 0
        minimum = [math.inf] * (size + 1)
        used = [False] * (size + 1)
        while True:
            used[column] = True
            active_row = matched_row[column]
            delta = math.inf
            next_column = 0
            for candidate in range(1, size + 1):
                if used[candidate]:
                    continue
                reduced = (
                    costs[active_row - 1][candidate - 1]
                    - row_potential[active_row]
                    - column_potential[candidate]
                )
                if reduced < minimum[candidate]:
                    minimum[candidate] = reduced
                    previous_column[candidate] = column
                if minimum[candidate] < delta:
                    delta = minimum[candidate]
                    next_column = candidate
            for candidate in range(size + 1):
                if used[candidate]:
                    row_potential[matched_row[candidate]] += delta
                    column_potential[candidate] -= delta
                else:
                    minimum[candidate] -= delta
            column = next_column
            if matched_row[column] == 0:
                break
        while True:
            predecessor = previous_column[column]
            matched_row[column] = matched_row[predecessor]
            column = predecessor
            if column == 0:
                break
    assignment = []
    for column in range(1, size + 1):
        row = matched_row[column] - 1
        target = column - 1
        if 0 <= row < row_count and 0 <= target < column_count:
            assignment.append((row, target))
    return sorted(assignment)


class NetworkSequenceService:
    def __init__(
        self,
        session: Session,
        *,
        population_store: ContentAddressedStore | None = None,
    ) -> None:
        self.session = session
        self.population_store = population_store

    def _population_service(self) -> PopulationManifestService:
        if self.population_store is None:
            self.population_store = ContentAddressedStore(get_settings().object_store)
        return PopulationManifestService(self.session, self.population_store)

    @staticmethod
    def validate_community_lineage_production_parameters(
        parameters: dict[str, Any],
    ) -> dict[str, Any]:
        expected_keys = {
            "overlap_metric",
            "minimum_overlap_fraction",
            "leiden_resolution",
            "resolution_sensitivity_values",
        }
        if set(parameters) != expected_keys:
            raise ValueError(
                "community production_parameters must define exactly overlap_metric, "
                "minimum_overlap_fraction, leiden_resolution and resolution_sensitivity_values"
            )
        if parameters["overlap_metric"] != "jaccard":
            raise ValueError("community lineage overlap_metric must be jaccard")

        threshold = parameters["minimum_overlap_fraction"]
        if (
            isinstance(threshold, bool)
            or not isinstance(threshold, (int, float))
            or not 0 < float(threshold) <= 1
        ):
            raise ValueError("community minimum_overlap_fraction must be in (0, 1]")
        resolution = parameters["leiden_resolution"]
        if (
            isinstance(resolution, bool)
            or not isinstance(resolution, (int, float))
            or float(resolution) <= 0
        ):
            raise ValueError("community leiden_resolution must be a positive number")
        sensitivity = parameters["resolution_sensitivity_values"]
        if not isinstance(sensitivity, list) or len(sensitivity) < 2:
            raise ValueError(
                "community resolution_sensitivity_values must contain at least two values"
            )
        normalized_sensitivity: list[float] = []
        for value in sensitivity:
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or float(value) <= 0
            ):
                raise ValueError(
                    "community resolution_sensitivity_values must contain positive numbers"
                )
            normalized_sensitivity.append(float(value))
        if len(set(normalized_sensitivity)) != len(normalized_sensitivity):
            raise ValueError("community resolution_sensitivity_values must be unique")
        if float(resolution) not in normalized_sensitivity:
            raise ValueError(
                "community resolution_sensitivity_values must include leiden_resolution"
            )
        return {
            "overlap_metric": "jaccard",
            "minimum_overlap_fraction": float(threshold),
            "leiden_resolution": float(resolution),
            "resolution_sensitivity_values": sorted(normalized_sensitivity),
        }

    @classmethod
    def _community_lineage_policy(cls, binding: dict[str, Any]) -> dict[str, Any]:
        if binding.get("status") != "bound":
            return {
                "schema": "hetaira.community-lineage-policy.v1",
                "version": COMMUNITY_LINEAGE_POLICY_VERSION,
                "status": "unavailable",
                "reason": binding.get("reason"),
                "overlap_metric": "jaccard",
                "minimum_overlap_fraction": None,
                "leiden_resolution": 1.0,
                "resolution_sensitivity_values": [],
                "scientific_scope": "provisional_uncalibrated_lineage",
            }
        parameters = cls.validate_community_lineage_production_parameters(
            binding.get("production_parameters", {})
        )
        return {
            "schema": "hetaira.community-lineage-policy.v1",
            "version": COMMUNITY_LINEAGE_POLICY_VERSION,
            "status": "bound",
            "reason": None,
            **parameters,
            "recovery_report_id": binding["recovery_report_id"],
            "recovery_report_hash": binding["recovery_report_hash"],
            "recovery_contract_report_id": binding["recovery_contract_report_id"],
            "recovery_contract_hash": binding["recovery_contract_hash"],
            "held_out_manifest_hash": binding["held_out_manifest_hash"],
            "development_grid_hash": binding["development_grid_hash"],
            "scientific_scope": "frozen_synthetic_recovery_contract_only",
        }

    def build(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        segmentation_run_id: str | None = None,
        community_lineage_recovery_report_id: str | None = None,
    ) -> AnalyticalArtifact:
        corpus = self.session.get(Corpus, corpus_id)
        if corpus is None:
            raise LookupError("corpus not found")
        selected_segmentation = (
            self.session.get(SegmentationRun, segmentation_run_id)
            if segmentation_run_id is not None
            else None
        )
        if segmentation_run_id is not None and selected_segmentation is None:
            raise LookupError("segmentation run not found")
        resolved_snapshot_id = snapshot_id or (
            selected_segmentation.snapshot_id if selected_segmentation is not None else None
        )
        snapshot = (
            self.session.get(CorpusSnapshot, resolved_snapshot_id)
            if resolved_snapshot_id
            else self.session.scalar(
                select(CorpusSnapshot)
                .where(CorpusSnapshot.corpus_id == corpus_id)
                .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
            )
        )
        if snapshot is None:
            raise LookupError("corpus snapshot not found")
        if snapshot.corpus_id != corpus_id:
            raise ValueError("selected snapshot does not belong to the corpus")
        segmentation = SnapshotSegmentationService(self.session).resolve(
            corpus_id,
            snapshot.id,
            run_id=segmentation_run_id,
        )
        segmentation_dependency = self._segmentation_dependency(segmentation)
        community_recovery_binding = validated_engine_recovery_binding(
            self.session,
            corpus_id,
            community_lineage_recovery_report_id,
            engine=COMMUNITY_RECOVERY_ENGINE,
        )
        community_lineage_policy = self._community_lineage_policy(community_recovery_binding)
        community_lineage_policy_hash = hashlib.sha256(
            json.dumps(
                community_lineage_policy,
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        resource_preflight = AnalysisResourceService(self.session).require_allowed(
            snapshot, "network-sequence-dynamics"
        )
        source_availability = snapshot_availability(self.session, snapshot.id)
        foundation = self._latest_run(snapshot.id, "deterministic-foundation")
        if foundation is None:
            if snapshot.id != self._latest_snapshot_id(corpus_id):
                raise ValueError(
                    "selected historical snapshot requires a completed deterministic-foundation run"
                )
            foundation = DeterministicAnalyzer(self.session).analyze(corpus_id)
            if foundation.snapshot_id != snapshot.id:
                raise RuntimeError("auto-created foundation run does not match selected snapshot")
        reasoning = self._latest_run(snapshot.id, "reasoning-graph")
        if reasoning is None:
            if snapshot.id != self._latest_snapshot_id(corpus_id):
                raise ValueError(
                    "selected historical snapshot requires a completed reasoning-graph run"
                )
            reasoning = ReasoningGraphService(self.session).create(corpus_id, include_nli=False)
            if reasoning.snapshot_id != snapshot.id:
                raise RuntimeError("auto-created reasoning run does not match selected snapshot")
        opportunity_service = OpportunityService(self.session)
        opportunity_set = opportunity_service.build(snapshot.id)
        messages = self._messages(snapshot.id, corpus_id=corpus_id)
        population_service = self._population_service()
        population_manifest = population_service.commit(
            snapshot_id=snapshot.id,
            selector="network_sequence_snapshot_message_revisions",
            selector_version=NETWORK_POPULATION_SELECTOR_VERSION,
            members=[
                PopulationMember(
                    object_type="message_revision",
                    object_id=message["id"],
                    revision_id=message["revision_id"],
                    conversation_id=message["conversation_id"],
                )
                for message in messages.values()
            ],
            exclusions=[],
            resolved_dependency_runs={},
        )
        population_dependency = population_service.payload(population_manifest.id)
        reply_events = self._reply_events(snapshot.id, messages)
        risk_sets = opportunity_service.risk_sets_by_message(opportunity_set.id)
        motif_family = self._motif_family(reply_events, risk_sets, opportunity_set)
        receiver_gof_family = self._receiver_gof_family(
            reply_events, risk_sets, opportunity_set
        )
        sequence_rows = self._sequence_rows(snapshot.id, foundation.id, segmentation.id)
        sequence_family = self._sequence_family(
            foundation.id,
            sequence_rows,
            segmentation_run_id=segmentation.id,
            segmentation_fingerprint=segmentation.fingerprint,
        )
        fingerprint = hashlib.sha256(
            (
                f"{snapshot.id}:{snapshot.manifest_hash}:{foundation.id}:{reasoning.id}:"
                f"{segmentation.id}:{segmentation.fingerprint}:"
                f"{population_manifest.content_hash}:"
                f"{opportunity_set.content_hash}:{motif_family.id}:{receiver_gof_family.id}:"
                f"{sequence_family.id}:{community_lineage_policy_hash}:"
                f"{ANALYSIS_VERSION}"
            ).encode()
        ).hexdigest()
        existing = self.session.scalar(
            select(AnalyticalArtifact).where(AnalyticalArtifact.fingerprint == fingerprint)
        )
        if existing:
            return existing
        run = AnalysisRun(
            id=new_id(),
            snapshot_id=snapshot.id,
            run_type="network-sequence-dynamics",
            status="running",
            progress=0,
            started_at=datetime.now(UTC),
            configuration={
                "analysis_version": ANALYSIS_VERSION,
                "foundation_run_id": foundation.id,
                "reasoning_run_id": reasoning.id,
                "segmentation_dependency": segmentation_dependency,
                "population_manifest": population_dependency,
                "opportunity_set_id": opportunity_set.id,
                "opportunity_set_hash": opportunity_set.content_hash,
                "motif_null_sampler": RECEIVER_NULL_VERSION,
                "motif_null_draws": motif_family.monte_carlo.execution_draws or 0,
                "motif_hypothesis_family": motif_family.model_dump(mode="json"),
                "receiver_gof_null_sampler": RECEIVER_GOF_VERSION,
                "receiver_gof_hypothesis_family": receiver_gof_family.model_dump(mode="json"),
                "sequence_hypothesis_family": sequence_family.model_dump(mode="json"),
                "community_recovery_binding": community_recovery_binding,
                "community_lineage_policy": community_lineage_policy,
                "community_lineage_policy_hash": community_lineage_policy_hash,
                "fingerprint": fingerprint,
                "random_seed": motif_family.monte_carlo.seed_schedule[0],
                "resource_preflight": resource_preflight,
            },
        )
        task = AnalysisTask(
            id=new_id(),
            run_id=run.id,
            task_key="network_sequence_models",
            status="running",
            progress=0,
            idempotency_key=fingerprint,
            checkpoint={},
        )
        self.session.add_all([run, task])
        self.session.flush()
        fingerprint_rows = [
            {
                "id": new_id(),
                "task_id": task.id,
                "dependency_type": "network_sequence_inputs",
                "dependency_key": snapshot.id,
                "fingerprint": fingerprint,
            },
            {
                "id": new_id(),
                "task_id": task.id,
                "dependency_type": "opportunity_set",
                "dependency_key": opportunity_set.id,
                "fingerprint": opportunity_set.content_hash,
            },
            {
                "id": new_id(),
                "task_id": task.id,
                "dependency_type": "segmentation_run",
                "dependency_key": segmentation.id,
                "fingerprint": segmentation.fingerprint,
            },
        ]
        if community_recovery_binding.get("status") == "bound":
            fingerprint_rows.extend(
                [
                    {
                        "id": new_id(),
                        "task_id": task.id,
                        "dependency_type": "community_recovery_report",
                        "dependency_key": community_recovery_binding["recovery_report_id"],
                        "fingerprint": community_recovery_binding["recovery_report_hash"],
                    },
                    {
                        "id": new_id(),
                        "task_id": task.id,
                        "dependency_type": "community_recovery_contract",
                        "dependency_key": community_recovery_binding[
                            "recovery_contract_report_id"
                        ],
                        "fingerprint": community_recovery_binding["recovery_contract_hash"],
                    },
                ]
            )
        _core_insert(self.session, DependencyFingerprint, fingerprint_rows)
        task.progress = 0.2
        layers = self._layers(
            corpus_id,
            snapshot.id,
            foundation.id,
            reasoning.id,
            messages,
            reply_events,
            community_lineage_policy=community_lineage_policy,
        )
        task.progress = 0.45
        motifs = self._motifs(reply_events, risk_sets, opportunity_set, motif_family)
        task.progress = 0.6
        receiver_gof = self._receiver_choice_gof(
            reply_events, risk_sets, opportunity_set, receiver_gof_family
        )
        task.progress = 0.7
        sequences = self._sequences(sequence_rows, sequence_family)
        task.progress = 0.82
        excitation_moment_baseline = self._excitation_moment_baseline(messages)
        computed_at = datetime.now(UTC)
        fitted_scope = retrospective_fit_scope(
            source_availability,
            computed_at=computed_at,
        )
        aggregate_scope = retrospective_fit_scope(
            source_availability,
            computed_at=computed_at,
            fit_applicable=False,
        )
        for component in (layers, excitation_moment_baseline):
            component["temporal_scope"] = fitted_scope
        for component in (motifs, receiver_gof, sequences):
            component["temporal_scope"] = aggregate_scope
        payload = {
            "schema": "hetaira.network-sequence-dynamics.v1",
            "analysis_version": ANALYSIS_VERSION,
            "corpus_id": corpus_id,
            "snapshot_id": snapshot.id,
            "segmentation_dependency": segmentation_dependency,
            "population_manifest": population_dependency,
            "temporal_scope": aggregate_scope,
            "snapshot_fit_temporal_scope": fitted_scope,
            "excitation_moment_baseline": excitation_moment_baseline,
            "multilayer_communities": layers,
            "community_lineage_recovery_binding": community_recovery_binding,
            "network_motifs": motifs,
            "receiver_choice_gof": receiver_gof,
            "dialogue_sequences": sequences,
            "epistemic_status": "descriptive_associational_provisional",
            "guardrail": (
                "Excitation, communities, motifs, and sequences are structural associations. "
                "They do not establish influence, causality, stable coalitions, "
                "or successful outcomes."
            ),
            "generated_at": datetime.now(UTC).isoformat(),
        }
        encoded = json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
        artifact = AnalyticalArtifact(
            id=new_id(),
            corpus_id=corpus_id,
            snapshot_id=snapshot.id,
            run_id=run.id,
            artifact_type="network-sequence-dynamics",
            analysis_version=ANALYSIS_VERSION,
            fingerprint=fingerprint,
            content_hash=hashlib.sha256(encoded).hexdigest(),
            payload=payload,
            validity_report=provisional_validity_report(
                run_id=run.id,
                execution_status="completed",
                unavailable_reasons=[
                    "network_sequence_artifact_not_independently_validated"
                ],
            ),
        )
        self.session.add(artifact)
        self.session.flush()
        _core_insert(
            self.session,
            DerivationEdge,
            [
                {
                    "id": new_id(),
                    "source_type": "population_manifest",
                    "source_id": population_manifest.id,
                    "target_type": "analytical_artifact",
                    "target_id": artifact.id,
                    "relation": "USES_POPULATION_MANIFEST",
                    "run_id": run.id,
                }
            ],
        )
        task.status = "completed"
        task.progress = 1
        task.checkpoint = {"artifact_id": artifact.id, "content_hash": artifact.content_hash}
        run.status = "completed"
        run.progress = 1
        run.completed_at = datetime.now(UTC)
        self.session.commit()
        return artifact

    def latest(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        artifact_id: str | None = None,
        run_id: str | None = None,
    ) -> AnalyticalArtifact | None:
        return select_analytical_artifact(
            self.session,
            corpus_id=corpus_id,
            artifact_type="network-sequence-dynamics",
            snapshot_id=snapshot_id,
            artifact_id=artifact_id,
            run_id=run_id,
        )

    def _messages(
        self,
        snapshot_id: str,
        *,
        corpus_id: str | None = None,
    ) -> dict[str, dict[str, Any]]:
        if corpus_id is None:
            snapshot = self.session.get(CorpusSnapshot, snapshot_id)
            if snapshot is None:
                raise LookupError("corpus snapshot not found")
            corpus_id = snapshot.corpus_id
        messages: dict[str, dict[str, Any]] = {}
        cursor_timestamp: datetime | None = None
        cursor_id: str | None = None
        while True:
            statement = (
                select(
                    Message.id,
                    Message.conversation_id,
                    Participant.id,
                    Message.resolved_timestamp,
                    MessageRevision.text,
                    MessageRevision.id,
                    MessageRevision.message_id,
                )
                .select_from(Message)
                .join(
                    SnapshotMessageRevision,
                    and_(
                        SnapshotMessageRevision.message_id == Message.id,
                        SnapshotMessageRevision.snapshot_id == snapshot_id,
                    ),
                )
                .join(
                    MessageRevision,
                    MessageRevision.id == SnapshotMessageRevision.revision_id,
                )
                .join(Conversation, Conversation.id == Message.conversation_id)
                .outerjoin(
                    Participant,
                    and_(
                        Participant.id == Message.sender_id,
                        Participant.corpus_id == corpus_id,
                    ),
                )
                .where(
                    Conversation.corpus_id == corpus_id,
                    MessageRevision.message_id == Message.id,
                )
                .order_by(Message.resolved_timestamp, Message.id)
                .limit(SCALAR_SCAN_BATCH)
            )
            if cursor_timestamp is not None and cursor_id is not None:
                statement = statement.where(
                    or_(
                        Message.resolved_timestamp > cursor_timestamp,
                        and_(
                            Message.resolved_timestamp == cursor_timestamp,
                            Message.id > cursor_id,
                        ),
                    )
                )
            batch = self.session.execute(statement).all()
            if not batch:
                break
            for (
                message_id,
                conversation_id,
                sender_id,
                resolved_timestamp,
                text,
                revision_id,
                revision_message_id,
            ) in batch:
                if revision_message_id != message_id:
                    continue
                messages[message_id] = {
                    "id": message_id,
                    "conversation_id": conversation_id,
                    "sender_id": sender_id,
                    "sent_at": _as_utc(resolved_timestamp),
                    "text": text,
                    "revision_id": revision_id,
                }
            last = batch[-1]
            cursor_timestamp = last[3]
            cursor_id = last[0]
            if len(batch) < SCALAR_SCAN_BATCH:
                break
        return messages

    def _reply_events(
        self, snapshot_id: str, messages: dict[str, dict[str, Any]]
    ) -> list[dict[str, Any]]:
        left = aliased(SnapshotMessageRevision)
        right = aliased(SnapshotMessageRevision)
        return [
            {
                "id": relation.id,
                "source": messages[relation.source_message_id],
                "target": messages[relation.target_message_id],
            }
            for relation in self.session.scalars(
                select(ResponseRelation)
                .join(left, left.message_id == ResponseRelation.source_message_id)
                .join(right, right.message_id == ResponseRelation.target_message_id)
                .where(
                    left.snapshot_id == snapshot_id,
                    right.snapshot_id == snapshot_id,
                    ResponseRelation.explicit.is_(True),
                    ResponseRelation.relation_type == "REPLIES_TO",
                )
            )
            if relation.source_message_id in messages and relation.target_message_id in messages
        ]

    def _layers(
        self,
        corpus_id: str,
        snapshot_id: str,
        foundation_run: str,
        reasoning_run: str,
        messages: dict[str, dict[str, Any]],
        replies: list[dict[str, Any]],
        *,
        community_lineage_policy: dict[str, Any],
    ) -> dict[str, Any]:
        names = {
            item.id: item.display_name
            for item in self.session.scalars(
                select(Participant).where(Participant.corpus_id == corpus_id)
            )
        }
        interaction = Counter(
            (event["source"]["sender_id"], event["target"]["sender_id"])
            for event in replies
            if event["source"]["sender_id"] and event["target"]["sender_id"]
        )
        proposition_senders = self._proposition_senders(corpus_id, snapshot_id)
        argument = Counter()
        for relation in self.session.scalars(
            select(PropositionRelation).where(
                PropositionRelation.run_id == reasoning_run,
                PropositionRelation.relation_type.in_(["SUPPORTS", "ATTACKS"]),
            )
        ):
            source = proposition_senders.get(relation.source_proposition_id)
            target = proposition_senders.get(relation.target_proposition_id)
            if source and target:
                argument[(source, target, relation.relation_type)] += 1
        participant_texts: dict[str, list[str]] = defaultdict(list)
        for message in messages.values():
            if message["sender_id"] and message["text"]:
                participant_texts[message["sender_id"]].append(message["text"])
        semantic = Counter()
        participant_ids = sorted(participant_texts)
        if len(participant_ids) >= 2:
            try:
                vectors = TfidfVectorizer(
                    token_pattern=r"(?u)\b[а-яёa-z][а-яёa-z]+\b", min_df=2
                ).fit_transform(["\n".join(participant_texts[item]) for item in participant_ids])
                similarity = cosine_similarity(vectors)
                for left_index, right_index in itertools.combinations(
                    range(len(participant_ids)), 2
                ):
                    if similarity[left_index, right_index] >= 0.25:
                        semantic[(participant_ids[left_index], participant_ids[right_index])] = (
                            float(similarity[left_index, right_index])
                        )
            except ValueError:
                pass
        layer_edges = {
            "interaction": [
                (a, b, float(weight)) for (a, b), weight in interaction.items() if a != b
            ],
            "semantic_similarity": [(a, b, weight) for (a, b), weight in semantic.items()],
            "support": [
                (a, b, float(weight))
                for (a, b, kind), weight in argument.items()
                if kind == "SUPPORTS"
            ],
            "attack": [
                (a, b, float(weight))
                for (a, b, kind), weight in argument.items()
                if kind == "ATTACKS"
            ],
        }
        interaction_by_month: dict[str, list[tuple[str, str, float]]] = defaultdict(list)
        for event in replies:
            source = event["source"]["sender_id"]
            target = event["target"]["sender_id"]
            if source and target and source != target:
                month = event["source"]["sent_at"].strftime("%Y-%m")
                interaction_by_month[month].append((source, target, 1.0))
        dynamic_interaction = [
            {
                "month": month,
                **self._communities(
                    edges,
                    names,
                    resolution=float(community_lineage_policy["leiden_resolution"]),
                ),
            }
            for month, edges in sorted(interaction_by_month.items())
        ]
        return {
            "layers": {
                layer: self._communities(edges, names) for layer, edges in layer_edges.items()
            },
            "dynamic_interaction": dynamic_interaction,
            "community_lineage": self._community_lineage(
                dynamic_interaction,
                minimum_overlap_fraction=community_lineage_policy[
                    "minimum_overlap_fraction"
                ],
                calibration=community_lineage_policy,
            ),
            "knowledge_flow": {
                "status": "unavailable",
                "reason": "validated_concept_uptake_edges_not_available",
            },
            "stance": {
                "status": "unavailable",
                "reason": "participant_target_stance_layer_not_yet_materialized",
                "availability_status": "UNAVAILABLE",
                "available_at": None,
            },
            "relationship_states": {
                "status": "unavailable",
                "reason": "relationship_state_history_not_yet_materialized",
                "availability_status": "UNAVAILABLE",
                "available_at": None,
            },
            "interpretation": "layer_disagreement_is_retained",
        }

    @staticmethod
    def _community_lineage(
        months: list[dict[str, Any]],
        *,
        minimum_overlap_fraction: float | None = None,
        calibration: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        available = [
            month
            for month in sorted(months, key=lambda item: item["month"])
            if month.get("status") == "available" and month.get("communities")
        ]
        if not available:
            return {
                "status": "unavailable",
                "reason": "no_monthly_communities_available",
                "scientific_status": "provisional",
                "events": [],
                "transitions": [],
            }

        lineage_counter = 0
        lineage_by_key: dict[tuple[str, str], str] = {}
        resolution_by_key: dict[tuple[str, str], str] = {}
        events: list[dict[str, Any]] = []
        transitions: list[dict[str, Any]] = []

        def key(month: str, community: dict[str, Any]) -> tuple[str, str]:
            return month, str(community["community_id"])

        def members(community: dict[str, Any]) -> set[str]:
            return {str(item["id"]) for item in community["participants"]}

        def allocate_lineage() -> str:
            nonlocal lineage_counter
            lineage_counter += 1
            return f"lineage-{lineage_counter:04d}"

        def initialize_month(month: dict[str, Any], *, reason: str | None = None) -> None:
            for community in sorted(
                month["communities"], key=lambda item: str(item["community_id"])
            ):
                community_key = key(month["month"], community)
                lineage_by_key[community_key] = allocate_lineage()
                resolution_by_key[community_key] = "new" if reason is None else "new_after_gap"
                event = {
                    "type": "appearance",
                    "month": month["month"],
                    "community_id": community["community_id"],
                    "lineage_id": lineage_by_key[community_key],
                    "members": sorted(members(community)),
                }
                if reason is not None:
                    event["reason"] = reason
                events.append(event)

        initialize_month(available[0])
        for previous, current in zip(available, available[1:], strict=False):
            if not NetworkSequenceService._consecutive_months(
                previous["month"], current["month"]
            ):
                transitions.append(
                    {
                        "from_month": previous["month"],
                        "to_month": current["month"],
                        "status": "unavailable",
                        "reason": "calendar_gap_between_observed_months",
                    }
                )
                initialize_month(current, reason="calendar_gap_between_observed_months")
                continue
            transition = NetworkSequenceService._community_lineage_transition(
                previous,
                current,
                lineage_by_key=lineage_by_key,
                resolution_by_key=resolution_by_key,
                allocate_lineage=allocate_lineage,
                events=events,
                minimum_overlap_fraction=minimum_overlap_fraction,
            )
            transitions.append(transition)

        calibrated = minimum_overlap_fraction is not None and calibration is not None
        return {
            "status": "available",
            "method": "hungarian_maximum_overlap_with_explicit_split_merge_diagnostics",
            "scientific_status": "provisional",
            "identity_rule": (
                "positive_unique_row_and_column_maximum_after_hungarian_assignment_with_"
                "frozen_jaccard_minimum"
                if calibrated
                else "positive_unique_row_and_column_maximum_after_hungarian_assignment"
            ),
            "threshold_calibration": (
                {
                    "status": "bound",
                    "overlap_metric": "jaccard",
                    "minimum_overlap_fraction": minimum_overlap_fraction,
                    "recovery_report_id": calibration.get("recovery_report_id"),
                    "recovery_report_hash": calibration.get("recovery_report_hash"),
                    "recovery_contract_report_id": calibration.get(
                        "recovery_contract_report_id"
                    ),
                    "recovery_contract_hash": calibration.get("recovery_contract_hash"),
                    "scientific_scope": calibration.get("scientific_scope"),
                }
                if calibrated
                else {
                    "status": "unavailable",
                    "reason": "nontrivial_overlap_threshold_requires_planted_churn_calibration",
                }
            ),
            "resolution_sensitivity": (
                {
                    "status": "bound",
                    "selected_resolution": calibration.get("leiden_resolution"),
                    "evaluated_resolutions": calibration.get(
                        "resolution_sensitivity_values", []
                    ),
                    "recovery_report_id": calibration.get("recovery_report_id"),
                    "scientific_scope": calibration.get("scientific_scope"),
                }
                if calibrated
                else {
                    "status": "provisional",
                    "reason": "leiden_resolution_sensitivity_not_yet_calibrated_on_planted_churn",
                }
            ),
            "interpretation": "interaction_communities_are_not_position_coalitions",
            "events": events,
            "transitions": transitions,
        }

    @staticmethod
    def _consecutive_months(left: str, right: str) -> bool:
        left_year, left_month = (int(part) for part in left.split("-"))
        right_year, right_month = (int(part) for part in right.split("-"))
        return right_year * 12 + right_month == left_year * 12 + left_month + 1

    @staticmethod
    def _community_lineage_transition(
        previous: dict[str, Any],
        current: dict[str, Any],
        *,
        lineage_by_key: dict[tuple[str, str], str],
        resolution_by_key: dict[tuple[str, str], str],
        allocate_lineage: Any,
        events: list[dict[str, Any]],
        minimum_overlap_fraction: float | None = None,
    ) -> dict[str, Any]:
        previous_communities = sorted(
            previous["communities"], key=lambda item: str(item["community_id"])
        )
        current_communities = sorted(
            current["communities"], key=lambda item: str(item["community_id"])
        )
        previous_sets = [
            {str(member["id"]) for member in community["participants"]}
            for community in previous_communities
        ]
        current_sets = [
            {str(member["id"]) for member in community["participants"]}
            for community in current_communities
        ]
        matrix = [[len(left & right) for right in current_sets] for left in previous_sets]
        assignment = _maximum_overlap_assignment(matrix)
        assigned_by_current = {right: left for left, right in assignment}

        def key(month: str, community: dict[str, Any]) -> tuple[str, str]:
            return month, str(community["community_id"])

        for right_index, community in enumerate(current_communities):
            left_index = assigned_by_current.get(right_index)
            ambiguity_reasons: list[str] = []
            inherited = False
            threshold_rejected = False
            assigned_overlap_fraction: float | None = None
            if left_index is not None:
                overlap = matrix[left_index][right_index]
                row = matrix[left_index]
                column = [matrix[index][right_index] for index in range(len(matrix))]
                if overlap > 0:
                    union_size = len(previous_sets[left_index] | current_sets[right_index])
                    assigned_overlap_fraction = overlap / union_size if union_size else 0.0
                    if row.count(max(row)) > 1:
                        ambiguity_reasons.append("source_overlap_tie")
                    if column.count(max(column)) > 1:
                        ambiguity_reasons.append("target_overlap_tie")
                    if (
                        minimum_overlap_fraction is not None
                        and assigned_overlap_fraction < minimum_overlap_fraction
                    ):
                        threshold_rejected = True
                    if not ambiguity_reasons and not threshold_rejected:
                        source = previous_communities[left_index]
                        source_key = key(previous["month"], source)
                        target_key = key(current["month"], community)
                        lineage_by_key[target_key] = lineage_by_key[source_key]
                        resolution_by_key[target_key] = "persisted_unique_overlap"
                        inherited = True
                        events.append(
                            {
                                "type": "persist",
                                "from_month": previous["month"],
                                "to_month": current["month"],
                                "from_community_id": source["community_id"],
                                "to_community_id": community["community_id"],
                                "lineage_id": lineage_by_key[source_key],
                                "overlap_count": overlap,
                                "overlap_fraction": assigned_overlap_fraction,
                                "overlap_metric": "jaccard",
                                "member_gains": sorted(
                                    current_sets[right_index] - previous_sets[left_index]
                                ),
                                "member_losses": sorted(
                                    previous_sets[left_index] - current_sets[right_index]
                                ),
                            }
                        )
            if inherited:
                continue
            target_key = key(current["month"], community)
            lineage_by_key[target_key] = allocate_lineage()
            overlaps = [matrix[index][right_index] for index in range(len(matrix))]
            maximum_overlap = max(overlaps, default=0)
            if maximum_overlap == 0:
                resolution_by_key[target_key] = "new_zero_overlap"
                events.append(
                    {
                        "type": "appearance",
                        "month": current["month"],
                        "community_id": community["community_id"],
                        "lineage_id": lineage_by_key[target_key],
                        "members": sorted(current_sets[right_index]),
                    }
                )
            elif threshold_rejected and not ambiguity_reasons:
                resolution_by_key[target_key] = "new_below_frozen_overlap_threshold"
                source = previous_communities[left_index] if left_index is not None else None
                events.append(
                    {
                        "type": "lineage_threshold_rejection",
                        "from_month": previous["month"],
                        "to_month": current["month"],
                        "from_community_id": (
                            source["community_id"] if source is not None else None
                        ),
                        "to_community_id": community["community_id"],
                        "overlap_metric": "jaccard",
                        "overlap_fraction": assigned_overlap_fraction,
                        "minimum_overlap_fraction": minimum_overlap_fraction,
                    }
                )
                events.append(
                    {
                        "type": "appearance",
                        "month": current["month"],
                        "community_id": community["community_id"],
                        "lineage_id": lineage_by_key[target_key],
                        "members": sorted(current_sets[right_index]),
                        "reason": "below_frozen_overlap_threshold",
                    }
                )
            else:
                resolution_by_key[target_key] = "ambiguous"
                events.append(
                    {
                        "type": "ambiguous_lineage",
                        "from_month": previous["month"],
                        "to_month": current["month"],
                        "to_community_id": community["community_id"],
                        "lineage_id": lineage_by_key[target_key],
                        "reasons": ambiguity_reasons or ["hungarian_assignment_conflict"],
                        "candidate_source_community_ids": [
                            previous_communities[index]["community_id"]
                            for index, value in enumerate(overlaps)
                            if value == maximum_overlap
                        ],
                    }
                )

        for left_index, community in enumerate(previous_communities):
            positive_targets = [
                index for index, value in enumerate(matrix[left_index]) if value > 0
            ]
            source_key = key(previous["month"], community)
            if not positive_targets:
                events.append(
                    {
                        "type": "disappearance",
                        "month": current["month"],
                        "previous_month": previous["month"],
                        "community_id": community["community_id"],
                        "lineage_id": lineage_by_key[source_key],
                        "members": sorted(previous_sets[left_index]),
                    }
                )
            elif len(positive_targets) > 1:
                events.append(
                    {
                        "type": "split",
                        "from_month": previous["month"],
                        "to_month": current["month"],
                        "from_community_id": community["community_id"],
                        "from_lineage_id": lineage_by_key[source_key],
                        "to_community_ids": [
                            current_communities[index]["community_id"]
                            for index in positive_targets
                        ],
                        "overlap_counts": [
                            matrix[left_index][index] for index in positive_targets
                        ],
                    }
                )

        for right_index, community in enumerate(current_communities):
            positive_sources = [
                index
                for index in range(len(previous_communities))
                if matrix[index][right_index] > 0
            ]
            if len(positive_sources) > 1:
                target_key = key(current["month"], community)
                events.append(
                    {
                        "type": "merge",
                        "from_month": previous["month"],
                        "to_month": current["month"],
                        "from_community_ids": [
                            previous_communities[index]["community_id"]
                            for index in positive_sources
                        ],
                        "to_community_id": community["community_id"],
                        "to_lineage_id": lineage_by_key[target_key],
                        "overlap_counts": [
                            matrix[index][right_index] for index in positive_sources
                        ],
                    }
                )

        shared = set().union(*previous_sets) & set().union(*current_sets)
        return {
            "from_month": previous["month"],
            "to_month": current["month"],
            "status": "available",
            "previous_communities": [
                {
                    "community_id": community["community_id"],
                    "lineage_id": lineage_by_key[key(previous["month"], community)],
                    "members": sorted(previous_sets[index]),
                }
                for index, community in enumerate(previous_communities)
            ],
            "current_communities": [
                {
                    "community_id": community["community_id"],
                    "lineage_id": lineage_by_key[key(current["month"], community)],
                    "lineage_resolution": resolution_by_key[key(current["month"], community)],
                    "members": sorted(current_sets[index]),
                }
                for index, community in enumerate(current_communities)
            ],
            "overlap_matrix": matrix,
            "hungarian_assignment": [
                {
                    "from_community_id": previous_communities[left]["community_id"],
                    "to_community_id": current_communities[right]["community_id"],
                    "overlap_count": matrix[left][right],
                }
                for left, right in assignment
            ],
            "diagnostics": {
                "shared_actor_count": len(shared),
                "variation_of_information": (
                    NetworkSequenceService._partition_variation_of_information(
                        previous_sets, current_sets, shared
                    )
                ),
                "hungarian_overlap_fraction_of_shared_actors": (
                    sum(matrix[left][right] for left, right in assignment) / len(shared)
                    if shared
                    else None
                ),
            },
        }

    @staticmethod
    def _partition_variation_of_information(
        left_sets: list[set[str]], right_sets: list[set[str]], shared: set[str]
    ) -> float | None:
        if not shared:
            return None
        total = len(shared)
        left = [group & shared for group in left_sets if group & shared]
        right = [group & shared for group in right_sets if group & shared]

        def entropy(groups: list[set[str]]) -> float:
            return -sum(
                (len(group) / total) * math.log2(len(group) / total) for group in groups
            )

        mutual_information = 0.0
        for left_group in left:
            for right_group in right:
                intersection = len(left_group & right_group)
                if not intersection:
                    continue
                joint = intersection / total
                mutual_information += joint * math.log2(
                    joint / ((len(left_group) / total) * (len(right_group) / total))
                )
        return entropy(left) + entropy(right) - 2 * mutual_information

    @staticmethod
    def _communities(
        edges: list[tuple[str, str, float]],
        names: dict[str, str],
        *,
        resolution: float = 1.0,
    ) -> dict[str, Any]:
        vertices = sorted({endpoint for edge in edges for endpoint in edge[:2]})
        if len(vertices) < 2 or not edges:
            return {"status": "unavailable", "reason": "insufficient_edges", "communities": []}
        graph = ig.Graph(directed=False)
        graph.add_vertices(vertices)
        combined = Counter(tuple(sorted((left, right))) for left, right, _weight in edges)
        weights = Counter()
        for left, right, weight in edges:
            weights[tuple(sorted((left, right)))] += weight
        graph.add_edges(list(combined))
        graph.es["weight"] = [weights[edge] for edge in combined]
        partition = graph.community_leiden(
            weights="weight",
            objective_function="modularity",
            resolution=resolution,
        )
        return {
            "status": "available",
            "method": "leiden_modularity",
            "resolution": resolution,
            "communities": [
                {
                    "community_id": index,
                    "participants": [
                        {"id": vertices[node], "name": names.get(vertices[node], "Unknown")}
                        for node in members
                    ],
                }
                for index, members in enumerate(partition)
            ],
        }

    @staticmethod
    def _motif_family(
        replies: list[dict[str, Any]],
        risk_sets: dict[str, RiskSet],
        opportunity_set,
    ) -> HypothesisFamily:
        inferential_population = NullModelEngine.receiver_event_population(
            replies, risk_sets, opportunity_set
        )
        return make_hypothesis_family(
            family_key="network-motifs@2",
            population={
                **inferential_population,
                "event_selector_version": "explicit-reply-source-events@1",
                "opportunity_set_id": opportunity_set.id,
                "opportunity_set_hash": opportunity_set.content_hash,
                "opportunity_policy": opportunity_set.policy,
                "opportunity_policy_version": opportunity_set.policy_version,
            },
            test_universe=[
                HypothesisMember(
                    id="reciprocal_dyads",
                    label="Reciprocal dyads",
                    metadata={"motif": "reciprocal_dyads"},
                ),
                HypothesisMember(
                    id="transitive_triads",
                    label="Transitive triads",
                    metadata={"motif": "transitive_triads"},
                ),
            ],
            selection_rule=(
                "fixed predeclared motif universe; no observed motif count participates in "
                "family membership"
            ),
            statistic="within-conversation motif count summed across conversations",
            direction="greater_or_equal_one_sided",
            estimand=(
                "departure of observed network motif counts from the opportunity-constrained "
                "receiver-label null"
            ),
            null_sampler_version=RECEIVER_NULL_VERSION,
            correction=correction_spec("holm"),
        )

    @staticmethod
    def _motif_counts(edges: list[tuple[str, str, str]]) -> dict[str, int]:
        by_conversation: dict[str, set[tuple[str, str]]] = defaultdict(set)
        for conversation_id, left, right in edges:
            if left != right:
                by_conversation[conversation_id].add((left, right))
        reciprocal = 0
        transitive = 0
        for edge_set in by_conversation.values():
            reciprocal += sum((right, left) in edge_set for left, right in edge_set) // 2
            outgoing: dict[str, set[str]] = defaultdict(set)
            for left, right in edge_set:
                outgoing[left].add(right)
            python_transitive = 0
            for left, right in edge_set:
                python_transitive += len(outgoing[left] & outgoing[right])
            native_transitive = _native_transitive_triads(edge_set)
            transitive += (
                native_transitive
                if native_transitive is not None and native_transitive == python_transitive
                else python_transitive
            )
        return {"reciprocal_dyads": reciprocal, "transitive_triads": transitive}

    def _motifs(
        self,
        replies: list[dict[str, Any]],
        risk_sets: dict[str, RiskSet],
        opportunity_set,
        family: HypothesisFamily,
    ) -> dict[str, Any]:
        descriptive_edges = [
            (
                event["source"]["conversation_id"],
                event["source"]["sender_id"],
                event["target"]["sender_id"],
            )
            for event in replies
            if event["source"]["sender_id"] and event["target"]["sender_id"]
        ]
        descriptive = self._motif_counts(descriptive_edges)
        family_payload = family.model_dump(mode="json")
        members = {member.id: member for member in family.test_universe}
        if family.monte_carlo.execution_draws is None:
            reason = family.monte_carlo.precision_reason or "monte_carlo_plan_unavailable"
            corrections, correction_status = adjust_family_p_values(
                {member_id: None for member_id in members}, family
            )
            return {
                "status": "unavailable",
                "reason": reason,
                "method": RECEIVER_NULL_VERSION,
                "permutations": 0,
                "valid_null_draws": 0,
                "hypothesis_family": family_payload,
                "family_size": len(members),
                "correction_status": correction_status,
                "motifs": {
                    member_id: {
                        "status": "unavailable",
                        "reason": reason,
                        **corrections[member_id],
                    }
                    for member_id in members
                },
                "observed_descriptive_all_resolved_replies": descriptive,
                "conversation_pooling_policy": "motifs_counted_within_conversation_then_summed",
            }

        sample = NullModelEngine.receiver_worlds(
            replies,
            risk_sets,
            opportunity_set,
            requested_draws=family.monte_carlo.execution_draws,
            seed=family.monte_carlo.seed_schedule[0],
            proposal_cap=family.monte_carlo.proposal_cap or family.monte_carlo.execution_draws,
        )
        base = {
            **sample.metadata,
            "method": RECEIVER_NULL_VERSION,
            "permutations": len(sample.worlds),
            "valid_null_draws": len(sample.worlds),
            "random_seed": family.monte_carlo.seed_schedule[0],
            "event_count": len(sample.events),
            "hypothesis_family": family_payload,
            "family_size": len(members),
            "minimum_attainable_p": 1 / (len(sample.worlds) + 1) if sample.worlds else None,
            "observed_descriptive_all_resolved_replies": descriptive,
            "conversation_pooling_policy": "motifs_counted_within_conversation_then_summed",
        }
        if sample.metadata["status"] != "available":
            corrections, correction_status = adjust_family_p_values(
                {member_id: None for member_id in members}, family
            )
            return {
                **base,
                "correction_status": correction_status,
                "motifs": {
                    member_id: {
                        "status": "unavailable",
                        "reason": sample.metadata.get("reason"),
                        **corrections[member_id],
                    }
                    for member_id in members
                },
            }

        observed_edges = [
            (event.conversation_id, event.sender_id, event.observed_receiver_id)
            for event in sample.events
        ]
        observed = self._motif_counts(observed_edges)
        null = [
            self._motif_counts(NullModelEngine.world_edges(sample, world))
            for world in sample.worlds
        ]
        summary = {}
        raw_p_by_member: dict[str, float | None] = {}
        for key in members:
            value = observed[key]
            values = [item[key] for item in null]
            mean = sum(values) / len(values)
            sd = float(np.std(values, ddof=1)) if len(values) > 1 else 0.0
            extreme = sum(item >= value for item in values)
            raw_p = (extreme + 1) / (len(values) + 1)
            raw_p_by_member[key] = raw_p
            summary[key] = {
                "status": "available",
                "observed": value,
                "null_mean": mean,
                "null_sd": sd,
                "z_score": (value - mean) / sd if sd else None,
                "standardized_score_status": "available" if sd else "unavailable",
                "standardized_score_reason": None if sd else "zero_null_variance",
                "one_sided_p": raw_p,
                "valid_null_draws": len(values),
            }
        corrections, correction_status = adjust_family_p_values(raw_p_by_member, family)
        for member_id in summary:
            summary[member_id].update(corrections[member_id])
        return {**base, "correction_status": correction_status, "motifs": summary}

    @staticmethod
    def _receiver_gof_family(
        replies: list[dict[str, Any]],
        risk_sets: dict[str, RiskSet],
        opportunity_set,
    ) -> HypothesisFamily:
        inferential_population = NullModelEngine.receiver_event_population(
            replies, risk_sets, opportunity_set
        )
        metrics = [
            ("total_degree_variance", "Total-degree variance"),
            ("reciprocal_dyads", "Reciprocal dyads"),
            ("transitive_triads", "Transitive triads"),
            ("receiver_hhi", "Receiver concentration (HHI)"),
        ]
        return make_hypothesis_family(
            family_key="receiver-choice-gof@2",
            population={
                **inferential_population,
                "opportunity_set_id": opportunity_set.id,
                "opportunity_set_hash": opportunity_set.content_hash,
                "conditioning": [
                    "observed_sender",
                    "observed_event_time",
                    "event_time_eligible_receiver_set",
                ],
            },
            test_universe=[
                HypothesisMember(id=metric_id, label=label, metadata={"metric": metric_id})
                for metric_id, label in metrics
            ],
            selection_rule="fixed predeclared receiver-choice GOF metric family",
            statistic="absolute deviation from the conditional receiver-choice null expectation",
            direction="two_sided_absolute_deviation",
            estimand=(
                "conditional receiver-choice goodness of fit given observed senders, event times, "
                "and eligibility sets"
            ),
            null_sampler_version=RECEIVER_GOF_VERSION,
            correction=correction_spec("holm"),
        )

    @staticmethod
    def _receiver_gof_statistics(edges: list[tuple[str, str, str]]) -> dict[str, float]:
        receiver_counts = Counter(receiver for _conversation, _sender, receiver in edges)
        sender_counts = Counter(sender for _conversation, sender, _receiver in edges)
        actors = sorted(set(receiver_counts) | set(sender_counts))
        total_degrees = [
            receiver_counts[actor] + sender_counts[actor]
            for actor in actors
        ]
        motif_counts = NetworkSequenceService._motif_counts(edges)
        event_count = len(edges)
        return {
            "total_degree_variance": (
                float(np.var(total_degrees, ddof=0)) if total_degrees else 0.0
            ),
            "reciprocal_dyads": float(motif_counts["reciprocal_dyads"]),
            "transitive_triads": float(motif_counts["transitive_triads"]),
            "receiver_hhi": (
                sum((count / event_count) ** 2 for count in receiver_counts.values())
                if event_count
                else 0.0
            ),
        }

    def _receiver_choice_gof(
        self,
        replies: list[dict[str, Any]],
        risk_sets: dict[str, RiskSet],
        opportunity_set,
        family: HypothesisFamily,
    ) -> dict[str, Any]:
        family_payload = family.model_dump(mode="json")
        members = {member.id: member for member in family.test_universe}
        temporal_gof = {
            "status": "unavailable",
            "reason": (
                "receiver_choice_null_conditions_on_observed_event_times_and_"
                "does_not_generate_timing"
            ),
            "required_model": "fitted_REM_or_Hawkes_timing_model_with_simulated_temporal_histories",
            "required_diagnostics": [
                "time_rescaling_or_residual_checks",
                "burstiness",
                "inter_event_distribution",
            ],
            "current_excitation_baseline": (
                "exponential_excitation_moment_baseline_not_fitted_hawkes"
            ),
        }
        if family.monte_carlo.execution_draws is None:
            reason = family.monte_carlo.precision_reason or "monte_carlo_plan_unavailable"
            corrections, correction_status = adjust_family_p_values(
                {member_id: None for member_id in members}, family
            )
            return {
                "status": "unavailable",
                "reason": reason,
                "method": RECEIVER_GOF_VERSION,
                "hypothesis_family": family_payload,
                "family_size": len(members),
                "correction_status": correction_status,
                "metrics": {
                    member_id: {"status": "unavailable", "reason": reason, **correction}
                    for member_id, correction in corrections.items()
                },
                "temporal_gof": temporal_gof,
                "scientific_status": "provisional",
            }

        sample = NullModelEngine.receiver_choice_worlds(
            replies,
            risk_sets,
            opportunity_set,
            requested_draws=family.monte_carlo.execution_draws,
            seed=family.monte_carlo.seed_schedule[0],
        )
        base = {
            **sample.metadata,
            "method": RECEIVER_GOF_VERSION,
            "hypothesis_family": family_payload,
            "family_size": len(members),
            "temporal_gof": temporal_gof,
            "scientific_status": "provisional",
            "interpretation": (
                "receiver-only conditional goodness of fit; timing and burstiness are outside this "
                "null's estimand"
            ),
        }
        if sample.metadata["status"] != "available":
            corrections, correction_status = adjust_family_p_values(
                {member_id: None for member_id in members}, family
            )
            return {
                **base,
                "correction_status": correction_status,
                "metrics": {
                    member_id: {
                        "status": "unavailable",
                        "reason": sample.metadata.get("reason"),
                        **correction,
                    }
                    for member_id, correction in corrections.items()
                },
            }

        observed_edges = [
            (event.conversation_id, event.sender_id, event.observed_receiver_id)
            for event in sample.events
        ]
        observed = self._receiver_gof_statistics(observed_edges)
        null = [
            self._receiver_gof_statistics(NullModelEngine.world_edges(sample, world))
            for world in sample.worlds
        ]
        summary: dict[str, dict[str, Any]] = {}
        raw_p_by_member: dict[str, float | None] = {}
        for member_id in members:
            value = observed[member_id]
            values = [world[member_id] for world in null]
            mean = float(np.mean(values))
            sd = float(np.std(values, ddof=1)) if len(values) > 1 else 0.0
            observed_deviation = abs(value - mean)
            extreme = sum(abs(candidate - mean) >= observed_deviation for candidate in values)
            raw_p = (extreme + 1) / (len(values) + 1)
            raw_p_by_member[member_id] = raw_p
            summary[member_id] = {
                "status": "available",
                "observed": value,
                "null_mean": mean,
                "null_sd": sd,
                "standardized_departure": (value - mean) / sd if sd else None,
                "standardized_departure_status": "available" if sd else "unavailable",
                "standardized_departure_reason": None if sd else "zero_null_variance",
                "two_sided_p": raw_p,
                "valid_null_draws": len(values),
            }
        corrections, correction_status = adjust_family_p_values(raw_p_by_member, family)
        for member_id, correction in corrections.items():
            summary[member_id].update(correction)
        return {
            **base,
            "correction_status": correction_status,
            "metrics": summary,
        }

    def _sequence_rows(
        self,
        snapshot_id: str,
        foundation_run: str,
        segmentation_run_id: str,
    ) -> list[Any]:
        return list(
            self.session.execute(
                select(Annotation, Message, SegmentationMembership)
                .join(Span, Span.id == Annotation.object_id)
                .join(MessageRevision, MessageRevision.id == Span.revision_id)
                .join(Message, Message.id == MessageRevision.message_id)
                .join(
                    SnapshotMessageRevision,
                    (SnapshotMessageRevision.snapshot_id == snapshot_id)
                    & (SnapshotMessageRevision.message_id == Message.id)
                    & (SnapshotMessageRevision.revision_id == MessageRevision.id),
                )
                .join(
                    SegmentationMembership,
                    (SegmentationMembership.segmentation_run_id == segmentation_run_id)
                    & (SegmentationMembership.message_id == Message.id)
                    & (SegmentationMembership.revision_id == MessageRevision.id),
                )
                .where(Annotation.run_id == foundation_run, Annotation.kind == "dialogue_act")
                .order_by(
                    SegmentationMembership.episode_id,
                    SegmentationMembership.ordinal,
                    Span.start_codepoint,
                    Annotation.id,
                )
            )
        )

    @staticmethod
    def _sequence_episode_maps(
        rows: list[Any],
    ) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
        descriptive: dict[str, list[str]] = defaultdict(list)
        structural: dict[str, list[str]] = defaultdict(list)
        for annotation, message, episode in rows:
            label = annotation.value.get("label")
            if not label:
                continue
            episode_id = (
                episode.episode_id
                if episode
                else f"conversation:{message.conversation_id}"
            )
            descriptive[episode_id].append(label)
            if episode is not None:
                structural[episode.episode_id].append(label)
        return dict(descriptive), dict(structural)

    @staticmethod
    def _sequence_split(episode_ids: list[str]) -> tuple[list[str], list[str]]:
        ranked = sorted(
            episode_ids,
            key=lambda item: (hashlib.sha256(item.encode()).hexdigest(), item),
        )
        if len(ranked) < 2:
            return ranked, []
        evaluation_count = max(1, len(ranked) // 5)
        evaluation = set(ranked[:evaluation_count])
        return (
            sorted(item for item in ranked if item not in evaluation),
            sorted(evaluation),
        )

    @staticmethod
    def _sequence_pattern_counts(
        episodes: dict[str, list[str]],
    ) -> tuple[Counter[tuple[str, ...]], Counter[tuple[str, ...]]]:
        occurrences: Counter[tuple[str, ...]] = Counter()
        episode_support: Counter[tuple[str, ...]] = Counter()
        for sequence in episodes.values():
            present: set[tuple[str, ...]] = set()
            for size in range(2, min(5, len(sequence)) + 1):
                for index in range(len(sequence) - size + 1):
                    pattern = tuple(sequence[index : index + size])
                    occurrences[pattern] += 1
                    present.add(pattern)
            episode_support.update(present)
        return occurrences, episode_support

    @staticmethod
    def _selected_sequence_patterns(
        episodes: dict[str, list[str]], limit: int = 12
    ) -> list[tuple[str, ...]]:
        occurrences, support = NetworkSequenceService._sequence_pattern_counts(episodes)
        support_fraction = {
            pattern: NetworkSequenceService._sequence_rule_metrics(episodes, pattern)["support"]
            for pattern in occurrences
        }
        return sorted(
            occurrences,
            key=lambda pattern: (
                -(support_fraction[pattern] or 0.0),
                -support[pattern],
                -occurrences[pattern],
                len(pattern),
                pattern,
            ),
        )[:limit]

    @staticmethod
    def _sequence_family(
        foundation_run: str,
        rows: list[Any],
        *,
        segmentation_run_id: str | None = None,
        segmentation_fingerprint: str | None = None,
    ) -> HypothesisFamily:
        _descriptive, structural = NetworkSequenceService._sequence_episode_maps(rows)
        development_ids, evaluation_ids = NetworkSequenceService._sequence_split(
            sorted(structural)
        )
        development = {episode_id: structural[episode_id] for episode_id in development_ids}
        patterns = NetworkSequenceService._selected_sequence_patterns(development)
        occurrences, support = NetworkSequenceService._sequence_pattern_counts(development)
        development_metrics = {
            pattern: NetworkSequenceService._sequence_rule_metrics(development, pattern)
            for pattern in patterns
        }
        label_vocabulary = sorted(
            {
                annotation.value["label"]
                for annotation, _message, _episode in rows
                if annotation.value.get("label")
            }
        )
        return make_hypothesis_family(
            family_key="dialogue-sequence-inference@2",
            population={
                "foundation_run_id": foundation_run,
                "segmentation_run_id": segmentation_run_id,
                "segmentation_fingerprint": segmentation_fingerprint,
                "unit": "structural_episode",
                "annotation_ids": sorted(annotation.id for annotation, _message, _episode in rows),
                "eligible_complete_episode_ids": sorted(structural),
                "development_episode_ids": development_ids,
                "held_out_episode_ids": evaluation_ids,
                "split_policy": "sha256_episode_id_rank_80_20_with_one_held_out_minimum",
                "dialogue_act_vocabulary": label_vocabulary,
                "pattern_lengths": [2, 3, 4, 5],
            },
            test_universe=[
                HypothesisMember(
                    id=f"pattern-{hashlib.sha256(json.dumps(pattern).encode()).hexdigest()[:16]}",
                    label=" → ".join(pattern),
                    metadata={
                        "sequence": list(pattern),
                        "development_occurrence_count": occurrences[pattern],
                        "development_episode_support_count": support[pattern],
                        "development_eligible_episode_count": development_metrics[pattern][
                            "eligible_episode_count"
                        ],
                        "development_support": development_metrics[pattern]["support"],
                    },
                )
                for pattern in patterns
            ],
            selection_rule=(
                "mine lengths 2-5 on development structural episodes only; freeze the top 12 by "
                "eligible-episode support fraction, support count, occurrence count, shorter "
                "length, and lexical order"
            ),
            statistic="held-out eligible-episode support count for each frozen contiguous pattern",
            direction="greater_or_equal_one_sided",
            estimand=(
                "departure of held-out episode support from a within-episode act-order null that "
                "preserves each episode's dialogue-act marginals"
            ),
            null_sampler_version="within-episode-act-shuffle-v1",
            correction=correction_spec("holm"),
        )

    @staticmethod
    def _segmentation_dependency(segmentation: SegmentationRun) -> dict[str, Any]:
        return {
            "run_id": segmentation.id,
            "fingerprint": segmentation.fingerprint,
            "algorithm": segmentation.algorithm,
            "configuration": segmentation.configuration,
            "legacy_provenance": segmentation.legacy_provenance,
            "status": segmentation.status,
        }

    @staticmethod
    def _sequence_rule_metrics(
        episodes: dict[str, list[str]], pattern: tuple[str, ...]
    ) -> dict[str, Any]:
        eligible = [sequence for sequence in episodes.values() if len(sequence) >= len(pattern)]
        support_count = 0
        full_occurrences = 0
        prefix_opportunities = 0
        next_act_count = 0
        next_act_opportunities = 0
        prefix = pattern[:-1]
        next_act = pattern[-1]
        for sequence in eligible:
            occurrences = sum(
                tuple(sequence[index : index + len(pattern)]) == pattern
                for index in range(len(sequence) - len(pattern) + 1)
            )
            support_count += int(occurrences > 0)
            full_occurrences += occurrences
            for index in range(len(sequence) - len(prefix)):
                if tuple(sequence[index : index + len(prefix)]) == prefix:
                    prefix_opportunities += 1
            for index in range(len(prefix), len(sequence)):
                next_act_opportunities += 1
                next_act_count += int(sequence[index] == next_act)
        confidence = (
            full_occurrences / prefix_opportunities if prefix_opportunities else None
        )
        base_rate = next_act_count / next_act_opportunities if next_act_opportunities else None
        return {
            "eligible_episode_count": len(eligible),
            "support_episode_count": support_count,
            "support": support_count / len(eligible) if eligible else None,
            "occurrence_count": full_occurrences,
            "prefix": list(prefix),
            "next_act": next_act,
            "prefix_opportunity_count": prefix_opportunities,
            "confidence": confidence,
            "next_act_opportunity_count": next_act_opportunities,
            "next_act_count": next_act_count,
            "next_act_base_rate": base_rate,
            "lift": (
                confidence / base_rate
                if confidence is not None and base_rate not in {None, 0.0}
                else None
            ),
        }

    @staticmethod
    def _shuffled_sequence_worlds(
        episodes: dict[str, list[str]], *, draws: int, seed: int
    ) -> list[dict[str, list[str]]]:
        rng = np.random.default_rng(seed)
        worlds = []
        for _ in range(draws):
            world: dict[str, list[str]] = {}
            for episode_id in sorted(episodes):
                values = np.asarray(episodes[episode_id], dtype=object).copy()
                rng.shuffle(values)
                world[episode_id] = values.tolist()
            worlds.append(world)
        return worlds

    @staticmethod
    def _markov_sequence_worlds(
        development: dict[str, list[str]],
        evaluation: dict[str, list[str]],
        *,
        draws: int,
        seed: int,
    ) -> list[dict[str, list[str]]]:
        starts = Counter(sequence[0] for sequence in development.values() if sequence)
        transitions: dict[str, Counter[str]] = defaultdict(Counter)
        marginal: Counter[str] = Counter()
        for sequence in development.values():
            marginal.update(sequence)
            for left, right in zip(sequence, sequence[1:], strict=False):
                transitions[left][right] += 1
        if not starts or not marginal:
            return []

        rng = np.random.default_rng(seed)

        def sample(counter: Counter[str]) -> str:
            labels = sorted(counter)
            probabilities = np.asarray([counter[label] for label in labels], dtype=float)
            probabilities /= probabilities.sum()
            return str(rng.choice(labels, p=probabilities))

        worlds = []
        for _ in range(draws):
            world: dict[str, list[str]] = {}
            for episode_id in sorted(evaluation):
                length = len(evaluation[episode_id])
                if length == 0:
                    world[episode_id] = []
                    continue
                sequence = [sample(starts)]
                while len(sequence) < length:
                    source = sequence[-1]
                    sequence.append(sample(transitions[source] or marginal))
                world[episode_id] = sequence
            worlds.append(world)
        return worlds

    @staticmethod
    def _sequences(rows: list[Any], family: HypothesisFamily) -> dict[str, Any]:
        descriptive, structural = NetworkSequenceService._sequence_episode_maps(rows)
        development_ids = family.population["development_episode_ids"]
        evaluation_ids = family.population["held_out_episode_ids"]
        development = {
            episode_id: structural[episode_id]
            for episode_id in development_ids
            if episode_id in structural
        }
        evaluation = {
            episode_id: structural[episode_id]
            for episode_id in evaluation_ids
            if episode_id in structural
        }
        development_occurrences, development_support = (
            NetworkSequenceService._sequence_pattern_counts(development)
        )
        transitions = Counter()
        for sequence in descriptive.values():
            transitions.update(zip(sequence, sequence[1:], strict=False))
        members = {member.id: member for member in family.test_universe}
        inference_reason = None
        held_out_tests: dict[str, dict[str, Any]] = {}
        correction_status = "not_run"

        if not evaluation:
            inference_reason = "held_out_structural_episode_population_is_empty"
        elif not members:
            inference_reason = "no_development_patterns_selected"
        elif family.monte_carlo.execution_draws is None:
            inference_reason = family.monte_carlo.precision_reason or "monte_carlo_plan_unavailable"
        else:
            draws = family.monte_carlo.execution_draws
            shuffle_worlds = NetworkSequenceService._shuffled_sequence_worlds(
                evaluation,
                draws=draws,
                seed=family.monte_carlo.seed_schedule[0],
            )
            markov_worlds = NetworkSequenceService._markov_sequence_worlds(
                development,
                evaluation,
                draws=draws,
                seed=family.monte_carlo.seed_schedule[0] + 1,
            )
            raw_p_by_member: dict[str, float | None] = {}
            for member_id, member in members.items():
                pattern = tuple(member.metadata["sequence"])
                observed = NetworkSequenceService._sequence_rule_metrics(evaluation, pattern)
                null_counts = [
                    NetworkSequenceService._sequence_rule_metrics(world, pattern)[
                        "support_episode_count"
                    ]
                    for world in shuffle_worlds
                ]
                null_mean = float(np.mean(null_counts))
                null_sd = float(np.std(null_counts, ddof=1)) if len(null_counts) > 1 else 0.0
                raw_p = (
                    sum(value >= observed["support_episode_count"] for value in null_counts) + 1
                ) / (len(null_counts) + 1)
                raw_p_by_member[member_id] = raw_p
                markov_counts = [
                    NetworkSequenceService._sequence_rule_metrics(world, pattern)[
                        "support_episode_count"
                    ]
                    for world in markov_worlds
                ]
                markov_mean = float(np.mean(markov_counts)) if markov_counts else None
                markov_sd = (
                    float(np.std(markov_counts, ddof=1)) if len(markov_counts) > 1 else 0.0
                )
                held_out_tests[member_id] = {
                    "status": "available",
                    "sequence": list(pattern),
                    **observed,
                    "expected_support_episode_count": null_mean,
                    "null_sd": null_sd,
                    "standardized_departure": (
                        (observed["support_episode_count"] - null_mean) / null_sd
                        if null_sd
                        else None
                    ),
                    "one_sided_p": raw_p,
                    "attempted_null_draws": len(null_counts),
                    "valid_null_draws": len(null_counts),
                    "markov_specification": {
                        "status": "available" if markov_counts else "unavailable",
                        "method": "development_fitted_first_order_markov_v1",
                        "expected_support_episode_count": markov_mean,
                        "null_sd": markov_sd if markov_counts else None,
                        "standardized_departure": (
                            (observed["support_episode_count"] - markov_mean) / markov_sd
                            if markov_mean is not None and markov_sd
                            else None
                        ),
                        "interpretation": "specification_diagnostic_not_primary_null",
                    },
                }
            corrections, correction_status = adjust_family_p_values(raw_p_by_member, family)
            for member_id, correction in corrections.items():
                held_out_tests[member_id].update(correction)
        return {
            "status": "available" if rows else "unavailable",
            "unit": "structural_episode",
            "episode_eligibility": {
                "eligible_complete_episode_count": len(structural),
                "development_episode_count": len(development),
                "held_out_episode_count": len(evaluation),
                "descriptive_fallback_sequence_count": len(descriptive) - len(structural),
                "rule": "only EpisodeMessage-backed structural episodes enter inference",
            },
            "hypothesis_family": family.model_dump(mode="json"),
            "inference_status": "available" if held_out_tests else "unavailable",
            "inference_reason": inference_reason,
            "descriptive_only": not bool(held_out_tests),
            "correction_status": correction_status,
            "held_out_tests": held_out_tests,
            "primary_null": {
                "method": "within-episode-act-shuffle-v1",
                "planned_draws": family.monte_carlo.execution_draws,
                "attempted_draws": (
                    family.monte_carlo.execution_draws if held_out_tests else 0
                ),
                "valid_draws": (
                    family.monte_carlo.execution_draws if held_out_tests else 0
                ),
                "seed_schedule": family.monte_carlo.seed_schedule,
                "preserves": [
                    "held_out_episode_membership",
                    "episode_length",
                    "within_episode_dialogue_act_marginals",
                ],
                "changes": "within_episode_act_order",
            },
            "markov_specification": {
                "method": "development_fitted_first_order_markov_v1",
                "role": "challenger_specification_diagnostic",
                "fit_population": "development_structural_episodes_only",
            },
            "transitions": [
                {"from": left, "to": right, "count": count}
                for (left, right), count in transitions.most_common(30)
            ],
            "frequent_patterns": [
                {
                    "sequence": list(pattern),
                    "count": count,
                    "development_episode_support_count": development_support[pattern],
                    "development_eligible_episode_count": (
                        NetworkSequenceService._sequence_rule_metrics(development, pattern)[
                            "eligible_episode_count"
                        ]
                    ),
                    "support": NetworkSequenceService._sequence_rule_metrics(
                        development, pattern
                    )["support"],
                    "selection_population": "development_structural_episodes",
                }
                for pattern, count in development_occurrences.most_common(30)
            ],
            "outcome_association": {
                "status": "unavailable",
                "reason": "validated_episode_outcomes_not_defined",
            },
        }

    @staticmethod
    def _excitation_moment_baseline(messages: dict[str, dict[str, Any]]) -> dict[str, Any]:
        events = sorted(
            (item for item in messages.values() if item["sender_id"] and item["text"]),
            key=lambda item: (item["sent_at"], item["id"]),
        )
        active = [
            sender
            for sender, _count in Counter(item["sender_id"] for item in events).most_common(10)
        ]
        counts = Counter(item["sender_id"] for item in events)
        parameter_count = len(active) + len(active) ** 2
        guard_passed = len(events) >= 20
        guard = computational_guard(
            "excitation_moment_minimum_message_events",
            passed=guard_passed,
            requirements={"message_events_minimum": 20},
            observed={"message_events": len(events)},
            reason=None if guard_passed else "fewer_than_20_message_events",
        )
        unique_event_times = len({item["sent_at"] for item in events})
        variation_checks = [
            eligibility_check(
                "event_time_variation",
                unique_event_times > 1,
                observed=unique_event_times,
                requirement="more_than_one_distinct_event_time",
                reason=None if unique_event_times > 1 else "event_times_do_not_vary",
            ),
            eligibility_check(
                "participant_event_support",
                all(counts[sender] > 0 for sender in active),
                observed={sender: counts[sender] for sender in active},
                requirement="nonzero_events_for_each_reported_participant",
            ),
        ]
        identifiability_checks = [
            eligibility_check(
                "cross_participant_dimension",
                len(active) > 1,
                observed=len(active),
                requirement="at_least_two_active_participants_for_cross_participant_moments",
                reason=None if len(active) > 1 else "cross_participant_excitation_not_identifiable",
            )
        ]
        optimization = optimization_diagnostics(
            "not_applicable",
            attempted=False,
            converged=None,
            status="not_applicable",
            message="moment_baseline_has_no_optimizer_or_fitted_point_process_likelihood",
        )
        fit_eligibility = recovery_gated_fit_eligibility(
            computational_guard_payload=guard,
            parameter_count=parameter_count,
            parameter_count_basis=(
                "reported_baseline_rates_plus_excitation_moment_cells; "
                "not_a_fitted_hawkes_likelihood_parameter_count"
            ),
            effective_information={
                "message_events": len(events),
                "active_participants": len(active),
                "distinct_event_times": unique_event_times,
                "reported_baseline_rates": len(active),
                "reported_excitation_moment_cells": len(active) ** 2,
            },
            variation_checks=variation_checks,
            identifiability_checks=identifiability_checks,
            optimization=optimization,
            fit_available=guard_passed,
            unavailable_reason="fewer_than_20_message_events" if not guard_passed else None,
        )
        if not guard_passed:
            return {
                "status": "unavailable",
                "method": "exponential_excitation_moment_baseline",
                "reason": "fewer_than_20_message_events",
                "fit_eligibility": fit_eligibility,
                "causal_status": "associational",
            }
        index = {sender: offset for offset, sender in enumerate(active)}
        beta_hours = 24.0
        first, last = events[0]["sent_at"], events[-1]["sent_at"]
        duration = max((last - first).total_seconds() / 3600, 1)
        baseline = {sender: counts[sender] / duration for sender in active}
        excitation = np.zeros((len(active), len(active)))
        active_events = [item for item in events if item["sender_id"] in index]
        for source_index, source in enumerate(active_events):
            for target in active_events[source_index + 1 :]:
                delta = (target["sent_at"] - source["sent_at"]).total_seconds() / 3600
                if delta > beta_hours * 5:
                    break
                excitation[index[target["sender_id"]], index[source["sender_id"]]] += math.exp(
                    -delta / beta_hours
                )
        for source, source_id in enumerate(active):
            excitation[:, source] /= max(counts[source_id], 1)
            excitation[:, source] = np.maximum(
                excitation[:, source]
                - np.asarray([baseline[item] * beta_hours for item in active])
                / max(counts[source_id], 1),
                0,
            )
        radius = float(max(abs(np.linalg.eigvals(excitation)))) if excitation.size else 0
        return {
            "status": "available",
            "method": "exponential_excitation_moment_baseline",
            "decay_hours": beta_hours,
            "participants": active,
            "baseline_events_per_hour": baseline,
            "excitation_matrix": excitation.tolist(),
            "spectral_radius": radius,
            "spectral_radius_ge_one": radius >= 1,
            "spectral_radius_interpretation": (
                "diagnostic_of_reported_moment_matrix_not_fitted_hawkes_stability"
            ),
            "causal_status": "associational",
            "fit_eligibility": fit_eligibility,
        }

    def _proposition_senders(
        self, corpus_id: str, snapshot_id: str
    ) -> dict[str, str | None]:
        return {
            proposition_id: sender_id
            for proposition_id, sender_id in self.session.execute(
                select(PropositionMention.id, Participant.id)
                .join(Utterance, Utterance.id == PropositionMention.utterance_id)
                .join(MessageRevision, MessageRevision.id == Utterance.revision_id)
                .join(Message, Message.id == MessageRevision.message_id)
                .join(
                    SnapshotMessageRevision,
                    (SnapshotMessageRevision.message_id == Message.id)
                    & (SnapshotMessageRevision.revision_id == MessageRevision.id)
                    & (SnapshotMessageRevision.snapshot_id == snapshot_id),
                )
                .join(Conversation, Conversation.id == Message.conversation_id)
                .join(
                    CorpusSnapshot,
                    CorpusSnapshot.id == SnapshotMessageRevision.snapshot_id,
                )
                .outerjoin(
                    Participant,
                    (Participant.id == Message.sender_id)
                    & (Participant.corpus_id == corpus_id),
                )
                .where(
                    Conversation.corpus_id == corpus_id,
                    CorpusSnapshot.corpus_id == corpus_id,
                    MessageRevision.message_id == Message.id,
                )
            )
        }

    def _latest_run(self, snapshot_id: str, run_type: str) -> AnalysisRun | None:
        return self.session.scalar(
            select(AnalysisRun)
            .where(
                AnalysisRun.snapshot_id == snapshot_id,
                AnalysisRun.run_type == run_type,
                AnalysisRun.status == "completed",
            )
            .order_by(AnalysisRun.created_at.desc())
        )

    def _latest_snapshot_id(self, corpus_id: str) -> str:
        snapshot_id = self.session.scalar(
            select(CorpusSnapshot.id)
            .where(CorpusSnapshot.corpus_id == corpus_id)
            .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
        )
        if snapshot_id is None:
            raise LookupError("corpus snapshot not found")
        return snapshot_id
