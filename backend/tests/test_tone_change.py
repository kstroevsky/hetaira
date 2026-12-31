from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session
from tone_archive import build_tone_archive

from prometheus_observatory.annotation_workbench import AnnotationWorkbenchService
from prometheus_observatory.codebooks import register_codebooks
from prometheus_observatory.investigations import StratumInput
from prometheus_observatory.models import AnnotationUnit
from prometheus_observatory.tone.change import (
    _assign_topic_keys,
    _rows,
    _topic_strata,
    compare_cue_periods,
    compare_label_periods,
    cue_person_strata,
    label_manski_period_bounds,
    month_shuffle_change_point,
    placebo_cue_change,
)
from prometheus_observatory.tone.facts import build_tone_facts


def _month_rows() -> list[dict]:
    rows = []
    start = datetime(2024, 1, 2, 12, 0, tzinfo=UTC)
    people = ("Аня", "Борис", "Вера")
    index = 1
    for month in range(4):
        for day in range(8):
            sender = people[day % 3]
            laugh = month >= 2 and day % 2 == 0
            text = "Ахаха, опять стенд." if laugh else "Стенд сегодня живой?"
            rows.append(
                {
                    "sender": sender,
                    "text": text,
                    "external_id": str(index),
                    "sent_at": start + timedelta(days=month * 31 + day),
                }
            )
            index += 1
    rows.append(
        {
            "sender": None,
            "text": "Ахаха без автора.",
            "external_id": str(index),
            "sent_at": start + timedelta(days=70),
        }
    )
    return rows


def test_kitagawa_cues_drop_null_senders_and_isolate(db_session: Session) -> None:
    archive = build_tone_archive(db_session, chat_id="chat-change", rows=_month_rows())
    other = build_tone_archive(db_session, name="Чужой", chat_id="chat-change-b")
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    before_start = datetime(2024, 1, 1, tzinfo=UTC)
    before_end = datetime(2024, 3, 1, tzinfo=UTC)
    after_start = datetime(2024, 3, 1, tzinfo=UTC)
    after_end = datetime(2024, 5, 1, tzinfo=UTC)
    result = compare_cue_periods(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        cue_name="laugh",
        before_start=before_start,
        before_end=before_end,
        after_start=after_start,
        after_end=after_end,
    )
    assert result["form"] == "FORM-12"
    assert result["unresolved_for_cues"] == 0
    assert result["null_senders_dropped"] is True
    assert result["kitagawa"] is not None
    leaked = compare_cue_periods(
        db_session,
        other.corpus.id,
        archive.snapshot.id,
        cue_name="laugh",
        before_start=before_start,
        before_end=before_end,
        after_start=after_start,
        after_end=after_end,
    )
    assert leaked["status"] == "unavailable"


def test_null_sender_not_in_person_strata(db_session: Session) -> None:
    archive = build_tone_archive(db_session, chat_id="chat-change-null", rows=_month_rows())
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    rows = _rows(db_session, archive.corpus.id, archive.snapshot.id)
    assert any(row["sender_id"] is None for row in rows)
    assert all(row["sent_at"].tzinfo is not None for row in rows)
    strata = cue_person_strata(
        rows,
        "laugh",
        datetime(2024, 1, 1, tzinfo=UTC),
        datetime(2024, 5, 1, tzinfo=UTC),
    )
    assert strata
    assert all(item.unresolved == 0 for item in strata)
    assert all(item.stratum_key for item in strata)


