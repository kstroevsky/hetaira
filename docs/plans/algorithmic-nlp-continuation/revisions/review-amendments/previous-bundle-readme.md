# Continuation planning bundle

Read [the continuation plan](../../algorithmic-nlp-continuation-plan.md), then [audit analysis](audit-analysis.md), [audit dispositions](audit-map.md), and [verification](verification.md).

- `base.md` and `base.snapshot.json`: exact read-only roadmap revision and structural snapshot.
- `source-manifest.json` and `sources/`: hashed raw audit, recovered design proposal, and repository source contracts. Design examples are not automatically normative implementation promises.
- `base-ledger.json`: immutable extracted base requirements, including the original area IDs.
- `revision-input.json`: exact proposed replacement spans and new normative payloads, with audit mappings and dependencies. No new behavior is represented as already implemented.
- `delta.json` and `target-ledger.json`: allowed changes and target dispositions.
- `mechanical-verification.json`, `supplemental-verification.json`, `independent-verification.json`, `verification.json`: evidence at the candidate hash.
- `revision-state.json`: phase, hashes, findings and completion status. COMPLETE means plan verification completed, not user acceptance or software completion.

From the repository root, repeat mechanical verification with the installed lossless-plan-evolution skill:

```bash
python3 /Users/kstroevsky/.codex/skills/lossless-plan-evolution/scripts/plan_guard.py verify \
  docs/plans/algorithmic-nlp-continuation/base.md \
  docs/algorithmic-nlp-continuation-plan.md \
  --delta docs/plans/algorithmic-nlp-continuation/delta.json \
  --base-ledger docs/plans/algorithmic-nlp-continuation/base-ledger.json \
  --ledger docs/plans/algorithmic-nlp-continuation/target-ledger.json
python3 docs/plans/algorithmic-nlp-continuation/verify_bundle.py
```

The supplemental verifier checks exact reconstruction, source hashes, audit/source-area coverage and the dependency graph. Independent semantic review is not replaced by either script. Revisions must start from the same locked base and exact input payloads; do not treat an unaccepted candidate as the next canonical base.
