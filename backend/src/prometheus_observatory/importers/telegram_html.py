from __future__ import annotations

import hashlib
import re
import tarfile
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, BinaryIO

from lxml import html as lxml_html

from ..reactions import CUSTOM, PAID_SIGN
from ..text import normalize_text
from .base import ConversationMetadata, NormalizedAttachment, NormalizedMessage
from .telegram import DELETED_ACCOUNT, UNIX_UTC, TimeBasis

PAGE_PATTERN = re.compile(r"^messages(?P<number>\d*)\.html$")
MESSAGE_ID_PATTERN = re.compile(r"(?:message|go_to_message)(\d+)")
DIRECTORY_LINE_PATTERN = re.compile(r"(?:^|\n)\s*-?\s*(?P<user_id>\d{5,})\s*:\s*(?P<name>[^\n]+)")

# Telegram for macOS writes "17 June 2024, 12:00:00", Telegram Desktop "17.06.2024 12:00:00
# UTC+03:00". Old versions of Desktop leave out the offset.
DESKTOP_DATE = re.compile(
    r"(?P<local>\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}:\d{2})"
    r"(?P<utc> UTC(?:(?P<sign>[+-])(?P<hours>\d{2}):(?P<minutes>\d{2})(?::(?P<seconds>\d{2}))?)?)?"
)
MESSAGE_DATE = re.compile(
    rb"""class=["'][^"']*\bpull_right date details["'][^>]*?\btitle=["']([^"']*)["']"""
)


def _has(name: str) -> str:
    return f"contains(concat(' ', normalize-space(@class), ' '), ' {name} ')"


def _message_time(title: str) -> tuple[datetime, timedelta | None]:
    """The wall clock of a message, and its distance from UTC when the page tells it."""
    found = DESKTOP_DATE.fullmatch(title.strip())
    if found is None:
        return datetime.strptime(title, "%d %B %Y, %H:%M:%S").replace(tzinfo=UTC), None
    local = datetime.strptime(found["local"], "%d.%m.%Y %H:%M:%S").replace(tzinfo=UTC)
    if found["utc"] is None:
        return local, None
    offset = timedelta(
        hours=int(found["hours"] or 0),
        minutes=int(found["minutes"] or 0),
        seconds=int(found["seconds"] or 0),
    )
    return local, -offset if found["sign"] == "-" else offset


def page_order(name: str) -> int:
    match = PAGE_PATTERN.match(Path(name).name)
    if not match:
        return 10**9
    return int(match.group("number") or "1")


def compact_text(value: str) -> str:
    return normalize_text("\n".join(line.strip() for line in value.splitlines() if line.strip()))


