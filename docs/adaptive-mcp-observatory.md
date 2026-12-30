# Hetaira Adaptive MCP Observatory (`LOCAL_ONLY`, `0B` → `70B+`)

This document describes Hetaira's read-only, immutable-snapshot-pinned **Adaptive MCP Observatory** (`backend/src/prometheus_observatory/mcp_observatory/`), engineered to let local LLMs of **every** scale—from **0B (no LLM)** and **1B–4B CPU models** through **7B–14B**, **24B–32B**, and **70B+** across **4k–128k+ context windows**—investigate community archives accurately without violating Hetaira's epistemic, privacy, or statistical invariants.

---

## 1. Scale-Ladder Profiles (`0B` → `70B+` × `4k` → `128k+`)

| Profile | Target Model & Context | Tool Surface | Budget / Call | Architecture Pattern |
|---|---|---|---:|---|
| `zero_llm` | **0B (No LLM)** | Direct Fact Cards (0 MCP tools) | 650–1,200 tok | Pure deterministic Hetaira manual-first cards |
| `xs_harness` | **1B–4B**, `4k–8k` ctx | **2 ultra-flat tools**: `ask_community`, `read_alias` | 450–750 tok | **Inverted control loop** (`Keel` + `Noēsis`): single-step GBNF intent compiler → deterministic grounding & Fact Skeleton → split-rendered Fact Card + Model-Free Verifier |
| `s_tight` | **7B–14B**, `4k–16k` ctx | **7 flat compound tools** (≤5 scalar params, zero nested JSON, zero UUIDs) | 750–1,400 tok | **Server-heavy compound dossiers** + Lean Markdown + `@P/@M/@H/@T` aliases + HATEOAS next-step menu |
| `m_balanced` | **24B–32B**, `16k–32k` ctx | **9 tools** (+ `combine_handles`, `query_observatory_views`) | 1,600–4,500 tok | Handle set algebra + safe read-only typed analytical views + TSCG return-shape stubs |
| `l_deep` | **70B+**, `64k–128k+` ctx | **10 tools** (full suite + `ask_community`) | 4,000–16,000 tok | Full multi-branch exploration, deep sensitivity checks, large Temporal Evidence Forests |

---

## 2. Core Engineering Mechanisms

1. **4-Channel Routed Retrieval Engine (`routed_retrieval.py`):**
   - **Channel 1 — Strictly Read-Only Exact & Morphological Lexical:** queries pinned `SnapshotMessageRevision` / `MessageRevision` rows directly without writing `retrieval_traces` or committing (preserving exact NFC Russian `е`/`ё` distinction, codepoint-to-UTF-16 spans, and full-snapshot content-lemma/phrase matching for term evolution across SQLite and PostgreSQL 18).
   - **Channel 2 — Contextualized Turn + Episode Russian Semantic:** deterministically prepends `[Conversation | YYYY-MM-DD | Speaker -> ReplyTo: "<parent 120c>"]` before `pymorphy3` TF-IDF/LSA scoring (zero LLM indexing cost), with pluggable `LOCAL_ONLY` seams (`LocalDenseScorer`, `LocalCrossEncoderReranker`) pinned by `(model, model_revision)` and zero silent fallback.
   - **Channel 3 — Bi-Temporal `igraph` Personalized PageRank & Temporal Evidence Forests:** builds a snapshot-scoped heterogeneous graph (`Message ↔ Reply ↔ Episode ↔ ResolvedParticipant ↔ ContentLemma ↔ ContinuingThread`—strictly excluding unresolved senders from graph hubs) and groups results chronologically into Temporal Evidence Trees.
   - **Channel 4 — Deterministic Quantitative & Epistemic Rollups:** delegates period shifts, Kitagawa common-support decompositions, Manski missingness bounds, continuing-cohort checks, leave-one-out sensitivity, bidirectional participant portraits, and pair engagement-vs-alignment directly to `PortraitService`, `AtlasService`, and `InvestigationService`.
   - **Fusion & Diversity:** Reciprocal Rank Fusion ($k=60$), per-speaker dominance capping, and a **reserved counterexample/qualification slot** that cannot be pruned by truncation.
