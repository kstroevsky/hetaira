"""McAdams Layer 3 narrative episodes. Span-grounded sequences, never trait labels."""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from sqlalchemy import and_, delete, select
from sqlalchemy.orm import Session

from chat_rules.own_words import FENCE, INLINE_CODE, NOT_OWN, QUOTED_LINE
from chat_rules.questions import URL

from ...models import (
    Conversation,
    Message,
    MessageRevision,
    PsychNarrativeEpisode,
    SnapshotMessageRevision,
    new_id,
)
from ...shared_rules.own_words import own_text
from ...snapshot_facts import OWN_WORDS_COLUMNS
from ...text import text_hash
from .observables import SnapshotCoding, nfc

_NON_OWN = (FENCE, INLINE_CODE, QUOTED_LINE, URL)

NARRATIVE_DAY_FLOOR = 6
NARRATIVE_EPISODE_FLOOR = 8
MIN_OWN_WORDS = 12
_WORD = re.compile(r"[A-Za-zА-Яа-яЁё]+", re.UNICODE)
_EPISODE = re.compile(
    r"(я тогда|помню|когда я|в тот день|в тот вечер|тогда я)",
    re.IGNORECASE,
)
_SCENE = re.compile(
    r"\b(дом|улиц|работ|школ|встреч|разговор|ночь|утро|вечер|комнат)\w*",
    re.IGNORECASE,
)
_REDEMPTION_NEG = re.compile(
    r"\b(плохо|тяжело|больно|потерял|потеряла|сорвал\w*|кризис)\b",
    re.IGNORECASE,
)
_REDEMPTION_POS = re.compile(
    r"\b(но потом|в итоге|стало лучше|справил\w*|выросл\w*|понял что)\b",
    re.IGNORECASE,
)
_CONTAM_POS = re.compile(
    r"\b(хорошо|рад\w*|получилось|праздник|удалось)\b",
    re.IGNORECASE,
)
_CONTAM_NEG = re.compile(
    r"\b(но потом всё рухнуло|испортил\w*|всё сломал\w*|потом стало хуже)\b",
    re.IGNORECASE,
)
_AGENCY = re.compile(
    r"\b(я решил|я решила|я сделал|я сделала|я смог|я смогла|я выбрал|я выбрала)\b",
    re.IGNORECASE,
)
_COMMUNION = re.compile(
    r"\b(вместе|мы с|друзья|поддерж\w*|рядом|обнял\w*)\b",
    re.IGNORECASE,
)
_EXPLORE = re.compile(
    r"\b(понял|поняла|осознал\w*|задумал\w*|пересмотр\w*)\b",
    re.IGNORECASE,
)
_CLOSURE = re.compile(
    r"\b(не хочу об этом|проехали|закрыли тему|хватит вспоминать)\b",
    re.IGNORECASE,
)
FORBIDDEN_TRAIT = re.compile(
    r"(искупительн\w*\s+тип|тип личности|trait|diagnosis)",
    re.IGNORECASE,
)


def _word_count(text: str) -> int:
    return len(_WORD.findall(text))


def _span_list(spans: Any) -> list[Any]:
    if isinstance(spans, list):
        return spans
    if isinstance(spans, str):
        try:
            parsed = json.loads(spans)
        except json.JSONDecodeError:
            return []
        return parsed if isinstance(parsed, list) else []
    return []


