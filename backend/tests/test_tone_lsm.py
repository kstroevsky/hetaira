from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session
from tone_archive import build_tone_archive

from prometheus_observatory.models import ExcludedPerson, ParticipantIdentity, new_id
from prometheus_observatory.models_profiles import PersonProfileSettings
from prometheus_observatory.tone.facts import build_tone_facts
from prometheus_observatory.tone.lsm import (
    FUNCTION_CLASSES,
    class_rates,
    linguistic_style_matching,
    lsm_score,
)


def test_particles_and_negations_are_kept() -> None:
    rates = class_rates("Ну я же не пойду, если ты не против.")
    assert rates["particles"] > 0
    assert rates["negations"] > 0
    assert rates["pronouns"] > 0
    assert "particles" in FUNCTION_CLASSES
    assert "hedges" in FUNCTION_CLASSES
    hedges = class_rates("Кажется, наверное, возможно, вроде, пожалуй, может.")
    assert hedges["hedges"] > 0
    close = lsm_score("Я не пойду, если ты не против.", "Я тоже не пойду, если ты не против.")
    far = lsm_score("Я не пойду, если ты не против.", "Стенд готов.")
    assert close > far
    yo = class_rates("Ещё не всё.")
    ye = class_rates("Еще не все.")
    assert yo["particles"] > 0
    assert ye["particles"] > 0


def test_lsm_excludes_null_sender_profile_off_and_isolates(db_session: Session) -> None:
    start = datetime(2024, 6, 1, 12, 0, tzinfo=UTC)
    rows = [
        {
            "sender": "Аня",
            "text": "Я не пойду, если ты не против.",
            "external_id": "1",
            "sent_at": start,
        },
        {
            "sender": "Борис",
            "text": "Я тоже не пойду, если ты не против.",
            "external_id": "2",
            "reply_to": "1",
            "sent_at": start + timedelta(minutes=1),
        },
        {
            "sender": None,
            "text": "Ну я же не знаю.",
            "external_id": "3",
            "reply_to": "2",
            "sent_at": start + timedelta(minutes=2),
        },
        {
            "sender": "Вера",
            "text": "Ну и я не пойду.",
            "external_id": "4",
            "reply_to": "2",
            "sent_at": start + timedelta(days=1),
        },
        {
            "sender": "Аня",
            "text": "Тогда я тоже не пойду.",
            "external_id": "5",
            "reply_to": "4",
            "sent_at": start + timedelta(days=1, minutes=1),
        },
        {
            "sender": "Борис",
            "text": "Ладно, я не против.",
            "external_id": "6",
            "reply_to": "5",
            "sent_at": start + timedelta(days=2),
        },
    ]
    archive = build_tone_archive(db_session, chat_id="chat-lsm", rows=rows)
    other = build_tone_archive(db_session, name="Другой", chat_id="chat-lsm-b")
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    result = linguistic_style_matching(
        db_session, archive.corpus.id, archive.snapshot.id, seed=7
    )
    assert result["null_senders_excluded"] is True
    assert result["person_ranking"] is None
    assert result["emotional_contagion"] is False
    assert result["particles_preserved"] is True
    assert "hedges" in result["function_classes"]
    leaked = linguistic_style_matching(
        db_session, other.corpus.id, archive.snapshot.id, seed=7
    )
    assert leaked["pair_count"] == 0
    db_session.add(
        PersonProfileSettings(
            corpus_id=archive.corpus.id,
            participant_id=archive.participants["Вера"].id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=datetime.now(UTC),
        )
    )
    db_session.commit()
    blocked = linguistic_style_matching(
        db_session, archive.corpus.id, archive.snapshot.id, seed=7
    )
    assert blocked["profile_off_excluded"] is True
    assert blocked.get("pair_count", 0) <= result.get("pair_count", 0)


def test_lsm_as_utc_on_snapshot_rows(db_session: Session) -> None:
    archive = build_tone_archive(db_session, chat_id="chat-lsm-utc")
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    from prometheus_observatory.tone.lsm import _rows

    rows = _rows(db_session, archive.corpus.id, archive.snapshot.id)
    assert rows
    assert all(row["sent_at"].tzinfo is not None for row in rows)


def test_lsm_hides_dyads_when_not_shown_and_excludes_people(db_session: Session) -> None:
    archive = build_tone_archive(db_session, chat_id="chat-lsm-hidden")
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    hidden = linguistic_style_matching(
        db_session, archive.corpus.id, archive.snapshot.id, seed=7
    )
    if hidden["shown"] is False:
        assert hidden.get("dyads") == []
    vera = archive.participants["Вера"]
    db_session.add(
        ParticipantIdentity(
            id=new_id(),
            participant_id=vera.id,
            corpus_id=archive.corpus.id,
            platform="telegram",
            source_namespace="invented",
            external_id="vera-lsm",
            display_name="Вера",
        )
    )
    db_session.add(ExcludedPerson(external_id="vera-lsm", checked_corpus_ids=[]))
    db_session.commit()
    blocked = linguistic_style_matching(
        db_session, archive.corpus.id, archive.snapshot.id, seed=7
    )
    assert blocked["profile_off_excluded"] is True
    if blocked["shown"] is False:
        assert blocked.get("dyads") == []
