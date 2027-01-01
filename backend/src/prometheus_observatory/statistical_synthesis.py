from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, Literal

import numpy as np
from scipy.optimize import minimize
from scipy.stats import beta as beta_dist
from sqlalchemy import insert, select
from sqlalchemy.orm import Session, aliased

from .analysis_resources import AnalysisResourceService
from .availability import retrospective_fit_scope, snapshot_availability
from .config import get_settings
from .execution_provenance import DEFAULT_COMPATIBILITY_FIELDS, ExecutionProvenanceService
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
    Conversation,
    CorpusSnapshot,
    DependencyFingerprint,
    DerivationEdge,
    Message,
    MessageRevision,
    OpportunitySet,
    ResponseRelation,
    RiskSet,
    SnapshotMessageRevision,
    new_id,
    now_utc,
)
from .null_models import RECEIVER_NULL_VERSION, NullModelEngine
from .object_store import ContentAddressedStore
from .opportunities import OpportunityService
from .populations import PopulationManifestService, PopulationMember
from .selectors import (
    resolve_corpus_snapshot,
    resolve_opportunity_set,
    select_analytical_artifact,
)
from .validity import provisional_validity_report

ANALYSIS_VERSION = "statistical-synthesis@0.9.0"
STATISTICAL_POPULATION_SELECTOR_VERSION = "statistical-synthesis-message-population@1"
SCAN_BATCH = 1000
INSERT_BATCH = 1000
MMCTEST_ALGORITHM = "mmctest_gandy_hahn_2014"
MMCTEST_VERSION = "mmctest-gandy-hahn-2014@1"


def _fetch_scalar_rows(
    session: Session, statement: Any, *, batch_size: int = SCAN_BATCH
) -> list[Any]:
    result = session.execute(statement.execution_options(yield_per=batch_size))
    rows: list[Any] = []
    while True:
        chunk = result.fetchmany(batch_size)
        if not chunk:
            break
        rows.extend(chunk)
    return rows


def _core_insert(session: Session, model: Any, rows: list[dict[str, Any]]) -> None:
    for start in range(0, len(rows), INSERT_BATCH):
        session.execute(insert(model), rows[start : start + INSERT_BATCH])


def _clopper_pearson_interval(successes: int, trials: int, rho: float) -> tuple[float, float]:
    if trials <= 0:
        return 0.0, 1.0
    rho = min(max(rho, 1e-16), 0.5)
    if successes <= 0:
        return 0.0, float(1.0 - rho ** (1.0 / trials))
    if successes >= trials:
        return float(rho ** (1.0 / trials)), 1.0
    lower = float(beta_dist.ppf(rho, successes, trials - successes + 1))
    upper = float(beta_dist.ppf(1.0 - rho, successes + 1, trials - successes))
    return lower, upper


def _reject_holm(p_values: Sequence[float], alpha: float) -> set[int]:
    order = sorted(range(len(p_values)), key=lambda index: (p_values[index], index))
    rejected: set[int] = set()
    family_size = len(p_values)
    for rank, index in enumerate(order, start=1):
        if p_values[index] <= alpha / (family_size - rank + 1):
            rejected.add(index)
        else:
            break
    return rejected


def _reject_bh(p_values: Sequence[float], alpha: float) -> set[int]:
    order = sorted(range(len(p_values)), key=lambda index: (p_values[index], index))
    family_size = len(p_values)
    cutoff = 0
    for rank, index in enumerate(order, start=1):
        if p_values[index] <= (rank / family_size) * alpha:
            cutoff = rank
    return set(order[:cutoff])


def _reject_bonferroni(p_values: Sequence[float], alpha: float) -> set[int]:
    threshold = alpha / max(len(p_values), 1)
    return {index for index, value in enumerate(p_values) if value <= threshold}


