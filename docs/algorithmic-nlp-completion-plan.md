# Algorithmic and statistical NLP roadmap

Status: proposed completion revision; pending user acceptance. The frozen base remains the approved implementation direction.
The original source proposal has SHA-256
`8fb13ae85939bafea092b90c8a19242f4d383731c35f1faf10fe428532db0c60`; it is design input,
not a frozen scientific specification. The original roadmap base has SHA-256
`fa299bc0de0acf5f0c9e0bc373321b4b5552d96f8543424efbb26cf23df5706c`.
The inherited sections record the implemented baseline; the continuation sections specify the next work.
Source payloads, ledgers, deltas and verification are retained in `plans/algorithmic-nlp-continuation/`.
The reviewed continuation used as this revision base has SHA-256
`b3ef2110e2d7f077f72df726e85a0f1d81069fded809b005a9d43c78a6cc0711`.
The amendment ledger and verification are in `plans/algorithmic-nlp-continuation/revisions/review-amendments/`.
Canonical status freezes implementation direction; it makes no implementation-completion or scientific-promotion claim.

## First implemented slice

The conversation graph pipeline operates on a frozen corpus snapshot and produces:

- source-native `REPLIES_TO` links read directly from imports;
- provisional `RESPONDS_TO` candidate rankings from a bounded Russian lexical baseline;
- an optional local `multilingual-e5-small` cosine challenger through the existing model policy;
- provisional message-to-message discourse proposals with exact endpoint revisions and spans;
- resumable task checkpoints, dependency fingerprints, paged graph queries, and human reviews;
- a separate one-human `conversation-graph-reference-v1` workflow whose targets can be found by
  searching the complete source conversation independently of the candidate generator.

The default candidate horizon is the preceding 40 non-empty messages inside eight hours, with five
persisted alternatives. An available source reply target is included even when it lies outside that
horizon. These are operational defaults, not scientific thresholds. Rankings never become accepted
edges automatically. Encoder cosine is uncalibrated; ECE and Brier scores remain unavailable until
a probabilistic task model exists.

The v0.2 precision policy keeps broad response rankings for recall and restricts relation proposals.
When source-native reply metadata exists, only that target is eligible. Without it, only rank 1 with
lexical cosine at least 0.15 is eligible; the threshold is an operational rule rather than a
calibrated probability. Reasoning candidates with multiple source or target propositions remain
visible but produce no support/attack edge until endpoints are resolved.

Initial discourse labels are `ANSWERS`, `ELABORATES`, `CONTRASTS`, `ACKNOWLEDGES`, `CORRECTS`,
`CLARIFIES`, `ACCEPTS`, and `REJECTS`. Multiple labels and targets are allowed. These labels describe
textual relations and do not establish truth, causation, influence, stance, or internal state.

## Staged roadmap

| IDs | Stage | Intended capability |
| --- | --- | --- |
| NLP-01, NLP-02, NLP-04 | Conversation graph | Reply candidates, discourse relations, local encoder tier |
| NLP-03, NLP-22, NLP-05, NLP-06 | Linguistic expansion | Morphosyntax/SRL, uncertain entity links, NLI challenger, argument graph |
| NLP-10, NLP-07, NLP-08 | Interaction dynamics | Directional coordination, relational events, survival analysis |
| NLP-11–NLP-14 | Semantic/state dynamics | Contextual change, topic challengers, change points, latent states |
| NLP-09, NLP-15–NLP-17 | Network/sequence analysis | Diffusion, multilayer communities, motifs, sequence mining |
| NLP-18, NLP-19 | Horizontal statistics | Null models, controls, hierarchical models, uncertainty |
| NLP-20, NLP-21 | Experimental research | Transfer entropy/PID and multidimensional linguistic affect |

## Linguistic expansion implemented slice

NLP-03 and NLP-22 now have a corpus-wide provisional vertical slice. Every Russian message can
persist exact-offset tokens, lemmas, Universal-style POS labels, OpenCorpora morphology, heuristic
noun phrases, negation scopes, and modal markers. Entity mentions preserve their source spans and
basis. Pronouns and repeated mentions receive bounded, recency/morphology-ranked antecedent
alternatives; no entity or coreference target is accepted automatically.

Dependency trees, model-based NER/coreference, and semantic roles use an optional typed local parser
contract. The endpoint must use literal loopback HTTP, declare a pinned model revision, reproduce
all source offsets, and return token-linked dependency and SRL structures. Missing or failed parser
output leaves the deterministic layer available and is represented as unavailable rather than as a
negative observation.

NLP-05 and NLP-06 now have a provisional reasoning-graph slice. Existing proposition and reply
graphs generate bounded proposition-pair candidates; rules classify observable argument components
and propose `SUPPORTS` or `ATTACKS` while retaining abstained candidates. A typed, pinned, loopback
pair classifier can contribute NLI scores as a separate channel. Every NLI result records
`truth_status: not_determined`; it never silently becomes a stance, argument, or truth judgment.

NLP-07, NLP-08, and NLP-10 now have an explicit-reply interaction-dynamics baseline. Directional
coordination compares each reply with the immediately replied-to message relative to the responder's
snapshot baseline and reports ordered-pair intervals. Response survival uses first explicit replies,
right-censors at conversation end, and publishes its Kaplan–Meier risk table. The relational-event
engine fits a regularized sender-conditioned receiver-choice likelihood over conversation risk sets
with repetition, reciprocity, receiver popularity, and 24-hour dyad recency. It refuses estimation
below ten informative risk sets and describes exponentiated coefficients as relative choice odds,
not causal effects or unconditional event rates.

NLP-11 through NLP-14 now have a multi-method semantic/state artifact. Semantic change currently uses
cached message embeddings when coverage permits, or a named TF-IDF context fallback. Producer/set
identity is incomplete; these are contextual-message proxies, not validated token-occurrence features. NMF and LDA publish separate topic assignments and adjusted Rand agreement. CUSUM and
binary segmentation emit independent candidates over activity and topic prevalence. A two-state
diagonal-Gaussian HMM baseline models monthly observation vectors; its states remain `state_0` and
`state_1` rather than receiving post-hoc psychological or conversational labels.

NLP-09 and NLP-15 through NLP-17 now have a network/sequence artifact. It separates interaction,
semantic-similarity, support, and attack layers, while marking stance and knowledge-flow layers
unavailable until their endpoints exist. Leiden communities are reported per layer and per month for
interaction. Reciprocal and transitive motifs are compared with 100 seeded target permutations that
preserve sender and receiver event counts. Dialogue acts produce episode-level transitions and
frequent patterns without attaching success labels. A fixed-decay exponential excitation moment
baseline estimates participant excitation only above 20 events and reports stability diagnostics;
these values remain associational triggering signals.

NLP-18 and NLP-19 now have a horizontal statistical-synthesis artifact. The reusable null engine
runs seeded constrained permutations with an explicit statistic, denominator, preserved properties,
null mean/deviation, z-score, and finite-sample p-value. The first application shuffles reply
receivers within conversation while preserving sender sequence and receiver event totals. A
regularized grouped logistic MAP baseline estimates whether a message receives an explicit reply,
with fixed message-length/question/time controls and participant/conversation intercepts. It refuses
estimation below 50 messages, five events, five non-events, or three participants; posterior or
full-Hessian intervals remain explicitly unavailable in this baseline.

NLP-20 and NLP-21 now have an explicitly experimental artifact. Messages are mapped to weekly
dominant TF-IDF/K-means semantic states; ordered participant pairs use discrete plug-in transfer
entropy with 100 seeded circular source shifts as a null. Three-participant combinations expose an
experimental I-min PID decomposition into redundant, unique, and synergistic bits. The artifact
warns about finite-sample and discretization bias and labels results predictive associations. A
transparent Russian lexicon records message-level valence, arousal, dominance, anger, fear, sadness,
joy, and frustration rates with exact source evidence. These are linguistic affect signals and never
claims about what a participant felt.

NLP-01 explicitly retains probabilistic pair/cross-encoder classifiers and global graph optimization
as later challengers after reference relations are ready. NLP-02 retains discourse-unit segmentation
and richer discourse parsing. The method inventories in the source proposal remain candidates to
compare; they are not commitments to ship every alternative.

## Validation boundary

The Foundation 80/24 pilot and its six tasks remain unchanged. The conversation graph reference is
single-human and therefore provisional. Scientific promotion requires independent human judgments,
task-specific endpoint metrics, calibration for probabilistic models, frozen comparison data, and
forward-time validation where forecasting is involved. Composite influence, power, persuasion,
coalition, health, and causal claims remain gated by the existing scientific specification.

## Continuation objective and delivery gates

**PLAN-01 — Deliver a coherent non-generative measurement system.**

Finish correctness and reproducibility first, then connect concept/proposition identity, stance, outcomes and knowledge flow through shared evidence and uncertainty contracts. This document plans implementation; it does not mark it done. The inherited implementation sections above describe the baseline at commit `de65f4d058eba713419a760b9ed1fd697c84dcee`. Their recorded defaults remain baseline defaults unless a continuation requirement explicitly changes the behavior. Existing artifacts remain readable under their original versions; corrections create new versions rather than silently changing history.

Use this delivery order, with an API, tests, and a usable Russian workbench surface in every tranche:

| Tranche | Deliverable | Entry/exit dependency |
| --- | --- | --- |
| A | Honest inventory, validity contracts, immediate argument/native-reply/uncertainty-label corrections, CI | Starts now; failing methodological outputs become diagnostic or unavailable |
| B | Exact feature/run dependencies, frozen segmentation/populations, observation and as-of opportunity services, resource contracts | Reproducible frozen inputs before corrected inferential consumers |
| C | Corrected interaction/null/multiplicity estimates and a small reliability laboratory | Engines pass controls and recovery scenarios before downstream use |
| D | Language/ambiguity improvements, evidence cues, reference acquisition and semantic identity | Uses B; rules and human review can ship while annotation-dependent challengers wait |
| E | Stance/target trajectories plus episode goals and outcome events | Uses D and C's applicable controls; outcomes also provide decision endpoints |
| F | Knowledge-flow states, uncertainty/specification comparisons and connected evidence navigation | Uses B–E; isolated reuse may be shown sooner, decision uptake requires an outcome link |
| Later | Gated trained classifiers and statistical challengers | Explicit deferred register; no automatic promotion or expansion into composites |

C's laboratory grows with each consumer; it is not a prerequisite to implement every research model before D. Uncertainty schemas and explicit-only/alternative-specification consumption begin in A–C, not after domain features are built. A narrow first implementation PR delivers requirement tracking, ValidityReport, native-reply semantics, discourse-to-argument correction, honest missing intervals, and its regressions. Subsequent PRs follow B, then C, then D–F, each updating the ledger with evidence.

**GOV-01 — Separate scope, delivery, role and scientific maturity.**

Keep NLP-01 through NLP-22 as source-area parents. Add individually testable children for capabilities, missing requirements and retained alternatives. A child records source paragraph/audit ID, intended behavior, implementation evidence and commit, tests, producer/configuration, dependencies, tranche, and deferral reason/unlock condition. Preserve `active`, `deferred`, `superseded` as plan dispositions; they are not completion labels.

Encode the capability lifecycle in five independent typed fields, replacing the previous mixed vocabulary:

```yaml
implementation_state: [PLANNED, PARTIAL, IMPLEMENTED]
method_role: [BASELINE, CHALLENGER, PRODUCTION]
evaluation_state: [UNEVALUATED, REFERENCE_EVALUATED, VALIDATED]
promotion_state: [PROVISIONAL, PROMOTED, RETIRED]
contract_state: [UNSPECIFIED, CONTRACT_DEFINED]
```

Plan disposition remains the separate active/deferred/superseded field. For example, an IMPLEMENTED BASELINE can be REFERENCE_EVALUATED and still PROVISIONAL, with CONTRACT_DEFINED. Method role, implementation and contract definition do not imply validation or promotion. Record these fields on capability records; parent area coverage and preservation-ledger roles are separate metadata. Populate lifecycle values from recorded evidence rather than inferring evaluation from a completed test run or changing every record merely because the schema exists. Human confirmation is a review state, not scientific validation. Area coverage is a breadth count only; display child completion and maturity counts with explicit denominators alongside it. Never copy historical PASS records into a new execution report. Generate the inventory and verification summaries from the same ledger.

