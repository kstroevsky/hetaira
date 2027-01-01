from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session
from tone_archive import build_tone_archive

from prometheus_observatory.models import ExcludedPerson, Message, ParticipantIdentity, new_id
from prometheus_observatory.models_profiles import PersonProfileSettings
from prometheus_observatory.models_tone import SnapshotSignUse
from prometheus_observatory.tone.facts import build_tone_facts
from prometheus_observatory.tone.signs import (
    build_sign_snapshot_index,
    choose_kappa,
    expected_share_e,
    form04_otherwise,
    form05_personal_sign,
    person_acts,
    person_expression,
    put_gloss,
    sign_card,
)


def test_gloss_crud_is_append_only_and_caps_evidence(db_session: Session) -> None:
    archive = build_tone_archive(db_session)
    first = put_gloss(
        db_session,
        archive.corpus.id,
        "стенд",
        "наш учебный сервер",
        [{"message_id": archive.messages["1"].id, "revision_id": archive.revisions["1"].id,
          "start_codepoint": 8, "end_codepoint": 13}],
    )
    second = put_gloss(
        db_session,
        archive.corpus.id,
        "стенд",
        "всё ещё учебный сервер",
        [],
    )
    db_session.commit()
    assert first.status == "superseded"
    assert second.supersedes_id == first.id
    try:
        put_gloss(db_session, archive.corpus.id, "стенд", "слишком много", [{}] * 11)
        raise AssertionError("expected evidence cap")
    except ValueError:
        pass


def test_person_expression_gates_and_null_sender(db_session: Session) -> None:
    archive = build_tone_archive(db_session)
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    person = archive.participants["Аня"]
    result = person_expression(
        db_session, archive.corpus.id, archive.snapshot.id, person.id, limit=5
    )
    assert result["reason"] == "too_few_uses"
    card = sign_card(db_session, archive.corpus.id, archive.snapshot.id, "стенд")
    assert card["uses"] >= 1
    expected = expected_share_e(
        db_session, archive.corpus.id, archive.snapshot.id, person.id, "стенд"
    )
    assert sum(expected.values()) == pytest.approx(1.0)
    assert any(value > 0 for value in expected.values())
    db_session.add(
        PersonProfileSettings(
            corpus_id=archive.corpus.id,
            participant_id=person.id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=datetime.now(UTC),
        )
    )
    db_session.commit()
    blocked = person_expression(
        db_session, archive.corpus.id, archive.snapshot.id, person.id
    )
    assert blocked["reason"] == "profile_off"
    acts = person_acts(db_session, archive.corpus.id, archive.snapshot.id, person.id)
    assert acts["reason"] == "profile_off"


def test_person_acts_counts_thanks_and_skips_foreign_corpus(db_session: Session) -> None:
    archive = build_tone_archive(db_session)
    other = build_tone_archive(db_session, name="Чужой", chat_id="chat-other")
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    vera = archive.participants["Вера"]
    acts = person_acts(db_session, archive.corpus.id, archive.snapshot.id, vera.id)
    assert acts["thanks"] >= 1
    foreign = person_acts(db_session, other.corpus.id, archive.snapshot.id, vera.id)
    assert foreign["reason"] == "not_found" or foreign["thanks"] == 0


def _counts(**values: int) -> dict[str, int]:
    base = {
        "смех": 0,
        "тепло": 0,
        "спор": 0,
        "переспрос": 0,
        "обычный ответ": 0,
        "никто не ответил": 0,
    }
    base.update(values)
    return base


def _share(**values: float) -> dict[str, float]:
    base = {
        "смех": 0.0,
        "тепло": 0.0,
        "спор": 0.0,
        "переспрос": 0.0,
        "обычный ответ": 0.0,
        "никто не ответил": 0.0,
    }
    base.update(values)
    return base


