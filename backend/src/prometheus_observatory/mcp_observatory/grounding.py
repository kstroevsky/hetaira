"""Deterministic Russian entity grounding and snapshot-anchored temporal resolution.

Implements Keel Layers 2-3 (arXiv:2612.27703) for small models:
- Resolves inflected Russian participant names ("с Димой", "у Анны") via pymorphy3
  normal forms strictly within corpus_id, surfacing crisp ambiguity choices when needed.
- Resolves absolute and relative Russian time expressions ("последний месяц",
  "за последние полгода", "за последние три года", "осенью 2025", "в этом году")
  deterministically against snapshot archive_max_sent_at with safe UTC bounds.
"""

from __future__ import annotations

import calendar
import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..excluded_people import excluded_participants
from ..identity import active_linked_clusters
from ..models import (
    Conversation,
    Message,
    Participant,
    PersonProfileSettings,
    PortraitTrial,
    SnapshotMessageRevision,
)
from .calendar_dates import parse_calendar_expression
from .session_state import ObservatorySessionState

_WORD_RE = re.compile(r"[а-яёa-z0-9]+", re.I | re.U)
_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_ISO_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")
_ISO_YEAR_RE = re.compile(r"^(\d{4})$")
_RANGE_SPLIT_RE = re.compile(r"\s*(?:\.\.|—|–|\bдо\b|\bto\b)\s*", re.I | re.U)

_RUSSIAN_MONTH_PATTERNS: tuple[tuple[re.Pattern[str], int], ...] = (
    (re.compile(r"\bянвар(?:ь|я|ю|ём|ем|е)\b", re.I | re.U), 1),
    (re.compile(r"\bфеврал(?:ь|я|ю|ём|ем|е)\b", re.I | re.U), 2),
    (re.compile(r"\bмарт(?:а|у|ом|е)?\b", re.I | re.U), 3),
    (re.compile(r"\bапрел(?:ь|я|ю|ём|ем|е)\b", re.I | re.U), 4),
    (re.compile(r"\bма(?:й|я|ю|ем|ём|е)\b", re.I | re.U), 5),
    (re.compile(r"\bиюн(?:ь|я|ю|ём|ем|е)\b", re.I | re.U), 6),
    (re.compile(r"\bиюл(?:ь|я|ю|ём|ем|е)\b", re.I | re.U), 7),
    (re.compile(r"\bавгуст(?:а|у|ом|е)?\b", re.I | re.U), 8),
    (re.compile(r"\bсентябр(?:ь|я|ю|ём|ем|е)\b", re.I | re.U), 9),
    (re.compile(r"\bоктябр(?:ь|я|ю|ём|ем|е)\b", re.I | re.U), 10),
    (re.compile(r"\bноябр(?:ь|я|ю|ём|ем|е)\b", re.I | re.U), 11),
    (re.compile(r"\bдекабр(?:ь|я|ю|ём|ем|е)\b", re.I | re.U), 12),
)


def _match_russian_month(low: str) -> int | None:
    """Return 1..12 only for exact inflected Russian month words (never 'марафон'/'майнинг')."""
    for pat, month_num in _RUSSIAN_MONTH_PATTERNS:
        if pat.search(low):
            return month_num
    return None


def _resolve_month_subperiod(
    low: str, raw: str, year: int, month_num: int, *, year_note: str
) -> TemporalBounds:
    """Resolve whole month OR counted/ordinal sub-periods inside a named Russian month (R5-2!)."""
    m_start, m_end = _month_bounds(year, month_num)
    has_sub_unit = bool(re.search(r"\b(?:недел\w*|дн\w*|день|дня|дней)\b", low))
    has_leading = bool(re.search(r"\bперв\w*\b", low))
    has_trailing = bool(re.search(r"\bпоследн\w*\b", low))
    ord_week_match = re.search(
        r"\b(втор\w*|трет\w*|четв[её]рт\w*)\s+недел\w*\b", low, re.I | re.U
    )

    if ord_week_match:
        ord_tok = ord_week_match.group(1)
        wk_idx = 2 if ord_tok.startswith("втор") else (3 if ord_tok.startswith("трет") else 4)
        sub_start = _safe_add(m_start, timedelta(days=(wk_idx - 1) * 7))
        sub_end = min(_safe_add(m_start, timedelta(days=wk_idx * 7)), m_end)
        if sub_start >= m_end:
            sub_start = max(m_start, m_end - timedelta(days=7))
        end_lbl = (sub_end - timedelta(days=1)).date().isoformat()
        return TemporalBounds(
            raw_expr=raw,
            date_from=sub_start,
            date_to_exclusive=sub_end,
            split_at_iso=sub_start.isoformat(),
            label=f"{sub_start.date().isoformat()}..{end_lbl}",
            anchor_note=f"{wk_idx}-я неделя {year}-{month_num:02d} ({year_note})",
        )

    if has_sub_unit and (has_leading or has_trailing):
        # Honour explicit numeric/word counts ("первые две недели апреля" = 14d,
        # "первые три дня марта" = 3d, "первые 10 дней марта" = 10d — R5-2 fix!).
        sub_days: int | None = None
        for unit_pat, dpu in (
            (r"(?:дн\w*|день|дня|дней)", 1.0),
            (r"(?:недел\w*)", 7.0),
        ):
            cm = re.search(
                rf"(?<![\d.,])\b({_COUNT_TOKEN_ALT})\s+{unit_pat}\b", low, re.I | re.U
            )
            if cm:
                mult = _parse_count_token(cm.group(1))
                if mult <= 0:
                    raise ValueError(f"Длительность периода должна быть положительной: «{raw}».")
                sub_days = max(1, round(mult * dpu))
                break
        if sub_days is None:
            if re.search(r"\bнедел\w*\b", low) or re.search(r"\bдни\b", low):
                sub_days = 7
            elif re.search(r"\bдень\b", low):
                sub_days = 1
            else:
                raise ValueError(
                    f"Не удалось определить длительность подпериода внутри месяца в «{raw}»."
                )
        if has_leading:
            sub_start = m_start
            sub_end = min(_safe_add(m_start, timedelta(days=sub_days)), m_end)
        else:
            sub_end = m_end
            sub_start = max(_safe_sub(m_end, timedelta(days=sub_days)), m_start)
        end_lbl = (sub_end - timedelta(days=1)).date().isoformat()
        return TemporalBounds(
            raw_expr=raw,
            date_from=sub_start,
            date_to_exclusive=sub_end,
            split_at_iso=sub_start.isoformat(),
            label=f"{sub_start.date().isoformat()}..{end_lbl}",
            anchor_note=f"подпериод месяца {year}-{month_num:02d} ({year_note})",
        )

    return TemporalBounds(
        raw_expr=raw,
        date_from=m_start,
        date_to_exclusive=m_end,
        split_at_iso=m_start.isoformat(),
        label=f"{year}-{month_num:02d}",
        anchor_note=f"месяц разрешён для {year}-{month_num:02d} ({year_note})",
    )