The source proposal's examples and alternative methods remain available in the hashed source bundle. They are design inputs, not an obligation to implement every named algorithm. The deferred inventory below makes this distinction operational. No NLP-23-style expansion is needed: cross-cutting services have their own requirement IDs and dependencies.

**GOV-02 — Preserve scientific and privacy boundaries.**

Preserve L0 source, L1 observation, L2 measurement, L3 interpretation and L4 causal separation; exact source revisions, Unicode codepoint spans and producer provenance; immutable mentions and reversible clustering; holder-and-target stance; epistemic polarity, commitment, certainty, evidence basis and attribution as distinct dimensions. Embeddings and summaries are indexes, never evidence. An annotation's language/routing result is a derived observation, not permission to rewrite imported text or revisions.

The six Foundation correctness steps remain mandatory: snapshot identity, scope isolation, primitive semantics, validated measurement-plugin provenance, privacy enforcement, and operational evidence. Use the existing model gateway only, literal HTTP loopback with pinned local model revisions and zero configured cost. Small non-generative encoders and discriminative classifiers are allowed; provisioning remains an explicit operator action. All generative LLM extraction, teaching, adjudication, interpretation and automated hypothesis discovery remain deferred. Unknown sender identities stay unresolved and are excluded from person-level estimates with missingness counts; display names never become identity keys. No corpus or snapshot crossing is permitted unless an explicitly declared multi-corpus evaluation manifest identifies the separate populations.


## Shared run, observation and provenance contracts

**RUN-01 — Resolve dependencies before cache lookup.**

Implement `FeatureDependencyRegistry` as resolution/validation around existing AnalysisRun, AnalysisTask, DependencyFingerprint and MessageFeature, not a second execution framework. `FeatureRequirement` selects type, producer, model revision, producer/configuration hash and exact feature run/set. A committed feature-set manifest binds snapshot and revision membership, ordered row identity, coverage/missingness, dimension/dtype, normalization, truncation, language routing and content hash. Reject mixed producers, revisions or incompatible dimensions. Resolve a requested producer unambiguously or return a typed unavailable reason; never pick whichever sentence_embedding happens to exist.

Every analysis fingerprint includes the frozen snapshot manifest, exact producer sets, all consumed analysis/review/segmentation/population versions, codebook and algorithm/configuration, random seed or seed schedule, temporal/eligibility policy, representation and missingness/fallback policy. Resolve these before the existing-artifact lookup. TF-IDF and embeddings are explicit separate specifications; absent requested embeddings produce unavailable for that specification, while a separately requested TF-IDF run remains usable. Changing coverage, dependencies, annotations or a model producer creates a new identity; old artifacts remain unchanged. Do not use the current opportunistic 80% switch as a production selection policy.

Extend existing build/result APIs to accept explicit snapshot/run and dependency/configuration selectors, return resolved identities, and validate corpus ownership. A convenience latest selector is resolved once at run creation and pinned; dependency lookup during execution cannot drift to a newer run. Completed feature sets alone are consumable. Include fit-population identity for learned preprocessing and representations, not just an encoder's weights.

**RUN-02 — Snapshot-version segmentation.**

Add `SegmentationRun(snapshot_id, algorithm, configuration, fingerprint)` and associate session/episode membership with that run. Build from SnapshotMessageRevision in deterministic resolved-time/message order; persist memberships to exact message revisions through the snapshot. Incremental append and backfill create a new run; no new import may extend an older run's session.end_at or EpisodeMessage membership. Keep the existing gap-based algorithm/default as the baseline, including its source configuration.

Reference sampling/splits, topic windows, sequence analysis, goals and outcomes must select this version explicitly. Preserve frozen reference-set memberships and split assignments; do not regroup already frozen judgments when introducing new segmentation. Backfill a reproducible segmentation for each snapshot that needs one, but do not claim that this reconstructs previously mutable historical membership when no manifest captured it: retain the legacy artifact, flag missing segmentation provenance, and create a distinct rebuilt analysis. Retain legacy rows for compatibility until their consumers migrate. Test append, late arrival, equal timestamps and old-snapshot replay.

**RUN-03 — Exact population provenance without edge explosion.**

Create an immutable `EvidenceSet` / `PopulationManifest` with snapshot, selector and selector version, resolved dependency runs, population hash and count. A selector alone is insufficient: persist ordered revision/object IDs in a content-addressed membership object, or reference an immutable membership artifact that reconstructs them exactly. Provide keyset-paged membership and exclusions with reasons. A measurement can cite an EvidenceSet once rather than add one derivation edge per input row.

Keep explicit derivation links when endpoint identity carries the meaning: span→annotation, proposition→stance, message→discourse and specific outcome/knowledge events. New population storage must preserve retention/deletion lineage and source auditability. Compare hashes/counts and page-by-page membership against the existing per-row representation before switching a consumer. Never delete legacy derivation edges merely to make a scale test pass.

**RUN-04 — Execution environment provenance.**

Every new execution in B and later records an immutable `ExecutionEnvironmentManifest` alongside its logical dependency manifest; run attempts/resumptions retain the environment that actually executed them. The required fields are:

```text
ExecutionEnvironmentManifest {
  git_commit
  dependency_lock_hash
  python_version
  os
  architecture
  numeric_backend
  thread_configuration
  hardware
  model_runtime_versions
  deterministic_expected
  determinism_notes
}
```

Record resolved NumPy, SciPy, sklearn, igraph and Leiden implementation versions with the dependency environment, BLAS/backend and compiler/runtime details in numeric_backend, effective thread counts/settings in thread_configuration, CPU/GPU identity in hardware, and model-serving runtime versions in model_runtime_versions. Retain the resolved dependency inventory behind dependency_lock_hash; if no lock or an environment detail is available, record missing provenance and its reason rather than inventing it. A git commit identifies the checked-out source; any executed uncommitted changes also require their content identity in the execution record. Legacy executions with unrecoverable environment details remain explicitly unknown.

Keep analysis identity, execution provenance and bitwise reproducibility distinct. RUN-01's logical dependency identity is unchanged: the environment manifest gets its own content identity and is always attached to the execution, but harmless environment metadata changes do not automatically invalidate every logical analysis. Declare the relevant environment compatibility/determinism conditions per method before comparing or reusing numerical results; an incompatible environment requests a separate execution under the same logical specification, preserving both outputs and their provenance. A cache hit cites the producing execution's environment, not the requester's environment. If expected deterministic replay differs bitwise, report that discrepancy; scientific/numerical equivalence uses predeclared comparison tolerances and never masquerades as bitwise equality. Test changed threads/backends/dependencies and missing metadata while retaining logical identity when the declared compatibility policy allows it.

**OBS-01 — Observation windows and source completeness.**

Implement per-snapshot/conversation `ObservationWindow` and `SourceCompletenessProfile`: observed start/end, known export cutoff, starts-mid-conversation, end-at-cutoff, missing reply targets, tombstones/deleted messages actually evidenced, unknown senders, join/leave-event coverage, reaction/edit coverage and timestamp confidence. Distinguish known zero from unavailable or unknown coverage. Absence from an export is not proof of deletion, leaving, reading, or lack of response.

Censor at the last time observation is supportably complete for the selected population. Use a documented export cutoff when trustworthy; otherwise use the last observed event as a conservative observation boundary and expose that assumption. Do not call the boundary the actual end of the conversation. Missing source history is left truncation/unknown prior history for origin and exposure claims, not evidence of first invention. All later analyses consume the profile and report how coverage affects their denominators.

**OBS-02 — One opportunity service with explicit estimands.**

Implement `OpportunitySet` / `RiskSet` over event time, conversation, sender, eligible receivers, eligibility basis/policy and uncertainty. Separate known membership opportunity from observed participation and recent activity. With trustworthy membership history use joined-before/not-left-before event time. Without it, the baseline is participants observed strictly before the event in that conversation; this is an observed-history proxy, not recovered membership. A recent-activity restriction is a named sensitivity specification with its duration frozen in the run manifest before comparison, not an invented universal membership rule.

Use the same opportunity service for receiver choice, constrained nulls, response opportunity, exposure and uptake denominators. Preserve event history within conversation; cross-conversation history is a separately declared model covariate, never an accidental shared counter. Exclude self-replies only from the declared interpersonal estimand, recording them as observed excluded events; self-replies are possible source data. Exclude unresolved actors from person-level opportunities. No future participant is eligible merely because they appear later. Timestamp ties use a stable key for processing, but do not use tied events as prior causal history unless source order supports it.

An observed receiver outside a proxy risk set signals policy/source mismatch. Report that event and run sensitivity or withhold the fit; do not insert just the chosen receiver after seeing the outcome. Membership overrides require pre-event evidence. Empty/single-choice sets are preserved as uninformative with explicit denominators rather than becoming negative outcomes.

**OBS-03 — As-of availability throughout dependencies.**

Enforce `Feature.available_at <= prediction_time` across the complete dependency graph. Distinguish event time, when source evidence became observable, model/transform fitting support, and computation time. A feature calculated today can be a valid retrospective replay of data available at t; a model fit on future messages or labels cannot. Store the maximum input/fit availability and support interval, plus computed_at, rather than setting historical availability from message timestamp alone.

Apply this to participant baselines, topic/preprocessing fits, network centrality, relationship states, stance histories and semantic clusters, including corrections or human reviews learned later. Unknown revision availability blocks a forward-time claim or requires an explicitly bounded retrospective analysis; do not infer historical text from a later edit. Prefix-invariance tests append future messages and verify earlier temporal feature values and opportunity sets are unchanged. HMM smoothing over the full series is retrospective; predictive inputs require filtering with a model fit only on permitted history.

**OPS-01 — Bounded execution and explicit resource limits.**

Replace OFFSET corpus scans with keyset pagination over `(conversation_id, resolved_timestamp, message_id)` on frozen membership, backed by suitable indexes and matching order predicates. Resume checkpoints bind the full cursor and manifest, including a target outside the candidate horizon; equal timestamps cannot skip or duplicate messages.

Every analysis advertises `STREAMING`, `MATRIX`, or `SMALL-N RESEARCH`, estimated input/output sizes, peak-memory strategy and configured resource caps before execution. STREAMING must demonstrate million-message processing with memory bounded by batch/window state. MATRIX must use sparse, chunked, memory-mapped or explicitly sampled representations with a frozen sampling manifest and full-population denominator; prohibit unbounded TF-IDF .toarray() and all-pairs distance allocation. SMALL-N RESEARCH refuses over-limit inputs with an actionable reason rather than silently truncating. Register the currently unbounded semantic/network/statistical/experimental modules conservatively until measured.

Use existing durable tasks for cancel/resume, idempotent batch commits and atomic artifact publication. Include progress for long analyses and a preflight estimate in the UI. Benchmark analysis layers separately from the current importer scale gate, measuring process RSS including native arrays, elapsed time, database reads/rows and result size. Freeze machine profile, dataset, caps and seeds before each comparison; a run that exceeds them fails its advertised class.

**OPS-02 — Immutable dense feature storage.**

Move newly produced dense embeddings and large token payloads out of per-message JSON to chunked local content-addressed columnar/binary objects with ordered revision row maps, dimension/dtype and checksum manifests. Reuse ContentAddressedStore; Parquet via the existing analytics dependency group is the baseline for large feature sets. Store metadata and object references in the relational database. Keep SQLite support and a legacy JSON reader; migrate by writing and verifying new objects before switching consumers, never by destructive in-place conversion.

Keep PostgreSQL + pgvector as an optional derived interactive index over an explicitly selected feature set, not the source of immutable matrix identity. Building that index is deferred until interactive similarity queries demonstrate the need; it is not a prerequisite for analytical replay. Index loss must be recoverable from feature objects. Chunked population and vector membership must retain the existing deletion/retention lineage.


