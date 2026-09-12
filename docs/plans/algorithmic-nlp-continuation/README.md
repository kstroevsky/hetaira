# Continuation planning history and canonical pointer

The [canonical continuation plan](../../algorithmic-nlp-continuation-plan.md) is identified by `current.json`. Read the [current amendment map](revisions/review-amendments/amendment-map.md), [verification report](revisions/review-amendments/verification.md), and [revision bundle instructions](revisions/review-amendments/README.md). Its authoritative target ledger is in `revisions/review-amendments/target-ledger.json`.

The root-level base, source audit, original proposal, ledgers, delta, revision state and verification reports describe the **initial planning iteration**. They remain historical evidence, not the current canonical target. That iteration's verified candidate is archived as `revisions/review-amendments/base.md`; its original hash and independent result are preserved. The original supplemental verifier now reads that archived candidate so it remains replayable after canonical publication.

For the initial audit analysis, see [audit-analysis.md](audit-analysis.md) and [audit-map.md](audit-map.md). For current verification use the commands in the revision bundle README. Root-level `verify_bundle.py` verifies only the initial iteration against its archived candidate; it does not assess later amendments.

Canonical means frozen implementation direction. Neither planning iteration claims completed product changes or scientific promotion. Future revisions begin from the current frozen candidate with a new immutable base, scoped delta and verification bundle.
