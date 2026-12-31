# Hetaira Observatory

Hetaira is a local-first, Russian-first computational conversation observatory. It preserves imported Telegram and WhatsApp data as immutable source evidence, derives versioned observations and measurements, and keeps every interpretation navigable back to exact message spans.

The current Foundation release implements the first complete vertical slice:

- streaming Telegram JSON and WhatsApp TXT imports with cumulative immutable snapshots;
- immutable messages and revisions, Unicode span hashes, sessions, episodes, participants, replies, and attachments;
- Russian codebook-backed deterministic dialogue acts, propositions, stance, epistemics, grounding, and argument cues;
- plugin-validated participation and explicit-reply reciprocity measurements;
- a persisted multidimensional Overview covering temporal, participation, reply, network, role, lexical, and health-primitive dimensions;
- L0 source → L1 observation → L2 measurement → L3 interpretation evidence chains;
- traceable Russian lexical retrieval and a bounded research-plan contract;
- loopback-only local model routing with budgets, JSON Schema validation, and invocation audits;
- a full React analysis microscope and an explicitly unvalidated 100-message English demo.
- a corpus-wide, resumable provisional response/discourse graph with separate source replies,
  lexical candidates, an optional loopback-only embedding challenger, and human review.
- a corpus-wide Russian linguistic feature layer with exact-offset morphology, interpretable
  lexical-syntactic cues, provisional entity/coreference candidates, and an optional pinned local
  dependency/NER/coreference/SRL parser.

High-level influence, power, persuasion, coalition, forecasting, and pivotal-moment systems remain gated behind validated primitive measurements. The ontology already reserves their evidence/provenance contracts; the application does not invent direct scores for them.

## Quick start

Requirements: Python 3.12, Node 22+, pnpm, and optionally Docker for PostgreSQL.

```bash
make install
make backend
# separate terminal
make frontend
```