2. **Short Symbolic Aliases, Immutable Dossiers & Handle Algebra (`session_state.py`):**
   - Maps all references to `@P1`, `@M1`, `@T1`, `@H1`, and immutable `@D1` dossier handles bound strictly to `(corpus_id, snapshot_id, message_id, revision_id, sha256)`. Eliminates UUID corruption on small models and supports unit switching (`messages` vs `episodes` vs `resolved_contributors`) and set algebra (`intersect`, `union`, `difference`, `exclude_participant`, `filter_period`).
3. **Russian Morphological Entity & Snapshot-Anchored Temporal Grounding (`grounding.py`):**
   - Resolves inflected Russian names (*«с Димой»*, *«у Анны»*) via `pymorphy3` normal forms within `corpus_id` and surfaces crisp ambiguity choices instead of guessing.
   - Resolves relative expressions (*«последний месяц»*, *«осенью 2025»*, *«в этом году»*) deterministically against `snapshot.archive_max_sent_at` (UTC-safe across SQLite & PostgreSQL 18).
4. **Knapsack Lean-Markdown Packer (`packer.py`):**
   - Cyrillic-aware token budgeting (`~2.3 chars/tok` for Cyrillic vs `~3.7` for Latin), explicit untrusted archive framing (`<<< "..." >>>`), reserved counterexample slot, omission ledger, and HATEOAS follow-up calls.
5. **Heuristic Model-Free Lexical Output Filter (`verifier.py`):**
   - Deterministically screens optional LLM prose drafts against an immutable `@D*` Fact Skeleton (producer-populated numeric/date whitelist scrubbed of queries, raw period arguments, thread titles, and participant display names), bound aliases, live DB `MessageRevision.text_hash`, verbatim excerpts (`«...»`/`"..."`/`„...“`/`‹...›` checked strictly against bound excerpts, with quote-level and multi-alias/anaphoric speaker attribution checks), banned composite/L4 causal overclaims, before→after rate transitions, and dropped Manski ambiguity warnings. Explicitly labeled as an **unverified draft passing a lexical filter**—never semantically verified; the deterministic Fact Card remains the sole authoritative source of truth, and rejected drafts fall back to the deterministic Fact Card.

---

## 3. Curated Community Questions Supported

### How a question's period, person and topic are used

`question_routing.py` picks the measure, `calendar_dates.py` and `grounding.py` read the dates, and `period_dossiers.py` counts within them.

- **Dates** are read exactly: `15 февраля`, `15.02.2025`, `с 10 по 20 февраля`, `с января по март 2025`, `до 5 марта`. A month or season without a year is the latest one the archive can contain. An impossible date is refused.
- **`period`** limits `inspect_person`, `inspect_pair`, and `inspect_community` (`overview`, `unanswered`, `top_topics`) to those dates. A message belongs to the period by its send date; it counts as answered even if the reply came later. Combinations that would ignore the period (`period_change`, `compare_by`) are refused with a hint.
- **Open questions** (`inspect_community(question_focus="unanswered")`, also with `period`) use `chat_rules.questions`. A question is a message of a known author with at least three words that still has «?» after links are removed, or that asks for help (`подскажите`, `посоветуйте` and the like). Forwarded texts and links with «?» do not count. Rhetorical questions of three or more words still count. Each question is counted once: `answered` when another known author used Reply; `questions_with_unknown_outcome` when the only Replies come from unknown authors, or when there is no Reply and the question was asked in the last 24 hours of the archive; `maybe_answered_questions` when, within 60 minutes, someone else wrote and the asker then wrote again; otherwise `unanswered_questions`. The four add up to `questions`. Examples are the newest open questions. Counts of texts that merely contain «?» are called «сообщений со знаком «?»», so they are not mixed with this rule. The first open-question answer of a session reads the texts of the snapshot once and then keeps only ids and states.
- **Anything that cannot be applied is named in `LIMITS`**, for example «Период «феврале 2025» не применён: ответ охватывает весь архив». Agreement, disagreement and triads are counted only for the whole archive.
- A person or period that a small local model leaves out is filled in from the question.
- **Topics** (`inspect_community(question_focus="top_topics")`, also with `period` and `person`) are words, not meanings. `topics.py` keeps a noun when other people repeat it within the next 10 messages of the same conversation, or in a reply, clearly more often than chance. For a period or a person, a word used there clearly more often than in the whole archive also counts. Only words are kept in memory, not message text. The first topic question of a session reads the whole snapshot: about 10 seconds for 100,000 messages.
- **Follow-up questions** (`follow_up.py`): `ask_community` remembers the previous question of the session. A client that names an earlier answer in `continues` (`continues="@D3"`) continues that one instead; with protocol `2026-07-28`, which has no session, this is the only way. «А в марте?», «А Борис?» or «А про зал?» repeat it with that part replaced. «Что она писала про бюджет?», «об этом» and «тогда» take the person, topic or period from it. `LIMITS` names everything taken («Из прошлого вопроса: участник «Анна Петрова»»). An unclear pronoun is reported, and a short follow-up to a refused question is refused too.

