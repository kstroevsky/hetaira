"""How the harness uses a small language model that runs on this computer."""

from __future__ import annotations

from local_model_server import model_server

from prometheus_observatory.mcp_observatory import LoopbackOpenAIAdapter

_SCHEMA = {"type": "object", "properties": {"intent": {"type": "string"}}}


def test_the_model_is_asked_to_answer_without_thinking_aloud() -> None:
    with model_server(lambda _prompt: {"intent": "quote_search"}) as server:
        adapter = LoopbackOpenAIAdapter(base_url=server.url, model="stand-in")
        assert adapter.generate_json(task="test", prompt="?", output_schema=_SCHEMA)
    assert [request["reasoning_effort"] for request in server.requests] == ["none"]


def test_a_server_that_does_not_know_the_setting_is_asked_again_without_it() -> None:
    with model_server(
        lambda _prompt: {"intent": "quote_search"}, knows_reasoning_effort=False
    ) as server:
        adapter = LoopbackOpenAIAdapter(base_url=server.url, model="stand-in")
        reply = adapter.generate_json(task="test", prompt="?", output_schema=_SCHEMA)
    assert reply == {"intent": "quote_search"}
    assert ["reasoning_effort" in request for request in server.requests] == [True, False]
