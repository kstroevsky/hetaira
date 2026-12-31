from __future__ import annotations

import math

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.execution_provenance import ExecutionProvenanceService
from prometheus_observatory.models import (
    AnalysisRun,
    Corpus,
    CorpusSnapshot,
    SimulationRun,
    SimulationScenario,
    new_id,
)
from prometheus_observatory.recovery_lab import (
    DEVELOPMENT,
    HELD_OUT_EVALUATION,
    RecoveryLabService,
)


def make_corpus(session: Session) -> tuple[Corpus, CorpusSnapshot]:
    corpus = Corpus(name="Recovery laboratory", language="ru", privacy_policy="LOCAL_ONLY")
    session.add(corpus)
    session.flush()
    snapshot = CorpusSnapshot(
        id=new_id(),
        corpus_id=corpus.id,
        source_hash="a" * 64,
        parent_snapshot_id=None,
        manifest_hash="b" * 64,
        message_count=0,
        label="execution-anchor",
    )
    session.add(snapshot)
    session.commit()
    return corpus, snapshot


def test_reference_scenarios_cover_required_recovery_conditions() -> None:
    templates = RecoveryLabService.templates()
    templates_again = RecoveryLabService.templates()

    assert templates == templates_again
    assert {
        "receiver_choice",
        "survival",
        "change_point",
        "hmm",
        "receiver_null",
        "community",
        "semantic_change_apd",
        "hawkes_timing",
    } <= {item["engine"] for item in templates}
    conditions = {condition for item in templates for condition in item["conditions"]}
    assert {
        "no_effect",
        "stationary",
        "weak_effects",
        "short_histories",
        "actor_churn",
        "irregular_gaps",
        "informative_truncation_missingness",
        "misspecification",
        "spurious_missed_relational_events",
    } <= conditions
    assert all(item["development_seed_schedule"] for item in templates)
    assert all(item["held_out_seed_schedule_hash"] for item in templates)
    assert all(item["held_out_seed_values_exposed"] is False for item in templates)


def test_simulation_run_is_idempotent_immutable_and_execution_provenanced(
    db_session: Session,
) -> None:
    corpus, snapshot = make_corpus(db_session)
    service = RecoveryLabService(db_session)
    advertised_preflight = service.template_preflights(corpus.id)["receiver-choice-stationary"]

    report = service.run_template(corpus.id, "receiver-choice-stationary")
    repeated = service.run_template(corpus.id, "receiver-choice-stationary")

    assert repeated.id == report.id
    simulation_run = db_session.scalar(
        select(SimulationRun).where(SimulationRun.analysis_run_id == report.analysis_run_id)
    )
    assert simulation_run is not None
    scenario = db_session.get(SimulationScenario, simulation_run.scenario_id)
    assert scenario is not None
    assert scenario.snapshot_id == snapshot.id
    assert scenario.manifest_role == DEVELOPMENT
    assert scenario.estimator_configuration["analysis_version"] == "interaction-dynamics@0.12.0"
    assert report.evidence_status == "development_measurement_only"
    assert report.interpretation_scope["scientific_fit_gate_updated"] is False
    assert report.metrics["availability_rate"] == 1.0
    assert report.metrics["coefficient_rmse_n"] == scenario.repetitions
    assert report.metrics["coefficient_bias_repetition_n"] == scenario.repetitions
    assert report.metrics["coefficient_bias_reciprocity_n"] == scenario.repetitions
    assert "computational_ms_mean" not in report.metrics
    payload = service.report_payload(report)
    computational_cost = payload["scenarios"][0]["computational_cost"]
    assert computational_cost["wall_clock_ms"] >= 0
    assert computational_cost["mean_repetition_ms"] >= 0
    assert len(computational_cost["repetition_ms"]) == scenario.repetitions

    run = db_session.get(AnalysisRun, report.analysis_run_id)
    assert run is not None
    assert run.status == "completed"
    assert run.configuration["snapshot_role"] == "execution_framework_anchor_not_simulation_input"
    preflight = run.configuration["resource_preflight"]
    assert preflight == advertised_preflight
    assert preflight["estimated_input"]["unit"] == "synthetic_work_units"
    assert preflight["estimated_input"]["units"] == 72 * scenario.repetitions
    assert preflight["estimated_input"]["messages"] is None
    assert preflight["estimated_input"]["basis"] == (
        "synthetic_event_count_times_declared_repetitions"
    )
    execution = ExecutionProvenanceService(db_session).producing_execution(run.id)
    assert execution is not None
    assert execution["status"] == "completed"

    scenario.truth = {"mutated": True}
    with pytest.raises(ValueError, match="SimulationScenario is immutable"):
        db_session.flush()
    db_session.rollback()


