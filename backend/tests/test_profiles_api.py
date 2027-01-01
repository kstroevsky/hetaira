"""HTTP tests for participant-profile, fact, CPIE, multiplex, and culture routes."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.api import router as live_router
from prometheus_observatory.api_profiles import router as profiles_router
from prometheus_observatory.database import get_session
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.models import (
    Corpus,
    ExcludedPerson,
    IdentityMergeCandidate,
    MultiplexPairEdge,
    MultiplexRoleSignature,
    Participant,
    ParticipantAccountLink,
    ParticipantIdentity,
    PersonProfileRun,
    PersonProfileSettings,
    PortraitTrial,
    ProfileAliasDiscovery,
    ProfileNilCluster,
    new_id,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.person_profiles.fact_extract import DOMAINS
from prometheus_observatory.person_profiles.stories import (
    _canonical_map,
    _expand_hidden_partners,
)

BASE = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)


def _client(session: Session, *, mount_live: bool = False) -> TestClient:
    app = FastAPI()
    if mount_live:
        app.include_router(live_router)
    app.include_router(profiles_router)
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


def _archive() -> list[dict]:
    rows = []
    people = (
        ("Алексей", "u-alex"),
        ("Анна", "u-anna"),
        ("Борис", "u-boris"),
    )
    texts = (
        "Я живу в Казани и я работаю программистом",
        "Я работаю программистом и сегодня проверяю сборку",
        "Я болею гриппом и останусь дома",
        "Короткий вопрос про чертежи мастерской?",
        "Ответ готов, можно продолжать разговор.",
        "Я вчера ходил в мастерскую и долго смотрел на старые чертежи.",
    )
    msg_id = 1
    for day in range(8):
        for index, (name, uid) in enumerate(people):
            when = BASE + timedelta(days=day, minutes=index * 7)
            extra = {}
            if msg_id > 1:
                extra["reply_to_message_id"] = msg_id - 1
            rows.append(
                _msg(msg_id, when, name, uid, texts[(msg_id - 1) % len(texts)], **extra)
            )
            msg_id += 1
    return rows


def _import_json(
    session: Session, tmp_path: Path, corpus: Corpus, messages: list[dict]
) -> str:
    store = ContentAddressedStore(tmp_path / f"store_{corpus.id}")
    payload = {"id": "profiles-api-chat", "name": "Клуб профилей", "messages": messages}
    obj = store.put_stream(io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8")))
    result = ImportService(session).import_object(
        corpus, obj, "export.json", "application/json", "telegram"
    )
    session.commit()
    return result.snapshot_id


def _prepare(
    session: Session, tmp_path: Path, name: str = "Профили"
) -> tuple[Corpus, str, dict[str, Participant]]:
    corpus = Corpus(name=name, language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(session, tmp_path, corpus, _archive())
    people = {
        row.display_name: row
        for row in session.scalars(select(Participant).where(Participant.corpus_id == corpus.id))
    }
    return corpus, snapshot_id, people


def _start_profile(client: TestClient, corpus_id: str, snapshot_id: str) -> dict:
    response = client.post(
        f"/api/corpora/{corpus_id}/profile-runs",
        json={"snapshot_id": snapshot_id},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_profile_run_read_settings_and_corrections(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    client = _client(db_session)
    run = _start_profile(client, corpus.id, snapshot_id)
    listed = client.get(
        f"/api/corpora/{corpus.id}/profile-runs",
        params={"snapshot_id": snapshot_id},
    )
    assert listed.status_code == 200
    assert listed.json()["latest"]["id"] == run["id"]
    person = people["Алексей"]
    profile = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/profile",
        params={"snapshot_id": snapshot_id, "compare_with": people["Анна"].id},
    )
    assert profile.status_code == 200
    body = profile.json()
    assert body["participant_id"] == person.id
    dumped = json.dumps(body, ensure_ascii=False)
    for banned in ("person_share", "chat_share", "tone_share", "owner_reads"):
        assert banned not in dumped
    live = client.put(
        f"/api/corpora/{corpus.id}/participants/{person.id}/profile-settings",
        json={"profile_off": False, "local_portrait_llm": False},
    )
    assert live.status_code == 200
    scoped = client.put(
        f"/api/corpora/{corpus.id}/participants/{person.id}/profile-settings",
        json={"local_portrait_llm": True},
    )
    assert scoped.status_code == 200
    assert scoped.json()["local_portrait_llm"] is True
    settings = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/profile-settings"
    )
    assert settings.status_code == 200
    assert settings.json()["local_portrait_llm"] is True
    correction = client.post(
        f"/api/corpora/{corpus.id}/participants/{person.id}/profile-corrections",
        json={
            "kind": "habit",
            "subject_key": "hours",
            "action": "hide",
            "made_by": "owner",
        },
    )
    assert correction.status_code == 201
    assert correction.json()["action"] == "hide"


def test_f2_recognition_blinding_and_submit(db_session: Session, tmp_path: Path) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    client = _client(db_session)
    run = _start_profile(client, corpus.id, snapshot_id)
    f2 = client.post(f"/api/corpora/{corpus.id}/profile-runs/{run['id']}/f2", json={})
    assert f2.status_code == 200, f2.text
    person = people["Алексей"]
    trial = PortraitTrial(
        id=new_id(),
        corpus_id=corpus.id,
        run_id=run["id"],
        snapshot_id=snapshot_id,
        participant_id=person.id,
        state="reserved",
        with_topics=False,
        candidates={
            "with_topics": False,
            "options": [{"candidate_id": "cand_1", "lines": ["линия без имени"]}],
            "token_map": {"cand_1": person.id},
        },
    )
    db_session.add(trial)
    db_session.commit()
    listed = client.get(
        f"/api/corpora/{corpus.id}/recognition-trials",
        params={"snapshot_id": snapshot_id, "run_id": run["id"]},
    )
    assert listed.status_code == 200
    payload = listed.json()
    dumped = json.dumps(payload, ensure_ascii=False)
    assert person.id not in dumped
    assert "token_map" not in dumped
    for item in payload["trials"]:
        assert "participant_id" not in item
    submitted = client.post(
        f"/api/corpora/{corpus.id}/recognition-trials/{trial.id}/submit",
        json={"snapshot_id": snapshot_id, "chosen_id": "cand_1"},
    )
    assert submitted.status_code == 200, submitted.text
    assert "participant_id" not in submitted.json()


def test_facts_visibility_queue_and_community(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    client = _client(db_session)
    started = client.post(
        f"/api/corpora/{corpus.id}/profile-fact-runs",
        json={"snapshot_id": snapshot_id},
    )
    assert started.status_code == 201, started.text
    person = people["Анна"]
    facts = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/facts",
        params={"snapshot_id": snapshot_id},
    )
    assert facts.status_code == 200, facts.text
    body = facts.json()
    assert body["track_a"]["heading"] == "Сказано о себе"
    assert body["track_b"]["heading"] == "Сказано другими"
    assert body["reconciliation"]["heading"] == "Сверка"
    default_items = (body["track_a"].get("items") or []) + (body["track_b"].get("items") or [])
    assert all(item.get("domain") != "health" for item in default_items)
    assert all(item.get("state") != "queued" for item in default_items)
    queue = client.get(
        f"/api/corpora/{corpus.id}/profile-facts/review-queue",
        params={"snapshot_id": snapshot_id},
    )
    assert queue.status_code == 200
    health = [item for item in queue.json()["items"] if item["domain"] == "health"]
    if health:
        review = client.post(
            f"/api/corpora/{corpus.id}/profile-facts/reviews",
            json={
                "snapshot_id": snapshot_id,
                "claim_table": health[0]["claim_table"],
                "claim_id": health[0]["claim_id"],
                "action": "note",
                "note": "очередь проверена",
            },
        )
        assert review.status_code == 201, review.text
    policy = client.get(f"/api/corpora/{corpus.id}/visibility-policy")
    assert policy.status_code == 200
    domains = {key: True for key in DOMAINS}
    domains["health"] = False
    updated = client.put(
        f"/api/corpora/{corpus.id}/visibility-policy",
        json={"domains_visible": domains, "public_safe_view": False},
    )
    assert updated.status_code == 200
    assert updated.json()["domains_visible"]["health"] is False
    attrs = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/community-attributes",
        params={"snapshot_id": snapshot_id},
    )
    assert attrs.status_code == 200
    bad = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/facts",
        params={"snapshot_id": snapshot_id, "provenance": "all"},
    )
    assert bad.status_code == 422


def test_stories_and_narrative_portrait(db_session: Session, tmp_path: Path) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    client = _client(db_session)
    _start_profile(client, corpus.id, snapshot_id)
    client.post(
        f"/api/corpora/{corpus.id}/profile-fact-runs",
        json={"snapshot_id": snapshot_id},
    )
    person = people["Алексей"]
    stories = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/stories",
        params={"snapshot_id": snapshot_id},
    )
    assert stories.status_code == 200, stories.text
    portrait = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/narrative-portrait",
        params={"snapshot_id": snapshot_id},
    )
    assert portrait.status_code == 200, portrait.text
    body = portrait.json()
    assert body["mode"] in {"templates", "suppressed", "local_llm"}
    assert body.get("local_portrait_llm") in {False, True}


def test_cpie_culture_and_multiplex_reads(db_session: Session, tmp_path: Path) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    client = _client(db_session)
    cpie = client.post(
        f"/api/corpora/{corpus.id}/cpie/runs",
        json={"snapshot_id": snapshot_id},
    )
    assert cpie.status_code == 201, cpie.text
    for path in (
        "disambiguation-queue",
        "alias-discoveries",
        "merge-candidates",
        "nil-clusters",
    ):
        response = client.get(
            f"/api/corpora/{corpus.id}/cpie/{path}",
            params={"snapshot_id": snapshot_id},
        )
        assert response.status_code == 200, response.text
        assert "items" in response.json()
    queue = client.get(
        f"/api/corpora/{corpus.id}/cpie/disambiguation-queue",
        params={"snapshot_id": snapshot_id},
    ).json()["items"]
    open_items = [item for item in queue if item["status"] == "open"]
    if open_items:
        resolved = client.post(
            f"/api/corpora/{corpus.id}/cpie/disambiguation-queue/{open_items[0]['id']}/resolve",
            json={"snapshot_id": snapshot_id, "kind": "ambiguous"},
        )
        assert resolved.status_code == 200, resolved.text
    culture = client.post(
        f"/api/corpora/{corpus.id}/culture/runs",
        json={"snapshot_id": snapshot_id},
    )
    assert culture.status_code == 201, culture.text
    for path in ("lineages", "lore", "norm-its"):
        response = client.get(
            f"/api/corpora/{corpus.id}/culture/{path}",
            params={"snapshot_id": snapshot_id},
        )
        assert response.status_code == 200, response.text
    declared = client.post(
        f"/api/corpora/{corpus.id}/culture/norm-events",
        json={
            "snapshot_id": snapshot_id,
            "talk_id": "missing-talk",
            "behaviour_key": "owner_declared",
        },
    )
    assert declared.status_code == 201, declared.text
    left = people["Алексей"]
    right = people["Анна"]
    db_session.add(
        MultiplexPairEdge(
            id=new_id(),
            corpus_id=corpus.id,
            snapshot_id=snapshot_id,
            run_id=new_id(),
            src_id=left.id,
            dst_id=right.id,
            layer="reply",
            weight=2.0,
            n_events=2,
            n_days=2,
            unresolved_mass=0.0,
            sign=None,
            sign_basis=None,
            state="shown",
        )
    )
    db_session.add(
        MultiplexRoleSignature(
            id=new_id(),
            corpus_id=corpus.id,
            snapshot_id=snapshot_id,
            run_id=new_id(),
            participant_id=left.id,
            signature_key="reply_out",
            value=2.0,
            low=1.0,
            high=3.0,
            days=2,
            state="shown",
            evidence=None,
            counter=None,
        )
    )
    db_session.commit()
    edges = client.get(
        f"/api/corpora/{corpus.id}/multiplex/edges",
        params={"snapshot_id": snapshot_id},
    )
    assert edges.status_code == 200
    assert len(edges.json()["items"]) == 1
    signatures = client.get(
        f"/api/corpora/{corpus.id}/multiplex/role-signatures",
        params={"snapshot_id": snapshot_id},
    )
    assert signatures.status_code == 200
    assert len(signatures.json()["items"]) == 1
    started = client.post(
        f"/api/corpora/{corpus.id}/multiplex/runs",
        json={"snapshot_id": snapshot_id},
    )
    assert started.status_code in {201, 409}


def test_profile_off_and_reserved_suppression(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    client = _client(db_session)
    run = _start_profile(client, corpus.id, snapshot_id)
    client.post(
        f"/api/corpora/{corpus.id}/profile-fact-runs",
        json={"snapshot_id": snapshot_id},
    )
    person = people["Борис"]
    off = client.put(
        f"/api/corpora/{corpus.id}/participants/{person.id}/profile-settings",
        json={"profile_off": True},
    )
    assert off.status_code == 200
    profile = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/profile",
        params={"snapshot_id": snapshot_id},
    )
    assert profile.status_code == 200
    assert profile.json()["profile_off"] is True
    facts = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/facts",
        params={"snapshot_id": snapshot_id},
    )
    assert facts.json()["track_a"]["reason"] == "profile_off"
    stories = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/stories",
        params={"snapshot_id": snapshot_id},
    )
    assert stories.json()["reason"] == "profile_off"
    reserved_person = people["Анна"]
    db_session.add(
        PortraitTrial(
            id=new_id(),
            corpus_id=corpus.id,
            run_id=run["id"],
            snapshot_id=snapshot_id,
            participant_id=reserved_person.id,
            state="reserved",
            with_topics=False,
            candidates={"with_topics": False, "options": []},
        )
    )
    db_session.add(
        MultiplexRoleSignature(
            id=new_id(),
            corpus_id=corpus.id,
            snapshot_id=snapshot_id,
            run_id=new_id(),
            participant_id=reserved_person.id,
            signature_key="reply_out",
            value=1.0,
            low=None,
            high=None,
            days=1,
            state="shown",
        )
    )
    db_session.commit()
    reserved_profile = client.get(
        f"/api/corpora/{corpus.id}/participants/{reserved_person.id}/profile",
        params={"snapshot_id": snapshot_id},
    )
    assert reserved_profile.json()["reason"] == "reserved"
    signatures = client.get(
        f"/api/corpora/{corpus.id}/multiplex/role-signatures",
        params={"snapshot_id": snapshot_id, "participant_id": reserved_person.id},
    )
    assert signatures.json()["items"] == []


def test_foreign_ids_are_404(db_session: Session, tmp_path: Path) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path, name="Свой")
    other, other_snapshot, other_people = _prepare(db_session, tmp_path, name="Чужой")
    client = _client(db_session)
    _start_profile(client, corpus.id, snapshot_id)
    missing = "00000000-0000-0000-0000-000000000000"
    assert client.post(
        f"/api/corpora/{missing}/profile-runs", json={"snapshot_id": snapshot_id}
    ).status_code == 404
    assert client.get(
        f"/api/corpora/{corpus.id}/participants/{people['Алексей'].id}/profile",
        params={"snapshot_id": other_snapshot},
    ).status_code == 404
    assert client.get(
        f"/api/corpora/{corpus.id}/participants/{other_people['Алексей'].id}/profile",
        params={"snapshot_id": snapshot_id},
    ).status_code == 404
    assert client.get(
        f"/api/corpora/{other.id}/visibility-policy"
    ).status_code == 200
    assert client.get(
        f"/api/corpora/{corpus.id}/participants/{people['Алексей'].id}/facts",
        params={"snapshot_id": missing},
    ).status_code == 404
    assert client.put(
        f"/api/corpora/{corpus.id}/participants/{missing}/profile-settings",
        json={"profile_off": True},
    ).status_code == 404


def test_sort_and_invalid_inputs_are_422(db_session: Session, tmp_path: Path) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    client = _client(db_session)
    _start_profile(client, corpus.id, snapshot_id)
    person = people["Алексей"]
    ranked = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/profile",
        params={"snapshot_id": snapshot_id, "sort": "activity"},
    )
    assert ranked.status_code == 422
    ranked_by = client.get(
        f"/api/corpora/{corpus.id}/profile-runs",
        params={"snapshot_id": snapshot_id, "rank_by": "messages"},
    )
    assert ranked_by.status_code == 422
    invalid = client.post(
        f"/api/corpora/{corpus.id}/profile-runs",
        json={"snapshot_id": ""},
    )
    assert invalid.status_code == 422
    empty_settings = client.put(
        f"/api/corpora/{corpus.id}/participants/{person.id}/profile-settings",
        json={},
    )
    assert empty_settings.status_code == 422
    missing_snapshot = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/profile"
    )
    assert missing_snapshot.status_code == 422
    bad_policy = client.put(
        f"/api/corpora/{corpus.id}/visibility-policy",
        json={"domains_visible": {"health": True}},
    )
    assert bad_policy.status_code == 422


def test_existing_portrait_routes_are_not_shadowed(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    client = _client(db_session, mount_live=True)
    person = people["Алексей"]
    portrait = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/portrait",
        params={"snapshot_id": snapshot_id},
    )
    assert portrait.status_code == 200, portrait.text
    compare = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/compare",
        params={"snapshot_id": snapshot_id, "dimension": "month"},
    )
    assert compare.status_code in {200, 422}
    identity = client.get(f"/api/participants/{person.id}/identity")
    assert identity.status_code == 200, identity.text
    _start_profile(client, corpus.id, snapshot_id)
    profile = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/profile",
        params={"snapshot_id": snapshot_id},
    )
    assert profile.status_code == 200
    live_paths = {
        (getattr(route, "path", None), tuple(sorted(getattr(route, "methods", []) or [])))
        for route in live_router.routes
    }
    profile_paths = {
        (getattr(route, "path", None), tuple(sorted(getattr(route, "methods", []) or [])))
        for route in profiles_router.routes
    }
    assert live_paths.isdisjoint(profile_paths)
    assert (
        "/api/corpora/{corpus_id}/participants/{participant_id}/portrait",
        ("GET",),
    ) in live_paths
    assert (
        "/api/corpora/{corpus_id}/participants/{participant_id}/profile",
        ("GET",),
    ) in profile_paths


def test_second_profile_run_conflict_or_reuse(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, _people = _prepare(db_session, tmp_path)
    client = _client(db_session)
    first = _start_profile(client, corpus.id, snapshot_id)
    second = client.post(
        f"/api/corpora/{corpus.id}/profile-runs",
        json={"snapshot_id": snapshot_id},
    )
    assert second.status_code in {200, 201, 409}
    if second.status_code in {200, 201}:
        assert second.json()["id"] == first["id"]
    running = db_session.get(PersonProfileRun, first["id"])
    assert running is not None


def test_profile_read_without_run_is_404(db_session: Session, tmp_path: Path) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    client = _client(db_session)
    response = client.get(
        f"/api/corpora/{corpus.id}/participants/{people['Алексей'].id}/profile",
        params={"snapshot_id": snapshot_id},
    )
    assert response.status_code == 404


def test_f2_foreign_run_is_404(db_session: Session, tmp_path: Path) -> None:
    corpus, snapshot_id, _people = _prepare(db_session, tmp_path)
    other, other_snapshot, _other_people = _prepare(db_session, tmp_path, name="Другой")
    client = _client(db_session)
    run = _start_profile(client, other.id, other_snapshot)
    response = client.post(
        f"/api/corpora/{corpus.id}/profile-runs/{run['id']}/f2",
        json={},
    )
    assert response.status_code == 404
    missing = client.post(
        f"/api/corpora/{corpus.id}/profile-runs/missing-run/f2",
        json={},
    )
    assert missing.status_code == 404
    _ = snapshot_id


def test_f2_computes_if_then_findings_once(
    db_session: Session, tmp_path: Path, monkeypatch
) -> None:
    corpus, snapshot_id, _people = _prepare(db_session, tmp_path)
    client = _client(db_session)
    run = _start_profile(client, corpus.id, snapshot_id)
    calls = {"n": 0}
    from prometheus_observatory.person_profiles import if_then as if_then_mod

    real = if_then_mod.build_if_then_tables

    def _counted(*args, **kwargs):
        calls["n"] += 1
        return real(*args, **kwargs)

    monkeypatch.setattr(
        "prometheus_observatory.api_profiles.build_if_then_tables", _counted
    )
    monkeypatch.setattr(if_then_mod, "build_if_then_tables", _counted)
    response = client.post(f"/api/corpora/{corpus.id}/profile-runs/{run['id']}/f2", json={})
    assert response.status_code == 200, response.text
    assert calls["n"] == 1


def test_recognition_submit_invalid_choice_is_422(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    client = _client(db_session)
    run = _start_profile(client, corpus.id, snapshot_id)
    trial = PortraitTrial(
        id=new_id(),
        corpus_id=corpus.id,
        run_id=run["id"],
        snapshot_id=snapshot_id,
        participant_id=people["Алексей"].id,
        state="reserved",
        with_topics=False,
        candidates={
            "with_topics": False,
            "options": [{"candidate_id": "cand_1", "lines": ["линия"]}],
            "token_map": {"cand_1": people["Алексей"].id},
        },
    )
    db_session.add(trial)
    db_session.commit()
    response = client.post(
        f"/api/corpora/{corpus.id}/recognition-trials/{trial.id}/submit",
        json={"snapshot_id": snapshot_id, "chosen_id": "cand_9"},
    )
    assert response.status_code == 422


def test_cpie_resolve_missing_item_is_404(db_session: Session, tmp_path: Path) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    client = _client(db_session)
    client.post(f"/api/corpora/{corpus.id}/cpie/runs", json={"snapshot_id": snapshot_id})
    response = client.post(
        f"/api/corpora/{corpus.id}/cpie/disambiguation-queue/missing-item/resolve",
        json={
            "snapshot_id": snapshot_id,
            "kind": "member",
            "target_id": people["Анна"].id,
        },
    )
    assert response.status_code == 404


def test_community_attributes_honor_profile_off(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    client = _client(db_session)
    client.post(
        f"/api/corpora/{corpus.id}/profile-fact-runs",
        json={"snapshot_id": snapshot_id},
    )
    person = people["Борис"]
    client.put(
        f"/api/corpora/{corpus.id}/participants/{person.id}/profile-settings",
        json={"profile_off": True},
    )
    response = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/community-attributes",
        params={"snapshot_id": snapshot_id},
    )
    assert response.status_code == 200
    assert response.json()["reason"] == "profile_off"
    assert response.json()["items"] == []


def test_narrative_portrait_reserved_is_suppressed(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    client = _client(db_session)
    run = _start_profile(client, corpus.id, snapshot_id)
    person = people["Анна"]
    db_session.add(
        PortraitTrial(
            id=new_id(),
            corpus_id=corpus.id,
            run_id=run["id"],
            snapshot_id=snapshot_id,
            participant_id=person.id,
            state="reserved",
            with_topics=False,
            candidates={"with_topics": False, "options": []},
        )
    )
    db_session.commit()
    response = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/narrative-portrait",
        params={"snapshot_id": snapshot_id},
    )
    assert response.status_code == 200
    assert response.json()["reason"] == "reserved"
    assert response.json()["sentences"] == []


def test_visibility_and_multiplex_foreign_scope_are_404(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, _people = _prepare(db_session, tmp_path)
    _other, other_snapshot, _other_people = _prepare(db_session, tmp_path, name="Чужой2")
    client = _client(db_session)
    missing = "00000000-0000-0000-0000-000000000000"
    assert client.get(f"/api/corpora/{missing}/visibility-policy").status_code == 404
    assert client.get(
        f"/api/corpora/{corpus.id}/multiplex/edges",
        params={"snapshot_id": other_snapshot},
    ).status_code == 404
    assert client.get(
        f"/api/corpora/{corpus.id}/culture/lore",
        params={"snapshot_id": other_snapshot},
    ).status_code == 404
    _ = snapshot_id


def _exclude_person(session: Session, corpus_id: str, participant_id: str) -> None:
    identity = session.scalar(
        select(ParticipantIdentity).where(
            ParticipantIdentity.corpus_id == corpus_id,
            ParticipantIdentity.participant_id == participant_id,
        )
    )
    assert identity is not None
    session.add(
        ExcludedPerson(id=new_id(), external_id=identity.external_id, checked_corpus_ids=[])
    )
    session.commit()


def test_excluded_people_are_hidden_on_person_surfaces(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    client = _client(db_session)
    _start_profile(client, corpus.id, snapshot_id)
    client.post(
        f"/api/corpora/{corpus.id}/profile-fact-runs",
        json={"snapshot_id": snapshot_id},
    )
    person = people["Борис"]
    partner = people["Анна"]
    _exclude_person(db_session, corpus.id, person.id)
    stories = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/stories",
        params={"snapshot_id": snapshot_id},
    )
    assert stories.status_code == 200
    assert stories.json()["reason"] == "excluded"
    portrait = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/narrative-portrait",
        params={"snapshot_id": snapshot_id},
    )
    assert portrait.json()["reason"] == "excluded"
    facts = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/facts",
        params={"snapshot_id": snapshot_id},
    )
    assert facts.json()["track_a"]["reason"] == "excluded"
    attrs = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/community-attributes",
        params={"snapshot_id": snapshot_id},
    )
    assert attrs.json()["reason"] == "excluded"
    visible_stories = client.get(
        f"/api/corpora/{corpus.id}/participants/{partner.id}/stories",
        params={"snapshot_id": snapshot_id},
    )
    partner_ids = {item["partner_id"] for item in visible_stories.json().get("pairs") or []}
    assert person.id not in partner_ids
    queue = client.get(
        f"/api/corpora/{corpus.id}/profile-facts/review-queue",
        params={"snapshot_id": snapshot_id},
    )
    assert all(item["target_id"] != person.id for item in queue.json()["items"])
    gone = client.put(
        f"/api/participants/{person.id}/profile-settings",
        json={"profile_off": True},
    )
    assert gone.status_code == 404
    coerced = client.put(
        f"/api/corpora/{corpus.id}/visibility-policy",
        json={"public_safe_view": 1},
    )
    assert coerced.status_code == 422


def test_nil_clusters_hide_excluded_and_profile_off_names(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    client = _client(db_session)
    excluded = people["Борис"]
    off = people["Анна"]
    visible = people["Алексей"]
    _exclude_person(db_session, corpus.id, excluded.id)
    db_session.add(
        PersonProfileSettings(
            corpus_id=corpus.id,
            participant_id=off.id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=datetime.now(UTC),
        )
    )
    now = datetime.now(UTC)
    for label in (excluded.display_name, off.display_name, "Неизвестный ярлык"):
        db_session.add(
            ProfileNilCluster(
                id=new_id(),
                corpus_id=corpus.id,
                snapshot_id=snapshot_id,
                nil_kind="unknown",
                label_nfc=label,
                speaker_id=None,
                evidence_message_ids=[],
                created_at=now,
            )
        )
    db_session.commit()
    listed = client.get(
        f"/api/corpora/{corpus.id}/cpie/nil-clusters",
        params={"snapshot_id": snapshot_id},
    )
    assert listed.status_code == 200, listed.text
    labels = {item["label_nfc"] for item in listed.json()["items"]}
    assert excluded.display_name not in labels
    assert off.display_name not in labels
    assert "Неизвестный ярлык" in labels
    _ = visible


def test_hidden_story_partners_expand_through_canonical_links(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _snapshot_id, people = _prepare(db_session, tmp_path)
    left = people["Анна"]
    right = people["Борис"]
    db_session.add(
        ParticipantAccountLink(
            id=new_id(),
            corpus_id=corpus.id,
            participant_a_id=left.id,
            participant_b_id=right.id,
            relation_kind="same_person_confirmed",
            status="active",
            reason="invented-link",
        )
    )
    db_session.commit()
    mapping = _canonical_map(db_session, corpus.id)
    expanded = _expand_hidden_partners(db_session, corpus.id, mapping, {right.id})
    assert left.id in expanded
    assert right.id in expanded
    assert mapping[right.id] in expanded


def test_cpie_alias_and_merge_resolve_scope_and_hidden(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    other, other_snapshot, other_people = _prepare(db_session, tmp_path, name="Чужой")
    client = _client(db_session)
    alias = ProfileAliasDiscovery(
        id=new_id(),
        corpus_id=corpus.id,
        snapshot_id=snapshot_id,
        surface_nfc="рыжий",
        proposed_participant_id=people["Алексей"].id,
        miner="invented",
        evidence_message_ids=[],
        speaker_ids=[people["Анна"].id],
        day_count=2,
        status="pending",
        created_at=datetime.now(UTC),
    )
    merge = IdentityMergeCandidate(
        id=new_id(),
        corpus_id=corpus.id,
        snapshot_id=snapshot_id,
        participant_a_id=people["Алексей"].id,
        participant_b_id=people["Борис"].id,
        score=0.8,
        channels_json={},
        status="pending",
        created_at=datetime.now(UTC),
    )
    foreign_alias = ProfileAliasDiscovery(
        id=new_id(),
        corpus_id=other.id,
        snapshot_id=other_snapshot,
        surface_nfc="чужой",
        proposed_participant_id=other_people["Алексей"].id,
        miner="invented",
        evidence_message_ids=[],
        speaker_ids=[other_people["Анна"].id],
        day_count=1,
        status="pending",
        created_at=datetime.now(UTC),
    )
    db_session.add_all([alias, merge, foreign_alias])
    db_session.commit()

    confirmed = client.post(
        f"/api/corpora/{corpus.id}/cpie/aliases/{alias.id}/resolve",
        json={"action": "confirm"},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json() == {
        "corpus_id": corpus.id,
        "id": alias.id,
        "status": "confirmed",
        "surface_nfc": "рыжий",
        "kind": "alias",
    }
    confirmed_merge = client.post(
        f"/api/corpora/{corpus.id}/cpie/merges/{merge.id}/resolve",
        json={"action": "confirm"},
    )
    assert confirmed_merge.status_code == 200, confirmed_merge.text
    assert confirmed_merge.json() == {
        "corpus_id": corpus.id,
        "id": merge.id,
        "status": "confirmed",
        "kind": "merge",
    }
    db_session.expire_all()
    decided = db_session.get(IdentityMergeCandidate, merge.id)
    assert decided is not None
    assert decided.actor == "owner"
    assert decided.decided_at is not None
    links = list(
        db_session.scalars(
            select(ParticipantAccountLink).where(
                ParticipantAccountLink.corpus_id == corpus.id,
                ParticipantAccountLink.relation_kind == "same_person_confirmed",
            )
        )
    )
    assert len(links) == 1
    pair = {links[0].participant_a_id, links[0].participant_b_id}
    assert pair == {people["Алексей"].id, people["Борис"].id}
    redecide_alias = client.post(
        f"/api/corpora/{corpus.id}/cpie/aliases/{alias.id}/resolve",
        json={"action": "reject"},
    )
    assert redecide_alias.status_code == 409
    redecide_merge = client.post(
        f"/api/corpora/{corpus.id}/cpie/merges/{merge.id}/resolve",
        json={"action": "reject"},
    )
    assert redecide_merge.status_code == 409
    cross_alias = client.post(
        f"/api/corpora/{corpus.id}/cpie/aliases/{foreign_alias.id}/resolve",
        json={"action": "confirm"},
    )
    assert cross_alias.status_code == 404
    cross_merge = client.post(
        f"/api/corpora/{other.id}/cpie/merges/{merge.id}/resolve",
        json={"action": "confirm"},
    )
    assert cross_merge.status_code == 404

    hidden_alias = ProfileAliasDiscovery(
        id=new_id(),
        corpus_id=corpus.id,
        snapshot_id=snapshot_id,
        surface_nfc="скрытый",
        proposed_participant_id=people["Анна"].id,
        miner="invented",
        evidence_message_ids=[],
        speaker_ids=[people["Борис"].id],
        day_count=1,
        status="pending",
        created_at=datetime.now(UTC),
    )
    hidden_merge = IdentityMergeCandidate(
        id=new_id(),
        corpus_id=corpus.id,
        snapshot_id=snapshot_id,
        participant_a_id=people["Анна"].id,
        participant_b_id=people["Алексей"].id,
        score=0.4,
        channels_json={},
        status="pending",
        created_at=datetime.now(UTC),
    )
    db_session.add_all(
        [
            hidden_alias,
            hidden_merge,
            PersonProfileSettings(
                id=new_id(),
                corpus_id=corpus.id,
                participant_id=people["Анна"].id,
                profile_off=True,
                local_portrait_llm=False,
                updated_at=datetime.now(UTC),
            ),
        ]
    )
    db_session.commit()
    hidden_alias_resp = client.post(
        f"/api/corpora/{corpus.id}/cpie/aliases/{hidden_alias.id}/resolve",
        json={"action": "confirm"},
    )
    assert hidden_alias_resp.status_code == 409
    hidden_merge_resp = client.post(
        f"/api/corpora/{corpus.id}/cpie/merges/{hidden_merge.id}/resolve",
        json={"action": "reject"},
    )
    assert hidden_merge_resp.status_code == 409
