from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.analysis_resources import (
    NON_ANALYSIS_RUN_PROFILES,
    PROFILES,
    AnalysisResourceService,
)
from prometheus_observatory.api import get_analysis_preflight
from prometheus_observatory.config import get_settings
from prometheus_observatory.models import (
    AnalysisRun,
    Conversation,
    Corpus,
    CorpusSnapshot,
    Message,
    MessageRevision,
    SnapshotMessageRevision,
)
from prometheus_observatory.semantic_state import SemanticStateService
from prometheus_observatory.text import text_hash


def _snapshot_with_messages(db_session: Session, count: int = 3) -> CorpusSnapshot:
    corpus = Corpus(name="Resource fixture", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.flush()
    conversation = Conversation(
        corpus_id=corpus.id,
        external_id="resource-conversation",
        platform="fixture",
        source_namespace="fixture",
        title="Resource conversation",
    )
    db_session.add(conversation)
    db_session.flush()
    snapshot = CorpusSnapshot(
        corpus_id=corpus.id,
        source_hash="a" * 64,
        manifest_hash="b" * 64,
        message_count=count,
        label="resource-test",
    )
    db_session.add(snapshot)
    db_session.flush()
    started = datetime(2026, 1, 1, tzinfo=UTC)
    for index in range(count):
        text = f"Сообщение {index}"
        message = Message(
            conversation_id=conversation.id,
            external_id=str(index),
            sender_id=None,
            sent_at=started + timedelta(minutes=index),
            source_local_timestamp=(started + timedelta(minutes=index)).isoformat(),
            source_timezone_assumption="UTC",
            resolved_timestamp=started + timedelta(minutes=index),
        )
        db_session.add(message)
        db_session.flush()
        revision = MessageRevision(
            message_id=message.id,
            revision_number=1,
            text=text,
            text_hash=text_hash(text),
            language="ru",
        )
        db_session.add(revision)
        db_session.flush()
        db_session.add(
            SnapshotMessageRevision(
                snapshot_id=snapshot.id,
                message_id=message.id,
                revision_id=revision.id,
            )
        )
    db_session.commit()
    return snapshot


def test_preflight_advertises_sizes_caps_and_conservative_classes(db_session: Session) -> None:
    snapshot = _snapshot_with_messages(db_session)
    service = AnalysisResourceService(db_session)

    linguistic = service.preflight(snapshot, "linguistic-analysis", batch_size=250)
    baseline_graph = service.preflight(
        snapshot,
        "conversation-graph",
        batch_size=250,
        window_size=40,
        include_encoder=False,
    )
    encoder_graph = service.preflight(snapshot, "conversation-graph", include_encoder=True)
    semantic = service.preflight(snapshot, "semantic-state-dynamics")
    foundation = service.preflight(snapshot, "deterministic-foundation")
    knowledge = service.preflight(snapshot, "knowledge-flow")
    interaction = service.preflight(snapshot, "interaction-dynamics")
    synthesis = service.preflight(snapshot, "statistical-synthesis")
    person_profile = service.preflight(snapshot, "person-profile")
    psych_profile = service.preflight(snapshot, "psych-profile")

    assert linguistic["execution_class"] == "STREAMING"
    assert linguistic["configured_resource_caps"]["max_rss_mib"] == 2_048
    assert baseline_graph["execution_class"] == "STREAMING"
    assert encoder_graph["execution_class"] == "SMALL-N RESEARCH"
    assert foundation["execution_class"] == "MATRIX"
    assert foundation["configured_resource_caps"]["max_matrix_messages"] == 100_000
    assert knowledge["execution_class"] == "MATRIX"
    assert knowledge["configured_resource_caps"]["max_matrix_messages"] == 100_000
    assert interaction["execution_class"] == "MATRIX"
    assert interaction["configured_resource_caps"]["max_matrix_messages"] == 100_000
    assert synthesis["execution_class"] == "MATRIX"
    assert synthesis["configured_resource_caps"]["max_matrix_messages"] == 100_000
    assert person_profile["execution_class"] == "SMALL-N RESEARCH"
    assert person_profile["configured_resource_caps"]["max_input_messages"] == 10_000
    assert psych_profile["execution_class"] == "SMALL-N RESEARCH"
    assert psych_profile["configured_resource_caps"]["max_input_messages"] == 10_000
    assert semantic["execution_class"] == "SMALL-N RESEARCH"
    assert semantic["configured_resource_caps"]["max_input_messages"] == 10_000
    assert semantic["estimated_input"]["messages"] == 3
    assert semantic["estimated_input"]["text_codepoints"] > 0
    assert semantic["estimated_input"]["text_bytes_upper_bound"] >= (
        semantic["estimated_input"]["text_codepoints"]
    )
    assert semantic["estimated_output"]["rows"] > 0
    assert semantic["estimated_output"]["bytes"] > 0
    assert semantic["peak_memory_strategy"]


def test_every_analysis_run_type_has_a_resource_profile() -> None:
    source_root = Path(__file__).parents[1] / "src" / "prometheus_observatory"
    run_types: set[str] = set()
    for path in source_root.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        constants = {
            node.targets[0].id: node.value.value
            for node in tree.body
            if isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        }
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "AnalysisRun"
            ):
                continue
            keyword = next((item for item in node.keywords if item.arg == "run_type"), None)
            assert keyword is not None, f"AnalysisRun without run_type in {path.name}"
            if isinstance(keyword.value, ast.Constant) and isinstance(keyword.value.value, str):
                run_types.add(keyword.value.value)
            elif isinstance(keyword.value, ast.Name) and keyword.value.id in constants:
                run_types.add(constants[keyword.value.id])
            else:
                raise AssertionError(
                    f"resource-profile coverage cannot resolve run_type in {path.name}:"
                    f"{getattr(keyword.value, 'lineno', '?')}"
                )

    assert run_types == set(PROFILES)
    assert set(NON_ANALYSIS_RUN_PROFILES) == {"person-profile", "psych-profile"}
    assert "person-profile" not in PROFILES
    assert "psych-profile" not in PROFILES
    assert NON_ANALYSIS_RUN_PROFILES["person-profile"].execution_class.value == "SMALL-N RESEARCH"
    assert NON_ANALYSIS_RUN_PROFILES["psych-profile"].execution_class.value == "SMALL-N RESEARCH"