_RUSSIAN_SEASON_PATTERNS: tuple[tuple[re.Pattern[str], tuple[int, int]], ...] = (
    (re.compile(r"\b(?:зима|зимы|зиме|зиму|зимой|зимою)\b", re.I | re.U), (12, 2)),
    (re.compile(r"\b(?:весна|весны|весне|весну|весной|весною)\b", re.I | re.U), (3, 5)),
    (re.compile(r"\b(?:лето|лета|лету|летом|лете)\b", re.I | re.U), (6, 8)),
    (re.compile(r"\b(?:осень|осени|осенью)\b", re.I | re.U), (9, 11)),
)

_RU_WORD_COUNTS: dict[str, float] = {
    "полтора": 1.5,
    "полторы": 1.5,
    "полутора": 1.5,
    "один": 1.0,
    "одна": 1.0,
    "одну": 1.0,
    "одного": 1.0,
    "два": 2.0,
    "две": 2.0,
    "двух": 2.0,
    "три": 3.0,
    "трёх": 3.0,
    "трех": 3.0,
    "четыре": 4.0,
    "четырёх": 4.0,
    "четырех": 4.0,
    "пять": 5.0,
    "пяти": 5.0,
    "шесть": 6.0,
    "шести": 6.0,
    "семь": 7.0,
    "семи": 7.0,
    "восемь": 8.0,
    "восьми": 8.0,
    "девять": 9.0,
    "девяти": 9.0,
    "десять": 10.0,
    "десяти": 10.0,
    "одиннадцать": 11.0,
    "одиннадцати": 11.0,
    "двенадцать": 12.0,
    "двенадцати": 12.0,
    "тринадцать": 13.0,
    "четырнадцать": 14.0,
    "пятнадцать": 15.0,
    "пятнадцати": 15.0,
    "шестнадцать": 16.0,
    "семнадцать": 17.0,
    "восемнадцать": 18.0,
    "девятнадцать": 19.0,
    "двадцать": 20.0,
    "двадцати": 20.0,
    "тридцать": 30.0,
    "тридцати": 30.0,
    "сорок": 40.0,
    "сорока": 40.0,
    "пятьдесят": 50.0,
    "шестьдесят": 60.0,
    "семьдесят": 70.0,
    "восемьдесят": 80.0,
    "девяносто": 90.0,
    "сто": 100.0,
    "ста": 100.0,
    "one": 1.0,
    "two": 2.0,
    "three": 3.0,
    "four": 4.0,
    "five": 5.0,
    "six": 6.0,
    "ten": 10.0,
    "twenty": 20.0,
    "thirty": 30.0,
}
_COUNT_TOKEN_ALT = (
    r"(?:\d+(?:[.,]\d+)?|"
    + "|".join(sorted(_RU_WORD_COUNTS.keys(), key=len, reverse=True))
    + r")"
)

_MORPH_ANALYZER: Any | None = None


def as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    try:
        return value.astimezone(UTC)
    except OverflowError as error:
        raise ValueError("Дата выходит за допустимый диапазон UTC.") from error


def _get_morph() -> Any:
    global _MORPH_ANALYZER
    if _MORPH_ANALYZER is None:
        import pymorphy3

        _MORPH_ANALYZER = pymorphy3.MorphAnalyzer()
    return _MORPH_ANALYZER


@lru_cache(maxsize=20_000)
def _ru_normal_forms(token: str) -> frozenset[str]:
    low = unicodedata.normalize("NFC", token).casefold()
    forms = {low, low.replace("ё", "е")}
    if any("а" <= ch <= "я" or ch == "ё" for ch in low):
        parses = _get_morph().parse(low)
        for p in parses[:3]:
            nf = p.normal_form.casefold()
            forms.add(nf)
            forms.add(nf.replace("ё", "е"))
    return frozenset(forms)


def _ru_name_forms(token: str) -> frozenset[str]:
    """Normal forms of a word that may name a person in a question.

    First names can rank below homonyms: "Анне" is parsed as "Анна" only in seventh place. The
    draft verifier keeps the narrower ``_ru_normal_forms``, because there every extra match is
    read as a claim about who spoke.
    """
    forms = set(_ru_normal_forms(token))
    if re.search(r"[а-яё]", token, re.I):
        for parse in _get_morph().parse(token.casefold())[3:]:
            if "Name" in parse.tag:
                name = parse.normal_form.casefold()
                forms |= {name, name.replace("ё", "е")}
    return frozenset(forms)


