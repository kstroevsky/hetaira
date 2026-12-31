"""Observable coping moves after distress, coded from opened [PERR93].

[PERR90] was not opened and is never a primary coding source. Framing acts are
observable formulations, never clinical distortion labels.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import timedelta
from typing import Any

from sqlalchemy import delete
from sqlalchemy.orm import Session

from ...models import PsychCopeAct, PsychFrameAct, new_id
from ...shared_rules.own_words import own_text
from .narrative import own_codepoint_span, spans_for_message
from .observables import CodedTurn, SnapshotCoding, nfc

CODING_SOURCE = "PERR93"
COPE_WINDOW_FLOOR = 8
COPE_DAY_FLOOR = 6
FRAME_MSG_FLOOR = 20
FRAME_DAY_FLOOR = 10
WINDOW_HOURS = 6
WINDOW_TURNS = 6

_TRIGGERS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("criticism", re.compile(r"\b(ты неправ\w*|ошибся|критик\w*|плохо сделал)\b", re.IGNORECASE)),
    ("threat", re.compile(r"\b(угрож\w*|опасно|если не|иначе будет)\b", re.IGNORECASE)),
    ("loss", re.compile(r"\b(потерял\w*|умер\w*|ушёл|ушла|больше нет)\b", re.IGNORECASE)),
    (
        "named_distress",
        re.compile(r"\b(мне страшно|мне грустно|мне больно|я злюсь|тревожно)\b", re.IGNORECASE),
    ),
)
# Observable families informed by [PERR93] rating logic and Brief-COPE / Gross / IER.
_COPE_FAMILIES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "mature",
        re.compile(r"\b(давай разбер\w*|признаю|исправл\w*|я понял ошибку)\b", re.IGNORECASE),
    ),
    (
        "cognitive_frame",
        re.compile(r"\b(с другой стороны|можно иначе|это урок|переосмысл\w*)\b", re.IGNORECASE),
    ),
    (
        "avoidant",
        re.compile(r"\b(не хочу об этом|потом|не сейчас|забудем)\b", re.IGNORECASE),
    ),
    (
        "externalizing",
        re.compile(r"\b(это ты виноват|сам такой|из-за тебя)\b", re.IGNORECASE),
    ),
    (
        "ier_seek",
        re.compile(r"\b(поддержи меня|мне нужна помощь|побудь рядом)\b", re.IGNORECASE),
    ),
    (
        "ier_give",
        re.compile(r"\b(я рядом|держись|могу помочь|понимаю тебя)\b", re.IGNORECASE),
    ),
    (
        "co_ruminate",
        re.compile(r"\b(опять об этом|снова и снова|не могу перестать думать)\b", re.IGNORECASE),
    ),
    (
        "shutdown",
        re.compile(r"\b(молчу|всё равно|неважно|закрыли)\b", re.IGNORECASE),
    ),
)
_FRAME_ACTS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    (
        "problem_solving",
        "habit",
        re.compile(r"\b(давай решим|план такой|шаг первый)\b", re.IGNORECASE),
    ),
    (
        "humour_reframe",
        "habit",
        re.compile(r"\b(шучу|если взглянуть смешно|ну и ладно ха)\b", re.IGNORECASE),
    ),
    (
        "distancing",
        "habit",
        re.compile(r"\b(со стороны|если отойти|не про меня сейчас)\b", re.IGNORECASE),
    ),
    (
        "seek_support",
        "habit",
        re.compile(r"\b(подскажите|нужен совет|кто может помочь)\b", re.IGNORECASE),
    ),
    (
        "avoidance",
        "habit",
        re.compile(r"\b(не будем об этом|сменим тему|проехали)\b", re.IGNORECASE),
    ),
    (
        "dichotomous",
        "construal",
        re.compile(r"\b(либо|или всё или ничего|чёрное или белое)\b", re.IGNORECASE),
    ),
    (
        "catastrophize",
        "construal",
        re.compile(r"\b(катастроф\w*|всё пропало|конец всему)\b", re.IGNORECASE),
    ),
    (
        "mind_read",
        "construal",
        re.compile(r"\b(ты думаешь что|он явно считает|они все хотят)\b", re.IGNORECASE),
    ),
    (
        "personalize",
        "construal",
        re.compile(r"\b(это из-за меня|я всё испортил)\b", re.IGNORECASE),
    ),
    (
        "overgeneralize",
        "construal",
        re.compile(r"\b(всегда так|никогда не|все такие)\b", re.IGNORECASE),
    ),
    (
        "should",
        "construal",
        re.compile(r"\b(должен|должна|обязан\w*|надо было)\b", re.IGNORECASE),
    ),
    (
        "mentalize_high",
        "mentalize",
        re.compile(r"\b(возможно он чувствует|с её точки зрения)\b", re.IGNORECASE),
    ),
    (
        "mentalize_flat",
        "mentalize",
        re.compile(r"\b(ему плевать|она просто злая)\b", re.IGNORECASE),
    ),
)
COMPETING_COPE = (
    "Роль в треде или тема эпизода могли дать тот же ход без устойчивого стиля.",
    "Короткое окно после триггера может отражать ответ партнёру, а не привычку.",
)
FORBIDDEN_COPE = re.compile(
    r"\b(проекция как диагноз|клиническая защита|совладание как черта)\b",
    re.IGNORECASE,
)


def _span_for(
    text: str, pattern: re.Pattern[str], spans: Sequence[Any] | None = ()
) -> tuple[int, int] | None:
    return own_codepoint_span(text, pattern, spans)


def _own_ok(turn: CodedTurn, span: tuple[int, int]) -> bool:
    fragment = turn.text[span[0] : span[1]]
    own = nfc(turn.own or own_text(turn.text))
    return nfc(fragment).lower() in own.lower() or fragment.lower() in own.lower()


def _trigger_of(
    turn: CodedTurn, spans: Sequence[Any] | None = ()
) -> tuple[str, tuple[int, int]] | None:
    for kind, pattern in _TRIGGERS:
        span = _span_for(turn.text, pattern, spans)
        if span is not None:
            return kind, span
    return None


def _parent_of(
    turn: CodedTurn, by_external: dict[tuple[str, str], CodedTurn]
) -> CodedTurn | None:
    if not turn.reply_to_external_id:
        return None
    return by_external.get((turn.conversation_id, turn.reply_to_external_id))


def _window_subject(
    trigger_turn: CodedTurn,
    trigger_kind: str,
    by_external: dict[tuple[str, str], CodedTurn],
) -> str | None:
    if trigger_kind in {"criticism", "threat"}:
        parent = _parent_of(trigger_turn, by_external)
        if parent is not None and parent.participant_id:
            return parent.participant_id
    return trigger_turn.participant_id


def _append_cope_row(
    rows: list[dict[str, Any]],
    later: CodedTurn,
    *,
    trigger_kind: str,
    window_id: str,
    families: tuple[tuple[str, re.Pattern[str]], ...],
    spans: Sequence[Any] | None = (),
) -> None:
    own = nfc(later.own or own_text(later.text))
    if not own.strip():
        return
    for family, pattern in families:
        span = _span_for(later.text, pattern, spans)
        if span is None or not _own_ok(later, span):
            continue
        rows.append(
            {
                "participant_id": later.participant_id,
                "message_id": later.message_id,
                "revision_id": later.revision_id,
                "span_start": span[0],
                "span_end": span[1],
                "trigger_kind": trigger_kind[:32],
                "family": family[:24],
                "window_id": window_id,
                "day": later.day,
                "coding_source": CODING_SOURCE,
                "competing": list(COMPETING_COPE),
                "state": "kept",
            }
        )


def extract_cope_acts(
    coding: SnapshotCoding,
    spans_by_message: Mapping[str, Sequence[Any]] | None = None,
) -> list[dict[str, Any]]:
    by_talk: dict[str, list[CodedTurn]] = defaultdict(list)
    by_external = {(turn.conversation_id, turn.external_id): turn for turn in coding.turns}
    for turn in coding.turns:
        by_talk[turn.talk_id].append(turn)
    rows: list[dict[str, Any]] = []
    ier_families = tuple(item for item in _COPE_FAMILIES if item[0] in {"ier_seek", "ier_give"})
    for talk_id in sorted(by_talk):
        turns = sorted(by_talk[talk_id], key=lambda item: (item.sent_at, item.message_id))
        for index, trigger_turn in enumerate(turns):
            found = _trigger_of(
                trigger_turn, spans_for_message(spans_by_message, trigger_turn.message_id)
            )
            if found is None:
                continue
            trigger_kind, _trigger_span = found
            subject_id = _window_subject(trigger_turn, trigger_kind, by_external)
            if not subject_id:
                continue
            window_id = trigger_turn.message_id
            own_seen = 0
            for later in turns[index + 1 :]:
                if later.participant_id is None:
                    continue
                delta = later.sent_at - trigger_turn.sent_at
                if delta > timedelta(hours=WINDOW_HOURS):
                    break
                if later.participant_id == subject_id:
                    own_seen += 1
                    if own_seen > WINDOW_TURNS:
                        break
                    _append_cope_row(
                        rows,
                        later,
                        trigger_kind=trigger_kind,
                        window_id=window_id,
                        families=_COPE_FAMILIES,
                        spans=spans_for_message(spans_by_message, later.message_id),
                    )
                    continue
                # Partner IER replies stay codeable and do not consume the own-turn budget.
                _append_cope_row(
                    rows,
                    later,
                    trigger_kind=trigger_kind,
                    window_id=window_id,
                    families=ier_families,
                    spans=spans_for_message(spans_by_message, later.message_id),
                )
    return rows


def extract_frame_acts(
    coding: SnapshotCoding,
    spans_by_message: Mapping[str, Sequence[Any]] | None = None,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for turn in coding.turns:
        if not turn.participant_id:
            continue
        own = nfc(turn.own or own_text(turn.text))
        if not own.strip():
            continue
        for act_id, family, pattern in _FRAME_ACTS:
            span = _span_for(
                turn.text, pattern, spans_for_message(spans_by_message, turn.message_id)
            )
            if span is None or not _own_ok(turn, span):
                continue
            rows.append(
                {
                    "participant_id": turn.participant_id,
                    "message_id": turn.message_id,
                    "revision_id": turn.revision_id,
                    "span_start": span[0],
                    "span_end": span[1],
                    "act_id": act_id[:32],
                    "family": family[:24],
                    "day": turn.day,
                    "state": "kept",
                }
            )
    return rows


def cope_person_state(rows: Sequence[dict[str, Any]], participant_id: str) -> str:
    mine = [row for row in rows if row["participant_id"] == participant_id]
    windows = {row["window_id"] for row in mine}
    days = {int(row["day"]) for row in mine}
    if len(windows) < COPE_WINDOW_FLOOR or len(days) < COPE_DAY_FLOOR:
        return "little_data"
    return "kept"


def frame_person_state(coding: SnapshotCoding, participant_id: str) -> str:
    turns = coding.by_person.get(participant_id, [])
    days = {turn.day for turn in turns}
    if len(turns) < FRAME_MSG_FLOOR or len(days) < FRAME_DAY_FLOOR:
        return "little_data"
    return "kept"


def replace_cope_rows(
    session: Session,
    *,
    corpus_id: str,
    snapshot_id: str,
    run_id: str,
    rows: Sequence[dict[str, Any]],
) -> int:
    session.execute(
        delete(PsychCopeAct).where(
            PsychCopeAct.corpus_id == corpus_id,
            PsychCopeAct.snapshot_id == snapshot_id,
        )
    )
    written = 0
    seen: set[tuple[str, int, int, str]] = set()
    for row in rows:
        key = (
            str(row["message_id"]),
            int(row["span_start"]),
            int(row["span_end"]),
            str(row["family"]),
        )
        if key in seen:
            continue
        seen.add(key)
        session.add(
            PsychCopeAct(
                id=new_id(),
                corpus_id=corpus_id,
                run_id=run_id,
                snapshot_id=snapshot_id,
                participant_id=str(row["participant_id"]),
                message_id=str(row["message_id"]),
                revision_id=str(row["revision_id"]),
                span_start=int(row["span_start"]),
                span_end=int(row["span_end"]),
                trigger_kind=str(row["trigger_kind"])[:32],
                family=str(row["family"])[:24],
                window_id=str(row["window_id"])[:36],
                state=str(row.get("state") or "kept")[:16],
            )
        )
        written += 1
    session.flush()
    return written


def replace_frame_rows(
    session: Session,
    *,
    corpus_id: str,
    snapshot_id: str,
    run_id: str,
    rows: Sequence[dict[str, Any]],
) -> int:
    session.execute(
        delete(PsychFrameAct).where(
            PsychFrameAct.corpus_id == corpus_id,
            PsychFrameAct.snapshot_id == snapshot_id,
        )
    )
    written = 0
    seen: set[tuple[str, int, int, str]] = set()
    for row in rows:
        key = (
            str(row["message_id"]),
            int(row["span_start"]),
            int(row["span_end"]),
            str(row["act_id"]),
        )
        if key in seen:
            continue
        seen.add(key)
        session.add(
            PsychFrameAct(
                id=new_id(),
                corpus_id=corpus_id,
                run_id=run_id,
                snapshot_id=snapshot_id,
                participant_id=str(row["participant_id"]),
                message_id=str(row["message_id"]),
                revision_id=str(row["revision_id"]),
                span_start=int(row["span_start"]),
                span_end=int(row["span_end"]),
                act_id=str(row["act_id"])[:32],
                family=str(row["family"])[:24],
                state=str(row.get("state") or "kept")[:16],
            )
        )
        written += 1
    session.flush()
    return written
