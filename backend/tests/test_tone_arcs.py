from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session
from tone_archive import build_tone_archive

from prometheus_observatory.tone.arcs import day_cue_counts, talk_arcs
from prometheus_observatory.tone.facts import build_tone_facts
from prometheus_observatory.tone.follow_ups import after_act_outcomes


def test_day_counts_are_cues_only_and_isolated(db_session: Session) -> None:
    first = build_tone_archive(db_session, chat_id="chat-arcs-a")
    second = build_tone_archive(db_session, name="Другой", chat_id="chat-arcs-b")
    build_tone_facts(db_session, first.corpus.id, first.snapshot.id)
    db_session.commit()
    own = day_cue_counts(db_session, first.corpus.id, first.snapshot.id)
    assert own["tone_share"] is None
    assert own["unit"] == "cue_count"
    assert own["days"]
    leaked = day_cue_counts(db_session, second.corpus.id, first.snapshot.id)
    assert leaked["days"] == []
    foreign = talk_arcs(db_session, first.corpus.id, second.snapshot.id)
    assert foreign["arcs"] == []
    assert foreign["message_count"] == 0


def test_arcs_are_descriptive_and_keep_before_after(db_session: Session) -> None:
    start = datetime(2024, 4, 1, 12, 0, tzinfo=UTC)
    rows = []
    texts = [
        ("Аня", "Не согласен с этим сроком."),
        ("Борис", "С чего ты взял, что это готово?"),
        ("Аня", "Ты вообще читал задачу? Это бред."),
        ("Борис", "Не согласен, ты снова мимо."),
        ("Аня", "С чего ты взял?"),
        ("Борис", "Ладно, проехали."),
        ("Аня", "В смысле?"),
        ("Борис", "Я имел в виду другой файл."),
    ]
    for index, (sender, text) in enumerate(texts, start=1):
        rows.append(
            {
                "sender": sender,
                "text": text,
                "external_id": str(index),
                "sent_at": start + timedelta(minutes=index),
            }
        )
    archive = build_tone_archive(db_session, chat_id="chat-arcs-sharp", rows=rows)
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    result = talk_arcs(db_session, archive.corpus.id, archive.snapshot.id)
    assert result["form"] == "FORM-09"
    assert result["tone_share_per_day"] is None
    assert result["before_after_transitions"]
    for arc in result["arcs"]:
        assert arc["descriptive_only"] is True
        assert arc["risk_predicted"] is False


def test_follow_ups_separate_form_and_uptake_and_null_sender(db_session: Session) -> None:
    start = datetime(2024, 5, 1, 10, 0, tzinfo=UTC)
    rows = [
        {
            "sender": "Аня",
            "text": "Спасибо, я проверю логи.",
            "external_id": "1",
            "sent_at": start,
        },
        {
            "sender": "Борис",
            "text": "Ахаха, ладно.",
            "external_id": "2",
            "sent_at": start + timedelta(minutes=2),
        },
        {
            "sender": "Вера",
            "text": "Привет.",
            "external_id": "3",
            "sent_at": start + timedelta(hours=3),
        },
        {
            "sender": None,
            "text": "Спасибо без автора.",
            "external_id": "4",
            "sent_at": start + timedelta(hours=4),
        },
        {
            "sender": "Аня",
            "text": "Файл лежит в папке.",
            "external_id": "5",
            "sent_at": start + timedelta(hours=5),
        },
    ]
    archive = build_tone_archive(db_session, chat_id="chat-follow", rows=rows)
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    result = after_act_outcomes(db_session, archive.corpus.id, archive.snapshot.id)
    assert result["form"] == "FORM-10"
    assert result["causal"] is False
    assert result["wording"] == "следом"
    estimand_1 = result["estimand_1_descriptive"]
    estimand_2 = result["estimand_2_uptake"]
    assert "after_class_counts" in estimand_1
    assert estimand_2["silence_is_consensus"] is False
    assert estimand_2["imputed_missing_as_zero"] is False
    assert estimand_2["manski"]["manski_upper"] >= estimand_2["manski"]["manski_lower"]
    bootstrap = estimand_1["bootstrap"]
    assert bootstrap["draws"] == 2000
    assert "difference" in bootstrap
    assert "low" in bootstrap
    assert "high" in bootstrap
    assert estimand_1["share_difference"] == bootstrap["difference"]
    missing_items = [
        item
        for item in result["items"]
        if item["estimand_1"]["after_class"] == "никто не ответил"
        or item["estimand_2"]["missing_next_is_unresolved"]
    ]
    for item in missing_items:
        if item["estimand_2"]["missing_next_is_unresolved"]:
            assert item["estimand_2"]["uptake"] == "unresolved"
            assert item["estimand_1"]["form_outcome"] is True


def test_talk_again_counts_later_distinct_talk_only(db_session: Session) -> None:
    start = datetime(2024, 5, 1, 10, 0, tzinfo=UTC)
    same_talk = [
        {
            "sender": "Аня",
            "text": "Спасибо, я проверю логи.",
            "external_id": "1",
            "sent_at": start,
        },
        {
            "sender": "Борис",
            "text": "Ахаха, ладно.",
            "external_id": "2",
            "sent_at": start + timedelta(minutes=2),
        },
        {
            "sender": "Аня",
            "text": "Тогда я открою файл.",
            "external_id": "3",
            "sent_at": start + timedelta(minutes=3),
        },
    ]
    archive = build_tone_archive(db_session, chat_id="chat-follow-same", rows=same_talk)
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    same = after_act_outcomes(db_session, archive.corpus.id, archive.snapshot.id)
    thanks = next(item for item in same["items"] if "thanks" in item["acts"])
    assert thanks["estimand_2"]["talk_again"] == "unmarked"

    later_talk = same_talk + [
        {
            "sender": "Аня",
            "text": "Файл лежит в папке.",
            "external_id": "4",
            "sent_at": start + timedelta(hours=3),
        },
        {
            "sender": "Борис",
            "text": "Вижу, открою.",
            "external_id": "5",
            "sent_at": start + timedelta(hours=3, minutes=1),
        },
    ]
    later_archive = build_tone_archive(
        db_session, chat_id="chat-follow-later", rows=later_talk
    )
    build_tone_facts(db_session, later_archive.corpus.id, later_archive.snapshot.id)
    db_session.commit()
    later = after_act_outcomes(
        db_session, later_archive.corpus.id, later_archive.snapshot.id
    )
    later_thanks = next(item for item in later["items"] if "thanks" in item["acts"])
    assert later_thanks["estimand_2"]["talk_again"] == "marked"
    assert later["estimand_1_descriptive"]["bootstrap"]["draws"] == 2000
    again = later["estimand_1_descriptive"]["bootstrap"]["talk_again"]
    assert again["draws"] == 2000
