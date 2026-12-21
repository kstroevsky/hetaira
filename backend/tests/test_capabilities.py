from __future__ import annotations

from fastapi.testclient import TestClient

from prometheus_observatory.capabilities import (
    CANONICAL_ACTIVE_CONTINUATION_IDS,
    CANONICAL_AUDIT_IDS,
    CANONICAL_DEFERRED_IDS,
    EvaluationState,
    ImplementationState,
    PlanDisposition,
    PromotionState,
    capability_inventory,
    capability_verification_summary,
    validate_capability_inventory,
)
from prometheus_observatory.main import app


def test_capability_inventory_keeps_lifecycle_dimensions_independent() -> None:
    inventory = capability_inventory()

    assert inventory.parent_ids == [f"NLP-{index:02d}" for index in range(1, 23)]
    assert inventory.counts["implementation_state"] == {"IMPLEMENTED": 41}
    assert inventory.denominators.active_continuation_obligations == {
        "total": 39,
        "represented": 39,
        "implemented": 39,
    }
    assert inventory.denominators.active_capability_children == {
        "total": 41,
        "current_obligation_children": 40,
        "historical_stage_records": 1,
    }
    assert inventory.denominators.deferred_obligations == {
        "total": 25,
        "deferred_challengers": 22,
        "deferred_guardrails": 3,
    }
    assert inventory.denominators.audit_coverage == {
        "total_canonical_audits": 40,
        "mapped_audits": 40,
    }
    assert inventory.denominators.scientific_maturity == {
        "total_current_children": 40,
        "unevaluated": 35,
        "reference_evaluated": 5,
        "validated": 0,
        "provisional": 40,
        "promoted": 0,
        "retired": 0,
    }

    # Historical FIX-03-A is preserved for lineage without double-counting current completion
    historical_fix03 = next(record for record in inventory.children if record.id == "FIX-03-A")
    assert historical_fix03.counts_as_current_obligation is False
    assert historical_fix03.superseded_by == "FIX-03-C1"
    assert historical_fix03.disposition == PlanDisposition.SUPERSEDED
    assert inventory.counts["disposition"] == {"active": 40, "superseded": 1}

    feature_dependencies = next(record for record in inventory.children if record.id == "RUN-01-B1")
    assert feature_dependencies.implementation_state == "IMPLEMENTED"
    assert feature_dependencies.evaluation_state == "UNEVALUATED"
    assert feature_dependencies.promotion_state == "PROVISIONAL"
    assert "SemanticStateWorkbench.test.tsx" in feature_dependencies.tests
    assert "test_stance_trajectories.py" in feature_dependencies.tests
    assert "review/dependency state" in feature_dependencies.intended_behavior
    assert "no embedding-to-TF-IDF fallback" in feature_dependencies.configuration

    segmentation = next(record for record in inventory.children if record.id == "RUN-02-B1")
    assert segmentation.implementation_state == "IMPLEMENTED"
    assert segmentation.evaluation_state == "UNEVALUATED"
    assert segmentation.promotion_state == "PROVISIONAL"
    assert "AUD-33" in segmentation.audit_ids
    assert "test_network_sequence.py" in segmentation.tests
    assert "legacy rows retained for compatibility" in segmentation.configuration

    population_provenance = next(
        record for record in inventory.children if record.id == "RUN-03-B1"
    )
    assert population_provenance.implementation_state == "IMPLEMENTED"
    assert population_provenance.evaluation_state == "UNEVALUATED"
    assert population_provenance.promotion_state == "PROVISIONAL"
    assert "test_experimental_dynamics.py" in population_provenance.tests
    assert "historical legacy edges remain intact" in population_provenance.configuration

    execution_provenance = next(
        record for record in inventory.children if record.id == "RUN-04-B1"
    )
    assert execution_provenance.implementation_state == "IMPLEMENTED"
    assert execution_provenance.evaluation_state == "UNEVALUATED"
    assert execution_provenance.promotion_state == "PROVISIONAL"
    assert "executions/compare" in " ".join(execution_provenance.implementation_evidence)
    assert "replay.py" in execution_provenance.implementation_evidence
    assert "bitwise replay" in execution_provenance.configuration

    observation = next(record for record in inventory.children if record.id == "OBS-01-B1")
    assert observation.implementation_state == "IMPLEMENTED"
    assert observation.evaluation_state == "UNEVALUATED"
    assert observation.promotion_state == "PROVISIONAL"
    assert observation.producer == "hetaira.source-completeness.v3"
    assert "trust-gated documented export boundaries" in observation.configuration

    opportunity = next(record for record in inventory.children if record.id == "OBS-02-B1")
    assert opportunity.implementation_state == "IMPLEMENTED"
    assert opportunity.evaluation_state == "UNEVALUATED"
    assert opportunity.promotion_state == "PROVISIONAL"
    assert opportunity.producer == "hetaira.opportunity-policy.v2"
    assert "trustworthy pre-event membership" in opportunity.configuration

    availability = next(record for record in inventory.children if record.id == "OBS-03-B1")
    assert availability.canonical_requirement_id == "OBS-03"
    assert availability.tranche == "B"
    assert "AUD-37" in availability.audit_ids
    assert availability.implementation_state == "IMPLEMENTED"
    assert availability.promotion_state == "PROVISIONAL"

    survival = next(record for record in inventory.children if record.id == "FIX-03-C1")
    assert survival.tranche == "C"
    assert survival.implementation_state == "IMPLEMENTED"
    assert survival.evaluation_state == "REFERENCE_EVALUATED"
    assert survival.promotion_state == "PROVISIONAL"
    assert survival.producer == "interaction-dynamics@0.12.0"

    reply_evidence = next(record for record in inventory.children if record.id == "FIX-01-A")
    assert reply_evidence.implementation_state == "IMPLEMENTED"
    assert reply_evidence.evaluation_state == "UNEVALUATED"
    assert reply_evidence.promotion_state == "PROVISIONAL"
    assert reply_evidence.producer == "conversation-graph-rules-ru@0.8.0"

    argument_abstention = next(record for record in inventory.children if record.id == "FIX-02-A")
    assert argument_abstention.implementation_state == "IMPLEMENTED"
    assert argument_abstention.promotion_state == "PROVISIONAL"
    assert argument_abstention.producer == "argument-relation-rules@0.4.0"

    coordination = next(record for record in inventory.children if record.id == "FIX-04-C1")
    assert coordination.tranche == "C"
    assert coordination.implementation_state == "IMPLEMENTED"
    assert coordination.evaluation_state == "UNEVALUATED"
    assert coordination.producer == "interaction-dynamics@0.12.0"

    null_worlds = next(record for record in inventory.children if record.id == "STAT-01-C1")
    assert null_worlds.tranche == "C"
    assert null_worlds.implementation_state == "IMPLEMENTED"
    assert null_worlds.evaluation_state == "REFERENCE_EVALUATED"
    assert null_worlds.promotion_state == "PROVISIONAL"

    families = next(record for record in inventory.children if record.id == "STAT-02-C1")
    assert families.tranche == "C"
    assert families.implementation_state == "IMPLEMENTED"
    assert families.evaluation_state == "REFERENCE_EVALUATED"
    assert families.promotion_state == "PROVISIONAL"

    guarded_fits = next(record for record in inventory.children if record.id == "STAT-03-C1")
    assert guarded_fits.tranche == "C"
    assert guarded_fits.implementation_state == "IMPLEMENTED"
    assert guarded_fits.evaluation_state == "UNEVALUATED"
    assert guarded_fits.promotion_state == "PROVISIONAL"
    assert guarded_fits.producer == "hetaira.fit-eligibility.v2"

    # Approved A-F tranche reconciliation preserves implementation chronology separately
    bounded_execution = next(record for record in inventory.children if record.id == "OPS-01-D1")
    assert bounded_execution.tranche == "B"
    assert bounded_execution.implementation_chronology == "D"
    assert bounded_execution.evaluation_state == "REFERENCE_EVALUATED"
    assert bounded_execution.audit_ids == ["AUD-03", "AUD-35"]
    assert any(
        "ops-01-analysis-scale-1m-5dc6b99.json" in item
        for item in bounded_execution.implementation_evidence
    )

    immutable_payloads = next(record for record in inventory.children if record.id == "OPS-02-D1")
    assert immutable_payloads.tranche == "B"
    assert immutable_payloads.implementation_chronology == "D"
    assert immutable_payloads.implementation_commit == "8adec0a"
    assert "pgvector remains a deferred derived index" in immutable_payloads.configuration

    reply_features = next(
        record for record in inventory.children if record.id == "NLP-01-FEATURES-D1"
    )
    assert reply_features.tranche == "D"
    assert reply_features.method_role == "CHALLENGER"

    language_routing = next(
        record for record in inventory.children if record.id == "NLP-03-LANGUAGE-D1"
    )
    assert language_routing.tranche == "D"
    assert language_routing.producer == "hetaira.language-routing.v2"

    semantic_change = next(record for record in inventory.children if record.id == "SEM-01-D1")
    assert semantic_change.tranche == "D"
    assert semantic_change.parent_id == "NLP-11"
    assert "LAB-01-D1" in semantic_change.dependencies

    semantic_identity = next(record for record in inventory.children if record.id == "DOM-01-D1")
    assert semantic_identity.tranche == "D"
    assert semantic_identity.parent_id == "NLP-22"
    assert semantic_identity.audit_ids == ["AUD-29"]

    stance_trajectories = next(
        record for record in inventory.children if record.id == "DOM-02-D1"
    )
    assert stance_trajectories.tranche == "E"
    assert stance_trajectories.implementation_chronology == "D"
    assert stance_trajectories.parent_id == "NLP-15"
    assert "OBS-03" in stance_trajectories.dependencies

    outcomes = next(record for record in inventory.children if record.id == "DOM-03-D1")
    assert outcomes.tranche == "E"
    assert outcomes.implementation_chronology == "D"
    assert outcomes.parent_id == "NLP-17"
    assert outcomes.audit_ids == ["AUD-31", "AUD-32"]

    knowledge_flow = next(record for record in inventory.children if record.id == "DOM-04-D1")
    assert knowledge_flow.tranche == "F"
    assert knowledge_flow.implementation_chronology == "D"
    assert knowledge_flow.parent_id == "NLP-09"
    assert knowledge_flow.audit_ids == ["AUD-28", "AUD-30"]

    for ref_id in (
        "REF-01-D1",
        "REF-01-D2",
        "REF-02-D1",
        "REF-03-D1",
        "REF-04-D1",
        "REF-05-D1",
    ):
        ref_record = next(record for record in inventory.children if record.id == ref_id)
        assert ref_record.tranche == "D"
        assert ref_record.promotion_state == "PROVISIONAL"

    recovery_lab = next(record for record in inventory.children if record.id == "LAB-01-D1")
    assert recovery_lab.tranche == "C"
    assert recovery_lab.implementation_chronology == "D"
    assert recovery_lab.producer == "recovery-lab@0.3.0"

    specification_lab = next(record for record in inventory.children if record.id == "LAB-02-D1")
    assert specification_lab.tranche == "F"
    assert specification_lab.implementation_chronology == "D"

    uncertainty_lab = next(record for record in inventory.children if record.id == "LAB-03-D1")
    assert uncertainty_lab.tranche == "F"
    assert uncertainty_lab.implementation_chronology == "D"

    topic_state_lab = next(record for record in inventory.children if record.id == "LAB-04-D1")
    assert topic_state_lab.tranche == "C"
    assert topic_state_lab.implementation_chronology == "D"

    network_lab = next(record for record in inventory.children if record.id == "LAB-05-D1")
    assert network_lab.tranche == "C"
    assert network_lab.implementation_chronology == "D"

    # Cross-cutting mappings cover PLAN-01, GOV-02, TEST-01
    for cross_id, req_id in (
        ("PLAN-01-A", "PLAN-01"),
        ("GOV-02-A", "GOV-02"),
        ("TEST-01-F1", "TEST-01"),
    ):
        rec = next(record for record in inventory.children if record.id == cross_id)
        assert rec.canonical_requirement_id == req_id
        assert rec.promotion_state == "PROVISIONAL"

    # Deferred records expose exact deferral reasons and unlock conditions
    assert {record.canonical_requirement_id for record in inventory.deferred_children} == set(
        CANONICAL_DEFERRED_IDS
    )
    assert len(CANONICAL_ACTIVE_CONTINUATION_IDS) == 39
    assert len(CANONICAL_AUDIT_IDS) == 40


