"""``scripts/run_mcp_question_set.py``, with a stand-in for the local model server."""

from __future__ import annotations

import importlib.util
import json
import socket
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from types import ModuleType
from typing import Any

import pytest

SCRIPT = Path(__file__).parents[2] / "scripts" / "run_mcp_question_set.py"


@pytest.fixture(scope="module")
def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("run_mcp_question_set", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@contextmanager
def _model_server(answer: Callable[[str], Any]) -> Iterator[str]:
    """An OpenAI-compatible server with one model, ``stand-in``, that replies ``answer(prompt)``."""

    class Handler(BaseHTTPRequestHandler):
        def _send(self, body: dict[str, Any]) -> None:
            raw = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            self._send({"data": [{"id": "stand-in"}]})

        def do_POST(self) -> None:
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            content = answer(request["messages"][0]["content"])
            self._send({"choices": [{"message": {"content": json.dumps(content)}}]})

        def log_message(self, format: str, *args: Any) -> None:
            """Keep the test output clean."""

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def _report(script: ModuleType, capsys: pytest.CaptureFixture[str], *args: str) -> dict[str, Any]:
    script.main(list(args))
    report: dict[str, Any] = json.loads(capsys.readouterr().out)
    return report


def test_without_a_model_it_scores_the_rules(
    script: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    report = _report(script, capsys, "--every", "10")
    assert report["model"] is None
    assert report["questions"] == report["seen"]["questions"] + report["unseen"]["questions"]
    assert report["seen"]["right"]["rules"] == report["seen"]["questions"]
    assert "model" not in report["seen"]["right"]
    assert report["temporary_files_removed"] is True


def test_a_model_is_compared_with_the_rules(
    script: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    def answer(prompt: str) -> dict[str, Any]:
        if "Task: compile_intent_slots" in prompt:
            return {"intent": "community_overview"}
        return {"answer_ru": "В чате ровно 987654 сообщения."}  # a number that no fact has

    with _model_server(answer) as url:
        report = _report(
            script, capsys, "--every", "10", "--local-llm-url", url, "--local-llm-model", "stand-in"
        )
    seen = report["seen"]
    assert report["model"] == "stand-in"
    # A model that reads every question as a request for an overview is wrong most of the time.
    assert seen["right"]["model"] < seen["right"]["rules"]
    assert seen["questions_read_by_the_model"] > 0
    assert seen["rewordings"]["rejected"] > 0
    assert seen["rewordings"]["accepted_at_once"] == 0
    assert report["seconds_per_question"]["median"] >= 0
    # The wrong answers of the part used for fixing are listed; of the other part only the number.
    assert len(seen["wrong_with_the_model"]) == seen["questions"] - seen["right"]["model"]
    assert "wrong_with_the_model" not in report["unseen"]


def test_a_model_that_answers_nonsense_leaves_the_rules_in_charge(
    script: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    with _model_server(lambda _prompt: "нет") as url:
        report = _report(
            script, capsys, "--every", "20", "--local-llm-url", url, "--local-llm-model", "stand-in"
        )
    seen = report["seen"]
    assert seen["questions_read_by_the_model"] == 0
    assert seen["right"]["model"] == seen["right"]["rules"]


def test_it_never_asks_another_computer(script: ModuleType) -> None:
    with pytest.raises(SystemExit, match="only a model on this computer"):
        script.main(["--local-llm-url", "http://192.0.2.1:11434/v1"])


def test_it_stops_at_once_when_no_model_runs(script: ModuleType) -> None:
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    with pytest.raises(SystemExit, match="No model server answers"):
        script.main(["--local-llm-url", f"http://127.0.0.1:{port}/v1"])


def test_it_does_not_download_a_missing_model(script: ModuleType) -> None:
    with (
        _model_server(lambda _prompt: {}) as url,
        pytest.raises(SystemExit, match="has no model 'absent'.*stand-in"),
    ):
        script.main(["--local-llm-url", url, "--local-llm-model", "absent"])