def _name_token_forms(value: str) -> set[str]:
    out: set[str] = set()
    for match in _WORD_RE.finditer(unicodedata.normalize("NFC", value)):
        out.update(_ru_normal_forms(match.group(0)))
    return out


def _parse_count_token(token: str | None) -> float:
    if not token:
        return 1.0
    low = token.strip().casefold().replace(",", ".")
    try:
        return float(low)
    except ValueError:
        pass
    if low in _RU_WORD_COUNTS:
        return _RU_WORD_COUNTS[low]
    raise ValueError(f"Неизвестное числовое значение «{token}» в периоде.")


@dataclass(frozen=True, slots=True)
class SnapshotWindow:
    corpus_id: str
    snapshot_id: str
    message_count: int
    archive_min: datetime | None
    archive_max: datetime | None


def resolve_snapshot_window(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
) -> SnapshotWindow:
    """Compute immutable snapshot time bounds and message count with composite ownership."""
    row = session.execute(
        select(
            func.count(Message.id),
            func.min(Message.sent_at),
            func.max(Message.sent_at),
        )
        .select_from(SnapshotMessageRevision)
        .join(Message, Message.id == SnapshotMessageRevision.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            Conversation.corpus_id == corpus_id,
        )
    ).one()
    return SnapshotWindow(
        corpus_id=corpus_id,
        snapshot_id=snapshot_id,
        message_count=int(row[0] or 0),
        archive_min=as_utc(row[1]),
        archive_max=as_utc(row[2]),
    )


@dataclass(frozen=True, slots=True)
class ParticipantCandidate:
    participant_id: str
    display_name: str
    alias: str | None
    linked_account_ids: tuple[str, ...]
    match_score: float


@dataclass(frozen=True, slots=True)
class ParticipantResolution:
    status: Literal["resolved", "ambiguous", "not_found"]
    query: str
    participant_id: str | None = None
    display_name: str | None = None
    alias: str | None = None
    linked_account_ids: tuple[str, ...] = ()
    candidates: tuple[ParticipantCandidate, ...] = ()
    steering_message: str | None = None


