"""M6 bulk writes, CPIE bisect, shared morphology, and cursor pagination."""

from __future__ import annotations

import math
import time
import unicodedata
from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from tone_archive import build_tone_archive

from prometheus_observatory.api_profiles import router as profiles_router
from prometheus_observatory.api_tone import router as tone_router
from prometheus_observatory.database import get_session
from prometheus_observatory.experimental_lab.facts import _morph as lab_morph
from prometheus_observatory.models import MultiplexPairEdge, PersonMessageFact, new_id
from prometheus_observatory.models_shared import LlmJobQueue
from prometheus_observatory.models_tone import (
    SnapshotIronyPair,
    SnapshotReactionCascade,
    SnapshotSignUse,
    SnapshotToneFact,
    SnapshotVoiceFact,
)
from prometheus_observatory.person_profiles.message_facts import replace_message_facts
from prometheus_observatory.person_profiles.person_resolver import (
    RECENCY_TAU,
    Member,
    _co_presence,
    _recency,
    _speaker_times,
)
from prometheus_observatory.person_profiles.person_resolver import (
    _morph as resolver_morph,
)
from prometheus_observatory.person_profiles.psych.observables import morph as psych_morph
from prometheus_observatory.person_profiles.scan import scan_snapshot
from prometheus_observatory.person_profiles.topics import _morph as topics_morph
from prometheus_observatory.person_profiles.visibility import _morph as visibility_morph
from prometheus_observatory.shared_rules.morphology import (
    clear_lemma_pos_cache,
    get_morph_analyzer,
    lemma_pos,
    lemma_pos_cache_info,
    nfc_casefold,
)
from prometheus_observatory.tone.cascades import snapshot_reaction_cascades
from prometheus_observatory.tone.compute import build_tone_facts_incremental, enqueue_llm_job
from prometheus_observatory.tone.cues import _morph as cues_morph
from prometheus_observatory.tone.facts import build_tone_facts
from prometheus_observatory.tone.phrases import _rows as phrase_rows
from prometheus_observatory.tone.voice import snapshot_irony_pairs, snapshot_voice_facts


def _tone_client(session: Session) -> TestClient:
    app = FastAPI()
    app.include_router(tone_router)
    app.dependency_overrides[get_session] = lambda: session
    return TestClient(app, raise_server_exceptions=False)


def _profiles_client(session: Session) -> TestClient:
    app = FastAPI()
    app.include_router(profiles_router)
    app.dependency_overrides[get_session] = lambda: session
    return TestClient(app, raise_server_exceptions=False)


def _fact_payloads(session: Session, model: type, corpus_id: str, snapshot_id: str) -> list[dict]:
    rows = list(
        session.scalars(
            select(model).where(model.corpus_id == corpus_id, model.snapshot_id == snapshot_id)
        )
    )
    payloads = []
    for row in rows:
        payloads.append({column.key: getattr(row, column.key) for column in row.__table__.columns})
    payloads.sort(key=lambda item: tuple(str(item.get(key, "")) for key in sorted(item)))
    return payloads


def test_core_bulk_writes_match_tone_compute_and_facts(db_session: Session) -> None:
    archive = build_tone_archive(db_session, chat_id="m6-bulk-tone")
    written = build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    facts = _fact_payloads(db_session, SnapshotToneFact, archive.corpus.id, archive.snapshot.id)
    signs = _fact_payloads(db_session, SnapshotSignUse, archive.corpus.id, archive.snapshot.id)
    assert written == len(facts)
    assert facts
    assert signs
    incremental = build_tone_facts_incremental(
        db_session, archive.corpus.id, archive.snapshot.id, hardware_tier="cpu_only"
    )
    db_session.commit()
    again = _fact_payloads(db_session, SnapshotToneFact, archive.corpus.id, archive.snapshot.id)
    assert incremental["status"] in {"done", "partial", "bounded"}
    assert again == facts