def test_capability_inventory_consistency_validator_and_git_commits() -> None:
    inventory = capability_inventory()
    assert validate_capability_inventory(inventory, verify_git_commits=True) == []

    summary = capability_verification_summary(inventory, verify_git_commits=True)
    assert summary["consistency_status"] == "valid"
    assert summary["consistency_errors"] == []
    assert summary["historical_verification_preserved"] is True

    # Negative 1: Omitting an active obligation fails consistency
    omitted = inventory.model_copy(
        deep=True,
        update={
            "children": [
                record
                for record in inventory.children
                if record.canonical_requirement_id != "OBS-03"
            ]
        },
    )
    omitted_errors = validate_capability_inventory(omitted)
    assert any("OBS-03" in err for err in omitted_errors)
    assert any("AUD-37" in err for err in omitted_errors)

    # Negative 2: Unresolved dependency fails consistency
    broken_dep = inventory.model_copy(deep=True)
    broken_dep.children[0].dependencies.append("NONEXISTENT-REQ-99")
    assert any("NONEXISTENT-REQ-99" in err for err in validate_capability_inventory(broken_dep))

    # Negative 3: Fabricated git commit SHA fails commit verification
    bad_commit = inventory.model_copy(deep=True)
    bad_commit.children[0].implementation_commit = "deadbeefdeadbeef"
    assert any(
        "deadbeefdeadbeef" in err
        for err in validate_capability_inventory(bad_commit, verify_git_commits=True)
    )

    # Negative 4: Unsupported VALIDATED / PROMOTED lifecycle claim fails consistency
    bad_lifecycle = inventory.model_copy(deep=True)
    bad_lifecycle.children[0].evaluation_state = EvaluationState.VALIDATED
    bad_lifecycle.children[0].promotion_state = PromotionState.PROMOTED
    lifecycle_errors = validate_capability_inventory(bad_lifecycle)
    assert any("VALIDATED" in err for err in lifecycle_errors)
    assert any("PROMOTED" in err for err in lifecycle_errors)

    # Negative 5: Deferred record marked IMPLEMENTED, VALIDATED, or missing unlock fails
    bad_deferred = inventory.model_copy(deep=True)
    bad_deferred.deferred_children[0].implementation_state = ImplementationState.IMPLEMENTED
    bad_deferred.deferred_children[0].evaluation_state = EvaluationState.VALIDATED
    bad_deferred.deferred_children[0].unlock_condition = ""
    deferred_errors = validate_capability_inventory(bad_deferred)
    assert any("PLANNED" in err for err in deferred_errors)
    assert any("UNEVALUATED" in err for err in deferred_errors)
    assert any("unlock_condition" in err for err in deferred_errors)

    # Negative 6: Active child with non-active disposition fails
    bad_disp = inventory.model_copy(deep=True)
    bad_disp.children[0].disposition = PlanDisposition.DEFERRED
    assert any("active disposition" in err for err in validate_capability_inventory(bad_disp))

    # Negative 7: Denominator and counts drift fails consistency
    for mutator, expected_msg in (
        (
            lambda inv: inv.denominators.active_continuation_obligations.__setitem__(
                "implemented", 0
            ),
            "active_continuation_obligations",
        ),
        (
            lambda inv: inv.denominators.scientific_maturity.__setitem__("promoted", 40),
            "scientific_maturity",
        ),
        (
            lambda inv: inv.denominators.tranche_counts.update(
                {"A": 40, "B": 0, "C": 0, "D": 0, "E": 0, "F": 0}
            ),
            "tranche_counts",
        ),
        (
            lambda inv: inv.denominators.deferred_obligations.__setitem__("total", 0),
            "deferred_obligations",
        ),
        (
            lambda inv: inv.denominators.audit_coverage.__setitem__("mapped_audits", 0),
            "audit_coverage",
        ),
        (
            lambda inv: inv.counts["implementation_state"].__setitem__("IMPLEMENTED", 1),
            "inventory counts",
        ),
    ):
        corrupted = inventory.model_copy(deep=True)
        mutator(corrupted)
        errs = validate_capability_inventory(corrupted)
        assert any(expected_msg in err for err in errs), f"{expected_msg}: {errs}"


def test_capabilities_http_endpoints_project_canonical_inventory() -> None:
    client = TestClient(app)
    response = client.get("/api/capabilities")
    assert response.status_code == 200
    payload = response.json()
    assert payload["projection_version"] == "hetaira.canonical-completion-projection.v1"
    assert len(payload["parent_ids"]) == 22
    assert len(payload["children"]) == 41
    assert len(payload["deferred_children"]) == 25
    assert payload["denominators"]["active_continuation_obligations"]["represented"] == 39
    assert payload["denominators"]["scientific_maturity"]["promoted"] == 0

    summary_resp = client.get("/api/capabilities/summary")
    assert summary_resp.status_code == 200
    summary = summary_resp.json()
    assert summary["consistency_status"] == "valid"
    assert summary["denominators"] == payload["denominators"]
