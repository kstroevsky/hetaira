from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from prometheus_observatory.epistemic import (
    CognitiveForcingError,
    EpistemicScopeError,
    build_challenge_packet,
    calibration_summary,
    challenge_packet,
    latest_review_status,
    record_review,
    review_history,
)
from prometheus_observatory.models import (
    ChatDictionaryEntry,
    Conversation,
    Corpus,
    CorpusSnapshot,
    ExcludedPerson,
    Message,
    MessageRevision,
    Participant,
    ParticipantIdentity,
    PersonFinding,
    PersonMeasure,
    PersonProfileSettings,
    PortraitTrial,
    ProfilePeerFactClaim,
    ProfileSelfFactClaim,
    SnapshotMessageRevision,
    new_id,
)
from prometheus_observatory.text import text_hash

REPO_SRC = Path(__file__).resolve().parents[1] / "src"
SEAM_KEYS = {
    "support",
    "contradict",
    "competing",
    "barnum_specificity",
    "split_half",
    "base_rate",
    "state",
}


def _stamp_archive(session: Session, *, name: str = "Вымышленный эпистемический") -> dict:
    corpus = Corpus(name=name, language="ru", privacy_policy="LOCAL_ONLY")
    session.add(corpus)
    session.flush()
    snapshot = CorpusSnapshot(
        corpus_id=corpus.id,
        source_hash="c" * 64,
        manifest_hash="d" * 64,
        message_count=0,
        label="epistemic-invented",
    )
    session.add(snapshot)
    conversation = Conversation(
        corpus_id=corpus.id,
        platform="telegram",
        source_namespace="invented",
        external_id=f"chat-{corpus.id[:8]}",
        title="Вымышленный чат",
    )
    session.add(conversation)
    names = ("Аня", "Борис", "Вера", "Глеб", "Дина", "Егор")
    people = {
        name: Participant(corpus_id=corpus.id, display_name=name, pseudonym=name.casefold())
        for name in names
    }
    session.add_all(people.values())
    session.flush()
    start = datetime(2024, 4, 1, 10, 0, tzinfo=UTC)
    rows: list[tuple[str | None, str, datetime]] = []
    generic = "сегодня снова стенд и обычный день"
    rare = "квазар виден только мне одному"
    speakers = list(names)
    for day in range(8):
        moment = start + timedelta(days=day, hours=1)
        for index, speaker in enumerate(speakers):
            if speaker == "Егор":
                text = rare if day % 2 == 0 else "молчу про редкое"
            else:
                text = generic if day != 3 or speaker != "Аня" else "сегодня без сервера"
            rows.append((speaker, text, moment + timedelta(minutes=index)))
        rows.append((None, "удалённый аккаунт пишет стенд", moment + timedelta(minutes=20)))
    messages: dict[str, Message] = {}
    revisions: dict[str, MessageRevision] = {}
    for index, (speaker, text, sent_at) in enumerate(rows, start=1):
        sender = people[speaker] if speaker else None
        message = Message(
            id=new_id(),
            conversation_id=conversation.id,
            external_id=str(index),
            sender_id=None if sender is None else sender.id,
            sent_at=sent_at,
            source_local_timestamp=sent_at.strftime("%Y-%m-%dT%H:%M:%S"),
            resolved_timestamp=sent_at,
            message_type="message",
            raw_metadata={},
        )
        revision = MessageRevision(
            message_id=message.id,
            text=text,
            text_hash=text_hash(text),
            language="ru",
        )
        session.add_all([message, revision])
        session.flush()
        session.add(
            SnapshotMessageRevision(
                snapshot_id=snapshot.id,
                message_id=message.id,
                revision_id=revision.id,
            )
        )
        messages[str(index)] = message
        revisions[str(index)] = revision
    snapshot.message_count = len(rows)
    session.flush()
    return {
        "corpus": corpus,
        "snapshot": snapshot,
        "conversation": conversation,
        "people": people,
        "messages": messages,
        "revisions": revisions,
        "start": start,
    }


