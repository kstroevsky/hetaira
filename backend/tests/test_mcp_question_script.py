"""``scripts/run_mcp_question_set.py``, with a stand-in for the local model server."""

from __future__ import annotations

import importlib.util
import json
import socket
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from local_model_server import ModelServer, model_server

SCRIPT = Path(__file__).parents[2] / "scripts" / "run_mcp_question_set.py"


@pytest.fixture(scope="module")
def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("run_mcp_question_set", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _with(server: ModelServer) -> tuple[str, ...]:
    return ("--local-llm-url", server.url, "--local-llm-model", "stand-in")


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
            return {"intent": "top_topics"}
        return {"answer_ru": "В чате ровно 987654 сообщения."}  # a number that no fact has

    with model_server(answer) as server:
        report = _report(script, capsys, "--every", "10", *_with(server))
        reworded = _report(script, capsys, "--every", "10", "--reword-answers", *_with(server))
    seen = report["seen"]
    assert report["model"] == "stand-in"
    # This model takes every question for one about topics.
    assert seen["right"]["model"] < seen["right"]["rules"]
    assert seen["questions_read_by_the_model"] > 0
    assert "rewordings" not in seen
    assert reworded["seen"]["right"] == seen["right"]
    assert reworded["seen"]["rewordings"]["rejected"] > 0
    assert reworded["seen"]["rewordings"]["accepted_at_once"] == 0
    assert report["seconds_per_question"]["median"] >= 0
    # The wrong answers of the part used for fixing are listed; of the other part only the number.
    assert len(seen["wrong_with_the_model"]) == seen["questions"] - seen["right"]["model"]
    assert "wrong_with_the_model" not in report["unseen"]


def test_a_model_that_answers_nonsense_leaves_the_rules_in_charge(
    script: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    with model_server(lambda _prompt: "нет") as server:
        report = _report(script, capsys, "--every", "20", *_with(server))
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
        model_server(lambda _prompt: {}) as server,
        pytest.raises(SystemExit, match="has no model 'absent'.*stand-in"),
    ):
        script.main(["--local-llm-url", server.url, "--local-llm-model", "absent"])
