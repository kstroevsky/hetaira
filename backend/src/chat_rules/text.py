"""Safe excerpts of untrusted chat text."""

from __future__ import annotations

import re
import unicodedata

LINK = re.compile(r"\b[a-z][a-z0-9+.\-]*://\S+|\bwww\.\S+|\b(?:t|telegram)\.me/\S+", re.IGNORECASE)
MAIL = re.compile(r"\S+@\S+\.\w+")
SPACE = re.compile(r"\s+")
MEDIA = {
    "photo": "[фото]",
    "video": "[видео]",
    "voice": "[голосовое]",
    "sticker": "[стикер]",
    "file": "[файл]",
}
WJ = "\u2060"


def clean(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    text = SPACE.sub(" ", text)
    return "".join(
        char
        for char in text
        if unicodedata.category(char) not in ("Cc", "Cs", "Co", "Cn")
        and not (unicodedata.category(char) == "Cf" and char != "\u200d")
    ).strip()


def cut(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    head = text[: limit - 1]
    border = head.rfind(" ")
    return (head[:border] if border >= limit // 2 else head).rstrip() + "…"


def disarm(text: str) -> str:
    """Telegram turns @name, /command, #tag, $TAG and bare.domains into links. Break them."""
    text = re.sub(r"([@#$])(?=\w)", rf"\1{WJ}", text)
    text = re.sub(r"(?<!\w)/(?=\w)", f"/{WJ}", text)
    return re.sub(r"(?<=\w)\.(?=\w)", f".{WJ}", text)


def excerpt(text: str, limit: int = 120, media: str | None = None) -> str:
    text = clean(MAIL.sub("[почта]", LINK.sub("[ссылка]", text)))
    return disarm(cut(text, limit)) if text else MEDIA.get(media or "", "[без текста]")


def safe_name(name: str) -> str:
    return excerpt(name, 30) if clean(name) else "Участник"