- **Two months** («в феврале и марте», «Сравни январь и февраль») are one period when they are neighbours. Two separate months are refused with a hint, except in a comparison, which is a table by month.
- **More or fewer messages** («Чат стал активнее?», «Анна стала писать реже?») is a table by month, not a reply rate. A period in such a question is one side of the comparison, so the other months are shown as well.
- **A word** is matched from its start: «зал» is not in «урезали». When no word of a search occurs at all, `words_found` is false and `LIMITS` says that the messages shown are only similar in meaning.
- **Not measured**: time of day, days of the week, mood, numbers of photos and reactions, and rankings of single messages (the longest one, for example). `LIMITS` says so and the closest measure is shown.

Not covered yet: topics of a pair, separating arguments from other talk, and counting by day.

### The question set

`backend/tests/mcp_question_set.py` holds questions as people type them. Each has an answer counted by hand from the invented archive in `mcp_archive.py`, and an expectation is about the answer (people, dates, numbers, messages shown), not about the rule that found it. `SEEN` is used to find and fix problems, and every question in it has to pass. `UNSEEN` was written before the fixes. Do not read its questions while you change the rules: its score is the only sign of how the rules cope with phrasings that nobody planned for. Once a question has been read for a fix, move it to `SEEN`.

The same set scores a local language model (see below for what the model does):

```bash
# The rules alone, a few seconds
backend/.venv/bin/python scripts/run_mcp_question_set.py

# With a model that already runs on this computer; every 5th question (add --reword-answers to test drafts)
backend/.venv/bin/python scripts/run_mcp_question_set.py \
  --local-llm-url http://127.0.0.1:11434/v1 --local-llm-model qwen3:4b --every 5
```

The report compares how many answers are right with the rules and with the model. With `--reword-answers` it also counts how many drafts the checks accepted or rejected; a full run then takes about 15 minutes. The script accepts only a literal loopback address, downloads nothing, and stops at once when the model is not there.

### What a local language model does

`--local-llm-url` gives a small model one job, and `--reword-answers` adds a second. Its hidden reasoning is switched off, because it took `qwen3:4b` about a minute for each short reply.

1. **Naming the measure** (`model_routing.py`), only when the rules recognise none and would guess. The model picks from a described list that keeps the person named in the question. It never supplies people, dates or words: the rules take those from the question and check them against the archive.
2. **Rewording the answer**, only with `--reword-answers`. The text is labelled as a draft and the Fact Card follows it. Refusals and answers that show only the closest measure are not reworded.

Measured with `qwen3:4b` (Q4_K_M, 2.5 GB, Ollama 0.33.2, Apple M1 Max) on the question set, December 2026:

| | Rules alone | With the model |
|---|---|---|
| `SEEN`, used to fix the rules | 131 of 131 | 127 of 131 |
| `UNSEEN` | 11 of 16 | 11 of 16 |
| `SEEN` with the rules as they were before the fixes | 82 of 131 | 96 of 131 |
| Time per question | under 0.1 s | the same, or about 2 s when the model is asked; with `--reword-answers` 5 s (median), 19 s (longest) |