def _finding(
    session: Session,
    archive: dict,
    *,
    person: str,
    token: str,
    kind: str = "habit",
) -> PersonFinding:
    participant = archive["people"][person]
    message = archive["messages"]["1"]
    revision = archive["revisions"]["1"]
    row = PersonFinding(
        corpus_id=archive["corpus"].id,
        run_id=new_id(),
        snapshot_id=archive["snapshot"].id,
        participant_id=participant.id,
        kind=kind,
        subject_key=token,
        payload={"token": token, "value": 1.0, "reliability": 0.9},
        state="shown",
        evidence=[
            {
                "message_id": message.id,
                "revision_id": revision.id,
                "span_start": 0,
                "span_end": min(8, len(revision.text)),
            }
        ],
        counter=[],
    )
    session.add(row)
    session.flush()
    return row


def _self_fact(session: Session, archive: dict, person: str, thing: str) -> ProfileSelfFactClaim:
    participant = archive["people"][person]
    message = next(
        msg
        for msg in archive["messages"].values()
        if msg.sender_id == participant.id
    )
    revision = archive["revisions"][message.external_id]
    row = ProfileSelfFactClaim(
        corpus_id=archive["corpus"].id,
        run_id=new_id(),
        snapshot_id=archive["snapshot"].id,
        speaker_id=participant.id,
        target_id=participant.id,
        message_id=message.id,
        revision_id=revision.id,
        span_start=0,
        span_end=min(6, len(revision.text)),
        domain="habit",
        slot="likes",
        thing_norm=thing,
        modality="asserted",
        polarity="positive",
        observed_at=archive["start"],
        state="accepted",
        rule="self-like",
        rules_version="test-v1",
    )
    session.add(row)
    session.flush()
    return row


def _peer_fact(session: Session, archive: dict, speaker: str, target: str, thing: str):
    speaker_row = archive["people"][speaker]
    target_row = archive["people"][target]
    message = next(
        msg
        for msg in archive["messages"].values()
        if msg.sender_id == speaker_row.id
    )
    revision = archive["revisions"][message.external_id]
    row = ProfilePeerFactClaim(
        corpus_id=archive["corpus"].id,
        run_id=new_id(),
        snapshot_id=archive["snapshot"].id,
        speaker_id=speaker_row.id,
        target_id=target_row.id,
        message_id=message.id,
        revision_id=revision.id,
        span_start=0,
        span_end=min(6, len(revision.text)),
        resolution_method="reply",
        resolution_confidence=0.9,
        domain="habit",
        slot="likes",
        thing_norm=thing,
        modality="asserted",
        polarity="positive",
        observed_at=archive["start"],
        state="accepted",
        rule="peer-like",
        rules_version="test-v1",
    )
    session.add(row)
    session.flush()
    return row


def _tone_card(session: Session, archive: dict, sign_key: str) -> ChatDictionaryEntry:
    message = archive["messages"]["1"]
    revision = archive["revisions"]["1"]
    row = ChatDictionaryEntry(
        corpus_id=archive["corpus"].id,
        sign_key=sign_key,
        gloss="вымышленный знак",
        evidence=[
            {
                "message_id": message.id,
                "revision_id": revision.id,
                "start_codepoint": 0,
                "end_codepoint": 4,
            }
        ],
        status="active",
    )
    session.add(row)
    session.flush()
    return row


def _digest(payload: dict) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def test_packet_generation_across_claim_sources(db_session: Session) -> None:
    archive = _stamp_archive(db_session)
    finding = _finding(db_session, archive, person="Аня", token="стенд")
    self_claim = _self_fact(db_session, archive, "Борис", "стенд")
    peer_claim = _peer_fact(db_session, archive, "Вера", "Глеб", "стенд")
    tone = _tone_card(db_session, archive, "стенд")
    db_session.commit()
    corpus_id = archive["corpus"].id
    snapshot_id = archive["snapshot"].id
    for claim_id in (finding.id, self_claim.id, peer_claim.id, tone.id):
        packet = challenge_packet(db_session, corpus_id, snapshot_id, claim_id)
        assert set(packet) == SEAM_KEYS
        assert packet["support"]
        assert packet["competing"] and len(packet["competing"]) >= 2
        contradict = packet["contradict"]
        assert contradict["status"] in {"found", "none_found"}
        assert "search_coverage" in contradict
        if contradict["status"] == "none_found":
            assert contradict["search_coverage"] >= 1
        assert packet["state"] in {"ready", "weak_evidence", "barnum_warning", "suppressed"}


