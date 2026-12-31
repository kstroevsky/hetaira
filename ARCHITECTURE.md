# Hetaira Observatory — Architecture & Engineering Reference

Read only the sections relevant to your task. This document reflects the live `main` codebase and governs intended module boundaries, computer-science invariants, performance constraints, and verification rigor. Existing passing tests, schemas, and approved product requirements take precedence; do not refactor unrelated code solely to mirror this document.

---

## 1. System & Workspace Boundaries

```text
hetaira/
  AGENTS.md / CLAUDE.md / ARCHITECTURE.md / TESTING.md / README.md
  backend/
    AGENTS.md
    alembic/versions/                   # canonical PostgreSQL 18 + SQLite migration chain
    src/prometheus_observatory/
      models.py / ontology.py           # persistence ontology, immutable L0-L3 schema
      schemas.py / api.py / main.py     # Pydantic v2 contracts & FastAPI control plane
      importers/                        # Telegram JSON/HTML, WhatsApp TXT, multi-export merger
      archive_search.py                 # P0.1 snapshot-pinned search (PG FTS/trigram + SQLite)
      source_reader.py / workspace.py   # P0.2 scoped exact-source reader & pinned microscope
      investigations.py                 # P1.5 evidence sets, Kitagawa/bounds, revisions, P2.1 refresh
      atlas.py                          # P0.4 continuing threads, P1.3 relationship atlas, P1.4 ideas
      portraits.py                      # P1.1 group portrait, P1.2 bidirectional participant portraits
      owner_assistant.py / owner_report.py # private owner plan: profile, goals, steps, weekly report
      observation.py / opportunities.py # observation windows, source completeness, exposure sets
      identity.py / semantic_identity.py# source-backed participant identity & semantic equivalence
      analyzer.py / conversation_graph.py / linguistic_analysis.py / reasoning_graph.py / ...
      model_gateway.py                  # loopback-only, zero-cost local model boundary
    src/chat_rules/                     # shared pure rules: questions, talks, digest, excerpts
    src/community_bot/                  # public bot process; no archive, no MCP, no database URL
    tests/                              # pytest unit, SQLite integration, live PG18 parity & migration replay
  frontend/
    AGENTS.md
    src/
      api/types.ts & client.ts          # typed REST client mirroring backend Pydantic contracts
      App.tsx                           # shell, URL/popstate router, search & evidence-basket coordination
      archiveSearchState.ts             # opaque local search_ref session store & cursor state
      sourceLinkState.ts                # exact snapshot/revision/span deep-link serialization
      components/                       # 6-entry Russian release views + secondary methods workbenches
  scripts/
    AGENTS.md                           # CLI importers, multi-export merger, scale & pilot gates
  docs/                                 # vision, reviewed development plans, audit & scientific specs
```

### Dependency Direction

1. **`models.py` & `ontology.py` → domain services → `schemas.py` & `api.py` → `frontend/src/api/*` → React components.**
2. Domain services (`archive_search`, `source_reader`, `investigations`, `atlas`, `portraits`, `importers`) own all database queries, epistemic calculations, normalization, and authorization/scoping rules. `api.py` must remain a thin HTTP translation layer (validate Pydantic input, delegate to service, translate domain errors to HTTP 404/409/422).
3. Frontend components consume typed DTOs from `frontend/src/api/client.ts` and never re-implement statistical decompositions, missingness bounds, identity resolution, or corpus-scoping logic in the browser.
4. No circular imports between services; shared pure helpers (e.g., canonical hashing, UTC coercion, text normalization in `text.py`) belong in leaf utilities.
5. `model_gateway.py` enforces a strict literal-loopback, zero-cost policy. Models propose structured artifacts only; they never hold DB, shell, or network write authority.
6. `community_bot` may import only the standard library, `httpx`, `pydantic`, `pydantic_settings` and `chat_rules`. `chat_rules` may import only the standard library. `prometheus_observatory` must not import `community_bot`. Live chat messages never flow into Hetaira.

---

## 2. Actual Ownership Map

