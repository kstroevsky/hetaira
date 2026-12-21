# Frontend feature coverage

Status: complete for implemented baseline outputs. Every analytical response also provides a
collapsible **Полный технический результат** view so configuration, provenance, controls,
missingness, uncertainty, unavailable reasons, and fields not promoted into summary cards remain
inspectable.

`ValidityReport` is a separate scientific contract from run completion. The shared artifact detail
surface renders execution status, source review, scientific validity, promotion disposition,
effective sample/cluster counts, generalization domains, missing controls, input/provenance checks,
statistical and temporal eligibility, uncertainty, multiplicity, stability and sensitivity. Failed,
unavailable and unassessed checks keep their exact reason plus an actionable next step; run references
link to execution records and recognized message evidence links to its microscope endpoint. Surfaces
whose current API has no validity report show **Валидность: не оценена** rather than inferring
validity from successful execution. The complete raw payload remains separately inspectable.

Identity, stance, outcome and knowledge-flow cards keep exact source-message navigation back to the
application microscope. Their unbounded top-level evidence collections render in 20-item pages;
pagination only bounds the visible cards and never truncates the immutable technical payload.

Every methodology-bearing section and metric has an adjacent help control. The explanations define
the method in plain language, tell the reader how to interpret the displayed value, and state the
main epistemic limitation. The same guidance covers the source timeline, per-message microscope,
L0–L3 evidence chain, annotation protocol, validation gate, episode microscope, all roadmap
workspaces, and complete technical artifacts.

Help popovers share one application-level controller: opening one closes the previous one, an
outside pointer press closes the active popover, and Escape closes it while restoring focus to its
trigger. Popovers render in a body portal with fixed positioning, flip above the trigger when needed,
and clamp width, height, and coordinates to a 12 px viewport margin. This contract is tested at a
320 × 240 viewport as well as through the application interaction tests.

