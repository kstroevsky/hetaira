Yes. I went through the upgraded plan, the current roadmap/verification files, the recent commits, and the implementations behind the new workbenches.

The main conclusion is:

> **You have not missed another major family of NLP algorithms. You have now covered the algorithmic space unusually broadly. What is missing is mostly the layer that turns those algorithms from “interesting provisional implementations” into a coherent scientific measurement system.**

That changes what I think you should do next. I would **not add many more algorithms yet**. I would deepen, validate, and connect the ones you already have, then build the two domain substrates that are still conspicuously missing: **concept/proposition identity + knowledge flow**, and **outcomes/resolution**.

There are also several concrete correctness/methodological problems worth fixing before downstream analyses start consuming these outputs.

# 1. The upgraded plan is strong

The uploaded plan made several important choices correctly.

It explicitly keeps native `REPLIES_TO`, inferred `RESPONDS_TO`, and discourse relations separate; requires exact endpoints/revisions/evidence; says ranking is not acceptance; preserves uncertainty; requires bounded corpus processing; and keeps human confirmation distinct from scientific validation. 

I especially like that the reference workflow lets the annotator search the entire preceding conversation independently of the model's candidate window. That's exactly what you need to measure **candidate recall** rather than accidentally defining truth as “whatever was among the model's candidates.” 

And the staging is sensible:

| Stage                            | Assessment                    |
| -------------------------------- | ----------------------------- |
| Reply/discourse/encoder          | Correct first target          |
| Morphosyntax/coref/NLI/arguments | Correct second layer          |
| REM/survival/coordination        | Correct interaction layer     |
| Semantic change/topics/states    | Correct longitudinal layer    |
| Networks/motifs/sequences/Hawkes | Correct structural layer      |
| Null/hierarchical models         | Essential horizontal layer    |
| TE/PID/affect                    | Correctly marked experimental |

So at the level of **algorithm families**, I don't see a major missing branch.

---

# 2. But “22/22 coverage” currently overstates completeness

This is the first thing I would fix in the *plan itself*.

Your uploaded plan explicitly says the implementation ledger should capture not just the 22 source areas but their **individual requirements, examples, alternatives and deferred contracts**. 

The repository's requirements ledger currently contains essentially one record per area:

```text
NLP-01 conversation disentanglement...
NLP-02 dialogue discourse parsing...
...
NLP-22 coreference...
```

all marked `active`.

And `algorithmic-nlp-verification.json` therefore says:

```text
source_area_coverage = 22/22
active = 22
deferred = 0
```

But your actual roadmap explicitly says several things are deferred:

* probabilistic pair/cross-encoder reply classification;
* global graph optimization;
* richer discourse-unit segmentation;
* richer dialogue discourse parsing;
* scientific promotion.

So you need two dimensions:

```text
source area coverage
≠
requirement completion
≠
scientific maturity
```

I would model each area like:

```text
NLP-01
 ├─ 01.01 bounded candidate generation       IMPLEMENTED
 ├─ 01.02 lexical ranking                    IMPLEMENTED
 ├─ 01.03 embedding challenger               IMPLEMENTED
 ├─ 01.04 candidate-recall evaluation        PILOT
 ├─ 01.05 supervised pair classifier         DEFERRED
 ├─ 01.06 cross-encoder challenger           DEFERRED
 ├─ 01.07 global graph decoder               DEFERRED
 └─ 01.08 external-domain validation         DEFERRED
```

Then give every capability a maturity:

```text
CONTRACT
BASELINE
CHALLENGER
REFERENCE_EVALUATED
VALIDATED
PROMOTED
```

That one change would make the roadmap much more truthful.

**You have roughly 22/22 breadth coverage. You do not have 22/22 methodological completion, nor should you yet.**

---

# 3. Conversation graph: good architecture, but deepen it next

This is one of the better implementations.

The service is snapshot-fingerprinted, resumable, cancellable, batch-committed, preserves lexical and encoder rankings independently, preserves an explicit reply outside the bounded horizon, and does not auto-accept inferred edges.

The v0.2 precision tightening was also a good correction: native reply targets take precedence and an implicit discourse proposal is restricted to sufficiently similar rank-1 candidates rather than every ranked alternative.

There are still four things I'd change.

### Candidate generation should have more deterministic features

Right now lexical similarity does too much work.

Before even training a pair classifier, add features such as:

```text
time gap
turn distance
same/different speaker
explicit @mention
quoted text overlap
named-entity overlap
noun-phrase overlap
question→answer compatibility
dialogue-act compatibility
historical A→B reply tendency
topic/context similarity
source contains second-person address
```

These become excellent inputs to the future encoder classifier.

Conversation-disentanglement work continues to find encoder models such as ELECTRA/RoBERTa competitive for pair prediction, so once you have reference data, a small discriminative model is a very natural next challenger. ([ACL Anthology][1])

### Use keyset pagination