def test_short_unknown_and_deferred_engines_withhold_interpretation(db_session: Session) -> None:
    corpus, _snapshot = make_corpus(db_session)
    service = RecoveryLabService(db_session)

    reports = {
        template: service.run_template(corpus.id, template)
        for template in (
            "receiver-choice-short-history",
            "hmm-short-history",
            "change-point-unknown-missingness",
            "hawkes-fitted-model-required",
        )
    }

    assert all(report.evidence_status == "engine_unavailable" for report in reports.values())
    assert reports["receiver-choice-short-history"].metrics["availability_rate"] == 0
    assert reports["hmm-short-history"].metrics["availability_rate"] == 0
    assert reports["change-point-unknown-missingness"].metrics["availability_rate"] == 0
    assert reports["hawkes-fitted-model-required"].metrics["availability_rate"] == 0

    hawkes_payload = service.report_payload(reports["hawkes-fitted-model-required"])
    outcome = hawkes_payload["scenarios"][0]["result_summary"]["repetition_outcomes"][0]
    assert outcome["reason"] == "fitted_hawkes_timing_model_not_available"
    assert "not_a_fitted_hawkes_model" in " ".join(outcome["limitations"])


def test_recovery_reports_measure_error_coverage_location_and_aligned_states(
    db_session: Session,
) -> None:
    corpus, _snapshot = make_corpus(db_session)
    service = RecoveryLabService(db_session)

    survival = service.run_template(corpus.id, "survival-independent-censoring")
    change = service.run_template(corpus.id, "change-point-weak-shift")
    hmm = service.run_template(corpus.id, "hmm-two-state-weak")

    assert survival.metrics["median_relative_error_n"] > 0
    assert survival.metrics["median_bias_minutes_n"] > 0
    assert survival.metrics["median_relative_bias_n"] > 0
    assert 0 <= survival.metrics["interval_coverage_95"] <= 1
    assert survival.metrics["interval_point_count_mean"] > 0
    assert change.metrics["changepoint_location_error_n"] > 0
    assert change.metrics["changepoint_location_bias_n"] > 0
    assert change.metrics["changepoint_location_error_mean"] >= 0
    assert 0 <= change.metrics["detection_power"] <= 1

    assert hmm.metrics["state_recovery_accuracy_n"] > 0
    assert 0 <= hmm.metrics["state_recovery_accuracy_mean"] <= 1
    hmm_payload = service.report_payload(hmm)
    outcomes = hmm_payload["scenarios"][0]["result_summary"]["repetition_outcomes"]
    assert any(item.get("label_alignment", {}).get("status") == "available" for item in outcomes)
    assert all(
        set(item["state_model_comparison"]["models"]) == {"1", "2", "3"}
        for item in outcomes
        if item["status"] == "available"
    )
    assert hmm.metrics["two_state_bootstrap_assignment_agreement_n"] > 0
    assert 0 <= hmm.metrics["two_state_bootstrap_assignment_agreement_mean"] <= 1


