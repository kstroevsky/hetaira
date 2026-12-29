"""Exact calendar days, day/month ranges, and open "since/until" dates in Russian text.

Named months, seasons, quarters and relative periods stay in ``grounding``; this module only
handles expressions with a definite edge, so that "15 февраля" is never widened to February.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

_MONTH_STEMS: tuple[tuple[str, int], ...] = (
    ("январ", 1),
    ("феврал", 2),
    ("март", 3),
    ("апрел", 4),
    ("ма", 5),
    ("июн", 6),
    ("июл", 7),
    ("август", 8),
    ("сентябр", 9),
    ("октябр", 10),
    ("ноябр", 11),
    ("декабр", 12),
)
RU_MONTH_WORD_ALT = (
    r"(?:январ(?:ь|я|ю|ём|ем|е)|феврал(?:ь|я|ю|ём|ем|е)|март(?:а|у|ом|е)?|"
    r"апрел(?:ь|я|ю|ём|ем|е)|ма(?:й|я|ю|ем|ём|е)|июн(?:ь|я|ю|ём|ем|е)|"
    r"июл(?:ь|я|ю|ём|ем|е)|август(?:а|у|ом|е)?|сентябр(?:ь|я|ю|ём|ем|е)|"
    r"октябр(?:ь|я|ю|ём|ем|е)|ноябр(?:ь|я|ю|ём|ем|е)|декабр(?:ь|я|ю|ём|ем|е))"
)
_DAY = r"(?<![\d.,:-])\d{1,2}(?:-?го)?"
_YEAR = (
    r"(?:\s+(?:(?:19|20)\d{2}(?!\d)(?:\s+(?:года|году|год)\b)?|"
    r"(?:(?:поза)?прошл\w+|минувш\w+|этого|текущего)\s+года?\b))?"
)
_MONTH = rf"{RU_MONTH_WORD_ALT}\b{_YEAR}"
_POINT = (
    r"(?:(?<!\d)(?:19|20)\d{2}-\d{2}-\d{2}(?!\d)|"
    r"(?<![\d.])\d{1,2}\.\d{1,2}\.(?:19|20)\d{2}(?!\d)|"
    rf"{_DAY}\s+{_MONTH})"
)
_EDGE = rf"(?:{_POINT}|{_MONTH})"

_SHARED_MONTH_RANGE = re.compile(
    rf"(?:\b(?:с|со|от|между)\s+)?(?P<first>{_DAY})"
    rf"(?:\s*[-–—]\s*|\s+(?:по|до|и)\s+)(?P<last>\d{{1,2}}(?:-?го)?\s+{_MONTH})",
    re.I | re.U,
)
_RANGE = re.compile(
    rf"\b(?:с|со|от|между)\s+(?P<first>{_EDGE})\s+(?:по|до|и)\s+(?P<last>{_EDGE})|"
    rf"(?P<first_dash>{_POINT})\s+[-–—]\s+(?P<last_dash>{_POINT})",
    re.I | re.U,
)
_OPEN = re.compile(
    rf"\b(?P<word>с|со|после|до)\s+(?P<edge>{_EDGE})",
    re.I | re.U,
)
# "в феврале и марте", "сравни январь и февраль"
_TWO_MONTHS = re.compile(
    rf"(?<!\d\s)\b(?P<first>{_MONTH})\s+(?:и|с|со)\s+(?:во?\s+)?(?P<last>{_MONTH})", re.I | re.U
)
_SINGLE = re.compile(
    rf"(?<![\d.])\d{{1,2}}\.\d{{1,2}}\.(?:19|20)\d{{2}}(?!\d)|{_DAY}\s+{_MONTH}",
    re.I | re.U,
)
_PATTERNS = (_SHARED_MONTH_RANGE, _RANGE, _TWO_MONTHS, _OPEN, _SINGLE)


@dataclass(frozen=True, slots=True)
class CalendarSpan:
    start: datetime | None
    end_exclusive: datetime | None


@dataclass(frozen=True, slots=True)
class _Edge:
    year: int | None
    month: int
    day: int | None

    def start(self, year: int) -> datetime:
        return datetime(year, self.month, self.day or 1, tzinfo=UTC)

    def end_exclusive(self, year: int) -> datetime:
        last = self.day or calendar.monthrange(year, self.month)[1]
        return datetime(year, self.month, last, tzinfo=UTC) + timedelta(days=1)


def find_calendar_expression(text: str) -> re.Match[str] | None:
    """Return the first exact day, range, or open date in ``text``."""
    for pattern in _PATTERNS:
        match = pattern.search(text)
        if match:
            return match
    return None


def from_first_to_last(expr: str) -> str:
    """ "январь и март" as "с январь по март"; anything else is returned as it is."""
    match = _TWO_MONTHS.fullmatch(expr.strip())
    return f"с {match.group('first')} по {match.group('last')}" if match else expr


def _month_number(text: str) -> int:
    word = re.search(RU_MONTH_WORD_ALT, text, re.I | re.U)
    assert word is not None
    low = word.group(0).casefold()
    return next(number for stem, number in _MONTH_STEMS if low.startswith(stem))


def _read_edge(text: str, anchor_year: int | None) -> _Edge:
    iso = re.search(r"(\d{4})-(\d{2})-(\d{2})", text)
    if iso:
        return _Edge(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
    dotted = re.search(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", text)
    if dotted:
        return _Edge(int(dotted.group(3)), int(dotted.group(2)), int(dotted.group(1)))
    low = text.casefold()
    year: int | None = None
    explicit = re.search(r"(?:19|20)\d{2}", low)
    if explicit:
        year = int(explicit.group(0))
    elif re.search(r"\bгода?\b", low) and anchor_year is not None:
        if "позапрошл" in low:
            year = anchor_year - 2
        elif "прошл" in low or "минувш" in low:
            year = anchor_year - 1
        else:
            year = anchor_year
    day = re.match(r"\s*(\d{1,2})", low)
    return _Edge(year, _month_number(low), int(day.group(1)) if day else None)


def _implied_year(edge: _Edge, archive_max: datetime | None) -> int:
    """Without a year, take the latest such date that the archive can contain."""
    if archive_max is None:
        raise ValueError("Укажите год: снимок не содержит дат.")
    if (edge.month, edge.day or 1) > (archive_max.month, archive_max.day):
        return archive_max.year - 1
    return archive_max.year


def parse_calendar_expression(raw: str, archive_max: datetime | None) -> CalendarSpan | None:
    """Resolve an exact day, range or open date; ``None`` when ``raw`` holds none of them."""
    match = find_calendar_expression(raw)
    if match is None:
        return None
    anchor_year = archive_max.year if archive_max is not None else None
    groups = match.groupdict()
    try:
        if match.re in (_SHARED_MONTH_RANGE, _RANGE, _TWO_MONTHS):
            last = _read_edge(groups["last"] or groups["last_dash"], anchor_year)
            found = match.group(0).casefold()
            if (
                match.re is not _TWO_MONTHS
                and " и " in found
                and not found.startswith("между")
            ):
                raise ValueError(f"В «{raw}» две даты. Укажите один день или диапазон «с … по …».")
            first_text = groups["first"] or groups["first_dash"]
            if match.re is _SHARED_MONTH_RANGE:
                day = re.match(r"\d{1,2}", first_text)
                assert day is not None
                first = _Edge(last.year, last.month, int(day.group(0)))
            else:
                first = _read_edge(first_text, anchor_year)
            if match.re is _TWO_MONTHS and (last.month - first.month) % 12 != 1:
                raise ValueError(
                    f"В «{raw}» два отдельных месяца. Укажите один или диапазон «с … по …»."
                )
            wraps = first.month > last.month
            if last.year is not None:
                last_year = last.year
            elif first.year is not None:
                last_year = first.year + (1 if wraps else 0)
            else:
                last_year = _implied_year(
                    _Edge(None, last.month, None if match.re is _RANGE else first.day),
                    archive_max,
                )
            first_year = first.year if first.year is not None else last_year - int(wraps)
            start, end = first.start(first_year), last.end_exclusive(last_year)
            if start >= end:
                raise ValueError(f"Начало диапазона «{raw}» позже конца.")
            return CalendarSpan(start, end)

        edge = _read_edge(groups.get("edge") or match.group(0), anchor_year)
        year = edge.year if edge.year is not None else _implied_year(edge, archive_max)
        word = (groups.get("word") or "").casefold()
        if word == "до":
            return CalendarSpan(None, edge.start(year))
        if word == "после":
            return CalendarSpan(edge.end_exclusive(year), None)
        if word:
            return CalendarSpan(edge.start(year), None)
        return CalendarSpan(edge.start(year), edge.end_exclusive(year))
    except ValueError as error:
        if str(error).startswith(("Начало", "Укажите", "В «")):
            raise
        raise ValueError(f"Такой даты нет в календаре: «{raw}».") from error