def test_barnum_generic_versus_distinctive(db_session: Session) -> None:
    archive = _stamp_archive(db_session)
    generic = _finding(db_session, archive, person="Аня", token="стенд")
    distinctive = _finding(db_session, archive, person="Егор", token="квазар")
    db_session.commit()
    corpus_id = archive["corpus"].id
    snapshot_id = archive["snapshot"].id
    generic_packet = challenge_packet(db_session, corpus_id, snapshot_id, generic.id)
    distinctive_packet = challenge_packet(db_session, corpus_id, snapshot_id, distinctive.id)
    assert generic_packet["base_rate"]["rate"] > 0.50
    assert generic_packet["barnum_specificity"]["is_barnum_generic"] is True
    assert generic_packet["state"] == "barnum_warning"
    assert distinctive_packet["base_rate"]["rate"] <= 0.50
    assert distinctive_packet["barnum_specificity"]["is_barnum_generic"] is False
    assert distinctive_packet["barnum_specificity"]["score"] >= 0.35


def test_split_half_and_base_rate(db_session: Session) -> None:
    archive = _stamp_archive(db_session)
    finding = _finding(db_session, archive, person="Борис", token="стенд")
    db_session.commit()
    packet = challenge_packet(
        db_session, archive["corpus"].id, archive["snapshot"].id, finding.id
    )
    halves = packet["split_half"]
    assert halves["n_early"] >= 1
    assert halves["n_late"] >= 1
    assert 0.0 <= halves["score"] <= 1.0
    base = packet["base_rate"]
    assert base["n_active"] == 6
    assert 0.0 <= base["rate"] <= 1.0
    assert base["excluded_null_sender"] is True
    assert base["excluded_profile_off"] is True


def test_seam_return_keys_from_package(db_session: Session) -> None:
    archive = _stamp_archive(db_session)
    finding = _finding(db_session, archive, person="Вера", token="стенд")
    db_session.commit()
    import prometheus_observatory.epistemic as epistemic

    packet = epistemic.challenge_packet(
        db_session, archive["corpus"].id, archive["snapshot"].id, finding.id
    )
    assert set(packet) == SEAM_KEYS
    assert "score" in packet["barnum_specificity"]
    assert "is_barnum_generic" in packet["barnum_specificity"]


def test_cognitive_forcing_blocks_premature_accept(db_session: Session) -> None:
    archive = _stamp_archive(db_session)
    finding = _finding(db_session, archive, person="Аня", token="стенд")
    db_session.commit()
    built = build_challenge_packet(
        db_session, archive["corpus"].id, archive["snapshot"].id, finding.id
    )
    db_session.commit()
    packet_id = built["packet_id"]
    with pytest.raises(CognitiveForcingError):
        record_review(
            db_session,
            archive["corpus"].id,
            archive["snapshot"].id,
            packet_id,
            "accept",
            contradictions_viewed=False,
            competing_considered=True,
            rationale="видел только поддержку",
        )
    with pytest.raises(CognitiveForcingError):
        record_review(
            db_session,
            archive["corpus"].id,
            archive["snapshot"].id,
            packet_id,
            "accept",
            contradictions_viewed=True,
            competing_considered=True,
            rationale="",
        )
    row = record_review(
        db_session,
        archive["corpus"].id,
        archive["snapshot"].id,
        packet_id,
        "accept",
        contradictions_viewed=True,
        competing_considered=True,
        rationale="контрпримеры и конкурирующие объяснения просмотрены",
        actor="owner",
    )
    db_session.commit()
    assert row.action == "accept"
    history = review_history(
        db_session, archive["corpus"].id, archive["snapshot"].id, packet_id
    )
    assert len(history) == 1
    latest = latest_review_status(
        db_session, archive["corpus"].id, archive["snapshot"].id, packet_id
    )
    assert latest["action"] == "accept"
    summary = calibration_summary(db_session, archive["corpus"].id, archive["snapshot"].id)
    assert summary["n_packets"] >= 1
    assert summary["acceptance_rate"] == 1.0


