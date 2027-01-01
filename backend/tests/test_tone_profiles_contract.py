"""Frozen tone-to-profiles@0.3.0 seam contract. Invented fixtures only."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event as sa_event
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from tone_archive import build_tone_archive

from prometheus_observatory.epistemic import EpistemicScopeError, challenge_packet
from prometheus_observatory.models import (
    ExcludedPerson,
    MultiplexPairEdge,
    MultiplexRoleSignature,
    ParticipantIdentity,
    PersonFinding,
    PersonMessageFact,
    PersonProfileSettings,
    SnapshotToneFact,
    new_id,
)
from prometheus_observatory.person_profiles.message_facts import replace_message_facts
from prometheus_observatory.person_profiles.multiplex import build_multiplex
from prometheus_observatory.person_profiles.person_resolver import run_person_resolve
from prometheus_observatory.person_profiles.scan import scan_snapshot
from prometheus_observatory.person_profiles.voice import person_p9
from prometheus_observatory.person_rules.removal import purge_person
from prometheus_observatory.profiles.resolver import mention_events
from prometheus_observatory.tone.cascades import cascades
from prometheus_observatory.tone.chill import reply_opportunities
from prometheus_observatory.tone.facts import build_tone_facts, play_cues
from prometheus_observatory.tone.frames import message_frames
from prometheus_observatory.tone.reactions import (
    build_reaction_pair_context,
    pair_semantics,
    pair_semantics_batch,
    person_reactions,
)
from prometheus_observatory.tone.reactions import cascades as reaction_cascades
from prometheus_observatory.tone.signs import person_acts, person_expression
from prometheus_observatory.tone.stance import (
    build_stance_snapshot_context,
    pair_signs,
    pair_signs_batch,
)
from prometheus_observatory.tone.voice import message_voices

SEAM = "tone-to-profiles@0.3.0"
START = datetime(2024, 6, 1, 12, 0, tzinfo=UTC)
PAIR_SEMANTICS_KEYS = {"level", "p_warm", "p_iron", "p_adv", "n_named", "state"}
PAIR_SIGNS_KEYS = {"hard_pos", "hard_neg", "weak_pos", "weak_neg", "unresolved", "state"}
MENTION_KEYS = {
    "message_id",
    "revision_id",
    "speaker_id",
    "target_id",
    "method",
    "confidence",
    "span_start",
    "span_end",
    "is_reply_to_target",
}
PACKET_KEYS = {
    "support",
    "contradict",
    "competing",
    "barnum_specificity",
    "split_half",
    "base_rate",
    "state",
}
VOICE_KEYS = {"voice_kind", "voice_basis", "quote_start", "quote_end", "state"}
FRAME_KEYS = {"topic_key", "frame_code", "frame_basis", "state"}
CHILL_KEYS = {
    "gap_seconds",
    "censored",
    "hour_bin",
    "audience",
    "hazard_h",
    "chill_candidate",
    "state",
}
CASCADE_KEYS = {
    "named_reactions",
    "cascade",
    "reaction_then_text",
    "reaction_then_edit",
    "state",
}
PLAY_KEYS = {"laugh", "echo", "play_words", "deadpan"}
ACT_KEYS = {"thanks", "apology", "support", "welcome", "echo", "evidence"}
PROF05 = {"person_share", "chat_share", "posterior", "named_counts"}


def _when(day: int, minute: int = 0) -> datetime:
    return START + timedelta(days=day, minutes=minute)


def _msg(
    sender: str | None,
    text: str,
    ext: str,
    day: int = 0,
    minute: int = 0,
    reply_to: str | None = None,
) -> dict:
    row: dict = {
        "sender": sender,
        "text": text,
        "external_id": ext,
        "sent_at": _when(day, minute),
    }
    if reply_to is not None:
        row["reply_to"] = reply_to
    return row


def _identity(session: Session, archive, person, external_id: str) -> None:
    session.add(
        ParticipantIdentity(
            participant_id=person.id,
            corpus_id=archive.corpus.id,
            platform="telegram",
            source_namespace="invented",
            external_id=external_id,
            display_name=person.display_name,
        )
    )
    session.flush()


def _archive(session: Session, *, chat_id: str = "seam-main"):
    rows = [
        _msg("Аня", "Привет, стенд сегодня живой?", "1"),
        _msg("Борис", "Ахаха, опять этот стенд.", "2", minute=1, reply_to="1"),
        _msg("Вера", "Спасибо, я проверю логи.", "3", minute=2),
        _msg("Аня", "Не согласен с этим сроком.", "4", minute=3, reply_to="2"),
        _msg(None, "Сообщение без автора про стенд.", "5", minute=4),
        _msg("Борис", "Ну ладно )", "6", minute=5),
        _msg("Вера", "Александра уже пришла.", "7", minute=6),
        _msg("Аня", "Стенд получился хорошо.", "8", minute=7, reply_to="4"),
    ]
    archive = build_tone_archive(
        session,
        people=("Аня", "Борис", "Вера", "Александра"),
        chat_id=chat_id,
        rows=rows,
    )
    _identity(session, archive, archive.participants["Аня"], "anya-1")
    _identity(session, archive, archive.participants["Борис"], "boris-1")
    _identity(session, archive, archive.participants["Вера"], "vera-1")
    _identity(session, archive, archive.participants["Александра"], "alex-1")
    session.commit()
    return archive


def test_frozen_seam_functions_and_shapes(db_session: Session) -> None:
    archive = _archive(db_session)
    corpus_id = archive.corpus.id
    snapshot_id = archive.snapshot.id
    anya = archive.participants["Аня"].id
    boris = archive.participants["Борис"].id
    message_ids = [archive.messages[key].id for key in ("1", "2", "3", "4", "6")]
    build_tone_facts(db_session, corpus_id, snapshot_id)
    run_person_resolve(db_session, corpus_id, snapshot_id)
    db_session.commit()

    expression = person_expression(db_session, corpus_id, snapshot_id, anya, limit=5)
    assert set(expression) >= {"items", "reason"}
    assert isinstance(expression["items"], list)

    acts = person_acts(db_session, corpus_id, snapshot_id, anya)
    assert set(acts) >= ACT_KEYS

    reactions = person_reactions(db_session, corpus_id, snapshot_id, anya)
    assert "reason" in reactions
    assert reactions["reason"] in {
        None,
        "too_few_uses",
        "no_difference_visible",
        "profile_off",
        "names_missing",
    }

    cues = play_cues(db_session, corpus_id, snapshot_id, message_ids)
    assert set(cues) == set(message_ids)
    for payload in cues.values():
        assert set(payload) == PLAY_KEYS
        assert "smile" not in payload
    smile_only = play_cues(
        db_session, corpus_id, snapshot_id, [archive.messages["6"].id]
    )
    assert smile_only[archive.messages["6"].id] == {
        "laugh": False,
        "echo": False,
        "play_words": False,
        "deadpan": False,
    }

    semantics = pair_semantics(db_session, corpus_id, snapshot_id, boris, anya)
    assert set(semantics) == PAIR_SEMANTICS_KEYS

    signs = pair_signs(db_session, corpus_id, snapshot_id, anya, boris)
    assert set(signs) == PAIR_SIGNS_KEYS
    cue_only = pair_signs(db_session, corpus_id, snapshot_id, anya, boris)
    assert cue_only["hard_pos"] == 0
    assert cue_only["hard_neg"] == 0

    voices = message_voices(db_session, corpus_id, snapshot_id, message_ids)
    for payload in voices.values():
        assert set(payload) == VOICE_KEYS

    frames = message_frames(db_session, corpus_id, snapshot_id, message_ids)
    assert set(frames) == set(message_ids)
    for items in frames.values():
        assert isinstance(items, list)
        for item in items:
            assert set(item) == FRAME_KEYS

    chills = reply_opportunities(db_session, corpus_id, snapshot_id, message_ids)
    for payload in chills.values():
        assert set(payload) == CHILL_KEYS

    cascade_rows = reaction_cascades(db_session, corpus_id, snapshot_id, message_ids)
    alias_rows = cascades(db_session, corpus_id, snapshot_id, message_ids)
    assert set(cascade_rows) == set(alias_rows)
    for payload in cascade_rows.values():
        assert set(payload) == CASCADE_KEYS

    events = list(mention_events(db_session, corpus_id, snapshot_id))
    for event in events:
        assert set(event) == MENTION_KEYS
        assert event["speaker_id"] is not None
        assert event["target_id"] is not None

    finding = PersonFinding(
        id=new_id(),
        corpus_id=corpus_id,
        run_id=new_id(),
        snapshot_id=snapshot_id,
        participant_id=anya,
        kind="habit",
        subject_key="стенд",
        payload={"token": "стенд"},
        state="shown",
        evidence=[],
        counter=[],
    )
    db_session.add(finding)
    db_session.commit()
    packet = challenge_packet(db_session, corpus_id, snapshot_id, finding.id)
    assert set(packet) == PACKET_KEYS
    _ = SEAM


def test_talk_id_and_activity_day_identity(db_session: Session) -> None:
    archive = _archive(db_session, chat_id="seam-talks")
    scan = scan_snapshot(db_session, archive.corpus.id, archive.snapshot.id)
    replace_message_facts(db_session, scan)
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    profile_rows = {
        row.message_id: row
        for row in db_session.scalars(
            select(PersonMessageFact).where(
                PersonMessageFact.corpus_id == archive.corpus.id,
                PersonMessageFact.snapshot_id == archive.snapshot.id,
            )
        )
    }
    tone_rows = {
        row.message_id: row
        for row in db_session.scalars(
            select(SnapshotToneFact).where(
                SnapshotToneFact.corpus_id == archive.corpus.id,
                SnapshotToneFact.snapshot_id == archive.snapshot.id,
            )
        )
    }
    shared = set(profile_rows) & set(tone_rows)
    assert shared
    assert set(profile_rows) <= set(tone_rows)
    for message_id in sorted(shared):
        assert profile_rows[message_id].talk_id == tone_rows[message_id].talk_id
        assert profile_rows[message_id].day == tone_rows[message_id].activity_day


def test_p9_off_without_tone_and_prof05_when_cards_exist(db_session: Session) -> None:
    archive = _archive(db_session, chat_id="seam-p9")
    anya = archive.participants["Аня"].id
    absent = person_p9(db_session, archive.corpus.id, archive.snapshot.id, anya)
    assert absent["state"] == "off"
    assert absent["reason"] == "tone_absent"
    rows = []
    ext = 1
    for day in range(12):
        rows.append(_msg("Аня", "ахаха стенд снова живой", str(ext), day=day, minute=0))
        first = str(ext)
        ext += 1
        rows.append(
            _msg("Борис", "Спасибо, проверю логи.", str(ext), day=day, minute=1, reply_to=first)
        )
        ext += 1
        rows.append(_msg("Аня", "ахаха ещё раз про стенд", str(ext), day=day, minute=20))
        second = str(ext)
        ext += 1
        rows.append(
            _msg("Борис", "Спасибо, стенд на месте.", str(ext), day=day, minute=21, reply_to=second)
        )
        ext += 1
        rows.append(_msg("Вера", "ахаха тоже про стенд", str(ext), day=day, minute=40))
        third = str(ext)
        ext += 1
        rows.append(
            _msg("Аня", "обычный день на стенде", str(ext), day=day, minute=41, reply_to=third)
        )
        ext += 1
        rows.append(_msg("Вера", "ахаха и тут стенд", str(ext), day=day, minute=60))
        fourth = str(ext)
        ext += 1
        rows.append(
            _msg("Борис", "обычный ответ про стенд", str(ext), day=day, minute=61, reply_to=fourth)
        )
        ext += 1
    rich = build_tone_archive(
        db_session,
        people=("Аня", "Борис", "Вера"),
        chat_id="seam-p9-rich",
        rows=rows,
    )
    build_tone_facts(db_session, rich.corpus.id, rich.snapshot.id)
    db_session.commit()
    opened = person_p9(
        db_session, rich.corpus.id, rich.snapshot.id, rich.participants["Аня"].id
    )
    expression = person_expression(
        db_session,
        rich.corpus.id,
        rich.snapshot.id,
        rich.participants["Аня"].id,
    )
    assert opened["reason"] != "tone_absent"
    assert opened["state"] == "shown"
    assert opened["items"]
    assert expression["items"]
    assert any("person_share" in item or "chat_share" in item for item in expression["items"])
    for item in opened["items"]:
        assert PROF05.isdisjoint(item)
        assert "feeling" not in item
        assert "feeling_whose" not in item
        assert "feeling_negated" not in item
    for item in opened.get("reactions") or []:
        assert PROF05.isdisjoint(item)
        assert "feeling" not in item


def test_purge_person_removes_scoped_rows_and_keeps_census(db_session: Session) -> None:
    archive = _archive(db_session, chat_id="seam-purge")
    corpus_id = archive.corpus.id
    snapshot_id = archive.snapshot.id
    boris = archive.participants["Борис"]
    anya = archive.participants["Аня"]
    build_tone_facts(db_session, corpus_id, snapshot_id)
    scan = scan_snapshot(db_session, corpus_id, snapshot_id)
    replace_message_facts(db_session, scan)
    run_person_resolve(db_session, corpus_id, snapshot_id)
    db_session.add(
        PersonProfileSettings(
            corpus_id=corpus_id,
            participant_id=boris.id,
            profile_off=False,
            local_portrait_llm=False,
            updated_at=datetime.now(UTC),
        )
    )
    finding = PersonFinding(
        id=new_id(),
        corpus_id=corpus_id,
        run_id=new_id(),
        snapshot_id=snapshot_id,
        participant_id=boris.id,
        kind="habit",
        subject_key="стенд",
        payload={"token": "стенд"},
        state="shown",
        evidence=[],
        counter=[],
    )
    db_session.add(finding)
    db_session.commit()
    challenge_packet(db_session, corpus_id, snapshot_id, finding.id)
    build_multiplex(db_session, corpus_id, snapshot_id)
    db_session.commit()
    tone_before = db_session.scalar(
        select(func.count()).select_from(SnapshotToneFact).where(
            SnapshotToneFact.corpus_id == corpus_id,
            SnapshotToneFact.snapshot_id == snapshot_id,
        )
    )
    remaining_before = db_session.scalar(
        select(func.count()).select_from(PersonMessageFact).where(
            PersonMessageFact.corpus_id == corpus_id,
            PersonMessageFact.snapshot_id == snapshot_id,
        )
    )
    purge_person(db_session, corpus_id, [boris.id])
    db_session.commit()
    assert (
        db_session.scalar(
            select(func.count()).select_from(MultiplexPairEdge).where(
                MultiplexPairEdge.corpus_id == corpus_id,
                (MultiplexPairEdge.src_id == boris.id) | (MultiplexPairEdge.dst_id == boris.id),
            )
        )
        == 0
    )
    assert (
        db_session.scalar(
            select(func.count()).select_from(MultiplexRoleSignature).where(
                MultiplexRoleSignature.participant_id == boris.id
            )
        )
        == 0
    )
    assert (
        db_session.scalar(
            select(func.count()).select_from(PersonFinding).where(
                PersonFinding.participant_id == boris.id
            )
        )
        == 0
    )
    tone_after = db_session.scalar(
        select(func.count()).select_from(SnapshotToneFact).where(
            SnapshotToneFact.corpus_id == corpus_id,
            SnapshotToneFact.snapshot_id == snapshot_id,
        )
    )
    remaining_after = db_session.scalar(
        select(func.count()).select_from(PersonMessageFact).where(
            PersonMessageFact.corpus_id == corpus_id,
            PersonMessageFact.snapshot_id == snapshot_id,
        )
    )
    assert tone_after == tone_before
    assert remaining_after == remaining_before
    leftover = person_expression(db_session, corpus_id, snapshot_id, anya.id)
    assert "items" in leftover
    remaining_identity = db_session.scalar(
        select(ParticipantIdentity).where(
            ParticipantIdentity.corpus_id == corpus_id,
            ParticipantIdentity.external_id == "anya-1",
        )
    )
    assert remaining_identity is not None
    remaining_people = {
        row.participant_id
        for row in db_session.scalars(
            select(MultiplexRoleSignature).where(
                MultiplexRoleSignature.corpus_id == corpus_id,
                MultiplexRoleSignature.snapshot_id == snapshot_id,
            )
        )
    }
    assert boris.id not in remaining_people
    assert anya.id in remaining_people


def test_cross_corpus_foreign_ids_are_typed_or_empty(db_session: Session) -> None:
    left = _archive(db_session, chat_id="seam-left")
    right = _archive(db_session, chat_id="seam-right")
    build_tone_facts(db_session, left.corpus.id, left.snapshot.id)
    db_session.commit()
    foreign_person = right.participants["Аня"].id
    local_person = left.participants["Аня"].id
    message_ids = [left.messages["1"].id]
    expression = person_expression(
        db_session, left.corpus.id, left.snapshot.id, foreign_person
    )
    assert expression["reason"] == "not_found"
    acts = person_acts(db_session, left.corpus.id, left.snapshot.id, foreign_person)
    assert acts["reason"] == "not_found"
    with pytest.raises(ValueError):
        person_reactions(db_session, left.corpus.id, left.snapshot.id, foreign_person)
    with pytest.raises(ValueError):
        pair_semantics(
            db_session, left.corpus.id, left.snapshot.id, foreign_person, local_person
        )
    leaked_signs = pair_signs(
        db_session, right.corpus.id, left.snapshot.id, local_person, foreign_person
    )
    assert leaked_signs["state"] == "unavailable"
    assert play_cues(db_session, right.corpus.id, left.snapshot.id, message_ids) == {}
    assert message_voices(db_session, right.corpus.id, left.snapshot.id, message_ids) == {}
    assert message_frames(db_session, right.corpus.id, left.snapshot.id, message_ids) == {}
    assert reply_opportunities(db_session, right.corpus.id, left.snapshot.id, message_ids) == {}
    assert reaction_cascades(db_session, right.corpus.id, left.snapshot.id, message_ids) == {}
    with pytest.raises(LookupError):
        list(mention_events(db_session, right.corpus.id, left.snapshot.id))
    finding = PersonFinding(
        id=new_id(),
        corpus_id=left.corpus.id,
        run_id=new_id(),
        snapshot_id=left.snapshot.id,
        participant_id=local_person,
        kind="habit",
        subject_key="стенд",
        payload={"token": "стенд"},
        state="shown",
        evidence=[],
        counter=[],
    )
    db_session.add(finding)
    db_session.commit()
    with pytest.raises(EpistemicScopeError):
        challenge_packet(db_session, right.corpus.id, right.snapshot.id, finding.id)
    with pytest.raises(EpistemicScopeError):
        challenge_packet(db_session, left.corpus.id, left.snapshot.id, new_id())


def test_excluded_pair_signs_are_unavailable(db_session: Session) -> None:
    archive = build_tone_archive(db_session)
    anya = archive.participants["Аня"]
    boris = archive.participants["Борис"]
    db_session.add(
        ParticipantIdentity(
            id=new_id(),
            participant_id=anya.id,
            corpus_id=archive.corpus.id,
            platform="telegram",
            source_namespace="invented",
            external_id="anya-stance",
            display_name="Аня",
        )
    )
    db_session.add(
        ExcludedPerson(external_id="anya-stance", checked_corpus_ids=[])
    )
    db_session.commit()
    signs = pair_signs(
        db_session, archive.corpus.id, archive.snapshot.id, anya.id, boris.id
    )
    assert signs["state"] == "unavailable"
    assert signs["weak_pos"] == 0


def _count_sql(session: Session, fn):
    engine = session.get_bind()
    counted = {"n": 0}

    def _before(*_args, **_kwargs) -> None:
        counted["n"] += 1

    sa_event.listen(engine, "before_cursor_execute", _before)
    try:
        result = fn()
    finally:
        sa_event.remove(engine, "before_cursor_execute", _before)
    return result, counted["n"]


def test_batch_pair_contract_parity_and_query_budget(db_session: Session) -> None:
    archive = build_tone_archive(db_session, chat_id="seam-batch")
    corpus_id, snapshot_id = archive.corpus.id, archive.snapshot.id
    people = [person.id for person in archive.participants.values()]
    reaction_ctx = build_reaction_pair_context(db_session, corpus_id, snapshot_id)
    stance_ctx = build_stance_snapshot_context(db_session, corpus_id, snapshot_id)
    batched_semantics = pair_semantics_batch(
        db_session, corpus_id, snapshot_id, context=reaction_ctx
    )
    batched_signs = pair_signs_batch(
        db_session, corpus_id, snapshot_id, context=stance_ctx
    )
    for src in people:
        for dst in people:
            if src == dst:
                continue
            standalone_sem = pair_semantics(db_session, corpus_id, snapshot_id, src, dst)
            standalone_signs = pair_signs(db_session, corpus_id, snapshot_id, src, dst)
            assert batched_semantics[(src, dst)] == standalone_sem
            assert batched_signs[(src, dst)] == standalone_signs
            assert set(standalone_sem) == PAIR_SEMANTICS_KEYS
            assert set(standalone_signs) == PAIR_SIGNS_KEYS

    def _all_pairs():
        sem_ctx = build_reaction_pair_context(db_session, corpus_id, snapshot_id)
        st_ctx = build_stance_snapshot_context(db_session, corpus_id, snapshot_id)
        pair_semantics_batch(db_session, corpus_id, snapshot_id, context=sem_ctx)
        pair_signs_batch(db_session, corpus_id, snapshot_id, context=st_ctx)

    _payload, queries = _count_sql(db_session, _all_pairs)
    assert queries <= 40, f"batch pair contract issued {queries} SQL queries"
