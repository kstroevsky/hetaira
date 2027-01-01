from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.analyzer import DeterministicAnalyzer
from prometheus_observatory.config import get_settings
from prometheus_observatory.conversation_graph import ConversationGraphService
from prometheus_observatory.database import get_session
from prometheus_observatory.execution_provenance import ExecutionProvenanceService
from prometheus_observatory.experimental_dynamics import ExperimentalDynamicsService
from prometheus_observatory.importers import ImportService
from prometheus_observatory.interaction_dynamics import InteractionDynamicsService
from prometheus_observatory.linguistic_analysis import LinguisticAnalysisService
from prometheus_observatory.main import app
from prometheus_observatory.models import (
    AnalysisExecutionAttempt,
    AnalysisRun,
    AnalyticalArtifact,
    Annotation,
    Corpus,
    CorpusSnapshot,
    DerivationEdge,
    new_id,
)
from prometheus_observatory.network_sequence import NetworkSequenceService
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.observatory import ObservatoryBuilder
from prometheus_observatory.opportunities import OpportunityService
from prometheus_observatory.reasoning_graph import ReasoningGraphService
from prometheus_observatory.replay import ExecutionReplayService
from prometheus_observatory.segmentation import SnapshotSegmentationService
from prometheus_observatory.statistical_synthesis import StatisticalSynthesisService


def _import_messages(
    db_session: Session,
    tmp_path: Path,
    corpus: Corpus,
    messages: list[dict[str, Any]],
    filename: str,
) -> CorpusSnapshot:
    get_settings().object_store = tmp_path / "object-store"
    payload = {"id": f"chat-{corpus.id}", "name": corpus.name, "messages": messages}
    path = tmp_path / filename
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    store = ContentAddressedStore(tmp_path / "import-objects")
    with path.open("rb") as handle:
        stored = store.put_stream(handle)
    ImportService(db_session).import_object(
        corpus, stored, filename, "application/json", "telegram"
    )
    snapshot = db_session.scalar(
        select(CorpusSnapshot)
        .where(CorpusSnapshot.corpus_id == corpus.id)
        .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
    )
    assert snapshot is not None
    return snapshot


