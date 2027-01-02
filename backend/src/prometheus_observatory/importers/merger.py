"""Deterministic multi-export Telegram merger and reconciliation engine.

Merges N >= 2 overlapping Telegram exports (HTML directories/tarballs and/or JSON exports)
for the same conversation while:
- ordering exports chronologically (permutation-invariant by default),
- preserving messages deleted between older and newer exports (and restoring reply chains),
- reconstructing chronological text revision chains across edits,
- reconciling bidirectional sender identity upgrades/losses (including Deleted Account),
- tracking display-name alias history and reaction evolution across exports, and
- emitting both portable Telegram-compatible JSON exports and auditable MergeManifests.
"""

from __future__ import annotations

import functools
import hashlib
import json
import lzma
import statistics
import tarfile
import zlib
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import ijson
from lxml import etree

from ..reactions import (
    Reactor,
    align_custom_emoji,
    message_reactors,
    normalize_reactions,
    reactions_hash,
    read_reactors,
    rename_reactions,
    rename_reactors,
    unite_reactors,
)
from ..text import text_hash
from .base import ConversationMetadata, NormalizedAttachment, NormalizedMessage
from .telegram import TelegramParser, TimeBasis, telegram_time_basis
from .telegram_html import PAGE_PATTERN, TelegramHTMLParser, page_order

MERGE_POLICY_VERSION = "hetaira-export-merge-v2"
DELETED_ACCOUNT_NAMES = frozenset({"Deleted Account", "Удалённый аккаунт", "Удаленный аккаунт"})
DELETED_ACCOUNT_NAMES_CF = frozenset(name.casefold() for name in DELETED_ACCOUNT_NAMES)
GENERIC_EXPORT_TITLES_CF = frozenset(
    {"", "exported data", "telegram export", "telegram html export", "untitled"}
)
FALLBACK_SENDER_NAMES_CF = frozenset(
    {"системное сообщение", "неизвестный отправитель", "unknown"}
)
_EPOCH_MIN = datetime(1970, 1, 1, tzinfo=UTC)
IDENTITY_BASIS_PRIORITY: dict[str, int] = {
    "telegram_user_id": 4,
    "telegram_json_from_id": 4,
    "telegram_username": 3,
    "source_directory_mapping": 2,
    "unresolved_sender_run": 1,
    "system": 0,
}

_HTML_PARSER = TelegramHTMLParser()
_JSON_PARSER = TelegramParser()


class ExportMergeError(ValueError):
    """Base error for invalid multi-export merge requests."""


class ExportMergeCompatibilityError(ExportMergeError):
    """Raised when input exports appear to come from incompatible/unrelated chats."""


@dataclass(frozen=True)
class ExportInput:
    path: Path
    platform: str | None = None
    label: str | None = None


@dataclass(frozen=True)
class ExportSummary:
    export_index: int
    label: str
    path: str
    platform: str
    source_hash: str
    external_conversation_id: str
    title: str
    message_count: int
    duplicate_external_ids: int
    min_external_id: str
    max_external_id: str
    min_numeric_id: int | None
    max_numeric_id: int | None
    min_sent_at: str
    max_sent_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "export_index": self.export_index,
            "label": self.label,
            "path": self.path,
            "platform": self.platform,
            "source_hash": self.source_hash,
            "external_conversation_id": self.external_conversation_id,
            "title": self.title,
            "message_count": self.message_count,
            "duplicate_external_ids": self.duplicate_external_ids,
            "min_external_id": self.min_external_id,
            "max_external_id": self.max_external_id,
            "min_sent_at": self.min_sent_at,
            "max_sent_at": self.max_sent_at,
        }


@dataclass(frozen=True)
class MergedTextRevision:
    revision_number: int
    text: str
    text_hash: str
    revision_kind: str
    edited_at: datetime | None
    first_seen_export: int
    observed_in_exports: tuple[int, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "revision_number": self.revision_number,
            "text": self.text,
            "text_hash": self.text_hash,
            "revision_kind": self.revision_kind,
            "edited_at": _iso(self.edited_at) if self.edited_at else None,
            "first_seen_export": self.first_seen_export,
            "observed_in_exports": list(self.observed_in_exports),
        }


@dataclass(slots=True)
class MergedMessageRecord:
    external_id: str
    merge_status: str
    presence_status: str
    message_type: str
    tombstone: bool
    sent_at: datetime
    source_local_timestamp: str | None
    source_timezone_assumption: str | None
    resolution_confidence: float
    sender_external_id: str | None
    sender_name: str
    sender_identity_basis: str
    reply_to_external_id: str | None
    forwarded_from: str | None
    revisions: list[MergedTextRevision]
    reactions: list[dict[str, Any]]
    reactions_hash: str
    reaction_history: list[dict[str, Any]]
    observed_sender_names: list[dict[str, Any]]
    attachments: list[NormalizedAttachment]
    media: list[dict[str, Any]]
    links: list[str]
    present_in_exports: list[int]
    absent_from_later_exports: list[int]
    absent_from_earlier_exports: list[int]
    outside_later_coverage_exports: list[int] = field(default_factory=list)
    identity_preserved_from_older: bool = False
    identity_upgraded_from_newer: bool = False
    became_deleted_account: bool = False
    sender_renamed: bool = False
    identity_conflict: bool = False
    reply_conflict: bool = False
    media_reconciled: bool = False
    source_metadata: dict[str, Any] = field(default_factory=dict)
    # Names of people: never part of `merge_provenance`, which is stored for good.
    reactors: list[Reactor] = field(default_factory=list)

    @property
    def latest_text(self) -> str:
        return self.revisions[-1].text

    @property
    def latest_edited_at(self) -> datetime | None:
        return self.revisions[-1].edited_at

    def merge_provenance(self) -> dict[str, Any]:
        return {
            "merge_policy_version": MERGE_POLICY_VERSION,
            "merge_status": self.merge_status,
            "presence_status": self.presence_status,
            "present_in_exports": self.present_in_exports,
            "absent_from_later_exports": self.absent_from_later_exports,
            "absent_from_earlier_exports": self.absent_from_earlier_exports,
            "outside_later_coverage_exports": self.outside_later_coverage_exports,
            "sender_identity_basis": self.sender_identity_basis,
            "reply_to_external_id": self.reply_to_external_id,
            "observed_sender_names": self.observed_sender_names,
            "reaction_history": self.reaction_history,
            "identity_preserved_from_older": self.identity_preserved_from_older,
            "identity_upgraded_from_newer": self.identity_upgraded_from_newer,
            "became_deleted_account": self.became_deleted_account,
            "sender_renamed": self.sender_renamed,
            "identity_conflict": self.identity_conflict,
            "reply_conflict": self.reply_conflict,
            "media_reconciled": self.media_reconciled,
            "revision_count": len(self.revisions),
        }

    def to_telegram_json_message(self) -> dict[str, Any]:
        msg_id: int | str = (
            int(self.external_id) if _is_ascii_digits(self.external_id) else self.external_id
        )
        merge_payload: dict[str, Any] = {
            **self.merge_provenance(),
            "sender_identity_basis": self.sender_identity_basis,
            "tombstone": self.tombstone,
            "source_local_timestamp": self.source_local_timestamp,
            "source_timezone_assumption": self.source_timezone_assumption,
            "resolution_confidence": self.resolution_confidence,
            "revisions": [rev.to_dict() for rev in self.revisions],
            **_marks_of(self.source_metadata),
        }
        if self.reactors:
            merge_payload["reactors"] = [reactor.to_dict() for reactor in self.reactors]
        if self.links:
            merge_payload["links"] = list(self.links)
        if self.media:
            merge_payload["media"] = list(self.media)
        if self.attachments:
            merge_payload["attachments"] = [
                {
                    "path": att.path,
                    "media_type": att.media_type,
                    "caption": att.caption,
                    "metadata": dict(att.metadata or {}),
                }
                for att in self.attachments
            ]
        payload: dict[str, Any] = {
            "id": msg_id,
            "type": self.message_type,
            "date": _iso(self.sent_at),
            "date_unixtime": str(int(self.sent_at.timestamp())),
            "from": self.sender_name,
            "text": self.latest_text,
            "reactions": self.reactions,
            "hetaira_merge": merge_payload,
        }
        if self.sender_external_id is not None:
            payload["from_id"] = self.sender_external_id
        if self.reply_to_external_id is not None:
            payload["reply_to_message_id"] = (
                int(self.reply_to_external_id)
                if _is_ascii_digits(self.reply_to_external_id)
                else self.reply_to_external_id
            )
        if self.forwarded_from:
            payload["forwarded_from"] = self.forwarded_from
        media_fields = _canonical_media_fields(self.source_metadata, self.media)
        if media_fields.get("media_type"):
            payload["media_type"] = media_fields["media_type"]
        if media_fields.get("sticker_emoji"):
            payload["sticker_emoji"] = media_fields["sticker_emoji"]
        if self.latest_edited_at is not None:
            payload["edited"] = _iso(self.latest_edited_at)
        if media_fields.get("file"):
            payload["file"] = media_fields["file"]
        elif self.attachments:
            first_included = next(
                (a for a in self.attachments if not a.path.startswith("telegram-html://")),
                None,
            )
            if first_included is not None:
                payload["file"] = first_included.path
        return payload


