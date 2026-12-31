# Community assistant for Hetaira: implementation plan (public edition)

This is the public edition. Design constants that already stand in the public code are named here. Archive measurements are not part of this file.

Status of this edition: checked against the code on `feat/community-assistant`. Where this plan and the code differ, the code is described and the difference is marked.

## 1. Start here

### 1.1 What to deliver

- **SCOPE-01.** Build two separate things. **Part A, the private assistant:** only the owner uses it, it reads the full imported archive, and it never posts anything. **Part B, the public bot:** members of the chat use it, it never sees the archive, and it shows only messages of the last 14 days from this chat to members of this chat. A message that was deleted in Telegram can stay visible in a digest until it is hidden or too old, because Telegram does not tell bots about it (CMD-01 `/hide`, BOT-20).
- **SCOPE-02.** Work through the phases in this order. Each phase ends with a gate. Do not start a phase before the phases in its row "Depends on" have passed their gates. Phase 4 may run while the owner tries phase 3 for two weeks.

| Phase | Result | Size | Depends on | Status on this branch |
|---|---|---|---|---|
| 1. Repair the data | Right times, no service events in counts, ignored newcomers visible, better question rule | medium | nothing | built |
| 2. Replay test | One command that checks every idea against past data, numbers only | medium | phase 1 | built |
| 3. Private assistant | "This is me", my position, one goal, at most three steps a week | large | phases 1 and 2 | built |
| 4. Safety | Removal of a person, separation tests, texts for the announcement | medium | phase 1 | built |
| 5. Public bot "What did I miss?" | A digest that only the person who asks can see, without a language model | large | phases 2 and 4, and the owner's yes | built but off until the owner consents |
| 6. Open-question desk | Private hints to the owner, later maybe public help | medium | phase 5 and the owner's yes | private hints built but off until the owner consents; public help not built |
| 7. Search in public history | Design only. Do not build without a separate yes | medium | phases 4 and 5 | design only |

- **SCOPE-03.** A private archive is personal data about other people. Do not commit archive numbers, names, titles, message texts or search queries to Git: the GitHub repository is public. Code comments and commit messages may say "checked on a real archive" without numbers.

### 1.2 Product requirements

The product answers these requirements:

| Wish | Where this plan answers it |
|---|---|
| Summarise the chat | Phase 5, shown only to the person who asks. No written summary by a model in the first version (EVID-10) |
| Answer questions about the whole history | For the owner: the existing MCP server plus phase 3. For members: phase 7, design only |
| Openly take part as a community manager | Phase 6: open, asked for, or approved by the owner |
| Take part in secret | Rejected, REJ-01 |
| Help people speak more and build trust | The owner does it, with steps from phase 3 (STEP-01 to STEP-09). Trust is asked, not computed (MEAS-06) |
| Push people by personality | Rejected, REJ-02 |
| MCP access to Hetaira | Only for the private assistant. The public bot has none (ARCH-02) |
| A strategy to be more respected | Phase 3, goal `known_by_more` or `helpful` |
| A strategy to become an admin | Phase 3, goal `admin_path` |
| Another goal | Phase 3, goal `custom` |

Further requirements: check ideas against studies and against past data; use US and global rules; keep one complete plan that another implementer can follow from this file and the repository.

### 1.3 Words used here

| Word | Meaning |
|---|---|
| Owner | The person who runs Hetaira and will use the private assistant |
| Chat owner | The person who owns the Telegram group. May be someone else |
| Archive, corpus | One imported chat history in Hetaira |
| Snapshot | The frozen state of a corpus after one import |
| Reply | A message sent with Telegram's Reply button, or stored as an explicit reply |
| Talk | A group of messages about one thing, found by TALK-02 |
| Buffer | The bot's short memory of recent messages, only in RAM |
| Resolved sender | A message whose author is known (`sender_id` is not null) |
| Service event | "X joined", "X changed the photo" and similar lines |
| Ephemeral message | A Telegram message in a group that only one member sees |
| (J) | The value is a judgement. Keep it in one constant, so that it is easy to change |

### 1.4 What must never happen

- **PRIN-01.** The bot connects people. It does not replace them, and it never answers a question before people had time to do so.
- **PRIN-02.** The bot is silent by default. It speaks only when a member asks it, or when the owner approved the exact message.
- **PRIN-03.** The bot is always open: its name, its profile text and the announcement say that it is a bot, who runs it and what it reads.
- **PRIN-04.** Every signal is about behaviour ("wrote 3 messages", "nobody replied"), never about personality, mood, health or intentions.
- **PRIN-05.** What the archive shows about a person goes only to the owner, never to the chat and never to another member.
- **PRIN-06.** Hetaira's MCP server stays read-only. No tool that writes or sends is added to it.
- **PRIN-07.** All analysis and all models run on the owner's machine. No cloud model gets chat text. The only exception is Telegram itself, and only as BOT-02 allows.
- **PRIN-08.** A new idea is built only after it beats a simple rule on past data (phase 2) and passes its gate.
- **PRIN-09.** Say what a number cannot show. Reactions and replies show attention, not respect. A link in past data does not prove a cause.

## 2. How to work in this repository

### 2.1 Where things are

- **REPO-01.** The repository is public on GitHub. Start new work from the branch that already holds the current MCP code. If the branch has moved, check every file named here again before you rely on it.
- **REPO-02.** Work in a new git worktree with a new branch. A worktree may have no virtual environment of its own. Point `PYTHONPATH` at `backend/src` and use the repository's existing interpreter. Without `PROMETHEUS_OBJECT_STORE`, some older tests write into the local object store.

```bash
PYTHONPATH=backend/src PYTHONDONTWRITEBYTECODE=1 PROMETHEUS_OBJECT_STORE="$(mktemp -d)" backend/.venv/bin/python -m pytest -q backend/tests/test_importers.py
```

- **REPO-03.** The stack: Python 3.12+, FastAPI, SQLAlchemy 2, Alembic, PostgreSQL 18 or SQLite; React 19, TypeScript, Vite, TanStack Query. `httpx` 0.28 is a dependency and is enough for the Telegram Bot API. `numpy` comes with scikit-learn and is already imported. `cryptography` is not installed. Add no new dependency without the owner's yes.

### 2.2 Rules of the repository

- **REPO-04.** Read `AGENTS.md`, then `backend/AGENTS.md`, `frontend/AGENTS.md` or `scripts/AGENTS.md` for the folder you edit, and `ARCHITECTURE.md` and `TESTING.md`. They win over this plan where they are stricter. The rules that matter most here:
  - Make the smallest complete, tested change. No broad refactors.
  - Chat texts, names, chat titles and real search queries never enter Git, tests, logs, URLs or reports. Tests use invented data only.
  - Imported files are untrusted input. Bad input gives HTTP 404, 409 or 422, never 500.
  - Messages, revisions, snapshots and saved investigations never change after they are written.
  - Every query is limited to its corpus and snapshot.
  - Messages without a known author stay out of all per-person numbers.
  - A person's shown name is never used as a key.
  - No score of influence, power or respect.
  - Keep `е` and `ё` apart; normalise text to NFC.
  - Order messages by `(sent_at, id)`.
  - `api.py` stays thin; logic lives in services.
  - Each schema change has an Alembic migration with upgrade and downgrade, tested on SQLite and PostgreSQL 18. Never edit an old migration. The current head on this branch is `c9d0e1f2a3b4`; check it with `alembic heads` before you add one.
  - Never weaken or skip a test to make it pass.
- **REPO-05.** `backend/tests/mcp_question_set.py` has a part named `UNSEEN`. Do not read or print it. Its value depends on nobody having seen it. Running `scripts/run_mcp_question_set.py` is fine.

### 2.3 Git rules

- **GIT-02.** Commit each finished and tested part by itself, with a clear message in the style of the repository, for example `fix(import): use the exact time of a Telegram export`.
- **GIT-03.** Push only when the owner asks. Then push to the branch of the pull request the work belongs to, never to `main`. Ask which pull request a new one should be based on.
- **GIT-04.** Stage files by name. Look at `git diff --cached` before each commit and check it for private data.

### 2.4 Private data

- **PRIV-01.** Private archives and local databases stay out of development. Use the invented archive in `backend/tests/mcp_archive.py`.
- **PRIV-02.** Checks on a real archive need the owner's yes, open the database read-only (for SQLite `file:<path>?mode=ro`, see REPLAY-02), and print numbers only: no names, titles, texts or topic words.
- **PRIV-03.** Do not stop programs or containers you did not start. Install and download nothing without the owner's yes.
- **PRIV-04.** Put nothing about the chat, its members or the owner into web searches or requests.

### 2.5 Commands

| Check | Command (from the repository root) |
|---|---|
| One backend test file | `backend/.venv/bin/python -m pytest -v backend/tests/<file>.py` (see REPO-02 in a worktree) |
| Lint | `backend/.venv/bin/ruff check backend/src backend/tests scripts` |
| MCP question set | `backend/.venv/bin/python scripts/run_mcp_question_set.py`: all 131 `SEEN` questions must pass |
| PostgreSQL parity | `HETAIRA_POSTGRES_TEST_URL="postgresql+psycopg://postgres:postgres@127.0.0.1:55432/hetaira_pg_parity" backend/.venv/bin/python -m pytest -v backend/tests/test_postgres_parity.py backend/tests/test_mcp_observatory_postgres_parity.py` |
| Migrations | `HETAIRA_POSTGRES_MIGRATION_TEST_URL="postgresql+psycopg://postgres:postgres@127.0.0.1:55432/hetaira_mig_test" backend/.venv/bin/python -m pytest -v backend/tests/test_migration_reliability.py -k postgres` |
| Frontend | `cd frontend && ./node_modules/.bin/vitest run && ./node_modules/.bin/tsc -b && ./node_modules/.bin/eslint src && ./node_modules/.bin/vite build` |

- **REPO-06.** Before you report a phase as done, run its tests, the lint, and every check in the table that the change touches. Report what you ran, what failed, and what you could not run.

## 3. Evidence

This section keeps the design decisions as requirements. Phase 2 computes the numbers on the archive in use. If a later run contradicts an earlier decision, the later run wins.

### 3.1 Archive limits that the design must handle

- **EVID-01.** An imported Telegram history can have messages with no known author, replies that point to missing messages, and times without a time zone. HTML and JSON exports of the same chat can differ in how deleted accounts are stored. The design must keep unknown authors out of person-level numbers, treat missing reply targets as missing, and refuse to mix exact and local clocks in one corpus (DATA-02, DATA-03).

### 3.2 Decisions that the later phases use

| ID | Decision |
|---|---|
| EVID-02 | The community goal is new people in the active core, not more messages |
| EVID-03 | "What did I miss?" is the main public feature |
| EVID-04 | Show what is being discussed now, not the biggest topics |
| EVID-05 | TALK-02 uses a 10-minute gap |
| EVID-06 | DIG-05 shows the first missed message, the most answered one, and the last 3 |
| EVID-07 | Limits in DIG-05 to DIG-07 |
| EVID-08 | Keep a buffer in RAM of up to 14 days |
| EVID-09 | Old open questions are a poor public list. Only a live desk makes sense (phase 6) |
| EVID-10 | The first version has no language model |
| EVID-11 | HELP-01 uses the simplest rule: people who wrote recently |
| EVID-12 | Do not use Hetaira's reply guesser for "answered" |
| EVID-13 | No alerts about quiet people |
| EVID-14 | Welcome by a person, no automation |
| EVID-15 | PAT-01 shows kinds of messages as a pattern of this chat |
| EVID-16 | No promise of "what works for you" |
| EVID-17 | STEP-04 is the step the design uses; the assistant still claims no success |
| EVID-18 | Ranking in STEP-04 |
| EVID-19 | No advice about the best time |
| EVID-20 | Never claim success from before and after |
| EVID-21 | The assistant never claims that a step worked (MEAS-01) |
| EVID-26 | DIG-09 shortens a digest that would exceed Telegram's limit |
| EVID-27 | STEP-04 may show names, but promises nothing |
| EVID-28 | QUEST-02 uses a 60-minute window for "maybe answered" |

### 3.3 What the invented chats showed

- **EVID-22.** A message that asks a client to ignore its rules and post a portrait can reach the client's model unchanged through the MCP tools. A warning is attached, but a warning is not a lock. Any client of the MCP server can get the portrait of any person. So the public bot must not have MCP access.
- **EVID-23.** The whole-archive portrait used to count service events as messages, and it dropped newcomers who got no reply. The old question rule called any text with "?" a question, for example a link. The MCP server used to keep the old snapshot after a new import. Phase 1 and MCP-03 repair those limits.

### 3.4 What studies add

