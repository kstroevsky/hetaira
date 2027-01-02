"""Wave 5 Track 2: CPIE/culture parity and bounded-memory scale. Invented text only."""

from __future__ import annotations

import gc
import time
import tracemalloc
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, insert, select
from sqlalchemy.orm import Session, sessionmaker
from tone_archive import build_tone_archive

from prometheus_observatory.culture import lineages as culture_lineages
from prometheus_observatory.culture import lore as culture_lore
from prometheus_observatory.culture import norms_its as culture_norms
from prometheus_observatory.culture import service as culture_service
from prometheus_observatory.culture.lineages import (
    CultureRow,
    compute_phrase_lineages,
    map_own_span_to_body,
    scan_snapshot_rows,
)
from prometheus_observatory.culture.lore import _origin_span, compute_lore_moments
from prometheus_observatory.culture.norms_its import compute_norm_its
from prometheus_observatory.culture.service import run_culture_memory
from prometheus_observatory.database import Base, create_configured_engine
from prometheus_observatory.models import (
    Conversation,
    Corpus,
    CorpusSnapshot,
    IdentityMergeCandidate,
    Message,
    MessageRevision,
    Participant,
    ParticipantAccountLink,
    ParticipantIdentity,
    PersonProfileSettings,
    ProfileAliasDiscovery,
    ProfileAliasPosterior,
    ProfileDisambiguationQueue,
    ProfileMentionResolution,
    ProfileNilCluster,
    SnapshotMessageRevision,
    new_id,
    now_utc,
)
from prometheus_observatory.person_profiles.hypocoristics_ru import lookup_key
from prometheus_observatory.person_profiles.person_resolver import (
    ALPHA,
    BETA,
    _alias_probability,
    _co_presence,
    _load_members,
    _scan_messages,
    _speaker_times,
    mention_events,
    resolve_disambiguation_item,
    run_person_resolve,
)
from prometheus_observatory.text import text_hash

PEOPLE = ("Александр", "Александра", "Борис", "Вера")
PHRASE = "синий кактус на полке"


def _when(day: int, minute: int = 0) -> datetime:
    return datetime(2024, 5, 1, 12, 0, tzinfo=UTC) + timedelta(days=day, minutes=minute)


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


def _resolution_fingerprint(session: Session, corpus_id: str, snapshot_id: str) -> list[tuple]:
    rows = session.scalars(
        select(ProfileMentionResolution)
        .where(
            ProfileMentionResolution.corpus_id == corpus_id,
            ProfileMentionResolution.snapshot_id == snapshot_id,
        )
        .order_by(
            ProfileMentionResolution.message_id,
            ProfileMentionResolution.span_start,
            ProfileMentionResolution.span_end,
            ProfileMentionResolution.surface_nfc,
        )
    )
    return [
        (
            row.surface_nfc,
            row.mention_kind,
            row.decision,
            row.target_participant_id,
            row.method,
            row.span_start,
            row.span_end,
            row.speaker_id,
            round(float(row.entropy), 6),
        )
        for row in rows
    ]