| Roadmap IDs | Primary UI | Visible coverage |
| --- | --- | --- |
| NLP-01–02 | Граф диалога | Source replies, all ranked candidates, proposal eligibility/reasons, discourse relations, review controls, run tasks, reference-set state and frozen evaluation metrics |
| NLP-03, NLP-22 | Лингвистика | Exact-offset tokens, lemmas, POS/morphology, noun phrases, negation, modals, entity mentions, coreference alternatives, local parser output/status |
| NLP-04 | Граф диалога / Лингвистика | Encoder and parser task availability, pinned run configuration, challenger results |
| NLP-05–06 | Аргументы | Components, relation candidates and abstention reasons, support/attack edges, NLI scores and truth guardrail |
| NLP-07–08, NLP-10 | Динамика | Ordered-pair coordination intervals, Kaplan–Meier Greenwood/log-log risk/censoring rows, separate frozen episode-cluster survival sensitivity, relational-event coefficients or sample gate, controls and missingness |
| NLP-11–14 | Состояния | Semantic-change ranking/representation; NMF/LDA topics plus separate cross-method disagreement and within-method seed/conversation-block/k/preprocessing reliability; activity/topic change points with explicit calendar gaps, search-aware no-change null and Holm family correction; legacy two-state sequence plus 1/2/3-state held-out/posterior/support/bootstrap diagnostics |
| NLP-09, NLP-15–17 | Сети | Hawkes status/matrix, layer and monthly communities, unavailable layers, motif/null comparison, dialogue transitions and frequent patterns |
| NLP-18–19 | Статистика | Dyad permutation statistics, preserved-null details, fixed effects, participant/conversation intercepts, controls, uncertainty/sample gates |
| NLP-20–21 | Эксперименты | Transfer entropy/null p-values, estimator bias, PID components, multidimensional affect trajectories and interpretation boundary |
| DOM-01 | Идентичность | Raw similarity evidence and score semantics, unavailable signal reasons, alternatives, paged chronological mentions/clusters/candidates, source-message microscope navigation, reversible cluster history, CONTESTED competing-review disclosure and atomic SPLIT retraction workflow, historical run selection, temporal-scope disclosure, human review state, typed validity and full technical payload |
| DOM-02 | Позиции | Exact-target stance observations, observed endpoint differences, explicit unobserved gaps, no carry-forward, paged stance/agreement/epistemic evidence, source-message microscope navigation, agreement time-support gate, missingness, attributed-view boundary, typed validity and full technical payload |
| DOM-03 | Исходы | Candidate state, accepted truth and reviewed observation shown separately; manual Decision/object authoring, reviewed event transitions and EpisodeGoal ADD/END authoring, historical run selection, frozen consumption-manifest hash & temporal-scope disclosure, paged objects/event/goal history, exact source-message microscope navigation, disputes, alternatives, explicit event time, goal provenance, typed validity and full technical payload |
| DOM-04 | Потоки знаний | Exposure levels, concept-exposure proxies, gaps and alternatives, manual human-reviewed KnowledgeEvent authoring (EXPOSED, ACKNOWLEDGED, REUSED, ENDORSED, TRANSMITTED, INCORPORATED_INTO_DECISION), outcome dependency & historical run selection, decision-incorporation reversal disclosure (`at incorporation` vs `current`), frozen consumption-manifest hash & temporal-scope disclosure, paged trace/uptake collections, event/exposure source-message microscope navigation, first/repeat uptake denominators and rate semantics, typed validity and full technical payload |
| GOV-01 / CLOSE-01 | Возможности | Canonical capability projection (`CapabilitiesWorkbench` via `/api/capabilities`): explicitly scoped denominators separating 22 source-area breadth parents, 39 active continuation obligations, 40 current children vs 1 superseded historical stage (`FIX-03-A`), independent scientific maturity (`UNEVALUATED`/`REFERENCE_EVALUATED`/`VALIDATED`/`PROVISIONAL`/`PROMOTED`), 25 deferred alternatives/guardrails with exact deferral reasons & unlock conditions, 40/40 audit coverage, A–F tranche filters preserving implementation chronology, bounded pagination, evidence/commit drill-through and complete raw technical payload |
| REF-01, REF-03, REF-04, REF-05 | Разметка | Operator reference reliability panel (`ReferenceReliabilityPanel` inside `AnnotationWorkbench`): frozen `SplitUnitPolicy` inspection and inherited snapshot capture (`REF-04`), frozen test manifest creation and signal-blind acquisition queue preview (`REF-01`), sentinel drift protocol creation/advance/missed-check capture with separated within-codebook vs codebook-revision vs reviewer-changed stability and blind repeat-free queue preview (`REF-03`), and snapshot-scoped chronological evaluation manifest creation/execution surfacing supported and `INSUFFICIENT_SUPPORT` slices with raw technical JSON (`REF-05`) |
| OBS-03 / CLOSE-05..06 | Идентичность / Исходы / Потоки знаний | Frozen `consumption_manifest` state hash and explicit `temporal_scope` / availability badges (`KNOWN`, `UNKNOWN`, `retrospective only`) rendered across explicit domain TypeScript contracts and workbench headers alongside collapsible technical payloads |
| LAB-01–03 | Надёжность | Frozen recovery scenarios/contracts, held-out gating, specification-family membership/dependence/evaluation, uncertainty outputs present in reports, explicit unassessed validity where no `ValidityReport` exists, and full laboratory payload |
| LAB-04 | Состояния / Надёжность | Topic stability coverage/failures, dependence-respecting conversation bootstrap, search-aware change-point decisions with effect/location diagnostics and explicit gaps, 1/2/3-state multistart/held-out/AIC-BIC/posterior/support/bootstrap diagnostics; scientific promotion remains explicitly unavailable pending LAB-01 evidence |
| LAB-05 | Сети / Надёжность | Provisional interaction-community lineage with overlap/VI and ambiguity/gap visibility; development-selected/held-out act-sequence support, confidence, lift, expected counts and adjusted tests with Markov challenger; conditional receiver-choice GOF for degree/reciprocity/triads/concentration while temporal GOF remains explicitly unavailable |
| UI-01 | Shared analysis detail | Execution, source review and scientific validity kept separate; full typed validity dimensions, sample/cluster scope, controls, actionable unavailable/provisional reasons, connected run/message evidence navigation, paged large evidence collections, explicit unassessed fallback when absent, Russian method help and collapsible raw technical payload |
| RUN-01 | Состояния / Идентичность | Explicit immutable feature-set or producer-run selectors, exact resolved producer/model/configuration/membership/fit-population identity in technical payloads, completed-producer gating and explicit TF-IDF-without-fallback semantics |
| RUN-02 | Состояния / Сети | Optional exact snapshot and segmentation-run selectors for semantic/topic and sequence builds; resolved immutable segmentation run/fingerprint/algorithm provenance remains inspectable, while legacy artifacts stay readable |

The workbenches expose the statistical fields their producers actually emit. This includes score
semantics for similarity evidence, uncertainty/interval fields for measured effects, hypothesis
family correction metadata, sensitivity or alternative specifications, and explicit unavailable
states. A missing interval, correction, calibration or uncertainty result remains visible in the
technical payload or its unavailable reason; the UI does not synthesize one.

Environment-backed local model provisioning remains configured outside corpus results. Each run
shows the effective model endpoint/model/revision configuration without exposing credentials.

Real-browser end-to-end verification (`frontend/e2e/hetaira-pg18-e2e.mjs` via
`scripts/run_live_pg18_e2e.py`) complements Vitest component tests by exercising 10 live flows
against FastAPI, PostgreSQL 18, and Headless Chromium, including archive search, scoped exact-source
reader, portraits/atlas/idea history, saved investigations, domain operator authoring/reversals/split
retraction, canonical capability projection, and reference reliability protocols.