def test_small_n_preflight_refuses_over_limit_without_truncation(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = _snapshot_with_messages(db_session, count=2)
    service = AnalysisResourceService(db_session)
    monkeypatch.setattr(service.settings, "analysis_small_n_max_messages", 1)

    preflight = service.preflight(snapshot, "semantic-state-dynamics")

    assert preflight["allowed"] is False
    assert preflight["estimated_input"]["messages"] == 2
    with pytest.raises(ValueError, match="above the configured cap of 1"):
        service.require_allowed(snapshot, "semantic-state-dynamics")


def test_derived_runs_require_explicit_effective_input_accounting(db_session: Session) -> None:
    snapshot = _snapshot_with_messages(db_session, count=2)
    service = AnalysisResourceService(db_session)

    with pytest.raises(ValueError, match="requires an explicit effective input"):
        service.preflight(snapshot, "recovery-laboratory")

    preflight = service.preflight(
        snapshot,
        "recovery-laboratory",
        effective_input_count=24,
        effective_input_unit="synthetic_work_units",
        effective_input_basis="synthetic_time_points_times_declared_repetitions",
    )

    assert preflight["estimated_input"]["units"] == 24
    assert preflight["estimated_input"]["unit"] == "synthetic_work_units"
    assert preflight["estimated_input"]["messages"] is None
    assert preflight["estimated_input"]["snapshot_messages"] == 2
    assert preflight["estimated_input"]["text_codepoints"] == 0
    assert preflight["configured_resource_caps"]["max_input_units"] == 10_000
    assert preflight["estimated_output"]["rows_per_message_assumption"] is None


def test_api_preflight_bounds_selected_annotation_workload_to_snapshot(
    db_session: Session,
) -> None:
    snapshot = _snapshot_with_messages(db_session, count=3)

    preflight = get_analysis_preflight(
        snapshot.corpus_id,
        "human-annotation",
        selected_messages=80,
        session=db_session,
    )

    assert preflight["estimated_input"]["messages"] == 3
    assert preflight["estimated_input"]["snapshot_messages"] == 3
    assert preflight["estimated_input"]["basis"] == (
        "selected_snapshot_membership_with_snapshot_text_upper_bound"
    )

    with pytest.raises(HTTPException, match="selected_messages is only valid for human-annotation"):
        get_analysis_preflight(
            snapshot.corpus_id,
            "semantic-identity",
            selected_messages=1,
            session=db_session,
        )


def test_small_n_service_refuses_before_creating_analysis_run(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = _snapshot_with_messages(db_session, count=2)
    monkeypatch.setattr(get_settings(), "analysis_small_n_max_messages", 1)

    with pytest.raises(ValueError, match="SMALL-N RESEARCH"):
        SemanticStateService(db_session).build(snapshot.corpus_id)

    assert db_session.scalar(
        select(AnalysisRun).where(AnalysisRun.run_type == "semantic-state-dynamics")
    ) is None


def test_streaming_preflight_refuses_unbounded_batch_or_window(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = _snapshot_with_messages(db_session)
    service = AnalysisResourceService(db_session)
    monkeypatch.setattr(service.settings, "analysis_streaming_max_batch_size", 100)

    oversized_batch = service.preflight(snapshot, "linguistic-analysis", batch_size=101)
    oversized_window = service.preflight(
        snapshot,
        "conversation-graph",
        batch_size=100,
        window_size=201,
        include_encoder=False,
    )

    assert oversized_batch["allowed"] is False
    assert "batch_size=101" in str(oversized_batch["refusal_reason"])
    assert oversized_window["allowed"] is False
    assert "window_size=201" in str(oversized_window["refusal_reason"])
