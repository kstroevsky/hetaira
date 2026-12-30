from __future__ import annotations

import json
from collections.abc import Iterator
from io import StringIO
from pathlib import Path
from typing import Any

import pytest
from owner_archive import Chat, latest_snapshot
from sqlalchemy.orm import Session

from prometheus_observatory.database import create_read_only_engine
from prometheus_observatory.mcp_observatory.__main__ import (
    build_arg_parser,
    build_server,
    toolbox_factory,
)
from prometheus_observatory.mcp_observatory.server import (
    ARCHIVE_GONE,
    ARCHIVE_UPDATED,
    ObservatoryMCPServer,
)
from prometheus_observatory.slicing import CorpusSliceService

MODERN = {
    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
    "io.modelcontextprotocol/clientCapabilities": {},
}


class _Client:
    def __init__(self, server: ObservatoryMCPServer, sessionless: bool) -> None:
        self.server = server
        self.sessionless = sessionless
        if not sessionless:
            self.send("initialize", {"protocolVersion": "2025-11-25"})

    def send(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        sent = {**params, "_meta": MODERN} if self.sessionless else params
        response = self.server.handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": method, "params": sent}
        )
        assert response is not None and "result" in response, response
        return response["result"]

    def call(self, name: str, **arguments: Any) -> dict[str, Any]:
        return self.send("tools/call", {"name": name, "arguments": arguments})

    def scope(self) -> dict[str, Any]:
        return self.send("resources/read", {"uri": "hetaira://scope"})


@pytest.fixture
def archive(db_session: Session, tmp_path: Path) -> Iterator[tuple[Chat, str, Session]]:
    chat = Chat()
    chat.say(1, 3, "Обсудили бюджет клуба на весну")
    chat.say(2, 2, "Бюджет клуба подходит всем")
    corpus_id = chat.store(db_session, tmp_path)
    engine = create_read_only_engine(f"sqlite:///{tmp_path / 'test.db'}")
    with Session(engine, expire_on_commit=False) as reader:
        yield chat, corpus_id, reader
    engine.dispose()


def _server(reader: Session, corpus_id: str, *flags: str) -> ObservatoryMCPServer:
    args = build_arg_parser().parse_args(["--corpus-id", corpus_id, *flags])
    return build_server(toolbox_factory(reader, args), args)


def _text(result: dict[str, Any]) -> str:
    return result["content"][0]["text"]


@pytest.mark.parametrize("sessionless", [False, True])
def test_a_new_import_is_followed(
    archive: tuple[Chat, str, Session], db_session: Session, tmp_path: Path, sessionless: bool
) -> None:
    chat, corpus_id, reader = archive
    server = _server(reader, corpus_id, "--follow-latest")
    client = _Client(server, sessionless)
    first = client.call("find_evidence", query="бюджет", mode="exact")
    assert not first["isError"] and ARCHIVE_UPDATED not in _text(first)
    assert server.toolbox.state.get_message("@M1") is not None
    old_toolbox = server.toolbox

    chat.say(3, 0, "Новое сообщение после импорта")
    chat.store(db_session, tmp_path, corpus_id)
    stale = client.call("read_and_check", action="read_context", target="@M1")
    assert stale["isError"] and _text(stale).startswith(ARCHIVE_UPDATED)
    assert server.toolbox is not old_toolbox
    assert server.toolbox.snapshot.id == latest_snapshot(db_session, corpus_id)
    assert server.harness.toolbox is server.toolbox
    assert server.toolbox.profile_config == old_toolbox.profile_config

    later = client.call("inspect_community")
    assert ARCHIVE_UPDATED not in _text(later)

    chat.say(3, 0, "Ещё одно сообщение", minutes=5)
    chat.store(db_session, tmp_path, corpus_id)
    fresh = client.call("inspect_community")
    assert _text(fresh).startswith(ARCHIVE_UPDATED)
    assert fresh["structuredContent"]["note"].startswith(ARCHIVE_UPDATED)


@pytest.mark.parametrize("sessionless", [False, True])
def test_reading_the_scope_follows_too(
    archive: tuple[Chat, str, Session], db_session: Session, tmp_path: Path, sessionless: bool
) -> None:
    chat, corpus_id, reader = archive
    client = _Client(_server(reader, corpus_id, "--follow-latest"), sessionless)
    chat.say(3, 0, "Новое сообщение после импорта")
    chat.store(db_session, tmp_path, corpus_id)
    scope = client.scope()
    payload = json.loads(scope["contents"][0]["text"])
    assert payload["snapshot_id"] == latest_snapshot(db_session, corpus_id)
    assert payload["note"] == ARCHIVE_UPDATED
    if sessionless:
        assert scope["ttlMs"] == 0
    assert _text(client.call("inspect_community")).startswith(ARCHIVE_UPDATED)


@pytest.mark.parametrize("pinned", [False, True])
def test_without_the_option_the_snapshot_stays(
    archive: tuple[Chat, str, Session], db_session: Session, tmp_path: Path, pinned: bool
) -> None:
    chat, corpus_id, reader = archive
    first = latest_snapshot(db_session, corpus_id)
    flags = ("--follow-latest", "--snapshot-id", first) if pinned else ()
    client = _Client(_server(reader, corpus_id, *flags), True)
    chat.say(3, 0, "Новое сообщение после импорта")
    chat.store(db_session, tmp_path, corpus_id)
    assert ARCHIVE_UPDATED not in _text(client.call("inspect_community"))
    scope = client.scope()
    assert json.loads(scope["contents"][0]["text"])["snapshot_id"] == first
    assert scope["ttlMs"] > 0


def _rpc(server: ObservatoryMCPServer, req_id: int, method: str, params: dict[str, Any]) -> dict:
    out = StringIO()
    server._process_raw_line(
        json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}),
        out,
    )
    return json.loads(out.getvalue())


@pytest.mark.parametrize("sessionless", [False, True])
def test_deleted_corpus_answers_clearly_and_keeps_serving(
    archive: tuple[Chat, str, Session], db_session: Session, sessionless: bool
) -> None:
    _chat, corpus_id, reader = archive
    server = _server(reader, corpus_id, "--follow-latest")
    if not sessionless:
        opened = _rpc(server, 1, "initialize", {"protocolVersion": "2025-11-25"})
        assert "result" in opened
    meta = {"_meta": MODERN} if sessionless else {}
    first = _rpc(
        server,
        2,
        "tools/call",
        {"name": "inspect_community", "arguments": {}, **meta},
    )
    assert "result" in first and not first["result"]["isError"]

    CorpusSliceService(db_session).delete_corpus(corpus_id, confirm=True)
    db_session.commit()

    missing = _rpc(
        server,
        3,
        "tools/call",
        {"name": "inspect_community", "arguments": {}, **meta},
    )
    assert "error" in missing
    assert missing["error"]["message"] == ARCHIVE_GONE
    again = _rpc(server, 4, "resources/read", {"uri": "hetaira://scope", **meta})
    assert again["error"]["message"] == ARCHIVE_GONE
    later = _rpc(
        server,
        5,
        "tools/call",
        {"name": "inspect_community", "arguments": {}, **meta},
    )
    assert later["error"]["message"] == ARCHIVE_GONE
