"""Every tool is labelled as read-only, and none of them writes to the database."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from mcp_archive import ARCHIVE, EVERY_CALL, import_archive, toolbox_for
from sqlalchemy.orm import Session

from prometheus_observatory.database import create_read_only_engine
from prometheus_observatory.mcp_observatory import ObservatoryMCPServer
from prometheus_observatory.mcp_observatory.tool_schemas import all_tool_definitions
from prometheus_observatory.read_cache import flush_pending_l2_writes

VERSIONS = ["2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"]


@pytest.fixture
def archive(tmp_path: Path) -> Iterator[tuple[Session, str]]:
    session, corpus_id = import_archive(tmp_path, ARCHIVE)
    try:
        yield session, corpus_id
    finally:
        session.close()


def _contents(database: Path) -> list[str]:
    # Through SQL, because fresh writes are in the -wal file and not in the database file.
    with closing(sqlite3.connect(database)) as connection:
        return list(connection.iterdump())


def test_every_tool_is_labelled_as_read_only() -> None:
    for name, tool in all_tool_definitions().items():
        assert tool["annotations"] == {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        }, name
        assert tool["title"].strip(), name


def test_no_tool_writes_to_the_database(archive: tuple[Session, str], tmp_path: Path) -> None:
    session, corpus_id = archive
    session.close()
    database = tmp_path / "questions.db"
    before = _contents(database)
    # Opened as the server opens it: a tool that tried to write would get an error.
    with Session(create_read_only_engine(f"sqlite:///{database}")) as read_only:
        toolbox = toolbox_for(read_only, corpus_id)
        ObservatoryMCPServer(toolbox)
        for name, arguments in EVERY_CALL:
            result = toolbox.call_tool(name, arguments, strict_profile=False)
            assert not result.is_error, (name, result.text)
        assert flush_pending_l2_writes()

    assert {name for name, _arguments in EVERY_CALL} == set(all_tool_definitions())
    assert _contents(database) == before


@pytest.mark.parametrize("version", VERSIONS)
def test_a_client_is_sent_only_the_fields_of_its_version(
    archive: tuple[Session, str], version: str
) -> None:
    server = ObservatoryMCPServer(toolbox_for(*archive))

    def result_of(method: str, params: dict[str, Any]) -> dict[str, Any]:
        response = server.handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        )
        assert response is not None
        result: dict[str, Any] = response["result"]
        return result

    result_of("initialize", {"protocolVersion": version})
    for tool in result_of("tools/list", {})["tools"]:
        assert ("annotations" in tool) is (version >= "2025-03-26")
        assert ("title" in tool) is (version >= "2025-06-18")