## Correct existing measurements before extending them

**FIX-01 — Native reply semantics and exact rule evidence.**

Expose source-native reply edges as `source_native=true`, `markup_certainty=1`, `semantic_response_confidence=null`. Retain stored legacy confidence solely as a documented compatibility field; new consumers use typed score semantics and cannot treat it as semantic probability. Keep REPLIES_TO, ranked RESPONDS_TO and discourse edges separate, with native reply precedence and the existing 40-message/eight-hour/five-alternative candidate defaults and 0.15 rank-one proposal rule unchanged in the baseline.

Persist each discourse cue's minimal Unicode span and exact revision/hash, plus relevant target evidence (e.g. response cue and interrogative span for ANSWERS). Whole-message context remains navigable separately. Rules with no localized semantic cue expose their actual structural basis, such as length/question flags, rather than fabricating a highlighted justification. Repeated cues, quotes, emoji and mixed-script text must reconstruct exactly.

**FIX-02 — Argument and discourse baselines must abstain honestly.**

Treat ANSWERS, ELABORATES and CONTRASTS as candidate features, never sufficient conditions for SUPPORTS or ATTACKS. NLI is a separate ENTAILMENT/CONTRADICTION/NEUTRAL evidence channel with `truth_status: not_determined`. No NLI or discourse label establishes truth or stance. Even ACCEPTS/REJECTS/CORRECTS need target-bound proposition evidence; words in a quote or an unrelated clause cannot license an argument edge. Retain unresolved or conflicting candidates with abstention reasons. Multi-proposition source/target ambiguity continues to block edges until endpoints are resolved.

Describe the current question-mark/length/overlap discourse rules as baseline proposal generators. Correct misleading display labels and methodology tips immediately. Keep accepted human review state distinct from scientific promotion. The trained discourse relation parser and EDU segmentation remain deferred, with their reference gates listed below.

**FIX-03 — Return real survival uncertainty and meaningful populations.**

In A, remove the Greenwood claim whenever interval fields are absent. In C, implement Kaplan–Meier survival and Greenwood variance with pointwise 95% log-log intervals, checked against a trusted implementation. Return variance, lower/upper bounds and risk/censor/event counts for each eligible time point; handle tied failures/censoring, no events, zero survival, empty populations and unattained medians explicitly. At log-log boundary singularities return unavailable interval bounds with the reason rather than NaN or a fabricated zero-width interval. Greenwood assumes independent observations; clustered episode/conversation bootstrap is a distinct sensitivity method, not a relabeling of Greenwood.

Publish separate all-message, question, directly addressed and proposal populations with selector/annotation versions, denominators and missingness. The latter populations may be unavailable until the relevant target/proposal annotations exist; never infer them from eventual replies. Define the endpoint as first observed source-native explicit reply, not resolved question or successful response. Right censor using ObservationWindow, preserve the current time unit in minutes, and record self-reply/missing-target policies in the population. Cox/AFT/frailty and outcome-specific event-history models remain deferred.

**FIX-04 — Coordination from pre-event history.**

Keep the legacy whole-snapshot accommodation result available as a retrospective descriptive artifact, clearly marked as using future data relative to an event. The corrected directional baseline compares the responder's reply with the target relative to a rolling pre-event responder baseline; do not include the evaluated reply in its baseline. Freeze lookback and minimum-history rules before fitting; insufficient prior history yields unavailable, not a population mean substituted without disclosure.

Add a matched non-response baseline using pre-event responder messages matched on conversation/time and available topic/dialogue-act features. No future data may select matches or fit those controls. Resample complete episodes within conversation for within-dyad intervals; for pooled dyadic summaries retain dyad/participant dependence through a declared cluster design and sensitivity report. One reply cannot produce a persuasive zero-width interval. Expose ordered direction, raw and adjusted effects, cluster counts, matching coverage and unavailable controls. Maintain and gradually validate the Russian feature inventory rather than importing English LIWC categories.

**STAT-01 — Opportunity-constrained null worlds.**

Make NullModelEngine consume the same frozen OpportunitySet as the measured event population. The interpersonal receiver null preserves conversation, source event times/order, sender sequence and receiver event totals within declared time blocks while forbidding receiver assignments outside eligibility. The baseline sampler uniformly permutes receiver labels inside a block and rejects the whole proposal if any assignment is illegal; small cases use exact enumeration as an oracle. Cap proposals and report accepted draws, duplicate/distinct worlds and degeneracy; if the required valid draws cannot be obtained, return unavailable. Do not fall back to unconstrained shuffling. More efficient constrained-swap samplers require separate validation of their stationary distribution and mixing before inferential use.

Apply this to dyad counts and motifs; no pooling receivers across conversations. Opportunity constraints, preserved properties and null interpretation must all be visible. Feasibility and uniformity checks use enumerated small graphs; homogeneous/immobile risk sets may have no meaningful counterfactual variability. A zero null variance gives an unavailable standardized score, not infinite evidence. Preserve the existing finite-sample permutation convention, but count actual valid null draws in its denominator.

**STAT-02 — Selection-aware hypothesis families.**

Introduce `HypothesisFamily` containing family identity, fixed population/test universe, selection rule, statistic, direction, estimand, null/sampler version, requested Monte Carlo precision and correction. Register it before evaluating observed effects. For dyads, select on opportunity exposure/predeclared population metadata, not the top observed reply counts. Paginated display may sort effects after testing; inference still uses the full declared family, including zero-count eligible dyads. If a discovery selection depends on observed outcomes, use separate discovery/evaluation data or repeat the whole selection procedure in each null world with a family-level statistic.

Use Holm adjusted p-values as the default for dependent confirmatory families. BH-FDR is available for exploratory families with its dependence assumptions recorded and assessed; `none` requires justification and carries no discovery/promoted flag. Store raw_p, adjusted_p and correction; expose q_values only for the FDR method, not for Holm. Invalid/unavailable tests retain their planned family membership and reasons; do not silently shrink the multiplicity denominator after failures.

Choose and freeze permutation counts before execution from the family size, intended decision level and required precision; persist the seed schedule and attempted/valid draws. The minimum attainable randomized p-value is `1/(B+1)` for B valid draws. The existing 200-draw/50-top-dyad exploratory output is not sufficient evidence of a new family gate. Report unresolved Monte Carlo decisions and avoid optional stopping. Sequences, change points, semantic terms, motifs and TE use explicit families rather than unrelated p-value badges.

**STAT-03 — Use precise estimator names and guarded fits.**

Keep the receiver-choice engine as a legitimate sender-conditioned relational-event receiver-choice baseline. Ordinal/choice REMs need not estimate waiting times to be useful; the current coefficients are relative choice odds and cannot be reported as timing/hazard effects. Correct its risk sets, per-conversation history and convergence handling before extending timing. Call the current Hawkes-like calculation an exponential excitation moment baseline and the penalized grouped logistic fit a regularized group-effects MAP baseline; neither implies a fitted multivariate Hawkes likelihood nor estimated hierarchical variance components.

Keep the ten-informative-risk-set refusal and grouped-model guards of 50 messages, five events, five non-events and three participants as legacy computational guards, not scientific adequacy proofs. The six-time-point HMM and twenty-event excitation guard likewise do not license interpretation. Add parameter-count, effective independent information, variation, identifiability, optimizer/convergence and recovery-based eligibility checks. Replacement scientific thresholds must be derived and versioned through LAB-01 before evaluated runs; until supported, the fit is diagnostic or unavailable. Do not arbitrarily pick a larger N and label it validated.


## Improve the linguistic and semantic primitives

**NLP-01-FEATURES — Deterministic reply features without unvalidated acceptance.**

Persist separate feature values, provenance and availability for time gap, turn distance, speaker pair, explicit mentions, quoted-text overlap, named entities, noun phrases, question-answer and dialogue-act compatibility, prior directional reply tendency, topic/context similarity and second-person address. Compute historical features strictly before the source event. Missing parser/NER/topic features are unavailable, not zero. Version the candidate/feature policy and compare candidate recall independently of ranking.

Keep the lexical and encoder rankings separately inspectable; no invented probability from a weighted feature sum. Initially expose these as challenger features and measure recall/precision tradeoffs on blind development references. Promotion of a new candidate policy requires frozen evaluation; the supervised pair/cross-encoder and global decoder remain separate deferred children. Out-of-window native targets stay included and independent full-earlier-conversation reference search remains available.

**NLP-03-LANGUAGE — Language routing and morphological alternatives.**

Add a versioned per-message language-routing observation and span-level script/code/mixed-language markers. Distinguish Russian, English, code, transliterated Russian, names/product terms, mixed and uncertain segments; a Cyrillic/Latin heuristic reports script evidence rather than pretending to be validated language identification. Run pymorphy on supported Russian spans, retaining source offsets; unsupported/mixed segments retain tokens and explicit routing uncertainty. A pinned local language detector may be compared as a non-generative challenger.

Preserve pymorphy alternative analyses, scores and the rule or model used to select one; do not reinterpret parser scores as calibrated probabilities. Downstream ambiguity-sensitive rules may abstain or run alternative analyses. Label the current POS output OpenCorpora→UD-style POS conversion baseline, not full UD parsing. Full dependency/NER/coreference/SRL uses the existing optional typed, pinned local parser and offset validation; failure leaves the deterministic layer and missingness visible.

**SEM-01 — Calendar semantic change with an explicit representation.**

Replace arbitrary corpus-halves comparison in new semantic-change artifacts with per-conversation adjacent calendar-month windows, using the snapshot's resolved timezone policy. Carry empty months explicitly: observed zero activity differs from unobserved coverage. Rolling calendar windows are sensitivity specifications; change-point-selected windows are exploratory or independently evaluated so the same data do not both select a break and provide unqualified significance.

Keep message-vector APD explicitly labeled a contextual message proxy. Compute token/concept-occurrence vectors when a pinned local encoder can return exact token offsets, layer and pooling metadata; otherwise occurrence-level change is unavailable, with the lexical/message proxy shown separately. Do not reuse one message vector as though each term had a distinct contextual token representation. Use bounded pairwise distance aggregation or a frozen sampled-pair manifest with uncertainty. Report occurrences, distinct messages/participants, coverage and frequency/participant/topic controls; corpus-level pooled estimates must disclose composition changes.

Preserve APD as the first statistic and retain MMD, Wasserstein, energy distance and sense-distribution clustering as deferred alternatives. No alternative is selected merely for producing the strongest apparent shift.

Each compared window must independently pass a predeclared eligibility policy with minimum occurrences, minimum distinct messages and minimum distinct participants. Select/version the thresholds on development evidence using LAB-01's eligibility procedure, appropriate to the target conversation/estimand, and freeze them before evaluated comparisons. Show observed counts and failed criteria; insufficient support yields unavailable for that specification. Adjacent calendar months remain the baseline. Quarterly, rolling and occurrence-balanced windows are separately predeclared SpecificationFamily members with frozen boundary construction and the same support checks, never automatic fallbacks for a failed month. Their boundaries retain observation coverage and as-of restrictions; outcome-dependent or future-informed balancing cannot become an as-of predictor.


## Reliability, specification and uncertainty laboratory

**LAB-01 — Recovery tests establish engine eligibility.**

Add `SimulationScenario`, `SimulationRun` and `RecoveryReport` as versioned artifacts using the existing execution framework. Cover receiver-choice/REM, survival, change points, HMM, nulls, community dynamics and Hawkes timing when a fitted timing model exists. Persist DGP parameters, observation/missingness process, seed schedule, repetitions, estimator configuration and truth. Include no-effect/stationary cases, weak effects, short histories, actor churn, irregular gaps, informative truncation/missingness, misspecification and spurious/missed relational events.