The corpus scan currently uses SQL:

```text
OFFSET offset
LIMIT batch_size
```

At large N, repeated `OFFSET` scans become increasingly expensive.

Use a cursor over:

```text
(conversation_id, resolved_timestamp, message_id)
```

instead.

### Your “exact evidence span” is usually the entire message

For discourse proposals, `_row_evidence()` stores:

```text
start = 0
end = len(message)
```

That's technically an exact reconstructable span, but not really an explanatory evidence span.

For:

```text
"Нет, это не Redis."
```

a `CORRECTS` proposal should retain something like:

```text
"Нет"
```

or whatever specific rule cue fired.

For `ANSWERS`, show the source response plus the relevant interrogative span in the target.

### Don't expose source-native reply as semantic `confidence=1`

The plan correctly states that native reply certainty means *source markup is known*, not that the reply is semantically directed at exactly that proposition/message. 

But the explicit graph API currently emits:

```text
confidence = 1
```

I'd make this instead:

```text
source_native = true
markup_certainty = 1
semantic_response_confidence = null
```

That avoids a future downstream developer interpreting `1.0` as semantic truth.

---

# 4. Discourse parsing is currently a rule demonstration, not yet a discourse parser

That's okay at this stage—but the distinction should remain very visible.

Current rules effectively include logic like:

```text
target contains ?
source doesn't
→ ANSWERS

source longer than target
and lexical similarity > 0
→ ELABORATES
```

These will produce large numbers of semantically wrong examples.

That's useful if they are considered:

> baseline proposal generators.

It would be bad if they became trusted L1 measurements.

Once you've accumulated even a modest reference set, I'd test a proper encoder discourse relation classifier. Recent dialogue-disourse work got surprisingly useful results with very limited supervised examples and showed cross-domain improvements using semi-supervised methods. ([ACL Anthology][2])

Eventually I'd add actual EDU/discourse-unit segmentation as you already planned.

---

# 5. There is one conceptual error in the reasoning graph I would fix now

Current argument inference can treat:

```text
ANSWERS
ELABORATES
```

as evidence for `SUPPORTS`, and:

```text
CONTRASTS
```

as evidence for `ATTACKS`.

That's too strong.

An answer can contradict a question's presupposition:

> Q: “Why did Redis cause the outage?”
> A: “It didn't.”

`ANSWERS` clearly does **not** imply `SUPPORTS`.

Likewise:

> “A is faster, but B is cheaper.”

is `CONTRASTS`, but neither proposition necessarily attacks the other.

I'd use discourse relations as **features**, not deterministic mappings:

```text
P(ATTACK | CONTRASTS, semantic contradiction, target...)
P(SUPPORT | ELABORATES, entailment, premise markers...)
```

`REJECTS` is stronger evidence for attack; `ACCEPTS` is stronger evidence for support.

NLI should remain an independent channel as you already designed it.

---

# 6. Morphosyntax/coreference is a useful baseline, but you need language and ambiguity

I like the basic shape: exact offsets, pymorphy morphology, explicit entity mentions, bounded coreference alternatives, optional pinned local parser.

Two additions are missing.

First, **per-message and ideally per-span language identification**. Real Russian technical chats contain:

```text
русский
English
code
transliterated Russian
product names
mixed clauses
```

Routing all of that through Russian morphology silently creates noise.

Second, preserve morphological ambiguity instead of pretending the top pymorphy analysis is the only possible analysis where ambiguity matters.

And I'd describe the current POS as:

> OpenCorpora→UD-style POS conversion baseline

rather than full Universal Dependencies parsing.

---

# 7. Interaction dynamics has the most important statistical issue: the risk set

Your current receiver-choice model constructs each event's candidate receivers from **every participant who ever appeared in the conversation**.

That means someone who first appears six months later can theoretically be treated as an available receiver at an earlier event.

For relational-event modelling, that is a major problem.

REMs are fundamentally probability models over event hazards conditional on event history and relevant actor/dyadic covariates. The definition of the actors/events at risk is therefore part of the model, not an implementation detail. ([Cambridge University Press][3])

You need a reusable:

```text
OpportunitySet / RiskSet
```

with something like:

```text
event_time
sender
eligible_receivers
eligibility_basis
uncertainty
```

Possible eligibility rules:

```text
joined group before t
not left before t

or, if membership data unavailable:

first_seen <= t
AND recently active
```

with sensitivity runs for different assumptions.

This is important far beyond REMs.

It becomes the basis for:

```text
response opportunity
knowledge exposure
proposal uptake opportunity
coordination opportunity
persuasion exposure
```

I consider this a **new horizontal substrate** missing from the 22-area roadmap.

---

# 8. Coordination currently leaks future behavior into its baseline

The current coordination measure creates each person's baseline style from all of their snapshot messages, then compares a reply to that full-snapshot baseline.

So when estimating:

```text
Alice_t → Bob_t+1 accommodation
```

