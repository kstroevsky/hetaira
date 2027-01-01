from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from tone_archive import build_tone_archive

from prometheus_observatory.annotation_workbench import AnnotationWorkbenchService
from prometheus_observatory.api_tone import router
from prometheus_observatory.codebooks import register_codebooks
from prometheus_observatory.database import get_session
from prometheus_observatory.models import (
    AnnotationSet,
    AnnotationUnit,
    CorpusSnapshot,
    GoldTaskJudgment,
)
from prometheus_observatory.tone.census import (
    carry_readings,
    form03_prevalence,
    lottery_key,
    lottery_sample,
    part_share_allowed,
    population_rows,
)
from prometheus_observatory.tone.facts import build_tone_facts


def test_lottery_is_deterministic_and_excludes_forwards_and_service(db_session: Session) -> None:
    archive = build_tone_archive(db_session)
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    population = population_rows(db_session, archive.corpus.id, archive.snapshot.id)
    ids = {row["telegram_message_id"] for row in population}
    assert "6" not in ids
    assert "7" not in ids
    first, diag = lottery_sample(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        seed="seed-1",
        target_size=4,
        cue_version="tone-cues-ru@0.2.0",
        codebook_version="0.2.0",
    )
    second, _ = lottery_sample(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        seed="seed-1",
        target_size=4,
        cue_version="tone-cues-ru@0.2.0",
        codebook_version="0.2.0",
    )
    assert [row["message_id"] for row in first] == [row["message_id"] for row in second]
    assert diag["strategy"] == "probability-by-cue-v1"
    assert all("cell" in row["strata"] for row in first)
    key_a = lottery_key("seed-1", "chat-invented-1", "2")
    key_b = lottery_key("seed-1", "chat-invented-1", "2")
    assert key_a == key_b


def test_form03_unresolved_widens_and_part_floor() -> None:
    cells = {
        "act": {"N": 20, "n": 10, "a": 4, "b": 4, "u": 2},
        "sharp": {"N": 20, "n": 10, "a": 1, "b": 8, "u": 1},
        "play": {"N": 20, "n": 10, "a": 6, "b": 3, "u": 1},
        "none": {"N": 40, "n": 20, "a": 2, "b": 10, "u": 8},
    }
    result = form03_prevalence(cells, seed="form03-test")
    assert result["manski_upper"] >= result["manski_lower"]
    assert result["unresolved_share"] > 0
    assert part_share_allowed(149) is False
    assert part_share_allowed(150) is True


def test_form03_unread_cell_keeps_mass_and_widens_manski() -> None:
    cells = {
        "act": {"N": 50, "n": 0, "a": 0, "b": 0, "u": 0},
        "sharp": {"N": 50, "n": 10, "a": 2, "b": 8, "u": 0},
        "play": {"N": 0, "n": 0, "a": 0, "b": 0, "u": 0},
        "none": {"N": 0, "n": 0, "a": 0, "b": 0, "u": 0},
    }
    result = form03_prevalence(cells, seed="unread-cell")
    assert result["primary_median"] is None
    assert result["primary_low"] is None
    assert result["primary_high"] is None
    assert result["manski_lower"] == pytest.approx(0.1, abs=0.05)
    assert result["manski_upper"] >= 0.5
    assert result["material_unresolved"] is True
    assert result["unresolved_material"] is True
    assert result["unresolved_share"] >= 0.5


def test_carry_readings_copies_judgments_and_reports_gap_ids(db_session: Session) -> None:
    register_codebooks(db_session)
    old = build_tone_archive(db_session, chat_id="chat-carry")
    build_tone_facts(db_session, old.corpus.id, old.snapshot.id)
    db_session.commit()
    service = AnnotationWorkbenchService(db_session)
    created = service.create_set(
        corpus_id=old.corpus.id,
        snapshot_id=old.snapshot.id,
        name="carry-source",
        target_size=2,
        codebook_key="tone-ru",
        codebook_version="0.2.0",
        seed="carry-seed",
        required_tasks=["tone_key"],
        judgment_protocol="single_reader_census_v1",
    )
    units = list(
        db_session.scalars(
            select(AnnotationUnit).where(AnnotationUnit.annotation_set_id == created.id)
        )
    )
    for unit in units:
        service.submit_task_judgment(
            unit.id,
            "tone_key",
            "FINAL",
            status="ABSENT",
            annotator="owner-reader",
            annotations=[],
        )
    new = build_tone_archive(db_session, name="Новый", chat_id="chat-carry")
    payload = carry_readings(db_session, old.corpus.id, new.corpus.id)
    db_session.commit()
    assert payload["carried_count"] == len(units)
    assert payload["gap_count"] == 0
    carried_sets = list(
        db_session.scalars(select(AnnotationSet).where(AnnotationSet.corpus_id == new.corpus.id))
    )
    assert carried_sets
    carried_judgments = list(
        db_session.scalars(
            select(GoldTaskJudgment).where(
                GoldTaskJudgment.annotation_set_id == carried_sets[0].id
            )
        )
    )
    assert carried_judgments
    assert all(row.status == "ABSENT" for row in carried_judgments)
    changed = build_tone_archive(
        db_session,
        name="Изменённый",
        chat_id="chat-carry",
        rows=[{"sender": "Аня", "text": "Другой текст.", "external_id": "1"}],
    )
    gaps = carry_readings(db_session, old.corpus.id, changed.corpus.id)
    assert gaps["gap_count"] >= 1
    assert gaps["gap_message_ids"]


