"""Start the public bot, record consent, or refuse to run."""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import UTC, datetime, timedelta
from typing import Any

from .buffer import Buffer
from .config import (
    BotSettings,
    SettingsError,
    ensure_private_dir,
    folder_inside_git,
    load_settings,
)
from .desk import tick as desk_tick
from .handlers import Bot
from .state import State
from .telegram_client import UPDATES_PAGE, TelegramClient, TelegramError, TelegramStop
from .texts_ru import unfilled_member_texts

GATES = ("G-BOT", "G-DESK", "G-PUBLIC")
PAUSE_GAP = timedelta(hours=24)
log = logging.getLogger("community_bot")


class Clock:
    def now(self) -> datetime:
        return datetime.now(tz=UTC)


def record_consent(settings: BotSettings, gate: str, *, confirm: str, clock: Clock) -> None:
    if gate not in GATES:
        raise SettingsError("unknown gate")
    if confirm.strip().lower() not in {"yes", "y", "да"}:
        raise SettingsError("consent was not given")
    state = State(settings.state_path)
    try:
        state.record_consent(gate, clock.now())
    finally:
        state.close()


def start_checks(
    settings: BotSettings,
    client: TelegramClient,
    state: State,
) -> dict[str, Any]:
    if state.consent_at("G-BOT") is None:
        raise SettingsError("record G-BOT with --record-consent G-BOT before using a token")
    if settings.desk_enabled and state.consent_at("G-DESK") is None:
        raise SettingsError("record G-DESK before enabling the desk")
    leftover = unfilled_member_texts(
        owner_name=settings.owner_name,
        announcement_date=settings.announcement_date,
    )
    if leftover:
        raise SettingsError(
            "fill OWNER_NAME and ANNOUNCEMENT_DATE in the bot settings; "
            "a member-facing text still contains a placeholder"
        )
    if folder_inside_git(settings.state_path):
        raise SettingsError("the state file must not sit inside Git")
    if state.path.exists() and state.file_mode() != 0o600:
        raise SettingsError("the state file must have mode 0600")
    me = client.call("getMe")
    if not isinstance(me, dict):
        raise SettingsError("getMe failed")
    chat = client.call("getChat", {"chat_id": settings.allowed_chat_id})
    if not isinstance(chat, dict) or chat.get("type") != "supergroup":
        raise SettingsError("turn the group into a supergroup, then start the bot again")
    webhook = client.call("getWebhookInfo")
    if isinstance(webhook, dict) and webhook.get("url"):
        raise SettingsError("a webhook is set; remove it before long polling")
    member = None
    bot_id = me.get("id")
    if isinstance(bot_id, int):
        try:
            member = client.call(
                "getChatMember",
                {"chat_id": settings.allowed_chat_id, "user_id": bot_id},
            )
        except TelegramError:
            member = None
    admin = isinstance(member, dict) and member.get("status") in {"administrator", "creator"}
    if not me.get("can_read_all_group_messages") and not admin:
        raise SettingsError("switch group privacy mode off, then add the bot again")
    return {"me": me, "chat": chat}


def register_commands(client: TelegramClient, settings: BotSettings) -> None:
    group = [
        {"command": "missed", "description": "Что я пропустил", "is_ephemeral": True},
        {"command": "privacy", "description": "Что хранит бот", "is_ephemeral": True},
        {"command": "stop", "description": "Не хранить мои сообщения", "is_ephemeral": True},
        {"command": "resume", "description": "Снова хранить сообщения", "is_ephemeral": True},
        {"command": "forget_me", "description": "Удалить мои данные", "is_ephemeral": True},
        {"command": "hide", "description": "Скрыть сообщение", "is_ephemeral": True},
    ]
    private = [
        {"command": "missed", "description": "Что я пропустил"},
        {"command": "privacy", "description": "Что хранит бот"},
        {"command": "stop", "description": "Не хранить мои сообщения"},
        {"command": "resume", "description": "Снова хранить сообщения"},
        {"command": "forget_me", "description": "Удалить мои данные"},
        {"command": "start", "description": "Помощь"},
    ]
    owner = [
        *private,
        {"command": "panel", "description": "Кнопка для закрепа"},
        {"command": "status", "description": "Состояние бота"},
        {"command": "pause", "description": "Остановить ответы"},
        {"command": "unpause", "description": "Снова отвечать"},
        {"command": "hide", "description": "Скрыть сообщение по ссылке"},
        {"command": "hide_sender", "description": "Скрыть автора сообщения"},
        {"command": "removed", "description": "Отметить удаление из архива"},
    ]
    client.call(
        "setMyCommands",
        {
            "commands": group,
            "scope": {"type": "chat", "chat_id": settings.allowed_chat_id},
        },
    )
    client.call(
        "setMyCommands",
        {"commands": private, "scope": {"type": "all_private_chats"}},
    )
    client.call(
        "setMyCommands",
        {
            "commands": owner,
            "scope": {"type": "chat", "chat_id": settings.owner_user_id},
        },
    )


