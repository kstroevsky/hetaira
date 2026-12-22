# Verification of the second Hetaira proposal

20 December 2026 · [Current candidate](../../hetaira-development-plan-reviewed.md#evidence-before-interpretation) · [Research](../../hetaira-discovery.md) · [Application evidence](../../hetaira-recheck.md)

## Authority and change boundary

The user requested further verification, papers, prototypes and improvements. The latest verified proposal was used as the locked input. No proposal was promoted. The SHA-256 of [the prior plan](../../hetaira-development-plan-expanded.md) and [locked copy](base.md) is b3373add5a7ff393e6ab3bc1a73b925260ecf3a930d13af50f50415ef164c53e. Resolve links from docs/ for the locked copy. The prior [guard result](../portrait-revision/verification.json) was independently replayed as [prior-replay.json](prior-replay.json) with byte equality. All sixteen prior file hashes matched.

The [base ledger](base-ledger.json) has the 182 inherited records from the previous target. The outer envelope points to the new locked input and retains the earlier canonical hash separately. No inherited requirement record was reclassified. [Line index](line-index.json) covers all 200 nonblank lines of the 305-line input, including prior additions. These are structural records of varying granularity. Counts describe the preservation index. They do not prove one record per independent requirement or one test per claim.

## Semantic checks

| Delta | Added section and review decision |
|---|---|
| Check-A | Evidence before interpretation. Search normalization and typed failure semantics flow into exact stored selection, raw export provenance and metadata availability. A text-only result remains possible when reaction history is missing. |
| Check-B | Separate the parts of a conversation. Attribution, reply, membership, recurrence, joint participation and ordering each need their own evidence. Overlap and unknowns survive. |
| Check-C | Make the portraits testable. The optional reading tasks share cases. The original owner review, nondebate example, three investigations, pair, two cross-lens results and six perspectives survive. |
| Check-D | Test inference under missing evidence. Rates require defined opportunities. Bounds are logical sensitivity limits. Membership and selection changes cannot silently become individual changes. A previously unseen old event cannot leak into predictions. |
| Check-E | Account for the reader and the cost. The uncoached walkthrough, manual release and blind reference effort remain separate. The additional diagnostic is synthetic. Preserve first-pass failures and unresolved decisions. |
| Check-F | Conditional experiments after the manual path. Work stays deferred to the relevant evidence and approvals. No authorization for model use, scientific promotion, causal inference or external transfer. |

**Preservation.** The previous plan is an exact byte prefix. The [appendix](appendix.md) contains only additions. The [delta](delta.json) maps each to an allowed heading, an anchor, a status and inherited dependencies. The [guard](verification.json) reports no removals or moves. The builder checks full record equality, allowed local changes, dependencies, complete anchors and exact construction. During construction, its byte check caught blank-line and terminal-newline handling before candidate publication. Both were corrected in the builder and the candidate was reconstructed from the locked input.

**Counterexamples.** One approval does not collapse competing judgments. An author accepting a story is not independent reference evidence. Forwarding or repeating a claim does not prove a position. A late advocate need not be the first speaker. A role, membership or reaction absent from the source remains unresolved. The [math check](comparison.py) confirms the earlier mix reversal and the new unresolved-outcome example by exact arithmetic. Neither example measures a private community.

**Operational limits.** The [diagnostic](challenge.py) ran against the untracked draft in this checkout. The [observations](observations.json) are separate from accepted behavior. The [prototype](reading.html) is self-contained and scripted. The [logic check](check-reading.cjs) uses installed jsdom with no separate browser launch. These checks do not prove Chrome layout, application wiring, PostgreSQL, scale, reader demand, attribution on real messages or model validity.

## Replay

From the repository root, run the following separately. The builder writes the candidate, target ledger and working phase, so use a disposable copy for a full rebuild. The guard alone is sufficient for checking the delivered pair. The repository's frontend dependencies and backend virtual environment are needed for the examples.

```sh
python3 ~/.codex/skills/lossless-plan-evolution/scripts/plan_guard.py verify docs/plans/portrait-recheck/base.md docs/hetaira-development-plan-reviewed.md --base-ledger docs/plans/portrait-recheck/base-ledger.json --ledger docs/plans/portrait-recheck/target-ledger.json --delta docs/plans/portrait-recheck/delta.json --out /tmp/hetaira-portrait-recheck.json
python3 docs/plans/portrait-recheck/comparison.py
node docs/plans/portrait-recheck/check-reading.cjs
PYTHONPATH=backend/src backend/.venv/bin/python docs/plans/portrait-recheck/challenge.py
```

## Independent forward review and disposition

The first independent review found a missing standalone probe contract and ambiguous interval wording. It also recommended correcting the translation of Oleg's statement and clarifying deferred dependencies. The [repair record](forward-repair.json) binds these to the earlier candidate. The original source, [previous appendix draft](initial-appendix.md) and [initial delta](initial-delta.json) remain available. The final candidate was built from the locked previous proposal plus the corrected additions. No inherited paragraph changed.

Independent reviewer Arendt reported **PASS** on SHA-256 `5c0ceb23c21c2b0f404f9b7555279cfaad2545238eab8d62eb610413ae608cd2`. The reviewer checked the interval endpoints against 14,161 combinations, reproduced the SQLite observations and prototype logic, confirmed both blockers and both recommendations resolved, and reported rejection of all twelve deliberate negative controls. These are review results, distinct from the application test suite. Final guard and semantic checks passed. All 182 inherited records preserved. Six additions, 182 active, six deferred, zero superseded, no unauthorized differences. The [state file](state.json) records the digests. This is a verified proposal pending acceptance.