Bob's baseline includes:

```text
Bob_{t+1000}
```

That's fine for a static descriptive comparison, but not for directional temporal interpretation.

I'd add two challengers:

```text
rolling pre-event baseline
matched non-response baseline
```

and eventually control for:

```text
topic
dialogue act
conversation
time period
```

Also, reply events aren't independent, so the current normal standard-error interval is optimistic. Cluster/bootstrap by episode/dyad or use a hierarchical model.

---

# 9. Survival analysis labels an uncertainty method it doesn't actually calculate

This is a small but important transparency bug.

The result says:

```text
uncertainty:
    method = kaplan_meier_greenwood
    level = .95
```

but `_kaplan_meier()` currently only computes:

```text
time
survival
at_risk
replies
censored
```

It does not calculate the Greenwood variance or confidence interval.

Either implement Greenwood intervals or say:

```text
uncertainty = unavailable
```

Hetaira's philosophy should be:

> never name an uncertainty method unless its uncertainty is actually returned.

Also, I'd expose separate survival populations:

```text
all messages
questions
directly addressed messages
proposals
```

because many messages are not intended to receive replies.

---

# 10. The current “REM” is a good choice model, not a complete REM

The implementation estimates a sender-conditioned receiver-choice likelihood with:

```text
repetition
reciprocity
receiver popularity
dyad recency
```

That's useful.

I'd simply name it more precisely:

> `relational-event receiver-choice baseline`

because a complete REM framework also models event timing/hazard, not just conditional receiver selection. ([Cambridge University Press][3])

Then add:

```text
receiver-choice model
+
event-timing model
```

later.

Also add simulation-based goodness-of-fit:

```text
fit model
↓
simulate event histories
↓
compare:
  degree
  reciprocity
  burstiness
  triads
  inter-event times
  receiver concentration
```

This matters especially because errors in detected relational events can bias REM estimates; there is dedicated research on REMs with spurious events. ([Cambridge University Press][4])

That connects directly to your inferred `RESPONDS_TO` uncertainty.

---

# 11. Semantic-change implementation currently reintroduces something you deliberately removed elsewhere

This is one of the clearest improvements I'd make.

The semantic-state module splits the entire corpus into:

```text
early = first half of messages
late = second half
```

and calculates APD across those halves.

But your Observatory design explicitly rejected arbitrary first-half/second-half comparisons.

I agree with the Observatory decision.

APD itself is good—systematic lexical-semantic-change research finds APD particularly effective. ([ACL Anthology][5])

The problem is the **time partition** and the representation.

Use:

```text
calendar windows
rolling adjacent windows
change-point-defined windows
multiple periods
```

rather than one arbitrary midpoint. Current lexical-semantic-change research explicitly extends the problem to multiple periods rather than only two eras. ([ACL Anthology][6])

More importantly, you're currently using **message embeddings** as a proxy for each word occurrence.

Proper contextual semantic change should eventually embed the **particular occurrence of the word/concept in context**, not use the same message vector for every term occurring in that message.

---

# 12. There is a reproducibility bug around semantic embeddings

This one is architectural.

`SemanticStateService` is fingerprinted using:

```text
snapshot ID
snapshot manifest
analysis version
```

but it opportunistically looks for any `MessageFeature` whose:

```text
feature_type == sentence_embedding
```

and if ≥80% exist it uses them; otherwise it falls back to TF-IDF.

The fingerprint does **not** include:

```text
embedding producer hash
model revision
embedding run
coverage
```

and the query doesn't select one explicit producer.

So:

```text
Day 1:
semantic_state
→ no embeddings
→ TF-IDF result

Day 2:
conversation graph produces E5 embeddings

Day 3:
semantic_state.build()
→ existing fingerprint found
→ old TF-IDF artifact returned
```

Or, with multiple embedding producers, which feature gets used can be ambiguous.

You need a **FeatureDependencyRegistry**.

An analysis should request:

```text
FeatureRequirement {
    type: sentence_embedding
    producer: multilingual-e5-small
    revision: ...
    producer_hash: ...
}
```

and that exact feature-set identity must enter its fingerprint.

Never opportunistically consume whichever feature happens to exist.

This is a P0 reproducibility fix.

---

# 13. Topic modelling needs reliability, not only disagreement between NMF and LDA

Running NMF and LDA and reporting ARI disagreement is a good start.

But:

```text
NMF vs LDA agreement
```

is not equivalent to:

```text
NMF reliability
LDA reliability
```

Run each model across:

```text
multiple seeds
bootstrap corpus samples
reasonable topic counts
preprocessing variants
```

and track stability.

A 2025 NAACL paper specifically argues that topic-model reliability is frequently underestimated and found McDonald's ω particularly useful for reliability assessment. ([ACL Anthology][7])

I'd build:

```text
TopicReliabilityReport

seed stability
bootstrap stability
k sensitivity
term stability
document-assignment stability
method disagreement
```

