from __future__ import annotations

import hashlib
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .models import (
    AnalysisRun,
    FeatureSetManifest,
    Message,
    MessageFeature,
    SnapshotMessageRevision,
    new_id,
)


class FeatureRequirement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feature_type: str
    feature_set_id: str | None = None
    producer: str | None = None
    model_revision: str | None = None
    producer_hash: str | None = None
    configuration_hash: str | None = None


class FeatureResolution(BaseModel):
    status: Literal["resolved", "unavailable"]
    reason: str | None = None
    manifest_id: str | None = None
    content_hash: str | None = None
    producer: str | None = None
    model_revision: str | None = None
    coverage_count: int = 0
    missing_count: int = 0
    dimensions: int | None = None
    candidate_manifest_ids: list[str] = Field(default_factory=list)


class FeatureDependencyRegistry:
    def __init__(self, session: Session) -> None:
        self.session = session

    def commit_feature_set(
        self,
        *,
        snapshot_id: str,
        run_id: str,
        feature_type: str,
        producer: str,
        model_revision: str | None,
        producer_hash: str,
        configuration: dict,
        normalization: str,
        dtype: str = "float64",
        language_routing: dict | None = None,
        fit_population: dict | None = None,
    ) -> FeatureSetManifest:
        run = self.session.get(AnalysisRun, run_id)
        if run is None or run.snapshot_id != snapshot_id:
            raise ValueError("feature run must exist and belong to the selected snapshot")
        features = list(
            self.session.scalars(
                select(MessageFeature)
                .join(AnalysisRun, AnalysisRun.id == MessageFeature.run_id)
                .where(
                    MessageFeature.snapshot_id == snapshot_id,
                    MessageFeature.feature_type == feature_type,
                    MessageFeature.producer_hash == producer_hash,
                    or_(AnalysisRun.status == "completed", AnalysisRun.id == run_id),
                )
            )
        )
        if not features:
            raise ValueError("cannot commit an empty feature set")
        dimensions = {feature.dimensions for feature in features}
        invalid_vector = any(
            len(feature.values) != feature.dimensions for feature in features
        )
        if len(dimensions) != 1 or invalid_vector:
            raise ValueError("feature set contains incompatible dimensions")
        eligible_revisions = list(
            self.session.scalars(
                select(SnapshotMessageRevision.revision_id)
                .join(Message, Message.id == SnapshotMessageRevision.message_id)
                .where(SnapshotMessageRevision.snapshot_id == snapshot_id)
                .order_by(Message.resolved_timestamp, Message.id)
            )
        )
        eligible = set(eligible_revisions)
        feature_by_revision = {feature.revision_id: feature for feature in features}
        if len(feature_by_revision) != len(features):
            raise ValueError("feature set contains duplicate revision rows")
        if not set(feature_by_revision).issubset(eligible):
            raise ValueError("feature set contains a revision outside the selected snapshot")
        revision_ids = [
            revision_id
            for revision_id in eligible_revisions
            if revision_id in feature_by_revision
        ]
        missing_revision_ids = [
            revision_id
            for revision_id in eligible_revisions
            if revision_id not in feature_by_revision
        ]
        configuration_hash = self._hash(configuration)
        producer_run_ids = sorted({feature.run_id for feature in features})
        membership_hash = self._hash(revision_ids)
        content_hash = self._hash(
            {
                "snapshot_id": snapshot_id,
                "feature_type": feature_type,
                "producer": producer,
                "model_revision": model_revision,
                "producer_hash": producer_hash,
                "producer_run_ids": producer_run_ids,
                "configuration_hash": configuration_hash,
                "revision_ids": revision_ids,
                "missing_revision_ids": missing_revision_ids,
                "dimensions": next(iter(dimensions)),
                "dtype": dtype,
                "normalization": normalization,
                "truncated_revision_ids": sorted(
                    feature.revision_id for feature in features if feature.truncated
                ),
                "value_hashes": [
                    self._hash(feature_by_revision[revision_id].values)
                    for revision_id in revision_ids
                ],
                "language_routing": language_routing or {},
                "fit_population": fit_population or {},
            }
        )
        existing = self.session.scalar(
            select(FeatureSetManifest).where(FeatureSetManifest.content_hash == content_hash)
        )
        if existing is not None:
            return existing
        manifest = FeatureSetManifest(
            id=new_id(),
            snapshot_id=snapshot_id,
            run_id=run_id,
            feature_type=feature_type,
            producer=producer,
            model_revision=model_revision,
            producer_hash=producer_hash,
            producer_run_ids=producer_run_ids,
            configuration_hash=configuration_hash,
            status="completed",
            revision_ids=revision_ids,
            missing_revision_ids=missing_revision_ids,
            membership_hash=membership_hash,
            coverage_count=len(revision_ids),
            missing_count=len(missing_revision_ids),
            dimensions=next(iter(dimensions)),
            dtype=dtype,
            normalization=normalization,
            truncation={
                "truncated_revision_ids": sorted(
                    feature.revision_id for feature in features if feature.truncated
                )
            },
            language_routing=language_routing or {},
            fit_population=fit_population or {},
            content_hash=content_hash,
        )
        self.session.add(manifest)
        self.session.flush()
        return manifest

    def resolve(self, snapshot_id: str, requirement: FeatureRequirement) -> FeatureResolution:
        statement = select(FeatureSetManifest).where(
            FeatureSetManifest.snapshot_id == snapshot_id,
            FeatureSetManifest.feature_type == requirement.feature_type,
            FeatureSetManifest.status == "completed",
        )
        if requirement.feature_set_id:
            statement = statement.where(FeatureSetManifest.id == requirement.feature_set_id)
        if requirement.producer:
            statement = statement.where(FeatureSetManifest.producer == requirement.producer)
        if requirement.model_revision:
            statement = statement.where(
                FeatureSetManifest.model_revision == requirement.model_revision
            )
        if requirement.producer_hash:
            statement = statement.where(
                FeatureSetManifest.producer_hash == requirement.producer_hash
            )
        if requirement.configuration_hash:
            statement = statement.where(
                FeatureSetManifest.configuration_hash == requirement.configuration_hash
            )
        candidates = list(
            self.session.scalars(
                statement.order_by(FeatureSetManifest.created_at, FeatureSetManifest.id)
            )
        )
        if not candidates:
            return FeatureResolution(status="unavailable", reason="requested_feature_set_not_found")
        if len(candidates) > 1:
            return FeatureResolution(
                status="unavailable",
                reason="feature_requirement_resolves_ambiguously",
                candidate_manifest_ids=[manifest.id for manifest in candidates],
            )
        manifest = candidates[0]
        return FeatureResolution(
            status="resolved",
            manifest_id=manifest.id,
            content_hash=manifest.content_hash,
            producer=manifest.producer,
            model_revision=manifest.model_revision,
            coverage_count=manifest.coverage_count,
            missing_count=manifest.missing_count,
            dimensions=manifest.dimensions,
            candidate_manifest_ids=[manifest.id],
        )
    @staticmethod
    def _hash(value: object) -> str:
        encoded = json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
        return hashlib.sha256(encoded).hexdigest()
