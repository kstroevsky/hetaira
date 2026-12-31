from __future__ import annotations

import hashlib
import io
import json
import math
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .annotation_workbench import AnnotationWorkbenchService
from .models import (
    AnnotationSet,
    AnnotationUnit,
    CorpusSnapshot,
    Message,
    PopulationManifest,
)
from .object_store import ContentAddressedStore
from .populations import PopulationManifestService, PopulationMember
from .specification_families import CHALLENGE, DEVELOPMENT, FROZEN_EVALUATION
from .split_policies import split_policy_lineage

ACTIVE_LEARNING_SELECTOR = "reference_active_learning"
FROZEN_TEST_SELECTOR = "reference_frozen_test"
DOMAIN_HOLDOUT_SELECTOR = "reference_domain_holdout"
REFERENCE_ACQUISITION_VERSION = "reference-acquisition-v1"
REFERENCE_SIGNAL_VERSION = "reference-acquisition-signals-v1"
SUPPORTED_SIGNALS = (
    "lexical_encoder_disagreement",
    "discourse_disagreement",
    "nli_argument_disagreement",
    "rarity",
    "uncertainty",
)
ACTIVE_LEARNING_ROLES = {DEVELOPMENT, CHALLENGE}
ACTIVE_LEARNING_SPLITS = {"train", "development"}


