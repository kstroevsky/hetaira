"""Receive updates, run listed commands, and deliver answers."""

from __future__ import annotations

import html
import logging
import re
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from chat_rules.digest import build_digest, digest_start

from .buffer import Buffer, command_for_this_bot, is_service_event, sender_key
from .config import BotConfig
from .desk import default_coin, handle_mark
from .desk import tick as desk_tick
from .render import counted_messages, render
from .state import State
from .telegram_client import TelegramClient, TelegramError, TelegramUncertain
from .texts_ru import filled_privacy

log = logging.getLogger("community_bot")

HELP = (
    "Я бот этого чата. /missed — что вы пропустили. "
    "/privacy — что я храню. /stop — не хранить ваши сообщения. "
    "/resume — снова разрешить. /forget_me — удалить ваши сообщения из памяти и записи о вас."
)
WRITE_PRIVATE = "Напишите мне в личный чат."
NOT_MEMBER = (
    "Не могу проверить, что вы в чате. Нажмите кнопку или напишите /missed в самом чате."
)
NOT_MEMBER_RESUME = "Не могу проверить, что вы в чате. Напишите /resume в самом чате."
SEE_PRIVATE = "Сводку увидите только вы"
ASK_PRIVATE = "Напишите мне /missed в личный чат"
LIMIT_NOTICE = "Слишком часто. Подождите минуту."
DONE_GROUP = "Готово. Подробности в личном чате"
FORGET_TEXT = (
    "Удалил ваши сообщения из памяти и записи о вас. Осталась только просьба к владельцу "
    "убрать вас из его личной копии истории (храню её 90 дней после выполнения), отметка "
    "/stop, если вы её ставили, и до 14 дней дата входа в чат, если вы вошли недавно."
)
STOP_TEXT = "Больше не храню и не показываю ваши сообщения. Снова разрешить: /resume."
RESUME_TEXT = "Снова храню ваши сообщения для сводки."
STOP_HOW = (
    "Эта ссылка ничего не меняет. Чтобы я перестал хранить и показывать ваши сообщения, "
    "отправьте /stop."
)
FORGET_HOW = (
    "Эта ссылка ничего не меняет. Чтобы удалить ваши сообщения из памяти и записи о вас, "
    "отправьте /forget_me."
)
UNKNOWN_COMMAND = "Не знаю такой команды. Список команд: /help."
FREE_TEXT = "Я понимаю только команды. Список команд: /help."
BAD_PERIOD = "Не понял период. Можно от 1h до 72h или от 1d до 14d, например /missed 24h."
HIDDEN = "Скрыл это сообщение."
HIDE_HOW = "Ответьте командой /hide на своё сообщение в чате."
HIDE_FOREIGN = "Скрыть можно только своё сообщение."
HIDE_LINK = "Добавьте ссылку на сообщение: /hide и ссылка через пробел."
HIDE_SENDER_LINK = "Добавьте ссылку на сообщение автора: /hide_sender и ссылка через пробел."
HIDE_SENDER_MISSING = "Этого сообщения нет в памяти, поэтому я не знаю его автора."
REMOVED_HOW = "Добавьте номер из просьбы об удалении: /removed и номер через пробел."
PRIVACY_COMMANDS = {"privacy", "stop", "forget_me"}
OWNER_COMMANDS = {"panel", "hide_sender", "removed", "status", "pause", "unpause"}
PERIOD = re.compile(r"^(\d+)([hd])$")
MEMBER_OK = {"creator", "administrator", "member"}
ADMIN_TTL = timedelta(minutes=10)
DIGEST_GAP = timedelta(minutes=1)
DIGEST_DAY = 10
LATE = timedelta(minutes=10)
REPEAT = timedelta(minutes=60)
PLAIN_GAP = timedelta(minutes=5)
NOTICE_GAP = timedelta(minutes=1)
DELETE_AFTER = timedelta(seconds=60)


def _dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def parse_period(argument: str | None) -> timedelta | None | bool:
    if not argument:
        return None
    match = PERIOD.fullmatch(argument.strip())
    if not match:
        return False
    amount = int(match.group(1))
    unit = match.group(2)
    if unit == "h" and 1 <= amount <= 72:
        return timedelta(hours=amount)
    if unit == "d" and 1 <= amount <= 14:
        return timedelta(days=amount)
    return False


def parse_command(
    raw: dict[str, Any], bot_username: str | None
) -> tuple[str, str | None] | None:
    if raw.get("forward_origin") or raw.get("forward_date") or raw.get("forward_from"):
        return None
    if not command_for_this_bot(raw, bot_username):
        return None
    text = raw.get("text")
    if not isinstance(text, str):
        return None
    first, _, rest = text.partition(" ")
    name = first[1:].split("@", 1)[0].lower()
    argument = rest.strip() or None
    return name, argument


@dataclass
class DigestJob:
    user_id: int
    chat_id: int
    period: timedelta | None
    ephemeral_id: int | None
    callback_id: str | None
    private: bool
    command_at: datetime | None
    reply_to: int | None
    thread_id: int | None = None
    update_id: int | None = None


@dataclass
class HeldConfirm:
    user_id: int
    text: str
    kind: str
    queued_at: datetime