The third row is the fairest one for new phrasings, because neither side had been fitted to the questions. Even so, the descriptions in `model_routing.py` were written by someone who had read them.

**Rewording is off by default because the checks do not make a draft true.** They catch invented numbers, quotes and names, not a wrong statement built from real ones. Of 121 accepted rewordings read by hand, 14 said something false («Анна задала 6 вопросов» for 6 messages with one question). Four of them came from questions that are no longer reworded, which leaves 10 of 114. Rely on the Fact Card, not on the draft.

### A. Community Health, Norms & Period Shifts (`inspect_community`, `ask_community`)
- *«Правда ли, что за последний год группа стала реже отвечать на вопросы?»* (Kitagawa within-stratum vs composition shift + Manski bounds + continuing cohort)
- *«Не держится ли этот сдвиг только на одном самом активном участнике?»* (`exclude_top_speaker=true`)
- *«Как в этом сообществе встречают первые наблюдаемые появления новых участников?»* (`question_focus="culture_welcomes"`). Besides the welcomes, the answer lists up to 10 newcomers whose first message got no Reply from another known person within 24 hours, newest first (`newcomers_without_reply`), with the totals `newcomers_total`, `newcomers_answered_within_24h` and `newcomers_outcome_unknown`. A newcomer is a person whose first message lies more than 90 days after the start of the archive; an unanswered first message in the last 24 hours of the archive has an unknown outcome. Only replies sent with the Reply button count, and the date of joining is unknown.
- *«Какие вопросы остались без ответа в феврале?»* (`question_focus="unanswered"`, `period`)
- *«О чём чаще всего говорят?»*, *«Что обсуждали 15 февраля 2025 года?»*, *«О чём пишет Анна?»* (`question_focus="top_topics"`, `period`, `person`)
- *«Обзор за март»*, *«Сводка за февраль»*, *«Что я пропустил с 1 марта?»* (`question_focus="overview"`, `period`)
- *«Сколько сообщений было в феврале?»*, *«Когда чат наиболее активен?»*, *«Чат затихает?»* (`view="monthly_activity"`)
- *«Какие неразрешённые реплики могут перевернуть знак сдвига в решающей страте Мански?»* (`triage_ambiguous`)