def test_core_bulk_writes_match_message_facts_voice_and_cascades(db_session: Session) -> None:
    archive = build_tone_archive(db_session, chat_id="m6-bulk-derived")
    scan = scan_snapshot(db_session, archive.corpus.id, archive.snapshot.id)
    written_facts = replace_message_facts(db_session, scan)
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    voice_written = snapshot_voice_facts(db_session, archive.corpus.id, archive.snapshot.id)
    irony_written = snapshot_irony_pairs(db_session, archive.corpus.id, archive.snapshot.id)
    cascade_written = snapshot_reaction_cascades(
        db_session, archive.corpus.id, archive.snapshot.id
    )
    db_session.commit()
    message_facts = list(
        db_session.scalars(
            select(PersonMessageFact).where(
                PersonMessageFact.corpus_id == archive.corpus.id,
                PersonMessageFact.snapshot_id == archive.snapshot.id,
            )
        )
    )
    voices = list(
        db_session.scalars(
            select(SnapshotVoiceFact).where(
                SnapshotVoiceFact.corpus_id == archive.corpus.id,
                SnapshotVoiceFact.snapshot_id == archive.snapshot.id,
            )
        )
    )
    cascades = list(
        db_session.scalars(
            select(SnapshotReactionCascade).where(
                SnapshotReactionCascade.corpus_id == archive.corpus.id,
                SnapshotReactionCascade.snapshot_id == archive.snapshot.id,
            )
        )
    )
    irony = list(
        db_session.scalars(
            select(SnapshotIronyPair).where(
                SnapshotIronyPair.corpus_id == archive.corpus.id,
                SnapshotIronyPair.snapshot_id == archive.snapshot.id,
            )
        )
    )
    assert written_facts == len(message_facts) == len(scan.rows)
    assert voice_written == len(voices)
    assert cascade_written == len(cascades)
    assert irony_written == len(irony)
    assert all(row.talk_id for row in message_facts)
    assert all(row.voice_kind for row in voices)
    assert all(row.state == "ok" for row in cascades)


def _naive_recency(member: Member, when: datetime) -> float:
    score = 0.0
    tau = RECENCY_TAU.total_seconds()
    for moment in member.message_times:
        if moment >= when:
            continue
        delta = (when - moment).total_seconds()
        score += math.exp(-delta / tau)
    return score


def _original_co_presence(
    member: Member,
    when: datetime,
    conversation_times: dict[str, list[tuple[datetime, str]]],
) -> float:
    window = timedelta(minutes=15)
    hits = 0
    for times in conversation_times.values():
        for moment, pid in times:
            if pid != member.participant_id:
                continue
            if abs((when - moment).total_seconds()) <= window.total_seconds() and moment < when:
                hits += 1
    return float(hits)


def _member(participant_id: str, times: list[datetime]) -> Member:
    return Member(
        participant_id=participant_id,
        display_name="Аня",
        names={"Аня"},
        licensed={"аня"},
        gender=None,
        first_seen=times[0] if times else None,
        last_seen=times[-1] if times else None,
        message_times=times,
    )


def test_cpie_bisect_recency_and_co_presence_parity_and_complexity() -> None:
    start = datetime(2024, 4, 1, 12, 0, tzinfo=UTC)
    times = [start + timedelta(seconds=index * 7) for index in range(4000)]
    member = _member("p-bisect", times)
    conversation_times = {"chat": [(moment, member.participant_id) for moment in times]}
    speaker_times = _speaker_times(conversation_times)
    probes = [times[0], times[17], times[1999], times[-1] + timedelta(minutes=3)]
    for when in probes:
        assert _recency(member, when) == _naive_recency(member, when)
        assert _co_presence(member, when, speaker_times) == _original_co_presence(
            member, when, conversation_times
        )
    naive_started = time.perf_counter()
    for when in times[::20]:
        _original_co_presence(member, when, conversation_times)
        _naive_recency(member, when)
    naive_elapsed = time.perf_counter() - naive_started
    bisect_started = time.perf_counter()
    for when in times[::20]:
        _co_presence(member, when, speaker_times)
        _recency(member, when)
    bisect_elapsed = time.perf_counter() - bisect_started
    assert bisect_elapsed <= naive_elapsed * 1.5 or bisect_elapsed < 0.25


def test_cpie_co_presence_parity_under_confirmed_identity_links() -> None:
    start = datetime(2024, 4, 1, 12, 0, tzinfo=UTC)
    owner_times = [start, start + timedelta(minutes=2)]
    alias_times = [start + timedelta(minutes=1)]
    conversation_times = {
        "chat": [
            (owner_times[0], "A"),
            (alias_times[0], "B"),
            (owner_times[1], "A"),
        ]
    }
    speaker_times = _speaker_times(conversation_times)
    # _load_members overwrites members[owner] with the last linked participant.
    member = _member("A", alias_times)
    when = start + timedelta(minutes=3)
    original = _original_co_presence(member, when, conversation_times)
    assert original == 2.0
    assert _co_presence(member, when, speaker_times) == original
    assert speaker_times["A"] == owner_times
    assert speaker_times["B"] == alias_times


