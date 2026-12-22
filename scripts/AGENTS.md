# Scripts & Pilot Benchmarks Agent Instructions (`scripts/`)

Read [`../AGENTS.md`](../AGENTS.md) first. These rules govern CLI tools, importers, multi-export merger entry points, scale gates, and local pilot scripts under `scripts/`.

## Rules

- **Production logic stays in the package:** CLI scripts are thin wrappers around `prometheus_observatory.*` services. Do not duplicate parsing, merging, normalization, or analytical logic inside standalone scripts.
- **Strict privacy & cleanup:**
  - Scripts operating on private local archives (e.g., `~/Downloads/ChatExport_*`) must never log raw message texts, participant names, chat titles, or sensitive local paths to reports, stdout summaries meant for sharing, or tracked files (`include_filesystem_paths=False` for shareable manifests).
  - Any ephemeral benchmark or pilot database/object store must be created under a dedicated temporary name/path and destroyed in a `try ... finally` block (`DROP DATABASE ... WITH (FORCE)` + `shutil.rmtree`), printing explicit cleanup verification.
- **Bounded memory & determinism:**
  - Large-corpus generators and gates (`generate_scale_fixture.py`, `run_scale_gate.py`, `run_analysis_scale_gate.py`) must stream records without loading full 1M-message payloads into memory.
  - Multi-export CLI merges (`merge_telegram_exports.py`) must produce byte-identical outputs across input permutations unless `--preserve-input-order` is explicitly passed.
- **No implicit network or model downloads:** Scripts must fail fast with a clear message if an operator-configured local database or loopback model endpoint is unavailable—never silently download weights or call remote APIs.
