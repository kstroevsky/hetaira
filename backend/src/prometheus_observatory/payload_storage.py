from __future__ import annotations

import hashlib
import json
import math
import struct
import zlib
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .models import Annotation, ImmutablePayloadChunk, MessageFeature, new_id
from .object_store import ContentAddressedStore

DENSE_PARQUET_FORMAT = "parquet-f32-v1"
DENSE_BINARY_FORMAT = "dense-f32le-v1"
JSON_ZLIB_FORMAT = "json-zlib-v1"
RETENTION_LINEAGE = "snapshot_revision_membership"


def _canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _row_map_hash(revision_ids: list[str]) -> str:
    return hashlib.sha256(_canonical_json_bytes(revision_ids)).hexdigest()


def _pyarrow_modules() -> tuple[Any, Any] | None:
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError:
        return None
    return pa, pq


class ImmutablePayloadStorage:
    """Content-addressed storage for dense vectors and large structured payloads.

    New dense chunks use Parquet when the analytics dependency group is installed. The core
    runtime retains a deterministic row-major float32 binary fallback so SQLite/local operation
    does not require the analytics extra. Both formats use the same immutable relational row map.
    """

    def __init__(self, session: Session, root: Path | None = None) -> None:
        self.session = session
        self.store = ContentAddressedStore(root or get_settings().object_store)

    def write_dense_chunk(
        self,
        *,
        snapshot_id: str,
        run_id: str,
        payload_kind: str,
        revision_ids: list[str],
        vectors: list[list[float]],
    ) -> ImmutablePayloadChunk:
        dimensions = self._validate_dense_rows(revision_ids, vectors)
        arrow = _pyarrow_modules()
        if arrow is None:
            storage_format = DENSE_BINARY_FORMAT
            flat = [float(value) for vector in vectors for value in vector]
            payload = struct.pack(f"<{len(flat)}f", *flat)
            metadata = {
                "encoding": "ieee754",
                "endianness": "little",
                "layout": "row_major",
                "parquet_available": False,
            }
        else:
            pa, pq = arrow
            storage_format = DENSE_PARQUET_FORMAT
            vector_type = pa.list_(pa.float32(), dimensions)
            table = pa.Table.from_arrays(
                [
                    pa.array(revision_ids, type=pa.string()),
                    pa.array(vectors, type=vector_type),
                ],
                names=["revision_id", "vector"],
            )
            output = pa.BufferOutputStream()
            pq.write_table(table, output, compression="zstd")
            payload = output.getvalue().to_pybytes()
            metadata = {
                "compression": "zstd",
                "layout": "parquet_fixed_size_list",
                "parquet_available": True,
            }
        metadata["retention_lineage"] = RETENTION_LINEAGE
        return self._persist_chunk(
            snapshot_id=snapshot_id,
            run_id=run_id,
            payload_kind=payload_kind,
            storage_format=storage_format,
            revision_ids=revision_ids,
            payload=payload,
            dimensions=dimensions,
            dtype="float32",
            metadata=metadata,
        )

    def write_json_chunk(
        self,
        *,
        snapshot_id: str,
        run_id: str,
        payload_kind: str,
        revision_ids: list[str],
        payloads: list[dict[str, Any]],
        schema: str,
    ) -> ImmutablePayloadChunk:
        if not revision_ids or len(revision_ids) != len(payloads):
            raise ValueError("payload chunk requires one structured payload per revision")
        if len(set(revision_ids)) != len(revision_ids):
            raise ValueError("payload chunk revision row map contains duplicates")
        encoded = _canonical_json_bytes(payloads)
        payload = zlib.compress(encoded, level=9)
        return self._persist_chunk(
            snapshot_id=snapshot_id,
            run_id=run_id,
            payload_kind=payload_kind,
            storage_format=JSON_ZLIB_FORMAT,
            revision_ids=revision_ids,
            payload=payload,
            dimensions=None,
            dtype=None,
            metadata={
                "schema": schema,
                "encoding": "canonical-json",
                "compression": "zlib",
                "uncompressed_size_bytes": len(encoded),
                "retention_lineage": RETENTION_LINEAGE,
            },
        )

    def read_feature_vectors(self, features: Iterable[MessageFeature]) -> dict[str, list[float]]:
        result: dict[str, list[float]] = {}
        object_backed: dict[str, list[MessageFeature]] = defaultdict(list)
        for feature in features:
            if feature.payload_chunk_id is None:
                if len(feature.values) != feature.dimensions:
                    raise ValueError("legacy feature JSON has incompatible dimensions")
                result[feature.revision_id] = [float(value) for value in feature.values]
            else:
                object_backed[feature.payload_chunk_id].append(feature)
        for chunk_id, chunk_features in object_backed.items():
            chunk = self.session.get(ImmutablePayloadChunk, chunk_id)
            if chunk is None:
                raise ValueError("feature payload chunk is missing")
            self._validate_chunk_row_map(chunk)
            for feature in chunk_features:
                self._validate_feature_binding(feature, chunk)
            vectors = self._read_dense_chunk(chunk)
            for feature in chunk_features:
                index = feature.payload_row_index
                assert index is not None
                result[feature.revision_id] = vectors[index]
        return result

    def read_annotation_value(self, annotation: Annotation) -> dict[str, Any]:
        if annotation.payload_chunk_id is None:
            return annotation.value
        chunk = self.session.get(ImmutablePayloadChunk, annotation.payload_chunk_id)
        if chunk is None:
            raise ValueError("annotation payload chunk is missing")
        if chunk.snapshot_id != annotation.snapshot_id:
            raise ValueError("annotation payload chunk belongs to a different snapshot")
        if chunk.run_id != annotation.run_id:
            raise ValueError("annotation payload chunk belongs to a different producer run")
        if chunk.payload_kind != annotation.kind:
            raise ValueError("annotation payload kind does not match annotation kind")
        if chunk.storage_format != JSON_ZLIB_FORMAT:
            raise ValueError("annotation payload chunk has an unsupported format")
        self._validate_chunk_row_map(chunk)
        index = annotation.payload_row_index
        if index is None or not 0 <= index < chunk.row_count:
            raise ValueError("annotation payload row index is invalid")
        self.store.verify(chunk.object_hash, size_bytes=chunk.object_size_bytes)
        with self.store.open(chunk.object_hash) as source:
            decoded = json.loads(zlib.decompress(source.read()))
        if not isinstance(decoded, list) or len(decoded) != chunk.row_count:
            raise ValueError("annotation payload object row count does not match manifest")
        value = decoded[index]
        if not isinstance(value, dict):
            raise ValueError("annotation payload row is not an object")
        return value

    def feature_storage_fingerprint(self, feature: MessageFeature) -> Any:
        if feature.payload_chunk_id is None:
            return hashlib.sha256(_canonical_json_bytes(feature.values)).hexdigest()
        chunk = self.session.get(ImmutablePayloadChunk, feature.payload_chunk_id)
        if chunk is None:
            raise ValueError("feature payload chunk is missing")
        self._validate_chunk_row_map(chunk)
        self._validate_feature_binding(feature, chunk)
        index = feature.payload_row_index
        assert index is not None
        return {
            "object_hash": chunk.object_hash,
            "row_index": index,
            "row_map_hash": chunk.row_map_hash,
            "storage_format": chunk.storage_format,
        }

    def validate_feature(self, feature: MessageFeature) -> None:
        if feature.payload_chunk_id is None:
            if len(feature.values) != feature.dimensions:
                raise ValueError("feature set contains incompatible dimensions")
            return
        chunk = self.session.get(ImmutablePayloadChunk, feature.payload_chunk_id)
        if chunk is None:
            raise ValueError("feature payload chunk is missing")
        self._validate_chunk_row_map(chunk)
        self._validate_feature_binding(feature, chunk)
        self.store.verify(chunk.object_hash, size_bytes=chunk.object_size_bytes)

    def _persist_chunk(
        self,
        *,
        snapshot_id: str,
        run_id: str,
        payload_kind: str,
        storage_format: str,
        revision_ids: list[str],
        payload: bytes,
        dimensions: int | None,
        dtype: str | None,
        metadata: dict[str, Any],
    ) -> ImmutablePayloadChunk:
        stored = self.store.put_bytes(payload)
        self.store.verify(stored.sha256, size_bytes=stored.size_bytes)
        row_map_hash = _row_map_hash(revision_ids)
        existing = self.session.scalar(
            select(ImmutablePayloadChunk).where(
                ImmutablePayloadChunk.snapshot_id == snapshot_id,
                ImmutablePayloadChunk.run_id == run_id,
                ImmutablePayloadChunk.payload_kind == payload_kind,
                ImmutablePayloadChunk.object_hash == stored.sha256,
                ImmutablePayloadChunk.row_map_hash == row_map_hash,
            )
        )
        if existing is not None:
            if (
                existing.storage_format != storage_format
                or existing.object_size_bytes != stored.size_bytes
                or existing.row_count != len(revision_ids)
                or existing.revision_ids != revision_ids
                or existing.dimensions != dimensions
                or existing.dtype != dtype
                or existing.metadata_json != metadata
            ):
                raise ValueError("existing payload chunk identity conflicts with its manifest")
            return existing
        chunk = ImmutablePayloadChunk(
            id=new_id(),
            snapshot_id=snapshot_id,
            run_id=run_id,
            payload_kind=payload_kind,
            storage_format=storage_format,
            object_hash=stored.sha256,
            object_size_bytes=stored.size_bytes,
            row_count=len(revision_ids),
            revision_ids=revision_ids,
            row_map_hash=row_map_hash,
            dimensions=dimensions,
            dtype=dtype,
            metadata_json=metadata,
        )
        self.session.add(chunk)
        # Publish the verified chunk row before any already-flushed consumer row can point at it.
        # Limiting the flush to the chunk avoids flushing unrelated pending analysis output.
        self.session.flush([chunk])
        return chunk

    @staticmethod
    def _validate_chunk_row_map(chunk: ImmutablePayloadChunk) -> None:
        if chunk.row_count != len(chunk.revision_ids):
            raise ValueError("payload chunk row count does not match revision row map")
        if chunk.row_map_hash != _row_map_hash(chunk.revision_ids):
            raise ValueError("payload chunk row map checksum does not match revision row map")

    @staticmethod
    def _validate_feature_binding(
        feature: MessageFeature, chunk: ImmutablePayloadChunk
    ) -> None:
        if chunk.snapshot_id != feature.snapshot_id:
            raise ValueError("feature payload chunk belongs to a different snapshot")
        if chunk.run_id != feature.run_id:
            raise ValueError("feature payload chunk belongs to a different producer run")
        if chunk.payload_kind != feature.feature_type:
            raise ValueError("feature payload kind does not match feature type")
        if chunk.dimensions != feature.dimensions or chunk.dtype != "float32":
            raise ValueError("feature payload chunk has incompatible dimensions or dtype")
        index = feature.payload_row_index
        if index is None or not 0 <= index < chunk.row_count:
            raise ValueError("feature payload row index is invalid")
        if chunk.revision_ids[index] != feature.revision_id:
            raise ValueError("feature payload row map does not match revision identity")

    @staticmethod
    def _validate_dense_rows(revision_ids: list[str], vectors: list[list[float]]) -> int:
        if not revision_ids or len(revision_ids) != len(vectors):
            raise ValueError("dense payload chunk requires one vector per revision")
        if len(set(revision_ids)) != len(revision_ids):
            raise ValueError("dense payload chunk revision row map contains duplicates")
        dimensions = len(vectors[0])
        if dimensions < 1:
            raise ValueError("dense feature vectors must not be empty")
        if any(len(vector) != dimensions for vector in vectors):
            raise ValueError("dense feature vectors have incompatible dimensions")
        if any(not math.isfinite(float(value)) for vector in vectors for value in vector):
            raise ValueError("dense feature vectors must contain only finite values")
        return dimensions

    def _read_dense_chunk(self, chunk: ImmutablePayloadChunk) -> list[list[float]]:
        self._validate_chunk_row_map(chunk)
        if chunk.dtype != "float32":
            raise ValueError("dense payload chunk must declare float32 dtype")
        if chunk.dimensions is None or chunk.dimensions < 1:
            raise ValueError("dense payload chunk is missing dimensions")
        self.store.verify(chunk.object_hash, size_bytes=chunk.object_size_bytes)
        if chunk.storage_format == DENSE_BINARY_FORMAT:
            expected_values = chunk.row_count * chunk.dimensions
            expected_bytes = expected_values * 4
            if chunk.object_size_bytes != expected_bytes:
                raise ValueError("dense binary object size does not match manifest")
            with self.store.open(chunk.object_hash) as source:
                values = struct.unpack(f"<{expected_values}f", source.read())
            return [
                list(values[index : index + chunk.dimensions])
                for index in range(0, expected_values, chunk.dimensions)
            ]
        if chunk.storage_format == DENSE_PARQUET_FORMAT:
            arrow = _pyarrow_modules()
            if arrow is None:
                raise RuntimeError(
                    "reading Parquet feature objects requires the analytics dependency group"
                )
            _pa, pq = arrow
            table = pq.read_table(self.store.path_for_hash(chunk.object_hash))
            if table.num_rows != chunk.row_count:
                raise ValueError("Parquet feature object row count does not match manifest")
            revision_ids = table.column("revision_id").to_pylist()
            if revision_ids != chunk.revision_ids:
                raise ValueError("Parquet feature object row map does not match manifest")
            vectors = table.column("vector").to_pylist()
            if any(len(vector) != chunk.dimensions for vector in vectors):
                raise ValueError("Parquet feature object dimensions do not match manifest")
            return [[float(value) for value in vector] for vector in vectors]
        raise ValueError(f"unsupported dense feature storage format: {chunk.storage_format}")