def test_form04_kappa_and_day_talk_traps(db_session: Session) -> None:
    expected = _share(
        **{
            "смех": 0.2,
            "тепло": 0.2,
            "спор": 0.1,
            "переспрос": 0.1,
            "обычный ответ": 0.3,
            "никто не ответил": 0.1,
        }
    )
    person_a = _counts(**{"смех": 18, "тепло": 1, "обычный ответ": 1})
    person_b = _counts(
        **{
            "смех": 2,
            "тепло": 2,
            "спор": 2,
            "переспрос": 1,
            "обычный ответ": 10,
            "никто не ответил": 3,
        }
    )
    kappa = choose_kappa(
        {"a": person_a, "b": person_b},
        {"a": expected, "b": expected},
    )
    assert kappa in {5, 10, 20, 40}
    gate = form04_otherwise(person_a, expected, kappa, seed="form04-test")
    assert gate["passes"] is True
    rows = []
    start = datetime(2024, 1, 1, 12, 0, tzinfo=UTC)
    for index in range(20):
        rows.append(
            {
                "sender": "Аня",
                "text": "наш стенд снова)",
                "external_id": str(index + 1),
                "sent_at": start.replace(day=1 + (index % 9)),
            }
        )
        rows.append(
            {
                "sender": "Борис",
                "text": "обычный ответ про стенд",
                "external_id": str(100 + index),
                "sent_at": start.replace(day=1 + (index % 9), hour=13),
            }
        )
    archive = build_tone_archive(db_session, rows=rows, chat_id="chat-form04")
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    person = archive.participants["Аня"]
    result = person_expression(
        db_session, archive.corpus.id, archive.snapshot.id, person.id, limit=5
    )
    assert result["items"] == []
    card = sign_card(db_session, archive.corpus.id, archive.snapshot.id, ")")
    assert "form05" in card
    form05 = form05_personal_sign(
        db_session, archive.corpus.id, archive.snapshot.id, ")", repeats=8
    )
    assert "personal" in form05
    expected = expected_share_e(
        db_session, archive.corpus.id, archive.snapshot.id, person.id, ")"
    )
    assert sum(expected.values()) == pytest.approx(1.0)
    assert any(value > 0 for value in expected.values())


def test_form04_expected_share_nonzero_and_matching_jokes_are_not_otherwise(
    db_session: Session,
) -> None:
    from datetime import timedelta

    rows = []
    start = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    external = 1
    for day in range(10):
        moment = start + timedelta(days=day)
        for turn in range(2):
            rows.append(
                {
                    "sender": "Аня",
                    "text": "наш стенд снова)",
                    "external_id": str(external),
                    "sent_at": moment + timedelta(minutes=turn * 2),
                }
            )
            external += 1
            rows.append(
                {
                    "sender": "Борис",
                    "text": "ахаха вот это да",
                    "external_id": str(external),
                    "sent_at": moment + timedelta(minutes=turn * 2 + 1),
                }
            )
            external += 1
        rows.append(
            {
                "sender": "Вера",
                "text": "тоже стенд)",
                "external_id": str(external),
                "sent_at": moment + timedelta(minutes=6),
            }
        )
        external += 1
        rows.append(
            {
                "sender": "Борис",
                "text": "ахаха и тут",
                "external_id": str(external),
                "sent_at": moment + timedelta(minutes=7),
            }
        )
        external += 1
    archive = build_tone_archive(db_session, rows=rows, chat_id="chat-joke-talk")
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    person = archive.participants["Аня"]
    expected = expected_share_e(
        db_session, archive.corpus.id, archive.snapshot.id, person.id, ")"
    )
    assert sum(expected.values()) == pytest.approx(1.0)
    assert any(value > 0 for value in expected.values())
    result = person_expression(
        db_session, archive.corpus.id, archive.snapshot.id, person.id, limit=5
    )
    assert all(item["statement"] != "иначе" for item in result["items"])
    assert all(
        sum(item["chat_share"].values()) == pytest.approx(1.0) for item in result["items"]
    )


def test_excluded_participant_signs_are_suppressed(db_session: Session) -> None:
    archive = build_tone_archive(db_session)
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    person = archive.participants["Аня"]
    db_session.add(
        ParticipantIdentity(
            id=new_id(),
            participant_id=person.id,
            corpus_id=archive.corpus.id,
            platform="telegram",
            source_namespace="invented",
            external_id="anya-signs",
            display_name="Аня",
        )
    )
    db_session.add(ExcludedPerson(external_id="anya-signs", checked_corpus_ids=[]))
    db_session.commit()
    blocked = person_expression(
        db_session, archive.corpus.id, archive.snapshot.id, person.id
    )
    acts = person_acts(db_session, archive.corpus.id, archive.snapshot.id, person.id)
    assert blocked["reason"] == "profile_off"
    assert acts["reason"] == "profile_off"


