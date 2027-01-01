from __future__ import annotations

import io
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from prometheus_observatory.api_lab import router
from prometheus_observatory.database import get_session
from prometheus_observatory.experimental_lab.e4_rankings import ARCHETYPE_KEYS
from prometheus_observatory.experimental_lab.gate import CONSENT_TEXT_VERSION
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.models import (
    Conversation,
    Corpus,
    Message,
    Participant,
    SnapshotMessageRevision,
)
from prometheus_observatory.models_profiles import LabClinicalWindow
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.schemas_lab import LabSettingsRead

BANNED_TOKENS = re.compile(
    r"\bdiagnosis\b|\biq_score\b|\bsuicide[-_ ]?risk\b|\bsuicide\b",
    re.IGNORECASE,
)

OTHER_LAB_ROUTES = (
    ("PUT", "/settings"),
    ("POST", "/runs"),
    ("GET", "/runs"),
    ("GET", "/runs/latest"),
    ("DELETE", "/derived"),
    ("GET", "/e1-clinical"),
    ("GET", "/e2-cognitive"),
    ("GET", "/e3-sensitivity"),
    ("GET", "/e4-rankings"),
    ("POST", "/frontier/runs"),
    ("GET", "/frontier/csd"),
    ("GET", "/frontier/bradley-terry"),
    ("GET", "/frontier/archetypes"),
    ("GET", "/frontier/signed-balance"),
)


def _client(session: Session) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: session
    return TestClient(app)