@dataclass(frozen=True)
class MergeManifest:
    policy_version: str
    merge_hash: str
    conversation_external_id: str
    conversation_title: str
    primary_platform: str
    source_namespace: str
    compatibility_basis: str
    exports: list[ExportSummary]
    counts: dict[str, int]
    warnings: list[str]
    identity_conflicts: list[dict[str, Any]]
    reply_conflicts: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "policy_version": self.policy_version,
            "merge_hash": self.merge_hash,
            "conversation_external_id": self.conversation_external_id,
            "conversation_title": self.conversation_title,
            "primary_platform": self.primary_platform,
            "source_namespace": self.source_namespace,
            "compatibility_basis": self.compatibility_basis,
            "exports": [exp.to_dict() for exp in self.exports],
            "counts": dict(self.counts),
            "warnings": list(self.warnings),
            "identity_conflicts": list(self.identity_conflicts),
            "reply_conflicts": list(self.reply_conflicts),
        }


@dataclass
class MergeResult:
    manifest: MergeManifest
    messages: list[MergedMessageRecord]


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _marks_of(metadata: dict[str, Any]) -> dict[str, Any]:
    """The marks of quotes, links and code, with the text they belong to."""
    return {key: metadata[key] for key in ("spans", "spans_of") if metadata.get(key)}


def _source_mapping(metadata: dict[str, Any] | None) -> dict[str, Any]:
    source = (metadata or {}).get("source")
    return source if isinstance(source, dict) else {}