before downstream analyses treat topics as controls or latent states.

---

# 14. Change-point methods currently always find a change

Your binary segmentation asks:

> Which split gives the biggest SSE reduction?

and CUSUM asks:

> Where is the largest deviation?

There will always be a maximum.

That doesn't mean there was a meaningful changepoint.

Add:

```text
no-change null
bootstrap/permutation threshold
minimum segment length
effect size
uncertainty interval around location
```

And when doing this across:

```text
50 terms
20 topics
15 dyads
8 affect signals
...
```

you need multiple-testing correction.

That brings me to a major missing horizontal layer.

---

# 15. You need explicit multiple-discovery control

At the moment you are building a machine capable of testing hundreds or thousands of interesting hypotheses:

```text
dyad A→B
dyad A→C
term X changed
term Y changed
topic 1 shifted
topic 2 shifted
motif 1 unusual
TE A→B unusually high
...
```

Without correction, some will look extraordinary by chance.

For example your current statistical synthesis tests up to 50 high-count dyads with 200 permutations and reports individual p-values.

Add a first-class:

```text
HypothesisFamily

family_id
tests
selection_rule
direction
correction:
    BH-FDR
    Holm
    none + justification
q_values
```

Also avoid choosing “top 50 observed” and then testing the same statistic without acknowledging the selection procedure.

This becomes absolutely essential once the future hypothesis-discovery engine starts scanning everything.

---

# 16. Null models need an explicit opportunity constraint

The generic null engine is a good addition.

But simply shuffling reply receivers can create impossible or implausible counterfactuals:

```text
sender replies to themselves
participant wasn't active yet
participant wasn't in conversation then
```

Your network motif implementation has an even bigger issue: targets are shuffled across the pooled reply edge list rather than within conversation/time opportunity sets.

So the null can generate edges that the real system could never produce.

The null engine should consume the same `OpportunitySet` abstraction I recommended for REMs.

Then:

```text
randomize among possible receivers at time t
```

instead of:

```text
randomize among everybody observed somewhere
```

That's a big conceptual unification.

---

# 17. The HMM threshold is far too permissive

Current state modelling accepts as few as:

```text
6 monthly observations
```

for:

```text
2 hidden states
5-dimensional observations
state means
state variances
transition matrix
```

That's nowhere near enough to interpret seriously.

The code's safety in leaving states unlabeled is good.

But I'd add:

```text
multiple random initializations
held-out likelihood
BIC/AIC where applicable
1 vs 2 vs 3 state comparison
posterior state probabilities
bootstrap stability
minimum effective sample requirement
```

and substantially raise the default sample threshold.

Also your requirements say:

> HMM **and state-space models**

while only the HMM-like baseline currently exists.

So that's an actual unimplemented child requirement.

---

# 18. The same applies to several “22/22” areas

This is why I want child-level roadmap statuses.

| Area                          | Current implementation           | What it really represents                                    |
| ----------------------------- | -------------------------------- | ------------------------------------------------------------ |
| NLP-07 REM                    | conditional receiver choice      | useful REM component                                         |
| NLP-08 survival               | Kaplan-Meier                     | good first survival baseline                                 |
| NLP-09 Hawkes                 | fixed-kernel moment heuristic    | excitation diagnostic, not fitted Hawkes inference           |
| NLP-11 semantic change        | message-vector APD halves        | provisional semantic-shift proxy                             |
| NLP-12 dynamic topics         | static NMF/LDA + trajectories    | topic challenger, not a dynamic topic model                  |
| NLP-13 Bayesian/change points | binary SSE + CUSUM               | algorithmic candidates; Bayesian part missing                |
| NLP-14 HMM/state-space        | 2-state hard-EM HMM              | minimal HMM; state-space missing                             |
| NLP-15 dynamic/multilayer     | independent Leiden layers/months | layer/community snapshots                                    |
| NLP-17 sequence mining        | contiguous n-grams               | sequence baseline, not broad pattern mining                  |
| NLP-19 hierarchical           | penalized group coefficients     | MAP group-effects baseline, not full GLMM/Bayesian hierarchy |
| NLP-20 PID                    | I-min experimental estimator     | appropriately experimental                                   |

These aren't failures.

The mistake would only be calling them **completed areas** rather than **implemented baselines**.

---

# 19. Dynamic communities need actual temporal identity

You currently run Leiden separately per month.

Suppose:

```text
January community 0:
A B C

February community 2:
A B D
```

Those arbitrary IDs tell us nothing about whether it's the same evolving coalition.

Add temporal matching:

```text
Jaccard overlap
Hungarian assignment
variation of information
```

and derive:

```text
persists
splits
merges
gains participant
loses participant
dies
appears
```

Eventually a genuine dynamic SBM or temporal/multilayer community model can become a challenger.

That is what you need for **coalition migration**.

---

# 20. The current Hawkes implementation is useful, but rename it

