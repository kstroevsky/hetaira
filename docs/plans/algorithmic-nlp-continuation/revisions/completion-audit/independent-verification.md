# Independent forward verification — repair recheck

**Verdict: PASS with limits.** FWD-01 is resolved in the proposed plan. No further supported preservation or semantic forward problem was found. This verdict does not certify implementation completion, scientific promotion or acceptance of the complete proposal.

- Candidate SHA-256: `1efdfb10277e1421be446e10a5fac07dccedc4a27e4a452454959d68afb3c9e3`
- Locked base SHA-256: `05df592257be09b4b027c7e05b390ee271598fadf5028ccddb887ff64e089a96`
- Combined delta SHA-256: `91f263738c136e88769d791cba432e30c456e15edeeb830c799c42bd3d8f63c0`
- Repair delta SHA-256: `75ae420c0872707f5cf331041096768c86605f4b7a6469bae9308dec816a082d`
- Current target-ledger SHA-256: `58ee18df998d05f6889bc8e39fb3806db2a965b6634e1dd2f884542a6296e6d3`
- Previous candidate SHA-256: `5a6180e9dd7bf7fe6f07fc791829bf7f322754cf9f6ed69dc9e92193f392b346`

## Fresh preservation evidence

I independently reran `plan_guard.py verify` against the locked base, current root candidate, combined delta and current ledgers: **PASS**, exit 0, no errors or warnings. I also independently reconstructed and compared the text and ledgers instead of using a parent PASS result.

The current candidate equals the locked base with the single authorized proposal-status replacement plus the current appendix. The original appendix reconstructs the preserved review-1 candidate from that same base. Removing exactly the two accepted goal-ordering paragraphs from the current candidate restores the review-1 text. The combined delta equals the eleven original entries plus the single FWD-01 repair entry. The repair's source hash matches the archived first independent JSON report.

All 124 unamended original records are structurally identical; BASE-00-00 carries the authorized status amendment; ten closure records are added. Relative to review 1, **CLOSE-04 is the only changed requirement record**. The target retains 110 active, 25 deferred and zero superseded records. All 25 original deferrals remain identical and explicit. No retained original section moved or disappeared, and no unexpected text change was found.

The 113 text-bearing target records have exact payload/anchor coverage in their declared sections; the other 22 records are source-area metadata. Each of the ten new records equals its entire represented section. Only retained headings fall outside prose coverage. All current dependency IDs resolve, including the corrected CLOSE-08/09 extraction. Original formulas, numbers, type/enum blocks, ordered procedures, units, denominators, failure actions, A–F order, first-PR scope, scientific gates and deferred unlock conditions survive verbatim.

## FWD-01 resolution and semantic checks

[CLOSE-04, line 739](../../../../algorithmic-nlp-completion-plan.md) now explicitly applies the declared occurred-time/tie/conflict policy to EpisodeGoal ADD/END active-state projection and action validation, separately for human-declared and provisionally inferred goals. It prevents backfilled records from silently reactivating a goal ended later, retains append sequence as history, and validates historical END against eligible state at that event boundary. [Line 745](../../../../algorithmic-nlp-completion-plan.md) explicitly requires equal/out-of-order ADD/END acceptance, historical END validation, separate review levels, preserved records and conflict/unavailable reasons.

These obligations target the actual current code seams: `outcomes.py:462–472` validates END from append-ordered state; `:552–565` builds the active-goal view from append-ordered records; `:1136–1154` folds that order into separate confirmed/provisional sets. The repair closes the missing plan application and exit criterion. It does **not** claim that source behavior is already repaired. The prior reducer reproduction is retained in the archived first report and was not rerun.

I reran all five semantic passes across the current full plan: delta coverage, unchanged-contract preservation, deferred/negative controls, cross-interface consistency and standalone feasibility. No further supported problem was found. Snapshot and endpoint gating, identity-version compatibility, failed-build recovery/replay, event/review counting, reversible reviewed grouping, live views versus immutable consumed state, typed API/UI delivery and applicable release gates remain coherent. Goal chronology is distinct from review/source availability: CLOSE-05 freezes membership and aggregation policy, while CLOSE-06 still requires actual availability at a historical prediction boundary. Backfill cannot become evidence that a later review was observable earlier. Tie/conflict choices remain declared/versioned implementation policy rather than newly invented constants.

No deferred challenger or generative/composite/causal/calibration-dependent layer is activated. Concrete development-chosen eligibility and protocol values remain governed by the original freeze procedures; the plan need not invent them now. The proposal's implementation and scientific-evidence claims remain explicitly separated.

## Evidence limits and write scope

All 125 original IDs remain represented in the qualified requirement matrix. All 215 source-file hashes in `fresh-checks.json` still match current files, and its referenced logs exist. The nine relevant backend/frontend files inspected in the first review are unchanged; goal writer/payload/reducer code was freshly reread. Existing test, build, migration and domain reproduction reports retain their stated scope and limitations.

This review reran the preservation guard and custom text/ledger/coverage/hash checks. It did not rerun application suites, migrations, PostgreSQL, browser workflows, current heavy/replay/operator/local-model gates or independent scientific annotation/evaluation. Those remain implementation/release/maturity evidence obligations. Only `independent-verification.json` and `independent-verification.md` were updated; archived reports and all input artifacts were retained.
