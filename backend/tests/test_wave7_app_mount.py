"""Live FastAPI app mount: tone, profiles, psych, and experimental lab together."""

from __future__ import annotations

import io
import json
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.database import get_session
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.main import create_app
from prometheus_observatory.models import Corpus, Participant
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.schemas_lab import LabCognitiveItem

BASE = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)

LIVE_PREEXISTING_PATHS = (
    "/api/participants/{participant_id}/identity",
    "/api/corpora/{corpus_id}/participants",
    "/api/corpora/{corpus_id}/group-portrait",
    "/api/corpora/{corpus_id}/participants/{participant_id}/portrait",
    "/api/corpora/{corpus_id}/participants/{participant_id}/compare",
    "/api/corpora/{corpus_id}/relationships",
    "/api/corpora/{corpus_id}/experimental-dynamics",
    "/api/corpora/{corpus_id}/linguistic-runs",
    "/api/corpora/{corpus_id}/reasoning-graph",
)

NEW_ROUTER_PATHS = (
    "/api/corpora/{corpus_id}/tone/facts/build",
    "/api/corpora/{corpus_id}/tone/overview",
    "/api/corpora/{corpus_id}/tone/voices",
    "/api/corpora/{corpus_id}/profile-runs",
    "/api/corpora/{corpus_id}/multiplex/runs",
    "/api/corpora/{corpus_id}/multiplex/edges",
    "/api/corpora/{corpus_id}/participants/{participant_id}/profile-settings",
    "/api/corpora/{corpus_id}/psych/settings",
    "/api/corpora/{corpus_id}/psych-runs",
    "/api/corpora/{corpus_id}/experimental-lab/settings",
    "/api/corpora/{corpus_id}/experimental-lab/e1-clinical",
)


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
    rows: list[dict] = []
    people = (("Алексей", "u-alex"), ("Анна", "u-anna"), ("Борис", "u-boris"))
    texts = (
        "Я живу в Казани и я работаю программистом",
        "Я работаю программистом и сегодня проверяю сборку",
        "Короткий вопрос про чертежи мастерской?",
        "Ответ готов, можно продолжать разговор.",
        "Я вчера ходил в мастерскую и долго смотрел на старые чертежи.",
    )
    msg_id = 1
    for day in range(8):
        for index, (name, uid) in enumerate(people):
            when = BASE + timedelta(days=day, minutes=index * 7)
            extra: dict[str, object] = {}
            if msg_id > 1:
                extra["reply_to_message_id"] = msg_id - 1
            rows.append(_msg(msg_id, when, name, uid, texts[(msg_id - 1) % len(texts)], **extra))
            msg_id += 1
    return rows


