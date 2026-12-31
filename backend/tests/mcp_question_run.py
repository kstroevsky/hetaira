"""Asks the questions of ``mcp_question_set`` and counts the right answers."""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from mcp_question_set import Asked, problems_with

from prometheus_observatory.mcp_observatory import Sub9BHarness
from prometheus_observatory.mcp_observatory.structured_results import structured_result

ACCEPTED_AT_ONCE = "accepted_at_once"
ACCEPTED_AFTER_A_RETRY = "accepted_after_a_retry"
REJECTED = "rejected"


@dataclass(frozen=True, slots=True)
class Outcome:
    asked: Asked
    problems: tuple[str, ...]
    seconds: float
    # A local model chose the measure; otherwise the rules did.
    read_by_the_model: bool = False
    # What the checks made of the model's own words; None when it wrote none.
    rewording: str | None = None


def ask(harness: Sub9BHarness, asked: Asked) -> Outcome:
    started = time.monotonic()
    for question in asked.turns:
        answer = harness.answer_question(question)
    seconds = time.monotonic() - started
    result = answer.tool_result
    problems = (
        (f"error: {result.text}",)
        if result.is_error or result.packed is None
        else tuple(problems_with(asked, structured_result(result.packed)))
    )
    rewording = None
    if answer.used_llm_verbalizer and answer.verification is not None:
        rewording = (
            REJECTED
            if not answer.verification.passed
            else ACCEPTED_AFTER_A_RETRY
            if answer.retried
            else ACCEPTED_AT_ONCE
        )
    return Outcome(
        asked=asked,
        problems=problems,
        seconds=seconds,
        read_by_the_model=answer.compiled_intent.compiler_source.startswith("local_llm:"),
        rewording=rewording,
    )


def summarise(rules: Sequence[Outcome], model: Sequence[Outcome] | None) -> dict[str, Any]:
    """Counts for one part of the set. It names no question."""
    right = {"rules": sum(not outcome.problems for outcome in rules)}
    summary: dict[str, Any] = {"questions": len(rules), "right": right}
    if model is not None:
        right["model"] = sum(not outcome.problems for outcome in model)
        summary["questions_read_by_the_model"] = sum(o.read_by_the_model for o in model)
        if any(outcome.rewording for outcome in model):
            summary["rewordings"] = {
                kind: sum(outcome.rewording == kind for outcome in model)
                for kind in (ACCEPTED_AT_ONCE, ACCEPTED_AFTER_A_RETRY, REJECTED)
            }
    return summary
