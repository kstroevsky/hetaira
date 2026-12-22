# Hetaira engineering handoff · 20 December 2026

## Start here

Resume **P0.1 archive search** in /Users/kstroevsky/Desktop/dev/hetaira. The last development chat failed during inspection. Its broker errors concerned that session. Shell access, CodeGraph and an isolated SQLite probe worked in this review. Read [the expanded plan from the execution appendix](hetaira-development-plan-expanded.md#resume-the-interrupted-search), then the inherited P0 acceptance sections and [vision](hetaira-vision.md). No chat is required to start.

This review delivered documents and a synthetic diagnostic. It did not integrate the draft, alter application files, migrate the local database, run product browser tests or approve a release. The reader-facing milestone is still open. Keep the current task's scope in mind before executing implementation.

## Authority and provenance

- [Develop a new Hetaira vision](codex://threads/01a23664-9409-7321-b1e4-c2d7b1e46060) established broad group and individual insight, with intellectual history as a major lens. The earlier preview used invented characters. Never use those excerpts as pilot evidence.
- [Create Hetaira development plan](codex://threads/01a237f7-ace6-70c3-81fd-6f72f3f36d41) created and refined [the working product plan](hetaira-development-plan.md). The second pass added eleven case prompts, stronger replay and navigation tests, a shared claim in two views, and independent uncoached use. The file says proposed. The subsequent implementation request explicitly prioritized it. The expanded copy adds proposals and preserves its complete text. Do not silently promote the new additions.
- [Continue Hetaira development](codex://threads/01a23843-b8c4-76c2-9405-dfb2c1bb1f8e) asked for CodeGraph, incremental implementation, meaningful commits and product-fit checks. Two turns interrupted, a later reply reported broker failure, and the final failed turn inspected searches, contracts and tests. No completed product commit was found. Do not infer authorship of the untracked draft from its presence.
- [Audit remaining Hetaira work](codex://threads/01a0e6d0-b94b-78f0-9c22-b1913d383a76) corrected an earlier overstatement. Live append-only review views can change. Freeze what a derived analysis actually consumed. See [audit](algorithmic-nlp-completion-audit.md), [independent reproductions](plans/algorithmic-nlp-continuation/revisions/completion-audit/domain-independent-review.md) and [CLOSE proposal](algorithmic-nlp-completion-plan.md#completion-audit-and-remaining-delivery-steps).
- [Continue algorithmic NLP plan](codex://threads/01a0e44f-a1b6-7390-99aa-a39d7789714d) concerns the older foundation. The [frozen analytical plan](algorithmic-nlp-continuation-plan.md) hash is 05df592257be09b4b027c7e05b390ee271598fadf5028ccddb887ff64e089a96. Its 100 active and 25 deferred ledger entries are separate from product-plan records. The closure proposal adds ten tracking entries including its scope. Neither the old 22-area coverage report nor the 37 provisional capabilities measures the current product milestone.

## Preserve this checkout

Observed main at 9450f414679c4eeb82ba84532b1105cbb39b11e9, 147 ahead of the local origin/main tracking ref, one worktree. No fetch. Inspect again before edits. In an indexed checkout use CodeGraph first for code questions. Never reset, clean or stage everything. A fresh clone will miss critical untracked files. Preserve this checkout or transfer those files explicitly through an authorized local channel.

| Material | Observed state |
|---|---|
| backend/src/prometheus_observatory/capabilities.py and backend/tests/test_capabilities.py, test_reasoning_graph.py, test_stance_trajectories.py | Existing tracked diff +70/−6. SHA-256 of git diff --binary was fbaad15b039fe6179eb8e09108f1c111d02eab6bb4fd55c147acd56019638ba4, matching the archived inherited.patch. Preserve these review/provenance regressions separately. |
| docs/algorithmic-nlp-completion-audit.md, docs/algorithmic-nlp-completion-plan.md and docs/plans/algorithmic-nlp-continuation/revisions/completion-audit/ | Existing untracked proposal and evidence. No automatic acceptance. |
| docs/hetaira-development-plan.md | Existing untracked working base. SHA-256 2c6e7bf680a7f947688621869e9bc81d8680d7bb9e89431e23dbc13fcb483113. Exact copy in plans/portrait-revision/base.md. Resolve its relative links from docs/. |
| backend/src/prometheus_observatory/archive_search.py | Existing untracked draft. SHA-256 7350adfd2d74c4d177c940234a4f49dd7b4f353b871f7246e88947ff43a19e75. Inspect drift before acting. |
| Current review | docs/hetaira-vision.md, docs/hetaira-development-plan-expanded.md, this file and docs/plans/portrait-revision/. Keep separate from application commits. |

## Reproduce the checkpoint

Run commands individually from the repository root. The probe creates a temporary database and imports synthetic messages derived from the tracked Telegram fixture. It prints observations. Turn them into assertions before claiming regression coverage.

```sh
git status -sb
git log -5 --oneline
git diff --stat
codegraph explore "ArchiveSearchService search_corpus HybridRetriever WorkspaceService App"
PYTHONPATH=backend/src backend/.venv/bin/python docs/plans/portrait-revision/probe.py
backend/.venv/bin/ruff check backend/src/prometheus_observatory/archive_search.py
backend/.venv/bin/python -m pytest -q backend/tests/test_retrieval_planner.py
```

Fresh [probe](plans/portrait-revision/probe.py) output on this draft was one participant facet, late phrase “📗 редкая книга”, 100 first-page inflection hits, 203 tied rows with 203 distinct IDs, changed-query restart, old/new phrase counts 1/0, and empty_query, complete, partial. The absent-query check printed status only. Verify zero returned hits explicitly. The inflection check did not establish full recall. Fresh Ruff failed SIM102 at 262 and E501 at 552, 644 and 797. The last pytest command passed all three legacy tests in this review. These exercise legacy behavior and planner boundaries, leaving draft integration unverified. The Makefile refers to a root virtual environment. The successful commands above used backend/.venv.

## Where the work stopped

| Package | Existing leverage | Missing proof or next dependency |
|---|---|---|
| P0.1 | ArchiveSearchService.facets and search_page, snapshot joins, two modes, filters, context hash and cursor, PostgreSQL and bounded SQLite branches | No production caller found. api.py around 1654 still invokes HybridRetriever. App.tsx around 72 filters the loaded sender/text list. Topbar.tsx filter has no handler. Add typed backend and tests before frontend wiring. |
| P0.2 | WorkspaceService.messages defaults to 200. microscope around 113 selects latest membership by message ID. App caches microscope by message ID. | Pass scope end to end. Preserve unresolved sender names and exact span/revision, reply and surrounding context. Existing message navigation cannot prove historical replay. |
| P0.3 | Eleven prompts and an approximately twelve-case rubric | No completed operator case review established. Confirm archive and authorized people before collection. Existing local archive presence is insufficient. Work on public fixtures in parallel. |
| P0.4 | Segmentation, native replies, inferred dialogue graph, reviewed candidates | No demonstrated durable overlapping thread view with long-gap correction and pinned prior membership. |
| P0.5 | Versioned dependencies, exact spans, review records, audit reproductions | Treat consumed failures as open until a regression demonstrates the fix. Follow the claim-specific fallback table. |
| P1.1–P1.2 | Descriptive Overview, identity provenance and domain workbenches | No demonstrated shared reviewed finding across both portraits. Prove one correction and preserved saved view before expanding layouts. |
| P1.3–P1.4 | Interaction, stance, knowledge, outcome and identity records | Need linked pair comparisons and a branching recurring debate. Validate attribution, coverage, target versions and chronology separately. |
| P1.5 | Finding, Hypothesis, RetrievalTrace and planner schemas | No demonstrated end-to-end challenge, immutable save, reopen, live invalidation and independent investigation. BoundedPlannerRuntime.validate checks plan budget. Do not assume an executing research assistant. |
| P1.6 | Local gateway and plan validation | Separate sequencing approval, operator opt-in, installed pinned model and passed manual proof required. No authorization inferred. |
| M1 and P2.1–P2.3 | Documented acceptance scenarios | No verified real release, refresh evidence, deeper atlas demand or benchmark win. Retain the manual release path. |

## First implementation review

Read archive_search.py around 153–199, 200–310, 312–459, 525–686 and 695–824. Compare with retrieval.py, schemas.py, api.py, workspace.py, frontend/src/api/client.ts, types.ts, App.tsx, Topbar.tsx, App.test.tsx and backend/tests/test_retrieval_planner.py. PostgreSQL indexes already have migration definitions in a0227985f3fc_foundation_0_2_evidence_state.py around 336. Check actual schema, validity and query plans on a test database before adding any index.

- Draft defaults include page size 20, lexical bound 2,000, phrase bound 5,000 and SQLite scan bound 250,000. These are implementation observations. The merged channels can exceed the lexical cap. A PostgreSQL cap-plus-one count is a lower bound. SQLite retains phrase matches in message-ID scan order before sorting by time. Verify and disclose the bounded selection order.
- SQLite lexical scoring considers overlapping terms and can tokenize twice per page. PostgreSQL uses Russian plainto_tsquery and a separate escaped substring query. Check multiword semantics, folded Unicode matching, original span mapping, and determinism across process hash seeds. Python set iteration can affect floating point summation. Check PostgreSQL's unscoped MessageRevision count and name-only index detection. Neither proves scoped index completeness.
- Search currently labels missing participants as system. Reuse workspace sender handling. The empty-query path precedes the date-order check. A tokenless fallback can overwrite a truncation explanation. Validate malformed cursor shapes and snapshot disappearance. Compare old evidence after a participant display-name change.
- Context hash includes ordered hit identities, rounded scores and filters. A hash cannot reconstruct missing candidates. Persist exact membership or sufficient reconstruction inputs when saving a negative search. A trace contains raw query text, page references and a binary coverage field. Keep it local, audit transaction ownership and do not read that field as recall. Check for query leakage in request paths and logs.
- Protect review-event identity and chronology before counting reuse. Address future replies, unresolved relative dates, incompatible cluster versions, failed-run retry, backfilled events and goals, rejection after merge, and duplicate reuse confirmation on consumed paths. See the audit for triggers. Never make missing matches into negative observations.

## Verification and release

For backend work run the focused SQLite suite first, then the full repository checks in Makefile and .github/workflows/ci.yml, using the repository environment and pinned frontend package manager. Test PostgreSQL on an isolated migrated database. Exercise index absence, stale context, scope isolation and migration replay. Check the actual pilot database schema read-only before any migration work. The older local SQLite file observed in the vision review lacked later domain tables. Do not assume it is current or upgrade a private store during fixture tests.

Use the regular connected Chrome extension for interactive localhost QA. If unavailable, report it. Use configured runners for repository browser suites and a clean session for the release test that explicitly requires one. Exercise a stale request, deep-link reload, Back, keyboard focus, historical edits, conflict and rollback through real routes. Keep private data out of screenshots and shared reports. The earlier 375 backend and 41 frontend passes are historical audit results. No current PostgreSQL, browser, heavy gate, human pilot or full-suite pass is claimed here.

At each checkpoint record the precise commit or dirty hashes, next failing scenario, commands and outcomes, skipped checks and reasons, local configuration assumptions, and the next smallest user-visible result. Commit only intentionally reviewed files when implementing. If blocked by a pilot decision, continue independent synthetic work. The next demonstrable outcome is a real server-backed Russian search that finds a marked message beyond the workspace and opens its original revision after an edit.
