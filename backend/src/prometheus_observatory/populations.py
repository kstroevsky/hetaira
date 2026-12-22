from __future__ import annotations

import hashlib
import io
import json
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import (
    Corpus,
    CorpusSnapshot,
    Message,
    PopulationManifest,
    ResponseRelation,
    SnapshotMessageRevision,
    new_id,
)
from .object_store import ContentAddressedStore

SNAPSHOT_MESSAGE_SELECTOR = "snapshot_messages"
SNAPSHOT_MESSAGE_SELECTOR_VERSION = "snapshot-messages-v1"


@dataclass(frozen=True)
class PopulationMember:
    object_type: str
    object_id: str
    revision_id: str | None = None
    conversation_id: str | None = None


@dataclass(frozen=True)
class PopulationExclusion:
    object_type: str
    object_id: str
    reason: str
    revision_id: str | None = None


class PopulationManifestService:
    def __init__(self, session: Session, store: ContentAddressedStore) -> None:
        self.session = session
        self.store = store

    def build_snapshot_messages(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        resolved_dependency_runs: dict[str, str] | None = None,
    ) -> PopulationManifest:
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

        rows = list(
            self.session.execute(
                select(SnapshotMessageRevision, Message)
                .join(Message, Message.id == SnapshotMessageRevision.message_id)
                .where(SnapshotMessageRevision.snapshot_id == snapshot.id)
                .order_by(Message.conversation_id, Message.resolved_timestamp, Message.id)
            )
        )
        members = [
            PopulationMember(
                object_type="message_revision",
                object_id=membership.message_id,
                revision_id=membership.revision_id,
                conversation_id=message.conversation_id,
            )
            for membership, message in rows
        ]
        return self.commit(
            snapshot_id=snapshot.id,
            selector=SNAPSHOT_MESSAGE_SELECTOR,
            selector_version=SNAPSHOT_MESSAGE_SELECTOR_VERSION,
            members=members,
            exclusions=[],
            resolved_dependency_runs=resolved_dependency_runs or {},
        )

    def commit(
        self,
        *,
        snapshot_id: str,
        selector: str,
        selector_version: str,
        members: Iterable[PopulationMember],
        exclusions: Iterable[PopulationExclusion],
        resolved_dependency_runs: dict[str, str] | None = None,
        selector_metadata: dict[str, Any] | None = None,
    ) -> PopulationManifest:
        snapshot = self.session.get(CorpusSnapshot, snapshot_id)
        if snapshot is None:
            raise LookupError("corpus snapshot not found")
        member_records = self._member_records(members)
        member_identities = [
            (record["object_type"], record["object_id"], record["revision_id"])
            for record in member_records
        ]
        if len(set(member_identities)) != len(member_identities):
            raise ValueError("population contains duplicate members")
        exclusion_records = [
            {
                "ordinal": ordinal,
                "object_type": exclusion.object_type,
                "object_id": exclusion.object_id,
                "revision_id": exclusion.revision_id,
                "reason": exclusion.reason,
            }
            for ordinal, exclusion in enumerate(exclusions)
        ]
        if any(not record["reason"] for record in exclusion_records):
            raise ValueError("population exclusions require a non-empty reason")
        self._validate_snapshot_members(snapshot_id, member_records)

        membership_bytes = self._jsonl(member_records)
        membership_object = self.store.put_stream(io.BytesIO(membership_bytes))
        population_hash = hashlib.sha256(membership_bytes).hexdigest()
        exclusion_object_hash: str | None = None
        if exclusion_records:
            exclusion_object_hash = self.store.put_stream(
                io.BytesIO(self._jsonl(exclusion_records))
            ).sha256
        dependencies = dict(sorted((resolved_dependency_runs or {}).items()))
        source_lineage = {
            "corpus_id": snapshot.corpus_id,
            "snapshot_id": snapshot.id,
            "snapshot_manifest_hash": snapshot.manifest_hash,
            "membership_representation": "canonical-jsonl-v1",
            "retention_lineage": "snapshot_revision_membership",
        }
        if selector_metadata:
            source_lineage["selector_metadata"] = selector_metadata
        content_hash = self._hash(
            {
                "snapshot_id": snapshot.id,
                "selector": selector,
                "selector_version": selector_version,
                "resolved_dependency_runs": dependencies,
                "membership_object_hash": membership_object.sha256,
                "exclusion_object_hash": exclusion_object_hash,
                "population_hash": population_hash,
                "population_count": len(member_records),
                "exclusion_count": len(exclusion_records),
                "source_lineage": source_lineage,
            }
        )
        existing = self.session.scalar(
            select(PopulationManifest).where(PopulationManifest.content_hash == content_hash)
        )
        if existing is not None:
            return existing
        manifest = PopulationManifest(
            id=new_id(),
            snapshot_id=snapshot.id,
            selector=selector,
            selector_version=selector_version,
            resolved_dependency_runs=dependencies,
            membership_object_hash=membership_object.sha256,
            exclusion_object_hash=exclusion_object_hash,
            population_hash=population_hash,
            population_count=len(member_records),
            exclusion_count=len(exclusion_records),
            source_lineage=source_lineage,
            status="completed",
            content_hash=content_hash,
        )
        self.session.add(manifest)
        self.session.flush()
        return manifest

    def page_members(
        self, manifest_id: str, *, after_ordinal: int | None = None, limit: int = 100
    ) -> dict[str, Any]:
        manifest = self._manifest(manifest_id)
        return self._page_object(
            manifest.membership_object_hash, after_ordinal=after_ordinal, limit=limit
        )

    def page_exclusions(
        self, manifest_id: str, *, after_ordinal: int | None = None, limit: int = 100
    ) -> dict[str, Any]:
        manifest = self._manifest(manifest_id)
        if manifest.exclusion_object_hash is None:
            return {"items": [], "next_cursor": None}
        return self._page_object(
            manifest.exclusion_object_hash, after_ordinal=after_ordinal, limit=limit
        )

    def verify_integrity(
        self, manifest_id: str, *, page_size: int = 200
    ) -> dict[str, Any]:
        manifest = self._manifest(manifest_id)
        self.store.verify(manifest.membership_object_hash)
        members = self._read_all_pages(
            manifest.membership_object_hash,
            page_size=page_size,
        )
        membership_hash = hashlib.sha256(self._jsonl(members)).hexdigest()
        membership_ordinals_contiguous = [record["ordinal"] for record in members] == list(
            range(len(members))
        )

        exclusions: list[dict[str, Any]] = []
        exclusion_object_hash_matches = manifest.exclusion_object_hash is None
        if manifest.exclusion_object_hash is not None:
            self.store.verify(manifest.exclusion_object_hash)
            exclusions = self._read_all_pages(
                manifest.exclusion_object_hash,
                page_size=page_size,
            )
            exclusion_object_hash_matches = (
                hashlib.sha256(self._jsonl(exclusions)).hexdigest()
                == manifest.exclusion_object_hash
            )
        exclusion_ordinals_contiguous = [
            record["ordinal"] for record in exclusions
        ] == list(range(len(exclusions)))

        checks = {
            "membership_object_hash_matches": (
                membership_hash == manifest.membership_object_hash
            ),
            "population_hash_matches": membership_hash == manifest.population_hash,
            "population_count_matches": len(members) == manifest.population_count,
            "membership_ordinals_contiguous": membership_ordinals_contiguous,
            "exclusion_object_hash_matches": exclusion_object_hash_matches,
            "exclusion_count_matches": len(exclusions) == manifest.exclusion_count,
            "exclusion_ordinals_contiguous": exclusion_ordinals_contiguous,
        }
        return {
            "matches": all(checks.values()),
            "population_count": len(members),
            "exclusion_count": len(exclusions),
            **checks,
        }

    def compare_membership(
        self,
        manifest_id: str,
        expected_members: Iterable[PopulationMember],
        *,
        page_size: int = 200,
    ) -> dict[str, Any]:
        manifest = self._manifest(manifest_id)
        self.store.verify(manifest.membership_object_hash)
        expected_records = self._member_records(expected_members)
        actual_records = self._read_all_pages(
            manifest.membership_object_hash,
            page_size=page_size,
        )
        expected_hash = hashlib.sha256(self._jsonl(expected_records)).hexdigest()
        page_by_page_matches = expected_records == actual_records
        count_matches = len(expected_records) == manifest.population_count == len(actual_records)
        hash_matches = (
            expected_hash
            == manifest.population_hash
            == manifest.membership_object_hash
        )
        return {
            "matches": page_by_page_matches and count_matches and hash_matches,
            "page_by_page_matches": page_by_page_matches,
            "count_matches": count_matches,
            "hash_matches": hash_matches,
            "expected_count": len(expected_records),
            "actual_count": len(actual_records),
            "expected_hash": expected_hash,
            "population_hash": manifest.population_hash,
        }

    def verify_snapshot_membership(self, manifest_id: str) -> dict[str, Any]:
        manifest = self._manifest(manifest_id)
        if manifest.selector != SNAPSHOT_MESSAGE_SELECTOR:
            raise ValueError("verification is only defined for the snapshot message selector")
        expected = list(
            self.session.execute(
                select(SnapshotMessageRevision, Message)
                .join(Message, Message.id == SnapshotMessageRevision.message_id)
                .where(SnapshotMessageRevision.snapshot_id == manifest.snapshot_id)
                .order_by(Message.conversation_id, Message.resolved_timestamp, Message.id)
            )
        )
        actual: list[dict[str, Any]] = []
        cursor: int | None = None
        while True:
            page = self.page_members(manifest.id, after_ordinal=cursor, limit=200)
            actual.extend(page["items"])
            cursor = page["next_cursor"]
            if cursor is None:
                break
        expected_pairs = [
            (membership.message_id, membership.revision_id) for membership, _message in expected
        ]
        actual_pairs = [
            (record["object_id"], record["revision_id"]) for record in actual
        ]
        return {
            "matches": expected_pairs == actual_pairs,
            "expected_count": len(expected_pairs),
            "actual_count": len(actual_pairs),
            "population_hash_matches": manifest.population_hash
            == hashlib.sha256(self._jsonl(actual)).hexdigest(),
        }

    def payload(self, manifest_id: str) -> dict[str, Any]:
        manifest = self._manifest(manifest_id)
        return {
            "id": manifest.id,
            "snapshot_id": manifest.snapshot_id,
            "selector": manifest.selector,
            "selector_version": manifest.selector_version,
            "resolved_dependency_runs": manifest.resolved_dependency_runs,
            "membership_object_hash": manifest.membership_object_hash,
            "exclusion_object_hash": manifest.exclusion_object_hash,
            "population_hash": manifest.population_hash,
            "population_count": manifest.population_count,
            "exclusion_count": manifest.exclusion_count,
            "source_lineage": manifest.source_lineage,
            "status": manifest.status,
            "content_hash": manifest.content_hash,
        }

    def _validate_snapshot_members(
        self, snapshot_id: str, records: list[dict[str, Any]]
    ) -> None:
        message_revision_records = [
            record for record in records if record["object_type"] == "message_revision"
        ]
        if message_revision_records:
            snapshot_pairs = set(
                self.session.execute(
                    select(
                        SnapshotMessageRevision.message_id,
                        SnapshotMessageRevision.revision_id,
                    ).where(SnapshotMessageRevision.snapshot_id == snapshot_id)
                )
            )
            provided_pairs = {
                (record["object_id"], record["revision_id"])
                for record in message_revision_records
            }
            if not provided_pairs.issubset(snapshot_pairs):
                raise ValueError(
                    "population contains a message revision outside the selected snapshot"
                )

        response_relation_records = [
            record for record in records if record["object_type"] == "response_relation"
        ]
        if not response_relation_records:
            return
        relation_ids = {record["object_id"] for record in response_relation_records}
        relations = {
            relation.id: relation
            for relation in self.session.scalars(
                select(ResponseRelation).where(ResponseRelation.id.in_(relation_ids))
            )
        }
        if set(relations) != relation_ids:
            raise ValueError("population contains an unknown response relation")
        snapshot_message_ids = set(
            self.session.scalars(
                select(SnapshotMessageRevision.message_id).where(
                    SnapshotMessageRevision.snapshot_id == snapshot_id
                )
            )
        )
        if any(
            relation.source_message_id not in snapshot_message_ids
            or relation.target_message_id not in snapshot_message_ids
            for relation in relations.values()
        ):
            raise ValueError(
                "population contains a response relation outside the selected snapshot"
            )

    def _manifest(self, manifest_id: str) -> PopulationManifest:
        manifest = self.session.get(PopulationManifest, manifest_id)
        if manifest is None:
            raise LookupError("population manifest not found")
        return manifest

    def _page_object(
        self, sha256: str, *, after_ordinal: int | None, limit: int
    ) -> dict[str, Any]:
        if not 1 <= limit <= 1000:
            raise ValueError("limit must be between 1 and 1000")
        threshold = -1 if after_ordinal is None else after_ordinal
        selected: list[dict[str, Any]] = []
        with self.store.open(sha256) as stream:
            for raw_line in stream:
                record = json.loads(raw_line)
                if record["ordinal"] <= threshold:
                    continue
                selected.append(record)
                if len(selected) > limit:
                    break
        has_more = len(selected) > limit
        items = selected[:limit]
        next_cursor = items[-1]["ordinal"] if has_more and items else None
        return {"items": items, "next_cursor": next_cursor}

    def _read_all_pages(self, sha256: str, *, page_size: int) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        cursor: int | None = None
        while True:
            page = self._page_object(sha256, after_ordinal=cursor, limit=page_size)
            records.extend(page["items"])
            cursor = page["next_cursor"]
            if cursor is None:
                return records

    @staticmethod
    def _member_records(members: Iterable[PopulationMember]) -> list[dict[str, Any]]:
        return [
            {
                "ordinal": ordinal,
                "object_type": member.object_type,
                "object_id": member.object_id,
                "revision_id": member.revision_id,
                "conversation_id": member.conversation_id,
            }
            for ordinal, member in enumerate(members)
        ]

    @staticmethod
    def _jsonl(records: list[dict[str, Any]]) -> bytes:
        if not records:
            return b""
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

    @staticmethod
    def _hash(value: object) -> str:
        return hashlib.sha256(
            json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
