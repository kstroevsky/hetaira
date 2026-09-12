# User review: normative source excerpts

Source: the user's review in this task, following the verified candidate with SHA-256 `b3ef2110e2d7f077f72df726e85a0f1d81069fded809b005a9d43c78a6cc0711`. The excerpts below preserve the amendment payloads verbatim; praise and retrospective assessment are omitted. The mappings and implementation interpretation are recorded separately in delta.json.

## Acceptance and scope

I would be comfortable promoting this to the canonical continuation plan after a small number of amendments. I do **not** think it needs another large redesign.

I see **five substantive additions**, plus a few smaller editorial/schema adjustments.

## 1. Add an execution-environment manifest

Your run fingerprinting is now excellent at the **logical dependency** level, but numerical results can also change because of:
```text
Python / NumPy / SciPy / sklearn version
igraph / Leiden implementation version
BLAS implementation
thread count
CPU vs GPU
architecture
compiler/runtime
model-serving runtime
```

I'd add something like:
```text
RUN-04 — Execution environment provenance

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

Not every environment detail necessarily needs to be part of the **semantic analysis fingerprint**. I'd distinguish:
```text
analysis identity
execution provenance
bitwise reproducibility
```

Otherwise changing a harmless patch release could unnecessarily invalidate every analytical identity.

But every run should record it.

This would also strengthen your CI/nightly reproducibility story in `REL-01`.

## 2. Add a future causal-identification contract now, even though causal work remains deferred

I agree completely with keeping influence, persuasion, power and causal claims deferred.

But because those are eventually core Hetaira objectives, I would reserve their future scientific contract now.

Something like:
```text
DEFER-CAUSAL — Identification requirements

Every causal claim requires:
- explicit estimand
- treatment/exposure definition
- outcome definition
- causal DAG / identification argument
- pre-treatment covariate policy
- temporal ordering
- positivity / overlap
- interference/spillover assumptions
- missingness assumptions
- alternative exposure sources
- unmeasured-confounding sensitivity
- negative controls/placebos
- identification strength:
    descriptive
    associational
    quasi-causal
    causal
```

The **interference** point is particularly important here.

This is group conversation data. Alice's message can alter Bob, Bob can alter Carol, and Alice's “treatment” of Bob is not isolated from the rest of the graph. Conventional independent-treatment causal assumptions will often fail.

Your new opportunity/exposure substrate makes future causal reasoning much more feasible; I would now state explicitly what additional conditions are required before using words like *caused*, *persuaded*, or *influenced*.

No implementation needed in A–F.

Just reserve the contract.

## 3. Make the maturity schema even more orthogonal

I'd encode them separately:
```text
implementation_state:
  PLANNED
  PARTIAL
  IMPLEMENTED

method_role:
  BASELINE
  CHALLENGER
  PRODUCTION

evaluation_state:
  UNEVALUATED
  REFERENCE_EVALUATED
  VALIDATED

promotion_state:
  PROVISIONAL
  PROMOTED
  RETIRED

contract_state:
  UNSPECIFIED
  CONTRACT_DEFINED
```

Then you can naturally represent:
```text
method_role = BASELINE
implementation_state = IMPLEMENTED
evaluation_state = REFERENCE_EVALUATED
promotion_state = PROVISIONAL
```

rather than forcing heterogeneous states into one vocabulary.

That's worth changing before the ledger becomes heavily populated.

## 4. Add reviewer/codebook drift measurement

One thing is still missing:

> with one annotator, how do we detect whether **the annotator or codebook interpretation changes over months of development?**

You cannot estimate true inter-rater agreement with one person.

But you *can* measure intra-rater stability.

I'd add a small blinded **sentinel reannotation** protocol:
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

Periodically reinsert a small frozen sample without telling the reviewer it has been seen previously.

This doesn't make the reference independently validated.

It tells you:
```text
"our measurement instrument itself drifted"
```

which is extremely useful while refining codebooks.

Also track judgments before and after codebook revisions separately rather than silently pooling them.

## 5. Make reference split independence more explicit for *new* tasks

The Foundation pilot is intentionally frozen; I agree you should not rewrite it.

But your current preservation language says whole-episode 60/20/20 isolation.

For future task-specific references, I would explicitly require:
```text
SplitUnitPolicy
```

because the correct independence unit differs:
```text
reply/discourse:
  conversation/session