def test_null_and_community_recovery_keep_family_and_label_metrics(db_session: Session) -> None:
    corpus, _snapshot = make_corpus(db_session)
    service = RecoveryLabService(db_session)

    null = service.run_template(corpus.id, "receiver-null-exchangeable")
    power = service.run_template(corpus.id, "receiver-null-sender-association")
    community = service.run_template(corpus.id, "community-planted-churn")

    assert 0 <= null.metrics["false_discovery_rate"] <= 1
    assert 0 <= power.metrics["detection_power"] <= 1
    assert 0 <= power.metrics["false_discovery_rate"] <= 1
    assert 0 <= community.metrics["community_recovery_accuracy_mean"] <= 1
    assert -1 <= community.metrics["adjusted_rand_index_mean"] <= 1
    assert community.metrics["observed_actor_fraction_mean"] <= 1
    assert community.metrics["lineage_actor_continuity_accuracy_n"] > 0
    assert 0 <= community.metrics["lineage_actor_continuity_accuracy_mean"] <= 1
    assert community.metrics["lineage_persistent_actor_count_mean"] > 0
    community_payload = service.report_payload(community)
    outcomes = community_payload["scenarios"][0]["result_summary"]["repetition_outcomes"]
    assert any(
        item.get("lineage_recovery", {}).get("status") == "available"
        for item in outcomes
    )
    sensitivity = next(
        item["lineage_sensitivity"]
        for item in outcomes
        if item.get("lineage_sensitivity", {}).get("status") == "available"
    )
    assert sensitivity["mode"] == "development_candidate_grid"
    assert sensitivity["selected_parameters"] is None
    assert len(sensitivity["rows"]) == 9


def test_community_recovery_freezes_lineage_policy_and_evaluates_resolution_sensitivity(
    db_session: Session,
) -> None:
    corpus, _snapshot = make_corpus(db_session)
    service = RecoveryLabService(db_session)
    development = service.run_template(corpus.id, "community-planted-churn")
    production_parameters = {
        "overlap_metric": "jaccard",
        "minimum_overlap_fraction": 0.5,
        "leiden_resolution": 1.0,
        "resolution_sensitivity_values": [0.5, 1.0, 1.5],
    }

    contract = service.freeze_contract(
        corpus.id,
        development_report_ids=[development.id],
        recovery_tolerances={"availability_rate": {"operator": ">=", "value": 0.0}},
        sample_eligibility_rules={"actors": {"operator": ">=", "value": 1.0}},
        production_parameters=production_parameters,
    )
    assert contract.interpretation_scope["production_parameters"] == production_parameters
    assert contract.interpretation_scope["development_grid"]["coverage_status"] == "complete"

    held_out = service.evaluate_held_out_manifest(corpus.id, contract.id)

    assert held_out.evidence_status == "held_out_manifest_passed"
    assert held_out.interpretation_scope["production_parameters"] == production_parameters
    payload = service.report_payload(held_out)
    outcome = payload["scenarios"][0]["result_summary"]["repetition_outcomes"][0]
    assert outcome["lineage_sensitivity"]["mode"] == "held_out_frozen_production_policy"
    assert outcome["lineage_sensitivity"]["selected_parameters"] == production_parameters
    assert len(outcome["lineage_sensitivity"]["rows"]) == 3
    aggregate = payload["scenarios"][0]["result_summary"]["aggregate_metrics"]
    assert aggregate["lineage_resolution_sensitivity_min_continuity_accuracy_n"] > 0
    assert aggregate["lineage_resolution_sensitivity_continuity_range_n"] > 0


def test_community_recovery_contract_refuses_unfrozen_or_unexplored_policy(
    db_session: Session,
) -> None:
    corpus, _snapshot = make_corpus(db_session)
    service = RecoveryLabService(db_session)
    development = service.run_template(corpus.id, "community-planted-churn")
    kwargs = {
        "development_report_ids": [development.id],
        "recovery_tolerances": {"availability_rate": {"operator": ">=", "value": 0.0}},
        "sample_eligibility_rules": {"actors": {"operator": ">=", "value": 1.0}},
    }

    with pytest.raises(ValueError, match="explicit frozen production_parameters"):
        service.freeze_contract(corpus.id, **kwargs)

    with pytest.raises(ValueError, match="development simulation candidate grid"):
        service.freeze_contract(
            corpus.id,
            **kwargs,
            production_parameters={
                "overlap_metric": "jaccard",
                "minimum_overlap_fraction": 0.6,
                "leiden_resolution": 1.0,
                "resolution_sensitivity_values": [0.5, 1.0, 1.5],
            },
        )