| Responsibility | Primary Owners |
|---|---|
| Persistence ontology, constraints & immutability | `backend/src/prometheus_observatory/models.py`, `ontology.py`, `database.py`, `backend/alembic/versions/` |
| Content-addressed raw artifact storage | `backend/src/prometheus_observatory/object_store.py`, `payload_storage.py` |
| Single-export & multi-export ingestion / reconciliation | `backend/src/prometheus_observatory/importers/service.py`, `merger.py`, `telegram.py`, `telegram_html.py`, `whatsapp.py`, `scripts/merge_telegram_exports.py` |
| Observation windows & completeness profiles | `backend/src/prometheus_observatory/observation.py`, `opportunities.py`, `availability.py` |
| P0.1 Corpus-wide archive search & cursors | `backend/src/prometheus_observatory/archive_search.py`, `text.py`, `frontend/src/archiveSearchState.ts`, `frontend/src/components/ArchiveSearchPanel.tsx` |
| P0.2 Scoped source reader, span verification & microscope | `backend/src/prometheus_observatory/source_reader.py`, `workspace.py`, `frontend/src/sourceLinkState.ts`, `frontend/src/components/SourceContextReader.tsx`, `AnalysisMicroscope.tsx` |
| P0.4 Continuing threads, P1.3 Relationship Atlas, P1.4 Idea History | `backend/src/prometheus_observatory/atlas.py`, `frontend/src/components/RelationshipAtlasView.tsx`, `IdeaHistoryView.tsx`, `ThreadComposerModal.tsx` |
| P1.1 Group Portrait & P1.2 Bidirectional Participant Portrait + Slice Compare | `backend/src/prometheus_observatory/portraits.py`, `portrait_warm_up.py` (background preparation), `frontend/src/components/GroupPortraitPanel.tsx`, `GroupPortraitSections.tsx`, `ParticipantPortraitPanel.tsx` |
| P1.5 Shared EvidenceSet, Kitagawa/Bounds Comparisons, Revisions, Challenges & P2.1 Refresh/Diff | `backend/src/prometheus_observatory/investigations.py`, `frontend/src/components/InvestigationsWorkspace.tsx`, `SharedInterpretationCard.tsx`, `InvestigationComposerModal.tsx` |
| Participant identity & semantic identity | `backend/src/prometheus_observatory/identity.py`, `semantic_identity.py`, `frontend/src/components/ParticipantIdentityPopover.tsx`, `SemanticIdentityWorkbench.tsx` |
| Analytical & scientific NLP producers (methods workbench) | `analyzer.py`, `conversation_graph.py`, `linguistic_analysis.py`, `reasoning_graph.py`, `stance_trajectories.py`, `outcomes.py`, `knowledge_flow.py`, `interaction_dynamics.py`, `semantic_state.py`, `network_sequence.py`, `statistical_synthesis.py`, `experimental_dynamics.py`, `recovery_lab.py` |
| Assistant replay on past snapshots | `assistant_replay.py`, `scripts/run_assistant_replay.py` |
| Private owner assistant | `owner_assistant.py`, `owner_report.py`, `frontend/src/components/OwnerPlanPanel.tsx` |
| Release navigation & top-level shell | `frontend/src/App.tsx`, `frontend/src/components/Sidebar.tsx`, `Topbar.tsx`, `ImportDialog.tsx`, `frontend/src/styles.css`, `frontend/src/styles/` (tokens, primitives, shell, visualizations, `overview.css` for Обзор) |
| Live PostgreSQL 18 parity & migration verification | `backend/tests/test_postgres_parity.py`, `backend/tests/test_migration_reliability.py`, `scripts/run_scale_gate.py`, `scripts/run_analysis_scale_gate.py` |
| Shared chat rules (questions, talks, digest choice) | `backend/src/chat_rules/` |
| Public bot "What did I miss?" | `backend/src/community_bot/` (`__main__.py`, `config.py`, `telegram_client.py`, `buffer.py`, `state.py`, `render.py`, `handlers.py`, `texts_ru.py`, `desk.py`) |

*(Foundation-era architectural background lives in [`docs/architecture.md`](docs/architecture.md); authoritative roadmap details live in [`docs/hetaira-development-plan-reviewed.md`](docs/hetaira-development-plan-reviewed.md).)*

---

