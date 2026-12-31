# Hetaira Observatory — Testing & Verification Contract

Tests are executable product and scientific evidence. Derive expectations from approved contracts, mathematical identities, and invariants—never by copying the implementation under test into the assertion.

---

## 1. Test Pyramid & Ownership

Use the narrowest level that proves the invariant, and escalate across boundaries whenever SQL dialects, Alembic migrations, HTTP serialization, or browser navigation are affected.

| Level | Purpose | Location & Runner |
|---|---|---|
| Backend unit & SQLite integration | Domain invariants, scoping, Kitagawa/bounds math, merger alignment, API contracts | `backend/tests/test_*.py` (`backend/.venv/bin/python -m pytest -v ...`) |
| Live PostgreSQL 18 parity | PG FTS/trigram indexes, `timestamptz`, SQL joins, search/source/investigation/atlas/portrait parity | `backend/tests/test_postgres_parity.py` (requires `HETAIRA_POSTGRES_TEST_URL`) |
| Live PostgreSQL 18 Alembic replay | Clean `upgrade head`, `downgrade`, backfill honesty, re-upgrade | `backend/tests/test_migration_reliability.py -k postgres` (requires `HETAIRA_POSTGRES_MIGRATION_TEST_URL`) |
| Frontend component & App integration | React state machines, URL/`popstate`, basket/modal concurrency, Unicode offsets, Pydantic payload parity | `frontend/src/**/*.test.ts(x)` (`cd frontend && ./node_modules/.bin/vitest run`) |
| Static type, lint & bundle gates | Python lint, TS strictness, ESLint, Vite production bundle | `backend/.venv/bin/ruff check ...`; `tsc -b`, `eslint src`, `vite build` |
| Live browser E2E (Playwright) | Real Chromium against live FastAPI + PostgreSQL 18 (keyboard nav, reloads, Back/Forward, narrow viewports) | `frontend/e2e/` (Playwright runner against live backend + frontend) |
| Scale & real-archive gates | Memory/latency caps on 100k–1M messages, interruption/resume recovery | `scripts/run_scale_gate.py`, `scripts/run_analysis_scale_gate.py`, ephemeral PG18 benchmarks |

---

## 2. Requirements Before Changing Any Test

When an existing test fails after a change, determine why before touching the test:

1. **Product/invariant unchanged:** Fix the implementation. Keep the assertion intact.
2. **Contract intentionally changed:** Update the test only alongside the documented API/product contract change, and add coverage for the new edge cases.
3. **Brittle selector/incidental coupling:** Replace with an accessible role/label/state assertion without weakening what behavior is checked.

Never weaken assertions, widen tolerances without justification, ignore console/stderr React errors (e.g., duplicate keys), or skip tests to turn CI green.

---

## 3. Mandatory Failure-Boundary Regression Checklist

Every consequential feature or bug fix should include explicit regressions for the failure boundaries it touches:

- **Cross-corpus & cross-snapshot isolation:** Foreign `Participant`, `Conversation`, `MessageRevision`, or `Span` rows must never leak into search results, facets, counts, source context, microscopes, portraits, or pair atlases.
- **Historical revision integrity:** Later edits or reimports must never cause pinned `S1` searches, deep links, saved investigations, or historical `ContinuingThread` views to fall forward silently to `S2`.
- **Malformed & adversarial inputs:** Invalid cursors, malformed Base64/hashes, inverted date ranges (including on blank queries), out-of-range dates (`OverflowError`), non-string MIME types, fractional integer fields, and overly long `idempotency_key`s must return HTTP 404/409/422, never HTTP 500.
- **Unicode & Cyrillic exactness:** Composed vs decomposed Cyrillic (`Ё` vs `Е\u0308`), preserved `е`/`ё` distinction, Hangul/casefold expansion (`ß`), and astral emoji before highlighted spans (codepoints vs UTF-16 code units).
- **Determinism & interruption recovery:** Equal-timestamp tie-breaking across pages, `PYTHONHASHSEED`-independent canonical hashes, permutation-invariant merges, idempotent retry reuse (`idempotency_key`), and isolation from interrupted/uncommitted imports.
- **Epistemic & statistical edge cases:** Kitagawa Simpson's reversal (pooled vs within-stratum direction), empty common support (`unavailable`), Manski bounds crossing zero, right-censored windows, unresolved senders excluded from person aggregates, and bystander replies excluded from within-person `partner` slices.
- **Frontend races & history:** Slow superseded search responses (`AbortController`), draft edits vs committed pagination, mid-flight modal unmount/corpus switch, Escape/backdrop blocking while pending, zero duplicate-key stderr warnings, and cross-corpus `popstate` round-trips.

---

## 4. Reproducible Verification Commands

### Backend (SQLite + Lint)
```bash
backend/.venv/bin/python -m pytest -v \
  backend/tests/test_archive_search.py \
  backend/tests/test_source_reader.py \
  backend/tests/test_investigations.py \
  backend/tests/test_export_merge.py \
  backend/tests/test_atlas_and_threads.py \
  backend/tests/test_portraits.py \
  backend/tests/test_workspace.py

backend/.venv/bin/ruff check backend/src backend/tests scripts

# MCP question set: the rules alone. See docs/adaptive-mcp-observatory.md for a local model.
backend/.venv/bin/python scripts/run_mcp_question_set.py
```

### Live PostgreSQL 18 Parity & Clean Migration Replay
Ensure PostgreSQL 18 (`pgvector/pgvector:pg18`) is reachable (e.g., `127.0.0.1:55432`):
```bash
HETAIRA_POSTGRES_TEST_URL="postgresql+psycopg://postgres:postgres@127.0.0.1:55432/hetaira_pg_parity" \
  backend/.venv/bin/python -m pytest -v backend/tests/test_postgres_parity.py \
  backend/tests/test_mcp_observatory_postgres_parity.py

# Use a fresh empty database for clean Alembic replay:
HETAIRA_POSTGRES_MIGRATION_TEST_URL="postgresql+psycopg://postgres:postgres@127.0.0.1:55432/hetaira_mig_test" \
  backend/.venv/bin/python -m pytest -v backend/tests/test_migration_reliability.py -k postgres
```

### Frontend (Vitest, TypeScript, ESLint, Vite Build)
```bash
cd frontend
./node_modules/.bin/vitest run
./node_modules/.bin/tsc -b
./node_modules/.bin/eslint src
./node_modules/.bin/vite build
```

### Data Boundary Rule for Tests
All repository tests must use **synthetic fixtures only**. Never copy real excerpts, usernames, IDs, or chat titles from private exports into `backend/tests/`, `frontend/src/**/*.test.*`, or `frontend/e2e/`.
