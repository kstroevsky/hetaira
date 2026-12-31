"""Invented CPIE fixtures for ID-1..ID-18. No private export text."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session
from tone_archive import build_tone_archive

from prometheus_observatory.models import (
    CorpusSnapshot,
    IdentityMergeCandidate,
    MessageRevision,
    ParticipantAccountLink,
    PersonProfileSettings,
    ProfileAliasDiscovery,
    ProfileDisambiguationQueue,
    ProfileMentionResolution,
    ProfileNilCluster,
    SnapshotMessageRevision,
    new_id,
    now_utc,
)
from prometheus_observatory.person_profiles.person_resolver import (
    _known_gender,
    detect_mentions,
    mask_non_own,
    person_target_counts,
    resolve_disambiguation_item,
    run_person_resolve,
)
from prometheus_observatory.person_profiles.person_resolver import (
    mention_events as resolver_mention_events,
)
from prometheus_observatory.profiles.resolver import mention_events
from prometheus_observatory.text import text_hash

SEAM_KEYS = {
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


def _when(day: int, minute: int = 0) -> datetime:
    return datetime(2024, 4, 1, 12, 0, tzinfo=UTC) + timedelta(days=day, minutes=minute)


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


def _run(session: Session, archive) -> dict:
    summary = run_person_resolve(session, archive.corpus.id, archive.snapshot.id)
    session.commit()
    return summary


def _resolutions(session: Session, archive, surface: str | None = None):
    stmt = select(ProfileMentionResolution).where(
        ProfileMentionResolution.corpus_id == archive.corpus.id,
        ProfileMentionResolution.snapshot_id == archive.snapshot.id,
    )
    if surface is not None:
        stmt = stmt.where(ProfileMentionResolution.surface_nfc == surface)
    return list(session.scalars(stmt.order_by(ProfileMentionResolution.span_start)))


def test_id1_sasha_prishla_does_not_bind_male(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Александр", "Александра", "Борис"),
        chat_id="cpie-id1",
        rows=[
            _msg("Александр", "Я на месте.", "1"),
            _msg("Александра", "Я тоже здесь.", "2", minute=1),
            _msg("Борис", "Саша пришла рано.", "3", minute=2),
        ],
    )
    _run(db_session, archive)
    rows = _resolutions(db_session, archive, "Саша")
    assert rows
    male = archive.participants["Александр"].id
    female = archive.participants["Александра"].id
    assert all(row.target_participant_id != male for row in rows)
    decided = [row for row in rows if row.decision == "resolved_member"]
    assert decided
    assert all(row.target_participant_id == female for row in decided)
    assert all(row.decision != "external_person" for row in rows)


def test_sasha_talk_context_resolves_recent_speaker(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Александр", "Александра", "Борис"),
        chat_id="cpie-sasha-context",
        rows=[
            _msg("Александра", "Давно не писала.", "1"),
            _msg("Александр", "Я только что вернулся.", "2", minute=40),
            _msg("Александр", "Могу ответить сейчас.", "3", minute=41),
            _msg("Борис", "Саша, ты ещё тут?", "4", minute=42),
        ],
    )
    _run(db_session, archive)
    rows = _resolutions(db_session, archive, "Саша")
    assert rows
    male = archive.participants["Александр"].id
    assert any(
        row.decision == "resolved_member" and row.target_participant_id == male
        for row in rows
    )


def test_sasha_equal_activity_abstains_and_queues(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Александр", "Александра", "Борис"),
        chat_id="cpie-sasha-equal",
        rows=[
            _msg("Александр", "Пишу почти сразу.", "1", minute=10),
            _msg("Александра", "И я пишу почти сразу.", "2", minute=11),
            _msg("Борис", "Саша, ответь пожалуйста.", "3", minute=12),
        ],
    )
    _run(db_session, archive)
    rows = _resolutions(db_session, archive, "Саша")
    assert rows
    assert all(row.decision == "ambiguous" for row in rows)
    queue = list(
        db_session.scalars(
            select(ProfileDisambiguationQueue).where(
                ProfileDisambiguationQueue.corpus_id == archive.corpus.id,
                ProfileDisambiguationQueue.snapshot_id == archive.snapshot.id,
                ProfileDisambiguationQueue.surface_nfc == "Саша",
            )
        )
    )
    assert queue
    assert queue[0].status == "open"


def test_id2_kinship_mama_sasha_is_nil(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Александра", "Борис"),
        chat_id="cpie-id2",
        rows=[
            _msg("Александра", "Я в чате.", "1"),
            _msg("Борис", "моя мама Саша звонила.", "2", minute=1),
        ],
    )
    _run(db_session, archive)
    member = archive.participants["Александра"].id
    sasha = _resolutions(db_session, archive, "Саша")
    assert sasha
    assert all(row.target_participant_id != member for row in sasha)
    clusters = list(
        db_session.scalars(
            select(ProfileNilCluster).where(
                ProfileNilCluster.corpus_id == archive.corpus.id,
                ProfileNilCluster.snapshot_id == archive.snapshot.id,
            )
        )
    )
    assert clusters
    events = list(mention_events(db_session, archive.corpus.id, archive.snapshot.id))
    stolen = [
        event
        for event in events
        if event["target_id"] == member and event["message_id"] == sasha[0].message_id
    ]
    assert stolen == []


def test_id3_cross_speaker_hypocoristics(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Александр", "Анна", "Борис"),
        chat_id="cpie-id3",
        rows=[
            _msg("Александр", "Я Саня, слушаю.", "1"),
            _msg("Анна", "Саня, привет.", "2", minute=1),
            _msg("Борис", "Шурик уже здесь.", "3", minute=2),
        ],
    )
    _run(db_session, archive)
    target = archive.participants["Александр"].id
    sanya = [
        row
        for row in _resolutions(db_session, archive, "Саня")
        if row.speaker_id != target
    ]
    shurik = _resolutions(db_session, archive, "Шурик")
    assert sanya and shurik
    assert all(
        row.target_participant_id == target
        for row in sanya
        if row.decision == "resolved_member"
    )
    assert all(
        row.target_participant_id == target
        for row in shurik
        if row.decision == "resolved_member"
    )


def test_id4_bro_two_dyads_not_majority(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Анна", "Борис", "Вера", "Глеб"),
        chat_id="cpie-id4",
        rows=[
            _msg("Анна", "бро, ты где?", "1"),
            _msg("Борис", "тут", "2", minute=1, reply_to="1"),
            _msg("Вера", "бро, ответь.", "3", minute=2),
            _msg("Глеб", "отвечаю", "4", minute=3, reply_to="3"),
            _msg("Анна", "бро снова тут?", "5", day=1),
        ],
    )
    _run(db_session, archive)
    rows = _resolutions(db_session, archive, "бро")
    majority = archive.participants["Борис"].id
    assert all(
        row.target_participant_id != majority or row.decision != "resolved_member"
        for row in rows
    )
    discoveries = list(
        db_session.scalars(
            select(ProfileAliasDiscovery).where(
                ProfileAliasDiscovery.corpus_id == archive.corpus.id,
                ProfileAliasDiscovery.snapshot_id == archive.snapshot.id,
            )
        )
    )
    assert all(item.status == "pending" for item in discoveries)


def test_id5_nickname_one_joke_does_not_bind(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Анна", "Борис"),
        chat_id="cpie-id5",
        rows=[
            _msg("Анна", "рыжий опять шутит.", "1"),
            _msg("Борис", "это я", "2", minute=1, reply_to="1"),
        ],
    )
    _run(db_session, archive)
    rows = _resolutions(db_session, archive, "рыжий")
    assert rows
    assert all(row.decision != "resolved_member" for row in rows)
    discoveries = list(
        db_session.scalars(
            select(ProfileAliasDiscovery).where(
                ProfileAliasDiscovery.corpus_id == archive.corpus.id,
                ProfileAliasDiscovery.snapshot_id == archive.snapshot.id,
                ProfileAliasDiscovery.surface_nfc == "рыжий",
            )
        )
    )
    assert all(item.status == "pending" for item in discoveries)


def test_id6_and_gender_lock_and_yo(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Алексей", "Евгений", "Евгения", "Валентин", "Валентина", "Олег"),
        chat_id="cpie-gender-yo",
        rows=[
            _msg("Алексей", "Я Лёша.", "1"),
            _msg("Евгений", "Я Евгений.", "2", minute=1),
            _msg("Евгения", "Я Евгения.", "3", minute=2),
            _msg("Валентин", "Я Валентин.", "4", minute=3),
            _msg("Валентина", "Я Валентина.", "5", minute=4),
            _msg("Олег", "Лёша пришёл.", "6", minute=5),
            _msg("Олег", "Леша написал иначе.", "7", minute=6),
            _msg("Олег", "Женя пришла.", "8", minute=7),
            _msg("Олег", "Валя пришёл.", "9", minute=8),
            _msg("Олег", "Евгений ответил.", "10", minute=9),
            _msg("Олег", "Евгения ответила.", "11", minute=10),
        ],
    )
    _run(db_session, archive)
    alex = archive.participants["Алексей"].id
    lesha = _resolutions(db_session, archive, "Лёша")
    lesha_plain = _resolutions(db_session, archive, "Леша")
    assert lesha
    assert any(
        row.target_participant_id == alex
        for row in lesha
        if row.decision == "resolved_member"
    )
    assert all(row.target_participant_id != alex for row in lesha_plain)

    evg_m = archive.participants["Евгений"].id
    evg_f = archive.participants["Евгения"].id
    zhenya = _resolutions(db_session, archive, "Женя")
    assert zhenya
    assert all(row.target_participant_id != evg_m for row in zhenya)
    decided = [row for row in zhenya if row.decision == "resolved_member"]
    assert decided
    assert all(row.target_participant_id == evg_f for row in decided)
    assert all(row.decision != "external_person" for row in zhenya)

    val_m = archive.participants["Валентин"].id
    val_f = archive.participants["Валентина"].id
    valya = _resolutions(db_session, archive, "Валя")
    assert valya
    assert all(row.target_participant_id != val_f for row in valya)
    decided_v = [row for row in valya if row.decision == "resolved_member"]
    assert decided_v
    assert all(row.target_participant_id == val_m for row in decided_v)

    assert any(
        row.target_participant_id == evg_m
        for row in _resolutions(db_session, archive, "Евгений")
        if row.decision == "resolved_member"
    )
    assert any(
        row.target_participant_id == evg_f
        for row in _resolutions(db_session, archive, "Евгения")
        if row.decision == "resolved_member"
    )


def test_id7_id8_pronoun_and_zero_stay_queued(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Анна", "Вера", "Борис"),
        chat_id="cpie-id7-8",
        rows=[
            _msg("Анна", "Я тут.", "1"),
            _msg("Вера", "И я тут.", "2", minute=1),
            _msg("Борис", "она уже ответила.", "3", minute=2),
            _msg("Борис", "пришёл поздно", "4", minute=3, reply_to="1"),
        ],
    )
    _run(db_session, archive)
    pronouns = _resolutions(db_session, archive, "она")
    assert pronouns
    assert all(row.decision != "resolved_member" for row in pronouns)
    zeros = [
        row for row in _resolutions(db_session, archive) if row.mention_kind == "zero"
    ]
    assert all(row.decision != "resolved_member" for row in zeros)
    events = list(mention_events(db_session, archive.corpus.id, archive.snapshot.id))
    assert all(event["method"] not in {"pronoun", "zero"} for event in events)


def test_id9_id16_holdout_and_no_fact_cycle(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Александр", "Борис"),
        chat_id="cpie-id9",
        rows=[
            _msg("Александр", "Я живу у реки.", "1"),
            _msg("Борис", "Саня тоже у реки.", "2", day=1),
            _msg("Борис", "Саня снова писал.", "3", day=2),
        ],
    )
    summary = _run(db_session, archive)
    assert "holdout_log_loss" in summary
    events = list(mention_events(db_session, archive.corpus.id, archive.snapshot.id))
    blob = json.dumps(events, ensure_ascii=False)
    assert "живу у реки" not in blob


def test_id10_putin_not_member(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Анна", "Борис"),
        chat_id="cpie-id10",
        rows=[
            _msg("Анна", "Я смотрела новости.", "1"),
            _msg("Борис", "Путин выступил.", "2", minute=1),
            _msg("Анна", "Путин снова в эфире.", "3", day=1),
        ],
    )
    _run(db_session, archive)
    members = {archive.participants["Анна"].id, archive.participants["Борис"].id}
    rows = _resolutions(db_session, archive, "Путин")
    assert rows
    assert all(row.target_participant_id not in members for row in rows)
    clusters = list(
        db_session.scalars(
            select(ProfileNilCluster).where(
                ProfileNilCluster.corpus_id == archive.corpus.id,
                ProfileNilCluster.label_nfc == "Путин",
            )
        )
    )
    assert clusters


def test_id11_layout_typo_not_hard_match(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Александр", "Борис"),
        chat_id="cpie-id11",
        rows=[
            _msg("Александр", "Я тут.", "1"),
            _msg("Борис", "Cfif привет.", "2", minute=1),
        ],
    )
    _run(db_session, archive)
    rows = _resolutions(db_session, archive, "Cfif")
    assert rows
    assert all(row.method != "hard_filter" for row in rows)
    assert all(
        row.decision != "resolved_member" or row.method != "alias_exact" for row in rows
    )


def test_nil_cluster_repeated_outsider(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Анна", "Борис"),
        chat_id="cpie-nil-outsider",
        rows=[
            _msg("Анна", "Я дома.", "1"),
            _msg("Борис", "Глафира из другого круга писала.", "2", minute=1),
            _msg("Анна", "Глафира опять спрашивала.", "3", day=1),
        ],
    )
    _run(db_session, archive)
    members = {archive.participants["Анна"].id, archive.participants["Борис"].id}
    rows = _resolutions(db_session, archive, "Глафира")
    assert len(rows) >= 2
    assert all(row.target_participant_id not in members for row in rows)
    clusters = list(
        db_session.scalars(
            select(ProfileNilCluster).where(
                ProfileNilCluster.corpus_id == archive.corpus.id,
                ProfileNilCluster.snapshot_id == archive.snapshot.id,
                ProfileNilCluster.label_nfc == "Глафира",
            )
        )
    )
    assert len(clusters) == 1
    evidence = clusters[0].evidence_message_ids or []
    assert len(evidence) >= 2


def test_id12_merge_candidates_stay_pending(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Иван Петров", "Иван П.", "Борис"),
        chat_id="cpie-id12",
        rows=[
            _msg("Иван Петров", "Пишу тем же слогом каждый день.", "1"),
            _msg("Иван П.", "Пишу тем же слогом каждый день.", "2", minute=1),
            _msg("Борис", "новый акк появился без пояснения стиля.", "3", minute=2),
        ],
    )
    _run(db_session, archive)
    merges = list(
        db_session.scalars(
            select(IdentityMergeCandidate).where(
                IdentityMergeCandidate.corpus_id == archive.corpus.id,
                IdentityMergeCandidate.snapshot_id == archive.snapshot.id,
            )
        )
    )
    assert merges
    assert all(item.status == "pending" for item in merges)
    boris = archive.participants["Борис"].id
    declared_boris = [
        item
        for item in merges
        if boris in {item.participant_a_id, item.participant_b_id}
        and "explicit_declaration" in (item.channels_json or [])
    ]
    assert declared_boris == []
    links = list(
        db_session.scalars(
            select(ParticipantAccountLink).where(
                ParticipantAccountLink.corpus_id == archive.corpus.id
            )
        )
    )
    assert links == []


def test_id13_deleted_account_not_bulk_bound(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Анна", "Борис"),
        chat_id="cpie-id13",
        rows=[
            _msg("Анна", "Я тут.", "1"),
            _msg(None, "Deleted Account пишет Саша.", "2", minute=1),
            _msg(None, "Ещё одно без автора.", "3", minute=2),
            _msg("Борис", "Саня на связи.", "4", minute=3),
        ],
    )
    _run(db_session, archive)
    events = list(mention_events(db_session, archive.corpus.id, archive.snapshot.id))
    assert all(event["speaker_id"] is not None for event in events)
    counts = person_target_counts(db_session, archive.corpus.id, archive.snapshot.id)
    assert all(isinstance(key, str) for key in counts)
    merges = list(
        db_session.scalars(
            select(IdentityMergeCandidate).where(
                IdentityMergeCandidate.corpus_id == archive.corpus.id
            )
        )
    )
    assert merges == []


def test_id14_unresolved_speaker_excluded_from_counts(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Александр", "Борис"),
        chat_id="cpie-id14",
        rows=[
            _msg("Александр", "Я тут.", "1"),
            _msg(None, "Саня, ответь.", "2", minute=1),
            _msg("Борис", "Саня уже ответил.", "3", minute=2),
        ],
    )
    _run(db_session, archive)
    events = list(mention_events(db_session, archive.corpus.id, archive.snapshot.id))
    assert events
    assert all(event["speaker_id"] is not None for event in events)
    null_rows = [
        row for row in _resolutions(db_session, archive, "Саня") if row.speaker_id is None
    ]
    assert null_rows
    counted_messages = {event["message_id"] for event in events}
    assert all(row.message_id not in counted_messages for row in null_rows)


def test_id15_cross_snapshot_uses_pinned_revision(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Александр", "Борис"),
        chat_id="cpie-id15",
        rows=[
            _msg("Александр", "Я тут.", "1"),
            _msg("Борис", "Саня, привет.", "2", minute=1),
        ],
    )
    old_snapshot = archive.snapshot
    _run(db_session, archive)
    old_events = list(mention_events(db_session, archive.corpus.id, old_snapshot.id))
    message = archive.messages["2"]
    new_text = "Совсем другой текст без имени."
    new_revision = MessageRevision(
        message_id=message.id,
        revision_number=2,
        text=new_text,
        text_hash=text_hash(new_text),
        language="ru",
        revision_kind="edit",
    )
    db_session.add(new_revision)
    db_session.flush()
    newer = CorpusSnapshot(
        corpus_id=archive.corpus.id,
        source_hash="c" * 64,
        manifest_hash="d" * 64,
        message_count=2,
        label="later",
        parent_snapshot_id=old_snapshot.id,
    )
    db_session.add(newer)
    db_session.flush()
    db_session.add(
        SnapshotMessageRevision(
            snapshot_id=newer.id,
            message_id=archive.messages["1"].id,
            revision_id=archive.revisions["1"].id,
        )
    )
    db_session.add(
        SnapshotMessageRevision(
            snapshot_id=newer.id,
            message_id=message.id,
            revision_id=new_revision.id,
        )
    )
    db_session.commit()
    run_person_resolve(db_session, archive.corpus.id, newer.id)
    db_session.commit()
    pinned = list(mention_events(db_session, archive.corpus.id, old_snapshot.id))
    assert pinned == old_events
    later = list(mention_events(db_session, archive.corpus.id, newer.id))
    assert all(
        event["revision_id"] != new_revision.id or event["span_end"] == 0
        for event in later
    )
    old_revision_ids = {event["revision_id"] for event in pinned}
    assert archive.revisions["2"].id in old_revision_ids


def test_id17_owner_confirm_does_not_show_facts(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Александр", "Александра", "Борис"),
        chat_id="cpie-id17",
        rows=[
            _msg("Александр", "Пишу почти сразу.", "1", minute=10),
            _msg("Александра", "И я пишу почти сразу.", "2", minute=11),
            _msg("Борис", "Саша, ответь пожалуйста.", "3", minute=12),
        ],
    )
    _run(db_session, archive)
    queue = db_session.scalars(
        select(ProfileDisambiguationQueue).where(
            ProfileDisambiguationQueue.corpus_id == archive.corpus.id,
            ProfileDisambiguationQueue.snapshot_id == archive.snapshot.id,
            ProfileDisambiguationQueue.status == "open",
        )
    ).first()
    assert queue is not None
    result = resolve_disambiguation_item(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        queue.id,
        kind="member",
        target_id=archive.participants["Александр"].id,
        actor="owner",
    )
    db_session.commit()
    assert result["facts_shown"] is False
    assert result["status"] == "decided"
    events = list(mention_events(db_session, archive.corpus.id, archive.snapshot.id))
    male = archive.participants["Александр"].id
    assert any(event["target_id"] == male for event in events)


def test_id18_llm_offline_does_not_crash(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Александр", "Александра", "Борис"),
        chat_id="cpie-id18",
        rows=[
            _msg("Александр", "Пишу почти сразу.", "1", minute=10),
            _msg("Александра", "И я пишу почти сразу.", "2", minute=11),
            _msg("Борис", "Саша, кто свободен?", "3", minute=12),
        ],
    )
    summary = _run(db_session, archive)
    assert summary["llm_reranker"] == "offline"
    rows = _resolutions(db_session, archive, "Саша")
    assert rows
    assert all(row.decision == "ambiguous" for row in rows)


def test_mention_events_seam_keys_and_codepoint_spans(db_session: Session) -> None:
    text = "Саня, зайди в кабинет."
    archive = build_tone_archive(
        db_session,
        people=("Александр", "Борис"),
        chat_id="cpie-seam",
        rows=[
            _msg("Александр", "Я тут.", "1"),
            _msg("Борис", text, "2", minute=1),
        ],
    )
    _run(db_session, archive)
    events = list(mention_events(db_session, archive.corpus.id, archive.snapshot.id))
    assert events
    revision = archive.revisions["2"]
    for event in events:
        assert set(event) == SEAM_KEYS
        if event["message_id"] == archive.messages["2"].id:
            span = revision.text[event["span_start"] : event["span_end"]]
            assert span == "Саня"
            assert event["revision_id"] == revision.id
    via_resolver = list(
        resolver_mention_events(db_session, archive.corpus.id, archive.snapshot.id)
    )
    assert via_resolver == events


def test_profile_off_and_cross_corpus_isolation(db_session: Session) -> None:
    first = build_tone_archive(
        db_session,
        people=("Александр", "Борис"),
        chat_id="cpie-iso-a",
        rows=[
            _msg("Александр", "Я тут.", "1"),
            _msg("Борис", "Саня, привет.", "2", minute=1),
        ],
    )
    second = build_tone_archive(
        db_session,
        people=("Александр", "Борис"),
        chat_id="cpie-iso-b",
        name="Другой корпус",
        rows=[
            _msg("Александр", "Я тут.", "1"),
            _msg("Борис", "Саня, привет.", "2", minute=1),
        ],
    )
    _run(db_session, first)
    _run(db_session, second)
    first_events = list(mention_events(db_session, first.corpus.id, first.snapshot.id))
    second_events = list(
        mention_events(db_session, second.corpus.id, second.snapshot.id)
    )
    first_ids = {event["message_id"] for event in first_events}
    second_ids = {event["message_id"] for event in second_events}
    assert first_ids.isdisjoint(second_ids)
    db_session.add(
        PersonProfileSettings(
            id=new_id(),
            corpus_id=first.corpus.id,
            participant_id=first.participants["Александр"].id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=now_utc(),
        )
    )
    db_session.commit()
    hidden = list(mention_events(db_session, first.corpus.id, first.snapshot.id))
    alex = first.participants["Александр"].id
    assert all(event["target_id"] != alex for event in hidden)
    still = list(mention_events(db_session, second.corpus.id, second.snapshot.id))
    assert still == second_events


def test_pythonhashseed_determinism(db_session: Session, tmp_path: Path) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Александр", "Борис"),
        chat_id="cpie-hash",
        rows=[
            _msg("Александр", "Я тут.", "1"),
            _msg("Борис", "Саня, привет.", "2", minute=1),
        ],
    )
    _run(db_session, archive)
    events = list(mention_events(db_session, archive.corpus.id, archive.snapshot.id))
    payload = [
        {
            "message_id": event["message_id"],
            "span_start": event["span_start"],
            "span_end": event["span_end"],
            "target_id": event["target_id"],
            "method": event["method"],
        }
        for event in events
    ]
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    script = tmp_path / "hashseed_cpie.py"
    url = str(db_session.get_bind().url)
    corpus_id = archive.corpus.id
    snapshot_id = archive.snapshot.id
    script.write_text(
        "\n".join(
            [
                "import hashlib, json, sys",
                "from sqlalchemy import create_engine",
                "from sqlalchemy.orm import Session",
                "from prometheus_observatory.profiles.resolver import mention_events",
                f"engine = create_engine({url!r})",
                "session = Session(engine)",
                "rows = list(mention_events(",
                f"    session, {corpus_id!r}, {snapshot_id!r}",
                "))",
                "payload = [",
                "    {",
                "        'message_id': event['message_id'],",
                "        'span_start': event['span_start'],",
                "        'span_end': event['span_end'],",
                "        'target_id': event['target_id'],",
                "        'method': event['method'],",
                "    }",
                "    for event in rows",
                "]",
                "blob = json.dumps(payload, sort_keys=True, ensure_ascii=False)",
                "print(hashlib.sha256(blob.encode()).hexdigest())",
            ]
        ),
        encoding="utf-8",
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONHASHSEED"] = "1"
    first = subprocess.check_output([sys.executable, str(script)], env=env, text=True)
    env["PYTHONHASHSEED"] = "2"
    second = subprocess.check_output([sys.executable, str(script)], env=env, text=True)
    assert first.strip() == second.strip() == digest


def test_known_gender_uses_nominative_name_parse() -> None:
    assert _known_gender("Евгения") == "femn"
    assert _known_gender("Александра") == "femn"
    assert _known_gender("Валентина") == "femn"
    assert _known_gender("Евгений") == "masc"
    assert _known_gender("Александр") == "masc"
    assert _known_gender("Валентин") == "masc"


def test_reply_third_person_sasha_is_not_vocative_hard_bind(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Александр", "Александра", "Борис"),
        chat_id="cpie-reply-third",
        rows=[
            _msg("Александр", "Я уже здесь.", "1"),
            _msg("Александра", "Я тоже рядом.", "2", minute=1),
            _msg("Борис", "Саша уже ответил.", "3", minute=2, reply_to="1"),
        ],
    )
    _run(db_session, archive)
    rows = _resolutions(db_session, archive, "Саша")
    assert rows
    assert all(row.method != "reply" for row in rows)
    male = archive.participants["Александр"].id
    assert all(
        not (row.method == "reply" and row.target_participant_id == male) for row in rows
    )


def test_silent_member_stays_in_candidate_universe(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Александра", "Борис"),
        chat_id="cpie-silent",
        rows=[
            _msg("Борис", "Саша пришла рано.", "1"),
        ],
    )
    _run(db_session, archive)
    female = archive.participants["Александра"].id
    rows = _resolutions(db_session, archive, "Саша")
    assert rows
    assert any(
        row.decision == "resolved_member" and row.target_participant_id == female
        for row in rows
    )
    assert all(row.decision != "external_person" for row in rows)


def test_owner_confirm_does_not_rewrite_resolved_rows(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Александр", "Александра", "Борис"),
        chat_id="cpie-confirm-scope",
        rows=[
            _msg("Александра", "Давно не писала.", "1"),
            _msg("Александр", "Я только что вернулся.", "2", minute=40),
            _msg("Александр", "Могу ответить сейчас.", "3", minute=41),
            _msg("Борис", "Саша, ты ещё тут?", "4", minute=42),
            _msg("Александр", "Пишу почти сразу.", "5", minute=50),
            _msg("Александра", "И я пишу почти сразу.", "6", minute=51),
            _msg("Борис", "Саша, ответь пожалуйста.", "7", minute=52),
        ],
    )
    _run(db_session, archive)
    male = archive.participants["Александр"].id
    female = archive.participants["Александра"].id
    first = [
        row
        for row in _resolutions(db_session, archive, "Саша")
        if row.message_id == archive.messages["4"].id
    ]
    assert first
    assert first[0].decision == "resolved_member"
    assert first[0].target_participant_id == male
    queue = db_session.scalars(
        select(ProfileDisambiguationQueue).where(
            ProfileDisambiguationQueue.corpus_id == archive.corpus.id,
            ProfileDisambiguationQueue.snapshot_id == archive.snapshot.id,
            ProfileDisambiguationQueue.status == "open",
            ProfileDisambiguationQueue.surface_nfc == "Саша",
        )
    ).first()
    assert queue is not None
    resolve_disambiguation_item(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        queue.id,
        kind="member",
        target_id=female,
        actor="owner",
    )
    db_session.commit()
    kept = db_session.get(ProfileMentionResolution, first[0].id)
    assert kept is not None
    assert kept.decision == "resolved_member"
    assert kept.target_participant_id == male
    assert kept.method != "human"


def test_code_and_url_mentions_are_quoted_not_bound(db_session: Session) -> None:
    raw = "цитата: `Саня, привет` и ещё https://ex.test/Саня"
    masked = mask_non_own(raw)
    assert len(masked) == len(raw)
    archive = build_tone_archive(
        db_session,
        people=("Александр", "Борис"),
        chat_id="cpie-non-own",
        rows=[
            _msg("Александр", "Я тут.", "1"),
            _msg("Борис", raw, "2", minute=1),
        ],
    )
    _run(db_session, archive)
    events = list(mention_events(db_session, archive.corpus.id, archive.snapshot.id))
    bound = [
        event
        for event in events
        if event["message_id"] == archive.messages["2"].id
    ]
    assert bound == []
    quoted = [
        row
        for row in _resolutions(db_session, archive, "Саня")
        if row.decision == "quoted"
    ]
    assert quoted
    revision = archive.revisions["2"]
    for row in quoted:
        assert revision.text[row.span_start : row.span_end] == "Саня"


def test_sentence_initial_pronoun_and_verb_are_not_names() -> None:
    ya = detect_mentions("Я на месте.")
    pishu = detect_mentions("Пишу почти сразу.")
    assert all(item.surface_nfc != "Я" for item in ya)
    assert all(item.surface_nfc != "Пишу" for item in pishu)
    glafira = detect_mentions("Глафира из другого круга писала.")
    assert any(item.surface_nfc == "Глафира" for item in glafira)


def test_guillemet_quote_is_quoted_not_member(db_session: Session) -> None:
    raw = "он написал «Саня, привет» вчера"
    masked = mask_non_own(raw)
    assert len(masked) == len(raw)
    archive = build_tone_archive(
        db_session,
        people=("Александр", "Борис"),
        chat_id="cpie-guillemet",
        rows=[
            _msg("Александр", "Я тут.", "1"),
            _msg("Борис", raw, "2", minute=1),
        ],
    )
    _run(db_session, archive)
    rows = _resolutions(db_session, archive, "Саня")
    assert rows
    assert all(row.decision == "quoted" for row in rows)
    assert all(row.decision != "resolved_member" for row in rows)
    events = list(mention_events(db_session, archive.corpus.id, archive.snapshot.id))
    assert all(event["message_id"] != archive.messages["2"].id for event in events)


def test_double_quote_and_entity_spans_are_quoted(db_session: Session) -> None:
    quoted_text = 'он сказал "Саня, привет" вчера'
    entity_text = "Саня внутри кода"
    start = entity_text.index("Саня")
    archive = build_tone_archive(
        db_session,
        people=("Александр", "Борис"),
        chat_id="cpie-entity-quote",
        rows=[
            _msg("Александр", "Я тут.", "1"),
            _msg("Борис", quoted_text, "2", minute=1),
            {
                **_msg("Борис", entity_text, "3", minute=2),
                "raw_metadata": {
                    "spans": [
                        {
                            "kind": "code",
                            "start": start,
                            "end": start + len("Саня"),
                        }
                    ],
                    "spans_of": text_hash(entity_text),
                },
            },
        ],
    )
    _run(db_session, archive)
    quoted_rows = _resolutions(db_session, archive, "Саня")
    assert quoted_rows
    assert all(row.decision == "quoted" for row in quoted_rows)
    events = list(mention_events(db_session, archive.corpus.id, archive.snapshot.id))
    blocked = {archive.messages["2"].id, archive.messages["3"].id}
    assert all(event["message_id"] not in blocked for event in events)


def test_lowercase_latin_thanks_please_are_not_nil(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Александр", "Борис"),
        chat_id="cpie-latin-lower",
        rows=[
            _msg("Александр", "Я тут.", "1"),
            _msg("Борис", "thanks please", "2", minute=1),
        ],
    )
    _run(db_session, archive)
    rows = _resolutions(db_session, archive)
    assert all(row.decision != "external_person" for row in rows)
    assert all(row.surface_nfc.casefold() not in {"thanks", "please"} for row in rows)
    assert detect_mentions("thanks please") == []
    assert detect_mentions("Thanks Please") == []


def test_stale_spans_of_does_not_quote_own_words(db_session: Session) -> None:
    own = "Саня уже тут"
    start = own.index("Саня")
    archive = build_tone_archive(
        db_session,
        people=("Александр", "Борис"),
        chat_id="cpie-stale-spans",
        rows=[
            _msg("Александр", "Я тут.", "1"),
            {
                **_msg("Борис", own, "2", minute=1),
                "raw_metadata": {
                    "spans": [
                        {
                            "kind": "code",
                            "start": start,
                            "end": start + len("Саня"),
                        }
                    ],
                    "spans_of": text_hash("устаревший текст другой ревизии"),
                },
            },
        ],
    )
    _run(db_session, archive)
    rows = _resolutions(db_session, archive, "Саня")
    assert rows
    assert all(row.decision != "quoted" for row in rows)
    decided = [row for row in rows if row.decision == "resolved_member"]
    assert decided
    male = archive.participants["Александр"].id
    assert all(row.target_participant_id == male for row in decided)