class TelegramHTMLParser:
    platform = "telegram_html"

    def metadata(self, path: Path) -> ConversationMetadata:
        names = self._page_names(path)
        if not names:
            raise ValueError("Telegram HTML export does not contain message pages")
        with self._page_stream(path, names[0]) as first_page:
            root = self._parse(first_page)
        titles = root.xpath("//title/text()")
        title = compact_text(titles[0]) if titles else path.stem
        return ConversationMetadata(
            external_id=f"telegram-html:{hashlib.sha256(title.encode()).hexdigest()[:24]}",
            title=title,
            platform=self.platform,
            source_namespace="telegram-html",
            warnings=[]
            if self.time_basis(path) == "exact"
            else [
                "Telegram HTML timestamps do not include a timezone; "
                "UTC is a reversible placeholder."
            ],
        )

    def _first_offset(self, path: Path) -> timedelta | None:
        """The offset of the first message, if every message of the export has one."""
        first: timedelta | None = None
        for _name, page in self._pages(path):
            for title in MESSAGE_DATE.findall(page.read()):
                try:
                    _local, offset = _message_time(title.decode("utf-8", "replace"))
                except ValueError:
                    return None
                if offset is None:
                    return None
                first = offset if first is None else first
        return first

    def time_basis(self, path: Path) -> TimeBasis:
        """One clock for the whole export, like `telegram_time_basis` for JSON."""
        return "local" if self._first_offset(path) is None else "exact"

    def iter_messages(
        self, path: Path, *, time_basis: TimeBasis | None = None
    ) -> Iterator[NormalizedMessage]:
        offset = None if time_basis == "local" else self._first_offset(path)
        exact = offset is not None
        source_directory, tswift_packed = self._scan_export_identity_context(path)
        last_sender_name = "Системное сообщение"
        last_sender_id: str | None = None
        last_sender_source_name = "Системное сообщение"
        last_sender_identity_basis = "system"
        last_sender_run_id: str | None = None
        last_timestamp: datetime | None = None
        current_date: datetime | None = None
        last_forwarded = DELETED_ACCOUNT
        source_index = 0
        for page_name, page in self._pages(path):
            root = self._parse(page)
            message_nodes = root.xpath(
                "//div[contains(concat(' ', normalize-space(@class), ' '), ' message ')]"
            )
            for node in message_nodes:
                classes = set((node.get("class") or "").split())
                raw_id = node.get("id") or ""
                identifier = MESSAGE_ID_PATTERN.search(raw_id)
                if "service" in classes and not identifier:
                    date_text = compact_text(node.text_content())
                    parsed_date = self._parse_date_heading(date_text)
                    if parsed_date:
                        current_date = parsed_date - offset if offset else parsed_date
                    continue
                if not identifier:
                    continue
                source_index += 1
                external_id = identifier.group(1)
                if "service" in classes:
                    text = compact_text(node.text_content())
                    timestamp = last_timestamp or current_date
                    if timestamp is None:
                        continue
                    yield NormalizedMessage(
                        external_id=external_id,
                        sender_external_id=None,
                        sender_name="Системное сообщение",
                        sent_at=timestamp,
                        source_local_timestamp="missing in Telegram HTML service event",
                        # The time is borrowed from the message before, and so is its clock.
                        source_timezone_assumption=(
                            UNIX_UTC if exact else "UTC_PLACEHOLDER_TIME_MISSING"
                        ),
                        resolution_confidence=0.1,
                        text=text,
                        message_type="service",
                        metadata={"html_file": page_name, "source_index": source_index},
                    )
                    continue
                date_titles = node.xpath(
                    ".//div[contains(concat(' ', normalize-space(@class), ' '), "
                    "' date ') and contains(concat(' ', normalize-space(@class), ' '), "
                    "' details ')]/@title"
                )
                if not date_titles:
                    continue
                timestamp, own_offset = _message_time(date_titles[0])
                if exact and own_offset is not None:
                    timestamp, offset = timestamp - own_offset, own_offset
                last_timestamp = timestamp
                # Inside a forward the name and the picture belong to the first sender.
                name_nodes = node.xpath(
                    f".//div[{_has('from_name')}][not(ancestor::div[{_has('forwarded')}])]"
                )
                if name_nodes:
                    last_sender_source_name = compact_text(name_nodes[0].text_content())
                    photo_sources = node.xpath(
                        f".//div[{_has('userpic_wrap')}][not({_has('forwarded')})]//img/@src"
                    )
                    profile_links = name_nodes[0].xpath(".//a/@href")
                    last_sender_id, last_sender_identity_basis = self._sender_identity(
                        last_sender_source_name,
                        photo_sources,
                        profile_links,
                        source_directory,
                        tswift_packed=tswift_packed,
                    )
                    last_sender_name = last_sender_source_name
                    last_sender_run_id = (
                        f"message:{external_id}"
                        if last_sender_identity_basis == "unresolved_sender_run"
                        else None
                    )
                text_nodes = node.xpath(
                    ".//div[contains(concat(' ', normalize-space(@class), ' '), ' text ')]"
                )
                text = self._node_text(text_nodes[0]) if text_nodes else ""
                reply_links = node.xpath(
                    ".//div[contains(concat(' ', normalize-space(@class), ' '), "
                    "' reply_to ')]//a/@href"
                )
                reply_to = self._reply_target(reply_links[0]) if reply_links else None
                reactions = [
                    self._reaction(reaction)
                    for reaction in node.xpath(f".//span[{_has('reaction')}]")
                ]
                media, attachments = self._media(node, external_id)
                forwarded_from = self._forwarded_from(node, last_forwarded)
                last_forwarded = forwarded_from or DELETED_ACCOUNT
                links = text_nodes[0].xpath(".//a/@href") if text_nodes else []
                media_fields = self._normalized_media_fields(media, text)
                metadata = {
                    "html_file": page_name,
                    "source_index": source_index,
                    "source_sender_name": last_sender_source_name,
                    "sender_identity_basis": last_sender_identity_basis,
                    "unresolved_sender_run_id": last_sender_run_id,
                    "joined_sender_inherited": "joined" in classes,
                    "reactions": reactions,
                    "forwarded_from": forwarded_from,
                    "links": links,
                    "media": media,
                    **media_fields,
                }
                yield NormalizedMessage(
                    external_id=external_id,
                    sender_external_id=last_sender_id,
                    sender_name=last_sender_name,
                    sent_at=timestamp,
                    source_local_timestamp=date_titles[0],
                    source_timezone_assumption=(
                        UNIX_UTC if exact else "UTC_PLACEHOLDER_TIMEZONE_UNSPECIFIED"
                    ),
                    resolution_confidence=1.0 if exact else 0.5,
                    text=text,
                    reply_to_external_id=reply_to,
                    message_type="message",
                    metadata=metadata,
                    attachments=attachments,
                )

    @contextmanager
    def _page_stream(self, path: Path, name: str) -> Iterator[BinaryIO]:
        if path.is_dir():
            with (path / name).open("rb") as stream:
                yield stream
            return
        with tarfile.open(path, mode="r") as archive:
            member = archive.getmember(name)
            extracted = archive.extractfile(member)
            if extracted is None:
                raise ValueError(f"cannot read Telegram HTML member: {name}")
            with extracted:
                yield extracted

    def _pages(self, path: Path) -> Iterator[tuple[str, BinaryIO]]:
        for name in self._page_names(path):
            with self._page_stream(path, name) as stream:
                yield name, stream

    @staticmethod
    def _parse(stream: BinaryIO):
        return lxml_html.parse(stream, parser=lxml_html.HTMLParser(encoding="utf-8")).getroot()

    @staticmethod
    def _node_text(node) -> str:
        for line_break in node.xpath(".//br"):
            line_break.tail = f"\n{line_break.tail or ''}"
        return compact_text(node.text_content())

    @staticmethod
    def _page_names(path: Path) -> list[str]:
        if path.is_dir():
            names = [candidate.name for candidate in path.glob("messages*.html")]
        elif tarfile.is_tarfile(path):
            with tarfile.open(path, mode="r") as archive:
                names = [
                    member.name
                    for member in archive.getmembers()
                    if member.isfile() and PAGE_PATTERN.match(Path(member.name).name)
                ]
        else:
            raise ValueError("Telegram HTML import requires an export directory or tar archive")
        return sorted(names, key=page_order)

    @staticmethod
    def _parse_date_heading(value: str) -> datetime | None:
        try:
            return datetime.strptime(value, "%d %B %Y").replace(tzinfo=UTC)
        except ValueError:
            return None

    @staticmethod
    def _decode_author_photo_id(raw_digits: str, *, tswift_packed: bool) -> str:
        """Decode Telegram HTML author_<N> avatar IDs, including TelegramSwift 64-bit PeerIds.

        Telegram for macOS (`TelegramSwift`) writes `PeerId._internalGetInt64Value()` into
        `photos/author_<N>.jpg`, packing the 3-bit namespace (`0=user`, `1=chat`, `2=channel`)
        in bits 32..34 and user-ID bits >= 2^32 in bits 35+. Unpacking aligns HTML identities
        1:1 with Telegram Desktop JSON `from_id` values (`user<id>` / `channel<id>`).
        """
        raw = int(raw_digits)
        high_bits = raw >> 35
        namespace = (raw >> 32) & 0x7
        low32 = raw & 0xFFFFFFFF
        if high_bits >= 1 or (tswift_packed and namespace in {1, 2}):
            bare = (high_bits << 32) | low32
            prefix = {0: "user", 1: "chat", 2: "channel"}.get(namespace, "user")
            return f"{prefix}{bare}"
        return f"user{raw}"

    @staticmethod
    def _sender_identity(
        name: str,
        photo_sources: list[str],
        profile_links: list[str],
        source_directory: dict[str, str],
        *,
        tswift_packed: bool = False,
    ) -> tuple[str | None, str]:
        if photo_sources:
            match = re.search(r"author_(\d+)", photo_sources[0])
            if match:
                return (
                    TelegramHTMLParser._decode_author_photo_id(
                        match.group(1), tswift_packed=tswift_packed
                    ),
                    "telegram_user_id",
                )
        for link in profile_links:
            match = re.match(r"https?://t\.me/([A-Za-z0-9_]{5,})/?$", link)
            if match:
                return f"username:{match.group(1).casefold()}", "telegram_username"
        mapped_id = source_directory.get(name.casefold())
        if mapped_id is not None:
            return f"user{mapped_id}", "source_directory_mapping"
        return None, "unresolved_sender_run"

    def _scan_export_identity_context(self, path: Path) -> tuple[dict[str, str], bool]:
        candidates: defaultdict[str, set[str]] = defaultdict(set)
        tswift_packed = False
        for _page_name, page in self._pages(path):
            root = self._parse(page)
            if not tswift_packed:
                for src in root.xpath(
                    "//div[contains(concat(' ', normalize-space(@class), ' '), ' userpic_wrap ')]"
                    "//img/@src"
                ):
                    match = re.search(r"author_(\d+)", src)
                    if match and (int(match.group(1)) >> 35) >= 1:
                        tswift_packed = True
                        break
            text_nodes = root.xpath(
                "//div[contains(concat(' ', normalize-space(@class), ' '), ' text ') "
                "and count(.//code) >= 3]"
            )
            for node in text_nodes:
                numeric_codes = [
                    compact_text(code.text_content())
                    for code in node.xpath(".//code")
                    if compact_text(code.text_content()).isdigit()
                ]
                if len(numeric_codes) < 3:
                    continue
                for match in DIRECTORY_LINE_PATTERN.finditer(self._node_text(node)):
                    name = compact_text(match.group("name"))
                    if name:
                        candidates[name.casefold()].add(match.group("user_id"))
        directory = {
            name: next(iter(user_ids))
            for name, user_ids in candidates.items()
            if len(user_ids) == 1
        }
        return directory, tswift_packed

    def _source_identity_directory(self, path: Path) -> dict[str, str]:
        directory, _ = self._scan_export_identity_context(path)
        return directory

    @staticmethod
    def _reply_target(value: str) -> str | None:
        match = MESSAGE_ID_PATTERN.search(value)
        return match.group(1) if match else None

    @staticmethod
    def _forwarded_from(node, previous: str) -> str | None:
        marks = node.xpath(f".//div[{_has('forwarded_from')}]")
        if marks:
            return compact_text(marks[0].text_content())
        bodies = node.xpath(f".//div[{_has('forwarded')} and {_has('body')}]")
        if not bodies:
            return None
        # The name stands before the date of the first message. In a row of forwards from one
        # sender only the first has it.
        names = bodies[0].xpath(f".//div[{_has('from_name')}]/text()")
        return compact_text(names[0]) if names else previous

    @staticmethod
    def _reaction(node) -> dict[str, Any]:
        """Read one reaction in the shape of a JSON export."""
        people = [
            {"from": name}
            for title in node.xpath(f".//span[{_has('userpics')}]//@title")
            if (name := compact_text(title))
        ]
        counts = node.xpath(f".//span[{_has('count')}]/text()")
        try:
            count = int(compact_text(counts[0]))
        except (IndexError, ValueError):
            count = len(people) or 1
        reaction: dict[str, Any] = {"count": count}
        if people:
            reaction["recent"] = people
        if "paid" in (node.get("class") or "").split():
            return {**reaction, "type": "paid", "emoji": PAID_SIGN}
        links = node.xpath(f".//span[{_has('emoji')}]//a")
        if links:
            # The page shows the same hand for every custom emoji; the link tells which one it is.
            path = (links[0].get("href") or "").strip()
            return {**reaction, "type": CUSTOM, "document_id": path}
        sign = node.xpath(
            f".//text()[not(ancestor::span[{_has('userpics')} or {_has('count')}])]"
        )
        return {**reaction, "emoji": compact_text("".join(sign))}

    @staticmethod
    def _classify_html_media(
        media_node, title: str, path: str | None
    ) -> tuple[str | None, str | None]:
        class_blob = " ".join(
            str(value) for value in media_node.xpath(".//@class")
        ).casefold()
        title_cf = (title or "").casefold()
        path_cf = (path or "").casefold()

        def _sticker_fields() -> tuple[str, str | None]:
            emoji = None
            emoji_nodes = media_node.xpath(".//a//text() | .//img/@alt")
            for raw in emoji_nodes:
                candidate = compact_text(str(raw))
                if candidate and candidate.casefold() not in {"sticker", title_cf}:
                    emoji = candidate
                    break
            if emoji is None and title and title_cf not in {"sticker", "attachment"}:
                emoji = title
            return "sticker", emoji

        if "media_voice_message" in class_blob or title_cf in {
            "voice message",
            "voice_message",
        }:
            return "voice_message", None
        if "media_video_message" in class_blob or title_cf in {
            "video message",
            "video_message",
        }:
            return "video_message", None
        if "sticker_wrap" in class_blob or "sticker" in class_blob or "sticker" in title_cf:
            return _sticker_fields()
        if (
            "media_photo" in class_blob
            or "photo_wrap" in class_blob
            or title_cf == "photo"
        ):
            return "photo", None
        if "media_video" in class_blob or title_cf in {"video", "video file"}:
            return "video_file", None
        if "media_audio_file" in class_blob or title_cf in {"audio", "audio file"}:
            return "audio_file", None
        if "media_file" in class_blob or title_cf in {"file", "document"}:
            return "file", None
        sticker_path = path_cf.endswith((".tgs", ".webp", ".webm")) or (
            "stickers/" in path_cf or path_cf.startswith("stickers/")
        )
        if sticker_path:
            return _sticker_fields()
        return None, None

    @classmethod
    def _normalized_media_fields(
        cls, media: list[dict], text: str
    ) -> dict[str, Any]:
        if not media:
            return {}
        primary = next((item for item in media if item.get("media_type")), media[0])
        media_type = primary.get("media_type")
        sticker_emoji = primary.get("sticker_emoji")
        file_path = primary.get("path")
        fields: dict[str, Any] = {}
        source: dict[str, Any] = {}
        if media_type:
            fields["media_type"] = media_type
            source["media_type"] = media_type
        if sticker_emoji:
            fields["sticker_emoji"] = sticker_emoji
            source["sticker_emoji"] = sticker_emoji
        if file_path:
            fields["file"] = file_path
            source["file"] = file_path
        if source:
            fields["source"] = source
        _ = text
        return fields

    @classmethod
    def _media(cls, node, external_id: str) -> tuple[list[dict], list[NormalizedAttachment]]:
        media: list[dict] = []
        attachments: list[NormalizedAttachment] = []
        for media_node in node.xpath(
            ".//div[contains(concat(' ', normalize-space(@class), ' '), ' media_wrap ')]"
        ):
            titles = media_node.xpath(
                ".//div[contains(concat(' ', normalize-space(@class), ' '), ' title ')]"
            )
            statuses = media_node.xpath(
                ".//div[contains(concat(' ', normalize-space(@class), ' '), ' status ')]"
            )
            hrefs = media_node.xpath(".//a/@href")
            title = compact_text(titles[0].text_content()) if titles else "Attachment"
            status = compact_text(statuses[0].text_content()) if statuses else None
            included = bool(hrefs)
            path = hrefs[0] if included else None
            media_type, sticker_emoji = cls._classify_html_media(media_node, title, path)
            record = {
                "title": title,
                "status": status,
                "included": included,
                "path": path,
                "media_type": media_type,
                "sticker_emoji": sticker_emoji,
            }
            media.append(record)
            attachments.append(
                NormalizedAttachment(
                    path=(
                        path
                        if included
                        else f"telegram-html://not-included/{external_id}/{title}"
                    ),
                    media_type=media_type,
                    caption=None,
                    metadata=record,
                )
            )
        return media, attachments
