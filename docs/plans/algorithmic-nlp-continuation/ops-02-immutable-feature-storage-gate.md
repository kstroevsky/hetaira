# OPS-02 immutable feature storage gate

OPS-02 is implementation-complete on the current code path. This is an engineering storage gate;
it does not promote any NLP method or scientific result.

## Contract coverage

- New sentence embeddings are stored outside `MessageFeature.values` in immutable
  `ImmutablePayloadChunk` objects. The analytics install writes Parquet fixed-size float32 vectors;
  the core install has a deterministic little-endian float32 binary fallback.
- Linguistic feature and local-parser token payloads are stored as chunked canonical JSON+zlib
  objects rather than per-message annotation JSON.
- Every chunk stores the content-addressed object hash and size, ordered revision row map and row-map
  hash, producer run and snapshot, payload kind, format, and dtype/schema metadata.
- Readers verify object checksums, row-map checksums, row counts, snapshot/run ownership, payload kind,
  dimensions and dtype before returning object-backed feature values. Legacy JSON features and
  annotations remain readable without rewriting their rows.
- Newly written chunks carry the same `snapshot_revision_membership` retention lineage used by
  population manifests. Existing immutable chunks are not mutated to add metadata retroactively.
- The encoder feature producer identity now includes the float32 immutable-storage revision. This
  prevents legacy JSON-number features from being silently mixed into a new float32 feature-set
  manifest while leaving the legacy rows and producer identity intact.
- Objects are written and checksum-verified before a relational chunk row is flushed. Consumers read
  through the verified object path. There is no destructive in-place conversion of legacy rows.
- PostgreSQL+pgvector remains intentionally absent. If interactive similarity later needs it, it is a
  derived index over an explicitly selected immutable feature set and must be rebuildable from these
  objects.

## Boundedness

Conversation-graph embedding chunks are bounded by one ranked source group (the selected result
limit, validated at no more than the candidate limit and 200, plus the source message). Linguistic
chunks use the existing bounded analysis batch, while local-parser chunks cap the batch at 32
messages. OPS-01 continues to own global resource preflight and streaming limits.

## Fresh verification on 2026-09-27

- `pytest` over payload storage, conversation graph, linguistic analysis, feature dependencies and
  semantic state: 63 passed.
- Added regressions cover Parquet/object round-trip, deterministic binary fallback without the
  analytics extra, legacy JSON reads, checksum and row-map corruption, cross-run/kind/snapshot
  binding rejection, metadata reinterpretation rejection, retention lineage, and preservation of a
  legacy encoder producer identity during the float32 storage transition.
- SQLite Alembic `upgrade head -> downgrade base -> upgrade head` passed, including
  `c0d1e2f3a4b5` and `c1d2e3f4a5b6`.
- Ruff passed for the changed storage, conversation-graph and regression files.
- The full backend test suite passed after the capability record was integrated.

The broader PostgreSQL migration replay remains tracked by REL-01-A; this gate does not change that
requirement's PARTIAL status.
