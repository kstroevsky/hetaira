# Hetaira Release Acceptance Matrix & Scientific Readiness (`CLOSE-08` / `CLOSE-09`)

- **Generated (UTC):** `2026-12-21T18:31:58.109237+00:00`
- **Git Commit:** `427dfb347f3b266eea4618019bc23a04dc576ec1` (`427dfb3`)
- **Environment:** Python `3.13.1` · `macOS-15.8.4-arm64-arm-64bit-Mach-O` (`arm64`)
- **Canonical Projection Consistency:** `valid` (`39/39` active obligations, `40/40` audit IDs, `25` deferred alternatives/guardrails preserved)
- **Historical Reports Preserved Untouched:** `docs/algorithmic-nlp-verification.json` and `ops-01-analysis-scale-1m-5dc6b99.json` remain unchanged under their original scopes.

## Gate Matrix (`CLOSE-08`)

Statuses distinguish `PASSED`, `FAILED`, `UNEXECUTED`, `HISTORICAL`, `SCHEDULED_NIGHTLY_UNEXECUTED`, and `UNEXECUTED_OPERATOR_REQUIRED`. No skipped, historical, or operator-required gate is claimed as passed.

| Gate | Category | Status | Scope & Recorded Evidence |
| --- | --- | --- | --- |
| `canonical_capability_projection` | `CLOSE-01` | **PASSED** | 39/39 active continuation obligations, 25/25 deferred alternatives/guardrails, 40/40 canonical audit IDs, 41 active capability children with git-verified implementation commits, 0 promoted |
| `backend_full_pytest_sqlite` | `CLOSE-08` | **PASSED** | Full backend unit/integration suite on SQLite; PostgreSQL URL-gated tests skipped here are executed separately in postgres18_* gates below |
| `backend_ruff_lint` | `CLOSE-08` | **PASSED** | All Python files in backend/src, backend/tests, and scripts |
| `postgres18_clean_alembic_replay` | `CLOSE-08` | **PASSED** | SQLite + Live PostgreSQL 18 (pgvector:pg18) clean Alembic upgrade head -> downgrade base -> upgrade head including f1a2b3c4d5e6 and a1b2c3d4e5f7 |
| `postgres18_parity_suite` | `CLOSE-08` | **PASSED** | Live PostgreSQL 18 parity for migrations, Russian archive search, scoped source reader, investigations, and composite ownership |
| `frontend_vitest_types_lint_build` | `CLOSE-07/08` | **PASSED** | Full React/TypeScript Vitest suite, tsc -b, ESLint, and Vite production build |
| `postgres18_chromium_e2e_10_flows` | `CLOSE-07/08` | **PASSED** | Live FastAPI + PostgreSQL 18 + Headless Chromium E2E across 10 flows: archive search, scoped reader, portraits, atlas, idea history, investigations, domain operator authoring/reversal/split, CapabilitiesWorkbench, and ReferenceReliabilityPanel |
| `current_version_recovery_lab_gate` | `CLOSE-08` | **PASSED** | All 20 synthetic recovery-laboratory templates executed on current HEAD with RUN-04 execution environment provenance (synthetic DGPs only; not scientific validation) |
| `current_version_100k_analysis_scale_gate` | `CLOSE-08` | **PASSED** | Current releasing STREAMING producers linguistic-features-ru@0.6.0 and conversation-graph-rules-ru@0.8.0 verified on 100,000-message frozen snapshot with forced cancellation at 34,000 and durable resume to 100,000 |
| `historical_1m_analysis_scale_gate` | `CLOSE-08` | **HISTORICAL** | Historical 1,000,000-message clean-commit evidence at 5dc6b99 for prior producers linguistic-features-ru@0.5.0 and conversation-graph-rules-ru@0.7.0; preserved untouched as historical comparison only |
| `current_version_1m_analysis_scale_gate` | `CLOSE-08` | **SCHEDULED_NIGHTLY_UNEXECUTED** | Full 1,000,000-message STREAMING gate for current producers linguistic-features-ru@0.6.0 and conversation-graph-rules-ru@0.8.0 (~25 min runtime); scheduled via .github/workflows/reliability-gates.yml and not claimed passed until executed on current HEAD |
| `operator_local_model_and_private_corpus_gate` | `CLOSE-08` | **UNEXECUTED_OPERATOR_REQUIRED** | Operator-provisioned local loopback model adapters (E5/parser/NLI) and private real-archive corpus runs via scripts/run_operator_corpus_gate.py; intentionally excluded from public-fixture CI and never auto-provisioned |
| `independent_human_scientific_promotion` | `CLOSE-09` | **UNEXECUTED_OPERATOR_REQUIRED** | Real human blind A/B/FINAL pilot & sentinel annotation, independent domain holdout corpora, calibrated probabilistic classifiers (ECE/Brier + risk-coverage), and 300-query Russian retrieval recall@20 >= 0.90 gate |

