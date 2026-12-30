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
from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session, sessionmaker

from prometheus_observatory import main
from prometheus_observatory import portrait_warm_up as portrait_warm_up_module
from prometheus_observatory.config import get_settings
from prometheus_observatory.database import Base, create_configured_engine, get_session
from prometheus_observatory.importers.service import ImportInterrupted, ImportService
from prometheus_observatory.models import (
    Corpus,
    CorpusReadEpoch,
    CorpusSnapshot,
    ImportRun,
    Participant,
    SnapshotReadCache,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.portrait_warm_up import portrait_warm_up
from prometheus_observatory.portraits import PortraitService
from prometheus_observatory.read_cache import (
    SNAPSHOT_CONTEXT_CACHE,
    clear_all_read_caches,
    flush_pending_l2_writes,
)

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


@pytest.fixture
def start_app(
    engine: Engine,
    factory: sessionmaker[Session],
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> Callable[[], TestClient]:
    """Return an app whose lifespan runs against the temporary database."""
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(main, "SessionLocal", factory)
    return lambda: TestClient(main.app)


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
        self.failing_corpus_id: str | None = None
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
            if corpus_id == self.failing_corpus_id:
                raise RuntimeError("synthetic failure")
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
                SnapshotReadCache.namespace == "group-portrait-v2"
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


def test_start_up_prepares_the_latest_snapshot_of_every_corpus_most_recently_used_first(
    client, factory, probe, start_app, monkeypatch
) -> None:
    monkeypatch.setattr(get_settings(), "warm_up_portraits", False)
    used, newer = _add_corpus(factory, "Используемый"), _add_corpus(factory, "Новый")
    _import(client, used, "a", 4)
    latest = _import(client, used, "a", 6)
    other = _import(client, newer, "b", 6)
    with factory() as session:
        session.execute(
            update(CorpusReadEpoch)
            .where(CorpusReadEpoch.corpus_id == used)
            .values(updated_at=datetime.now(UTC) + timedelta(minutes=1))
        )
        session.commit()
    assert probe.calls == []

    monkeypatch.setattr(get_settings(), "warm_up_portraits", True)
    with start_app():
        _settle()
    assert probe.calls == [(used, latest["snapshot_id"]), (newer, other["snapshot_id"])]
    assert _stored(factory) == set(probe.calls)
    assert probe.max_active == 1
    # The first opening uses the default window, without a split date or a lens.
    assert probe.arguments[0]["split_at"] is None
    assert probe.arguments[0]["lens"] is None
    assert probe.arguments[0]["censor_hours"] == 24.0


def test_start_up_counts_viewing_a_corpus_as_using_it(
    client, factory, probe, start_app, monkeypatch
) -> None:
    monkeypatch.setattr(get_settings(), "warm_up_portraits", False)
    viewed, imported = _add_corpus(factory, "Первый"), _add_corpus(factory, "Второй")
    snapshot_id = _import(client, viewed, "a", 6)["snapshot_id"]
    _import(client, imported, "b", 6)
    assert client.get(f"/api/corpora/{viewed}/group-portrait?lens=social").status_code == 200
    assert flush_pending_l2_writes()
    probe.calls.clear()

    monkeypatch.setattr(get_settings(), "warm_up_portraits", True)
    with start_app():
        _settle()
    assert probe.calls[0] == (viewed, snapshot_id)


def _import_quietly(
    client: TestClient, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch, count: int
) -> list[tuple[str, str]]:
    """Import `count` corpora without preparing them; the most recently used one comes first."""
    monkeypatch.setattr(get_settings(), "warm_up_portraits", False)
    targets = []
    for index in range(count):
        corpus_id = _add_corpus(factory, f"Архив {index}")
        result = _import(client, corpus_id, f"chat{index}", 4 + index)
        targets.insert(0, (corpus_id, result["snapshot_id"]))
    monkeypatch.setattr(get_settings(), "warm_up_portraits", True)
    return targets


def test_a_new_import_is_prepared_before_the_rest_of_the_start_up_queue(
    client, factory, probe, start_app, monkeypatch
) -> None:
    recent, middle, oldest = _import_quietly(client, factory, monkeypatch, 3)
    probe.release.clear()
    with start_app():
        assert probe.started.wait(WAIT_S)
        renewed = _import(client, oldest[0], "chat0", 9)
        probe.release.set()
        _settle()
    assert probe.calls == [recent, (oldest[0], renewed["snapshot_id"]), middle]


def _corpora_with_messages_in_memory() -> set[str]:
    return {key[2] for key in SNAPSHOT_CONTEXT_CACHE.current_keys()}


def test_start_up_keeps_messages_in_memory_only_for_the_most_recently_used_corpus(
    client, factory, probe, start_app, monkeypatch
) -> None:
    targets = _import_quietly(client, factory, monkeypatch, 3)
    with start_app():
        _settle()
    assert _stored(factory) == set(targets)
    assert _corpora_with_messages_in_memory() == {targets[0][0]}


def test_start_up_does_not_release_messages_that_a_reader_already_loaded(
    client, factory, probe, start_app, monkeypatch
) -> None:
    targets = _import_quietly(client, factory, monkeypatch, 3)
    recent, opened = targets[0][0], targets[2][0]
    probe.release.clear()
    with start_app():
        assert probe.started.wait(WAIT_S)
        with factory() as session:
            participant_id = session.scalar(
                select(Participant.id).where(Participant.corpus_id == opened).limit(1)
            )
        portrait = client.get(f"/api/corpora/{opened}/participants/{participant_id}/portrait")
        assert portrait.status_code == 200
        probe.release.set()
        _settle()
    assert _corpora_with_messages_in_memory() == {recent, opened}


def test_one_failing_corpus_does_not_stop_the_others_at_start_up(
    client, factory, probe, start_app, monkeypatch, caplog
) -> None:
    targets = _import_quietly(client, factory, monkeypatch, 3)
    probe.failing_corpus_id = targets[0][0]
    with start_app():
        _settle()
    assert probe.calls == targets
    assert _stored(factory) == set(targets[1:])
    failures = [r for r in caplog.records if "warm-up failed" in r.getMessage()]
    assert len(failures) == 1
    assert targets[0][0] in failures[0].getMessage()


def test_shutdown_drops_the_rest_of_the_start_up_queue(
    client, factory, probe, start_app, monkeypatch
) -> None:
    targets = _import_quietly(client, factory, monkeypatch, 3)
    probe.release.clear()
    with start_app():
        assert probe.started.wait(WAIT_S)
        threading.Timer(0.2, probe.release.set).start()
    assert probe.calls == targets[:1]
    assert _stored(factory) == set(targets[:1])


def test_shutdown_while_the_corpora_are_being_listed_starts_nothing(
    client, factory, probe, start_app, monkeypatch
) -> None:
    _import_quietly(client, factory, monkeypatch, 2)
    listing, release = threading.Event(), threading.Event()
    original = portrait_warm_up_module.corpus_ids_by_recent_use

    def _slow_listing(session: Session) -> list[str]:
        listing.set()
        assert release.wait(WAIT_S)
        return original(session)

    monkeypatch.setattr(portrait_warm_up_module, "corpus_ids_by_recent_use", _slow_listing)
    with start_app():
        assert listing.wait(WAIT_S)
        threading.Timer(0.2, release.set).start()
    _settle()
    assert probe.calls == []


def test_start_up_does_not_wait_and_shutdown_stops_the_worker(
    client, factory, probe, start_app, monkeypatch
) -> None:
    monkeypatch.setattr(get_settings(), "warm_up_portraits", False)
    corpus_id = _add_corpus(factory)
    result = _import(client, corpus_id)
    monkeypatch.setattr(get_settings(), "warm_up_portraits", True)

    probe.release.clear()
    with start_app() as started:
        assert probe.started.wait(WAIT_S)
        assert started.get("/api/health").status_code == 200
        assert probe.active == 1
        threading.Timer(0.2, probe.release.set).start()
    assert probe.active == 0
    assert "hetaira-portrait-warm-up" not in {t.name for t in threading.enumerate()}
    assert _stored(factory) == {(corpus_id, result["snapshot_id"])}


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


def test_start_up_skips_a_portrait_that_is_already_stored(
    client, factory, probe, start_app
) -> None:
    corpus_id = _add_corpus(factory)
    _import(client, corpus_id)
    _settle()
    assert len(probe.calls) == 1

    clear_all_read_caches()  # a new process starts with an empty memory cache
    with start_app():
        _settle()
    assert len(probe.calls) == 1


def test_start_up_without_an_imported_corpus_is_quiet(factory, probe, start_app, caplog) -> None:
    caplog.set_level(logging.WARNING)
    _add_corpus(factory)
    with start_app():
        _settle()
    assert probe.calls == []
    assert "warm-up" not in caplog.text


def test_warm_up_can_be_switched_off(client, factory, probe, start_app, monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "warm_up_portraits", False)
    corpus_id = _add_corpus(factory)
    _import(client, corpus_id)
    with start_app():
        _settle()
    assert probe.calls == []