You currently calculate exponentially decayed pair-event counts, subtract a baseline, normalize, and report a spectral radius.

That's an interesting excitation heuristic.

It isn't the same as fitting a multivariate Hawkes intensity model.

I'd call it:

```text
exponential excitation moment baseline
```

Then later fit a real sparse multivariate Hawkes model:

```text
baseline intensity
kernel parameters
regularization
likelihood
```

plus goodness-of-fit/residual checks.

Point-process model assessment is important enough that recent TPP research continues to emphasize residual/goodness-of-fit behaviour, not just fit parameters. ([Proceedings of Machine Learning Research][8])

Also, 20 events is nowhere near enough for a meaningful 10×10 excitation structure. Reduce the actor set aggressively or require much more evidence.

---

# 21. Your sequence miner needs a null model too

At the moment it finds:

```text
QUESTION → ASSERT
CHALLENGE → ASSERT → AGREE
...
```

and reports counts.

Add:

```text
support
confidence
lift
expected count under shuffled episode sequences
z/q-value
```

Then later non-contiguous sequence algorithms such as PrefixSpan/frequent episodes.

A frequent sequence is only interesting when it is **more frequent than expected**.

---

# 22. Statistical synthesis is exactly the right direction, but should become much more central

This may ultimately be the most important subsystem.

You have started with:

```text
NullModelEngine
+
regularized grouped logistic model
```

I would make this a general **statistical inference substrate** rather than another workbench.

Every serious measurement should eventually be able to ask for:

```text
raw statistic
null expectation
adjusted effect
interval
sensitivity
multiple-testing correction
effective sample size
model fit
```

The “hierarchical” model should eventually become a real GLMM or Bayesian multilevel model with estimated variance components and intervals. Right now fixed Gaussian penalties provide partial-pooling-like regularization but don't estimate the hierarchy itself.

That distinction matters.

---

# 23. The biggest horizontal thing missing: uncertainty propagation

Right now an upstream output can be:

```text
reply candidate confidence/similarity
coreference candidate
provisional discourse relation
provisional argument edge
```

and downstream analysis generally consumes a chosen graph as if it were fixed.

But your whole scientific architecture says otherwise.

You need a general mechanism such as:

```text
MeasurementUncertaintyInput

source measurement
validity state
probability / alternatives / disputed state
```

and downstream support for:

```text
threshold sensitivity
multiple imputation
Monte-Carlo graph samples
alternative-specification runs
```

For example:

```text
Influence estimate using:
  explicit replies only             +0.18
  high-confidence inferred edges    +0.21
  all inferred edges                +0.37

→ highly sensitive to edge inference
```

That's exactly the kind of thing Hetaira should expose.

The broader 2026 text-as-data literature stresses that measurement uncertainty compounds through pipelines and recommends sensitivity analysis across plausible measurement variants rather than treating extracted variables as error-free. ([Springer Nature][9])

This deserves its own horizontal roadmap item.

---

# 24. Build a generic specification/multiverse engine

This would be especially powerful for Hetaira.

Instead of choosing:

```text
topic_count = 5
time_window = month
reply_horizon = 40
community_resolution = 1
semantic_threshold = .25
```

and forgetting that these were arbitrary choices, define:

```text
SpecificationFamily
```

and run reasonable alternatives.

Then report:

```text
Finding:
Alice→Bob coordination increased

Specifications supporting sign:
37 / 42

range:
+0.06 … +0.14

fails under:
very short response windows
```

This is enormously more trustworthy than a single pipeline result.

It also fits the project's “analysis microscope” philosophy perfectly.

---

# 25. Add negative controls and placebo tests

These are cheap and powerful.

For a proposed directional effect:

```text
Alice_t → Bob_t+1
```

also test:

```text
Alice_t → Bob_t-1
```

If Alice's “future influence” predicts Bob's past behaviour equally well, you probably found a shared trend rather than influence.

Other useful negative controls:

```text
shuffle topic
shuffle dyad
future exposure predicting past stance
unrelated concept adoption
time-reversed Hawkes events
pseudo reply targets
```

A negative-control engine will catch many spurious “deep insights.”

---

# 26. Build a simulation laboratory

This is one of the strongest opportunities I see.

For real chat logs, you often don't know the true parameter.

But you can generate synthetic event histories where you **do** know:

```text
true reciprocity coefficient = .8
true influence = 0
true Hawkes excitation = .2
true HMM transition matrix = ...
true changepoint = month 11
```

Then ask whether Hetaira recovers them.

Create:

```text
SimulationScenario
SimulationRun
RecoveryReport
```

for:

```text
REM
Hawkes
change point
HMM
null models
community dynamics
survival
```

This tests algorithm correctness independently of human annotation.

It doesn't replace `gold-ru-v1`; it validates the **statistical engines** rather than linguistic labels.

---

# 27. You also need data-generating-process metadata

The system currently thinks heavily about provenance, which is excellent.

