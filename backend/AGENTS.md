# Backend Agent Instructions (`backend/`)

Read [`../AGENTS.md`](../AGENTS.md) first. These rules govern Python services, SQLAlchemy models, Pydantic schemas, Alembic migrations, importers, and FastAPI routes under `backend/`.

## Architecture & Scoping Rules

- **Thin HTTP layer:** Keep `api.py` focused on request parsing, dependency injection, service delegation, and typed HTTP status mapping (`404` missing/foreign resource, `409` stale cursor/revision/version conflict, `422` validation or incompatible input). Never let malformed user input raise uncaught `500` (`OverflowError`, `TypeError`, `KeyError`, `ValueError`, `ProgrammingError`).
- **Composite ownership on every query:** Never trust a single foreign key (`snapshot_id` or `message_id` alone). Always join and filter:
  - `SnapshotMessageRevision.snapshot_id == snapshot.id`
  - `Conversation.corpus_id == corpus_id`
  - `MessageRevision.message_id == Message.id`
  - `Participant.corpus_id == corpus_id` on every participant join (resolving foreign sender IDs to `None`).
- **Validate identity fields completely:** When attaching or displaying reviewable annotations/relations, verify annotation kind, snapshot, run, source message/revision, AND nested target evidence identity fields before exposing review metadata.
- **Immutable history:** Never overwrite `MessageRevision`, `SnapshotMessageRevision`, `SnapshotMessageObservation`, `InterpretationRevision`, `ContinuingThread`, or `SavedInvestigation` rows in place. Appends, superseding versions, and link reviews create new immutable records and atomically mark affected live placements `pending_review`.
- **Community bot:** Before changing the public Telegram bot in `src/community_bot/`, read [`../.claude/skills/community-bot-guardrails/SKILL.md`](../.claude/skills/community-bot-guardrails/SKILL.md).

## Dual-Backend (`PostgreSQL 18` + `SQLite`) & Performance Rules

- **UTC coercion:** Always pass timestamps through `_as_utc` before comparing or subtracting; SQLite returns naive `datetime` while PostgreSQL returns `timestamptz`.
- **Scalar-tuple hydration for snapshot-wide scans:** On paths scanning all messages in a snapshot (`portraits.py`, `atlas.py`, `archive_search.py`), fetch explicit scalar column tuples into lightweight `@dataclass(frozen=True, slots=True)` structs (or aggregate in SQL) rather than hydrating full ORM entities and `Message.raw_metadata` JSON blobs.
- **Deterministic ordering & hashing:** Always specify deterministic secondary sort keys (`(sent_at, id)`). Sort sets/dicts explicitly before JSON hashing so digests are invariant across `PYTHONHASHSEED` values.
- **Alembic migrations:** Every schema change must ship with an Alembic revision under `backend/alembic/versions/` verified for both `upgrade head` and `downgrade` on SQLite and live PostgreSQL 18. Never mutate historical applied migrations.

## Verification

```bash
backend/.venv/bin/python -m pytest -v backend/tests/<target>.py
backend/.venv/bin/ruff check <modified python files>
HETAIRA_POSTGRES_TEST_URL="postgresql+psycopg://postgres:postgres@127.0.0.1:55432/hetaira_pg_parity" \
  backend/.venv/bin/python -m pytest -v backend/tests/test_postgres_parity.py
```
