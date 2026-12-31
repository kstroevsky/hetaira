# Public bot: «Что я пропустил?»

The public bot is a separate process. Members of one Telegram group ask it what they missed. The answer is visible only to the person who asked. There is no language model. The bot never opens Hetaira's archive, never takes a database address, and never talks to the MCP server.

## What it does

- Reads new messages of one allowed supergroup and keeps them in RAM for up to 14 days.
- Answers `/missed` with original excerpts and links, grouped into the talks that are going on now.
- Honours `/stop`, `/resume`, `/forget_me`, `/hide` and `/privacy`.
- Stays silent unless a member asks, or the owner approved the exact message.
- After G-DESK, may send the owner a private hint when a question stays unanswered. The bot still does not write in the chat.

A deleted Telegram message can stay in a digest until it is hidden or too old, because Telegram does not tell bots about deletions.

## Before a real token

Do not start the bot with a real token until all of the following are true:

1. Phase 4 safety work is done.
2. The `talk_gap` and `digest_shape` replay checks have passed on the new archive.
3. The owner has answered G-BOT with yes: the chat owner agrees, excerpts of this chat may go back to members of the same chat through Telegram, and the machine that will run the bot is named.
4. The privacy exception is written into `AGENTS.md` (rule 1, Privacy & Local-Only Boundary) and into `ARCHITECTURE.md`, after the owner has seen the wording. That exception is **not** in `AGENTS.md` yet. Add it only after that approval.

Until then the process refuses to run without a recorded G-BOT:

```bash
PYTHONPATH=backend/src python -m community_bot --record-consent G-BOT
```

The command asks for a yes and stores the date in the state file. `G-DESK` must be recorded before the desk can send a private hint, and only after phase 5 has run for 4 weeks without a privacy problem, `desk_wait` has passed, and the second announcement is at least 7 days old. `G-PUBLIC` is for the later public desk part, which is not built.

## Telegram setup

1. Create the bot with BotFather.
2. Switch group privacy mode off (`/setprivacy`, Disable). A change of privacy mode works after the bot is removed and added again.
3. Set the privacy text and the profile text from `community_bot.texts_ru`.
4. Add the bot to the group. Give it **no** admin rights.
5. Prefer a supergroup with visible history for new members.

## Settings

Prefix `COMMUNITY_BOT_`. Values come from the environment or from `~/.hetaira-community-bot/.env` with mode 0600. Do not use the repository `.env`: it belongs to Hetaira and may hold a database address.

| Name | Meaning | Default |
|---|---|---|
| `TOKEN` | Secret; never printed | required |
| `ALLOWED_CHAT_ID` | The one chat | required |
| `OWNER_USER_ID` | Numeric id of the owner | required |
| `STATE_PATH` | Absolute path of the state file | `~/.hetaira-community-bot/state.db` |
| `TALK_GAP_MINUTES` | Gap for grouping talks | 10 |
| `HISTORY_VISIBLE` | Do new members see old messages? | required |
| `BUFFER_DAYS` | 1 to 14 | 14 |
| `BUFFER_MAX_MESSAGES` | Upper limit | 5000 |
| `TIMEZONE` | Name for shown times | `UTC` |
| `DIGEST_ENABLED` | Digest switch | true |
| `DESK_ENABLED` | Private open-question hints to the owner | false |
| `OWNER_NAME` | Name shown in `/privacy` and the profile text | required to start |
| `ANNOUNCEMENT_DATE` | Date written in the announcement as the objection deadline | required to start |

The committed texts keep the placeholders `[имя владельца]` and `[дата]`. Fill them only in the environment or in `~/.hetaira-community-bot/.env`. Do not put the owner's name or the announcement date into Git. The process refuses to start while a member-facing text still contains either placeholder.

The disk that holds the token and the state file must be encrypted. The bot does not check this; the owner confirms it with G-BOT.

## Start

```bash
PYTHONPATH=backend/src python -m community_bot
```

Each failed start check ends the program and changes nothing in the chat. G-BOT is checked before any Telegram call, so a missing yes never uses the token:

- G-BOT is recorded;
- `OWNER_NAME` and `ANNOUNCEMENT_DATE` are set, so `/privacy`, the profile text and the announcement no longer contain `[имя владельца]` or `[дата]`;
- the state file is readable, mode 0600, and not inside Git (a world-readable file is refused, not repaired);
- the bot can read all group messages, or it is an admin;
- the chat is a supergroup;
- no webhook is set;
- `HISTORY_VISIBLE` is set.

If the bot is added to another chat, it leaves and stores nothing. If the group moves to a new id, the bot stops sending and tells the owner which id to set.

## What is stored

Messages stay in RAM. After a restart the buffer is empty, and the digest says from when it remembers. Texts are not written to disk.

The state file holds numbers only: who pressed `/stop`, digest marks, digest send times for one day, join times for 14 days, command actions for 90 days, removal requests, desk cases for 180 days, processed update ids for 7 days, and pending deletes of short group replies. When a desk case is deleted after 180 days, the bot keeps only anonymous outcome counts for the hint and hold arms (how many known cases, how many were answered). Those counts have no question ids, message text or per-person data, so the 180-day limit and the later look after 172 cases can both hold. Logs hold kinds, counts, error codes and action row ids. They do not hold message text, names, usernames, user ids or the token.

The desk stays off unless `DESK_ENABLED` is true and G-DESK is recorded. Before that, phase 5 must have run for 4 weeks without a privacy problem, the `desk_wait` replay check must have passed, and the second announcement must be at least 7 days old. It looks once a minute, waits 60 minutes, holds night questions until 09:00, and opens at most three cases a day. Hints go only to the owner, with buttons to mark the case. After 4 weeks of calibration the desk continues only if at least 60% of hints are marked useful and at most 30% are marked as not a question; otherwise it switches off and tells the owner. After calibration it compares hint and hold arms after 86 cases and, if needed, after 172, using a 97.5% interval. A clearly negative result switches the desk off. A positive first look keeps the desk on and skips the second look. If the second look still includes zero, the desk switches off. The owner is told each result and any switch-off. The stored protocol records those actions before the first case. The public part (`/helper_on`, posting in the chat) is not built: it waits for a positive desk result, G-PUBLIC, and the third announcement.

## Commands

Members: `/missed`, `/missed 24h`, `/missed 7d`, `/privacy`, `/stop`, `/resume`, `/forget_me`, `/hide` as a reply to their own message, `/start` and `/help` in private.

In private, an unknown command, plain text or a wrong `/missed` period gets a short hint, at most one a minute per person. In the group unknown commands get no answer, and hints about `/missed` or `/hide` go only to the person, as an ephemeral or a private message.

Owner, in private: `/panel`, `/status`, `/pause`, `/unpause`, `/hide <link>`, `/hide_sender <link>`, `/removed <number>`. Those owner commands are registered for the owner's private chat. `/pause` also works for group admins, including an anonymous admin, and appears in the admins' command menu. While the bot is paused, `/start` sends only the privacy texts; `/start missed` does not send a digest.

In the group the digest is an ephemeral message. A plain `/missed` never posts the digest itself to the group. In private the bot first checks that the person is still a member.

## Rollback

`/pause`, stop the process, remove the bot from the group, delete the state file, revoke the token in BotFather.

## Test-group checklist

Do not put the bot in the real chat until a test group with the owner and one or two people who agreed has run for at least one week. The owner stays the only one who can start it. In that group, check:

- another member does not see the digest, also on a phone and on the web;
- links open the right message;
- `/stop` works at once;
- a kicked member gets nothing in private;
- an old app version without ephemeral messages;
- bare domains, `@name` and `#tag` in an excerpt are not clickable (if they are, show excerpts inside `<code>`);
- `/pause` stops everything;
- the computer sleeps for an hour and the bot goes on;
- no text in the state file and in the logs.

These checks need a real Telegram test group. They have not been run. Automated tests never used a real token and never contacted `api.telegram.org`.

## Tests

```bash
PYTHONPATH=backend/src python -m pytest -q backend/tests/test_community_bot.py backend/tests/test_component_boundaries.py
```

Tests use an invented Telegram server (`httpx.MockTransport`) and a clock the test controls. They never use a real token and never contact `api.telegram.org`.