def build_bot(
    settings: BotSettings,
    client: TelegramClient,
    state: State,
    clock: Clock,
    me: dict[str, Any],
    chat: dict[str, Any],
) -> Bot:
    started = clock.now()
    last = state.get_setting("last_poll_at")
    buffer = Buffer(
        days=settings.buffer_days,
        max_messages=settings.buffer_max_messages,
        opted_out=state.sender_blocked,
        started_at=started,
    )
    if not settings.history_visible:
        missed = True
        if last:
            previous = datetime.fromisoformat(last)
            if previous.tzinfo is None:
                previous = previous.replace(tzinfo=UTC)
            missed = started - previous > PAUSE_GAP
        if missed:
            buffer.clear(now=started)
    bot = Bot(
        settings.as_config(),
        client,
        buffer,
        state,
        clock,
        bot_username=me.get("username") if isinstance(me.get("username"), str) else None,
        bot_id=me.get("id") if isinstance(me.get("id"), int) else None,
        chat_username=chat.get("username") if isinstance(chat.get("username"), str) else None,
        is_forum=bool(chat.get("is_forum")),
        started_at=started,
    )
    return bot


def poll_forever(bot: Bot, client: TelegramClient, state: State, clock: Clock) -> None:
    offset: int | None = None
    while not bot.stopped:
        updates = client.get_updates(offset)
        now = clock.now()
        if bot.last_poll_at is not None and now - bot.last_poll_at > PAUSE_GAP:
            if not bot.config.history_visible:
                bot.buffer.clear(now=now)
            elif bot.buffer.messages():
                first = bot.buffer.messages()[0]
                if first.at < bot.buffer.buffer_since:
                    bot.buffer.buffer_since = first.at
            bot.buffer.buffer_since = max(bot.buffer.buffer_since, now - PAUSE_GAP)
        # A full page may be followed by more waiting updates, such as a late /stop.
        waiting = len(updates) >= UPDATES_PAGE
        bot.desk_held = waiting
        bot.digest_held = waiting
        bot.handle_updates(updates)
        if not waiting:
            bot.flush_digests()
            desk_tick(bot)
        if updates:
            ids = [
                item.get("update_id")
                for item in updates
                if isinstance(item.get("update_id"), int)
            ]
            if ids:
                offset = max(ids) + 1
        bot.last_poll_at = now
        state.set_setting("last_poll_at", now.isoformat())
        bot.sweep()


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(prog="community_bot")
    parser.add_argument("--record-consent", choices=GATES)
    args = parser.parse_args(argv)
    try:
        settings = load_settings()
    except Exception:
        print("cannot read COMMUNITY_BOT_ settings", file=sys.stderr)
        return 2
    clock = Clock()
    if args.record_consent:
        print(f"Record {args.record_consent}? Type yes to confirm.")
        try:
            confirm = input()
        except EOFError:
            confirm = ""
        try:
            ensure_private_dir(settings.state_path.parent)
            record_consent(settings, args.record_consent, confirm=confirm, clock=clock)
        except SettingsError as error:
            print(str(error), file=sys.stderr)
            return 2
        print("saved")
        return 0
    token = settings.token_value()
    if not token:
        print("TOKEN is required", file=sys.stderr)
        return 2
    ensure_private_dir(settings.state_path.parent)
    state = State(settings.state_path)
    client = TelegramClient(token)
    try:
        info = start_checks(settings, client, state)
        register_commands(client, settings)
        bot = build_bot(settings, client, state, clock, info["me"], info["chat"])
        poll_forever(bot, client, state, clock)
    except (SettingsError, TelegramStop) as error:
        print(str(error), file=sys.stderr)
        return 2
    finally:
        client.close()
        state.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