def test_contract_freeze_separates_development_from_one_time_held_out_evaluation(
    db_session: Session,
) -> None:
    corpus, _snapshot = make_corpus(db_session)
    service = RecoveryLabService(db_session)
    development = service.run_template(corpus.id, "survival-independent-censoring")

    # Deliberately permissive mechanical thresholds: this test verifies contract semantics,
    # not scientific adequacy. Production code provides no default recovery threshold.
    contract = service.freeze_contract(
        corpus.id,
        development_report_ids=[development.id],
        recovery_tolerances={"availability_rate": {"operator": ">=", "value": 0.0}},
        sample_eligibility_rules={"sample_size": {"operator": ">=", "value": 1.0}},
    )
    assert contract.evidence_status == "frozen_development_contract"
    assert contract.interpretation_scope["held_out_evaluation_required"] is True
    assert contract.interpretation_scope["development_grid"]["scenario_template_ids"] == [
        "survival-independent-censoring"
    ]
    assert contract.interpretation_scope["development_grid"]["coverage_status"] == "partial"
    assert contract.interpretation_scope["held_out_manifest"]["seed_values_exposed"] is False
    assert contract.interpretation_scope["held_out_manifest"]["content_hash"]
    contract_run = db_session.get(AnalysisRun, contract.analysis_run_id)
    assert contract_run is not None
    contract_preflight = contract_run.configuration["resource_preflight"]
    assert contract_preflight["estimated_input"]["units"] == 1
    assert contract_preflight["estimated_input"]["unit"] == "development_recovery_reports"

    with pytest.raises(ValueError, match="frozen engine manifest"):
        service.run_template(
            corpus.id,
            "survival-independent-censoring",
            manifest_role=HELD_OUT_EVALUATION,
        )

    held_out = service.evaluate_held_out_manifest(corpus.id, contract.id)
    repeated = service.evaluate_held_out_manifest(corpus.id, contract.id)
    assert repeated.id == held_out.id
    assert held_out.report_kind == "held_out_manifest_evaluation"
    assert held_out.evidence_status == "held_out_manifest_passed"
    assert held_out.contract_evaluation["status"] == "passed_for_held_out_manifest"
    assert held_out.interpretation_scope["scientific_fit_gate_updated"] is False

    development_run = db_session.get(SimulationRun, development.simulation_run_ids[0])
    held_out_run = db_session.get(SimulationRun, held_out.simulation_run_ids[0])
    assert development_run is not None and held_out_run is not None
    development_scenario = db_session.get(SimulationScenario, development_run.scenario_id)
    held_out_scenario = db_session.get(SimulationScenario, held_out_run.scenario_id)
    assert development_scenario is not None and held_out_scenario is not None
    assert set(development_scenario.seed_schedule).isdisjoint(held_out_scenario.seed_schedule)
    held_out_payload = service.report_payload(held_out)
    assert held_out_payload["scenarios"][0]["seed_schedule"] == []
    assert held_out_payload["scenarios"][0]["seed_schedule_hash"]
    assert all(
        "seed" not in outcome
        for outcome in held_out_payload["scenarios"][0]["result_summary"]["repetition_outcomes"]
    )

    second_contract = service.freeze_contract(
        corpus.id,
        development_report_ids=[development.id],
        recovery_tolerances={"availability_rate": {"operator": ">=", "value": 0.5}},
        sample_eligibility_rules={"sample_size": {"operator": ">=", "value": 1.0}},
    )
    assert second_contract.id != contract.id
    with pytest.raises(ValueError, match="already evaluated against a different"):
        service.evaluate_held_out_manifest(corpus.id, second_contract.id)


