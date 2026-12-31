"""How the harness uses a small language model that runs on this computer."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from local_model_server import model_server
from mcp_archive import ANNA, ARCHIVE, import_archive, toolbox_for

from prometheus_observatory.mcp_observatory import (
    LoopbackOpenAIAdapter,
    ObservatoryToolbox,
    Sub9BHarness,
)
from prometheus_observatory.mcp_observatory.__main__ import main

_SCHEMA = {"type": "object", "properties": {"intent": {"type": "string"}}}

# The rules know no measure for these and would only search for the words or show a portrait.
_UNCLEAR = "Кто тут заводила?"
_UNCLEAR_ABOUT_ANNA = "Анна душа компании?"


class _Model:
    """Names one measure and remembers what it was asked."""

    model = "stub"
    is_local = True

    def __init__(self, intent: str) -> None:
        self.intent = intent
        self.asked: list[tuple[str, list[str]]] = []

    def generate_json(
        self, *, task: str, prompt: str, output_schema: dict[str, Any]
    ) -> dict[str, Any]:
        self.asked.append((prompt, output_schema["properties"]["intent"]["enum"]))
        return {"intent": self.intent}


@pytest.fixture
def toolbox(tmp_path: Path) -> Iterator[ObservatoryToolbox]:
    session, corpus_id = import_archive(tmp_path, ARCHIVE)
    try:
        yield toolbox_for(session, corpus_id)
    finally:
        session.close()


@pytest.mark.parametrize(
    "question",
    [
        "Кто больше всех пишет?",
        "Что Анна писала про бюджет в феврале?",
        "Как Анна и Борис общались в феврале?",
        "Сколько фотографий отправили?",
    ],
)
def test_a_question_that_the_rules_know_is_not_given_to_the_model(
    toolbox: ObservatoryToolbox, question: str
) -> None:
    model = _Model("culture_welcomes")
    compiled = Sub9BHarness(toolbox, local_llm=model).compile_intent(question)
    assert model.asked == []
    assert compiled == Sub9BHarness(toolbox).compile_intent(question)


def test_the_model_reads_a_question_that_the_rules_do_not_know(
    toolbox: ObservatoryToolbox,
) -> None:
    compiled = Sub9BHarness(toolbox, local_llm=_Model("participant_ranking")).compile_intent(
        _UNCLEAR
    )
    assert (compiled.intent, compiled.compiler_source) == ("participant_ranking", "local_llm:stub")


def test_the_model_cannot_drop_the_person_or_the_period(toolbox: ObservatoryToolbox) -> None:
    model = _Model("activity_counts")
    compiled = Sub9BHarness(toolbox, local_llm=model).compile_intent(
        f"{_UNCLEAR_ABOUT_ANNA[:-1]} в феврале?"
    )
    assert (compiled.intent, compiled.person_a, compiled.time_expr) == (
        "activity_counts",
        ANNA,
        "феврале",
    )
    [(_prompt, choices)] = model.asked
    assert "person_profile" in choices
    assert not {"community_overview", "participant_ranking", "period_change"} & set(choices)


def test_a_measure_that_was_not_offered_is_not_used(toolbox: ObservatoryToolbox) -> None:
    compiled = Sub9BHarness(toolbox, local_llm=_Model("community_overview")).compile_intent(
        _UNCLEAR_ABOUT_ANNA
    )
    assert (compiled.intent, compiled.person_a) == ("person_profile", ANNA)
    assert compiled.compiler_source == "deterministic_rules"


def test_the_model_is_told_what_every_choice_means(toolbox: ObservatoryToolbox) -> None:
    model = _Model("quote_search")
    harness = Sub9BHarness(toolbox, local_llm=model)
    for question in (_UNCLEAR, _UNCLEAR_ABOUT_ANNA):
        harness.compile_intent(question)
    assert len(model.asked) == 2
    for prompt, choices in model.asked:
        assert all(f"- {choice}: " in prompt for choice in choices)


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


class _Rewording:
    """Rewords every answer with a sentence that the checks accept."""

    model = "stub"
    is_local = True

    def generate_json(
        self, *, task: str, prompt: str, output_schema: dict[str, Any]
    ) -> dict[str, Any]:
        return {"answer_ru": "В чате это бывает по-разному."}


@pytest.mark.parametrize(
    "question",
    [
        "Сколько фотографий отправили?",
        "Какое настроение было в феврале?",
        "В какое время суток пишет Анна?",
        "Кто чаще всего шутит?",
        "Кто самый токсичный участник чата?",
    ],
)
def test_an_answer_to_something_else_is_not_reworded(
    toolbox: ObservatoryToolbox, question: str
) -> None:
    # A model turns "not measured" into a claim: 15 messages became "15 photos".
    harness = Sub9BHarness(toolbox, local_llm=_Rewording(), reword_answers=True)
    answer = harness.answer_question(question)
    assert answer.used_llm_verbalizer is False
    assert answer.final_text == answer.tool_result.text


def test_an_answer_is_reworded_only_on_request(toolbox: ObservatoryToolbox) -> None:
    question = "Сколько сообщений было в феврале?"
    as_it_is = Sub9BHarness(toolbox, local_llm=_Rewording()).answer_question(question)
    assert as_it_is.used_llm_verbalizer is False
    assert as_it_is.final_text == as_it_is.tool_result.text

    harness = Sub9BHarness(toolbox, local_llm=_Rewording(), reword_answers=True)
    reworded = harness.answer_question(question)
    assert reworded.used_llm_verbalizer is True
    assert "В чате это бывает по-разному." in reworded.final_text


@pytest.mark.parametrize("on_request", [False, True])
def test_the_command_line_rewords_only_on_request(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], on_request: bool
) -> None:
    session, corpus_id = import_archive(tmp_path, ARCHIVE)
    session.close()
    with model_server(lambda _prompt: {"answer_ru": "В чате это бывает по-разному."}) as server:
        code = main(
            [
                *("--database-url", f"sqlite:///{tmp_path / 'questions.db'}"),
                *("--corpus-id", corpus_id, "--profile", "xs_harness"),
                *("--local-llm-url", server.url, "--local-llm-model", "stand-in"),
                *("--ask", "Сколько сообщений было в феврале?"),
                *(("--reword-answers",) if on_request else ()),
            ]
        )
    text = capsys.readouterr().out
    assert code == 0
    assert "2025-02: 7" in text
    assert ("В чате это бывает по-разному." in text) is on_request
    # The rules know this question, so without rewording the model has nothing to do.
    assert len(server.requests) == (1 if on_request else 0)


def test_rewording_needs_a_model(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["--corpus-id", "any", "--ask", "Бюджет", "--reword-answers"])
    assert "--reword-answers requires --local-llm-url" in capsys.readouterr().err
