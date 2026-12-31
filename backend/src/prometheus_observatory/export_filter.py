"""Write a Telegram JSON export without messages of excluded people."""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import ijson

NUMBERED_ID = re.compile(r"^(?:user|channel)\d+$")
HTML_OR_WHATSAPP = "В этом формате нет надёжных номеров участников. Используйте JSON."
MERGED_WITHOUT_NUMBER = "В этом формате нет надёжных номеров участников. Используйте JSON."


class ExportFilterError(ValueError):
    """Untrusted export that cannot be filtered."""


@dataclass(frozen=True, slots=True)
class FilterResult:
    kept_messages: int = 0
    removed_messages: int = 0
    removed_service_events: int = 0
    removed_reaction_entries: int = 0
    messages_without_reliable_id: int = 0


def is_numbered_external_id(value: str | None) -> bool:
    return bool(value) and NUMBERED_ID.fullmatch(value) is not None


def _as_id(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _json_default(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == int(value) else float(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def _filter_reactions(reactions: Any, excluded: frozenset[str]) -> tuple[Any, int]:
    if not isinstance(reactions, list):
        return reactions, 0
    removed = 0
    cleaned: list[Any] = []
    for item in reactions:
        if not isinstance(item, dict):
            cleaned.append(item)
            continue
        recent = item.get("recent")
        if not isinstance(recent, list):
            cleaned.append(item)
            continue
        kept_recent = []
        for entry in recent:
            entry_id = _as_id(entry.get("from_id") if isinstance(entry, dict) else None)
            if entry_id in excluded:
                removed += 1
                continue
            kept_recent.append(entry)
        updated = dict(item)
        updated["recent"] = kept_recent
        cleaned.append(updated)
    return cleaned, removed


def _filter_merge_details(merged: Any, excluded: frozenset[str]) -> tuple[Any, int]:
    """Clean what a merged export keeps about reactions. Counts stay: they name nobody."""
    if not isinstance(merged, dict):
        return merged, 0
    cleaned = dict(merged)
    removed = 0
    reactors = merged.get("reactors")
    if isinstance(reactors, list):
        cleaned["reactors"] = [
            entry
            for entry in reactors
            if not isinstance(entry, dict) or _as_id(entry.get("from_id")) not in excluded
        ]
        removed += len(reactors) - len(cleaned["reactors"])
    history = merged.get("reaction_history")
    if isinstance(history, list):
        cleaned["reaction_history"] = []
        for step in history:
            if isinstance(step, dict):
                reactions, dropped = _filter_reactions(step.get("reactions"), excluded)
                removed += dropped
                step = {**step, "reactions": reactions} if dropped else step
            cleaned["reaction_history"].append(step)
    return (cleaned, removed) if removed else (merged, 0)


def names_in_reactions(raw: Any) -> set[str]:
    """Numbers of the people whom the stored raw data of a message names for a reaction."""
    if not isinstance(raw, dict):
        return set()
    source = raw.get("source")
    merged = source.get("hetaira_merge") if isinstance(source, dict) else None
    entries: list[Any] = []
    if isinstance(merged, dict) and isinstance(merged.get("reactors"), list):
        entries.extend(merged["reactors"])
    for holder in (raw, source):
        reactions = holder.get("reactions") if isinstance(holder, dict) else None
        for item in reactions if isinstance(reactions, list) else []:
            if isinstance(item, dict) and isinstance(item.get("recent"), list):
                entries.extend(item["recent"])
    ids = {_as_id(entry.get("from_id")) for entry in entries if isinstance(entry, dict)}
    return {external_id for external_id in ids if external_id}


def _message_ids(raw: dict[str, Any]) -> tuple[str | None, str | None]:
    return _as_id(raw.get("from_id")), _as_id(raw.get("actor_id"))


def write_without_people(
    source: Path, target: Path, excluded: frozenset[str] | set[str]
) -> FilterResult:
    """Stream a Telegram JSON export and write a new file without excluded people."""
    excluded_ids = frozenset(excluded)
    if not excluded_ids:
        shutil.copyfile(source, target)
        return FilterResult()

    try:
        keys = _top_level_keys(source)
    except (ijson.common.JSONError, ValueError, OSError) as error:
        target.unlink(missing_ok=True)
        raise ExportFilterError("Не удалось прочитать JSON.") from error

    merged = "hetaira_merge_manifest" in keys
    kept = removed_messages = removed_services = removed_reactions = unreliable = 0
    try:
        with target.open("w", encoding="utf-8") as out:
            out.write("{")
            first_key = True
            for key in keys:
                if not first_key:
                    out.write(",")
                first_key = False
                json.dump(key, out, ensure_ascii=False)
                out.write(":")
                if key != "messages":
                    json.dump(
                        _top_level_value(source, key),
                        out,
                        ensure_ascii=False,
                        default=_json_default,
                    )
                    continue
                out.write("[")
                first_message = True
                with source.open("rb") as handle:
                    for raw in ijson.items(handle, "messages.item"):
                        if not isinstance(raw, dict):
                            raise ExportFilterError("Не удалось прочитать JSON.")
                        kind = str(raw.get("type", "message"))
                        from_id, actor_id = _message_ids(raw)
                        sender = from_id or actor_id
                        if kind != "service" and not is_numbered_external_id(sender):
                            if merged:
                                raise ExportFilterError(MERGED_WITHOUT_NUMBER)
                            unreliable += 1
                        if (from_id in excluded_ids) or (actor_id in excluded_ids):
                            if kind == "service":
                                removed_services += 1
                            else:
                                removed_messages += 1
                            continue
                        reactions, dropped = _filter_reactions(raw.get("reactions"), excluded_ids)
                        merge_details, hidden = _filter_merge_details(
                            raw.get("hetaira_merge"), excluded_ids
                        )
                        if dropped or hidden:
                            raw = dict(raw)
                            if dropped:
                                raw["reactions"] = reactions
                            if hidden:
                                raw["hetaira_merge"] = merge_details
                            removed_reactions += dropped + hidden
                        if not first_message:
                            out.write(",")
                        first_message = False
                        json.dump(raw, out, ensure_ascii=False, default=_json_default)
                        kept += 1
                out.write("]")
            out.write("}")
    except ExportFilterError:
        target.unlink(missing_ok=True)
        raise
    except (ijson.common.JSONError, ValueError, OSError, TypeError) as error:
        target.unlink(missing_ok=True)
        raise ExportFilterError("Не удалось прочитать JSON.") from error

    return FilterResult(
        kept_messages=kept,
        removed_messages=removed_messages,
        removed_service_events=removed_services,
        removed_reaction_entries=removed_reactions,
        messages_without_reliable_id=unreliable,
    )


def _top_level_keys(source: Path) -> list[str]:
    keys: list[str] = []
    with source.open("rb") as handle:
        started = False
        for prefix, event, value in ijson.parse(handle):
            if prefix == "" and event == "start_map":
                started = True
                continue
            if prefix == "" and event == "map_key":
                keys.append(str(value))
            if prefix == "" and event == "end_map":
                break
        if not started:
            raise ExportFilterError("Не удалось прочитать JSON.")
    return keys


def _top_level_value(source: Path, key: str) -> Any:
    with source.open("rb") as handle:
        for item in ijson.items(handle, key):
            return item
    raise ExportFilterError("Не удалось прочитать JSON.")
