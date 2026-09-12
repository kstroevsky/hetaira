Yes. I think Hetaira should have a **large algorithmic / statistical NLP layer that is independent of generative LLMs**. In fact, for many of your target constructs, this layer may ultimately contribute more scientific value than the LLM layer.

The current repository already has a good beginning: TF-IDF/SVD/K-means semantic themes, lexical change signals, PageRank/betweenness/community structure, reply latency/reciprocity, entropy/Gini participation measures, and temporal anomaly detection. Importantly, the project correctly labels most of these as descriptive/provisional rather than pretending that PageRank = influence or clusters = topics.

I would expand this into several dedicated analytical engines.

## 1. Conversation disentanglement / inferred reply graph — **very high priority**

Right now explicit Telegram replies are excellent evidence:

```text
M53 REPLIES_TO M41
```

But most human conversations contain semantic responses without explicit reply markup:

```text
Alice: Maybe Redis is causing it.
Bob: Did you check the connection pool?
Carol: That's probably unrelated.
```

Who is Carol answering?

Before doing serious:

* responsivity,
* reciprocity,
* argumentation,
* influence,
* knowledge flow,
* conversation health,

you want a **probabilistic semantic reply graph**.

There is an entire conversation-disentanglement literature on this problem. Work has successfully framed it as utterance-pair classification using BERT-like encoders plus structural features; more recent 2025 experiments still find encoder-only models such as ELECTRA/RoBERTa highly effective. ([ACL Anthology][1])

I would implement:

```text
explicit reply
    confidence = 1.0

semantic reply candidate
    ↓
pair encoder / cross-encoder
+
features:
    time distance
    speaker pair
    lexical overlap
    entity overlap
    question/answer compatibility
    mention
    topic similarity
    prior reply behavior
    ↓
P(RESPONDS_TO)
```

Then global graph optimization instead of independently choosing the best target for every message.

Keep both:

```text
REPLIES_TO      // source-native
RESPONDS_TO     // inferred
```

Never merge them.

This would be one of my next additions.

---

# 2. Dialogue discourse parsing — **extremely valuable**

This goes much deeper than your current dialogue-act labels.

Instead of merely:

```text
M10 = QUESTION
M11 = ASSERT
```

infer discourse relations:

```text
M11 ANSWERS M10
M12 ELABORATES M11
M13 CONTRASTS M11
M14 ACKNOWLEDGES M13
M15 CORRECTS M11
```

Frameworks such as SDRT/STAC represent dialogue as a **discourse graph**, not merely a sequence.

And this does not require generative LLMs. A 2024 study showed a semi-supervised encoder-based pipeline for dialogue discourse structure/relation prediction that obtained useful results with very little labelled data. ([ACL Anthology][2]) Current discourse-parsing benchmarks likewise continue to evaluate EDU segmentation and relation classification across several discourse frameworks. ([ACL Anthology][3])

For Hetaira this gives you:

```text
Question → Answer
Claim → Explanation
Claim → Correction
Proposal → Acceptance
Proposal → Rejection
Statement → Clarification
Argument → Counterargument
```

That's foundational for **roles, repair, responsivity, agreement, health and persuasion**.

---

# 3. Traditional morphosyntax + dependency parsing + SRL

You currently lemmatize Russian with `pymorphy3`, which is useful.

I'd add a proper linguistic representation:

```text
tokens
lemmas
POS
morphological features
dependency tree
named entities
noun phrases
negation scope
modal verbs
predicate/argument structure
```

And ideally **Semantic Role Labeling**:

```text
Alice gave Bob the report.

GIVE
  AGENT = Alice
  RECIPIENT = Bob
  THEME = report
```

This helps proposition normalization tremendously.

Compare:

```text
"Bob fixed the bug."
"The bug was fixed by Bob."
"Bob has finally repaired it."
```

Embeddings help detect similarity, but syntactic/SRL features give you a completely different, more interpretable signal.