## 3. Core Computer Science & Domain Invariants

### 3.1 Immutability, Event-Sourcing & Snapshot Isolation

- **Append-only lineage:** Every raw export is stored content-addressed (`SHA-256`). Every import produces an immutable `CorpusSnapshot` binding exact `(message_id, revision_id)` pairs via `SnapshotMessageRevision` and per-snapshot presence/edit/reaction observations via `SnapshotMessageObservation`.
- **People who reacted:** `SnapshotMessageObservation.reactions` holds kinds and counts and names nobody. The people named by an export are kept apart in `snapshot_message_reactors`, so that excluding a person can delete them without touching a snapshot. Telegram names at most three recent people for each reaction, so a missing name never means that somebody did not react.
- **Composite ownership enforcement (Defense in Depth):** SQLite/PostgreSQL foreign keys alone do not prevent schema-permitted cross-corpus mismatches if a snapshot or annotation references a foreign row. Every query must explicitly enforce:
  1. `SnapshotMessageRevision.snapshot_id == snapshot.id`
  2. `Conversation.corpus_id == corpus_id`
  3. `MessageRevision.message_id == Message.id`
  4. `Participant.corpus_id == corpus_id` on every outer/inner sender join (suppressing any foreign `sender_id` to `None`)
  5. Annotation/span/evidence ownership verified against `(corpus_id, snapshot_id, message_id, revision_id)` before rendering review state or excerpts.
- **No silent forward drift:** Requesting a historical snapshot `S1` must never fall forward to `S2` text, revisions, live claims, thread lists, or pair previews. Mismatched `(snapshot_id, revision_id)` or stale search cursors must return HTTP **409 Conflict** with a machine-readable reason code.
- **Atomic invalidation & idempotency:** Writes that publish revisions, supersede interpretations, record challenges, or propagate identity corrections must run inside a single DB transaction, support deterministic `idempotency_key` deduplication, and atomically mark dependent live placements `pending_review` without mutating pinned `SavedInvestigation` snapshots.

### 3.2 Dual-Backend Parity (`SQLite` vs `PostgreSQL 18 + pgvector`) & Scale Performance

- **PostgreSQL 18 + pgvector is the canonical production backend; SQLite is the zero-config pilot/dev backend.** Features must preserve semantic parity across both, while honestly disclosing backend strategy differences (e.g., PG `gin` Russian FTS + `pg_trgm` trigram preselection vs SQLite bounded scan).
- **Timestamp normalization:** SQLite often returns naive `datetime` objects whereas PostgreSQL returns timezone-aware `timestamptz`. Always normalize through an explicit UTC helper (`_as_utc`) before comparison, sorting, right-censoring arithmetic, or ISO serialization, and validate ISO input bounds cleanly (catching `OverflowError`/`ValueError` → HTTP 422).
- **Deterministic tie-breaking & process-independent hashing:** Never rely on SQL implicit order or Python unordered `set` iteration (`PYTHONHASHSEED`). Sort message/event sequences deterministically by `(sent_at_utc, message_id)` and serialize canonical hashes with sorted keys and deterministic list ordering.
- **100k+ Archive Performance (Scalar-Tuple Hydration vs ORM Entity Hydration):**
  - Hydrating full SQLAlchemy ORM entities (including large JSON `Message.raw_metadata` blobs) for 100k+ messages consumes excessive CPU and memory.
  - Snapshot-wide analytics (`portraits.py`, `atlas.py`, `archive_search.py`) should query **explicit scalar column tuples** into lightweight `@dataclass(frozen=True, slots=True)` structs or aggregate directly in SQL.
  - Verified on a real 109,394-message archive on live PostgreSQL 18: scalar-tuple hydration kept `get_participant_portrait` at `~2.1 s` and within-person slice comparisons at `~1.7–1.8 s`, whereas full ORM hydration in `AtlasService` took `~8.0–8.7 s`.

### 3.3 Deterministic Multi-Export Reconciliation