class ReferenceAcquisitionService:
    def __init__(self, session: Session, store: ContentAddressedStore) -> None:
        self.session = session
        self.store = store
        self.population_service = PopulationManifestService(session, store)

    def create_active_learning_queue(
        self,
        annotation_set_id: str,
        *,
        manifest_role: str,
        target_size: int,
        seed: str,
        signals: list[dict[str, Any]],
        signal_provenance: dict[str, str],
    ) -> PopulationManifest:
        source = self._annotation_set(annotation_set_id)
        domain_holdout = self.session.scalar(
            select(PopulationManifest)
            .join(CorpusSnapshot, CorpusSnapshot.id == PopulationManifest.snapshot_id)
            .where(
                CorpusSnapshot.corpus_id == source.corpus_id,
                PopulationManifest.selector == DOMAIN_HOLDOUT_SELECTOR,
            )
        )
        if domain_holdout is not None:
            raise ValueError(
                "active learning cannot use a corpus reserved as a whole-corpus domain holdout"
            )
        frozen_split_lineage = split_policy_lineage(self.session, source)
        if manifest_role not in ACTIVE_LEARNING_ROLES:
            raise ValueError(
                "active learning is restricted to DEVELOPMENT or explicit CHALLENGE manifests"
            )
        if target_size <= 0:
            raise ValueError("active-learning target_size must be positive")
        if not seed.strip():
            raise ValueError("active-learning seed must be non-empty")
        if not signals:
            raise ValueError("active-learning acquisition requires candidate signals")

        units = self._unit_rows(source.id)
        units_by_id = {unit.id: (unit, message) for unit, message in units}
        normalized: list[dict[str, Any]] = []
        seen_units: set[str] = set()
        used_signals: set[str] = set()
        for candidate in signals:
            unit_id = str(candidate.get("unit_id", "")).strip()
            if not unit_id:
                raise ValueError("each acquisition signal record requires unit_id")
            if unit_id in seen_units:
                raise ValueError("active-learning signal unit_id values must be unique")
            seen_units.add(unit_id)
            row = units_by_id.get(unit_id)
            if row is None:
                raise ValueError("active-learning signal references a unit outside the source set")
            unit, _message = row
            if unit.split == "test":
                raise ValueError(
                    "active learning cannot target reserved frozen evaluation/test units"
                )
            if unit.split not in ACTIVE_LEARNING_SPLITS:
                raise ValueError(
                    "active learning requires source units assigned to train or development"
                )

            components: dict[str, float] = {}
            for name in SUPPORTED_SIGNALS:
                raw_value = candidate.get(name)
                if raw_value is None:
                    continue
                value = float(raw_value)
                if not math.isfinite(value) or not 0.0 <= value <= 1.0:
                    raise ValueError(
                        f"active-learning signal {name} must be finite and between 0 and 1"
                    )
                components[name] = value
                used_signals.add(name)
            if not components:
                raise ValueError(
                    "each active-learning candidate requires at least one supported signal"
                )
            normalized.append(
                {
                    "unit_id": unit_id,
                    "message_id": unit.object_id,
                    "revision_id": unit.revision_id,
                    "signals": dict(sorted(components.items())),
                    "selection_score": sum(components.values()) / len(components),
                    "tie_break": hashlib.sha256(
                        f"{seed}:{unit_id}".encode()
                    ).hexdigest(),
                }
            )

        missing_provenance = sorted(
            signal
            for signal in used_signals
            if not str(signal_provenance.get(signal, "")).strip()
        )
        if missing_provenance:
            raise ValueError(
                "active-learning signals require producer provenance for: "
                + ", ".join(missing_provenance)
            )
        if target_size > len(normalized):
            raise ValueError(
                "active-learning target_size exceeds the eligible scored candidate count"
            )

        ranked = sorted(
            normalized,
            key=lambda candidate: (
                -candidate["selection_score"],
                candidate["tie_break"],
                candidate["unit_id"],
            ),
        )
        signal_bytes = self._jsonl(sorted(normalized, key=lambda item: item["unit_id"]))
        signal_object_hash = self.store.put_stream(io.BytesIO(signal_bytes)).sha256
        selected = ranked[:target_size]
        members = [
            self._member(*units_by_id[candidate["unit_id"]]) for candidate in selected
        ]
        selector_metadata = {
            "artifact_kind": "reference_acquisition_queue",
            "manifest_role": manifest_role,
            "selection_mode": "ACTIVE_LEARNING",
            "source_annotation_set_id": source.id,
            "source_annotation_set_manifest_hash": source.manifest_hash,
            **frozen_split_lineage,
            "eligible_splits": sorted(ACTIVE_LEARNING_SPLITS),
            "reserved_splits": ["test"],
            "signal_schema_version": REFERENCE_SIGNAL_VERSION,
            "signal_object_hash": signal_object_hash,
            "signal_names": sorted(used_signals),
            "signal_provenance": {
                signal: signal_provenance[signal] for signal in sorted(used_signals)
            },
            "ranking_policy": "mean_available_normalized_signal_desc_then_seeded_sha256",
            "seed": seed,
            "candidate_count": len(normalized),
            "requested_size": target_size,
            "annotator_payload_policy": "signal_blind",
            "disagreement_policy": "retain_components_no_forced_consensus",
        }
        return self.population_service.commit(
            snapshot_id=source.snapshot_id,
            selector=ACTIVE_LEARNING_SELECTOR,
            selector_version=REFERENCE_ACQUISITION_VERSION,
            members=members,
            exclusions=[],
            resolved_dependency_runs={"source_annotation": source.analysis_run_id},
            selector_metadata=selector_metadata,
        )

    def create_frozen_test_manifest(self, annotation_set_id: str) -> PopulationManifest:
        source = self._annotation_set(annotation_set_id)
        frozen_split_lineage = split_policy_lineage(self.session, source)
        test_rows = [
            (unit, message)
            for unit, message in self._unit_rows(source.id)
            if unit.split == "test"
        ]
        if not test_rows:
            raise ValueError("source annotation set has no reserved test units")
        selector_metadata = {
            "artifact_kind": "reference_frozen_test_manifest",
            "manifest_role": FROZEN_EVALUATION,
            "selection_mode": "REPRESENTATIVE_FROZEN",
            "source_annotation_set_id": source.id,
            "source_annotation_set_manifest_hash": source.manifest_hash,
            **frozen_split_lineage,
            "source_split": "test",
            "selection_independence": "independent_of_active_learning_scores",
            "source_sampling_seed": source.sampling_spec.get("seed"),
            "source_split_strategy": source.sampling_spec.get("split_strategy"),
            "signal_object_hash": None,
            "annotator_payload_policy": "signal_blind",
        }
        return self.population_service.commit(
            snapshot_id=source.snapshot_id,
            selector=FROZEN_TEST_SELECTOR,
            selector_version=REFERENCE_ACQUISITION_VERSION,
            members=[self._member(unit, message) for unit, message in test_rows],
            exclusions=[],
            resolved_dependency_runs={"source_annotation": source.analysis_run_id},
            selector_metadata=selector_metadata,
        )

    def next_blind_item(
        self, manifest_id: str, *, annotator: str
    ) -> dict[str, Any] | None:
        manifest = self._manifest(manifest_id)
        if manifest.selector != ACTIVE_LEARNING_SELECTOR:
            raise ValueError("blind acquisition queue requires an active-learning manifest")
        metadata = manifest.source_lineage.get("selector_metadata", {})
        if metadata.get("manifest_role") not in ACTIVE_LEARNING_ROLES:
            raise ValueError("active-learning manifest has an invalid role")
        annotation_set_id = str(metadata.get("source_annotation_set_id", ""))
        if not annotation_set_id:
            raise RuntimeError("active-learning manifest is missing its source annotation set")
        source = self._annotation_set(annotation_set_id)
        current_split_policy_lineage = split_policy_lineage(self.session, source)
        for key in ("split_policy_ids", "split_policy_hashes"):
            if metadata.get(key) != current_split_policy_lineage[key]:
                raise RuntimeError(
                    "active-learning manifest SplitUnitPolicy identity no longer matches its source"
                )
        members = self._all_members(manifest.id)
        source_units = {
            (unit.object_id, unit.revision_id): unit.id
            for unit, _message in self._unit_rows(annotation_set_id)
        }
        unit_ids = [
            source_units[(record["object_id"], record["revision_id"])]
            for record in members
            if (record["object_id"], record["revision_id"]) in source_units
        ]
        if len(unit_ids) != manifest.population_count:
            raise RuntimeError(
                "active-learning manifest no longer maps exactly to its source annotation set"
            )
        return AnnotationWorkbenchService(self.session).next_blind_reference_item(
            annotation_set_id,
            annotator=annotator,
            unit_ids=unit_ids,
        )

    def payload(self, manifest_id: str) -> dict[str, Any]:
        manifest = self._manifest(manifest_id)
        if manifest.selector not in {ACTIVE_LEARNING_SELECTOR, FROZEN_TEST_SELECTOR}:
            raise ValueError("population manifest is not a reference acquisition manifest")
        return self.population_service.payload(manifest.id)

    def _annotation_set(self, annotation_set_id: str) -> AnnotationSet:
        annotation_set = self.session.get(AnnotationSet, annotation_set_id)
        if annotation_set is None:
            raise LookupError("annotation set not found")
        return annotation_set

    def _manifest(self, manifest_id: str) -> PopulationManifest:
        manifest = self.session.get(PopulationManifest, manifest_id)
        if manifest is None:
            raise LookupError("reference acquisition manifest not found")
        return manifest

    def _unit_rows(self, annotation_set_id: str) -> list[tuple[AnnotationUnit, Message]]:
        return list(
            self.session.execute(
                select(AnnotationUnit, Message)
                .join(Message, Message.id == AnnotationUnit.object_id)
                .where(AnnotationUnit.annotation_set_id == annotation_set_id)
                .order_by(AnnotationUnit.ordinal, AnnotationUnit.id)
            )
        )

    @staticmethod
    def _member(unit: AnnotationUnit, message: Message) -> PopulationMember:
        return PopulationMember(
            object_type="message_revision",
            object_id=unit.object_id,
            revision_id=unit.revision_id,
            conversation_id=message.conversation_id,
        )

    def _all_members(self, manifest_id: str) -> list[dict[str, Any]]:
        members: list[dict[str, Any]] = []
        cursor: int | None = None
        while True:
            page = self.population_service.page_members(
                manifest_id, after_ordinal=cursor, limit=200
            )
            members.extend(page["items"])
            cursor = page["next_cursor"]
            if cursor is None:
                return members

    @staticmethod
    def _jsonl(records: list[dict[str, Any]]) -> bytes:
        return (
            "\n".join(
                json.dumps(
                    record,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                )
                for record in records
            )
            + "\n"
        ).encode()
