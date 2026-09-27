from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from datetime import UTC, datetime
from typing import Any

import numpy as np
from sklearn.decomposition import NMF, LatentDirichletAllocation
from sklearn.feature_extraction.text import CountVectorizer, TfidfVectorizer
from sklearn.metrics import adjusted_rand_score, pairwise_distances
from sqlalchemy import select
from sqlalchemy.orm import Session

from .analysis_resources import AnalysisResourceService
from .availability import AsOfSnapshot, SnapshotAvailability, snapshot_as_of, snapshot_availability
from .feature_dependencies import FeatureDependencyRegistry, FeatureRequirement, FeatureResolution
from .fit_eligibility import (
    LAB_01_RECOVERY_REASON,
    computational_guard,
    eligibility_check,
    optimization_diagnostics,
    recovery_gated_fit_eligibility,
)
from .hypothesis_families import discovery_only_family
from .models import (
    AnalysisRun,
    AnalysisTask,
    AnalyticalArtifact,
    Corpus,
    CorpusSnapshot,
    DependencyFingerprint,
    DerivationEdge,
    FeatureSetManifest,
    Message,
    MessageFeature,
    MessageRevision,
    SnapshotMessageRevision,
    new_id,
)
from .payload_storage import ImmutablePayloadStorage

ANALYSIS_VERSION = "semantic-state-dynamics@0.6.0"
STATE_FEATURES = (
    "message_count",
    "question_rate",
    "reply_rate",
    "participant_entropy",
    "mean_length",
)


