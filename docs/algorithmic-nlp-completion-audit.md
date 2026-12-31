# Continuation completion audit

Reviewed 2026-10-10 against HEAD `9450f414679c4eeb82ba84532b1105cbb39b11e9` and the four inherited uncommitted files. The frozen canonical plan has SHA-256 `05df592257be09b4b027c7e05b390ee271598fadf5028ccddb887ff64e089a96`. This is an implementation/evidence audit, with a [proposed completion plan](algorithmic-nlp-completion-plan.md); it is not a scientific promotion or a declaration that the proposed steps have been implemented.

The system has substantial functioning coverage across A–F. The remaining work includes concrete domain correctness defects, missing operational/API paths and incomplete current release evidence. All [125 original ledger records](plans/algorithmic-nlp-continuation/revisions/completion-audit/requirement-matrix.json) were reconciled; the [39 active continuation obligations](plans/algorithmic-nlp-continuation/revisions/completion-audit/requirement-matrix.md) have a readable evidence matrix. The original 100 active records include 61 inherited/source-area/baseline records and 39 continuation obligations; they are not 100 independently delivered features. The 25 deferred records remain intentional scope exclusions.

## Corrected interpretation of the previous audit

The earlier P0 conclusion that growing outcome/knowledge payloads inherently violate immutable analytical replay was too broad. Their workbenches are live append-only operational records. Old endpoint versions remain pinned, and immutable stance artifacts replay properly. Negative controls already hash consumed knowledge-event membership before cache lookup. That is substantive achieved behavior. The completion requirement is to freeze actual consumed event/review/goal state at analytical boundaries, not to freeze all human review endpoints or replace the existing workflow.

The earlier claim of unresolved capability dependencies was also too strong: all current dependency references resolve when canonical requirement IDs and runtime child IDs are considered together. The remaining obligation is an explicit consistency validator across that combined namespace.

An old verification report can remain valid historical evidence. `algorithmic-nlp-verification.json` describes the earlier 22-area roadmap and producer versions; it cannot describe the current continuation's completeness. Preserve its historical scope and create a separately generated current report. Similarly, runtime scientific lifecycle counts are declared metadata, not independently proved scientific achievements.

## Confirmed remaining correctness and workflow issues

The independent review reproduced five correctness defects and a semantic-review reversal gap. Parent review checked the implicated source paths and independently reproduced another event-counting ambiguity. These are bounded, recoverable defects in provisional results/operational workflows; no source corruption, irreversible loss or actual scientific promotion was demonstrated. Medium/P2 severity is appropriate. Detailed reproduction descriptions and exact locations are in the [independent domain review](plans/algorithmic-nlp-continuation/revisions/completion-audit/domain-independent-review.md).

| Finding | Verified trigger and consequence | Completion step |
| --- | --- | --- |
| Frozen knowledge scope leaks | Import a later new participant's native reply to an old introduction. The old run reads an out-of-snapshot reply; UNKNOWN denominator changes from 2 to 3 and its reuse rate from 1 to 2/3. `knowledge_flow.py` reads corpus-wide native relations without source snapshot membership at the exposure boundary. | CLOSE-03 |
| Relative-time exact identity is unsafe | “Красный план нужен сегодня.” on different dates receives the same accepted exact identity. The key keeps temporal words but does not resolve their reference date or abstain on that unresolved context. | CLOSE-03 |
| Backfilled outcomes misstate current status | Append reached, then reversed, then record an earlier reached event. The outcome view follows append order and reports reached; incorporation checks follow event time and still see reversed. Goals use a similar append-order state rule and need the same declared ordering distinction. | CLOSE-04 |
| Identity-version mismatch becomes a negative observation | Freeze stance, revise its cluster with unchanged members, and supply exposure under the new cluster version. The temporal control remains available but its effect changes from 1 to 0 because target versions no longer match. Same identity run is insufficient common support. | CLOSE-03 |
| Failed identity build cannot recover normally | Inject a failure after a committed identity stage, remove it, and request identical inputs. `SemanticIdentityService.create` returns the matching failed run rather than executing recovery. | CLOSE-02 |
| Rejected equivalence has no usable reversal/conflict workflow | Confirm a candidate merge, then reject it. Candidate uncertainty becomes rejected while accepted reviewed grouping persists. Review supersession versus competing judgments needs a declared policy and a supported reviewed split/retraction operation. Old history should remain intact. | CLOSE-04, CLOSE-07 |
| Reviewing a reuse can inflate repeat counts | A manual confirmed REUSED record on an existing deterministic source span increases repeat uptake from 1 to 2 without a new occurrence. The API does not distinguish another review of an event from another event. The ambiguity is reproduced in [machine-readable evidence](plans/algorithmic-nlp-continuation/revisions/completion-audit/duplicate-uptake-reproduction.json). | CLOSE-04 |