## Current-Version 100k Scale Gate Metrics (`linguistic-features-ru@0.6.0` & `conversation-graph-rules-ru@0.8.0`)

| Analysis | Producer Version | Cancelled -> Resumed | Elapsed (s) | Peak RSS (MiB) | Output Rows | Result Bytes | Status |
| --- | --- | --- | ---: | ---: | ---: | ---: | --- |
| `linguistic-analysis` | `linguistic-features-ru@0.6.0` | 34000 -> 100000 | 75.422 | 250.891 | 400000 | 490339798 | PASSED |
| `conversation-graph` | `conversation-graph-rules-ru@0.8.0` | 34000 -> 100000 | 43.699 | 297.609 | 234163 | 1630519296 | PASSED |

## Scientific Readiness Inventory (`CLOSE-09`)

Software delivery and regression passes do **not** establish scientific validation or promotion:

- **Active continuation obligations implemented:** `39 / 39` (`40` current children; `1` superseded historical stage record `FIX-03-A` preserved separately)
- **Scientific evaluation state (current children):** `UNEVALUATED=35`, `REFERENCE_EVALUATED=5`, `VALIDATED=0`
- **Scientific promotion state (current children):** `PROVISIONAL=40`, `PROMOTED=0`, `RETIRED=0`
- **Deferred scope preserved inactive:** `22` `NLP-*-LATER` challengers + `3` explicit guardrails (`DEFER-LLM`, `DEFER-CAUSAL`, `DEFER-CALIBRATION`)

### Narrow Reference-Evaluated Children (Still `PROVISIONAL`)

- `FIX-03-C1` (`FIX-03`, `interaction-dynamics@0.12.0`): `REFERENCE_EVALUATED` / `PROVISIONAL` — Narrow reference/oracle or engineering resource verification only; not general linguistic or causal validation.
- `STAT-01-C1` (`STAT-01`, `opportunity-receiver-label-permutation-v1`): `REFERENCE_EVALUATED` / `PROVISIONAL` — Narrow reference/oracle or engineering resource verification only; not general linguistic or causal validation.
- `STAT-02-C1` (`STAT-02`, `hetaira.hypothesis-family.v1`): `REFERENCE_EVALUATED` / `PROVISIONAL` — Narrow reference/oracle or engineering resource verification only; not general linguistic or causal validation.
- `OPS-01-D1` (`OPS-01`, `hetaira.analysis-resource-preflight.v1`): `REFERENCE_EVALUATED` / `PROVISIONAL` — Narrow reference/oracle or engineering resource verification only; not general linguistic or causal validation.
- `OPS-02-D1` (`OPS-02`, `hetaira.immutable-payload-chunk.v1`): `REFERENCE_EVALUATED` / `PROVISIONAL` — Narrow reference/oracle or engineering resource verification only; not general linguistic or causal validation.

### Remaining Non-Software Research & Operator Blockers

- Real human annotators (distinct A/B/FINAL identities) for the Foundation 80/24 pilot, conversation-graph reference, and REF-03 recurring sentinels.
- Independent whole-corpus domain holdouts spanning technical/social, dyadic/large/high-volume, Telegram/WhatsApp, and code-switched Russian.
- Operator-provisioned literal loopback local encoders/parsers/NLI models (pinned revisions, zero remote API egress).
- Calibrated probabilistic classifiers (ECE, Brier, frozen risk-coverage curves) and 300-query Russian retrieval evaluation (recall@20 >= 0.90).
- Separate accepted product-scope decisions before activating any deferred NLP-*-LATER challenger, DEFER-LLM composite, DEFER-CAUSAL L4 claim, or DEFER-CALIBRATION feature.