- Multi-export merging (`importers/merger.py` + `importers/service.py`) must be **permutation-invariant** across input file orders (unless `preserve_input_order=True`), verify conversation compatibility before combining histories (especially for synthetic default-title HTML exports like `<title>Exported Data</title>`), and distinguish `recovered_deleted` (absent within a newer export's covered range) from `outside_later_coverage` (outside a partial export's window).
- Incremental revision alignment must preserve physical append-only history without duplicating previously observed revisions or dropping recovered intermediate edits or post-recovery reverts, and interrupted/incomplete imports must never contaminate subsequent completed snapshots.

### 3.4 Unicode & Span Exactness

- Normalize text consistently (`NFC`, LF line endings) while preserving meaningful Russian `е`/`ё` distinctions in literal/phrase search.
- Backend spans use **Python Unicode codepoint offsets** `[start_codepoint, end_codepoint)` paired with an exact `span_hash`. JavaScript strings are indexed in **UTF-16 code units** (where astral characters like emoji occupy 2 units). Frontend highlighting and slicing (`SourceContextReader`, `AnalysisMicroscope`, `ArchiveSearchPanel`) must always convert codepoint indices to UTF-16 offsets (or iterate by codepoints) so astral characters never split surrogate pairs or shift highlights.

### 3.5 Statistical & Epistemic Integrity

- **Participant Identity:** `Participant.display_name` is presentation data, never a join key. Messages without a verified source identity stay `sender_id = None` and are excluded from person-level aggregates while remaining visible in source context.
- **Kitagawa Rate vs. Composition Decomposition:** Whenever comparing two periods or contexts where participant/topic/length composition can shift, compute the common-support Kitagawa decomposition separating within-stratum rate change from compositional weight shift, and disclose unmatched strata dropped from common support.
- **Manski / Missingness Bounds & Right-Censoring:** For binary outcomes (e.g., reply received) on an enumerated eligible denominator with unresolved or right-censored units, report both confirmed rates and logical worst/best-case bounds:
  `[L_later − U_earlier, U_later − L_earlier]`, explicitly flagging `crosses_zero` / `direction_ambiguous` and highlighting the decisive unresolved stratum.
- **Directional & Higher-Order Separation:** Separate outgoing contributions from incoming reception (`P1.2`), separate directional engagement from expressed agreement (`P1.3`), and count joint multi-person exchanges once at the event level rather than inflating them into independent dyads. Never treat messages by shared actors in linked threads as i.i.d. replicates.

### 3.6 Frontend State Machines, Concurrency & Privacy

- **Draft vs. Committed Scope:** Editable search queries, filters, and form drafts must stay separate from committed pagination cursors, snapshot bindings, and saved history records.
- **Stale Async Cancellation:** Cancel superseded searches with `AbortController` and monotonically incrementing request sequence numbers. Guard modal/mutation callbacks with `mountedRef` + `activeCorpusRef`, disable dismiss/clear controls while mutations are in flight, and key corpus-bound modals uniquely (`import-${corpus.id}`, `investigation-${corpus.id}`, `thread-${corpus.id}`).
- **Private Query Hygiene in Browser History:** Never put raw archive search queries in URL query parameters (which leak into browser history and server access logs). Store search sessions behind opaque local `search_ref` IDs (`archiveSearchState.ts`), and synchronize `popstate` cleanly across corpora and historical snapshots (`idea_snapshot`, source deep links).
- **Schema Parity:** Every frontend `POST`/`PATCH` payload must match the exact backend Pydantic field names, enum literals, and length constraints (`max_length`), and `parseJsonOrConflict` must surface FastAPI 422 validation arrays legibly in Russian UI error banners.

---

## 4. Safe Decomposition & File-Size Heuristics

Create new modules only for a distinct reason to change, an independent test seam, a cohesive algorithm, or a clear state/IO ownership boundary. Prefer cohesive modules over fragmented pass-through layers.

Physical line-count ranges below are **review heuristics, not CI hard caps**. Exceeding a threshold means inspect cohesion before adding new unrelated concerns—never compress formatting or split cohesive transactions mechanically.