def test_carry_readings_pins_target_snapshot_id(db_session: Session) -> None:
    register_codebooks(db_session)
    old = build_tone_archive(db_session, chat_id="chat-carry-pin")
    build_tone_facts(db_session, old.corpus.id, old.snapshot.id)
    db_session.commit()
    service = AnnotationWorkbenchService(db_session)
    created = service.create_set(
        corpus_id=old.corpus.id,
        snapshot_id=old.snapshot.id,
        name="carry-pin-source",
        target_size=2,
        codebook_key="tone-ru",
        codebook_version="0.2.0",
        seed="carry-pin-seed",
        required_tasks=["tone_key"],
        judgment_protocol="single_reader_census_v1",
    )
    units = list(
        db_session.scalars(
            select(AnnotationUnit).where(AnnotationUnit.annotation_set_id == created.id)
        )
    )
    for unit in units:
        service.submit_task_judgment(
            unit.id,
            "tone_key",
            "FINAL",
            status="ABSENT",
            annotator="owner-reader",
            annotations=[],
        )
    new = build_tone_archive(db_session, name="Новый пин", chat_id="chat-carry-pin")
    later = CorpusSnapshot(
        corpus_id=new.corpus.id,
        source_hash="c" * 64,
        manifest_hash="d" * 64,
        message_count=0,
        label="later-empty",
        created_at=datetime.now(UTC) + timedelta(days=1),
    )
    db_session.add(later)
    db_session.commit()
    pinned = carry_readings(
        db_session,
        old.corpus.id,
        new.corpus.id,
        target_snapshot_id=new.snapshot.id,
    )
    db_session.commit()
    assert pinned["carried_count"] == len(units)
    carried_sets = list(
        db_session.scalars(select(AnnotationSet).where(AnnotationSet.corpus_id == new.corpus.id))
    )
    assert carried_sets
    assert all(item.snapshot_id == new.snapshot.id for item in carried_sets)
    latest = carry_readings(db_session, old.corpus.id, new.corpus.id)
    assert latest["gap_count"] >= 1
    with pytest.raises(ValueError, match="snapshot_not_found"):
        carry_readings(
            db_session,
            old.corpus.id,
            new.corpus.id,
            target_snapshot_id=old.snapshot.id,
        )


def test_census_carry_http_pins_posted_snapshot_id(db_session: Session) -> None:
    register_codebooks(db_session)
    old = build_tone_archive(db_session, chat_id="chat-carry-http-pin")
    build_tone_facts(db_session, old.corpus.id, old.snapshot.id)
    db_session.commit()
    service = AnnotationWorkbenchService(db_session)
    created = service.create_set(
        corpus_id=old.corpus.id,
        snapshot_id=old.snapshot.id,
        name="carry-http-pin-source",
        target_size=2,
        codebook_key="tone-ru",
        codebook_version="0.2.0",
        seed="carry-http-pin-seed",
        required_tasks=["tone_key"],
        judgment_protocol="single_reader_census_v1",
    )
    units = list(
        db_session.scalars(
            select(AnnotationUnit).where(AnnotationUnit.annotation_set_id == created.id)
        )
    )
    for unit in units:
        service.submit_task_judgment(
            unit.id,
            "tone_key",
            "FINAL",
            status="ABSENT",
            annotator="owner-reader",
            annotations=[],
        )
    new = build_tone_archive(db_session, name="Новый HTTP пин", chat_id="chat-carry-http-pin")
    assert old.conversation.external_id == new.conversation.external_id
    later = CorpusSnapshot(
        corpus_id=new.corpus.id,
        source_hash="e" * 64,
        manifest_hash="f" * 64,
        message_count=0,
        label="later-empty-http",
        created_at=datetime.now(UTC) + timedelta(days=1),
    )
    db_session.add(later)
    db_session.commit()
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: db_session
    client = TestClient(app, raise_server_exceptions=False)
    carried = client.post(
        f"/api/corpora/{new.corpus.id}/tone/census/carry",
        json={
            "snapshot_id": new.snapshot.id,
            "old_corpus_id": old.corpus.id,
            "confirm_cross_corpus": True,
        },
    )
    assert carried.status_code == 200, carried.text
    body = carried.json()
    assert body["snapshot_id"] == new.snapshot.id
    assert body["carried_count"] == len(units)
    carried_sets = list(
        db_session.scalars(select(AnnotationSet).where(AnnotationSet.corpus_id == new.corpus.id))
    )
    assert carried_sets
    assert all(item.snapshot_id == new.snapshot.id for item in carried_sets)
    assert all(item.snapshot_id != later.id for item in carried_sets)


def test_lottery_requires_snapshot_tone_facts(db_session: Session) -> None:
    archive = build_tone_archive(db_session)
    with pytest.raises(ValueError, match="snapshot_tone_facts"):
        lottery_sample(
            db_session,
            archive.corpus.id,
            archive.snapshot.id,
            seed="seed-1",
            target_size=4,
            cue_version="tone-cues-ru@0.2.0",
            codebook_version="0.2.0",
        )