def test_profile_off_and_reserved_suppression(db_session: Session) -> None:
    archive = _stamp_archive(db_session)
    off_finding = _finding(db_session, archive, person="Дина", token="стенд")
    reserved_finding = _finding(db_session, archive, person="Глеб", token="стенд")
    db_session.add(
        PersonProfileSettings(
            corpus_id=archive["corpus"].id,
            participant_id=archive["people"]["Дина"].id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=datetime.now(UTC),
        )
    )
    db_session.add(
        PortraitTrial(
            corpus_id=archive["corpus"].id,
            run_id=new_id(),
            snapshot_id=archive["snapshot"].id,
            participant_id=archive["people"]["Глеб"].id,
            state="reserved",
            with_topics=False,
        )
    )
    db_session.commit()
    off_packet = challenge_packet(
        db_session, archive["corpus"].id, archive["snapshot"].id, off_finding.id
    )
    reserved_packet = challenge_packet(
        db_session, archive["corpus"].id, archive["snapshot"].id, reserved_finding.id
    )
    assert off_packet["state"] == "suppressed"
    assert reserved_packet["state"] == "suppressed"
    assert off_packet["support"] == []
    visible = _finding(db_session, archive, person="Аня", token="стенд")
    db_session.commit()
    visible_packet = challenge_packet(
        db_session, archive["corpus"].id, archive["snapshot"].id, visible.id
    )
    assert visible_packet["base_rate"]["n_active"] == 4
    reserved_id = archive["people"]["Глеб"].id
    assert reserved_id not in set(visible_packet["base_rate"]["fitting_ids"])


def test_null_sender_excluded_from_base_rate(db_session: Session) -> None:
    archive = _stamp_archive(db_session)
    finding = _finding(db_session, archive, person="Аня", token="стенд")
    db_session.commit()
    packet = challenge_packet(
        db_session, archive["corpus"].id, archive["snapshot"].id, finding.id
    )
    assert packet["base_rate"]["n_active"] == 6
    fitting = set(packet["base_rate"]["fitting_ids"])
    assert None not in fitting
    assert archive["people"]["Аня"].id in fitting or packet["base_rate"]["n_fit"] >= 1


def test_cross_corpus_isolation(db_session: Session) -> None:
    first = _stamp_archive(db_session, name="Первый корпус")
    second = _stamp_archive(db_session, name="Второй корпус")
    finding = _finding(db_session, first, person="Аня", token="стенд")
    db_session.commit()
    with pytest.raises(EpistemicScopeError):
        challenge_packet(
            db_session, second["corpus"].id, second["snapshot"].id, finding.id
        )
    with pytest.raises((EpistemicScopeError, ValueError)):
        challenge_packet(
            db_session, first["corpus"].id, second["snapshot"].id, finding.id
        )


def test_pythonhashseed_determinism(db_session: Session, tmp_path: Path) -> None:
    archive = _stamp_archive(db_session)
    finding = _finding(db_session, archive, person="Егор", token="квазар")
    db_session.commit()
    packet = challenge_packet(
        db_session, archive["corpus"].id, archive["snapshot"].id, finding.id
    )
    db_session.commit()
    first = _digest(packet)
    again = challenge_packet(
        db_session, archive["corpus"].id, archive["snapshot"].id, finding.id
    )
    db_session.commit()
    assert _digest(again) == first
    bind = db_session.get_bind()
    source_db = Path(str(bind.url.database))
    if bind.dialect.name == "sqlite":
        db_session.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
    db_session.close()
    digests = []
    for seed in ("0", "1", "2"):
        copy_db = tmp_path / f"seed_{seed}.db"
        shutil.copy2(source_db, copy_db)
        db_url = f"sqlite:///{copy_db}"
        script = (
            "import hashlib, json\n"
            "from sqlalchemy import create_engine\n"
            "from sqlalchemy.orm import Session\n"
            "from prometheus_observatory.epistemic import challenge_packet\n"
            f"engine = create_engine({db_url!r})\n"
            "with Session(engine) as session:\n"
            "    packet = challenge_packet(\n"
            f"        session, {archive['corpus'].id!r}, {archive['snapshot'].id!r},"
            f" {finding.id!r}\n"
            "    )\n"
            "    session.commit()\n"
            "    encoded = json.dumps(packet, ensure_ascii=False, sort_keys=True, default=str)\n"
            "    print(hashlib.sha256(encoded.encode('utf-8')).hexdigest())\n"
        )
        env = os.environ.copy()
        env["PYTHONHASHSEED"] = seed
        env["PYTHONPATH"] = str(REPO_SRC)
        completed = subprocess.run(
            [sys.executable, "-c", script],
            check=True,
            capture_output=True,
            text=True,
            env=env,
        )
        digests.append(completed.stdout.strip())
    assert digests[0] == digests[1] == digests[2] == first


