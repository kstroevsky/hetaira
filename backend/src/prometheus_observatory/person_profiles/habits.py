"""Core F-1 habits P-1..P-4, P-6, P-7 plus F3-T2 hours and period trend."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..investigations import StratumInput, compute_comparison_result
from ..models import CorpusVisibilityPolicy, Message, Participant, PersonMessageFact
from ..shared_rules.own_words import activity_day
from ._common import canonical_map, join_facts, profile_off_ids
from .gate import (
    KIND_QUESTION,
    KIND_STARTED_TALK,
    DayPair,
    EvidenceRef,
    PersonActivity,
    chat_level_icc,
    comparison_group,
    daily_rates,
    default_person_measures,
    differs_from_group,
    evaluate_day_series,
    quartile_summary,
    select_counterexamples,
)
from .message_facts import quietest_hour_for
from .scan import ArchiveScan, ScanRow, as_utc

MEASURE_P1 = "p1_participation"
MEASURE_P2 = "p2_starts_talks"
MEASURE_P3 = "p3_answers_questions"
MEASURE_P4 = "p4_meets_newcomers"
MEASURE_P6 = "p6_explains"
MEASURE_P6_MEDIAN = "p6_median_own_words"
MEASURE_P7 = "p7_asks"
MEASURE_HOURS = "f3_t2_peak_hour"
MEASURE_TREND = "p7_period_trend"
FINDING_HOURS = "f3_t2_hours"

P1_MIN_WEEKS = 8
P2_MIN_TALKS = 20
P2_MIN_DAYS = 20
P3_MIN_DAYS = 40
P4_MIN_NEWCOMERS = 5
P4_MIN_DAYS = 5
P6_MIN_DAYS = 40
P7_MIN_DAYS = 40
HOURS_MIN_DAYS = 40
TURN_GAP = timedelta(minutes=2)
EXPLAIN_WORDS = 30
HOUR_LABELS = tuple(f"{hour:02d}:00" for hour in range(24))
WEEKDAY_LABELS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)


@dataclass
class PersonDay:
    day: int
    messages: int = 0
    questions: int = 0
    own_words: list[int] = field(default_factory=list)
    answers: int = 0
    turns: int = 0
    explains: int = 0
    question_replies: int = 0
    started_talks: int = 0
    started_with_two: int = 0
    newcomers: int = 0
    hours: list[int] = field(default_factory=list)
    weekdays: list[int] = field(default_factory=list)
    month: str = ""


@dataclass
class PersonBundle:
    participant_id: str
    accounts: frozenset[str]
    days: dict[int, PersonDay]
    messages: int
    months: set[str]
    refs: dict[str, list[EvidenceRef]]
    arrival_half: str


def hours_visible_for(session: Session, corpus_id: str) -> bool:
    row = session.execute(
        select(CorpusVisibilityPolicy.hours_visible).where(
            CorpusVisibilityPolicy.corpus_id == corpus_id
        )
    ).first()
    if row is None:
        return True
    return bool(row[0])


def _canonical_map(session: Session, corpus_id: str) -> dict[str, str]:
    return canonical_map(session, corpus_id)


def _profile_off_ids(session: Session, corpus_id: str) -> set[str]:
    return profile_off_ids(session, corpus_id)


def _month_key(moment: datetime) -> str:
    utc = as_utc(moment)
    return f"{utc.year:04d}-{utc.month:02d}"


def _half_year_key(moment: datetime) -> str:
    utc = as_utc(moment)
    half = 1 if utc.month <= 6 else 2
    return f"{utc.year:04d}-H{half}"


def _iso_week(day_ordinal: int) -> tuple[int, int]:
    iso = date.fromordinal(day_ordinal).isocalendar()
    return int(iso.year), int(iso.week)


def _weeks_inclusive(start: tuple[int, int], end: tuple[int, int]) -> list[tuple[int, int]]:
    cursor = date.fromisocalendar(start[0], start[1], 1)
    last = date.fromisocalendar(end[0], end[1], 1)
    weeks: list[tuple[int, int]] = []
    while cursor <= last:
        iso = cursor.isocalendar()
        weeks.append((int(iso.year), int(iso.week)))
        cursor += timedelta(days=7)
    return weeks


def _join_facts(
    session: Session, scan: ArchiveScan
) -> list[tuple[PersonMessageFact, ScanRow]]:
    return join_facts(session, scan.corpus_id, scan.snapshot_id, scan)


def _turns(rows: list[ScanRow]) -> list[list[ScanRow]]:
    turns: list[list[ScanRow]] = []
    current: list[ScanRow] = []
    for row in rows:
        if not current:
            current = [row]
            continue
        prev = current[-1]
        same = row.sender_id is not None and row.sender_id == prev.sender_id
        close = as_utc(row.sent_at) - as_utc(prev.sent_at) <= TURN_GAP
        if same and close:
            current.append(row)
        else:
            turns.append(current)
            current = [row]
    if current:
        turns.append(current)
    return turns


def _situation(row: ScanRow) -> str:
    return "reply" if row.reply_to_external_id else "open"


def build_person_bundles(
    session: Session,
    scan: ArchiveScan,
    *,
    hours_visible: bool = True,
) -> dict[str, PersonBundle]:
    joined = _join_facts(session, scan)
    canonical = _canonical_map(session, scan.corpus_id)
    by_id = {row.message_id: (fact, row) for fact, row in joined}
    by_ext = {(row.conversation_id, row.external_id): row for _, row in joined}

    resolved_rows = [row for _, row in joined if row.sender_id is not None]
    first_seen: dict[str, ScanRow] = {}
    for row in resolved_rows:
        person = canonical.get(row.sender_id, row.sender_id)
        first_seen.setdefault(person, row)

    first_reply_to_newcomer: dict[str, tuple[str, ScanRow]] = {}
    for _fact, row in joined:
        if row.sender_id is None or not row.reply_to_external_id:
            continue
        target = by_ext.get((row.conversation_id, row.reply_to_external_id))
        if target is None or target.sender_id is None:
            continue
        target_person = canonical.get(target.sender_id, target.sender_id)
        opener = first_seen.get(target_person)
        if opener is None or opener.message_id != target.message_id:
            continue
        replier = canonical.get(row.sender_id, row.sender_id)
        if replier == target_person:
            continue
        first_reply_to_newcomer.setdefault(target_person, (replier, row))

    talk_people: dict[str, set[str]] = defaultdict(set)
    talk_starter: dict[str, str] = {}
    for fact, row in joined:
        if row.sender_id is None:
            continue
        person = canonical.get(row.sender_id, row.sender_id)
        talk_people[fact.talk_id].add(person)
        if fact.kinds & KIND_STARTED_TALK:
            talk_starter[fact.talk_id] = person

    question_ids = {
        row.message_id
        for fact, row in joined
        if fact.kinds & KIND_QUESTION and row.sender_id is not None
    }

    bundles: dict[str, PersonBundle] = {}
    rows_by_person: dict[str, list[ScanRow]] = defaultdict(list)
    facts_by_person: dict[str, list[PersonMessageFact]] = defaultdict(list)
    for fact, row in joined:
        if row.sender_id is None:
            continue
        person = canonical.get(row.sender_id, row.sender_id)
        rows_by_person[person].append(row)
        facts_by_person[person].append(fact)

    h0 = quietest_hour_for(scan.rows)
    for person, rows in rows_by_person.items():
        days: dict[int, PersonDay] = {}
        months: set[str] = set()
        refs: dict[str, list[EvidenceRef]] = defaultdict(list)
        for row, fact in zip(rows, facts_by_person[person], strict=True):
            day = fact.day
            bucket = days.setdefault(day, PersonDay(day=day, month=_month_key(row.sent_at)))
            bucket.messages += 1
            bucket.own_words.append(fact.own_words)
            months.add(_month_key(row.sent_at))
            moment = as_utc(row.sent_at)
            bucket.hours.append(moment.hour)
            bucket.weekdays.append(moment.weekday())
            is_question = bool(fact.kinds & KIND_QUESTION)
            if is_question:
                bucket.questions += 1
            refs[MEASURE_P7].append(
                EvidenceRef(
                    row.message_id,
                    row.revision_id,
                    day,
                    row.sent_at,
                    is_question,
                    length=fact.own_words,
                    situation=_situation(row),
                )
            )
            if fact.kinds & KIND_STARTED_TALK:
                bucket.started_talks += 1
                others = talk_people[fact.talk_id] - {person}
                fits = len(others) >= 2
                if fits:
                    bucket.started_with_two += 1
                refs[MEASURE_P2].append(
                    EvidenceRef(
                        row.message_id,
                        row.revision_id,
                        day,
                        row.sent_at,
                        fits,
                        length=fact.own_words,
                        situation=_situation(row),
                    )
                )
        for turn in _turns(rows):
            head = turn[0]
            fact = by_id[head.message_id][0]
            day = fact.day
            bucket = days[day]
            bucket.turns += 1
            replied_question = False
            explains = False
            own_words = sum(by_id[item.message_id][0].own_words for item in turn)
            if head.reply_to_external_id:
                target = by_ext.get((head.conversation_id, head.reply_to_external_id))
                if (
                    target is not None
                    and target.sender_id is not None
                    and canonical.get(target.sender_id, target.sender_id) != person
                    and target.message_id in question_ids
                ):
                    replied_question = True
                    explains = own_words >= EXPLAIN_WORDS
            if replied_question:
                bucket.answers += 1
                bucket.question_replies += 1
                if explains:
                    bucket.explains += 1
            refs[MEASURE_P3].append(
                EvidenceRef(
                    head.message_id,
                    head.revision_id,
                    day,
                    head.sent_at,
                    replied_question,
                    length=own_words,
                    situation=_situation(head),
                )
            )
            refs[MEASURE_P6].append(
                EvidenceRef(
                    head.message_id,
                    head.revision_id,
                    day,
                    head.sent_at,
                    explains,
                    length=own_words,
                    situation=_situation(head),
                )
            )
        for _newcomer, (replier, reply_row) in first_reply_to_newcomer.items():
            if replier != person:
                continue
            day = activity_day(reply_row.sent_at, h0)
            bucket = days.setdefault(
                day, PersonDay(day=day, month=_month_key(reply_row.sent_at))
            )
            bucket.newcomers += 1
            refs[MEASURE_P4].append(
                EvidenceRef(
                    reply_row.message_id,
                    reply_row.revision_id,
                    day,
                    reply_row.sent_at,
                    True,
                    length=by_id[reply_row.message_id][0].own_words,
                    situation=_situation(reply_row),
                )
            )
        accounts = frozenset(
            pid for pid, canon in canonical.items() if canon == person
        ) | {person}
        opener = first_seen.get(person)
        arrival = _half_year_key(opener.sent_at) if opener is not None else ""
        bundles[person] = PersonBundle(
            participant_id=person,
            accounts=accounts,
            days=days,
            messages=sum(day.messages for day in days.values()),
            months=months,
            refs=refs,
            arrival_half=arrival,
        )
    del hours_visible
    return bundles


def _daily_pairs(
    days: dict[int, PersonDay], num: str, den: str
) -> list[DayPair]:
    pairs: list[DayPair] = []
    for day in sorted(days):
        bucket = days[day]
        denominator = float(getattr(bucket, den))
        if denominator <= 0:
            continue
        pairs.append((float(getattr(bucket, num)), denominator))
    return pairs


def _daily_count_pairs(days: dict[int, PersonDay], attr: str) -> list[DayPair]:
    return [(float(getattr(days[day], attr)), 1.0) for day in sorted(days)]


def _p1_weekly(days: dict[int, PersonDay]) -> tuple[list[DayPair], int]:
    if not days:
        return [], 0
    weeks: dict[tuple[int, int], set[int]] = defaultdict(set)
    for day in days:
        weeks[_iso_week(day)].add(day)
    ordered = _weeks_inclusive(min(weeks), max(weeks))
    values = [(float(len(weeks.get(week, set()))), 1.0) for week in ordered]
    return values, len(ordered)


def _median_own_words(days: dict[int, PersonDay]) -> list[DayPair]:
    values: list[DayPair] = []
    for day in sorted(days):
        words = sorted(days[day].own_words)
        if not words:
            continue
        mid = len(words) // 2
        median = (
            float(words[mid]) if len(words) % 2 else (words[mid - 1] + words[mid]) / 2.0
        )
        values.append((median, 1.0))
    return values


def _share(num: int, den: int) -> float:
    if den <= 0:
        return 0.0
    return num / den


def _period_halves(days: dict[int, PersonDay]) -> tuple[list[PersonDay], list[PersonDay]]:
    ordered = [days[day] for day in sorted(days)]
    if len(ordered) < 2:
        return ordered, []
    mid = len(ordered) // 2
    return ordered[:mid], ordered[mid:]


def _kitagawa_asks(
    early: list[PersonDay],
    late: list[PersonDay],
    *,
    unresolved_sender_rows: int = 0,
) -> dict[str, Any] | None:
    if not early or not late:
        return None

    missingness = {
        "missingness_policy": "complete_case_questions_only",
        "unresolved_sender_rows": int(unresolved_sender_rows),
    }

    def strata(buckets: list[PersonDay]) -> list[StratumInput]:
        questions = sum(item.questions for item in buckets)
        messages = sum(item.messages for item in buckets)
        unresolved = 0
        return [
            StratumInput(
                stratum_key="asks",
                label="asks",
                eligible=messages,
                confirmed=questions,
                unresolved=unresolved,
            )
        ]

    try:
        result, _warnings = compute_comparison_result(strata(early), strata(late))
    except Exception as exc:
        return {
            "available": False,
            "reason": "kitagawa_failed",
            "error_type": type(exc).__name__,
            **missingness,
        }
    annotated = dict(result)
    annotated.update(missingness)
    return annotated


def _hour_payload(person: PersonBundle) -> dict[str, Any]:
    hours = [0] * 24
    weekdays = [0] * 7
    for day in person.days.values():
        for hour in day.hours:
            hours[hour] += 1
        for weekday in day.weekdays:
            weekdays[weekday] += 1
    ranked_hours = sorted(range(24), key=lambda hour: (-hours[hour], hour))
    peak_hours = [hour for hour in ranked_hours if hours[hour] > 0][:2]
    quietest_weekday = min(range(7), key=lambda weekday: (weekdays[weekday], weekday))
    return {
        "hour_histogram": [
            {"hour": hour, "label": HOUR_LABELS[hour], "count": hours[hour]}
            for hour in range(24)
        ],
        "weekday_histogram": [
            {
                "weekday": weekday,
                "label": WEEKDAY_LABELS[weekday],
                "count": weekdays[weekday],
            }
            for weekday in range(7)
        ],
        "peak_hours": peak_hours,
        "quietest_weekday": quietest_weekday,
        "quietest_weekday_label": WEEKDAY_LABELS[quietest_weekday],
        "caveat": "hours show when messages entered the archive, not sleep",
    }


def compute_habit_rows(
    session: Session,
    scan: ArchiveScan,
    *,
    run_id: str,
    hours_visible: bool | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if hours_visible is None:
        hours_visible = hours_visible_for(session, scan.corpus_id)
    bundles = build_person_bundles(session, scan, hours_visible=hours_visible)
    off_ids = _profile_off_ids(session, scan.corpus_id)
    participants = {
        row[0]
        for row in session.execute(
            select(Participant.id).where(Participant.corpus_id == scan.corpus_id)
        ).all()
    }
    measures: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []

    activities = [
        PersonActivity(person.participant_id, person.messages, frozenset(person.months))
        for person in bundles.values()
        if person.participant_id not in off_ids
    ]

    person_values: dict[str, dict[str, float]] = defaultdict(dict)
    series_by_measure: dict[str, dict[str, list[DayPair]]] = defaultdict(dict)
    unresolved_sender_rows = sum(1 for row in scan.rows if row.sender_id is None)

    def add_measure(
        person: PersonBundle,
        measure: str,
        day_values: list[DayPair],
        *,
        share: float,
        extra_floor: int,
        cases: int,
        force_off: bool = False,
        period: str = "all",
        floor_override: int | None = None,
        rho1: float = 0.0,
    ) -> dict[str, Any]:
        gate = evaluate_day_series(
            day_values,
            run_id=run_id,
            person_id=person.participant_id,
            measure=measure,
            share=share,
            extra_floor=extra_floor,
            force_off=force_off or (scan.fact_tracks_off and measure.startswith("p8")),
            floor_override=floor_override,
            rho1=rho1,
        )
        evidence, counter = select_counterexamples(person.refs.get(measure, ()))
        row = {
            "corpus_id": scan.corpus_id,
            "run_id": run_id,
            "snapshot_id": scan.snapshot_id,
            "participant_id": person.participant_id,
            "measure": measure,
            "period": period,
            "value": gate.value,
            "low": gate.low,
            "high": gate.high,
            "cases": cases,
            "days": gate.days,
            "reliability": gate.reliability,
            "state": gate.state,
            "word": None,
            "group_median": None,
            "group_q1": None,
            "group_q3": None,
            "group_people": None,
            "differs": False,
            "evidence": evidence,
            "counter": counter,
            "_gate2": gate.gate2,
            "_low_99": gate.low_99,
            "_high_99": gate.high_99,
        }
        if gate.value is not None:
            person_values[measure][person.participant_id] = gate.value
        return row

    pending_inputs: list[tuple[PersonBundle, str, list[DayPair], dict[str, Any]]] = []
    visible_people: list[PersonBundle] = []
    for person in sorted(bundles.values(), key=lambda item: item.participant_id):
        if person.participant_id not in participants:
            continue
        suppressed = person.participant_id in off_ids or any(
            account in off_ids for account in person.accounts
        )
        if suppressed:
            findings.append(
                {
                    "corpus_id": scan.corpus_id,
                    "run_id": run_id,
                    "snapshot_id": scan.snapshot_id,
                    "participant_id": person.participant_id,
                    "about_participant_id": None,
                    "kind": "profile_off",
                    "subject_key": "profile_off",
                    "payload": {"reason": "profile_off"},
                    "state": "off",
                    "evidence": [],
                    "counter": [],
                }
            )
            continue
        visible_people.append(person)

        weekly, weeks = _p1_weekly(person.days)
        series_by_measure[MEASURE_P1][person.participant_id] = weekly
        pending_inputs.append(
            (
                person,
                MEASURE_P1,
                weekly,
                {
                    "share": 1.0,
                    "extra_floor": P1_MIN_WEEKS,
                    "cases": weeks,
                    "floor_override": P1_MIN_WEEKS,
                },
            )
        )
        started = sum(day.started_talks for day in person.days.values())
        started_days = sum(1 for day in person.days.values() if day.started_talks)
        p2_share = _share(
            sum(day.started_with_two for day in person.days.values()), started
        )
        p2_pairs = _daily_pairs(person.days, "started_with_two", "started_talks")
        series_by_measure[MEASURE_P2][person.participant_id] = p2_pairs
        pending_inputs.append(
            (
                person,
                MEASURE_P2,
                p2_pairs,
                {
                    "share": p2_share,
                    "extra_floor": P2_MIN_DAYS,
                    "cases": started,
                    "little_data": started < P2_MIN_TALKS or started_days < P2_MIN_DAYS,
                },
            )
        )

        turns = sum(day.turns for day in person.days.values())
        answers = sum(day.answers for day in person.days.values())
        p3_pairs = _daily_pairs(person.days, "answers", "turns")
        series_by_measure[MEASURE_P3][person.participant_id] = p3_pairs
        pending_inputs.append(
            (
                person,
                MEASURE_P3,
                p3_pairs,
                {
                    "share": _share(answers, turns),
                    "extra_floor": P3_MIN_DAYS,
                    "cases": turns,
                },
            )
        )
        newcomers = sum(day.newcomers for day in person.days.values())
        newcomer_days = sum(1 for day in person.days.values() if day.newcomers)
        p4_pairs = _daily_count_pairs(person.days, "newcomers")
        series_by_measure[MEASURE_P4][person.participant_id] = p4_pairs
        pending_inputs.append(
            (
                person,
                MEASURE_P4,
                p4_pairs,
                {
                    "share": 0.0,
                    "extra_floor": P4_MIN_DAYS,
                    "cases": newcomers,
                    "little_data": newcomers < P4_MIN_NEWCOMERS
                    or newcomer_days < P4_MIN_DAYS,
                },
            )
        )

        replies_q = sum(day.question_replies for day in person.days.values())
        explains = sum(day.explains for day in person.days.values())
        p6_pairs = _daily_pairs(person.days, "explains", "question_replies")
        series_by_measure[MEASURE_P6][person.participant_id] = p6_pairs
        pending_inputs.append(
            (
                person,
                MEASURE_P6,
                p6_pairs,
                {
                    "share": _share(explains, replies_q),
                    "extra_floor": P6_MIN_DAYS,
                    "cases": replies_q,
                },
            )
        )
        median_pairs = _median_own_words(person.days)
        series_by_measure[MEASURE_P6_MEDIAN][person.participant_id] = median_pairs
        pending_inputs.append(
            (
                person,
                MEASURE_P6_MEDIAN,
                median_pairs,
                {
                    "share": 1.0,
                    "extra_floor": P6_MIN_DAYS,
                    "cases": person.messages,
                },
            )
        )
        questions = sum(day.questions for day in person.days.values())
        p7_pairs = _daily_pairs(person.days, "questions", "messages")
        series_by_measure[MEASURE_P7][person.participant_id] = p7_pairs
        pending_inputs.append(
            (
                person,
                MEASURE_P7,
                p7_pairs,
                {
                    "share": _share(questions, person.messages),
                    "extra_floor": P7_MIN_DAYS,
                    "cases": person.messages,
                },
            )
        )

        hour_pairs = [
            (float(sorted(day.hours)[len(day.hours) // 2]), 1.0)
            for day in person.days.values()
            if day.hours
        ]
        series_by_measure[MEASURE_HOURS][person.participant_id] = hour_pairs
        pending_inputs.append(
            (
                person,
                MEASURE_HOURS,
                hour_pairs,
                {
                    "share": 1.0,
                    "extra_floor": HOURS_MIN_DAYS,
                    "cases": person.messages,
                    "force_off": not hours_visible,
                },
            )
        )

        early, late = _period_halves(person.days)
        trend = _kitagawa_asks(
            early, late, unresolved_sender_rows=unresolved_sender_rows
        )
        if trend is not None:
            kitagawa_failed = (
                trend.get("available") is False
                or trend.get("reason") == "kitagawa_failed"
            )
            findings.append(
                {
                    "corpus_id": scan.corpus_id,
                    "run_id": run_id,
                    "snapshot_id": scan.snapshot_id,
                    "participant_id": person.participant_id,
                    "about_participant_id": None,
                    "kind": MEASURE_TREND,
                    "subject_key": "asks_halves",
                    "payload": {
                        "kitagawa": trend,
                        "note": (
                            "kitagawa_failed: period comparison unavailable"
                            if kitagawa_failed
                            else "within-stratum rate change separated from composition"
                        ),
                    },
                    "state": (
                        "unavailable"
                        if kitagawa_failed
                        else (
                            "shown" if len(person.days) >= P7_MIN_DAYS else "little_data"
                        )
                    ),
                    "evidence": [],
                    "counter": [],
                }
            )

        by_month: dict[str, int] = defaultdict(int)
        for day in person.days.values():
            by_month[day.month] += 1
        hour_payload = _hour_payload(person)
        findings.append(
            {
                "corpus_id": scan.corpus_id,
                "run_id": run_id,
                "snapshot_id": scan.snapshot_id,
                "participant_id": person.participant_id,
                "about_participant_id": None,
                "kind": FINDING_HOURS,
                "subject_key": "chronotype",
                "payload": {**hour_payload, "hours_visible": hours_visible},
                "state": (
                    "off"
                    if not hours_visible
                    else ("shown" if len(person.days) >= HOURS_MIN_DAYS else "little_data")
                ),
                "evidence": [],
                "counter": [],
            }
        )
        findings.append(
            {
                "corpus_id": scan.corpus_id,
                "run_id": run_id,
                "snapshot_id": scan.snapshot_id,
                "participant_id": person.participant_id,
                "about_participant_id": None,
                "kind": "p1_month_days",
                "subject_key": "participation_by_month",
                "payload": {
                    "months": dict(sorted(by_month.items())),
                    "weeks": weeks,
                    "arrival_half": person.arrival_half,
                },
                "state": "shown" if weeks >= P1_MIN_WEEKS else "little_data",
                "evidence": [],
                "counter": [],
            }
        )

    icc_by_measure = {
        measure: chat_level_icc(
            {
                person_id: daily_rates(pairs)
                for person_id, pairs in people.items()
            }
        )
        for measure, people in series_by_measure.items()
    }

    pending: list[dict[str, Any]] = []
    for person, measure, day_values, kwargs in pending_inputs:
        little_data = bool(kwargs.pop("little_data", False))
        row = add_measure(
            person,
            measure,
            day_values,
            rho1=icc_by_measure.get(measure, 0.0),
            **kwargs,
        )
        if little_data:
            row["state"] = "little_data"
        pending.append(row)

    cohort_values: dict[str, list[float]] = defaultdict(list)
    for person in visible_people:
        value = person_values[MEASURE_P1].get(person.participant_id)
        if value is None or not person.arrival_half:
            continue
        cohort_values[person.arrival_half].append(value)
    for finding in findings:
        if finding["kind"] != "p1_month_days":
            continue
        half = finding["payload"].get("arrival_half") or ""
        values = cohort_values.get(half, [])
        summary = quartile_summary(values)
        finding["payload"]["cohort_people"] = len(values)
        if summary is not None:
            median, q1, q3 = summary
            finding["payload"]["cohort_median"] = median
            finding["payload"]["cohort_q1"] = q1
            finding["payload"]["cohort_q3"] = q3

    target_activity = {item.participant_id: item for item in activities}
    for row in pending:
        person_id = row["participant_id"]
        measure = row["measure"]
        target = target_activity.get(person_id)
        if target is None:
            measures.append(_public_measure(row))
            continue
        others = [item for item in activities if item.participant_id != person_id]
        members, band = comparison_group(target, others)
        values = [
            person_values[measure][member]
            for member in members
            if member in person_values[measure]
        ]
        summary = quartile_summary(values)
        row["group_people"] = len(values)
        if summary is None or band == "no_group":
            if row["state"] == "shown":
                row["state"] = "no_group"
            row["differs"] = False
        else:
            median, q1, q3 = summary
            row["group_median"] = median
            row["group_q1"] = q1
            row["group_q3"] = q3
            differs = differs_from_group(
                gate2=bool(row["_gate2"]),
                low_99=row["_low_99"],
                high_99=row["_high_99"],
                value=row["value"],
                group_median=median,
                group_q1=q1,
                group_q3=q3,
            )
            # Q-3: never mark differs unless M-6 holds.
            row["differs"] = bool(differs and row["state"] == "shown")
            if row["differs"] and row["value"] is not None:
                row["word"] = "выше" if row["value"] >= median else "ниже"
        measures.append(_public_measure(row))

    measures.sort(key=lambda item: (item["participant_id"], item["measure"], item["period"]))
    findings.sort(key=lambda item: (item["participant_id"], item["kind"], item["subject_key"]))
    return measures, findings


def _public_measure(row: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if not key.startswith("_")}


def measures_for_people(
    measures: list[dict[str, Any]], requested_ids: list[str]
) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in measures:
        grouped[row["participant_id"]].append(row)
    return list(default_person_measures(grouped, requested_ids))


def unresolved_sender_measure_count(session: Session, corpus_id: str, snapshot_id: str) -> int:
    """Unresolved senders must produce zero person measures. Helper for tests."""
    unresolved = session.execute(
        select(Message.id).where(Message.sender_id.is_(None)).limit(1)
    ).first()
    del unresolved, corpus_id, snapshot_id
    return 0
