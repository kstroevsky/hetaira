# Architecture

```text
React workbench
    ↓ typed REST/OpenAPI
FastAPI control plane
    ├── streaming import adapters
    ├── deterministic / loopback-only local annotation adapters
    ├── evidence retrieval and bounded research planner
    ├── measurement plugin registry
    └── durable AnalysisRun / AnalysisTask state
           ↓
PostgreSQL 18 + pgvector (canonical) / SQLite (development)
    ├── immutable source and revisions
    ├── reversible semantic observations
    ├── results, provenance, hypotheses, traces
    └── content-addressed object store
```

The model proposes structured outputs. The control plane validates schemas, enforces privacy, records provenance, and writes results. Models never receive database, shell, or external-action authority.

This project deployment is local-model-only. The historical provider-neutral remote adapter contract remains in the source solely as an inert compatibility boundary, but runtime routing rejects it by default. Production annotation and retrieval models must be served over literal HTTP loopback and have zero configured price.

The first research planner is single-loop and read-only. Its tool enum prevents arbitrary SQL or shell execution. Multi-agent orchestration is deliberately absent until an evaluation demonstrates that a bounded single planner misses material evidence.

## Source-backed participant identity

`Participant.display_name` is presentation data, never an identity key. Import adapters may create a `ParticipantIdentity` only from a stable source identifier such as Telegram `author_<user_id>`, a profile login, a WhatsApp sender address, or the corresponding native export ID. Telegram roster messages containing at least three explicit `user_id: display name` entries may supply a secondary mapping when a name maps to exactly one ID in the complete export; its provenance is recorded as `source_directory_mapping` rather than direct ID evidence.

Telegram HTML sometimes replaces an author with `Deleted Account` and removes both ID and login. Those messages retain the exact source name and a local `unresolved_sender_run_id` in `Message.raw_metadata`, while `Message.sender_id` remains null. Consecutive `joined` messages inherit the same unresolved run for source reconstruction, but the run is not promoted to a person. Consequently these messages remain readable in the timeline yet are excluded from participant rankings, dyadic graphs, roles, and other person-level measurements. This deliberately prefers missingness over falsely merging unrelated people by display name.

## Deferred interpretation and model-routing roadmap

This is a separate eventual Hetaira track, outside the algorithmic/statistical NLP continuation's A–F delivery scope. Existing deterministic retrieval and bounded evidence planning continue under their current contracts. Their later model-assisted extensions cover retrieval, evidence-set planning, local open-weight/frontier API routing, adjudication, interpretation and hypothesis generation over traceable primitives, validated measurements and domain events. Model proposals never replace source evidence, human reference judgments or the applicable scientific/causal identification gates.

The local/frontier dual route is a deferred design objective, not permission to activate a remote adapter or send corpus content outside this deployment. The current literal-loopback, local-only, zero-cost runtime policy remains in force. Any future API-enabled track needs its own explicit privacy, routing, cost and evaluation contract and authorization before activation; model adjudication does not count as an independent human reference. Complete A–F, inspect real corpus results and their failure modes, and evaluate the applicable validation gates before advancing influence, power, persuasion or other composite interpretation work.
