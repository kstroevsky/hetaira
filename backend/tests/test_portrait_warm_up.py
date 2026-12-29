from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker

from prometheus_observatory import main
from prometheus_observatory.config import get_settings
from prometheus_observatory.database import Base, create_configured_engine, get_session
from prometheus_observatory.importers.service import ImportInterrupted, ImportService
from prometheus_observatory.models import (
    Corpus,
    CorpusSnapshot,
    ImportRun,
    SnapshotReadCache,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.portrait_warm_up import portrait_warm_up
from prometheus_observatory.portraits import PortraitService
from prometheus_observatory.read_cache import clear_all_read_caches, flush_pending_l2_writes

SECRET_TEXT = "Секретная реплика про план"
SECRET_NAME = "Аглая Тестовая"
WAIT_S = 10.0


@pytest.fixture
def engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    settings = get_settings()
    monkeypatch.setattr(settings, "warm_up_portraits", True)
    monkeypatch.setattr(settings, "object_store", tmp_path / "objects")
    configured = create_configured_engine(f"sqlite:///{tmp_path / 'warm-up.db'}")
    Base.metadata.create_all(configured)
    clear_all_read_caches()
    yield configured
    assert portrait_warm_up.stop(timeout=WAIT_S)
    flush_pending_l2_writes()
    clear_all_read_caches()
    configured.dispose()


@pytest.fixture
def factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@pytest.fixture
def client(factory: sessionmaker[Session]) -> Iterator[TestClient]:
    def _override_session():
        with factory() as session:
            yield session

    main.app.dependency_overrides[get_session] = _override_session
    # Not entered as a context manager, so the lifespan never touches the configured database.
    yield TestClient(main.app)
    main.app.dependency_overrides.pop(get_session, None)


class PortraitProbe:
    """Records every real calculation; can hold it open or make it fail."""

    def __init__(self, original: Callable) -> None:
        self.original = original
        self.calls: list[tuple[str, str]] = []
        self.arguments: list[dict] = []
        self.threads: list[str] = []
        self.started = threading.Event()
        self.release = threading.Event()
        self.release.set()
        self.error: Exception | None = None
        self.active = 0
        self.max_active = 0
        self.lock = threading.Lock()

    def run(self, service: PortraitService, corpus_id: str, snapshot: CorpusSnapshot, **kwargs):
        with self.lock:
            self.calls.append((corpus_id, snapshot.id))
            self.arguments.append(kwargs)
            self.threads.append(threading.current_thread().name)
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        self.started.set()
        try:
            assert self.release.wait(WAIT_S)
            if self.error is not None:
                raise self.error
            return self.original(service, corpus_id, snapshot, **kwargs)
        finally:
            with self.lock:
                self.active -= 1


@pytest.fixture
def probe(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> Iterator[PortraitProbe]:
    recorded = PortraitProbe(PortraitService._compute_group_portrait)
    monkeypatch.setattr(
        PortraitService,
        "_compute_group_portrait",
        lambda service, corpus_id, snapshot, **kwargs: recorded.run(
            service, corpus_id, snapshot, **kwargs
        ),
    )
    yield recorded
    recorded.release.set()
    assert portrait_warm_up.wait_until_idle(WAIT_S)


def _add_corpus(factory: sessionmaker[Session], name: str = "Синтетика") -> str:
    with factory() as session:
        corpus = Corpus(name=name, language="ru", source_type="telegram")
        session.add(corpus)
        session.commit()
        return corpus.id


def _export(chat: str = "a", count: int = 6) -> bytes:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    messages = [
        {
            "id": index + 1,
            "type": "message",
            "date": (start + timedelta(hours=index)).isoformat(),
            "from": SECRET_NAME if index % 2 else "Борис",
            "from_id": f"user-{index % 2}",
            "text": f"{SECRET_TEXT} {chat} {index}?",
            "reply_to_message_id": index or None,
        }
        for index in range(count)
    ]
    payload = {"id": f"chat-{chat}", "name": f"Чат {chat}", "messages": messages}
    return json.dumps(payload, ensure_ascii=False).encode()


def _import(client: TestClient, corpus_id: str, chat: str = "a", count: int = 6) -> dict:
    response = client.post(
        f"/api/corpora/{corpus_id}/imports/telegram",
        files={"file": ("export.json", _export(chat, count), "application/json")},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _settle() -> None:
    assert portrait_warm_up.wait_until_idle(WAIT_S)
    assert flush_pending_l2_writes()


def _stored(factory: sessionmaker[Session]) -> set[tuple[str, str]]:
    with factory() as session:
        rows = session.execute(
            select(SnapshotReadCache.corpus_id, SnapshotReadCache.snapshot_id).where(
                SnapshotReadCache.namespace == "group-portrait-v1"
            )
        )
        return {(corpus_id, snapshot_id) for corpus_id, snapshot_id in rows}


def test_import_prepares_the_portrait_that_the_overview_requests(client, factory, probe) -> None:
    corpus_id = _add_corpus(factory)
    result = _import(client, corpus_id)
    _settle()

    assert probe.calls == [(corpus_id, result["snapshot_id"])]
    assert probe.threads == ["hetaira-portrait-warm-up"]
    assert _stored(factory) == {(corpus_id, result["snapshot_id"])}

    response = client.get(f"/api/corpora/{corpus_id}/group-portrait")
    assert response.status_code == 200
    assert len(probe.calls) == 1, "the overview must reuse the prepared result"

    clear_all_read_caches()
    again = client.get(f"/api/corpora/{corpus_id}/group-portrait")
    assert again.content == response.content
    assert len(probe.calls) == 1, "the prepared result must survive a restart"


def test_import_response_does_not_wait_and_a_request_joins_the_calculation(
    client, factory, probe
) -> None:
    probe.release.clear()
    corpus_id = _add_corpus(factory)
    _import(client, corpus_id)  # returns while the calculation is still held open
    assert probe.started.wait(WAIT_S)
    assert probe.active == 1

    responses = []
    reader = threading.Thread(
        target=lambda: responses.append(client.get(f"/api/corpora/{corpus_id}/group-portrait"))
    )
    reader.start()
    time.sleep(0.3)
    assert reader.is_alive(), "the request must wait for the calculation already running"
    probe.release.set()
    reader.join(WAIT_S)

    assert responses[0].status_code == 200
    assert len(probe.calls) == 1


def test_merge_import_prepares_the_portrait(client, factory, probe) -> None:
    corpus_id = _add_corpus(factory)
    response = client.post(
        f"/api/corpora/{corpus_id}/imports/merge",
        files=[
            ("files", ("one.json", _export(count=4), "application/json")),
            ("files", ("two.json", _export(count=6), "application/json")),
        ],
    )
    assert response.status_code == 200, response.text
    _settle()
    assert probe.calls == [(corpus_id, response.json()["snapshot_id"])]


def test_resumed_import_prepares_the_portrait(client, factory, probe, tmp_path) -> None:
    corpus_id = _add_corpus(factory)
    source = tmp_path / "export.json"
    source.write_bytes(_export(count=30))
    with factory() as session, source.open("rb") as handle:
        service = ImportService(session)
        service.settings = service.settings.model_copy(update={"import_batch_size": 10})
        with pytest.raises(ImportInterrupted) as interrupted:
            service.import_object(
                session.get(Corpus, corpus_id),
                ContentAddressedStore(get_settings().object_store).put_stream(handle),
                "export.json",
                "application/json",
                "telegram",
                interrupt_after=10,
            )
    response = client.post(f"/api/imports/{interrupted.value.run_id}/resume")
    assert response.status_code == 200, response.text
    _settle()
    assert probe.calls == [(corpus_id, response.json()["snapshot_id"])]


def test_rejected_import_prepares_nothing(client, factory, probe) -> None:
    corpus_id = _add_corpus(factory)
    response = client.post(
        f"/api/corpora/{corpus_id}/imports/merge",
        files=[("files", (name, b"not json", "application/json")) for name in ("a.json", "b.json")],
    )
    missing = client.post(
        "/api/corpora/missing/imports/telegram",
        files={"file": ("export.json", _export(), "application/json")},
    )
    assert response.status_code == 422
    assert missing.status_code == 404
    _settle()
    assert probe.calls == []


def test_failed_warm_up_keeps_the_import_and_logs_no_corpus_content(
    client, factory, probe, caplog
) -> None:
    caplog.set_level(logging.DEBUG, logger="prometheus_observatory.portrait_warm_up")
    corpus_id = _add_corpus(factory, name="Тайный архив")
    probe.error = RuntimeError(f"{SECRET_NAME}: {SECRET_TEXT}")
    result = _import(client, corpus_id)
    _settle()

    with factory() as session:
        run = session.get(ImportRun, result["import_run_id"])
        assert run is not None and run.status == "completed"
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1
    assert "RuntimeError" in caplog.text
    for private in (SECRET_NAME, SECRET_TEXT, "Тайный архив", "Чат a"):
        assert private not in caplog.text

    probe.error = None
    assert client.get(f"/api/corpora/{corpus_id}/group-portrait").status_code == 200
    # The worker is still usable after a failure.
    second = _import(client, corpus_id, count=8)
    _settle()
    assert (corpus_id, second["snapshot_id"]) in _stored(factory)


def test_each_import_prepares_only_its_own_corpus_and_snapshot(client, factory, probe) -> None:
    first, second = _add_corpus(factory, "Первый"), _add_corpus(factory, "Второй")
    old = _import(client, first, "a", 6)
    _settle()
    other = _import(client, second, "b", 10)
    _settle()
    new = _import(client, first, "a", 8)
    _settle()

    expected = [
        (first, old["snapshot_id"]),
        (second, other["snapshot_id"]),
        (first, new["snapshot_id"]),
    ]
    assert probe.calls == expected
    assert _stored(factory) == set(expected)
    shown = {
        corpus_id: client.get(f"/api/corpora/{corpus_id}/group-portrait").json()["snapshot_id"]
        for corpus_id in (first, second)
    }
    assert shown[first] == new["snapshot_id"]
    assert shown[second] == other["snapshot_id"]
    assert len(probe.calls) == 3


def test_warm_ups_never_overlap_and_only_the_newest_waiting_snapshot_runs(
    client, factory, probe
) -> None:
    first, second = _add_corpus(factory, "Первый"), _add_corpus(factory, "Второй")
    probe.release.clear()
    running = _import(client, first, "a", 4)
    assert probe.started.wait(WAIT_S)
    _import(client, second, "b", 4)
    latest = _import(client, second, "b", 6)
    probe.release.set()
    _settle()

    assert probe.calls == [(first, running["snapshot_id"]), (second, latest["snapshot_id"])]
    assert probe.max_active == 1


def test_stop_drops_waiting_work_and_returns_after_its_timeout(client, factory, probe) -> None:
    first, second = _add_corpus(factory, "Первый"), _add_corpus(factory, "Второй")
    probe.release.clear()
    _import(client, first, "a")
    assert probe.started.wait(WAIT_S)
    _import(client, second, "b")

    before = time.monotonic()
    assert portrait_warm_up.stop(timeout=0.1) is False
    assert time.monotonic() - before < 2.0
    probe.release.set()
    _settle()
    assert [corpus_id for corpus_id, _ in probe.calls] == [first]