def test_contract_binds_complete_development_grid_to_one_held_out_manifest(
    db_session: Session,
) -> None:
    corpus, _snapshot = make_corpus(db_session)
    service = RecoveryLabService(db_session)
    development = [
        service.run_template(corpus.id, "receiver-null-exchangeable"),
        service.run_template(corpus.id, "receiver-null-sender-association"),
    ]

    contract = service.freeze_contract(
        corpus.id,
        development_report_ids=[report.id for report in development],
        recovery_tolerances={"availability_rate": {"operator": ">=", "value": 0.0}},
        sample_eligibility_rules={"event_count": {"operator": ">=", "value": 1.0}},
    )
    grid = contract.interpretation_scope["development_grid"]
    manifest = contract.interpretation_scope["held_out_manifest"]
    assert grid["coverage_status"] == "complete"
    assert grid["missing_reference_scenario_ids"] == []
    assert grid["scenario_template_ids"] == [
        "receiver-null-exchangeable",
        "receiver-null-sender-association",
    ]
    assert manifest["development_grid_hash"] == grid["content_hash"]
    assert manifest["scenario_template_ids"] == grid["scenario_template_ids"]
    assert all("seed_schedule" not in member for member in manifest["members"])
    assert all(member["seed_schedule_hash"] for member in manifest["members"])

    evaluation = service.evaluate_held_out_manifest(corpus.id, contract.id)
    assert evaluation.evidence_status == "held_out_manifest_passed"
    assert evaluation.metrics["manifest_member_count"] == 2
    assert evaluation.metrics["passed_member_count"] == 2
    assert evaluation.metrics["sample_ineligible_member_count"] == 0
    assert len(evaluation.simulation_run_ids) == 2
    payload = service.report_payload(evaluation)
    assert {scenario["scenario_key"] for scenario in payload["scenarios"]} == set(
        grid["scenario_template_ids"]
    )
    assert all(scenario["seed_schedule"] == [] for scenario in payload["scenarios"])
    assert all(
        "seed" not in outcome
        for scenario in payload["scenarios"]
        for outcome in scenario["result_summary"]["repetition_outcomes"]
    )


def test_semantic_apd_recovery_freezes_support_minima_and_passes_held_out_grid(
    db_session: Session,
) -> None:
    corpus, _snapshot = make_corpus(db_session)
    service = RecoveryLabService(db_session)
    template_ids = [
        "semantic-apd-stationary-adequate",
        "semantic-apd-shift-adequate",
        "semantic-apd-sparse-support",
    ]
    development = [service.run_template(corpus.id, template_id) for template_id in template_ids]
    assert all(report.metrics["apd_absolute_error_n"] > 0 for report in development)
    assert all(report.metrics["availability_rate"] == 1.0 for report in development)
    first_run = db_session.get(AnalysisRun, development[0].analysis_run_id)
    assert first_run is not None
    assert first_run.configuration["resource_preflight"]["estimated_input"]["basis"] == (
        "synthetic_left_right_distinct_messages_times_declared_repetitions"
    )

    # Deliberately permissive values verify freezing and held-out wiring. The laboratory does not
    # supply production defaults; real thresholds must be selected from development evidence.
    support_rules = {
        "minimum_occurrences": {"operator": ">=", "value": 1.0},
        "minimum_distinct_messages": {"operator": ">=", "value": 1.0},
        "minimum_distinct_participants": {"operator": ">=", "value": 1.0},
    }
    contract = service.freeze_contract(
        corpus.id,
        development_report_ids=[report.id for report in development],
        recovery_tolerances={"apd_absolute_error_mean": {"operator": "<=", "value": 1.0}},
        sample_eligibility_rules=support_rules,
    )
    assert contract.engine == "semantic_change_apd"
    assert contract.sample_eligibility_rules == support_rules
    assert contract.interpretation_scope["development_grid"]["coverage_status"] == "complete"
    assert contract.interpretation_scope["development_grid"]["scenario_template_ids"] == sorted(
        template_ids
    )

    held_out = service.evaluate_held_out_manifest(corpus.id, contract.id)
    assert held_out.evidence_status == "held_out_manifest_passed"
    assert held_out.contract_evaluation["status"] == "passed_for_held_out_manifest"
    assert held_out.sample_eligibility_rules == support_rules
    assert held_out.metrics["passed_member_count"] == len(template_ids)
    for observations in held_out.eligibility_observations["members"].values():
        assert set(support_rules) <= set(observations)