def _floor_passing_rows(
    people: tuple[str, ...] = ("Аня", "Борис", "Вера", "Глеб"),
) -> list[dict]:
    rows: list[dict] = []
    start = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    external = 1
    texts = {
        "Аня": "наш стенд снова)",
        "Борис": "ахаха вот это да",
        "Вера": "тоже стенд)",
        "Глеб": "обычный ответ про стенд",
    }
    for day in range(12):
        moment = start + timedelta(days=day)
        for turn in range(2):
            for offset, name in enumerate(people):
                rows.append(
                    {
                        "sender": name,
                        "text": texts.get(name, f"{name} пишет стенд)"),
                        "external_id": str(external),
                        "sent_at": moment + timedelta(minutes=turn * 4 + offset),
                    }
                )
                external += 1
    return rows


def test_person_expression_shared_index_matches_standalone(db_session: Session) -> None:
    people = ("Аня", "Борис", "Вера", "Глеб")
    archive = build_tone_archive(
        db_session, rows=_floor_passing_rows(people), people=people, chat_id="chat-index-parity"
    )
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    index = build_sign_snapshot_index(db_session, archive.corpus.id, archive.snapshot.id)
    for person in archive.participants.values():
        standalone = person_expression(
            db_session, archive.corpus.id, archive.snapshot.id, person.id, limit=5
        )
        shared = person_expression(
            db_session,
            archive.corpus.id,
            archive.snapshot.id,
            person.id,
            limit=5,
            index=index,
        )
        assert shared == standalone
        for item in standalone.get("items") or []:
            expected_standalone = expected_share_e(
                db_session,
                archive.corpus.id,
                archive.snapshot.id,
                person.id,
                item["sign_key"],
            )
            expected_shared = expected_share_e(
                db_session,
                archive.corpus.id,
                archive.snapshot.id,
                person.id,
                item["sign_key"],
                index=index,
            )
            assert expected_shared == expected_standalone
            assert item["chat_share"] == expected_standalone


def test_person_expression_evidence_order_survives_shuffled_inserts(
    db_session: Session,
) -> None:
    people = ("Аня", "Борис", "Вера")
    archive = build_tone_archive(
        db_session, rows=_floor_passing_rows(people), people=people, chat_id="chat-order"
    )
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    person = archive.participants["Аня"]
    first = person_expression(
        db_session, archive.corpus.id, archive.snapshot.id, person.id, limit=5
    )
    uses = list(
        db_session.scalars(
            select(SnapshotSignUse).where(
                SnapshotSignUse.corpus_id == archive.corpus.id,
                SnapshotSignUse.snapshot_id == archive.snapshot.id,
            )
        )
    )
    copies = [
        SnapshotSignUse(
            snapshot_id=row.snapshot_id,
            message_id=row.message_id,
            sign_key=row.sign_key,
            ordinal=row.ordinal,
            corpus_id=row.corpus_id,
            revision_id=row.revision_id,
            sign_kind=row.sign_kind,
            place=row.place,
            run_length=row.run_length,
            start_codepoint=row.start_codepoint,
            end_codepoint=row.end_codepoint,
            sign_version=row.sign_version,
        )
        for row in uses
    ]
    for row in uses:
        db_session.delete(row)
    db_session.flush()
    copies.sort(key=lambda row: (row.sign_key, row.ordinal, row.message_id), reverse=True)
    db_session.add_all(copies)
    db_session.commit()
    second = person_expression(
        db_session, archive.corpus.id, archive.snapshot.id, person.id, limit=5
    )
    assert second == first
    sent_at = {
        message.id: message.sent_at
        for message in db_session.scalars(
            select(Message).where(Message.conversation_id == archive.conversation.id)
        )
    }
    for item in first.get("items") or []:
        evidence_ids = [row["message_id"] for row in item["evidence"]]
        ordered = sorted(
            evidence_ids,
            key=lambda message_id: (sent_at[message_id], message_id),
        )
        assert evidence_ids == ordered[: len(evidence_ids)]


def test_person_expression_shared_index_query_count_is_constant(
    db_session: Session,
) -> None:
    people = ("Аня", "Борис", "Вера", "Глеб")
    archive = build_tone_archive(
        db_session, rows=_floor_passing_rows(people), people=people, chat_id="chat-qcap"
    )
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    index = build_sign_snapshot_index(db_session, archive.corpus.id, archive.snapshot.id)
    sql_count = 0

    def _count(*_args: object) -> None:
        nonlocal sql_count
        sql_count += 1

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", _count)
    try:
        for person in archive.participants.values():
            person_expression(
                db_session,
                archive.corpus.id,
                archive.snapshot.id,
                person.id,
                limit=5,
                index=index,
            )
    finally:
        event.remove(bind, "before_cursor_execute", _count)
    assert sql_count == 0
