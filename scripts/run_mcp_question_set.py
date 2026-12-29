"""Score the MCP question set: with the rules alone, or with a local language model as well.

The archive and the questions are invented and live in ``backend/tests``. A model has to run on this
computer already; the script downloads nothing and asks no other computer.

    python scripts/run_mcp_question_set.py
    python scripts/run_mcp_question_set.py --local-llm-url http://127.0.0.1:11434/v1 \
        --local-llm-model qwen3:4b --every 5
"""

from __future__ import annotations

import argparse
import json
import shutil
import statistics
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx

_BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path[:0] = [str(_BACKEND / "src"), str(_BACKEND / "tests")]

from mcp_archive import ARCHIVE, import_archive, toolbox_for
from mcp_question_run import Outcome, ask, summarise
from mcp_question_set import SEEN, UNSEEN, Asked
from prometheus_observatory.mcp_observatory import (
    LoopbackOpenAIAdapter,
    ModelProfile,
    Sub9BHarness,
)


def _connect(url: str, model: str, timeout_seconds: float) -> LoopbackOpenAIAdapter:
    try:
        adapter = LoopbackOpenAIAdapter(base_url=url, model=model, timeout_seconds=timeout_seconds)
    except PermissionError as error:
        raise SystemExit(
            f"--local-llm-url: only a model on this computer is allowed. {error}"
        ) from error
    try:
        with httpx.Client(timeout=5, follow_redirects=False, trust_env=False) as client:
            response = client.get(f"{url.rstrip('/')}/models")
            response.raise_for_status()
            names = sorted(str(entry["id"]) for entry in response.json().get("data") or [])
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
        raise SystemExit(
            f"No model server answers at {url} ({type(error).__name__}). Start it and try again."
        ) from error
    if model not in names:
        raise SystemExit(
            f"The server at {url} has no model '{model}'. It has: {', '.join(names) or 'none'}. "
            "This script does not download models."
        )
    return adapter


def _score(
    questions: Sequence[Asked],
    directory: Path,
    adapter: LoopbackOpenAIAdapter | None,
    profile: ModelProfile,
    label: str,
    *,
    reword_answers: bool = False,
) -> list[Outcome]:
    directory.mkdir()
    session, corpus_id = import_archive(directory, ARCHIVE)
    outcomes: list[Outcome] = []
    try:
        for number, asked in enumerate(questions, start=1):
            toolbox = toolbox_for(session, corpus_id, profile=profile)
            harness = Sub9BHarness(toolbox, local_llm=adapter, reword_answers=reword_answers)
            outcomes.append(ask(harness, asked))
            print(f"\r{label}: {number}/{len(questions)}", end="", file=sys.stderr, flush=True)
    finally:
        session.close()
        print(file=sys.stderr)
    return outcomes


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--local-llm-url", help="For example http://127.0.0.1:11434/v1 (Ollama).")
    parser.add_argument("--local-llm-model", default="qwen3:4b")
    parser.add_argument(
        "--reword-answers",
        action="store_true",
        help="Also let the model reword the answers, and count the drafts that the checks accept.",
    )
    parser.add_argument(
        "--profile",
        default=ModelProfile.XS_HARNESS.value,
        choices=[profile.value for profile in ModelProfile if profile != ModelProfile.ZERO_LLM],
    )
    parser.add_argument("--every", type=int, default=1, help="Ask only every N-th question.")
    parser.add_argument("--timeout-seconds", type=float, default=120)
    args = parser.parse_args(argv)
    if args.every < 1:
        parser.error("--every must be at least 1")
    if args.reword_answers and not args.local_llm_url:
        parser.error("--reword-answers requires --local-llm-url")

    adapter = (
        _connect(args.local_llm_url, args.local_llm_model, args.timeout_seconds)
        if args.local_llm_url
        else None
    )
    profile = ModelProfile(args.profile)
    parts = {"seen": SEEN[:: args.every], "unseen": UNSEEN[:: args.every]}
    report: dict[str, Any] = {
        "model": args.local_llm_model if adapter else None,
        "profile": profile.value,
        "questions": sum(len(questions) for questions in parts.values()),
    }
    temporary = Path(tempfile.mkdtemp(prefix="hetaira-mcp-questions-"))
    try:
        seconds: list[float] = []
        for name, questions in parts.items():
            rules = _score(questions, temporary / f"{name}-rules", None, profile, f"{name}, rules")
            model = (
                _score(
                    questions,
                    temporary / f"{name}-model",
                    adapter,
                    profile,
                    f"{name}, model",
                    reword_answers=args.reword_answers,
                )
                if adapter
                else None
            )
            report[name] = summarise(rules, model)
            seconds.extend(outcome.seconds for outcome in model or rules)
            if name == "seen":  # The other part keeps its value only while nobody reads it.
                report[name]["wrong_with_the_rules"] = _wrong(rules)
                if model is not None:
                    report[name]["wrong_with_the_model"] = _wrong(model)
        report["seconds_per_question"] = {
            "median": round(statistics.median(seconds), 2),
            "longest": round(max(seconds), 2),
        }
    finally:
        shutil.rmtree(temporary, ignore_errors=True)
    report["temporary_files_removed"] = not temporary.exists()
    print(json.dumps(report, ensure_ascii=False, indent=2))


def _wrong(outcomes: Sequence[Outcome]) -> dict[str, list[str]]:
    return {o.asked.name: list(o.problems) for o in outcomes if o.problems}


if __name__ == "__main__":
    main()
