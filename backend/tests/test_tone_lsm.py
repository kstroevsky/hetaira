from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from sqlalchemy.orm import Session
from tone_archive import build_tone_archive

from prometheus_observatory.models import ExcludedPerson, ParticipantIdentity, new_id
from prometheus_observatory.models_profiles import PersonProfileSettings
from prometheus_observatory.tone.facts import build_tone_facts
from prometheus_observatory.tone.lsm import (
    FUNCTION_CLASSES,
    SHUFFLE_DRAWS,
    _eligible_pair,
    _profile_off_ids,
    _rows,
    class_rate_vector,
    class_rates,
    linguistic_style_matching,
    lsm_from_vectors,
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


def _lsm_reply_fixture() -> list[dict[str, object]]:
    start = datetime(2024, 6, 1, 12, 0, tzinfo=UTC)
    return [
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
            "sender": "Вера",
            "text": "Ну и я не пойду.",
            "external_id": "3",
            "reply_to": "2",
            "sent_at": start + timedelta(days=1),
        },
        {
            "sender": "Аня",
            "text": "Тогда я тоже не пойду.",
            "external_id": "4",
            "reply_to": "3",
            "sent_at": start + timedelta(days=1, minutes=1),
        },
        {
            "sender": "Борис",
            "text": "Ладно, я не против.",
            "external_id": "5",
            "reply_to": "4",
            "sent_at": start + timedelta(days=2),
        },
        {
            "sender": "Вера",
            "text": "Кажется, ещё не всё.",
            "external_id": "6",
            "reply_to": "5",
            "sent_at": start + timedelta(days=2, minutes=1),
        },
    ]


def test_cached_fast_lsm_matches_reference_lsm_score(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session, chat_id="chat-lsm-parity", rows=_lsm_reply_fixture()
    )
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    rows = _rows(db_session, archive.corpus.id, archive.snapshot.id)
    by_id = {row["message_id"]: row for row in rows}
    blocked = _profile_off_ids(db_session, archive.corpus.id)
    pairs: list[dict[str, object]] = []
    for reply in rows:
        prev_id = reply["answers_message_id"]
        if not prev_id or prev_id not in by_id:
            continue
        prev = by_id[prev_id]
        if not _eligible_pair(prev, reply, blocked):
            continue
        reference = lsm_score(str(prev["text"]), str(reply["text"]))
        cached = lsm_from_vectors(
            class_rate_vector(str(prev["text"])),
            class_rate_vector(str(reply["text"])),
        )
        assert cached == pytest.approx(reference, abs=1e-12)
        pairs.append(
            {
                "prev_id": prev["message_id"],
                "reply_id": reply["message_id"],
                "prev_text": prev["text"],
                "reply_text": reply["text"],
                "activity_day": reply["activity_day"],
                "lsm": reference,
            }
        )
    assert pairs
    by_day: dict[int, list[dict[str, object]]] = defaultdict(list)
    for item in pairs:
        by_day[int(item["activity_day"])].append(item)
    rng = np.random.default_rng(7)
    for _ in range(SHUFFLE_DRAWS):
        for day_pairs in by_day.values():
            replies = [str(item["reply_text"]) for item in day_pairs]
            reply_ids = [str(item["reply_id"]) for item in day_pairs]
            order = rng.permutation(len(replies))
            for item, index in zip(day_pairs, order, strict=True):
                shuffled_text = replies[int(index)]
                reference = lsm_score(str(item["prev_text"]), shuffled_text)
                cached = lsm_from_vectors(
                    class_rate_vector(str(item["prev_text"])),
                    class_rate_vector(str(by_id[reply_ids[int(index)]]["text"])),
                )
                assert cached == pytest.approx(reference, abs=1e-12)
    result = linguistic_style_matching(
        db_session, archive.corpus.id, archive.snapshot.id, seed=7
    )
    observed = float(sum(float(item["lsm"]) for item in pairs) / len(pairs))
    assert result["mean_lsm"] == pytest.approx(observed, abs=1e-12)


def test_class_rates_runs_at_most_once_per_message(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = build_tone_archive(
        db_session, chat_id="chat-lsm-once", rows=_lsm_reply_fixture()
    )
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    rows = _rows(db_session, archive.corpus.id, archive.snapshot.id)
    calls = {"count": 0}
    original = class_rates

    def wrapped(text: str) -> dict[str, float]:
        calls["count"] += 1
        return original(text)

    monkeypatch.setattr("prometheus_observatory.tone.lsm.class_rates", wrapped)
    linguistic_style_matching(db_session, archive.corpus.id, archive.snapshot.id, seed=7)
    message_count = len({row["message_id"] for row in rows})
    assert calls["count"] <= message_count
    assert calls["count"] < SHUFFLE_DRAWS


def test_drop_t1_shuffles_returns_honest_degraded_envelope(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = build_tone_archive(
        db_session, chat_id="chat-lsm-degraded", rows=_lsm_reply_fixture()
    )
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()

    def boom(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("T1 shuffles must not run when drop_t1_shuffles is true")

    monkeypatch.setattr("prometheus_observatory.tone.lsm.np.random.default_rng", boom)
    result = linguistic_style_matching(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        seed=7,
        drop_t1_shuffles=True,
    )
    assert result["shown"] is False
    assert result["dyads"] == []
    assert result["reason"] == "shuffle_unavailable"
    assert result["degradation"]["drop_t1_shuffles"] is True
    assert result["unshuffled"] is True
    assert result["form20_decision"] is False
    assert result["observed_mean_unshuffled"] == result["mean_lsm"]
    assert "p" not in result
    assert result["pair_count"] > 0
    assert result["day_count"] >= 2


def test_snapshot_scale_watermark_drops_t1_shuffles(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session, chat_id="chat-lsm-scale", rows=_lsm_reply_fixture()
    )
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    archive.snapshot.message_count = 1_000_000
    db_session.commit()
    partial = linguistic_style_matching(
        db_session, archive.corpus.id, archive.snapshot.id, seed=7
    )
    assert partial["shown"] is False
    assert partial["dyads"] == []
    assert partial["reason"] == "shuffle_unavailable"
    assert partial["degradation"]["drop_t1_shuffles"] is True
    assert partial["degradation"]["status"] == "partial"
    archive.snapshot.message_count = 2_000_000
    db_session.commit()
    bounded = linguistic_style_matching(
        db_session, archive.corpus.id, archive.snapshot.id, seed=7
    )
    assert bounded["shown"] is False
    assert bounded["reason"] == "shuffle_unavailable"
    assert bounded["degradation"]["drop_t1_shuffles"] is True
    assert bounded["degradation"]["status"] == "bounded"
    assert bounded["unshuffled"] is True