def test_shared_morph_analyzer_identity_across_wired_modules() -> None:
    shared = get_morph_analyzer()
    assert cues_morph() is shared
    assert topics_morph() is shared
    assert visibility_morph() is shared
    assert resolver_morph() is shared
    assert psych_morph() is shared
    assert lab_morph() is shared
    assert unicodedata.normalize("NFC", "елка") != unicodedata.normalize("NFC", "ёлка")
    assert unicodedata.normalize("NFC", "все") != unicodedata.normalize("NFC", "всё")
    assert nfc_casefold("елка") != nfc_casefold("ёлка")
    assert nfc_casefold("все") != nfc_casefold("всё")
    clear_lemma_pos_cache()
    lemma_pos("елка")
    lemma_pos("ёлка")
    lemma_pos("все")
    lemma_pos("всё")
    assert lemma_pos_cache_info().currsize == 4
    assert lemma_pos_cache_info().misses == 4


def test_phrase_scan_works_without_snapshot_facts_and_skips_source_name(
    db_session: Session,
) -> None:
    rows = [
        {"sender": "Аня", "text": "наш стенд готов", "external_id": "1"},
        {
            "sender": "Вера",
            "text": "цитата про стенд",
            "external_id": "2",
            "raw_metadata": {"source_sender_name": "Аня"},
        },
    ]
    archive = build_tone_archive(db_session, rows=rows, chat_id="m6-phrases-fallback")
    scanned = phrase_rows(db_session, archive.corpus.id, archive.snapshot.id)
    quoted = next(row for row in scanned if row["message_id"] == archive.messages["2"].id)
    assert quoted["source_sender_name"] == "Аня"
    assert "аня" not in quoted["lemmas"]


def _collect_pages(client: TestClient, path: str, params: dict, item_key: str) -> list[dict]:
    collected: list[dict] = []
    cursor = None
    seen_cursors: set[str] = set()
    while True:
        query = dict(params)
        if cursor is not None:
            query["cursor"] = cursor
        response = client.get(path, params=query)
        assert response.status_code == 200, response.text
        body = response.json()
        page = body[item_key] if item_key in body else body["llm_queue"]["jobs"]
        collected.extend(page)
        if not body["has_more"]:
            assert body["next_cursor"] is None
            break
        assert body["next_cursor"]
        assert body["next_cursor"] not in seen_cursors
        seen_cursors.add(body["next_cursor"])
        cursor = body["next_cursor"]
    return collected


def test_multiplex_edges_pagination_round_trip(db_session: Session) -> None:
    archive = build_tone_archive(db_session, chat_id="m6-multiplex-page")
    people = list(archive.participants.values())
    layers = ("reply", "mention", "reaction")
    for index, layer in enumerate(layers):
        db_session.add(
            MultiplexPairEdge(
                id=new_id(),
                corpus_id=archive.corpus.id,
                snapshot_id=archive.snapshot.id,
                run_id=new_id(),
                src_id=people[index % len(people)].id,
                dst_id=people[(index + 1) % len(people)].id,
                layer=layer,
                weight=float(index + 1),
                n_events=index + 1,
                n_days=1,
                unresolved_mass=0.0,
                sign=None,
                sign_basis=None,
                state="shown",
            )
        )
    db_session.commit()
    client = _profiles_client(db_session)
    path = f"/api/corpora/{archive.corpus.id}/multiplex/edges"
    full = client.get(path, params={"snapshot_id": archive.snapshot.id})
    assert full.status_code == 200, full.text
    assert full.json()["has_more"] is False
    assert full.json()["next_cursor"] is None
    assert len(full.json()["items"]) == 3
    paged = _collect_pages(
        client,
        path,
        {"snapshot_id": archive.snapshot.id, "limit": 1},
        "items",
    )
    assert [item["id"] for item in paged] == [item["id"] for item in full.json()["items"]]
    first = client.get(path, params={"snapshot_id": archive.snapshot.id, "limit": 1})
    second = client.get(
        path,
        params={
            "snapshot_id": archive.snapshot.id,
            "limit": 1,
            "cursor": first.json()["next_cursor"],
        },
    )
    assert first.json()["items"][0]["id"] != second.json()["items"][0]["id"]
    bad = client.get(
        path,
        params={"snapshot_id": archive.snapshot.id, "limit": 1, "cursor": "not-a-cursor"},
    )
    assert bad.status_code == 422


