"""Reactions of a message: kinds and counts, and the people Telegram names for them.

Counts name nobody and stay in the snapshot observation. Names are kept apart, in
``snapshot_message_reactors``, so that a person can be taken out of them.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .importers.base import NormalizedMessage

UNKNOWN_CUSTOM = "cemoji:unknown"
CUSTOM = "custom_emoji"
# Telegram's own HTML page shows a paid reaction with this sign. JSON gives only the type.
PAID_SIGN = "⭐"
# Telegram Desktop writes no path when stickers were not ticked in the export window,
# and this text when the emoji does not exist any more.
_UNAVAILABLE = "(unavailable)"
_KEY_LENGTH = 240
# So many messages must agree before two file names count as one custom emoji.
_SAME_EMOJI_MESSAGES = 3


@dataclass(frozen=True, slots=True)
class Reactor:
    """One person and one reaction. Telegram names at most the last three people of each kind."""

    reaction_key: str
    external_id: str | None  # an HTML page shows only the name
    name: str | None
    reacted_at: datetime | None
    source: str
    export_index: int | None = None
    may_be_withdrawn: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "reaction": self.reaction_key,
            "from_id": self.external_id,
            "from": self.name,
            "date": self.reacted_at.isoformat() if self.reacted_at else None,
            "source": self.source,
            "export_index": self.export_index,
            "may_be_withdrawn": self.may_be_withdrawn,
        }


def _kind(item: Mapping[str, Any]) -> tuple[str, bool]:
    """The key of a reaction, and whether Telegram told which emoji it is."""
    key = str(item.get("emoji") or item.get("document_id") or "").strip()
    if item.get("kind_missing"):
        return UNKNOWN_CUSTOM, True
    if key and key != _UNAVAILABLE:
        return key[:_KEY_LENGTH], False
    if item.get("type") == "paid":
        return PAID_SIGN, False
    if item.get("type") == CUSTOM or "document_id" in item:
        return UNKNOWN_CUSTOM, True
    return "", False


def _recent(item: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    recent = item.get("recent")
    if not isinstance(recent, list):
        return []
    return [entry for entry in recent if isinstance(entry, Mapping)]


def normalize_reactions(raw: Any) -> list[dict[str, Any]]:
    """Canonicalize reaction lists across Telegram JSON and Telegram HTML exports."""
    if not isinstance(raw, list):
        return []
    normalized: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        key, missing = _kind(item)
        if not key:
            continue
        raw_count = item.get("count", 1)
        try:
            count = int(raw_count)
        except (TypeError, ValueError):
            count = 1
        entry: dict[str, Any] = {"emoji": key, "count": max(count, 0)}
        if item.get("type"):
            entry["type"] = str(item["type"])
        listed = len(_recent(item)) or item.get("listed")
        if type(listed) is int and listed > 0:
            entry["listed"] = listed
        if missing:
            entry["kind_missing"] = True
        normalized.append(entry)
    return _sorted(normalized)


def _sorted(reactions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(reactions, key=lambda r: (r["emoji"], r["count"], r.get("type", "")))


def reactions_hash(reactions: list[dict[str, Any]]) -> str:
    """Only kinds and counts: newly kept names must not make an old message look changed."""
    counted = [
        {key: item[key] for key in ("emoji", "count", "type") if key in item} for item in reactions
    ]
    encoded = json.dumps(
        counted, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _text(value: Any) -> str | None:
    found = str(value).strip() if value is not None else ""
    return found or None


def _local_moment(value: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return None if moment.tzinfo else moment


def extract_reactors(
    raw: Any, *, sent_at: datetime, local: str | None, source: str | None = None
) -> list[Reactor]:
    """Read the named people.

    A reaction has only the wall clock of the exporting computer. The message has that clock and
    its stored time, so the difference puts the reaction on the clock of the message.
    """
    if not isinstance(raw, list):
        return []
    sent = sent_at.replace(tzinfo=UTC) if sent_at.tzinfo is None else sent_at.astimezone(UTC)
    sent_local = _local_moment(local)
    found: dict[tuple[str, str], Reactor] = {}
    for item in raw:
        if not isinstance(item, dict):
            continue
        key, _missing = _kind(item)
        if not key:
            continue
        for entry in _recent(item):
            external_id, name = _text(entry.get("from_id")), _text(entry.get("from"))
            if external_id is None and name is None:
                continue
            if external_id is not None and len(external_id) > _KEY_LENGTH:
                continue
            moment = _local_moment(entry.get("date"))
            try:
                reacted_at = sent + (moment - sent_local) if moment and sent_local else None
            except OverflowError:
                reacted_at = None
            reactor = Reactor(
                reaction_key=key,
                external_id=external_id,
                name=name,
                reacted_at=reacted_at,
                source=source or ("json_recent" if external_id else "html_title"),
            )
            found.setdefault((key, _person(reactor)), reactor)
    return list(found.values())


def read_reactors(raw: Any) -> list[Reactor]:
    """Read back what a merged export stores in ``hetaira_merge.reactors``."""
    found: list[Reactor] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        key, external_id = _text(item.get("reaction")), _text(item.get("from_id"))
        name, index = _text(item.get("from")), item.get("export_index")
        if key is None or (external_id is None and name is None):
            continue
        try:
            reacted_at = datetime.fromisoformat(item["date"]) if item.get("date") else None
        except (TypeError, ValueError):
            reacted_at = None
        if reacted_at is not None and reacted_at.tzinfo is None:
            reacted_at = reacted_at.replace(tzinfo=UTC)
        found.append(
            Reactor(
                reaction_key=key[:_KEY_LENGTH],
                external_id=external_id,
                name=name,
                reacted_at=reacted_at,
                source=(_text(item.get("source")) or "json_recent")[:24],
                export_index=index if type(index) is int else None,
                may_be_withdrawn=item.get("may_be_withdrawn") is True,
            )
        )
    return found


def message_reactors(
    message: NormalizedMessage, *, sent_at: datetime | None = None
) -> list[Reactor]:
    """The people named in one message of any supported export.

    ``sent_at`` is the stored time of the message when a merge took it from another export.
    """
    source = message.metadata.get("source")
    merged = source.get("hetaira_merge") if isinstance(source, dict) else None
    if isinstance(merged, dict) and "reactors" in merged:
        return read_reactors(merged["reactors"])
    return extract_reactors(
        message.metadata.get("reactions"),
        sent_at=sent_at or message.sent_at,
        local=message.source_local_timestamp,
    )


def _person(reactor: Reactor) -> str:
    return reactor.external_id or f"name:{(reactor.name or '').casefold()}"


def unite_reactors(
    observed: Sequence[tuple[int, list[Reactor]]], latest: Sequence[Mapping[str, Any]]
) -> list[Reactor]:
    """Unite the named people of one message, oldest export first.

    ``latest`` holds the reactions in the newest export. If it counts fewer people than are named
    altogether, somebody took a reaction back. Nobody is dropped, but everyone whom the newest
    export does not name is marked.
    """
    if not any(reactors for _index, reactors in observed):
        return []
    people: dict[tuple[str, str], Reactor] = {}
    ids_by_name: defaultdict[tuple[str, str], set[str]] = defaultdict(set)
    for _index, reactors in observed:
        for reactor in reactors:
            if reactor.external_id and reactor.name:
                ids_by_name[reactor.reaction_key, reactor.name.casefold()].add(reactor.external_id)
    for index, reactors in observed:
        for reactor in reactors:
            person = _person(reactor)
            if reactor.external_id is None:
                same_name = ids_by_name[reactor.reaction_key, (reactor.name or "").casefold()]
                if len(same_name) == 1:
                    (person,) = same_name
            known = people.get((reactor.reaction_key, person))
            if known is None:
                people[reactor.reaction_key, person] = replace(reactor, export_index=index)
                continue
            best = reactor if reactor.external_id else known
            people[reactor.reaction_key, person] = replace(
                best,
                name=reactor.name or known.name,
                reacted_at=reactor.reacted_at or known.reacted_at,
                export_index=index,
                may_be_withdrawn=reactor.may_be_withdrawn,
            )
    totals: Counter[str] = Counter()
    for item in latest:
        totals[item["emoji"]] += item["count"]
    named = Counter(key for key, _person_key in people)
    newest = observed[-1][0]
    united = [
        replace(reactor, may_be_withdrawn=True)
        if reactor.export_index != newest and named[reactor.reaction_key] > totals[key]
        else reactor
        for (key, _person_key), reactor in people.items()
    ]
    return sorted(united, key=lambda r: (r.reaction_key, _person(r)))


def _only_custom(reactions: Iterable[Mapping[str, Any]]) -> tuple[str, int] | None:
    found = [
        (item["emoji"], item["count"])
        for item in reactions
        if item.get("type") == CUSTOM and not item.get("kind_missing")
    ]
    return found[0] if len(found) == 1 else None


def align_custom_emoji(
    exports: Sequence[Mapping[str, list[dict[str, Any]]]],
) -> list[dict[str, str]]:
    """Find one name for one custom emoji: new names per export, oldest export first.

    A custom emoji is known only by its file name, which Telegram numbers anew in every export.
    So two names can mean one emoji, and one name can mean two. Messages that stand in two exports
    with one custom reaction and an equal count show which names go together.
    """
    names: list[dict[str, str]] = [{} for _ in exports]
    single = [
        {
            message_id: only
            for message_id, reactions in export.items()
            if (only := _only_custom(reactions)) is not None
        }
        for export in exports
    ]
    for older in reversed(range(len(exports) - 1)):
        another_emoji: set[str] = set()
        same_emoji: set[str] = set()
        for newer in range(older + 1, len(exports)):
            matches = Counter(
                (path, single[newer][message_id][0])
                for message_id, (path, count) in single[older].items()
                if message_id in single[newer] and single[newer][message_id][1] == count
            )
            partners: defaultdict[str, set[str]] = defaultdict(set)
            partners_back: defaultdict[str, set[str]] = defaultdict(set)
            for old_path, new_path in matches:
                partners[old_path].add(new_path)
                partners_back[new_path].add(old_path)
            for (old_path, new_path), seen in matches.items():
                if (
                    old_path not in names[older]
                    and seen >= _SAME_EMOJI_MESSAGES
                    and len(partners[old_path]) == len(partners_back[new_path]) == 1
                ):
                    names[older][old_path] = names[newer].get(new_path, new_path)
            for path in partners.keys() | partners_back.keys():
                if path in partners[path]:
                    same_emoji.add(path)
                else:
                    another_emoji.add(path)
        for path in another_emoji - same_emoji - names[older].keys():
            names[older][path] = f"{path} #{older + 1}"[-_KEY_LENGTH:]
    return names


def rename_reactions(
    reactions: list[dict[str, Any]], names: Mapping[str, str]
) -> list[dict[str, Any]]:
    if not names:
        return reactions
    return _sorted(
        [
            {**item, "emoji": names.get(item["emoji"], item["emoji"])}
            if item.get("type") == CUSTOM
            else item
            for item in reactions
        ]
    )


def rename_reactors(reactors: list[Reactor], names: Mapping[str, str]) -> list[Reactor]:
    if not names:
        return reactors
    return [
        replace(item, reaction_key=names.get(item.reaction_key, item.reaction_key))
        for item in reactors
    ]