class SemanticStateService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def build(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        feature_requirement: FeatureRequirement | None = None,
        prediction_time: datetime | None = None,
    ) -> AnalyticalArtifact:
        corpus = self.session.get(Corpus, corpus_id)
        if corpus is None:
            raise LookupError("corpus not found")
        snapshot = (
            self.session.get(CorpusSnapshot, snapshot_id)
            if snapshot_id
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
        resource_preflight = AnalysisResourceService(self.session).require_allowed(
            snapshot, "semantic-state-dynamics"
        )
        source_availability = snapshot_availability(self.session, snapshot.id)
        as_of = (
            snapshot_as_of(self.session, snapshot.id, prediction_time)
            if prediction_time
            else None
        )
        rows = (
            as_of.rows
            if as_of is not None
            else list(
                self.session.execute(
                    select(Message, MessageRevision)
                    .join(
                        SnapshotMessageRevision,
                        SnapshotMessageRevision.message_id == Message.id,
                    )
                    .join(
                        MessageRevision,
                        MessageRevision.id == SnapshotMessageRevision.revision_id,
                    )
                    .where(
                        SnapshotMessageRevision.snapshot_id == snapshot.id,
                        MessageRevision.text != "",
                    )
                    .order_by(Message.resolved_timestamp, Message.id)
                )
            )
        )
        rows = [(message, revision) for message, revision in rows if revision.text != ""]
        temporal_scope = self._temporal_scope(rows, as_of, source_availability)
        effective_requirement = (
            feature_requirement.model_copy(update={"prediction_time": prediction_time})
            if feature_requirement is not None and prediction_time is not None
            else feature_requirement
        )
        resolution = (
            FeatureDependencyRegistry(self.session).resolve(
                snapshot.id,
                effective_requirement,
                required_revision_ids=(
                    [revision.id for _message, revision in rows]
                    if prediction_time is not None
                    else None
                ),
            )
            if effective_requirement
            else None
        )
        dependency_specification = (
            {
                "representation": "sentence_embedding",
                "requirement": effective_requirement.model_dump(mode="json"),
                "resolution": resolution.model_dump(mode="json"),
            }
            if effective_requirement
            else {"representation": "tfidf_context", "version": "sklearn-tfidf-v1"}
        )
        family_population = {
            "revision_ids": [revision.id for _message, revision in rows],
            "temporal_scope": temporal_scope,
            "feature_dependency": dependency_specification,
        }
        semantic_term_family = discovery_only_family(
            family_key="semantic-change-term-inference@1",
            population={
                **family_population,
                "descriptive_selector": "top_50_average_pairwise_cosine_distance",
                "split": "first_half_vs_second_half",
            },
            selection_rule=(
                "no inferential semantic-term hypotheses are predeclared; displayed terms are "
                "selected after ranking observed context-distance effects"
            ),
            blocked_by=(
                "outcome_dependent_term_ranking_requires_registered_evaluation_family_or_"
                "selection_aware_null"
            ),
        )
        change_point_family = discovery_only_family(
            family_key="change-point-inference@1",
            population={
                **family_population,
                "series": ["message_activity", "topic_prevalence"],
                "candidate_methods": ["binary_segmentation_sse", "cusum_max_deviation"],
                "candidate_rule": "maximize_score_over_admissible_split_positions",
            },
            selection_rule=(
                "no inferential change-point hypotheses are predeclared; candidate locations are "
                "selected by maximizing each statistic over the observed series"
            ),
            blocked_by="search_aware_no_change_null_not_implemented_until_LAB-04",
        )
        fingerprint = hashlib.sha256(
            json.dumps(
                {
                    "snapshot_id": snapshot.id,
                    "snapshot_manifest_hash": snapshot.manifest_hash,
                    "analysis_version": ANALYSIS_VERSION,
                    "feature_dependency": dependency_specification,
                    "temporal_scope": temporal_scope,
                    "semantic_term_hypothesis_family_id": semantic_term_family.id,
                    "change_point_hypothesis_family_id": change_point_family.id,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        existing = self.session.scalar(
            select(AnalyticalArtifact).where(AnalyticalArtifact.fingerprint == fingerprint)
        )
        if existing:
            return existing
        temporal_scope = {
            **temporal_scope,
            "computed_at": datetime.now(UTC).isoformat(),
        }
        run = AnalysisRun(
            id=new_id(),
            snapshot_id=snapshot.id,
            run_type="semantic-state-dynamics",
            status="running",
            progress=0,
            started_at=datetime.now(UTC),
            configuration={
                "analysis_version": ANALYSIS_VERSION,
                "fingerprint": fingerprint,
                "feature_dependency": dependency_specification,
                "temporal_scope": temporal_scope,
                "semantic_term_hypothesis_family": semantic_term_family.model_dump(mode="json"),
                "change_point_hypothesis_family": change_point_family.model_dump(mode="json"),
                "resource_preflight": resource_preflight,
            },
        )
        task = AnalysisTask(
            id=new_id(),
            run_id=run.id,
            task_key="semantic_state_models",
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
        dependency_fingerprint = (
            resolution.content_hash
            if resolution and resolution.status == "resolved"
            else hashlib.sha256(
                json.dumps(
                    dependency_specification, sort_keys=True, separators=(",", ":")
                ).encode()
            ).hexdigest()
        )
        self.session.add(
            DependencyFingerprint(
                id=new_id(),
                task_id=task.id,
                dependency_type=(
                    "feature_set_manifest"
                    if effective_requirement
                    else "representation_specification"
                ),
                dependency_key=(
                    resolution.manifest_id
                    if resolution and resolution.manifest_id
                    else dependency_specification["representation"]
                ),
                fingerprint=dependency_fingerprint,
            )
        )
        documents = [revision.text for _message, revision in rows]
        months = [message.resolved_timestamp.strftime("%Y-%m") for message, _revision in rows]
        topic = self._topic_challengers(documents, months)
        topic["temporal_scope"] = self._fit_scope(temporal_scope)
        task.progress = 0.35
        task.checkpoint = {"stage": "topic_challengers", "documents": len(documents)}
        self.session.flush()
        semantic_change = self._semantic_change(snapshot.id, rows, documents, resolution)
        semantic_change["temporal_scope"] = self._fit_scope(temporal_scope)
        semantic_change["hypothesis_family"] = semantic_term_family.model_dump(mode="json")
        semantic_change["inference_status"] = "unavailable"
        semantic_change["inference_reason"] = (
            "outcome_dependent_term_ranking_requires_registered_evaluation_family_or_"
            "selection_aware_null"
        )
        semantic_change["descriptive_only"] = True
        task.progress = 0.6
        temporal = self._temporal_observations(rows)
        change_points = {
            "temporal_scope": {
                **self._fit_scope(temporal_scope),
                "predictive_use": "RETROSPECTIVE_DETECTION_WITHIN_DECLARED_SUPPORT",
            },
            "message_activity": self._change_points(
                [item["message_count"] for item in temporal],
                [item["month"] for item in temporal],
            ),
            "topic_prevalence": {
                method: [
                    {
                        "topic_id": item["topic_id"],
                        "candidates": self._change_points(
                            [point["share"] for point in item["trajectory"]],
                            [point["month"] for point in item["trajectory"]],
                        ),
                    }
                    for item in model.get("topics", [])
                ]
                for method, model in topic["models"].items()
                if model.get("status") == "available"
            },
            "hypothesis_family": change_point_family.model_dump(mode="json"),
            "inference_status": "unavailable",
            "inference_reason": "search_aware_no_change_null_not_implemented_until_LAB-04",
            "descriptive_only": True,
        }
        task.progress = 0.8
        state_model = (
            self._filtered_state_model(temporal, temporal_scope)
            if prediction_time is not None
            else self._state_model(temporal, temporal_scope)
        )
        payload = {
            "schema": "hetaira.semantic-state-dynamics.v1",
            "analysis_version": ANALYSIS_VERSION,
            "corpus_id": corpus.id,
            "snapshot_id": snapshot.id,
            "temporal_scope": temporal_scope,
            "resolved_dependencies": dependency_specification,
            "semantic_change": semantic_change,
            "topic_challengers": topic,
            "change_points": change_points,
            "conversation_states": state_model,
            "epistemic_status": "descriptive_provisional",
            "guardrail": (
                "Themes, change points, semantic shifts, and latent states are competing "
                "analytical representations that require human interpretation and validation."
            ),
            "generated_at": datetime.now(UTC).isoformat(),
        }
        encoded = json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
        artifact = AnalyticalArtifact(
            id=new_id(),
            corpus_id=corpus.id,
            snapshot_id=snapshot.id,
            run_id=run.id,
            artifact_type="semantic-state-dynamics",
            analysis_version=ANALYSIS_VERSION,
            fingerprint=fingerprint,
            content_hash=hashlib.sha256(encoded).hexdigest(),
            payload=payload,
        )
        self.session.add(artifact)
        self.session.flush()
        self.session.add_all(
            DerivationEdge(
                id=new_id(),
                source_type="message_revision",
                source_id=revision.id,
                target_type="analytical_artifact",
                target_id=artifact.id,
                relation="USES_CONTEXT_DOCUMENT",
                run_id=run.id,
            )
            for _message, revision in rows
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
        artifact_id: str | None = None,
        run_id: str | None = None,
    ) -> AnalyticalArtifact | None:
        statement = select(AnalyticalArtifact).where(
            AnalyticalArtifact.corpus_id == corpus_id,
            AnalyticalArtifact.artifact_type == "semantic-state-dynamics",
        )
        if artifact_id:
            statement = statement.where(AnalyticalArtifact.id == artifact_id)
        if run_id:
            statement = statement.where(AnalyticalArtifact.run_id == run_id)
        return self.session.scalar(statement.order_by(AnalyticalArtifact.created_at.desc()))

    @staticmethod
    def _temporal_scope(
        rows: list[tuple[Message, MessageRevision]],
        as_of: AsOfSnapshot | None,
        source_availability: SnapshotAvailability,
    ) -> dict[str, Any]:
        if as_of is not None:
            max_input = (
                as_of.max_input_available_at.isoformat()
                if as_of.max_input_available_at
                else None
            )
            return {
                "mode": "PREDICTIVE_AS_OF",
                "prediction_time": as_of.prediction_time.isoformat(),
                "input_availability_status": "KNOWN",
                "max_input_available_at": max_input,
                "fit_availability_status": "KNOWN",
                "max_fit_available_at": max_input,
                "availability_status": "KNOWN",
                "available_at": max_input,
                "support_start_at": (
                    as_of.support_start_at.isoformat() if as_of.support_start_at else None
                ),
                "support_end_at": (
                    as_of.support_end_at.isoformat() if as_of.support_end_at else None
                ),
                "message_count": len(rows),
                "revision_ids": [revision.id for _message, revision in rows],
                "unknown_revision_ids": [],
                "predictive_eligible": True,
                "historical_revision_policy": "LATEST_KNOWN_REVISION_AVAILABLE_BY_PREDICTION_TIME",
                "unknown_revision_policy": "BLOCK_FORWARD_TIME_CLAIM",
            }
        input_status = source_availability.input_availability_status
        max_input = (
            source_availability.max_input_available_at.isoformat()
            if source_availability.max_input_available_at
            else None
        )
        return {
            "mode": "RETROSPECTIVE_SNAPSHOT",
            "prediction_time": None,
            "input_availability_status": input_status,
            "max_input_available_at": max_input,
            "fit_availability_status": input_status,
            "max_fit_available_at": max_input,
            "availability_status": input_status,
            "available_at": max_input,
            "retrospective_observed_by": (
                source_availability.retrospective_observed_by.isoformat()
                if source_availability.retrospective_observed_by
                else None
            ),
            "support_start_at": (
                source_availability.support_start_at.isoformat()
                if source_availability.support_start_at
                else None
            ),
            "support_end_at": (
                source_availability.support_end_at.isoformat()
                if source_availability.support_end_at
                else None
            ),
            "message_count": len(rows),
            "revision_ids": [revision.id for _message, revision in rows],
            "unknown_revision_ids": source_availability.unknown_revision_ids,
            "predictive_eligible": False,
            "historical_revision_policy": "SNAPSHOT_SELECTED_REVISION",
            "unknown_revision_policy": "ALLOWED_ONLY_FOR_BOUNDED_RETROSPECTIVE_ANALYSIS",
        }

    @staticmethod
    def _fit_scope(temporal_scope: dict[str, Any]) -> dict[str, Any]:
        predictive = temporal_scope["mode"] == "PREDICTIVE_AS_OF"
        return {
            "mode": "FIT_ON_AS_OF_HISTORY" if predictive else "FIT_ON_FULL_SNAPSHOT",
            "input_availability_status": temporal_scope["input_availability_status"],
            "fit_availability_status": temporal_scope["fit_availability_status"],
            "availability_status": temporal_scope["availability_status"],
            "support_start_at": temporal_scope["support_start_at"],
            "support_end_at": temporal_scope["support_end_at"],
            "max_input_available_at": temporal_scope["max_input_available_at"],
            "max_fit_available_at": temporal_scope["max_fit_available_at"],
            "available_at": temporal_scope["available_at"],
            "computed_at": temporal_scope["computed_at"],
            "prediction_time": temporal_scope["prediction_time"],
            "predictive_eligible": predictive,
            "predictive_use": (
                "VALID_ONLY_AT_DECLARED_PREDICTION_TIME"
                if predictive
                else "NOT_VALID_FOR_FORWARD_TIME_INPUTS"
            ),
        }

    @staticmethod
    def _topic_challengers(documents: list[str], months: list[str]) -> dict[str, Any]:
        if len(documents) < 6:
            unavailable = {"status": "unavailable", "reason": "fewer_than_6_documents"}
            return {"models": {"nmf": unavailable, "lda": unavailable}, "agreement": None}
        count = CountVectorizer(token_pattern=r"(?u)\b[а-яёa-z][а-яёa-z]+\b", min_df=2)
        try:
            count_matrix = count.fit_transform(documents)
        except ValueError:
            unavailable = {"status": "unavailable", "reason": "insufficient_vocabulary"}
            return {"models": {"nmf": unavailable, "lda": unavailable}, "agreement": None}
        if count_matrix.shape[1] < 2:
            unavailable = {"status": "unavailable", "reason": "insufficient_feature_variance"}
            return {"models": {"nmf": unavailable, "lda": unavailable}, "agreement": None}
        k = min(5, max(2, round(math.sqrt(len(documents) / 2))), count_matrix.shape[1])
        tfidf = TfidfVectorizer(vocabulary=count.vocabulary_).fit_transform(documents)
        nmf = NMF(n_components=k, init="nndsvda", random_state=42, max_iter=400).fit(tfidf)
        lda = LatentDirichletAllocation(
            n_components=k, random_state=42, learning_method="batch"
        ).fit(count_matrix)
        nmf_weights = nmf.transform(tfidf)
        lda_weights = lda.transform(count_matrix)
        names = count.get_feature_names_out()
        unique_months = sorted(set(months))

        def describe(method: str, components: np.ndarray, weights: np.ndarray) -> dict[str, Any]:
            labels = weights.argmax(axis=1)
            topics = []
            for topic_id in range(k):
                top = components[topic_id].argsort()[::-1][:8]
                topics.append(
                    {
                        "topic_id": topic_id,
                        "terms": [str(names[index]) for index in top],
                        "trajectory": [
                            {
                                "month": month,
                                "documents": int(
                                    sum(
                                        (labels[index] == topic_id and months[index] == month)
                                        for index in range(len(labels))
                                    )
                                ),
                                "share": float(
                                    sum(
                                        (labels[index] == topic_id and months[index] == month)
                                        for index in range(len(labels))
                                    )
                                    / max(1, months.count(month))
                                ),
                            }
                            for month in unique_months
                        ],
                    }
                )
            return {
                "status": "available",
                "method": method,
                "topic_count": k,
                "topics": topics,
                "assignments": labels.tolist(),
            }

        nmf_payload = describe("tfidf_nmf", nmf.components_, nmf_weights)
        lda_payload = describe("count_lda", lda.components_, lda_weights)
        agreement = float(
            adjusted_rand_score(nmf_payload["assignments"], lda_payload["assignments"])
        )
        return {
            "models": {"nmf": nmf_payload, "lda": lda_payload},
            "agreement": {
                "adjusted_rand_index": agreement,
                "interpretation": "method_disagreement_is_uncertainty",
            },
        }

    def _semantic_change(
        self,
        snapshot_id: str,
        rows: list[Any],
        documents: list[str],
        feature_resolution: FeatureResolution | None,
    ) -> dict[str, Any]:
        if feature_resolution is not None and feature_resolution.status == "unavailable":
            return {
                "status": "unavailable",
                "reason": feature_resolution.reason,
                "representation": "requested_sentence_embedding",
                "terms": [],
            }
        if len(rows) < 6:
            return {"status": "unavailable", "reason": "fewer_than_6_contexts", "terms": []}
        if feature_resolution is None:
            matrix = (
                TfidfVectorizer(token_pattern=r"(?u)\b[а-яёa-z][а-яёa-z]+\b", min_df=2)
                .fit_transform(documents)
                .toarray()
            )
            vectors = {
                message.id: matrix[index].tolist()
                for index, (message, _revision) in enumerate(rows)
            }
            representation = "tfidf_context_fallback"
        else:
            manifest = self.session.get(FeatureSetManifest, feature_resolution.manifest_id)
            if manifest is None or manifest.status != "completed":
                return {
                    "status": "unavailable",
                    "reason": "resolved_feature_set_is_not_completed",
                    "representation": "requested_sentence_embedding",
                    "terms": [],
                }
            features = list(
                self.session.scalars(
                    select(MessageFeature).where(
                        MessageFeature.snapshot_id == snapshot_id,
                        MessageFeature.feature_type == manifest.feature_type,
                        MessageFeature.producer_hash == manifest.producer_hash,
                        MessageFeature.revision_id.in_(manifest.revision_ids),
                        MessageFeature.run_id.in_(manifest.producer_run_ids),
                    )
                )
            )
            if len(features) != manifest.coverage_count:
                return {
                    "status": "unavailable",
                    "reason": "feature_set_membership_incomplete",
                    "representation": "requested_sentence_embedding",
                    "feature_set_id": manifest.id,
                    "terms": [],
                }
            vectors_by_revision = ImmutablePayloadStorage(self.session).read_feature_vectors(
                features
            )
            vectors = {
                item.message_id: vectors_by_revision[item.revision_id]
                for item in features
            }
            representation = "pinned_contextual_embeddings"
        midpoint = len(rows) // 2
        early_ids = {row[0].id for row in rows[:midpoint]}
        term_docs: dict[str, list[str]] = defaultdict(list)
        for (message, _revision), text in zip(rows, documents, strict=True):
            for term in set(re.findall(r"(?iu)\b[а-яёa-z][а-яёa-z]+\b", text.casefold())):
                term_docs[term].append(message.id)
        output = []
        for term, ids in term_docs.items():
            early = [vectors[item] for item in ids if item in early_ids and item in vectors]
            late = [vectors[item] for item in ids if item not in early_ids and item in vectors]
            if len(early) < 2 or len(late) < 2:
                continue
            left, right = np.asarray(early), np.asarray(late)
            output.append(
                {
                    "term": term,
                    "early_occurrences": len(early),
                    "late_occurrences": len(late),
                    "average_pairwise_cosine_distance": float(
                        pairwise_distances(left, right, metric="cosine").mean()
                    ),
                    "mean_embedding_distance": float(
                        np.linalg.norm(left.mean(axis=0) - right.mean(axis=0))
                    ),
                }
            )
        output.sort(key=lambda item: item["average_pairwise_cosine_distance"], reverse=True)
        return {
            "status": "available",
            "representation": representation,
            "feature_set_id": (
                feature_resolution.manifest_id if feature_resolution is not None else None
            ),
            "split": {"early_documents": midpoint, "late_documents": len(rows) - midpoint},
            "terms": output[:50],
        }

    @staticmethod
    def _temporal_observations(rows: list[Any]) -> list[dict[str, Any]]:
        grouped: dict[str, list[Any]] = defaultdict(list)
        for message, revision in rows:
            grouped[message.resolved_timestamp.strftime("%Y-%m")].append((message, revision))
        output = []
        for month, items in sorted(grouped.items()):
            senders = Counter(
                message.sender_id for message, _revision in items if message.sender_id
            )
            total = sum(senders.values())
            shares = [count / total for count in senders.values()] if total else []
            output.append(
                {
                    "month": month,
                    "message_count": len(items),
                    "question_rate": sum("?" in revision.text for _message, revision in items)
                    / len(items),
                    "reply_rate": sum(
                        message.reply_to_external_id is not None for message, _revision in items
                    )
                    / len(items),
                    "participant_entropy": -sum(
                        share * math.log2(share) for share in shares if share
                    ),
                    "mean_length": sum(len(revision.text) for _message, revision in items)
                    / len(items),
                }
            )
        return output

    @staticmethod
    def _change_points(values: list[float], labels: list[str]) -> list[dict[str, Any]]:
        if len(values) < 6:
            return []
        array = np.asarray(values, dtype=float)
        total_sse = float(((array - array.mean()) ** 2).sum())
        scores = []
        for split in range(2, len(array) - 1):
            within = float(
                ((array[:split] - array[:split].mean()) ** 2).sum()
                + ((array[split:] - array[split:].mean()) ** 2).sum()
            )
            scores.append((total_sse - within, split))
        binary_score, binary_split = max(scores)
        centered = array - array.mean()
        cusum = np.cumsum(centered)
        cusum_split = int(np.argmax(np.abs(cusum[:-1]))) + 1
        return [
            {
                "method": "binary_segmentation_sse",
                "month": labels[binary_split],
                "score": binary_score,
            },
            {
                "method": "cusum_max_deviation",
                "month": labels[cusum_split],
                "score": float(abs(cusum[cusum_split - 1])),
            },
        ]

    @classmethod
    def _state_model(
        cls,
        observations: list[dict[str, Any]],
        temporal_scope: dict[str, Any],
    ) -> dict[str, Any]:
        fitted = cls._fit_state_parameters(observations)
        fit_eligibility = cls._state_fit_eligibility(observations, fitted)
        if fitted is None:
            return {
                "status": "unavailable",
                "reason": "fewer_than_6_time_points",
                "inference_mode": "FULL_SERIES_VITERBI_SMOOTHING",
                "predictive_eligible": False,
                "fit_eligibility": fit_eligibility,
                "scientific_state_estimates": {
                    "status": "unavailable",
                    "reason": LAB_01_RECOVERY_REASON,
                },
                "temporal_scope": cls._fit_scope(temporal_scope),
            }
        labels = fitted["labels"]
        means = fitted["means"]
        variances = fitted["variances"]
        transitions = fitted["transitions"]
        return {
            "status": "available",
            "method": "two_state_diagonal_gaussian_hmm_hard_em_diagnostic",
            "inference_mode": "FULL_SERIES_VITERBI_SMOOTHING",
            "predictive_eligible": False,
            "features": fitted["keys"],
            "states_are_unlabeled": True,
            "sequence": [
                {"month": item["month"], "state": f"state_{int(state)}"}
                for item, state in zip(observations, labels, strict=True)
            ],
            "transition_matrix": transitions.tolist(),
            "state_means_standardized": means.tolist(),
            "state_variances_standardized": variances.tolist(),
            "fit_eligibility": fit_eligibility,
            "scientific_state_estimates": {
                "status": "unavailable",
                "reason": LAB_01_RECOVERY_REASON,
            },
            "temporal_scope": cls._fit_scope(temporal_scope),
        }

    @classmethod
    def _filtered_state_model(
        cls,
        observations: list[dict[str, Any]],
        temporal_scope: dict[str, Any],
    ) -> dict[str, Any]:
        fitted = cls._fit_state_parameters(observations)
        fit_eligibility = cls._state_fit_eligibility(observations, fitted)
        if fitted is None:
            return {
                "status": "unavailable",
                "reason": "fewer_than_6_time_points",
                "inference_mode": "FORWARD_FILTER_AT_PREDICTION_TIME",
                "predictive_eligible": True,
                "fit_eligibility": fit_eligibility,
                "scientific_state_estimates": {
                    "status": "unavailable",
                    "reason": LAB_01_RECOVERY_REASON,
                },
                "temporal_scope": cls._fit_scope(temporal_scope),
            }
        means = fitted["means"]
        variances = fitted["variances"]
        transitions = fitted["transitions"]
        log_emit = fitted["log_emit"]
        log_alpha = np.full((len(observations), 2), -np.inf)
        log_alpha[0] = math.log(0.5) + log_emit[0]
        log_alpha[0] -= cls._logsumexp(log_alpha[0])
        log_transitions = np.log(transitions)
        for index in range(1, len(observations)):
            for state in range(2):
                log_alpha[index, state] = (
                    cls._logsumexp(log_alpha[index - 1] + log_transitions[:, state])
                    + log_emit[index, state]
                )
            log_alpha[index] -= cls._logsumexp(log_alpha[index])
        probabilities = np.exp(log_alpha[-1])
        state = int(np.argmax(probabilities))
        return {
            "status": "available",
            "method": "two_state_diagonal_gaussian_hmm_hard_em_forward_filter_diagnostic",
            "inference_mode": "FORWARD_FILTER_AT_PREDICTION_TIME",
            "predictive_eligible": True,
            "features": fitted["keys"],
            "states_are_unlabeled": True,
            "sequence": [
                {
                    "month": observations[-1]["month"],
                    "state": f"state_{state}",
                }
            ],
            "as_of_state": {
                "month": observations[-1]["month"],
                "state": f"state_{state}",
                "probabilities": {
                    "state_0": float(probabilities[0]),
                    "state_1": float(probabilities[1]),
                },
            },
            "transition_matrix": transitions.tolist(),
            "state_means_standardized": means.tolist(),
            "state_variances_standardized": variances.tolist(),
            "fit_eligibility": fit_eligibility,
            "scientific_state_estimates": {
                "status": "unavailable",
                "reason": LAB_01_RECOVERY_REASON,
            },
            "temporal_scope": cls._fit_scope(temporal_scope),
        }

    @classmethod
    def _fit_state_parameters(
        cls, observations: list[dict[str, Any]]
    ) -> dict[str, Any] | None:
        if len(observations) < 6:
            return None
        keys = list(STATE_FEATURES)
        matrix = np.asarray([[item[key] for key in keys] for item in observations], dtype=float)
        scale = matrix.std(axis=0)
        scale[scale == 0] = 1
        values = (matrix - matrix.mean(axis=0)) / scale
        labels = (values[:, 0] > np.median(values[:, 0])).astype(int)
        converged = False
        iteration_count = 0
        for iteration in range(8):
            iteration_count = iteration + 1
            means, variances, transitions, log_emit = cls._state_parameters(values, labels)
            dp = np.zeros_like(log_emit)
            back = np.zeros_like(log_emit, dtype=int)
            dp[0] = math.log(0.5) + log_emit[0]
            for index in range(1, len(values)):
                for state in range(2):
                    candidates = dp[index - 1] + np.log(transitions[:, state])
                    back[index, state] = int(np.argmax(candidates))
                    dp[index, state] = candidates[back[index, state]] + log_emit[index, state]
            updated = np.zeros(len(values), dtype=int)
            updated[-1] = int(np.argmax(dp[-1]))
            for index in range(len(values) - 2, -1, -1):
                updated[index] = back[index + 1, updated[index + 1]]
            if np.array_equal(updated, labels):
                converged = True
                break
            labels = updated
        means, variances, transitions, log_emit = cls._state_parameters(values, labels)
        return {
            "keys": keys,
            "values": values,
            "labels": labels,
            "means": means,
            "variances": variances,
            "transitions": transitions,
            "log_emit": log_emit,
            "converged": converged,
            "iterations": iteration_count,
        }

    @classmethod
    def _state_fit_eligibility(
        cls,
        observations: list[dict[str, Any]],
        fitted: dict[str, Any] | None,
    ) -> dict[str, Any]:
        keys = list(STATE_FEATURES)
        matrix = (
            np.asarray([[item[key] for key in keys] for item in observations], dtype=float)
            if observations
            else np.empty((0, len(keys)), dtype=float)
        )
        guard_passed = len(observations) >= 6
        guard = computational_guard(
            "hmm_minimum_time_points",
            passed=guard_passed,
            requirements={"time_points_minimum": 6},
            observed={"time_points": len(observations)},
            reason=None if guard_passed else "fewer_than_6_time_points",
        )
        variation_checks = [
            eligibility_check(
                f"feature_variation:{name}",
                bool(len(observations) > 1 and np.ptp(matrix[:, index]) > 1e-12),
                observed=(
                    float(np.ptp(matrix[:, index])) if len(observations) > 1 else 0.0
                ),
                requirement="nonzero_observed_range",
                reason=(
                    None
                    if len(observations) > 1 and np.ptp(matrix[:, index]) > 1e-12
                    else "feature_has_no_observed_variation"
                ),
            )
            for index, name in enumerate(keys)
        ]
        parameter_count = 4 * len(keys) + 2
        effective_information: dict[str, Any] = {
            "time_points": len(observations),
            "feature_count": len(keys),
            "observed_transition_opportunities": max(len(observations) - 1, 0),
        }
        if fitted is None:
            return recovery_gated_fit_eligibility(
                computational_guard_payload=guard,
                parameter_count=parameter_count,
                parameter_count_basis=(
                    "two_states_times_diagonal_gaussian_means_and_variances_plus_"
                    "two_free_transition_probabilities; equal_initial_distribution_fixed"
                ),
                effective_information=effective_information,
                variation_checks=variation_checks,
                identifiability_checks=[
                    eligibility_check(
                        "state_occupancy_and_transition_support",
                        None,
                        reason="fit_not_attempted_below_legacy_computational_guard",
                    )
                ],
                optimization=optimization_diagnostics(
                    "hard_em_viterbi_reassignment",
                    attempted=False,
                    converged=None,
                    status="not_attempted",
                    message="fewer_than_6_time_points",
                ),
                fit_available=False,
                unavailable_reason="fewer_than_6_time_points",
            )

        labels = fitted["labels"]
        occupancy = {
            f"state_{state}": int(np.count_nonzero(labels == state)) for state in range(2)
        }
        transition_counts = np.zeros((2, 2), dtype=int)
        for left, right in zip(labels[:-1], labels[1:], strict=True):
            transition_counts[int(left), int(right)] += 1
        outgoing_transition_counts = transition_counts.sum(axis=1)
        centered = matrix - matrix.mean(axis=0, keepdims=True)
        feature_rank = int(np.linalg.matrix_rank(centered)) if centered.size else 0
        effective_information.update(
            {
                "state_occupancy": occupancy,
                "observed_transition_counts": transition_counts.tolist(),
            }
        )
        identifiability_checks = [
            eligibility_check(
                "both_states_occupied",
                all(count > 0 for count in occupancy.values()),
                observed=occupancy,
                requirement="positive_occupancy_for_each_state",
                reason=(
                    None
                    if all(count > 0 for count in occupancy.values())
                    else "one_or_more_states_have_zero_occupancy"
                ),
            ),
            eligibility_check(
                "observed_feature_rank",
                feature_rank == len(keys),
                observed=feature_rank,
                requirement=len(keys),
                reason=(
                    None
                    if feature_rank == len(keys)
                    else "observed_feature_rank_below_feature_count"
                ),
            ),
            eligibility_check(
                "outgoing_transition_support",
                all(
                    outgoing_transition_counts[state] > 0
                    for state in range(2)
                    if occupancy[f"state_{state}"] > 0
                ),
                observed=outgoing_transition_counts.tolist(),
                requirement="at_least_one_observed_outgoing_transition_per_occupied_state",
                reason=(
                    None
                    if all(
                        outgoing_transition_counts[state] > 0
                        for state in range(2)
                        if occupancy[f"state_{state}"] > 0
                    )
                    else "transition_row_supported_only_by_pseudocounts"
                ),
            ),
            eligibility_check(
                "state_label_identity",
                None,
                observed="unlabeled_exchangeable_states",
                requirement="label_alignment_for_cross_run_state_identity",
                reason="latent_state_labels_are_exchangeable",
            ),
        ]
        return recovery_gated_fit_eligibility(
            computational_guard_payload=guard,
            parameter_count=parameter_count,
            parameter_count_basis=(
                "two_states_times_diagonal_gaussian_means_and_variances_plus_"
                "two_free_transition_probabilities; equal_initial_distribution_fixed"
            ),
            effective_information=effective_information,
            variation_checks=variation_checks,
            identifiability_checks=identifiability_checks,
            optimization=optimization_diagnostics(
                "hard_em_viterbi_reassignment",
                attempted=True,
                converged=bool(fitted["converged"]),
                status="converged" if fitted["converged"] else "iteration_limit_reached",
                message=(
                    "label_sequence_stabilized"
                    if fitted["converged"]
                    else "hard_em_iteration_limit_reached"
                ),
                iterations=int(fitted["iterations"]),
            ),
            fit_available=bool(fitted["converged"]),
            unavailable_reason=(
                None if fitted["converged"] else "hard_em_iteration_limit_reached"
            ),
        )

    @staticmethod
    def _state_parameters(
        values: np.ndarray,
        labels: np.ndarray,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        means = np.asarray(
            [
                values[labels == state].mean(axis=0)
                if np.any(labels == state)
                else values.mean(axis=0)
                for state in range(2)
            ]
        )
        variances = np.asarray(
            [
                values[labels == state].var(axis=0) + 0.1
                if np.any(labels == state)
                else np.ones(values.shape[1])
                for state in range(2)
            ]
        )
        transitions = np.ones((2, 2))
        for left, right in zip(labels[:-1], labels[1:], strict=True):
            transitions[left, right] += 1
        transitions /= transitions.sum(axis=1, keepdims=True)
        log_emit = np.asarray(
            [
                [
                    -0.5
                    * float(
                        (
                            np.log(2 * np.pi * variances[state])
                            + ((row - means[state]) ** 2) / variances[state]
                        ).sum()
                    )
                    for state in range(2)
                ]
                for row in values
            ]
        )
        return means, variances, transitions, log_emit

    @staticmethod
    def _logsumexp(values: np.ndarray) -> float:
        maximum = float(np.max(values))
        return maximum + math.log(float(np.exp(values - maximum).sum()))
