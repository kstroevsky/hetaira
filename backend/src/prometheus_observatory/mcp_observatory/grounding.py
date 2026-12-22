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

from ..identity import active_linked_clusters
from ..models import Conversation, Message, Participant, SnapshotMessageRevision
from .session_state import ObservatorySessionState

_WORD_RE = re.compile(r"[а-яёa-z0-9]+", re.I | re.U)
_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_ISO_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")
_ISO_YEAR_RE = re.compile(r"^(\d{4})$")
_RANGE_SPLIT_RE = re.compile(r"\s*(?:\.\.|—|–|\bдо\b|\bto\b)\s*", re.I | re.U)

_RUSSIAN_MONTHS: dict[str, int] = {
    "январ": 1,
    "феврал": 2,
    "март": 3,
    "апрел": 4,
    "ма": 5,
    "июн": 6,
    "июл": 7,
    "август": 8,
    "сентябр": 9,
    "октябр": 10,
    "ноябр": 11,
    "декабр": 12,
}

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
    "двенадцать": 12.0,
    "двенадцати": 12.0,
    "one": 1.0,
    "two": 2.0,
    "three": 3.0,
    "four": 4.0,
    "five": 5.0,
    "six": 6.0,
}
_COUNT_TOKEN_ALT = (
    r"(?:\d+|" + "|".join(sorted(_RU_WORD_COUNTS.keys(), key=len, reverse=True)) + r")"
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


def _name_token_forms(value: str) -> set[str]:
    out: set[str] = set()
    for match in _WORD_RE.finditer(unicodedata.normalize("NFC", value)):
        out.update(_ru_normal_forms(match.group(0)))
    return out


def _parse_count_token(token: str | None) -> float:
    if not token:
        return 1.0
    low = token.strip().casefold()
    if low.isdigit():
        return float(int(low))
    return _RU_WORD_COUNTS.get(low, 1.0)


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

    if session_state is not None:
        bound = session_state.get_participant(query)
        if bound is not None:
            return ParticipantResolution(
                status="resolved",
                query=query,
                participant_id=bound.participant_id,
                display_name=bound.display_name,
                alias=bound.alias,
                linked_account_ids=bound.linked_account_ids,
            )

    participants = list(
        session.scalars(
            select(Participant)
            .where(Participant.corpus_id == corpus_id)
            .order_by(Participant.display_name.asc(), Participant.id.asc())
        )
    )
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
        q_forms.update(_ru_normal_forms(tok))

    scored: list[ParticipantCandidate] = []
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
            scored.append(
                ParticipantCandidate(
                    participant_id=p.id,
                    display_name=p.display_name,
                    alias=alias,
                    linked_account_ids=linked,
                    match_score=round(score, 3),
                )
            )

    scored.sort(key=lambda c: (-c.match_score, c.display_name.casefold(), c.participant_id))
    if not scored:
        sample = ", ".join(p.display_name.splitlines()[0][:40] for p in participants[:6])
        return ParticipantResolution(
            status="not_found",
            query=query,
            steering_message=(
                f"Участник «{query}» не найден в корпусе. "
                f"Доступные примеры участников: {sample}."
            ),
        )

    top = scored[0]
    if (
        len(scored) == 1
        or (top.match_score - scored[1].match_score) >= 0.08
        or top.match_score == 1.0
    ):
        if len(scored) > 1 and scored[1].match_score == top.match_score:
            cands = tuple(scored[:5])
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
        return ParticipantResolution(
            status="resolved",
            query=query,
            participant_id=top.participant_id,
            display_name=top.display_name,
            alias=top.alias,
            linked_account_ids=top.linked_account_ids,
            candidates=tuple(scored[:5]),
        )

    cands = tuple(scored[:5])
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
    """Parse relative Russian/English duration including word multipliers and half-year (R2-5!)."""
    if re.search(r"\b(?:несколько|пару|нескольк\w+)\b", low):
        raise ValueError(
            f"Неопределённое число единиц в «{raw}». Укажите точное число "
            "(например, «последние 2 года», «последние полгода») или диапазон YYYY..YYYY."
        )
    if re.search(r"\bполгод\w*\b", low):
        return timedelta(days=182)
    if re.search(r"\bполмесяц\w*\b", low):
        return timedelta(days=15)

    unit_specs: tuple[tuple[str, float, float], ...] = (
        (r"(?:дн\w*|день|дня|дней|суток|сутки|day\w*)", 1.0, 3650.0),
        (r"(?:недел\w*|week\w*)", 7.0, 3650.0),
        (r"(?:месяц\w*|month\w*)", 30.0, 3650.0),
        (r"(?:квартал\w*|quarter\w*)", 90.0, 3650.0),
        (r"(?:год\w*|лет|year\w*)", 365.0, 10_950.0),
    )
    # 1. Explicit numeric or word multiplier + unit ("три года", "полтора года", "две недели")
    for unit_pat, days_per_unit, max_days in unit_specs:
        m = re.search(rf"\b({_COUNT_TOKEN_ALT})\s+{unit_pat}\b", low, re.I | re.U)
        if m:
            mult = _parse_count_token(m.group(1))
            total_days = max(1, min(round(mult * days_per_unit), int(max_days)))
            return timedelta(days=total_days)

    # 2. Singular unit without multiplier ("последний месяц", "последнюю неделю", "последний год")
    #    Strict word boundaries so "дн" NEVER matches inside "послеДНие"!
    for unit_pat, days_per_unit, _max_days in unit_specs:
        if re.search(rf"\b{unit_pat}\b", low, re.I | re.U):
            return timedelta(days=int(days_per_unit))

    raise ValueError(
        f"Не удалось распознать единицу времени в «{raw}». "
        "Укажите дни, недели, месяцы, кварталы, полгода или годы."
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

    # 4. Relative expressions anchored strictly to archive_max
    if max_utc is not None:
        if (
            any(tok in low for tok in ("последн", "recent", "last"))
            or re.search(r"\b(?:полгод\w*|полмесяц\w*)\b", low)
            or re.search(
                rf"\b{_COUNT_TOKEN_ALT}\s+"
                r"(?:дн\w*|день|дня|дней|недел\w*|месяц\w*|квартал\w*|год\w*|лет)\b",
                low,
            )
        ):
            delta = _parse_relative_duration(low, raw)
            start_dt = _safe_sub(max_utc, delta)
            end_dt = _safe_add(max_utc, timedelta(seconds=1))
            return TemporalBounds(
                raw_expr=raw,
                date_from=start_dt,
                date_to_exclusive=end_dt,
                split_at_iso=start_dt.isoformat(),
                label=f"{raw} (от {start_dt.date().isoformat()} до {max_utc.date().isoformat()})",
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

        if any(tok in low for tok in ("в прошлом году", "прошлого года", "last year")):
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

        if min_utc is not None and max_utc > min_utc:
            midpoint = min_utc + (max_utc - min_utc) / 2
            if "перв" in low and "половин" in low:
                return TemporalBounds(
                    raw_expr=raw,
                    date_from=min_utc,
                    date_to_exclusive=midpoint,
                    split_at_iso=midpoint.isoformat(),
                    label=f"первая половина (до {midpoint.date().isoformat()})",
                    anchor_note="середина хронологического диапазона снимка",
                )
            if "втор" in low and "половин" in low:
                return TemporalBounds(
                    raw_expr=raw,
                    date_from=midpoint,
                    date_to_exclusive=_safe_add(max_utc, timedelta(seconds=1)),
                    split_at_iso=midpoint.isoformat(),
                    label=f"вторая половина (с {midpoint.date().isoformat()})",
                    anchor_note="середина хронологического диапазона снимка",
                )

    # 5. Russian season + optional year
    year_match = re.search(r"\b(20\d{2}|19\d{2})\b", low)
    target_year = int(year_match.group(1)) if year_match else (max_utc.year if max_utc else None)
    if target_year is not None:
        for pat, (start_m, end_m) in _RUSSIAN_SEASON_PATTERNS:
            if pat.search(low):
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
                    label=f"{raw} ({start_dt.date().isoformat()}..{end_label})",
                    anchor_note=f"сезон разрешён относительно года {target_year}",
                )

        # 6. Russian month + optional year
        for stem, month_num in _RUSSIAN_MONTHS.items():
            if re.search(rf"\b{stem}[а-яё]*\b", low):
                start_dt, end_dt = _month_bounds(target_year, month_num)
                return TemporalBounds(
                    raw_expr=raw,
                    date_from=start_dt,
                    date_to_exclusive=end_dt,
                    split_at_iso=start_dt.isoformat(),
                    label=f"{target_year}-{month_num:02d}",
                    anchor_note=f"месяц разрешён для {target_year}-{month_num:02d}",
                )

    raise ValueError(
        f"Не удалось однозначно разобрать период «{raw}». "
        "Используйте формат YYYY, YYYY-MM, YYYY-MM-DD, YYYY-MM..YYYY-MM "
        "или русские выражения («последний месяц», «за последние полгода», «три года»)."
    )
