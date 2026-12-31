"""Recent chat messages, kept only in RAM."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from chat_rules.messages import ChatMessage, order_key

TRIM_EVERY = timedelta(minutes=10)
SERVICE_KEYS = (
    "new_chat_members",
    "left_chat_member",
    "new_chat_title",
    "new_chat_photo",
    "delete_chat_photo",
    "group_chat_created",
    "supergroup_chat_created",
    "channel_chat_created",
    "message_auto_delete_timer_changed",
    "migrate_to_chat_id",
    "migrate_from_chat_id",
    "pinned_message",
    "invoice",
    "successful_payment",
    "refunded_payment",
    "users_shared",
    "chat_shared",
    "write_access_allowed",
    "passport_data",
    "proximity_alert_triggered",
    "boost_added",
    "chat_background_set",
    "forum_topic_created",
    "forum_topic_edited",
    "forum_topic_closed",
    "forum_topic_reopened",
    "general_forum_topic_hidden",
    "general_forum_topic_unhidden",
    "giveaway_created",
    "giveaway",
    "giveaway_winners",
    "giveaway_completed",
    "video_chat_scheduled",
    "video_chat_started",
    "video_chat_ended",
    "video_chat_participants_invited",
    "web_app_data",
    "chat_owner_left",
    "chat_owner_changed",
    "gift",
    "unique_gift",
    "gift_upgrade_sent",
    "connected_website",
    "checklist_tasks_done",
    "checklist_tasks_added",
    "community_chat_added",
    "community_chat_joined",
    "community_chat_removed",
    "direct_message_price_changed",
    "managed_bot_created",
    "paid_message_price_changed",
    "paid_messages_waived",
    "poll_option_added",
    "poll_option_deleted",
    "suggested_post_approved",
    "suggested_post_approval_failed",
    "suggested_post_declined",
    "suggested_post_paid",
    "suggested_post_refunded",
    "ton_wallet_transfer",
)


@dataclass(frozen=True, slots=True)
class BufferedMessage:
    message: ChatMessage
    first_name: str
    reply_to_sender: str | None


def _utc_from_unix(value: object) -> datetime | None:
    if not isinstance(value, (int, float)):
        return None
    try:
        return datetime.fromtimestamp(float(value), tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None


def _as_dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _media_of(raw: dict[str, Any]) -> str | None:
    if raw.get("photo"):
        return "photo"
    if raw.get("video") or raw.get("video_note") or raw.get("animation"):
        return "video"
    if raw.get("voice"):
        return "voice"
    if raw.get("sticker"):
        return "sticker"
    if raw.get("document") or raw.get("audio"):
        return "file"
    return None


def _is_forwarded(raw: dict[str, Any]) -> bool:
    return bool(raw.get("forward_origin") or raw.get("forward_date") or raw.get("forward_from"))


def is_service_event(raw: dict[str, Any]) -> bool:
    return any(raw.get(key) is not None for key in SERVICE_KEYS)


def command_for_this_bot(raw: dict[str, Any], bot_username: str | None) -> bool:
    text = raw.get("text")
    if not isinstance(text, str) or not text.startswith("/"):
        return False
    entities = raw.get("entities")
    if not isinstance(entities, list):
        return False
    first = next(
        (
            item
            for item in entities
            if isinstance(item, dict) and item.get("offset") == 0
        ),
        None,
    )
    if not first or first.get("type") != "bot_command":
        return False
    length = first.get("length")
    if not isinstance(length, int) or length < 1:
        return False
    token = text[:length]
    if "@" not in token:
        return True
    name = token.split("@", 1)[1]
    return bool(bot_username) and name.lower() == bot_username.lower()


def sender_key(raw: dict[str, Any]) -> str | None:
    sender_chat = _as_dict(raw.get("sender_chat"))
    chat_id = sender_chat.get("id")
    if isinstance(chat_id, int):
        return f"chat:{chat_id}"
    user = _as_dict(raw.get("from"))
    user_id = user.get("id")
    if isinstance(user_id, int):
        return str(user_id)
    return None


def shown_name(raw: dict[str, Any]) -> str:
    sender_chat = _as_dict(raw.get("sender_chat"))
    title = sender_chat.get("title")
    if isinstance(title, str) and title.strip():
        return title
    user = _as_dict(raw.get("from"))
    first = user.get("first_name")
    if isinstance(first, str) and first.strip():
        return first
    return "Участник"


class Buffer:
    def __init__(
        self,
        *,
        days: int,
        max_messages: int,
        opted_out: Callable[[str], bool],
        started_at: datetime,
    ) -> None:
        self.days = days
        self.max_messages = max_messages
        self._opted_out = opted_out
        self.started_at = started_at
        self.buffer_since = started_at
        self._items: dict[str, BufferedMessage] = {}
        self._last_trim = started_at

    def __len__(self) -> int:
        return len(self._items)

    def messages(self) -> list[ChatMessage]:
        ordered = sorted(self._items.values(), key=lambda item: order_key(item.message))
        return [item.message for item in ordered]

    def names(self) -> dict[str, str]:
        names: dict[str, str] = {}
        for item in self._items.values():
            if item.message.sender:
                names[item.message.sender] = item.first_name
        return names

    def reply_to_sender(self) -> dict[str, str]:
        mapping: dict[str, str] = {}
        for item in self._items.values():
            if item.reply_to_sender:
                mapping[item.message.id] = item.reply_to_sender
        return mapping

    def get(self, message_id: str) -> BufferedMessage | None:
        return self._items.get(message_id)

    def oldest_at(self) -> datetime | None:
        if not self._items:
            return None
        return min(item.message.at for item in self._items.values())

    def clear(self, *, now: datetime) -> None:
        self._items.clear()
        self.buffer_since = now
        self.started_at = now

    def add_telegram(
        self,
        raw: dict[str, Any],
        *,
        now: datetime,
        bot_username: str | None,
    ) -> BufferedMessage | None:
        self.maybe_trim(now)
        if raw.get("ephemeral_message_id") is not None:
            return None
        if is_service_event(raw):
            return None
        user = _as_dict(raw.get("from"))
        sender_chat_id = _as_dict(raw.get("sender_chat")).get("id")
        if user.get("is_bot") is True and not isinstance(sender_chat_id, int):
            return None
        if command_for_this_bot(raw, bot_username):
            return None
        message_id = raw.get("message_id")
        if not isinstance(message_id, int) or message_id <= 0:
            return None
        at = _utc_from_unix(raw.get("date"))
        if at is None:
            return None
        sender = sender_key(raw)
        if sender and self._opted_out(sender):
            return None
        text = raw.get("text")
        caption = raw.get("caption")
        if isinstance(text, str) and text:
            body = text
        elif isinstance(caption, str):
            body = caption
        else:
            body = text if isinstance(text, str) else ""
        reply = _as_dict(raw.get("reply_to_message"))
        reply_id = reply.get("message_id")
        reply_to = str(reply_id) if isinstance(reply_id, int) else None
        reply_sender = sender_key(reply) if reply else None
        if reply_sender and self._opted_out(reply_sender):
            reply_sender = None
        topic = None
        thread = raw.get("message_thread_id")
        if raw.get("is_topic_message") and isinstance(thread, int):
            topic = str(thread)
        stored = BufferedMessage(
            ChatMessage(
                str(message_id),
                sender,
                at,
                body,
                reply_to,
                topic,
                _is_forwarded(raw),
                _media_of(raw),
            ),
            shown_name(raw),
            reply_sender,
        )
        self._items[stored.message.id] = stored
        if at < self.buffer_since:
            self.buffer_since = at
        self.trim(now)
        return stored

    def apply_edit(self, raw: dict[str, Any], *, now: datetime) -> bool:
        self.maybe_trim(now)
        message_id = raw.get("message_id")
        if not isinstance(message_id, int):
            return False
        current = self._items.get(str(message_id))
        if current is None:
            return False
        text = raw.get("text")
        caption = raw.get("caption")
        if isinstance(text, str) and text:
            body = text
        elif isinstance(caption, str):
            body = caption
        elif isinstance(text, str):
            body = text
        else:
            body = current.message.text
        media = _media_of(raw) or current.message.media
        updated = replace(
            current,
            message=replace(current.message, text=body, media=media),
        )
        self._items[current.message.id] = updated
        return True

    def hide(self, message_id: str) -> bool:
        return self._items.pop(message_id, None) is not None

    def drop_sender(self, sender: str) -> None:
        kept: dict[str, BufferedMessage] = {}
        for key, item in self._items.items():
            if item.message.sender == sender:
                continue
            reply_to_sender = None if item.reply_to_sender == sender else item.reply_to_sender
            kept[key] = replace(item, reply_to_sender=reply_to_sender)
        self._items = kept

    def maybe_trim(self, now: datetime) -> None:
        if now - self._last_trim >= TRIM_EVERY:
            self.trim(now)

    def trim(self, now: datetime) -> None:
        horizon = now - timedelta(days=self.days)
        kept = [item for item in self._items.values() if item.message.at >= horizon]
        kept.sort(key=lambda item: order_key(item.message))
        dropped = len(kept) < len(self._items) or len(kept) > self.max_messages
        if len(kept) > self.max_messages:
            kept = kept[-self.max_messages :]
            dropped = True
        self._items = {item.message.id: item for item in kept}
        self._last_trim = now
        oldest = self.oldest_at()
        if dropped and oldest is not None and oldest > self.buffer_since:
            self.buffer_since = oldest

    def replace_all(self, items: Iterable[BufferedMessage]) -> None:
        self._items = {item.message.id: item for item in items}
