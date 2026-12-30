from __future__ import annotations

import math
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import ijson

from ..text import normalize_text
from .base import ConversationMetadata, NormalizedAttachment, NormalizedMessage


def _text_value(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            parts.append(item if isinstance(item, str) else str(item.get("text", "")))
        return "".join(parts)
    return ""


TimeBasis = Literal["exact", "local"]
UNIX_UTC = "UNIX_UTC"
_WHOLE_NUMBER = re.compile(r"-?[0-9]+")


def _date(
    value: str | None, unix_value: str | int | None = None
) -> tuple[datetime, str, str | None, float]:
    if value:
        if not isinstance(value, str):
            raise ValueError("Telegram message has an unusable timestamp")
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo:
            return parsed, value, None, 1.0
        return parsed.replace(tzinfo=UTC), value, "UTC_ASSUMED_FROM_TELEGRAM_EXPORT", 0.5
    if unix_value is not None:
        try:
            moment = datetime.fromtimestamp(int(unix_value), tz=UTC)
        except (TypeError, ValueError, OverflowError, OSError) as error:
            raise ValueError("Telegram message has an unusable timestamp") from error
        return moment, str(unix_value), UNIX_UTC, 1.0
    raise ValueError("Telegram message is missing a timestamp")


def _unix_moment(value: Any) -> datetime | None:
    """Return the UTC moment of a whole-number Unix timestamp, or None when it is unusable."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        if _WHOLE_NUMBER.fullmatch(value) is None:
            return None
    elif not isinstance(value, int):
        return None
    try:
        return datetime.fromtimestamp(int(value), tz=UTC)
    except (ValueError, OverflowError, OSError):
        return None


def _exact_date(value: Any, unix_value: Any) -> tuple[datetime, str, str | None, float]:
    moment = _unix_moment(unix_value)
    if moment is None:
        return _date(value, unix_value)
    local = value if isinstance(value, str) and value else str(unix_value)
    return moment, local, UNIX_UTC, 1.0


def _has_exact_time(raw: Any) -> bool:
    if not isinstance(raw, dict) or _unix_moment(raw.get("date_unixtime")) is None:
        return False
    if "hetaira_merge" in raw:
        merged = raw["hetaira_merge"]
        return isinstance(merged, dict) and merged.get("source_timezone_assumption") == UNIX_UTC
    return True


def telegram_time_basis(path: Path) -> TimeBasis:
    """Choose one clock for a whole Telegram JSON export.

    The export is ``exact`` only when every message carries a usable ``date_unixtime``.
    """
    seen = False
    with Path(path).open("rb") as handle:
        for raw in ijson.items(handle, "messages.item"):
            if not _has_exact_time(raw):
                return "local"
            seen = True
    return "exact" if seen else "local"


def _plain_numbers(value: Any) -> Any:
    """Turn the Decimal values of the stream parser into numbers that JSON columns accept."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {key: _plain_numbers(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_plain_numbers(item) for item in value]
    return value


def _merged_time_details(
    merged: dict[str, Any], local: str, assumption: str | None, confidence: float
) -> tuple[str, str | None, float]:
    stored_local = merged.get("source_local_timestamp")
    if isinstance(stored_local, str) and stored_local:
        local = stored_local
    if "source_timezone_assumption" in merged:
        stored_assumption = merged["source_timezone_assumption"]
        if stored_assumption is None or isinstance(stored_assumption, str):
            assumption = stored_assumption
    stored_confidence = merged.get("resolution_confidence")
    if isinstance(stored_confidence, int | float | Decimal) and not isinstance(
        stored_confidence, bool
    ):
        try:
            number = float(stored_confidence)
        except OverflowError:
            number = math.nan
        if math.isfinite(number):
            confidence = number
    return local, assumption, confidence


class TelegramParser:
    platform = "telegram"

    def metadata(self, path: Path) -> ConversationMetadata:
        values: dict[str, str] = {}
        with path.open("rb") as handle:
            for prefix, event, value in ijson.parse(handle):
                if prefix == "messages" and event == "start_array":
                    break
                if prefix in {"id", "name"} and event in {"string", "number"}:
                    values[prefix] = str(value)
        external_id = values.get("id", values.get("name", path.stem))
        return ConversationMetadata(
            external_id=external_id,
            title=values.get("name", "Telegram export"),
            platform=self.platform,
            source_namespace="telegram",
        )

    def iter_messages(
        self, path: Path, *, time_basis: TimeBasis | None = None
    ) -> Iterator[NormalizedMessage]:
        basis = time_basis if time_basis is not None else telegram_time_basis(path)
        with path.open("rb") as handle:
            for index, raw in enumerate(ijson.items(handle, "messages.item")):
                yield self._message(raw, index, basis)

    def _message(
        self, raw: dict[str, Any], index: int, time_basis: TimeBasis = "local"
    ) -> NormalizedMessage:
        external_id = str(raw.get("id", index + 1))
        sender_external = raw.get("from_id") or raw.get("actor_id")
        message_type = str(raw.get("type", "message"))
        raw_sender_name = raw.get("from") or raw.get("actor")
        if raw_sender_name:
            sender_name = str(raw_sender_name)
        elif message_type == "service":
            sender_name = "Системное сообщение"
        elif sender_external:
            sender_name = "Deleted Account"
        else:
            sender_name = "Системное сообщение"
        text = normalize_text(_text_value(raw.get("text", "")))
        if not text and raw.get("caption"):
            text = normalize_text(str(raw["caption"]))
        attachments: list[NormalizedAttachment] = []
        attachment_path = raw.get("file") or raw.get("photo") or raw.get("thumbnail")
        if attachment_path:
            attachments.append(
                NormalizedAttachment(
                    path=str(attachment_path),
                    media_type=raw.get("mime_type"),
                    caption=text or None,
                    metadata={"width": raw.get("width"), "height": raw.get("height")},
                )
            )
        read_date = _exact_date if time_basis == "exact" else _date
        sent_at, local_timestamp, timezone_assumption, confidence = read_date(
            raw.get("date"), raw.get("date_unixtime")
        )
        merged = raw.get("hetaira_merge")
        if isinstance(merged, dict):
            local_timestamp, timezone_assumption, confidence = _merged_time_details(
                merged, local_timestamp, timezone_assumption, confidence
            )
            # A merged export always stores a fractional confidence.
            raw = _plain_numbers(raw)
        edited_at = (
            read_date(raw.get("edited"), raw.get("edited_unixtime"))[0]
            if raw.get("edited") or raw.get("edited_unixtime") is not None
            else None
        )
        return NormalizedMessage(
            external_id=external_id,
            sender_external_id=str(sender_external) if sender_external else None,
            sender_name=sender_name,
            sent_at=sent_at,
            source_local_timestamp=local_timestamp,
            source_timezone_assumption=timezone_assumption,
            resolution_confidence=confidence,
            text=text,
            reply_to_external_id=(
                str(raw["reply_to_message_id"]) if raw.get("reply_to_message_id") else None
            ),
            message_type=message_type,
            edited_at=edited_at,
            tombstone=message_type == "deleted_message",
            metadata={
                "reactions": raw.get("reactions", []),
                "forwarded_from": raw.get("forwarded_from"),
                "source": raw,
            },
            attachments=attachments,
        )
