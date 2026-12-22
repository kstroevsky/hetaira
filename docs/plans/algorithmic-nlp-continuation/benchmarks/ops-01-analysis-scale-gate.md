# OPS-01 analysis scale gate evidence

The current STREAMING resource claim was re-verified from a clean working tree at commit
`5dc6b9943cc82d99f5a98b7459c69f78534a607e` after the later linguistic payload, reply-feature,
language-routing, resource-accounting, and publication changes. The benchmark uses the production
`LinguisticAnalysisService` and deterministic-baseline `ConversationGraphService`, with local
parser and encoder challengers disabled because those modes are registered separately from the
STREAMING baseline. The earlier `49f8af8` artifacts remain historical comparison evidence rather
than evidence for the current processing code.

Each run operates on a deterministic frozen synthetic snapshot, records seed `20260927`, uses a
2,000-message batch cap, forces cancellation after a committed checkpoint, resumes the same run,
and requires the final durable checkpoint to equal the frozen population size. The worker runs in
an isolated process so `ru_maxrss` covers Python and native allocations. Result size is SQLite
used-page growth plus content-addressed object bytes produced by the worker. SQL statement counts,
exact durable snapshot rows processed, machine/dependency inventory, git state, configured caps,
dataset manifest and benchmark seed are recorded in the machine-readable reports.

## Current-code million-message gate

| Frozen messages | Analysis | Peak RSS MiB | Elapsed s | Result MiB | Output rows | Final processed |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 1,000,000 | linguistic-analysis | 252.094 | 1,162.434 | 4,684.76 | 4,000,000 | 1,000,000 |
| 1,000,000 | conversation-graph | 156.844 | 236.649 | 2,250.46 | 599,968 | 1,000,000 |

Both current-code runs passed the configured STREAMING caps of 2,048 MiB RSS, 7,200 seconds
elapsed time, and 16 GiB persisted result growth. Both were deliberately cancelled after 334,000
committed rows and resumed to exactly 1,000,000; execution provenance records two attempts,
`cancelled` then `completed`, with no uncommitted-changes hash. The higher current linguistic
runtime and persisted size are retained as measured evidence rather than being normalized to the
older implementation.

Machine-readable current evidence:

- `ops-01-analysis-scale-1m-5dc6b99.json`

## Historical comparison at `49f8af8`

| Frozen messages | Analysis | Peak RSS MiB | Elapsed s | Result MiB | Output rows | Final processed |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 10,000 | linguistic-analysis | 144.703 | 1.900 | 29.16 | 20,000 | 10,000 |
| 10,000 | conversation-graph | 107.062 | 0.846 | 7.26 | 5,968 | 10,000 |
| 100,000 | linguistic-analysis | 157.188 | 20.090 | 292.66 | 200,000 | 100,000 |
| 100,000 | conversation-graph | 109.344 | 8.534 | 73.00 | 59,968 | 100,000 |
| 1,000,000 | linguistic-analysis | 161.406 | 480.402 | 2,932.11 | 2,000,000 | 1,000,000 |
| 1,000,000 | conversation-graph | 111.078 | 209.707 | 736.49 | 599,968 | 1,000,000 |

All six historical runs passed their configured STREAMING caps. Linguistic RSS rose only about
16.7 MiB from 10k to 1M messages, while conversation-graph RSS rose about 4.0 MiB. These rows are
useful for comparison, but current OPS-01 acceptance uses the `5dc6b99` million-message artifact
above because the processing paths changed after `49f8af8`.

Historical machine-readable evidence:

- `ops-01-analysis-scale-10k-49f8af8.json`
- `ops-01-analysis-scale-100k-49f8af8.json`
- `ops-01-analysis-scale-1m-49f8af8.json`

The fixture is a resource-envelope fixture rather than a representativeness claim: one frozen
conversation, three participants, one-second event spacing, and recurring 50-message non-empty
text bursts every 1,000 messages. The bursts exercise the bounded conversation candidate history;
empty messages keep persisted semantic output tractable and the lexical graph now explicitly
abstains on empty source text. The gate proves bounded execution and durable processing for the
advertised production STREAMING paths, not scientific quality on natural-language populations.