semantic identity:
  concept family / conversation

stance:
  target proposition/cluster + conversation

participant models:
  possibly participant or entire corpus

forecasting:
  forward chronological blocks
```

Otherwise two episodes from the same conversation/session can land in train and test while sharing participants, terminology, topics and ongoing argument context.

`REF-02` already says to freeze the “independence/splitting unit,” which is good.

I'd make it a typed required field rather than prose guidance.

## Semantic windows

Replacing corpus halves with adjacent calendar months is absolutely an improvement.

But some conversations will have:
```text
month 1: 4 occurrences
month 2: 1 occurrence
```

which is scientifically useless.

I wouldn't change the baseline, but add explicit eligibility:
```text
minimum occurrences
minimum distinct messages
minimum distinct participants
```

and allow predeclared quarterly/rolling/occurrence-balanced windows as specifications.

Not as automatic fallbacks.

## Concept identity scalability

This rule is scientifically excellent:

> only reviewed equivalence enters baseline accepted grouping.

But it can become the largest human bottleneck in the whole system.

I would preserve three distinct levels:
```text
exact identity
  deterministic identical-normalized proposition

reviewed semantic identity
  allowed for validated downstream baseline

provisional semantic neighborhood
  allowed for exploratory sensitivity only
```

That lets you inspect knowledge flow before manually reviewing tens of thousands of cluster pairs without pretending the cluster is established.

## Selective-prediction evaluation

When your deferred probabilistic classifiers eventually arrive, add:
```text
risk–coverage curves
accuracy/F1 vs abstention
```

alongside ECE/Brier.

For Hetaira, a model that gets:
```text
80% coverage / very low error
```

may be considerably more useful than one that always predicts.

That fits your existing philosophy extremely well.

## Temporal performance drift

Your domain holdouts are good.

Also evaluate primitive classifiers by chronological slices:
```text
2022
2023
2024
...
```

because terminology, communication style and participant behavior can change while aggregate F1 stays acceptable.

Especially important for a longitudinal observatory.

## Separate higher-level LLM track

I agree with your decision to keep all generative LLM work deferred in this continuation.

Originally we discussed a dual:
```text
local open-weight
↕
frontier API
```

architecture.

I still think that is eventually useful.

But **putting frontier/generative extraction into A–F now would make this plan worse**.

I would just ensure the higher-level Hetaira roadmap still contains a separate eventual track for:
```text
retrieval
evidence-set planning
local/frontier routing
adjudication
interpretation
hypothesis generation
```

rather than adding it to this **algorithmic/statistical NLP continuation** document.

## Sequencing and freeze

I wouldn't significantly reorder it.

**A:** do exactly what you've written. In particular, the first PR described around validity reports, native reply semantics, argument correction and honest intervals is an excellent scope.

**B:** this is the infrastructural keystone. Don't rush through it. `RUN-01/02/03 + OBS-01/02/03 + OPS` determine whether every later result can actually be reproduced.

**C:** enough statistical laboratory to prove the existing engines don't generate nonsense. You correctly say you don't need every future model implemented before moving onward.

**D:** semantic identity is where I expect the most design iteration. I'd probably spend disproportionately more effort here than on the language-routing additions.

**E:** stance + outcomes.

**F:** knowledge flow.

And then I would stop again and inspect real results before implementing influence/power/persuasion.

I would make the five changes above, especially **execution-environment provenance** and a **deferred causal-identification contract**, and then I would freeze this roadmap for a while.