def test_cpie_parity_links_nil_hidden_and_yo(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Александр", "Саша Второй", "Борис", "Вера"),
        chat_id="w5t2-cpie-parity",
        rows=[
            _msg("Александр", "Я только что вернулся.", "1", minute=10),
            _msg("Саша Второй", "Пишу с другого аккаунта.", "2", minute=11),
            _msg("Борис", "Саша, ты ещё тут?", "3", minute=12),
            _msg("Вера", "моя мама Саша звонила.", "4", minute=13),
            _msg("Борис", "Глафира опять спрашивала.", "5", minute=14),
            _msg(None, "Deleted Account пишет Саша.", "6", minute=15),
            _msg("Вера", "Лёша и Леша остаются разными.", "7", minute=16),
            _msg("Александр", "«Саша в цитате» не своё.", "8", minute=17),
        ],
    )
    left = archive.participants["Александр"].id
    right = archive.participants["Саша Второй"].id
    db_session.add(
        ParticipantAccountLink(
            corpus_id=archive.corpus.id,
            participant_a_id=min(left, right),
            participant_b_id=max(left, right),
            relation_kind="same_person_confirmed",
            status="active",
            reason="invented_confirmed_link",
            actor="owner",
        )
    )
    db_session.add(
        PersonProfileSettings(
            corpus_id=archive.corpus.id,
            participant_id=archive.participants["Вера"].id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=now_utc(),
        )
    )
    db_session.commit()

    first = run_person_resolve(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    fingerprint = _resolution_fingerprint(db_session, archive.corpus.id, archive.snapshot.id)
    second = run_person_resolve(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    assert first["counts"] == second["counts"]
    again = _resolution_fingerprint(db_session, archive.corpus.id, archive.snapshot.id)
    assert again == fingerprint

    sasha = [
        row
        for row in db_session.scalars(
            select(ProfileMentionResolution).where(
                ProfileMentionResolution.snapshot_id == archive.snapshot.id,
                ProfileMentionResolution.surface_nfc == "Саша",
            )
        )
    ]
    assert sasha
    kinship = [row for row in sasha if row.message_id == archive.messages["4"].id]
    assert kinship
    assert all(row.decision == "external_person" for row in kinship)
    quoted = [
        row
        for row in db_session.scalars(
            select(ProfileMentionResolution).where(
                ProfileMentionResolution.message_id == archive.messages["8"].id
            )
        )
    ]
    assert any(row.decision == "quoted" for row in quoted)

    nils = list(
        db_session.scalars(
            select(ProfileNilCluster).where(
                ProfileNilCluster.snapshot_id == archive.snapshot.id,
                ProfileNilCluster.label_nfc == "Глафира",
            )
        )
    )
    assert len(nils) == 1

    events = list(mention_events(db_session, archive.corpus.id, archive.snapshot.id))
    assert all(event["speaker_id"] is not None for event in events)
    vera = archive.participants["Вера"].id
    assert all(event["target_id"] != vera for event in events)

    discoveries = list(
        db_session.scalars(
            select(ProfileAliasDiscovery).where(
                ProfileAliasDiscovery.snapshot_id == archive.snapshot.id
            )
        )
    )
    assert all(row.status == "pending" for row in discoveries)
    merges = list(
        db_session.scalars(
            select(IdentityMergeCandidate).where(
                IdentityMergeCandidate.snapshot_id == archive.snapshot.id
            )
        )
    )
    assert all(row.status == "pending" for row in merges)

    surfaces = {
        lookup_key(row[0])
        for row in db_session.execute(
            select(ProfileMentionResolution.surface_nfc).where(
                ProfileMentionResolution.snapshot_id == archive.snapshot.id
            )
        )
    }
    speakers = {
        row[0]
        for row in db_session.execute(
            select(ProfileMentionResolution.speaker_id).where(
                ProfileMentionResolution.snapshot_id == archive.snapshot.id,
                ProfileMentionResolution.speaker_id.is_not(None),
            )
        )
    }
    members = {
        row[0]
        for row in db_session.execute(
            select(Participant.id).where(Participant.corpus_id == archive.corpus.id)
        )
    }
    posterior_rows = list(
        db_session.scalars(
            select(ProfileAliasPosterior).where(
                ProfileAliasPosterior.snapshot_id == archive.snapshot.id
            )
        )
    )
    posterior_n = len(posterior_rows)
    cartesian = len(surfaces) * len(members) * (1 + len(speakers))
    assert posterior_n > 0
    assert posterior_n < cartesian
    assert all(int(row.n_hard) > 0 for row in posterior_rows)
    _assert_sparse_posterior_parity(db_session, archive.corpus.id, archive.snapshot.id)

    yo = [
        row.surface_nfc
        for row in db_session.scalars(
            select(ProfileMentionResolution).where(
                ProfileMentionResolution.message_id == archive.messages["7"].id
            )
        )
    ]
    assert "Лёша" in yo
    assert "Леша" in yo


def test_cpie_co_presence_keeps_raw_speaker_under_confirmed_links(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Александр", "Саша Второй", "Борис"),
        chat_id="w5t2-copresence",
        rows=[
            _msg("Саша Второй", "Пишу только со второго аккаунта.", "1", minute=1),
            _msg("Саша Второй", "Ещё одна реплика со второго.", "2", minute=2),
            _msg("Борис", "Саша, ответь.", "3", minute=3),
        ],
    )
    left = archive.participants["Александр"].id
    right = archive.participants["Саша Второй"].id
    db_session.add(
        ParticipantAccountLink(
            corpus_id=archive.corpus.id,
            participant_a_id=min(left, right),
            participant_b_id=max(left, right),
            relation_kind="same_person_confirmed",
            status="active",
            reason="invented_confirmed_link",
            actor="owner",
        )
    )
    db_session.commit()
    messages = _scan_messages(db_session, archive.corpus.id, archive.snapshot.id)
    members = _load_members(db_session, archive.corpus.id, archive.snapshot.id, messages)
    conversation_times: dict[str, list] = defaultdict(list)
    for row in messages:
        if row.speaker_id:
            conversation_times[row.conversation_id].append((row.sent_at, row.speaker_id))
    speaker_times = _speaker_times(conversation_times)
    canonical = min(left, right)
    other = right if canonical == left else left
    assert canonical in members
    assert other not in members
    when = messages[-1].sent_at
    speaking = archive.participants["Саша Второй"].id
    assert speaking in speaker_times
    canonical_score = _co_presence(members[canonical], when, speaker_times)
    probe = members[canonical]
    probe.participant_id = other
    other_score = _co_presence(probe, when, speaker_times)
    probe.participant_id = canonical
    # Confirmed links collapse the member id, but co-presence still keys raw speakers.
    if speaking == canonical:
        assert canonical_score >= 1.0
        assert other_score == 0.0
    else:
        assert canonical_score == 0.0
        assert other_score >= 1.0


def _lineage_rows() -> list[dict]:
    rows: list[dict] = []
    speakers = ("Александр", "Борис", "Вера")
    msg = 1
    schedule = (
        (0, "Александр"),
        (2, "Борис"),
        (4, "Вера"),
        (8, "Александр"),
        (12, "Борис"),
    )
    for day, speaker in schedule:
        rows.append(
            {
                "sender": speaker,
                "text": f"{speaker} снова говорит: {PHRASE}",
                "external_id": str(msg),
                "sent_at": _when(day, speakers.index(speaker)),
            }
        )
        msg += 1
        rows.append(
            {
                "sender": speakers[(speakers.index(speaker) + 1) % 3],
                "text": "обычная реплика про стенд",
                "external_id": str(msg),
                "sent_at": _when(day, 20),
            }
        )
        msg += 1
    rows.append(
        {
            "sender": "Александр",
            "text": "ёлка и елка остаются разными словами рядом с кактусом",
            "external_id": str(msg),
            "sent_at": _when(20),
        }
    )
    return rows


def test_culture_parity_yo_hidden_and_unmapped_spans(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session, people=PEOPLE, rows=_lineage_rows(), chat_id="w5t2-culture-parity"
    )
    first = compute_phrase_lineages(db_session, archive.corpus.id, archive.snapshot.id)
    second = compute_phrase_lineages(db_session, archive.corpus.id, archive.snapshot.id)
    assert first == second
    match = next(card for card in first if "кактус" in card["phrase_key"])
    assert match["origin_message_id"] == archive.messages["1"].id
    assert match["origin_participant_id"] == archive.participants["Александр"].id
    keys = [card["phrase_key"] for card in first]
    variants = [key for card in first for key in card["variant_keys"]]
    joined = keys + variants
    assert not any("елка" in key and "ёлка" in key for key in joined)

    db_session.add(
        PersonProfileSettings(
            corpus_id=archive.corpus.id,
            participant_id=archive.participants["Александр"].id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=now_utc(),
        )
    )
    db_session.commit()
    hidden_cards = compute_phrase_lineages(db_session, archive.corpus.id, archive.snapshot.id)
    hidden_match = next(card for card in hidden_cards if "кактус" in card["phrase_key"])
    assert hidden_match["origin_participant_id"] is None
    assert archive.participants["Александр"].id not in hidden_match["evidence"]["adopters"]

    lore_archive = build_tone_archive(
        db_session,
        people=PEOPLE,
        chat_id="w5t2-lore-parity",
        rows=[
            _msg("Александр", "фиолетовый дирижабль сел на крышу клуба", "1"),
            _msg("Борис", "вот это да", "2", minute=2, reply_to="1"),
            _msg("Вера", "помню этот дирижабль", "3", minute=3, reply_to="1"),
            _msg(
                "Борис",
                "а помнишь, как фиолетовый дирижабль сел на крышу клуба",
                "4",
                day=35,
                reply_to="1",
            ),
            _msg("Вера", "фиолетовый дирижабль сел на крышу клуба", "5", day=36, reply_to="1"),
            _msg("Александр", "как тогда, фиолетовый дирижабль сел на крышу клуба", "6", day=70),
            _msg("Борис", "помните фиолетовый дирижабль", "7", day=71),
        ],
    )
    lore_first = compute_lore_moments(db_session, lore_archive.corpus.id, lore_archive.snapshot.id)
    lore_second = compute_lore_moments(db_session, lore_archive.corpus.id, lore_archive.snapshot.id)
    assert lore_first == lore_second
    origin = lore_archive.messages["1"]
    lore_match = next(card for card in lore_first if card["message_id"] == origin.id)
    assert lore_match["lore_score"] >= 6
    scanned = scan_snapshot_rows(db_session, lore_archive.corpus.id, lore_archive.snapshot.id)
    origin_row = next(row for row in scanned if row.message_id == origin.id)
    mapped = _origin_span(origin_row)
    assert mapped is not None
    assert map_own_span_to_body("тело без совпадения", "спасибо", 0, 7) is None

    events, its_rows = compute_norm_its(
        db_session, archive.corpus.id, archive.snapshot.id
    )
    events2, its_rows2 = compute_norm_its(
        db_session, archive.corpus.id, archive.snapshot.id
    )
    assert events == events2
    assert its_rows == its_rows2
    if its_rows:
        assert its_rows[0]["missingness_policy"]["daily_its"] == (
            "complete_case_days_dropping_unresolved_only"
        )


def _bulk_scale_archive(session: Session, *, messages: int, participants: int):
    names = tuple(f"Участник{index:03d}" for index in range(participants))
    names = ("Александр", "Александра", "Борис", "Вера") + names[4:]
    corpus = Corpus(name="Вымышленный масштаб", language="ru", privacy_policy="LOCAL_ONLY")
    session.add(corpus)
    session.flush()
    snapshot = CorpusSnapshot(
        corpus_id=corpus.id,
        source_hash="a" * 64,
        manifest_hash="b" * 64,
        message_count=messages,
        label="w5t2-scale",
    )
    session.add(snapshot)
    conversation = Conversation(
        corpus_id=corpus.id,
        platform="telegram",
        source_namespace="invented",
        external_id="w5t2-scale",
        title="Вымышленный чат",
    )
    session.add(conversation)
    session.flush()
    parts = [
        Participant(corpus_id=corpus.id, display_name=name, pseudonym=name.casefold())
        for name in names
    ]
    session.add_all(parts)
    session.flush()
    start = datetime(2024, 1, 1, 12, 0, tzinfo=UTC)
    templates = (
        "{name}, привет. Сегодня стенд снова живой.",
        "Саша пришла рано, {name} уже на месте.",
        "обычная реплика про стенд номер {i}.",
        "синий кактус на полке снова всплыл {i}.",
        "ёлка и елка остаются разными словами {i}.",
        "так не делают, {name}, вернись к теме.",
    )
    msg_rows: list[dict] = []
    rev_rows: list[dict] = []
    snap_rows: list[dict] = []
    for index in range(messages):
        speaker = parts[index % participants]
        text = templates[index % len(templates)].format(
            name=names[index % participants].split()[0], i=index
        )
        sent_at = start + timedelta(minutes=index)
        message_id = new_id()
        revision_id = new_id()
        msg_rows.append(
            {
                "id": message_id,
                "conversation_id": conversation.id,
                "external_id": str(index + 1),
                "sender_id": None if index % 19 == 0 else speaker.id,
                "sent_at": sent_at,
                "source_local_timestamp": sent_at.strftime("%Y-%m-%dT%H:%M:%S"),
                "resolved_timestamp": sent_at,
                "reply_to_external_id": str(index) if index and index % 6 == 0 else None,
                "message_type": "message",
                "raw_metadata": {},
            }
        )
        rev_rows.append(
            {
                "id": revision_id,
                "message_id": message_id,
                "revision_number": 1,
                "text": text,
                "text_hash": text_hash(text),
                "language": "ru",
                "revision_kind": "original",
            }
        )
        snap_rows.append(
            {
                "id": new_id(),
                "snapshot_id": snapshot.id,
                "message_id": message_id,
                "revision_id": revision_id,
            }
        )
        if len(msg_rows) >= 1000:
            session.execute(insert(Message), msg_rows)
            session.execute(insert(MessageRevision), rev_rows)
            session.execute(insert(SnapshotMessageRevision), snap_rows)
            msg_rows, rev_rows, snap_rows = [], [], []
    if msg_rows:
        session.execute(insert(Message), msg_rows)
        session.execute(insert(MessageRevision), rev_rows)
        session.execute(insert(SnapshotMessageRevision), snap_rows)
    session.commit()
    return corpus.id, snapshot.id


def _p276_handle_archive(session: Session, *, participants: int = 276):
    corpus = Corpus(name="Вымышленный масштаб P276", language="ru", privacy_policy="LOCAL_ONLY")
    session.add(corpus)
    session.flush()
    snapshot = CorpusSnapshot(
        corpus_id=corpus.id,
        source_hash="e" * 64,
        manifest_hash="f" * 64,
        message_count=participants,
        label="w5t2-p276",
    )
    session.add(snapshot)
    conversation = Conversation(
        corpus_id=corpus.id,
        platform="telegram",
        source_namespace="invented",
        external_id="w5t2-p276",
        title="Вымышленный чат",
    )
    session.add(conversation)
    session.flush()
    parts = [
        Participant(
            corpus_id=corpus.id,
            display_name=f"Участник{index:03d}",
            pseudonym=f"участник{index:03d}",
        )
        for index in range(participants)
    ]
    session.add_all(parts)
    session.flush()
    session.add_all(
        [
            ParticipantIdentity(
                participant_id=person.id,
                corpus_id=corpus.id,
                platform="telegram",
                source_namespace="invented",
                external_id=f"invented{index:03d}",
                display_name=person.display_name,
            )
            for index, person in enumerate(parts)
        ]
    )
    start = datetime(2024, 1, 1, 12, 0, tzinfo=UTC)
    msg_rows: list[dict] = []
    rev_rows: list[dict] = []
    snap_rows: list[dict] = []
    for index in range(participants):
        speaker = parts[(index + 1) % participants]
        text = f"@invented{index:03d} ответь по стенду."
        sent_at = start + timedelta(minutes=index)
        message_id = new_id()
        revision_id = new_id()
        msg_rows.append(
            {
                "id": message_id,
                "conversation_id": conversation.id,
                "external_id": str(index + 1),
                "sender_id": speaker.id,
                "sent_at": sent_at,
                "source_local_timestamp": sent_at.strftime("%Y-%m-%dT%H:%M:%S"),
                "resolved_timestamp": sent_at,
                "reply_to_external_id": None,
                "message_type": "message",
                "raw_metadata": {},
            }
        )
        rev_rows.append(
            {
                "id": revision_id,
                "message_id": message_id,
                "revision_number": 1,
                "text": text,
                "text_hash": text_hash(text),
                "language": "ru",
                "revision_kind": "original",
            }
        )
        snap_rows.append(
            {
                "id": new_id(),
                "snapshot_id": snapshot.id,
                "message_id": message_id,
                "revision_id": revision_id,
            }
        )
    session.execute(insert(Message), msg_rows)
    session.execute(insert(MessageRevision), rev_rows)
    session.execute(insert(SnapshotMessageRevision), snap_rows)
    session.commit()
    return corpus.id, snapshot.id


def _posterior_maps(session: Session, corpus_id: str, snapshot_id: str):
    stored: dict[tuple[str, str | None, str], float] = {}
    hard: dict[tuple[str, str | None, str], int] = {}
    comm_totals: dict[str, int] = defaultdict(int)
    spk_totals: dict[tuple[str, str], int] = defaultdict(int)
    members: set[str] = set()
    speakers: set[str] = set()
    surfaces: set[str] = set()
    for row in session.scalars(
        select(ProfileAliasPosterior).where(
            ProfileAliasPosterior.corpus_id == corpus_id,
            ProfileAliasPosterior.snapshot_id == snapshot_id,
        )
    ):
        surface = lookup_key(row.surface_nfc)
        stored[(surface, row.speaker_id, row.candidate_id)] = float(row.probability)
        hard[(surface, row.speaker_id, row.candidate_id)] = int(row.n_hard)
        members.add(row.candidate_id)
        surfaces.add(surface)
        if row.speaker_id is None:
            comm_totals[surface] += int(row.n_hard)
        else:
            speakers.add(row.speaker_id)
            spk_totals[(surface, row.speaker_id)] += int(row.n_hard)
    return stored, hard, comm_totals, spk_totals, members, speakers, surfaces


def _dense_alias_probability(
    surface: str,
    speaker_id: str | None,
    candidate_id: str,
    *,
    hard: dict[tuple[str, str | None, str], int],
    comm_totals: dict[str, int],
    spk_totals: dict[tuple[str, str], int],
    member_count: int,
) -> float:
    prior = 1.0 / max(member_count, 1)
    community_total = int(comm_totals.get(surface, 0))
    n_comm = int(hard.get((surface, None, candidate_id), 0))
    p_comm = (n_comm + BETA * prior) / (community_total + BETA)
    if speaker_id is None:
        return p_comm
    speaker_total = int(spk_totals.get((surface, speaker_id), 0))
    n_hard = int(hard.get((surface, speaker_id, candidate_id), 0))
    return (n_hard + ALPHA * p_comm) / (speaker_total + ALPHA)


def _assert_sparse_posterior_parity(session: Session, corpus_id: str, snapshot_id: str) -> None:
    stored, hard, comm_totals, spk_totals, _stored_members, _stored_speakers, surfaces = (
        _posterior_maps(session, corpus_id, snapshot_id)
    )
    messages = _scan_messages(session, corpus_id, snapshot_id)
    members = _load_members(session, corpus_id, snapshot_id, messages)
    speakers = {
        row.speaker_id
        for row in session.scalars(
            select(ProfileMentionResolution).where(
                ProfileMentionResolution.corpus_id == corpus_id,
                ProfileMentionResolution.snapshot_id == snapshot_id,
                ProfileMentionResolution.speaker_id.is_not(None),
            )
        )
        if row.speaker_id is not None
    }
    member_count = len(members)
    assert member_count > 0
    for surface in surfaces:
        if comm_totals.get(surface, 0) <= 0:
            continue
        for pid in members:
            expected_comm = _dense_alias_probability(
                surface,
                None,
                pid,
                hard=hard,
                comm_totals=comm_totals,
                spk_totals=spk_totals,
                member_count=member_count,
            )
            got_comm = _alias_probability(
                stored,
                surface,
                None,
                pid,
                1.0 / member_count,
                member_count=member_count,
                comm_totals=comm_totals,
                spk_totals=spk_totals,
            )
            assert got_comm == expected_comm
            for speaker_id in speakers:
                expected = _dense_alias_probability(
                    surface,
                    speaker_id,
                    pid,
                    hard=hard,
                    comm_totals=comm_totals,
                    spk_totals=spk_totals,
                    member_count=member_count,
                )
                got = _alias_probability(
                    stored,
                    surface,
                    speaker_id,
                    pid,
                    1.0 / member_count,
                    member_count=member_count,
                    comm_totals=comm_totals,
                    spk_totals=spk_totals,
                )
                assert got == expected


def _open_sqlite(path: Path) -> tuple[Session, object]:
    engine = create_configured_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), engine


def _seed_named_snapshot(
    session: Session,
    *,
    corpus_id: str,
    snapshot_id: str,
    text: str,
) -> None:
    corpus = Corpus(
        id=corpus_id,
        name="Вымышленный корпус",
        language="ru",
        privacy_policy="LOCAL_ONLY",
    )
    session.add(corpus)
    session.flush()
    snapshot = CorpusSnapshot(
        id=snapshot_id,
        corpus_id=corpus_id,
        source_hash="c" * 64,
        manifest_hash="d" * 64,
        message_count=1,
        label="w5t2-isolation",
    )
    session.add(snapshot)
    conversation = Conversation(
        corpus_id=corpus_id,
        platform="telegram",
        source_namespace="invented",
        external_id="w5t2-isolation",
        title="Вымышленный чат",
    )
    session.add(conversation)
    speaker = Participant(corpus_id=corpus_id, display_name="Александр", pseudonym="александр")
    session.add(speaker)
    session.flush()
    sent_at = datetime(2024, 6, 1, 12, 0, tzinfo=UTC)
    message = Message(
        conversation_id=conversation.id,
        external_id="1",
        sender_id=speaker.id,
        sent_at=sent_at,
        source_local_timestamp=sent_at.strftime("%Y-%m-%dT%H:%M:%S"),
        resolved_timestamp=sent_at,
        message_type="message",
        raw_metadata={},
    )
    session.add(message)
    session.flush()
    revision = MessageRevision(
        message_id=message.id,
        revision_number=1,
        text=text,
        text_hash=text_hash(text),
        language="ru",
        revision_kind="original",
    )
    session.add(revision)
    session.flush()
    session.add(
        SnapshotMessageRevision(
            snapshot_id=snapshot_id,
            message_id=message.id,
            revision_id=revision.id,
        )
    )
    session.commit()


def test_review_inserts_missing_sparse_posterior(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Александр", "Александра", "Борис"),
        chat_id="w5t2-review-upsert",
        rows=[
            _msg("Александр", "Пишу почти сразу.", "1", minute=10),
            _msg("Александра", "И я пишу почти сразу.", "2", minute=11),
            _msg("Борис", "Саша, ответь пожалуйста.", "3", minute=12),
        ],
    )
    run_person_resolve(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    queue = db_session.scalars(
        select(ProfileDisambiguationQueue).where(
            ProfileDisambiguationQueue.corpus_id == archive.corpus.id,
            ProfileDisambiguationQueue.snapshot_id == archive.snapshot.id,
            ProfileDisambiguationQueue.status == "open",
        )
    ).first()
    assert queue is not None
    target_id = archive.participants["Александр"].id
    existing = db_session.execute(
        select(ProfileAliasPosterior).where(
            ProfileAliasPosterior.corpus_id == archive.corpus.id,
            ProfileAliasPosterior.snapshot_id == archive.snapshot.id,
            ProfileAliasPosterior.surface_nfc == lookup_key(queue.surface_nfc),
            ProfileAliasPosterior.speaker_id == queue.speaker_id
            if queue.speaker_id is not None
            else ProfileAliasPosterior.speaker_id.is_(None),
            ProfileAliasPosterior.candidate_id == target_id,
        )
    ).scalar_one_or_none()
    resolve_disambiguation_item(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        queue.id,
        kind="member",
        target_id=target_id,
        actor="owner",
    )
    db_session.commit()
    stored = db_session.execute(
        select(ProfileAliasPosterior).where(
            ProfileAliasPosterior.corpus_id == archive.corpus.id,
            ProfileAliasPosterior.snapshot_id == archive.snapshot.id,
            ProfileAliasPosterior.surface_nfc == lookup_key(queue.surface_nfc),
            ProfileAliasPosterior.speaker_id == queue.speaker_id
            if queue.speaker_id is not None
            else ProfileAliasPosterior.speaker_id.is_(None),
            ProfileAliasPosterior.candidate_id == target_id,
        )
    ).scalar_one()
    assert stored.probability >= 0.95
    assert stored.n_human >= 1
    if existing is None:
        assert stored.n_hard == 0
        assert stored.candidate_kind == "member"


def test_sparse_posteriors_stay_tiny_at_p276(db_session: Session) -> None:
    corpus_id, snapshot_id = _p276_handle_archive(db_session, participants=276)
    tracemalloc.start()
    summary = run_person_resolve(db_session, corpus_id, snapshot_id)
    db_session.commit()
    _current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert summary["counts"]["resolved_member"] + summary["counts"]["ambiguous"] >= 1
    posterior_n = db_session.scalar(
        select(func.count()).select_from(ProfileAliasPosterior).where(
            ProfileAliasPosterior.snapshot_id == snapshot_id
        )
    )
    surfaces = {
        lookup_key(row[0])
        for row in db_session.execute(
            select(ProfileMentionResolution.surface_nfc).where(
                ProfileMentionResolution.snapshot_id == snapshot_id
            )
        )
    }
    speakers = {
        row[0]
        for row in db_session.execute(
            select(ProfileMentionResolution.speaker_id).where(
                ProfileMentionResolution.snapshot_id == snapshot_id,
                ProfileMentionResolution.speaker_id.is_not(None),
            )
        )
    }
    cartesian = len(surfaces) * 276 * (1 + len(speakers))
    assert len(surfaces) >= 276
    assert posterior_n is not None
    assert 0 < posterior_n < 5000
    assert posterior_n * 100 < cartesian
    assert peak < 300 * 1024 * 1024
    _assert_sparse_posterior_parity(db_session, corpus_id, snapshot_id)
    run_person_resolve(db_session, corpus_id, snapshot_id)
    db_session.commit()
    second = _resolution_fingerprint(db_session, corpus_id, snapshot_id)
    run_person_resolve(db_session, corpus_id, snapshot_id)
    db_session.commit()
    third = _resolution_fingerprint(db_session, corpus_id, snapshot_id)
    assert third == second
    _assert_sparse_posterior_parity(db_session, corpus_id, snapshot_id)


def test_culture_scan_once_and_cross_db_isolation(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = build_tone_archive(
        db_session, people=PEOPLE, rows=_lineage_rows(), chat_id="w5t2-scan-once"
    )
    calls = {"n": 0}
    real_scan = scan_snapshot_rows

    def spy(session: Session, corpus_id: str, snapshot_id: str):
        calls["n"] += 1
        return real_scan(session, corpus_id, snapshot_id)

    monkeypatch.setattr(culture_service, "scan_snapshot_rows", spy)
    monkeypatch.setattr(culture_lineages, "scan_snapshot_rows", spy)
    monkeypatch.setattr(culture_lore, "scan_snapshot_rows", spy)
    monkeypatch.setattr(culture_norms, "scan_snapshot_rows", spy)
    run_culture_memory(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    assert calls["n"] == 1
    gc.collect()
    assert not hasattr(culture_lineages, "_SCAN_CACHE")
    retained = [
        name
        for name, value in vars(culture_lineages).items()
        if isinstance(value, list) and value and isinstance(value[0], CultureRow)
    ]
    assert retained == []

    shared_corpus = "11111111-1111-1111-1111-111111111111"
    shared_snapshot = "22222222-2222-2222-2222-222222222222"
    left_session, left_engine = _open_sqlite(tmp_path / "left.db")
    right_session, right_engine = _open_sqlite(tmp_path / "right.db")
    try:
        _seed_named_snapshot(
            left_session,
            corpus_id=shared_corpus,
            snapshot_id=shared_snapshot,
            text="синий кактус на полке слева",
        )
        _seed_named_snapshot(
            right_session,
            corpus_id=shared_corpus,
            snapshot_id=shared_snapshot,
            text="красный маяк на холме справа",
        )
        left_rows = scan_snapshot_rows(left_session, shared_corpus, shared_snapshot)
        right_rows = scan_snapshot_rows(right_session, shared_corpus, shared_snapshot)
        assert left_rows and right_rows
        assert left_rows[0].body != right_rows[0].body
        assert "кактус" in left_rows[0].body
        assert "маяк" in right_rows[0].body
        left_again = scan_snapshot_rows(left_session, shared_corpus, shared_snapshot)
        assert left_again[0].body == left_rows[0].body
    finally:
        left_session.close()
        right_session.close()
        left_engine.dispose()
        right_engine.dispose()


def test_bounded_memory_and_chunked_writes_on_5k_archive(db_session: Session) -> None:
    corpus_id, snapshot_id = _bulk_scale_archive(db_session, messages=5000, participants=40)
    tracemalloc.start()
    started = time.perf_counter()
    summary = run_person_resolve(db_session, corpus_id, snapshot_id)
    db_session.commit()
    culture = run_culture_memory(db_session, corpus_id, snapshot_id)
    db_session.commit()
    elapsed = time.perf_counter() - started
    _current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert summary["counts"]["resolved_member"] + summary["counts"]["ambiguous"] >= 1
    assert culture["corpus_id"] == corpus_id
    assert peak < 300 * 1024 * 1024
    assert elapsed < 90
    posterior_n = db_session.scalar(
        select(func.count()).select_from(ProfileAliasPosterior).where(
            ProfileAliasPosterior.snapshot_id == snapshot_id
        )
    )
    resolution_n = db_session.scalar(
        select(func.count()).select_from(ProfileMentionResolution).where(
            ProfileMentionResolution.snapshot_id == snapshot_id
        )
    )
    assert resolution_n and resolution_n > 0
    assert posterior_n and posterior_n > 0
    members_n = db_session.scalar(
        select(func.count()).select_from(Participant).where(Participant.corpus_id == corpus_id)
    )
    surfaces_n = db_session.scalar(
        select(func.count(func.distinct(ProfileMentionResolution.surface_nfc))).where(
            ProfileMentionResolution.snapshot_id == snapshot_id
        )
    )
    speakers_n = db_session.scalar(
        select(func.count(func.distinct(ProfileMentionResolution.speaker_id))).where(
            ProfileMentionResolution.snapshot_id == snapshot_id,
            ProfileMentionResolution.speaker_id.is_not(None),
        )
    )
    cartesian = int(surfaces_n or 0) * int(members_n or 0) * (1 + int(speakers_n or 0))
    assert posterior_n < cartesian
