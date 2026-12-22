# Hetaira · What survived the second review

20 December 2026 · Engineering addendum to [the checkpoint handoff](hetaira-handoff.md) · [Research and vision](hetaira-discovery.md) · [Current proposed plan](hetaira-development-plan-reviewed.md#evidence-before-interpretation)

**Resume the server search slice.** Use the existing draft in backend/src/prometheus_observatory/archive_search.py. The new review adds evidence and planning documents. There are no new production fixes, commits or approvals. For a fresh agent use this addendum and the previous handoff together. The original implementation sequence and gates still apply in the reviewed plan. The historical dates inside that copied plan identify earlier layers.

## Check of the previous report

| Statement | Fresh result and qualification |
|---|---|
| The prior deliverables exist and preserve the original | All sixteen hashes in [the previous state file](plans/portrait-revision/state.json) matched. The prior guard output replayed byte for byte. The original 263 lines are a byte prefix and all 176 source records match. They index nonblank lines including headings, table separators and clauses. They do not measure feature or requirement completion. |
| Fifteen vision decisions, fourteen packages and six additions | Verified V01–V15, P0.1–P0.5, P1.1–P1.6 and P2.1–P2.3. Verified six additional sections and the prior forward repair record. The original package set survives. This says nothing about whether the work was shipped. |
| The audit and development chats implied continuity | The product work is still at P0.1. Main points to 9450f414679c4eeb82ba84532b1105cbb39b11e9. The inherited four-file diff and untracked draft match the prior handoff hashes. No other worktree was listed. No remote refresh performed. The draft, original product plan and subsequent documents remain untracked and need explicit inclusion if moving to a fresh checkout. |
| Existing functionality | CodeGraph and repository search found the draft exercised by diagnostics. The production corpus search still calls HybridRetriever at backend/src/prometheus_observatory/api.py around 1655. The main React filter still reads loaded messages at frontend/src/App.tsx around 72. WorkspaceService.messages defaults to 200. Its microscope resolves the latest membership by message ID. No first-release acceptance evidence found. |
| SQLite search and test claims | Original probe reproduced. All three tests in backend/tests/test_retrieval_planner.py passed. Those tests cover the existing route's underlying retriever and planner, not the new service integration. Ruff still reports SIM102 at 262 and E501 at 552, 644 and 797 in the draft. No change was made to hide these failures. |
| Mathematical example | (72 + 2)/100 = 74% and (9 + 27)/100 = 36%. Both context-specific rates improve by ten percentage points. At equal weights they change from 50% to 60%. The earlier decomposition gives +10 points within contexts and −48 from composition, totaling −38 points. This is an invented example. |
| Research | CreativeTrace is a December 4 preprint about meeting transcripts. Later advocacy can be miscredited in its task. GroupMemBench uses constructed English workplace conversations. CIG measures conversational information gain in moderated settings. [Anthology](https://doi.org/10.1145/3772363.3799062) appeared in CHI 2026 Extended Abstracts. Its abstract provides a design precedent, not a validation study of Hetaira. Kenny and Albright motivate relational contrasts. Kitagawa provides the two-rate decomposition. None validates an automated portrait on the target archive. |
| Independent verification | The earlier review describes its own successful forward check. The new revision has a separate base, delta, guard and verifier record under [portrait-recheck](plans/portrait-recheck/review.md). These are checks on a proposal. |

## Additional executable evidence

Run from the root with the backend environment. CodeGraph comes first for code exploration. The diagnostic uses a temporary SQLite database created from model metadata and synthetic Telegram JSON. It never opens the operator database. No private message was needed.

```sh
codegraph explore "ArchiveSearchService HybridRetriever WorkspaceService search_corpus App.tsx"
PYTHONPATH=backend/src backend/.venv/bin/python docs/plans/portrait-revision/probe.py
PYTHONPATH=backend/src backend/.venv/bin/python docs/plans/portrait-recheck/challenge.py
backend/.venv/bin/python -m pytest -v -p no:cacheprovider backend/tests/test_retrieval_planner.py
backend/.venv/bin/ruff check --output-format concise backend/src/prometheus_observatory/archive_search.py
```

[The stronger probe](plans/portrait-recheck/challenge.py) compares identities against imported database membership and [records the result](plans/portrait-recheck/observations.json). It checked that the marked message was outside the first 200, then retrieved its original revision under phrase mode with the lexical cap set to one. The two channels have distinct bounds. This cannot establish exhaustive lexical retrieval. It recovered the same 203 tied identities in order using pages of 19 and 100. All 204 expected inflection matches were recovered across pages. It checked the absent result really had zero hits, literal wildcard text, changed-query restart, cross-corpus snapshot rejection and the old marker after an edit. These are service calls. The main search UI still cannot reproduce the behavior.

## New observations to convert into regression cases

| Priority and trigger | Observed behavior | First action and acceptance |
|---|---|---|
| Search · canonical Unicode variants | A stored Ё matched the composed query. Е followed by the combining diaeresis returned zero for the same visible phrase. | Normalize both sides consistently, bind the policy to the cursor, and check original stored offsets after emoji. Test both supported databases. Preserve meaningful е/ё distinctions. |
| Search · blank query with inverted dates | Returned empty_query because the early return precedes date-order validation. | Validate the range before the blank response. Exercise empty, bad range and no matches independently. |
| Search · tokenless query with forced scan cap | With the diagnostic temporarily limiting the scan to three rows, status correctly remained partial but the message described only the substring fallback. | Preserve both reasons through the typed client. Confirm that a partial zero-result page cannot be read as no such evidence. This was an injected limit, not a scale result. |
| Evidence · normalized source | The JSON parser stores canonical composition and LF line endings. HTML also trims and filters lines. Exact stored text and the exported source can differ. | Distinguish revision fidelity from raw-export fidelity. Check text.py, importers/telegram.py and importers/telegram_html.py. Preserve raw provenance, selection offsets and the actual transformation. |
| Reception · same text with a new reaction | In the synthetic JSON reimport the new snapshot reused the same revision. The incoming list contained one reaction and Message.raw_metadata still held an empty list. | Inspect importers/service.py around 251–270 and 384–405. Existing messages are reused and text hash drives revision appends. Avoid a reception finding based on this field across imports. Verify the import-specific source separately or state that the field is unavailable. Test HTML independently. This result does not establish loss of the original export. |

**Commit boundaries.** First add focused assertions and fix the search semantics with a typed API. Then wire the Russian client and scope handling. Next prove an old-source link from a fresh session. Finally save one comparison and shared interpretation, then demonstrate atomic correction in both live views with historical replay. Run case selection and applicable audit work alongside these steps. Metadata beyond text is a dependency only for cases using it. Do not start a universal metadata migration, graph rewrite or model deployment on the strength of the probe.

## Checks still outstanding

PostgreSQL was not run. No local server executables were on PATH and Docker's socket was unavailable. The regular Chrome extension was unavailable in this chat. No other profile was launched. The [standalone fictional demonstration](plans/portrait-recheck/reading.html) passed [local jsdom state and arithmetic checks](plans/portrait-recheck/check-reading.cjs) across nine readings and twenty-one weight settings. Layout and interactive browser QA are unverified. No full-suite, migration, production load, real-person evaluation, private archive analysis or current scientific promotion is claimed.

Keenable's requested tools were again absent from this session. The built-in web service returned decoding errors. This pass used direct primary sources, proceedings, paper HTML and PDF text plus OpenAlex and Crossref. The [research notes](hetaira-discovery.md#what-the-literature-changed) distinguish full text from abstract-level leads. No unavailable full text blocks the proposed work.
