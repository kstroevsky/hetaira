---
name: community-bot-guardrails
description: >-
  Guardrails for changes to the public Telegram community bot in
  backend/src/community_bot: passive RAM ingestion, silence by default, rate
  and noise ceilings, and treating group text, names, quotes and callback
  payloads as untrusted data.
---

# Community bot guardrails

This bot is a silent, request-driven "what did I miss?" helper for one allowed
supergroup. It is not a conversational agent and not a userbot. Do not redesign
it. Follow `docs/community-assistant-plan.md` (PRIN-02, ARCH-02, SAFE-03,
BOT-*, CMD-*, DLV-*, DESK-*); `docs/community-bot.md` describes operation.
Check the live Bot API pages before changing method names, fields or limits.

Bot modules live in `backend/src/community_bot/`, shared rules in
`backend/src/chat_rules/`. The bot never imports the archive app
`prometheus_observatory`, and the app never imports the bot (ARCH-02,
checked by `backend/tests/test_component_boundaries.py`).

## 1. Passive ingestion

- Store only messages from `ALLOWED_CHAT_ID`. Messages from other groups are
  dropped before storage. If the bot is added to another group or channel, it
  calls `leaveChat`. Private chats run commands and are never buffered.
- Keep a bounded RAM window: `BUFFER_DAYS` (at most 14) and
  `BUFFER_MAX_MESSAGES`. Trim on each stored message and every 10 minutes
  while the bot runs. After a restart the buffer is empty on purpose (BOT-12). Never
  write message texts, names or usernames to disk or logs.
- There is one window for the whole chat, because the digest covers the whole
  chat. Tag the topic from `message_thread_id` only when `is_topic_message`
  is set. Talks never mix forum topics (`group_talks` in
  `backend/src/chat_rules/talks.py`).
- Do not buffer bots, service events (`SERVICE_KEYS`), commands to this bot,
  ephemeral messages, or senders who opted out or were hidden. Posts sent on
  behalf of a chat are kept under the key `chat:<id>`. When the Bot API adds
  service fields, add them to `SERVICE_KEYS`.
- Delivery is at least once. Handled `update_id` values are kept in
  `processed_updates` for 7 days; a repeat only refills the RAM buffer. The id
  is recorded after handling. An update that queued a digest is recorded only
  after that digest was delivered or dropped and its marks are saved, so a
  crash in the middle can still repeat it. Keep new side effects safe to repeat.
- Files: `buffer.py`, `state.py`, `telegram_client.py`, `__main__.py`,
  `handlers.py`.

## 2. Silence by default

- Speak in the group only when a member asks (a command or the pinned button)
  or the owner confirmed the exact message with `/panel`. Do not answer
  questions in the chat: the public part behind G-PUBLIC is not built.
- Ordinary group chatter is stored and not answered. Unknown commands in the
  group get no answer, because they may be meant for another bot.
- In a private chat an unknown command or plain text gets a short fixed hint.
  Hints about mistakes never repeat the user's input.
- A `/missed` older than 10 minutes stays silent. While paused, only
  `/privacy`, `/stop`, `/forget_me`, their `/start` links and `/unpause` get
  an answer; `/hide` still works silently.
- Messages the recipient did not ask for go only to the owner's private chat:
  removal requests, a moved or lost chat, and the desk. Desk hints need
  `DESK_ENABLED` and G-DESK, a question left unanswered for 60 minutes, no
  pause and no night hours (22:00 to 09:00), with at most 3 cases a day.
- Do not add heartbeat posts, welcomes or unsolicited group commentary.
- Files: `handlers.py`, `desk.py`, `__main__.py`.

## 3. Rate and noise ceilings

- Telegram: in a group, bots cannot send more than 20 messages per minute
  (https://core.telegram.org/bots/faq). CMD-02: one digest per person per
  minute and 10 a day; in the group 1 message a second and 20 a minute.
- Route group sends through `_allow_group_send` and count them, ephemeral
  ones included. Today the owner's `/panel` post is outside that count, and
  an ephemeral limit notice skips the one-second gap but not the minute cap.
- Per-person digest times survive a restart in `digest_sends`. Private
  confirmations are limited to one a minute per person and command, so
  `/resume` after `/stop` and `/unpause` after `/pause` are still confirmed.
  Limit notices and hints are each limited to one a minute per person.
- When the group minute cap is full, a button press is answered with
  `answerCallbackQuery` and a plain or ephemeral command gets the private
  limit notice. Do not post another group message for that miss.
- A privacy, `/resume` or `/unpause` confirmation refused by a chat hold is
  kept in RAM and sent once after the hold ends, only if that is still within 10 minutes and the action
  is still true.
- Never post the digest as a normal group message. Use ephemeral messages:
  `ephemeral_message_parameters.callback_query_id`, or `receiver_user_id`
  with `reply_parameters.ephemeral_message_id`, within 15 seconds. Answer
  every callback once. Register group commands with `is_ephemeral`.
- A plain `/missed` gets the short fallback with two buttons, at most once in
  5 minutes, deleted after 60 seconds. A plain command is confirmed with a
  neutral reply that is also deleted after 60 seconds.
- Keep personal and error feedback out of the public timeline. Use the
  ephemeral or private channel. A command older than 10 minutes must not
  reveal in the group what someone did.
- For an anonymous admin, `from` is a placeholder account. Never address it.
  A plain personal command gets the fixed answer to write in private; an
  ephemeral personal command gets none.
- Public answers to a command in a forum topic carry its `message_thread_id`.
- Keep `disable_notification` on and link previews off. On 429, `getUpdates`
  and other calls wait `retry_after`; `sendMessage` fails at once and holds
  that chat back. Send retries stop after about 15 seconds. After an
  uncertain send (`TelegramUncertain`) do not resend it or post the public
  fallback.
- A stop signal aborts only the long poll. A page already received is handled
  to the end and held digests are sent before its offset is confirmed. Never
  abort a send or skip updates on the way out: a confirmed update is gone, and
  it may be a `/stop`.
- Files: `handlers.py`, `state.py`, `telegram_client.py`, `__main__.py`.

## 4. Untrusted input

- The bot uses no language model. Still treat group text, names, titles,
  quotes, captions, forwards and callback payloads as untrusted data (plan
  section 4.2).
- Run a command only from a leading `bot_command` entity meant for this bot.
  Forwards, edits and `/cmd` inside a sentence never run a command.
  `/start stop` and `/start forget_me` only show text.
- Owner actions need the numeric owner id. Admins come from
  `getChatAdministrators`, never from a name or a callback claim. Private
  `/missed` and `/resume` need a `getChatMember` check.
- Escape HTML in every inserted name and text. Pass chat excerpts and names
  through `excerpt` or `safe_name` in `backend/src/chat_rules/text.py`, which
  disarm `@`, `#`, `$`, `/` and bare domains.
- A callback from a foreign chat, or an owner callback from another user,
  does nothing.
- Never add MTProto, a user session or history scraping.
- Files: `handlers.py`, `buffer.py`, `render.py`, `desk.py`.

## 5. Checking a change

Test against the invented Telegram server in
`backend/tests/test_community_bot*.py`, never with a real token. Run those
tests together with `backend/tests/test_chat_rules.py`,
`backend/tests/test_component_boundaries.py` and
`backend/tests/test_safety_texts.py`.
