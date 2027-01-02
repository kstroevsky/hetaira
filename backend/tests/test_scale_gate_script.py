"""Unit coverage for analysis scale-gate fixture and resume helpers."""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).parents[2] / "scripts" / "run_analysis_scale_gate.py"
BACKEND_SRC = Path(__file__).parents[1] / "src"


@pytest.fixture(scope="module")
def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("run_analysis_scale_gate", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_default_dataset_spec_keeps_reply_targets_none(script: ModuleType) -> None:
    spec = script.dataset_spec(60)
    assert spec["reply_targets"] == "none"
    assert "unresolved_senders" not in spec
    assert "unresolved_sender_ratio" not in spec
    assert spec["messages"] == 60


def test_reply_rich_fixture_has_reply_chains_and_unresolved_senders(
    script: ModuleType, tmp_path: Path
) -> None:
    database = tmp_path / "reply-rich.db"
    report = script._prepare_database(database, 60, reply_rich=True)
    observables = script.fixture_observables(database)

    assert report["reply_rich"] is True
    assert report["dataset_spec"]["reply_targets"] == "chain"
    assert report["dataset_spec"]["unresolved_sender_ratio"] == 0.05
    assert observables["messages"] == 60
    assert observables["reply_edges"] == 59
    assert observables["unresolved_senders"] == 3
    assert observables["unresolved_senders"] / observables["messages"] == pytest.approx(0.05)


def test_linguistic_analysis_check_resume_interrupts_and_resumes(
    script: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "linguistic-resume.db"
    script._prepare_database(database, 60, reply_rich=True)
    monkeypatch.setenv("PROMETHEUS_SEED_DEMO", "false")
    report = script._run_worker(
        database=database,
        analysis="linguistic-analysis",
        count=60,
        batch_size=10,
        interrupt_after=20,
        check_resume=True,
    )

    assert report["passed"] is True
    assert report["status"] == "completed"
    assert report["preflight"]["execution_class"] == "STREAMING"
    assert report["durability"]["interrupt_resume_supported"] is True
    assert report["durability"]["cancelled_after_processed"] == 20
    assert report["durability"]["resumed_to_processed"] == 60
    assert report["durability"]["attempt_statuses"] == ["cancelled", "completed"]
    assert report["resume_parity"]["row_counts_matched"] is True
    assert report["resume_parity"]["artifact_hashes_matched"] is True
    assert report["watchdog"]["max_rss_mib"] == 2_048
    assert report["watchdog"]["statement_counts"]["select_statements"] > 0
    assert "PROMETHEUS_CONVERSATION_GRAPH_BATCH_SIZE" not in os.environ
    from prometheus_observatory.config import get_settings

    assert get_settings().conversation_graph_batch_size == 250


def test_foundation_check_resume_records_idempotent_replay_only(
    script: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "foundation-resume.db"
    script._prepare_database(database, 60, reply_rich=True)
    monkeypatch.setenv("PROMETHEUS_SEED_DEMO", "false")
    report = script._run_worker(
        database=database,
        analysis="deterministic-foundation",
        count=60,
        batch_size=10,
        interrupt_after=20,
        check_resume=True,
    )

    assert report["passed"] is True
    assert report["status"] == "completed"
    assert report["preflight"]["execution_class"] == "MATRIX"
    assert report["durability"]["interrupt_resume_supported"] is False
    assert report["durability"]["resume_mode"] == "not_supported_idempotent_replay_only"
    assert report["durability"]["cancelled_after_processed"] is None
    assert report["resume_parity"]["interrupt_resume_supported"] is False
    assert report["resume_parity"]["row_counts_matched"] is True
    assert report["resume_parity"]["artifact_hashes_matched"] is True
    assert report["watchdog"]["statement_counts"]["select_statements"] > 0


def _ensure_child_pythonpath(monkeypatch: pytest.MonkeyPatch) -> None:
    current = os.environ.get("PYTHONPATH", "")
    prefix = str(BACKEND_SRC)
    monkeypatch.setenv(
        "PYTHONPATH",
        prefix if not current else f"{prefix}{os.pathsep}{current}",
    )


def test_tiny_cli_default_producers_succeed_without_explicit_batch_size(
    script: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PROMETHEUS_SEED_DEMO", "false")
    _ensure_child_pythonpath(monkeypatch)
    workdir = tmp_path / "tiny-default-cli"
    code = script.main(
        [
            "--count",
            "60",
            "--reply-rich",
            "--check-resume",
            "--workdir",
            str(workdir),
        ]
    )
    assert code == 0


def test_tiny_cli_foundation_succeeds_without_explicit_batch_size(
    script: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PROMETHEUS_SEED_DEMO", "false")
    _ensure_child_pythonpath(monkeypatch)
    workdir = tmp_path / "tiny-foundation-cli"
    code = script.main(
        [
            "--count",
            "60",
            "--reply-rich",
            "--check-resume",
            "--producers",
            "deterministic-foundation",
            "--workdir",
            str(workdir),
        ]
    )
    assert code == 0
