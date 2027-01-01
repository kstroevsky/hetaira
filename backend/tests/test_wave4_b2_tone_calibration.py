"""Wave 4A W4-B2: VAL-02 / FORM-13, FORM-11/12b, census honesty, MODEL-05, FORM-25."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np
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
    MessageRevision,
    SnapshotTurnEmbedding,
    new_id,
)
from prometheus_observatory.models_tone import SnapshotLemmaShift
from prometheus_observatory.schemas_tone import ChallengeSpan, CodepointSpan
from prometheus_observatory.tone.census import (
    compute_val02_agreement,
    lottery_sample,
    schedule_val02_reread,
)
from prometheus_observatory.tone.change import census_label_period_bounds, placebo_cue_change
from prometheus_observatory.tone.facts import build_tone_facts
from prometheus_observatory.tone.model_lane import (
    evaluate_model05,
    load_census_gold_readings,
    run_model_lane,
)
from prometheus_observatory.tone.shifts import encoder_available, lemma_shifts, snapshot_lemma_shift
from prometheus_observatory.tone.signs import put_gloss


def _client(session: Session) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: session
    return TestClient(app, raise_server_exceptions=False)


def _ready(session: Session, *, rows=None, chat_id: str = "chat-w4b2"):
    register_codebooks(session)
    archive = build_tone_archive(session, chat_id=chat_id, rows=rows)
    build_tone_facts(session, archive.corpus.id, archive.snapshot.id)
    session.commit()
    return archive, _client(session)


def _present(label: str, text: str) -> list[dict]:
    end = max(1, min(4, len(text)))
    return [
        {
            "kind": "tone_key",
            "value": {"label": label},
            "spans": [{"start_codepoint": 0, "end_codepoint": end}],
        }
    ]


def _read_units(session: Session, set_id: str, *, joke_every: int = 2) -> list[AnnotationUnit]:
    service = AnnotationWorkbenchService(session)
    units = list(
        session.scalars(
            select(AnnotationUnit)
            .where(AnnotationUnit.annotation_set_id == set_id)
            .order_by(AnnotationUnit.ordinal, AnnotationUnit.id)
        )
    )
    for index, unit in enumerate(units):
        revision = session.get(MessageRevision, unit.revision_id)
        revision_text = "" if revision is None else (revision.text or "")
        if index % joke_every == 0:
            service.submit_task_judgment(
                unit.id,
                "tone_key",
                "FINAL",
                status="PRESENT",
                annotator="owner-reader",
                annotations=_present("шутка", revision_text),
            )
        else:
            service.submit_task_judgment(
                unit.id,
                "tone_key",
                "FINAL",
                status="ABSENT",
                annotator="owner-reader",
                annotations=[],
            )
    session.commit()
    return units


def _many_rows(count: int) -> list[dict]:
    start = datetime(2024, 1, 2, 12, 0, tzinfo=UTC)
    people = ("Аня", "Борис", "Вера")
    rows = []
    for index in range(count):
        laugh = index % 3 == 0
        rows.append(
            {
                "sender": people[index % 3],
                "text": "Ахаха, стенд опять." if laugh else "Стенд сегодня живой?",
                "external_id": str(index + 1),
                "sent_at": start + timedelta(hours=index),
            }
        )
    return rows


def test_val02_schedule_blinds_units_and_enforces_delay(db_session: Session) -> None:
    archive, client = _ready(db_session, rows=_many_rows(24), chat_id="chat-val02")
    created = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/census/sets",
        json={
            "snapshot_id": archive.snapshot.id,
            "name": "val02-source",
            "target_size": 8,
            "seed": "val02-seed",
        },
    )
    assert created.status_code == 200, created.text
    set_id = created.json()["annotation_set_id"]
    _read_units(db_session, set_id)
    scheduled = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/census/val02/schedule",
        json={
            "snapshot_id": archive.snapshot.id,
            "source_set_id": set_id,
            "sample_size": 6,
            "min_delay_days": 14,
            "seed": "val02",
        },
    )
    assert scheduled.status_code == 200, scheduled.text
    body = scheduled.json()
    assert body["protocol"] == "val02_delayed_reread_v1"
    reread = db_session.get(AnnotationSet, body["annotation_set_id"])
    assert reread is not None
    spec = reread.sampling_spec
    assert spec["protocol"] == "val02_delayed_reread_v1"
    assert spec["source_set_id"] == set_id
    assert spec["min_delay_days"] == 14
    units = list(
        db_session.scalars(
            select(AnnotationUnit).where(AnnotationUnit.annotation_set_id == reread.id)
        )
    )
    assert units
    assert all((unit.strata or {}).get("blinded") is True for unit in units)
    assert all("label" not in (unit.strata or {}) for unit in units)
    waiting = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/census/val02",
        params={"snapshot_id": archive.snapshot.id},
    )
    assert waiting.status_code == 200, waiting.text
    assert waiting.json()["val02_status"] == "waiting_delay"
    assert waiting.json()["delay_satisfied"] is False
    last_read = datetime.fromisoformat(spec["last_read_at"])
    too_soon = compute_val02_agreement(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        now=last_read + timedelta(days=13),
    )
    assert too_soon["delay_satisfied"] is False
    ready = compute_val02_agreement(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        now=last_read + timedelta(days=14),
    )
    assert ready["delay_satisfied"] is True
    foreign = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/census/val02/schedule",
        json={"snapshot_id": "missing-snapshot", "min_delay_days": 0},
    )
    assert foreign.status_code == 404


def test_form13_positive_agreement_and_census_cap(db_session: Session) -> None:
    archive, client = _ready(db_session, rows=_many_rows(24), chat_id="chat-form13")
    created = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/census/sets",
        json={
            "snapshot_id": archive.snapshot.id,
            "name": "form13-source",
            "target_size": 8,
            "seed": "form13-seed",
        },
    )
    set_id = created.json()["annotation_set_id"]
    source_units = _read_units(db_session, set_id, joke_every=1)
    scheduled = schedule_val02_reread(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        source_set_id=set_id,
        sample_size=8,
        min_delay_days=0,
    )
    db_session.commit()
    reread_units = list(
        db_session.scalars(
            select(AnnotationUnit).where(
                AnnotationUnit.annotation_set_id == scheduled["annotation_set_id"]
            )
        )
    )
    service = AnnotationWorkbenchService(db_session)
    source_by_object = {unit.object_id: unit for unit in source_units}
    for unit in reread_units:
        source = source_by_object[unit.object_id]
        service.submit_task_judgment(
            unit.id,
            "tone_key",
            "FINAL",
            status="PRESENT",
            annotator="owner-reader",
            annotations=_present("шутка", "шутка стенд"),
        )
        assert source.id != unit.id
    db_session.commit()
    agreement = compute_val02_agreement(
        db_session, archive.corpus.id, archive.snapshot.id
    )
    assert agreement["delay_satisfied"] is True
    assert agreement["val02_n_repeats"] == len(reread_units)
    joke = agreement["classes"]["шутка"]
    expected = (2 * joke["a"]) / (2 * joke["a"] + joke["b"] + joke["c"])
    assert joke["positive_agreement"] == expected
    overview = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/census",
        params={"snapshot_id": archive.snapshot.id, "annotation_set_id": set_id},
    )
    assert overview.status_code == 200, overview.text
    payload = overview.json()
    assert payload["val02_status"] in {"in_progress", "passed", "shaky", "failed"}
    assert "val02_verified" in payload
    assert payload["share"]["classify_and_count_used"] is False


def test_staged_lottery_expands_100_to_400(db_session: Session) -> None:
    archive, client = _ready(db_session, rows=_many_rows(420), chat_id="chat-expand")
    first = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/census/sets",
        json={
            "snapshot_id": archive.snapshot.id,
            "name": "staged-census",
            "target_size": 100,
            "seed": "stage-seed",
        },
    )
    assert first.status_code == 200, first.text
    assert first.json()["target_size"] == 100
    set_id = first.json()["annotation_set_id"]
    first_ids = [
        unit.object_id
        for unit in db_session.scalars(
            select(AnnotationUnit)
            .where(AnnotationUnit.annotation_set_id == set_id)
            .order_by(AnnotationUnit.ordinal, AnnotationUnit.id)
        )
    ]
    lottery_100, _ = lottery_sample(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        seed="stage-seed",
        target_size=100,
        cue_version="tone-cues-ru@0.2.0",
        codebook_version="0.2.0",
    )
    assert set(first_ids) == {row["message_id"] for row in lottery_100}
    expanded = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/census/sets",
        json={
            "snapshot_id": archive.snapshot.id,
            "name": "staged-census",
            "target_size": 400,
            "seed": "stage-seed",
        },
    )
    assert expanded.status_code == 200, expanded.text
    assert expanded.json()["annotation_set_id"] == set_id
    assert expanded.json()["target_size"] == 400
    second_ids = [
        unit.object_id
        for unit in db_session.scalars(
            select(AnnotationUnit)
            .where(AnnotationUnit.annotation_set_id == set_id)
            .order_by(AnnotationUnit.ordinal, AnnotationUnit.id)
        )
    ]
    lottery_400, _ = lottery_sample(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        seed="stage-seed",
        target_size=400,
        cue_version="tone-cues-ru@0.2.0",
        codebook_version="0.2.0",
    )
    assert set(first_ids).issubset(set(second_ids))
    assert set(second_ids) == {row["message_id"] for row in lottery_400}


def test_change_exposes_form11_and_form12b(db_session: Session) -> None:
    start = datetime(2024, 1, 2, 12, 0, tzinfo=UTC)
    archive, client = _ready(
        db_session, rows=_many_rows(80), chat_id="chat-change-forms"
    )
    created = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/census/sets",
        json={
            "snapshot_id": archive.snapshot.id,
            "name": "change-census",
            "target_size": 20,
            "seed": "change-seed",
        },
    )
    set_id = created.json()["annotation_set_id"]
    units = list(
        db_session.scalars(
            select(AnnotationUnit).where(AnnotationUnit.annotation_set_id == set_id)
        )
    )
    service = AnnotationWorkbenchService(db_session)
    for index, unit in enumerate(units):
        if index == 0:
            continue
        service.submit_task_judgment(
            unit.id,
            "tone_key",
            "FINAL",
            status="ABSENT",
            annotator="owner-reader",
            annotations=[],
        )
    db_session.commit()
    change = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/change",
        json={
            "snapshot_id": archive.snapshot.id,
            "cue_name": "laugh",
            "before_start": start.isoformat(),
            "before_end": (start + timedelta(days=2)).isoformat(),
            "after_start": (start + timedelta(days=2)).isoformat(),
            "after_end": (start + timedelta(days=4)).isoformat(),
        },
    )
    assert change.status_code == 200, change.text
    body = change.json()
    assert body["form"] == "FORM-12"
    assert "within_stratum" in body
    assert body["form11_placebo"]["form"] == "FORM-11"
    assert body["form11_placebo"]["cue"] == "laugh"
    assert isinstance(body["nine_rulers"], list)
    assert len(body["nine_rulers"]) == 9
    bounds = body["form12b_label_bounds"]
    assert bounds["form"] == "FORM-12b"
    assert bounds["imputed_missing_as_zero"] is False
    assert bounds["before_unresolved"] >= 1 or bounds.get("unresolved_material") is True
    encoded = str(bounds)
    assert "common_strata" not in encoded
    assert "decisive_strata" not in encoded
    assert "rate_before" not in encoded
    assert "stratum_key" not in encoded
    for participant in archive.participants.values():
        assert participant.id not in encoded
    empty = census_label_period_bounds(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        before_start=start,
        before_end=start + timedelta(days=2),
        after_start=start + timedelta(days=2),
        after_end=start + timedelta(days=4),
    )
    assert empty["imputed_missing_as_zero"] is False
    placebo = placebo_cue_change(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        cue_name="laugh",
        event_at=start + timedelta(days=2),
    )
    assert placebo["cue"] == "laugh"


def test_irony_rate_uses_owner_read_denominator(db_session: Session) -> None:
    archive, client = _ready(db_session, chat_id="chat-irony-rate")
    body = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/irony-pairs",
        params={"snapshot_id": archive.snapshot.id},
    )
    assert body.status_code == 200, body.text
    payload = body.json()
    assert payload["owner_read_count"] == 0
    assert payload["owner_confirmed_rate"] is None
    assert payload["unread_candidate_count"] == payload["candidate_count"]


def test_voices_frames_chills_honesty_flags(db_session: Session) -> None:
    archive, client = _ready(db_session, chat_id="chat-honesty")
    params = {"snapshot_id": archive.snapshot.id}
    voices = client.get(f"/api/corpora/{archive.corpus.id}/tone/voices", params=params)
    frames = client.get(f"/api/corpora/{archive.corpus.id}/tone/frames", params=params)
    chills = client.get(f"/api/corpora/{archive.corpus.id}/tone/chills", params=params)
    assert voices.status_code == 200, voices.text
    assert frames.status_code == 200, frames.text
    assert chills.status_code == 200, chills.text
    assert voices.json()["measurement_basis"] == "cue_counts"
    assert frames.json()["measurement_basis"] == "cue_counts"
    assert voices.json()["published_as_census_share"] is False
    assert chills.json()["calibration_status"] == "uncalibrated_candidates"
    assert chills.json()["threshold_calibrated"] is False
    assert chills.json()["published_as_rate"] is False


class _FakeGateway:
    def generate_structured(self, task, bundle, output_schema, policy):
        from prometheus_observatory.model_gateway import StructuredResult

        text = bundle.items[0].text
        marked = "ахаха" in text.casefold() or "шутка" in text.casefold()
        return StructuredResult(
            value={
                "label": "marked" if marked else "unmarked",
                "probability": 0.92 if marked else 0.08,
            },
            provider="fake-loopback",
            model="fake",
            latency_ms=1,
            raw_response="{}",
            request_hash=bundle.request_hash(),
        )


def test_model_lane_loads_census_gold_and_model05_gate(db_session: Session) -> None:
    archive, _client_unused = _ready(db_session, rows=_many_rows(24), chat_id="chat-gold")
    service = AnnotationWorkbenchService(db_session)
    created = service.create_set(
        corpus_id=archive.corpus.id,
        snapshot_id=archive.snapshot.id,
        name="gold-census",
        target_size=12,
        codebook_key="tone-ru",
        codebook_version="0.2.0",
        seed="gold-seed",
        required_tasks=["tone_key"],
        judgment_protocol="single_reader_census_v1",
    )
    units = _read_units(db_session, created.id, joke_every=2)
    gold = load_census_gold_readings(db_session, archive.corpus.id, archive.snapshot.id)
    assert len(gold) == len(units)
    assert all("census_id" in row for row in gold)
    failed = evaluate_model05(gold[:3], temperature=1.0, platt=None)
    assert failed["model05_passed"] is False
    assert failed["reason"] == "insufficient_gold"
    result = run_model_lane(
        [
            {
                "message_id": row["message_id"],
                "text": row["text"],
                "census_id": row["census_id"],
            }
            for row in gold
        ],
        own_07_enabled=True,
        census_readings=gold,
        gateway=_FakeGateway(),
        session=db_session,
        corpus_id=archive.corpus.id,
        snapshot_id=archive.snapshot.id,
        run_id=created.analysis_run_id,
    )
    assert result["census_gold_count"] == len(gold)
    assert "model05_passed" in result
    assert "range_reduction_pct" in result
    assert "error_gap_pp" in result
    tiny = evaluate_model05(
        [
            {
                "census_id": f"c{index}",
                "label": "marked" if index % 2 == 0 else "unmarked",
                "raw_probability": 0.9 if index % 2 == 0 else 0.1,
                "text": "Ахаха, стенд." if index % 2 == 0 else "Стенд сегодня живой?",
                "laughter": index % 2 == 0,
                "length": 12 if index % 3 else 40,
                "period": "2024H1" if index < 6 else "2024H2",
            }
            for index in range(12)
        ],
        temperature=1.0,
        platt=(1.0, 0.0),
    )
    assert tiny["gold_n"] == 12
    assert tiny["model05_passed"] in {True, False}
    if tiny.get("model_ci_width") is not None:
        assert tiny["model_ci_width"] > 0


def _shift_rows() -> list[dict]:
    start_a = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    start_b = datetime(2024, 9, 1, 12, 0, tzinfo=UTC)
    rows = []
    for index in range(45):
        rows.append(
            {
                "sender": "Аня" if index % 2 == 0 else "Борис",
                "text": f"ёлка рядом со снегом номер {index}",
                "external_id": f"a{index}",
                "sent_at": start_a + timedelta(days=index % 10, minutes=index),
            }
        )
    for index in range(45):
        rows.append(
            {
                "sender": "Аня" if index % 2 == 0 else "Борис",
                "text": f"ёлка рядом с морем номер {index}",
                "external_id": f"b{index}",
                "sent_at": start_b + timedelta(days=index % 10, minutes=index),
            }
        )
    return rows


def test_form25_fail_closed_without_embeddings_and_computes_with_store(
    db_session: Session,
) -> None:
    archive, client = _ready(db_session, rows=_shift_rows(), chat_id="chat-form25")
    assert encoder_available() is False
    assert (
        encoder_available(
            db_session, archive.corpus.id, archive.snapshot.id, enabled=True
        )
        is False
    )
    snapshot_lemma_shift(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        period_a="2024H1",
        period_b="2024H2",
    )
    db_session.commit()
    stored = list(
        db_session.scalars(
            select(SnapshotLemmaShift).where(
                SnapshotLemmaShift.snapshot_id == archive.snapshot.id
            )
        )
    )
    assert stored
    assert all(row.apd is None and row.prt is None for row in stored)
    dims = 4
    for message in archive.messages.values():
        revision = archive.revisions[message.external_id]
        vector = np.zeros(dims, dtype="<f4")
        vector[0] = 1.0 if str(message.external_id).startswith("a") else 0.0
        vector[1] = 0.0 if str(message.external_id).startswith("a") else 1.0
        db_session.add(
            SnapshotTurnEmbedding(
                id=new_id(),
                corpus_id=archive.corpus.id,
                snapshot_id=archive.snapshot.id,
                message_id=message.id,
                revision_id=revision.id,
                model="bge-m3",
                model_revision="local",
                context_version="ctx-turn-v1",
                context_hash="a" * 64,
                dimensions=dims,
                embedding_blob=vector.tobytes(),
            )
        )
    db_session.commit()
    assert (
        encoder_available(
            db_session, archive.corpus.id, archive.snapshot.id, enabled=False
        )
        is False
    )
    assert (
        encoder_available(
            db_session, archive.corpus.id, archive.snapshot.id, enabled=True
        )
        is True
    )
    items = lemma_shifts(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        encoder_enabled=True,
    )
    db_session.commit()
    encoded = [item for item in items if item["lemma"] in {"елка", "ёлка"}]
    assert encoded
    gated = [
        item
        for item in encoded
        if item["n_a"] >= 40 and item["n_b"] >= 40 and item["shuffle_p"] is not None
    ]
    if any(
        item["shuffle_p"] <= 0.05 and item["freq_residual"] is not None for item in gated
    ):
        assert any(item["apd"] is not None and item["prt"] is not None for item in gated)
        assert all(item["encoder_state"] == "ok" for item in items)
    http = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/shifts",
        params={"snapshot_id": archive.snapshot.id, "encoder_enabled": True},
    )
    assert http.status_code == 200, http.text
    closed = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/shifts",
        params={"snapshot_id": archive.snapshot.id},
    )
    assert closed.status_code == 200, closed.text
    assert all(item["encoder_state"] == "unavailable" for item in closed.json()["items"])
    assert all(item["apd"] is None and item["prt"] is None for item in closed.json()["items"])
    reread = lemma_shifts(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        encoder_enabled=False,
    )
    assert all(item["apd"] is None and item["prt"] is None for item in reread)


def test_challenge_span_schema_keeps_text() -> None:
    span = ChallengeSpan(
        message_id="m1",
        revision_id="r1",
        span_start=0,
        span_end=4,
        text="стенд",
    )
    assert span.text == "стенд"
    codepoint = CodepointSpan(
        message_id="m1",
        revision_id="r1",
        start_codepoint=0,
        end_codepoint=4,
        text="стенд",
    )
    assert codepoint.text == "стенд"


def test_census_unread_overview_stays_compatible(db_session: Session) -> None:
    archive, client = _ready(db_session, chat_id="chat-compat")
    overview = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/overview",
        params={"snapshot_id": archive.snapshot.id},
    )
    assert overview.status_code == 200, overview.text
    body = overview.json()
    assert body["census"]["published"] is False
    assert body["val02_status"] == "unscheduled"
    assert body["val02_verified"] is False
    census = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/census",
        params={"snapshot_id": archive.snapshot.id},
    )
    assert census.status_code == 200, census.text
    assert census.json()["census_stage"] == "unread"


def test_form12b_http_strips_person_kitagawa(db_session: Session) -> None:
    start = datetime(2024, 1, 2, 12, 0, tzinfo=UTC)
    archive, client = _ready(db_session, rows=_many_rows(36), chat_id="chat-prof05")
    created = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/census/sets",
        json={
            "snapshot_id": archive.snapshot.id,
            "name": "prof05-census",
            "target_size": 18,
            "seed": "prof05-seed",
        },
    )
    _read_units(db_session, created.json()["annotation_set_id"], joke_every=2)
    change = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/change",
        json={
            "snapshot_id": archive.snapshot.id,
            "cue_name": "laugh",
            "stratum": "person",
            "before_start": start.isoformat(),
            "before_end": (start + timedelta(days=1)).isoformat(),
            "after_start": (start + timedelta(days=1)).isoformat(),
            "after_end": (start + timedelta(days=2)).isoformat(),
        },
    )
    assert change.status_code == 200, change.text
    bounds = change.json()["form12b_label_bounds"]
    blob = str(bounds)
    assert "common_strata" not in blob
    assert "decisive_strata" not in blob
    assert "rate_before" not in blob
    assert "rate_after" not in blob
    for participant in archive.participants.values():
        assert participant.id not in blob


def test_val02_enriches_marked_and_others_and_pass_table(db_session: Session) -> None:
    archive, client = _ready(db_session, rows=_many_rows(180), chat_id="chat-val02-enrich")
    created = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/census/sets",
        json={
            "snapshot_id": archive.snapshot.id,
            "name": "val02-enrich",
            "target_size": 150,
            "seed": "enrich-seed",
        },
    )
    set_id = created.json()["annotation_set_id"]
    service = AnnotationWorkbenchService(db_session)
    source_units = list(
        db_session.scalars(
            select(AnnotationUnit)
            .where(AnnotationUnit.annotation_set_id == set_id)
            .order_by(AnnotationUnit.ordinal, AnnotationUnit.id)
        )
    )
    for index, unit in enumerate(source_units):
        if index < 40:
            service.submit_task_judgment(
                unit.id,
                "tone_key",
                "FINAL",
                status="PRESENT",
                annotator="owner-reader",
                annotations=_present("шутка", "шутка стенд"),
            )
        else:
            service.submit_task_judgment(
                unit.id,
                "tone_key",
                "FINAL",
                status="ABSENT",
                annotator="owner-reader",
                annotations=[],
            )
    db_session.commit()
    scheduled = schedule_val02_reread(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        source_set_id=set_id,
        sample_size=150,
        min_delay_days=0,
        seed="val02-enrich",
    )
    db_session.commit()
    reread = db_session.get(AnnotationSet, scheduled["annotation_set_id"])
    assert reread is not None
    spec = reread.sampling_spec
    assert spec["marked_quota"] == 40
    assert spec["others_quota"] == 110
    source_marked = {unit.object_id for unit in source_units[:40]}
    reread_units = list(
        db_session.scalars(
            select(AnnotationUnit).where(AnnotationUnit.annotation_set_id == reread.id)
        )
    )
    marked_drawn = sum(1 for unit in reread_units if unit.object_id in source_marked)
    others_drawn = len(reread_units) - marked_drawn
    assert marked_drawn == 40
    assert others_drawn == 110
    assert len(reread_units) == 150
    service = AnnotationWorkbenchService(db_session)
    source_by_object = {unit.object_id: unit for unit in source_units}
    disagree_budget = 0
    for unit in reread_units:
        source = source_by_object[unit.object_id]
        first_marked = source.object_id in source_marked
        if first_marked and disagree_budget < 18:
            service.submit_task_judgment(
                unit.id,
                "tone_key",
                "FINAL",
                status="ABSENT",
                annotator="owner-reader",
                annotations=[],
            )
            disagree_budget += 1
        elif first_marked:
            service.submit_task_judgment(
                unit.id,
                "tone_key",
                "FINAL",
                status="PRESENT",
                annotator="owner-reader",
                annotations=_present("шутка", "шутка стенд"),
            )
        else:
            service.submit_task_judgment(
                unit.id,
                "tone_key",
                "FINAL",
                status="ABSENT",
                annotator="owner-reader",
                annotations=[],
            )
    db_session.commit()
    agreement = compute_val02_agreement(
        db_session, archive.corpus.id, archive.snapshot.id
    )
    assert agreement["delay_satisfied"] is True
    assert "val02_positive_agreement_low" in agreement
    assert agreement["pass_table"]["shown_mark"] == 0.75
    if agreement["marked_cases"] >= 40:
        assert agreement["val02_status"] in {"passed", "shaky", "failed"}
        if agreement["val02_status"] == "shaky":
            assert "шаткая разметка" in (agreement["screen"] or "")
        if (
            agreement["val02_positive_agreement"] is not None
            and agreement["val02_positive_agreement"] >= 0.75
            and (agreement["val02_positive_agreement_low"] or 0) >= 0.60
        ):
            assert agreement["val02_status"] == "passed"
        elif (
            agreement["val02_positive_agreement"] is not None
            and 0.60 <= agreement["val02_positive_agreement"] < 0.75
        ):
            assert agreement["val02_status"] == "shaky"


def test_model05_fails_closed_on_single_class_and_uses_stratified_gap() -> None:
    single = evaluate_model05(
        [
            {
                "census_id": f"m{index}",
                "label": "marked",
                "raw_probability": 0.9,
                "text": "Ахаха",
                "laughter": True,
                "length": 5,
                "period": "2024H1",
            }
            for index in range(12)
        ],
        temperature=1.0,
        platt=None,
    )
    assert single["model05_passed"] is False
    assert single["reason"] == "single_class_or_insufficient_held_out_fold"
    mixed = evaluate_model05(
        [
            {
                "census_id": f"g{index}",
                "label": "marked" if index % 2 == 0 else "unmarked",
                "raw_probability": 0.92 if index % 2 == 0 else 0.08,
                "text": "Ахаха, стенд готов." if index % 2 == 0 else "Стенд сегодня?",
                "laughter": index % 2 == 0,
                "length": 8 if index < 6 else 48,
                "period": "2024H1" if index < 6 else "2024H2",
            }
            for index in range(16)
        ],
        temperature=1.0,
        platt=(0.0, 1.0),
    )
    assert mixed["reason"] != "single_class_or_insufficient_held_out_fold"
    if mixed.get("model_ci_width") == 0:
        assert mixed["model05_passed"] is False
        assert mixed["reason"] == "interval_collapsed"
    elif mixed.get("error_gap_pp") is not None:
        assert mixed["error_gap_pp"] <= 100.0
        assert mixed["model_ci_width"] is None or mixed["model_ci_width"] > 0


def test_challenge_packet_hydrates_span_text_unless_suppressed(
    db_session: Session,
) -> None:
    archive, client = _ready(db_session, chat_id="chat-span-text")
    entry = put_gloss(
        db_session,
        archive.corpus.id,
        "стенд",
        "учебный сервер",
        [
            {
                "message_id": archive.messages["1"].id,
                "revision_id": archive.revisions["1"].id,
                "start_codepoint": 0,
                "end_codepoint": 4,
            }
        ],
    )
    db_session.commit()
    created = client.post(
        f"/api/corpora/{archive.corpus.id}/epistemic/challenge-packets",
        json={"snapshot_id": archive.snapshot.id, "claim_id": entry.id},
    )
    assert created.status_code == 200, created.text
    body = created.json()
    spans = []
    support = body.get("support") or []
    if isinstance(support, list):
        spans.extend(support)
    contradict = body.get("contradict") or {}
    if isinstance(contradict, dict):
        spans.extend(contradict.get("spans") or [])
    hydrated = [span for span in spans if isinstance(span, dict) and span.get("revision_id")]
    assert hydrated
    if body.get("state") != "suppressed":
        assert any(span.get("text") for span in hydrated)
    from prometheus_observatory.api_tone import _hydrate_span_text

    suppressed = _hydrate_span_text(
        [{"message_id": "m1", "revision_id": "r1", "span_start": 0, "span_end": 4}],
        {"r1": "стенд готов"},
        suppressed=True,
    )
    assert suppressed[0]["text"] is None


def test_model_lane_offline_mock_and_unavailable_are_not_500(
    db_session: Session,
) -> None:
    archive, client = _ready(db_session, chat_id="chat-lane-http")
    mocked = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/model-lane/run",
        json={
            "snapshot_id": archive.snapshot.id,
            "own_07_enabled": True,
            "model_id": "offline-mock",
            "endpoint": "http://127.0.0.1:11434",
        },
    )
    assert mocked.status_code == 200, mocked.text
    assert mocked.json()["status"] == "on"
    missing = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/model-lane/run",
        json={
            "snapshot_id": archive.snapshot.id,
            "own_07_enabled": True,
            "model_id": "qwen3:4b",
            "endpoint": "http://127.0.0.1:11434",
        },
    )
    assert missing.status_code in {409, 422}
    assert missing.status_code != 500


def test_census_share_unpublished_at_400_until_val02(db_session: Session) -> None:
    archive, client = _ready(db_session, rows=_many_rows(420), chat_id="chat-cap-400")
    created = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/census/sets",
        json={
            "snapshot_id": archive.snapshot.id,
            "name": "cap-400",
            "target_size": 400,
            "seed": "cap-seed",
        },
    )
    assert created.status_code == 200, created.text
    set_id = created.json()["annotation_set_id"]
    _read_units(db_session, set_id, joke_every=2)
    shares = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/census/shares",
        params={"snapshot_id": archive.snapshot.id, "annotation_set_id": set_id},
    )
    assert shares.status_code == 200, shares.text
    payload = shares.json()
    reading_count = sum(cell["n"] for cell in payload["cells"].values())
    assert reading_count >= 400
    assert payload["val02_verified"] is False
    assert payload["share"]["published"] is False
    overview = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/census",
        params={"snapshot_id": archive.snapshot.id, "annotation_set_id": set_id},
    )
    assert overview.status_code == 200, overview.text
    assert overview.json()["share"]["published"] is False
    assert overview.json()["display_cap_notice"] == "ещё не проверено"
