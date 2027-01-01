"""HTTP coverage for Chat-Tone and epistemic challenge-packet routes."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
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
    ExcludedPerson,
    ParticipantIdentity,
    new_id,
)
from prometheus_observatory.models_profiles import PersonProfileSettings, PortraitTrial
from prometheus_observatory.models_tone import SnapshotVoiceFact
from prometheus_observatory.tone import phrases as tone_phrases
from prometheus_observatory.tone.facts import build_tone_facts
from prometheus_observatory.tone.signs import put_gloss


def _client(session: Session) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: session
    return TestClient(app, raise_server_exceptions=False)


def _ready(session: Session):
    archive = build_tone_archive(session)
    client = _client(session)
    built = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/facts/build",
        json={"snapshot_id": archive.snapshot.id},
    )
    assert built.status_code == 200, built.text
    return archive, client


def test_facts_build_overview_and_compute_status(db_session: Session) -> None:
    archive, client = _ready(db_session)
    overview = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/overview",
        params={"snapshot_id": archive.snapshot.id},
    )
    assert overview.status_code == 200, overview.text
    body = overview.json()
    assert body["corpus_id"] == archive.corpus.id
    assert body["snapshot_id"] == archive.snapshot.id
    assert body["message_badges"] == []
    assert body["form01"]["allowed"] is False
    assert "cue_counts" in body
    status = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/compute/status",
        params={"snapshot_id": archive.snapshot.id},
    )
    assert status.status_code == 200, status.text
    assert status.json()["facts_ready"] is True
    assert status.json()["watermark"]["status"] in {"done", "partial", "bounded"}


def test_missing_snapshot_is_422_and_foreign_ids_are_404(db_session: Session) -> None:
    first, client = _ready(db_session)
    second = build_tone_archive(db_session, name="Другой", chat_id="chat-b")
    missing = client.get(f"/api/corpora/{first.corpus.id}/tone/overview")
    assert missing.status_code == 422
    foreign_corpus = client.get(
        "/api/corpora/missing-corpus/tone/overview",
        params={"snapshot_id": first.snapshot.id},
    )
    assert foreign_corpus.status_code == 404
    foreign_snapshot = client.get(
        f"/api/corpora/{first.corpus.id}/tone/overview",
        params={"snapshot_id": second.snapshot.id},
    )
    assert foreign_snapshot.status_code == 404
    foreign_person = client.get(
        f"/api/corpora/{first.corpus.id}/tone/signs/стенд",
        params={
            "snapshot_id": first.snapshot.id,
            "person": second.participants["Аня"].id,
        },
    )
    assert foreign_person.status_code == 404


def test_reads_without_facts_are_409(db_session: Session) -> None:
    archive = build_tone_archive(db_session)
    client = _client(db_session)
    overview = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/overview",
        params={"snapshot_id": archive.snapshot.id},
    )
    assert overview.status_code == 409
    play = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/play-cues",
        json={"snapshot_id": archive.snapshot.id, "message_ids": [archive.messages["2"].id]},
    )
    assert play.status_code == 409


def test_sort_person_is_refused(db_session: Session) -> None:
    archive, client = _ready(db_session)
    refused = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/overview",
        params={"snapshot_id": archive.snapshot.id, "sort": "person"},
    )
    assert refused.status_code == 422
    ranked = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/signs",
        params={"snapshot_id": archive.snapshot.id, "sort": "person"},
    )
    assert ranked.status_code == 422


def test_census_set_shares_and_carry(db_session: Session) -> None:
    register_codebooks(db_session)
    archive, client = _ready(db_session)
    created = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/census/sets",
        json={
            "snapshot_id": archive.snapshot.id,
            "name": "tone-census-http",
            "target_size": 4,
            "seed": "http-seed",
        },
    )
    assert created.status_code == 200, created.text
    set_id = created.json()["annotation_set_id"]
    shares = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/census/shares",
        params={"snapshot_id": archive.snapshot.id, "annotation_set_id": set_id},
    )
    assert shares.status_code == 200, shares.text
    assert shares.json()["share"]["classify_and_count_used"] is False
    listed = client.get(f"/api/corpora/{archive.corpus.id}/tone/census/sets")
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["corpus_id"] == archive.corpus.id
    assert body["snapshot_id"] is None
    assert body["latest_set_id"] == set_id
    assert body["items"][0]["id"] == set_id
    assert body["items"][0]["snapshot_id"] == archive.snapshot.id
    assert isinstance(body["items"][0]["reading_count"], int)
    assert body["items"][0]["created_at"]
    scoped = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/census/sets",
        params={"snapshot_id": archive.snapshot.id},
    )
    assert scoped.status_code == 200, scoped.text
    assert scoped.json()["snapshot_id"] == archive.snapshot.id
    assert scoped.json()["latest_set_id"] == set_id
    missing = client.get("/api/corpora/missing-corpus/tone/census/sets")
    assert missing.status_code == 404
    other = build_tone_archive(db_session, name="Новый", chat_id="chat-carry-http")
    foreign = client.get(
        f"/api/corpora/{other.corpus.id}/tone/census/sets",
        params={"snapshot_id": archive.snapshot.id},
    )
    assert foreign.status_code == 404


def _seed_census_judgments(session: Session, archive) -> int:
    register_codebooks(session)
    build_tone_facts(session, archive.corpus.id, archive.snapshot.id)
    session.commit()
    service = AnnotationWorkbenchService(session)
    created = service.create_set(
        corpus_id=archive.corpus.id,
        snapshot_id=archive.snapshot.id,
        name="carry-http-source",
        target_size=2,
        codebook_key="tone-ru",
        codebook_version="0.2.0",
        seed="carry-http-seed",
        required_tasks=["tone_key"],
        judgment_protocol="single_reader_census_v1",
    )
    units = list(
        session.scalars(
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
    session.commit()
    return len(units)


def test_census_carry_requires_cross_corpus_confirmation(db_session: Session) -> None:
    archive, client = _ready(db_session)
    _seed_census_judgments(db_session, archive)
    other = build_tone_archive(db_session, name="Новый", chat_id="chat-carry-http")
    refused = client.post(
        f"/api/corpora/{other.corpus.id}/tone/census/carry",
        json={"snapshot_id": other.snapshot.id, "old_corpus_id": archive.corpus.id},
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == "carry_confirmation_required"
    copied = list(
        db_session.scalars(select(AnnotationSet).where(AnnotationSet.corpus_id == other.corpus.id))
    )
    assert copied == []


def test_census_carry_rejects_disjoint_chat_ids(db_session: Session) -> None:
    archive, client = _ready(db_session)
    _seed_census_judgments(db_session, archive)
    other = build_tone_archive(db_session, name="Чужой чат", chat_id="chat-carry-mismatch")
    refused = client.post(
        f"/api/corpora/{other.corpus.id}/tone/census/carry",
        json={
            "snapshot_id": other.snapshot.id,
            "old_corpus_id": archive.corpus.id,
            "confirm_cross_corpus": True,
        },
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == "archive_mismatch"
    copied = list(
        db_session.scalars(select(AnnotationSet).where(AnnotationSet.corpus_id == other.corpus.id))
    )
    assert copied == []


def test_census_carry_uses_old_annotation_set_snapshots_not_later_empty(
    db_session: Session,
) -> None:
    archive, client = _ready(db_session)
    unit_count = _seed_census_judgments(db_session, archive)
    later_empty = CorpusSnapshot(
        corpus_id=archive.corpus.id,
        source_hash="c" * 64,
        manifest_hash="d" * 64,
        message_count=0,
        label="later-empty",
        created_at=datetime.now(UTC) + timedelta(days=1),
    )
    db_session.add(later_empty)
    db_session.commit()
    latest = db_session.scalar(
        select(CorpusSnapshot)
        .where(CorpusSnapshot.corpus_id == archive.corpus.id)
        .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
    )
    assert latest is not None
    assert latest.id == later_empty.id
    reimport = build_tone_archive(
        db_session, name="Реимпорт после пустого снимка", chat_id=archive.conversation.external_id
    )
    carried = client.post(
        f"/api/corpora/{reimport.corpus.id}/tone/census/carry",
        json={
            "snapshot_id": reimport.snapshot.id,
            "old_corpus_id": archive.corpus.id,
            "confirm_cross_corpus": True,
        },
    )
    assert carried.status_code == 200, carried.text
    body = carried.json()
    assert body["carried_count"] == unit_count
    assert body["gap_count"] == 0


def test_census_carry_rejects_coerced_cross_corpus_confirmation(
    db_session: Session,
) -> None:
    archive, client = _ready(db_session)
    _seed_census_judgments(db_session, archive)
    other = build_tone_archive(db_session, name="Новый", chat_id=archive.conversation.external_id)
    for coerced in ("true", 1):
        refused = client.post(
            f"/api/corpora/{other.corpus.id}/tone/census/carry",
            json={
                "snapshot_id": other.snapshot.id,
                "old_corpus_id": archive.corpus.id,
                "confirm_cross_corpus": coerced,
            },
        )
        assert refused.status_code == 422, refused.text
        copied = list(
            db_session.scalars(
                select(AnnotationSet).where(AnnotationSet.corpus_id == other.corpus.id)
            )
        )
        assert copied == []


def test_census_carry_reimport_copies_matching_hash_and_gaps_changed_text(
    db_session: Session,
) -> None:
    archive, client = _ready(db_session)
    unit_count = _seed_census_judgments(db_session, archive)
    reimport = build_tone_archive(
        db_session, name="Реимпорт", chat_id=archive.conversation.external_id
    )
    carried = client.post(
        f"/api/corpora/{reimport.corpus.id}/tone/census/carry",
        json={
            "snapshot_id": reimport.snapshot.id,
            "old_corpus_id": archive.corpus.id,
            "confirm_cross_corpus": True,
        },
    )
    assert carried.status_code == 200, carried.text
    body = carried.json()
    assert body["carried_count"] == unit_count
    assert body["gap_count"] == 0
    changed = build_tone_archive(
        db_session,
        name="Изменённый текст",
        chat_id=archive.conversation.external_id,
        rows=[{"sender": "Аня", "text": "Другой текст.", "external_id": "1"}],
    )
    gapped = client.post(
        f"/api/corpora/{changed.corpus.id}/tone/census/carry",
        json={
            "snapshot_id": changed.snapshot.id,
            "old_corpus_id": archive.corpus.id,
            "confirm_cross_corpus": True,
        },
    )
    assert gapped.status_code == 200, gapped.text
    gap_body = gapped.json()
    assert gap_body["gap_count"] >= 1
    assert gap_body["gap_message_ids"]
    assert gap_body["carried_count"] == 0


def test_dictionary_and_reaction_gloss_append_only(db_session: Session) -> None:
    archive, client = _ready(db_session)
    span = {
        "message_id": archive.messages["1"].id,
        "revision_id": archive.revisions["1"].id,
        "start_codepoint": 8,
        "end_codepoint": 13,
    }
    first = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/dictionary",
        json={
            "snapshot_id": archive.snapshot.id,
            "sign_key": "стенд",
            "gloss": "учебный сервер",
            "evidence": [span],
        },
    )
    assert first.status_code == 200, first.text
    second = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/dictionary",
        json={
            "snapshot_id": archive.snapshot.id,
            "sign_key": "стенд",
            "gloss": "всё ещё учебный сервер",
            "evidence": [span],
        },
    )
    assert second.status_code == 200, second.text
    assert second.json()["supersedes_id"] == first.json()["id"]
    listed = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/dictionary",
        params={"snapshot_id": archive.snapshot.id, "sign_key": "стенд"},
    )
    assert listed.status_code == 200
    statuses = {item["status"] for item in listed.json()["items"]}
    assert "superseded" in statuses
    assert "active" in statuses
    gloss = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/reaction-glosses",
        json={
            "snapshot_id": archive.snapshot.id,
            "sign_key": "👍",
            "gloss": "согласие в этом чате",
            "evidence": [span],
        },
    )
    assert gloss.status_code == 200, gloss.text
    again = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/reaction-glosses",
        json={
            "snapshot_id": archive.snapshot.id,
            "sign_key": "👍",
            "gloss": "короткое согласие",
            "evidence": [span],
        },
    )
    assert again.status_code == 200, again.text
    assert again.json()["supersedes_id"] == gloss.json()["id"]
    bad = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/reaction-glosses",
        json={
            "snapshot_id": archive.snapshot.id,
            "sign_key": "👍",
            "gloss": "плохой диапазон",
            "evidence": [{**span, "start_codepoint": 9, "end_codepoint": 9}],
        },
    )
    assert bad.status_code == 422


def test_community_reads_and_seam_routes(db_session: Session) -> None:
    archive, client = _ready(db_session)
    params = {"snapshot_id": archive.snapshot.id}
    for path in (
        "signs",
        "phrases",
        "arcs",
        "follow-ups",
        "lsm",
        "reactions",
        "voices",
        "frames",
        "chills",
        "shapes",
        "shifts",
        "stickers",
        "cascades",
        "stance",
    ):
        response = client.get(f"/api/corpora/{archive.corpus.id}/tone/{path}", params=params)
        assert response.status_code == 200, f"{path}: {response.text}"
        assert response.json()["message_badges"] == []
    sign = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/signs/стенд",
        params={**params, "person": archive.participants["Аня"].id},
    )
    assert sign.status_code == 200, sign.text
    reaction = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/reactions/👍",
        params={**params, "person": archive.participants["Аня"].id},
    )
    assert reaction.status_code == 200, reaction.text
    play = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/play-cues",
        json={
            "snapshot_id": archive.snapshot.id,
            "message_ids": [archive.messages["2"].id, archive.messages["6"].id],
        },
    )
    assert play.status_code == 200, play.text
    cues = play.json()["cues"]
    assert cues[archive.messages["2"].id]["laugh"] is True
    start = datetime(2024, 3, 1, tzinfo=UTC)
    change = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/change",
        params={
            "snapshot_id": archive.snapshot.id,
            "cue_name": "laugh",
            "before_start": start.isoformat(),
            "before_end": (start + timedelta(days=1)).isoformat(),
            "after_start": (start + timedelta(days=1)).isoformat(),
            "after_end": (start + timedelta(days=2)).isoformat(),
        },
    )
    assert change.status_code == 200, change.text
    stance = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/stance",
        params={
            **params,
            "src": archive.participants["Аня"].id,
            "dst": archive.participants["Борис"].id,
        },
    )
    assert stance.status_code == 200, stance.text


def test_model_lane_default_off_and_non_loopback(db_session: Session) -> None:
    archive, client = _ready(db_session)
    off = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/model-lane/run",
        json={"snapshot_id": archive.snapshot.id},
    )
    assert off.status_code == 409
    remote = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/model-lane/run",
        json={
            "snapshot_id": archive.snapshot.id,
            "own_07_enabled": True,
            "endpoint": "http://example.invalid:11434",
        },
    )
    assert remote.status_code == 422


def test_challenge_packet_reviews_and_cognitive_forcing(db_session: Session) -> None:
    archive, client = _ready(db_session)
    entry = put_gloss(
        db_session,
        archive.corpus.id,
        "стенд",
        "учебный сервер",
        [
            {
                "message_id": archive.messages["1"].id,
                "revision_id": archive.revisions["1"].id,
                "start_codepoint": 8,
                "end_codepoint": 13,
            }
        ],
    )
    db_session.commit()
    created = client.post(
        f"/api/corpora/{archive.corpus.id}/epistemic/challenge-packets",
        json={"snapshot_id": archive.snapshot.id, "claim_id": entry.id},
    )
    assert created.status_code == 200, created.text
    packet_id = created.json()["packet_id"]
    fetched = client.get(
        f"/api/corpora/{archive.corpus.id}/epistemic/challenge-packets/{entry.id}",
        params={"snapshot_id": archive.snapshot.id},
    )
    assert fetched.status_code == 200, fetched.text
    blocked = client.post(
        f"/api/corpora/{archive.corpus.id}/epistemic/challenge-packets/{packet_id}/reviews",
        json={
            "snapshot_id": archive.snapshot.id,
            "action": "accept",
            "contradictions_viewed": False,
            "competing_considered": False,
        },
    )
    assert blocked.status_code == 422
    kept = client.post(
        f"/api/corpora/{archive.corpus.id}/epistemic/challenge-packets/{packet_id}/reviews",
        json={
            "snapshot_id": archive.snapshot.id,
            "action": "reject",
            "rationale": "нужно больше чтений",
        },
    )
    assert kept.status_code == 200, kept.text
    history = client.get(
        f"/api/corpora/{archive.corpus.id}/epistemic/challenge-packets/{packet_id}/reviews",
        params={"snapshot_id": archive.snapshot.id},
    )
    assert history.status_code == 200, history.text
    assert history.json()["items"]
    missing = client.get(
        f"/api/corpora/{archive.corpus.id}/epistemic/challenge-packets/missing-claim",
        params={"snapshot_id": archive.snapshot.id},
    )
    assert missing.status_code == 404


def test_reaction_gloss_list_round_trip(db_session: Session) -> None:
    archive, client = _ready(db_session)
    span = {
        "message_id": archive.messages["1"].id,
        "revision_id": archive.revisions["1"].id,
        "start_codepoint": 8,
        "end_codepoint": 13,
    }
    written = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/reaction-glosses",
        json={
            "snapshot_id": archive.snapshot.id,
            "sign_key": "🔥",
            "gloss": "сильная реакция",
            "evidence": [span],
        },
    )
    assert written.status_code == 200, written.text
    listed = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/reaction-glosses",
        params={"snapshot_id": archive.snapshot.id, "sign_key": "🔥"},
    )
    assert listed.status_code == 200, listed.text
    assert listed.json()["items"]
    assert listed.json()["items"][0]["status"] == "active"


def test_dictionary_foreign_participant_is_404(db_session: Session) -> None:
    first, client = _ready(db_session)
    second = build_tone_archive(db_session, name="Чужой", chat_id="chat-foreign-person")
    refused = client.post(
        f"/api/corpora/{first.corpus.id}/tone/dictionary",
        json={
            "snapshot_id": first.snapshot.id,
            "sign_key": "стенд",
            "gloss": "чужой участник",
            "participant_id": second.participants["Аня"].id,
            "evidence": [],
        },
    )
    assert refused.status_code == 404


def test_malformed_inputs_never_500(db_session: Session) -> None:
    archive, client = _ready(db_session)
    cases = [
        client.get(
            f"/api/corpora/{archive.corpus.id}/tone/change",
            params={"snapshot_id": archive.snapshot.id, "cue_name": "laugh"},
        ),
        client.post(
            f"/api/corpora/{archive.corpus.id}/tone/play-cues",
            json={"snapshot_id": archive.snapshot.id, "message_ids": []},
        ),
        client.post(
            f"/api/corpora/{archive.corpus.id}/tone/dictionary",
            json={"snapshot_id": archive.snapshot.id, "sign_key": "", "gloss": "x"},
        ),
        client.post(
            f"/api/corpora/{archive.corpus.id}/tone/facts/build",
            json={"snapshot_id": ""},
        ),
        client.get(
            f"/api/corpora/{archive.corpus.id}/tone/stance",
            params={"snapshot_id": archive.snapshot.id, "src": archive.participants["Аня"].id},
        ),
    ]
    for response in cases:
        assert response.status_code != 500, response.text
        assert response.status_code in {404, 409, 422}
        detail = str(response.json())
        assert "Привет" not in detail
        assert "Ахаха" not in detail


def _span(archive, *, end: int = 13) -> dict:
    return {
        "message_id": archive.messages["1"].id,
        "revision_id": archive.revisions["1"].id,
        "start_codepoint": 8,
        "end_codepoint": end,
    }


def test_dictionary_and_gloss_reject_foreign_evidence(db_session: Session) -> None:
    first, client = _ready(db_session)
    second = build_tone_archive(db_session, name="Чужой корпус", chat_id="chat-foreign-span")
    foreign = {
        "message_id": second.messages["1"].id,
        "revision_id": second.revisions["1"].id,
        "start_codepoint": 8,
        "end_codepoint": 13,
    }
    dictionary = client.post(
        f"/api/corpora/{first.corpus.id}/tone/dictionary",
        json={
            "snapshot_id": first.snapshot.id,
            "sign_key": "стенд",
            "gloss": "чужое доказательство",
            "evidence": [foreign],
        },
    )
    assert dictionary.status_code == 404, dictionary.text
    gloss = client.post(
        f"/api/corpora/{first.corpus.id}/tone/reaction-glosses",
        json={
            "snapshot_id": first.snapshot.id,
            "sign_key": "👍",
            "gloss": "чужое доказательство",
            "evidence": [foreign],
        },
    )
    assert gloss.status_code == 404, gloss.text


def test_dictionary_and_gloss_reject_out_of_bounds_span(db_session: Session) -> None:
    archive, client = _ready(db_session)
    assert len(archive.revisions["1"].text) == 28
    span = _span(archive, end=9999)
    dictionary = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/dictionary",
        json={
            "snapshot_id": archive.snapshot.id,
            "sign_key": "стенд",
            "gloss": "слишком длинный спан",
            "evidence": [span],
        },
    )
    assert dictionary.status_code == 422, dictionary.text
    gloss = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/reaction-glosses",
        json={
            "snapshot_id": archive.snapshot.id,
            "sign_key": "👍",
            "gloss": "слишком длинный спан",
            "evidence": [span],
        },
    )
    assert gloss.status_code == 422, gloss.text


def test_change_person_stratum_hides_participant_rates(db_session: Session) -> None:
    start = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    archive = build_tone_archive(
        db_session,
        chat_id="chat-change-prof05",
        rows=[
            {"sender": "Аня", "text": "Ахаха, стенд живой.", "sent_at": start},
            {
                "sender": "Борис",
                "text": "Кек, опять стенд.",
                "sent_at": start + timedelta(minutes=1),
            },
            {
                "sender": "Аня",
                "text": "Ахаха, стенд снова.",
                "sent_at": start + timedelta(days=1),
            },
            {
                "sender": "Борис",
                "text": "Кек, стенд после.",
                "sent_at": start + timedelta(days=1, minutes=1),
            },
        ],
    )
    client = _client(db_session)
    built = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/facts/build",
        json={"snapshot_id": archive.snapshot.id},
    )
    assert built.status_code == 200, built.text
    change = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/change",
        params={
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
    body = change.json()
    dumped = change.text
    for participant in archive.participants.values():
        assert participant.id not in dumped
    assert "common_strata" not in body
    assert "kitagawa" not in body
    assert "comparison" not in body
    for key in (
        "within_stratum",
        "compositional",
        "total_diff",
        "common_support_share",
        "manski_bounds",
        "strata_count",
    ):
        assert key in body
    assert body["strata_count"] >= 1


def test_profile_off_hides_personal_glosses(db_session: Session) -> None:
    archive, client = _ready(db_session)
    person_id = archive.participants["Аня"].id
    span = _span(archive)
    community = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/dictionary",
        json={
            "snapshot_id": archive.snapshot.id,
            "sign_key": "стенд",
            "gloss": "общий учебный сервер",
            "evidence": [span],
        },
    )
    assert community.status_code == 200, community.text
    personal = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/dictionary",
        json={
            "snapshot_id": archive.snapshot.id,
            "sign_key": "стенд",
            "gloss": "личный смысл Ани",
            "participant_id": person_id,
            "evidence": [span],
        },
    )
    assert personal.status_code == 200, personal.text
    db_session.add(
        PersonProfileSettings(
            id=new_id(),
            corpus_id=archive.corpus.id,
            participant_id=person_id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=datetime.now(UTC),
        )
    )
    db_session.commit()
    listed = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/dictionary",
        params={"snapshot_id": archive.snapshot.id, "sign_key": "стенд"},
    )
    assert listed.status_code == 200, listed.text
    glosses = [item["gloss"] for item in listed.json()["items"]]
    assert "общий учебный сервер" in glosses
    assert "личный смысл Ани" not in glosses
    card = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/signs/стенд",
        params={"snapshot_id": archive.snapshot.id},
    )
    assert card.status_code == 200, card.text
    card_glosses = [item["gloss"] for item in card.json()["card"]["glosses"]]
    assert "общий учебный сервер" in card_glosses
    assert "личный смысл Ани" not in card_glosses


def test_sign_person_profile_off_returns_200(db_session: Session) -> None:
    archive, client = _ready(db_session)
    person_id = archive.participants["Аня"].id
    db_session.add(
        PersonProfileSettings(
            id=new_id(),
            corpus_id=archive.corpus.id,
            participant_id=person_id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=datetime.now(UTC),
        )
    )
    db_session.commit()
    card = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/signs/стенд",
        params={"snapshot_id": archive.snapshot.id, "person": person_id},
    )
    assert card.status_code == 200, card.text
    person = card.json()["person"]
    assert person["reason"] == "profile_off"
    assert person["items"] == []
    reactions = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/reactions/👍",
        params={"snapshot_id": archive.snapshot.id, "person": person_id},
    )
    assert reactions.status_code == 200, reactions.text
    assert reactions.json()["person"]["reason"] == "profile_off"


def test_irony_pairs_require_snapshot_and_isolate(db_session: Session) -> None:
    first, client = _ready(db_session)
    second = build_tone_archive(db_session, name="Другой ирония", chat_id="chat-irony-b")
    missing = client.get(f"/api/corpora/{first.corpus.id}/tone/irony-pairs")
    assert missing.status_code == 422
    foreign = client.get(
        f"/api/corpora/{first.corpus.id}/tone/irony-pairs",
        params={"snapshot_id": second.snapshot.id},
    )
    assert foreign.status_code == 404
    ok = client.get(
        f"/api/corpora/{first.corpus.id}/tone/irony-pairs",
        params={"snapshot_id": first.snapshot.id},
    )
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["message_badges"] == []
    assert body["form"] == "FORM-23"
    assert "candidate_count" in body
    person_id = first.participants["Аня"].id
    db_session.add(
        PersonProfileSettings(
            id=new_id(),
            corpus_id=first.corpus.id,
            participant_id=person_id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=datetime.now(UTC),
        )
    )
    db_session.commit()
    hidden = client.get(
        f"/api/corpora/{first.corpus.id}/tone/irony-pairs",
        params={"snapshot_id": first.snapshot.id},
    )
    assert hidden.status_code == 200, hidden.text
    assert hidden.json()["message_badges"] == []
    dumped = hidden.text
    assert person_id not in dumped


def test_plan_alias_routes_delegate(db_session: Session) -> None:
    register_codebooks(db_session)
    archive = build_tone_archive(db_session, chat_id="chat-plan-alias")
    client = _client(db_session)
    built = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/build",
        json={"snapshot_id": archive.snapshot.id},
    )
    assert built.status_code == 200, built.text
    start = datetime(2024, 3, 1, tzinfo=UTC)
    change = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/change",
        json={
            "snapshot_id": archive.snapshot.id,
            "cue_name": "laugh",
            "before_start": start.isoformat(),
            "before_end": (start + timedelta(days=1)).isoformat(),
            "after_start": (start + timedelta(days=1)).isoformat(),
            "after_end": (start + timedelta(days=2)).isoformat(),
        },
    )
    assert change.status_code == 200, change.text
    created = client.post(
        f"/api/corpora/{archive.corpus.id}/tone/census",
        json={
            "snapshot_id": archive.snapshot.id,
            "name": "tone-census-alias",
            "target_size": 4,
            "seed": "alias-seed",
        },
    )
    assert created.status_code == 200, created.text
    set_id = created.json()["annotation_set_id"]
    shares = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/census/{set_id}",
        params={"snapshot_id": archive.snapshot.id},
    )
    assert shares.status_code == 200, shares.text
    entry = put_gloss(
        db_session,
        archive.corpus.id,
        "стенд",
        "учебный сервер",
        [_span(archive)],
    )
    db_session.commit()
    packet = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/challenge/{entry.id}",
        params={"snapshot_id": archive.snapshot.id},
    )
    assert packet.status_code == 200, packet.text
    assert packet.json()["claim_id"] == entry.id


def test_play_cues_unknown_or_foreign_message_is_404(db_session: Session) -> None:
    first, client = _ready(db_session)
    second = build_tone_archive(db_session, name="Чужие cues", chat_id="chat-cues-b")
    unknown = client.post(
        f"/api/corpora/{first.corpus.id}/tone/play-cues",
        json={"snapshot_id": first.snapshot.id, "message_ids": ["missing-message-id"]},
    )
    assert unknown.status_code == 404, unknown.text
    foreign = client.post(
        f"/api/corpora/{first.corpus.id}/tone/play-cues",
        json={
            "snapshot_id": first.snapshot.id,
            "message_ids": [second.messages["2"].id],
        },
    )
    assert foreign.status_code == 404, foreign.text
    mixed = client.post(
        f"/api/corpora/{first.corpus.id}/tone/play-cues",
        json={
            "snapshot_id": first.snapshot.id,
            "message_ids": [first.messages["2"].id, second.messages["2"].id],
        },
    )
    assert mixed.status_code == 404, mixed.text


def test_hidden_stance_and_warm_derived_gets_are_read_only(db_session: Session) -> None:
    archive, client = _ready(db_session)
    params = {"snapshot_id": archive.snapshot.id}
    first = client.get(f"/api/corpora/{archive.corpus.id}/tone/voices", params=params)
    assert first.status_code == 200, first.text
    count_after = db_session.scalar(
        select(func.count()).select_from(SnapshotVoiceFact).where(
            SnapshotVoiceFact.corpus_id == archive.corpus.id,
            SnapshotVoiceFact.snapshot_id == archive.snapshot.id,
        )
    )
    second = client.get(f"/api/corpora/{archive.corpus.id}/tone/voices", params=params)
    assert second.status_code == 200, second.text
    count_warm = db_session.scalar(
        select(func.count()).select_from(SnapshotVoiceFact).where(
            SnapshotVoiceFact.corpus_id == archive.corpus.id,
            SnapshotVoiceFact.snapshot_id == archive.snapshot.id,
        )
    )
    assert int(count_after or 0) == int(count_warm or 0)
    for path in ("irony-pairs", "chills", "cascades"):
        cold = client.get(f"/api/corpora/{archive.corpus.id}/tone/{path}", params=params)
        warm = client.get(f"/api/corpora/{archive.corpus.id}/tone/{path}", params=params)
        assert cold.status_code == 200, cold.text
        assert warm.status_code == 200, warm.text
        assert cold.json()["form"] == warm.json()["form"]
    src = archive.participants["Аня"]
    dst = archive.participants["Борис"]
    db_session.add(
        PersonProfileSettings(
            corpus_id=archive.corpus.id,
            participant_id=src.id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=datetime.now(UTC),
        )
    )
    db_session.commit()
    hidden = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/stance",
        params={**params, "src": src.id, "dst": dst.id},
    )
    assert hidden.status_code == 200, hidden.text
    assert hidden.json()["state"] == "suppressed"
    assert hidden.json()["reason"] == "profile_off"
    reserved_src = archive.participants["Вера"]
    db_session.add(
        PortraitTrial(
            id=new_id(),
            corpus_id=archive.corpus.id,
            run_id=new_id(),
            snapshot_id=archive.snapshot.id,
            participant_id=reserved_src.id,
            state="reserved",
            with_topics=False,
        )
    )
    db_session.commit()
    reserved = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/stance",
        params={
            **params,
            "src": reserved_src.id,
            "dst": dst.id,
        },
    )
    assert reserved.status_code == 200, reserved.text
    assert reserved.json()["state"] == "suppressed"
    assert reserved.json()["reason"] == "reserved"
    db_session.add(
        ParticipantIdentity(
            participant_id=dst.id,
            corpus_id=archive.corpus.id,
            platform="telegram",
            source_namespace="invented",
            external_id="user9002",
            display_name=dst.display_name,
        )
    )
    db_session.add(
        ExcludedPerson(id=new_id(), external_id="user9002", checked_corpus_ids=[])
    )
    db_session.commit()
    excluded = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/stance",
        params={
            **params,
            "src": archive.participants["Вера"].id,
            "dst": dst.id,
        },
    )
    assert excluded.status_code == 200, excluded.text
    assert excluded.json()["state"] == "suppressed"


def test_tone_phrases_scans_snapshot_rows_once(
    db_session: Session, monkeypatch
) -> None:
    archive, client = _ready(db_session)
    calls = {"n": 0}
    real_rows = tone_phrases._rows

    def _counted(session, corpus_id, snapshot_id):
        calls["n"] += 1
        return real_rows(session, corpus_id, snapshot_id)

    monkeypatch.setattr(tone_phrases, "_rows", _counted)
    monkeypatch.setattr("prometheus_observatory.api_tone._rows", _counted)
    response = client.get(
        f"/api/corpora/{archive.corpus.id}/tone/phrases",
        params={"snapshot_id": archive.snapshot.id},
    )
    assert response.status_code == 200, response.text
    assert calls["n"] == 1
    payload = response.json()
    assert "catchphrases" in payload
    assert "rituals" in payload
    assert "stories" in payload
    assert "lexical_lifecycle" in payload