def mmctest_screen(
    member_ids: Sequence[str],
    observed: Sequence[float],
    world_statistics: Sequence[Sequence[float]],
    *,
    procedure: Literal["holm", "bh_fdr", "bonferroni"] = "holm",
    alpha: float = 0.05,
    epsilon: float = 0.01,
    b_max: int | None = None,
    r: float = 10_000.0,
    delta0: int = 10,
    growth: float = 1.25,
) -> dict[str, Any]:
    """Opt-in Gandy & Hahn (2014) MMCTest screening; decision-only, never a p-value path."""
    if len(member_ids) != len(observed):
        raise ValueError("member_ids and observed must have the same length")
    if not 0 < alpha < 1:
        raise ValueError("alpha must be between 0 and 1")
    if not 0 < epsilon < 1:
        raise ValueError("epsilon must be between 0 and 1")
    if procedure not in {"holm", "bh_fdr", "bonferroni"}:
        raise ValueError("procedure must be holm, bh_fdr, or bonferroni")
    family_size = len(member_ids)
    draw_cap = len(world_statistics) if b_max is None else min(b_max, len(world_statistics))
    if family_size == 0:
        return {
            "rejected": [],
            "non_rejected": [],
            "undecided": [],
            "algorithm": MMCTEST_ALGORITHM,
            "algorithm_version": MMCTEST_VERSION,
            "procedure": procedure,
            "alpha": alpha,
            "epsilon": epsilon,
            "realized_draws": 0,
            "truncated": False,
        }

    reject = {
        "holm": _reject_holm,
        "bh_fdr": _reject_bh,
        "bonferroni": _reject_bonferroni,
    }[procedure]
    exceedances = [0] * family_size
    draws = 0
    delta = max(int(delta0), 1)
    lowers = [0.0] * family_size
    uppers = [1.0] * family_size
    rejected_idx: set[int] = set()
    potential_idx: set[int] = set(range(family_size))

    def _spend(step: int) -> float:
        if step <= 0:
            return 0.0
        return (step / (step + r)) * epsilon

    while (potential_idx - rejected_idx) and draws < draw_cap:
        batch = min(delta, draw_cap - draws)
        for world in world_statistics[draws : draws + batch]:
            if len(world) != family_size:
                raise ValueError("each world must score every family member")
            for index, statistic in enumerate(world):
                if float(statistic) >= float(observed[index]):
                    exceedances[index] += 1
        previous = draws
        draws += batch
        eta_now = _spend(draws)
        eta_prev = _spend(previous)
        rho = (eta_now - eta_prev) / (2.0 * family_size)
        for index in range(family_size):
            lower, upper = _clopper_pearson_interval(exceedances[index], draws, rho)
            lowers[index] = max(lowers[index], lower)
            uppers[index] = min(uppers[index], upper)
        rejected_idx = reject(uppers, alpha)
        potential_idx = reject(lowers, alpha)
        delta = max(int(growth * delta), delta + 1)

    rejected = sorted(member_ids[index] for index in rejected_idx)
    non_rejected = sorted(
        member_ids[index] for index in range(family_size) if index not in potential_idx
    )
    undecided = sorted(
        member_ids[index]
        for index in range(family_size)
        if index in potential_idx and index not in rejected_idx
    )
    return {
        "rejected": rejected,
        "non_rejected": non_rejected,
        "undecided": undecided,
        "algorithm": MMCTEST_ALGORITHM,
        "algorithm_version": MMCTEST_VERSION,
        "procedure": procedure,
        "alpha": alpha,
        "epsilon": epsilon,
        "realized_draws": draws,
        "truncated": bool(undecided) and draws >= draw_cap,
        "decision_only": True,
    }


