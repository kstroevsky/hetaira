# Private assistant: «Мой план»

The private assistant is for the owner of this Hetaira installation. It reads the imported archive, never posts to the chat, and never sends a message. There is no language model. Every number stays on this machine.

Open **Участники**, then **Мой план**. The same panel opens from **Это я** on a participant portrait. The address bar may hold `plan=1`. It never holds a name, a goal text, or a step note.

The plan screen was checked in a real browser on invented data. That check did not open a private archive.

## First visit

If this corpus has no profile, the panel asks who you are:

- search and pick yourself;
- keep confirmed linked accounts together, or not;
- confirm the people who should stay out of the counts (names that end in «bot» or «бот» are only a suggestion);
- set the time zone used for the week.

If another corpus already has a plan, the same empty state can copy the profile, goals, steps and confirmed account links into this corpus. People are matched by their external id. If your own account is missing in the new corpus, nothing is copied.

The removal checklist on **Корпусы** points here: after a new JSON import, open **Мой план** in the new corpus and copy the plan from the old one.

## What the panel shows

The order is fixed:

1. Date of the last message, and warnings. An archive older than two weeks says so. If the replay file is missing, the panel says that the check on past data has not been run for this archive.
2. This week's steps, at most three, each in the form «Если …, то я …». A caution is visible without a click. Other reasons open on click. You can accept, skip, mark done, pick a candidate, write the shared-work text, or leave a note.
3. One active goal. Closing it is manual. A closed goal cannot be opened again.
4. Your position over the last 28 days of the archive, next to the earlier 28 days. A share is shown only with enough cases. Group values appear only when enough other people wrote. There is no ranking and no score of respect.
5. Which kinds of messages usually get more attention in this chat, with your own counts beside them. Attention is not respect, and a link in past data is not a cause.
6. Signs of the community, without names.
7. Earlier steps.

Three weekly counts sit next to the steps for eight weeks. They can move on their own. They do not show that a step worked.

## HTTP

All routes live under `/api/corpora/{corpus_id}/assistant`:

| Method and path | Role |
|---|---|
| `GET/PUT/DELETE /profile` | Who you are. Missing profile: 404 `assistant_profile_missing` with `suggested_ignored` |
| `POST /copy-from` | Copy from another corpus of the same chat |
| `GET /report?snapshot_id=` | Position, pattern, community signs, warnings |
| `GET/POST /goals`, `PATCH /goals/{id}` | One active goal |
| `POST /steps/plan`, `GET /steps?limit=`, `PATCH /steps/{id}` | Weekly steps |

Without a profile, the report and the weekly plan answer 409 `assistant_profile_missing`. Errors use `detail: {code, message}`.

## Replay file

`owner_report.py` reads `PROMETHEUS_ASSISTANT_REPLAY_PATH` (default `./backend/data/assistant_replay.json`). A missing, broken, or foreign file does not invent numbers. Names of new partners stay hidden until that check has passed for this archive.

The replay may read a real archive only after the owner gives G-DATA: read-only, numbers only. Record that yes in the report of the run:

```bash
backend/.venv/bin/python scripts/run_assistant_replay.py \
  --database-url <url> --corpus-id <id> --record-consent G-DATA \
  --out backend/data/assistant_replay.json
```

Pass `--ignore-participant` for each participant id that should stay out of person-level checks. SQLite files are opened read-only. The result holds counts and shares, never a name, text, title, participant id or message id.

## Owner steps that code cannot do

1. Export the chat again as JSON, without media, for the whole period. Check that the file holds other people's messages too.
2. After the data repair is in place, import that JSON into a **new** corpus. Do not merge it with an older HTML archive unless you decide otherwise.
3. Give G-DATA before the replay reads the new archive. After the run, read each decision row in the report.
4. Use **Мой план** for two weeks, then say whether the steps make sense.
5. Weekly: export JSON, import it into the same new corpus, open **Мой план**. An owner who does not want later-deleted messages kept imports into a fresh corpus, copies the plan, runs the replay again, and deletes the old corpus.
6. After eight weeks, judge the assistant by whether you still use it and mark at least half of the accepted steps as done. The numbers next to the steps do not show that a step worked.
7. Delete the old HTML corpus only after the new one is checked and the plan has been copied. Deleting it also deletes its account links and saved studies. Date slices stay.

Do not start the public bot from this document. That process has its own gates.

## MCP

The read-only tool `review_owner_plan` shows the same plan as facts. Start the MCP server with a local client only. See `docs/adaptive-mcp-observatory.md`.