def _import_json(
    session: Session,
    tmp_path: Path,
    corpus: Corpus,
    messages: list[dict],
    *,
    chat_id: str = "lab-api-chat",
) -> str:
    store = ContentAddressedStore(tmp_path / f"store_{corpus.id}_{chat_id}")
    payload = {"id": chat_id, "name": "Лаборатория API", "messages": messages}
    obj = store.put_stream(io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8")))
    result = ImportService(session).import_object(
        corpus, obj, "export.json", "application/json", "telegram"
    )
    session.commit()
    return result.snapshot_id


def _msg(msg_id: int, when: datetime, name: str | None, uid: str | None, text: str) -> dict:
    return {
        "id": msg_id,
        "type": "message",
        "date": when.isoformat(),
        "from": name,
        "from_id": uid,
        "text": text,
    }


def _archive(days: int = 8) -> list[dict]:
    base = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    rows: list[dict] = []
    msg_id = 1
    for day in range(days):
        when = base + timedelta(days=day)
        rows.append(_msg(msg_id, when, "Анна", "u1", "Я всегда думаю об этом вечером."))
        msg_id += 1
        rows.append(
            _msg(msg_id, when + timedelta(minutes=5), "Борис", "u2", "Мне спокойно и ясно.")
        )
        msg_id += 1
        rows.append(
            _msg(
                msg_id,
                when + timedelta(minutes=9),
                "Deleted Account",
                None,
                "Реплика удалённого аккаунта всегда здесь.",
            )
        )
        msg_id += 1
    return rows


def _enable_body(**flags: bool) -> dict:
    body: dict = {
        "lab_enabled": True,
        "consent_box_signals_not_diagnoses": True,
        "consent_box_competing_explanations": True,
        "consent_box_default_off_and_erasable": True,
        "consent_box_isolated_from_portraits": True,
        "consent_text_version": CONSENT_TEXT_VERSION,
        "consented_at": datetime(2024, 3, 1, tzinfo=UTC).isoformat(),
        "clinical_signals": True,
        "cognitive_complexity": True,
        "sensitivity_triggers": True,
        "comparative_rankings": True,
        "csd_patterns": True,
        "bradley_terry": True,
        "cutler_breiman": True,
        "signed_balance": True,
    }
    body.update(flags)
    return body


def _base(corpus_id: str) -> str:
    return f"/api/corpora/{corpus_id}/experimental-lab"


def _person(session: Session, corpus_id: str, name: str) -> Participant:
    person = session.scalar(
        select(Participant).where(
            Participant.corpus_id == corpus_id, Participant.display_name == name
        )
    )
    assert person is not None
    return person


def _assert_clean(payload: object) -> None:
    encoded = json.dumps(payload, ensure_ascii=False)
    assert BANNED_TOKENS.search(encoded) is None
    lowered = encoded.casefold()
    for key in ("diagnosis", "iq_score", "suicide_risk"):
        assert f'"{key}"' not in lowered


def _call_other(
    client: TestClient,
    corpus_id: str,
    method: str,
    suffix: str,
    *,
    snapshot_id: str | None = None,
    participant_id: str | None = None,
) -> object:
    path = f"{_base(corpus_id)}{suffix}"
    params: dict[str, str] = {}
    if snapshot_id is not None:
        params["snapshot_id"] = snapshot_id
    if participant_id is not None:
        params["participant_id"] = participant_id
    if method == "GET":
        return client.get(path, params=params)
    if method == "PUT":
        return client.put(path, json={"lab_enabled": False})
    if method == "DELETE":
        return client.delete(path, params=params)
    body = {"snapshot_id": snapshot_id or "missing-snapshot"}
    return client.post(path, json=body)


def test_default_off_settings_probe_and_every_other_route_404(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Лаб API выкл")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(db_session, tmp_path, corpus, _archive())
    client = _client(db_session)
    probe = client.get(f"{_base(corpus.id)}/settings")
    assert probe.status_code == 200
    parsed = LabSettingsRead.model_validate(probe.json())
    assert parsed.lab_enabled is False
    assert parsed.clinical_signals is False
    _assert_clean(probe.json())
    person = _person(db_session, corpus.id, "Анна")
    for method, suffix in OTHER_LAB_ROUTES:
        if method == "PUT":
            continue
        response = _call_other(
            client,
            corpus.id,
            method,
            suffix,
            snapshot_id=snapshot_id,
            participant_id=person.id,
        )
        if method == "DELETE" and suffix == "/derived":
            assert response.status_code == 200, suffix
            continue
        assert response.status_code == 404, suffix
    alias = client.get(
        f"{_base(corpus.id)}/participants/{person.id}/clinical",
        params={"snapshot_id": snapshot_id},
    )
    assert alias.status_code == 404


def test_partial_consent_is_422_and_full_consent_enables(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Лаб API согласие")
    db_session.add(corpus)
    db_session.commit()
    _import_json(db_session, tmp_path, corpus, _archive(2))
    client = _client(db_session)
    partial = _enable_body()
    partial["consent_box_isolated_from_portraits"] = False
    refused = client.put(f"{_base(corpus.id)}/settings", json=partial)
    assert refused.status_code == 422
    missing_version = _enable_body()
    missing_version.pop("consent_text_version")
    refused_version = client.put(f"{_base(corpus.id)}/settings", json=missing_version)
    assert refused_version.status_code == 422
    blank_version = _enable_body()
    blank_version["consent_text_version"] = "   "
    refused_blank = client.put(f"{_base(corpus.id)}/settings", json=blank_version)
    assert refused_blank.status_code == 422
    enabled = client.put(f"{_base(corpus.id)}/settings", json=_enable_body())
    assert enabled.status_code == 200
    assert enabled.json()["lab_enabled"] is True
    _assert_clean(enabled.json())
    disabled = client.put(f"{_base(corpus.id)}/settings", json={"lab_enabled": False})
    assert disabled.status_code == 200
    assert disabled.json()["lab_enabled"] is False


def test_submodule_toggle_off_is_404_while_enabled_reads_200(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Лаб API флаги")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(db_session, tmp_path, corpus, _archive())
    client = _client(db_session)
    enabled = client.put(
        f"{_base(corpus.id)}/settings",
        json=_enable_body(clinical_signals=False, csd_patterns=False),
    )
    assert enabled.status_code == 200
    run = client.post(f"{_base(corpus.id)}/runs", json={"snapshot_id": snapshot_id})
    assert run.status_code == 200
    frontier = client.post(
        f"{_base(corpus.id)}/frontier/runs", json={"snapshot_id": snapshot_id}
    )
    assert frontier.status_code == 200
    person = _person(db_session, corpus.id, "Анна")
    params = {"snapshot_id": snapshot_id, "participant_id": person.id}
    assert client.get(f"{_base(corpus.id)}/e1-clinical", params=params).status_code == 404
    assert client.get(f"{_base(corpus.id)}/frontier/csd", params=params).status_code == 404
    cognitive = client.get(f"{_base(corpus.id)}/e2-cognitive", params=params)
    assert cognitive.status_code == 200
    _assert_clean(cognitive.json())
    sensitivity = client.get(f"{_base(corpus.id)}/e3-sensitivity", params=params)
    assert sensitivity.status_code == 200
    rankings = client.get(
        f"{_base(corpus.id)}/e4-rankings",
        params={"snapshot_id": snapshot_id, "archetype_key": ARCHETYPE_KEYS[0]},
    )
    assert rankings.status_code == 200
    board = client.get(
        f"{_base(corpus.id)}/frontier/bradley-terry", params={"snapshot_id": snapshot_id}
    )
    assert board.status_code == 200
    archetypes = client.get(
        f"{_base(corpus.id)}/frontier/archetypes", params={"snapshot_id": snapshot_id}
    )
    assert archetypes.status_code == 200
    balance = client.get(
        f"{_base(corpus.id)}/frontier/signed-balance", params={"snapshot_id": snapshot_id}
    )
    assert balance.status_code == 200


def test_disable_after_run_immediately_404s_reads(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Лаб API отзыв")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(db_session, tmp_path, corpus, _archive())
    client = _client(db_session)
    assert client.put(f"{_base(corpus.id)}/settings", json=_enable_body()).status_code == 200
    assert (
        client.post(f"{_base(corpus.id)}/runs", json={"snapshot_id": snapshot_id}).status_code
        == 200
    )
    remaining = list(
        db_session.scalars(
            select(LabClinicalWindow).where(LabClinicalWindow.corpus_id == corpus.id)
        )
    )
    assert remaining
    disabled = client.put(f"{_base(corpus.id)}/settings", json={"lab_enabled": False})
    assert disabled.status_code == 200
    person = _person(db_session, corpus.id, "Анна")
    params = {"snapshot_id": snapshot_id, "participant_id": person.id}
    latest = client.get(f"{_base(corpus.id)}/runs", params={"snapshot_id": snapshot_id})
    assert latest.status_code == 404
    assert client.get(f"{_base(corpus.id)}/e1-clinical", params=params).status_code == 404
    still = list(
        db_session.scalars(
            select(LabClinicalWindow).where(LabClinicalWindow.corpus_id == corpus.id)
        )
    )
    assert still


def test_wave4_and_frontier_happy_paths(db_session: Session, tmp_path: Path) -> None:
    corpus = Corpus(name="Лаб API счастливый")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(db_session, tmp_path, corpus, _archive())
    client = _client(db_session)
    assert client.put(f"{_base(corpus.id)}/settings", json=_enable_body()).status_code == 200
    wave4 = client.post(f"{_base(corpus.id)}/runs", json={"snapshot_id": snapshot_id})
    assert wave4.status_code == 200
    latest = client.get(f"{_base(corpus.id)}/runs", params={"snapshot_id": snapshot_id})
    assert latest.status_code == 200
    person = _person(db_session, corpus.id, "Анна")
    params = {"snapshot_id": snapshot_id, "participant_id": person.id}
    wave4_items: dict[str, list] = {}
    for suffix in ("/e1-clinical", "/e2-cognitive", "/e3-sensitivity"):
        response = client.get(f"{_base(corpus.id)}{suffix}", params=params)
        assert response.status_code == 200, suffix
        _assert_clean(response.json())
        wave4_items[suffix] = response.json()["items"]
        assert wave4_items[suffix], suffix
    rankings = client.get(
        f"{_base(corpus.id)}/e4-rankings",
        params={"snapshot_id": snapshot_id, "archetype_key": ARCHETYPE_KEYS[0]},
    )
    assert rankings.status_code == 200
    _assert_clean(rankings.json())
    wave4_items["/e4-rankings"] = rankings.json()["items"]
    frontier = client.post(
        f"{_base(corpus.id)}/frontier/runs", json={"snapshot_id": snapshot_id}
    )
    assert frontier.status_code == 200
    for suffix in ("/e1-clinical", "/e2-cognitive", "/e3-sensitivity"):
        survived = client.get(f"{_base(corpus.id)}{suffix}", params=params)
        assert survived.status_code == 200, suffix
        assert survived.json()["items"] == wave4_items[suffix], suffix
        assert survived.json()["items"], suffix
    survived_rankings = client.get(
        f"{_base(corpus.id)}/e4-rankings",
        params={"snapshot_id": snapshot_id, "archetype_key": ARCHETYPE_KEYS[0]},
    )
    assert survived_rankings.status_code == 200
    assert survived_rankings.json()["items"] == wave4_items["/e4-rankings"]
    csd = client.get(f"{_base(corpus.id)}/frontier/csd", params=params)
    assert csd.status_code == 200
    _assert_clean(csd.json())
    for suffix in (
        "/frontier/bradley-terry",
        "/frontier/archetypes",
        "/frontier/signed-balance",
    ):
        response = client.get(
            f"{_base(corpus.id)}{suffix}", params={"snapshot_id": snapshot_id}
        )
        assert response.status_code == 200, suffix
        _assert_clean(response.json())


def test_remaining_frontier_toggles_off_are_404(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Лаб API фронтир флаги")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(db_session, tmp_path, corpus, _archive())
    client = _client(db_session)
    enabled = client.put(
        f"{_base(corpus.id)}/settings",
        json=_enable_body(
            cognitive_complexity=False,
            sensitivity_triggers=False,
            comparative_rankings=False,
            bradley_terry=False,
            cutler_breiman=False,
            signed_balance=False,
        ),
    )
    assert enabled.status_code == 200
    assert (
        client.post(f"{_base(corpus.id)}/runs", json={"snapshot_id": snapshot_id}).status_code
        == 200
    )
    assert (
        client.post(
            f"{_base(corpus.id)}/frontier/runs", json={"snapshot_id": snapshot_id}
        ).status_code
        == 200
    )
    person = _person(db_session, corpus.id, "Анна")
    params = {"snapshot_id": snapshot_id, "participant_id": person.id}
    assert client.get(f"{_base(corpus.id)}/e1-clinical", params=params).status_code == 200
    assert client.get(f"{_base(corpus.id)}/frontier/csd", params=params).status_code == 200
    assert client.get(f"{_base(corpus.id)}/e2-cognitive", params=params).status_code == 404
    assert client.get(f"{_base(corpus.id)}/e3-sensitivity", params=params).status_code == 404
    rankings = client.get(
        f"{_base(corpus.id)}/e4-rankings", params={"snapshot_id": snapshot_id}
    )
    assert rankings.status_code == 404
    for suffix in (
        "/frontier/bradley-terry",
        "/frontier/archetypes",
        "/frontier/signed-balance",
    ):
        response = client.get(
            f"{_base(corpus.id)}{suffix}", params={"snapshot_id": snapshot_id}
        )
        assert response.status_code == 404, suffix


def test_foreign_corpus_and_snapshot_are_404(db_session: Session, tmp_path: Path) -> None:
    corpus = Corpus(name="Лаб API свой")
    other = Corpus(name="Лаб API чужой")
    db_session.add_all([corpus, other])
    db_session.commit()
    snapshot_id = _import_json(db_session, tmp_path, corpus, _archive(), chat_id="own")
    foreign_snapshot = _import_json(
        db_session, tmp_path, other, _archive(3), chat_id="foreign"
    )
    client = _client(db_session)
    missing = client.get("/api/corpora/missing-corpus/experimental-lab/settings")
    assert missing.status_code == 404
    assert client.put(f"{_base(corpus.id)}/settings", json=_enable_body()).status_code == 200
    assert (
        client.post(f"{_base(corpus.id)}/runs", json={"snapshot_id": snapshot_id}).status_code
        == 200
    )
    person = _person(db_session, corpus.id, "Анна")
    foreign_corpus_read = client.get(
        f"{_base(other.id)}/e1-clinical",
        params={"snapshot_id": snapshot_id, "participant_id": person.id},
    )
    assert foreign_corpus_read.status_code == 404
    foreign_snapshot_read = client.get(
        f"{_base(corpus.id)}/e1-clinical",
        params={"snapshot_id": foreign_snapshot, "participant_id": person.id},
    )
    assert foreign_snapshot_read.status_code == 404
    foreign_run = client.post(
        f"{_base(corpus.id)}/runs", json={"snapshot_id": foreign_snapshot}
    )
    assert foreign_run.status_code == 404


def test_profile_off_and_unresolved_sender_are_hidden(
    db_session: Session, tmp_path: Path
) -> None:
    from prometheus_observatory.models import PersonProfileSettings, new_id, now_utc

    corpus = Corpus(name="Лаб API скрытие")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(db_session, tmp_path, corpus, _archive())
    client = _client(db_session)
    assert client.put(f"{_base(corpus.id)}/settings", json=_enable_body()).status_code == 200
    assert (
        client.post(f"{_base(corpus.id)}/runs", json={"snapshot_id": snapshot_id}).status_code
        == 200
    )
    assert (
        client.post(
            f"{_base(corpus.id)}/frontier/runs", json={"snapshot_id": snapshot_id}
        ).status_code
        == 200
    )
    null_sender_count = db_session.scalar(
        select(func.count())
        .select_from(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(
            SnapshotMessageRevision,
            SnapshotMessageRevision.message_id == Message.id,
        )
        .where(
            Conversation.corpus_id == corpus.id,
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            Message.sender_id.is_(None),
        )
    )
    assert null_sender_count is not None and null_sender_count > 0
    anna = _person(db_session, corpus.id, "Анна")
    db_session.add(
        PersonProfileSettings(
            id=new_id(),
            corpus_id=corpus.id,
            participant_id=anna.id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=now_utc(),
        )
    )
    db_session.commit()
    hidden = client.get(
        f"{_base(corpus.id)}/e1-clinical",
        params={"snapshot_id": snapshot_id, "participant_id": anna.id},
    )
    assert hidden.status_code == 404
    unresolved = db_session.scalar(
        select(Participant).where(
            Participant.corpus_id == corpus.id,
            Participant.display_name == "Deleted Account",
        )
    )
    unresolved_ids = {unresolved.id} if unresolved is not None else set()
    if unresolved is not None:
        blocked = client.get(
            f"{_base(corpus.id)}/e2-cognitive",
            params={"snapshot_id": snapshot_id, "participant_id": unresolved.id},
        )
        assert blocked.status_code == 404
    rankings = client.get(
        f"{_base(corpus.id)}/e4-rankings",
        params={"snapshot_id": snapshot_id, "archetype_key": ARCHETYPE_KEYS[0]},
    )
    assert rankings.status_code == 200
    ranking_ids = {item.get("participant_id") for item in rankings.json()["items"]}
    assert None not in ranking_ids
    assert ranking_ids.isdisjoint(unresolved_ids)
    board = client.get(
        f"{_base(corpus.id)}/frontier/bradley-terry", params={"snapshot_id": snapshot_id}
    )
    assert board.status_code == 200
    board_ids = {item.get("participant_id") for item in board.json()["items"]}
    assert None not in board_ids
    assert board_ids.isdisjoint(unresolved_ids)
    archetypes = client.get(
        f"{_base(corpus.id)}/frontier/archetypes", params={"snapshot_id": snapshot_id}
    )
    assert archetypes.status_code == 200
    archetype_ids = {item.get("participant_id") for item in archetypes.json()["people"]}
    assert None not in archetype_ids
    assert archetype_ids.isdisjoint(unresolved_ids)


def test_plan_convenience_routes_latest_clinical_and_derived(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Лаб API план маршруты")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(db_session, tmp_path, corpus, _archive())
    client = _client(db_session)
    assert client.put(f"{_base(corpus.id)}/settings", json=_enable_body()).status_code == 200
    assert (
        client.post(f"{_base(corpus.id)}/runs", json={"snapshot_id": snapshot_id}).status_code
        == 200
    )
    person = _person(db_session, corpus.id, "Анна")
    latest = client.get(
        f"{_base(corpus.id)}/runs/latest", params={"snapshot_id": snapshot_id}
    )
    assert latest.status_code == 200
    clinical = client.get(
        f"{_base(corpus.id)}/participants/{person.id}/clinical",
        params={"snapshot_id": snapshot_id},
    )
    assert clinical.status_code == 200
    assert clinical.json()["items"]
    wiped = client.delete(
        f"{_base(corpus.id)}/derived", params={"snapshot_id": snapshot_id}
    )
    assert wiped.status_code == 200
    remaining = list(
        db_session.scalars(
            select(LabClinicalWindow).where(LabClinicalWindow.corpus_id == corpus.id)
        )
    )
    assert remaining == []
    missing = client.get(
        f"{_base(corpus.id)}/runs/latest", params={"snapshot_id": snapshot_id}
    )
    assert missing.status_code == 404
    disabled = client.put(f"{_base(corpus.id)}/settings", json={"lab_enabled": False})
    assert disabled.status_code == 200
    assert disabled.json()["consented_at"] is None
    assert (
        client.delete(
            f"{_base(corpus.id)}/derived", params={"snapshot_id": snapshot_id}
        ).status_code
        == 200
    )
    reenable = client.put(
        f"{_base(corpus.id)}/settings",
        json={"lab_enabled": True, "consent_text_version": CONSENT_TEXT_VERSION},
    )
    assert reenable.status_code == 422
    coerced = client.put(
        f"{_base(corpus.id)}/settings",
        json={"lab_enabled": "yes"},
    )
    assert coerced.status_code == 422