I'd add an explicit:

```text
ObservationWindow
SourceCompletenessProfile
```

for every conversation/snapshot:

```text
starts_mid_conversation?
ends_at_export_cutoff?
missing_reply_targets
deleted messages
unknown senders
known join/leave events
reaction coverage
edit coverage
timestamp confidence
```

Many analyses rely implicitly on:

> “I observed all relevant opportunities.”

That assumption is often false.

Make it inspectable.

---

# 28. A first-class Exposure/Opportunity engine is probably the most important new concept

This is not another NLP algorithm.

But it is necessary for nearly every target you care about.

Represent separately:

```text
Observed exposure:
Bob explicitly replied to Alice.

Likely exposure:
Bob participated in the same active episode after Alice's message.

Potential exposure:
Bob was a group member when message occurred.

Unknown:
membership/read data unavailable.
```

Then:

```text
Concept introduced
      ↓
potential exposure
      ↓
likely exposure
      ↓
acknowledgement
      ↓
reuse
```

Without an exposure model, **knowledge flow and persuasion denominators are fundamentally ambiguous**.

Your existing requirements matrix already says knowledge flow requires exposure/opportunity and persuasion requires competing exposures.

But there is no concrete first-class implementation for this yet.

I would add it.

---

# 29. The biggest domain substrate still missing: concept and proposition identity

This is more important than another point-process model.

Your requirements matrix itself still says:

> semantic identity pending

and knowledge flow is only ontology-ready.

You need:

```text
ConceptMention
ConceptCluster

PropositionMention
PropositionCluster
```

with reversible probabilistic relationships:

```text
SEMANTICALLY_EQUIVALENT
REFINES
SPECIALIZES
REVISES
CONTRADICTS
RELATED
```

Then you can track:

```text
same idea
different wording
across people
across months
```

Current term APD isn't enough.

Current individual proposition mentions aren't enough.

This layer unlocks:

```text
agreement structure
stance trajectories
knowledge flow
semantic evolution
epistemic influence
persuasion
coalitions
```

I would make this one of the next major product features.

---

# 30. And immediately after that: explicit knowledge-flow states

You originally wanted:

```text
origin
exposure
acknowledgement
reuse
endorsement
transmission
institutionalization
```

You still don't have that.

The network-sequence module correctly reports:

```text
knowledge_flow:
    unavailable
    validated_concept_uptake_edges_not_available
```

That is not a weakness in the module—it is pointing directly at the next missing substrate.

I'd build:

```text
KnowledgeEvent

INTRODUCED
EXPOSED
ACKNOWLEDGED
REUSED
ENDORSED
TRANSMITTED
INCORPORATED_INTO_DECISION
```

with each transition carrying evidence and uncertainty.

That would be the first feature where the huge algorithmic substrate starts producing something uniquely **Hetaira-like**.

---

# 31. Another major missing domain object: outcomes and resolution

Your sequence miner already exposes:

```text
outcome_association:
    unavailable
    validated_episode_outcomes_not_defined
```

Exactly.

You need explicit objects for:

```text
Question
    open
    answered
    partially_answered
    abandoned

Proposal
    proposed
    discussed
    accepted
    rejected
    superseded

Decision
    reached
    reversed

Commitment
    made
    completed
    failed
    unknown

Disagreement
    unresolved
    repaired
    converged
```

This becomes the target variable for:

```text
conversation health
role effectiveness
forecasting
pivotal moments
persuasion
decision quality
```

Without outcome objects, forecasting has nothing scientifically crisp to forecast.

---

# 32. Episode-level goals belong with the outcome layer

A whole Telegram conversation rarely has one stable goal.

You need:

```text
EpisodeGoal

brainstorming
decision
planning
technical debugging
learning
social bonding
support
negotiation
```

preferably human-declared where possible and provisional when inferred.

Then:

```text
health = f(goal, behavior, outcome)
```

rather than one universal conversation-health score.

---

# 33. Segmentation is still not truly snapshot-versioned

The importer now incrementally extends existing `ConversationSession` / `Episode` records and detects backfilled messages requiring a new version. That's an improvement.

But the segmentation objects themselves still aren't tied to a frozen snapshot/segmentation run.

So S2 can mutate:

```text
session.end_at
EpisodeMessage membership
```

that was originally derived when S1 existed.

I'd finally formalize:

```text
SegmentationRun {
    snapshot_id
    algorithm
    configuration
}

Session {
    segmentation_run_id
}

Episode {
    segmentation_run_id
}
```

Then old snapshot analyses always retain their exact episode structure.

This matters more now because reference splits, topic windows and sequence analysis all consume episodes.

---

# 34. You still need `EvidenceSet` / population provenance

This recommendation has become more urgent because the new modules create huge numbers of derivation edges.

For example several artifacts add:

```text
every MessageRevision
    → AnalyticalArtifact
```

or every reply event → measurement.