Report estimand-specific bias/error, interval coverage when intervals exist, false discoveries, detection power, changepoint-location error, state recovery after label alignment, convergence and computational cost. Simulation validates a statistical engine under the tested DGPs; it does not validate Russian linguistic labels or causal interpretation. Freeze recovery tolerances and sample-eligibility rules on a separate development simulation grid, then evaluate a held-out seed/scenario manifest once. Insufficient evidence keeps the method diagnostic; do not invent gold or claim universal sample-size sufficiency. No need to finish deferred engines to release the laboratory for current baselines.

**LAB-02 — Specification families and negative controls.**

Add `SpecificationFamily` to declare a finite, budgeted set of preprocessing, window, reply-horizon, topic-count, community-resolution, feature-selection and opportunity policies before evaluating results. It references complete run identities rather than mutating configuration in place. Report effect ranges/sign consistency, failed/unavailable specifications and their denominators; never cherry-pick the best result or treat correlated specifications as independent replications.

Apply temporal reversal/future-to-past exposure, dyad/topic shuffles within legal blocks, unrelated concept uptake, pseudo-reply targets and time-reversed point-process controls where the null hypothesis makes them meaningful. A placebo failure is a diagnostic against the claimed interpretation, not automatic proof of its negation. Fit simulations/controls within the same source constraints as the measured process. Specification exploration stays on development/challenge data; frozen tests are evaluated without iterative tuning.

**LAB-03 — Propagate uncertainty without inventing probabilities.**

Define `MeasurementUncertaintyInput` with source artifact/review identity, validity state, score semantics, calibrated probabilities if available, candidate alternatives, disputed/abstained states and dependencies. Uncalibrated cosine, pymorphy rank, rule confidence and human confirmation are not Bernoulli probabilities. Start with explicit-native-only, reviewed-edge, alternative-ranking/threshold and disputed-endpoint specification comparisons; expose when a downstream result changes materially.

Monte Carlo graph draws or multiple imputation are allowed only for a calibrated joint/conditional model whose alternatives and mutual exclusions are explicit. Sample legal endpoint sets, retaining correlated choices and possible no-link states rather than independently sampling every ranked edge. Propagate sampled identity clusters and stance targets coherently, so a draw cannot contain contradictory merges or edges. If probabilities are unavailable, label results sensitivity across alternatives, not posterior intervals. Separate source/measurement, sampling and specification uncertainty; do not average p-values or imply a validated pooling rule where none exists. Domain events in D–F must carry this contract from their first version.

**LAB-04 — Topic and latent-state reliability.**

Create `TopicReliabilityReport` with within-method seed/bootstrap stability, topic-count and preprocessing sensitivity, aligned top-term and document-assignment stability, coverage and failures, plus separate NMF-versus-LDA disagreement. Resample episodes/conversations to respect dependence, align topic labels before comparison, and fit transforms on allowed training history for prediction. McDonald's omega is a deferred diagnostic pending verification that its measurement setup fits these outputs; do not adopt it as a universal promotion score.

Change-point reporting must allow no change: test the maximum searched statistic under a stationary/block-preserving null, with minimum segment length, effect size, search-aware location uncertainty and family adjustment. Keep raw maxima as candidate diagnostics when no valid threshold exists. Include absent months and observational gaps rather than compressing calendar time.

For HMMs, compare a one-state/no-latent-structure baseline with two- and three-state challengers, multiple initializations, held-out likelihood, applicable AIC/BIC, posterior probabilities, occupancy/transition support and bootstrap label-aligned stability. Preserve unlabeled states. A larger hard-EM label sequence alone is not posterior inference. Return unavailable for scientific state estimates until LAB-01's eligibility contract is met; explicit state-space and Bayesian change-point methods remain deferred.

**LAB-05 — Network lineage, sequences and conditional goodness of fit.**

Link independent monthly communities with overlap matrices and Hungarian maximum-overlap assignment, preserving the full overlap matrix so splits/merges are not erased by one-to-one matching. Record persists, splits, merges, appearances/disappearances and member gains/losses as provisional lineage events. Resolve zero-overlap and tied mappings as new/ambiguous lineage; calibrate nontrivial lineage thresholds and resolution sensitivity on simulated churn before substantive claims. Variation of information and overlap are diagnostics. Interaction communities are not position coalitions.

For contiguous act sequences, define support as fraction of eligible complete episodes containing the pattern; confidence and lift use a declared prefix→next-act rule and the same episode population. Return denominators, expected count, standardized departure and adjusted significance under within-episode sequence nulls preserving act marginals; compare an order-preserving/Markov null as a specification when appropriate. Sequence mining/selection occurs on development episodes; held-out testing evaluates frozen patterns. Outcome association stays unavailable until independently evidenced outcomes exist.

Receiver-choice GOF conditions on observed senders/times and simulates eligible receivers, checking degree, reciprocity, triads and receiver concentration. It cannot test generated inter-event times/burstiness because it did not model timing. Fitted REM/Hawkes timing challengers must additionally simulate temporal histories and pass residual/time-rescaling and burstiness/inter-event diagnostics. Spectral radius of the moment heuristic is not proof of fitted Hawkes stability.


## Domain identity, stance, outcomes and knowledge flow

**DOM-01 — Reversible concept and proposition identity.**

Add ConceptMention and ConceptCluster and a versioned PropositionCluster around existing PropositionMention; do not duplicate or rewrite proposition, entity or stance tables. A mention is tied to exact source span/revision, language and producer; a cluster run stores memberships, alternatives and review history. Candidate identity uses bounded lexical/lemma, entity/SRL and pinned encoder signals; scores are similarity evidence until calibrated. Preserve predicate arguments, attribution, negation, modality, time and numeric qualifiers so superficially similar opposites do not collapse.

Support typed relations `SEMANTICALLY_EQUIVALENT`, `REFINES`, `SPECIALIZES`, `REVISES`, `CONTRADICTS`, `RELATED` with explicit source/target scope and evidence. Preserve three distinct identity levels:

- Exact identity: deterministic identical-normalized propositions under a versioned exact-identity key that preserves the predicate arguments, resolved referents/context, attribution, negation, modality, time and numeric qualifiers required above. Matching surface text with unresolved context is not sufficient semantic identity. Normalization does not drop these distinctions, and original mentions remain immutable.
- Reviewed semantic identity: reviewed equivalence can enter baseline accepted grouping and is eligible for validated downstream use only after the independent validation gates below pass.
- Provisional semantic neighborhood: similarity-based neighborhoods are explorable and can feed explicitly exploratory sensitivity runs, including knowledge-flow inspection, but do not become accepted clusters or established adoption/stance claims.

Baseline accepted grouping admits exact identity under the complete exact-identity key or reviewed semantic equivalence; a deterministic exact match is not itself scientific promotion. Refinement/revision/contradiction/relatedness never unions identity. All downstream artifacts record the identity level and cluster/key version used; they cannot silently substitute a neighborhood for an accepted group. Similarity is not transitive: a chain of provisional nearest neighbors must not merge clusters automatically. Merge/split decisions append reversible versions and leave existing references resolvable. Human-confirmed clusters remain scientifically provisional until independent endpoint/pair and cluster-level evaluation passes. Provide a candidate-pair review view and a chronological mention browser with counterexamples/alternatives.

**DOM-02 — Target-aware stance and agreement trajectories.**

Aggregate existing StanceObservation and EpistemicObservation by holder, exact proposition/cluster version, time and evidence. Preserve resolved targets, weighted alternatives, ABSTAIN and DISPUTED; absent observations do not mean neutral stance or belief change. Quoted or attributed views cannot become the speaker's own position without evidence. Show observed transitions, uncertainty and gaps; any carry-forward state is a separately declared specification with elapsed time and support, not an observed fact.

Build a signed position/agreement graph only over comparable target identity and time support. Keep it separate from interaction, semantic similarity, support and attack layers; closeness or co-participation is not agreement. Show shared/contradictory targets and missingness. Position coalitions and persuasion interpretation remain gated; the first deliverable is evidence-backed stance trajectories and agreement primitives.

**DOM-03 — Explicit outcome events and episode goals.**

Model source-linked Question, Proposal, Decision, Commitment and Disagreement objects with append-only outcome events, participants, exact proposition/question endpoints, episode/segmentation run, occurred/observed times, producer, review, evidence, alternatives and status. The initial vocabularies are Question: open/answered/partially_answered/abandoned; Proposal: proposed/discussed/accepted/rejected/superseded; Decision: reached/reversed; Commitment: made/completed/failed/unknown; Disagreement: unresolved/repaired/converged. Lack of observation is a separate unavailable/unknown field, not a forced transition into a terminal label.

Record reopening or reversal as later events, never rewrite previous accepted/answered evidence. Questions can be answered without resolution, proposals discussed without acceptance, and commitments made without observed completion. Silence, a reply edge, an ANSWERS/ACCEPTS rule, or a later topic change cannot alone establish a resolved outcome. Human review is the first operational path; deterministic rules create proposals, not definitive outcome labels. Preserve disputed judgments and competing endpoints.

Add EpisodeGoal for brainstorming, decision, planning, technical debugging, learning, social bonding, support and negotiation, with human-declared versus provisionally inferred basis; allow multiple goals and goal changes. Do not inherit one generic conversation goal as universal episode truth. Sequence/outcome summaries use frozen, independently annotated targets. Health and forecasting are still deferred: these are their eventual target objects, not ready predictors or scores.

**DOM-04 — Exposure and knowledge events without a forced funnel.**

Represent observed, likely, potential and unknown exposure separately. A source-native reply supports observed interaction with that message, not proof that every concept in it was read, understood or endorsed. Likely exposure uses predeclared active-episode participation; potential exposure uses evidenced membership or a labeled opportunity proxy. Concept-specific observed uptake needs evidence for that concept. Do not infer read receipts or historical membership from eventual reuse.

Implement KnowledgeEvent types INTRODUCED, EXPOSED, ACKNOWLEDGED, REUSED, ENDORSED, TRANSMITTED and INCORPORATED_INTO_DECISION, each with concept/proposition version, actor/source/recipient when evidenced, event time, exposure basis, evidence, uncertainty and review. These are separately evidenced events, not mandatory sequential states: reuse may be observed with unknown exposure and acknowledgment does not imply endorsement. Record competing possible sources, independent reinvention and unobserved external sources. INTRODUCED means first observed in the selected observation window, never global intellectual origin.

Each uptake rate declares an actor–concept/opportunity population, observation horizon, prior-uptake exclusions and censoring; report observed/proxy/unknown-exposure populations separately instead of silently dividing by all participants. Track repeat uptake separately from first uptake. Transmission needs source/recipient attribution, not just temporal ordering. Decision incorporation must link to a DOM-03 decision and supporting uptake span; repeated use alone does not establish institutionalization. Retain institutionalization as a later validated interpretation. The UI traces idea→source→opportunity/exposure→reuse/endorsement→decision with gaps and alternatives visible.


## Reference acquisition, validity UI and release

**REF-01 — Blind development acquisition and domain holdouts.**

Reuse the existing reference infrastructure; do not create or label gold-ru-v1. Preserve the Foundation pilot of 80 eligible Russian-text anchors over the full frozen snapshot, 24 blind double-annotated units (30%), deterministic snapshot/seed cohort assignment, and whole-episode 60/20/20 split isolation. Required tasks remain dialogue act, proposition, stance, epistemic state, grounding and argumentation. PRESENT/ABSENT/ABSTAIN are completed judgments; NOT_ANNOTATED is not. A/B require distinct real humans, are mutually blind and immutable after submission; DOUBLE FINAL waits for both, and evaluation consumes only separate FINAL. Frozen manifests and authoritative full-set cockpit counts must survive segmentation migration.

Keep conversation-graph-reference-v1 separate with reply_target/discourse_relation, blind-first full-earlier-conversation target search, candidate recall/MRR/coverage/abstention/out-of-window misses and endpoint-aware per-label relation precision/recall/F1. Add active-learning queues from lexical/encoder, discourse, NLI/argument disagreement, rarity and uncertainty only for training/development or explicit challenge sets. Annotators remain blind to suggestions; retain disagreement rather than forcing artificial consensus.