def _canonical_media_fields(
    metadata: dict[str, Any] | None,
    media: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Lift Telegram media_type / sticker_emoji / file onto the stored message payload."""
    meta = metadata or {}
    source = _source_mapping(meta)
    media_type = meta.get("media_type") or source.get("media_type")
    sticker_emoji = meta.get("sticker_emoji") or source.get("sticker_emoji")
    file_path = meta.get("file") or source.get("file") or source.get("photo")
    if not media_type or not sticker_emoji or not file_path:
        for entry in media or meta.get("media") or []:
            if not isinstance(entry, dict):
                continue
            media_type = media_type or entry.get("media_type")
            sticker_emoji = sticker_emoji or entry.get("sticker_emoji")
            file_path = file_path or entry.get("path")
            if media_type and sticker_emoji and file_path:
                break
    fields: dict[str, Any] = {}
    if isinstance(media_type, str) and media_type:
        fields["media_type"] = media_type
    if isinstance(sticker_emoji, str) and sticker_emoji:
        fields["sticker_emoji"] = sticker_emoji
    if isinstance(file_path, str) and file_path:
        fields["file"] = file_path
    return fields


def _iso(dt: datetime) -> str:
    return _ensure_utc(dt).isoformat()


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    return _ensure_utc(parsed)


def _is_ascii_digits(value: str) -> bool:
    return bool(value) and value.isascii() and value.isdigit()


def _numeric_id(external_id: str) -> int | None:
    return int(external_id) if _is_ascii_digits(external_id) else None


def _is_deleted_or_missing_sender_name(msg: NormalizedMessage) -> bool:
    name = (msg.sender_name or "").strip()
    if not name:
        return True
    name_cf = name.casefold()
    if name_cf in DELETED_ACCOUNT_NAMES_CF:
        return True
    if msg.message_type == "message":
        raw_source = msg.metadata.get("source")
        if (
            isinstance(raw_source, dict)
            and raw_source.get("from") is None
            and raw_source.get("actor") is None
        ):
            return True
        if name_cf in FALLBACK_SENDER_NAMES_CF:
            return True
    return False


def detect_export_platform(path: Path) -> str:
    if not path.exists():
        raise FileNotFoundError(f"Export path does not exist: {path}")
    if path.is_dir():
        if any(path.glob("messages*.html")):
            return "telegram_html"
        raise ExportMergeError(
            f"Directory '{path}' does not contain Telegram HTML messages*.html pages."
        )
    if tarfile.is_tarfile(path):
        with tarfile.open(path, mode="r") as archive:
            if any(
                member.isfile() and PAGE_PATTERN.match(Path(member.name).name)
                for member in archive.getmembers()
            ):
                return "telegram_html"
        raise ExportMergeError(
            f"Tar archive '{path}' does not contain Telegram HTML messages*.html pages."
        )
    if path.suffix.lower() == ".json":
        return "telegram"
    raise ExportMergeError(
        f"Cannot auto-detect Telegram export platform for '{path}'; specify platform explicitly."
    )


def compute_export_source_hash(path: Path, platform: str) -> str:
    digest = hashlib.sha256()
    if path.is_dir():
        if platform != "telegram_html":
            raise ExportMergeError(f"Directory input is only supported for telegram_html: {path}")
        pages = sorted((p.name for p in path.glob("messages*.html")), key=page_order)
        if not pages:
            raise ExportMergeError(f"No messages*.html files found in '{path}'.")
        for page_name in pages:
            page_path = path / page_name
            size = page_path.stat().st_size
            digest.update(f"page:{page_name}:{size}\n".encode())
            with page_path.open("rb") as fh:
                while chunk := fh.read(1024 * 1024):
                    digest.update(chunk)
        return digest.hexdigest()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _parser_for(platform: str) -> TelegramHTMLParser | TelegramParser:
    if platform == "telegram_html":
        return _HTML_PARSER
    if platform == "telegram":
        return _JSON_PARSER
    raise ExportMergeError(f"Unsupported export platform for merge: '{platform}'.")


def _merge_time_basis(exports: list[ExportInput]) -> TimeBasis:
    """Read every export with one clock: exact only when all of them are exact."""
    for spec in exports:
        path = Path(spec.path)
        try:
            platform = spec.platform or detect_export_platform(path)
            basis = (
                telegram_time_basis(path)
                if platform == "telegram"
                else _HTML_PARSER.time_basis(path)
            )
            if basis != "exact":
                return "local"
        except (
            ValueError,
            OSError,
            EOFError,
            tarfile.TarError,
            zlib.error,
            lzma.LZMAError,
            ijson.common.JSONError,
        ):
            # The parsing loop reports the broken export with its label.
            return "local"
    return "exact"


@dataclass(slots=True)
class _ParsedExport:
    input_spec: ExportInput
    platform: str
    label: str
    source_hash: str
    metadata: ConversationMetadata
    messages: dict[str, NormalizedMessage]
    duplicate_count: int
    min_external_id: str
    max_external_id: str
    min_numeric_id: int | None
    max_numeric_id: int | None
    min_sent_at: datetime
    max_sent_at: datetime


def _is_synthetic_conversation_id(exp: _ParsedExport) -> bool:
    ext = exp.metadata.external_id.strip()
    title_cf = exp.metadata.title.strip().casefold()
    return (
        exp.platform == "telegram_html"
        or ext.startswith("telegram-html:")
        or title_cf in GENERIC_EXPORT_TITLES_CF
        or ext == exp.metadata.title
    )


def _same_sender_signal(a: NormalizedMessage, b: NormalizedMessage) -> bool:
    if a.message_type == "service" or b.message_type == "service":
        return False
    if a.sender_external_id and b.sender_external_id:
        return a.sender_external_id == b.sender_external_id
    if not _is_deleted_or_missing_sender_name(a) and not _is_deleted_or_missing_sender_name(b):
        return a.sender_name.strip().casefold() == b.sender_name.strip().casefold()
    return False


def _media_signature(msg: NormalizedMessage) -> set[str]:
    sigs: set[str] = set()
    for entry in msg.metadata.get("media") or []:
        if isinstance(entry, dict):
            title = str(entry.get("title") or "").strip().casefold()
            path = str(entry.get("path") or "").strip().casefold()
            if title:
                sigs.add(f"title:{title}")
            if path:
                sigs.add(f"path:{path}")
    for att in msg.attachments:
        if att.path and not att.path.startswith("telegram-html://"):
            sigs.add(f"att:{att.path.strip().casefold()}")
    return sigs


def _shared_tz_offset_seconds(
    a: _ParsedExport, b: _ParsedExport, shared: list[str]
) -> float:
    if not shared:
        return 0.0
    sample = shared if len(shared) <= 200 else [*shared[:100], *shared[-100:]]
    deltas = [
        (_ensure_utc(b.messages[k].sent_at) - _ensure_utc(a.messages[k].sent_at)).total_seconds()
        for k in sample
    ]
    med = float(statistics.median(deltas))
    if abs(med) > 86400:
        return 0.0
    snapped = round(med / 900.0) * 900.0
    if abs(med - snapped) <= 60.0:
        return snapped
    return 0.0


def _compare_exports_signals(a: _ParsedExport, b: _ParsedExport) -> int:
    """Pairwise chronological comparator on shared signals (-1: a<b, +1: a>b, 0: tie)."""
    shared = sorted(set(a.messages) & set(b.messages))
    tz_offset = _shared_tz_offset_seconds(a, b, shared)
    adj_a_max_sent = a.max_sent_at + timedelta(seconds=tz_offset)

    # Shared-ID explicit edit progression (only meaningful when both exports capture edited_at;
    # Telegram HTML never records edit timestamps, so HTML vs JSON must not vote on missing edits).
    both_support_edited_at = a.platform == "telegram" and b.platform == "telegram"
    shared_edit_votes = 0
    max_shared_edit_a: datetime | None = None
    max_shared_edit_b: datetime | None = None
    shared_tombstone_votes = 0
    shared_deleted_acct_votes = 0
    shared_rx_a = 0
    shared_rx_b = 0
    for k in shared:
        ma, mb = a.messages[k], b.messages[k]
        if both_support_edited_at:
            ea = _ensure_utc(ma.edited_at) if ma.edited_at is not None else None
            eb = _ensure_utc(mb.edited_at) if mb.edited_at is not None else None
            if ea is not None and (max_shared_edit_a is None or ea > max_shared_edit_a):
                max_shared_edit_a = ea
            if eb is not None and (max_shared_edit_b is None or eb > max_shared_edit_b):
                max_shared_edit_b = eb
            if eb is not None and (ea is None or eb > ea):
                shared_edit_votes += 1
            elif ea is not None and (eb is None or ea > eb):
                shared_edit_votes -= 1

        if not ma.tombstone and mb.tombstone:
            shared_tombstone_votes += 1
        elif ma.tombstone and not mb.tombstone:
            shared_tombstone_votes -= 1

        da = _is_deleted_or_missing_sender_name(ma)
        db = _is_deleted_or_missing_sender_name(mb)
        if not da and db:
            shared_deleted_acct_votes += 1
        elif da and not db:
            shared_deleted_acct_votes -= 1

        shared_rx_a += sum(r["count"] for r in normalize_reactions(ma.metadata.get("reactions")))
        shared_rx_b += sum(r["count"] for r in normalize_reactions(mb.metadata.get("reactions")))

    # 1. Frontier advancement: numeric IDs are timezone-independent in Telegram chats.
    frontier_dir = 0
    if a.max_numeric_id is not None and b.max_numeric_id is not None:
        if a.max_numeric_id < b.max_numeric_id:
            frontier_dir = -1
        elif a.max_numeric_id > b.max_numeric_id:
            frontier_dir = 1
    if frontier_dir == 0:
        if adj_a_max_sent < b.max_sent_at:
            frontier_dir = -1
        elif adj_a_max_sent > b.max_sent_at:
            frontier_dir = 1

    # Respect frontier unless shared explicit edit timestamps prove an edit occurred AFTER
    # the opposing export's newest message (and both formats actually record edited_at).
    if frontier_dir < 0:
        a_edited_after_b = bool(
            both_support_edited_at
            and shared_edit_votes < 0
            and max_shared_edit_a is not None
            and (max_shared_edit_a + timedelta(seconds=tz_offset)) > b.max_sent_at
        )
        if not a_edited_after_b:
            return -1
    if frontier_dir > 0:
        b_edited_after_a = bool(
            both_support_edited_at
            and shared_edit_votes > 0
            and max_shared_edit_b is not None
            and max_shared_edit_b > adj_a_max_sent
        )
        if not b_edited_after_a:
            return 1

    # 2. Shared explicit edit timestamps (immune to deletions).
    if shared_edit_votes > 0:
        return -1
    if shared_edit_votes < 0:
        return 1

    # 3. Shared tombstone & Deleted Account monotonic transitions.
    if shared_tombstone_votes > 0:
        return -1
    if shared_tombstone_votes < 0:
        return 1
    if shared_deleted_acct_votes > 0:
        return -1
    if shared_deleted_acct_votes < 0:
        return 1

    # 4. Overlapping numeric-ID window survival count (immune to partial earlier history!).
    if (
        a.min_numeric_id is not None
        and a.max_numeric_id is not None
        and b.min_numeric_id is not None
        and b.max_numeric_id is not None
    ):
        win_lo = max(a.min_numeric_id, b.min_numeric_id)
        win_hi = min(a.max_numeric_id, b.max_numeric_id)
        if win_lo <= win_hi:
            in_win_a = sum(
                1
                for eid in a.messages
                if (n := _numeric_id(eid)) is not None and win_lo <= n <= win_hi
            )
            in_win_b = sum(
                1
                for eid in b.messages
                if (n := _numeric_id(eid)) is not None and win_lo <= n <= win_hi
            )
            if in_win_a > in_win_b:
                return -1
            if in_win_a < in_win_b:
                return 1

    # 5. Shared-message reaction count growth.
    if shared_rx_a < shared_rx_b:
        return -1
    if shared_rx_a > shared_rx_b:
        return 1

    # 6. Remaining frontier tie-break.
    if frontier_dir != 0:
        return frontier_dir
    return 0


def _compare_exports_total(a: _ParsedExport, b: _ParsedExport) -> int:
    sig = _compare_exports_signals(a, b)
    if sig != 0:
        return sig
    if a.source_hash < b.source_hash:
        return -1
    if a.source_hash > b.source_hash:
        return 1
    return 0


class ExportMergeService:
    """Deterministic multi-export Telegram reconciliation service."""

    def merge(
        self,
        exports: list[ExportInput],
        *,
        preserve_input_order: bool = False,
        allow_incompatible: bool = False,
        min_overlap_match_ratio: float = 0.9,
        include_filesystem_paths: bool = True,
    ) -> MergeResult:
        if len(exports) < 2:
            raise ExportMergeError("At least two exports are required for merging.")

        parsed_all: list[_ParsedExport] = []
        time_basis = _merge_time_basis(exports)
        for idx, spec in enumerate(exports):
            path = Path(spec.path)
            display_name = (
                spec.label
                if spec.label
                else (str(path) if include_filesystem_paths else path.name)
            )
            if not path.exists():
                raise FileNotFoundError(f"Export path does not exist: {display_name}")
            try:
                platform = spec.platform or detect_export_platform(path)
                parser = _parser_for(platform)
                src_hash = compute_export_source_hash(path, platform)
                meta = parser.metadata(path)
                msg_map: dict[str, NormalizedMessage] = {}
                dups = 0
                messages = parser.iter_messages(path, time_basis=time_basis)
                for msg in messages:
                    for att in msg.attachments:
                        if not isinstance(att.path, str):
                            raise ExportMergeError(
                                f"Export '{display_name}' contains invalid attachment path."
                            )
                        if att.media_type is not None and not isinstance(att.media_type, str):
                            raise ExportMergeError(
                                f"Export '{display_name}' contains invalid attachment mime_type: "
                                f"{type(att.media_type).__name__}."
                            )
                        if att.caption is not None and not isinstance(att.caption, str):
                            raise ExportMergeError(
                                f"Export '{display_name}' contains invalid attachment caption."
                            )
                        for dim_key in ("width", "height"):
                            val = (att.metadata or {}).get(dim_key)
                            if val is not None and (
                                isinstance(val, bool) or not isinstance(val, int)
                            ):
                                raise ExportMergeError(
                                    f"Export '{display_name}' contains invalid attachment "
                                    f"{dim_key}: {val!r}."
                                )
                    if msg.external_id in msg_map:
                        dups += 1
                    msg_map[msg.external_id] = msg
            except ExportMergeError as exc:
                if not include_filesystem_paths and str(path) in str(exc):
                    raise ExportMergeError(str(exc).replace(str(path), display_name)) from exc
                raise
            except (
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
                OverflowError,
                OSError,
                tarfile.TarError,
                EOFError,
                zlib.error,
                lzma.LZMAError,
                ijson.common.JSONError,
                etree.Error,
            ) as exc:
                raise ExportMergeError(
                    f"Failed to parse export '{display_name}': {exc}"
                ) from exc
            if not msg_map:
                raise ExportMergeError(
                    f"Export '{display_name}' contains zero parseable messages."
                )

            numeric_ids = [
                n for eid in msg_map if (n := _numeric_id(eid)) is not None
            ]
            min_num = min(numeric_ids) if numeric_ids else None
            max_num = max(numeric_ids) if numeric_ids else None
            sorted_eids = sorted(
                msg_map,
                key=lambda e: (
                    0 if _is_ascii_digits(e) else 1,
                    int(e) if _is_ascii_digits(e) else 0,
                    e,
                ),
            )
            min_ts = min(_ensure_utc(m.sent_at) for m in msg_map.values())
            max_ts = max(_ensure_utc(m.sent_at) for m in msg_map.values())
            label = spec.label or path.name or f"export-{idx + 1}"
            parsed_all.append(
                _ParsedExport(
                    input_spec=spec,
                    platform=platform,
                    label=label,
                    source_hash=src_hash,
                    metadata=meta,
                    messages=msg_map,
                    duplicate_count=dups,
                    min_external_id=sorted_eids[0],
                    max_external_id=sorted_eids[-1],
                    min_numeric_id=min_num,
                    max_numeric_id=max_num,
                    min_sent_at=min_ts,
                    max_sent_at=max_ts,
                )
            )

        warnings: list[str] = []
        if not preserve_input_order:
            # Canonicalize by source_hash first so pairwise sorting is 100% permutation-invariant.
            parsed_all.sort(key=lambda e: e.source_hash)
            parsed_all.sort(key=functools.cmp_to_key(_compare_exports_total))

        # Deduplicate byte-identical exports while recording an explicit warning.
        deduped: list[_ParsedExport] = []
        seen_hashes: set[str] = set()
        for exp in parsed_all:
            if exp.source_hash in seen_hashes:
                warnings.append(
                    f"duplicate_identical_export_skipped:{exp.label}:{exp.source_hash[:12]}"
                )
                continue
            seen_hashes.add(exp.source_hash)
            deduped.append(exp)
        parsed_exports = deduped

        if not preserve_input_order:
            for prev, curr in zip(parsed_exports, parsed_exports[1:], strict=False):
                if _compare_exports_signals(prev, curr) == 0:
                    warnings.append(
                        f"ambiguous_chronological_tie:{prev.label}:{curr.label}"
                    )

        # Validate conversation compatibility across all exports.
        compatibility_basis = self._check_compatibility(
            parsed_exports,
            allow_incompatible=allow_incompatible,
            min_overlap_match_ratio=min_overlap_match_ratio,
            warnings=warnings,
        )

        # Build ExportSummary list in final chronological order.
        summaries = [
            ExportSummary(
                export_index=i,
                label=exp.label,
                path=(str(exp.input_spec.path) if include_filesystem_paths else exp.label),
                platform=exp.platform,
                source_hash=exp.source_hash,
                external_conversation_id=exp.metadata.external_id,
                title=exp.metadata.title,
                message_count=len(exp.messages),
                duplicate_external_ids=exp.duplicate_count,
                min_external_id=exp.min_external_id,
                max_external_id=exp.max_external_id,
                min_numeric_id=exp.min_numeric_id,
                max_numeric_id=exp.max_numeric_id,
                min_sent_at=_iso(exp.min_sent_at),
                max_sent_at=_iso(exp.max_sent_at),
            )
            for i, exp in enumerate(parsed_exports)
        ]

        # Reconcile every distinct external_id in deterministic order (PYTHONHASHSEED-invariant).
        all_external_ids: set[str] = set()
        for exp in parsed_exports:
            all_external_ids.update(exp.messages.keys())

        ordered_external_ids = sorted(
            all_external_ids,
            key=lambda e: (
                0 if _is_ascii_digits(e) else 1,
                int(e) if _is_ascii_digits(e) else 0,
                e,
            ),
        )

        identity_conflicts: list[dict[str, Any]] = []
        reply_conflicts: list[dict[str, Any]] = []
        merged_records: list[MergedMessageRecord] = []

        emoji_names = align_custom_emoji(
            [
                {
                    eid: normalize_reactions(msg.metadata.get("reactions"))
                    for eid, msg in exp.messages.items()
                }
                for exp in parsed_exports
            ]
        )

        for eid in ordered_external_ids:
            observations: list[tuple[int, NormalizedMessage]] = [
                (i, exp.messages[eid])
                for i, exp in enumerate(parsed_exports)
                if eid in exp.messages
            ]
            rec = self._reconcile_message(
                eid,
                observations,
                parsed_exports,
                emoji_names,
                identity_conflicts=identity_conflicts,
                reply_conflicts=reply_conflicts,
            )
            merged_records.append(rec)

        merged_records.sort(
            key=lambda r: (
                _ensure_utc(r.sent_at),
                0 if _is_ascii_digits(r.external_id) else 1,
                int(r.external_id) if _is_ascii_digits(r.external_id) else 0,
                r.external_id,
            )
        )

        # Count surviving replies pointing to recovered deleted messages!
        recovered_deleted_ids = {
            r.external_id for r in merged_records if r.merge_status == "recovered_deleted"
        }
        recovered_reply_targets = sum(
            1
            for r in merged_records
            if r.reply_to_external_id in recovered_deleted_ids
            and r.merge_status != "recovered_deleted"
        )

        counts = {
            "export_count": len(parsed_exports),
            "total_merged_messages": len(merged_records),
            "unchanged": sum(1 for r in merged_records if r.merge_status == "unchanged"),
            "recovered_deleted": len(recovered_deleted_ids),
            "outside_later_coverage": sum(
                1 for r in merged_records if r.merge_status == "outside_later_coverage"
            ),
            "added_in_newer": sum(1 for r in merged_records if r.merge_status == "added_in_newer"),
            "backfilled_missing": sum(
                1 for r in merged_records if r.merge_status == "backfilled_missing"
            ),
            "edited": sum(1 for r in merged_records if r.merge_status == "edited"),
            "tombstoned": sum(1 for r in merged_records if r.merge_status == "tombstoned"),
            "metadata_updated": sum(
                1 for r in merged_records if r.merge_status == "metadata_updated"
            ),
            "total_revisions": sum(len(r.revisions) for r in merged_records),
            "multi_revision_messages": sum(1 for r in merged_records if len(r.revisions) > 1),
            "identity_preserved_from_older": sum(
                1 for r in merged_records if r.identity_preserved_from_older
            ),
            "identity_upgraded_from_newer": sum(
                1 for r in merged_records if r.identity_upgraded_from_newer
            ),
            "became_deleted_account": sum(
                1 for r in merged_records if r.became_deleted_account
            ),
            "sender_renamed": sum(1 for r in merged_records if r.sender_renamed),
            "reaction_updated": sum(1 for r in merged_records if len(r.reaction_history) > 1),
            "media_reconciled": sum(1 for r in merged_records if r.media_reconciled),
            "recovered_reply_targets": recovered_reply_targets,
            "identity_conflicts": len(identity_conflicts),
            "reply_conflicts": len(reply_conflicts),
        }

        # Deterministic merge hash over input hashes + per-message revision/presence fingerprints.
        digest = hashlib.sha256()
        digest.update(
            json.dumps(
                {
                    "policy": MERGE_POLICY_VERSION,
                    "sources": [s.source_hash for s in summaries],
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        )
        for rec in merged_records:
            digest.update(
                json.dumps(
                    [
                        rec.external_id,
                        rec.merge_status,
                        rec.sender_external_id,
                        rec.sender_name,
                        [rev.text_hash for rev in rec.revisions],
                        rec.reactions_hash,
                        rec.present_in_exports,
                    ],
                    ensure_ascii=False,
                    separators=(",", ":"),
                ).encode("utf-8")
            )
        merge_hash = digest.hexdigest()

        newest = parsed_exports[-1]
        # Prefer the most recent export with a real platform chat ID (e.g. Telegram JSON) over a
        # synthetic title-hashed ID (e.g. Telegram HTML) so mixed-format merges preserve identity.
        non_synthetic = [e for e in parsed_exports if not _is_synthetic_conversation_id(e)]
        identity_owner = non_synthetic[-1] if non_synthetic else newest
        manifest = MergeManifest(
            policy_version=MERGE_POLICY_VERSION,
            merge_hash=merge_hash,
            conversation_external_id=identity_owner.metadata.external_id,
            conversation_title=newest.metadata.title,
            primary_platform=identity_owner.platform,
            source_namespace=identity_owner.metadata.source_namespace,
            compatibility_basis=compatibility_basis,
            exports=summaries,
            counts=counts,
            warnings=warnings,
            identity_conflicts=identity_conflicts,
            reply_conflicts=reply_conflicts,
        )
        return MergeResult(manifest=manifest, messages=merged_records)

    def _check_compatibility(
        self,
        exports: list[_ParsedExport],
        *,
        allow_incompatible: bool,
        min_overlap_match_ratio: float,
        warnings: list[str],
    ) -> str:
        if len(exports) <= 1:
            return "single_unique_export"

        ext_ids = {exp.metadata.external_id for exp in exports}
        titles = {exp.metadata.title for exp in exports}
        same_ext_id = len(ext_ids) == 1
        verified_overlap_any = False

        # Check all pairs with overlapping IDs plus all adjacent chronological pairs.
        pairs_to_check: list[tuple[bool, _ParsedExport, _ParsedExport]] = []
        for i in range(len(exports)):
            for j in range(i + 1, len(exports)):
                is_adjacent = j == i + 1
                pairs_to_check.append((is_adjacent, exports[i], exports[j]))

        for is_adjacent, prev, curr in pairs_to_check:
            pair_same_id = prev.metadata.external_id == curr.metadata.external_id
            pair_synthetic = _is_synthetic_conversation_id(prev) or _is_synthetic_conversation_id(
                curr
            )
            overlap = sorted(set(prev.messages) & set(curr.messages))
            if not overlap:
                if not is_adjacent:
                    continue
                if pair_same_id and not (
                    pair_synthetic
                    and prev.metadata.title.strip().casefold() in GENERIC_EXPORT_TITLES_CF
                ):
                    continue
                if allow_incompatible:
                    warnings.append(
                        f"forced_merge_without_overlap:{prev.label}:{curr.label}"
                    )
                    continue
                raise ExportMergeCompatibilityError(
                    f"Exports '{prev.label}' ({prev.metadata.external_id}) and "
                    f"'{curr.label}' ({curr.metadata.external_id}) share zero overlapping "
                    "message IDs without a verifiable shared conversation identifier."
                )

            sample = (
                overlap
                if len(overlap) <= 500
                else [*overlap[:250], *overlap[-250:]]
            )
            ts_matches = 0
            tz_aligned_matches = 0
            non_empty_eids: list[str] = []
            non_empty_text_matches = 0
            non_empty_strict_matches = 0
            non_empty_consistent = 0
            empty_consistent = 0
            empty_count = 0

            for eid in sample:
                a, b = prev.messages[eid], curr.messages[eid]
                delta = abs((_ensure_utc(a.sent_at) - _ensure_utc(b.sent_at)).total_seconds())
                within_24h = delta <= 86400
                tz_aligned = within_24h and (delta % 900 <= 60 or (900 - (delta % 900)) <= 60)
                conflicting_ids = bool(
                    a.sender_external_id
                    and b.sender_external_id
                    and a.sender_external_id != b.sender_external_id
                )
                if within_24h:
                    ts_matches += 1
                if tz_aligned:
                    tz_aligned_matches += 1
                if a.text.strip() or b.text.strip():
                    non_empty_eids.append(eid)
                    cross_format = prev.metadata.platform != curr.metadata.platform
                    same_text = within_24h and (
                        text_hash(a.text) == text_hash(b.text)
                        or (
                            cross_format
                            and " ".join(a.text.split()) == " ".join(b.text.split())
                        )
                    )
                    if same_text:
                        non_empty_text_matches += 1
                        if not conflicting_ids:
                            non_empty_consistent += 1
                        if tz_aligned and not conflicting_ids:
                            non_empty_strict_matches += 1
                    elif tz_aligned and not conflicting_ids and _same_sender_signal(a, b):
                        non_empty_consistent += 1
                else:
                    empty_count += 1
                    media_a, media_b = _media_signature(a), _media_signature(b)
                    same_media = bool(media_a and media_b and (media_a & media_b))
                    if tz_aligned and not conflicting_ids and (
                        _same_sender_signal(a, b) or same_media
                    ):
                        empty_consistent += 1

            ts_ratio = ts_matches / len(sample)
            tz_ratio = tz_aligned_matches / len(sample)

            pair_generic_synthetic = (
                pair_synthetic
                and prev.metadata.title.strip().casefold() in GENERIC_EXPORT_TITLES_CF
            )

            if pair_same_id and not pair_generic_synthetic:
                if ts_ratio < 0.8:
                    if allow_incompatible:
                        warnings.append(
                            f"forced_merge_timestamp_mismatch:{prev.label}:{curr.label}:{ts_ratio:.3f}"
                        )
                        continue
                    raise ExportMergeCompatibilityError(
                        f"Exports '{prev.label}' and '{curr.label}' share conversation ID "
                        f"'{prev.metadata.external_id}' but overlapping message timestamps diverge "
                        f"({ts_matches}/{len(sample)} = {ts_ratio:.1%})."
                    )
                if pair_synthetic:
                    if non_empty_eids:
                        consistent_ratio = non_empty_consistent / len(non_empty_eids)
                        text_ratio = non_empty_text_matches / len(non_empty_eids)
                        too_divergent = (
                            (
                                len(non_empty_eids) >= 5
                                and text_ratio < 0.65
                                and consistent_ratio < 0.75
                            )
                            or (len(non_empty_eids) >= 2 and consistent_ratio < 0.5)
                            or (len(non_empty_eids) == 1 and non_empty_consistent == 0)
                        )
                        if too_divergent:
                            if allow_incompatible:
                                warnings.append(
                                    f"forced_merge_synthetic_id_mismatch:{prev.label}:{curr.label}"
                                )
                                continue
                            raise ExportMergeCompatibilityError(
                                f"Exports '{prev.label}' and '{curr.label}' share default/synthetic"
                                f" title '{prev.metadata.title}' but overlapping messages are "
                                f"incompatible (text {non_empty_text_matches}/"
                                f"{len(non_empty_eids)}, consistent "
                                f"{non_empty_consistent}/{len(non_empty_eids)})."
                            )
                    elif empty_count > 0 and (empty_consistent / empty_count) < 0.5:
                        if allow_incompatible:
                            warnings.append(
                                f"forced_merge_synthetic_empty_mismatch:{prev.label}:{curr.label}"
                            )
                            continue
                        raise ExportMergeCompatibilityError(
                            f"Exports '{prev.label}' and '{curr.label}' share synthetic/default "
                            f"title '{prev.metadata.title}' and only empty-text overlapping "
                            f"messages without matching sender/media signals "
                            f"({empty_consistent}/{empty_count})."
                        )
                verified_overlap_any = True
                continue

            # Distinct conversation IDs (and generic default-title synthetic IDs such as
            # Telegram HTML `<title>Exported Data</title>`) require strict corroboration.
            min_required_non_empty = (
                2 if min(len(prev.messages), len(curr.messages)) >= 5 else 1
            )
            if len(non_empty_eids) < min_required_non_empty:
                if allow_incompatible:
                    warnings.append(
                        f"forced_merge_insufficient_non_empty_overlap:{prev.label}:{curr.label}"
                    )
                    continue
                raise ExportMergeCompatibilityError(
                    f"Exports '{prev.label}' and '{curr.label}' have different conversation IDs "
                    f"and insufficient non-empty overlapping messages "
                    f"({len(non_empty_eids)} < {min_required_non_empty})."
                )
            strict_ratio = non_empty_strict_matches / len(non_empty_eids)
            single_weak_overlap = False
            if len(non_empty_eids) == 1:
                only_eid = non_empty_eids[0]
                a_only, b_only = prev.messages[only_eid], curr.messages[only_eid]
                if not _same_sender_signal(a_only, b_only) and len(a_only.text.strip()) < 16:
                    single_weak_overlap = True
            if (
                tz_ratio < min_overlap_match_ratio
                or strict_ratio < min_overlap_match_ratio
                or single_weak_overlap
            ):
                if allow_incompatible:
                    warnings.append(
                        f"forced_merge_low_overlap_match:{prev.label}:{curr.label}:{strict_ratio:.3f}"
                    )
                    continue
                raise ExportMergeCompatibilityError(
                    f"Exports '{prev.label}' and '{curr.label}' have incompatible overlapping "
                    f"messages (strict match {non_empty_strict_matches}/{len(non_empty_eids)}"
                    f" = {strict_ratio:.1%}, tz-aligned {tz_ratio:.1%}, "
                    f"threshold {min_overlap_match_ratio:.0%})."
                )
            verified_overlap_any = True

        if len(titles) > 1:
            warnings.append("conversation_title_changed_across_exports")
        if same_ext_id:
            return (
                "external_conversation_id_and_content"
                if verified_overlap_any
                else "external_conversation_id"
            )
        return "content_overlap_verified"

    def _reconcile_message(
        self,
        external_id: str,
        observations: list[tuple[int, NormalizedMessage]],
        exports: list[_ParsedExport],
        emoji_names: list[dict[str, str]],
        *,
        identity_conflicts: list[dict[str, Any]],
        reply_conflicts: list[dict[str, Any]],
    ) -> MergedMessageRecord:
        present = [idx for idx, _ in observations]
        first_idx = present[0]
        last_idx = present[-1]
        num_id = _numeric_id(external_id)

        # Only classify absence in a later export as deletion when the message falls inside
        # that later export's observed coverage window; otherwise record outside_later_coverage.
        absent_later: list[int] = []
        outside_later_coverage: list[int] = []
        last_sent_utc = _ensure_utc(observations[-1][1].sent_at)
        for i in range(last_idx + 1, len(exports)):
            exp = exports[i]
            if (
                num_id is not None
                and exp.min_numeric_id is not None
                and exp.max_numeric_id is not None
            ):
                if exp.min_numeric_id <= num_id <= exp.max_numeric_id:
                    absent_later.append(i)
                else:
                    outside_later_coverage.append(i)
            elif exp.min_sent_at <= last_sent_utc <= exp.max_sent_at:
                absent_later.append(i)
            else:
                outside_later_coverage.append(i)

        absent_earlier: list[int] = []
        for i in range(0, first_idx):
            exp = exports[i]
            if (
                num_id is not None
                and exp.min_numeric_id is not None
                and exp.max_numeric_id is not None
                and exp.min_numeric_id <= num_id <= exp.max_numeric_id
            ):
                absent_earlier.append(i)

        # 1. Reconstruct chronological text revision chain (preserving A -> B -> A and tombstones).
        # HTML compact_text drops blank lines and per-line padding; JSON normalize_text keeps
        # internal whitespace. Distinct parser texts therefore become distinct revisions.
        revisions: list[MergedTextRevision] = []
        for idx, msg in observations:
            digest = text_hash(msg.text)
            same_as_prev = bool(
                revisions
                and revisions[-1].text_hash == digest
                and (revisions[-1].revision_kind == "deleted") == msg.tombstone
            )
            if same_as_prev:
                prev_rev = revisions[-1]
                revisions[-1] = MergedTextRevision(
                    revision_number=prev_rev.revision_number,
                    text=prev_rev.text,
                    text_hash=prev_rev.text_hash,
                    revision_kind=prev_rev.revision_kind,
                    edited_at=prev_rev.edited_at or msg.edited_at,
                    first_seen_export=prev_rev.first_seen_export,
                    observed_in_exports=(*prev_rev.observed_in_exports, idx),
                )
            else:
                rev_num = len(revisions) + 1
                rev_kind = (
                    "deleted" if msg.tombstone else ("edit" if rev_num > 1 else "original")
                )
                revisions.append(
                    MergedTextRevision(
                        revision_number=rev_num,
                        text=msg.text,
                        text_hash=digest,
                        revision_kind=rev_kind,
                        edited_at=msg.edited_at,
                        first_seen_export=idx,
                        observed_in_exports=(idx,),
                    )
                )

        # 2. Bidirectional sender identity & alias reconciliation.
        def _basis_of(msg: NormalizedMessage) -> str:
            if msg.message_type == "service":
                return "system"
            raw_basis = msg.metadata.get("sender_identity_basis")
            if isinstance(raw_basis, str) and raw_basis in IDENTITY_BASIS_PRIORITY:
                return raw_basis
            return "telegram_json_from_id" if msg.sender_external_id else "unresolved_sender_run"

        explicit_real_names_cf = {
            (msg.sender_name or "").strip().casefold()
            for _, msg in observations
            if not msg.metadata.get("joined_sender_inherited")
            and not _is_deleted_or_missing_sender_name(msg)
            and (msg.sender_name or "").strip()
        }
        explicit_resolved_ids = {
            msg.sender_external_id
            for _, msg in observations
            if not msg.metadata.get("joined_sender_inherited") and msg.sender_external_id
        }

        def _is_conflicting_joined(msg: NormalizedMessage) -> bool:
            if not msg.metadata.get("joined_sender_inherited"):
                return False
            if msg.sender_external_id and msg.sender_external_id in explicit_resolved_ids:
                return False
            if not explicit_real_names_cf:
                return False
            name_cf = (msg.sender_name or "").strip().casefold()
            if not name_cf or _is_deleted_or_missing_sender_name(msg):
                return False
            return name_cf not in explicit_real_names_cf

        def _identity_rank(pair: tuple[int, NormalizedMessage]) -> tuple[int, int, int, int, int]:
            idx, msg = pair
            basis = _basis_of(msg)
            explicit_header = 0 if msg.metadata.get("joined_sender_inherited") else 1
            trusted = 0 if _is_conflicting_joined(msg) else 1
            return (
                trusted,
                1 if msg.sender_external_id is not None else 0,
                IDENTITY_BASIS_PRIORITY.get(basis, 0),
                explicit_header,
                idx,
            )

        best_idx, best_id_msg = max(observations, key=_identity_rank)
        winning_sender_id = best_id_msg.sender_external_id
        winning_basis = _basis_of(best_id_msg)

        distinct_non_null_ids = sorted(
            {msg.sender_external_id for _, msg in observations if msg.sender_external_id}
        )
        has_conflicting_joined = any(_is_conflicting_joined(msg) for _, msg in observations)
        has_id_conflict = len(distinct_non_null_ids) > 1 or (
            has_conflicting_joined and winning_sender_id is None and bool(distinct_non_null_ids)
        )
        if has_id_conflict:
            identity_conflicts.append(
                {
                    "external_id": external_id,
                    "observed_sender_ids": distinct_non_null_ids,
                    "chosen_sender_id": winning_sender_id,
                    "chosen_export_index": best_idx,
                }
            )

        latest_obs_idx, latest_msg = observations[-1]
        earliest_obs_idx, earliest_msg = observations[0]
        identity_preserved_from_older = bool(
            winning_sender_id is not None
            and latest_msg.sender_external_id is None
            and best_idx < latest_obs_idx
        )
        identity_upgraded_from_newer = bool(
            winning_sender_id is not None
            and earliest_msg.sender_external_id is None
            and best_idx > earliest_obs_idx
        )

        # Record full chronological name history for provenance, while deriving canonical name
        # strictly from observations consistent with the winning sender identity (retaining
        # verified same-ID `joined=True` renames while rejecting conflicting joined speakers).
        observed_sender_names: list[dict[str, Any]] = []
        for idx, msg in observations:
            name = (msg.sender_name or "").strip()
            if not name:
                continue
            is_deleted_acct = _is_deleted_or_missing_sender_name(msg)
            if (
                not observed_sender_names
                or observed_sender_names[-1]["name"] != name
                or observed_sender_names[-1].get("sender_external_id") != msg.sender_external_id
            ):
                observed_sender_names.append(
                    {
                        "name": name,
                        "export_index": idx,
                        "sender_external_id": msg.sender_external_id,
                        "joined_sender_inherited": bool(
                            msg.metadata.get("joined_sender_inherited")
                        ),
                        "is_deleted_account": is_deleted_acct,
                    }
                )

        if winning_sender_id is not None:
            # Include unresolved explicit headers alongside same-ID observations (e.g. HTML photo
            # lost/gained across exports), while retaining verified same-ID `joined=True` renames.
            consistent_obs = [
                (idx, msg)
                for idx, msg in observations
                if msg.sender_external_id == winning_sender_id
                or (
                    msg.sender_external_id is None
                    and not msg.metadata.get("joined_sender_inherited")
                )
            ]
            chronological_real_names = [
                (msg.sender_name or "").strip()
                for _, msg in consistent_obs
                if not _is_deleted_or_missing_sender_name(msg) and (msg.sender_name or "").strip()
            ]
        else:
            non_conflicting = [
                (idx, msg)
                for idx, msg in observations
                if not _is_conflicting_joined(msg)
            ]
            explicit_non_conflicting = [
                (idx, msg)
                for idx, msg in non_conflicting
                if not msg.metadata.get("joined_sender_inherited")
            ]
            name_source_obs = (
                explicit_non_conflicting if explicit_non_conflicting else non_conflicting
            )
            chronological_real_names = [
                (msg.sender_name or "").strip()
                for _, msg in name_source_obs
                if not _is_deleted_or_missing_sender_name(msg) and (msg.sender_name or "").strip()
            ]

        became_deleted_account = bool(
            chronological_real_names
            and latest_msg.sender_external_id in {winning_sender_id, None}
            and not _is_conflicting_joined(latest_msg)
            and _is_deleted_or_missing_sender_name(latest_msg)
        )
        sender_renamed = len(set(chronological_real_names)) > 1
        canonical_sender_name = (
            chronological_real_names[-1]
            if chronological_real_names
            else (
                (best_id_msg.sender_name or "").strip()
                or (latest_msg.sender_name or "").strip()
                or "Неизвестный отправитель"
            )
        )

        # 3. Reaction evolution history across exports.
        reaction_history: list[dict[str, Any]] = []
        last_rx_hash: str | None = None
        latest_reactions: list[dict[str, Any]] = []
        for idx, msg in observations:
            rx = rename_reactions(
                normalize_reactions(msg.metadata.get("reactions")), emoji_names[idx]
            )
            rx_h = reactions_hash(rx)
            latest_reactions = rx
            if rx_h != last_rx_hash:
                reaction_history.append(
                    {
                        "export_index": idx,
                        "export_label": exports[idx].label,
                        "reactions": rx,
                        "reactions_hash": rx_h,
                    }
                )
                last_rx_hash = rx_h
        latest_rx_hash = last_rx_hash or reactions_hash([])

        # 4. Reply target reconciliation.
        non_null_replies = [
            (idx, msg.reply_to_external_id)
            for idx, msg in observations
            if msg.reply_to_external_id is not None
        ]
        distinct_replies = sorted({target for _, target in non_null_replies})
        has_reply_conflict = len(distinct_replies) > 1
        winning_reply = non_null_replies[-1][1] if non_null_replies else None
        if has_reply_conflict:
            reply_conflicts.append(
                {
                    "external_id": external_id,
                    "observed_reply_targets": distinct_replies,
                    "chosen_reply_target": winning_reply,
                }
            )

        # 5. Media & attachment reconciliation (preserve included attachments across exports).
        merged_attachments: list[NormalizedAttachment] = []
        att_by_key: dict[tuple[str, str], NormalizedAttachment] = {}
        media_entries: list[dict[str, Any]] = []
        seen_media_keys: set[str] = set()
        raw_media_hashes: set[str] = set()
        for _, msg in observations:
            raw_m = msg.metadata.get("media") or []
            raw_media_hashes.add(
                hashlib.sha256(
                    json.dumps(raw_m, sort_keys=True, ensure_ascii=False).encode("utf-8")
                ).hexdigest()
            )
            for entry in raw_m if isinstance(raw_m, list) else []:
                if not isinstance(entry, dict):
                    continue
                mkey = f"{entry.get('title')}|{entry.get('path')}|{entry.get('included')}"
                if mkey not in seen_media_keys:
                    seen_media_keys.add(mkey)
                    media_entries.append(dict(entry))
            for att in msg.attachments:
                is_included = not att.path.startswith("telegram-html://")
                title = str((att.metadata or {}).get("title") or att.path)
                key = (title, "included" if is_included else "placeholder")
                if key not in att_by_key:
                    att_by_key[key] = att
        # Prefer included attachments over placeholder entries for the same title.
        included_titles = {t for t, kind in att_by_key if kind == "included"}
        for (title, kind), att in att_by_key.items():
            if kind == "placeholder" and title in included_titles:
                continue
            merged_attachments.append(att)
        media_reconciled = len(raw_media_hashes) > 1

        # 6. Timestamp, links, and forwarded_from reconciliation (prefer highest confidence).
        best_ts_msg = max(
            (m for _, m in observations),
            key=lambda m: (m.resolution_confidence, m.sent_at),
        )
        reactors = unite_reactors(
            [
                (
                    idx,
                    rename_reactors(
                        message_reactors(msg, sent_at=best_ts_msg.sent_at), emoji_names[idx]
                    ),
                )
                for idx, msg in observations
            ],
            latest_reactions,
        )
        forwarded_from = next(
            (
                str(msg.metadata["forwarded_from"])
                for _, msg in reversed(observations)
                if msg.metadata.get("forwarded_from")
            ),
            None,
        )
        marks = next(
            (
                _marks_of(msg.metadata)
                for _, msg in reversed(observations)
                if msg.metadata.get("spans_of") == revisions[-1].text_hash
            ),
            {},
        )
        media_fields = next(
            (
                fields
                for _, msg in reversed(observations)
                if (fields := _canonical_media_fields(msg.metadata, media_entries))
            ),
            {},
        )
        links: list[str] = []
        for _, msg in observations:
            for link in msg.metadata.get("links") or []:
                if isinstance(link, str) and link not in links:
                    links.append(link)

        # 7. Classify lifecycle status cleanly.
        metadata_changed = bool(
            len(reaction_history) > 1
            or identity_preserved_from_older
            or identity_upgraded_from_newer
            or became_deleted_account
            or sender_renamed
            or has_id_conflict
            or has_reply_conflict
            or media_reconciled
        )
        if absent_later:
            merge_status = "recovered_deleted"
            presence_status = "recovered_deleted"
        elif outside_later_coverage:
            merge_status = "outside_later_coverage"
            presence_status = "outside_later_coverage"
        elif absent_earlier:
            merge_status = "backfilled_missing"
            presence_status = "backfilled"
        elif first_idx > 0:
            merge_status = "added_in_newer"
            presence_status = "observed"
        elif latest_msg.tombstone:
            merge_status = "tombstoned"
            presence_status = "tombstoned"
        elif len(revisions) > 1:
            merge_status = "edited"
            presence_status = "observed"
        elif metadata_changed:
            merge_status = "metadata_updated"
            presence_status = "observed"
        else:
            merge_status = "unchanged"
            presence_status = "observed"

        return MergedMessageRecord(
            external_id=external_id,
            merge_status=merge_status,
            presence_status=presence_status,
            message_type=latest_msg.message_type,
            tombstone=latest_msg.tombstone,
            sent_at=best_ts_msg.sent_at,
            source_local_timestamp=best_ts_msg.source_local_timestamp,
            source_timezone_assumption=best_ts_msg.source_timezone_assumption,
            resolution_confidence=best_ts_msg.resolution_confidence,
            sender_external_id=winning_sender_id,
            sender_name=canonical_sender_name,
            sender_identity_basis=winning_basis,
            reply_to_external_id=winning_reply,
            forwarded_from=forwarded_from,
            revisions=revisions,
            reactions=latest_reactions,
            reactions_hash=latest_rx_hash,
            reaction_history=reaction_history,
            observed_sender_names=observed_sender_names,
            attachments=merged_attachments,
            media=media_entries,
            links=links,
            present_in_exports=present,
            absent_from_later_exports=absent_later,
            absent_from_earlier_exports=absent_earlier,
            outside_later_coverage_exports=outside_later_coverage,
            identity_preserved_from_older=identity_preserved_from_older,
            identity_upgraded_from_newer=identity_upgraded_from_newer,
            became_deleted_account=became_deleted_account,
            sender_renamed=sender_renamed,
            identity_conflict=has_id_conflict,
            reply_conflict=has_reply_conflict,
            media_reconciled=media_reconciled,
            source_metadata={
                "source_sender_name": canonical_sender_name,
                "sender_identity_basis": winning_basis,
                "reactions": latest_reactions,
                "forwarded_from": forwarded_from,
                "links": links,
                "media": media_entries,
                **media_fields,
                **marks,
            },
            reactors=reactors,
        )


def _json_default(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == int(value) else float(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def write_merged_telegram_json(
    result: MergeResult,
    output_path: Path,
    *,
    manifest_path: Path | None = None,
) -> Path:
    """Write a portable Telegram-JSON-compatible merged export + optional sidecar manifest."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "id": result.manifest.conversation_external_id,
        "name": result.manifest.conversation_title,
        "type": "merged_chat",
        "hetaira_merge_manifest": result.manifest.to_dict(),
        "messages": [rec.to_telegram_json_message() for rec in result.messages],
    }
    with output_path.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2, default=_json_default)
    if manifest_path is not None:
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        with manifest_path.open("w", encoding="utf-8") as fh:
            json.dump(
                result.manifest.to_dict(), fh, ensure_ascii=False, indent=2, default=_json_default
            )
    return output_path