def resolve_participant_fuzzy(
    session: Session,
    corpus_id: str,
    raw_query: str,
    *,
    session_state: ObservatorySessionState | None = None,
) -> ParticipantResolution:
    """Resolve @P alias, exact participant_id, or inflected Russian name within corpus_id."""
    if not isinstance(raw_query, str):
        return ParticipantResolution(
            status="not_found",
            query="",
            steering_message="Имя участника должно быть строкой (например, @P1 или имя из чата).",
        )
    query = unicodedata.normalize("NFC", raw_query).strip()
    if not query:
        return ParticipantResolution(
            status="not_found",
            query=query,
            steering_message="Не указано имя или алиас участника (например, @P1 или имя из чата).",
        )

    hidden = set(excluded_participants(session, corpus_id))
    hidden.update(
        session.scalars(
            select(PersonProfileSettings.participant_id).where(
                PersonProfileSettings.corpus_id == corpus_id,
                PersonProfileSettings.profile_off.is_(True),
            )
        )
    )
    hidden.update(
        session.scalars(
            select(PortraitTrial.participant_id).where(
                PortraitTrial.corpus_id == corpus_id,
                PortraitTrial.state == "reserved",
            )
        )
    )
    if session_state is not None:
        bound = session_state.get_participant(query)
        if bound is not None and bound.participant_id not in hidden:
            return ParticipantResolution(
                status="resolved",
                query=query,
                participant_id=bound.participant_id,
                display_name=bound.display_name,
                alias=bound.alias,
                linked_account_ids=bound.linked_account_ids,
            )

    participants = [
        person
        for person in session.scalars(
            select(Participant)
            .where(Participant.corpus_id == corpus_id)
            .order_by(Participant.display_name.asc(), Participant.id.asc())
        )
        if person.id not in hidden
    ]
    if not participants:
        return ParticipantResolution(
            status="not_found",
            query=query,
            steering_message="В этом корпусе нет разрешённых участников.",
        )

    linked_clusters = active_linked_clusters(session, corpus_id)

    for p in participants:
        if p.id == query:
            linked = tuple(sorted(linked_clusters.get(p.id, {p.id}) - {p.id}))
            alias = (
                session_state.bind_participant(
                    corpus_id=corpus_id,
                    participant_id=p.id,
                    display_name=p.display_name,
                    linked_account_ids=linked,
                ).alias
                if session_state is not None
                else None
            )
            return ParticipantResolution(
                status="resolved",
                query=query,
                participant_id=p.id,
                display_name=p.display_name,
                alias=alias,
                linked_account_ids=linked,
            )

    q_cf = query.casefold()
    q_cf_no_yo = q_cf.replace("ё", "е")
    raw_tokens = [m.group(0) for m in _WORD_RE.finditer(query)]
    filtered_tokens = [
        t
        for t in raw_tokens
        if t.casefold() not in {"с", "со", "у", "к", "про", "о", "об", "от", "для", "и"}
    ] or raw_tokens
    q_forms = set()
    for tok in filtered_tokens:
        q_forms.update(_ru_name_forms(tok))

    scored_raw: list[tuple[float, Participant, tuple[str, ...]]] = []
    for p in participants:
        dn = unicodedata.normalize("NFC", p.display_name or "").strip()
        dn_cf = dn.casefold()
        dn_no_yo = dn_cf.replace("ё", "е")
        ext_cf = (getattr(p, "external_id", None) or "").lstrip("@").casefold()
        score = 0.0
        if dn_cf == q_cf or (ext_cf and ext_cf == q_cf.lstrip("@")):
            score = 1.0
        elif dn_no_yo == q_cf_no_yo:
            score = 0.96
        else:
            p_forms = _name_token_forms(dn)
            overlap = q_forms & p_forms
            if overlap:
                p_tokens = _WORD_RE.findall(dn)
                ratio = len(overlap) / max(min(len(q_forms), len(p_forms)), 1)
                exact_word_bonus = 0.15 if len(p_tokens) == 1 else 0.0
                score = min(0.92, 0.72 + 0.15 * ratio + exact_word_bonus)
            elif len(q_cf_no_yo) >= 3 and (
                dn_no_yo.startswith(q_cf_no_yo)
                or any(
                    tok.casefold().replace("ё", "е").startswith(q_cf_no_yo)
                    for tok in _WORD_RE.findall(dn)
                )
            ):
                score = 0.68
            elif len(q_cf_no_yo) >= 4 and q_cf_no_yo in dn_no_yo:
                score = 0.55

        if score > 0.0:
            linked = tuple(sorted(linked_clusters.get(p.id, {p.id}) - {p.id}))
            scored_raw.append((round(score, 3), p, linked))

    scored_raw.sort(
        key=lambda item: (-item[0], (item[1].display_name or "").casefold(), item[1].id)
    )
    if not scored_raw:
        sample = ", ".join(p.display_name.splitlines()[0][:40] for p in participants[:6])
        return ParticipantResolution(
            status="not_found",
            query=query,
            steering_message=(
                f"Участник «{query}» не найден в корпусе. "
                f"Доступные примеры участников: {sample}."
            ),
        )

    def _materialize_candidate(
        score_val: float, participant: Participant, linked_ids: tuple[str, ...]
    ) -> ParticipantCandidate:
        alias = (
            session_state.bind_participant(
                corpus_id=corpus_id,
                participant_id=participant.id,
                display_name=participant.display_name,
                linked_account_ids=linked_ids,
            ).alias
            if session_state is not None
            else None
        )
        return ParticipantCandidate(
            participant_id=participant.id,
            display_name=participant.display_name,
            alias=alias,
            linked_account_ids=linked_ids,
            match_score=score_val,
        )

    top_score = scored_raw[0][0]
    if (
        len(scored_raw) == 1
        or (top_score - scored_raw[1][0]) >= 0.08
        or top_score == 1.0
    ):
        if len(scored_raw) > 1 and scored_raw[1][0] == top_score:
            cands = tuple(_materialize_candidate(sc, p, lnk) for sc, p, lnk in scored_raw[:5])
            options = "; ".join(
                f"{c.alias or c.participant_id}: {c.display_name.splitlines()[0][:40]}"
                for c in cands
            )
            return ParticipantResolution(
                status="ambiguous",
                query=query,
                candidates=cands,
                steering_message=(
                    f"Найдено несколько участников по «{query}»: {options}. "
                    "Укажите конкретный алиас (@P*)."
                ),
            )
        top_cand = _materialize_candidate(*scored_raw[0])
        return ParticipantResolution(
            status="resolved",
            query=query,
            participant_id=top_cand.participant_id,
            display_name=top_cand.display_name,
            alias=top_cand.alias,
            linked_account_ids=top_cand.linked_account_ids,
            candidates=(top_cand,),
        )

    cands = tuple(_materialize_candidate(sc, p, lnk) for sc, p, lnk in scored_raw[:5])
    options = "; ".join(
        f"{c.alias or c.participant_id}: {c.display_name.splitlines()[0][:40]}" for c in cands
    )
    return ParticipantResolution(
        status="ambiguous",
        query=query,
        candidates=cands,
        steering_message=(
            f"Имя «{query}» неоднозначно. Возможные участники: {options}. "
            "Повторите вызов с точным алиасом (@P*)."
        ),
    )


@dataclass(frozen=True, slots=True)
class TemporalBounds:
    raw_expr: str | None
    date_from: datetime | None
    date_to_exclusive: datetime | None
    split_at_iso: str | None
    label: str
    anchor_note: str


def _safe_add(dt: datetime, delta: timedelta) -> datetime:
    try:
        return dt + delta
    except OverflowError as error:
        raise ValueError("Дата выходит за допустимый диапазон календаря (1..9999).") from error


def _safe_sub(dt: datetime, delta: timedelta) -> datetime:
    try:
        return dt - delta
    except OverflowError as error:
        raise ValueError("Дата выходит за допустимый диапазон календаря (1..9999).") from error


def _month_bounds(year: int, month: int) -> tuple[datetime, datetime]:
    if not (1 <= year <= 9998) or not (1 <= month <= 12):
        raise ValueError(f"Некорректный год или месяц: {year}-{month:02d}.")
    last_day = calendar.monthrange(year, month)[1]
    start = datetime(year, month, 1, tzinfo=UTC)
    end = _safe_add(datetime(year, month, last_day, tzinfo=UTC), timedelta(days=1))
    return start, end