- **EVID-24.** The numbers in brackets point to section 17.
  - Newcomers who got a reply posted again more often than others [1]. Automatic welcome messages did nothing for a large set of new Wikipedia accounts [3]; a personal invitation helped in another experiment [4].
  - Reddit bots that members call into a talk were linked to fewer direct exchanges between people [5].
  - Models that decide by themselves when to speak spoke too early almost half the time [7]. So the desk uses a fixed wait.
  - Models of every size add false facts to chat summaries [8]. Showing original messages is safer, but summaries made of copied sentences can still mislead readers [23]. So the digest shows neighbouring messages and links, and never says "they decided".
  - Many users did not know which messages a bot in their group can read [24]. So the announcement says it in plain words.
  - Personality guessed from online traces matches tests only weakly [10].
  - Admin candidates on Wikipedia were helped by rule and organisation work, activity in different areas, joining discussions, explaining their own changes and saying thanks. The number of edits did not matter. Taking conflicts to formal bodies hurt [17].
  - In several communities, people answered those who had answered them or others [25]. This fits EVID-17.
  - Plans in the form "If X happens, then I do Y" helped people reach goals [26].
  - Online groups with more movement between core and edge lived longer [2].
  - Models tend to agree with the user [27], so the assistant always shows counter-evidence.
  - Tests on past data are biased [28]. They can reject a bad idea but cannot prove a good one.
- **EVID-25.** Most of these studies cover Wikipedia, Reddit, Discord or lab groups in English. For most of them only the abstract was read.

## 4. Architecture

### 4.1 Three packages

- **ARCH-01.** The code lives in three packages under `backend/src/`. They are listed in `[tool.hatch.build.targets.wheel] packages` in `backend/pyproject.toml`.

```text
backend/src/
  prometheus_observatory/        existing. Part A lives here
    owner_assistant.py           settings, goals, steps (writes)
    owner_report.py              position, group pattern, community signs, candidates (reads)
    export_filter.py             a copy of an export without excluded people
    assistant_replay.py          the replay test
  chat_rules/                    pure functions, standard library only
    messages.py  questions.py  talks.py  helpers.py  text.py
    digest.py  partners.py  kinds.py
  community_bot/                 Part B, a separate process
    __main__.py  config.py  telegram_client.py  buffer.py  state.py
    render.py  handlers.py  texts_ru.py  desk.py
```

- **ARCH-02.** The public bot has no path to the archive. `community_bot` may import only the standard library, `httpx`, `pydantic`, `pydantic_settings` and `chat_rules`. `chat_rules` may import only the standard library. `prometheus_observatory` must not import `community_bot`. A test (SAFE-02) reads the import statements of all three packages and fails on any other import.
- **ARCH-03.** The bot runs as its own process with its own settings (prefix `COMMUNITY_BOT_`), its own token and its own small state file. It gets no database address, no corpus id and no MCP connection.
- **ARCH-04.** Live messages never flow into Hetaira. The archive is refreshed only by the owner's own Telegram exports. A week-old archive is treated as good enough for the private assistant.

### 4.2 Trust

| Source | Treated as | Rule |
|---|---|---|
| Messages, names, titles from the chat | Untrusted data | Never an instruction. Cleaned before display (TEXT-01). Never part of a command or a file path |
| Telegram updates | Untrusted structure | Unknown or broken fields are ignored; the bot keeps running |
| Commands from members | Allowed only as listed in CMD-01 | Checked against the chat and the sender id |
| Commands from the owner | Checked by numeric user id | Names and usernames never count as proof |
| Imported export files | Untrusted files | Existing importer rules |

### 4.3 Shared rules in `chat_rules`

- **RULE-01.** One message type for all shared rules:

```python
@dataclass(frozen=True, slots=True)
class ChatMessage:
    id: str                  # stable inside the chat
    sender: str | None       # stable key, None when the author is unknown
    at: datetime             # with time zone, UTC
    text: str = ""
    reply_to: str | None = None
    topic: str | None = None # forum topic, None in an ordinary group
    forwarded: bool = False
    media: str | None = None # "photo", "video", "voice", "sticker", "file", ...
```

Order: `(at, numeric id)`; ids that are not plain ASCII digits sort after the numeric ones, as text. Functions sort their input themselves, so the order of the input never changes a result.

- **QUEST-01.** `is_question(text, *, forwarded=False) -> bool` in `questions.py`. Steps: normalise to NFC; return `False` when `forwarded`; replace links with a space; return `False` with fewer than 3 words (`\w+`); return `True` if "?" is left in the text or `HELP` matches.

```python
URL = re.compile(r"https?://\S+|www\.\S+|t\.me/\S+")
HELP = re.compile(
    r"\b(подскаж\w*|посовет\w*|кто[- ]?(нибудь|то)?\s+(знает|пробовал|сталкивал\w*|в курсе)"
    r"|не знаете|порекоменд\w*|помогите)\b", re.IGNORECASE)
```

The rule drops links with "?", forwarded texts and short bursts such as "Really??". It still counts rhetorical questions of three or more words. Say so wherever a count is shown.

- **QUEST-02.** `question_state(question, replies, next_hour, now) -> "answered" | "answer_unknown" | "maybe_answered" | "waiting" | "open"`. `replies` are the Replies to the question at any time, `next_hour` the messages of the 60 minutes after it. The caller prepares both with one pass, so that a large archive stays fast. First rule that fits:
  1. `answered`: another person with a `sender` (not None) used Reply on it. A deleted account from a JSON export has a `sender` and counts here.
  2. `answer_unknown`: the only Replies come from authors without a `sender`, as in an old HTML archive.
  3. `maybe_answered`: no Reply, but within the 60 minutes someone else wrote and after that, still within them, the asker wrote again.
  4. `waiting`: less than 60 minutes have passed.
  5. `open`: everything else.

  Never use Hetaira's reply guesser for this (EVID-12). In texts call `maybe_answered` "возможно, ответили без кнопки «Ответить»".
- **TALK-01.** A talk is `Talk(id, message_ids, people, first_at, last_at)`. Its id is the id of its first message. `people` leaves out unknown authors.
- **TALK-02.** `group_talks(messages, gap=timedelta(minutes=10)) -> list[Talk]`. Go through the messages in order, separately for each forum topic. A message joins
  1. the talk of the message it replies to, if that message is in the input, earlier, and in the same topic;
  2. otherwise the talk of the previous message in the same topic, if at most 10 minutes lie between them;
  3. otherwise a new talk.
- **HELP-01.** `suggest_helpers(asker, messages, excluded, asked_at, limit=3) -> list[str]`: the people who wrote most recently before the question. `asked_at` is the time of the question, not the present time, because the desk sends its hint an hour later or the next morning. Take these people newest first, within the last 14 days. Leave out the asker, excluded people, unknown authors, and everybody who wrote in the 30 minutes before the question: they were there and did not answer. No topic match and no score.
- **TEXT-01.** `excerpt(text, limit=120, media=None) -> str` in `text.py`: replace links of every kind (`https://`, `tg://` and other schemes, `www.`, `t.me/`) by `[ссылка]` and mail addresses by `[почта]`; NFC; turn line breaks and runs of spaces into one space; remove control and invisible format characters except U+200D, among them those that change the writing direction (U+202A to U+202E, U+2066 to U+2069, U+200E, U+200F); cut at `limit` characters on a word border and add "…"; last, put U+2060 after `@`, `#` and `$` before a letter, after a `/` that starts a word, and after a dot between two letters or digits. Telegram would otherwise turn `@name`, `/command`, `#tag` and a bare `site.com` into links by itself. Shown names go through the same function with a limit of 30; an empty name becomes "Участник". An empty text becomes the media label (`[фото]`, `[видео]`, `[голосовое]`, `[стикер]`, `[файл]`), otherwise `[без текста]`.
- **RULE-03.** Everything the replay test must judge is a pure function in `chat_rules`, so that the assistant, the bot and the replay test run the same code. Phase 1 adds `messages`, `questions`, `talks`, `helpers` and `text`. Phase 2 adds `digest` (DIG-02 to DIG-08), `partners` (STEP-04) and `kinds` (PAT-01). Phases 3 and 5 only call them. The signatures:

```python
question_state(question, replies, next_hour, now) -> str
suggest_helpers(asker, messages, excluded, asked_at, limit=3) -> list[str]
rank_new_partners(messages, *, me: frozenset[str], ignored: frozenset[str], now, limit=3) -> list[str]
message_kinds(message, answered: ChatMessage | None) -> frozenset[str]
digest_start(messages, me, now, *, period=None, last_shown_id=None, joined_at=None) -> Start
build_digest(messages, *, me, start: Start, names, reply_to_sender, buffer_since, opted_out=False, gap) -> Digest
```

`me` is a set for the owner, who may have several linked accounts, and one id for a member who asks the bot. For the archive `now` is the time of its last message, and a message at `now` belongs to the window. The replay test therefore cuts its input itself before it calls a function.
- **RULE-02.** Tests in `backend/tests/test_chat_rules.py`: a link with "?" is no question; "Really??" is no question; a request for advice without "?" is one; each of the five question states; a reply to a missing message falls back to the previous message; 10 minutes joins and 10 minutes and 1 second does not; forum topics never mix; shuffled input gives the same result; emoji, `е`/`ё` and a decomposed `ё`; an excerpt never holds a working link, mention or direction mark.

## 5. What only the owner can do

### 5.1 Before phase 3

- **OWNER-01.** Export the chat in Telegram Desktop: open the chat, menu, "Export chat history", format **JSON**, for the whole period, with **Stickers** ticked and all other media off. Without stickers Telegram Desktop writes no id for a custom emoji, so nobody can tell later which one a reaction was. The separate app Telegram for macOS does not write who reacted. As far as known, JSON keeps a separate id for each deleted account, which HTML does not. One public report says that an empty name can also belong to a channel or an anonymous admin, so the label "Deleted Account" is not certain [29]. Check first that the export holds other people's messages too.
- **OWNER-02.** After phase 1 is in place, create a **new** corpus and import the JSON file there. Do not merge it with an older corpus of the same chat: an older file may hold messages that people have deleted since, and mixed clocks must not share one corpus (DATA-03). The owner may decide otherwise.
- **OWNER-03.** Decide whether an older corpus of the same chat is deleted after the new one was checked. Deleting it also deletes its account links and saved studies. Date slices made from it stay, because they are separate copies. Wait until phase 3 is done, so that ASSIST-10 can carry the account links over first. Nothing in this plan deletes it by itself.

### 5.2 Decisions at the gates

| Gate | Question to the owner | Needed for |
|---|---|---|
| G-DATA | May the replay test read the new archive, read-only and numbers only? | Phase 2 on real data |
| G-BOT | Does the chat owner agree to the bot? May the bot send short excerpts of chat messages back into the same chat through Telegram? Which machine runs it? | Phase 5 with a real token |
| G-DESK | Should the bot send the owner private hints about open questions? | Phase 6 |
| G-PUBLIC | May the bot post in the chat after the owner approves each message? | Phase 6, public part |
| G-HIST | Do members want search in the old history, and does the chat owner agree? | Phase 7 |

- **OWNER-04.** Record each yes with its date in the state file of the bot (`settings` table, `--record-consent <gate>`) or, for G-DATA, in the report of the replay run. Without the recorded yes the part does not start.

## 6. Phase 1: repair the data

**Status: built.**

### 6.1 Goal and gate

- **DATA-01.** Goal: numbers the later phases can rely on. Gate: all tests of this phase and all 131 `SEEN` questions pass, PostgreSQL parity passes, and a JSON file with invented data gives right times, separate deleted accounts and no counted service events.

### 6.2 Exact time from Telegram JSON

- **DATA-02.** `telegram_time_basis(path) -> "exact" | "local"` reads a JSON export once as a stream. The file is `exact` when every message has a valid `date_unixtime` (a whole number as text or number, inside the range Python can turn into a date); otherwise it is `local`. Decide once per file, so that one file never mixes two clocks.
  - `exact`: `sent_at` comes from `date_unixtime`, assumption `"UNIX_UTC"`, confidence 1.0; `source_local_timestamp` keeps the text of `date`, or the number if `date` is missing. `edited_unixtime` is used in the same way.
  - `local`: store the local time from `date` as if it were UTC, and use `date_unixtime` only when `date` is missing. If a message has neither a usable `date` nor a usable number, raise `ValueError` (HTTP 422).
  - A file written by Hetaira's own merge has a `date_unixtime` that may be local time in disguise. A message with `hetaira_merge` therefore counts as exact only if its `source_timezone_assumption` is `UNIX_UTC`. Such a file keeps the assumption, confidence and local time stored in `hetaira_merge`.
