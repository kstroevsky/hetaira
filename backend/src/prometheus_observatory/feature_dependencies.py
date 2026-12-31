from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .availability import KNOWN, NOT_APPLICABLE, UNKNOWN, utc
from .models import (
    AnalysisRun,
    FeatureSetManifest,
    Message,
    MessageFeature,
    SnapshotMessageRevision,
    new_id,
)
from .payload_storage import ImmutablePayloadStorage


class FeatureRequirement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feature_type: str
    feature_set_id: str | None = None
    feature_run_id: str | None = None
    producer: str | None = None
    model_revision: str | None = None
    producer_hash: str | None = None
    configuration_hash: str | None = None
    prediction_time: datetime | None = None


class FeatureResolution(BaseModel):
    status: Literal["resolved", "unavailable"]
    reason: str | None = None
    manifest_id: str | None = None
    snapshot_id: str | None = None
    feature_type: str | None = None
    content_hash: str | None = None
    producer: str | None = None
    model_revision: str | None = None
    producer_hash: str | None = None
    producer_run_ids: list[str] = Field(default_factory=list)
    configuration_hash: str | None = None
    membership_hash: str | None = None
    coverage_count: int = 0
    missing_count: int = 0
    dimensions: int | None = None
    dtype: str | None = None
    normalization: str | None = None
    truncation: dict = Field(default_factory=dict)
    language_routing: dict = Field(default_factory=dict)
    fit_population: dict = Field(default_factory=dict)
    max_input_available_at: datetime | None = None
    input_availability_status: str | None = None
    max_fit_available_at: datetime | None = None
    fit_availability_status: str | None = None
    available_at: datetime | None = None
    availability_status: str | None = None
    support_start_at: datetime | None = None
    support_end_at: datetime | None = None
    computed_at: datetime | None = None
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
        if len(dimensions) != 1:
            raise ValueError("feature set contains incompatible dimensions")
        storage = ImmutablePayloadStorage(self.session)
        for feature in features:
            storage.validate_feature(feature)
        availability = self._availability_summary(features)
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
        prior_identities = list(
            self.session.scalars(
                select(FeatureSetManifest).where(
                    FeatureSetManifest.snapshot_id == snapshot_id,
                    FeatureSetManifest.feature_type == feature_type,
                    FeatureSetManifest.producer_hash == producer_hash,
                )
            )
        )
        if any(
            manifest.producer != producer
            or manifest.model_revision != model_revision
            or manifest.configuration_hash != configuration_hash
            for manifest in prior_identities
        ):
            raise ValueError(
                "producer hash cannot be reused across producer, model revision, or configuration"
            )
        if availability["fit_availability_status"] != NOT_APPLICABLE and not fit_population:
            raise ValueError("learned feature set requires an explicit fit_population identity")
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
                    storage.feature_storage_fingerprint(feature_by_revision[revision_id])
                    for revision_id in revision_ids
                ],
                "language_routing": language_routing or {},
                "fit_population": fit_population or {},
                "availability": availability,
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
            max_input_available_at=availability["max_input_available_at"],
            input_availability_status=availability["input_availability_status"],
            max_fit_available_at=availability["max_fit_available_at"],
            fit_availability_status=availability["fit_availability_status"],
            available_at=availability["available_at"],
            availability_status=availability["availability_status"],
            support_start_at=availability["support_start_at"],
            support_end_at=availability["support_end_at"],
            computed_at=availability["computed_at"],
            availability_provenance=availability["availability_provenance"],
            content_hash=content_hash,
        )
        self.session.add(manifest)
        self.session.flush()
        return manifest

    def resolve(
        self,
        snapshot_id: str,
        requirement: FeatureRequirement,
        *,
        required_revision_ids: list[str] | None = None,
    ) -> FeatureResolution:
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
        if requirement.feature_run_id:
            candidates = [
                manifest
                for manifest in candidates
                if requirement.feature_run_id in manifest.producer_run_ids
            ]
        if not candidates:
            return FeatureResolution(status="unavailable", reason="requested_feature_set_not_found")
        incomplete = [
            manifest
            for manifest in candidates
            if not self._producer_runs_completed(manifest.producer_run_ids)
        ]
        candidates = [manifest for manifest in candidates if manifest not in incomplete]
        if not candidates:
            return FeatureResolution(
                status="unavailable",
                reason="feature_set_producer_run_not_completed",
                candidate_manifest_ids=[manifest.id for manifest in incomplete],
            )
        if len(candidates) > 1:
            return FeatureResolution(
                status="unavailable",
                reason="feature_requirement_resolves_ambiguously",
                candidate_manifest_ids=[manifest.id for manifest in candidates],
            )
        manifest = candidates[0]
        if requirement.prediction_time is not None:
            prediction_time = utc(requirement.prediction_time)
            if required_revision_ids is not None:
                reason, availability = self._as_of_feature_summary(
                    manifest,
                    required_revision_ids,
                    prediction_time,
                )
                if reason is not None:
                    return self._resolution(
                        manifest,
                        status="unavailable",
                        reason=reason,
                        availability=availability,
                    )
                return self._resolution(
                    manifest,
                    status="resolved",
                    availability=availability,
                )
            else:
                reason = self._predictive_availability_reason(
                    input_status=manifest.input_availability_status,
                    input_available_at=manifest.max_input_available_at,
                    fit_status=manifest.fit_availability_status,
                    fit_available_at=manifest.max_fit_available_at,
                    availability_status=manifest.availability_status,
                    available_at=manifest.available_at,
                    support_start_at=manifest.support_start_at,
                    support_end_at=manifest.support_end_at,
                    prediction_time=prediction_time,
                )
                if reason is not None:
                    return self._resolution(
                        manifest,
                        status="unavailable",
                        reason=reason,
                    )
        return self._resolution(manifest, status="resolved")

    def _producer_runs_completed(self, run_ids: list[str]) -> bool:
        if not run_ids:
            return False
        runs = list(
            self.session.scalars(select(AnalysisRun).where(AnalysisRun.id.in_(run_ids)))
        )
        return len(runs) == len(set(run_ids)) and all(run.status == "completed" for run in runs)

    def _as_of_feature_summary(
        self,
        manifest: FeatureSetManifest,
        required_revision_ids: list[str],
        prediction_time: datetime | None,
    ) -> tuple[str | None, dict[str, object] | None]:
        if prediction_time is None:
            return "prediction_time_is_required_for_as_of_feature_resolution", None
        required = set(required_revision_ids)
        if not required:
            return None, None
        if not required.issubset(set(manifest.revision_ids)):
            return "feature_set_missing_required_as_of_revisions", None
        features = list(
            self.session.scalars(
                select(MessageFeature).where(
                    MessageFeature.snapshot_id == manifest.snapshot_id,
                    MessageFeature.feature_type == manifest.feature_type,
                    MessageFeature.producer_hash == manifest.producer_hash,
                    MessageFeature.revision_id.in_(required),
                    MessageFeature.run_id.in_(manifest.producer_run_ids),
                )
            )
        )
        by_revision = {feature.revision_id: feature for feature in features}
        if set(by_revision) != required:
            return "feature_set_missing_required_as_of_revisions", None
        availability = self._availability_summary(features)
        for feature in features:
            reason = self._predictive_availability_reason(
                input_status=feature.input_availability_status,
                input_available_at=feature.input_available_at,
                fit_status=feature.fit_availability_status,
                fit_available_at=feature.fit_available_at,
                availability_status=feature.availability_status,
                available_at=feature.available_at,
                support_start_at=feature.support_start_at,
                support_end_at=feature.support_end_at,
                prediction_time=prediction_time,
            )
            if reason is not None:
                return reason, availability
        return None, availability

    @staticmethod
    def _predictive_availability_reason(
        *,
        input_status: str | None,
        input_available_at: datetime | None,
        fit_status: str | None,
        fit_available_at: datetime | None,
        availability_status: str | None,
        available_at: datetime | None,
        support_start_at: datetime | None,
        support_end_at: datetime | None,
        prediction_time: datetime | None,
    ) -> str | None:
        """Validate every provenance clock needed for a forward-time feature claim.

        ``computed_at`` is deliberately absent: a feature may be recomputed today as a valid
        replay of historical inputs. What matters is when its source evidence and fitted state
        were available, and which event-time support the fitted state consumed.
        """
        if prediction_time is None:
            return "prediction_time_is_required_for_as_of_feature_resolution"
        prediction_at = utc(prediction_time)
        if prediction_at is None:
            return "prediction_time_is_required_for_as_of_feature_resolution"

        input_at = utc(input_available_at)
        if input_status != KNOWN or input_at is None:
            return "feature_availability_unknown_at_prediction_time"
        if input_at > prediction_at:
            return "feature_available_after_prediction_time"

        if fit_status == NOT_APPLICABLE:
            if fit_available_at is not None:
                return "feature_fit_availability_inconsistent"
        elif fit_status != KNOWN:
            return "feature_fit_availability_unknown_at_prediction_time"
        else:
            fit_at = utc(fit_available_at)
            if fit_at is None:
                return "feature_fit_availability_unknown_at_prediction_time"
            if fit_at > prediction_at:
                return "feature_fit_available_after_prediction_time"

        support_start = utc(support_start_at)
        support_end = utc(support_end_at)
        if support_start is None or support_end is None or support_start > support_end:
            return "feature_fit_support_unknown_at_prediction_time"
        if support_end > prediction_at:
            return "feature_fit_support_after_prediction_time"

        feature_available = utc(available_at)
        if availability_status != KNOWN or feature_available is None:
            return "feature_availability_unknown_at_prediction_time"
        if feature_available > prediction_at:
            return "feature_available_after_prediction_time"
        return None

    @staticmethod
    def _resolution(
        manifest: FeatureSetManifest,
        *,
        status: Literal["resolved", "unavailable"],
        reason: str | None = None,
        availability: dict[str, object] | None = None,
    ) -> FeatureResolution:
        available = availability or {}
        return FeatureResolution(
            status=status,
            reason=reason,
            manifest_id=manifest.id,
            snapshot_id=manifest.snapshot_id,
            feature_type=manifest.feature_type,
            content_hash=manifest.content_hash,
            producer=manifest.producer,
            model_revision=manifest.model_revision,
            producer_hash=manifest.producer_hash,
            producer_run_ids=list(manifest.producer_run_ids),
            configuration_hash=manifest.configuration_hash,
            membership_hash=manifest.membership_hash,
            coverage_count=manifest.coverage_count,
            missing_count=manifest.missing_count,
            dimensions=manifest.dimensions,
            dtype=manifest.dtype,
            normalization=manifest.normalization,
            truncation=dict(manifest.truncation),
            language_routing=dict(manifest.language_routing),
            fit_population=dict(manifest.fit_population),
            max_input_available_at=available.get(
                "max_input_available_at", manifest.max_input_available_at
            ),
            input_availability_status=available.get(
                "input_availability_status", manifest.input_availability_status
            ),
            max_fit_available_at=available.get(
                "max_fit_available_at", manifest.max_fit_available_at
            ),
            fit_availability_status=available.get(
                "fit_availability_status", manifest.fit_availability_status
            ),
            available_at=available.get("available_at", manifest.available_at),
            availability_status=available.get(
                "availability_status", manifest.availability_status
            ),
            support_start_at=available.get("support_start_at", manifest.support_start_at),
            support_end_at=available.get("support_end_at", manifest.support_end_at),
            computed_at=available.get("computed_at", manifest.computed_at),
            candidate_manifest_ids=[manifest.id],
        )

    @staticmethod
    def _availability_summary(features: list[MessageFeature]) -> dict[str, object]:
        input_statuses = Counter(
            feature.input_availability_status or UNKNOWN for feature in features
        )
        fit_statuses = Counter(feature.fit_availability_status or UNKNOWN for feature in features)
        availability_statuses = Counter(
            feature.availability_status or UNKNOWN for feature in features
        )

        input_values = [utc(feature.input_available_at) for feature in features]
        input_known = all(
            feature.input_availability_status == KNOWN and value is not None
            for feature, value in zip(features, input_values, strict=True)
        )
        fit_values = [utc(feature.fit_available_at) for feature in features]
        if all(feature.fit_availability_status == NOT_APPLICABLE for feature in features):
            fit_status = NOT_APPLICABLE
            max_fit_available_at = None
        elif all(
            feature.fit_availability_status == KNOWN and value is not None
            for feature, value in zip(features, fit_values, strict=True)
        ):
            fit_status = KNOWN
            max_fit_available_at = max(value for value in fit_values if value is not None)
        else:
            fit_status = UNKNOWN
            max_fit_available_at = None

        available_values = [utc(feature.available_at) for feature in features]
        all_available = all(
            feature.availability_status == KNOWN and value is not None
            for feature, value in zip(features, available_values, strict=True)
        )
        support_starts = [utc(feature.support_start_at) for feature in features]
        support_ends = [utc(feature.support_end_at) for feature in features]
        support_complete = all(value is not None for value in [*support_starts, *support_ends])
        computed_values = [utc(feature.computed_at or feature.created_at) for feature in features]

        max_input_available_at = (
            max(value for value in input_values if value is not None) if input_known else None
        )
        available_at = (
            max(value for value in available_values if value is not None) if all_available else None
        )
        support_start_at = (
            min(value for value in support_starts if value is not None)
            if support_complete
            else None
        )
        support_end_at = (
            max(value for value in support_ends if value is not None) if support_complete else None
        )
        computed_at = max(value for value in computed_values if value is not None)

        def iso(value: datetime | None) -> str | None:
            return value.isoformat() if value else None

        return {
            "max_input_available_at": max_input_available_at,
            "input_availability_status": KNOWN if input_known else UNKNOWN,
            "max_fit_available_at": max_fit_available_at,
            "fit_availability_status": fit_status,
            "available_at": available_at,
            "availability_status": KNOWN if all_available else UNKNOWN,
            "support_start_at": support_start_at,
            "support_end_at": support_end_at,
            "computed_at": computed_at,
            "availability_provenance": {
                "input_status_counts": dict(sorted(input_statuses.items())),
                "fit_status_counts": dict(sorted(fit_statuses.items())),
                "availability_status_counts": dict(sorted(availability_statuses.items())),
                "latest_known_input_available_at": iso(
                    max((value for value in input_values if value is not None), default=None)
                ),
                "latest_known_fit_available_at": iso(
                    max((value for value in fit_values if value is not None), default=None)
                ),
                "latest_known_available_at": iso(
                    max((value for value in available_values if value is not None), default=None)
                ),
                "support_complete": support_complete,
            },
        }

    @staticmethod
    def _hash(value: object) -> str:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=FeatureDependencyRegistry._json_default,
        ).encode()
        return hashlib.sha256(encoded).hexdigest()

    @staticmethod
    def _json_default(value: object) -> str:
        if isinstance(value, datetime):
            normalized = utc(value)
            if normalized is None:
                raise TypeError("datetime normalization unexpectedly returned None")
            return normalized.isoformat()
        raise TypeError(f"unsupported feature-manifest hash value: {type(value).__name__}")