Reserve representative frozen tests independently of active learning. Domain evaluation holds entire corpora out and records technical/social, dyadic/large/high-volume, Telegram/WhatsApp and code-switched Russian coverage. Public discourse/disentanglement datasets are separate sanity checks, not Russian promotion evidence. Do not upload private corpus content to obtain benchmark results. Cross-corpus evaluation and supervised challenger training remain deferred until appropriate independent data exist; local deterministic development can continue without fabricating annotators.

**REF-02 — Keep promotion separate from delivery.**

Preserve the current scientific gates: span exact/overlap F1; task/class macro/micro F1 and endpoint-aware matching for stance, epistemics, grounding and argument relations, including repeated same-label instances; ECE and Brier only for probabilistic models; five-point macro-F1 non-inferiority margin against a trained annotator and task floors 0.80 simple classification / 0.70 difficult span/relation tasks. Retrieval requires at least 300 Russian queries and recall@20 ≥ 0.90 before synthesis promotion. Failed tasks remain provisional and cannot feed an unqualified composite. Forecasting requires forward-time evaluation; pivotalness requires a calibrated prospectively validated forecaster.

These are preserved target gates, not evidence that they passed. Statistical adequacy procedures for new estimands complement them; they do not weaken them or promote a method on a one-human reference. Before promotion, freeze the task population, independence/splitting unit, comparison protocol and uncertainty procedure on development data. Retain the roughly 1,200-unit future gold-ru-core-v1 size as a planning example, not a required sample. Reserved challenge sets remain challenge-ru-stance-target-v1, challenge-ru-epistemic-attribution-v1, challenge-ru-grounding-repair-v1 and challenge-ru-argument-relations-v1; populate/promote only after the pilot stabilizes its codebook.

When deferred probabilistic classifiers are evaluated, add risk–coverage curves and accuracy/F1 versus abstention alongside ECE/Brier. Define risk, accepted-prediction coverage and task/endpoint matching on the frozen eligible population; show accepted and abstained counts, per-class results and unavailable classes so abstention cannot hide failures by changing the denominator. Select abstention thresholds on development data, freeze the operating policy before held-out evaluation, and report the curve without choosing a new operating point on the test set. No new universal coverage target is imposed.

For new task-specific references, REF-04's SplitUnitPolicy is a required typed manifest field rather than an optional prose declaration. The Foundation pilot's frozen population, splits and promotion gates above remain unchanged.

**REF-03 — Blinded reviewer and codebook drift checks.**

Implement a small sentinel reannotation protocol in D's reference workflow using `ReferenceDriftCheck`:

```text
ReferenceDriftCheck {
  original_judgment
  repeated_judgment
  washout_period
  codebook_version
  annotator_identity
  exact_match
  endpoint_match
  disagreement_reason
}
```

Freeze a sentinel sample from development/reference-workflow material, its sampling manifest, repetition cadence and washout period before the first check; choose and record the actual values during the protocol pilot rather than inventing universal sample sizes or durations. Periodically reinsert these units into the ordinary blind annotation queue without revealing that they are repeats, the earlier answer, model suggestions or a sentinel flag. Keep the same source revision, endpoints and context for within-codebook comparisons. Record a new immutable judgment; do not reopen or overwrite the original A/B/FINAL judgment or frozen reference manifest. Reveal paired results and collect disagreement reasons only after the repeat is independently submitted; a missed washout/repetition is recorded as ineligible or incomplete.

Retain both original and repeated codebook version identities and annotator identities. Report within-annotator, within-codebook exact/endpoint stability separately from before/after-codebook-revision comparisons; never silently pool judgments from different codebooks or reviewers. Expose disagreements and the actual number of eligible repeated units without claiming attribution of drift to a single cause. Sentinel material used to diagnose or revise a codebook stays outside the untouched held-out model evaluation population. This measures intra-rater/codebook stability only: repeated judgments from one person do not count as two independent humans, inter-rater agreement, extra gold units, or scientific validation.

**REF-04 — Required split independence policy for new references.**

Require a typed `SplitUnitPolicy` in every new task-specific reference/evaluation manifest, naming the task and generalization target, independence unit, grouping keys, frozen group-to-split assignment and source/identity versions used to build groups. Freeze it before model training, acquisition-based selection or evaluation. Reject an absent policy or cross-split group leakage for a new reference; do not silently fall back to episode assignment. The frozen Foundation pilot retains its exact whole-episode 60/20/20 policy and memberships, and existing frozen reference manifests are not resplit retroactively.

Use conversation as the default reply/discourse unit; session grouping is an explicitly justified within-conversation evaluation and cannot be presented as unseen-conversation generalization. For semantic identity group concept families and conversation context; for stance group target proposition/cluster plus conversation; for participant models declare whether the claim requires participant-held-out or whole-corpus-held-out evaluation. Forecasting uses forward chronological blocks under OBS-03. Freeze the actual grouping and identity versions: revisions of the same message, linked endpoints or the same selected semantic family cannot leak into different splits through different IDs. When multiple grouping constraints apply, form their connected groups before assignment; if too few independent groups remain, report that limitation or withhold the intended generalization claim rather than weakening isolation. Diagnostic transductive/within-domain results are labeled with their narrower claim.

**REF-05 — Chronological primitive-performance drift.**

Evaluate primitive classifiers on predeclared chronological slices as well as whole-corpus holdouts, using fixed model/producer, codebook and SplitUnitPolicy identities. Calendar-year slices are a baseline reporting option; freeze boundaries and minimum-support rules before seeing errors. Report per-slice sample/endpoint/class support, accuracy/F1, error and abstention/coverage, uncertainty and calibration where the model is probabilistic, alongside aggregate metrics. Unsupported slices remain visible as insufficient evidence rather than disappearing into an acceptable aggregate score.

Separate model-performance change from reference/codebook drift using REF-03 and report changes of participant or terminology composition. A fixed-model retrospective slice report is not proof of prospective performance: historical prediction claims must obey the fitting and feature-availability boundary in OBS-03, and later slices cannot tune earlier models or thresholds. This extends D's evaluation contract; it does not activate deferred supervised training, forecasting or promotion.

**UI-01 — ValidityReport in every analysis surface.**

Add a typed `ValidityReport` referenced by both AnalyticalArtifact and MeasurementResult. It shows input/provenance checks, statistical and temporal eligibility, generalization domains, effective sample/cluster counts, missing controls, uncertainty availability, multiplicity correction, stability/sensitivity and promotion disposition, each with evidence/run links and actionable unavailable reasons. Separate execution completion, source review and scientific validity. A completed task with a failed optional model cannot appear fully validated. Legacy results without a report display an explicit unassessed state.

Render it in the existing workbenches and new identity/outcome/knowledge views, retaining Russian method tips and the complete technical payload. Do not add a parallel dashboard for each shared service. Main cards show what is observed, what is inferred, and why a result is unavailable/provisional; exact configuration is inspectable on demand. Extend the current typed REST/OpenAPI and frontend contracts together, preserve evidence navigation and page large lists. Cover native score semantics, intervals, family correction, uncertainty alternatives and all advertised outputs in the frontend coverage ledger.

**REL-01 — Migrate additively and verify on both databases.**

Use additive Alembic changes for dependency/population/segmentation manifests, uncertainty/validity fields and domain tables, preserving current identifiers and legacy artifact readers. New typed result versions are introduced at implementation time with explicit adapters; do not reuse an old scientific method identity for corrected semantics. Backfill derivable metadata with provenance; unrecoverable producer/segmentation/as-of identity remains unknown, never invented. Migration work must test upgrade→downgrade→upgrade on SQLite and PostgreSQL, including reasoning-graph changes previously untested on PostgreSQL.

Introduce GitHub Actions for PR/push unit/integration tests, backend/frontend lint, frontend type/build and database migration smoke checks with a PostgreSQL service. Use synthetic/public fixtures only. Keep heavier simulation, local-model, full-corpus and million-message analysis gates scheduled nightly or manual/opt-in with resource limits and recorded environments. They cannot be silently skipped while claiming a required scale/scientific gate passed. No model download or private corpus import is implicit in CI.

For this plan revision, baseline tests provide regression evidence only; no implementation fixes or scientific promotion are claimed. During implementation, each tranche exits with its typed API, meaningful regressions, migration evidence, UI navigation/technical payload checks and updated requirement statuses. Retain rollback to existing readers and original result versions until replacement checks pass.

B's execution records and subsequent CI/nightly reproducibility reports attach RUN-04's ExecutionEnvironmentManifest and distinguish logical-analysis replay, numerical agreement and bitwise reproducibility. The existing A first-PR scope remains unchanged; environment capture extends the B run contracts rather than becoming a new prerequisite for A.


## Source-area child inventory

**NLP-01-BASE — NLP-01: implemented baseline.**

Bounded lexical reply candidates and separate E5 challenger. Delivery evidence is the existing source-area implementation at the locked commit and its baseline tests; scientific maturity remains provisional (NLP-20/NLP-21 experimental). Active continuation children: NLP-01-FEATURES, FIX-01. This record means a baseline exists, not that the source area is complete.

**NLP-01-LATER — NLP-01: retained challenger scope.**

**Deferred:** Supervised pair classifier, cross-encoder challenger and global graph decoder. Unlock: Independent frozen reply references and calibrated probabilities before promotion. These are comparison candidates, not a commitment to ship every alternative. Select the minimum challenger needed for the declared task on development evidence and freeze the comparison protocol before independent evaluation; failure retains the baseline/provisional boundary.

**NLP-02-BASE — NLP-02: implemented baseline.**

Message-level discourse rules and review/reference workflow. Delivery evidence is the existing source-area implementation at the locked commit and its baseline tests; scientific maturity remains provisional (NLP-20/NLP-21 experimental). Active continuation children: FIX-01, FIX-02. This record means a baseline exists, not that the source area is complete.

**NLP-02-LATER — NLP-02: retained challenger scope.**

**Deferred:** EDU segmentation, trained relation/structure parser, semi-supervised and cross-domain challengers. Unlock: Stable discourse codebook, independent endpoint references and full-earlier-conversation candidate-recall evaluation. These are comparison candidates, not a commitment to ship every alternative. Select the minimum challenger needed for the declared task on development evidence and freeze the comparison protocol before independent evaluation; failure retains the baseline/provisional boundary.

**NLP-03-BASE — NLP-03: implemented baseline.**

Exact-offset morphology/UD-style POS, noun phrases, negation/modals; typed optional parser. Delivery evidence is the existing source-area implementation at the locked commit and its baseline tests; scientific maturity remains provisional (NLP-20/NLP-21 experimental). Active continuation children: NLP-03-LANGUAGE. This record means a baseline exists, not that the source area is complete.

**NLP-03-LATER — NLP-03: retained challenger scope.**

**Deferred:** Validated dependency parser, SRL and model-based NER across mixed Russian text. Unlock: Pinned local parser, exact offset contract and independent task references. These are comparison candidates, not a commitment to ship every alternative. Select the minimum challenger needed for the declared task on development evidence and freeze the comparison protocol before independent evaluation; failure retains the baseline/provisional boundary.

**NLP-04-BASE — NLP-04: implemented baseline.**

Local-only embeddings/parser/pair-classification adapter contracts. Delivery evidence is the existing source-area implementation at the locked commit and its baseline tests; scientific maturity remains provisional (NLP-20/NLP-21 experimental). Active continuation children: RUN-01, OPS-02. This record means a baseline exists, not that the source area is complete.

**NLP-04-LATER — NLP-04: retained challenger scope.**

**Deferred:** Task-specific encoder fine-tuning and model comparisons: XLM-R, RoBERTa, ModernBERT-like, ELECTRA, sentence and cross-encoders. Unlock: Suitable blind training/development data, explicit local provisioning and frozen evaluation. These are comparison candidates, not a commitment to ship every alternative. Select the minimum challenger needed for the declared task on development evidence and freeze the comparison protocol before independent evaluation; failure retains the baseline/provisional boundary.

**NLP-05-BASE — NLP-05: implemented baseline.**