At 1M messages × many analyses × many snapshots, this becomes enormous.

Introduce:

```text
EvidenceSet / PopulationManifest

snapshot_id
selector
population_hash
count
```

Then:

```text
ES-19:
all non-empty messages in Snapshot 37

↓
semantic-state artifact
```

You can reconstruct/paginate its exact membership when requested.

Keep individual derivation edges only where individual identity is semantically important:

```text
span → annotation
proposition → stance
message → discourse relation
```

---

# 35. The new analysis modules aren't bounded-memory as a system

The conversation-graph baseline does a decent job batching.

But many of the later services currently do:

```python
rows = list(...)
messages = {... for all messages ...}
```

before fitting.

That's understandable for the provisional vertical slices.

But your acceptance plan specifically requires measured bounded-memory corpus processing. 

The existing scale-gate script currently tests resumable **import**, not these analysis layers.

I'd establish three scale classes:

```text
STREAMING
can process 1M+

MATRIX
requires bounded sampled/document representation

SMALL-N RESEARCH
refuses above configured limits
```

Each algorithm advertises its class and estimated cost before execution.

---

# 36. Dense embeddings should leave JSON storage

`MessageFeature.values` currently stores embedding vectors in JSON.

For a million messages, even 384 floats becomes huge and inefficient.

I'd move toward:

```text
Postgres + pgvector:
interactive/current embeddings

Parquet/object store:
large immutable feature matrices

DB:
feature metadata + producer hashes
```

Same for very large token-level linguistic feature payloads.

This also makes Polars/DuckDB analytical jobs much easier.

---

# 37. Add as-of-time semantics to every temporal feature

Before forecasting starts, create a hard invariant:

```text
Feature.available_at <= prediction_time
```

Every feature should know when it became observable.

This prevents future leakage like the current whole-snapshot coordination baseline.

Then you can guarantee:

```text
forecast at t
never sees t+1
```

This should apply to:

```text
participant baselines
topic models
network centrality
relationship states
stance history
semantic clusters
```

I'd put this in the data model before forecasting/pivotalness.

---

# 38. Active learning is worth adding—but only outside the held-out test set

With one human reviewer, this can save enormous annotation effort.

Use model disagreement/uncertainty/rarity to select:

```text
lexical vs encoder disagree
discourse rules disagree
NLI vs argument rules disagree
rare stance target
unusual semantic shift
```

for annotation.

But keep the annotator **blind to the prediction**.

Research on human label variation suggests disagreement itself can carry information, rather than merely being annotation noise. ([ACL Anthology][10])

And there's direct evidence that showing annotators model suggestions can shift their label distributions and artificially inflate measured model performance, so your blind-first design is important. ([ACL Anthology][11])

Use active learning for:

```text
training/dev acquisition
challenge sets
```

not the representative frozen test set.

---

# 39. Add domain-shift evaluation

A single corpus-specific reply reference answers:

> How well does this work on this corpus?

It doesn't answer:

> Does it work on Russian conversations generally?

Eventually maintain:

```text
technical chat
social group
dyadic conversation
large group
high-volume group
Telegram
WhatsApp
code-switched technical Russian
```

and hold entire corpora out.

Also use existing public discourse/disentanglement benchmarks as sanity checks even if they're not Russian.

The fact that dialogue discourse models can behave differently cross-domain is already visible in current research. ([ACL Anthology][2])

---

# 40. I would add a `ValidityReport` to every analysis

This might be the single best UI improvement.

For any output:

```text
Semantic change
Reply dynamics
Coordination
Hawkes
Topic model
...
```

show:

```text
Input validation
✓ source snapshot frozen
✓ explicit replies source-native
⚠ discourse relations provisional

Statistical validity
✓ sample size threshold
⚠ no multiple-comparison correction
⚠ no bootstrap stability

Temporal validity
✓ no future data used
or
⚠ full-snapshot baseline used

Generalization
⚠ only one corpus evaluated

Method stability
NMF seed stability: ...
window sensitivity: ...

Promotion:
EXPLORATORY ONLY
```

Then users don't need to understand 30 methodological caveats from documentation.

---

# My recommended next order

I would now stop expanding algorithm breadth and execute approximately this sequence:

1. **Scientific-control pass:** implement requirement-level maturity tracking, fix semantic feature dependency fingerprinting, implement real Greenwood or remove the label, fix discourse→argument overclaims, fix impossible null edges, add FDR/hypothesis families, snapshot-version segmentation, and `EvidenceSet`.
2. **Opportunity/observation substrate:** `ObservationWindow`, actor `RiskSet`, response `Opportunity`, exposure states, source completeness, and `as_of_time` feature semantics.
3. **Reliability laboratory:** simulation/recovery tests, negative controls, model goodness-of-fit, bootstrap/specification stability, effective-sample-size rules and multiverse analyses.
4. **Concept/proposition identity:** reversible concept/proposition clusters and semantic relations. This is the bridge from the current NLP platform to actual longitudinal cognition/knowledge analysis.
5. **Stance trajectories + agreement graph:** robust participant→proposition states over time, then agreement structure and position coalitions.
6. **Knowledge-flow engine:** introduction → exposure → acknowledgement → reuse → endorsement → transmission → decision uptake.
7. **Outcome/resolution layer:** questions, proposals, decisions, commitments, disagreement repair and episode goals.
8. **Deepen the highest-value existing methods:** trained reply/discourse cross-encoders, proper REM timing + GOF, Cox/frailty survival models, contextual token semantic change, reliable topics, stronger change points/HMMs, true temporal communities and fitted Hawkes models.
9. **Uncertainty propagation:** sample uncertain graphs/labels through downstream statistics rather than freezing provisional primitives.
10. **Only after that:** composite influence, power, persuasion, relationship state, health, forecasting, pivotal moments and automated hypothesis discovery.

The most important part is **4–7**.

You already have a large laboratory full of instruments.

What Hetaira still lacks is the domain substrate that lets those instruments jointly observe:

```text
idea
belief
exposure
adoption
response
decision
outcome
```

over time.

That's where the project stops being “a broad collection of sophisticated chat metrics” and starts becoming the conversation observatory we originally designed.

### Overall assessment

I'd characterize the current state as:

| Dimension                             | Assessment                                         |
| ------------------------------------- | -------------------------------------------------- |
| Breadth of algorithmic NLP            | **Excellent**                                      |
| Architectural caution/guardrails      | **Very strong**                                    |
| Provenance                            | **Strong, with feature-set/segmentation gaps**     |
| Inspectability/UI                     | **Strong**                                         |
| Reference-data architecture           | **Strong direction, still provisional**            |
| Statistical validity                  | **Promising baseline, significant work remaining** |
| Temporal validity                     | **Mixed; several future/opportunity issues**       |
| Scalability of new modules            | **Not yet demonstrated**                           |
| Method stability/reliability          | **Major missing layer**                            |
| Uncertainty propagation               | **Major missing layer**                            |
| Knowledge-flow substrate              | **Major missing domain feature**                   |
| Outcome/forecast target substrate     | **Major missing domain feature**                   |
| Ready for influence/persuasion claims | **No, correctly gated**                            |

One final governance point: the repository verification file records the local backend/frontend/lint/migration checks as passing, with one PostgreSQL reasoning-graph migration check not run because Docker was unavailable.  I also found no GitHub Actions status/workflow run attached to the current head, so I'd add CI now—plus separate heavier nightly/opt-in scientific and scale gates.

So I wouldn't respond to the current state by inventing **NLP-23 through NLP-35**. I'd add perhaps four horizontal capabilities—**opportunity/exposure, uncertainty propagation, reliability/specification analysis, simulation/GOF**—and then focus engineering on **concept/proposition identity, stance, knowledge flow, and outcomes**. Those are the missing pieces with the highest marginal value.

[1]: https://aclanthology.org/2025.rocling-main.31/ "https://aclanthology.org/2025.rocling-main.31/"
[2]: https://aclanthology.org/2024.codi-1.15/ "https://aclanthology.org/2024.codi-1.15/"
[3]: https://www.cambridge.org/core/journals/network-science/article/relational-event-models-in-network-science/D3C9C3D18FC9C3FCC8561CCC4FEE747A "https://www.cambridge.org/core/journals/network-science/article/relational-event-models-in-network-science/D3C9C3D18FC9C3FCC8561CCC4FEE747A"
[4]: https://www.cambridge.org/core/journals/network-science/article/all-that-glitters-is-not-gold-relational-events-models-with-spurious-events/F5B3E40C3AF7F9A60F1B27C9154F20C7 "https://www.cambridge.org/core/journals/network-science/article/all-that-glitters-is-not-gold-relational-events-models-with-spurious-events/F5B3E40C3AF7F9A60F1B27C9154F20C7"
[5]: https://aclanthology.org/2024.naacl-long.240/ "https://aclanthology.org/2024.naacl-long.240/"
[6]: https://aclanthology.org/2024.lchange-1.10/ "https://aclanthology.org/2024.lchange-1.10/"
[7]: https://aclanthology.org/2025.naacl-long.134/ "https://aclanthology.org/2025.naacl-long.134/"
[8]: https://proceedings.mlr.press/v267/yuan25a.html "https://proceedings.mlr.press/v267/yuan25a.html"
[9]: https://link.springer.com/article/10.1007/s11577-026-01071-y "https://link.springer.com/article/10.1007/s11577-026-01071-y"
[10]: https://aclanthology.org/2025.nlperspectives-1.7/ "https://aclanthology.org/2025.nlperspectives-1.7/"
[11]: https://aclanthology.org/2025.findings-acl.1323/ "https://aclanthology.org/2025.findings-acl.1323/"
