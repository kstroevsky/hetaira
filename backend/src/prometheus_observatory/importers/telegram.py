from __future__ import annotations

import math
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import ijson

from chat_rules.own_words import NOT_OWN

from ..text import normalize_text, text_hash
from .base import ConversationMetadata, NormalizedAttachment, NormalizedMessage


def _unusable_text() -> ValueError:
    return ValueError("Telegram message has unusable text")


def _text_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                entity_text = item.get("text", "")
                if not isinstance(entity_text, str):
                    raise _unusable_text()
                parts.append(entity_text)
            else:
                raise _unusable_text()
        return "".join(parts)
    raise _unusable_text()


def _marks(value: Any, text: str) -> dict[str, Any]:
    """Where quotes, links and code stand in the stored text.

    ``spans_of`` names the text the positions belong to: a later edit has other positions.
    """
    if not isinstance(value, list):
        return {}
    spans: list[dict[str, Any]] = []
    joined = ""
    for item in value:
        part = item if isinstance(item, str) else item["text"]
        kind = None if isinstance(item, str) else item.get("type")
        # Normalizing can shorten a text, so positions are measured in the normalized beginning.
        start = len(normalize_text(joined)) if kind in NOT_OWN else 0
        joined += part
        if kind in NOT_OWN and part:
            spans.append({"kind": kind, "start": start, "end": len(normalize_text(joined))})
    return {"spans": spans, "spans_of": text_hash(text)} if spans else {}


def _join_plain(parts: list[str]) -> str:
    return "\n".join(part for part in parts if part)


def _rich_plain(value: Any) -> str:
    """Flatten Telegram Desktop / Bot API RichText into plain archive text."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(_rich_plain(item) for item in value)
    if not isinstance(value, dict):
        return ""
    kind = value.get("type")
    if kind == "empty":
        return ""
    if kind in {"math", "mathematical_expression"}:
        for key in ("source", "expression", "formula"):
            raw = value.get(key)
            if isinstance(raw, str) and raw:
                return raw
        return ""
    if "text" in value:
        return _rich_plain(value.get("text"))
    return ""


def _rich_caption_plain(value: Any) -> str:
    if isinstance(value, str):
        return value
    if not isinstance(value, dict):
        return ""
    return _join_plain([_rich_plain(value.get("text")), _rich_plain(value.get("credit"))])


def _rich_list_item_plain(item: Any) -> str:
    if isinstance(item, str):
        return item
    if not isinstance(item, dict):
        return ""
    if isinstance(item.get("blocks"), list):
        return _rich_blocks_plain(item.get("blocks"))
    if "text" in item:
        return _rich_plain(item.get("text"))
    return _rich_block_plain(item)


def _rich_table_plain(rows: Any) -> str:
    if not isinstance(rows, list):
        return ""
    lines: list[str] = []
    for row in rows:
        cells = row.get("cells") if isinstance(row, dict) else row
        if not isinstance(cells, list):
            continue
        cell_text = [
            _rich_plain(cell.get("text")) if isinstance(cell, dict) else _rich_plain(cell)
            for cell in cells
        ]
        lines.append(" ".join(part for part in cell_text if part))
    return _join_plain(lines)


def _rich_block_plain(block: Any) -> str:
    if not isinstance(block, dict):
        return _rich_plain(block)
    parts: list[str] = []
    for key in ("title", "summary", "author", "text", "formula", "expression"):
        if key in block:
            parts.append(_rich_plain(block.get(key)))
    if "block" in block:
        parts.append(_rich_block_plain(block.get("block")))
    if isinstance(block.get("blocks"), list):
        parts.append(_rich_blocks_plain(block.get("blocks")))
    items = block.get("items")
    if isinstance(items, list):
        parts.extend(_rich_list_item_plain(item) for item in items)
    if "rows" in block:
        parts.append(_rich_table_plain(block.get("rows")))
    articles = block.get("articles")
    if isinstance(articles, list):
        for article in articles:
            if not isinstance(article, dict):
                continue
            title = article.get("title")
            description = article.get("description")
            parts.append(
                _join_plain(
                    [
                        title if isinstance(title, str) else "",
                        description if isinstance(description, str) else "",
                    ]
                )
            )
    buttons = block.get("buttons")
    if isinstance(buttons, list):
        parts.extend(_rich_plain(button) for button in buttons)
    if "caption" in block:
        parts.append(_rich_caption_plain(block.get("caption")))
    channel = block.get("channel")
    if isinstance(channel, dict) and isinstance(channel.get("title"), str):
        parts.append(channel["title"])
    return _join_plain(parts)


def _rich_blocks_plain(blocks: Any) -> str:
    if not isinstance(blocks, list):
        return ""
    return _join_plain([_rich_block_plain(block) for block in blocks])


def _rich_message_plain(value: Any) -> str:
    if not isinstance(value, dict):
        return ""
    return _rich_blocks_plain(value.get("blocks"))


def _caption_plain(value: Any) -> str:
    if isinstance(value, dict):
        return _rich_caption_plain(value)
    if not value:
        return ""
    return str(value)


DELETED_ACCOUNT = "Deleted Account"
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
        raw = _plain_numbers(raw)
        external_id = str(raw.get("id", index + 1))
        sender_external = raw.get("from_id") or raw.get("actor_id")
        message_type = str(raw.get("type", "message"))
        raw_sender_name = raw.get("from") or raw.get("actor")
        if raw_sender_name:
            sender_name = str(raw_sender_name)
        elif message_type == "service":
            sender_name = "Системное сообщение"
        elif sender_external:
            sender_name = DELETED_ACCOUNT
        else:
            sender_name = "Системное сообщение"
        text = normalize_text(_text_value(raw.get("text", "")))
        if not text and raw.get("caption"):
            text = normalize_text(_caption_plain(raw["caption"]))
        if not text:
            text = normalize_text(_rich_message_plain(raw.get("rich_message")))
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
        edited_at = (
            read_date(raw.get("edited"), raw.get("edited_unixtime"))[0]
            if raw.get("edited") or raw.get("edited_unixtime") is not None
            else None
        )
        forwarded_from = raw.get("forwarded_from")
        if not forwarded_from and ("forwarded_from" in raw or raw.get("forwarded_from_id")):
            # Telegram writes an empty name when the first sender deleted the account.
            forwarded_from = DELETED_ACCOUNT
        marks = _marks(raw.get("text"), text)
        if isinstance(merged, dict) and isinstance(merged.get("spans"), list):
            marks = {"spans": merged["spans"], "spans_of": merged.get("spans_of")}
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
                "forwarded_from": forwarded_from,
                "source": raw,
                **marks,
            },
            attachments=attachments,
        )