Pinned optional NLI channel independent of truth. Delivery evidence is the existing source-area implementation at the locked commit and its baseline tests; scientific maturity remains provisional (NLP-20/NLP-21 experimental). Active continuation children: FIX-02, RUN-01. This record means a baseline exists, not that the source area is complete.

**NLP-05-LATER — NLP-05: retained challenger scope.**

**Deferred:** Calibrated domain NLI and implicit-entailment challenge evaluation. Unlock: Independent proposition-pair references including attribution, negation and implicit cases. These are comparison candidates, not a commitment to ship every alternative. Select the minimum challenger needed for the declared task on development evidence and freeze the comparison protocol before independent evaluation; failure retains the baseline/provisional boundary.

**NLP-06-BASE — NLP-06: implemented baseline.**

Rule argument components, candidates and endpoint-ambiguity abstention. Delivery evidence is the existing source-area implementation at the locked commit and its baseline tests; scientific maturity remains provisional (NLP-20/NLP-21 experimental). Active continuation children: FIX-02. This record means a baseline exists, not that the source area is complete.

**NLP-06-LATER — NLP-06: retained challenger scope.**

**Deferred:** Specialized component/relation classifier and graph-structural argument decoder. Unlock: Stable proposition endpoints, support/attack/none references and independent comparison. These are comparison candidates, not a commitment to ship every alternative. Select the minimum challenger needed for the declared task on development evidence and freeze the comparison protocol before independent evaluation; failure retains the baseline/provisional boundary.

**NLP-07-BASE — NLP-07: implemented baseline.**

Regularized sender-conditioned receiver choice. Delivery evidence is the existing source-area implementation at the locked commit and its baseline tests; scientific maturity remains provisional (NLP-20/NLP-21 experimental). Active continuation children: OBS-02, STAT-03, LAB-05. This record means a baseline exists, not that the source area is complete.

**NLP-07-LATER — NLP-07: retained challenger scope.**

**Deferred:** Sender/event-timing hazards, cyclic/transitive and participation-shift covariates. Unlock: History-valid risk sets and simulation/conditional GOF; timing model validated separately. These are comparison candidates, not a commitment to ship every alternative. Select the minimum challenger needed for the declared task on development evidence and freeze the comparison protocol before independent evaluation; failure retains the baseline/provisional boundary.

**NLP-08-BASE — NLP-08: implemented baseline.**

First-explicit-reply Kaplan–Meier risk table. Delivery evidence is the existing source-area implementation at the locked commit and its baseline tests; scientific maturity remains provisional (NLP-20/NLP-21 experimental). Active continuation children: FIX-03. This record means a baseline exists, not that the source area is complete.

**NLP-08-LATER — NLP-08: retained challenger scope.**

**Deferred:** Cox PH, accelerated failure time and frailty; time to resolution, acceptance, re-entry or topic end. Unlock: Defined eligible outcomes/censoring, adequate clusters, proportional-hazards or alternative model checks. These are comparison candidates, not a commitment to ship every alternative. Select the minimum challenger needed for the declared task on development evidence and freeze the comparison protocol before independent evaluation; failure retains the baseline/provisional boundary.

**NLP-09-BASE — NLP-09: implemented baseline.**

Fixed-decay exponential excitation moment diagnostic. Delivery evidence is the existing source-area implementation at the locked commit and its baseline tests; scientific maturity remains provisional (NLP-20/NLP-21 experimental). Active continuation children: STAT-03, LAB-05. This record means a baseline exists, not that the source area is complete.

**NLP-09-LATER — NLP-09: retained challenger scope.**

**Deferred:** Sparse fitted multivariate Hawkes baseline intensity/kernel/regularization/likelihood. Unlock: Adequate actor/event complexity, synthetic recovery, residual and temporal GOF; no causal trigger claim. These are comparison candidates, not a commitment to ship every alternative. Select the minimum challenger needed for the declared task on development evidence and freeze the comparison protocol before independent evaluation; failure retains the baseline/provisional boundary.

**NLP-10-BASE — NLP-10: implemented baseline.**

Directional style delta against whole-snapshot baseline. Delivery evidence is the existing source-area implementation at the locked commit and its baseline tests; scientific maturity remains provisional (NLP-20/NLP-21 experimental). Active continuation children: FIX-04. This record means a baseline exists, not that the source area is complete.

**NLP-10-LATER — NLP-10: retained challenger scope.**

**Deferred:** Broader validated Russian syntax, vocabulary, terminology, formality, hedge/certainty inventory and adjusted multilevel accommodation. Unlock: Independent feature validity plus reliable topic/act controls and cluster-level sensitivity. These are comparison candidates, not a commitment to ship every alternative. Select the minimum challenger needed for the declared task on development evidence and freeze the comparison protocol before independent evaluation; failure retains the baseline/provisional boundary.

**NLP-11-BASE — NLP-11: implemented baseline.**

Message-vector APD across corpus halves; explicit proxy. Delivery evidence is the existing source-area implementation at the locked commit and its baseline tests; scientific maturity remains provisional (NLP-20/NLP-21 experimental). Active continuation children: SEM-01. This record means a baseline exists, not that the source area is complete.

**NLP-11-LATER — NLP-11: retained challenger scope.**

**Deferred:** MMD, Wasserstein, energy distance and contextual sense-distribution challengers. Unlock: Reliable token/occurrence representations, calendar/specification controls and held-out change references. These are comparison candidates, not a commitment to ship every alternative. Select the minimum challenger needed for the declared task on development evidence and freeze the comparison protocol before independent evaluation; failure retains the baseline/provisional boundary.

**NLP-12-BASE — NLP-12: implemented baseline.**

Static NMF/LDA with trajectories and ARI. Delivery evidence is the existing source-area implementation at the locked commit and its baseline tests; scientific maturity remains provisional (NLP-20/NLP-21 experimental). Active continuation children: LAB-04. This record means a baseline exists, not that the source area is complete.

**NLP-12-LATER — NLP-12: retained challenger scope.**

**Deferred:** Dynamic/structural topic models, BERTopic-like/HDBSCAN challengers and McDonald omega diagnostic. Unlock: Within-method reliability, an appropriate omega measurement model and fit-time population controls. These are comparison candidates, not a commitment to ship every alternative. Select the minimum challenger needed for the declared task on development evidence and freeze the comparison protocol before independent evaluation; failure retains the baseline/provisional boundary.

**NLP-13-BASE — NLP-13: implemented baseline.**

Binary-SSE and CUSUM maxima as candidate diagnostics. Delivery evidence is the existing source-area implementation at the locked commit and its baseline tests; scientific maturity remains provisional (NLP-20/NLP-21 experimental). Active continuation children: LAB-04. This record means a baseline exists, not that the source area is complete.

**NLP-13-LATER — NLP-13: retained challenger scope.**

**Deferred:** Bayesian online change points, PELT and alternative cost models. Unlock: No-change null, search-aware family control, simulation recovery and data-independent protocol freeze. These are comparison candidates, not a commitment to ship every alternative. Select the minimum challenger needed for the declared task on development evidence and freeze the comparison protocol before independent evaluation; failure retains the baseline/provisional boundary.

**NLP-14-BASE — NLP-14: implemented baseline.**

Two-state hard-EM Gaussian sequence with anonymous labels. Delivery evidence is the existing source-area implementation at the locked commit and its baseline tests; scientific maturity remains provisional (NLP-20/NLP-21 experimental). Active continuation children: LAB-04. This record means a baseline exists, not that the source area is complete.

**NLP-14-LATER — NLP-14: retained challenger scope.**

**Deferred:** Explicit state-space models and dyad latent-state challengers. Unlock: Effective-sample/identifiability gates, posterior/filtering validation and comparison to no-state baseline. These are comparison candidates, not a commitment to ship every alternative. Select the minimum challenger needed for the declared task on development evidence and freeze the comparison protocol before independent evaluation; failure retains the baseline/provisional boundary.

**NLP-15-BASE — NLP-15: implemented baseline.**

Separate static/monthly Leiden community snapshots. Delivery evidence is the existing source-area implementation at the locked commit and its baseline tests; scientific maturity remains provisional (NLP-20/NLP-21 experimental). Active continuation children: LAB-05, DOM-02. This record means a baseline exists, not that the source area is complete.

**NLP-15-LATER — NLP-15: retained challenger scope.**

**Deferred:** Dynamic SBM, temporal/multilayer and signed community models; substantive coalition migration. Unlock: Stable lineage and distinct validated interaction/position/knowledge layers. These are comparison candidates, not a commitment to ship every alternative. Select the minimum challenger needed for the declared task on development evidence and freeze the comparison protocol before independent evaluation; failure retains the baseline/provisional boundary.

**NLP-16-BASE — NLP-16: implemented baseline.**

Reciprocal/transitive motifs with pooled target shuffles. Delivery evidence is the existing source-area implementation at the locked commit and its baseline tests; scientific maturity remains provisional (NLP-20/NLP-21 experimental). Active continuation children: STAT-01, STAT-02. This record means a baseline exists, not that the source area is complete.

**NLP-16-LATER — NLP-16: retained challenger scope.**

**Deferred:** Richer dialogue/temporal motifs interpreted as mediation, brokerage or diffusion. Unlock: Opportunity-valid nulls, endpoint validity and controlled independent interpretation. These are comparison candidates, not a commitment to ship every alternative. Select the minimum challenger needed for the declared task on development evidence and freeze the comparison protocol before independent evaluation; failure retains the baseline/provisional boundary.

**NLP-17-BASE — NLP-17: implemented baseline.**

Contiguous dialogue-act n-grams and transitions. Delivery evidence is the existing source-area implementation at the locked commit and its baseline tests; scientific maturity remains provisional (NLP-20/NLP-21 experimental). Active continuation children: LAB-05, DOM-03. This record means a baseline exists, not that the source area is complete.

**NLP-17-LATER — NLP-17: retained challenger scope.**

**Deferred:** PrefixSpan/non-contiguous sequential patterns and frequent episodes. Unlock: Frozen development-selected patterns, legal nulls and validated outcomes for outcome association. These are comparison candidates, not a commitment to ship every alternative. Select the minimum challenger needed for the declared task on development evidence and freeze the comparison protocol before independent evaluation; failure retains the baseline/provisional boundary.

**NLP-18-BASE — NLP-18: implemented baseline.**

Seeded generic permutation test and within-conversation dyad null. Delivery evidence is the existing source-area implementation at the locked commit and its baseline tests; scientific maturity remains provisional (NLP-20/NLP-21 experimental). Active continuation children: STAT-01, STAT-02, LAB-02. This record means a baseline exists, not that the source area is complete.

**NLP-18-LATER — NLP-18: retained challenger scope.**

**Deferred:** Additional sender/time/degree/activity/topic-window nulls and efficient constrained samplers. Unlock: Per-estimand exchangeability, preserved constraints, sampler distribution and mixing validation. These are comparison candidates, not a commitment to ship every alternative. Select the minimum challenger needed for the declared task on development evidence and freeze the comparison protocol before independent evaluation; failure retains the baseline/provisional boundary.

**NLP-19-BASE — NLP-19: implemented baseline.**

Grouped logistic MAP with fixed Gaussian penalties. Delivery evidence is the existing source-area implementation at the locked commit and its baseline tests; scientific maturity remains provisional (NLP-20/NLP-21 experimental). Active continuation children: STAT-03. This record means a baseline exists, not that the source area is complete.

**NLP-19-LATER — NLP-19: retained challenger scope.**

**Deferred:** Frequentist GLMM or Bayesian multilevel model with estimated variance components and intervals; interactions/topic/time/recipient effects. Unlock: Defined outcomes and independent clusters, supported hierarchy and simulation/fit/interval calibration. These are comparison candidates, not a commitment to ship every alternative. Select the minimum challenger needed for the declared task on development evidence and freeze the comparison protocol before independent evaluation; failure retains the baseline/provisional boundary.

**NLP-20-BASE — NLP-20: implemented baseline.**