def _two_snapshot_fixture(
    db_session: Session, tmp_path: Path
) -> tuple[Corpus, CorpusSnapshot, CorpusSnapshot, Corpus, CorpusSnapshot]:
    corpus = Corpus(name="CLOSE-02 Two Snapshots", language="ru", privacy_policy="LOCAL_ONLY")
    other = Corpus(name="CLOSE-02 Foreign Corpus", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add_all([corpus, other])
    db_session.commit()

    base_messages = [
        {
            "id": 1,
            "type": "message",
            "date": "2026-01-01T09:00:00+00:00",
            "from": "Анна",
            "from_id": "u1",
            "text": "Нужно проверить методику анализа сегодня?",
        },
        {
            "id": 2,
            "type": "message",
            "date": "2026-01-01T09:02:00+00:00",
            "from": "Борис",
            "from_id": "u2",
            "reply_to_message_id": 1,
            "text": "Да, потому что от методики зависит качество выводов.",
        },
        {
            "id": 3,
            "type": "message",
            "date": "2026-01-01T09:05:00+00:00",
            "from": "Вера",
            "from_id": "u3",
            "reply_to_message_id": 2,
            "text": "Согласна, проверим методику и сравним результаты.",
        },
    ]
    snap1 = _import_messages(db_session, tmp_path, corpus, base_messages, "snap1.json")

    later_messages = [
        *base_messages,
        {
            "id": 4,
            "type": "message",
            "date": "2026-01-02T10:00:00+00:00",
            "from": "Анна",
            "from_id": "u1",
            "reply_to_message_id": 3,
            "text": "Отлично, я собрала дополнительные примеры для проверки.",
        },
        {
            "id": 5,
            "type": "message",
            "date": "2026-01-02T10:05:00+00:00",
            "from": "Борис",
            "from_id": "u2",
            "reply_to_message_id": 4,
            "text": "Рад видеть прогресс, методика работает стабильно.",
        },
        {
            "id": 6,
            "type": "message",
            "date": "2026-01-02T10:10:00+00:00",
            "from": "Вера",
            "from_id": "u3",
            "reply_to_message_id": 5,
            "text": "Тогда фиксируем план и продолжаем тестирование.",
        },
    ]
    snap2 = _import_messages(db_session, tmp_path, corpus, later_messages, "snap2.json")

    foreign_snap = _import_messages(
        db_session,
        tmp_path,
        other,
        [
            {
                "id": 1,
                "type": "message",
                "date": "2026-01-01T08:00:00+00:00",
                "from": "Чужой",
                "from_id": "fx1",
                "text": "Чужое сообщение.",
            }
        ],
        "foreign.json",
    )
    return corpus, snap1, snap2, other, foreign_snap


def _client_with_session(db_session: Session) -> TestClient:
    app.dependency_overrides[get_session] = lambda: db_session
    return TestClient(app)


def _fake_environment(*, threads: int, blas: str = "accelerate", lock_hash: str = "1" * 64) -> dict:
    return {
        "git_commit": "a" * 40,
        "uncommitted_changes_hash": None,
        "dependency_lock_hash": lock_hash,
        "dependency_inventory_hash": "b" * 64,
        "dependency_inventory": {"numpy": "2.3.0", "scipy": "1.16.0"},
        "python_version": "3.13.1",
        "os": {"system": "Darwin", "release": "24.0", "version": "24.0"},
        "architecture": "arm64",
        "numeric_backend": {"packages": {"numpy": "2.3.0"}, "blas": blas},
        "thread_configuration": {"environment": {"OMP_NUM_THREADS": str(threads)}},
        "hardware": {"cpu": "apple-m", "machine": "arm64", "gpu": None},
        "model_runtime_versions": {},
        "missing_provenance": {},
    }


def test_foundation_linguistic_conversation_and_reasoning_builders_support_historical_selectors(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snap1, snap2, _other, _foreign_snap = _two_snapshot_fixture(db_session, tmp_path)
    client = _client_with_session(db_session)
    try:
        # 1. Foundation explicit S1 vs default S2 + cache reuse
        f1 = client.post(f"/api/corpora/{corpus.id}/analyze", json={"snapshot_id": snap1.id})
        assert f1.status_code == 200, f1.text
        assert f1.json()["snapshot_id"] == snap1.id
        f1_again = client.post(f"/api/corpora/{corpus.id}/analyze", json={"snapshot_id": snap1.id})
        assert f1_again.json()["id"] == f1.json()["id"]
        f2 = client.post(f"/api/corpora/{corpus.id}/analyze")
        assert f2.status_code == 200
        assert f2.json()["snapshot_id"] == snap2.id

        # 2. Linguistic explicit S1 + cache reuse
        l1 = client.post(
            f"/api/corpora/{corpus.id}/linguistic-runs",
            json={"snapshot_id": snap1.id, "include_local_parser": False},
        )
        assert l1.status_code == 201, l1.text
        assert l1.json()["snapshot_id"] == snap1.id
        l1_again = client.post(
            f"/api/corpora/{corpus.id}/linguistic-runs",
            json={"snapshot_id": snap1.id, "include_local_parser": False},
        )
        assert l1_again.json()["id"] == l1.json()["id"]

        # 3. Conversation Graph pinned to explicit S1 + explicit foundation & linguistic runs
        cg1 = client.post(
            f"/api/corpora/{corpus.id}/conversation-graph-runs",
            json={
                "snapshot_id": snap1.id,
                "foundation_run_id": f1.json()["id"],
                "linguistic_run_id": l1.json()["id"],
                "include_encoder": False,
            },
        )
        assert cg1.status_code == 201, cg1.text
        assert cg1.json()["snapshot_id"] == snap1.id
        assert cg1.json()["configuration"]["candidate_feature_policy"]["dialogue_act_run_id"] == (
            f1.json()["id"]
        )
        assert cg1.json()["configuration"]["candidate_feature_policy"]["linguistic_run_id"] == (
            l1.json()["id"]
        )

        # 4. Reasoning Graph pinned to explicit S1 + explicit foundation & conversation graph runs
        rg1 = client.post(
            f"/api/corpora/{corpus.id}/reasoning-runs",
            json={
                "snapshot_id": snap1.id,
                "foundation_run_id": f1.json()["id"],
                "conversation_graph_run_id": cg1.json()["id"],
                "include_nli": False,
            },
        )
        assert rg1.status_code == 201, rg1.text
        assert rg1.json()["snapshot_id"] == snap1.id
        assert rg1.json()["configuration"]["foundation_run_id"] == f1.json()["id"]
        assert rg1.json()["configuration"]["conversation_graph_run_id"] == cg1.json()["id"]
    finally:
        app.dependency_overrides.clear()


def test_interaction_statistical_experimental_observatory_and_network_historical_selectors(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snap1, snap2, _other, _foreign_snap = _two_snapshot_fixture(db_session, tmp_path)
    f1 = DeterministicAnalyzer(db_session).analyze(corpus.id, snapshot_id=snap1.id)
    cg1 = ConversationGraphService(db_session).create(
        corpus.id, snapshot_id=snap1.id, foundation_run_id=f1.id, include_encoder=False
    )
    seg1 = SnapshotSegmentationService(db_session).build(snap1.id)
    opp1 = OpportunityService(db_session).build(snap1.id)

    client = _client_with_session(db_session)
    try:
        # 5. Interaction Dynamics pinned to S1 + explicit dependencies
        id1 = client.post(
            f"/api/corpora/{corpus.id}/interaction-dynamics",
            json={
                "snapshot_id": snap1.id,
                "segmentation_run_id": seg1.id,
                "opportunity_set_id": opp1.id,
                "foundation_run_id": f1.id,
                "conversation_graph_run_id": cg1.id,
            },
        )
        assert id1.status_code == 201, id1.text
        assert id1.json()["run"]["snapshot_id"] == snap1.id
        assert id1.json()["run"]["configuration"]["survival_segmentation_run_id"] == seg1.id
        assert id1.json()["run"]["configuration"]["opportunity_set_id"] == opp1.id
        assert id1.json()["run"]["configuration"]["reply_uncertainty_dependency"]["run_id"] == (
            cg1.id
        )
        # Historical GET /interaction-dynamics?snapshot_id=S1 after building S2
        id2 = client.post(f"/api/corpora/{corpus.id}/interaction-dynamics")
        assert id2.status_code == 201
        assert id2.json()["run"]["snapshot_id"] == snap2.id
        id1_get = client.get(
            f"/api/corpora/{corpus.id}/interaction-dynamics",
            params={"snapshot_id": snap1.id},
        )
        assert id1_get.status_code == 200
        assert id1_get.json()["run"]["snapshot_id"] == snap1.id
        assert id1_get.json()["run"]["id"] == id1.json()["run"]["id"]

        # 6. Statistical Synthesis S1 vs S2 + historical GET
        ss1 = client.post(
            f"/api/corpora/{corpus.id}/statistical-synthesis",
            json={"snapshot_id": snap1.id, "opportunity_set_id": opp1.id},
        )
        assert ss1.status_code == 201, ss1.text
        assert ss1.json()["snapshot_id"] == snap1.id
        assert ss1.json()["population_manifest"]["population_count"] == 3
        ss2 = client.post(f"/api/corpora/{corpus.id}/statistical-synthesis")
        assert ss2.status_code == 201
        assert ss2.json()["snapshot_id"] == snap2.id
        assert ss2.json()["population_manifest"]["population_count"] == 6
        ss1_get = client.get(
            f"/api/corpora/{corpus.id}/statistical-synthesis",
            params={"snapshot_id": snap1.id},
        )
        assert ss1_get.status_code == 200
        assert ss1_get.json()["artifact_id"] == ss1.json()["artifact_id"]

        # 7. Experimental Dynamics S1 vs S2 + historical GET
        ed1 = client.post(
            f"/api/corpora/{corpus.id}/experimental-dynamics",
            json={"snapshot_id": snap1.id},
        )
        assert ed1.status_code == 201, ed1.text
        assert ed1.json()["linguistic_affect_dynamics"]["messages"] == 3
        ed2 = client.post(f"/api/corpora/{corpus.id}/experimental-dynamics")
        assert ed2.status_code == 201
        assert ed2.json()["snapshot_id"] == snap2.id
        ed1_get = client.get(
            f"/api/corpora/{corpus.id}/experimental-dynamics",
            params={"snapshot_id": snap1.id},
        )
        assert ed1_get.status_code == 200
        assert ed1_get.json()["artifact_id"] == ed1.json()["artifact_id"]

        # 8. Observatory Overview S1 vs S2 + historical GET
        ob1 = client.post(
            f"/api/corpora/{corpus.id}/observatory",
            json={"snapshot_id": snap1.id},
        )
        assert ob1.status_code == 201, ob1.text
        assert ob1.json()["snapshot"]["message_count"] == 3
        ob2 = client.post(f"/api/corpora/{corpus.id}/observatory")
        assert ob2.status_code == 201
        assert ob2.json()["snapshot"]["message_count"] == 6
        ob1_get = client.get(
            f"/api/corpora/{corpus.id}/observatory",
            params={"snapshot_id": snap1.id},
        )
        assert ob1_get.status_code == 200
        assert ob1_get.json()["artifact_id"] == ob1.json()["artifact_id"]

        # Network Sequence historical GET parity (enabled by historical ReasoningGraph selector!)
        ReasoningGraphService(db_session).create(
            corpus.id,
            snapshot_id=snap1.id,
            foundation_run_id=f1.id,
            conversation_graph_run_id=cg1.id,
            include_nli=False,
        )
        ns1 = NetworkSequenceService(db_session).build(corpus.id, snapshot_id=snap1.id)
        ns2 = NetworkSequenceService(db_session).build(corpus.id, snapshot_id=snap2.id)
        assert ns1.snapshot_id == snap1.id and ns2.snapshot_id == snap2.id
        ns1_get = client.get(
            f"/api/corpora/{corpus.id}/network-sequence",
            params={"snapshot_id": snap1.id},
        )
        assert ns1_get.status_code == 200
        assert ns1_get.json()["artifact_id"] == ns1.id
    finally:
        app.dependency_overrides.clear()


def test_foreign_and_missing_snapshot_selectors_are_rejected_across_all_builders(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snap1, _snap2, other, foreign_snap = _two_snapshot_fixture(db_session, tmp_path)
    foreign_opp = OpportunityService(db_session).build(foreign_snap.id)
    db_session.commit()
    client = _client_with_session(db_session)
    try:
        for endpoint in (
            f"/api/corpora/{corpus.id}/analyze",
            f"/api/corpora/{corpus.id}/linguistic-runs",
            f"/api/corpora/{corpus.id}/conversation-graph-runs",
            f"/api/corpora/{corpus.id}/reasoning-runs",
            f"/api/corpora/{corpus.id}/interaction-dynamics",
            f"/api/corpora/{corpus.id}/statistical-synthesis",
            f"/api/corpora/{corpus.id}/experimental-dynamics",
            f"/api/corpora/{corpus.id}/observatory",
        ):
            response = client.post(endpoint, json={"snapshot_id": foreign_snap.id})
            assert response.status_code == 422, (
                f"{endpoint}: {response.status_code} {response.text}"
            )

        assert (
            client.post(
                f"/api/corpora/{corpus.id}/statistical-synthesis",
                json={"snapshot_id": "missing-snap"},
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"/api/corpora/{corpus.id}/statistical-synthesis",
                json={"snapshot_id": snap1.id, "opportunity_set_id": foreign_opp.id},
            ).status_code
            == 422
        )
        assert (
            client.get(
                f"/api/corpora/{corpus.id}/statistical-synthesis",
                params={"snapshot_id": foreign_snap.id},
            ).status_code
            == 422
        )
        assert other.id != corpus.id
    finally:
        app.dependency_overrides.clear()


def test_wrong_snapshot_incomplete_wrong_type_and_ambiguous_dependency_selectors(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snap1, snap2, _other, _foreign_snap = _two_snapshot_fixture(db_session, tmp_path)
    f1 = DeterministicAnalyzer(db_session).analyze(corpus.id, snapshot_id=snap1.id)
    f2 = DeterministicAnalyzer(db_session).analyze(corpus.id, snapshot_id=snap2.id)
    l2 = LinguisticAnalysisService(db_session).create(
        corpus.id, snapshot_id=snap2.id, include_local_parser=False
    )
    incomplete_ling = LinguisticAnalysisService(db_session).create(
        corpus.id, snapshot_id=snap1.id, include_local_parser=False, execute=False
    )
    assert incomplete_ling.status == "pending"

    cg1_a = ConversationGraphService(db_session).create(
        corpus.id, snapshot_id=snap1.id, include_encoder=False, candidate_limit=20, result_limit=3
    )
    cg1_b = ConversationGraphService(db_session).create(
        corpus.id, snapshot_id=snap1.id, include_encoder=False, candidate_limit=30, result_limit=4
    )
    assert cg1_a.id != cg1_b.id

    client = _client_with_session(db_session)
    try:
        # Wrong-snapshot dependency run -> 422
        assert (
            client.post(
                f"/api/corpora/{corpus.id}/conversation-graph-runs",
                json={
                    "snapshot_id": snap1.id,
                    "linguistic_run_id": l2.id,
                    "include_encoder": False,
                },
            ).status_code
            == 422
        )
        assert (
            client.post(
                f"/api/corpora/{corpus.id}/reasoning-runs",
                json={
                    "snapshot_id": snap1.id,
                    "foundation_run_id": f2.id,
                    "include_nli": False,
                },
            ).status_code
            == 422
        )
        # Incomplete dependency run -> 422
        assert (
            client.post(
                f"/api/corpora/{corpus.id}/conversation-graph-runs",
                json={
                    "snapshot_id": snap1.id,
                    "linguistic_run_id": incomplete_ling.id,
                    "include_encoder": False,
                },
            ).status_code
            == 422
        )
        # Wrong run_type -> 422
        assert (
            client.post(
                f"/api/corpora/{corpus.id}/reasoning-runs",
                json={
                    "snapshot_id": snap1.id,
                    "foundation_run_id": cg1_a.id,
                    "include_nli": False,
                },
            ).status_code
            == 422
        )

        # Ambiguous conversation-graph runs on S1 -> ReasoningGraph requires explicit selector
        assert (
            client.post(
                f"/api/corpora/{corpus.id}/reasoning-runs",
                json={"snapshot_id": snap1.id, "include_nli": False},
            ).status_code
            == 422
        )

        # InteractionDynamics detects ambiguity without explicit selector and disambiguates with it
        ambiguous = InteractionDynamicsService(db_session).create(corpus.id, snapshot_id=snap1.id)
        assert (
            ambiguous.configuration["reply_uncertainty_dependency"]["reason"]
            == "conversation_graph_run_resolves_ambiguously"
        )
        pinned_a = InteractionDynamicsService(db_session).create(
            corpus.id,
            snapshot_id=snap1.id,
            foundation_run_id=f1.id,
            conversation_graph_run_id=cg1_a.id,
        )
        pinned_b = InteractionDynamicsService(db_session).create(
            corpus.id,
            snapshot_id=snap1.id,
            foundation_run_id=f1.id,
            conversation_graph_run_id=cg1_b.id,
        )
        assert pinned_a.id != pinned_b.id
        assert pinned_a.configuration["reply_uncertainty_dependency"]["run_id"] == cg1_a.id
        assert pinned_b.configuration["reply_uncertainty_dependency"]["run_id"] == cg1_b.id
    finally:
        app.dependency_overrides.clear()


def test_execution_replay_reuses_compatible_environment_without_duplicate_attempt(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snap1, _snap2, _other, _foreign_snap = _two_snapshot_fixture(db_session, tmp_path)
    artifact = StatisticalSynthesisService(db_session).build(corpus.id, snapshot_id=snap1.id)
    provenance = ExecutionProvenanceService(db_session)
    initial_attempts = provenance.attempts(artifact.run_id)
    assert len(initial_attempts) == 1
    baseline_id = initial_attempts[0]["attempt_id"]
    assert initial_attempts[0]["logical_specification_hash"] == artifact.fingerprint
    assert initial_attempts[0]["output_content_hash"] is not None

    reused = ExecutionReplayService(db_session).replay(artifact.run_id, force_replay=False)
    assert reused["status"] == "reused_compatible_execution"
    assert reused["replayed"] is False
    assert reused["logical_identity_unchanged"] is True
    assert reused["producing_attempt"]["attempt_id"] == baseline_id
    assert len(provenance.attempts(artifact.run_id)) == 1


def test_execution_replay_under_incompatible_environment_retains_both_outputs_under_same_run(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snap1, _snap2, _other, _foreign_snap = _two_snapshot_fixture(db_session, tmp_path)
    artifact = StatisticalSynthesisService(db_session).build(corpus.id, snapshot_id=snap1.id)
    original_content_hash = artifact.content_hash
    original_payload = copy.deepcopy(artifact.payload)

    provenance = ExecutionProvenanceService(db_session)
    baseline_id = provenance.attempts(artifact.run_id)[0]["attempt_id"]

    replayed = ExecutionReplayService(db_session).replay(
        artifact.run_id,
        environment_override=_fake_environment(threads=8, blas="openblas", lock_hash="9" * 64),
    )
    assert replayed["status"] == "replayed"
    assert replayed["replayed"] is True
    assert replayed["run_id"] == artifact.run_id
    assert replayed["logical_identity_unchanged"] is True
    assert replayed["logical_specification_hash"] == artifact.fingerprint
    candidate_id = replayed["candidate_attempt"]["attempt_id"]
    assert candidate_id != baseline_id
    assert replayed["candidate_attempt"]["attempt_number"] == 2
    assert replayed["comparison"]["status"] == "incompatible"
    assert replayed["comparison"]["requires_separate_execution"] is True
    assert "thread_configuration" in replayed["comparison"]["environment"]["blocking_differences"]
    assert replayed["comparison"]["bitwise"]["status"] == "equal"
    assert replayed["comparison"]["numerical"]["status"] == "equivalent"
    # producing_execution MUST still cite original producing Attempt #1 (NOT the replay attempt!)
    producing = provenance.producing_execution(artifact.run_id)
    assert producing is not None
    assert producing["attempt_id"] == baseline_id
    assert producing["attempt_number"] == 1
    assert len(provenance.attempts(artifact.run_id)) == 2

    client = _client_with_session(db_session)
    try:
        out_baseline = client.get(
            f"/api/analysis-runs/{artifact.run_id}/executions/{baseline_id}/output"
        )
        out_candidate = client.get(
            f"/api/analysis-runs/{artifact.run_id}/executions/{candidate_id}/output"
        )
        assert out_baseline.status_code == 200
        assert out_candidate.status_code == 200
        assert out_baseline.json()["output_content_hash"] == (
            out_candidate.json()["output_content_hash"]
        )
        assert out_baseline.json()["output"] == out_candidate.json()["output"]

        db_session.refresh(artifact)
        assert artifact.content_hash == original_content_hash
        assert artifact.payload == original_payload

        forced = client.post(
            f"/api/analysis-runs/{artifact.run_id}/replay",
            json={"force_replay": True},
        )
        assert forced.status_code == 200, forced.text
        assert forced.json()["status"] == "replayed"
        assert forced.json()["candidate_attempt"]["attempt_number"] == 3
    finally:
        app.dependency_overrides.clear()


def test_execution_replay_detects_deterministic_discrepancy_independent_of_numerical_tolerance(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snap1, _snap2, _other, _foreign_snap = _two_snapshot_fixture(db_session, tmp_path)
    artifact = ExperimentalDynamicsService(db_session).build(corpus.id, snapshot_id=snap1.id)
    provenance = ExecutionProvenanceService(db_session)
    baseline = provenance.attempts(artifact.run_id)[0]
    baseline_output = provenance.read_attempt_output(artifact.run_id, baseline["attempt_id"])[
        "output"
    ]

    # Tiny bitwise drift that leaves the remaining declared metric (`message_count`)
    # unchanged stays numerically EQUIVALENT after lexicon retirement.
    def tiny_drift(_run: AnalysisRun) -> dict[str, Any]:
        drifted = copy.deepcopy(baseline_output)
        drifted["linguistic_affect_dynamics"]["interpretation"] = (
            f"{drifted['linguistic_affect_dynamics']['interpretation']}|bitwise-tiny"
        )
        return drifted

    replay_service = ExecutionReplayService(db_session)
    within = replay_service.replay(
        artifact.run_id,
        force_replay=True,
        compute_override=tiny_drift,
    )
    assert within["comparison"]["bitwise"]["status"] == "deterministic_replay_discrepancy"
    assert within["comparison"]["bitwise"]["equal"] is False
    assert within["comparison"]["numerical"]["status"] == "equivalent"
    assert within["comparison"]["numerical"]["results"]["message_count"]["status"] == "equivalent"

    # Large perturbation of the remaining active numeric metric -> numerical different.
    def large_drift(_run: AnalysisRun) -> dict[str, Any]:
        drifted = copy.deepcopy(baseline_output)
        drifted["linguistic_affect_dynamics"]["messages"] = (
            int(drifted["linguistic_affect_dynamics"]["messages"]) + 1
        )
        return drifted

    beyond = replay_service.replay(
        artifact.run_id,
        force_replay=True,
        compute_override=large_drift,
    )
    assert beyond["comparison"]["bitwise"]["status"] == "deterministic_replay_discrepancy"
    assert beyond["comparison"]["numerical"]["status"] == "different"
    assert beyond["comparison"]["numerical"]["results"]["message_count"]["status"] == "different"


def test_execution_replay_supports_observatory_overview_without_mutating_artifact(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snap1, _snap2, _other, _foreign_snap = _two_snapshot_fixture(db_session, tmp_path)
    ob = ObservatoryBuilder(db_session).build(corpus.id, snapshot_id=snap1.id)
    original_hash = ob.content_hash

    result = ExecutionReplayService(db_session).replay(
        ob.run_id,
        environment_override=_fake_environment(threads=4, blas="openblas"),
    )
    assert result["status"] == "replayed"
    assert result["logical_identity_unchanged"] is True
    assert result["comparison"]["bitwise"]["status"] == "equal"
    assert result["comparison"]["numerical"]["status"] == "equivalent"
    assert {"message_count", "participant_count", "reply_edge_count"} <= set(
        result["comparison"]["numerical"]["results"]
    )
    db_session.refresh(ob)
    assert ob.content_hash == original_hash


def test_real_experimental_replay_without_override_and_observatory_s1_replay_after_s2_import(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Replay Isolation", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    snap1 = _import_messages(
        db_session,
        tmp_path,
        corpus,
        [
            {
                "id": 1,
                "type": "message",
                "date": "2026-01-01T09:00:00+00:00",
                "from": "Анна",
                "from_id": "u1",
                "text": "Отлично, обсудим важный проект и методику проверки.",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-01-01T09:05:00+00:00",
                "from": "Борис",
                "from_id": "u2",
                "reply_to_message_id": 1,
                "text": "Рад обсуждать методику и проект, есть вопросы.",
            },
            {
                "id": 3,
                "type": "message",
                "date": "2026-01-01T09:10:00+00:00",
                "from": "Вера",
                "from_id": "u3",
                "reply_to_message_id": 2,
                "text": "Согласна, проект и методика требуют проверки.",
            },
        ],
        "iso-s1.json",
    )
    ed = ExperimentalDynamicsService(db_session).build(corpus.id, snapshot_id=snap1.id)
    ob = ObservatoryBuilder(db_session).build(corpus.id, snapshot_id=snap1.id)
    ann_count_before = len(
        list(db_session.scalars(select(Annotation).where(Annotation.run_id == ed.run_id)))
    )
    edge_count_before = len(
        list(db_session.scalars(select(DerivationEdge).where(DerivationEdge.run_id == ed.run_id)))
    )

    # Import S2 on a later day (>8h gap) AFTER building ob on S1
    _import_messages(
        db_session,
        tmp_path,
        corpus,
        [
            {
                "id": 1,
                "type": "message",
                "date": "2026-01-01T09:00:00+00:00",
                "from": "Анна",
                "from_id": "u1",
                "text": "Отлично, обсудим важный проект и методику проверки.",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-01-01T09:05:00+00:00",
                "from": "Борис",
                "from_id": "u2",
                "reply_to_message_id": 1,
                "text": "Рад обсуждать методику и проект, есть вопросы.",
            },
            {
                "id": 3,
                "type": "message",
                "date": "2026-01-01T09:10:00+00:00",
                "from": "Вера",
                "from_id": "u3",
                "reply_to_message_id": 2,
                "text": "Согласна, проект и методика требуют проверки.",
            },
            {
                "id": 4,
                "type": "message",
                "date": "2026-01-05T12:00:00+00:00",
                "from": "Глеб",
                "from_id": "u4",
                "text": "Новый день и новая сессия спустя четыре дня.",
            },
        ],
        "iso-s2.json",
    )

    # 1. Real experimental-dynamics replay without compute_override (zero duplicate rows!)
    ed_replay = ExecutionReplayService(db_session).replay(ed.run_id, force_replay=True)
    assert ed_replay["status"] == "replayed"
    assert ed_replay["comparison"]["bitwise"]["status"] == "equal"
    assert ed_replay["comparison"]["numerical"]["status"] == "equivalent"
    assert len(
        list(db_session.scalars(select(Annotation).where(Annotation.run_id == ed.run_id)))
    ) == ann_count_before
    assert len(
        list(db_session.scalars(select(DerivationEdge).where(DerivationEdge.run_id == ed.run_id)))
    ) == edge_count_before

    # 2. Observatory S1 replay stays bitwise identical AFTER S2 import (>8h session gap!)
    ob_replay = ExecutionReplayService(db_session).replay(ob.run_id, force_replay=True)
    assert ob_replay["status"] == "replayed"
    assert ob_replay["comparison"]["bitwise"]["status"] == "equal"
    assert ob_replay["comparison"]["numerical"]["status"] == "equivalent"
    assert {"message_count", "participant_count", "reply_edge_count"} <= set(
        ob_replay["comparison"]["numerical"]["results"]
    )


def test_foundation_retry_idempotency_and_replay_atomicity_and_failed_baseline_rejection(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snap1, _snap2, _other, _foreign_snap = _two_snapshot_fixture(db_session, tmp_path)

    # 1. Failed foundation run -> retry completes once and subsequent calls reuse it!
    first = DeterministicAnalyzer(db_session).analyze(corpus.id, snapshot_id=snap1.id)
    first.status = "failed"
    db_session.commit()
    retry_one = DeterministicAnalyzer(db_session).analyze(corpus.id, snapshot_id=snap1.id)
    retry_two = DeterministicAnalyzer(db_session).analyze(corpus.id, snapshot_id=snap1.id)
    assert retry_one.id != first.id
    assert retry_one.status == "completed"
    assert retry_two.id == retry_one.id

    # 2. Explicit failed baseline_attempt_id -> rejected with ValueError (HTTP 422)
    ss = StatisticalSynthesisService(db_session).build(corpus.id, snapshot_id=snap1.id)
    provenance = ExecutionProvenanceService(db_session)
    failed_attempt = provenance.start_attempt(
        db_session.get(AnalysisRun, ss.run_id),  # type: ignore[arg-type]
        status="failed",
    )
    db_session.commit()
    with pytest.raises(ValueError, match="not completed"):
        ExecutionReplayService(db_session).replay(
            ss.run_id, baseline_attempt_id=failed_attempt.id
        )

    # 3. Mid-replay failure rolls back cleanly without leaking phantom attempt rows!
    attempts_before = len(provenance.attempts(ss.run_id))

    def bad_compute(_run: AnalysisRun) -> dict[str, Any]:
        return {"unserializable": object()}

    with pytest.raises(TypeError):
        ExecutionReplayService(db_session).replay(
            ss.run_id, force_replay=True, compute_override=bad_compute
        )
    assert len(provenance.attempts(ss.run_id)) == attempts_before


def test_execution_replay_supports_interaction_dynamics_under_pinned_dependencies(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snap1, _snap2, _other, _foreign_snap = _two_snapshot_fixture(db_session, tmp_path)
    id_run = InteractionDynamicsService(db_session).create(corpus.id, snapshot_id=snap1.id)

    result = ExecutionReplayService(db_session).replay(
        id_run.id,
        environment_override=_fake_environment(threads=4, blas="openblas"),
    )
    assert result["status"] == "replayed"
    assert result["logical_identity_unchanged"] is True
    assert result["comparison"]["bitwise"]["status"] == "equal"
    assert result["comparison"]["numerical"]["status"] == "equivalent"
    assert {"explicit_reply_events", "survival_event_count", "coordination_dyad_count"} <= set(
        result["comparison"]["numerical"]["results"]
    )


def test_execution_replay_returns_actionable_unavailable_for_legacy_unsupported_and_corrupt_outputs(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snap1, _snap2, _other, _foreign_snap = _two_snapshot_fixture(db_session, tmp_path)
    replay_service = ExecutionReplayService(db_session)

    # 1. Legacy run without AnalysisExecutionAttempt -> unavailable
    legacy_run = AnalysisRun(
        id=new_id(),
        snapshot_id=snap1.id,
        run_type="statistical-synthesis",
        status="pending",
        progress=0,
        configuration={"fingerprint": "f" * 64},
    )
    db_session.add(legacy_run)
    db_session.commit()
    db_session.query(AnalysisRun).filter(AnalysisRun.id == legacy_run.id).update(
        {"status": "completed"}
    )
    db_session.commit()
    db_session.expire_all()
    legacy_res = replay_service.replay(legacy_run.id)
    assert legacy_res["status"] == "unavailable"
    assert legacy_res["reason"] == "legacy_execution_environment_unrecoverable"

    # 2. Baseline attempt without retained output provenance -> unavailable
    no_output_run = AnalysisRun(
        id=new_id(),
        snapshot_id=snap1.id,
        run_type="statistical-synthesis",
        status="completed",
        progress=1,
        configuration={"fingerprint": "e" * 64},
    )
    db_session.add(no_output_run)
    db_session.commit()
    no_out_res = replay_service.replay(no_output_run.id)
    assert no_out_res["status"] == "unavailable"
    assert no_out_res["reason"] == "baseline_execution_output_provenance_unavailable"

    # 3. Unsupported method -> unavailable
    foundation_run = DeterministicAnalyzer(db_session).analyze(corpus.id, snapshot_id=snap1.id)
    unsupported = replay_service.replay(foundation_run.id)
    assert unsupported["status"] == "unavailable"
    assert unsupported["reason"] == "method_replay_not_implemented_for_deterministic-foundation"

    # 4. Incomplete / missing runs -> ValueError / LookupError
    incomplete_run = AnalysisRun(
        id=new_id(),
        snapshot_id=snap1.id,
        run_type="statistical-synthesis",
        status="running",
        progress=0,
        configuration={"fingerprint": "d" * 64},
    )
    db_session.add(incomplete_run)
    db_session.commit()
    with pytest.raises(ValueError, match="completed"):
        replay_service.replay(incomplete_run.id)
    with pytest.raises(LookupError, match="not found"):
        replay_service.replay("missing-run-id")

    # 5. Tampered retained output file checksum mismatch rejected
    ob = ObservatoryBuilder(db_session).build(corpus.id, snapshot_id=snap1.id)
    attempt = db_session.scalar(
        select(AnalysisExecutionAttempt)
        .where(AnalysisExecutionAttempt.run_id == ob.run_id)
        .order_by(AnalysisExecutionAttempt.attempt_number.asc())
    )
    assert attempt is not None and attempt.output_object_path is not None
    stored_file = get_settings().object_store / attempt.output_object_path
    stored_file.write_bytes(b'{"tampered": true}')
    with pytest.raises(ValueError, match="checksum"):
        ExecutionProvenanceService(db_session).read_attempt_output(ob.run_id, attempt.id)
    assert db_session.get(AnalyticalArtifact, ob.id) is not None


def test_observatory_replay_is_bitwise_invariant_across_pythonhashseed(tmp_path: Path) -> None:
    db_path = tmp_path / "hashseed.db"
    object_store = tmp_path / "objects"
    db_url = f"sqlite:///{db_path}"

    base_env = os.environ.copy()
    base_env["PROMETHEUS_DATABASE_URL"] = db_url
    base_env["PROMETHEUS_OBJECT_STORE"] = str(object_store)
    base_env["PROMETHEUS_ALLOW_SQLITE_CREATE_ALL"] = "true"
    backend_src = str(Path(__file__).resolve().parents[1] / "src")
    base_env["PYTHONPATH"] = (
        f"{backend_src}{os.pathsep}{base_env['PYTHONPATH']}"
        if base_env.get("PYTHONPATH")
        else backend_src
    )

    setup_code = """
import json
from pathlib import Path
from sqlalchemy import select
from prometheus_observatory.database import Base, SessionLocal, engine
from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import AnalysisExecutionAttempt, Corpus, CorpusSnapshot
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.observatory import ObservatoryBuilder

Base.metadata.create_all(engine)
with SessionLocal() as session:
    corpus = Corpus(name="Hashseed Corpus", language="ru", privacy_policy="LOCAL_ONLY")
    session.add(corpus)
    session.commit()
    # Tied frequencies across 108 distinct Cyrillic terms (>80 vocab cap) and tied participants
    messages = []
    senders = [("Анна", "u1"), ("Борис", "u2"), ("Вера", "u3")]
    prefixes = [
        "аа", "аб", "ав", "аг", "ад", "ае", "аж", "аз", "аи",
        "ба", "бб", "бв", "бг", "бд", "бе", "бж", "бз", "би",
    ]
    vocab_groups = [
        [f"термин{p}{w}" for w in ("альфа", "бета", "гамма", "дельта", "эпсилон", "дзета")]
        for p in prefixes
    ]
    msg_id = 1
    for rep in range(6):
        for words in vocab_groups:
            name, uid = senders[(msg_id - 1) % len(senders)]
            reply_to = msg_id - 1 if msg_id > 1 and msg_id % 2 == 0 else None
            day = 1 + (msg_id // 10)
            hour = 9 + (msg_id % 10)
            item = {
                "id": msg_id,
                "type": "message",
                "date": f"2026-01-{day:02d}T{hour:02d}:00:00+00:00",
                "from": name,
                "from_id": uid,
                "text": " ".join(words) + " общийдискуссия проект методика",
            }
            if reply_to is not None:
                item["reply_to_message_id"] = reply_to
            messages.append(item)
            msg_id += 1
    export_path = Path(r"__EXPORT_PATH__")
    payload = {"id": "chat-hashseed", "name": "Hashseed", "messages": messages}
    export_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    store = ContentAddressedStore(Path(r"__IMPORT_STORE__"))
    with export_path.open("rb") as handle:
        stored = store.put_stream(handle)
    ImportService(session).import_object(
        corpus, stored, "hashseed.json", "application/json", "telegram"
    )
    snapshot = session.scalar(
        select(CorpusSnapshot)
        .where(CorpusSnapshot.corpus_id == corpus.id)
        .order_by(CorpusSnapshot.created_at.desc())
    )
    ob = ObservatoryBuilder(session).build(corpus.id, snapshot_id=snapshot.id)
    attempt = session.scalar(
        select(AnalysisExecutionAttempt)
        .where(AnalysisExecutionAttempt.run_id == ob.run_id)
        .order_by(AnalysisExecutionAttempt.attempt_number.asc())
    )
    print(json.dumps({"run_id": ob.run_id, "baseline_hash": attempt.output_content_hash}))
""".replace("__EXPORT_PATH__", str(tmp_path / "hashseed.json")).replace(
        "__IMPORT_STORE__", str(tmp_path / "import-objects")
    )

    setup_env = {**base_env, "PYTHONHASHSEED": "1"}
    setup_proc = subprocess.run(
        [sys.executable, "-c", setup_code],
        env=setup_env,
        capture_output=True,
        text=True,
        check=True,
    )
    setup_data = json.loads(setup_proc.stdout.strip().splitlines()[-1])
    run_id = setup_data["run_id"]
    baseline_hash = setup_data["baseline_hash"]

    replay_code = f"""
import json
from prometheus_observatory.database import SessionLocal
from prometheus_observatory.replay import ExecutionReplayService

with SessionLocal() as session:
    result = ExecutionReplayService(session).replay({run_id!r}, force_replay=True)
    print(json.dumps({{
        "status": result["status"],
        "output_content_hash": result["candidate_attempt"]["output_content_hash"],
        "bitwise": result["comparison"]["bitwise"]["status"],
        "numerical": result["comparison"]["numerical"]["status"],
    }}))
"""
    seen_hashes = {baseline_hash}
    for seed in ("1", "2", "42", "999"):
        proc = subprocess.run(
            [sys.executable, "-c", replay_code],
            env={**base_env, "PYTHONHASHSEED": seed},
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"seed={seed} stderr={proc.stderr}"
        payload = json.loads(proc.stdout.strip().splitlines()[-1])
        assert payload["status"] == "replayed", f"seed={seed}: {payload}"
        assert payload["bitwise"] == "equal", f"seed={seed}: {payload}"
        assert payload["numerical"] == "equivalent", f"seed={seed}: {payload}"
        seen_hashes.add(payload["output_content_hash"])
    assert len(seen_hashes) == 1
