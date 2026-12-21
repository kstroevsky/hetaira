from __future__ import annotations

import hashlib
import itertools
import json
import math
import random
import re
from collections import Counter, defaultdict
from datetime import UTC, datetime
from typing import Any

from sklearn.cluster import KMeans
from sklearn.feature_extraction.text import TfidfVectorizer
from sqlalchemy import select
from sqlalchemy.orm import Session

from .analysis_resources import AnalysisResourceService
from .availability import retrospective_fit_scope, snapshot_availability
from .config import get_settings
from .execution_provenance import DEFAULT_COMPATIBILITY_FIELDS, ExecutionProvenanceService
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
    CorpusSnapshot,
    DependencyFingerprint,
    DerivationEdge,
    Message,
    MessageRevision,
    SnapshotMessageRevision,
    new_id,
)
from .object_store import ContentAddressedStore
from .populations import PopulationManifestService, PopulationMember
from .selectors import resolve_corpus_snapshot, select_analytical_artifact
from .validity import provisional_validity_report

ANALYSIS_VERSION = "experimental-information-affect@0.4.0"
EXPERIMENTAL_POPULATION_SELECTOR_VERSION = "experimental-information-affect-population@1"
TE_NULL_VERSION = "circular-source-shift-v1"
TE_MIN_COMPLETE_TRANSITIONS = 20
TOKEN = re.compile(r"(?iu)\b[а-яёa-z][а-яёa-z-]*\b")
LEXICONS = {
    "anger": {"злой", "злость", "бесит", "ярость", "возмущён", "ненавижу"},
    "fear": {"страшно", "страх", "боюсь", "опасно", "тревожно", "риск"},
    "sadness": {"грустно", "печально", "жаль", "потеря", "разочарован"},
    "joy": {"рад", "рада", "радость", "отлично", "счастлив", "ура"},
    "frustration": {"устал", "надоело", "опять", "не получается", "тупик", "раздражает"},
    "positive": {"хорошо", "отлично", "рад", "успех", "получилось", "спасибо"},
    "negative": {"плохо", "ошибка", "провал", "проблема", "страх", "злость"},
    "dominant": {"точно", "обязательно", "решено", "делаем", "требую", "нужно"},
    "hedge": {"возможно", "кажется", "наверное", "может", "не уверен"},
    "arousal": {"срочно", "немедленно", "ужас", "ура", "бесит", "критично"},
}