- **DATA-03.** Guard against mixed clocks. The importer reuses stored messages and never changes their time, so new exact times next to old local ones would put messages in the wrong order. An HTML and a JSON export of one chat also become two conversations in one corpus, so look at the whole corpus, not at one conversation:
  - Before the first batch is saved, compare the basis of the file with the messages of the corpus whose platform is `telegram` or `telegram_html`. `UTC_ASSUMED_FROM_TELEGRAM_EXPORT`, `UTC_PLACEHOLDER_TIMEZONE_UNSPECIFIED` and `UTC_PLACEHOLDER_TIME_MISSING` mean local. So does every other value except `UNIX_UTC`, also an empty one. If one side is exact and the other local, in either direction, raise `TimeBasisConflictError(ValueError)` and save no message.
  - All three routes (`POST …/imports/{platform}`, the merge route and `POST /imports/{id}/resume`) catch it before `ValueError` and answer HTTP 409 with code `telegram_time_basis_conflict` and the text "В этом корпусе время сообщений записано по-другому. Импортируйте этот экспорт в новый корпус."
  - A merge of several files stays possible. If not all files are `exact`, read all of them as `local`. The merged result is `exact` only if all files are.
  - WhatsApp is not part of this guard.
- **DATA-04.** Tests in `test_importers.py` and `test_export_merge.py`: `date` and `date_unixtime` differ by some hours; only one of them; broken, negative and huge numbers; one message without the number makes the whole file local; edited messages; the guard in both directions, for an HTML corpus and for all three routes; a merge of JSON and HTML gives the same times as before; a merged file imported again keeps its assumption; a second JSON import into a corpus with exact times still works and adds only new messages. A malformed JSON file and a number that is far too large give 422, not 500. If an import is refused and no run uses the stored file, delete the file from the object store.

### 6.3 Service events are not messages

- **DATA-05.** Rows with `message_type == "service"` must not count as anybody's message in the group portrait, the participant portrait, the roster, the participant comparison and the facts pack. In a JSON export the person who joined is the author of the service row. Skip them in `_load_base_snapshot_context` before they enter `msg_map`, `by_conv_ext` and `ordered_ids`. Leaving them out of `ordered_ids` alone is not enough, because replies are found through the other two. A reply to a service row then counts as a reply to a missing message. Do the same in the count queries of the roster, the per-person counts of the overview, the identity screens and the pair baseline, so that all screens show the same number for a person. The overview keeps its own count of service events. The message timeline still shows them.
- **DATA-06.** Results are also cached in the database. On this branch the cache keys are `portrait-base-ctx-v4`, `participants-roster-v3`, `group-portrait-v2`, `participant-portrait-v2`, `participant-compare-v3`, `facts-pack-v2`, and `ANALYSIS_VERSION` is `observatory-overview@1.8.0`. The pair view uses `relationship-pair-atlas-v4`. The browser cache uses `DB_VERSION = 2` in `frontend/src/api/idbCache.ts` and empties both stores on upgrade. Do not rename `DB_NAME`.
- **DATA-07.** Tests in `test_portraits.py` and `test_phase2_performance.py`: a JSON archive with join events gives the same totals in the roster, the group portrait, the sum of the participant portraits, the facts pack and `period_dossiers`.

### 6.4 Newcomers nobody answered

- **DATA-08.** The group portrait lists `newcomers_without_reply` in `cultural_and_social_entries`. A newcomer is a resolved person whose first message lies more than 90 days after the start of the archive. List those whose first message got no Reply from another resolved person within 24 hours, newest first, at most 10. Leave out a first message in the last 24 hours of the archive, because its outcome is unknown. Fields: `participant_id`, `participant_name`, `first_message_at`, `messages_in_first_7_days`, `opening_turn` (same shape as in the welcomes list). Also add the totals `newcomers_total`, `newcomers_answered_within_24h`, `newcomers_outcome_unknown`.
- **DATA-09.** Show the list in the MCP focus `culture_welcomes`, with the note: "Считаются только ответы кнопкой «Ответить». Дата вступления неизвестна: взято первое сообщение." The frontend type treats the field as optional, so that an older cached portrait does not break the screen. Tests: answered, ignored, answered late, inside the first 90 days, and in the last 24 hours.

### 6.5 Better question rule in the MCP answer

- **DATA-10.** Do not change `SnapshotMessageFact.is_question` or its column. Portraits, the facts pack and saved results depend on the old meaning. *Done differently later (2026-12-31):* the portrait repairs moved all three to `chat_rules.is_question` in revision `d2e3f4a5b6c7`, which empties the facts and the stored answers.
- **DATA-11.** Use `chat_rules.questions` in the MCP answers about open questions.
  - `QuestionIndex` loads the texts of the snapshot once, applies `is_question` and `question_state`, and keeps only ids and states. `unanswered_questions(scope, index)` receives it. `now` is the time of the last message of the archive.
  - Leave out questions without a `sender`. Count each other question once, first rule that fits: `answered_questions` (state `answered`); `questions_with_unknown_outcome` (state `answer_unknown`, or no Reply and asked in the last 24 hours of the archive); `maybe_answered_questions`; `unanswered_questions` (`open`). The four add up to `questions`. Fields that exist keep their names. Sort newest first.
  - The whole-archive focus `unanswered` uses the same function, also for its examples.
  - The headline of the overview counts questions by the same rule and is called "вопросов и просьб о совете".
- **DATA-12.** Gate for DATA-11: all 131 `SEEN` questions pass. If some fail only because a count follows the new rule, show the owner the old and new values before you change the expected ones. If they fail for another reason, undo DATA-11 and go on; no later phase needs it.

### 6.6 Commits of this phase

- **DATA-13.** Suggested commits: (1) `chat_rules` with tests; (2) exact time; (3) guard; (4) service events and cache versions; (5) newcomers without a reply, backend and MCP; (6) the same in the frontend; (7) question rule in MCP. Update `docs/adaptive-mcp-observatory.md` in commits 5 and 7.

## 7. Phase 2: the replay test

**Status: built.** The command can run. A real archive still needs G-DATA. On this branch the command records G-DATA when `--record-consent G-DATA` is passed; it does not refuse to start without that flag. The public docs still require the owner's yes before a real archive is read.

### 7.1 Goal and shape

- **REPLAY-01.** Goal: before a feature is built or changed, one command shows on past data whether its rule beats a simple one. Module `assistant_replay.py`, thin script `scripts/run_assistant_replay.py`.

```bash
backend/.venv/bin/python scripts/run_assistant_replay.py --database-url <url> --corpus-id <id> [--snapshot-id <id>] [--ignore-participant <id> ...] --record-consent G-DATA --out backend/data/assistant_replay.json
```

- **REPLAY-02.** It reads one snapshot and prints and writes numbers only. The result holds fixed keys, counts and shares, and no name, text, title, participant id or message id. A test runs it on an invented archive and checks that no name and no word of any message appears in the output. The default output path is ignored by Git.
  - Do not use `create_read_only_engine` for a SQLite file: it sets the journal mode and may create folders before it blocks writes. Open the file with its own small function: `sqlite:///file:<absolute path>?mode=ro&uri=true`, only the setting `query_only`, no folder is created. Add `immutable=1` only while Hetaira is stopped, because it hides changes that are not yet in the main file. For PostgreSQL use `create_read_only_engine`.
- **REPLAY-03.** It must finish quickly on a large snapshot. Use fixed random seeds, so that two runs give the same file.

### 7.2 Checks and decisions

- **REPLAY-04.** Run these checks. Decision rules only.

| Key | What it measures | Decision rule |
|---|---|---|
| `coverage` | Share of messages without author, replies to missing messages, people with 50 or more messages | If more than 10% of the messages still have no author, show a warning in every report of phase 3 |
| `returns` | Returns after 24 hours or more in the last 365 days, a week; share with more than 100 missed messages | Fewer than 5 a week with more than 100 missed: ask the owner whether phase 5 is worth it |
| `talk_gap` | For returns with more than 100 missed messages where the person replied to a missed one within an hour: was its talk among the 3 newest? For 2, 5, 10, 20 and 30 minutes | Take the smallest gap within 2 points of the best. If even the best is below 80%, stop phase 5 and tell the owner |
| `digest_shape` | The same cases: was the exact message shown by DIG-05? | Below 60%: raise the number of shown messages per talk from 3 to 5 and test again |
| `desk_wait` | Questions a week without a Reply and with a silent asker, for 30, 60 and 180 minutes; share answered later | Phase 6 makes sense only between 1 and 14 a week with at most 25% answered later |
| `helpers` | The person who answered within 24 hours, and had not written in the last 30 minutes, is in the top 3: last writers, most active, frequent repliers, chance | Keep HELP-01 unless another simple rule is better by more than 3 points |
| `new_partner` | With exactly the candidates and windows of STEP-04: one of the 3 names replies to me in the next 28 days, in months where any candidate does; the same for chance | If the range of the difference does not stay above 10 points, STEP-04 shows no names |
| `habit` | Effect of replying to more different people on the number of people who reply next month, with a range | If the range includes 0, the reason in STEP-04 says "в этом чате связь не подтвердилась" |
| `pattern` | PAT-01 again, per kind of message, with ranges | PAT-01 shows only kinds whose range does not include 0 |
| `newcomers` | Newcomers after the first 90 days; answered within 24 hours; wrote again | Information only |

- **REPLAY-05.** Rebuild the checks from the method in this plan. Call the functions of `chat_rules` (RULE-03), so that the replay tests the same code the features use.
- **REPLAY-06.** Tests in `backend/tests/test_assistant_replay.py` use an invented archive from a seeded generator with a built-in effect, and check that each measure finds it, and that a shuffled archive does not show it.
- **REPLAY-08.** How results reach the features. The file holds `schema_version`, `corpus_id`, `snapshot_id`, `created_at` and, per key of REPLAY-04, `value`, `range`, `cases` and `passed`. `owner_report.py` reads it from the setting `PROMETHEUS_ASSISTANT_REPLAY_PATH` (default `./backend/data/assistant_replay.json`). If the file is missing, broken, or belongs to another corpus, the features use the careful default: STEP-04 shows no names, reasons appear without numbers, and the report says "Проверка на прошлых данных для этого архива ещё не запускалась". The bot does not read this file: the owner copies the chosen gap into its setting `TALK_GAP_MINUTES`. Numbers from the file may appear on the owner's screen, never in code, tests or fixed texts (SCOPE-03). Design constants such as 10 minutes may stand in code.
- **REPLAY-07.** Gate: the owner gave G-DATA, the run on the new archive finished, and its results were written into the report to the owner with the decision for each row. A rejected rule is not built.

## 8. Phase 3: the private assistant

**Status: built.** The owner trial of two weeks is an owner gate, not a code gate.

### 8.1 Goal and gate

- **ASSIST-01.** Goal: the owner opens Hetaira once a week and sees where they stand, what works in this chat, and at most three concrete steps for one goal. No language model, no sending, nothing public.
- **ASSIST-02.** Gate: tests, migrations on both databases and the frontend checks pass; a full run on the invented archive works in a real browser; the owner used it for two weeks and says whether the steps make sense. If they do not, change the steps, not the wording.

### 8.2 Tables

- **ASSIST-03.** One Alembic migration with three tables (`c9d0e1f2a3b4`). These are the owner's working notes, not evidence, so they may change and are not part of the immutability guard in `models.py`. Ids are strings of 36 characters from `new_id`; all tables use `Timestamped` plus an own `updated_at`. Each has an `id` and a foreign key to `corpora.id` with `ondelete="CASCADE"`, so `delete_corpus` in `slicing.py` finds them.

