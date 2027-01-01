"""Wave 4A W4-B3: CPIE facts, schema extract, V-BAR-1, lab evidence, pin-finding."""

from __future__ import annotations

import io
import json
import struct
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.api import router as live_router
from prometheus_observatory.api_lab import router as lab_router
from prometheus_observatory.api_profiles import router as profiles_router
from prometheus_observatory.database import get_session
from prometheus_observatory.epistemic.packets import build_challenge_packet
from prometheus_observatory.experimental_lab.gate import CONSENT_TEXT_VERSION
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.investigations import InvestigationService
from prometheus_observatory.models import (
    ChatDictionaryEntry,
    ClaimChallengePacket,
    Corpus,
    LabClinicalWindow,
    Message,
    MessageRevision,
    Participant,
    PersonFinding,
    PersonProfileSettings,
    PortraitTrial,
    ProfileFactRun,
    ProfileMentionResolution,
    ProfilePeerFactClaim,
    ProfileSelfFactClaim,
    SavedInvestigation,
    SnapshotMessageRevision,
    SnapshotToneFact,
    SnapshotTurnEmbedding,
    new_id,
    now_utc,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.person_profiles.fact_extract import run_fact_extraction
from prometheus_observatory.person_profiles.portrait_templates_ru import (
    finding_barnum_score,
    synthesize_narrative_portrait,
    synthesize_template_portrait,
)
from prometheus_observatory.person_profiles.schema_extract import (
    SchemaExtractError,
    assert_loopback_url,
    run_schema_extract,
)
from prometheus_observatory.person_profiles.visibility import update_visibility_policy
from prometheus_observatory.tone.facts import build_tone_facts

BASE = datetime(2024, 5, 1, 12, 0, tzinfo=UTC)


def _client(session: Session) -> TestClient:
    app = FastAPI()
    app.include_router(live_router)
    app.include_router(profiles_router)
    app.include_router(lab_router)
    app.dependency_overrides[get_session] = lambda: session
    return TestClient(app, raise_server_exceptions=False)


def _msg(
    msg_id: int,
    when: datetime,
    name: str | None,
    uid: str | None,
    text: str,
    **extra: object,
) -> dict:
    row: dict = {
        "id": msg_id,
        "type": "message",
        "date": when.isoformat(),
        "from": name,
        "from_id": uid,
        "text": text,
    }
    row.update(extra)
    return row


def _import_json(
    session: Session, tmp_path: Path, corpus: Corpus, messages: list[dict]
) -> str:
    store = ContentAddressedStore(tmp_path / f"store_{corpus.id}")
    payload = {"id": f"w4b3-{corpus.id[:8]}", "name": "Клуб W4-B3", "messages": messages}
    obj = store.put_stream(io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8")))
    result = ImportService(session).import_object(
        corpus, obj, "export.json", "application/json", "telegram"
    )
    session.commit()
    return result.snapshot_id


def _people(session: Session, corpus_id: str) -> dict[str, Participant]:
    return {
        row.display_name: row
        for row in session.scalars(select(Participant).where(Participant.corpus_id == corpus_id))
    }


def _lookup(session: Session, snapshot_id: str) -> dict[int, tuple[str, str, str]]:
    mapped = session.execute(
        select(
            Message.external_id,
            Message.id,
            SnapshotMessageRevision.revision_id,
            MessageRevision.text,
        )
        .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
        .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
        .where(SnapshotMessageRevision.snapshot_id == snapshot_id)
    ).all()
    return {int(ext): (mid, rid, text) for ext, mid, rid, text in mapped}


def _archive() -> list[dict]:
    rows: list[dict] = []
    people = (("Алексей", "u-alex"), ("Анна", "u-anna"), ("Борис", "u-boris"))
    texts = (
        "Я живу в Казани и сегодня проверяю сборку.",
        "Анна живёт в Казани и работает вечером.",
        "Борис играет на гитаре после работы.",
        "Я работаю программистом и смотрю чертежи.",
        "Сегодня обычный день без редких слов.",
        "Квазар виден только в этой реплике.",
    )
    msg_id = 1
    for day in range(6):
        for index, (name, uid) in enumerate(people):
            when = BASE + timedelta(days=day, minutes=index * 5)
            extra: dict[str, object] = {}
            if msg_id > 1:
                extra["reply_to_message_id"] = msg_id - 1
            rows.append(
                _msg(msg_id, when, name, uid, texts[(msg_id - 1) % len(texts)], **extra)
            )
            msg_id += 1
    return rows


def _prepare(session: Session, tmp_path: Path) -> tuple[Corpus, str, dict[str, Participant]]:
    corpus = Corpus(name="W4-B3", language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(session, tmp_path, corpus, _archive())
    return corpus, snapshot_id, _people(session, corpus.id)


def test_track_b_alias_fallback_without_cpie(db_session: Session, tmp_path: Path) -> None:
    corpus, snapshot_id, _people_map = _prepare(db_session, tmp_path)
    result = run_fact_extraction(db_session, corpus.id, snapshot_id)
    db_session.commit()
    assert result["summary"]["track_b_resolution"] == "alias_fallback"
    peers = list(
        db_session.scalars(
            select(ProfilePeerFactClaim).where(
                ProfilePeerFactClaim.corpus_id == corpus.id,
                ProfilePeerFactClaim.snapshot_id == snapshot_id,
            )
        )
    )
    assert peers
    assert all(row.resolution_method == "alias_fallback" for row in peers)


def test_track_b_uses_cpie_resolved_member(db_session: Session, tmp_path: Path) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    lookup = _lookup(db_session, snapshot_id)
    message_id, revision_id, text = lookup[2]
    db_session.add(
        ProfileMentionResolution(
            id=new_id(),
            corpus_id=corpus.id,
            snapshot_id=snapshot_id,
            run_id=new_id(),
            message_id=message_id,
            revision_id=revision_id,
            span_start=0,
            span_end=min(4, len(text)),
            surface_nfc="Анна",
            mention_kind="name",
            speaker_id=people["Анна"].id,
            decision="resolved_member",
            target_participant_id=people["Алексей"].id,
            nil_cluster_id=None,
            posterior_json={people["Алексей"].id: 0.93},
            entropy=0.1,
            method="exact_alias",
            is_reply_to_target=False,
            hard_filter_trace=None,
            created_at=now_utc(),
        )
    )
    db_session.commit()
    result = run_fact_extraction(db_session, corpus.id, snapshot_id)
    db_session.commit()
    assert result["summary"]["track_b_resolution"] == "cpie"
    peers = list(
        db_session.scalars(
            select(ProfilePeerFactClaim).where(
                ProfilePeerFactClaim.message_id == message_id,
                ProfilePeerFactClaim.snapshot_id == snapshot_id,
            )
        )
    )
    assert peers
    assert all(row.target_id == people["Алексей"].id for row in peers)
    assert all(row.resolution_method == "exact_alias" for row in peers)

    client = _client(db_session)
    facts = client.get(
        f"/api/corpora/{corpus.id}/participants/{people['Алексей'].id}/facts",
        params={"snapshot_id": snapshot_id},
    )
    assert facts.status_code == 200, facts.text
    items = facts.json()["track_b"]["items"]
    assert items
    assert all(item.get("resolution_method") == "exact_alias" for item in items)


def test_schema_extract_default_off_and_queued_candidates(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    extracted = run_fact_extraction(db_session, corpus.id, snapshot_id)
    skipped = run_schema_extract(
        db_session, corpus.id, snapshot_id, run_id=extracted["run_id"]
    )
    assert skipped["ran"] is False
    assert skipped["reason"] == "default_off"

    update_visibility_policy(db_session, corpus.id, local_schema_extract=True)
    db_session.commit()
    unconfigured = run_schema_extract(
        db_session, corpus.id, snapshot_id, run_id=extracted["run_id"]
    )
    assert unconfigured["ran"] is False
    assert unconfigured["reason"] == "loopback_unconfigured"

    try:
        assert_loopback_url("http://example.invalid/v1")
        raise AssertionError("non-loopback URL must fail closed")
    except SchemaExtractError:
        pass

    lookup = _lookup(db_session, snapshot_id)
    message_id, revision_id, text = lookup[1]

    class _Adapter:
        base_url = "http://127.0.0.1:9"

        def propose_schema_facts(self, payload: dict) -> dict:
            del payload
            return {
                "candidates": [
                    {
                        "message_id": message_id,
                        "revision_id": revision_id,
                        "span_start": 0,
                        "span_end": min(8, len(text)),
                        "domain": "identity",
                        "slot": "schema",
                        "thing_norm": "казань",
                        "provenance": "self_disclosed",
                    },
                    {
                        "message_id": message_id,
                        "revision_id": revision_id,
                        "span_start": 0,
                        "span_end": min(6, len(text)),
                        "domain": "health",
                        "slot": "schema",
                        "thing_norm": "очередь",
                        "provenance": "self_disclosed",
                    },
                    {
                        "message_id": message_id,
                        "revision_id": revision_id,
                        "span_start": 0,
                        "span_end": 0,
                        "domain": "identity",
                        "slot": "bad",
                        "thing_norm": "пусто",
                        "provenance": "self_disclosed",
                    },
                ]
            }

    ran = run_schema_extract(
        db_session,
        corpus.id,
        snapshot_id,
        adapter=_Adapter(),
        run_id=extracted["run_id"],
    )
    db_session.commit()
    assert ran["ran"] is True
    assert ran["queued"] >= 2
    assert ran["rejected"] >= 1
    queued = list(
        db_session.scalars(
            select(ProfileSelfFactClaim).where(
                ProfileSelfFactClaim.run_id == extracted["run_id"],
                ProfileSelfFactClaim.rule == "schema_extract",
            )
        )
    )
    assert queued
    assert all(row.state == "queued" for row in queued)
    assert people["Алексей"].id

    client = _client(db_session)
    started = client.post(
        f"/api/corpora/{corpus.id}/profile-fact-runs",
        json={"snapshot_id": snapshot_id},
    )
    assert started.status_code == 201, started.text
    assert started.json()["schema_extract"]["ran"] is False
    assert started.json()["schema_extract"]["reason"] == "loopback_unconfigured"


def test_v_bar_1_suppresses_generic_portrait_findings(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    lookup = _lookup(db_session, snapshot_id)
    message_id, revision_id, text = lookup[1]
    findings: list[dict] = []
    for name in ("Алексей", "Анна", "Борис"):
        row = PersonFinding(
            id=new_id(),
            corpus_id=corpus.id,
            run_id=new_id(),
            snapshot_id=snapshot_id,
            participant_id=people[name].id,
            kind="habit",
            subject_key="обычный",
            payload={"value": 1.0, "reliability": 1.0, "family_id": "обычный"},
            state="shown",
            evidence=[
                {
                    "message_id": message_id,
                    "revision_id": revision_id,
                    "span_start": 0,
                    "span_end": min(8, len(text)),
                }
            ],
            counter=[],
        )
        db_session.add(row)
        findings.append(
            {
                "id": row.id,
                "kind": "habit",
                "subject": "обычный",
                "state": "shown",
                "payload": row.payload,
                "evidence": row.evidence,
            }
        )
    db_session.commit()
    scored = finding_barnum_score(
        db_session, corpus.id, snapshot_id, findings[0]
    )
    assert scored["suppress"] is True
    stats: dict = {}
    sentences = synthesize_template_portrait(
        db_session,
        corpus.id,
        snapshot_id,
        people["Алексей"].id,
        findings[:1],
        stats=stats,
    )
    assert stats["suppressed_barnum_count"] == 1
    assert all(item["template_id"] != "T-01" for item in sentences)

    portrait = synthesize_narrative_portrait(
        db_session,
        corpus.id,
        snapshot_id,
        people["Алексей"].id,
        findings=findings[:1],
    )
    assert portrait["suppressed_barnum_count"] == 1
    assert portrait["mode"] == "templates"


def test_recognition_accuracy_hidden_until_rounds_finish(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    client = _client(db_session)
    started = client.post(
        f"/api/corpora/{corpus.id}/profile-runs",
        json={"snapshot_id": snapshot_id},
    )
    assert started.status_code == 201, started.text
    run_id = started.json()["id"]
    person = people["Алексей"]
    plain = PortraitTrial(
        id=new_id(),
        corpus_id=corpus.id,
        run_id=run_id,
        snapshot_id=snapshot_id,
        participant_id=person.id,
        state="reserved",
        with_topics=False,
        candidates={
            "with_topics": False,
            "options": [{"candidate_id": "cand_1", "lines": ["линия"]}],
            "token_map": {"cand_1": person.id},
        },
    )
    topics = PortraitTrial(
        id=new_id(),
        corpus_id=corpus.id,
        run_id=run_id,
        snapshot_id=snapshot_id,
        participant_id=person.id,
        state="reserved",
        with_topics=True,
        candidates={
            "with_topics": True,
            "options": [{"candidate_id": "cand_2", "lines": ["тема"]}],
            "token_map": {"cand_2": person.id},
        },
    )
    db_session.add_all([plain, topics])
    db_session.commit()

    hidden = client.get(
        f"/api/corpora/{corpus.id}/recognition",
        params={"snapshot_id": snapshot_id, "run_id": run_id},
    )
    assert hidden.status_code == 200, hidden.text
    dumped = json.dumps(hidden.json(), ensure_ascii=False)
    assert "recognition_accuracy" not in hidden.json()
    assert person.id not in dumped
    assert "token_map" not in dumped

    first = client.post(
        f"/api/corpora/{corpus.id}/recognition/submit",
        params={"trial_id": plain.id},
        json={"snapshot_id": snapshot_id, "chosen_id": "cand_1"},
    )
    assert first.status_code == 200, first.text
    assert "recognition_accuracy" not in first.json()
    assert "participant_id" not in first.json()

    second = client.post(
        f"/api/corpora/{corpus.id}/recognition-trials/{topics.id}/submit",
        json={"snapshot_id": snapshot_id, "chosen_id": "cand_2"},
    )
    assert second.status_code == 200, second.text
    accuracy = second.json()["recognition_accuracy"]
    assert accuracy["rounds_finished"] is True
    assert accuracy["n_total"] == 2
    assert accuracy["n_correct"] == 2
    assert accuracy["point_estimate"] == 1.0
    assert accuracy["wilson_95"]["low"] is not None
    assert accuracy["clopper_pearson_95"]["high"] is not None
    revealed = client.get(
        f"/api/corpora/{corpus.id}/recognition",
        params={"snapshot_id": snapshot_id, "run_id": run_id},
    )
    assert revealed.json()["recognition_accuracy"]["meets_threshold"] is False


def test_challenge_packet_span_text_and_dense_merge(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    lookup = _lookup(db_session, snapshot_id)
    message_id, revision_id, text = lookup[6]
    finding = PersonFinding(
        id=new_id(),
        corpus_id=corpus.id,
        run_id=new_id(),
        snapshot_id=snapshot_id,
        participant_id=people["Борис"].id,
        kind="habit",
        subject_key="квазар",
        payload={"token": "квазар", "value": 1.0, "reliability": 0.9},
        state="shown",
        evidence=[
            {
                "message_id": message_id,
                "revision_id": revision_id,
                "span_start": 0,
                "span_end": min(6, len(text)),
            }
        ],
        counter=[],
    )
    db_session.add(finding)
    db_session.commit()
    built = build_challenge_packet(db_session, corpus.id, snapshot_id, finding.id)
    db_session.commit()
    assert built["support"]
    assert built["support"][0]["text"] == text
    lexical_ids = {
        (item["message_id"], item["revision_id"])
        for item in built["contradict"]["spans"]
    }

    turns = list(
        db_session.execute(
            select(Message.id, SnapshotMessageRevision.revision_id)
            .join(
                SnapshotMessageRevision,
                SnapshotMessageRevision.message_id == Message.id,
            )
            .where(SnapshotMessageRevision.snapshot_id == snapshot_id)
        ).all()
    )
    blob = struct.pack("<ff", 0.2, 0.8)
    for mid, rid in turns:
        db_session.add(
            SnapshotTurnEmbedding(
                id=new_id(),
                corpus_id=corpus.id,
                snapshot_id=snapshot_id,
                message_id=mid,
                revision_id=rid,
                model="local-test",
                model_revision="1",
                context_version="v1",
                context_hash="a" * 64,
                dimensions=2,
                embedding_blob=blob,
            )
        )
    db_session.commit()
    rebuilt = build_challenge_packet(db_session, corpus.id, snapshot_id, finding.id)
    rebuilt_ids = {
        (item["message_id"], item["revision_id"])
        for item in rebuilt["contradict"]["spans"]
    }
    assert lexical_ids <= rebuilt_ids or rebuilt["contradict"]["spans"]
    for span in rebuilt["support"] + rebuilt["contradict"]["spans"]:
        assert "text" in span
        assert span["text"]

    db_session.add(
        PersonProfileSettings(
            id=new_id(),
            corpus_id=corpus.id,
            participant_id=people["Борис"].id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=now_utc(),
        )
    )
    db_session.commit()
    suppressed = build_challenge_packet(db_session, corpus.id, snapshot_id, finding.id)
    assert suppressed["state"] == "suppressed"
    assert suppressed["support"] == []


def test_lab_evidence_route_and_forcing_metadata(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    client = _client(db_session)
    lookup = _lookup(db_session, snapshot_id)
    message_id, revision_id, text = lookup[1]
    card = LabClinicalWindow(
        id=new_id(),
        corpus_id=corpus.id,
        run_id=new_id(),
        snapshot_id=snapshot_id,
        participant_id=people["Анна"].id,
        signal_key="absolutist_rate",
        window_start_day=1,
        window_end_day=6,
        baseline_median=0.1,
        window_median=0.2,
        mad=0.05,
        effect=0.4,
        boot_low=0.1,
        boot_high=0.6,
        days_baseline=3,
        days_window=3,
        state="shown",
        competing={"items": ["расписание"]},
        evidence=[
            {
                "message_id": message_id,
                "revision_id": revision_id,
                "span_start": 0,
                "span_end": min(8, len(text)),
            }
        ],
    )
    db_session.add(card)
    db_session.commit()

    disabled = client.get(
        f"/api/corpora/{corpus.id}/experimental-lab/evidence/{card.id}",
        params={"snapshot_id": snapshot_id},
    )
    assert disabled.status_code == 404

    enabled = client.put(
        f"/api/corpora/{corpus.id}/experimental-lab/settings",
        json={
            "lab_enabled": True,
            "consent_box_signals_not_diagnoses": True,
            "consent_box_competing_explanations": True,
            "consent_box_default_off_and_erasable": True,
            "consent_box_isolated_from_portraits": True,
            "consent_text_version": CONSENT_TEXT_VERSION,
            "clinical_signals": True,
            "cognitive_complexity": True,
            "sensitivity_triggers": True,
            "comparative_rankings": True,
        },
    )
    assert enabled.status_code == 200, enabled.text
    evidence = client.get(
        f"/api/corpora/{corpus.id}/experimental-lab/evidence/{card.id}",
        params={"snapshot_id": snapshot_id},
    )
    assert evidence.status_code == 200, evidence.text
    body = evidence.json()
    assert body["items"]
    assert body["items"][0]["text"] == text
    assert body["items"][0]["message_id"] == message_id
    assert "split_half_stability" in body
    assert "entropy_norm" in body

    clinical = client.get(
        f"/api/corpora/{corpus.id}/experimental-lab/e1-clinical",
        params={"snapshot_id": snapshot_id, "participant_id": people["Анна"].id},
    )
    # No lab run yet, so the list route may 404; evidence still reads the card row.
    assert clinical.status_code in {200, 404}

    db_session.add(
        PersonProfileSettings(
            id=new_id(),
            corpus_id=corpus.id,
            participant_id=people["Анна"].id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=now_utc(),
        )
    )
    db_session.commit()
    suppressed = client.get(
        f"/api/corpora/{corpus.id}/experimental-lab/evidence/{card.id}",
        params={"snapshot_id": snapshot_id},
    )
    assert suppressed.status_code == 404


def test_pin_finding_creates_append_only_investigation(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    lookup = _lookup(db_session, snapshot_id)
    message_id, revision_id, text = lookup[1]
    finding = PersonFinding(
        id=new_id(),
        corpus_id=corpus.id,
        run_id=new_id(),
        snapshot_id=snapshot_id,
        participant_id=people["Алексей"].id,
        kind="habit",
        subject_key="сборка",
        payload={"claim": "проверяет сборку", "value": 0.8},
        state="shown",
        evidence=[
            {
                "message_id": message_id,
                "revision_id": revision_id,
                "span_start": 0,
                "span_end": min(8, len(text)),
            }
        ],
        counter=[],
    )
    db_session.add(finding)
    db_session.commit()
    packet = build_challenge_packet(db_session, corpus.id, snapshot_id, finding.id)
    db_session.commit()
    build_tone_facts(db_session, corpus.id, snapshot_id)
    db_session.commit()
    tone = db_session.scalar(
        select(SnapshotToneFact).where(
            SnapshotToneFact.corpus_id == corpus.id,
            SnapshotToneFact.snapshot_id == snapshot_id,
            SnapshotToneFact.message_id == message_id,
        )
    )
    assert tone is not None

    client = _client(db_session)
    pinned = client.post(
        f"/api/corpora/{corpus.id}/investigations/pin-finding",
        json={
            "snapshot_id": snapshot_id,
            "source_kind": "profile_finding",
            "source_id": finding.id,
            "title": "Закрепить привычку",
            "summary": "Проверяет сборку по своим словам.",
        },
    )
    assert pinned.status_code == 201, pinned.text
    investigation_id = pinned.json()["investigation"]["id"]
    original = db_session.get(SavedInvestigation, investigation_id)
    assert original is not None
    original_hash = original.content_hash

    packet_row = db_session.get(ClaimChallengePacket, packet["packet_id"])
    assert packet_row is not None
    successor = client.post(
        f"/api/corpora/{corpus.id}/investigations/pin-finding",
        json={
            "snapshot_id": snapshot_id,
            "source_kind": "challenge_packet",
            "source_id": packet_row.id,
            "title": "Закрепить пакет",
            "existing_investigation_id": investigation_id,
        },
    )
    assert successor.status_code == 201, successor.text
    assert successor.json()["original_investigation_id"] == investigation_id
    unchanged = db_session.get(SavedInvestigation, investigation_id)
    assert unchanged is not None
    assert unchanged.content_hash == original_hash
    assert successor.json()["investigation"]["id"] != investigation_id

    tone_pin = client.post(
        f"/api/corpora/{corpus.id}/investigations/pin-finding",
        json={
            "snapshot_id": snapshot_id,
            "source_kind": "tone_claim",
            "source_id": message_id,
            "title": "Закрепить тон",
        },
    )
    assert tone_pin.status_code == 201, tone_pin.text
    service = InvestigationService(db_session)
    saved = service.get_saved_investigation(
        corpus.id, tone_pin.json()["investigation"]["id"]
    )
    assert saved["pinned_revisions"]

    db_session.add(
        PersonProfileSettings(
            id=new_id(),
            corpus_id=corpus.id,
            participant_id=people["Алексей"].id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=now_utc(),
        )
    )
    db_session.commit()
    blocked = client.post(
        f"/api/corpora/{corpus.id}/investigations/pin-finding",
        json={
            "snapshot_id": snapshot_id,
            "source_kind": "profile_finding",
            "source_id": finding.id,
            "title": "Скрытый вывод",
        },
    )
    assert blocked.status_code == 404


def test_community_packet_hides_profile_off_sender_text(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    lookup = _lookup(db_session, snapshot_id)
    boris_message_id, boris_revision_id, boris_text = lookup[3]
    assert "гитаре" in boris_text
    entry = ChatDictionaryEntry(
        id=new_id(),
        corpus_id=corpus.id,
        sign_key="гитаре",
        gloss="личный знак Бориса",
        participant_id=None,
        evidence=[
            {
                "message_id": boris_message_id,
                "revision_id": boris_revision_id,
                "span_start": 0,
                "span_end": min(8, len(boris_text)),
            }
        ],
        status="active",
    )
    db_session.add(entry)
    db_session.add(
        PersonProfileSettings(
            id=new_id(),
            corpus_id=corpus.id,
            participant_id=people["Борис"].id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=now_utc(),
        )
    )
    db_session.commit()
    packet = build_challenge_packet(db_session, corpus.id, snapshot_id, entry.id)
    texts = [
        str(span.get("text") or "")
        for span in list(packet.get("support") or [])
        + list((packet.get("contradict") or {}).get("spans") or [])
    ]
    assert all(boris_text not in text for text in texts)
    assert all("гитаре" not in text for text in texts)
    dumped = json.dumps(packet, ensure_ascii=False)
    assert boris_text not in dumped


def test_live_http_portrait_suppresses_generic_person_findings(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    lookup = _lookup(db_session, snapshot_id)
    message_id, revision_id, text = lookup[1]
    for name in ("Алексей", "Анна", "Борис"):
        db_session.add(
            PersonFinding(
                id=new_id(),
                corpus_id=corpus.id,
                run_id=new_id(),
                snapshot_id=snapshot_id,
                participant_id=people[name].id,
                kind="habit",
                subject_key="обычный",
                payload={"value": 1.0, "reliability": 1.0, "days": 1.0},
                state="shown",
                evidence=[
                    {
                        "message_id": message_id,
                        "revision_id": revision_id,
                        "span_start": 0,
                        "span_end": min(8, len(text)),
                    }
                ],
                counter=[],
            )
        )
    db_session.commit()
    client = _client(db_session)
    portrait = client.get(
        f"/api/corpora/{corpus.id}/participants/{people['Алексей'].id}/narrative-portrait",
        params={"snapshot_id": snapshot_id},
    )
    assert portrait.status_code == 200, portrait.text
    body = portrait.json()
    assert body["suppressed_barnum_count"] >= 1
    assert all(item.get("template_id") != "T-01" for item in body.get("sentences") or [])


def test_lab_split_half_uses_dated_card_evidence(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    client = _client(db_session)
    lookup = _lookup(db_session, snapshot_id)
    message_id, revision_id, text = lookup[2]
    card = LabClinicalWindow(
        id=new_id(),
        corpus_id=corpus.id,
        run_id=new_id(),
        snapshot_id=snapshot_id,
        participant_id=people["Анна"].id,
        signal_key="absolutist_rate",
        window_start_day=1,
        window_end_day=6,
        baseline_median=0.1,
        window_median=0.2,
        mad=0.05,
        effect=0.4,
        boot_low=0.1,
        boot_high=0.6,
        days_baseline=3,
        days_window=3,
        state="shown",
        competing={"items": ["расписание"]},
        evidence=[
            {
                "message_id": message_id,
                "revision_id": revision_id,
                "span_start": 0,
                "span_end": min(8, len(text)),
            }
        ],
    )
    db_session.add(card)
    db_session.commit()
    enabled = client.put(
        f"/api/corpora/{corpus.id}/experimental-lab/settings",
        json={
            "lab_enabled": True,
            "consent_box_signals_not_diagnoses": True,
            "consent_box_competing_explanations": True,
            "consent_box_default_off_and_erasable": True,
            "consent_box_isolated_from_portraits": True,
            "consent_text_version": CONSENT_TEXT_VERSION,
            "clinical_signals": True,
            "cognitive_complexity": True,
            "sensitivity_triggers": True,
            "comparative_rankings": True,
        },
    )
    assert enabled.status_code == 200, enabled.text
    evidence = client.get(
        f"/api/corpora/{corpus.id}/experimental-lab/evidence/{card.id}",
        params={"snapshot_id": snapshot_id},
    )
    assert evidence.status_code == 200, evidence.text
    stability = evidence.json()["split_half_stability"]
    assert stability is not None
    assert stability != 1.0
    assert stability == 0.0


def test_pin_finding_accepts_chat_dictionary_entry_id(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    lookup = _lookup(db_session, snapshot_id)
    message_id, revision_id, text = lookup[1]
    entry = ChatDictionaryEntry(
        id=new_id(),
        corpus_id=corpus.id,
        sign_key="сборку",
        gloss="проверка сборки",
        participant_id=people["Алексей"].id,
        evidence=[
            {
                "message_id": message_id,
                "revision_id": revision_id,
                "span_start": 0,
                "span_end": min(8, len(text)),
            }
        ],
        status="active",
    )
    db_session.add(entry)
    db_session.commit()
    client = _client(db_session)
    pinned = client.post(
        f"/api/corpora/{corpus.id}/investigations/pin-finding",
        json={
            "snapshot_id": snapshot_id,
            "source_kind": "tone_claim",
            "source_id": entry.id,
            "title": "Закрепить словарную карточку",
        },
    )
    assert pinned.status_code == 201, pinned.text
    saved = InvestigationService(db_session).get_saved_investigation(
        corpus.id, pinned.json()["investigation"]["id"]
    )
    assert saved["pinned_revisions"]

    db_session.add(
        PersonProfileSettings(
            id=new_id(),
            corpus_id=corpus.id,
            participant_id=people["Алексей"].id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=now_utc(),
        )
    )
    db_session.commit()
    blocked = client.post(
        f"/api/corpora/{corpus.id}/investigations/pin-finding",
        json={
            "snapshot_id": snapshot_id,
            "source_kind": "tone_claim",
            "source_id": entry.id,
            "title": "Скрытая карточка",
        },
    )
    assert blocked.status_code == 404


def test_schema_extract_rejects_foreign_or_wrong_snapshot_run(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, _people_map = _prepare(db_session, tmp_path)
    extracted = run_fact_extraction(db_session, corpus.id, snapshot_id)
    other = Corpus(name="Чужой W4-B3", language="ru")
    db_session.add(other)
    db_session.commit()
    other_snapshot = _import_json(db_session, tmp_path, other, _archive())
    foreign = run_fact_extraction(db_session, other.id, other_snapshot)
    second_snapshot = _import_json(db_session, tmp_path, corpus, _archive())
    wrong_snapshot = run_fact_extraction(db_session, corpus.id, second_snapshot)
    update_visibility_policy(db_session, corpus.id, local_schema_extract=True)
    db_session.commit()

    class _Adapter:
        base_url = "http://127.0.0.1:9"

        def propose_schema_facts(self, payload: dict) -> dict:
            del payload
            return {"candidates": []}

    with pytest.raises(SchemaExtractError, match="fact_run_not_found"):
        run_schema_extract(
            db_session,
            corpus.id,
            snapshot_id,
            adapter=_Adapter(),
            run_id="00000000-0000-0000-0000-000000000000",
        )
    with pytest.raises(SchemaExtractError, match="fact_run_not_found"):
        run_schema_extract(
            db_session,
            corpus.id,
            snapshot_id,
            adapter=_Adapter(),
            run_id=foreign["run_id"],
        )
    with pytest.raises(SchemaExtractError, match="fact_run_not_found"):
        run_schema_extract(
            db_session,
            corpus.id,
            snapshot_id,
            adapter=_Adapter(),
            run_id=wrong_snapshot["run_id"],
        )
    kept = db_session.get(ProfileFactRun, extracted["run_id"])
    assert kept is not None
    assert kept.snapshot_id == snapshot_id
