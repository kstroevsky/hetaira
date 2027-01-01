"""FORM-11/12/12b period comparison: Kitagawa, Manski, placebo, month shuffle."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..investigations import StratumInput, compute_comparison_result
from ..mcp_observatory.topics import load_topic_index, summarise_topics
from ..models import (
    Annotation,
    AnnotationSet,
    AnnotationUnit,
    Conversation,
    CorpusSnapshot,
    GoldJudgmentAnnotation,
    GoldTaskJudgment,
    Message,
    MessageRevision,
    Participant,
    SnapshotMessageRevision,
)
from ..models_tone import SnapshotToneFact
from ..snapshot_facts import _as_utc
from .cues import CUE_BITS, has_cue

PLACEBO_MIN = 40
MAIN_WINDOW_DAYS = 28
RULER_WINDOWS = (14, 28, 56)
RULER_UNITS = ("messages", "talks", "people")
TONE_LINE_FLOOR = 300
TONE_LINE_SHORT = "О тоне этих периодов сказать нельзя: мало прочитанных сообщений"
CENSUS_PROTOCOL = "single_reader_census_v1"


def _rows(session: Session, corpus_id: str, snapshot_id: str) -> list[dict[str, Any]]:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        return []
    statement = (
        select(
            Message.id,
            Message.sender_id,
            Message.sent_at,
            Message.conversation_id,
            SnapshotToneFact.talk_id,
            SnapshotToneFact.activity_day,
            SnapshotToneFact.cues,
        )
        .select_from(SnapshotMessageRevision)
        .join(Message, Message.id == SnapshotMessageRevision.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
        .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageRevision.snapshot_id)
        .join(
            SnapshotToneFact,
            (SnapshotToneFact.message_id == Message.id)
            & (SnapshotToneFact.snapshot_id == snapshot_id)
            & (SnapshotToneFact.corpus_id == corpus_id),
        )
        .where(
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            CorpusSnapshot.corpus_id == corpus_id,
            Conversation.corpus_id == corpus_id,
            MessageRevision.message_id == Message.id,
        )
        .order_by(Message.sent_at, Message.id)
    )
    rows: list[dict[str, Any]] = []
    for (
        message_id,
        sender_id,
        sent_at,
        conversation_id,
        talk_id,
        activity_day,
        cues,
    ) in session.execute(statement):
        moment = _as_utc(sent_at)
        rows.append(
            {
                "message_id": message_id,
                "sender_id": sender_id,
                "sent_at": moment,
                "conversation_id": conversation_id,
                "talk_id": talk_id,
                "activity_day": int(activity_day),
                "cues": int(cues or 0),
                "month": moment.strftime("%Y-%m"),
            }
        )
    return rows


def _in_period(row: dict[str, Any], start: datetime, end: datetime) -> bool:
    moment = row["sent_at"]
    return start <= moment < end


def cue_person_strata(
    rows: list[dict[str, Any]],
    cue_name: str,
    start: datetime,
    end: datetime,
) -> list[StratumInput]:
    """FORM-12 cue mapping: unresolved is 0; ``sender_id IS NULL`` is dropped."""
    buckets: dict[str, dict[str, int]] = defaultdict(lambda: {"eligible": 0, "confirmed": 0})
    for row in rows:
        if not _in_period(row, start, end):
            continue
        sender = row["sender_id"]
        if sender is None:
            continue
        buckets[sender]["eligible"] += 1
        if has_cue(row["cues"], cue_name):
            buckets[sender]["confirmed"] += 1
    return [
        StratumInput(
            stratum_key=sender,
            label=sender,
            eligible=counts["eligible"],
            confirmed=counts["confirmed"],
            unresolved=0,
        )
        for sender, counts in sorted(buckets.items())
    ]


def compare_cue_periods(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    cue_name: str,
    before_start: datetime,
    before_end: datetime,
    after_start: datetime,
    after_end: datetime,
    stratum: str = "person",
) -> dict[str, Any]:
    if cue_name not in CUE_BITS:
        raise ValueError("unknown cue")
    rows = _rows(session, corpus_id, snapshot_id)
    if stratum == "topic":
        _assign_topic_keys(session, corpus_id, snapshot_id, rows)
        before = _topic_strata(rows, cue_name, _as_utc(before_start), _as_utc(before_end))
        after = _topic_strata(rows, cue_name, _as_utc(after_start), _as_utc(after_end))
    else:
        before = cue_person_strata(rows, cue_name, _as_utc(before_start), _as_utc(before_end))
        after = cue_person_strata(rows, cue_name, _as_utc(after_start), _as_utc(after_end))
    if not before or not after:
        return {
            "status": "unavailable",
            "reason": "empty_period",
            "cue": cue_name,
            "form": "FORM-12",
        }
    shared = {item.stratum_key for item in before} & {item.stratum_key for item in after}
    if not shared:
        return {
            "status": "unavailable",
            "reason": "no_shared_people" if stratum == "person" else "no_common_support",
            "cue": cue_name,
            "form": "FORM-12",
        }
    result, limitations = compute_comparison_result(before, after)
    unresolved_sender_messages = sum(
        1
        for row in rows
        if row["sender_id"] is None
        and (
            _in_period(row, _as_utc(before_start), _as_utc(before_end))
            or _in_period(row, _as_utc(after_start), _as_utc(after_end))
        )
    )
    topic_branch = stratum == "topic"
    return {
        "status": result.get("status", "available"),
        "cue": cue_name,
        "form": "FORM-12",
        "stratum": stratum,
        "unresolved_for_cues": 0,
        "null_senders_dropped": not topic_branch,
        "unresolved_sender_messages": unresolved_sender_messages,
        "comparison": result,
        "limitations": limitations,
        "kitagawa": result.get("kitagawa_decomposition"),
        "manski": result.get("missingness_bounds"),
    }


def _assign_topic_keys(
    session: Session, corpus_id: str, snapshot_id: str, rows: list[dict[str, Any]]
) -> None:
    """FORM-12 topic partition from TopicIndex; conversation fallback only if none exist."""
    names = [
        str(name)
        for name in session.scalars(
            select(Participant.display_name).where(Participant.corpus_id == corpus_id)
        )
    ]
    index = load_topic_index(session, corpus_id, snapshot_id, names=names)
    topics = summarise_topics(index, [row["message_id"] for row in rows])
    assigned: dict[str, str] = {}
    for topic in topics:
        for message_id in topic.message_ids:
            assigned.setdefault(message_id, topic.word)
    if assigned:
        for row in rows:
            row["topic_key"] = assigned.get(row["message_id"], "без темы")
            row["topic_source"] = "topic_index"
        return
    for row in rows:
        row["topic_key"] = f"conversation:{row['conversation_id']}"
        row["topic_source"] = "conversation_fallback"


def _topic_strata(
    rows: list[dict[str, Any]], cue_name: str, start: datetime, end: datetime
) -> list[StratumInput]:
    buckets: dict[str, dict[str, int]] = defaultdict(lambda: {"eligible": 0, "confirmed": 0})
    for row in rows:
        if not _in_period(row, start, end):
            continue
        key = str(row.get("topic_key") or f"conversation:{row['conversation_id']}")
        buckets[key]["eligible"] += 1
        if has_cue(row["cues"], cue_name):
            buckets[key]["confirmed"] += 1
    return [
        StratumInput(
            stratum_key=key,
            label=key,
            eligible=counts["eligible"],
            confirmed=counts["confirmed"],
            unresolved=0,
        )
        for key, counts in sorted(buckets.items())
    ]


def _census_reading_rows(
    session: Session, corpus_id: str, snapshot_id: str
) -> list[dict[str, Any]]:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        return []
    statement = (
        select(
            GoldTaskJudgment.id,
            GoldTaskJudgment.status,
            GoldTaskJudgment.task,
            Message.sent_at,
            AnnotationSet.sampling_spec,
        )
        .select_from(GoldTaskJudgment)
        .join(AnnotationSet, AnnotationSet.id == GoldTaskJudgment.annotation_set_id)
        .join(AnnotationUnit, AnnotationUnit.id == GoldTaskJudgment.unit_id)
        .join(Message, Message.id == AnnotationUnit.object_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            AnnotationSet.corpus_id == corpus_id,
            AnnotationSet.snapshot_id == snapshot_id,
            Conversation.corpus_id == corpus_id,
            GoldTaskJudgment.slot == "FINAL",
            GoldTaskJudgment.status != "NOT_ANNOTATED",
        )
    )
    rows: list[dict[str, Any]] = []
    for judgment_id, status, task, sent_at, sampling_spec in session.execute(statement):
        protocol = str((sampling_spec or {}).get("judgment_protocol") or "")
        if protocol != CENSUS_PROTOCOL:
            continue
        rows.append(
            {
                "judgment_id": judgment_id,
                "status": status,
                "task": task,
                "sent_at": _as_utc(sent_at),
            }
        )
    return rows


def _tone_line_for_event(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    event: datetime,
) -> dict[str, Any]:
    window = timedelta(days=MAIN_WINDOW_DAYS)
    before_start = event - window
    after_end = event + window
    readings = _census_reading_rows(session, corpus_id, snapshot_id)
    before_n = sum(1 for row in readings if before_start <= row["sent_at"] < event)
    after_n = sum(1 for row in readings if event <= row["sent_at"] < after_end)
    if before_n < TONE_LINE_FLOOR or after_n < TONE_LINE_FLOOR:
        return {
            "shown": False,
            "before_readings": before_n,
            "after_readings": after_n,
            "floor": TONE_LINE_FLOOR,
            "text": TONE_LINE_SHORT,
        }
    return {
        "shown": True,
        "before_readings": before_n,
        "after_readings": after_n,
        "floor": TONE_LINE_FLOOR,
        "text": "разница прочитанной метки с диапазоном",
    }


def label_manski_period_bounds(
    *,
    later_marked: int,
    later_unresolved: int,
    later_eligible: int,
    earlier_marked: int,
    earlier_unresolved: int,
    earlier_eligible: int,
) -> dict[str, Any]:
    """FORM-12b conservative interval ``[L_later − U_earlier, U_later − L_earlier]``."""
    if later_eligible <= 0 or earlier_eligible <= 0:
        return {
            "status": "unavailable",
            "reason": "zero_eligible_denominator",
            "form": "FORM-12b",
        }
    l_later = later_marked / later_eligible
    u_later = (later_marked + later_unresolved) / later_eligible
    l_earlier = earlier_marked / earlier_eligible
    u_earlier = (earlier_marked + earlier_unresolved) / earlier_eligible
    lower = l_later - u_earlier
    upper = u_later - l_earlier
    contains_zero = lower <= 0 <= upper
    return {
        "status": "available",
        "form": "FORM-12b",
        "later_lower": l_later,
        "later_upper": u_later,
        "earlier_lower": l_earlier,
        "earlier_upper": u_earlier,
        "diff_lower": lower,
        "diff_upper": upper,
        "contains_zero": contains_zero,
        "screen": "не видно с учётом пропусков" if contains_zero else None,
        "imputed_missing_as_zero": False,
        "silence_is_consensus": False,
    }


def compare_label_periods(
    *,
    before_strata: list[StratumInput],
    after_strata: list[StratumInput],
    later_marked: int,
    later_unresolved: int,
    later_eligible: int,
    earlier_marked: int,
    earlier_unresolved: int,
    earlier_eligible: int,
) -> dict[str, Any]:
    """FORM-12b: Kitagawa on the resolved subset plus Manski period bounds."""
    if not before_strata or not after_strata:
        return {"status": "unavailable", "reason": "empty_period", "form": "FORM-12b"}
    shared = {item.stratum_key for item in before_strata} & {
        item.stratum_key for item in after_strata
    }
    if not shared:
        return {"status": "unavailable", "reason": "no_shared_people", "form": "FORM-12b"}
    result, limitations = compute_comparison_result(before_strata, after_strata)
    bounds = label_manski_period_bounds(
        later_marked=later_marked,
        later_unresolved=later_unresolved,
        later_eligible=later_eligible,
        earlier_marked=earlier_marked,
        earlier_unresolved=earlier_unresolved,
        earlier_eligible=earlier_eligible,
    )
    return {
        "status": "available",
        "form": "FORM-12b",
        "kitagawa": result.get("kitagawa_decomposition"),
        "comparison": result,
        "manski_period": bounds,
        "limitations": limitations,
        "form_after_class_is_not_tone_share": True,
    }


def _share(rows: list[dict[str, Any]], cue_name: str, unit: str) -> float | None:
    if not rows:
        return None
    if unit == "talks":
        talks: dict[str, bool] = {}
        for row in rows:
            talks[row["talk_id"]] = talks.get(row["talk_id"], False) or has_cue(
                row["cues"], cue_name
            )
        if not talks:
            return None
        return sum(1 for hit in talks.values() if hit) / len(talks)
    if unit == "people":
        people: dict[str, bool] = {}
        for row in rows:
            sender = row["sender_id"]
            if sender is None:
                continue
            people[sender] = people.get(sender, False) or has_cue(row["cues"], cue_name)
        if not people:
            return None
        return sum(1 for hit in people.values() if hit) / len(people)
    return sum(1 for row in rows if has_cue(row["cues"], cue_name)) / len(rows)


def _window_rows(
    rows: list[dict[str, Any]], start: datetime, end: datetime
) -> list[dict[str, Any]]:
    return [row for row in rows if start <= row["sent_at"] < end]


def _g_at(
    rows: list[dict[str, Any]],
    cue_name: str,
    day: datetime,
    window_days: int,
    unit: str,
) -> float | None:
    after = _share(
        _window_rows(rows, day, day + timedelta(days=window_days)),
        cue_name,
        unit,
    )
    before = _share(
        _window_rows(rows, day - timedelta(days=window_days), day),
        cue_name,
        unit,
    )
    if after is None or before is None:
        return None
    return after - before


def placebo_cue_change(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    cue_name: str,
    event_at: datetime,
) -> dict[str, Any]:
    """FORM-11 placebo dates. Cues only; the answer always names the cue."""
    if cue_name not in CUE_BITS:
        raise ValueError("unknown cue")
    rows = _rows(session, corpus_id, snapshot_id)
    event = _as_utc(event_at)
    if not rows:
        return {
            "status": "unavailable",
            "reason": "empty_snapshot",
            "cue": cue_name,
            "form": "FORM-11",
        }
    first = rows[0]["sent_at"]
    last = rows[-1]["sent_at"]
    rulers: list[dict[str, Any]] = []
    for window in RULER_WINDOWS:
        for unit in RULER_UNITS:
            observed = _g_at(rows, cue_name, event, window, unit)
            placebos: list[float] = []
            cursor = first + timedelta(days=window)
            while cursor <= last - timedelta(days=window):
                if abs((cursor - event).days) >= 2 * window and cursor.weekday() == event.weekday():
                    value = _g_at(rows, cue_name, cursor, window, unit)
                    if value is not None:
                        placebos.append(value)
                cursor += timedelta(days=1)
            if observed is None or len(placebos) < PLACEBO_MIN:
                rulers.append(
                    {
                        "window_days": window,
                        "unit": unit,
                        "status": "unavailable",
                        "reason": "слишком короткий архив",
                        "placebo_n": len(placebos),
                        "g": observed,
                    }
                )
                continue
            exceed = sum(1 for item in placebos if abs(item) >= abs(observed))
            p_value = (1 + exceed) / (1 + len(placebos))
            rulers.append(
                {
                    "window_days": window,
                    "unit": unit,
                    "status": "available",
                    "g": observed,
                    "p": p_value,
                    "placebo_n": len(placebos),
                    "direction": 0 if observed == 0 else (1 if observed > 0 else -1),
                }
            )
    main = next(
        (
            item
            for item in rulers
            if item["window_days"] == MAIN_WINDOW_DAYS and item["unit"] == "talks"
        ),
        None,
    )
    visible = 0
    same_direction = 0
    main_direction = None if main is None else main.get("direction")
    for item in rulers:
        if item.get("status") != "available":
            continue
        if item.get("p", 1) <= 0.10 and item.get("direction") == main_direction:
            same_direction += 1
        if item.get("p", 1) <= 0.05:
            visible += 1
    screen = "не видно"
    if main and main.get("status") == "available" and main.get("p", 1) <= 0.05:
        if same_direction >= 6:
            screen = "видно"
        elif 3 <= same_direction <= 5:
            screen = "зависит от способа счёта"
    short = all(item.get("reason") == "слишком короткий архив" for item in rulers)
    if short:
        screen = "слишком короткий архив"
    return {
        "form": "FORM-11",
        "cue": cue_name,
        "event_at": event.isoformat(),
        "rulers": rulers,
        "main_ruler": main,
        "screen": screen,
        "tone_line": _tone_line_for_event(session, corpus_id, snapshot_id, event),
        "note": "ответ всегда называет признак формы, не ярлык тона",
    }


def month_shuffle_change_point(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    cue_name: str,
    seed: int = 11,
    draws: int = 200,
) -> dict[str, Any]:
    """Permutation/placebo month-shuffle detector for a named cue."""
    if cue_name not in CUE_BITS:
        raise ValueError("unknown cue")
    rows = _rows(session, corpus_id, snapshot_id)
    by_month: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_month[row["month"]].append(row)
    months = sorted(by_month)
    if len(months) < 3:
        return {
            "status": "unavailable",
            "reason": "fewer_than_three_months",
            "cue": cue_name,
            "form": "FORM-11",
        }
    shares = []
    for month in months:
        share = _share(by_month[month], cue_name, "messages")
        shares.append(0.0 if share is None else share)
    observed = _max_jump(shares)
    rng = np.random.default_rng(seed)
    null_scores: list[float] = []
    array = np.asarray(shares, dtype=float)
    for _ in range(draws):
        shuffled = rng.permutation(array)
        jump = _max_jump(list(shuffled))
        if jump is not None:
            null_scores.append(jump["score"])
    if observed is None or not null_scores:
        return {
            "status": "unavailable",
            "reason": "no_admissible_split",
            "cue": cue_name,
        }
    exceed = sum(1 for score in null_scores if score >= observed["score"])
    p_value = (1 + exceed) / (1 + len(null_scores))
    split_month = months[int(observed["split_index"])]
    return {
        "status": "available",
        "form": "FORM-11",
        "cue": cue_name,
        "method": "month_shuffle_permutation",
        "months": months,
        "shares": shares,
        "split_month": split_month,
        "score": observed["score"],
        "p": p_value,
        "draws": draws,
        "seed": seed,
        "screen": "видно" if p_value <= 0.05 else "не видно",
    }


def _max_jump(shares: list[float]) -> dict[str, Any] | None:
    if len(shares) < 2:
        return None
    best = None
    for index in range(1, len(shares)):
        left = shares[:index]
        right = shares[index:]
        score = abs((sum(right) / len(right)) - (sum(left) / len(left)))
        if best is None or score > best["score"]:
            best = {"split_index": index, "score": float(score)}
    return best


def _label_from_judgment(session: Session, judgment: GoldTaskJudgment, task: str) -> str | None:
    if judgment.status == "NOT_ANNOTATED":
        return None
    if judgment.status == "ABSTAIN":
        return "не понять"
    if judgment.status == "ABSENT":
        return ""
    labels: list[str] = []
    links = session.scalars(
        select(GoldJudgmentAnnotation).where(GoldJudgmentAnnotation.judgment_id == judgment.id)
    )
    for link in links:
        annotation = session.get(Annotation, link.annotation_id)
        if annotation is None:
            continue
        value = annotation.value or {}
        labels.append(str(value.get("label") or value.get(task) or ""))
    if any(item == "не понять" for item in labels):
        return "не понять"
    return labels[0] if labels else ""


def census_label_period_bounds(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    before_start: datetime,
    before_end: datetime,
    after_start: datetime,
    after_end: datetime,
    task: str = "tone_key",
    label: str = "шутка",
) -> dict[str, Any]:
    """FORM-12b from snapshot census readings. Unread units stay unresolved."""
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        return {
            "status": "unavailable",
            "reason": "snapshot_not_found",
            "form": "FORM-12b",
            "unresolved_material": True,
        }
    statement = (
        select(
            AnnotationUnit.id,
            AnnotationUnit.object_id,
            Message.sent_at,
            Message.sender_id,
            GoldTaskJudgment.id,
            GoldTaskJudgment.status,
            AnnotationSet.sampling_spec,
        )
        .select_from(AnnotationUnit)
        .join(AnnotationSet, AnnotationSet.id == AnnotationUnit.annotation_set_id)
        .join(Message, Message.id == AnnotationUnit.object_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .outerjoin(
            GoldTaskJudgment,
            (GoldTaskJudgment.unit_id == AnnotationUnit.id)
            & (GoldTaskJudgment.task == task)
            & (GoldTaskJudgment.slot == "FINAL"),
        )
        .where(
            AnnotationSet.corpus_id == corpus_id,
            AnnotationSet.snapshot_id == snapshot_id,
            Conversation.corpus_id == corpus_id,
        )
    )
    before_marked = before_unresolved = before_eligible = 0
    after_marked = after_unresolved = after_eligible = 0
    before_strata: dict[str, dict[str, int]] = {}
    after_strata: dict[str, dict[str, int]] = {}
    saw_census = False
    for (
        _unit_id,
        _object_id,
        sent_at,
        sender_id,
        judgment_id,
        status,
        sampling_spec,
    ) in session.execute(statement):
        protocol = str((sampling_spec or {}).get("judgment_protocol") or "")
        if protocol != CENSUS_PROTOCOL:
            continue
        saw_census = True
        moment = _as_utc(sent_at)
        in_before = _as_utc(before_start) <= moment < _as_utc(before_end)
        in_after = _as_utc(after_start) <= moment < _as_utc(after_end)
        if not in_before and not in_after:
            continue
        resolved_label = None
        if judgment_id is not None and status not in {None, "NOT_ANNOTATED"}:
            judgment = session.get(GoldTaskJudgment, judgment_id)
            if judgment is not None:
                resolved_label = _label_from_judgment(session, judgment, task)
        unresolved = resolved_label is None or resolved_label == "не понять"
        marked = (not unresolved) and resolved_label == label
        bucket_key = sender_id or "unresolved-sender"
        if in_before:
            before_eligible += 1
            if unresolved:
                before_unresolved += 1
            elif marked:
                before_marked += 1
            if sender_id is not None:
                cell = before_strata.setdefault(
                    bucket_key, {"eligible": 0, "confirmed": 0, "unresolved": 0}
                )
                cell["eligible"] += 1
                if unresolved:
                    cell["unresolved"] += 1
                elif marked:
                    cell["confirmed"] += 1
        if in_after:
            after_eligible += 1
            if unresolved:
                after_unresolved += 1
            elif marked:
                after_marked += 1
            if sender_id is not None:
                cell = after_strata.setdefault(
                    bucket_key, {"eligible": 0, "confirmed": 0, "unresolved": 0}
                )
                cell["eligible"] += 1
                if unresolved:
                    cell["unresolved"] += 1
                elif marked:
                    cell["confirmed"] += 1
    if not saw_census:
        return {
            "status": "unavailable",
            "reason": "census_readings_missing",
            "form": "FORM-12b",
            "unresolved_material": True,
            "imputed_missing_as_zero": False,
        }
    if before_eligible <= 0 or after_eligible <= 0:
        return {
            "status": "unavailable",
            "reason": "empty_period",
            "form": "FORM-12b",
            "unresolved_material": True,
            "before_eligible": before_eligible,
            "after_eligible": after_eligible,
            "imputed_missing_as_zero": False,
        }
    before_inputs = [
        StratumInput(
            stratum_key=key,
            label=key,
            eligible=counts["eligible"],
            confirmed=counts["confirmed"],
            unresolved=counts["unresolved"],
        )
        for key, counts in sorted(before_strata.items())
    ]
    after_inputs = [
        StratumInput(
            stratum_key=key,
            label=key,
            eligible=counts["eligible"],
            confirmed=counts["confirmed"],
            unresolved=counts["unresolved"],
        )
        for key, counts in sorted(after_strata.items())
    ]
    compared = compare_label_periods(
        before_strata=before_inputs,
        after_strata=after_inputs,
        later_marked=after_marked,
        later_unresolved=after_unresolved,
        later_eligible=after_eligible,
        earlier_marked=before_marked,
        earlier_unresolved=before_unresolved,
        earlier_eligible=before_eligible,
    )
    compared["before_marked"] = before_marked
    compared["before_unresolved"] = before_unresolved
    compared["before_eligible"] = before_eligible
    compared["after_marked"] = after_marked
    compared["after_unresolved"] = after_unresolved
    compared["after_eligible"] = after_eligible
    compared["unresolved_material"] = (before_unresolved + after_unresolved) > 0
    compared["imputed_missing_as_zero"] = False
    compared["label"] = label
    compared["task"] = task
    return compared
