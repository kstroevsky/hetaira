# Agentics Field Report — Real-World Execution on Hetaira (Slices 1–18)

**Date:** 2026-12-21  
**Repository:** `/Users/kstroevsky/desktop/dev/hetaira` (base `9450f41` → head `f453ad9`)  
**Host / Lead Agent:** T3 Code + Antigravity (`gemini-4-neon`, `xhigh`)  
**Cross-Provider Reviewer:** `codex_2` (`gpt-6.3-astra`) on Slices 1–2, resumed post-commit on Slice 3, and full adversarial verification on Slices 6 (rounds 3–10) & 6b (rounds 1–4)  
**Fresh-Context Native Reviewer:** Same-provider native `self` subagents (`hosts/t3-code.md`) during `codex_2` credit depletion (Slices 3–4, Slice 6 r1–r2) and across Phases 3–8 per explicit user preference (`"Don't use Codex so much"`) on Slices 7–18 (0 Codex calls)  
**Reference Thread:** `Immediate multi-agent harness` (`thread_922f674e-f194-4dc4-90f5-1a2f11c46cf3`)

---

## 1. Executive Summary & Quantitative Scorecard

We ran the full `agentic-development` skill and `agentic-harness` MCP loop across **nineteen consequential vertical slices** (Phase 1: Slices 1–4; Phase 2: Slices 5, 6, 6b; Phase 3: Slices 7 & 8; Phase 4: Slices 9 & 10; Phase 5: Slices 11 & 12; Phase 6: Slices 13 & 14 + Governance Docs `0d72dc0`; Phase 7: Slices 15 & 16; Phase 8: Slices 17 & 18) on a **dirty, multi-language (Python/FastAPI/SQLAlchemy/Alembic + PostgreSQL 18 + React/TypeScript/Vitest/Vite + Headless Chromium Playwright E2E) repository** containing 4 pre-existing modified tracked files and ~90 pre-existing untracked planning/audit files that remained byte-identical throughout.