def test_sample_eligibility_failure_is_not_misreported_as_recovery_failure(
    db_session: Session,
) -> None:
    corpus, _snapshot = make_corpus(db_session)
    service = RecoveryLabService(db_session)
    development = service.run_template(corpus.id, "survival-short-history")
    contract = service.freeze_contract(
        corpus.id,
        development_report_ids=[development.id],
        recovery_tolerances={"availability_rate": {"operator": ">=", "value": 1.0}},
        sample_eligibility_rules={"sample_size": {"operator": ">=", "value": 10.0}},
    )

    evaluation = service.evaluate_held_out_manifest(corpus.id, contract.id)
    member = evaluation.contract_evaluation["member_evaluations"][0]
    assert member["contract_evaluation_status"] == "ineligible_by_frozen_sample_rule"
    assert evaluation.evidence_status == "held_out_manifest_incomplete"
    assert evaluation.metrics["sample_ineligible_member_count"] == 1
    assert evaluation.metrics["failed_member_count"] == 0


def test_contract_freeze_never_invents_recovery_thresholds(db_session: Session) -> None:
    corpus, _snapshot = make_corpus(db_session)
    service = RecoveryLabService(db_session)

    with pytest.raises(ValueError, match="recovery tolerances must be explicitly supplied"):
        service.freeze_contract(
            corpus.id,
            development_report_ids=["placeholder"],
            recovery_tolerances={},
            sample_eligibility_rules={"sample_size": {"operator": ">=", "value": 1.0}},
        )
    with pytest.raises(ValueError, match="sample eligibility rules must be explicitly supplied"):
        service.freeze_contract(
            corpus.id,
            development_report_ids=["placeholder"],
            recovery_tolerances={"availability_rate": {"operator": ">=", "value": 0.0}},
            sample_eligibility_rules={},
        )


def test_stationary_change_point_scenario_exercises_search_aware_no_change_null(
    db_session: Session,
) -> None:
    corpus, _snapshot = make_corpus(db_session)
    service = RecoveryLabService(db_session)

    report = service.run_template(corpus.id, "change-point-stationary")
    payload = service.report_payload(report)
    outcomes = payload["scenarios"][0]["result_summary"]["repetition_outcomes"]

    assert report.evidence_status == "development_measurement_only"
    assert all(item["inference_status"] == "available" for item in outcomes)
    assert all(item["inference"]["null"]["search_aware"] is True for item in outcomes)
    assert all(item["inference"]["null"]["block_size"] == 2 for item in outcomes)
    assert all(item["decision"] in {"no_change", "change_candidate"} for item in outcomes)
    assert 0 <= report.metrics["false_discovery_rate"] <= 1
    assert any(item["decision"] == "no_change" for item in outcomes)
    assert math.isfinite(report.metrics["candidate_count_mean"])


def test_change_point_calendar_gap_is_explicitly_withheld(db_session: Session) -> None:
    corpus, _snapshot = make_corpus(db_session)
    service = RecoveryLabService(db_session)

    report = service.run_template(corpus.id, "change-point-calendar-gap")
    payload = service.report_payload(report)
    outcomes = payload["scenarios"][0]["result_summary"]["repetition_outcomes"]

    assert report.evidence_status == "engine_unavailable"
    assert report.metrics["availability_rate"] == 0
    assert all(item["status"] == "unavailable" for item in outcomes)
    assert all(
        item["reason"] == "calendar_gap_or_unobserved_month_in_series"
        for item in outcomes
    )