This should live in your L0/L1 feature store and be reusable everywhere.

---

# 4. Encoder-only NLP models should be a major tier

One distinction:

**non-LLM does not have to mean non-neural.**

I would use plenty of small encoder-only transformers:

```text
XLM-R
RoBERTa
ModernBERT-like encoders
ELECTRA
specialized sentence encoders
cross-encoders
```

They:

* don't generate text;
* have predictable outputs;
* are cheap;
* can process massive corpora locally;
* are easy to fine-tune on `gold-ru-v1`;
* often make much better production classifiers than asking a generative model repeatedly.

Argument-mining research still finds cases where fine-tuned encoder models outperform LLM approaches, especially for component-level classification. ([ACL Anthology][4])

So eventually:

```text
Generative 27B / API model
        ↓ teacher / difficult cases

gold-ru-v1
        ↓

small task model
        ↓

millions of messages cheaply
```

is exactly what I'd want.

---

# 5. NLI as a proposition-relation challenger

A specialized **Natural Language Inference** model can give:

```text
ENTAILMENT
CONTRADICTION
NEUTRAL
```

between proposition pairs.

Example:

```text
P1: Redis caused the slowdown.
P2: The slowdown persisted after Redis was disabled.

→ likely contradiction / counterevidence
```

This should **not automatically define truth**.

Instead:

```text
NLI score
+
embedding similarity
+
argument relation classifier
+
conversation structure
+
optional LLM
```

become independent evidence channels.

Modern NLI research also warns that implication and implicit entailment remain hard, which is precisely why using it as a *challenger/feature* rather than an oracle is the right design. ([ACL Anthology][5])

This can massively reduce the number of proposition pairs sent to an expensive LLM.

---

# 6. Proper argument mining with specialized classifiers

Build a separate pipeline:

```text
argument component detection
    ↓
claim / premise / evidence
    ↓
candidate edge generation
    ↓
support / attack / none classifier
    ↓
argument graph optimization
```

Recent argument-mining work shows that using graph structural information together with contextual representations improves relation prediction. ([ACL Anthology][6])

That fits your architecture beautifully because after several passes you already *have* the graph.

Instead of:

```text
text → classifier
```

you can eventually do:

```text
textual evidence
+
speaker
+
reply edge
+
previous argumentative relations
+
graph topology
→ relation probability
```

---

# 7. Relational Event Models — **one of the highest-value additions**

For your goals, I'd rank this close to the top.

Your reply graph currently aggregates:

```text
Alice → Bob = 147 replies
```

But the actual data are:

```text
10:01 Alice → Bob
10:03 Bob → Alice
10:04 Alice → Bob
11:57 Carol → Alice
...
```

A Relational Event Model asks:

> given everything that has happened up until time \(t\), how does it change the probability/rate of the next interaction?

The framework explicitly supports effects such as:

* recency,
* repetition,
* reciprocity,
* preferential attachment,
* cyclic/transitive interaction,
* participation shifts. ([Wiley Online Library][7])

This could give outputs such as:

> After Bob responds to Alice, the conditional rate of another Alice→Bob interaction rises 2.4× for the following hour.

or:

> Carol's participation predicts substantially more cross-subgroup interaction, controlling for baseline participant activity.

That is far more meaningful than PageRank.

### Strong recommendation

Create a generic:

```text
RelationalEventEngine
```

for:

```text
sender
receiver
timestamp
event type
topic
conversation state
```

This will later feed reciprocity, roles, coordination, brokerage and forecasting.

---

# 8. Survival/event-history analysis

This is closely related but simpler and extremely useful.

Instead of:

```text
median response time = 12 min
```

model:

```text
P(response occurs before t)
```

conditioned on:

```text
who asked
who was addressed
question type
topic
hour
conversation size
relationship history
message length
previous disagreement
```

Using Kaplan-Meier / Cox proportional hazards / accelerated failure-time models.

Then you can distinguish:

> Bob responds slowly

from:

> Bob responds slowly *to Alice specifically*, after accounting for his general activity schedule and conversation type.

Also useful for:

```text
time until reply
time until question resolved
time until topic dies
time until proposal accepted
time until participant re-enters conversation
```

Very high return for little implementation complexity.

---

# 9. Hawkes processes for triggering and diffusion

Relational Event Models ask who interacts next.

Hawkes processes are particularly useful for:

> Does event X **trigger bursts of subsequent events**?

Example:

```text
Alice introduces concept X
       ↓
Bob mentions X
       ↓
Carol discusses X
       ↓
Dave mentions X
```

A self-/mutually-exciting point process can estimate how events temporarily increase later event intensity. Hawkes processes are widely used for social-event diffusion and information cascades. ([arXiv][8])

For Hetaira:

```text
concept mention
argument
question
emotion signal
participant contribution
```

can each become event types.

This provides an algorithmic basis for **knowledge propagation and agenda influence**.

Not causal proof, but substantially stronger than counting mentions after Alice spoke.

---

# 10. Directional linguistic coordination

Absolutely add this.

For every ordered pair:

```text
A → B
B → A
```

measure adaptation in:

* function words,
* pronouns,
* punctuation,
* sentence length,
* vocabulary,
* technical terminology,
* syntactic constructions,
* emoji usage,
* formality,
* hedging,
* certainty markers.

Classic Language Style Matching can be calculated without any LLM.

Recent work still uses LIWC-style category matching for LSM, and earlier computational work connects linguistic accommodation with conversational roles, agreement and status/power phenomena. ([ACL Anthology][9])

For Russian I would avoid blindly copying English LIWC categories.

Build your own open, validated Russian feature inventory based on:

```text
UD morphology
function words
pronouns
particles
discourse markers
hedges
modals
negation
punctuation
```

Then calculate time-lagged accommodation:

```text
style(B_t)
~
style(A_t-1)
+
baseline(B)
+
topic
+
conversation
```

Much more useful than correlation of aggregate writing styles.

---

# 11. Semantic-change engine using contextual embeddings

Your TF-IDF themes are a good navigation baseline, but they shouldn't be the eventual semantic-evolution system. The repo explicitly recognizes that.

For each concept/word:

```text
all occurrences at t1
→ contextual embeddings

all occurrences at t2
→ contextual embeddings
```

Then calculate things like:

### Average Pairwise Distance

```text
APD(E_t1, E_t2)
```

### Distribution shift

```text
MMD
Wasserstein distance
energy distance
```

### Sense clusters

```text
occurrence embeddings
→ clustering
→ sense distribution over time
```

A systematic 2024 evaluation found **Average Pairwise Distance (APD)** particularly strong for graded lexical-semantic-change detection and contextual embeddings generally preferable for these tasks. ([ACL Anthology][10])

Then Hetaira can show:

```text
"agent"

2024:
{chatbot: 68%, automation: 22%, autonomous-worker: 10%}

2026:
{chatbot: 9%, automation: 31%, autonomous-worker: 60%}
```

That's proper semantic evolution.

---

# 12. Dynamic topic models instead of only K-means

Keep your current clustering as one baseline.

Add challengers:

```text
NMF
LDA
Dynamic Topic Model
Structural Topic Model
BERTopic-like embedding clustering
HDBSCAN
```

Not because any of these is “the correct topic model.”

Instead run several representations and quantify **stability**:

```text
theme exists under:
TF-IDF/KMeans
embedding/HDBSCAN
NMF

→ robust candidate
```

A very important design idea for Hetaira should be:

> disagreement between analytical methods = uncertainty.

Not something to hide.

---

# 13. Bayesian change-point detection

You're already detecting unusually large month-to-month shifts.

Add formal change-point algorithms:

```text
PELT
binary segmentation
Bayesian online change-point detection
CUSUM
ruptures-style cost models
```

Apply to:

```text
reply rates
dyadic interaction
topic prevalence
stance
semantic position
coordination
participant activity
relationship vectors
```

Then:

```text
Alice↔Bob relationship features

Jan ─────── Apr ┃ May ───── Dec
                ↑
          changepoint posterior
```

That gives you principled candidate turning points before involving an LLM.

---

# 14. Hidden Markov / state-space models

For your idea of latent conversation states:

```text
exploration
→ disagreement
→ argumentation
→ clarification
→ resolution
```

an HMM is almost ideal as a baseline.

Observation vector:

```text
question rate
challenge rate
reply density
sentiment/affect
stance dispersion
message latency
participant entropy
topic movement
```

Model:

```text
Hidden state S_t
        ↓
observed conversational features
```

And separately for dyads:

```text
cooperative
engaged-conflict
repair
disengagement
```

I'd establish HMM/state-space baselines **before** trying a neural sequence model.

They are inspectable and statistically well understood.

---

# 15. Dynamic communities and multilayer networks

Current interaction communities are useful, but your eventual coalition system should be multilayer:

```text
interaction graph
stance graph
semantic-similarity graph
support graph
argument attack graph
knowledge-flow graph
```

Each is different.

Then use:

```text
Leiden / modularity
stochastic block models
dynamic SBM
multilayer community detection
signed community detection
```

over time.

This could reveal:

> Alice and Bob remain socially close but move into different epistemic coalitions.

which a single network cannot represent.

---

# 16. Network motifs

Rather than only centrality, count **interaction motifs**.

For example:

```text
A → B → A
```

reciprocal dyad.

```text
A → B
A → C
B → C
```

triadic diffusion.

Or:

```text
A proposes
B challenges
A elaborates
C accepts
```

once dialogue acts exist.

Compare observed motif frequency with randomized networks preserving activity/degree.

That can discover interaction patterns corresponding to:

* mediation,
* brokerage,
* coalition reinforcement,
* challenge-response,
* idea diffusion.

This is precisely the kind of low-level structure that can later generate novel hypotheses.

---

# 17. Sequence mining

Treat dialogue acts as symbolic sequences:

```text
PROPOSE
CHALLENGE
EXPLAIN
CONCEDE
ACCEPT
```

Then apply:

```text
n-gram transition models
Markov chains
PrefixSpan / sequential pattern mining
frequent episode mining
```

You might discover:

```text
CHALLENGE → CLARIFICATION → SUPPORT
```

occurs disproportionately in successful decisions.

Whereas:

```text
CHALLENGE → CHALLENGE → TOPIC_SHIFT
```

predicts unresolved disagreements.

No LLM needed.

And extraordinarily interpretable.

---

# 18. Null models / permutation testing everywhere

This is not NLP, but I consider it mandatory.

Whenever Hetaira claims:

> Alice disproportionately receives replies.

Ask:

> compared with what?

Create randomized worlds preserving various properties:

```text
shuffle sender labels
shuffle timestamps
preserve degree sequence
preserve participant activity
preserve topic windows
shuffle within episode
```

Then calculate:

```text
observed statistic
vs
null distribution
```

Example:

```text
Alice→Bob concept uptake = 0.42

null expectation = 0.24 ± 0.05

z ≈ 3.6
```

Much more informative than `0.42`.

This should be a generic `NullModelEngine`.

---

# 19. Hierarchical / mixed-effects statistical models

This is probably one of the most important eventual engines.

Suppose:

> Alice's proposals are adopted 64% of the time.

You need to control for:

```text
topic
proposal type
group
conversation
recipient
time
participant baseline
```

A hierarchical logistic model could be approximately:

```text
adopted ~ proposer + recipient + topic + time
          + proposer×recipient
          + random effects
```

Similarly:

```text
reply_probability
stance_change
argument_acceptance
concept_adoption
```

These models are where many seductive conversational correlations become much more meaningful.

I would use either:

* frequentist GLMMs;
* Bayesian hierarchical models.