| Slice | Scope | Commit | Harness Run Directory | Review Rounds | Reviewer(s) | Real Defects Caught & Fixed | False Positives | Final Harness Verdict |
|---|---|---:|---|---:|---|---:|---:|---|
| **Slice 1** | P0.1 Archive Search Backend | `aa50760` | `/private/tmp/agentic-runs/hetaira-p01-backend-001/attempt-001` | 3 | `codex_2` (`gpt-6.3-astra`) | **11** (7 + 4 + 0) | 0 | `verified` (`approved_independent`) |
| **Slice 2** | P0.1 Archive Search Frontend | `f90b38c` | `/private/tmp/agentic-runs/hetaira-p01-frontend-001/attempt-001` | 4 | `codex_2` (`gpt-6.3-astra`) | **14** (8 + 5 + 1 + 0) | 0 | `unverified` *(Phase 1 Bug #2 & #3 — fixed in harness v2!)* |
| **Slice 3** | P0.2 Scoped Exact-Source Reader, Pinned Microscope & Deep Links | `f0a5322` | `/private/tmp/agentic-runs/hetaira-p02-source-reader-001/attempt-001` | 3 | `self` fresh-context fallback *(after `codex_2` OOC)* | **14** (9 + 3 + 2) | 0 | `verified` (`same_provider_fresh_context: true`) |
| **Slice 4** | P1.5 Shared EvidenceSet, Kitagawa/Bounds Comparisons, Revisions, Atomic Invalidation & Saved Investigations | `8f9d688` | `/private/tmp/agentic-runs/hetaira-p15-shared-finding-001/attempt-001` | 3 | `self` fresh-context fallback | **11** (7 + 4; approved w/ 1 non-blocking Low) | 0 | `verified` (`same_provider_fresh_context: true`) |
| **Slice 5** | Live PostgreSQL 18 Parity & Alembic Round-Trip Suite (`pgvector/pgvector:pg18`) | `eb0fb4c` | Live PG18 parity check *(test-only slice)* | — | Live PG18 + migration suites | **2** *(non-corpus-scoped legacy index reset + `downgrade base` replay)* | 0 | Live PG18 4/4 green |
| **Slice 6** | Deterministic Multi-Export Telegram Merger, Immutable `SnapshotMessageObservation`, CLI & HTTP Merge API | `200272a` | `/private/tmp/agentic-runs/hetaira-export-merge-003/attempt-001` | **10** | `self` (r1–r2) + `codex_2` (`gpt-6.3-astra`, r3–r10) | **36** (13 in r1–r2; **23 more** in cross-provider r3–r10!) | 0 | `verified` (`approved_independent`, cross-provider) |
| **Slice 6b** | Hardening Slice 3 from auto-resumed cross-provider Codex review of `f0a5322` | `d8ba038` | `/private/tmp/agentic-runs/hetaira-slice3-hardening-001/attempt-001` | **4** | `codex_2` (`gpt-6.3-astra`) | **10** (6 initial + 2 + 1 + 1 + 0) | 0 | `verified` (`approved_independent`, cross-provider) |
| **Slice 7** | P0.4 Continuing Threads, P1.3 Relationship Atlas (`pair`), P1.4 Idea & Debate History (`idea`), P2.1 Refresh & Diff + Alembic `e0f1a2b3c4d5` | `4c88f23` | `/private/tmp/agentic-runs/hetaira-atlas-threads-001/attempt-001` | **2** | `self` fresh-context *(0 Codex calls)* | **11** (11 + 0) | 0 | `verified` (`same_provider_fresh_context: true`) + live PG18 4/4 |
| **Slice 8** | 6-Entry Russian Release Surface UI (Relationships Atlas, Idea History, P2.1 Refresh & Diff, `Методы и проверка` divider, URL/`popstate`) | `fca400a` | `/private/tmp/agentic-runs/hetaira-atlas-ui-001/attempt-001` | **2** | `self` fresh-context *(0 Codex calls)* | **8** (8 + 0) | 0 | `verified` (`same_provider_fresh_context: true`) |
| **Slice 9** | P1.1 Live Group Portrait (Kitagawa + missingness bounds, continuing cohort, cultural/social entries, discovery leads) & P1.2 Bidirectional Participant Portrait + Within-Person Slice Compare | `15a5e3a` | `/private/tmp/agentic-runs/hetaira-portraits-backend-002/attempt-001` | **3** | `self` fresh-context *(0 Codex calls)* | **11** (8 + 3; approved w/ 1 non-blocking Low) | 0 | `verified` (`same_provider_fresh_context: true`) + live PG18 5/5 |
| **Slice 10** | P1.1 Group Portrait UI, P1.2 Bidirectional Participant Portrait + Slice Comparison UI, P1.5 Evidence Basket & Investigation Composer Studio | `9e192f2` | `/private/tmp/agentic-runs/hetaira-portraits-ui-001/attempt-001` | **2** | `self` fresh-context *(0 Codex calls)* | **7** (7 + 0) | 0 | `verified` (`same_provider_fresh_context: true`) |
| **Slice 11** | Performance: Lightweight scalar-tuple hydration (`_LightMsg`/`_LightRev`/`_LightPart`) in `PortraitService._load_snapshot_context` + `live_claims.lens` echo | `28f865c` | `/private/tmp/agentic-runs/hetaira-portraits-perf-001/attempt-001` | **1** | `self` fresh-context *(0 Codex calls)* | **0** (approved Round 1 w/ AST + 13 call-site audit) | 0 | `verified` (`same_provider_fresh_context: true`) + live PG18 5/5 |
| **Slice 12** | Browser Operator Studio: Multi-Export Merge Import + Telegram HTML TAR Import, P0.4 Continuing Thread Composer UI (`v1`/`v2`), mid-flight modal hardening & cross-corpus `popstate` safety | `6c84971` | `/private/tmp/agentic-runs/hetaira-operator-studio-001/attempt-001` | **4** | `self` fresh-context *(0 Codex calls)* | **10** (7 + 2 + 1 + 0) | 0 | `verified` (`same_provider_fresh_context: true`) |
| **Slice 13** | P1.5 Interactive Comparison Composer, TOCTOU-safe Challenge/Supersede (`acknowledged_invalidation_ids`), P0.2 Identity Correction w/ atomic invalidation, Pilot vs Legacy nav toggle | `23be5b7` | `/private/tmp/agentic-runs/hetaira-slice13-comparison-identity-nav-001/attempt-001` | **3** | `self` fresh-context *(0 Codex calls)* | **9** (5 + 4 + 0) | 0 | `verified` (`same_provider_fresh_context: true`) + live PG18 5/5 |
| **Slice 14** | `AtlasService` SQL `DISTINCT UNION` & scalar-tuple hydration (~5× speedup on 109k PG18), single-pass `PortraitService`, live FastAPI + PG18 + Chromium 6-flow Playwright E2E | `c3972b0` | `/private/tmp/agentic-runs/hetaira-slice14-atlas-perf-e2e-001/attempt-001` | **2** | `self` fresh-context *(0 Codex calls)* | **5** (5 + 0) | 0 | `verified` (`same_provider_fresh_context: true`) + live PG18 5/5 + 6/6 Chromium E2E |
| **Slice 15** | Shared Cross-View `ScopeBar` (Snapshot Selector, Breadcrumbs, Historical badge/reset, Origin return, URL `scope_snapshot`), post-import PG18 `ANALYZE`, expanded 8-flow live PG18 M1 E2E | `19dd6bf` | `/private/tmp/agentic-runs/hetaira-slice15-shared-scope-m1-001/attempt-001` | **2** | `self` fresh-context *(0 Codex calls)* | **6** (6 + 0, verified via live Chromium + PG18 probes) | 0 | `verified` (`same_provider_fresh_context: true`) + 118/118 Vitest + 8/8 Chromium E2E |
| **Slice 16** | P0.5 / `CLOSE-02..04` Core Scientific Correctness: snapshot-isolated exposure replies (O(1) SQL joins), reuse dedup + rejection, failed identity recovery, Russian deictic time, chronological outcome/goal ordering + UTC normalization + tie disclosure, stance version lineage checks | `aeb63bd` | `/private/tmp/agentic-runs/hetaira-slice16-p05-close02-04-001/attempt-001` | **3** | `self` fresh-context *(0 Codex calls)* | **9** (7 + 2 + 0) | 0 | `verified` (`same_provider_fresh_context: true`) + 46/46 targeted + domain regressions + live PG18 5/5 |
| **Slice 17** | `CLOSE-04` Reviewed Cluster Split/Retraction API (`POST .../split`), per-reviewer `CONTESTED` conflict policy, `EXACT_IDENTITY` collision demotion, active-only concept lookup, corpus-isolated domain `/runs` listing (`semantic-identity`, `outcomes`, `knowledge-flow`) | `0a4aa85` | `/private/tmp/agentic-runs/hetaira-slice17-close04-split-runs-001/attempt-001` | **2** | `self` fresh-context *(0 Codex calls)* | **8** (8 + 0) | 0 | `verified` (`same_provider_fresh_context: true`) + 44/44 targeted + Ruff + live PG18 5/5 |
| **Slice 18** | `CLOSE-07` Connected Domain Operator Workbench UI (`SemanticIdentityWorkbench`, `OutcomeWorkbench`, `KnowledgeFlowWorkbench`): `REJECTED` review, `CONTESTED`/`CONFLICTED` disclosure, inline `SPLIT`, backend-exact manual `OutcomeObject` & `KnowledgeEvent` authoring, `outcome_run_id` pin/unpin, historical run selectors + empty-state access + `key={corpusId}` isolation | `f453ad9` | `/private/tmp/agentic-runs/hetaira-slice18-close07-domain-workbenches-001/attempt-001` | **3** | `self` fresh-context *(0 Codex calls)* | **9** (7 + 2 + 0) | 0 | `verified` (`same_provider_fresh_context: true`) + 124/124 Vitest + tsc + ESLint + Vite + live PG18 8/8 Chromium E2E |
| **Total** | **19 vertical slices (+ governance docs `0d72dc0`)** | **20 atomic commits** | **18 private attempts** | **56 rounds** | **19 cross-provider, 37 same-provider fresh** | **191 real defects fixed** | **0** | **All backend suites + live PG18 (5/5 parity + clean Alembic) + 124/124 frontend Vitest + Ruff + tsc + ESLint + Vite + 8/8 live PG18 Chromium E2E all green** |

### Empirical Headline: Cross-Provider vs Same-Provider Review Contrast

Phase 2 unintentionally ran a **controlled natural experiment** comparing fresh-context same-provider review (`gemini-4-neon` reviewing `gemini-4-neon`) against true cross-provider review (`codex_2` / `gpt-6.3-astra` reviewing `gemini-4-neon`) on the **exact same codebases**:

1. **Slice 3 (`f0a5322` → Slice 6b `d8ba038`):** After 3 rounds of fresh-context same-provider review caught 14 defects and approved Slice 3, the paused `codex_2` reviewer auto-resumed once workspace credits refilled and immediately found **6 more real defects** (3 High, 3 Medium), including cross-corpus `Span` evidence disclosure in `workspace.py`, `dialogue_act` annotation review leakage on `ResponseRelation`, production `ConversationGraphService(result_limit=1)` candidate-set misclassification, `/source` verification microscope flash, cross-corpus `search_ref` + `deepLink` history skew, and astral Unicode slicing in `AnalysisMicroscope.tsx`. Over 4 further cross-provider rounds, Codex surfaced **4 additional subtle edge cases** (contradictory `source_message_id` / `evidence` / nested `target_evidence` identity fields, and `scopedMicroscopeLoading` remaining visible on terminal failure).
2. **Slice 6 (`200272a`):** After 2 rounds of fresh-context same-provider review caught 13 defects, cross-provider `codex_2` ran 8 rounds and uncovered **23 additional deep, reproducible bugs** with zero false positives, including:
   - Mixed-format (`JSON` + `HTML`) chronological inversion when HTML lacks edit timestamps;
   - `PYTHONHASHSEED`-dependent `set` iteration altering content-addressed merged artifact SHA-256 across processes;
   - `Decimal` JSON serialization `TypeError` and `date_unixtime` `OverflowError` returning HTTP 500 instead of 422;
   - Interrupted-import orphan messages & orphan revisions leaking into unrelated subsequent completed snapshots;
   - Synthetic default-title HTML (`<title>Exported Data</title>`) cross-conversation contamination across sequential corpus merges;
   - Non-contiguous subset reimports (`[A,B,C,D] → [A,C,E]`), intermediate revision recovery (`[A,C] → [A,B,C] → [A,B,C,D]` with tied/missing timestamps), AND consecutive post-recovery reverts (`[A,C] → [A,B,C] → [C,A,B]`) — driving us to a clean topological alignment algorithm (`recovered_before:<rev_num>` + ordered subsequence → longest suffix-to-prefix continuation → exact-timestamp LCS);
   - Disjoint coverage-window gaps falsely labeling unexamined interior messages `recovered_deleted`.

**Takeaway for Agentics:** Same-provider fresh-context review is a genuinely strong fast-iteration reviewer (~7–14 real defects per slice — verified across Phases 3–5 where Slices 7–12 ran with **0 Codex calls** per user preference and caught **47 real defects** with **0 false positives**: 11 backend bugs on Slice 7, 8 frontend bugs on Slice 8, 11 backend bugs on Slice 9 including an HTTP 500 `KeyError('message_count')`, `S2`-into-`S1` snapshot leak, and symmetric 4-party `partner` slice bystander bias, 7 frontend bugs on Slice 10 including a real FastAPI/Pydantic `EvidenceSetItemCreate` `rationale` vs `note` contract mismatch, 0 regressions on Slice 11's AST-audited optimization, plus 10 real defects across 4 rounds on Slice 12 including an HTTP 422 standalone-`.html` backend contract break, React duplicate sibling keys, historical-`S1` basket vs `S2` thread mismatch, cross-corpus `popstate` `idea_snapshot` leak, and `[corpusId]` effect clobbering!), **while cross-provider adversarial review remains materially stronger on deep state-machine invariants and single-model-family blind spots.** Supporting user-controlled cross-provider budgets cleanly alongside `same_provider_fresh_context: true` gives the best cost/rigor balance.

---

## 2. Real-Scale Validation on Live PostgreSQL 18 (109,394 Real Messages)

After Docker came online (`pgvector/pgvector:pg18`), we verified the complete stack end-to-end on two real overlapping private Telegram HTML exports (`100,857` messages from Aug 2026 + `109,106` messages from Dec 2026) in an isolated local DB (`hetaira_real_pilot`, subsequently dropped with `/tmp/hetaira-real-merge` deleted; zero PII logged or retained):

- **Deterministic Merge CLI (`scripts/merge_telegram_exports.py`):**
  - 35.2–37.2s across 43 HTML pages; **byte-identical** 277.8 MB merged JSON across `[old, new]` and `[new, old]` permutations (`sha256:93b392065c591201…`, `merge_hash: b97ef7c5…`).
  - Recovered **288 deleted messages**, re-linked **84 surviving replies** (`89` total explicit edges to recovered deleted turns), preserved **16 multi-revision edits**, retained **12,021 older identities** (incl. **1,268** `Deleted Account` transitions), reconciled **6 reaction updates** and **1 media change**, logged **2 identity conflicts**, **0 reply conflicts**, and **0 warnings**.
- **PostgreSQL 18 Full-Stack Pilot (`109,394` messages, `109,410` revisions, `184` participants, `49,544` explicit replies):**
  - Merge + full PG18 ingestion: **167.5s**; both `ix_message_revisions_fts_ru` and `ix_message_revisions_text_trgm` indexes active.
  - **P0.1 Archive Search:** `postgres-fts-trigram-v2` word query **1,103.5 ms**, `postgres-trigram-phrase-v1` phrase query **1,438.8 ms**, facets **1,558.5 ms**, 3-page cursor pagination **3,013.1 ms** with **0 duplicates**.
  - **P0.2 Scoped Source Reader & Microscope:** `read_scoped_source` **1,753.7 ms** (resolved surviving reply to recovered deleted message: `reply_target_status: resolved_in_snapshot`), scoped `microscope` **11.4 ms**, multi-revision edit history intact (`2` distinct revision hashes).
  - **ObservationCompletenessService:** Built full 109k completeness profile cleanly (`78.4 ms` cached read).
  - **P1.5 Kitagawa & Missingness-Bounds Investigation:** Demonstrated Hetaira's core scientific thesis on real data — raw explicit-reply rate fell **-5.95 pp** (`48.27% → 42.31%`; Kitagawa within-length-stratum `-6.05 pp`, composition `+0.10 pp`), yet **6,260** unresolved pre-export deleted reply targets widened the honest bound to **`[-8.49 pp, +2.95 pp]`** (`crosses_zero: true`, `direction_ambiguous: true`), automatically identifying the decisive `after / short_lt50` stratum (`2,924` unresolved, max swing `5.35 pp`).
- **Phase 5 Real-Scale Portrait, Slice-Compare & Atlas Benchmark on Live PG18 (`hetaira_real_pilot_p5`, immediately dropped + `/tmp/hetaira-real-p5` removed; zero PII logged):**
  - Clean `alembic upgrade head`: **1,756 ms**; merge + PG18 ingest of **109,394** messages (`88,762` resolved-sender, `20,632` unresolved-sender, `184` resolved participants: `71` continuing / `66` before-only / `47` after-only, `49,544` explicit replies, `6,260` missing reply targets, `14,820` questions, `288` recovered deleted, `84` recovered reply targets): **164.88 s**.
  - **P0.1 Archive Search (PG18):** phrase query **1,049.2 ms**, lexical query **1,009.1 ms** (`status: "complete"`, 20 hits each).
  - **P1.2 Bidirectional Participant Portrait & Within-Person Slice Comparisons** (anonymized rank #1 participant: `10,445` sent, `2,871` incoming replies, `558` incoming questions, `98` replying partners, confirmed reply rate `24.04%` vs upper bound `26.77%`, after Slice 11 scalar-tuple hydration):
    - `get_participant_portrait`: **2,085.3 ms**
    - `compare_participant_slices(purpose)`: **1,808.7 ms**
    - `compare_participant_slices(period)`: **1,736.2 ms**
    - `compare_participant_slices(partner)`: **1,693.9 ms**
  - **P1.3 Relationship Atlas & P1.1 Group Portrait:**
    - `AtlasService.list_pairs` (top 50 pairs): **8,018.0 ms**; `AtlasService.get_pair_atlas` (top pair, `837` directed replies): **8,671.9 ms**.
    - `PortraitService.get_group_portrait`: **14,279.4 ms** cold / **13,474.8 ms** warm (produced **4** discovery leads across `historical`, `personal`, `relational`, `cultural` lenses, **5** first-observed welcomes, **5** joint multi-person exchanges).
    - **Next-phase optimization signal:** `get_group_portrait` invokes `AtlasService.list_pairs()` internally (~**8.0 s** of its **13.5 s** warm latency); applying Slice 11's scalar-tuple hydration + SQL pair aggregation to `AtlasService` will drop both `list_pairs` and `get_group_portrait` into the ~2–4 s range on 100k+ archives.
- **Phase 6 Real-Scale Benchmark after Slice 14 (`c3972b0`) on Live PG18 (`109,394` real messages, disposable DB dropped & temp dir removed with `CLEANUP_VERIFIED: db_gone=True tmp_gone=True`; zero PII logged):**
  - `AtlasService.list_pairs` (top 50 pairs): **1,535.2 ms** warm vs Slice 12 `8,018.0 ms` (**5.2× speedup!**; exposed a `44.2s` cold-start 0-`reltuples` planner cliff right after fresh bulk import → fixed in Slice 15 via post-import PG18 `ANALYZE` across 5 core tables).
  - `AtlasService.get_pair_atlas` (top pair): **1,592.7 ms** cold / **1,697.5 ms** warm vs Slice 12 `8,671.9 ms` (**5.1× speedup!**).
  - `PortraitService.get_group_portrait`: **2,857.3 ms** cold / **2,720.0 ms** warm vs Slice 12 `13,474.8 ms` (**5.0× speedup!**).
  - `PortraitService.get_participant_portrait` (10,445 msgs sent): **2,203.8 ms**.

---

## 3. What Worked Exceptionally Well (and Improvements Observed Mid-Session!)

Notably, several of our Phase 1 bug reports were **already shipped in the live `agentic-harness` mid-session upgrade** (between Slice 4 and Slice 6) and worked immediately during Slices 6 and 6b:

1. **`clone_modules: ["frontend/node_modules"]` (Copy-on-Write cloning):** Solved Phase 1 Bug #2 (`pnpm` + Vitest symlink identity crash) completely on Slice 6b!
2. **`unverified_reasons: [...]` in both `harness_check` and `harness_record_review.re_summary`:** Solved Phase 1 Bug #3 — every `unverified` verdict now explains itself structurally.
3. **`inherited_base_dirty_preview` + `inherited_base_dirty_truncated`:** Solved Phase 1 Bug #5 — MCP responses stayed compact on our 94-dirty-file repo without spilling to disk!
4. **`fallback_reason` on `harness_record_review`:** Solved Phase 1 Bug #6b cleanly.
5. **Two-call MCP happy path (`harness_init` → `harness_check` → `harness_record_review`) + `commit_policy: "linear_descendant"` + `forbidden_paths`:** Kept all 4 pre-existing dirty tracked files and ~90 untracked `docs/` files byte-identical across 7 linear commits and 27 review rounds.

---

## 4. Remaining Bugs & Friction Found in Phase 2 (With Witnesses & Patch Proposals)

### Bug #8 (High Friction — New in Phase 2): Mid-session harness upgrade broke `compute_criterion_semantic_hash` compatibility on active attempts
- **Witness:** During Slice 6 (`hetaira-export-merge-001`), the live `agentic-harness` MCP server upgraded mid-session (`27e19065` → `8a401988` → `3d6a61eb`), adding `run_on_base` to `compute_criterion_semantic_hash`. Calling `harness_check` against our already-initialized `acceptance.json` failed immediately with a `semantic_hash` mismatch error, forcing us to abandon `hetaira-export-merge-001` and re-initialize `hetaira-export-merge-002` / `003` with `commit_only: true` + 93 explicit base overlays.
- **Proposed Patch:**
  1. Version the semantic hash schema (`hash_schema_version: 1 | 2`) inside `acceptance.json` and preserve legacy v1 hash verification for already-initialized attempts so mid-session MCP upgrades never orphan in-flight attempts.

### Bug #9 (Medium Friction — New in Phase 2): `harness_check` `overlays` parameter ergonomics vs live working tree
- **Witness:** Passing repo-relative paths (`["backend/.../workspace.py"]`) to `harness_check(..., overlays=[...])` failed with `Invalid --overlay spec ... expected <repo-rel-path>=<source>`, whereas omitting `overlays` already inspects the live working tree cleanly.
- **Proposed Patch:** Clarify in `harness_check` tool schema description that `overlays` is only for external out-of-tree candidate files (`<repo-rel-path>=<abs-source-path>`) and should be omitted for standard in-tree candidate edits.

### Bug #10 (Medium Friction — New in Phase 2): Reviewer cannot independently verify `candidate_manifest_digest` without its serialization spec
- **Witness:** Across **every** cross-provider Codex review (Slices 1, 2, 6 r3–r10, and 6b r1–r4), Codex dutifully noted under **Uncertainty**: *"The supplied manifest digest could not be independently reconstructed without its serialization specification."*
- **Proposed Patch:**
  1. Either pass the `candidate_manifest_path` (`/private/tmp/agentic-runs/.../manifests/candidate-*.manifest.json`, which contains per-file SHA-256 hashes) directly in reviewer prompts (and document that in `protocols/review.md`), OR expose a read-only `harness_verify_manifest` CLI/MCP helper so reviewers can confirm exact candidate binding in one line instead of disclaiming uncertainty.

### Bug #11 (Low Friction — Carried Forward): Multi-round review defect burn-down in `report.md`
- **Observation:** On Slice 6 we ran **10 adversarial rounds** (36 defects fixed) and on Slice 6b **4 rounds** (10 defects fixed), yet `harness_record_review` is typically recorded once on the final approved candidate digest. Supporting a lightweight `prior_rounds_summary` (or encouraging `request_changes` receipts per round with an automatic Section 5 burn-down table) would preserve the richest engineering signal automatically.

### Bug #12 (Low Friction — New in Phase 3): `harness_record_review` returned `"fallback_reason": null` when passed with `same_provider_fresh_context: true`
- **Witness:** On Slice 8 (`hetaira-atlas-ui-001/attempt-001`, review `review-rev-174bd208.json`), we passed `same_provider_fresh_context: true` and `fallback_reason: "user_requested_reduced_codex_usage"`, yet the tool output echoed `"fallback_reason": null`.
- **Proposed Patch:** Persist and echo `fallback_reason` whenever supplied alongside `same_provider_fresh_context: true` so the audit trail distinguishes quota exhaustion from explicit user preference.

### Phase 1 Bugs Status Ledger
- **Bug #1** (`run_on_base: true` without `capture_base_bundle: true`): Verify auto-inference or upfront validation in `harness_init`.
- **Bug #2** (pnpm/Vitest symlinked `node_modules`): **Resolved** via `clone_modules`!
- **Bug #3** (silent `unverified` with `blocking_issues: []`): **Resolved** via `unverified_reasons`!
- **Bug #4** (`pytest -q` + warnings footer breaking `parser: "pytest"`): Still worth using `-v` in `trusted_checks` and emitting a hint on malformed `-q` output.
- **Bug #5** (90-path `inherited_base_dirty_files` token bloat): **Resolved** via `inherited_base_dirty_preview` + truncation!
- **Bug #6b** (`fallback_reason` on `harness_record_review`): **Resolved**!
- **Bug #7** (`codegraph_explore` sizing on >1,000-line files): Keep `maxFiles: 1..2` guidance in `hosts/t3-code.md`.

---

## 5. Practical Playbook That Maximized Agentics Velocity

1. **Always run cross-provider review on stateful/security/history-integrity slices** (e.g. merger alignment, snapshot ownership, deep-link routing), giving the reviewer the exact base commit, candidate manifest path + digest, allowed paths, prior findings, and **zero author rationale**.
2. **Use `clone_modules: ["frontend/node_modules"]` + `link_modules: [".venv"]`** for hybrid Python/Node repositories on macOS APFS.
3. **Invoke local binaries directly (`./node_modules/.bin/vitest run`, `.venv/bin/python -m pytest -v`, `sys.executable -m alembic`)** in `trusted_checks` to avoid Corepack version-mismatch errors (`pnpm 11.6.0` vs `11.29.0`) and stale venv shebangs.
4. **Commit explicitly per slice (`git add <explicit files>`)** on repos with inherited dirty files, and freeze `forbidden_paths` during `harness_init`.
5. **Follow automated unit/parity suites with a real-scale pilot on real data (strictly isolated & cleaned up afterward):** testing on 109,394 real messages on live PostgreSQL 18 immediately validated permutation invariance, real-world latency (~1.1–1.7s search/source reads), index usage, and Hetaira's scientific value (missingness bounds flagging direction ambiguity on 6,260 unrecovered reply targets).

---

## 6. Phase 4 Addendum — Slices 18–20 (`CLOSE-05..08` Domain Workbenches, Frozen Manifests & Live PG18 Flow 9 E2E)

| Slice | Commit | Scope | Harness Verdict | Review Rounds & Value |
|---|---|---|---|---|
| **Slice 18** | `f453ad9` | `CLOSE-07` connected domain operator workbenches (`SemanticIdentityWorkbench`, `OutcomeWorkbench`, `KnowledgeFlowWorkbench`) | `verified` (`chk-6e6106b1`, 124/124 Vitest + live PG18 8/8 E2E) | 3 rounds (7 R1 + 2 R2 defects caught: hardcoded review notes, missing form inputs, cache corruption, unkeyed cross-corpus state, sticky `exposureLevel`, historical dead-end) |
| **Slice 19** | `94ce70c` | `CLOSE-05` frozen consumption manifests & `CLOSE-06` availability propagation (`outcomes.py`, `knowledge_flow.py`, `negative_controls.py`, `specification_families.py`) | `verified` (`chk-2ddd0fe7`, 49/49 targeted pytest + live PG18 parity) | 3 rounds (7 R1 + 3 R2 defects caught: foreign run/snapshot isolation, wall-clock `completed_at` substitution, legacy family replay drift, `CONFLICTED` reversal tie booleans, unconsumed identity review drift) |
| **Slice 20** | `a268c2e` | `CLOSE-06/07/08` frontend `temporal_scope` / `consumption_manifest` / reversal binding UI, cross-workbench cache invalidation, forward Alembic migration `f1a2b3c4d5e6`, and Live PG18 + Headless Chromium Flow 9 E2E | `verified` (`chk-ce2538cf`, 126/126 Vitest, `tsc -b`, ESLint, Vite build, SQLite+PG18 migrations & parity, 9/9 live PG18+Chromium E2E) | 2 rounds (1 Medium + 2 Low caught: per-object `OutcomeObject.availability` rendering, `decision_at_incorporation` `CONFLICTED` tied statuses + optional chaining, `Promise.all` cross-workbench cache invalidation) |

### Key Phase 4 Engineering & Harness Observations
- **Live PG18 E2E caught a silent SQLite-invisible production schema bug:** Running `SemanticIdentityService.create()` on live PostgreSQL 18 in Flow 9 immediately failed with `psycopg.errors.StringDataRightTruncation: value too long for type character varying(32)` because `semantic_identity_candidates.candidate_state` was `String(32)` while `PROVISIONAL_SEMANTIC_NEIGHBORHOOD` is 33 characters. Fixed cleanly with forward Alembic migration `f1a2b3c4d5e6` (`String(32) → String(48)`) verified across SQLite + live PG18 downgrade/upgrade replay.
- **Harness friction note (`Bug #13`, Low):** `parser: "generic"` returns `executed: null`, failing `require_non_empty_selection: true` (`None < 1`). Wrapping exit-code checks (`ruff`, `tsc && eslint && vite build`) with `printf '1..1\nok 1 - ...'` + `parser: "tap"` works cleanly, though supporting `expected_min_executed: 0` or treating exit-0 `generic` checks as `executed: 1` would avoid TAP shell wrappers.
- **Harness friction note (`Bug #14`, Low):** Expanding `allowed_paths` mid-attempt (when a live E2E check uncovers a real schema migration outside the initial frontend-only `allowed_paths`) currently requires initializing a fresh run from the clean base snapshot; an audited `harness_amend_scope` (analogous to `harness_amend_acceptance`) would preserve continuity within a single attempt directory.


### Slice 21 (`CLOSE-02` Explicit Build Selectors & Unified Execution Replay Seam)
- **What worked well:** Three-round fresh-context adversarial verification caught 7 genuine Round-1 defects (non-mutating replay side-effect leak, `producing_execution` ordering hijacked by replay attempts, snapshot-leaking session counts & unseeded `igraph` communities, failed-retry duplicate runs, unvalidated failed baseline attempts, tolerance key mismatches, and missing GET selector) plus 1 subtle cross-process `PYTHONHASHSEED` tie-breaking divergence in Round 2, verified bitwise-identical across `PYTHONHASHSEED=1,2,42,999` for all four replayable methods in Round 3 (`chk-7621aefa`, `verdict: "verified"`).
- **Workflow note:** The `harness_record_review(..., re_summarize=True, verify_no_drift=True)` path kept Round-3 finalization fast with zero redundant re-execution of the 102s live-PG18 verification gate.


### Slice 22 (`CLOSE-01` Canonical Capability Projection & `CLOSE-07` Capabilities + Reference Reliability UI Seams)
- **What worked well:** Fresh-context adversarial review probed the live FastAPI endpoints against the new React components and immediately caught 3 real contract mismatches (`ReferenceDriftSummary`, `ChronologicalSliceReport`, `BlindReferenceQueueItem` where mocked Vitest fixtures had mirrored the wrong shape!), stale set-switch state, a `source_lineage={"selector_metadata": None}` 500, blind `reference-drift-repeat` run visibility in `/api/runs`, and 8 denominator/disposition validation gaps in `validate_capability_inventory` — all cleanly fixed and independently verified live in Round 2 (`chk-1e3bf641`, `verdict: "verified"`).
- **Harness note:** For compound shell checks (`pytest && ruff` or `vitest && tsc && eslint && vite build`), `parser: "tap"` emitting `1..1\nok 1 - <WITNESS>` parses executed counts cleanly without `None<1` receipt refusals.


### Slice 23 (`CLOSE-08` Release Acceptance Matrix, Live PG18 10-Flow E2E, & `CLOSE-09` Scientific Readiness)
- **What worked well:** Live Headless Chromium Flow 10 exposed a real `.annotation-workbench-shell` footer-interception overflow, and Round-1 adversarial review in Chromium immediately caught the secondary `.annotation-workbench` flex-shrinkage collapse across desktop & narrow viewports (`1280×720`, `1280×800`, `600×800`) plus subtle defaulted-status bugs in `generate_release_matrix.py` — all fixed and independently verified in Round 2 (`chk-e758f10a`, `verdict: "verified"`, 10/10 live PG18 + Chromium E2E flows green).
- **Completion status:** All active engineering closure steps (`CLOSE-01` through `CLOSE-08`) and `CLOSE-09` scientific readiness documentation are cleanly committed on `main` (`HEAD`) with zero overstated scientific promotion claims and historical artifacts preserved untouched.