def _parse_single_point(text: str) -> tuple[datetime, datetime, str] | None:
    clean = text.strip()
    m_date = _ISO_DATE_RE.fullmatch(clean)
    if m_date:
        y, mo, d = int(m_date.group(1)), int(m_date.group(2)), int(m_date.group(3))
        try:
            start = datetime(y, mo, d, tzinfo=UTC)
        except ValueError as error:
            raise ValueError(f"Некорректная дата «{clean}».") from error
        end = _safe_add(start, timedelta(days=1))
        return start, end, clean
    m_month = _ISO_MONTH_RE.fullmatch(clean)
    if m_month:
        y, mo = int(m_month.group(1)), int(m_month.group(2))
        if not (1 <= mo <= 12):
            raise ValueError(f"Некорректный месяц в «{clean}».")
        start, end = _month_bounds(y, mo)
        return start, end, clean
    m_year = _ISO_YEAR_RE.fullmatch(clean)
    if m_year:
        y = int(m_year.group(1))
        if not (1 <= y <= 9998):
            raise ValueError(f"Год «{y}» выходит за допустимый диапазон (1..9998).")
        return datetime(y, 1, 1, tzinfo=UTC), datetime(y + 1, 1, 1, tzinfo=UTC), clean
    return None


def _parse_relative_duration(low: str, raw: str) -> timedelta:
    """Parse relative Russian/English duration including decimals, word counts, and half-year."""
    if re.search(r"\b(?:несколько|пару|нескольк\w+)\b", low):
        raise ValueError(
            f"Неопределённое число единиц в «{raw}». Укажите точное число "
            "(например, «последние 2 года», «последние полгода») или диапазон YYYY..YYYY."
        )
    if re.search(r"\bпол\s*год\w*\b", low):
        return timedelta(days=182)
    if re.search(r"\bпол\s*месяц\w*\b", low):
        return timedelta(days=15)

    unit_specs: tuple[tuple[str, float, float], ...] = (
        (r"(?:дн\w*|день|дня|дней|суток|сутки|day\w*)", 1.0, 3650.0),
        (r"(?:недел\w*|week\w*)", 7.0, 3650.0),
        (r"(?:месяц\w*|month\w*)", 30.0, 3650.0),
        (r"(?:квартал\w*|quarter\w*)", 90.0, 3650.0),
        (r"(?:год\w*|лет|year\w*)", 365.0, 10_950.0),
    )
    # 1. Explicit numeric/decimal or word multiplier + unit ("2,5 года", "двадцать дней")
    for unit_pat, days_per_unit, max_days in unit_specs:
        m = re.search(
            rf"(?<![\d.,])\b({_COUNT_TOKEN_ALT})\s+{unit_pat}\b",
            low,
            re.I | re.U,
        )
        if m:
            mult = _parse_count_token(m.group(1))
            if mult <= 0:
                raise ValueError(f"Длительность периода должна быть положительной: «{raw}».")
            total_days = max(1, min(round(mult * days_per_unit), int(max_days)))
            return timedelta(days=total_days)

    # 2. Strictly SINGULAR unit without multiplier (never silently guess 1 day for bare plural
    #    phrases like "первые дни майнинга" or unrecognized counts like "тысячу дней"!)
    singular_unit_specs: tuple[tuple[str, float], ...] = (
        (r"(?:день|сутки|day)", 1.0),
        (r"(?:недел[яюеи]|week)", 7.0),
        (r"(?:месяц[ае]?|month)", 30.0),
        (r"(?:квартал[ае]?|quarter)", 90.0),
        (r"(?:год[ауе]?|year)", 365.0),
    )
    allowed_singular_prefix = (
        r"(?:последн(?:ий|юю|ее|его|ей)|перв(?:ый|ую|ое|ого|ой)|"
        r"прошл(?:ый|ую|ое|ого|ой|ом)|минувш(?:ий|ую|ее|его|ей)|"
        r"текущ(?:ий|ую|ее|его|ей)|этот|эту|это|за|last|past|recent|first)"
    )
    for s_pat, days_per_unit in singular_unit_specs:
        if re.search(rf"\b{allowed_singular_prefix}\s+{s_pat}\b", low, re.I | re.U) or (
            re.fullmatch(rf"\s*{s_pat}\s*", low, re.I | re.U)
        ):
            return timedelta(days=int(days_per_unit))

    raise ValueError(
        f"Не удалось однозначно разобрать длительность периода в «{raw}». "
        "Укажите число и единицу (например, «последние 30 дней», «последние полгода») "
        "или диапазон YYYY..YYYY."
    )


