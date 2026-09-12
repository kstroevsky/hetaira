# Canonical review-amendment bundle

This revision starts from the exact reviewed continuation in `base.md`, SHA-256 `b3ef2110e2d7f077f72df726e85a0f1d81069fded809b005a9d43c78a6cc0711`. It applies the user's narrow amendments, not the older original audit again.

- [Feedback source](feedback.md) and [amendment map](amendment-map.md) identify the authorized delta.
- [Candidate](candidate.md), [exact diff](plan.diff), `revision-input.json` and `delta.json` retain exact replacement spans and additions.
- `base-ledger.json` preserves all prior requirement records; `target-ledger.json` changes only authorized IDs.
- `higher-*` artifacts independently preserve and extend the separate higher-level architecture roadmap.
- `source-manifest.json` locks base/source/feedback identities; `revision-state.json` records phase, hashes and verification status.
- [Verification report](verification.md), `mechanical-verification.json`, `supplemental-verification.json` and `independent-verification.json` provide evidence for the frozen candidate hash.

The canonical file is published to `docs/algorithmic-nlp-continuation-plan.md` only after the amendment, preservation and independent checks pass. The parent bundle's `current.json` identifies the published plan and this revision's ledger/report. The archived candidate remains available to replay this verification after later implementation changes.

From the repository root:

```bash
python3 /Users/kstroevsky/.codex/skills/lossless-plan-evolution/scripts/plan_guard.py verify \
  docs/plans/algorithmic-nlp-continuation/revisions/review-amendments/base.md \
  docs/plans/algorithmic-nlp-continuation/revisions/review-amendments/candidate.md \
  --delta docs/plans/algorithmic-nlp-continuation/revisions/review-amendments/delta.json \
  --base-ledger docs/plans/algorithmic-nlp-continuation/revisions/review-amendments/base-ledger.json \
  --ledger docs/plans/algorithmic-nlp-continuation/revisions/review-amendments/target-ledger.json
python3 docs/plans/algorithmic-nlp-continuation/revisions/review-amendments/verify_revision.py
```

Run the same guard on the `higher-roadmap-base.md` and `higher-roadmap-candidate.md` pair with `higher-delta.json`, `higher-base-ledger.json` and `higher-target-ledger.json` for the separate track. Exact base-plus-patch reconstruction supplements heading-level permissions, including the root status edit. Scripts do not replace semantic review or establish scientific validity.

Future changes start from the verified canonical candidate as the next read-only base with a new delta and ledger envelope; do not overwrite this revision's base, feedback or evidence. Canonical means frozen implementation direction, not completed software or promoted measurements.