def _import_json(session: Session, tmp_path: Path, corpus: Corpus, messages: list[dict]) -> str:
    store = ContentAddressedStore(tmp_path / f"store_{corpus.id}")
    payload = {"id": "wave7-glue-chat", "name": "Клуб склейки", "messages": messages}
    obj = store.put_stream(io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8")))
    result = ImportService(session).import_object(
        corpus, obj, "export.json", "application/json", "telegram"
    )
    session.commit()
    return result.snapshot_id


def _live_client(session: Session) -> tuple[object, TestClient]:
    application = create_app()
    application.dependency_overrides[get_session] = lambda: session
    return application, TestClient(application, raise_server_exceptions=False)


def _prepare(
    session: Session, tmp_path: Path
) -> tuple[Corpus, str, dict[str, Participant]]:
    corpus = Corpus(name="Склейка Wave 7", language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(session, tmp_path, corpus, _archive())
    people = {
        row.display_name: row
        for row in session.scalars(select(Participant).where(Participant.corpus_id == corpus.id))
    }
    return corpus, snapshot_id, people


def _iter_api_routes(routes: object) -> list[APIRoute]:
    found: list[APIRoute] = []
    for route in routes:
        if isinstance(route, APIRoute):
            found.append(route)
            continue
        original = getattr(route, "original_router", None)
        nested = getattr(original, "routes", None) if original is not None else None
        if nested is None:
            nested = getattr(route, "routes", None)
        if nested is not None:
            found.extend(_iter_api_routes(nested))
    return found


def _mounted_method_paths(application: object) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for route in _iter_api_routes(application.routes):
        for method in sorted(route.methods or ()):
            if method == "HEAD":
                continue
            pairs.append((method, route.path))
    return pairs


def test_lab_cognitive_item_keeps_register_wire_key() -> None:
    item = LabCognitiveItem.model_validate(
        {"participant_id": "p1", "register": "ty", "indicator_key": "mtld", "state": "shown"}
    )
    dumped = item.model_dump()
    assert dumped["register"] == "ty"
    assert "speech_register" not in dumped
    assert item.speech_register == "ty"


def test_live_app_has_zero_route_collisions_and_clean_openapi() -> None:
    application = create_app()
    pairs = _mounted_method_paths(application)
    counts: dict[tuple[str, str], int] = defaultdict(int)
    for pair in pairs:
        counts[pair] += 1
    collisions = sorted(pair for pair, count in counts.items() if count > 1)
    assert collisions == [], collisions
    schema = application.openapi()
    assert schema["openapi"]
    assert schema["paths"]
    mounted_paths = {path for _method, path in pairs}
    for path in LIVE_PREEXISTING_PATHS + NEW_ROUTER_PATHS:
        assert path in mounted_paths, path
        assert path in schema["paths"], path


def test_live_preexisting_routes_respond_cleanly(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    person = people["Алексей"]
    _application, client = _live_client(db_session)
    params = {"snapshot_id": snapshot_id}
    checks = (
        client.get(f"/api/participants/{person.id}/identity"),
        client.get(f"/api/corpora/{corpus.id}/participants", params=params),
        client.get(f"/api/corpora/{corpus.id}/group-portrait", params=params),
        client.get(
            f"/api/corpora/{corpus.id}/participants/{person.id}/portrait",
            params=params,
        ),
        client.get(
            f"/api/corpora/{corpus.id}/participants/{person.id}/compare",
            params={**params, "dimension": "period"},
        ),
        client.get(f"/api/corpora/{corpus.id}/relationships", params=params),
        client.get(f"/api/corpora/{corpus.id}/experimental-dynamics", params=params),
        client.post(
            f"/api/corpora/{corpus.id}/linguistic-runs",
            json={"snapshot_id": snapshot_id, "include_local_parser": False},
        ),
        client.get(f"/api/corpora/{corpus.id}/reasoning-graph"),
    )
    for response in checks:
        assert response.status_code < 500, response.text
        assert response.status_code in {200, 201, 404, 409, 422}, response.text


def test_live_app_smoke_across_four_mounted_routers(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, people = _prepare(db_session, tmp_path)
    person = people["Алексей"]
    _application, client = _live_client(db_session)
    params = {"snapshot_id": snapshot_id}

    built = client.post(
        f"/api/corpora/{corpus.id}/tone/facts/build",
        json={"snapshot_id": snapshot_id},
    )
    assert built.status_code == 200, built.text
    overview = client.get(f"/api/corpora/{corpus.id}/tone/overview", params=params)
    assert overview.status_code == 200, overview.text
    voices = client.get(f"/api/corpora/{corpus.id}/tone/voices", params=params)
    assert voices.status_code == 200, voices.text

    profile = client.post(
        f"/api/corpora/{corpus.id}/profile-runs",
        json={"snapshot_id": snapshot_id},
    )
    assert profile.status_code == 201, profile.text
    multiplex = client.post(
        f"/api/corpora/{corpus.id}/multiplex/runs",
        json={"snapshot_id": snapshot_id},
    )
    assert multiplex.status_code != 409, multiplex.text
    assert multiplex.status_code == 201, multiplex.text
    edges = client.get(f"/api/corpora/{corpus.id}/multiplex/edges", params=params)
    assert edges.status_code == 200, edges.text
    settings = client.put(
        f"/api/corpora/{corpus.id}/participants/{person.id}/profile-settings",
        json={"profile_off": False, "local_portrait_llm": False},
    )
    assert settings.status_code == 200, settings.text

    psych_settings = client.get(f"/api/corpora/{corpus.id}/psych/settings")
    assert psych_settings.status_code == 200, psych_settings.text
    psych_run = client.post(
        f"/api/corpora/{corpus.id}/psych-runs",
        json={"snapshot_id": snapshot_id},
    )
    assert psych_run.status_code == 200, psych_run.text

    lab_settings = client.get(f"/api/corpora/{corpus.id}/experimental-lab/settings")
    assert lab_settings.status_code == 200, lab_settings.text
    assert lab_settings.json()["lab_enabled"] is False
    clinical = client.get(
        f"/api/corpora/{corpus.id}/experimental-lab/e1-clinical",
        params={**params, "participant_id": person.id},
    )
    assert clinical.status_code == 404, clinical.text

    ranked = client.get(
        f"/api/corpora/{corpus.id}/tone/overview",
        params={**params, "sort": "person"},
    )
    assert ranked.status_code == 422, ranked.text
    profile_ranked = client.get(
        f"/api/corpora/{corpus.id}/profile-runs",
        params={**params, "sort": "activity"},
    )
    assert profile_ranked.status_code == 422, profile_ranked.text
    psych_ranked = client.get(
        f"/api/corpora/{corpus.id}/psych/settings",
        params={"sort": "person"},
    )
    assert psych_ranked.status_code == 422, psych_ranked.text

    foreign = "missing-corpus"
    foreign_calls = (
        client.get(f"/api/corpora/{foreign}/tone/overview", params=params),
        client.post(
            f"/api/corpora/{foreign}/profile-runs",
            json={"snapshot_id": snapshot_id},
        ),
        client.get(f"/api/corpora/{foreign}/psych/settings"),
        client.get(f"/api/corpora/{foreign}/experimental-lab/settings"),
        client.get(
            f"/api/corpora/{foreign}/experimental-lab/e1-clinical",
            params={**params, "participant_id": person.id},
        ),
    )
    for response in foreign_calls:
        assert response.status_code == 404, response.text