def parse_russian_time_expr(
    expr: str | None,
    *,
    archive_min: datetime | None,
    archive_max: datetime | None,
) -> TemporalBounds:
    """Deterministically resolve Russian time expressions against archive bounds."""
    min_utc = as_utc(archive_min)
    max_utc = as_utc(archive_max)
    anchor_iso = max_utc.date().isoformat() if max_utc is not None else "unknown"
    if expr is None:
        return TemporalBounds(
            raw_expr=None,
            date_from=None,
            date_to_exclusive=None,
            split_at_iso=None,
            label="весь снимок",
            anchor_note=f"весь снимок (макс. дата архива: {anchor_iso})",
        )
    if not isinstance(expr, str):
        raise ValueError(
            "Период должен быть строкой (например, '2025-01..2025-03' или 'последний месяц')."
        )
    raw = unicodedata.normalize("NFC", expr).strip()
    if not raw:
        return TemporalBounds(
            raw_expr=None,
            date_from=None,
            date_to_exclusive=None,
            split_at_iso=None,
            label="весь снимок",
            anchor_note=f"весь снимок (макс. дата архива: {anchor_iso})",
        )
    if "\x00" in raw:
        raise ValueError("Недопустимый управляющий символ в периоде.")

    low = raw.casefold()

    # 1. Explicit ISO range
    if ".." in raw or "—" in raw or "–" in raw or re.search(r"\bдо\b", low):
        parts = [p.strip() for p in _RANGE_SPLIT_RE.split(raw) if p.strip()]
        if len(parts) == 2:
            p1 = _parse_single_point(parts[0])
            p2 = _parse_single_point(parts[1])
            if p1 is not None and p2 is not None:
                if p1[0] >= p2[1]:
                    raise ValueError(f"Начало диапазона «{raw}» позже конца.")
                return TemporalBounds(
                    raw_expr=raw,
                    date_from=p1[0],
                    date_to_exclusive=p2[1],
                    split_at_iso=p1[0].isoformat(),
                    label=f"{p1[2]}..{p2[2]}",
                    anchor_note=f"явный диапазон {p1[2]}..{p2[2]} (UTC)",
                )

    # 2. Single ISO date, month, or year
    single = _parse_single_point(raw)
    if single is not None:
        return TemporalBounds(
            raw_expr=raw,
            date_from=single[0],
            date_to_exclusive=single[1],
            split_at_iso=single[0].isoformat(),
            label=single[2],
            anchor_note=f"явный период {single[2]} (UTC)",
        )

    # 3. ISO timestamp directly
    try:
        parsed_dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        dt_utc = as_utc(parsed_dt)
        if dt_utc is not None:
            return TemporalBounds(
                raw_expr=raw,
                date_from=dt_utc,
                date_to_exclusive=None,
                split_at_iso=dt_utc.isoformat(),
                label=raw,
                anchor_note=f"явная отсечка {dt_utc.isoformat()}",
            )
    except ValueError:
        pass

    # 3a. Exact days, day ranges and open "since/until" dates, never widened to their month.
    span = parse_calendar_expression(raw, max_utc)
    if span is not None:
        split_dt = span.start or span.end_exclusive
        assert split_dt is not None
        shown_from = span.start or min_utc
        shown_to = span.end_exclusive - timedelta(days=1) if span.end_exclusive else max_utc
        first = shown_from.date().isoformat() if shown_from else ""
        last = shown_to.date().isoformat() if shown_to else ""
        return TemporalBounds(
            raw_expr=raw,
            date_from=span.start,
            date_to_exclusive=span.end_exclusive,
            split_at_iso=split_dt.isoformat(),
            label=first if first == last else f"{first}..{last}",
            anchor_note=f"точные даты {first}..{last} (UTC)",
        )

    # 4. Explicit calendar year + season / quarter / half-year / month ALWAYS take priority
    #    over relative duration phrases (e.g. "в течение двух недель в марте 2024",
    #    "первый квартал 2024", "в первой половине 2024", "последний квартал 2024") (R3-4, R4-4!).
    explicit_year_match = re.search(r"\b(20\d{2}|19\d{2})\b", low)
    if explicit_year_match:
        explicit_year = int(explicit_year_match.group(1))
        # Calendar quarters with explicit year ("первый квартал 2024", "последний квартал 2024")
        if re.search(r"\bквартал\w*\b", low):
            q_num: int | None = None
            if re.search(r"\b(?:1|перв\w*|q1)\b", low):
                q_num = 1
            elif re.search(r"\b(?:2|втор\w*|q2)\b", low):
                q_num = 2
            elif re.search(r"\b(?:3|трет\w*|q3)\b", low):
                q_num = 3
            elif re.search(r"\b(?:4|четв[её]рт\w*|последн\w*|q4)\b", low):
                q_num = 4
            if q_num is not None:
                q_start_m = (q_num - 1) * 3 + 1
                q_end_m = q_start_m + 2
                start_dt = datetime(explicit_year, q_start_m, 1, tzinfo=UTC)
                _, end_dt = _month_bounds(explicit_year, q_end_m)
                end_label = (end_dt - timedelta(days=1)).date().isoformat()
                return TemporalBounds(
                    raw_expr=raw,
                    date_from=start_dt,
                    date_to_exclusive=end_dt,
                    split_at_iso=start_dt.isoformat(),
                    label=f"{start_dt.date().isoformat()}..{end_label}",
                    anchor_note=f"Q{q_num} {explicit_year} (UTC)",
                )
        # Calendar half-year with explicit year ("первой половине / первом полугодии 2024")
        if re.search(r"\b(?:половин\w*|полугоди\w*)\b", low):
            if re.search(r"\b(?:1|перв\w*)\b", low):
                start_dt = datetime(explicit_year, 1, 1, tzinfo=UTC)
                end_dt = datetime(explicit_year, 7, 1, tzinfo=UTC)
                return TemporalBounds(
                    raw_expr=raw,
                    date_from=start_dt,
                    date_to_exclusive=end_dt,
                    split_at_iso=start_dt.isoformat(),
                    label=f"{explicit_year}-01-01..{explicit_year}-06-30",
                    anchor_note=f"первая половина {explicit_year} (UTC)",
                )
            if re.search(r"\b(?:2|втор\w*)\b", low):
                start_dt = datetime(explicit_year, 7, 1, tzinfo=UTC)
                end_dt = datetime(explicit_year + 1, 1, 1, tzinfo=UTC)
                return TemporalBounds(
                    raw_expr=raw,
                    date_from=start_dt,
                    date_to_exclusive=end_dt,
                    split_at_iso=start_dt.isoformat(),
                    label=f"{explicit_year}-07-01..{explicit_year}-12-31",
                    anchor_note=f"вторая половина {explicit_year} (UTC)",
                )
        for pat, (start_m, end_m) in _RUSSIAN_SEASON_PATTERNS:
            if pat.search(low):
                if start_m == 12:
                    start_dt = datetime(explicit_year - 1, 12, 1, tzinfo=UTC)
                    _, end_dt = _month_bounds(explicit_year, 2)
                else:
                    start_dt = datetime(explicit_year, start_m, 1, tzinfo=UTC)
                    _, end_dt = _month_bounds(explicit_year, end_m)
                end_label = (end_dt - timedelta(days=1)).date().isoformat()
                return TemporalBounds(
                    raw_expr=raw,
                    date_from=start_dt,
                    date_to_exclusive=end_dt,
                    split_at_iso=start_dt.isoformat(),
                    label=f"{start_dt.date().isoformat()}..{end_label}",
                    anchor_note=f"сезон разрешён для года {explicit_year}",
                )
        matched_m = _match_russian_month(low)
        if matched_m is not None:
            return _resolve_month_subperiod(
                low, raw, explicit_year, matched_m, year_note=f"явный год {explicit_year}"
            )
        # Contradictory combinations like "первые два года 2021" must NOT silently guess
        if re.search(r"\b(?:перв\w*|последн\w*|назад)\b", low):
            raise ValueError(
                f"Неоднозначное сочетание относительного выражения и года в «{raw}». "
                "Укажите явный диапазон (например, '2021..2022')."
            )

    # 4a. Reject point-in-time "N <units> назад" BEFORE bare-month handling so
    #     "в марте два года назад" NEVER silently resolves to archive_max.year (R5-1!).
    if re.search(r"\b(?:назад|ago)\b", low):
        raise ValueError(
            f"Выражение «{raw}» указывает на момент в прошлом, а не на интервал. "
            "Укажите конкретный год, месяц или диапазон (например, '2024' или '2024-01..2024-12')."
        )

    # 4b. Named Russian month or season WITHOUT explicit year — honor relative year qualifiers
    #     ("в мае прошлого года", "летом позапрошлого года", "весной прошлого года") BEFORE
    #     whole-year fallback (R5-1, R5-2, R6-3!).
    if max_utc is not None:
        rel_year_offset: int | None = None
        rel_year_note: str | None = None
        if re.search(r"\bпозапрошл\w*\s+год\w*\b", low):
            rel_year_offset = -2
            rel_year_note = f"позапрошлый год относительно {max_utc.year}"
        elif re.search(r"\b(?:прошл\w*|минувш\w*)\s+год\w*\b|\blast\s+year\b", low):
            rel_year_offset = -1
            rel_year_note = f"прошлый год относительно {max_utc.year}"
        elif re.search(r"\b(?:этом|этого|текущ\w*)\s+год\w*\b|\bthis\s+year\b", low):
            rel_year_offset = 0
            rel_year_note = f"год конца снимка {max_utc.year}"

        matched_m = _match_russian_month(low)
        if matched_m is not None:
            if rel_year_offset is not None:
                m_year = max_utc.year + rel_year_offset
                y_note = rel_year_note or f"год конца снимка {max_utc.year}"
            elif re.search(r"\bпрошл\w*\s+", low):
                m_year = max_utc.year - 1
                y_note = f"прошлый год относительно {max_utc.year}"
            elif matched_m > max_utc.month:
                m_year = max_utc.year - 1
                y_note = f"последний такой месяц до конца снимка {anchor_iso}"
            else:
                m_year = max_utc.year
                y_note = f"год конца снимка {max_utc.year}"
            return _resolve_month_subperiod(low, raw, m_year, matched_m, year_note=y_note)

        # Season + explicit relative year ("весной прошлого года", "летом позапрошлого года")
        if rel_year_offset is not None:
            s_year = max_utc.year + rel_year_offset
            for pat, (start_m, end_m) in _RUSSIAN_SEASON_PATTERNS:
                if pat.search(low):
                    if start_m == 12:
                        start_dt = datetime(s_year - 1, 12, 1, tzinfo=UTC)
                        _, end_dt = _month_bounds(s_year, 2)
                    else:
                        start_dt = datetime(s_year, start_m, 1, tzinfo=UTC)
                        _, end_dt = _month_bounds(s_year, end_m)
                    end_label = (end_dt - timedelta(days=1)).date().isoformat()
                    return TemporalBounds(
                        raw_expr=raw,
                        date_from=start_dt,
                        date_to_exclusive=end_dt,
                        split_at_iso=start_dt.isoformat(),
                        label=f"{start_dt.date().isoformat()}..{end_label}",
                        anchor_note=f"сезон {s_year} ({rel_year_note})",
                    )

    # 6. Snapshot-anchored relative intervals
    if min_utc is not None and max_utc is not None and max_utc > min_utc:
        midpoint = min_utc + (max_utc - min_utc) / 2
        if "перв" in low and "половин" in low:
            return TemporalBounds(
                raw_expr=raw,
                date_from=min_utc,
                date_to_exclusive=midpoint,
                split_at_iso=midpoint.isoformat(),
                label=f"{min_utc.date().isoformat()}..{midpoint.date().isoformat()}",
                anchor_note="первая половина хронологического диапазона снимка",
            )
        if "втор" in low and "половин" in low:
            return TemporalBounds(
                raw_expr=raw,
                date_from=midpoint,
                date_to_exclusive=_safe_add(max_utc, timedelta(seconds=1)),
                split_at_iso=midpoint.isoformat(),
                label=f"{midpoint.date().isoformat()}..{max_utc.date().isoformat()}",
                anchor_note="вторая половина хронологического диапазона снимка",
            )

    # 6a. Leading window: "первые N <units>" anchored strictly to archive_min (R3-4 fix!)
    if min_utc is not None and re.search(r"\b(?:перв\w+|first)\b", low):
        delta = _parse_relative_duration(low, raw)
        end_dt = _safe_add(min_utc, delta)
        if max_utc is not None and end_dt > _safe_add(max_utc, timedelta(seconds=1)):
            end_dt = _safe_add(max_utc, timedelta(seconds=1))
        return TemporalBounds(
            raw_expr=raw,
            date_from=min_utc,
            date_to_exclusive=end_dt,
            split_at_iso=end_dt.isoformat(),
            label=f"{min_utc.date().isoformat()}..{end_dt.date().isoformat()}",
            anchor_note=f"начальный период привязан к началу снимка {min_utc.date().isoformat()}",
        )

    # 6b. Trailing window anchored strictly to archive_max ("последние ...", "за две недели",
    #     "за месяц", "за год", or standalone "<count> <unit>" like "два года") (R4-4 fix!)
    if max_utc is not None:
        _unit_re = (
            r"(?:дн\w*|день|дня|дней|суток|сутки|недел\w*|месяц\w*|квартал\w*|"
            r"год\w*|лет|day\w*|week\w*|month\w*|quarter\w*|year\w*)"
        )
        has_trailing_cue = bool(
            re.search(r"\b(?:последн\w*|прошл\w*|минувш\w*|recent|last|past)\b", low)
            or re.fullmatch(r"\s*(?:за\s+)?пол\s*(?:год\w*|месяц\w*)\s*", low)
            or re.fullmatch(rf"\s*за\s+(?:{_COUNT_TOKEN_ALT}\s+)?{_unit_re}\s*", low, re.I | re.U)
            or re.fullmatch(rf"\s*{_COUNT_TOKEN_ALT}\s+{_unit_re}\s*", low, re.I | re.U)
        )
        if has_trailing_cue and not any(
            tok in low for tok in ("в прошлом году", "прошлого года", "last year")
        ):
            delta = _parse_relative_duration(low, raw)
            start_dt = _safe_sub(max_utc, delta)
            end_dt = _safe_add(max_utc, timedelta(seconds=1))
            # Label uses ONLY resolved UTC dates (never echoing raw user digits -> prevents R3-5!)
            return TemporalBounds(
                raw_expr=raw,
                date_from=start_dt,
                date_to_exclusive=end_dt,
                split_at_iso=start_dt.isoformat(),
                label=f"{start_dt.date().isoformat()}..{max_utc.date().isoformat()}",
                anchor_note=f"относительный период привязан к концу снимка {anchor_iso}",
            )

        if any(tok in low for tok in ("в этом году", "этого года", "this year", "текущ")):
            start_dt = datetime(max_utc.year, 1, 1, tzinfo=UTC)
            end_dt = datetime(max_utc.year + 1, 1, 1, tzinfo=UTC)
            return TemporalBounds(
                raw_expr=raw,
                date_from=start_dt,
                date_to_exclusive=end_dt,
                split_at_iso=start_dt.isoformat(),
                label=f"{max_utc.year}",
                anchor_note=f"«в этом году» привязано к году конца снимка ({max_utc.year})",
            )

        if re.search(r"\bпозапрошл\w*\s+год\w*\b", low):
            yr = max_utc.year - 2
            start_dt = datetime(yr, 1, 1, tzinfo=UTC)
            end_dt = datetime(yr + 1, 1, 1, tzinfo=UTC)
            return TemporalBounds(
                raw_expr=raw,
                date_from=start_dt,
                date_to_exclusive=end_dt,
                split_at_iso=start_dt.isoformat(),
                label=str(yr),
                anchor_note=(
                    f"«в позапрошлом году» привязано к {yr} от конца снимка ({max_utc.year})"
                ),
            )

        if re.search(r"\b(?:прошл\w*|минувш\w*)\s+год\w*\b|\blast\s+year\b", low):
            yr = max_utc.year - 1
            start_dt = datetime(yr, 1, 1, tzinfo=UTC)
            end_dt = datetime(yr + 1, 1, 1, tzinfo=UTC)
            return TemporalBounds(
                raw_expr=raw,
                date_from=start_dt,
                date_to_exclusive=end_dt,
                split_at_iso=start_dt.isoformat(),
                label=str(yr),
                anchor_note=f"«в прошлом году» привязано к {yr} от конца снимка ({max_utc.year})",
            )

    # 7. Bare Russian season or month without explicit year (anchored to archive_max.year)
    target_year = max_utc.year if max_utc is not None else None
    if target_year is not None:
        for pat, (start_m, end_m) in _RUSSIAN_SEASON_PATTERNS:
            if pat.search(low):
                if start_m != 12 and max_utc is not None and start_m > max_utc.month:
                    target_year -= 1
                if start_m == 12:
                    start_dt = datetime(target_year - 1, 12, 1, tzinfo=UTC)
                    _, end_dt = _month_bounds(target_year, 2)
                else:
                    start_dt = datetime(target_year, start_m, 1, tzinfo=UTC)
                    _, end_dt = _month_bounds(target_year, end_m)
                end_label = (end_dt - timedelta(days=1)).date().isoformat()
                return TemporalBounds(
                    raw_expr=raw,
                    date_from=start_dt,
                    date_to_exclusive=end_dt,
                    split_at_iso=start_dt.isoformat(),
                    label=f"{start_dt.date().isoformat()}..{end_label}",
                    anchor_note=f"сезон разрешён относительно года {target_year}",
                )

        matched_m = _match_russian_month(low)
        if matched_m is not None:
            return _resolve_month_subperiod(
                low, raw, target_year, matched_m, year_note=f"год конца снимка {target_year}"
            )

    raise ValueError(
        f"Не удалось однозначно разобрать период «{raw}». "
        "Используйте формат YYYY, YYYY-MM, YYYY-MM-DD, YYYY-MM..YYYY-MM "
        "или русские выражения («последний месяц», «за последние полгода», «три года»)."
    )