And persist posterior/interval uncertainty, not just coefficients.

---

# 20. Information theory — **very interesting for your project**

This is one area I'd explore experimentally.

Measure:

```text
entropy
conditional entropy
mutual information
transfer entropy
partial information decomposition
```

between conversational streams.

Example:

> How much does knowing Alice's recent conceptual state improve prediction of Bob's subsequent conceptual state beyond knowing Bob's own history?

That's close to **transfer entropy**:

$$
TE_{Alice\rightarrow Bob}
=
I(B_{t+1}; A_t \mid B_t)
$$

It is directional.

Transfer-entropy methods have been used to infer directed information-flow structures in collective communication systems. ([arXiv][11])

A very recent 2026 paper even proposes **semantic transfer entropy** and partial-information decomposition for language communication, including persuasion and psychotherapy applications. Their implementation uses language models as probability estimators, but the conceptual machinery can also be explored with discretized semantic states, topic states, embeddings, acts, or nonparametric estimators. ([arXiv][12])

For Hetaira this could eventually produce:

```text
Alice contributes unique information to Bob
Carol contributes redundant information
Alice + Carol jointly contribute synergistic information
```

That is extremely close to the sophisticated knowledge-flow/influence analysis you originally described.

I'd label it **experimental research**, not Foundation.

---

# 21. Emotion/affect dynamics — but only as another observable signal

You didn't prioritize sentiment, correctly.

Still, affect is valuable as one component of:

* relationship dynamics;
* escalation;
* repair;
* conversation health;
* forecasting.

Don't use:

```text
positive / negative
```

alone.

Use a multidimensional representation:

```text
valence
arousal
dominance
anger
fear
sadness
joy
frustration
```

and contextual sequence models.

Conversation-emotion research has long shown that speaker-specific and inter-speaker dependencies matter; graph-based models such as DialogueGCN explicitly model them. ([ACL Anthology][13])

But outputs should remain:

> linguistic affect signal

not:

> Alice *felt* angry.

---

# 22. Coreference/entity tracking

For knowledge flow, this becomes important very quickly.

```text
"OpenAI"
"they"
"the company"
"Altman's company"
```

need to become potentially linked mentions.

Likewise:

```text
"that approach"
"it"
"the Redis solution"
```

may refer to previous propositions/concepts.

Use:

```text
NER
coreference resolution
entity linking
mention clustering
```

with probabilistic links.

Again:

```text
EntityMention
   ↓ uncertain resolution
Entity
```

rather than destructive canonicalization.

This would significantly improve concept/entity trajectories.

---

# My priority order

If I were deciding what to build **after the current foundation**, I'd do:

| Priority | Addition                                    | Main things unlocked                    |
| -------- | ------------------------------------------- | --------------------------------------- |
| **1**    | Inferred reply/disentanglement              | responsivity, reciprocity, discourse    |
| **2**    | Discourse-relation parser                   | roles, grounding, argumentation, health |
| **3**    | Morphosyntax + SRL + entities/coreference   | proposition quality, semantic linking   |
| **4**    | Small encoder classifiers + cross-encoders  | scalable local NLP                      |
| **5**    | NLI + argument relation classifiers         | agreement, argument graph               |
| **6**    | Directional accommodation/coordination      | power, relationships, coordination      |
| **7**    | REM + survival analysis                     | interaction dynamics                    |
| **8**    | contextual semantic-change engine           | semantic evolution                      |
| **9**    | change-point + HMM/state-space              | relationship/conversation states        |
| **10**   | Hawkes/diffusion models                     | knowledge flow, agenda influence        |
| **11**   | dynamic/multilayer communities              | coalitions                              |
| **12**   | motifs + sequential pattern mining          | roles, health, hypothesis discovery     |
| **13**   | hierarchical statistical models/null models | defensible composite measurements       |
| **14**   | transfer entropy/PID                        | advanced information flow               |

I would actually put **13 as a horizontal requirement**, because almost everything above should eventually support null models and controlled statistical models.

