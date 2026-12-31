# Frontend Agent Instructions (`frontend/`)

Read [`../AGENTS.md`](../AGENTS.md) first. These rules govern the React 19 / TypeScript / TanStack Query / Vite application under `frontend/`.

## Product Surface & UX Rules

- **Russian-first release surface:** Primary navigation exposes the 6 operator views (`Обзор`, `Участники`, `Отношения`, `Идеи и споры`, `Исследования`, `Корпусы`), cleanly separated from secondary analytical methods workbenches (`Методы и проверка`). Keep all user-visible labels, empty states, caveats, and validation errors in clear, accurate Russian.
- **Honest states:** Always distinguish loading, empty/zero-matches, partial/bounded, sparse-slice, conflict/restart-required, and unavailable states. Never render unverified microscope/evidence content before scoped source verification succeeds.
- **Responsive layout:** Modals and multi-column grids must constrain width/height cleanly (`max-width: calc(100vw - 32px)`, `max-height: 90vh`, `overflow-y: auto`, `minmax(0, 1fr)` grid tracks) and collapse gracefully on narrow viewports (`<= 900px`, `<= 700px`).

## State, Concurrency & Backend Contract Rules

- **Strict Pydantic parity:** Before adding or editing any API call in `src/api/client.ts` or `src/api/types.ts`, verify the exact request/response schema, field names, enum literals, query vs multipart encoding, and `max_length` constraints in `backend/src/prometheus_observatory/schemas.py` and `api.py`. Ensure `parseJsonOrConflict` formats both string/object and FastAPI 422 array errors legibly.
- **Draft vs. committed state:** Keep editable search/filter drafts strictly separate from committed pagination queries, snapshot IDs, and saved session records.
- **Concurrency & cross-corpus safety:**
  - Cancel superseded async fetches with `AbortController` + monotonic request sequence checks.
  - Guard modal mutation callbacks (`onSuccess`, `onError`, `finally`) with `mountedRef` + `activeCorpusRef` so a mid-flight unmount or corpus switch never clears the new corpus's Evidence Basket or navigates away.
  - Block Escape, backdrop click, Close/Cancel, and basket mutation controls while a write mutation is pending.
  - Give sibling corpus-keyed modals distinct key prefixes (`import-${corpus.id}`, `investigation-${corpus.id}`, `thread-${corpus.id}`) and verify zero React duplicate-key warnings on stderr.
- **URL & History Privacy:** Never serialize raw archive search text into `window.location.search`; use opaque local `search_ref` tokens (`src/archiveSearchState.ts`). Keep `popstate` restoration symmetric across views, corpora, `idea_snapshot`, and source deep links.
- **Unicode highlighting:** Backend spans use Unicode codepoint offsets. Always convert codepoint indices to JavaScript UTF-16 code units before slicing strings so emoji/astral characters never corrupt highlights.

## Verification

Run local binaries directly inside `frontend/`:
```bash
./node_modules/.bin/vitest run src/components/<Target>.test.tsx
./node_modules/.bin/vitest run
./node_modules/.bin/tsc -b
./node_modules/.bin/eslint src
./node_modules/.bin/vite build
```