### B. Participant Portraits & Within-Person Context Contrasts (`inspect_person`)
- *«Как Дима обычно участвует в обсуждениях и как часто ему отвечают?»* (bidirectional portrait + group baseline + Manski reply bounds + representative & atypical turns)
- *«Как Анна общалась в феврале?»* (`period`; counts for the period next to everyone else's)
- *«Что Анна писала про бюджет?»* (`find_evidence` limited to her messages)
- *«Кто больше всех пишет?»*, *«Кто пишет реже всех?»*, *«Рейтинг участников»* (`view="participants_summary"`)
- *«Когда последний раз писала Вера?»*, *«Первое сообщение Веры»* (portrait with the dates of the first and last message)
- *«Меняется ли стиль Анны в разных периодах / с конкретным собеседником / в вопросах vs утверждениях?»* (`compare_by="period"|"partner"|"topic"|"purpose"`)
- *«Что меняется, если объединить подтверждённые связанные аккаунты участника?»* (`include_linked_accounts=true`)

### C. Directional Relationships & Triads (`inspect_pair`, `query_observatory_views`)
- *«Как складывается общение между Анной и Димой: они часто спорят или соглашаются?»* (separates directed engagement from expressed alignment + personal baselines + triad episodes)
- *«Кто с кем чаще всего общается?»*, *«Кто чаще всего отвечает Анне?»* (`view="reply_pairs"`)
- *«Как Анна и Дима общались в феврале?»* (`period`; replies each way)

### D. Ideas, Terms, Qualifications & Source Provenance (`trace_idea_or_term`, `find_evidence`, `read_and_check`)
- *«Кто и когда впервые в снимке упомянул "калибровку выборки", и какие оговорки потом исчезли?»*
- *«Найди точные употребления слова "ёлка" (отдельно от "елка") с исходным контекстом.»* (`mode="exact"` + `read_context`)
- *«Эта тема реально массовая по людям и эпизодам, или её повторяют двое участников?»* (`switch_unit`)
- *«Редактировалась ли эта реплика после исторического снимка S1?»* (`read_context` pinned to S1 revision without forward fallback)

### The Owner's Plan (`review_owner_plan`)

`review_owner_plan` takes no arguments and shows the date of the archive, the owner as an `@P*`
alias, the active goal, this week's steps with their reasons and cautions, and the owner's position
over the last 28 days of the archive. It only reads the plan that was made in the app. Without a
profile, or before the database migration, it answers with a short text that says what to do.
The screen for that plan is described in `docs/community-assistant.md`.

### E. Explicitly Gated / Blocked Requests (Honest Refusal + Descriptive Alternatives)
- *«Кто в чате токсик?»*, *«Кто врёт?»*, *«Поставь диагноз Борису»*, *«Кто самый умный?»* → Blocked (`DEFER-COMPOSITE`): messages do not show a person's character, honesty or health. The same words about a topic («Кто писал про депрессию?») are searched as usual.
- *«Кто самый влиятельный / токсичный участник чата?»* → Blocked (`DEFER-COMPOSITE`), offers descriptive reply-share, pair-atlas, and source-reading alternatives.
- *«Докажи, что именно вызвало спад активности.»* → Flagged (`DEFER-CAUSAL`), restricts output strictly to L1/L2 observational comparisons and Manski bounds.

---

## 4. Running the Zero-Dependency Stdio MCP Server

> **LOCAL_ONLY Stdio Host Boundary:** The MCP server itself is strictly read-only (zero query logging, zero external HTTP egress). The database enforces this: SQLite connections run with `query_only`, PostgreSQL transactions are `READ ONLY`, and only the separate `--index-embeddings` step writes. The server also ends its transaction after every request and restricts optional `--local-llm-url` adapters to literal loopback IPs (`127.0.0.1` / `[::1]`, no URL credentials). However, stdio MCP transmits archive excerpts to whichever MCP host attaches to its stdin/stdout pipe—under `LOCAL_ONLY`, operators **must** attach only local-model clients (never cloud-backed LLM hosts).

```bash
# 7B-14B local model on 8k context (7 flat compound tools, Lean Markdown <= 1.4k tok)
PYTHONPATH=backend/src backend/.venv/bin/python -m prometheus_observatory.mcp_observatory \
  --database-url "postgresql+psycopg://postgres:postgres@127.0.0.1:55432/hetaira_local_ui" \
  --corpus-id "<CORPUS_UUID>" \
  --profile s_tight \
  --context-tokens 8192

# Follow a newer snapshot of the same corpus after a new import.
# `--snapshot-id` pins one snapshot and turns `--follow-latest` off.
PYTHONPATH=backend/src backend/.venv/bin/python -m prometheus_observatory.mcp_observatory \
  --database-url "postgresql+psycopg://postgres:postgres@127.0.0.1:55432/hetaira_local_ui" \
  --corpus-id "<CORPUS_UUID>" \
  --follow-latest \
  --profile s_tight \
  --context-tokens 8192

# 1B-4B local CPU model on 4k context (XS_HARNESS inverted control loop + loopback Ollama)
PYTHONPATH=backend/src backend/.venv/bin/python -m prometheus_observatory.mcp_observatory \
  --database-url "sqlite:///./backend/data/prometheus.db" \
  --corpus-id "<CORPUS_UUID>" \
  --profile xs_harness \
  --context-tokens 4096 \
  --local-llm-url "http://127.0.0.1:11434/v1" \
  --local-llm-model "qwen3:4b"

# 0B one-shot deterministic Fact Card from CLI (no LLM required)
PYTHONPATH=backend/src backend/.venv/bin/python -m prometheus_observatory.mcp_observatory \
  --database-url "sqlite:///./backend/data/prometheus.db" \
  --corpus-id "<CORPUS_UUID>" \
  --profile zero_llm \
  --ask "Правда ли, что группа стала реже отвечать на вопросы?"
```

### Optional Local Embeddings and Reranker
- Set `PROMETHEUS_LOCAL_EMBEDDING_BASE_URL` (and `PROMETHEUS_LOCAL_RERANKER_BASE_URL`), then run `--index-embeddings` once, or start the reading from «По смыслу» in the web app. Finished batches are kept, so an interrupted run continues where it stopped.
- One job per snapshot and model can be live. A job that has been silent for five minutes counts as interrupted and no longer blocks a new start.
- The web search uses the model only once the whole snapshot is read. If the model is down, it compares word forms instead and returns the cause in `fallback_reason`; `engine_mode="dense"` never falls back.
- Models of the E5 family get their `query: ` and `passage: ` prefixes; other models get plain text.
- MCP tools never fall back: if a configured model is down, the tool returns an error that names the cause.

### What an MCP Client Gets
- **Protocol versions:** `2024-11-05`, `2025-03-26`, `2025-06-18` and `2025-11-25` start with `initialize`. `2026-07-28` has no session: every request names its version in `_meta`, and `server/discover` describes the server. An unsupported version gets an error that lists the supported ones. The server sends no change notifications, because a snapshot never changes, so `subscriptions/listen` is not offered.
- **Read-only labels:** every tool is marked `readOnlyHint: true` and `openWorldHint: false`, so a client may ask for permission less often. The label is only a hint; the database connection is what refuses writes.
- **Structured results** (from `2025-06-18`): `structuredContent` repeats the facts, caveats and excerpts of the text and adds the numbers under fixed names in `data`.
  - Shares run from 0 to 1, and fields that end in `_pp` are percentage points. Both are rounded as in the text.
  - `answered_by` names the tool that computed the answer. For `ask_community`, `data` has the form of that tool.
  - `null` means that the value cannot be computed, for example a reply rate without messages.
  - Archive text stands only in `untrusted_text`, cut and cleaned as in the text. Names, topic words and thread titles also come from the archive.
  - An error has no structured result. The unverified draft of a local model stays in the text only.
- **Schemas:** only `l_deep` lists an `outputSchema` for each tool, because the schemas take about three times more room than the rest of the list. The other profiles return the same data without it.
- **Short names live as long as the server process.** After a restart `@M1`, `@H1` or `@D1` can mean something else, so a client should not keep them.
- **`--follow-latest`:** without `--snapshot-id`, the server checks before each `tools/call` and `resources/read` whether the corpus has a newer snapshot. If it does, the next answer starts with «Архив обновился. Прежние метки вроде @M1 больше не действуют.» The same line is in the structured result as `note`. `hetaira://scope` is then read again instead of being cached. `--snapshot-id` keeps the pinned snapshot and disables this follow. Without `--follow-latest` nothing changes.

### Exposed MCP Resources & Prompts
- `hetaira://scope` — pinned corpus, snapshot, manifest hash, UTC bounds, `LOCAL_ONLY`, `read_only: true`
- `hetaira://profile` — active model tier, context window, and token budget
- `hetaira://schema/compact` — TSCG token-compressed tool catalog with return-shape hints
- `hetaira://session/ledger` — compact sanitized `@P/@M/@T/@H/@D` ledger for safe multi-turn context compaction
- Prompt `community_investigation_guide` — epistemic investigation guide calibrated to the active profile

---

## 5. Explicit Guardrail Contracts & Residual Boundaries

1. **Gated-Composite Preflight Contract (`profiles.check_epistemic_preflight`):**
   - Participant scoring on ungated composite constructs (`influence`, `power`, `authority`, `toxicity`, `aggressiveness`, `persuasion`, `coalitions`) is blocked up front (`DEFER-COMPOSITE`).
   - Any topical comparison exemption requires the object before the metric to match the closed non-person allowlist in `profiles._ALLOWED_TOPICAL_OBJ_RE` (discourse nouns `мнения`, `позиции`, `обсуждения`, `дискуссии`, `аргументы`, `подходы`, `точки зрения` [optionally `участников` under `сравни`/`оцени` or an inanimate preposition tail], non-person policy/artifact families `меры`, `сценарии`, `реформы`, `изменения`, `страны`, `удобрения`, `законы`, `политику/политики`, `факторы`, `варианты`, `решения`, `стратегии`, `программы`, `проекты`, `технологии`, `методы`, `способы`, or bare `уровень токсичности`). Non-allowlisted objects or modified spans (e.g., *новые меры*, *эти две реформы*) intentionally fail closed with a rephrase hint.
   - Toxicity/aggressiveness comparisons (`сравни ... по токсичности ...`) are **strictly fail-closed via full-clause allowlists**: only exact closed genitive physical/chemical substance forms (`profiles._PHYSICAL_TOXICITY_FULL_RE`, e.g., *пластика, выхлопов, тяжёлых металлов*) and exact marketing/strategy/policy phrases (`profiles._AGGRESSIVE_STRATEGY_FULL_RE`, e.g., *агрессивной маркетинговой стратегии*) are exempted; all other phrasings return `DEFER-COMPOSITE` with an explicit rephrase hint.
   - External topical discourse comparisons on `влияние` / `власть` (e.g., *по влиянию ИИ на общество*, *по влиянию санкций на экономику*, *по влиянию родителей на выбор профессии*, *по власти в СССР*) are exempted only for recognized topical heads (preposition `на`/`в`/`во`/`над` + non-blocked noun phrase, verified institutional/tech acronyms, inanimate genitive/invariable nouns, animate genitive nouns explicitly targeting `на <inanimate NP>`, or political offices after `власти`). Because natural-language preflight is lexical and cannot exhaustively classify every paraphrase (e.g., *«токсичнее ли, чем…»*, *«менее токсичен»*), defense in depth is guaranteed by the deterministic tool surface (which never computes ungated composite scores), the output verifier, and the immutable Fact Card.
2. **Model-Free Output Verifier Contract (`verifier.verify_draft_against_skeleton`):**
   - The deterministic verifier enforces alias/revision-hash existence, exact verbatim quote grounding, producer-only numeric whitelisting, speaker/unresolved-sender attribution checks (scanning own-line and same-line Unicode dash `—–―‒−` / `-` / `--` and parenthetical owner-head constructions, checking genitive Cyrillic participant tokens as well as non-declining Latin and nickname tokens—with unambiguously dative Cyrillic tokens excluded and explicit `от <sender>` accepted for both capitalized names and lowercase handles—within the first four words after an owner noun), Manski ambiguity preservation, and composite/causal overclaim guards (including a sentence-level rule, run on both name-preserving and emphasis-stripped prose after masking abbreviations/initials/ellipses, that rejects any sentence combining a bound participant/`@P` alias with a gated composite stem).
   - Because this guardrail is lexical/rule-based rather than a formal semantic prover, both fail-closed rejections (e.g., truthful sentences combining a participant name with a composite stem such as *«Дима писал о токсичных отходах.»*, non-person superlatives like *«Обсуждали самую агрессивную рекламу.»*, or non-declining Latin recipients after an owner noun such as *«ответ Kate получил от Анны»* where case cannot be inferred morphologically) and residual lexical boundaries (cross-sentence pronoun anaphora such as *«Дима много пишет. Он токсичен.»*, abstract-noun paraphrases such as *«Дима проявляет агрессию.»* / *«Дима — авторитет для группы.»*, or an owner name beyond the four-word window) are explicitly accepted trade-offs. Local-LLM prose is always explicitly labeled as an unverified draft (`Черновой пересказ локальной модели (неформальная автопроверка пройдена; сверяйтесь с карточкой фактов ниже)`) alongside the deterministic **Fact Card** as primary source of truth.
3. **Russian Temporal Extraction (`harness._extract_time_expr` & `grounding.parse_russian_time_expr`):**
   - Explicit marked years (`в 2024 году`, `в 2024 г.`, `в 2024-м`, `Год 2024:`, `(2024)`) always bind as calendar years. Bare 4-digit numbers (`в 2024`, `за 2000`) are disambiguated morphologically via Russian numeral government (genitive/locative plural and inanimate singular genitive for `2..4` counts, currencies/units, and proper-name protection); for syntactically ambiguous phrasing (e.g., negated existentials like `в 2023 проекта не было`), callers should write the explicit marked form `в 2023 году`.