---

## The architecture I'd aim for

Not:

```text
conversation
     ↓
LLM
     ↓
analysis
```

but:

```text
                         RAW CONVERSATION
                                │
        ┌───────────────────────┼────────────────────────┐
        ↓                       ↓                        ↓
 Morphosyntax/SRL         Temporal events        Explicit graph
        │                       │                        │
        ↓                       ↓                        ↓
 Encoder classifiers      REM / Hawkes /         Network models
 NLI / discourse          survival models         motifs/communities
 disentanglement
        │                       │                        │
        └──────────────┬────────┴────────────┬───────────┘
                       ↓                     ↓
                 Semantic space       Feature/measurement store
                       │                     │
             embeddings/drift              │
                       └──────────┬──────────┘
                                  ↓
                         statistical synthesis
                                  │
                                  ↓
                              LLM layer
                       interpretation /
                       difficult adjudication /
                       hypothesis generation
```

I would ideally make the **LLM the last layer, not the central layer**.

The system becomes much more interesting when an LLM can say:

> “I hypothesize Carol became a broker around May”

and Hetaira can then independently test that using:

* temporal betweenness;
* REM coefficients;
* cross-community reply rates;
* information-flow measures;
* concept diffusion;
* permutation null models;
* change-point analysis.

Then the LLM is effectively a **scientist proposing interpretations**, while the algorithmic substrate acts as the **measurement laboratory**.

That is much closer to the system you originally described.

[1]: https://aclanthology.org/2021.alta-1.1/?utm_source=chatgpt.com "Findings on Conversation Disentanglement - ACL Anthology"
[2]: https://aclanthology.org/2024.codi-1.15/?utm_source=chatgpt.com "Discourse Relation Prediction and Discourse Parsing in Dialogues with Minimal Supervision - ACL Anthology"
[3]: https://aclanthology.org/2025.disrpt-1.1/?utm_source=chatgpt.com "The DISRPT 2025 Shared Task on Elementary Discourse Unit Segmentation, Connective Detection, and Relation Classification - ACL Anthology"
[4]: https://aclanthology.org/2025.argmining-1.pdf?utm_source=chatgpt.com "Proceedings of the 12th Argument mining Workshop"
[5]: https://aclanthology.org/2025.acl-long.1552/?utm_source=chatgpt.com "Entailed Between the Lines: Incorporating Implication into NLI - ACL Anthology"
[6]: https://aclanthology.org/2025.argmining-1.7/?utm_source=chatgpt.com "Leveraging Graph Structural Knowledge to Improve Argument Relation Prediction in Political Debates - ACL Anthology"
[7]: https://onlinelibrary.wiley.com/doi/10.1111/j.1467-9531.2008.00203.x?utm_source=chatgpt.com "A RELATIONAL EVENT FRAMEWORK FOR SOCIAL ACTION - Butts - 2008 - Sociological Methodology - Wiley Online Library"
[8]: https://arxiv.org/abs/1708.06401?utm_source=chatgpt.com "A Tutorial on Hawkes Processes for Events in Social Media"
[9]: https://aclanthology.org/2025.sigdial-1.50/?utm_source=chatgpt.com "Language Style Matching in Large Language Models - ACL Anthology"
[10]: https://aclanthology.org/2024.naacl-long.240/?utm_source=chatgpt.com "A Systematic Comparison of Contextualized Word Embeddings for Lexical Semantic Change - ACL Anthology"
[11]: https://arxiv.org/abs/1507.06106?utm_source=chatgpt.com "The dynamic of information-driven coordination phenomena: a transfer entropy analysis"
[12]: https://arxiv.org/abs/2606.30096?utm_source=chatgpt.com "Information Dynamics of Language Communication"
[13]: https://aclanthology.org/D19-1015/?utm_source=chatgpt.com "DialogueGCN: A Graph Convolutional Neural Network for Emotion Recognition in Conversation - ACL Anthology"