def test_manski_period_bounds_and_zero_crossing() -> None:
    bounds = label_manski_period_bounds(
        later_marked=8,
        later_unresolved=4,
        later_eligible=20,
        earlier_marked=6,
        earlier_unresolved=4,
        earlier_eligible=20,
    )
    assert bounds["diff_lower"] == (8 / 20) - ((6 + 4) / 20)
    assert bounds["diff_upper"] == ((8 + 4) / 20) - (6 / 20)
    assert bounds["contains_zero"] is True
    assert bounds["screen"] == "не видно с учётом пропусков"
    assert bounds["imputed_missing_as_zero"] is False
    comparison = compare_label_periods(
        before_strata=[
            StratumInput("both", "both", 10, 3, 2),
            StratumInput("only-before", "only-before", 5, 1, 1),
        ],
        after_strata=[
            StratumInput("both", "both", 10, 4, 2),
            StratumInput("only-after", "only-after", 5, 2, 1),
        ],
        later_marked=8,
        later_unresolved=4,
        later_eligible=20,
        earlier_marked=6,
        earlier_unresolved=4,
        earlier_eligible=20,
    )
    assert comparison["form"] == "FORM-12b"
    assert comparison["kitagawa"]["status"] in {"available", "unavailable"}
    empty = compare_label_periods(
        before_strata=[StratumInput("a", "a", 4, 1, 0)],
        after_strata=[StratumInput("b", "b", 4, 1, 0)],
        later_marked=1,
        later_unresolved=0,
        later_eligible=4,
        earlier_marked=1,
        earlier_unresolved=0,
        earlier_eligible=4,
    )
    assert empty["status"] == "unavailable"
    assert empty["reason"] == "no_shared_people"


def test_placebo_short_archive_and_month_shuffle(db_session: Session) -> None:
    archive = build_tone_archive(db_session, chat_id="chat-placebo")
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    placebo = placebo_cue_change(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        cue_name="laugh",
        event_at=datetime(2024, 3, 2, tzinfo=UTC),
    )
    assert placebo["cue"] == "laugh"
    assert placebo["screen"] == "слишком короткий архив"
    assert placebo["tone_line"]["shown"] is False
    assert placebo["tone_line"]["text"] == (
        "О тоне этих периодов сказать нельзя: мало прочитанных сообщений"
    )
    long_archive = build_tone_archive(
        db_session, chat_id="chat-months", rows=_month_rows()
    )
    build_tone_facts(db_session, long_archive.corpus.id, long_archive.snapshot.id)
    db_session.commit()
    shuffled = month_shuffle_change_point(
        db_session,
        long_archive.corpus.id,
        long_archive.snapshot.id,
        cue_name="laugh",
        seed=3,
        draws=80,
    )
    assert shuffled["status"] == "available"
    assert shuffled["method"] == "month_shuffle_permutation"
    assert shuffled["cue"] == "laugh"
    assert 0.0 < shuffled["p"] <= 1.0


def _topic_rows() -> list[dict]:
    rows = []
    start = datetime(2024, 1, 2, 12, 0, tzinfo=UTC)
    people = ("Аня", "Борис", "Вера")
    index = 1
    for month in range(4):
        for day in range(8):
            sender = people[day % 3]
            other = people[(day + 1) % 3]
            laugh = month >= 2 and day % 2 == 0
            topic = "стенд" if day % 2 == 0 else "релиз"
            text = (
                f"Ахаха, опять {topic}."
                if laugh
                else f"{topic.capitalize()} сегодня готов?"
            )
            rows.append(
                {
                    "sender": sender,
                    "text": text,
                    "external_id": str(index),
                    "sent_at": start + timedelta(days=month * 31 + day),
                }
            )
            index += 1
            rows.append(
                {
                    "sender": other,
                    "text": f"Да, {topic} смотрели вместе.",
                    "external_id": str(index),
                    "sent_at": start + timedelta(days=month * 31 + day, minutes=2),
                }
            )
            index += 1
    return rows