Weekly-state plug-in TE, circular-shift null and experimental I-min PID. Delivery evidence is the existing source-area implementation at the locked commit and its baseline tests; scientific maturity remains provisional (NLP-20/NLP-21 experimental). Active continuation children: STAT-02, LAB-02, LAB-03. This record means a baseline exists, not that the source area is complete.

**NLP-20-LATER — NLP-20: retained challenger scope.**

**Deferred:** Alternative discrete/nonparametric TE/PID estimators and bias/discretization/history sensitivity. Unlock: Effective-sample, stationary/surrogate validity and family control; remains experimental. These are comparison candidates, not a commitment to ship every alternative. Select the minimum challenger needed for the declared task on development evidence and freeze the comparison protocol before independent evaluation; failure retains the baseline/provisional boundary.

**NLP-21-BASE — NLP-21: implemented baseline.**

Russian valence/arousal/dominance and anger/fear/sadness/joy/frustration lexicon signals. Delivery evidence is the existing source-area implementation at the locked commit and its baseline tests; scientific maturity remains provisional (NLP-20/NLP-21 experimental). Active continuation children: NLP-03-LANGUAGE, UI-01. This record means a baseline exists, not that the source area is complete.

**NLP-21-LATER — NLP-21: retained challenger scope.**

**Deferred:** Contextual sequence/graph affect classifiers including speaker dependencies. Unlock: Independent linguistic-affect labels; no inference of internal emotions. These are comparison candidates, not a commitment to ship every alternative. Select the minimum challenger needed for the declared task on development evidence and freeze the comparison protocol before independent evaluation; failure retains the baseline/provisional boundary.

**NLP-22-BASE — NLP-22: implemented baseline.**

Entity mentions and bounded uncertain coreference alternatives. Delivery evidence is the existing source-area implementation at the locked commit and its baseline tests; scientific maturity remains provisional (NLP-20/NLP-21 experimental). Active continuation children: NLP-03-LANGUAGE, DOM-01. This record means a baseline exists, not that the source area is complete.

**NLP-22-LATER — NLP-22: retained challenger scope.**

**Deferred:** Validated model-based coreference/entity linking and cross-message mention clustering. Unlock: Reversible mention links, exact offsets and independent ambiguity-aware references. These are comparison candidates, not a commitment to ship every alternative. Select the minimum challenger needed for the declared task on development evidence and freeze the comparison protocol before independent evaluation; failure retains the baseline/provisional boundary.


## Explicitly deferred interpretations

**DEFER-LLM — Generative and composite layers.**

All generative LLM methods remain deferred: annotation/extraction, model teaching or synthetic gold, semantic adjudication, narrative interpretation and autonomous hypothesis generation. Composite influence, power, persuasion, position coalitions, relationship state, conversation health, forecasting, pivotal moments and automated hypothesis discovery also remain deferred behind the preserved scientific gates and their requisite validated primitives/outcomes. No universal health score or causal claim is introduced. Institutionalization is a later interpretation requiring a separately validated repeated/practice/decision-uptake definition; INCORPORATED_INTO_DECISION alone is not equivalent to it.

**DEFER-CAUSAL — Identification requirements.**

**Deferred; no causal implementation in A–F.** Before any later claim using caused, persuaded or influenced in a causal sense, require an explicit estimand; treatment/exposure and outcome definitions; causal DAG or identification argument; pre-treatment covariate policy; temporal ordering; positivity/overlap; interference/spillover and missingness assumptions; alternative exposure sources; unmeasured-confounding sensitivity; and negative controls/placebos.

Record identification strength as `descriptive`, `associational`, `quasi-causal`, or `causal`. This classification describes the supported claim, not a promotion ladder or an automatic result of satisfying a form. Preserve the existing identification_design_id requirement for quasi-causal/causal research and the L4 requirement for a causal finding. Explicitly model or justify the relevant interference structure in group conversations: exposure to one actor can change others' behavior and their subsequent exposures, so participant treatments cannot silently be assumed independent. Specify the exposure mapping and direct/spillover estimand under that argument, using the observation/opportunity substrate rather than treating it as sufficient identification.

Missing overlap, unresolved spillovers, unsupported temporal/covariate policy or inadequate sensitivity evidence withholds the causal interpretation and retains only the supported descriptive/associational result. Validated primitives, temporal prediction, a reply coefficient or a successful placebo alone do not establish causality. This reserves the future scientific contract and leaves influence/power/persuasion and all causal work outside the continuation's implementation tranches.

**DEFER-CALIBRATION — Data-dependent methods remain blocked on real evidence.**

External-domain validation, full scientific promotion, calibrated posterior graph/cluster imputation, trained reply/discourse/NLI/argument models and pgvector interactive indexing remain deferred until their stated data, calibration or operational prerequisites exist. Preserve the ability to proceed with local rules, blind human review and sensitivity analyses without declaring those prerequisites satisfied. No human annotation work, model provisioning, public-data license check or prospective study is silently assumed completed by this implementation plan.


## Acceptance scenarios and stop conditions

**TEST-01 — Executable tranche acceptance.**

Acceptance checks attach to child IDs and concrete expected behavior, not only payload presence:

- RUN-01: same frozen inputs reuse one artifact; two embedding producers cannot mix; requested missing producer is unavailable; later feature coverage/review changes produce a different identity; old TF-IDF results replay unchanged.
- RUN-02/RUN-03: append/backfill/edit imports cannot alter prior membership; old frozen annotation splits remain intact; population pages reconstruct exact counts/hashes; legacy unknown segmentation is not fabricated.
- OBS-01/OBS-02/OBS-03: later first appearances are absent from earlier risk sets; membership join/leave evidence wins over a proxy; source self-replies are retained but excluded from the interpersonal estimand; tied/unknown timestamps expose limitations; appending future text/edits/model fits cannot change a historical eligible feature.
- FIX-01/FIX-02: “Why did Redis cause the outage?” / “It did not” may be an answer without support; “A is faster, B is cheaper” may contrast without attack; quoted cues do not license edges; multi-proposition endpoints abstain; localized Cyrillic/emoji spans reconstruct.
- FIX-03/FIX-04: compare hand-computable and trusted-package KM/Greenwood values; test all-censored/tied/boundary/empty cases; no interval method label without returned uncertainty; a single reply and absent prior baseline cannot produce confident coordination.
- STAT-01/STAT-02: enumerate small legal null worlds and compare sampler probabilities; never emit illegal cross-conversation/future-actor/self assignments; infeasible or exhausted nulls are unavailable; Holm/BH match trusted calculations; zero-count eligible dyads stay in the family; selected-top-count tests cannot appear unqualified; report Monte Carlo resolution limits.
- LAB-01/LAB-04/LAB-05: stationary simulations produce a no-change possibility with controlled family error; state labels and community IDs are aligned for stability; short/degenerate histories withhold interpretation; held-out seeds assess recovery and interval coverage; conditional receiver simulation does not claim timing GOF.
- DOM-01/DOM-02: A≈B and B≈C do not automatically merge A with C; negation/attribution/quantity changes remain distinguishable; cluster split/merge replay preserves old stance targets; unknown/disputed is distinct from neutral; interaction edges do not become agreement.
- DOM-03/DOM-04: replied-to is not resolved, silence is not rejected, acceptance is not commitment completion; decisions can reverse; reuse can have unknown source/exposure; acknowledgment is not endorsement; decision incorporation needs an actual decision endpoint; missing early history prevents an origin claim.
- REF-01/UI-01/REL-01: blind review and immutable held-out cohorts persist; corrected score/interval/validity fields reach every relevant UI; legacy payloads remain inspectable; SQLite and PostgreSQL migrations replay; scale/cancel/resume checks exercise analyses as well as import.

Stop or downgrade when required source identity, observation completeness, eligible population, sample support, convergence, calibration, null feasibility or independent evaluation is missing. Return typed reasons and retain baseline/history; do not fill unavailable with zero, rename failure as success, or weaken a gate. A tranche may be implementation-complete while its outputs remain provisional and later challengers remain deferred.
## Completion audit and remaining delivery steps

This section is a proposed completion sequence, pending acceptance. It operationalizes the preceding requirements after inspection of the current implementation. It does not change A–F, the first-PR scope, baseline defaults, statistical thresholds, scientific promotion gates or deferred unlock conditions. Read the achieved-results assessment in [the completion audit](algorithmic-nlp-completion-audit.md) and its requirement matrix; evidence of implementation and evidence of scientific adequacy have separate meanings.

Execute the remaining correctness and reproducibility work before claiming completion of its dependent domain analyses. Each step carries its original requirement dependencies below; step identifiers are tracking children, not new source areas or replacements for the original requirements. Complete the applicable typed API, regression, migration, Russian workbench and evidence-ledger checks together. Preserve original identifiers and legacy readers through additive changes. Freeze concrete schema and policy versions at implementation time; this revision does not invent a new universal scientific threshold, sample size, tolerance or deadline.

### CLOSE-01 — Reconcile the canonical completion projection

Dependencies: GOV-01, GOV-02, PLAN-01, TEST-01.

Generate runtime inventory and current verification summaries from one versioned projection of the canonical requirement ledger plus recorded delivery evidence. Keep source-area parents, inherited baseline contracts, implementation children, evaluation obligations, guardrails and deferred alternatives distinguishable. A preservation-ledger record is not automatically a runtime capability, and area breadth is not a completion denominator. Map every active continuation obligation to accountable capability children or an explicit cross-cutting acceptance mapping, including OBS-03 and TEST-01; retained deferred alternatives must remain discoverable with their exact reasons and unlock conditions.

Bind source paragraph and audit IDs, evidence paths, tests, producer/configuration, dependencies and verified implementation commits. Preserve the identity of the historical FIX-03 A-stage correction while distinguishing it from the current C-stage survival implementation; avoid double-counting historical stages as current obligation completion. Validate dependencies across both canonical requirement IDs and capability-child IDs. Correct tranche metadata against the approved A–F table while retaining existing child identifiers and implementation chronology as separate evidence. Record any uncommitted implementation evidence by content identity until a real implementing commit exists; never fabricate a commit.

Acceptance: a ledger addition, omitted active obligation, absent audit mapping, invalid evidence/commit reference, unresolved dependency or unsupported lifecycle claim fails consistency checks. Lifecycle values require their own evidence and are never inferred from ledger role or a green unit suite. Publish explicitly scoped denominators for current active child delivery and scientific maturity, source-area breadth and deferred obligations. Preserve historical verification reports with their original scope and execution identity; publish a distinct current report rather than rewriting historical PASS evidence.

### CLOSE-02 — Complete explicit build selectors and execution replay

Dependencies: RUN-01, RUN-02, RUN-03, RUN-04, OPS-01, REL-01.

Audit each existing producer/build/result route for explicit snapshot, consumed run/set and configuration selectors. Complete the missing selectors in Foundation, linguistic analysis, conversation/reasoning graphs, interaction dynamics, statistical synthesis, experimental dynamics and overview as applicable. Validate corpus/snapshot ownership, completed dependencies and ambiguous selection before cache lookup. Resolve convenience latest choices once and pin them; preserve existing defaults for clients that omit selectors. Historical rebuilding after append/backfill/edit must use the selected frozen snapshot and dependencies.

Integrate the existing environment-compatibility comparison with an explicit repeat-execution path for completed analyses under the same logical specification. Ordinary cache retrieval cites the producing execution's environment. A requested incompatible replay must create a separately recorded execution and retain its output, logical specification identity, actual environment and comparison evidence; changing a seed or algorithm merely to evade the cache is not replay. Keep output identity and execution identity distinct from logical specification identity, using the existing durable execution framework. Freeze method compatibility conditions and any numerical tolerances before comparison. Missing policy, environment or output provenance returns an actionable unavailable reason.

Acceptance: exercise two snapshots and multiple eligible producer runs through public selectors; reject foreign-scope, incomplete and ambiguous dependencies. Unchanged inputs reuse the expected artifact. A requested replay after changed threads/backends/dependencies produces retained execution/output records under the same logical specification; original outputs remain readable. Compare bitwise identity independently from predeclared numerical tolerances, and detect a deterministic discrepancy. Migrate additively and prove legacy readers and checkpoints survive.

