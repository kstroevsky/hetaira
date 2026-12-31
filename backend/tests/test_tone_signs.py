from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy.orm import Session
from tone_archive import build_tone_archive

from prometheus_observatory.models import ExcludedPerson, ParticipantIdentity, new_id
from prometheus_observatory.models_profiles import PersonProfileSettings
from prometheus_observatory.tone.facts import build_tone_facts
from prometheus_observatory.tone.signs import (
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