class ExperimentalDynamicsService:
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
    ) -> AnalyticalArtifact:
        _corpus, snapshot = resolve_corpus_snapshot(self.session, corpus_id, snapshot_id)
        source_availability = snapshot_availability(self.session, snapshot.id)
        resource_preflight = AnalysisResourceService(self.session).require_allowed(
            snapshot, "experimental-information-affect"
        )
        rows = list(
            self.session.execute(
                select(Message, MessageRevision)
                .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
                .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
                .where(SnapshotMessageRevision.snapshot_id == snapshot.id)
                .order_by(Message.resolved_timestamp, Message.id)
            )
        )
        population_service = self._population_service()
        population_manifest = population_service.commit(
            snapshot_id=snapshot.id,
            selector="experimental_information_affect_snapshot_message_revisions",
            selector_version=EXPERIMENTAL_POPULATION_SELECTOR_VERSION,
            members=[
                PopulationMember(
                    object_type="message_revision",
                    object_id=message.id,
                    revision_id=revision.id,
                    conversation_id=message.conversation_id,
                )
                for message, revision in rows
            ],
            exclusions=[],
            resolved_dependency_runs={},
        )
        population_dependency = population_service.payload(population_manifest.id)
        information_preparation = self._prepare_information(rows)
        information_family = information_preparation.get("hypothesis_family")
        family_identity = (
            information_family.id
            if isinstance(information_family, HypothesisFamily)
            else f"unavailable:{information_preparation['reason']}"
        )
        fingerprint = hashlib.sha256(
            (
                f"{snapshot.id}:{snapshot.manifest_hash}:{ANALYSIS_VERSION}:"
                f"{population_manifest.content_hash}:{family_identity}"
            ).encode()
        ).hexdigest()
        existing = self.session.scalar(
            select(AnalyticalArtifact).where(AnalyticalArtifact.fingerprint == fingerprint)
        )
        if existing:
            return existing
        member_seed_schedule = (
            self._member_seed_schedule(information_family)
            if isinstance(information_family, HypothesisFamily)
            else {}
        )
        compatibility_policy = {
            "version": "experimental-dynamics-compatibility@1",
            "required_equal_fields": list(DEFAULT_COMPATIBILITY_FIELDS),
            "allowed_difference_fields": [],
            "numerical_tolerances": {
                "message_count": {"absolute": 0.0},
                "messages_with_affect_signal": {"absolute": 0.0},
                "mean_affect_valence": {"absolute": 1e-6, "relative": 1e-6},
            },
        }
        run = AnalysisRun(
            id=new_id(),
            snapshot_id=snapshot.id,
            run_type="experimental-information-affect",
            status="running",
            progress=0,
            started_at=datetime.now(UTC),
            configuration={
                "analysis_version": ANALYSIS_VERSION,
                "fingerprint": fingerprint,
                "population_manifest": population_dependency,
                "semantic_bins": "ISO_week",
                "te_permutations": (
                    information_family.monte_carlo.execution_draws or 0
                    if isinstance(information_family, HypothesisFamily)
                    else 0
                ),
                "random_seed": 42,
                "te_member_seed_schedule": member_seed_schedule,
                "te_hypothesis_family": (
                    information_family.model_dump(mode="json")
                    if isinstance(information_family, HypothesisFamily)
                    else {
                        "status": "unavailable",
                        "reason": information_preparation["reason"],
                    }
                ),
                "deterministic_expected": True,
                "determinism_notes": (
                    "fixed-seed KMeans discretization, circular-shift TE null, and lexicon affect"
                ),
                "environment_compatibility_policy": compatibility_policy,
                "resource_preflight": resource_preflight,
            },
        )
        task = AnalysisTask(
            id=new_id(),
            run_id=run.id,
            task_key="information_and_affect",
            status="running",
            progress=0,
            idempotency_key=fingerprint,
            checkpoint={},
        )
        self.session.add_all([run, task])
        self.session.flush()
        self.session.add(
            DependencyFingerprint(
                id=new_id(),
                task_id=task.id,
                dependency_type="snapshot_manifest",
                dependency_key=snapshot.id,
                fingerprint=snapshot.manifest_hash,
            )
        )
        affect = self._affect(run, rows)
        task.progress = 0.45
        task.checkpoint = {"stage": "affect", "messages": len(rows)}
        information = self._information(information_preparation, member_seed_schedule)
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
        affect["temporal_scope"] = aggregate_scope
        information["temporal_scope"] = fitted_scope
        run.configuration = {
            **run.configuration,
            "temporal_scope": aggregate_scope,
            "snapshot_fit_temporal_scope": fitted_scope,
        }
        payload = {
            "schema": "hetaira.experimental-information-affect.v1",
            "analysis_version": ANALYSIS_VERSION,
            "corpus_id": corpus_id,
            "snapshot_id": snapshot.id,
            "population_manifest": population_dependency,
            "temporal_scope": aggregate_scope,
            "snapshot_fit_temporal_scope": fitted_scope,
            "semantic_information_dynamics": information,
            "linguistic_affect_dynamics": affect,
            "epistemic_status": "experimental_provisional",
            "guardrail": (
                "Transfer entropy is predictive information flow over discretized text states, "
                "not causal influence. Affect outputs describe linguistic signals, not feelings."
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
            artifact_type="experimental-information-affect",
            analysis_version=ANALYSIS_VERSION,
            fingerprint=fingerprint,
            content_hash=hashlib.sha256(encoded).hexdigest(),
            payload=payload,
            validity_report=provisional_validity_report(
                run_id=run.id,
                execution_status="completed",
                unavailable_reasons=[
                    "experimental_dynamics_not_independently_validated"
                ],
            ),
        )
        self.session.add(artifact)
        self.session.flush()
        self.session.add(
            DerivationEdge(
                id=new_id(),
                source_type="population_manifest",
                source_id=population_manifest.id,
                target_type="analytical_artifact",
                target_id=artifact.id,
                relation="USES_POPULATION_MANIFEST",
                run_id=run.id,
            )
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
        source_availability = snapshot_availability(self.session, snapshot.id)
        rows = list(
            self.session.execute(
                select(Message, MessageRevision)
                .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
                .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
                .where(SnapshotMessageRevision.snapshot_id == snapshot.id)
                .order_by(Message.resolved_timestamp, Message.id)
            )
        )
        information_preparation = self._prepare_information(rows)
        information_family = information_preparation.get("hypothesis_family")
        member_seed_schedule = (
            self._member_seed_schedule(information_family)
            if isinstance(information_family, HypothesisFamily)
            else {}
        )
        affect = self._affect(run, rows, persist_annotations=False)
        information = self._information(information_preparation, member_seed_schedule)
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
        affect["temporal_scope"] = aggregate_scope
        information["temporal_scope"] = fitted_scope
        return {
            "schema": "hetaira.experimental-information-affect.v1",
            "analysis_version": ANALYSIS_VERSION,
            "corpus_id": snapshot.corpus_id,
            "snapshot_id": snapshot.id,
            "population_manifest": run.configuration.get("population_manifest"),
            "temporal_scope": aggregate_scope,
            "snapshot_fit_temporal_scope": fitted_scope,
            "semantic_information_dynamics": information,
            "linguistic_affect_dynamics": affect,
            "epistemic_status": "experimental_provisional",
            "guardrail": (
                "Transfer entropy is predictive information flow over discretized text states, "
                "not causal influence. Affect outputs describe linguistic signals, not feelings."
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
            artifact_type="experimental-information-affect",
            snapshot_id=snapshot_id,
            artifact_id=artifact_id,
            run_id=run_id,
        )

    def _affect(
        self,
        run: AnalysisRun,
        rows: list[Any],
        *,
        persist_annotations: bool = True,
    ) -> dict[str, Any]:
        monthly: dict[str, list[dict[str, float]]] = defaultdict(list)
        messages_with_signal = 0
        for message, revision in rows:
            tokens = TOKEN.findall(revision.text.casefold())
            denominator = max(len(tokens), 1)
            joined = " ".join(tokens)
            counts = {
                name: sum(token in terms for token in tokens)
                + sum(phrase in joined for phrase in terms if " " in phrase)
                for name, terms in LEXICONS.items()
            }
            signal = {
                "valence": (counts["positive"] - counts["negative"]) / denominator,
                "arousal": counts["arousal"] / denominator,
                "dominance": (counts["dominant"] - counts["hedge"]) / denominator,
                **{
                    name: counts[name] / denominator
                    for name in ("anger", "fear", "sadness", "joy", "frustration")
                },
            }
            messages_with_signal += int(any(value != 0 for value in signal.values()))
            monthly[message.resolved_timestamp.strftime("%Y-%m")].append(signal)
            if persist_annotations:
                annotation = Annotation(
                    id=new_id(),
                    snapshot_id=run.snapshot_id,
                    run_id=run.id,
                    object_type="message",
                    object_id=message.id,
                    kind="affect_signal",
                    value={
                        **signal,
                        "observation_type": "linguistic_affect_signal",
                        "denominator_tokens": len(tokens),
                        "lexicon_version": "transparent-russian-affect-v0.1.0",
                    },
                    evidence=[
                        {
                            "object_type": "message",
                            "object_id": message.id,
                            "revision_id": revision.id,
                            "start_codepoint": 0,
                            "end_codepoint": len(revision.text),
                            "exact_text_hash": revision.text_hash,
                        }
                    ],
                    status="provisional",
                    raw_confidence=None,
                    calibrated_confidence=None,
                    alternatives=[],
                    provenance={
                        "corpus_snapshot_id": run.snapshot_id,
                        "pipeline_version": ANALYSIS_VERSION,
                        "model_provider": "deterministic",
                        "model": "transparent-russian-affect-lexicon",
                        "analysis_run_id": run.id,
                        "created_at": datetime.now(UTC).isoformat(),
                    },
                )
                self.session.add(annotation)
                self.session.flush()
                self.session.add(
                    DerivationEdge(
                        id=new_id(),
                        source_type="message_revision",
                        source_id=revision.id,
                        target_type="annotation",
                        target_id=annotation.id,
                        relation="DERIVES_LINGUISTIC_AFFECT_SIGNAL",
                        run_id=run.id,
                    )
                )
        dimensions = [
            "valence",
            "arousal",
            "dominance",
            "anger",
            "fear",
            "sadness",
            "joy",
            "frustration",
        ]
        trajectory = [
            {
                "month": month,
                "messages": len(signals),
                **{
                    dimension: sum(item[dimension] for item in signals) / len(signals)
                    for dimension in dimensions
                },
            }
            for month, signals in sorted(monthly.items())
        ]
        return {
            "status": "available",
            "method": "transparent_lexicon_rates",
            "unit": "message",
            "messages": len(rows),
            "messages_with_nonzero_signal": messages_with_signal,
            "dimensions": dimensions,
            "monthly_trajectory": trajectory,
            "interpretation": "linguistic_affect_signal_not_internal_emotion",
        }

    @staticmethod
    def _prepare_information(rows: list[Any]) -> dict[str, Any]:
        eligible = [
            (message, revision) for message, revision in rows if message.sender_id and revision.text
        ]
        participants = sorted({message.sender_id for message, _revision in eligible})
        if len(eligible) < 30 or len(participants) < 3:
            return {
                "status": "unavailable",
                "reason": "requires_30_messages_and_3_participants",
                "eligible_messages": len(eligible),
                "participants": len(participants),
            }
        try:
            matrix = TfidfVectorizer(
                token_pattern=r"(?u)\b[а-яёa-z][а-яёa-z]+\b", min_df=2
            ).fit_transform([revision.text for _message, revision in eligible])
        except ValueError:
            return {
                "status": "unavailable",
                "reason": "insufficient_semantic_vocabulary",
                "eligible_messages": len(eligible),
                "participants": len(participants),
            }
        state_count = min(4, max(2, round(math.sqrt(len(eligible) / 10))))
        labels = KMeans(n_clusters=state_count, random_state=42, n_init=10).fit_predict(matrix)
        bins = sorted(
            {
                f"{message.resolved_timestamp.isocalendar().year}-W"
                f"{message.resolved_timestamp.isocalendar().week:02d}"
                for message, _revision in eligible
            }
        )
        values: dict[tuple[str, str], list[int]] = defaultdict(list)
        for (message, _revision), state in zip(eligible, labels, strict=True):
            iso = message.resolved_timestamp.isocalendar()
            values[(message.sender_id, f"{iso.year}-W{iso.week:02d}")].append(int(state))
        streams = {
            participant: [
                Counter(values[(participant, week)]).most_common(1)[0][0]
                if values[(participant, week)]
                else None
                for week in bins
            ]
            for participant in participants
        }
        triples_by_pair: dict[tuple[str, str], list[tuple[int, int, int]]] = {}
        members: list[HypothesisMember] = []
        for source in participants:
            for target in participants:
                if source == target:
                    continue
                triples = [
                    (streams[target][index + 1], streams[source][index], streams[target][index])
                    for index in range(len(bins) - 1)
                    if streams[target][index + 1] is not None
                    and streams[source][index] is not None
                    and streams[target][index] is not None
                ]
                triples_by_pair[(source, target)] = triples
                member_id = hashlib.sha256(f"te\0{source}\0{target}".encode()).hexdigest()
                members.append(
                    HypothesisMember(
                        id=member_id,
                        label=f"{source} → {target}",
                        metadata={
                            "source_id": source,
                            "target_id": target,
                            "complete_transitions": len(triples),
                            "eligibility_status": (
                                "eligible"
                                if len(triples) >= TE_MIN_COMPLETE_TRANSITIONS
                                else "unavailable"
                            ),
                            "eligibility_reason": (
                                None
                                if len(triples) >= TE_MIN_COMPLETE_TRANSITIONS
                                else "fewer_than_20_complete_transitions"
                            ),
                        },
                    )
                )

        representation_payload = {
            "representation": "weekly_dominant_tfidf_kmeans_state@1",
            "eligible_revision_ids": sorted(revision.id for _message, revision in eligible),
            "participants": participants,
            "bins": bins,
            "state_count": state_count,
            "tfidf": {
                "token_pattern": r"(?u)\b[а-яёa-z][а-яёa-z]+\b",
                "min_df": 2,
            },
            "kmeans": {"random_state": 42, "n_init": 10},
            "streams": streams,
        }
        state_assignment_hash = hashlib.sha256(
            json.dumps(
                representation_payload,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        family = make_hypothesis_family(
            family_key="semantic-transfer-entropy@1",
            population={
                **representation_payload,
                "state_assignment_hash": state_assignment_hash,
                "minimum_complete_transitions": TE_MIN_COMPLETE_TRANSITIONS,
                "member_seed_derivation": "sha256(family_id,member_id,base_seed)-first-64-bits",
            },
            test_universe=members,
            selection_rule=(
                "all ordered participant pairs in the frozen weekly state representation; pairs "
                "below the predeclared complete-transition guard remain planned unavailable members"
            ),
            statistic="plugin conditional mutual information I(Y[t+1]; X[t] | Y[t]) in bits",
            direction="greater_or_equal_one_sided",
            estimand=(
                "predictive information from source weekly state to target next weekly state "
                "conditional on target current state"
            ),
            null_sampler_version=TE_NULL_VERSION,
            correction=correction_spec("holm"),
        )
        return {
            "status": "available",
            "eligible_messages": len(eligible),
            "participants": participants,
            "state_count": state_count,
            "bins": bins,
            "streams": streams,
            "triples_by_pair": triples_by_pair,
            "hypothesis_family": family,
        }

    @staticmethod
    def _member_seed_schedule(family: HypothesisFamily) -> dict[str, int]:
        base_seed = family.monte_carlo.seed_schedule[0]
        return {
            member.id: int(
                hashlib.sha256(f"{family.id}:{member.id}:{base_seed}".encode()).hexdigest()[:16],
                16,
            )
            for member in family.test_universe
        }

    @staticmethod
    def _information(
        preparation: dict[str, Any],
        member_seed_schedule: dict[str, int],
    ) -> dict[str, Any]:
        if preparation["status"] != "available":
            return dict(preparation)

        participants: list[str] = preparation["participants"]
        bins: list[str] = preparation["bins"]
        streams: dict[str, list[int | None]] = preparation["streams"]
        triples_by_pair: dict[tuple[str, str], list[tuple[int, int, int]]] = preparation[
            "triples_by_pair"
        ]
        family: HypothesisFamily = preparation["hypothesis_family"]
        family_payload = family.model_dump(mode="json")
        estimates_by_member: dict[str, dict[str, Any]] = {}
        raw_p_by_member: dict[str, float | None] = {}
        if family.monte_carlo.execution_draws is None:
            reason = family.monte_carlo.precision_reason or "monte_carlo_plan_unavailable"
            for member in family.test_universe:
                estimates_by_member[member.id] = {
                    **member.metadata,
                    "family_member_id": member.id,
                    "status": "unavailable",
                    "reason": reason,
                    "attempted_null_draws": 0,
                    "valid_null_draws": 0,
                }
                raw_p_by_member[member.id] = None
        else:
            for member in family.test_universe:
                source = member.metadata["source_id"]
                target = member.metadata["target_id"]
                triples = triples_by_pair[(source, target)]
                if len(triples) < TE_MIN_COMPLETE_TRANSITIONS:
                    estimates_by_member[member.id] = {
                        **member.metadata,
                        "family_member_id": member.id,
                        "status": "unavailable",
                        "reason": "fewer_than_20_complete_transitions",
                        "attempted_null_draws": 0,
                        "valid_null_draws": 0,
                    }
                    raw_p_by_member[member.id] = None
                    continue
                observed = ExperimentalDynamicsService._conditional_mutual_information(triples)
                source_values = [item[1] for item in triples]
                null = []
                rng = random.Random(member_seed_schedule[member.id])
                for _index in range(family.monte_carlo.execution_draws):
                    shift = rng.randrange(1, len(source_values))
                    shifted = source_values[shift:] + source_values[:shift]
                    null.append(
                        ExperimentalDynamicsService._conditional_mutual_information(
                            [
                                (item[0], shifted[index], item[2])
                                for index, item in enumerate(triples)
                            ]
                        )
                    )
                raw_p = (sum(value >= observed for value in null) + 1) / (len(null) + 1)
                raw_p_by_member[member.id] = raw_p
                estimates_by_member[member.id] = {
                    **member.metadata,
                    "family_member_id": member.id,
                    "status": "available",
                    "transfer_entropy_bits": observed,
                    "null_mean": sum(null) / len(null),
                    "one_sided_p": raw_p,
                    "attempted_null_draws": len(null),
                    "valid_null_draws": len(null),
                    "random_seed": member_seed_schedule[member.id],
                }
        corrections, correction_status = adjust_family_p_values(raw_p_by_member, family)
        estimates = [
            {**estimates_by_member[member.id], **corrections[member.id]}
            for member in family.test_universe
        ]
        estimates.sort(
            key=lambda item: (
                item["source_id"],
                item["target_id"],
            )
        )
        pid = ExperimentalDynamicsService._pid(participants, streams, bins)
        available_count = sum(item["status"] == "available" for item in estimates)
        return {
            "status": "available" if available_count else "unavailable",
            "reason": (
                None
                if available_count
                else "no_family_member_has_20_complete_transitions"
            ),
            "representation": "weekly_dominant_tfidf_kmeans_state",
            "state_count": preparation["state_count"],
            "estimator": "discrete_plugin_conditional_mutual_information",
            "bias_warning": "finite_sample_bias_and_discretization_sensitivity",
            "permutation_null": TE_NULL_VERSION,
            "hypothesis_family": family_payload,
            "family_size": len(family.test_universe),
            "correction_status": correction_status,
            "minimum_attainable_p": (
                1 / (family.monte_carlo.execution_draws + 1)
                if family.monte_carlo.execution_draws
                else None
            ),
            "member_seed_schedule": member_seed_schedule,
            "available_tests": available_count,
            "transfer_entropy": estimates,
            "partial_information": pid,
            "causal_status": "predictive_association",
        }

    @staticmethod
    def _conditional_mutual_information(triples: list[tuple[int, int, int]]) -> float:
        y = [(item[0], item[2]) for item in triples]
        x = [(item[1], item[2]) for item in triples]
        z = [item[2] for item in triples]
        xyz = triples
        return max(
            0.0,
            ExperimentalDynamicsService._entropy(y)
            + ExperimentalDynamicsService._entropy(x)
            - ExperimentalDynamicsService._entropy(z)
            - ExperimentalDynamicsService._entropy(xyz),
        )

    @staticmethod
    def _entropy(values: list[Any]) -> float:
        counts = Counter(values)
        total = len(values)
        return -sum((count / total) * math.log2(count / total) for count in counts.values())

    @staticmethod
    def _mutual_information(left: list[Any], right: list[Any]) -> float:
        return max(
            0.0,
            ExperimentalDynamicsService._entropy(left)
            + ExperimentalDynamicsService._entropy(right)
            - ExperimentalDynamicsService._entropy(list(zip(left, right, strict=True))),
        )

    @staticmethod
    def _pid(
        participants: list[str], streams: dict[str, list[int | None]], bins: list[str]
    ) -> list[dict[str, Any]]:
        output = []
        for target in participants[:5]:
            sources = [item for item in participants[:5] if item != target]
            for left, right in itertools.combinations(sources, 2):
                values = [
                    (
                        streams[left][index],
                        streams[right][index],
                        streams[target][index + 1],
                    )
                    for index in range(len(bins) - 1)
                    if streams[left][index] is not None
                    and streams[right][index] is not None
                    and streams[target][index + 1] is not None
                ]
                if len(values) < 30:
                    continue
                left_values = [item[0] for item in values]
                right_values = [item[1] for item in values]
                target_values = [item[2] for item in values]
                left_information = ExperimentalDynamicsService._mutual_information(
                    left_values, target_values
                )
                right_information = ExperimentalDynamicsService._mutual_information(
                    right_values, target_values
                )
                joint_information = ExperimentalDynamicsService._mutual_information(
                    list(zip(left_values, right_values, strict=True)), target_values
                )
                redundancy = min(left_information, right_information)
                unique_left = max(0, left_information - redundancy)
                unique_right = max(0, right_information - redundancy)
                synergy = max(0, joint_information - redundancy - unique_left - unique_right)
                output.append(
                    {
                        "left_source_id": left,
                        "right_source_id": right,
                        "target_id": target,
                        "transitions": len(values),
                        "redundancy_bits": redundancy,
                        "unique_left_bits": unique_left,
                        "unique_right_bits": unique_right,
                        "synergy_bits": synergy,
                        "estimator": "imin_plugin_experimental",
                    }
                )
        return output