Separate completed-result cache reuse from active-task lookup and failed-attempt recovery. In particular, retrying a failed semantic-identity run must perform a recoverable execution rather than returning its incomplete result forever. Reuse the existing task/attempt framework, preserve failure provenance and prevent duplicate partially committed mentions/clusters. Inject failure after a committed stage, retry the same frozen specification, and verify completion and old failure evidence.

### CLOSE-03 — Close domain source and identity scope boundaries

Dependencies: RUN-01, RUN-02, OBS-01, OBS-02, DOM-01, DOM-03, DOM-04.

Bind every exposure or outcome endpoint to the selected snapshot revision, conversation, segmentation and identity version. A corpus-wide native relation is only evidence when its source and target belong to the selected frozen population; later imported replies or edits cannot enter an old knowledge summary. Validate user-supplied evidence endpoints against ownership and their exact source spans. Stable processing order at tied timestamps does not establish a prior causal source. Preserve unresolvable identity/ordering as explicit limitations and alternatives.

For decision incorporation, validate the decision's pinned outcome state and semantic/segmentation compatibility with the knowledge analysis, then retain the reached/reversed event evidence and the independently supported matching uptake span. Do not silently substitute the current identity version or a different conversation endpoint. Define whether the record describes incorporation at its event time or currently active decision use; a later reversal appends history and is visible under the declared interpretation.

Resolve deictic time such as today against the source date and snapshot timezone policy before accepting exact proposition equivalence; when context cannot be resolved, abstain from exact grouping with the reason retained. Matching temporal words on different dates is insufficient. Version corrected keys/clusters and preserve prior identity artifacts. Test same-day repetition, different-day references and unknown timezone/context.

When joining stance and exposure for a temporal diagnostic, validate common consumed proposition/cluster-version support. An unmatched or incompatible version is unavailable/excluded with its reason and denominator accounting, not evidence of absent prior stance. Compare the actual target identity manifests; stance and knowledge state hashes use different shapes and cannot simply be equated. Test a cluster revision with unchanged members and preserve the original stance artifact.

Acceptance: append a later native reply and verify old selected-snapshot exposure and denominators stay unchanged; reject cross-snapshot revisions, incompatible endpoint identities and unsupported source/recipient attribution. Exercise tied timestamps, unknown actors, revised clusters, disputed endpoints, reversal and corrected historical evidence. All unavailable cases retain their source records and reasons.

### CLOSE-04 — Make append-only review judgments safe for summaries

Dependencies: DOM-03, DOM-04, LAB-03, OBS-02.

Distinguish an independently evidenced event from another judgment about that event. Preserve immutable review history and competing judgments while computing uptake/event denominators from the declared event unit. Confirming a deterministic reuse, retrying a submission or submitting a second reviewer judgment must not silently count as another reuse or repeat uptake. Define and version event identity, idempotency and the policy for conflicting review states before aggregation; preserve unresolved disagreement rather than inventing consensus or a probability.

Order outcome state by the declared event-time policy while retaining observed/review times and append sequence. A newly recorded judgment about an earlier occurrence cannot silently replace a later reached/reversed/answered state; distinguish correction, new occurrence and reopened state explicitly. Preserve the live append-only review workflow and the original vocabulary.

Apply the declared occurred-time, tie and conflict policy to EpisodeGoal ADD/END active-state projection and action validation at the declared temporal boundary, separately for human-declared and provisionally inferred goals. A backfilled goal record cannot silently reactivate a goal ended later. Preserve append sequence as review history and validate a historical END against eligible goal state at that event boundary, rather than against the current append-ordered view.

Define whether later semantic candidate judgments supersede a reviewer judgment or represent competing votes. A later rejection/dispute must expose the accepted cluster's unresolved support or trigger an explicit reviewed split/retraction according to that declared policy. Provide an atomic operation that appends replacement cluster versions, validates every member against the pinned foundation/snapshot and records supporting reviews, while preserving old targets. Do not reinterpret a pair rejection as an automatic global split without the declared adjudication rule.

Acceptance: confirm/reject/dispute/abstain on a candidate without duplicate event counts; resubmit the same operational action without duplicate uptake; retain all judgments and alternatives. Test later-recorded earlier events, equal times, reopened questions and reversed/reached decisions against the declared ordering. Unknown remains distinct from neutral, missing observation and rejection.

Also test out-of-order and equal-time EpisodeGoal ADD/END records under the same policy, including an earlier ADD recorded after a later END, historical END validation, and separate human-declared versus provisionally inferred state. Preserve the original goal records and explicit conflict/unavailable reasons.

### CLOSE-05 — Freeze the state actually consumed by an analysis

Dependencies: RUN-01, RUN-03, DOM-01, DOM-02, DOM-03, DOM-04, LAB-02, LAB-03.

Live outcome, goal, identity and knowledge workbenches may expose new append-only records. Any derived analytical summary, specification comparison, negative control or decision-use analysis must instead resolve an immutable consumption manifest before cache lookup. Cover precisely the consumed object/event/review/goal memberships, content hashes, identity versions and aggregation policy; a discovery run ID alone does not freeze its subsequently appended reviews. Reuse or extend the existing event-set bindings and population/dependency manifests rather than creating another execution framework.

Separate latest review views from version-pinned analytical results in the API and workbench. Changing consumed state creates a new analysis identity; existing immutable artifacts and their endpoint references replay unchanged. Record the precise reached/reversed decision event and supporting uptake identity used. When old consumption membership cannot be recovered, label that legacy provenance unknown and create a distinct rebuilt analysis rather than claiming a reconstructed historical state.

Acceptance: freeze a result, append outcome/goal/knowledge/identity review changes, and prove the original result/content/membership replay exactly while a newly requested analysis uses a distinct identity. Verify a negative-control consumer detects changed event-set membership, including corrections after human review. Do not demand that a deliberately live review endpoint itself be immutable.

### CLOSE-06 — Finish availability through domain and control dependencies

Dependencies: OBS-03, RUN-01, DOM-01, DOM-02, DOM-03, DOM-04, LAB-02, REF-05.

Propagate source-revision, fitting-support, semantic identity, review and event evidence availability through every consumed dependency edge, with support intervals and computation time. Include outcomes, episode goals, knowledge events and controls. The event date alone never establishes when a later human judgment or edit was available. Domain summaries using full-window identity fits or future-bracketed episode participation must declare a bounded retrospective scope. Deliberate future-to-past negative controls describe their diagnostic transformation and cannot masquerade as an eligible predictor.

Expose inherited availability and unknown reasons in typed results, ValidityReport and evidence navigation. A predictive consumer must reject future or unknown required input/fit/review availability; a retrospective result can remain useful with the actual bounded scope disclosed. Reuse existing source/feature/identity/stance availability machinery. Do not activate forecasting, trained challengers or calibrated imputation to close this contract.

Acceptance: append future text, later edits, future fits and later reviews while holding a historical prediction boundary fixed; earlier eligible inputs and opportunities remain unchanged or become explicitly unavailable when reconstruction is impossible. Independently verify late computation of genuinely historical data remains allowed. Distinguish a full-window retrospective exposure proxy from observed concept exposure and prospective evidence.

### CLOSE-07 — Complete the connected operator workbench

Dependencies: GOV-01, UI-01, DOM-01, DOM-02, DOM-03, DOM-04, REF-01, REF-03, REF-04, REF-05.

Render the canonical capability projection in the existing application with source-area breadth, active child delivery and independent lifecycle/maturity counts and explicit denominators. Include deferred reasons/unlocks and drill-through evidence/producer/commit information. Extend typed REST/OpenAPI and frontend contracts together; do not infer validated or promoted status from a completed task.

Complete practical human entry/review paths for domain objects, outcome transitions, goal changes and concept/proposition knowledge events, including creating a Decision when deterministic discovery cannot create one. Make pinned outcome/identity/segmentation and analytical-state selectors usable where required, and keep live review versus frozen analytical scope visible. Connect the new reference acquisition, split/drift and chronological reports to the existing annotation/evaluation workflow where a missing surface prevents the declared operator action. Keep reviewer identities real, blind reference payloads free of suggestions/repeat flags, and unsupported or unassessed dimensions explicit.

Expose validated reviewed cluster split/retraction, historical domain run selection and outcome dependency selection through the existing workbenches. Add temporal-scope and evidence-availability fields to the explicit domain frontend types as well as the inspectable technical payload; render their practical unavailable/retrospective meaning using the shared validity surface.

Acceptance: exercise the real application/API path from exact source evidence to a reviewed Decision and supporting uptake to decision incorporation, plus goal changes and conflicting judgments. Exercise capability counts, paging, Russian method help, unavailable reasons, source/revision navigation and complete raw payloads. Update the frontend coverage ledger with evidence for the added surfaces, including all score/interval/family/uncertainty outputs; browser checks complement mocked component tests.

### CLOSE-08 — Publish current tranche and release acceptance evidence

Dependencies: TEST-01, REL-01, RUN-04, OPS-01, OPS-02 and the preceding applicable closure steps.

Map each original TEST-01 behavioral clause to an executable regression and current child evidence. Extend only demonstrated gaps, particularly historical selectors, domain snapshot/review boundaries, state consumption, replay and end-to-end operator workflows. Retain the independent calculation/oracle tests for survival, legal nulls and multiplicity and the existing primitive/reference safeguards.

Run fresh backend/frontend lint, tests, type/build and full SQLite and PostgreSQL upgrade→downgrade→upgrade, including legacy provenance backfill and new closure migrations. Record commands, exit status, skips, input hashes, git and executed dirty-source identity, locks, environments and run/output identities. A skip or unavailable service is not a passed gate. Preserve successful historical reports under their original producer versions.

Run the scheduled/manual recovery and million-message analysis gates for the actual releasing producer versions and applicable changed paths, retaining their frozen dataset/caps/seeds, cancellation/resume, RSS/native-memory, elapsed, database-row/read and result-byte evidence. Keep heavy/operator/private/local-model gates separate from public-fixture CI; verify them on the configured environment without implicit provisioning or corpus upload. Component tests and a historical resource report cannot establish a current end-to-end or scale claim.

Acceptance: publish a release matrix that identifies passed, failed, skipped, historical and unavailable evidence with its scope. Do not declare an applicable required migration/scale/replay gate passed until it runs and passes. Tranche exit requires its API, behavioral tests, migrations, workbench/navigation and updated ledger evidence; implementation completion still permits provisional scientific results and deferred methods.

### CLOSE-09 — Record scientific readiness without expanding scope

Dependencies: REF-01, REF-02, REF-03, REF-04, REF-05, LAB-01, LAB-02, LAB-03, LAB-04, LAB-05 and the applicable primitive/domain contracts.

Inventory which implemented engine/linguistic/domain estimands have a frozen development contract and independently evaluated evidence, which remain diagnostic/provisional, and which await real annotators, independent corpora, calibrated probability models or an operator-provisioned local model. Finish the implemented reference/recovery workflow's missing operational seams and report unavailable evidence without inventing it. Select/freeze protocol values from development evidence using the original procedures; no new universal thresholds are supplied here.

Actual pilot/sentinel annotation and evaluation are separate, explicitly scheduled evidence-producing work with real humans and the original preserved populations, independence/split/codebook versions and promotion gates. Report chronological unsupported slices, codebook/reviewer drift, class/endpoint support, calibration only when probabilistic, and held-out recovery/sensitivity failures. A successful synthetic engine test validates only its tested data-generating process; it does not validate Russian labels or causal interpretation.

Acceptance: the delivery report can identify implementation-complete children whose methods remain provisional and evidence/data blockers without treating their research work as a missing software feature. None of the retained NLP-LATER, generative/composite, calibration-dependent or causal interpretations becomes active merely because closure work passes. Future activation requires its original unlock evidence and a separate accepted scope decision. Stop or downgrade the dependent claim whenever source identity, availability, population, adequacy, convergence, calibration or independent evaluation is missing.