def test_topic_kitagawa_uses_topic_index_not_talk_id(db_session: Session) -> None:
    archive = build_tone_archive(db_session, chat_id="chat-topics", rows=_topic_rows())
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    rows = _rows(db_session, archive.corpus.id, archive.snapshot.id)
    _assign_topic_keys(db_session, archive.corpus.id, archive.snapshot.id, rows)
    assert any(row.get("topic_source") == "topic_index" for row in rows)
    talk_ids = {row["talk_id"] for row in rows}
    topic_keys = {row["topic_key"] for row in rows}
    assert topic_keys
    assert topic_keys != talk_ids
    assert not topic_keys <= talk_ids
    before = _topic_strata(
        rows, "laugh", datetime(2024, 1, 1, tzinfo=UTC), datetime(2024, 3, 1, tzinfo=UTC)
    )
    after = _topic_strata(
        rows, "laugh", datetime(2024, 3, 1, tzinfo=UTC), datetime(2024, 5, 1, tzinfo=UTC)
    )
    stratum_keys = {item.stratum_key for item in before + after}
    assert stratum_keys
    assert stratum_keys.isdisjoint(talk_ids)
    result = compare_cue_periods(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        cue_name="laugh",
        before_start=datetime(2024, 1, 1, tzinfo=UTC),
        before_end=datetime(2024, 3, 1, tzinfo=UTC),
        after_start=datetime(2024, 3, 1, tzinfo=UTC),
        after_end=datetime(2024, 5, 1, tzinfo=UTC),
        stratum="topic",
    )
    assert result["form"] == "FORM-12"
    assert result["stratum"] == "topic"
    assert result["status"] in {"available", "unavailable"}


def test_topic_strata_fall_back_to_conversation_without_topics(db_session: Session) -> None:
    start = datetime(2024, 6, 1, 12, 0, tzinfo=UTC)
    rows = [
        {
            "sender": "Аня",
            "text": "Ок.",
            "external_id": "1",
            "sent_at": start,
        },
        {
            "sender": "Борис",
            "text": "Да.",
            "external_id": "2",
            "sent_at": start + timedelta(minutes=1),
        },
    ]
    archive = build_tone_archive(db_session, chat_id="chat-no-topics", rows=rows)
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    loaded = _rows(db_session, archive.corpus.id, archive.snapshot.id)
    _assign_topic_keys(db_session, archive.corpus.id, archive.snapshot.id, loaded)
    assert all(row["topic_source"] == "conversation_fallback" for row in loaded)
    assert all(str(row["topic_key"]).startswith("conversation:") for row in loaded)
    assert all(row["topic_key"] != row["talk_id"] for row in loaded)


def _period_rows(before: int, after: int) -> list[dict]:
    rows = []
    event = datetime(2024, 3, 15, 12, 0, tzinfo=UTC)
    people = ("Аня", "Борис", "Вера")
    index = 1
    for offset in range(before, 0, -1):
        rows.append(
            {
                "sender": people[index % 3],
                "text": "Стенд сегодня живой?",
                "external_id": str(index),
                "sent_at": event - timedelta(hours=offset),
            }
        )
        index += 1
    for offset in range(after):
        rows.append(
            {
                "sender": people[index % 3],
                "text": "Ахаха, опять стенд.",
                "external_id": str(index),
                "sent_at": event + timedelta(hours=offset + 1),
            }
        )
        index += 1
    return rows


def test_tone_line_opens_only_after_three_hundred_readings(db_session: Session) -> None:
    register_codebooks(db_session)
    archive = build_tone_archive(
        db_session, chat_id="chat-tone-line", rows=_period_rows(300, 300)
    )
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    event = datetime(2024, 3, 15, 12, 0, tzinfo=UTC)
    gated = placebo_cue_change(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        cue_name="laugh",
        event_at=event,
    )
    assert gated["tone_line"]["shown"] is False
    service = AnnotationWorkbenchService(db_session)
    created = service.create_set(
        corpus_id=archive.corpus.id,
        snapshot_id=archive.snapshot.id,
        name="tone-line-census",
        target_size=600,
        codebook_key="tone-ru",
        codebook_version="0.2.0",
        seed="tone-line",
        required_tasks=["tone_key"],
        judgment_protocol="single_reader_census_v1",
    )
    units = list(
        db_session.scalars(
            select(AnnotationUnit).where(AnnotationUnit.annotation_set_id == created.id)
        )
    )
    assert len(units) >= 600
    for unit in units:
        service.submit_task_judgment(
            unit.id,
            "tone_key",
            "FINAL",
            status="ABSENT",
            annotator="owner-reader",
            annotations=[],
        )
    db_session.commit()
    opened = placebo_cue_change(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        cue_name="laugh",
        event_at=event,
    )
    assert opened["tone_line"]["before_readings"] >= 300
    assert opened["tone_line"]["after_readings"] >= 300
    assert opened["tone_line"]["shown"] is True