Before exposing cluster mutation through REST, validate each proposed member against the pinned foundation/snapshot and review support. The service currently verifies proposition existence rather than complete member ownership/support. Keep a rejected pair judgment distinct from an automatic global cluster split: the remediation must preserve legitimate disagreement and reversible history.

## Cross-cutting implementation and evidence gaps

| Area | Achieved | Remaining |
| --- | --- | --- |
| Canonical inventory | Typed independent lifecycle dimensions; 37 runtime children representing 35 of 39 active continuation IDs | OBS-03 and TEST-01 lack direct children; PLAN-01/GOV-02 need explicit cross-cutting mappings. AUD-33/AUD-37 are absent. 36 of 37 implementation commits are missing. No deferred child projection. Inventory and verification are independently maintained. |
| Denominators/tranches | Source-area parents and lifecycle counts exist | Runtime tranche labels stop at D, including E/F work. Historic FIX-03 stages need explicit counting semantics. All retained deferred alternatives and current completion denominators must be discoverable. No frontend consumes `/api/capabilities`. |
| Historical selectors | Semantic state/network/domain builders have explicit snapshot/dependency selectors; exact feature registry is strong | Foundation, linguistic, conversation/reasoning, interaction, statistical, experimental and overview builders still resolve latest snapshots without equivalent explicit rebuild selectors. See [build-selector audit](plans/algorithmic-nlp-continuation/revisions/completion-audit/build-selector-audit.json). |
| Environment/replay | Immutable environment capture, dirty-source identity, attempt history, compatibility and bitwise/numerical comparison exist | Normal completed-build paths reuse the cache; comparison reports `requires_separate_execution` but the production replay/output-publication seam is incomplete. Generic comparison tests do not execute a second completed production analysis. Overview has a force path that changes artifact fingerprint to output hash, not a unified method replay interface. |
| As-of availability | Source edits/unknown revisions, feature fitting support, semantic fits, cluster/review and stance availability, prefix invariance are regression-backed | Outcomes/goals/knowledge/control dependencies lack a complete coherent availability and explicit retrospective scope contract. Full-window identity and future-bracketed participation can be descriptive retrospective evidence but cannot become prospective predictors. Domain explicit frontend types omit some temporal/availability fields even though raw JSON is inspectable. |
| Domain workbench | Validity/raw technical payload, exact source navigation and paged domain views exist | Manual Decision/object creation, knowledge-event human review, outcome dependency selection, reviewed cluster reversal and historical run selectors are missing from practical frontend paths. The API being available is insufficient end-to-end workflow evidence. |
| Current release evidence | CI, scheduled/manual recovery/scale and operator gates are present; conservative research caps and bounded streaming paths exist | Stored million-message evidence is for `linguistic-features-ru@0.5.0` and `conversation-graph-rules-ru@0.7.0`; current producers are 0.6.0 and 0.8.0 and those source paths changed. A current releasing-version gate is unexecuted here. PostgreSQL, actual browser workflow, operator/local-model and current heavy gates remain explicit evidence gaps. |