def snapshot_own_spans(
    session: Session, corpus_id: str, snapshot_id: str
) -> dict[str, list[Any]]:
    """Snapshot-pinned Telegram entity spans, keyed by message_id. Stale hashes drop."""
    _forwarded_from, _forwarded_from_id, spans_col, spans_of_col = OWN_WORDS_COLUMNS
    rows = session.execute(
        select(
            SnapshotMessageRevision.message_id,
            MessageRevision.text,
            spans_col,
            spans_of_col,
        )
        .join(Message, Message.id == SnapshotMessageRevision.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(
            MessageRevision,
            and_(
                MessageRevision.id == SnapshotMessageRevision.revision_id,
                MessageRevision.message_id == Message.id,
            ),
        )
        .where(
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            Conversation.corpus_id == corpus_id,
        )
    ).all()
    found: dict[str, list[Any]] = {}
    for message_id, text, spans, spans_of in rows:
        marks = _span_list(spans)
        if marks and spans_of == text_hash(text or ""):
            found[str(message_id)] = marks
        else:
            found[str(message_id)] = []
    return found


def spans_for_message(
    spans_by_message: Mapping[str, Sequence[Any]] | None, message_id: str
) -> Sequence[Any]:
    if not spans_by_message:
        return ()
    return spans_by_message.get(message_id) or ()


def mask_non_own(text: str, spans: Iterable[Any] | None = ()) -> str:
    """Replace entity/quote/code/URL regions with equal-length spaces. Offsets stay 1:1."""
    masked = text
    ranges: list[tuple[int, int]] = []
    for span in spans or ():
        if not isinstance(span, Mapping) or span.get("kind") not in NOT_OWN:
            continue
        start, end = span.get("start"), span.get("end")
        if type(start) is int and type(end) is int and 0 <= start < end <= len(masked):
            ranges.append((start, end))
    for start, end in sorted(ranges, reverse=True):
        masked = masked[:start] + (" " * (end - start)) + masked[end:]
    for pattern in _NON_OWN:
        masked = pattern.sub(lambda match: " " * len(match.group(0)), masked)
    return masked


def own_codepoint_span(
    text: str, pattern: re.Pattern[str], spans: Iterable[Any] | None = ()
) -> tuple[int, int] | None:
    """First own-word match on MessageRevision.text. Quoted/code/URL hits are skipped."""
    masked = mask_non_own(text, spans)
    match = pattern.search(masked)
    if match is None:
        nfc_masked = nfc(masked)
        if nfc_masked != masked and len(nfc_masked) == len(text):
            match = pattern.search(nfc_masked)
    if match is None:
        return None
    start, end = int(match.start()), int(match.end())
    if start < 0 or end > len(text) or start >= end:
        return None
    if not text[start:end].strip():
        return None
    return start, end


def _own_contains(own: str, fragment: str) -> bool:
    return nfc(fragment).lower() in nfc(own).lower()


def _flag(pattern: re.Pattern[str], own: str) -> bool | None:
    return bool(pattern.search(own))


def extract_narrative_episodes(
    coding: SnapshotCoding,
    spans_by_message: Mapping[str, Sequence[Any]] | None = None,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for turn in coding.turns:
        if not turn.participant_id:
            continue
        text = turn.text
        own = nfc(turn.own or own_text(text))
        if _word_count(own) < MIN_OWN_WORDS:
            continue
        span = own_codepoint_span(
            text, _EPISODE, spans_for_message(spans_by_message, turn.message_id)
        )
        if span is None:
            continue
        start, end = span
        cue = text[start:end]
        if not _own_contains(own, cue):
            continue
        if _SCENE.search(own) is None and _word_count(own) < 18:
            continue
        redemption = bool(_REDEMPTION_NEG.search(own) and _REDEMPTION_POS.search(own))
        contamination = bool(_CONTAM_POS.search(own) and _CONTAM_NEG.search(own))
        rows.append(
            {
                "participant_id": turn.participant_id,
                "message_id": turn.message_id,
                "revision_id": turn.revision_id,
                "span_start": start,
                "span_end": end,
                "redemption": redemption,
                "contamination": contamination,
                "agency": _flag(_AGENCY, own),
                "communion": _flag(_COMMUNION, own),
                "exploratory": _flag(_EXPLORE, own),
                "defensive_closure": _flag(_CLOSURE, own),
                "day": turn.day,
                "state": "kept",
            }
        )
    return rows


def narrative_person_state(rows: Sequence[dict[str, Any]], participant_id: str) -> str:
    mine = [row for row in rows if row["participant_id"] == participant_id]
    days = {int(row["day"]) for row in mine}
    if len(mine) < NARRATIVE_EPISODE_FLOOR or len(days) < NARRATIVE_DAY_FLOOR:
        return "little_data"
    return "kept"


def replace_narrative_rows(
    session: Session,
    *,
    corpus_id: str,
    snapshot_id: str,
    run_id: str,
    rows: Sequence[dict[str, Any]],
) -> int:
    session.execute(
        delete(PsychNarrativeEpisode).where(
            PsychNarrativeEpisode.corpus_id == corpus_id,
            PsychNarrativeEpisode.snapshot_id == snapshot_id,
        )
    )
    written = 0
    seen: set[tuple[str, str, int, int]] = set()
    by_person: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_person.setdefault(str(row["participant_id"]), []).append(row)
    for person_id in sorted(by_person):
        state = narrative_person_state(rows, person_id)
        for row in by_person[person_id]:
            key = (
                str(row["message_id"]),
                str(row["revision_id"]),
                int(row["span_start"]),
                int(row["span_end"]),
            )
            if key in seen:
                continue
            seen.add(key)
            session.add(
                PsychNarrativeEpisode(
                    id=new_id(),
                    corpus_id=corpus_id,
                    run_id=run_id,
                    snapshot_id=snapshot_id,
                    participant_id=person_id,
                    message_id=str(row["message_id"]),
                    revision_id=str(row["revision_id"]),
                    span_start=int(row["span_start"]),
                    span_end=int(row["span_end"]),
                    redemption=row.get("redemption"),
                    contamination=row.get("contamination"),
                    agency=row.get("agency"),
                    communion=row.get("communion"),
                    exploratory=row.get("exploratory"),
                    defensive_closure=row.get("defensive_closure"),
                    state=state[:16],
                )
            )
            written += 1
    session.flush()
    return written


def nfc_yo_distinct(left: str, right: str) -> bool:
    return unicodedata.normalize("NFC", left) != unicodedata.normalize("NFC", right)