def test_irony_pairs_pagination_round_trip(db_session: Session) -> None:
    archive = build_tone_archive(db_session, chat_id="m6-irony-page")
    client = _tone_client(db_session)
    built = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/facts/build",
        json={"snapshot_id": archive.snapshot.id},
    )
    assert built.status_code == 200, built.text
    message_ids = [archive.messages[key].id for key in ("1", "2", "3", "4")]
    revision_ids = [archive.revisions[key].id for key in ("1", "2", "3", "4")]
    for index in range(3):
        db_session.add(
            SnapshotIronyPair(
                snapshot_id=archive.snapshot.id,
                message_id=message_ids[index],
                next_message_id=message_ids[index + 1],
                corpus_id=archive.corpus.id,
                revision_id=revision_ids[index],
                candidate=True,
                owner_collision=False,
                repair_outcome="unresolved",
                state="ok",
            )
        )
    db_session.commit()
    path = f"/api/corpora/{archive.corpus.id}/tone/irony-pairs"
    full = client.get(path, params={"snapshot_id": archive.snapshot.id})
    assert full.status_code == 200, full.text
    assert full.json()["has_more"] is False
    assert len(full.json()["items"]) == 3
    paged = _collect_pages(
        client,
        path,
        {"snapshot_id": archive.snapshot.id, "limit": 1},
        "items",
    )
    assert [item["message_id"] for item in paged] == [
        item["message_id"] for item in full.json()["items"]
    ]
    first = client.get(path, params={"snapshot_id": archive.snapshot.id, "limit": 1})
    second = client.get(
        path,
        params={
            "snapshot_id": archive.snapshot.id,
            "limit": 1,
            "cursor": first.json()["next_cursor"],
        },
    )
    assert first.json()["items"][0]["message_id"] != second.json()["items"][0]["message_id"]
    bad = client.get(
        path,
        params={"snapshot_id": archive.snapshot.id, "limit": 1, "cursor": "%%%"},
    )
    assert bad.status_code == 422


def test_compute_status_group_by_and_job_pagination(db_session: Session) -> None:
    archive = build_tone_archive(db_session, chat_id="m6-status-page")
    client = _tone_client(db_session)
    built = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/facts/build",
        json={"snapshot_id": archive.snapshot.id},
    )
    assert built.status_code == 200, built.text
    for key in ("1", "2", "3"):
        enqueue_llm_job(
            db_session,
            archive.corpus.id,
            archive.snapshot.id,
            "llm_tone",
            archive.messages[key].id,
            archive.revisions[key].id,
        )
    db_session.commit()
    path = f"/api/corpora/{archive.corpus.id}/tone/compute/status"
    status = client.get(path, params={"snapshot_id": archive.snapshot.id})
    assert status.status_code == 200, status.text
    body = status.json()
    assert body["llm_queue"]["total"] == 3
    assert body["llm_queue"]["by_status"]["pending"] == 3
    counted = dict(
        db_session.execute(
            select(LlmJobQueue.status, func.count())
            .where(
                LlmJobQueue.corpus_id == archive.corpus.id,
                LlmJobQueue.snapshot_id == archive.snapshot.id,
            )
            .group_by(LlmJobQueue.status)
        ).all()
    )
    assert counted == {"pending": 3}
    paged = _collect_pages(
        client,
        path,
        {"snapshot_id": archive.snapshot.id, "jobs_limit": 1},
        "jobs",
    )
    assert len(paged) == 3
    assert len({item["id"] for item in paged}) == 3
    first = client.get(
        path, params={"snapshot_id": archive.snapshot.id, "jobs_limit": 1}
    )
    second = client.get(
        path,
        params={
            "snapshot_id": archive.snapshot.id,
            "jobs_limit": 1,
            "cursor": first.json()["next_cursor"],
        },
    )
    assert first.json()["llm_queue"]["jobs"][0]["id"] != second.json()["llm_queue"]["jobs"][0]["id"]
    bad = client.get(
        path,
        params={"snapshot_id": archive.snapshot.id, "jobs_limit": 1, "cursor": "bad"},
    )
    assert bad.status_code == 422
