# Audit analysis and continuation rationale

The audit correctly identifies the next constraint: existing algorithm breadth has outpaced measurement validity and shared domain identity. The continuation therefore preserves the existing methods as provisional baselines, corrects their consumers, and builds the observation, identity and outcome objects needed to connect them. It does not add another collection of independent algorithms.

The inspected implementation is commit `de65f4d058eba713419a760b9ed1fd697c84dcee`. The working tree was clean before plan artifacts were created. The matching original proposal was recovered using its recorded SHA-256. It is explicitly design input in the current roadmap, not a frozen scientific specification. A distinct “upgraded plan” mentioned in the audit was not found among the supplied/recovered attachments or repository files; this revision preserves the actual approved repository roadmap, not an unseen document. The frozen source bundle identifies exactly what was used. The candidate remains proposed until accepted.

## Confirmed findings

| Finding | Source evidence | Consequence |
| --- | --- | --- |
| The current ledger measures breadth only | `sources/original-ledger.json`; `sources/original-verification.json` | 22 active parent records and zero deferred records cannot establish requirement completion or promotion. |
| Feature identity is absent from the semantic cache key | `semantic_state.py:51–58, 274–296` | Identical snapshot/version keys can return results derived from a different or absent feature set; mixed producers can enter the same feature map. |
| Argument rules overclaim discourse semantics | `reasoning_graph.py:419–434` | ANSWERS/ELABORATES can create SUPPORTS; CONTRASTS can create ATTACKS without that proposition relation being established. |
| Opportunity sets contain future participants | `interaction_dynamics.py:286–313` | Receiver choice compares against people whose earlier availability is not observed. |
| Coordination uses future responder behavior | `interaction_dynamics.py:184–215` | The descriptive snapshot baseline cannot support an as-of directional interpretation; event-wise normal intervals ignore dependence. |
| Greenwood is named but not returned | `interaction_dynamics.py:276, 397–416` | The payload promises an uncertainty method while the curve contains no variance or confidence limits. |
| Semantic change uses corpus halves and message vectors | `semantic_state.py:297–328` | This is a message-context proxy with an arbitrary time partition, not occurrence-level semantic evolution. |
| Change-point maxima are always returned at sufficient length | `semantic_state.py:363–390` | A best split is not evidence against no change. |
| Motif nulls pool receiver labels | `network_sequence.py:366–398` | Shuffles can cross conversation/opportunity boundaries. |
| Dyad selection and inference use the same observed counts | `statistical_synthesis.py:243–299` | Top-50 dyads are tested with 200 permutations without family correction or selection-aware inference. |
| Segmentation is mutable across imports | `importers/service.py:478–540`; `models.py:233–264` | Session end and episode membership are not frozen to a snapshot segmentation run. |
| Analysis memory/provenance are unbounded in key consumers | `semantic_state.py:88–98, 285–288, 162–173`; `statistical_synthesis.py:164–175, 201–219` | Full materialization, dense matrices and per-input derivation edges defeat a system-wide scale claim. |
| CI is absent from the repository | No tracked `.github/workflows` files | Local historical checks are not repeatable CI evidence at the new head. No claim is made about uninspected external CI services. |

These source references are repository-relative implementation locations at the locked commit; they are findings, not prescriptions to edit each file separately. The architecture also already contains AnalysisRun/AnalysisTask, dependency fingerprints, an object store, exact source spans, StanceObservation and PropositionMention. The plan extends those seams instead of introducing parallel frameworks.

A fresh targeted run of the eight non-LLM analysis test modules passed **23 tests in 17.65 seconds**. Those tests mainly establish current behavior and payload availability. Their success does not refute the audit: several assertions intentionally encode the current baseline, such as snapshot coordination controls and always-returned change-point candidates. No product code was changed and no database/scale/scientific gate was rerun for this documentation revision.

## Improvements to the audit's prescriptions

1. **Move uncertainty forward.** Uncertainty input types, score semantics and alternative-specification comparisons belong before concept, stance and knowledge consumers. Monte Carlo sampling remains conditional on calibration; cosine scores cannot be sampled as probabilities.
2. **Put observation before inferential correction.** Risk sets, nulls and uptake denominators share one service, but each still names its estimand. First-seen is an observable proxy, recent activity is a sensitivity assumption, and source self-replies are possible data even when excluded from interpersonal analysis.
3. **Build outcomes alongside stance, before decision uptake.** Knowledge events can be partial and need not follow a mandatory funnel. Decision incorporation needs an actual decision endpoint. First observed mention is not invention, and reuse is not proof of exposure or endorsement.
4. **Do not overcorrect the REM terminology.** Receiver choice remains a useful conditional relational-event component. Timing GOF must wait for a timing model; fitting ordinal/choice relations does not itself become invalid simply because waiting times are not estimated. The model family includes these distinctions. [Relational Event Modeling](https://doi.org/10.1146/annurev-statistics-040722-060248).
5. **Use selection-aware families, not just a correction badge.** Holm is the proposed conservative default; BH is available with declared dependence assumptions. Holm adjusted p-values are not q-values. The permutation budget must support the required resolution and cannot be chosen after inspecting significance. [SciPy FDR documentation](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.false_discovery_control.html), [permutation-test documentation](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.permutation_test.html).
6. **Evaluate reliability within a method.** NMF/LDA disagreement is separate from seed/bootstrap stability. The topic-reliability paper motivates testing measurement stability; it does not establish a universal Hetaira threshold or automatically justify omega for every representation. [Reliability of Topic Modeling](https://aclanthology.org/2025.naacl-long.134/).
7. **Keep reference acquisition blind and independent.** Suggested-label bias is a reason to preserve the blind-first interface. Active learning belongs in development/challenge acquisition; corpus holdouts measure a different claim from a local reference set. [Human-in-the-loop annotation study](https://aclanthology.org/2025.findings-acl.1323/).
8. **Use exact occurrence representations for semantic change.** Contextual word-representation research supports evaluating occurrence-level alternatives; it does not validate the present message-vector proxy or its corpus-half partition. [Contextualized word embeddings for semantic change](https://aclanthology.org/2024.naacl-long.240/).
9. **Avoid replacing small sample guards with arbitrary large ones.** Scientific eligibility is selected through development simulation and evaluated on held-out scenarios. The plan freezes a procedure to establish thresholds rather than claiming a new unsupported N is sufficient.
10. **Keep storage deployment incremental.** Immutable local feature objects work with SQLite and PostgreSQL. pgvector can be rebuilt as an interactive index when justified; it is not required before correctness or reproducibility can improve.

The sources above were checked for the specific claims used here. Other references retained in the raw audit/proposal are source context, not asserted as independently verified or as performance evidence for Hetaira.

## How to use the plan

Start with tranche A's inventory, validity semantics and small correctness fixes. B provides frozen dependencies, populations, observation and temporal eligibility. C corrects inferential consumers and establishes a small simulation/specification laboratory. D–F connect linguistic identity, stance, goals/outcomes and knowledge events. The laboratory expands with each consumer; completion of every deferred statistical model is not a prerequisite for useful domain work.

The candidate's source-area inventory retains implemented baselines and future alternatives separately for every NLP-01 through NLP-22 parent. A deferred comparison candidate is not a forgotten requirement or an obligation to ship every model. The detailed ledger and audit map distinguish plan dispositions from implementation and validation status.
