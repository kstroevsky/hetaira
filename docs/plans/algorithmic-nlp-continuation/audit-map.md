# Audit-to-requirement map

Every numbered audit section has an explicit disposition. Multiple references are dependencies or complementary subrequirements, not multiple independent completions. Unnumbered CI and ordering recommendations map to REL-01 and PLAN-01.

| Audit | Topic | Active/retained requirements | Deferred requirements |
| --- | --- | --- | --- |
| AUD-01 | The upgraded plan is strong | PLAN-01, GOV-02, REF-02 | — |
| AUD-02 | But “22/22 coverage” currently overstates completeness | GOV-01 | — |
| AUD-03 | Conversation graph: good architecture, but deepen it next | OPS-01, FIX-01, NLP-01-FEATURES, NLP-01-BASE, NLP-04-BASE | NLP-01-LATER, NLP-04-LATER |
| AUD-04 | Discourse parsing is currently a rule demonstration, not yet a discourse parser | FIX-02, NLP-02-BASE, NLP-04-BASE | NLP-02-LATER, NLP-04-LATER |
| AUD-05 | There is one conceptual error in the reasoning graph I would fix now | FIX-02, NLP-05-BASE, NLP-06-BASE | NLP-05-LATER, NLP-06-LATER |
| AUD-06 | Morphosyntax/coreference is a useful baseline, but you need language and ambiguity | NLP-03-LANGUAGE, NLP-03-BASE, NLP-21-BASE, NLP-22-BASE | NLP-03-LATER, NLP-21-LATER, NLP-22-LATER |
| AUD-07 | Interaction dynamics has the most important statistical issue: the risk set | OBS-02 | — |
| AUD-08 | Coordination currently leaks future behavior into its baseline | OBS-03, FIX-03, FIX-04, NLP-10-BASE | NLP-10-LATER |
| AUD-09 | Survival analysis labels an uncertainty method it doesn't actually calculate | FIX-03, NLP-08-BASE | NLP-08-LATER |
| AUD-10 | The current “REM” is a good choice model, not a complete REM | FIX-04, STAT-03, LAB-05, NLP-07-BASE | NLP-07-LATER |
| AUD-11 | Semantic-change implementation currently reintroduces something you deliberately removed elsewhere | SEM-01, NLP-11-BASE | NLP-11-LATER |
| AUD-12 | There is a reproducibility bug around semantic embeddings | RUN-01, SEM-01 | — |
| AUD-13 | Topic modelling needs reliability, not only disagreement between NMF and LDA | LAB-04, NLP-12-BASE | NLP-12-LATER |
| AUD-14 | Change-point methods currently always find a change | STAT-02, LAB-04, NLP-13-BASE | NLP-13-LATER |
| AUD-15 | You need explicit multiple-discovery control | STAT-02, NLP-18-BASE | NLP-18-LATER |
| AUD-16 | Null models need an explicit opportunity constraint | OBS-02, STAT-01, NLP-16-BASE, NLP-18-BASE | NLP-16-LATER, NLP-18-LATER |
| AUD-17 | The HMM threshold is far too permissive | STAT-03, LAB-01, LAB-04, NLP-14-BASE | NLP-14-LATER |
| AUD-18 | The same applies to several “22/22” areas | PLAN-01, GOV-01, STAT-03, LAB-04, NLP-07-BASE, NLP-08-BASE, NLP-09-BASE, NLP-12-BASE, NLP-13-BASE, NLP-14-BASE, NLP-15-BASE, NLP-17-BASE, NLP-19-BASE | NLP-07-LATER, NLP-08-LATER, NLP-09-LATER, NLP-12-LATER, NLP-13-LATER, NLP-14-LATER, NLP-15-LATER, NLP-17-LATER, NLP-19-LATER |
| AUD-19 | Dynamic communities need actual temporal identity | LAB-05, NLP-15-BASE | NLP-15-LATER |
| AUD-20 | The current Hawkes implementation is useful, but rename it | STAT-03, LAB-01, LAB-05, NLP-09-BASE | NLP-09-LATER |
| AUD-21 | Your sequence miner needs a null model too | STAT-02, LAB-05, NLP-17-BASE | NLP-17-LATER |
| AUD-22 | Statistical synthesis is exactly the right direction, but should become much more central | STAT-01, STAT-03, NLP-18-BASE, NLP-19-BASE | NLP-18-LATER, NLP-19-LATER |
| AUD-23 | The biggest horizontal thing missing: uncertainty propagation | LAB-03, NLP-20-BASE | NLP-20-LATER, DEFER-CALIBRATION |
| AUD-24 | Build a generic specification/multiverse engine | LAB-02, NLP-20-BASE | NLP-20-LATER |
| AUD-25 | Add negative controls and placebo tests | LAB-02 | — |
| AUD-26 | Build a simulation laboratory | LAB-01 | — |
| AUD-27 | You also need data-generating-process metadata | OBS-01 | — |
| AUD-28 | A first-class Exposure/Opportunity engine is probably the most important new concept | OBS-02, DOM-04 | — |
| AUD-29 | The biggest domain substrate still missing: concept and proposition identity | DOM-01, DOM-02, NLP-22-BASE | NLP-22-LATER |
| AUD-30 | And immediately after that: explicit knowledge-flow states | DOM-04 | DEFER-LLM |
| AUD-31 | Another major missing domain object: outcomes and resolution | DOM-03 | DEFER-LLM |
| AUD-32 | Episode-level goals belong with the outcome layer | DOM-03 | DEFER-LLM |
| AUD-33 | Segmentation is still not truly snapshot-versioned | RUN-02 | — |
| AUD-34 | You still need `EvidenceSet` / population provenance | RUN-03 | — |
| AUD-35 | The new analysis modules aren't bounded-memory as a system | OPS-01 | — |
| AUD-36 | Dense embeddings should leave JSON storage | OPS-02 | DEFER-CALIBRATION |
| AUD-37 | Add as-of-time semantics to every temporal feature | OBS-03 | — |
| AUD-38 | Active learning is worth adding—but only outside the held-out test set | REF-01 | — |
| AUD-39 | Add domain-shift evaluation | REF-01, REF-02 | DEFER-CALIBRATION |
| AUD-40 | I would add a `ValidityReport` to every analysis | UI-01, NLP-21-BASE | NLP-21-LATER |