def load_merged_telegram_json(path: Path) -> MergeResult:
    """Reconstruct a lossless MergeResult from a merged Telegram JSON artifact."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    manifest_raw = raw.get("hetaira_merge_manifest")
    if not isinstance(manifest_raw, dict):
        raise ExportMergeError(f"Merged artifact '{path}' is missing hetaira_merge_manifest.")
    exports = [
        ExportSummary(
            export_index=int(item["export_index"]),
            label=str(item["label"]),
            path=str(item["path"]),
            platform=str(item["platform"]),
            source_hash=str(item["source_hash"]),
            external_conversation_id=str(item["external_conversation_id"]),
            title=str(item["title"]),
            message_count=int(item["message_count"]),
            duplicate_external_ids=int(item.get("duplicate_external_ids", 0)),
            min_external_id=str(item["min_external_id"]),
            max_external_id=str(item["max_external_id"]),
            min_numeric_id=_numeric_id(str(item["min_external_id"])),
            max_numeric_id=_numeric_id(str(item["max_external_id"])),
            min_sent_at=str(item["min_sent_at"]),
            max_sent_at=str(item["max_sent_at"]),
        )
        for item in manifest_raw.get("exports", [])
    ]
    manifest = MergeManifest(
        policy_version=str(manifest_raw["policy_version"]),
        merge_hash=str(manifest_raw["merge_hash"]),
        conversation_external_id=str(manifest_raw["conversation_external_id"]),
        conversation_title=str(manifest_raw["conversation_title"]),
        primary_platform=str(manifest_raw["primary_platform"]),
        source_namespace=str(manifest_raw["source_namespace"]),
        compatibility_basis=str(manifest_raw["compatibility_basis"]),
        exports=exports,
        counts=dict(manifest_raw.get("counts", {})),
        warnings=list(manifest_raw.get("warnings", [])),
        identity_conflicts=list(manifest_raw.get("identity_conflicts", [])),
        reply_conflicts=list(manifest_raw.get("reply_conflicts", [])),
    )
    records: list[MergedMessageRecord] = []
    for item in raw.get("messages", []):
        meta = item.get("hetaira_merge") or {}
        revs = [
            MergedTextRevision(
                revision_number=int(rev["revision_number"]),
                text=str(rev.get("text", "")),
                text_hash=str(rev.get("text_hash") or text_hash(str(rev.get("text", "")))),
                revision_kind=str(rev.get("revision_kind", "original")),
                edited_at=_parse_iso(rev.get("edited_at")),
                first_seen_export=int(rev.get("first_seen_export", 0)),
                observed_in_exports=tuple(int(i) for i in rev.get("observed_in_exports", [])),
            )
            for rev in meta.get("revisions", [])
        ]
        if not revs:
            body = str(item.get("text", ""))
            revs = [
                MergedTextRevision(
                    revision_number=1,
                    text=body,
                    text_hash=text_hash(body),
                    revision_kind="original",
                    edited_at=_parse_iso(item.get("edited")),
                    first_seen_export=0,
                    observed_in_exports=(0,),
                )
            ]
        reactions = normalize_reactions(item.get("reactions"))
        attachments = [
            NormalizedAttachment(
                path=str(att["path"]),
                media_type=att.get("media_type"),
                caption=att.get("caption"),
                metadata=dict(att.get("metadata") or {}),
            )
            for att in meta.get("attachments", [])
        ]
        sender_name = str(item.get("from") or "Неизвестный отправитель")
        sender_basis = str(meta.get("sender_identity_basis") or "unresolved_sender_run")
        links = list(meta.get("links", []))
        media = list(meta.get("media", []))
        forwarded = item.get("forwarded_from")
        media_fields = _canonical_media_fields({**meta, **item}, media)
        sent_at = _parse_iso(item.get("date")) or _EPOCH_MIN
        reply_raw = item.get("reply_to_message_id")
        records.append(
            MergedMessageRecord(
                external_id=str(item["id"]),
                merge_status=str(meta.get("merge_status", "unchanged")),
                presence_status=str(meta.get("presence_status", "observed")),
                message_type=str(item.get("type", "message")),
                tombstone=bool(meta.get("tombstone", item.get("type") == "deleted_message")),
                sent_at=sent_at,
                source_local_timestamp=meta.get("source_local_timestamp"),
                source_timezone_assumption=meta.get("source_timezone_assumption"),
                resolution_confidence=float(meta.get("resolution_confidence", 0.5)),
                sender_external_id=(
                    str(item["from_id"]) if item.get("from_id") is not None else None
                ),
                sender_name=sender_name,
                sender_identity_basis=sender_basis,
                reply_to_external_id=str(reply_raw) if reply_raw is not None else None,
                forwarded_from=str(forwarded) if forwarded is not None else None,
                revisions=revs,
                reactions=reactions,
                reactions_hash=reactions_hash(reactions),
                reaction_history=list(meta.get("reaction_history", [])),
                observed_sender_names=list(meta.get("observed_sender_names", [])),
                attachments=attachments,
                media=media,
                links=links,
                present_in_exports=[int(i) for i in meta.get("present_in_exports", [])],
                absent_from_later_exports=[
                    int(i) for i in meta.get("absent_from_later_exports", [])
                ],
                absent_from_earlier_exports=[
                    int(i) for i in meta.get("absent_from_earlier_exports", [])
                ],
                outside_later_coverage_exports=[
                    int(i) for i in meta.get("outside_later_coverage_exports", [])
                ],
                identity_preserved_from_older=bool(
                    meta.get("identity_preserved_from_older", False)
                ),
                identity_upgraded_from_newer=bool(
                    meta.get("identity_upgraded_from_newer", False)
                ),
                became_deleted_account=bool(meta.get("became_deleted_account", False)),
                sender_renamed=bool(meta.get("sender_renamed", False)),
                identity_conflict=bool(meta.get("identity_conflict", False)),
                reply_conflict=bool(meta.get("reply_conflict", False)),
                media_reconciled=bool(meta.get("media_reconciled", False)),
                source_metadata={
                    "source_sender_name": sender_name,
                    "sender_identity_basis": sender_basis,
                    "reactions": reactions,
                    "forwarded_from": forwarded,
                    "links": links,
                    "media": media,
                    **media_fields,
                    **_marks_of(meta),
                },
                reactors=read_reactors(meta.get("reactors")),
            )
        )
    return MergeResult(manifest=manifest, messages=records)
