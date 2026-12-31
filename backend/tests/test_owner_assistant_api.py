from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from owner_archive import Chat, latest_snapshot, people, small_chat
from sqlalchemy.orm import Session

from prometheus_observatory.api import router
from prometheus_observatory.database import get_session
from prometheus_observatory.schemas import OwnerReportRead


def _client(session: Session) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: session
    return TestClient(app)


def test_assistant_routes(db_session: Session, tmp_path: Path) -> None:
    chat = small_chat()
    chat.say(9, 1, name="HelperBot")
    corpus_id = chat.store(db_session, tmp_path)
    ids = people(db_session, corpus_id)
    client = _client(db_session)
    base = f"/api/corpora/{corpus_id}/assistant"

    missing = client.get(f"{base}/profile")
    assert missing.status_code == 404
    detail = missing.json()["detail"]
    assert detail["code"] == "assistant_profile_missing"
    assert detail["suggested_ignored"] == [{"participant_id": ids[9], "display_name": "HelperBot"}]
    for response in (
        client.get(f"{base}/report"),
        client.post(f"{base}/goals", json={"kind": "helpful"}),
        client.post(f"{base}/steps/plan", json={"goal_id": "x"}),
    ):
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "assistant_profile_missing"

    body = {"participant_id": ids[1], "ignored_participant_ids": [ids[9]], "timezone": "UTC"}
    assert client.put(f"{base}/profile", json=body).status_code == 200
    assert client.get(f"{base}/profile").json()["participant_id"] == ids[1]

    report = client.get(f"{base}/report")
    assert report.status_code == 200
    parsed = OwnerReportRead.model_validate(report.json())
    assert parsed.snapshot_id == latest_snapshot(db_session, corpus_id)
    assert set(report.json()) == set(OwnerReportRead.model_fields)
    etag = report.headers["etag"]
    assert client.get(f"{base}/report", headers={"If-None-Match": etag}).status_code == 304
    client.put(f"{base}/profile", json={**body, "ignored_participant_ids": []})
    assert client.get(f"{base}/report").headers["etag"] != etag

    goal = client.post(f"{base}/goals", json={"kind": "helpful"})
    assert goal.status_code == 201
    goal_id = goal.json()["id"]
    assert client.post(f"{base}/goals", json={"kind": "helpful"}).status_code == 409
    assert [item["id"] for item in client.get(f"{base}/goals").json()] == [goal_id]

    planned = client.post(f"{base}/steps/plan", json={"goal_id": goal_id})
    assert planned.status_code == 200 and len(planned.json()) == 3
    again = client.post(f"{base}/steps/plan", json={"goal_id": goal_id})
    assert again.status_code == 200 and again.json() == planned.json()
    step_id = planned.json()[0]["id"]
    changed = client.patch(f"{base}/steps/{step_id}", json={"note": "заметка"})
    assert changed.json()["note"] == "заметка" and changed.json()["state"] == "proposed"
    cleared = client.patch(f"{base}/steps/{step_id}", json={"note": None})
    assert cleared.json()["note"] is None
    assert client.patch(f"{base}/steps/{step_id}", json={"state": "done"}).status_code == 409
    assert len(client.get(f"{base}/steps", params={"limit": 2}).json()) == 2

    other = small_chat().store(db_session, tmp_path)
    copied = client.post(
        f"/api/corpora/{other}/assistant/copy-from", json={"old_corpus_id": corpus_id}
    )
    assert copied.status_code == 200 and copied.json()["steps"] == 3

    closed = client.patch(f"{base}/goals/{goal_id}", json={"status": "closed"})
    assert closed.json()["status"] == "closed"
    assert client.delete(f"{base}/profile").status_code == 204
    assert client.get(f"{base}/steps").json() == []


def test_assistant_route_errors(db_session: Session, tmp_path: Path) -> None:
    corpus_id = small_chat().store(db_session, tmp_path)
    other = small_chat(901).store(db_session, tmp_path)
    ids, foreign = people(db_session, corpus_id), people(db_session, other)
    client = _client(db_session)
    base = f"/api/corpora/{corpus_id}/assistant"
    assert client.get("/api/corpora/none/assistant/profile").status_code == 404
    assert client.put(f"{base}/profile", json={"participant_id": foreign[1]}).status_code == 404
    assert client.put(f"{base}/profile", json={"participant_id": "a\x00b"}).status_code == 422
    bad_zone = {"participant_id": ids[1], "timezone": "Nowhere/Land"}
    assert client.put(f"{base}/profile", json=bad_zone).status_code == 422
    client.put(f"{base}/profile", json={"participant_id": ids[1]})

    snapshot = latest_snapshot(db_session, other)
    assert client.get(f"{base}/report", params={"snapshot_id": snapshot}).status_code == 404
    assert client.post(f"{base}/goals", json={"kind": "custom"}).status_code == 422
    assert client.post(f"{base}/goals", json={"kind": "power"}).status_code == 422
    goal_id = client.post(f"{base}/goals", json={"kind": "helpful"}).json()["id"]
    elsewhere = f"/api/corpora/{other}/assistant"
    assert (
        client.patch(f"{elsewhere}/goals/{goal_id}", json={"status": "closed"}).status_code == 404
    )
    assert client.patch(f"{base}/goals/{goal_id}", json={"status": "active"}).status_code == 409
    step_id = client.post(f"{base}/steps/plan", json={"goal_id": goal_id}).json()[0]["id"]
    assert client.patch(f"{elsewhere}/steps/{step_id}", json={"note": "x"}).status_code == 404
    pick = {"chosen_participant_id": foreign[2]}
    assert client.patch(f"{base}/steps/{step_id}", json=pick).status_code == 404
    assert client.get(f"{base}/steps", params={"limit": 0}).status_code == 422
    assert client.get(f"{base}/steps", params={"limit": 101}).status_code == 422
    assert client.get(f"{base}/steps", params={"limit": 10**30}).status_code == 422


def test_report_of_an_archive_without_messages(db_session: Session, tmp_path: Path) -> None:
    chat = Chat()
    chat.say(1, 0, type="service", action="create_group")
    corpus_id = chat.store(db_session, tmp_path)
    client = _client(db_session)
    base = f"/api/corpora/{corpus_id}/assistant"
    ids = people(db_session, corpus_id)
    assert client.put(f"{base}/profile", json={"participant_id": ids[1]}).status_code == 200
    report = OwnerReportRead.model_validate(client.get(f"{base}/report").json())
    assert report.archive_last_message_at is None
    goal_id = client.post(f"{base}/goals", json={"kind": "welcome_people"}).json()["id"]
    assert len(client.post(f"{base}/steps/plan", json={"goal_id": goal_id}).json()) == 3