These facts are captured in [inventory reconciliation](plans/algorithmic-nlp-continuation/revisions/completion-audit/inventory-reconciliation.json). Runtime currently declares 32 UNEVALUATED and 5 REFERENCE_EVALUATED children, all 37 PROVISIONAL. Those are not 32 missing software implementations. The five evaluated declarations concern narrow engine/resource reference evidence, not general linguistic or causal validation.

## Achieved behavior retained in the completion plan

Exact completed feature-set selection, fit-population/coverage identity, no embedding-to-TF-IDF fallback, immutable snapshot segmentation, reconstructible population/exclusion manifests and trustworthy source/membership opportunity rules have meaningful regressions. Native reply score semantics, argument/discourse/NLI boundaries, pre-event coordination and independent SciPy survival/Greenwood checks are implemented. Legal null-world enumeration, Holm/BH trusted values, full multiplicity denominators and Monte Carlo refusal policies are exercised.

Recovery/grid freezing, declared specification families, calibrated-probability refusal, topic/HMM label alignment, no-change/gap diagnostics, community lineage and held-out sequence/conditional receiver GOF are delivered with explicit scientific gates. Reference infrastructure implements blind acquisition restrictions, preserved Foundation memberships, real-human promotion guards, recurring sentinels, connected-group split isolation and chronological reports. Exact/reviewed identity and stance are substantial implementations with the remaining exceptions above. Every broad conclusion is qualified by the requirement matrix's bounded evidence scope; this is not exhaustive proof of every behavior on every real corpus.

## Fresh checks and limits

| Check | Fresh result |
| --- | --- |
| Full backend suite | 375 passed; 1 PostgreSQL URL-dependent migration test skipped; exit 0 |
| Backend lint | Passed |
| Frontend | 18 files / 41 tests passed; lint and TypeScript/production build passed |
| SQLite migration | Full upgrade → downgrade base → upgrade passed on a temporary database |
| Independent domain checks | 71 backend tests and 8 domain component tests passed; five defects plus the review workflow gap independently reproduced |
| Source/diff preservation | Four inherited implementation/test changes retained; documentation-only additions; diff whitespace check passed |

The pinned pnpm invocation initially failed because the installed pnpm version differs; existing installed scripts were then run through npm without changing dependencies or lockfiles. SQLAlchemy deprecation and NMF convergence warnings are retained in logs. Their presence does not prove a hidden failure, but a green suite does not establish production convergence across datasets either.

[Fresh check commands, logs, source hashes and environment](plans/algorithmic-nlp-continuation/revisions/completion-audit/fresh-checks.json) distinguish executed, skipped and unexecuted gates. PostgreSQL full replay, current-version million-message/recovery/operator/local-model gates, real browser E2E and real independent scientific evaluation were not run in this audit. No private corpus, model download or human annotation work was implicitly performed.

## Proposed completion sequence

The [candidate](algorithmic-nlp-completion-plan.md#completion-audit-and-remaining-delivery-steps) adds an execution sequence within the preserved A–F contracts: canonical evidence projection; explicit selectors/recovery/replay; source/identity scope repairs; event/review ordering and conflict resolution; frozen analytical consumption; complete availability; connected operator workbench; current tranche/release evidence; and separately gated scientific readiness. Each step includes dependencies and behavioral exit criteria. The correctness fixes precede dependent analytical claims; bookkeeping and usable UI close alongside their APIs and regressions.

The original plan and architecture roadmap remain the accepted sources pending acceptance of this proposal. The proposed ledger has 110 active and 25 deferred records: ten new completion-tracking records augment the original contracts, and do not represent ten new NLP research areas. Only the status/proposal record is amended; the other 124 original requirement records are preserved. See [revision verification](plans/algorithmic-nlp-continuation/revisions/completion-audit/verification.md) for exact hashes, authorized delta and mechanical/semantic/independent results.