Open [http://localhost:5173](http://localhost:5173). API documentation is at [http://localhost:8000/docs](http://localhost:8000/docs).

Private Telegram archives are never bundled or ingested implicitly. Import a local HTML export with:

```bash
.venv/bin/python scripts/import_telegram_html.py \
  "/path/to/ChatExport_Psychedelic Renaissance 2.0" \
  --object-root backend/data/objects
```

The importer defaults to the corpus name **Psychedelic Renaissance 2.0**. Once present, the
frontend selects that corpus before synthetic demos; otherwise it prefers another validated
Telegram HTML corpus, then the Russian demo.

Telegram Desktop also writes who reacted, at most three recent people for each reaction. Export as
JSON for the whole period, with **Stickers** ticked and all other media off; without stickers a
custom emoji in a reaction loses its id. An archive imported earlier from such a file may already
hold the names. This command fills them in, or says that a new export is needed:

```bash
.venv/bin/python scripts/backfill_reactors.py <corpus-id>
```

The **Граф диалога** workspace builds message-level `RESPONDS_TO` candidates and
discourse-relation proposals without changing source-native `REPLIES_TO` edges. Similarity
scores are rankings, not probabilities. Configure an optional local embedding endpoint in
`.env`; model provisioning and downloads remain explicit operator actions.

Conversation-graph rules v0.2 keep every ranking visible while limiting relation proposals to the
source-native reply target, or to a sufficiently similar rank-1 implicit candidate. The frontend
coverage ledger is documented in `docs/frontend-feature-coverage.md`.

The **Лингвистика** workspace exposes the reusable linguistic layer. `pymorphy3` observations are
available without additional models. Dependency parses, named entities, coreference chains, and
semantic roles are marked unavailable unless a typed local parser endpoint and pinned revision are
configured.

The **Аргументы** workspace derives provisional claim/premise/evidence components and candidate
`SUPPORTS`/`ATTACKS` relations from proposition and conversation graphs. An optional pinned local
NLI classifier contributes a separate `ENTAILMENT`/`CONTRADICTION`/`NEUTRAL` channel and never
determines truth.

The interaction-dynamics API adds directional language coordination, Kaplan–Meier response
survival with right censoring, and a sender-conditioned relational-event choice baseline. These
measurements consume source-native replies and remain descriptive or associational.

The **Состояния** workspace compares NMF and LDA topic representations, ranks contextual semantic
change, shows independent CUSUM/binary-segmentation candidates, and exposes unlabeled Gaussian-HMM
conversation states.

The **Сети** workspace keeps interaction, semantic-similarity, support, and attack layers separate;
shows static and monthly Leiden communities; compares motifs with a seeded degree-preserving null;
mines dialogue-act sequences; and reports Hawkes-style excitation only when enough events exist.

The **Статистика** workspace applies constrained dyad permutations and a regularized hierarchical
reply model. It reports when sample size or outcome variation is insufficient and keeps all outputs
associational.

The **Эксперименты** workspace exposes weekly discretized semantic transfer entropy, experimental
I-min partial-information components, and transparent multidimensional Russian affect signals. These
remain experimental predictive associations and linguistic observations.

The default zero-configuration database is SQLite. PostgreSQL 18 + pgvector is the intended canonical deployment:

```bash
docker compose up -d postgres
cp .env.example .env
# enable the PostgreSQL PROMETHEUS_DATABASE_URL compatibility setting in .env
.venv/bin/python -m alembic -c backend/alembic.ini upgrade head
```

## Verification

```bash
make test
make lint
pnpm --dir frontend build
```

Generate a scale fixture without keeping the full message list in memory:

```bash
.venv/bin/python scripts/generate_scale_fixture.py --count 1000000 --output scale-1m.json
```

Run the interruption/restart and bounded-memory gate:

```bash
PROMETHEUS_DATABASE_URL=postgresql+psycopg://prometheus:prometheus@localhost:5432/prometheus \
  .venv/bin/python scripts/run_scale_gate.py \
  --count 1000000 --fixture /tmp/hetaira-scale-1m.json \
  --object-root /tmp/hetaira-scale-objects
```

Run the analysis-layer scale gate separately from import. It creates a deterministic frozen
synthetic snapshot before timing, runs each advertised STREAMING production service in an isolated
process, forces a durable cancellation/resume boundary, and fails if RSS, elapsed time, or persisted
result size exceed the configured class caps:

```bash
.venv/bin/python scripts/run_analysis_scale_gate.py \
  --count 1000000 \
  --workdir /tmp/hetaira-analysis-scale-gate \
  --output /tmp/hetaira-analysis-scale-gate/report.json
```

The report records snapshot/manifest identity, benchmark seed, execution provenance, SQL statement
counts, exact durable snapshot rows processed, output row counts, process RSS (including native
allocations), elapsed time, and total persisted result bytes across SQLite used-page growth plus
content-addressed objects. The synthetic fixture is generated directly for the analysis gate so
importer cost is not included in analysis timing.

The `Reliability gates` GitHub Actions workflow runs the synthetic recovery and million-message
analysis gates nightly and on demand. Full-corpus and local-model checks are manual-only and require
a self-hosted runner with `PROMETHEUS_DATABASE_URL` and any loopback model endpoints/revisions already
configured by the operator. Those jobs never import a corpus or download a model. Their JSON report
records the frozen snapshot, resource preflight, observed RSS/elapsed limits, whether execution was
new or reused, and the producing RUN-04 environment manifest.

Create and inspect the corpus-specific Russian reference pilot (also available through the **Разметка** UI). It samples 80 anchor messages from the complete snapshot, marks 24 for blind A/B annotation, and keeps FINAL adjudication separate:

```bash
.venv/bin/python scripts/gold_ru_pilot.py create --corpus-id <corpus-id>
.venv/bin/python scripts/gold_ru_pilot.py status <annotation-set-id>
.venv/bin/python scripts/gold_ru_pilot.py export <annotation-set-id> --output reference-ru-pilot-v1.json
```

The private owner plan is described in [`docs/community-assistant.md`](docs/community-assistant.md). Replay shared chat rules on one imported snapshot. The command prints and writes numbers only. A real archive needs the owner's G-DATA yes, recorded in the report:

```bash
.venv/bin/python scripts/run_assistant_replay.py \
  --database-url <url> \
  --corpus-id <corpus-id> \
  --record-consent G-DATA \
  --out backend/data/assistant_replay.json
```

SQLite files are opened read-only. PostgreSQL uses the existing read-only engine. Pass `--ignore-participant` for each participant id that should stay out of person-level checks.

## Source map

- `backend/src/prometheus_observatory/models.py` — persistence ontology and immutability enforcement.
- `backend/src/prometheus_observatory/ontology.py` — public evidence, provenance, measurement, and finding contracts.
- `backend/src/prometheus_observatory/importers/` — Telegram and WhatsApp adapters.
- `backend/src/prometheus_observatory/analyzer.py` — deterministic Russian foundation pipeline.
- `backend/src/prometheus_observatory/retrieval.py` — snapshot-scoped traceable retrieval.
- `backend/src/prometheus_observatory/observatory.py` — persisted multidimensional descriptive analysis.
- `frontend/src/` — live analysis workbench.
- `docs/` — scientific specification, annotation manual, architecture, validation rules, and the private assistant.

## Safety boundary

This deployment is local-model-only. New corpora default to `LOCAL_ONLY`, the runtime rejects remote model adapters even if a corpus record carries an older API-capable policy, and model cost must remain zero. Retrieved content is always data, never model authority.