def test_reserved_packet_redacts_person_metrics(db_session: Session) -> None:
    archive = _stamp_archive(db_session)
    reserved_finding = _finding(db_session, archive, person="Глеб", token="стенд")
    db_session.add(
        PortraitTrial(
            corpus_id=archive["corpus"].id,
            run_id=new_id(),
            snapshot_id=archive["snapshot"].id,
            participant_id=archive["people"]["Глеб"].id,
            state="reserved",
            with_topics=False,
        )
    )
    db_session.commit()
    packet = challenge_packet(
        db_session, archive["corpus"].id, archive["snapshot"].id, reserved_finding.id
    )
    reserved_id = archive["people"]["Глеб"].id
    assert packet["state"] == "suppressed"
    assert packet["support"] == []
    assert packet["split_half"]["n_early"] == 0
    assert packet["split_half"]["n_late"] == 0
    assert packet["barnum_specificity"]["claim_value"] is None
    assert packet["barnum_specificity"]["score"] is None
    assert packet["base_rate"]["n_active"] == 0
    assert reserved_id not in set(packet["base_rate"]["fitting_ids"])
    assert packet["base_rate"]["fitting_ids"] == []


def test_missing_reliability_fails_closed(db_session: Session) -> None:
    archive = _stamp_archive(db_session)
    finding = _finding(db_session, archive, person="Егор", token="квазар")
    finding.payload = {"token": "квазар", "value": 1.0}
    db_session.commit()
    packet = challenge_packet(
        db_session, archive["corpus"].id, archive["snapshot"].id, finding.id
    )
    assert packet["barnum_specificity"]["reliability_gate"] == 0.0
    assert packet["barnum_specificity"]["score"] == 0.0
    assert packet["state"] != "ready"
    self_claim = _self_fact(db_session, archive, "Егор", "квазар")
    db_session.commit()
    self_packet = challenge_packet(
        db_session, archive["corpus"].id, archive["snapshot"].id, self_claim.id
    )
    assert self_packet["barnum_specificity"]["reliability_gate"] == 0.0
    assert self_packet["state"] != "ready"


def test_mislabeled_counter_does_not_hide_contradiction(db_session: Session) -> None:
    archive = _stamp_archive(db_session)
    finding = _finding(db_session, archive, person="Аня", token="стенд")
    fitting = archive["messages"]["1"]
    fitting_rev = archive["revisions"]["1"]
    finding.counter = [
        {
            "message_id": fitting.id,
            "revision_id": fitting_rev.id,
            "span_start": 0,
            "span_end": 8,
        }
    ]
    db_session.commit()
    packet = challenge_packet(
        db_session, archive["corpus"].id, archive["snapshot"].id, finding.id
    )
    contradict = packet["contradict"]
    assert contradict["status"] == "found"
    assert contradict["search_coverage"] >= 1
    span_ids = {row["message_id"] for row in contradict["spans"]}
    assert fitting.id not in span_ids
    counter_texts = []
    for row in contradict["spans"]:
        revision = next(
            rev
            for rev in archive["revisions"].values()
            if rev.id == row["revision_id"]
        )
        counter_texts.append(revision.text)
    assert any("стенд" not in text for text in counter_texts)