class StatisticalSynthesisService:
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

    def build(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        opportunity_set_id: str | None = None,
    ) -> AnalyticalArtifact:
        _corpus, snapshot = resolve_corpus_snapshot(self.session, corpus_id, snapshot_id)
        resource_preflight = AnalysisResourceService(self.session).require_allowed(
            snapshot, "statistical-synthesis"
        )
        source_availability = snapshot_availability(self.session, snapshot.id)
        opportunity_service = OpportunityService(self.session)
        opportunity_set = resolve_opportunity_set(
            self.session, snapshot.id, opportunity_set_id
        )
        messages = self._messages(snapshot.id)
        population_service = self._population_service()
        population_manifest = population_service.commit(
            snapshot_id=snapshot.id,
            selector="statistical_synthesis_snapshot_message_revisions",
            selector_version=STATISTICAL_POPULATION_SELECTOR_VERSION,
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
        events = self._events(snapshot.id, messages)
        risk_sets = opportunity_service.risk_sets_by_message(opportunity_set.id)
        dyad_family = self._dyad_family(events, risk_sets, opportunity_set)
        fingerprint = hashlib.sha256(
            (
                f"{snapshot.id}:{snapshot.manifest_hash}:{ANALYSIS_VERSION}:"
                f"{population_manifest.content_hash}:"
                f"{opportunity_set.content_hash}:{dyad_family.id}"
            ).encode()
        ).hexdigest()
        existing = self.session.scalar(
            select(AnalyticalArtifact).where(AnalyticalArtifact.fingerprint == fingerprint)
        )
        if existing:
            return existing
        compatibility_policy = {
            "version": "statistical-synthesis-compatibility@1",
            "required_equal_fields": list(DEFAULT_COMPATIBILITY_FIELDS),
            "allowed_difference_fields": [],
            "numerical_tolerances": {
                "reply_event_count": {"absolute": 0.0},
                "null_valid_draws": {"absolute": 0.0},
                "mean_dyad_z_score": {"absolute": 1e-6, "relative": 1e-6},
                "group_effects_intercept": {"absolute": 1e-5, "relative": 1e-5},
            },
        }
        run = AnalysisRun(
            id=new_id(),
            snapshot_id=snapshot.id,
            run_type="statistical-synthesis",
            status="running",
            progress=0,
            started_at=datetime.now(UTC),
            configuration={
                "analysis_version": ANALYSIS_VERSION,
                "fingerprint": fingerprint,
                "permutations": dyad_family.monte_carlo.execution_draws or 0,
                "random_seed": dyad_family.monte_carlo.seed_schedule[0],
                "seed_schedule": dyad_family.monte_carlo.seed_schedule,
                "null_sampler": RECEIVER_NULL_VERSION,
                "null_proposal_cap": dyad_family.monte_carlo.proposal_cap,
                "opportunity_set_id": opportunity_set.id,
                "opportunity_set_hash": opportunity_set.content_hash,
                "population_manifest": population_dependency,
                "opportunity_policy": opportunity_set.configuration,
                "hypothesis_family": dyad_family.model_dump(mode="json"),
                "deterministic_expected": True,
                "determinism_notes": (
                    "seeded constrained null permutations and deterministic MAP reply fit"
                ),
                "environment_compatibility_policy": compatibility_policy,
                "resource_preflight": resource_preflight,
            },
        )
        task = AnalysisTask(
            id=new_id(),
            run_id=run.id,
            task_key="null_and_hierarchical_models",
            status="running",
            progress=0,
            idempotency_key=fingerprint,
            checkpoint={},
        )
        self.session.add_all([run, task])
        self.session.flush()
        self.session.add_all(
            [
                DependencyFingerprint(
                    id=new_id(),
                    task_id=task.id,
                    dependency_type="snapshot_manifest",
                    dependency_key=snapshot.id,
                    fingerprint=snapshot.manifest_hash,
                ),
                DependencyFingerprint(
                    id=new_id(),
                    task_id=task.id,
                    dependency_type="opportunity_set",
                    dependency_key=opportunity_set.id,
                    fingerprint=opportunity_set.content_hash,
                ),
            ]
        )
        null_models = self._dyad_nulls(events, risk_sets, opportunity_set, dyad_family)
        task.progress = 0.5
        task.checkpoint = {"stage": "null_models", "reply_events": len(events)}
        group_effects = self._regularized_group_effects_reply_model(
            messages, events, risk_sets, opportunity_set
        )
        computed_at = datetime.now(UTC)
        aggregate_scope = retrospective_fit_scope(
            source_availability,
            computed_at=computed_at,
            fit_applicable=False,
        )
        fitted_scope = retrospective_fit_scope(
            source_availability,
            computed_at=computed_at,
        )
        null_models["temporal_scope"] = aggregate_scope
        group_effects["temporal_scope"] = fitted_scope
        run.configuration = {
            **run.configuration,
            "temporal_scope": aggregate_scope,
            "snapshot_fit_temporal_scope": fitted_scope,
        }
        payload = {
            "schema": "hetaira.statistical-synthesis.v1",
            "analysis_version": ANALYSIS_VERSION,
            "corpus_id": corpus_id,
            "snapshot_id": snapshot.id,
            "opportunity_set_id": opportunity_set.id,
            "opportunity_set_hash": opportunity_set.content_hash,
            "population_manifest": population_dependency,
            "temporal_scope": aggregate_scope,
            "snapshot_fit_temporal_scope": fitted_scope,
            "null_models": null_models,
            "regularized_group_effects_reply_model": group_effects,
            "epistemic_status": "associational_provisional",
            "guardrail": (
                "Permutation departures and regularized group-effects coefficients are "
                "conditional associations. "
                "They are not influence, persuasion, power, or causal effects."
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
            artifact_type="statistical-synthesis",
            analysis_version=ANALYSIS_VERSION,
            fingerprint=fingerprint,
            content_hash=hashlib.sha256(encoded).hexdigest(),
            payload=payload,
            validity_report=provisional_validity_report(
                run_id=run.id,
                execution_status="completed",
                unavailable_reasons=[
                    "statistical_synthesis_not_independently_validated"
                ],
            ),
        )
        self.session.add(artifact)
        self.session.flush()
        created_at = now_utc()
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
                    "created_at": created_at,
                },
                {
                    "id": new_id(),
                    "source_type": "opportunity_set",
                    "source_id": opportunity_set.id,
                    "target_type": "analytical_artifact",
                    "target_id": artifact.id,
                    "relation": "USES_OPPORTUNITY_SET",
                    "run_id": run.id,
                    "created_at": created_at,
                },
            ],
        )
        task.status = "completed"
        task.progress = 1
        task.checkpoint = {"artifact_id": artifact.id, "content_hash": artifact.content_hash}
        run.status = "completed"
        run.progress = 1
        run.completed_at = datetime.now(UTC)
        ExecutionProvenanceService(self.session).record_completed_run_output(
            run,
            logical_specification_hash=fingerprint,
            canonical_output=payload,
        )
        self.session.commit()
        return artifact

    def replay_compute(self, run: AnalysisRun) -> dict[str, Any]:
        snapshot = self.session.get(CorpusSnapshot, run.snapshot_id)
        if snapshot is None:
            raise LookupError("corpus snapshot not found")
        opportunity_set_id = run.configuration.get("opportunity_set_id")
        if not isinstance(opportunity_set_id, str):
            raise ValueError("statistical synthesis run lacks pinned opportunity_set_id")
        opportunity_service = OpportunityService(self.session)
        opportunity_set = resolve_opportunity_set(
            self.session, snapshot.id, opportunity_set_id
        )
        source_availability = snapshot_availability(self.session, snapshot.id)
        messages = self._messages(snapshot.id)
        events = self._events(snapshot.id, messages)
        risk_sets = opportunity_service.risk_sets_by_message(opportunity_set.id)
        dyad_family = self._dyad_family(events, risk_sets, opportunity_set)
        null_models = self._dyad_nulls(events, risk_sets, opportunity_set, dyad_family)
        group_effects = self._regularized_group_effects_reply_model(
            messages, events, risk_sets, opportunity_set
        )
        computed_at = datetime.now(UTC)
        aggregate_scope = retrospective_fit_scope(
            source_availability,
            computed_at=computed_at,
            fit_applicable=False,
        )
        fitted_scope = retrospective_fit_scope(
            source_availability,
            computed_at=computed_at,
        )
        null_models["temporal_scope"] = aggregate_scope
        group_effects["temporal_scope"] = fitted_scope
        return {
            "schema": "hetaira.statistical-synthesis.v1",
            "analysis_version": ANALYSIS_VERSION,
            "corpus_id": snapshot.corpus_id,
            "snapshot_id": snapshot.id,
            "opportunity_set_id": opportunity_set.id,
            "opportunity_set_hash": opportunity_set.content_hash,
            "population_manifest": run.configuration.get("population_manifest"),
            "temporal_scope": aggregate_scope,
            "snapshot_fit_temporal_scope": fitted_scope,
            "null_models": null_models,
            "regularized_group_effects_reply_model": group_effects,
            "epistemic_status": "associational_provisional",
            "guardrail": (
                "Permutation departures and regularized group-effects coefficients are "
                "conditional associations. "
                "They are not influence, persuasion, power, or causal effects."
            ),
            "generated_at": datetime.now(UTC).isoformat(),
        }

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
            artifact_type="statistical-synthesis",
            snapshot_id=snapshot_id,
            artifact_id=artifact_id,
            run_id=run_id,
        )

    def _messages(self, snapshot_id: str) -> dict[str, dict[str, Any]]:
        snapshot = self.session.get(CorpusSnapshot, snapshot_id)
        statement = (
            select(
                Message.id,
                Message.conversation_id,
                Message.sender_id,
                Message.resolved_timestamp,
                MessageRevision.text,
                MessageRevision.id.label("revision_id"),
            )
            .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
            .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(SnapshotMessageRevision.snapshot_id == snapshot_id)
            .order_by(Message.resolved_timestamp, Message.id)
        )
        if snapshot is not None:
            statement = statement.where(Conversation.corpus_id == snapshot.corpus_id)
        return {
            row.id: {
                "id": row.id,
                "conversation_id": row.conversation_id,
                "sender_id": row.sender_id,
                "sent_at": row.resolved_timestamp,
                "text": row.text,
                "revision_id": row.revision_id,
            }
            for row in _fetch_scalar_rows(self.session, statement)
        }

    def _events(
        self, snapshot_id: str, messages: dict[str, dict[str, Any]]
    ) -> list[dict[str, Any]]:
        left = aliased(SnapshotMessageRevision)
        right = aliased(SnapshotMessageRevision)
        return [
            {
                "relation_id": relation.id,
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
            if relation.source_message_id in messages
            and relation.target_message_id in messages
            and messages[relation.source_message_id]["sender_id"]
            and messages[relation.target_message_id]["sender_id"]
        ]

    @staticmethod
    def _dyad_family(
        events: list[dict[str, Any]],
        risk_sets: dict[str, RiskSet],
        opportunity_set: OpportunitySet,
    ) -> HypothesisFamily:
        inferential_population = NullModelEngine.receiver_event_population(
            events, risk_sets, opportunity_set
        )
        inferential_event_ids = set(inferential_population["event_ids"])
        exposure = Counter()
        for event in sorted(
            events,
            key=lambda item: (
                item["source"]["conversation_id"],
                item["source"]["sent_at"],
                item["source"]["id"],
            ),
        ):
            source = event["source"]
            if source["id"] not in inferential_event_ids:
                continue
            risk_set = risk_sets[source["id"]]
            sender_id = source["sender_id"]
            if not sender_id:
                raise RuntimeError("inferential receiver event unexpectedly has unresolved sender")
            eligible_receivers = sorted(
                receiver_id
                for receiver_id in set(risk_set.eligible_receiver_ids)
                if receiver_id != sender_id
            )
            for receiver_id in eligible_receivers:
                exposure[(sender_id, receiver_id)] += 1

        members = []
        for (source_id, target_id), opportunity_exposure in sorted(exposure.items()):
            member_id = hashlib.sha256(
                f"dyad\0{source_id}\0{target_id}".encode()
            ).hexdigest()
            members.append(
                HypothesisMember(
                    id=member_id,
                    label=f"{source_id} → {target_id}",
                    metadata={
                        "source_id": source_id,
                        "target_id": target_id,
                        "opportunity_exposure": opportunity_exposure,
                    },
                )
            )
        return make_hypothesis_family(
            family_key="dyad-receiver-counts@2",
            population={
                **inferential_population,
                "event_selector_version": "explicit-reply-source-events@1",
                "opportunity_set_id": opportunity_set.id,
                "opportunity_set_hash": opportunity_set.content_hash,
                "opportunity_policy": opportunity_set.policy,
                "opportunity_policy_version": opportunity_set.policy_version,
            },
            test_universe=members,
            selection_rule=(
                "all sender→eligible-receiver dyads with positive event-time opportunity exposure "
                "in the registered explicit-reply source-event population; observed reply counts "
                "are not used for family membership"
            ),
            statistic="source-native explicit reply event count for ordered sender→receiver dyad",
            direction="greater_or_equal_one_sided",
            estimand=(
                "receiver event count conditional on a source-native explicit reply event and the "
                "frozen event-time OpportunitySet"
            ),
            null_sampler_version=RECEIVER_NULL_VERSION,
            correction=correction_spec("holm"),
        )

    @staticmethod
    def _dyad_nulls(
        events: list[dict[str, Any]],
        risk_sets: dict[str, RiskSet],
        opportunity_set: OpportunitySet,
        family: HypothesisFamily,
    ) -> dict[str, Any]:
        family_payload = family.model_dump(mode="json")
        family_members = {
            member.id: member
            for member in family.test_universe
        }
        if family.monte_carlo.execution_draws is None:
            reason = family.monte_carlo.precision_reason or "monte_carlo_plan_unavailable"
            corrections, correction_status = adjust_family_p_values(
                {member_id: None for member_id in family_members},
                family,
            )
            return {
                "status": "unavailable",
                "reason": reason,
                "hypothesis_family": family_payload,
                "family_size": len(family_members),
                "correction_status": correction_status,
                "tests": [
                    {
                        "family_member_id": member_id,
                        **member.metadata,
                        "status": "unavailable",
                        "reason": reason,
                        **corrections[member_id],
                    }
                    for member_id, member in family_members.items()
                ],
            }

        sample = NullModelEngine.receiver_worlds(
            events,
            risk_sets,
            opportunity_set,
            requested_draws=family.monte_carlo.execution_draws,
            seed=family.monte_carlo.seed_schedule[0],
            proposal_cap=family.monte_carlo.proposal_cap or family.monte_carlo.execution_draws,
        )
        metadata = {
            **sample.metadata,
            "accepted_worlds": sample.metadata["accepted_draws"],
            "requested_worlds": sample.metadata["requested_draws"],
            "hypothesis_family": family_payload,
            "family_size": len(family_members),
            "minimum_attainable_p": (
                1 / (sample.metadata["accepted_draws"] + 1)
                if sample.metadata["accepted_draws"]
                else None
            ),
        }

        observed = Counter(
            (event.sender_id, event.observed_receiver_id) for event in sample.events
        )
        if metadata["status"] != "available":
            corrections, correction_status = adjust_family_p_values(
                {member_id: None for member_id in family_members},
                family,
            )
            return {
                **metadata,
                "correction_status": correction_status,
                "tests": [
                    {
                        "family_member_id": member_id,
                        **member.metadata,
                        "event_count": observed.get(
                            (member.metadata["source_id"], member.metadata["target_id"]),
                            0,
                        ),
                        "status": "unavailable",
                        "reason": metadata.get("reason"),
                        **corrections[member_id],
                    }
                    for member_id, member in family_members.items()
                ],
            }

        tests_by_member: dict[str, dict[str, Any]] = {}
        raw_p_by_member: dict[str, float | None] = {}
        member_items = list(family_members.items())
        member_keys = [
            (member.metadata["source_id"], member.metadata["target_id"])
            for _member_id, member in member_items
        ]
        key_index = {key: index for index, key in enumerate(member_keys)}
        draw_count = len(sample.worlds)
        null_counts = np.zeros((draw_count, len(member_keys)), dtype=np.int64)
        sender_ids = [event.sender_id for event in sample.events]
        for draw_index, world in enumerate(sample.worlds):
            world_counts = Counter(zip(sender_ids, world, strict=True))
            for key, value in world_counts.items():
                column = key_index.get(key)
                if column is not None:
                    null_counts[draw_index, column] = value
        for column, (member_id, member) in enumerate(member_items):
            source = member.metadata["source_id"]
            target = member.metadata["target_id"]
            count = observed.get((source, target), 0)
            null = [float(value) for value in null_counts[:, column]]
            mean = sum(null) / len(null)
            sd = float(np.std(null, ddof=1)) if len(null) > 1 else 0.0
            extreme = int(np.count_nonzero(null_counts[:, column] >= count))
            raw_p = (extreme + 1) / (len(null) + 1)
            raw_p_by_member[member_id] = raw_p
            tests_by_member[member_id] = {
                "family_member_id": member_id,
                **member.metadata,
                "event_count": count,
                "observed": float(count),
                "null_mean": mean,
                "null_sd": sd,
                "z_score": (count - mean) / sd if sd else None,
                "standardized_score_status": "available" if sd else "unavailable",
                "standardized_score_reason": None if sd else "zero_null_variance",
                "one_sided_p": raw_p,
                "valid_null_draws": len(null),
                "permutations": len(null),
                "random_seed": family.monte_carlo.seed_schedule[0],
                "status": "available",
            }
        corrections, correction_status = adjust_family_p_values(raw_p_by_member, family)
        tests = []
        for member_id, test in tests_by_member.items():
            tests.append({**test, **corrections[member_id]})
        tests.sort(
            key=lambda item: (
                -item["event_count"],
                item["source_id"],
                item["target_id"],
            )
        )
        return {
            **metadata,
            "correction_status": correction_status,
            "display_order": "observed_event_count_desc_after_full_family_testing",
            "tests": tests,
        }

    @staticmethod
    def _regularized_group_effects_reply_model(
        messages: dict[str, dict[str, Any]],
        events: list[dict[str, Any]],
        risk_sets: dict[str, RiskSet],
        opportunity_set,
    ) -> dict[str, Any]:
        received: set[str] = set()
        replies_outside_estimand = 0
        for event in events:
            target_id = event["target"]["id"]
            responder_id = event["source"]["sender_id"]
            target_risk_set = risk_sets.get(target_id)
            if (
                responder_id
                and target_risk_set
                and responder_id in target_risk_set.eligible_receiver_ids
            ):
                received.add(target_id)
            else:
                replies_outside_estimand += 1
        rows = [
            message
            for message in messages.values()
            if message["sender_id"]
            and message["text"]
            and (risk_set := risk_sets.get(message["id"])) is not None
            and risk_set.response_opportunity
        ]
        positives = sum(row["id"] in received for row in rows)
        participants = sorted({row["sender_id"] for row in rows})
        conversations = sorted({row["conversation_id"] for row in rows})
        opportunity = {
            "opportunity_set_id": opportunity_set.id,
            "opportunity_set_hash": opportunity_set.content_hash,
            "policy": opportunity_set.policy,
            "policy_version": opportunity_set.policy_version,
            "estimand": "reply_by_event_time_eligible_participant",
            "observed_replies_outside_estimand": replies_outside_estimand,
        }
        non_events = len(rows) - positives
        guard_passed = (
            len(rows) >= 50
            and positives >= 5
            and non_events >= 5
            and len(participants) >= 3
        )
        guard_reason = (
            None
            if guard_passed
            else "requires_50_messages_5_events_5_nonevents_3_participants"
        )
        guard = computational_guard(
            "grouped_logistic_legacy_support_guard",
            passed=guard_passed,
            requirements={
                "messages_minimum": 50,
                "events_minimum": 5,
                "non_events_minimum": 5,
                "participants_minimum": 3,
            },
            observed={
                "messages": len(rows),
                "events": positives,
                "non_events": non_events,
                "participants": len(participants),
            },
            reason=guard_reason,
        )
        parameter_count = 5 + len(participants) + len(conversations)
        effective_information = {
            "message_rows": len(rows),
            "events": positives,
            "non_events": non_events,
            "participant_clusters": len(participants),
            "conversation_clusters": len(conversations),
        }
        if not guard_passed:
            unavailable_checks = [
                eligibility_check(
                    "design_variation",
                    None,
                    reason="computational_guard_failed_before_design_evaluation",
                )
            ]
            return {
                "status": "unavailable",
                "method": "regularized_group_effects_logistic_map",
                "reason": guard_reason,
                "sample_size": len(rows),
                "events": positives,
                "non_events": non_events,
                "participants": len(participants),
                "conversations": len(conversations),
                "opportunity": opportunity,
                "fit_eligibility": recovery_gated_fit_eligibility(
                    computational_guard_payload=guard,
                    parameter_count=parameter_count,
                    parameter_count_basis=(
                        "five_fixed_effects_plus_participant_and_conversation_group_offsets"
                    ),
                    effective_information=effective_information,
                    variation_checks=unavailable_checks,
                    identifiability_checks=[
                        eligibility_check(
                            "design_identifiability",
                            None,
                            reason="computational_guard_failed_before_design_evaluation",
                        )
                    ],
                    optimization=optimization_diagnostics(
                        "L-BFGS-B",
                        attempted=False,
                        converged=None,
                        status="not_attempted",
                        message=guard_reason,
                    ),
                    fit_available=False,
                    unavailable_reason=guard_reason,
                ),
            }
        participant_index = {value: index for index, value in enumerate(participants)}
        conversation_index = {value: index for index, value in enumerate(conversations)}
        fixed = np.asarray(
            [
                [
                    1,
                    math.log1p(len(row["text"])),
                    float("?" in row["text"]),
                    math.sin(2 * math.pi * row["sent_at"].hour / 24),
                    math.cos(2 * math.pi * row["sent_at"].hour / 24),
                ]
                for row in rows
            ],
            dtype=float,
        )
        fixed[:, 1] = (fixed[:, 1] - fixed[:, 1].mean()) / max(fixed[:, 1].std(), 1)
        y = np.asarray([row["id"] in received for row in rows], dtype=float)
        p_indices = np.asarray([participant_index[row["sender_id"]] for row in rows])
        c_indices = np.asarray([conversation_index[row["conversation_id"]] for row in rows])
        fixed_count = fixed.shape[1]
        participant_start = fixed_count
        conversation_start = participant_start + len(participants)

        def objective(parameters: np.ndarray) -> float:
            linear = (
                fixed @ parameters[:fixed_count]
                + parameters[participant_start:conversation_start][p_indices]
                + parameters[conversation_start:][c_indices]
            )
            likelihood = np.logaddexp(0, linear).sum() - float(y @ linear)
            prior = 0.5 * float((parameters[:fixed_count] / 5) @ (parameters[:fixed_count] / 5))
            prior += 0.5 * float(parameters[participant_start:] @ parameters[participant_start:])
            return float(likelihood + prior)

        parameter_count = fixed_count + len(participants) + len(conversations)
        feature_names = ["log_length_z", "question", "hour_sin", "hour_cos"]
        feature_variation = {
            name: bool(np.ptp(fixed[:, index]) > 1e-12)
            for index, name in enumerate(feature_names, start=1)
        }
        fixed_rank = int(np.linalg.matrix_rank(fixed))
        variation_checks = [
            eligibility_check(
                f"fixed_effect_variation:{name}",
                varies,
                observed=varies,
                requirement="nonconstant_over_eligible_message_rows",
                reason=None if varies else "fixed_effect_is_constant",
            )
            for name, varies in feature_variation.items()
        ]
        identifiability_checks = [
            eligibility_check(
                "fixed_effect_design_rank",
                fixed_rank == fixed_count,
                observed=fixed_rank,
                requirement=fixed_count,
                reason=(
                    None
                    if fixed_rank == fixed_count
                    else "fixed_effect_design_rank_below_fixed_parameter_count"
                ),
            ),
            eligibility_check(
                "regularized_group_offset_parameterization",
                True,
                observed={
                    "participant_penalty_variance": 1.0,
                    "conversation_penalty_variance": 1.0,
                    "fixed_effect_penalty_scale": 5.0,
                },
                requirement="finite_declared_gaussian_penalties",
            ),
        ]
        fit = minimize(objective, np.zeros(parameter_count), method="L-BFGS-B")
        optimization = optimization_diagnostics(
            "L-BFGS-B",
            attempted=True,
            converged=bool(fit.success),
            status="converged" if fit.success else "nonconverged",
            message=str(fit.message),
            iterations=int(fit.nit) if getattr(fit, "nit", None) is not None else None,
        )
        fit_eligibility = recovery_gated_fit_eligibility(
            computational_guard_payload=guard,
            parameter_count=parameter_count,
            parameter_count_basis=(
                "five_fixed_effects_plus_participant_and_conversation_group_offsets"
            ),
            effective_information=effective_information,
            variation_checks=variation_checks,
            identifiability_checks=identifiability_checks,
            optimization=optimization,
            fit_available=bool(fit.success),
            unavailable_reason="optimizer_nonconvergence" if not fit.success else None,
        )
        if not fit.success:
            return {
                "status": "unavailable",
                "method": "regularized_group_effects_logistic_map",
                "reason": "optimizer_nonconvergence",
                "outcome": "message_receives_reply_from_previously_observed_participant",
                "unit": "message",
                "sample_size": len(rows),
                "events": positives,
                "non_events": non_events,
                "participants": len(participants),
                "conversations": len(conversations),
                "opportunity": opportunity,
                "causal_status": "associational",
                "fit_eligibility": fit_eligibility,
            }
        coefficients = fit.x[:fixed_count]
        names = ["intercept", "log_length_z", "question", "hour_sin", "hour_cos"]
        return {
            "status": "available",
            "method": "regularized_group_effects_logistic_map",
            "outcome": "message_receives_reply_from_previously_observed_participant",
            "unit": "message",
            "sample_size": len(rows),
            "events": positives,
            "non_events": non_events,
            "participants": len(participants),
            "conversations": len(conversations),
            "fixed_effects": {
                name: {"log_odds": float(value), "odds_ratio": math.exp(float(value))}
                for name, value in zip(names, coefficients, strict=True)
            },
            "participant_group_offsets": {
                participant: float(value)
                for participant, value in zip(
                    participants,
                    fit.x[participant_start:conversation_start],
                    strict=True,
                )
            },
            "conversation_group_offsets": {
                conversation: float(value)
                for conversation, value in zip(
                    conversations, fit.x[conversation_start:], strict=True
                )
            },
            "controls": ["message_length", "question", "hour", "participant", "conversation"],
            "opportunity": opportunity,
            "uncertainty": {
                "method": "MAP_point_estimates",
                "intervals": "unavailable_without_full_hessian_or_posterior_sampling",
            },
            "group_effect_penalties": {
                "participant_gaussian_variance": 1.0,
                "conversation_gaussian_variance": 1.0,
                "fixed_effect_gaussian_scale": 5.0,
                "variance_components_estimated": False,
            },
            "causal_status": "associational",
            "fit_eligibility": fit_eligibility,
        }