@dataclass
class Bot:
    config: BotConfig
    client: TelegramClient
    buffer: Buffer
    state: State
    clock: Any
    bot_username: str | None = None
    bot_id: int | None = None
    chat_username: str | None = None
    is_forum: bool = False
    started_at: datetime | None = None
    broken_updates: int = 0
    stopped: bool = False
    # A shutdown signal. Unlike ``stopped``, the page already received is still handled.
    stop_requested: bool = False
    _admins: set[int] = field(default_factory=set)
    _admins_at: datetime | None = None
    _digest_times: dict[int, list[datetime]] = field(default_factory=dict)
    _group_sends: list[datetime] = field(default_factory=list)
    _last_notice: dict[int, datetime] = field(default_factory=dict)
    _plain_until: datetime | None = None
    _deletes: list[tuple[int, int, datetime]] = field(default_factory=list)
    last_poll_at: datetime | None = None
    desk_coin: Any = default_coin
    desk_held: bool = False
    digest_held: bool = False
    send_uncertain: bool = False
    owner_commands_pending: bool = False
    _pending_digests: list[DigestJob] = field(default_factory=list)
    _deferred_updates: list[int] = field(default_factory=list)
    _held_confirms: list[HeldConfirm] = field(default_factory=list)
    _answered_callbacks: set[str] = field(default_factory=set)
    _last_private_confirm: dict[tuple[int, str], datetime] = field(default_factory=dict)
    _last_hint: dict[int, datetime] = field(default_factory=dict)
    _last_send_limited: bool = False

    def __post_init__(self) -> None:
        self._deletes = self.state.list_pending_deletes()

    def now(self) -> datetime:
        return self.clock.now()

    def _privacy_text(self) -> str:
        text = filled_privacy(
            owner_name=self.config.owner_name,
            announcement_date=self.config.announcement_date,
        )
        return html.escape(text, quote=False)

    def handle_updates(self, updates: list[dict[str, Any]]) -> None:
        for update in updates:
            try:
                self.handle_update(update, self._pending_digests)
            except Exception as error:
                self.broken_updates += 1
                action_id = self.state.log_action(
                    at=self.now(),
                    kind="broken_update",
                    result=type(error).__name__,
                )
                log.warning("broken_update id=%s kind=%s", action_id, type(error).__name__)
        if not self.digest_held:
            self.flush_digests()
        self.sweep()

    def flush_digests(self) -> None:
        jobs = self._pending_digests
        self._pending_digests = []
        deferred = self._deferred_updates
        self._deferred_updates = []
        finished: set[int] = set()
        for job in jobs:
            try:
                self._run_digest(job)
            except Exception as error:
                self.broken_updates += 1
                log.warning("digest_failed kind=%s", type(error).__name__)
                self.state.log_action(
                    at=self.now(),
                    kind="digest_failed",
                    result=type(error).__name__,
                    error_code=1,
                )
                continue
            if job.update_id is not None:
                finished.add(job.update_id)
        now = self.now()
        for update_id in deferred:
            if update_id in finished:
                self.state.mark_update(update_id, now)

    def handle_update(self, update: dict[str, Any], jobs: list[DigestJob]) -> None:
        if self.stopped:
            return
        update_id = update.get("update_id")
        duplicate = isinstance(update_id, int) and self.state.update_seen(update_id)
        if duplicate:
            self._reingest(update)
            return
        queued_before = len(jobs)
        try:
            if "my_chat_member" in update:
                self._on_membership(_dict(update.get("my_chat_member")))
                return
            if "callback_query" in update:
                self._on_callback(_dict(update.get("callback_query")), jobs)
                return
            if "edited_message" in update:
                edited = _dict(update.get("edited_message"))
                if self._chat_id(edited) == self.config.allowed_chat_id:
                    self.buffer.apply_edit(edited, now=self.now())
                return
            raw_message = update.get("message")
            if raw_message is None:
                return
            if not isinstance(raw_message, dict):
                raise ValueError("bad message")
            message = raw_message
            chat = _dict(message.get("chat"))
            chat_id = chat.get("id")
            migrate = message.get("migrate_to_chat_id")
            if isinstance(migrate, int) and chat_id == self.config.allowed_chat_id:
                self.stopped = True
                self._tell_owner(f"Чат переехал. Поставьте ALLOWED_CHAT_ID={migrate}.")
                return
            if chat.get("type") == "private":
                self._on_private(message, jobs)
                return
            if chat_id != self.config.allowed_chat_id:
                return
            self._on_group(message, jobs)
        finally:
            if isinstance(update_id, int):
                if len(jobs) > queued_before:
                    for job in jobs[queued_before:]:
                        job.update_id = update_id
                    self._deferred_updates.append(update_id)
                else:
                    self.state.mark_update(update_id, self.now())

    def _reingest(self, update: dict[str, Any]) -> None:
        if "edited_message" in update:
            edited = _dict(update.get("edited_message"))
            if self._chat_id(edited) == self.config.allowed_chat_id:
                self.buffer.apply_edit(edited, now=self.now())
            return
        raw_message = update.get("message")
        if not isinstance(raw_message, dict):
            return
        if self._chat_id(raw_message) == self.config.allowed_chat_id:
            self.buffer.add_telegram(
                raw_message, now=self.now(), bot_username=self.bot_username
            )

    def sweep(self) -> None:
        now = self.now()
        self.buffer.maybe_trim(now)
        self.state.cleanup(now)
        keep: list[tuple[int, int, datetime]] = []
        for chat_id, message_id, due in self._deletes:
            if now >= due:
                with suppress(TelegramError):
                    self.client.call(
                        "deleteMessage",
                        {"chat_id": chat_id, "message_id": message_id},
                    )
                self.state.drop_pending_delete(chat_id, message_id)
            else:
                keep.append((chat_id, message_id, due))
        self._deletes = keep
        self._resend_removal_notices()
        self._retry_held_confirms()
        desk_tick(self, now=now)
        self._remember_desk_askers()

    def _remember_desk_askers(self) -> None:
        for row in self.state.desk_cases():
            question_id = row["question_message_id"]
            if not isinstance(question_id, int):
                continue
            item = self.buffer.get(str(question_id))
            sender = None if item is None else item.message.sender
            if sender and sender.isdigit():
                self.state.set_desk_asker(int(row["id"]), int(sender))

    def _desk_ids_for(self, user_id: int) -> list[int]:
        self._remember_desk_askers()
        asked = [
            int(message.id)
            for message in self.buffer.messages()
            if message.sender == str(user_id) and message.id.isdigit()
        ]
        for question_id in self.state.desk_question_ids_for_asker(user_id):
            if question_id not in asked:
                asked.append(question_id)
        return asked

    def _on_membership(self, raw: dict[str, Any]) -> None:
        chat = _dict(raw.get("chat"))
        chat_id = chat.get("id")
        chat_type = chat.get("type")
        new = _dict(raw.get("new_chat_member"))
        status = new.get("status")
        if chat_id == self.config.allowed_chat_id and status in {"left", "kicked"}:
            self.stopped = True
            self._tell_owner("Бота исключили из чата. Проверьте ALLOWED_CHAT_ID.")
            return
        if (
            chat_id != self.config.allowed_chat_id
            and chat_type in {"group", "supergroup", "channel"}
            and status in {"member", "administrator", "restricted"}
        ):
            with suppress(TelegramError):
                self.client.call("leaveChat", {"chat_id": chat_id})

    def _on_group(self, message: dict[str, Any], jobs: list[DigestJob]) -> None:
        now = self.now()
        for member in message.get("new_chat_members") or []:
            if not isinstance(member, dict):
                continue
            user_id = member.get("id")
            if isinstance(user_id, int) and not self.config.history_visible:
                self.state.set_joined_at(user_id, now, now)
        self.buffer.add_telegram(message, now=now, bot_username=self.bot_username)
        self._note_desk_reply(message)
        parsed = parse_command(message, self.bot_username)
        if parsed is None:
            if message.get("reply_to_message") and _hide_reply(message):
                self._hide_from_reply(message)
            return
        name, argument = parsed
        self._dispatch(message, name, argument, jobs, private=False)

    def _on_private(self, message: dict[str, Any], jobs: list[DigestJob]) -> None:
        user_id = self._user_id(message)
        if (
            self.owner_commands_pending
            and user_id == self.config.owner_user_id
        ):
            self._retry_owner_commands()
        parsed = parse_command(message, self.bot_username)
        if parsed is None:
            if _is_free_text(message):
                self._hint(message, user_id, FREE_TEXT, private=True)
            return
        name, argument = parsed
        self._dispatch(message, name, argument, jobs, private=True)

    def _retry_owner_commands(self) -> None:
        from .__main__ import register_owner_commands

        try:
            register_owner_commands(self.client, self.config)
        except TelegramError:
            return
        self.owner_commands_pending = False

    def _dispatch(
        self,
        message: dict[str, Any],
        name: str,
        argument: str | None,
        jobs: list[DigestJob],
        *,
        private: bool,
    ) -> None:
        user_id = self._user_id(message)
        anonymous = self._anonymous_admin(message)
        channel = self._channel_sender(message)
        paused = self.state.paused()
        if name in PRIVACY_COMMANDS:
            if channel:
                return
            if anonymous:
                self._reply_text(message, WRITE_PRIVATE, private=private)
                return
            if user_id is None:
                return
            self._privacy_command(message, name, user_id, private=private)
            return
        if name in {"start", "help"}:
            if name == "help":
                argument = None
            if paused and argument not in PRIVACY_COMMANDS:
                return
            self._start(message, argument, jobs, private=private)
            return
        if paused and name not in {"unpause", "hide"}:
            return
        if channel:
            return
        if anonymous:
            if name == "pause":
                self._owner_or_admin(message, name, argument, user_id, private=private)
            elif name == "hide":
                self._hide_command(message, user_id, argument, private=private)
            elif name in {"missed", "resume"} or name in OWNER_COMMANDS:
                self._reply_text(message, WRITE_PRIVATE, private=private)
            return
        if user_id is None:
            return
        if name == "privacy":
            return
        if name == "resume":
            if private and not self._is_member(user_id):
                self._send_private(user_id, NOT_MEMBER_RESUME)
                return
            self.state.set_opted_out(user_id, False, self.now())
            self._confirm(
                message,
                user_id,
                RESUME_TEXT,
                private=private,
                start="privacy",
                kind="resume",
            )
            return
        if name == "missed":
            self._queue_missed(message, user_id, argument, jobs, private=private)
            return
        if name == "hide":
            self._hide_command(message, user_id, argument, private=private)
            return
        if name in OWNER_COMMANDS:
            self._owner_or_admin(message, name, argument, user_id, private=private)
            return
        if private:
            self._hint(message, user_id, UNKNOWN_COMMAND, private=True)

    def _privacy_command(
        self,
        message: dict[str, Any],
        name: str,
        user_id: int,
        *,
        private: bool,
    ) -> None:
        if name == "privacy":
            self._confirm(
                message,
                user_id,
                self._privacy_text(),
                private=private,
                start="privacy",
                kind="privacy",
            )
            return
        if name == "stop":
            self.state.set_opted_out(user_id, True, self.now())
            asked = self._desk_ids_for(user_id)
            self.buffer.drop_sender(str(user_id))
            self.state.close_desk_questions(asked, self.now())
            self.state.forget_desk_questions(asked, self.now())
            self.state.unlink_desk_asker(user_id, self.now())
            self.state.drop_desk_user(user_id)
            self._confirm(
                message, user_id, STOP_TEXT, private=private, start="stop", kind="stop"
            )
            return
        if name == "forget_me":
            asked = self._desk_ids_for(user_id)
            self.buffer.drop_sender(str(user_id))
            self.state.forget_desk_questions(asked, self.now())
            self.state.unlink_desk_asker(user_id, self.now())
            self.state.forget_person(user_id, self.now())
            newly_opened = self.state.add_removal_request(user_id, self.now())
            if newly_opened:
                self._notify_removal(user_id)
            self._confirm(
                message,
                user_id,
                FORGET_TEXT,
                private=private,
                start="forget_me",
                kind="forget_me",
            )

    def _start(
        self,
        message: dict[str, Any],
        argument: str | None,
        jobs: list[DigestJob],
        *,
        private: bool,
    ) -> None:
        user_id = self._user_id(message)
        if user_id is None:
            return
        if argument == "missed":
            self._queue_missed(message, user_id, None, jobs, private=True)
            return
        if argument == "privacy":
            self._send_private(user_id, self._privacy_text())
            return
        # The link follows a command in the group, but anybody can open it.
        if argument == "stop":
            done = self.state.opted_out(user_id)
            self._send_private(user_id, STOP_TEXT if done else STOP_HOW)
            return
        if argument == "forget_me":
            done = user_id in self.state.open_removal_ids()
            self._send_private(user_id, FORGET_TEXT if done else FORGET_HOW)
            return
        self._send_private(user_id, HELP)

    def _queue_missed(
        self,
        message: dict[str, Any],
        user_id: int,
        argument: str | None,
        jobs: list[DigestJob],
        *,
        private: bool,
    ) -> None:
        if not self.config.digest_enabled:
            return
        period = parse_period(argument)
        if period is False:
            self._hint(message, user_id, BAD_PERIOD, private=private)
            return
        sent_at = self._message_time(message)
        if sent_at is not None and self.now() - sent_at > LATE:
            return
        if private and not self._is_member(user_id):
            self._send_private(user_id, NOT_MEMBER)
            return
        if self.state.opted_out(user_id):
            self._tell_opted_out(message, user_id, private=private)
            return
        chat_id = self.config.allowed_chat_id if not private else user_id
        jobs.append(
            DigestJob(
                user_id=user_id,
                chat_id=chat_id,
                period=period if isinstance(period, timedelta) else None,
                ephemeral_id=_ephemeral_id(message),
                callback_id=None,
                private=private,
                command_at=sent_at,
                reply_to=message.get("message_id")
                if isinstance(message.get("message_id"), int)
                else None,
                thread_id=None if private else _topic_id(message),
            )
        )

    def _hint(
        self, message: dict[str, Any], user_id: int | None, text: str, *, private: bool
    ) -> None:
        """Explain a mistake to one person, never on the public timeline."""
        if user_id is None or self.state.paused():
            return
        now = self.now()
        sent_at = self._message_time(message)
        if sent_at is not None and now - sent_at > LATE:
            return
        last = self._last_hint.get(user_id)
        if last is not None and now - last < NOTICE_GAP:
            return
        self._last_hint[user_id] = now
        ephemeral_id = None if private else _ephemeral_id(message)
        if ephemeral_id is not None:
            self.send_uncertain = False
            if self._send_ephemeral(
                text, receiver_user_id=user_id, ephemeral_message_id=ephemeral_id
            ):
                return
            if self.send_uncertain:
                return
        self._send_private(user_id, text)

    def _tell_opted_out(
        self, message: dict[str, Any], user_id: int, *, private: bool
    ) -> None:
        if private:
            self._send_private(user_id, STOP_TEXT)
            return
        ephemeral_id = _ephemeral_id(message)
        if ephemeral_id is not None and self._send_ephemeral(
            STOP_TEXT,
            receiver_user_id=user_id,
            ephemeral_message_id=ephemeral_id,
        ):
            return
        self._send_private(user_id, STOP_TEXT)

    def _on_callback(self, raw: dict[str, Any], jobs: list[DigestJob]) -> None:
        data = raw.get("data")
        callback_id = raw.get("id")
        user = _dict(raw.get("from"))
        user_id = user.get("id")
        message = _dict(raw.get("message"))
        if not isinstance(callback_id, str) or not isinstance(user_id, int):
            self._answer_callback(callback_id if isinstance(callback_id, str) else None, None)
            return
        chat_id = _dict(message.get("chat")).get("id")
        if chat_id not in {self.config.allowed_chat_id, user_id}:
            self._answer_callback(callback_id, None)
            return
        if data == "missed":
            if self.state.paused() or not self.config.digest_enabled:
                self._answer_callback(callback_id, None)
                return
            if self.state.opted_out(user_id):
                self._answer_callback(callback_id, STOP_TEXT[:200])
                return
            if self.digest_held:
                self._answer_callback(callback_id, None)
            jobs.append(
                DigestJob(
                    user_id=user_id,
                    chat_id=self.config.allowed_chat_id,
                    period=None,
                    ephemeral_id=_ephemeral_id(message),
                    callback_id=callback_id,
                    private=False,
                    command_at=None,
                    reply_to=None,
                )
            )
            return
        if (
            isinstance(data, str)
            and data.startswith("removed:")
            and user_id == self.config.owner_user_id
        ):
            target = data.split(":", 1)[1]
            if target.isdigit():
                self.state.mark_removed(int(target), self.now())
            self._answer_callback(callback_id, "Готово")
            return
        if data == "panel_yes" and user_id == self.config.owner_user_id:
            self._post_panel()
            self._answer_callback(callback_id, "Готово")
            return
        if data == "panel_no" and user_id == self.config.owner_user_id:
            self._answer_callback(callback_id, "Отменено")
            return
        if isinstance(data, str) and data.startswith("desk:"):
            note = handle_mark(self, user_id, data)
            self._answer_callback(callback_id, note)
            return
        self._answer_callback(callback_id, None)

    def _run_digest(self, job: DigestJob) -> None:
        now = self.now()
        if self.state.paused() or not self.config.digest_enabled:
            if job.callback_id:
                self._answer_callback(job.callback_id, None)
            return
        if self.state.opted_out(job.user_id):
            if job.callback_id:
                self._answer_callback(job.callback_id, STOP_TEXT[:200])
                return
            if job.private:
                self._send_private(job.user_id, STOP_TEXT)
                return
            if job.ephemeral_id is not None and self._send_ephemeral(
                STOP_TEXT,
                receiver_user_id=job.user_id,
                ephemeral_message_id=job.ephemeral_id,
            ):
                return
            self._send_private(job.user_id, STOP_TEXT)
            return
        if not self._allow_digest(job.user_id, now):
            self._limit_notice(job)
            if job.callback_id:
                self._answer_callback(job.callback_id, LIMIT_NOTICE[:200])
            return
        if not job.private and not self._allow_group_send(now):
            if job.callback_id:
                self._answer_callback(job.callback_id, LIMIT_NOTICE[:200])
            else:
                self._private_limit_notice(job)
            return
        last_id, previous_id, last_at = self.state.digest_marks(job.user_id)
        repeat = (
            job.period is None
            and last_at is not None
            and now - last_at <= REPEAT
        )
        start_now = last_at if repeat and last_at is not None else now
        shown = previous_id if repeat else last_id
        joined = None
        if not self.config.history_visible:
            joined = self.state.joined_at(job.user_id)
        start = digest_start(
            self.buffer.messages(),
            str(job.user_id),
            start_now,
            period=job.period,
            last_shown_id=shown,
            joined_at=joined,
        )
        digest = build_digest(
            self.buffer.messages(),
            me=str(job.user_id),
            start=start,
            names=self.buffer.names(),
            reply_to_sender=self.buffer.reply_to_sender(),
            buffer_since=self.buffer.buffer_since,
            opted_out=self.state.any_opted_out(),
            gap=self.config.talk_gap,
        )
        html = render(digest, self._link, self._when)
        sent = self._deliver_digest(job, html)
        if job.callback_id:
            self._answer_callback(job.callback_id, None)
        if not sent:
            return
        newest = self._newest_id()
        if digest.kind != "none":
            self.state.save_digest(
                job.user_id,
                newest_id=newest,
                now=now,
                repeat=repeat,
                period=job.period is not None,
            )
            self.state.log_action(
                at=now,
                kind="digest",
                user_id=job.user_id,
                message_id=newest,
                result=digest.kind,
            )
        self._digest_times.setdefault(job.user_id, []).append(now)
        self.state.record_digest_send(job.user_id, now)

    def _deliver_digest(self, job: DigestJob, html: str) -> bool:
        if job.private:
            return self._send_html(job.user_id, html)
        if job.callback_id:
            ok = self._send_ephemeral(
                html,
                callback_query_id=job.callback_id,
                receiver_user_id=job.user_id,
            )
            if ok:
                return True
            if self.send_uncertain:
                return False
            self._answer_callback(job.callback_id, ASK_PRIVATE)
            return False
        if job.ephemeral_id is not None:
            ok = self._send_ephemeral(
                html,
                ephemeral_message_id=job.ephemeral_id,
                receiver_user_id=job.user_id,
            )
            if ok:
                return True
            if self.send_uncertain:
                return False
        self._plain_fallback(job.thread_id)
        return False

    def _plain_fallback(self, thread_id: int | None = None) -> None:
        now = self.now()
        if self._plain_until is not None and now < self._plain_until:
            return
        if not self._allow_group_send(now):
            return
        username = self.bot_username or "bot"
        result = self._send_html(
            self.config.allowed_chat_id,
            SEE_PRIVATE,
            thread_id=thread_id,
            reply_markup={
                "inline_keyboard": [
                    [
                        {"text": "Показать здесь", "callback_data": "missed"},
                        {
                            "text": "Открыть в личном чате",
                            "url": f"https://t.me/{username}?start=missed",
                        },
                    ]
                ]
            },
        )
        if result and isinstance(result.get("message_id"), int):
            due = now + DELETE_AFTER
            self._deletes.append(
                (self.config.allowed_chat_id, result["message_id"], due)
            )
            self.state.save_pending_delete(
                self.config.allowed_chat_id, result["message_id"], due
            )
            self._plain_until = now + PLAIN_GAP
            self._group_sends.append(now)

    def _send_ephemeral(
        self,
        html: str,
        *,
        receiver_user_id: int,
        callback_query_id: str | None = None,
        ephemeral_message_id: int | None = None,
    ) -> bool:
        payload: dict[str, Any] = {
            "chat_id": self.config.allowed_chat_id,
            "text": html,
            "parse_mode": "HTML",
            "disable_notification": True,
            "link_preview_options": {"is_disabled": True},
            "ephemeral_message_parameters": {"receiver_user_id": receiver_user_id},
        }
        if callback_query_id:
            payload["ephemeral_message_parameters"] = {"callback_query_id": callback_query_id}
        if ephemeral_message_id is not None:
            payload["reply_parameters"] = {"ephemeral_message_id": ephemeral_message_id}
            payload["ephemeral_message_parameters"] = {"receiver_user_id": receiver_user_id}
        now = self.now()
        if not self._allow_group_send(now, pace=html != LIMIT_NOTICE):
            return False
        self.send_uncertain = False
        try:
            self.client.call("sendMessage", payload)
            self._group_sends.append(now)
            return True
        except TelegramUncertain:
            self.send_uncertain = True
            self._log_send_error(None, uncertain=True)
            return False
        except TelegramError as error:
            self._log_send_error(error)
            return False

    def _send_html(
        self,
        chat_id: int,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
        reply_to: int | None = None,
        thread_id: int | None = None,
        retry_if: Any = None,
    ) -> dict[str, Any] | None:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_notification": True,
            "link_preview_options": {"is_disabled": True},
        }
        if thread_id is not None:
            payload["message_thread_id"] = thread_id
        if reply_markup:
            payload["reply_markup"] = reply_markup
        if reply_to:
            payload["reply_parameters"] = {"message_id": reply_to}
        self.send_uncertain = False
        self._last_send_limited = False
        try:
            result = self.client.call("sendMessage", payload, retry_if=retry_if)
        except TelegramUncertain:
            self.send_uncertain = True
            self._log_send_error(None, uncertain=True)
            return None
        except TelegramError as error:
            self._last_send_limited = error.error_code == 429 or error.status == 429
            self._log_send_error(error)
            return None
        return result if isinstance(result, dict) else None

    def _log_send_error(self, error: TelegramError | None, *, uncertain: bool = False) -> None:
        self.state.log_action(
            at=self.now(),
            kind="send_uncertain" if uncertain else "send_failed",
            result=None if error is None else type(error).__name__,
            error_code=1 if error is None else (error.error_code or error.status or 1),
        )

    def _send_private(self, user_id: int, text: str) -> bool:
        return self._send_html(user_id, text) is not None or self.send_uncertain

    def _send_confirm_private(self, user_id: int | None, text: str, kind: str) -> None:
        if user_id is None:
            return
        if not self._send_private(user_id, text):
            self._hold_confirm(user_id, text, kind)

    def _confirm(
        self,
        message: dict[str, Any],
        user_id: int | None,
        text: str,
        *,
        private: bool,
        start: str,
        kind: str = "confirm",
    ) -> None:
        now = self.now()
        sent_at = self._message_time(message)
        late = sent_at is not None and now - sent_at > LATE
        ephemeral_id = _ephemeral_id(message)
        if private:
            if user_id is not None and self._allow_private_confirm(user_id, now, kind):
                self._send_confirm_private(user_id, text, kind)
            return
        if ephemeral_id is not None:
            if (
                user_id is not None
                and not late
                and self._send_ephemeral(
                    text, receiver_user_id=user_id, ephemeral_message_id=ephemeral_id
                )
            ):
                return
            self._send_confirm_private(user_id, text, kind)
            return
        if not late and self._allow_group_send(now):
            username = self.bot_username or "bot"
            link = f"https://t.me/{username}?start={start}"
            body = f'{DONE_GROUP}: <a href="{link}">открыть</a>'
            reply_to = message.get("message_id")
            result = self._send_html(
                self.config.allowed_chat_id,
                body,
                reply_to=reply_to if isinstance(reply_to, int) and reply_to > 0 else None,
                thread_id=_topic_id(message),
            )
            if result and isinstance(result.get("message_id"), int):
                due = now + DELETE_AFTER
                self._deletes.append(
                    (self.config.allowed_chat_id, result["message_id"], due)
                )
                self.state.save_pending_delete(
                    self.config.allowed_chat_id, result["message_id"], due
                )
                self._group_sends.append(now)
            self._send_confirm_private(user_id, text, kind)
            return
        self._send_confirm_private(user_id, text, kind)

    def _reply_text(self, message: dict[str, Any], text: str, *, private: bool) -> None:
        user_id = self._user_id(message)
        if private and user_id is not None:
            self._send_private(user_id, text)
            return
        if user_id is not None:
            self._confirm(message, user_id, text, private=False, start="privacy")
            return
        if not self._anonymous_admin(message):
            return
        if _ephemeral_id(message) is not None:
            # The sender is a placeholder account, so there is nobody to address.
            return
        now = self.now()
        if not self._allow_group_send(now):
            return
        reply_to = message.get("message_id")
        result = self._send_html(
            self.config.allowed_chat_id,
            text,
            reply_to=reply_to if isinstance(reply_to, int) and reply_to > 0 else None,
            thread_id=_topic_id(message),
        )
        if result:
            self._group_sends.append(now)

    def _hide_command(
        self,
        message: dict[str, Any],
        user_id: int | None,
        argument: str | None,
        *,
        private: bool,
    ) -> None:
        if private:
            if user_id != self.config.owner_user_id:
                self._hint(message, user_id, HIDE_HOW, private=True)
                return
            target = _id_from_link(argument)
            if not target:
                if not self.state.paused():
                    self._send_private(user_id, HIDE_LINK)
                return
            self._remember_hidden_reply(target)
            self.buffer.hide(target)
            if not self.state.paused():
                self._send_private(user_id, HIDDEN)
            return
        reply = _dict(message.get("reply_to_message"))
        if reply.get("forum_topic_created"):
            # Telegram attaches the start of the topic to every message inside it.
            reply = {}
        target_id = reply.get("message_id")
        author = sender_key(reply)
        if not isinstance(target_id, int):
            self._hint(message, user_id, HIDE_HOW, private=False)
            return
        allowed = self._anonymous_admin(message) or (
            user_id is not None
            and (
                author == str(user_id)
                or user_id == self.config.owner_user_id
                or user_id in self._admin_ids()
            )
        )
        if allowed:
            self._remember_hidden_reply(str(target_id))
            self.buffer.hide(str(target_id))
            if self.state.paused():
                return
            self._confirm(
                message,
                user_id,
                HIDDEN,
                private=False,
                start="privacy",
                kind="hide",
            )
            return
        self._hint(message, user_id, HIDE_FOREIGN, private=False)

    def _note_desk_reply(self, message: dict[str, Any]) -> None:
        if not self.config.desk_enabled:
            return
        reply = _dict(message.get("reply_to_message"))
        question_id = reply.get("message_id")
        if not isinstance(question_id, int):
            return
        sender = sender_key(message)
        asker = sender_key(reply)
        question = self.buffer.get(str(question_id))
        if question is not None and question.message.sender:
            asker = question.message.sender
        if sender is not None and sender == asker:
            return
        replied_at = self._message_time(message) or self.now()
        self.state.note_desk_reply(question_id, replied_at)

    def _remember_hidden_reply(self, message_id: str) -> None:
        if not self.config.desk_enabled:
            return
        item = self.buffer.get(message_id)
        if item is None or not item.message.reply_to:
            return
        question = self.buffer.get(item.message.reply_to)
        asker = None if question is None else question.message.sender
        if item.message.sender is not None and item.message.sender == asker:
            return
        if item.message.reply_to.isdigit():
            self.state.note_desk_reply(int(item.message.reply_to), item.message.at)

    def _hide_from_reply(self, message: dict[str, Any]) -> None:
        return None

    def _owner_or_admin(
        self,
        message: dict[str, Any],
        name: str,
        argument: str | None,
        user_id: int | None,
        *,
        private: bool,
    ) -> None:
        owner = user_id == self.config.owner_user_id
        admin = self._anonymous_admin(message) or (
            user_id is not None and user_id in self._admin_ids()
        )
        if name == "pause" and (owner or admin):
            self.state.set_paused(True)
            self._confirm(
                message,
                user_id,
                "Пауза. Ответы остановлены.",
                private=private,
                start="privacy",
                kind="pause",
            )
            return
        if name == "unpause" and owner:
            self.state.set_paused(False)
            self._confirm(
                message,
                user_id,
                "Снова отвечаю.",
                private=private,
                start="privacy",
                kind="unpause",
            )
            return
        if not owner or not private:
            if private:
                self._hint(message, user_id, UNKNOWN_COMMAND, private=True)
            return
        if name == "status":
            started = self.started_at or self.now()
            since = self.now() - timedelta(days=7)
            text = (
                f"Работает с {self._when(started)}. "
                f"В памяти {counted_messages(len(self.buffer))}"
                f" с {self._when(self.buffer.buffer_since)}. "
                f"Сводку за 7 дней открывали: {self.state.digest_users_since(since)}. "
                f"Ошибок: {self.state.error_count_since(since)}."
            )
            open_ids = self.state.open_removal_ids()
            if open_ids:
                listed = ", ".join(str(item) for item in open_ids)
                text = f"{text} Открытые просьбы об удалении: {listed}."
            self._send_private(self.config.owner_user_id, text)
            return
        if name == "panel":
            self._send_html(
                self.config.owner_user_id,
                (
                    "Давно не заходили? Нажмите, и я покажу, что вы пропустили. "
                    "Ответ увидите только вы.\nКнопка: Что я пропустил(а)?"
                ),
                reply_markup={
                    "inline_keyboard": [
                        [
                            {"text": "Да", "callback_data": "panel_yes"},
                            {"text": "Нет", "callback_data": "panel_no"},
                        ]
                    ]
                },
            )
            return
        if name == "hide_sender":
            target = _id_from_link(argument)
            if not target:
                self._send_private(self.config.owner_user_id, HIDE_SENDER_LINK)
                return
            item = self.buffer.get(target) if target else None
            if item and item.message.sender:
                sender = item.message.sender
                asked = [
                    int(message.id)
                    for message in self.buffer.messages()
                    if message.sender == sender and message.id.isdigit()
                ]
                if sender.isdigit():
                    self.state.set_opted_out(int(sender), True, self.now())
                    self.state.drop_desk_user(int(sender))
                elif sender.startswith("chat:") and sender[5:].lstrip("-").isdigit():
                    self.state.hide_sender_id(int(sender[5:]), self.now())
                self.buffer.drop_sender(sender)
                self.state.close_desk_questions(asked, self.now())
                self._send_private(self.config.owner_user_id, "Скрыл сообщения этого автора.")
                return
            self._send_private(self.config.owner_user_id, HIDE_SENDER_MISSING)
            return
        if name == "removed":
            number = (argument or "").strip()
            if not (number.isascii() and number.isdigit() and len(number) <= 18):
                self._send_private(self.config.owner_user_id, REMOVED_HOW)
            elif self.state.mark_removed(int(number), self.now()):
                self._send_private(self.config.owner_user_id, "Отметил удаление.")
            else:
                self._send_private(
                    self.config.owner_user_id,
                    f"Открытой просьбы об удалении с номером {number} нет.",
                )

    def _post_panel(self) -> None:
        old = self.state.get_setting("panel_message_id")
        if old and old.isdigit():
            with suppress(TelegramError):
                self.client.call(
                    "deleteMessage",
                    {"chat_id": self.config.allowed_chat_id, "message_id": int(old)},
                )
        result = self._send_html(
            self.config.allowed_chat_id,
            "Давно не заходили? Нажмите, и я покажу, что вы пропустили. Ответ увидите только вы.",
            reply_markup={
                "inline_keyboard": [
                    [{"text": "Что я пропустил(а)?", "callback_data": "missed"}]
                ]
            },
        )
        if result and isinstance(result.get("message_id"), int):
            self.state.set_setting("panel_message_id", str(result["message_id"]))

    def _allow_digest(self, user_id: int, now: datetime) -> bool:
        persisted = self.state.digest_sends_since(user_id, now - timedelta(days=1))
        memory = [
            stamp
            for stamp in self._digest_times.get(user_id, [])
            if now - stamp < timedelta(days=1)
        ]
        times = sorted({*persisted, *memory})
        self._digest_times[user_id] = times
        if times and now - times[-1] < DIGEST_GAP:
            return False
        return len(times) < DIGEST_DAY

    def _allow_private_confirm(self, user_id: int, now: datetime, kind: str) -> bool:
        key = (user_id, kind)
        last = self._last_private_confirm.get(key)
        if last is not None and now - last < NOTICE_GAP:
            return False
        self._last_private_confirm[key] = now
        return True

    def _allow_group_send(self, now: datetime, *, pace: bool = True) -> bool:
        self._group_sends = [
            stamp for stamp in self._group_sends if now - stamp < timedelta(minutes=1)
        ]
        if (
            pace
            and self._group_sends
            and now - self._group_sends[-1] < timedelta(seconds=1)
        ):
            return False
        return len(self._group_sends) < 20

    def _limit_notice(self, job: DigestJob) -> None:
        now = self.now()
        last = self._last_notice.get(job.user_id)
        if last is not None and now - last < NOTICE_GAP:
            return
        self._last_notice[job.user_id] = now
        if job.private:
            self._send_private(job.user_id, LIMIT_NOTICE)
            return
        if job.callback_id:
            return
        if job.ephemeral_id is not None:
            if self._send_ephemeral(
                LIMIT_NOTICE,
                receiver_user_id=job.user_id,
                ephemeral_message_id=job.ephemeral_id,
            ):
                return
            self._send_private(job.user_id, LIMIT_NOTICE)
            return
        if self._send_html(job.user_id, LIMIT_NOTICE) is None and not self.send_uncertain:
            self._plain_fallback(job.thread_id)

    def _private_limit_notice(self, job: DigestJob) -> None:
        now = self.now()
        last = self._last_notice.get(job.user_id)
        if last is not None and now - last < NOTICE_GAP:
            return
        self._last_notice[job.user_id] = now
        self._send_private(job.user_id, LIMIT_NOTICE)

    def _hold_confirm(self, user_id: int, text: str, kind: str) -> None:
        if kind not in {"privacy", "stop", "forget_me", "resume", "unpause"}:
            return
        if not self._last_send_limited:
            return
        self._held_confirms = [
            held
            for held in self._held_confirms
            if (held.user_id, held.kind) != (user_id, kind)
        ]
        self._held_confirms.append(
            HeldConfirm(user_id=user_id, text=text, kind=kind, queued_at=self.now())
        )

    def _confirm_still_true(self, held: HeldConfirm) -> bool:
        if held.kind == "stop":
            return self.state.opted_out(held.user_id)
        if held.kind == "forget_me":
            return held.user_id in self.state.open_removal_ids()
        if held.kind == "resume":
            return not self.state.opted_out(held.user_id)
        if held.kind == "unpause":
            return not self.state.paused()
        return True

    def _retry_held_confirms(self) -> None:
        now = self.now()
        keep: list[HeldConfirm] = []
        for held in self._held_confirms:
            if now - held.queued_at > LATE:
                continue
            if not self._confirm_still_true(held):
                continue
            if self._send_private(held.user_id, held.text):
                continue
            if self._last_send_limited:
                keep.append(held)
        self._held_confirms = keep

    def _is_member(self, user_id: int) -> bool:
        try:
            result = self.client.call(
                "getChatMember",
                {"chat_id": self.config.allowed_chat_id, "user_id": user_id},
            )
        except TelegramError:
            return False
        if not isinstance(result, dict):
            return False
        status = result.get("status")
        if status in MEMBER_OK:
            return True
        return status == "restricted" and result.get("is_member") is True

    def _admin_ids(self) -> set[int]:
        now = self.now()
        if self._admins_at is not None and now - self._admins_at < ADMIN_TTL:
            return self._admins
        try:
            result = self.client.call(
                "getChatAdministrators",
                {"chat_id": self.config.allowed_chat_id},
            )
        except TelegramError:
            self._admins = set()
            self._admins_at = now
            return self._admins
        ids: set[int] = set()
        if isinstance(result, list):
            for item in result:
                user = _dict(_dict(item).get("user"))
                user_id = user.get("id")
                if isinstance(user_id, int):
                    ids.add(user_id)
        self._admins = ids
        self._admins_at = now
        return ids

    def _tell_owner(
        self,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
    ) -> bool:
        sent = self._send_html(self.config.owner_user_id, text, reply_markup=reply_markup)
        return sent is not None or self.send_uncertain

    def _notify_removal(self, user_id: int) -> None:
        delivered = self._tell_owner(
            f"Просьба удалить из архива: {user_id}",
            reply_markup={
                "inline_keyboard": [
                    [{"text": "Готово", "callback_data": f"removed:{user_id}"}]
                ]
            },
        )
        if delivered:
            self.state.mark_removal_notified(user_id, self.now())

    def _resend_removal_notices(self) -> None:
        for user_id in self.state.unnotified_removal_ids():
            self._notify_removal(user_id)

    def _answer_callback(self, callback_id: str | None, text: str | None) -> None:
        if not callback_id or callback_id in self._answered_callbacks:
            return
        payload: dict[str, Any] = {"callback_query_id": callback_id}
        if text:
            payload["text"] = text[:200]
        with suppress(TelegramError):
            self.client.call("answerCallbackQuery", payload)
        self._answered_callbacks.add(callback_id)

    def _link(self, message_id: str) -> str:
        topic = None
        item = self.buffer.get(message_id)
        if item is not None:
            topic = item.message.topic
        if self.chat_username:
            if topic:
                return f"https://t.me/{self.chat_username}/{topic}/{message_id}"
            return f"https://t.me/{self.chat_username}/{message_id}"
        internal = str(self.config.allowed_chat_id)
        if internal.startswith("-100"):
            internal = internal[4:]
        if topic:
            return f"https://t.me/c/{internal}/{topic}/{message_id}"
        return f"https://t.me/c/{internal}/{message_id}"

    def _when(self, moment: datetime) -> str:
        zone = ZoneInfo(self.config.timezone)
        local = moment.astimezone(zone)
        return local.strftime("%d.%m %H:%M")

    def _newest_id(self) -> int | None:
        ids = [int(message.id) for message in self.buffer.messages() if message.id.isdigit()]
        return max(ids) if ids else None

    def _chat_id(self, message: dict[str, Any]) -> int | None:
        chat_id = _dict(message.get("chat")).get("id")
        return chat_id if isinstance(chat_id, int) else None

    def _user_id(self, message: dict[str, Any]) -> int | None:
        if self._channel_sender(message) or self._anonymous_admin(message):
            return None
        user_id = _dict(message.get("from")).get("id")
        return user_id if isinstance(user_id, int) else None

    def _anonymous_admin(self, message: dict[str, Any]) -> bool:
        sender_chat = _dict(message.get("sender_chat")).get("id")
        return sender_chat == self.config.allowed_chat_id

    def _channel_sender(self, message: dict[str, Any]) -> bool:
        sender_chat = _dict(message.get("sender_chat")).get("id")
        return isinstance(sender_chat, int) and sender_chat != self.config.allowed_chat_id

    def _message_time(self, message: dict[str, Any]) -> datetime | None:
        date = message.get("date")
        if not isinstance(date, (int, float)):
            return None
        try:
            return datetime.fromtimestamp(float(date), tz=self.now().tzinfo)
        except (OverflowError, OSError, ValueError):
            return None


def _ephemeral_id(message: dict[str, Any]) -> int | None:
    value = message.get("ephemeral_message_id")
    return value if isinstance(value, int) else None


def _topic_id(message: dict[str, Any]) -> int | None:
    # Outside a forum topic the same field only names a reply thread.
    thread = message.get("message_thread_id")
    return thread if message.get("is_topic_message") and isinstance(thread, int) else None


def _is_free_text(message: dict[str, Any]) -> bool:
    """Forwards and commands for other bots stay ignored (CMD-04)."""
    if message.get("forward_origin") or message.get("forward_date") or message.get("forward_from"):
        return False
    if is_service_event(message):
        return False
    entities = message.get("entities")
    if isinstance(entities, list) and any(
        _dict(item).get("type") == "bot_command" and _dict(item).get("offset") == 0
        for item in entities
    ):
        return False
    return bool(message.get("text") or message.get("caption"))


def _hide_reply(message: dict[str, Any]) -> bool:
    return False


def _id_from_link(argument: str | None) -> str | None:
    if not argument:
        return None
    match = re.search(r"/(\d+)(?:\?.*)?$", argument.strip())
    if match:
        return match.group(1)
    if argument.strip().isdigit():
        return argument.strip()
    return None
