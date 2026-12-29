"""Clients of every protocol version from 2024-11-05 to 2026-07-28 can use the MCP server.

Versions up to 2025-11-25 open with ``initialize`` and keep a session. From 2026-07-28 on there is
no handshake: each request names its version, and nothing may depend on the request before it.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from mcp_archive import ARCHIVE, import_archive, toolbox_for

from prometheus_observatory.mcp_observatory import ObservatoryMCPServer, ObservatoryToolbox

VERSION_KEY = "io.modelcontextprotocol/protocolVersion"
CAPABILITIES_KEY = "io.modelcontextprotocol/clientCapabilities"
SERVER_KEY = "io.modelcontextprotocol/serverInfo"
MODERN = {VERSION_KEY: "2026-07-28", CAPABILITIES_KEY: {}}
ALL_VERSIONS = ["2026-07-28", "2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
ABOUT_ANNA = "Как Анна общалась в феврале 2025?"
ABOUT_BORIS = "Как Борис общался в феврале 2025?"
CHECK_CLAIM = {"action": "check_claim", "target": "Анна написала 3 сообщения."}


@pytest.fixture(scope="module")
def toolbox(tmp_path_factory: pytest.TempPathFactory) -> Iterator[ObservatoryToolbox]:
    session, corpus_id = import_archive(tmp_path_factory.mktemp("protocol"), ARCHIVE)
    try:
        yield toolbox_for(session, corpus_id)
    finally:
        session.close()


@pytest.fixture
def server(toolbox: ObservatoryToolbox) -> ObservatoryMCPServer:
    return ObservatoryMCPServer(toolbox)


def _send(
    server: ObservatoryMCPServer,
    method: str,
    params: dict[str, Any] | None = None,
    *,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    sent = dict(params or {})
    if meta is not None:
        sent["_meta"] = meta
    response = server.handle_message(
        {"jsonrpc": "2.0", "id": 1, "method": method, "params": sent}
    )
    assert response is not None
    return response


def _ask(
    server: ObservatoryMCPServer,
    question: str,
    *,
    meta: dict[str, Any] | None = None,
    **arguments: str,
) -> dict[str, Any]:
    result: dict[str, Any] = _send(
        server,
        "tools/call",
        {"name": "ask_community", "arguments": {"question": question, **arguments}},
        meta=meta,
    )["result"]
    return result


def _text(result: dict[str, Any]) -> str:
    text: str = result["content"][0]["text"]
    return text


def _dossier_id(result: dict[str, Any]) -> str:
    return _text(result).split("dossier=", 1)[1].split(" ", 1)[0]


# --- Versions with a handshake -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("requested", "answered"),
    [
        ("2024-11-05", "2024-11-05"),
        ("2025-03-26", "2025-03-26"),
        ("2025-06-18", "2025-06-18"),
        ("2025-11-25", "2025-11-25"),
        # The handshake does not exist in 2026-07-28, so the newest version with one is offered.
        ("2026-07-28", "2025-11-25"),
        ("1999-01-01", "2025-11-25"),
        (None, "2025-11-25"),
    ],
)
def test_initialize_agrees_on_a_version(
    server: ObservatoryMCPServer, requested: str | None, answered: str
) -> None:
    params = {"protocolVersion": requested} if requested else {}
    result = _send(server, "initialize", params)["result"]
    assert result["protocolVersion"] == answered


def test_a_session_gets_answers_in_the_form_of_its_own_version(
    server: ObservatoryMCPServer,
) -> None:
    _send(server, "initialize", {"protocolVersion": "2025-11-25"})
    for method in ("ping", "tools/list", "resources/list", "prompts/list"):
        assert not {"resultType", "ttlMs", "cacheScope", "_meta"} & set(
            _send(server, method)["result"]
        )


def test_other_metadata_does_not_end_the_session(server: ObservatoryMCPServer) -> None:
    _send(server, "initialize", {"protocolVersion": "2025-06-18"})
    assert "resultType" not in _send(server, "tools/list", meta={"progressToken": 7})["result"]


# --- 2026-07-28: every request stands alone ----------------------------------------------------


def test_discover_names_versions_and_capabilities(server: ObservatoryMCPServer) -> None:
    result = _send(server, "server/discover", meta=MODERN)["result"]
    assert result["supportedVersions"] == ALL_VERSIONS
    assert set(result["capabilities"]) == {"tools", "resources", "prompts"}
    assert result["_meta"][SERVER_KEY]["name"] == "hetaira-adaptive-mcp-observatory"


@pytest.mark.parametrize("method", ["server/discover", "tools/list"])
def test_an_unknown_version_is_refused_with_the_ones_that_work(
    server: ObservatoryMCPServer, method: str
) -> None:
    error = _send(server, method, meta={**MODERN, VERSION_KEY: "2031-01-01"})["error"]
    assert error["code"] == -32022
    assert error["data"] == {"supported": ALL_VERSIONS, "requested": "2031-01-01"}


@pytest.mark.parametrize(
    ("method", "meta"),
    [
        ("server/discover", None),
        ("server/discover", {CAPABILITIES_KEY: {}}),
        ("tools/list", {VERSION_KEY: "2026-07-28"}),
        ("tools/list", {CAPABILITIES_KEY: {}}),
        ("tools/list", {VERSION_KEY: 20260728, CAPABILITIES_KEY: {}}),
        ("tools/list", {VERSION_KEY: "2026-07-28", CAPABILITIES_KEY: "none"}),
    ],
)
def test_missing_request_metadata_is_an_invalid_request(
    server: ObservatoryMCPServer, method: str, meta: dict[str, Any] | None
) -> None:
    assert _send(server, method, meta=meta)["error"]["code"] == -32602


@pytest.mark.parametrize("method", ["ping", "logging/setLevel", "subscriptions/listen"])
def test_methods_that_are_gone_or_not_offered_are_not_found(
    server: ObservatoryMCPServer, method: str
) -> None:
    assert _send(server, method, meta=MODERN)["error"]["code"] == -32601


@pytest.mark.parametrize(
    ("method", "params", "cached"),
    [
        ("server/discover", {}, True),
        ("tools/list", {}, True),
        ("prompts/list", {}, True),
        ("resources/list", {}, True),
        ("resources/read", {"uri": "hetaira://scope"}, True),
        # The ledger grows with every tool call.
        ("resources/read", {"uri": "hetaira://session/ledger"}, False),
    ],
)
def test_results_say_that_they_are_complete_and_how_long_they_hold(
    server: ObservatoryMCPServer, method: str, params: dict[str, Any], cached: bool
) -> None:
    result = _send(server, method, params, meta=MODERN)["result"]
    assert result["resultType"] == "complete"
    assert result["_meta"][SERVER_KEY]["version"]
    assert (result["ttlMs"] > 0) is cached
    assert result["cacheScope"] == "private"


def test_an_answer_is_complete_but_not_cacheable(server: ObservatoryMCPServer) -> None:
    result = _ask(server, ABOUT_ANNA, meta=MODERN)
    assert result["resultType"] == "complete"
    assert "ttlMs" not in result


def test_an_unknown_tool_is_a_protocol_error(server: ObservatoryMCPServer) -> None:
    error = _send(server, "tools/call", {"name": "no_such_tool"}, meta=MODERN)["error"]
    assert error["code"] == -32602
    assert "ask_community" in error["message"]


def test_wrong_arguments_are_a_tool_error_that_the_model_can_read(
    server: ObservatoryMCPServer,
) -> None:
    result = _send(server, "tools/call", {"name": "ask_community"}, meta=MODERN)["result"]
    assert result["isError"] is True
    assert "question" in _text(result)


# --- Follow-up questions -----------------------------------------------------------------------


def test_a_session_remembers_the_question_before(server: ObservatoryMCPServer) -> None:
    _ask(server, ABOUT_ANNA)
    assert "Анна Петрова: 1 сообщ. из 6" in _text(_ask(server, "А в марте?"))


def test_without_a_session_nothing_is_borrowed(server: ObservatoryMCPServer) -> None:
    _ask(server, ABOUT_ANNA, meta=MODERN)
    answer = _text(_ask(server, "А в марте?", meta=MODERN))
    assert "За 2025-03: 5 сообщ. из 15" in answer
    assert "Из прошлого вопроса" not in answer


def test_a_bare_follow_up_says_that_it_was_read_as_a_new_question(
    server: ObservatoryMCPServer,
) -> None:
    notice = "понят как самостоятельный"
    first = _ask(server, ABOUT_ANNA, meta=MODERN)
    assert notice not in _text(first)
    assert notice in _text(_ask(server, "А в марте?", meta=MODERN))
    named = _ask(server, "А в марте?", meta=MODERN, continues=_dossier_id(first))
    assert notice not in _text(named)
    assert notice not in _text(_ask(server, "А в марте?"))


def test_two_conversations_can_be_continued_in_turn(server: ObservatoryMCPServer) -> None:
    anna = _dossier_id(_ask(server, ABOUT_ANNA, meta=MODERN))
    boris = _dossier_id(_ask(server, ABOUT_BORIS, meta=MODERN))
    about_anna = _ask(server, "А в марте?", meta=MODERN, continues=anna)
    about_boris = _ask(server, "А в марте?", meta=MODERN, continues=boris)
    assert "Анна Петрова: 1 сообщ. из 6" in _text(about_anna)
    assert "Борис Ильин: 2 сообщ. из 5" in _text(about_boris)
    again = _ask(server, "А в январе?", meta=MODERN, continues=_dossier_id(about_anna))
    assert "Анна Петрова: 2 сообщ. из 6" in _text(again)


def test_a_session_can_also_name_the_answer_that_it_continues(
    server: ObservatoryMCPServer,
) -> None:
    anna = _dossier_id(_ask(server, ABOUT_ANNA))
    _ask(server, ABOUT_BORIS)
    assert "Анна Петрова: 1 сообщ. из 6" in _text(_ask(server, "А в марте?", continues=anna))


@pytest.mark.parametrize("continues", ["@D999", "Анна"])
def test_an_unknown_answer_cannot_be_continued(
    server: ObservatoryMCPServer, continues: str
) -> None:
    result = _ask(server, "А в марте?", meta=MODERN, continues=continues)
    assert result["isError"] is True
    assert continues in _text(result)


def test_a_request_without_a_session_leaves_the_session_alone(
    server: ObservatoryMCPServer,
) -> None:
    _ask(server, ABOUT_ANNA)
    _ask(server, ABOUT_BORIS, meta=MODERN)
    assert "Анна Петрова: 1 сообщ. из 6" in _text(_ask(server, "А в марте?"))


def test_a_claim_is_checked_against_a_named_answer(server: ObservatoryMCPServer) -> None:
    def check(meta: dict[str, Any] | None, **extra: str) -> dict[str, Any]:
        result: dict[str, Any] = _send(
            server,
            "tools/call",
            {"name": "read_and_check", "arguments": {**CHECK_CLAIM, **extra}},
            meta=meta,
        )["result"]
        return result

    anna = _dossier_id(_ask(server, ABOUT_ANNA))
    assert check(None)["isError"] is False
    unnamed = check(MODERN)
    assert unnamed["isError"] is True
    assert "@D" in _text(unnamed)
    assert check(MODERN, extra=anna)["isError"] is False