| Module Type | Comfortable Range | Review Above | Inspect For |
|---|---:|---:|---|
| FastAPI router / endpoint module | 150–500 | 800 | Domain logic leaking into HTTP layer; group into sub-routers by bounded context |
| Backend domain service | 200–700 | 1,200 | Distinct sub-domains (e.g., storage queries vs statistical math vs formatting) |
| SQLAlchemy models / Pydantic schemas | 150–600 | 1,000 | Cohesive bounded-context groups (`importers`, `investigations`, `atlas`, `nlp`) |
| React feature panel / modal | 100–350 | 500 | Independent sub-forms, unrelated query lifecycles, prop drilling |
| React top-level shell (`App.tsx`) | 150–400 | 700 | URL/history state machine, search orchestration, basket state mixed with layout |
| Pure helper / state / API module | 50–300 | 450 | Unrelated feature concerns; split by domain surface |
| Unit / integration test file | 150–600 | 1,000 | Independent test suites with unrelated heavy fixtures |

### Current Large-File Watch List (Inspected Snapshot — Not Mandatory Immediate Refactors)

| File | Current LOC | Cohesion Note |
|---|---:|---|
| `backend/src/prometheus_observatory/api.py` | ~3,185 | Candidate for splitting into domain `APIRouter`s (`archive`, `investigations`, `atlas`, `portraits`, `nlp`) when router churn justifies it |
| `frontend/src/api/types.ts` | ~3,805 | DTOs across all surfaces; split by domain only if imports become slow/unwieldy |
| `frontend/src/styles.css` | ~3,269 | Single stylesheet; keep design tokens unified if splitting by surface |
| `backend/src/prometheus_observatory/investigations.py` | ~2,709 | Pure Kitagawa/bounds math vs CRUD/refresh orchestration |
| `backend/src/prometheus_observatory/portraits.py` | ~2,377 | Snapshot loader, group portrait, participant portrait, slice comparison |
| `backend/src/prometheus_observatory/models.py` | ~2,302 | Keep ORM metadata registration single-source; split only with Alembic autogenerate verified |
| `backend/src/prometheus_observatory/atlas.py` | ~1,956 | Continuing threads vs pair atlas queries |
| `frontend/src/App.tsx` | ~1,737 | URL/`popstate` routing, search state machine, evidence basket coordination |

---

## 5. Verification Matrix

| Change Category | Minimum Required Evidence |
|---|---|
| Backend domain logic / statistical math | Focused `pytest -v` unit/integration tests + `ruff check` + edge-case & missingness/ownership regressions |
| SQL queries, indexes, or Alembic migrations | SQLite tests + live **PostgreSQL 18 parity** (`test_postgres_parity.py`) + clean **PG18 Alembic replay** (`test_migration_reliability.py -k postgres`) |
| Importers or multi-export merger | `test_export_merge.py` + `test_importers.py` + permutation invariance + `PYTHONHASHSEED` determinism + malformed-input HTTP 422 checks |
| Frontend components, routing, or API client | Focused `vitest run` + full `vitest run` (zero stderr React warnings) + `tsc -b` + `eslint src` + `vite build` |
| End-to-end interactive flows / cross-stack wiring | Backend + frontend suites + live FastAPI + PG18 **Playwright E2E** verification |
| Performance optimization on 100k+ paths | Parity tests proving identical outputs + anonymized cold/warm latency benchmark on ephemeral PG18 corpus with verified cleanup |
| Cross-boundary / release slice | Full backend regression suite + live PG18 parity & migration replay + full frontend suite/build + independent fresh-context adversarial review |
| Public bot | `backend/tests/test_community_bot.py` + `backend/tests/test_component_boundaries.py` + `ruff check`; never a real token or `api.telegram.org` |

See [`TESTING.md`](TESTING.md) for exact commands, fixtures, and regression design rules.

---

## 6. Documentation & Agent Efficiency

- Maintain **one authoritative source per decision**: `AGENTS.md` (always-loaded rules), scoped `*/AGENTS.md` (subtree contracts), `ARCHITECTURE.md` (boundaries & CS invariants), `TESTING.md` (verification protocols).
- Do not duplicate rules across files or auto-regenerate historical reports (`docs/plans/*`, `docs/hetaira-handoff.md`, `docs/hetaira-recheck.md`).
- When fixing a defect caught in review, add a regression test at the narrowest stable seam that fails before the fix and passes after it, rather than adding prose warnings alone.