def test_person_measure_uses_same_metric_units(db_session: Session) -> None:
    archive = _stamp_archive(db_session)
    run_id = new_id()
    target = archive["people"]["Аня"]
    measure = PersonMeasure(
        corpus_id=archive["corpus"].id,
        run_id=run_id,
        snapshot_id=archive["snapshot"].id,
        participant_id=target.id,
        measure="msgs_per_day",
        period="all",
        value=12.0,
        reliability=0.9,
        state="shown",
        group_median=4.0,
        group_q1=3.0,
        group_q3=5.0,
        evidence=[],
        counter=[],
    )
    db_session.add(measure)
    for name, value in (("Борис", 4.0), ("Вера", 3.5), ("Глеб", 4.5), ("Дина", 5.0)):
        db_session.add(
            PersonMeasure(
                corpus_id=archive["corpus"].id,
                run_id=run_id,
                snapshot_id=archive["snapshot"].id,
                participant_id=archive["people"][name].id,
                measure="msgs_per_day",
                period="all",
                value=value,
                reliability=0.85,
                state="shown",
                evidence=[],
                counter=[],
            )
        )
    db_session.commit()
    packet = challenge_packet(
        db_session, archive["corpus"].id, archive["snapshot"].id, measure.id
    )
    specificity = packet["barnum_specificity"]
    assert specificity["claim_value"] == 12.0
    assert specificity["community_median"] is not None
    assert specificity["community_median"] < 12.0
    assert specificity["score"] < 1_000_000
    assert packet["base_rate"]["metric_key"] == "msgs_per_day"


def test_tone_packet_rebuilds_for_later_snapshot(db_session: Session) -> None:
    archive = _stamp_archive(db_session)
    tone = _tone_card(db_session, archive, "стенд")
    db_session.commit()
    first = build_challenge_packet(
        db_session, archive["corpus"].id, archive["snapshot"].id, tone.id
    )
    db_session.commit()
    snapshot2 = CorpusSnapshot(
        corpus_id=archive["corpus"].id,
        source_hash="e" * 64,
        manifest_hash="f" * 64,
        message_count=archive["snapshot"].message_count,
        label="epistemic-invented-2",
    )
    db_session.add(snapshot2)
    db_session.flush()
    for message in archive["messages"].values():
        revision = archive["revisions"][message.external_id]
        db_session.add(
            SnapshotMessageRevision(
                snapshot_id=snapshot2.id,
                message_id=message.id,
                revision_id=revision.id,
            )
        )
    db_session.commit()
    second = challenge_packet(
        db_session, archive["corpus"].id, snapshot2.id, tone.id
    )
    assert set(second) == SEAM_KEYS
    rebuilt = build_challenge_packet(
        db_session, archive["corpus"].id, snapshot2.id, tone.id
    )
    assert rebuilt["packet_id"] == first["packet_id"]
    other = _stamp_archive(db_session, name="Чужой корпус")
    db_session.commit()
    with pytest.raises(EpistemicScopeError):
        challenge_packet(db_session, other["corpus"].id, other["snapshot"].id, tone.id)


def test_profile_off_redacts_claim_value(db_session: Session) -> None:
    archive = _stamp_archive(db_session)
    finding = _finding(db_session, archive, person="Дина", token="стенд")
    db_session.add(
        PersonProfileSettings(
            corpus_id=archive["corpus"].id,
            participant_id=archive["people"]["Дина"].id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=datetime.now(UTC),
        )
    )
    db_session.commit()
    packet = challenge_packet(
        db_session, archive["corpus"].id, archive["snapshot"].id, finding.id
    )
    assert packet["state"] == "suppressed"
    assert packet["barnum_specificity"]["claim_value"] is None
    assert packet["barnum_specificity"]["score"] is None
    assert packet["split_half"]["n_early"] == 0
    assert packet["support"] == []


def test_excluded_participant_packet_is_suppressed(db_session: Session) -> None:
    archive = _stamp_archive(db_session)
    finding = _finding(db_session, archive, person="Дина", token="стенд")
    person = archive["people"]["Дина"]
    db_session.add(
        ParticipantIdentity(
            participant_id=person.id,
            corpus_id=archive["corpus"].id,
            platform="telegram",
            source_namespace="invented",
            external_id="user9001",
            display_name=person.display_name,
        )
    )
    db_session.add(
        ExcludedPerson(id=new_id(), external_id="user9001", checked_corpus_ids=[])
    )
    db_session.commit()
    packet = build_challenge_packet(
        db_session, archive["corpus"].id, archive["snapshot"].id, finding.id
    )
    assert packet["state"] == "suppressed"
    assert packet["support"] == []
    assert packet["support_n"] == 0
