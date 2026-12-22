from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Corpus, CorpusSnapshot, PopulationManifest
from .object_store import ContentAddressedStore
from .populations import PopulationManifestService, PopulationMember
from .reference_acquisition import ACTIVE_LEARNING_SELECTOR, DOMAIN_HOLDOUT_SELECTOR
from .specification_families import FROZEN_EVALUATION

DOMAIN_HOLDOUT_VERSION = "reference-domain-holdout-v1"
DOMAIN_VALUES = {"technical", "social", "unknown"}
SCALE_VALUES = {"dyadic", "large_group", "high_volume", "unknown"}
PLATFORM_VALUES = {"telegram", "whatsapp", "other", "unknown"}
CODE_SWITCH_VALUES = {"PRESENT", "ABSENT", "UNKNOWN"}
INDEPENDENCE_VALUES = {"INDEPENDENT_EXTERNAL", "SAME_SOURCE", "UNKNOWN"}
PUBLIC_BENCHMARK_KINDS = {"discourse", "disentanglement"}
PUBLIC_SOURCE_ACCESS = {"PUBLIC_DOWNLOAD", "LOCAL_PUBLIC_COPY"}


class ReferenceValidityService:
    def __init__(self, session: Session, store: ContentAddressedStore) -> None:
        self.session = session
        self.population_service = PopulationManifestService(session, store)

    def create_domain_holdout(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None,
        coverage: dict[str, Any],
        independence_status: str,
    ) -> PopulationManifest:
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
        if snapshot is None or snapshot.corpus_id != corpus.id:
            raise LookupError("corpus snapshot not found")
        normalized_coverage = self._normalize_coverage(coverage)
        if independence_status not in INDEPENDENCE_VALUES:
            raise ValueError("unknown domain-holdout independence status")
        if self.session.scalar(
            select(PopulationManifest)
            .join(CorpusSnapshot, CorpusSnapshot.id == PopulationManifest.snapshot_id)
            .where(
                CorpusSnapshot.corpus_id == corpus.id,
                PopulationManifest.selector == ACTIVE_LEARNING_SELECTOR,
            )
        ):
            raise ValueError(
                "a corpus used for active acquisition cannot later become a whole-corpus holdout"
            )

        source_population = self.population_service.build_snapshot_messages(
            corpus.id,
            snapshot_id=snapshot.id,
        )
        if source_population.population_count == 0:
            raise ValueError("domain holdout requires a non-empty frozen corpus snapshot")
        members = [
            PopulationMember(
                object_type=record["object_type"],
                object_id=record["object_id"],
                revision_id=record["revision_id"],
                conversation_id=record["conversation_id"],
            )
            for record in self._all_members(source_population.id)
        ]
        readiness = (
            "INDEPENDENT_DATA_DECLARED_EVALUATION_NOT_YET_RUN"
            if independence_status == "INDEPENDENT_EXTERNAL"
            else "DEFERRED_INDEPENDENCE_NOT_ESTABLISHED"
        )
        selector_metadata = {
            "artifact_kind": "reference_domain_holdout",
            "manifest_role": FROZEN_EVALUATION,
            "selection_mode": "WHOLE_CORPUS_HOLDOUT",
            "held_out_whole_corpus": True,
            "source_population_manifest_id": source_population.id,
            "source_population_hash": source_population.population_hash,
            "coverage": normalized_coverage,
            "independence_status": independence_status,
            "active_learning_permitted": False,
            "cross_corpus_readiness": readiness,
            "promotion_evidence_status": "UNESTABLISHED_REQUIRES_INDEPENDENT_EVALUATION",
        }
        existing = self.session.scalar(
            select(PopulationManifest)
            .join(CorpusSnapshot, CorpusSnapshot.id == PopulationManifest.snapshot_id)
            .where(
                CorpusSnapshot.corpus_id == corpus.id,
                PopulationManifest.selector == DOMAIN_HOLDOUT_SELECTOR,
            )
        )
        if existing is not None:
            if existing.snapshot_id != snapshot.id:
                raise ValueError(
                    "domain holdout is already frozen at a different snapshot for this corpus"
                )
            if existing.source_lineage.get("selector_metadata") != selector_metadata:
                raise ValueError(
                    "domain holdout metadata is already frozen for this corpus snapshot"
                )
            return existing

        manifest = self.population_service.commit(
            snapshot_id=snapshot.id,
            selector=DOMAIN_HOLDOUT_SELECTOR,
            selector_version=DOMAIN_HOLDOUT_VERSION,
            members=members,
            exclusions=[],
            selector_metadata=selector_metadata,
        )
        if (
            manifest.population_hash != source_population.population_hash
            or manifest.population_count != source_population.population_count
        ):
            raise RuntimeError("domain holdout does not contain the complete frozen snapshot")
        return manifest

    def domain_holdout_payload(self, manifest_id: str) -> dict[str, Any]:
        manifest = self._domain_manifest(manifest_id)
        metadata = manifest.source_lineage.get("selector_metadata", {})
        source_manifest_id = str(metadata.get("source_population_manifest_id", ""))
        source = self.session.get(PopulationManifest, source_manifest_id)
        verified = bool(
            source
            and source.population_hash == manifest.population_hash
            and source.population_count == manifest.population_count
            and metadata.get("source_population_hash") == source.population_hash
        )
        return {
            "manifest": self.population_service.payload(manifest.id),
            "verification": {
                "whole_corpus_matches_source": verified,
                "active_learning_permitted": False,
                "cross_corpus_readiness": metadata.get("cross_corpus_readiness"),
                "promotion_evidence_status": metadata.get("promotion_evidence_status"),
            },
        }

    def public_benchmark_contract(
        self,
        *,
        dataset_key: str,
        dataset_version: str,
        benchmark_kind: str,
        source_access: str,
        contains_private_corpus_content: bool,
    ) -> dict[str, Any]:
        if not dataset_key.strip() or not dataset_version.strip():
            raise ValueError("public benchmark dataset key and version must be non-empty")
        if benchmark_kind not in PUBLIC_BENCHMARK_KINDS:
            raise ValueError("public benchmark kind must be discourse or disentanglement")
        if source_access not in PUBLIC_SOURCE_ACCESS:
            raise ValueError("benchmark source must be a public download or local public copy")
        if contains_private_corpus_content:
            raise ValueError(
                "private corpus content cannot be uploaded or included to obtain benchmark results"
            )
        contract = {
            "dataset_key": dataset_key.strip(),
            "dataset_version": dataset_version.strip(),
            "benchmark_kind": benchmark_kind,
            "source_access": source_access,
            "evaluation_role": "SANITY_CHECK_ONLY",
            "russian_promotion_evidence": False,
            "cross_corpus_validation_evidence": False,
            "private_corpus_upload_permitted": False,
            "contains_private_corpus_content": False,
        }
        return {
            **contract,
            "contract_hash": hashlib.sha256(
                json.dumps(contract, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest(),
        }

    def _domain_manifest(self, manifest_id: str) -> PopulationManifest:
        manifest = self.session.get(PopulationManifest, manifest_id)
        if manifest is None or manifest.selector != DOMAIN_HOLDOUT_SELECTOR:
            raise LookupError("reference domain holdout not found")
        return manifest

    def _all_members(self, manifest_id: str) -> list[dict[str, Any]]:
        members: list[dict[str, Any]] = []
        cursor: int | None = None
        while True:
            page = self.population_service.page_members(
                manifest_id,
                after_ordinal=cursor,
                limit=200,
            )
            members.extend(page["items"])
            cursor = page["next_cursor"]
            if cursor is None:
                return members

    @staticmethod
    def _normalize_coverage(coverage: dict[str, Any]) -> dict[str, Any]:
        domains = sorted({str(value) for value in coverage.get("domains", [])})
        scales = sorted({str(value) for value in coverage.get("conversation_scales", [])})
        platforms = sorted({str(value) for value in coverage.get("platforms", [])})
        code_switched = str(coverage.get("code_switched_russian", ""))
        if not domains or set(domains) - DOMAIN_VALUES:
            raise ValueError("domain coverage must record technical/social/unknown coverage")
        if not scales or set(scales) - SCALE_VALUES:
            raise ValueError(
                "domain coverage must record dyadic/large_group/high_volume/unknown coverage"
            )
        if not platforms or set(platforms) - PLATFORM_VALUES:
            raise ValueError("domain coverage must record telegram/whatsapp/other/unknown coverage")
        if code_switched not in CODE_SWITCH_VALUES:
            raise ValueError(
                "code_switched_russian must be PRESENT, ABSENT, or UNKNOWN"
            )
        return {
            "domains": domains,
            "conversation_scales": scales,
            "platforms": platforms,
            "code_switched_russian": code_switched,
        }