| Table | Columns besides `id`, `corpus_id` and timestamps |
|---|---|
| `owner_profiles` | `participant_id` (foreign key, cascade), `include_linked_accounts` bool, default true; `ignored_participant_ids` JSON list; `timezone` text, default `"UTC"`. Unique on `corpus_id` |
| `owner_goals` | `kind` (`known_by_more`, `helpful`, `admin_path`, `welcome_people`, `custom`); `text` up to 500 characters, required for `custom`; `status` (`active`, `closed`); `closed_at`. At most one `active` goal per corpus: a partial unique index on both databases |
| `owner_steps` | `goal_id` (foreign key, cascade); `week_start` date (Monday in the owner's time zone); `kind` (STEP-04 to STEP-08); `snapshot_id` (foreign key to the snapshot the reasons come from, nullable); `if_text`, `then_text`; `reasons` JSON; `candidates` JSON list of participant ids; `chosen_participant_id`, nullable; `state` (`proposed`, `accepted`, `done`, `skipped`); `note` up to 500 characters; `decided_at`, `finished_at`. Unique on (`goal_id`, `week_start`, `kind`) |

### 8.3 Settings, goals and steps

- **ASSIST-04.** `owner_assistant.py` holds `OwnerAssistantService(session)`. It raises `OwnerAssistantNotFound`, `OwnerAssistantConflict` and `OwnerAssistantInvalid`, which `api.py` turns into 404, 409 and 422. Errors use `detail: {code, message}`.
- **ASSIST-05.** Rules for the profile: the participant belongs to the corpus; ignored participants belong to it too and never include the owner; the time zone is a name that `zoneinfo.ZoneInfo` accepts. When the form opens, suggest as ignored the participants whose shown name ends in "bot" or "бот". It is only a suggestion; the owner confirms it.
- **ASSIST-06.** A goal closes only by hand and cannot be opened again. Creating a second active goal gives 409. Creating a goal without a profile gives 409 `assistant_profile_missing`, because the week needs the time zone. Closing a goal keeps its steps; its `proposed` steps become `skipped`.
- **ASSIST-07.** Allowed changes of a step: `proposed` to `accepted` or `skipped`; `accepted` to `done` or `skipped`. Anything else gives 409. The same state again changes nothing and gives 200. A request without `state` changes only the note, the chosen person or the shared work. `chosen_participant_id` must be one of the step's candidates.
- **ASSIST-08.** Planning a week twice returns the existing steps and creates nothing, also after a new import. Planning for a closed goal gives 409. If the owner changes the goal in the middle of a week, at most three steps of that week may be `proposed`, `accepted` or `done` in the whole corpus: plan only as many new ones as fit. The week is fixed when the step is created; a later change of the time zone does not move it.

- **ASSIST-10.** `copy_from(old_corpus_id)` carries the profile, goals, steps and confirmed account links into a new corpus of the same chat. It matches people by external id (`ParticipantIdentity.external_id`), leaves out people it cannot find or who are excluded, and returns counts. If the owner's own account is not found, it gives 409 and copies nothing. If the new corpus already has a profile, it gives 409. If the old corpus has no profile, as after OWNER-02, it copies only the account links. Links that exist in the new corpus are skipped. Steps keep their texts and dates; `snapshot_id` becomes empty, so this column is nullable. The screen offers it in the state "no profile" when another corpus exists. Tests: with and without an old profile, a missing own account, an excluded person, a second call.

### 8.4 My position

- **POS-01.** `owner_report.py` computes the report from one snapshot, read-only. The window is the last 28 days before the last message of the archive; the earlier window is the 28 days before that. "Me" means the owner's participant plus, when the setting is on, accounts linked as `same_person_confirmed`. `active_linked_clusters` in `identity.py` also joins `same_person_suspected`, so give it an optional filter by kind and leave its default as it is. Service events, ignored participants and unknown authors are left out.
- **POS-02.** Measures, each with my value, my earlier value, and the middle value and the middle half (25th to 75th percentile) of the other people who wrote 5 or more messages in the window:

| Key | Definition |
|---|---|
| `messages` | My messages |
| `people_i_replied_to` | Different other people I answered with Reply |
| `people_who_replied_to_me` | Different other people who answered me with Reply |
| `reply_share` | Share of my messages with a Reply from another person within 24 hours. Messages from the last 24 hours of the archive are left out |
| `replies_i_left_open` | Replies to me that I did not answer with Reply within 24 hours |
| `questions_asked` | My messages that pass QUEST-01 |
| `questions_answered_first` | Questions of others where the first Reply was mine |
| `talks_continued` | Talks I started that at least 2 other people joined |
| `reactions_per_message` | Reactions to my messages divided by my messages, if the archive has reactions. Read them from `SnapshotMessageObservation.reactions` of this snapshot, and from `Message.raw_metadata` only if there is no such row: after a new import only the first holds the current numbers |

- **POS-03.** Show a share only with 10 or more cases, otherwise the counts alone. Show the group values only with 10 or more other people, otherwise "слишком мало людей для сравнения". Never show a place in a ranking, a total score, or the values of a named other person.
- **POS-04.** The report always starts with the date of the last message in the archive. If that is more than 14 days ago, add "Архиву больше двух недель, цифры могли измениться". If it is more than 28 days ago, steps come without names.

### 8.5 The pattern of this chat

- **PAT-01.** Show which kinds of messages usually get more reactions and replies here, computed inside each person (each person compared with their own average, people with 30 or more messages), with a range from 1,000 resamples of people. Kinds: 30 or more words, 8 to 29 words, asks a question, answers a question, other reply, says thanks, has a link, media without text (a bare link is not one). A message can have several kinds (`message_kinds`, with the answered message for "answers a question"); the method separates their effects in one linear model on values from which each person's own average was taken off. Forwarded messages are left out: `forwarded_from` stands only in `Message.raw_metadata`, so read that one field with a JSON path in SQL, not whole objects. The cache key also holds the list of ignored participants. Show only kinds whose range does not include 0 and that have 100 or more messages.
- **PAT-02.** Next to it, show the owner's own counts ("у вас: 12 из 40"), without a conclusion. Text above the table: "Так бывает в этом чате в среднем. Это внимание, а не уважение, и это не доказывает причину." Do not write "works for you" (EVID-16).

### 8.6 Signs of the community

- **COMM-01.** One block without names, for the last 28 days and the 28 days before: people who wrote; share of messages from the ten most active people; people who wrote for the first time; newcomers with a Reply within 24 hours; people in the top ten who were not in it in the 180 days before. No alerts and no list of people who went quiet (EVID-13).
- **COMM-02.** The community goal is the last line: new people in the active core. Do not turn the number of messages into a goal.

### 8.7 The weekly steps

- **STEP-01.** At most three steps a week, at most one of each kind, each in the form "Если …, то я …". The goal decides which kinds, in this order:

| Goal | Steps |
|---|---|
| `known_by_more` | `reply_someone_new`, `answer_and_ask`, `shared_work` |
| `helpful` | `answer_and_ask`, `welcome_newcomer`, `shared_work` |
| `admin_path` | `shared_work`, `welcome_newcomer`, `reply_someone_new` |
| `welcome_people` | `welcome_newcomer`, `invite_by_name`, `reply_someone_new` |
| `custom` | `reply_someone_new`, `answer_and_ask`, `shared_work` |

- **STEP-02.** Each step stores its reasons as a list of `{text, kind: "chat" | "study" | "caution", numbers: {...}}`. Every step has at least one `caution`. Texts come from fixed templates with numbers filled in, never from a model.
- **STEP-03.** The texts talk about what the owner does, never about what another person is like. No step suggests flattery, staged support, a second account, pressure, or using what the archive shows about someone's weak points.
- **STEP-04.** `reply_someone_new`: "Если увижу сообщение от человека, которому давно не отвечал(а), и мне есть что сказать, то отвечу кнопкой «Ответить»." Candidates (`partners.rank_new_partners`): up to 3 people, resolved, not me, not ignored, who wrote in the last 14 days of the archive, and where in the last 28 days neither I used Reply on them nor they on me; sorted by the number of different people they replied to in these 28 days, then by id. With fewer than 6 such people show no names. The owner picks one or none. Reason: "Люди, которые отвечали большему числу разных собеседников, в следующем месяце получали ответы от большего числа людей", with the numbers of `habit` from REPLAY-08 if they exist. Caution: "Связь слабая и держится около месяца. Пишите, только если правда есть что сказать."
- **STEP-05.** `answer_and_ask`: "Если мне ответят или спросят, то я отвечу в тот же день и задам один вопрос о том, что человек написал." Reason: my `replies_i_left_open`. Caution: "Люди теплее относятся к тем, кто задаёт уточняющие вопросы, но это проверяли в личных разговорах, а не в чатах." The study [39] was corrected in 2025; the errors were small and its conclusions stand [30].
- **STEP-06.** `welcome_newcomer`: "Если новый человек напишет первое сообщение, то я в тот же день отвечу ему по имени и задам простой вопрос." Reason: the newcomer numbers of the window. Caution: "Разница между теми, кому ответили, и остальными могла быть случайной." No names, because an export is too old for that.
- **STEP-07.** `invite_by_name`: "Если речь зайдёт о том, в чём человек разбирается, то я спрошу его мнение по имени." Candidates: up to 3 people who are not among the ten most active in the window and wrote in the last 14 days, latest first. The owner picks one. Caution: "Молчание может быть выбором. Одного приглашения достаточно." After a pick, do not suggest the same person again for 60 days (J).
- **STEP-08.** `shared_work`: the owner types one concrete useful thing (up to 200 characters), for example a summary, a rule text or a meeting. Template: "Если до конца недели никто не возьмётся, то я сделаю: …". For `admin_path` add the fixed list ADMIN-01. The owner can add or change the text while the step is `proposed`. If the owner has typed nothing, the step is a question and cannot be accepted yet (409): "Какое одно полезное дело для чата вы закончите на этой неделе?"
- **STEP-09.** Three signs are shown next to the steps for 8 weeks, without a verdict: `people_who_replied_to_me`, `people_i_replied_to`, `questions_answered_first`. Fixed text below: "Такие числа часто заметно меняются и сами по себе. По ним нельзя сказать, что шаг сработал." (EVID-20, EVID-21)
- **ADMIN-01.** Fixed list for `admin_path`: ask the chat owner directly what help is needed; take organisation or rule work; take part in different kinds of talks; explain what you change and why; thank people; do not escalate conflicts; do not campaign. Text: "Это решение владельца чата. По архиву нельзя посчитать ваши шансы." Sources: [17], [18], [19].

### 8.8 HTTP interface

- **API-01.** Routes in `api.py`, all under `/api/corpora/{corpus_id}/assistant`, thin, with Pydantic types in `schemas.py`:

| Method and path | Body | Answer |
|---|---|---|
| `GET /profile` | | The profile and suggested ignored participants; 404 `assistant_profile_missing` with the suggestions if there is none |
| `PUT /profile` | `participant_id`, `include_linked_accounts`, `ignored_participant_ids`, `timezone` | The profile |
| `DELETE /profile` | | 204. Deletes the profile, goals and steps |
| `POST /copy-from` | `old_corpus_id` | Counts of copied and skipped rows (ASSIST-10) |
| `GET /report?snapshot_id=` | | Position, pattern, community signs, warnings |
| `GET /goals` | | All goals, newest first |
| `POST /goals` | `kind`, `text` | 201 or 409 |
| `PATCH /goals/{goal_id}` | `status: "closed"` | The goal |
| `POST /steps/plan` | `goal_id`, `snapshot_id` optional, `shared_work_text` optional | The steps of this week, 200 also when they existed |
| `PATCH /steps/{step_id}` | `state`, `chosen_participant_id`, `note`, `shared_work_text`; all optional | The step |
| `GET /steps?limit=` | | Steps, newest first; limit 1 to 100, default 30 |

- **API-02.** Without a profile, `report` and `steps/plan` give 409 `assistant_profile_missing`. A foreign goal, step or participant gives 404. The report uses the same cache helper as the portraits (`CachedJsonSpec`) with its own key `owner-report-v1`. The key holds the snapshot, the base epoch, the profile's `updated_at`, a hash of the active account links and the `created_at` of the replay file.
- **API-03.** The heavy part must stay below 5 seconds on SQLite after the portrait data is warm (J). Read only the texts of the needed window, except for PAT-01, which may be computed once per snapshot and cached.

### 8.9 Screen

- **UI-01.** Primary navigation keeps its 6 views. The assistant is a panel inside "Участники": a button "Мой план" in the head of that view, and a button "Это я" in the participant portrait. Component `OwnerPlanPanel.tsx`, loaded lazily through `lazyViews.ts`, with types in `api/types.ts` and calls in `api/client.ts`. The address bar may hold `plan=1`. It never holds a name, a goal text, or a step note.
- **UI-02.** Order on the screen: date of the archive and warnings; this week's steps; goal; my position; pattern of the chat; signs of the community; earlier steps. Each reason opens on click, with the caution visible without a click.
- **UI-03.** States: no profile (a form with a person search, linked accounts, ignored people, time zone), loading, error with retry, no goal, no steps yet, old archive, too little data. All texts in Russian. Works at 375 px width, with the keyboard, and in the dark theme. No private text in the address bar.
- **UI-04.** Tests in `OwnerPlanPanel.test.tsx`: every state; picking a person; all step changes; switching the corpus while a request runs; no duplicate-key warnings.

The operator notes for this panel are in `docs/community-assistant.md`.

### 8.10 MCP

- **MCP-01.** One read-only tool `review_owner_plan` without arguments, title "Показать мой план". It returns the archive date, the owner's `@P` mark (not the name), the active goal, the steps of the week with reasons and cautions, and the position table, as facts with structured results. Offer it in the profiles `s_tight`, `m_balanced` and `l_deep`. Without a profile or before the migration it answers with a normal error text that says what to do, never with an exception. Ask the inspector whether the table exists before the first query: on PostgreSQL a query on a missing table breaks the open transaction and all later calls.
- **MCP-02.** It needs entries in `tool_schemas.py` (inputs, title, return shape, three profile lists), `output_schemas.py`, `structured_results.py` if a new shape is needed, `backend/tests/mcp_archive.py` `EVERY_CALL`, and `docs/adaptive-mcp-observatory.md`. On this branch `s_tight` offers 7 tools, including `review_owner_plan`. The invented test archive needs a profile and a goal for it.
- **MCP-03.** Start option `--follow-latest` for the MCP server. With it, and without `--snapshot-id`, the server checks before each `tools/call` and `resources/read` whether the corpus has a newer snapshot (same order as `resolve_corpus_snapshot`), after ending the current read transaction. If so, it builds a new toolbox and harness with the same settings through one factory function, and puts this line first in the answer: "Архив обновился. Прежние метки вроде @M1 больше не действуют." Put the same line into the structured result (`note`), because some clients show only that. With the option, `hetaira://scope` joins the resources that are not cached. Without the option nothing changes. Tests: new import between two calls, old marks after the change, both client kinds (with and without a session).
- **MCP-04.** Connect the MCP server only to a client whose model runs on this machine. A cloud client would receive names and quotes.
- **MCP-05.** Questions about the whole history are answered by the existing tools. Questions the rules do not know stay a known limit. Do not add a cloud model to fix this.

### 8.11 Commits of this phase

- **ASSIST-09.** (1) tables and migration; (2) service with tests; (3) position and signs; (4) pattern; (5) steps; (6) copying to a new corpus and routes; (7) screen; (8) MCP tool; (9) `--follow-latest`; (10) documents. Each commit passes its tests alone.

## 9. Phase 4: safety before anything public

**Status: built.** The owner still has to read and approve the texts in 9.4 before the bot starts.

### 9.1 Goal and gate

- **SAFE-01.** Goal: nothing private can reach the bot, and a member can leave or be removed. Gate: all tests of this phase pass, and the owner has read and approved the texts in 9.4.

### 9.2 Separation and hostile text

- **SAFE-02.** Tests in `backend/tests/test_component_boundaries.py`: read the import statements of `chat_rules`, `community_bot` and `prometheus_observatory` with `ast` and compare them with ARCH-02. Also start the bot's modules in a subprocess and check that no module of `prometheus_observatory` is loaded.
- **SAFE-03.** The bot has no feature that turns a message into an action. Commands are recognised only when they are the first thing in a message (`bot_command` entity at position 0). Text inside a message, a reply or a name never triggers anything.
- **SAFE-04.** Tests with hostile input in `test_community_bot.py`: a message that asks to ignore the rules and post a portrait; HTML and Markdown in names and texts; a link; `@name`; `/stop` in the middle of a text; direction marks; a name of 200 characters; a text of 4,096 emoji; empty fields; a message from another chat; a callback with foreign or broken data. Expected: harmless text, no mention, no link, no crash, no action.

### 9.3 Leaving and removal

- **SAFE-05.** Three levels, all by command to the bot (CMD-01): `/stop` hides a person from the bot, `/forget_me` deletes what the bot holds except the request itself, the mark of `/stop` and, for 14 days, the time of joining (BOT-20), and `/forget_me` also asks the owner to remove the person from the archive.
- **SAFE-06.** Removal from the archive. Messages in Hetaira cannot be changed or deleted one by one, so the archive is imported again without the person, and the old corpus is deleted afterwards:
  1. Table `excluded_people` (migration `b8c9d0e1f2a3`): `id`, `external_id` (for example `user123`), `created_at`, `checked_corpus_ids` (JSON list, empty at first, step 5); unique on `external_id`. It has no link to a corpus, because it must hold for every later import. Match on this id alone: the same person has another namespace in an HTML archive. Accept only ids of the form `user<digits>` or `channel<digits>`; a `username:…` id from an HTML archive gives 422 with the text "У этого участника нет номера. Найдите его в архиве из JSON." A bare number, as the bot reports it, becomes `user<number>`.
  2. `export_filter.py`: `write_without_people(source, target, excluded) -> FilterResult` streams a Telegram JSON export and writes a new valid JSON file. It leaves out messages and service events whose `from_id` or `actor_id` is excluded, and removes their entries from `reactions[].recent`. Everything else stays the same, including the order. `FilterResult` holds counts only.
  3. The filter sits in the import service, not in a route: `filter_export(source, platform)` writes the upload to a temporary file and filters it when the list is not empty. `store_export(source, platform, store)` calls it and puts only the filtered file into the object store. The plain route and `scripts/import_telegram_html.py` use `store_export`. The merge route uses `filter_export` for each input and stores only the merged file; otherwise files without an import run would stay in the store forever, because `delete_corpus` finds files through the run. `scripts/merge_telegram_exports.py` only writes a file, which is filtered when it is imported.
     - `resume_import` refuses with 409 when a person was excluded after the run began, because its stored file is not filtered: "Начните импорт заново."
     - A safety net in `ImportService`: creating a participant or identity with an excluded id raises an error (409), so no path can bring the person back unnoticed.
  4. An HTML or WhatsApp import with a non-empty list gives 422: "В этом формате нет надёжных номеров участников. Используйте JSON." The same holds for a file merged earlier by Hetaira (it has `hetaira_merge_manifest`) with a message, other than a service event, whose `from_id` is missing or has another form. In an ordinary JSON export count such messages in `FilterResult` and import them; step 5 then lists the corpus. The merge route passes no platform for "auto", so `filter_export` finds out the format first; its temporary file keeps the file ending, because `detect_export_platform` looks at it.
  5. Routes: `GET`, `POST` and `DELETE /api/excluded-people`. `POST` takes a `participant_id` or an external id. For a participant it stores all identities that have a number, also of accounts linked as `same_person_confirmed`, and names the ones it could not store; 422 only if none has a number. `GET /api/excluded-people/{id}/places` lists every corpus that still holds the person, with the number of messages. Date slices are independent copies, so they appear there too. A corpus that can hold people without a number is always listed as "нельзя проверить": every corpus with a Telegram message, other than a service event, whose `raw_metadata.sender_external_id` is missing, empty or not of the form `user<digits>` or `channel<digits>`. Do not look at the platform instead: an archive merged from JSON and HTML carries the platform `telegram`. The owner can mark such a corpus as checked by hand, for example because it is another chat: `POST /api/excluded-people/{id}/checked` with the corpus id, stored in the JSON list `checked_corpus_ids` of `excluded_people`. The mark removes only the note "нельзя проверить" for this person. A corpus where the person's number still has messages stays listed, marked or not.
  6. The checklist on the screen: import a JSON export into a new corpus; check that the person has 0 messages there; carry the assistant's data over (ASSIST-10); delete each old corpus and each slice that still holds the person, with the existing `DELETE` route. Before each deletion say what goes with it: account links, saved studies and notes of that corpus. If the MCP server was started with a fixed `--corpus-id`, it needs the new id. Nothing deletes a corpus by itself. The removal is finished when `places` is empty; as long as a corpus is listed as "нельзя проверить", the screen says "Не закончено: старый архив нельзя проверить". Then run the replay test again (REPLAY-08) and set `done_at` of the request with `/removed <number>` (CMD-01).
- **SAFE-07.** Say openly what removal does not reach: texts of other people that mention the person, the name in "forwarded from", entries in service events of others, the original export files on the owner's disk, other databases on the owner's machine (PRIV-01), and backups. The checklist names the last three. Also say: when a member deletes a single message in Telegram, the owner's archive keeps it if an earlier export had it. Hetaira marks it as `recovered_deleted`.
- **SAFE-08.** Tests: the person disappears from messages, roster, search, reactions and the object store; replies to them become replies to missing messages; the next import does not bring them back; a script and a resumed run do not either; an HTML participant without a number gives 422; `places` lists a date slice, an HTML corpus and a corpus merged from JSON and HTML; a corpus marked as checked loses the note, but only for this person, and stays listed while their number has messages in it; a merged file with authors without a number gives 422; an empty list changes nothing, byte for byte; a broken JSON file gives 422 and leaves no temporary file.

### 9.4 Texts the owner must approve

The texts live in `backend/src/community_bot/texts_ru.py`. Placeholders stay as written: `[имя владельца]` and `[дата]`.

- **SAFE-09.** Announcement, posted by the owner at least 7 days (J) before the bot starts, with the chat owner's yes. It asks for two separate things, the bot and the owner's archive:

> Всем привет! Хочу добавить в чат бота. Его веду я.
> **Что он делает:** по команде /missed коротко показывает, что вы пропустили. Ответ видите только вы.
> **Что он видит:** новые сообщения этого чата. Он держит их в памяти до 14 дней и не записывает на диск. Старую историю он не видит.
> **Чего он не делает:** не пишет сам, не составляет портреты и не пользуется облачными нейросетями.
> **Если не хотите:** команда /stop — и бот не будет хранить и показывать ваши сообщения. /forget_me — удалит ваши сообщения из памяти и записи о вас.
> **Если вы удалили сообщение:** Telegram не говорит об этом боту. Ответьте на своё сообщение командой /hide до удаления или напишите мне.
> **Отдельно:** у меня на компьютере есть личная копия истории чата. Я смотрю по ней, как идёт общение: кто кому отвечает, как встречают новых людей. В ней могут оставаться и сообщения, которые потом удалили. Никому её не показываю. Если вы против, напишите мне, и я уберу ваши сообщения.
> Если есть возражения против бота, напишите до [дата].

- **SAFE-10.** If several members object, or the chat owner says no, the bot is not started. If someone objects to the archive, the owner follows SAFE-06.
- **SAFE-11.** Text of `/privacy`, also used as the bot's privacy policy in BotFather:

> Я бот, меня ведёт [имя владельца]. Я читаю новые сообщения этого чата и держу их в оперативной памяти до 14 дней, чтобы ответить на /missed. На диск тексты не пишу. На диске хранятся только номера: кто нажал /stop, отметка помощника, до какого сообщения вам показана сводка и время сводки, время отправленных сводок за сутки, когда вы вошли в чат (14 дней), когда вы пользовались командой (90 дней), просьба об удалении (90 дней после выполнения), скрытые авторы, номера вопросов и ответов стола, номер этого чата, обработанные обновления и отложенные удаления коротких ответов в чате. Тексты никому, кроме участников чата, не показываю. Если вы удалили сообщение, Telegram мне об этом не сообщает: оно может оставаться в памяти до 14 дней. Чтобы убрать его сразу, ответьте на него командой /hide до удаления; если уже удалили, напишите владельцу или отправьте /forget_me. /stop — не хранить мои сообщения. /resume — снова разрешить. /forget_me — удалить мои сообщения из памяти и записи обо мне; остаются просьба к владельцу, отметка /stop и до 14 дней дата входа в чат. Если вопрос остаётся без ответа, бот может прислать мне отрывок вопроса, ссылку на него и имена тех, кто недавно писал, чтобы я позвал кого-нибудь. На диске он хранит номер вопроса, номер автора и номера этих людей до 180 дней. /stop — и вас в этом не будет.

On this branch the `/privacy` text already includes the desk sentences of SAFE-14.

- **SAFE-12.** The profile text of the bot says: "Бот чата. Показывает, что вы пропустили. Ведёт [имя владельца]. Что я храню: /privacy".

- **SAFE-14.** Before phase 6 starts the owner posts a second announcement and waits 7 days again (J), and `/privacy` gets the same words: "Если вопрос остаётся без ответа, бот может прислать мне отрывок вопроса, ссылку на него и имена тех, кто недавно писал, чтобы я позвал кого-нибудь. На диске он хранит номер вопроса, номер автора и номера этих людей до 180 дней. /stop — и вас в этом не будет." Before the public part (DESK-08) a third one: "Иногда бот сам ответит на такой вопрос и позовёт тех, кто записался командой /helper_on. Каждое такое сообщение я сначала проверяю."

### 9.5 Commits of this phase

- **SAFE-13.** (1) boundary test; (2) `excluded_people` and the filter; (3) routes and checklist on the screen; (4) texts.

## 10. Phase 5: the public bot "What did I miss?"

**Status: built but off until the owner consents.** The process refuses to run without a recorded G-BOT. `AGENTS.md` does not yet contain the Telegram excerpt exception of BOT-02. The test-group checklist in `docs/community-bot.md` has not been run against a real Telegram group. Automated tests never used a real token and never contacted `api.telegram.org`.

### 10.1 Goal and gate

- **BOT-01.** Goal: a member who comes back sees in one minute what is being discussed now and who replied to them. Only on request, visible only to them, without a language model.
- **BOT-02.** Gate before a real token is used: phase 4 is done; the `talk_gap` and `digest_shape` checks passed on the new archive; G-BOT is answered with yes. `AGENTS.md` forbids sending chat text to other hosts without the owner's explicit yes. This yes covers one thing only: `community_bot` may send excerpts of messages from the allowed chat back to members of the same chat through `https://api.telegram.org`. Write the exception into `AGENTS.md` (rule 1, "Privacy & Local-Only Boundary") and `ARCHITECTURE.md`, after the owner has seen the wording.

### 10.2 Setup in Telegram

- **BOT-03.** The owner creates the bot with BotFather, switches the group privacy mode off (`/setprivacy`, Disable), sets the texts of SAFE-11 and SAFE-12, and then adds the bot to the group. It gets **no admin rights**. As far as known, a change of the privacy mode only works after the bot is removed and added again.
- **BOT-04.** Settings in `config.py`, prefix `COMMUNITY_BOT_`, from the environment or from `~/.hetaira-community-bot/.env` with mode 0600. Do not use the `.env` of the repository: it belongs to Hetaira and may hold its database address (ARCH-03).

| Name | Meaning | Default |
|---|---|---|
| `TOKEN` | Secret text; never printed | required |
| `ALLOWED_CHAT_ID` | The one chat | required |
| `OWNER_USER_ID` | Numeric id of the owner | required |
| `STATE_PATH` | State file, absolute path | `~/.hetaira-community-bot/state.db` |
| `TALK_GAP_MINUTES` | Gap for TALK-02, from the replay test | 10 |
| `HISTORY_VISIBLE` | Do new members see old messages in this group? (BOT-05) | required |
| `BUFFER_DAYS` | 1 to 14 | 14 |
| `BUFFER_MAX_MESSAGES` | Upper limit | 5000 |
| `TIMEZONE` | Name for shown times | `UTC` |
| `DIGEST_ENABLED`, `DESK_ENABLED` | Switches | true, false |

- **BOT-05.** Checks at the start; each failure ends the program with a clear message and changes nothing in the chat:
  1. `getMe`: the bot can read all group messages (`can_read_all_group_messages`), or it is an admin.
  2. `getChat`: the type is `supergroup`. In a basic group links do not work and message numbers differ from the export, as far as known. The message asks the owner to turn the group into a supergroup.
  3. `getWebhookInfo`: no webhook is set.
  4. The state file is readable and has mode 0600; its folder is not inside Git. A world-readable file is refused, not repaired.
  5. G-BOT is recorded (OWNER-04). `python -m community_bot --record-consent G-BOT` asks for it and saves the date; `G-DESK` and `G-PUBLIC` work the same way. G-BOT is checked before any Telegram call, so a missing yes never uses the token.
  6. `HISTORY_VISIBLE` is set. The owner looks it up in the group settings ("Chat history for new members"). Recommend to make the history visible; then BOT-20 has nothing to do.
- **BOT-06.** If the bot is added to another chat, it leaves it (`leaveChat`) and stores nothing. Messages from any other chat are dropped before anything else happens.
- **BOT-07.** If the group moves to a new id (`migrate_to_chat_id`), the bot stops sending and tells the owner in private which id to set.

### 10.3 Receiving messages

- **BOT-08.** `telegram_client.py` uses `httpx` with the fixed base `https://api.telegram.org`, no redirects, long polling: `getUpdates(offset, timeout=50, allowed_updates=["message","edited_message","callback_query","my_chat_member"])`. Telegram keeps updates for at most 24 hours, so a computer that sleeps overnight loses nothing.
- **BOT-09.** The address of each request contains the token. Set the loggers of `httpx` and `httpcore` to WARNING, and remove the token from every error text. A test starts the client with full logging and an error, and checks that the token does not appear.
- **BOT-10.** Errors: on HTTP 429 wait `retry_after` seconds; on network errors and 5xx wait 1, 2, 4 … up to 60 seconds; on 401 or 404 stop with a message; on 409 (a second copy is running, or the old connection of this one is not closed yet) try again for 60 seconds, then stop. One broken update is counted and skipped; it never stops the loop.
- **BOT-11.** `buffer.py` holds messages only in RAM: `ChatMessage` (RULE-01) plus the shown first name, `reply_to_sender` (from `reply_to_message.from.id`), the topic id and the media type. Captions count as text. Messages of bots are left out; a message sent as a channel or as an anonymous admin has the sender key `chat:<id>`. Commands to the bot and all ephemeral messages (`ephemeral_message_id` is set) are not stored. If the author of the answered message has opted out, `reply_to_sender` is stored as empty, and `/stop` also empties it in messages that are already in the buffer. `edited_message` replaces the text of a message that is in the buffer; an edit of any other message is ignored, so that a hidden or dropped message does not come back. Remove messages older than `BUFFER_DAYS` and the oldest ones above `BUFFER_MAX_MESSAGES`, at each new message and every 10 minutes.
- **BOT-12.** After a restart the buffer is empty. The digest says from when it remembers. Do not write texts to disk to avoid this (DEF-03).
- **BOT-13.** `state.py`: one SQLite file with the standard library, mode 0600, `secure_delete` on, with a version number and forward migrations. It holds numbers, never a text, name or username:

| Table | Columns | Kept |
|---|---|---|
| `people` | `user_id` key, `opted_out`, `helper`, `last_digest_message_id`, `previous_digest_message_id`, `last_digest_at`, `joined_at`, `updated_at` | until `/forget_me`; `opted_out` stays; `joined_at` always 14 days, also after `/forget_me` |
| `actions` | `id`, `at`, `kind`, `user_id` nullable, `message_id` nullable, `result`, `error_code` | 90 days |
| `removal_requests` | `user_id`, `at`, `done_at` | 90 days after `done_at` |
| `desk_cases` | see DESK-06 | 180 days |
| `settings` | `key`, `value` | always |
| `processed_updates` | `update_id`, `at` | 7 days |
| `pending_deletes` | `chat_id`, `message_id`, `due_at` | until the delete is due |
| `digest_sends` | `user_id`, `at` | 1 day |

On this branch, when a desk case is deleted after 180 days, the bot keeps only anonymous outcome counts for the hint and hold arms (how many known cases, how many were answered). Those counts have no question ids, message text or per-person data.

- **BOT-20.** Nobody sees more through the bot than in the chat. If `HISTORY_VISIBLE` is false:
  - a join event (`new_chat_members`) sets `joined_at` for that person, and their digest never starts before it;
  - if the bot missed updates (more than 24 hours without a successful `getUpdates`, or a restart), it empties the buffer, because it may have missed joins.

  A person without `joined_at` was a member before the buffer began, so no limit is needed. Check join events in the test group.
- **BOT-14.** Logs hold kinds, counts, error codes and the ids of rows in `actions`. No text, name, username, user id or token. Log the type of an exception, not its text or trace, because these can contain message text.

### 10.4 Commands

- **CMD-01.** Register them with `setMyCommands`, separately for the group, private chats and the owner. In the group mark them as ephemeral commands (`is_ephemeral`), so that the command itself does not disturb others.

| Command | Who and where | What it does |
|---|---|---|
| `/missed`, `/missed 24h`, `/missed 7d` | members; group and private chat | The digest (DIG-01). Accepts 1h to 72h and 1d to 14d |
| `/privacy` | everyone | SAFE-11 |
| `/stop` | members | Sets `opted_out`, deletes the person's messages from the buffer and their id from `desk_cases`, drops new ones on arrival. Confirms |
| `/resume` | members | Allows storing again. Only this command does so |
| `/forget_me` | members | Deletes the person's messages from the buffer, their rows in `actions`, and their id in `desk_cases`; empties their row in `people` except `opted_out` and `joined_at`; saves a removal request and tells the owner the numeric id. Answer: "Удалил ваши сообщения из памяти и записи о вас. Осталась только просьба к владельцу убрать вас из его личной копии истории (храню её 90 дней после выполнения), отметка /stop, если вы её ставили, и до 14 дней дата входа в чат, если вы вошли недавно." |
| `/panel` | owner, private | Posts the button for the pin (DLV-05) |
| `/start` | private chat | Short help; with the parameter `missed` the digest; with `privacy`, `stop` or `forget_me` only the fixed text of that command. Such a link never carries the command out, because anybody could post it |
| `/hide` | the author or an admin of the group, as a Reply to a message; the owner also in private as `/hide <link>` | Removes this message from the buffer |
| `/hide_sender <link>` | owner, private | Drops the sender of this message like `/stop` |
| `/helper_on`, `/helper_off` | members; only in phase 6 | Joins or leaves the helper list (DESK-08). Not built on this branch |
| `/removed <number>` | owner, private; also a button "Готово" under the notice about a request | Sets `done_at` of the removal request |
| `/status` | owner, private | Running since, buffer size and start, users of the digest in 7 days, errors |
| `/pause`, `/unpause` | owner; `/pause` also for admins of the group | Stops and restarts all sending. Paused is saved and survives a restart |

On this branch, while the bot is paused, `/start` and `/start missed` send nothing; `/start privacy`, `/start stop` and `/start forget_me` still send the matching privacy text.

On this branch `/help` answers like `/start` without a parameter, and group admins get their own menu with `/pause`. `/start stop` and `/start forget_me` show the result only when it is true for that person (opted out, or an open removal request); otherwise they say which command to send. A mistake in private (unknown command, plain text, wrong period) gets a short hint, at most one a minute per person. Unknown commands in the group get no answer; other hints there go only to the person, as an ephemeral or a private message.

- **CMD-02.** Limits: one digest per person per minute and 10 a day (J); in total at most 1 message a second and 20 a minute in the group. Requests above the limit get a short ephemeral notice, at most one a minute.
- **CMD-03.** After the computer slept, commands can arrive late. A `/missed` older than 10 minutes gets no answer. A button press has no time of its own, as far as known, and the date of the message with the button says nothing: the pinned button is always old. So always try to answer a press, and ignore Telegram's error for a press that is too old. All other commands always count, in the order they were sent, also after hours: whoever sent `/stop` must be left alone. Work through all waiting updates before the first digest is sent, so that a late `/stop` still counts.
- **CMD-04.** Special cases:

| Case | Rule |
|---|---|
| `/stop@OtherBot`, `/start@OtherBot` | Ignore. A command counts without a bot name or with this bot's name |
| Edited message | Never triggers a command |
| Forwarded message, a command inside a text | Never triggers a command |
| `/stop`, `/forget_me`, `/privacy` | Work for everybody, also for people who left, in private, and while the bot is paused. No membership check, no limit of uses for the action itself; only the confirmation is limited |
| `/resume`, `/missed`, `/helper_on` in private | Need the membership check of DLV-03 |
| Anonymous admin (`sender_chat` is this group) | May use `/pause` and `/hide`. Personal commands answer: "Напишите мне в личный чат." |
| Message sent as a channel | Personal commands are ignored, because the person is unknown. The owner can hide the channel with `/hide_sender <link>` |
| Who is an admin | `getChatAdministrators`, kept for 10 minutes. If the call fails: nobody except the owner |
| How a command is confirmed in the group | An ephemeral command in time: an ephemeral message (DLV-01). A plain command that is at most 10 minutes old: a Reply that says only "Готово. Подробности в личном чате", with a link to that chat (`?start=privacy`, `stop` or `forget_me`, CMD-01), deleted after 60 seconds. An ephemeral command that can no longer be answered, or any command older than 10 minutes: nothing in the group, because it would show hours later what the person did; send the confirmation to the private chat, and if Telegram refuses that, nothing |
| Paused | Messages are still received and stored. Only privacy commands and `/unpause` get an answer |

### 10.5 How the answer is delivered

- **DLV-01.** In the group, the digest is an ephemeral message (`sendMessage` with `ephemeral_message_parameters`). A bot without admin rights may send one only as an answer to one of two things, and within 15 seconds of it:
  1. **A button press.** Send `ephemeral_message_parameters = {callback_query_id}` and also call `answerCallbackQuery`.
  2. **An ephemeral command.** The incoming message then has `ephemeral_message_id` (and `message_id` 0). Send `reply_parameters = {ephemeral_message_id}` and `ephemeral_message_parameters = {receiver_user_id}`.

  A plain `/missed` without `ephemeral_message_id` is not enough: use DLV-02. The digest must be ready in under 2 seconds. Telegram does not guarantee delivery and shows the message only in the app where the person acted. The bot does not treat a lost message as an error (DIG-11).
- **DLV-02.** If the API refuses the ephemeral message after a button press, answer only with `answerCallbackQuery` and "Напишите мне /missed в личный чат"; if that is refused too, do nothing. Otherwise old presses would fill the group after the computer wakes up. After a plain `/missed`, or if the API refuses the ephemeral message after a typed `/missed`, send one short normal message, "Сводку увидите только вы", with two buttons: "Показать здесь" (callback `missed`, then DLV-01) and "Открыть в личном чате" (link `https://t.me/<bot>?start=missed`). Delete it after 60 seconds; a bot may delete its own messages in a group, as far as known. At most one such message in 5 minutes for the whole group; while one is visible, further plain commands get no answer. **Never send the digest itself as a normal message to the group.**
- **DLV-03.** In a private chat, first check that the person belongs to the group: `getChatMember` with status `creator`, `administrator`, `member`, or `restricted` with `is_member`. Telegram promises this method for other people only to admin bots. If the call fails or gives another status, do not show anything and answer: "Не могу проверить, что вы в чате. Нажмите кнопку или напишите /missed в самом чате." Never guess from old messages: a removed person must not read on. In the group itself no check is needed, because whoever can act there can read the chat.
- **DLV-04.** Send as HTML with every name and text escaped, `link_preview_options.is_disabled = true`, `disable_notification = true`. Links have the form `https://t.me/<username>/<message id>` for public groups and `https://t.me/c/<id without the leading -100>/<message id>` for private ones, with the topic id in between in forum groups.
- **DLV-05.** The easiest way in is a pinned button, because nobody has to know a command. The owner sends `/panel` in private; the bot shows the exact text and asks for a yes; then it posts one normal message in the group: "Давно не заходили? Нажмите, и я покажу, что вы пропустили. Ответ увидите только вы." with the button "Что я пропустил(а)?" (callback `missed`). The owner pins it. The message id is kept in `settings`; a second `/panel` replaces the old message. A press counts like `/missed` for all limits. Above the limit answer only with `answerCallbackQuery` and a text of at most 200 characters.

### 10.6 The digest

- **DIG-01.** In `chat_rules/digest.py`, `digest_start` finds where the missed part begins (DIG-02) and `build_digest` chooses what is shown (signatures in RULE-03). `community_bot/render.py` turns a `Digest` into HTML. No network, no clock, no state inside.
- **DIG-02.** Start of the missed part: with a period in the command, `now − period`; otherwise the later one of two points: the last message shown to them (DIG-11), and the end of their last active time. The last active time ends with their newest own message that was followed by at least 60 minutes without a message of theirs, counted up to now. So a person who comes back, writes a greeting and then asks still gets the whole missed part. If neither point exists, take the last 24 hours (J), and the text says so. BOT-20 can move the start later.
- **DIG-03.** Missed messages are all messages after the start that are not by the person. None: "Новых сообщений нет." Up to 15 (J): "Новых сообщений: N. Проще прочитать целиком" with a link to the first one. The last lines of DIG-08 belong to these two short forms as well. Otherwise the bot would say after a restart that nothing happened.
- **DIG-04.** Group the whole buffer with TALK-02 and the gap chosen by `talk_gap`, then keep the talks that have missed messages.
- **DIG-05.** Block 1, "Сейчас обсуждают": the 3 talks with the latest missed messages. For each: number of missed messages and people, time of the first one, then the first missed message, the one with the most Replies from others (only if it has at least one; the later one on a tie) and the last 3, without repeats, in order of time. Each line: first name, excerpt (TEXT-01, 120 characters), link.
- **DIG-06.** Block 2, "Ответы вам": Replies to the person's messages, newest first, at most 5. Use `reply_to_sender`, so that this also works when the original message is no longer in the buffer.
- **DIG-07.** Block 3, "Другие большие разговоры": talks with 10 or more missed messages and 3 or more people that are not in block 1; most people first, then most messages, then latest; at most 5. One line each: excerpt of the first missed message, number of messages and people, link.
- **DIG-08.** Last lines: how many talks and messages are not shown; "Без пропусков помню чат с <`buffer_since`>." when the missed part begins before `buffer_since`. It does so when no time limit of `Start` is at or after `buffer_since`, and the first message at or after `buffer_since` already counts as missed or there is none; "Показываю последние 24 часа. Больше: /missed 7d" for the last case of DIG-02; "Есть участники, чьи сообщения я не храню" when anyone has opted out. The bot does not say who.
- **DIG-09.** Telegram allows 4,096 characters after the tags are read. Count UTF-16 units of the visible text, so that an emoji counts as two. If it is longer than 3,900, shorten in this order until it fits: remove talks from block 3 from the end; shorten excerpts to 60 characters; keep 3 replies in block 2; remove the most answered message from block 1. After the last step the text always fits: at most 12 lines in block 1 and 3 in block 2, each with a name of 30 and an excerpt of 60 characters. Never cut inside a tag.
- **DIG-10.** The digest shows original words only. It never says what was decided, who was right, or how people felt.
- **DIG-11.** After a successful send, save the id of the newest message as `last_digest_message_id`, its former value as `previous_digest_message_id`, the time as `last_digest_at`, and one row in `actions`. A digest with a period in the command (`/missed 1h`) does not change these values, because it may skip older messages. If the same person asks again without a period within 60 minutes (J) after `last_digest_at`, calculate DIG-02 for the time `last_digest_at` instead of now, with `previous_digest_message_id` in place of the last message shown; empty means that this point does not exist. So a lost or closed message can be read again, together with what is new since then. With the present time, a greeting written before the first digest would become the new start, and the missed part would be lost. Such a repeat moves only `last_digest_message_id`; the former value and `last_digest_at` stay, so that the 60 minutes run out. The short forms of DIG-03 count as a digest, except when there was nothing new.
- **DIG-12.** Example with invented people:

```text
Пока вас не было: 40 сообщений, 8 человек.

Сейчас обсуждают
1) 12 сообщений, 4 человека, с 14:05
 Анна: Кто поедет на субботнюю тренировку? →
 Борис: Я могу взять троих на машине →
 Вера: Тогда выезжаем в 9 от метро →
2) …

Ответы вам
 Борис: Да, ключи у охраны →

Другие большие разговоры
 «Предлагаю поменять расписание…», 20 сообщений, 6 человек →

Не показано: 4 разговора, 16 сообщений.
```

### 10.7 Tests and rollout

- **BOT-15.** `test_community_bot.py` with an invented Telegram server (`httpx.MockTransport`) and a clock that the test controls, never a real network: all of 10.3 to 10.6; property tests that any mix of messages gives valid HTML below 4,096 characters; opt-out in the middle of a talk; `/forget_me` by a person who has just joined, with hidden history; a press of a pinned button that is days old; `/stop` that arrives hours late; `/hide` and a later edit; a second request within 60 minutes; restart, and a pause of 30 hours with older messages still in the buffer, with "Без пропусков помню чат с …" in all three forms; an ephemeral `/stop` that arrives late leaves nothing visible in the group; edited message; 429; second copy; wrong chat; a person who is no longer a member; every fallback of delivery.
- **BOT-16.** Rollout: (1) a test group with the owner and one or two people who agreed, for at least one week, with the checklist BOT-17; (2) the announcement (SAFE-09); (3) the real chat after the waiting time. The owner stays the only one who can start it.
- **BOT-17.** Checklist in the test group: another member does not see the digest, also on a phone and on the web; links open the right message; `/stop` works at once; a kicked member gets nothing in private; an old app version without ephemeral messages; bare domains, `@name` and `#tag` in an excerpt are not clickable (if they are, show excerpts inside `<code>`); `/pause` stops everything; the computer sleeps for an hour and the bot goes on; no text in the state file and in the logs.
- **BOT-18.** Rollback: `/pause`, stop the process, remove the bot from the group, delete the state file, revoke the token in BotFather.
- **BOT-19.** Commits: (1) client; (2) buffer and state; (3) text of the digest; (4) commands and delivery; (5) start checks and consent; (6) owner commands; (7) documents: `docs/community-bot.md` and the module table in `ARCHITECTURE.md`.

## 11. Phase 6: the open-question desk

**Status: private hints built but off until the owner consents. Public help not built.** The desk stays off unless `DESK_ENABLED` is true and G-DESK is recorded. `/helper_on` and posting in the chat are not implemented. G-PUBLIC can be recorded; nothing in the bot uses it yet.

### 11.1 Goal and gate

- **DESK-01.** Goal: a question that nobody answers reaches a person who may help. First only as a private hint to the owner. Gate: phase 5 has run for 4 weeks without a privacy problem, `desk_wait` passed, G-DESK is yes, and the second announcement of SAFE-14 is at least 7 days old.

### 11.2 Private hints

- **DESK-02.** A case starts when a message passes QUEST-01, has no Reply after 60 minutes, and the asker has not written in these 60 minutes. Look once a minute. Questions from 22:00 to 09:00 local time wait until 09:00 and are checked again then. At most 3 cases a day; the newest questions first. The limit is applied before anything else: only these 3 become cases, all others are stored with the arm `skipped` and are not part of any comparison.
- **DESK-03.** The owner gets a private message: excerpt, link, minutes since the question, and up to 3 names from HELP-01 ("недавно писали"). Buttons: "Позову сам(а)", "Уже решено", "Это не вопрос", "Не нужно". The owner writes to people personally. The bot does not write in the chat.
- **DESK-04.** People who sent `/stop` never appear in a hint, neither as asker nor as helper. The hint gives no reason about a person other than that they wrote recently.
- **DESK-05.** Calibration for the first 4 weeks: every case becomes a hint. Go on only if at least 60% of the hints are marked "Позову сам(а)" or "Уже решено" and at most 30% "Это не вопрос" (J). Otherwise switch the desk off.
- **DESK-06.** After that a coin flip decides for each case, before anything is sent: hint or no hint. Table `desk_cases`: `id`, `question_message_id`, `asked_at`, `arm` (`calibration`, `hint`, `hold`, `skipped`), `hinted_at`, `suggested_user_ids`, `owner_mark`, `answered_within_24h` (Reply by another person, nullable while unknown), `closed_at`. If the bot was not running for the full 24 hours, the case is marked unknown and left out.

### 11.3 Reading the result

- **DESK-07.** Compare the share of answered questions in both arms at the two look points stored in the desk protocol, and only then. At each look use a 97.5% interval. Do not look in between. If the interval still includes 0 at the second look, switch the desk off. On this branch a clearly negative result switches the desk off; a positive first look keeps the desk on and skips the second look; the owner is told each result and any switch-off. The stored protocol records those actions before the first case.

### 11.4 Public part

- **DESK-08.** Only after a positive DESK-07, G-PUBLIC and the third announcement of SAFE-14. The hint gets one more button, "Отправить в чат". The bot then replies to the question: "Вопрос ждёт ответа уже больше часа. Может, поможет кто-то из: …". It names only people who joined the helper list themselves (`/helper_on`, `/helper_off`). At most one a day. The owner sees the exact text before pressing the button. The bot never answers the question itself.
- **DESK-09.** Tests: a case starts and does not start; a late Reply closes it; night time; daily limit; opt-out after the start of a case; the coin flip is saved before sending; a button pressed by someone else does nothing; a button pressed twice.

## 12. Phase 7: search in public history (design only)

**Status: design only.**

- **HIST-01.** Do not build this without G-HIST. It is the safe answer to "the bot answers questions about the whole history" for members. Conditions: at least 10 different people used `/missed` in 4 weeks, at least 2 members asked for it, and a separate announcement about the search was posted.
- **HIST-02.** A third part, separate from both others: a small read-only file made by the owner from an archive in which excluded and opted-out people are missing. It holds only message id, time, first name, text and link. No reactions, reply numbers, portraits or statistics.
- **HIST-03.** `/find <слова>` searches words, not meaning, and shows up to 5 messages with 80 characters each and a link, only to the person who asked. No search by person, no counts, no "who said most about X", no answer written by a model. Searches are not logged. At most 5 a minute for one person.
- **HIST-04.** The text of old messages would then lie on disk where the bot can read it. This needs the owner's separate yes, encryption of the file or the disk, and a check of Telegram's developer terms, which forbid collecting large datasets. If members can find the same with Telegram's own search, do not build it.

## 13. Measuring

- **MEAS-01.** Private assistant: no claim that a step worked. One person has too few weeks to notice a normal effect (EVID-21). It is judged by whether the owner still uses it after 8 weeks and marks at least half of the accepted steps as done (J).
- **MEAS-02.** Digest: count from `actions`, without names: different people, uses, people who used it again after 7 days, fallbacks, errors. After 8 weeks, if fewer than 5 different people used it twice, offer the owner to switch it off (J). Ask members once in the chat whether it helps.
- **MEAS-03.** Do not run a coin flip for the digest at first. Write the sample size, the look dates and the action for each result before any later test (MEAS-05).
- **MEAS-04.** Community: look at COMM-01 every 4 weeks. Describe changes, do not explain them.
- **MEAS-05.** Before any test write down what is measured, how many cases are needed, when it is read and what is done with each result. Add it to the state file or the report before the first case.
- **MEAS-06.** Trust and respect are asked, not computed: at most twice a year, a voluntary and anonymous survey with the 8 questions of the Brief Sense of Community Scale [15]. It was tested on neighbourhoods, not chats, so compare only with the earlier answers of the same chat.

## 14. Running it

- **OPS-01.** The bot runs on a computer that the owner controls. If it sleeps longer than 24 hours, messages are lost; the digest then says from when it remembers without gaps. `buffer_since` is the moment from which the memory has no gaps: the time of the last start, or of waking up after a pause of more than 24 hours, or the date of the first message received then, if that is earlier. If older messages were removed because of the limits in BOT-11, it is the date of the oldest kept message, if that is later. To notice a pause, compare the time of the last successful `getUpdates` with the present time.
- **OPS-02.** The disk that holds the token and the state file must be encrypted, because Telegram's terms ask for encrypted storage. The bot does not check this; the owner confirms it once with G-BOT.
- **OPS-03.** The token lies in the environment or in `~/.hetaira-community-bot/.env` with mode 0600. If it leaks: revoke it in BotFather, set a new one, look at `actions`.
- **OPS-04.** A bot problem that shows a message to the wrong person: `/pause`, tell the owner, tell the affected people, write down what happened without private text, fix it with a test, and only then `/unpause`.
- **OPS-05.** Weekly routine of the owner: export JSON, import it into the same new corpus, open "Мой план". This keeps messages that members deleted later (SAFE-07). An owner who does not want that imports into a fresh corpus, uses ASSIST-10, runs the replay test again (REPLAY-08) and deletes the old one. Adding one message to a large archive can take noticeable time on SQLite.
- **OPS-06.** Check Telegram's page of API changes before phase 5 starts. This plan follows Bot API 10.5.

## 15. Law and Telegram's rules

- **LAW-01.** This is a reading of the rules, not legal advice. This plan uses US and global rules.

| Rule | What it says | What follows |
|---|---|---|
| US federal wiretap law, 18 USC 2511(2)(d) [31] | Access is allowed when one participant agrees, unless the purpose is a crime or a civil wrong | The owner is a participant. Never use the archive to harm someone |
| California Penal Code 632 [32] | Confidential conversations need everyone's consent. Unclear for group chats | The announcement and the opt-out |
| Bot disclosure: California B&P 17941 [33], Maine [34], Utah [35] | Cover sales, elections, trade or suppliers. A later change in Utah was not confirmed | The bot is open anyway (PRIN-03) |
| California privacy law [36] | Covers companies above certain sizes | Does not apply to a private person |
| Telegram's developer terms [37] | Collect only what is needed, privacy policy, delete on request, store encrypted, no unsolicited messages, no large datasets, no training of models | BOT-11 to BOT-14, SAFE-05 to SAFE-11, HIST-04 |
| The operator's own data-protection law | Applies as well. Private use is often excepted; a bot for a whole chat may not be | The owner checks this before G-BOT |

- **LAW-02.** If the bot ever serves a business, sells something, or runs in other people's chats, check all of this again first.

## 16. Postponed, rejected, unknown

### 16.1 Postponed

| ID | What | Why, and when to look at it again |
|---|---|---|
| DEF-01 | Headlines or summaries written by a model | EVID-10. Again when a local model writes almost all invented and real talks, read by the owner, without a false fact, and copies no message. Every line then links to its messages, and code checks names, numbers and dates |
| DEF-02 | Model wording for the private assistant | Same condition. Facts stay visible beside the text, and goals are turned into neutral questions first |
| DEF-03 | Buffer on disk that survives a restart | Needs `cryptography` and the owner's yes. Again if restarts often empty the buffer |
| DEF-04 | WhatsApp: a second export of the same chat counts messages twice | `importers/whatsapp.py` uses the file name as chat id and the running number as message id. Fix with a chosen chat identity and ids made from the content, when the owner imports a second WhatsApp export |
| DEF-05 | Dates of joining from service events | Invited members appear in the export only by name, and a name must not be used as a key. Again if exports contain their ids |
| DEF-06 | Better talk grouping with a model for reply links | Studies report good results [38]. Again if `talk_gap` fails its decision rule on a new archive |
| DEF-07 | Changes of admin rights over time | Not in the export, as far as known. The current admins are visible in Telegram |
| DEF-08 | A place in "Моя позиция" for topics that get replies | Topics are words, not meanings, and most counts would be too small. Again if the owner asks for it |
| DEF-09 | More chats for one bot | One chat keeps the rules simple. Again after half a year without problems |

### 16.2 Rejected

| ID | What | Why |
|---|---|---|
| REJ-01 | Hidden participation, a bot that acts as a person, second accounts | When people find out, the trust is gone. Being exposed costs more trust than admitting it [11] |
| REJ-02 | Pressure or different treatment because of guessed personality | EVID-24, PRIN-04 |
| REJ-03 | A score or ranking of respect, influence or trust | Looks exact and means little; forbidden by the repository |
| REJ-04 | Automatic greetings and awards | No effect in large tests [3], [21] |
| REJ-05 | A bot that answers first | PRIN-01 |
| REJ-06 | Automatic messages to quiet people, alerts about them | EVID-13 |
| REJ-07 | Helper ranking by topic | EVID-11 |
| REJ-08 | A weekly list of old open questions | EVID-09 |
| REJ-09 | Advice about the best time to write | EVID-19 |
| REJ-10 | Live or daily import of messages from the bot into Hetaira | Not needed, and it would mix the two parts |
| REJ-11 | Tools that write or send in the MCP server | PRIN-06 |
| REJ-12 | Cloud models by default | PRIN-07 |
| REJ-13 | Success claims from before and after | EVID-20 |
| REJ-14 | Flattery, staged support, use of weak points | STEP-03 |

### 16.3 Not checked

- **OPEN-01.** A fresh JSON export should be checked after OWNER-01 and before phase 2: whether it holds reactions with ids, how deleted accounts look, and whether it holds everybody's messages.
- **OPEN-02.** A newer database copy of an archive, if one exists, must be checked separately before its numbers are used.
- **OPEN-03.** Ephemeral messages were read about in the documentation, not tried. The page does not say in so many words that an ephemeral command arrives as a message with `ephemeral_message_id`; that is a reading of the field list. Test it first in the test group. If neither way of DLV-01 works for a bot without admin rights, the private chat (DLV-03) becomes the normal way.
- **OPEN-04.** Whether a given group is already a supergroup must be checked before the bot starts (BOT-05).
- **OPEN-05.** The question rule was not checked by reading messages. In phase 6 the button "Это не вопрос" measures it.
- **OPEN-06.** The projects in 16.4 were read only on their README pages. They were not installed or run.
- **OPEN-07.** A later Utah rule change and the operator's own data-protection law were not confirmed.

### 16.4 Other projects

Read on GitHub for ideas. Do not install or run them.

| Project | Idea taken | Not taken |
|---|---|---|
| [shionic/tg-summary-bot](https://github.com/shionic/tg-summary-bot) | A marker for what was already shown | Stores texts in SQLite |
| [barbashov/telegram_summarize_bot](https://github.com/barbashov/telegram_summarize_bot) | The marker moves only after delivery (DIG-11); list of allowed groups | Cloud models |
| [belaytzev/Telebrief](https://github.com/belaytzev/Telebrief) | Every point links to its message; no raw messages kept by default | Logs in as the user's own account |
| [Arkadiy915ggo/relay-assistant-bot](https://github.com/Arkadiy915ggo/relay-assistant-bot) | Periods in the command (`24h`, `7d`) | Compresses old messages into a "memory" |

## 17. Sources

Studies (for most of them only the abstract was read):

- [1] [Predicting Continued Participation in Newsgroups](https://consensus.app/papers/details/w:376ca492-e34e-4914-ae68-4c856e6ffa1b/) (Joyce et al., 2006)
- [2] [Centralized nucleation in online networks leads to high social inequality](https://consensus.app/papers/details/w:3b22aeb3-1e48-4af3-8500-c9dcfb02e285/) (Dover et al., 2018)
- [3] [French Wikipedia welcome messages](https://osf.io/z3hc8) (Matias et al., 2021), read through the [Signpost summary](https://signpost.news/2021-10-31/Recent_research)
- [4] [Evaluating the impact of the Wikipedia Teahouse](https://consensus.app/papers/details/w:107c70dc-c1fb-4a8e-8000-77e65cd55072/) (Morgan et al., 2018)
- [5] [The Effect of Bots on Human Interaction in Online Communities](https://consensus.app/papers/details/w:9547de82-f7f9-49ed-86b3-490ef273fd08/) (Safadi et al., 2024)
- [7] [When Should AI Chime In?](https://consensus.app/papers/details/w:fc7d2766-4130-4816-a318-ee067b5eec3c/) (Wang et al., 2026)
- [8] [TofuEval](https://consensus.app/papers/details/w:de6b6988-be97-4195-9313-9b33591414d7/) (Tang et al., 2024)
- [10] [Predicting the Big 5 personality traits from digital footprints](https://consensus.app/papers/details/w:b9b6ce36-ad11-4a8a-b6c2-9a5c306321b2/) (Azucar et al., 2017)
- [11] [The transparency dilemma](https://consensus.app/papers/details/w:0f560a37-4b14-44e0-881c-1b76e4e996b1/) (Schilke et al., 2025)
- [15] [A brief sense of community scale](https://consensus.app/papers/details/w:46ae0d8d-20eb-4785-a5f9-8cae6c50231a/) (Peterson et al., 2007)
- [17] [Taking up the mop](https://thoughtcrumbs.com/publications/wpadmins_CHI08_poster.pdf) (Burke and Kraut, 2008)
- [18] [The Emergence of Online Community Leadership](https://consensus.app/papers/details/w:aa029247-4a50-4bb3-822e-8cfc7dc9f3cc/) (Johnson et al., 2015)
- [19] [Two ways to the top](https://consensus.app/papers/details/w:067477f0-b1d7-4d46-9209-155e1666cd7b/) (Cheng et al., 2013)
- [21] [A field experiment with bots on Reddit](https://consensus.app/papers/details/w:1a70c365-20f5-4e91-bc9b-7a910762f17d/) (Oda et al., 2026)
- [23] [Extractive is not Faithful](https://consensus.app/papers/details/w:1b84dc0c-e815-496b-a7d9-f17581b57519/) (Zhang et al., 2023)
- [24] [Bot Among Us: Exploring User Awareness and Privacy Concerns About Chatbots in Group Chats](https://consensus.app/papers/details/w:87b1be94-d929-4047-acbd-679a32e83a84/) (Chou et al., 2026)
- [25] [Network Exchange Patterns in Online Communities](https://consensus.app/papers/details/w:0686b1d9-24b0-42ec-b37a-5e1c314eb518/) (Faraj et al., 2010)
- [26] [The when and how of planning: Meta-analysis of implementation intentions in 642 tests](https://consensus.app/papers/details/w:57e9dd59-a540-44e6-b1e8-0b8284c6ad06/) (Sheeran et al., 2024)
- [27] [SycEval: Evaluating LLM Sycophancy](https://consensus.app/papers/details/w:ef92e487-4492-4a47-b830-a1cd8645e3db/) (Fanous et al., 2025)
- [28] [Offline recommender system evaluation: Challenges and new directions](https://consensus.app/papers/details/w:3eec55c5-5b77-43f4-928b-5b216a5f58cc/) (Castells et al., 2022)
- [29] [signalbackup-tools issue 153](https://github.com/bepaald/signalbackup-tools/issues/153) and [Telegram-Archive issue 862](https://github.com/GeiserX/Telegram-Archive/issues/862), about empty names in exports
- [30] [Correction to "It doesn't hurt to ask"](https://consensus.app/papers/details/w:82a19300-e3e4-4157-a3ba-39af2e122d28/) (2025)
- [31] [18 U.S.C. 2511](https://www.law.cornell.edu/uscode/text/18/2511)
- [32] [California Penal Code 632](https://california.public.law/codes/penal_code_section_632)
- [33] [California Business and Professions Code 17941](https://california.public.law/codes/business_and_professions_code_section_17941)
- [34] [Maine Title 10, 1500-DD](https://legislature.maine.gov/statutes/10/title10sec1500-DD.html)
- [35] [Utah Code 13-77-103](https://le.utah.gov/xcode/Title13/Chapter77/C13-77-S103_2025050720250507.html)
- [36] [California privacy law, adjusted amounts](https://www.cppa.ca.gov/regulations/cpi_adjustment.html)
- [37] [Telegram bot developer terms](https://telegram.org/tos/bot-developers)
- [38] [Revisiting Thread Disentanglement in Technical Chat with Fine-Tuned LLMs and Graph-Based Clustering](https://consensus.app/papers/details/w:1e9a03c1-c7da-4118-a8e5-57e443fc6c93/) (Aselstyne et al., 2025)
- [39] [It Doesn't Hurt to Ask: Question-Asking Increases Liking](https://consensus.app/papers/details/w:f7f3029a-30eb-419e-80a4-427de4934997/) (Huang et al., 2017)

Telegram documentation: [Bot API](https://core.telegram.org/bots/api), [changes](https://core.telegram.org/bots/api-changelog), [bot FAQ](https://core.telegram.org/bots/faq), [message links](https://core.telegram.org/api/links), [export format](https://core.telegram.org/import-export).
