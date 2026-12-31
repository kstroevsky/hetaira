from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from prometheus_observatory.execution_provenance import ExecutionProvenanceService
from prometheus_observatory.models import (
    AnalysisRun,
    Corpus,
    CorpusSnapshot,
    PopulationManifest,
    new_id,
    now_utc,
)
from prometheus_observatory.specification_families import (
    CHALLENGE,
    DEVELOPMENT,
    FROZEN_EVALUATION,
    SpecificationFamilyService,
)


def make_context(
    session: Session, *, label: str = "development"
) -> tuple[Corpus, CorpusSnapshot, PopulationManifest]:
    corpus = Corpus(name=f"Specification {label}", language="ru", privacy_policy="LOCAL_ONLY")
    session.add(corpus)
    session.flush()
    snapshot = CorpusSnapshot(
        id=new_id(),
        corpus_id=corpus.id,
        source_hash="a" * 64,
        parent_snapshot_id=None,
        manifest_hash="b" * 64,
        message_count=12,
        label=label,
    )
    session.add(snapshot)
    session.flush()
    population = PopulationManifest(
        id=new_id(),
        snapshot_id=snapshot.id,
        selector="snapshot_messages",
        selector_version="snapshot-messages-v1",
        resolved_dependency_runs={},
        membership_object_hash="c" * 64,
        exclusion_object_hash=None,
        population_hash="d" * 64,
        population_count=12,
        exclusion_count=0,
        source_lineage={"corpus_id": corpus.id, "snapshot_id": snapshot.id},
        status="completed",
        content_hash=("e" if label == "development" else "f") * 64,
    )
    session.add(population)
    session.commit()
    return corpus, snapshot, population


def make_run(
    session: Session,
    snapshot: CorpusSnapshot,
    *,
    window: str,
    status: str = "completed",
    negative_control: dict[str, object] | None = None,
) -> AnalysisRun:
    run = AnalysisRun(
        id=new_id(),
        snapshot_id=snapshot.id,
        run_type="semantic-state",
        status=status,
        progress=1 if status == "completed" else 0,
        started_at=now_utc(),
        completed_at=now_utc() if status == "completed" else None,
        configuration={
            "analysis_version": "semantic-state@0.7.0",
            "window_policy": window,
            "deterministic_expected": True,
            "determinism_notes": "fixture",
            **({"negative_control": negative_control} if negative_control is not None else {}),
        },
    )
    session.add(run)
    session.commit()
    return run


def member(run: AnalysisRun, member_id: str, window: str) -> dict[str, object]:
    return {
        "member_id": member_id,
        "analysis_run_id": run.id,
        "specification": {"window_policy": window},
        "effect_scale": "cosine_distance",
    }


def register_basic_family(
    session: Session,
    corpus: Corpus,
    population: PopulationManifest,
    members: list[dict[str, object]],
    *,
    role: str = DEVELOPMENT,
) -> object:
    return SpecificationFamilyService(session).register_family(
        corpus.id,
        population_manifest_id=population.id,
        family_key="semantic-change-window-family",
        family_version="0.1.0",
        manifest_role=role,
        estimand="contextual message-proxy APD change",
        budget=4,
        dimensions={"window_policy": ["adjacent_months", "calendar_quarters"]},
        members=members,
        selection_policy={"exploration": "predeclared_only"},
        dependence_policy={"specifications": "correlated_sensitivity_analysis"},
        negative_control_policy={"controls": "where_meaningful"},
    )


def test_family_is_idempotent_budgeted_and_immutable(db_session: Session) -> None:
    corpus, snapshot, population = make_context(db_session)
    run = make_run(db_session, snapshot, window="adjacent_months")
    service = SpecificationFamilyService(db_session)

    family = register_basic_family(
        db_session,
        corpus,
        population,
        [member(run, "adjacent-months", "adjacent_months")],
    )
    repeated = register_basic_family(
        db_session,
        corpus,
        population,
        [member(run, "adjacent-months", "adjacent_months")],
    )

    assert repeated.id == family.id
    assert family.population_hash == population.population_hash
    assert family.members[0]["run_identity"]["configuration"]["window_policy"] == "adjacent_months"
    assert family.selection_policy["best_result_selection"] == "forbidden"
    assert (
        family.dependence_policy[
            "correlated_specifications_are_independent_replications"
        ]
        is False
    )

    with pytest.raises(ValueError, match="exceeds its predeclared budget"):
        service.register_family(
            corpus.id,
            population_manifest_id=population.id,
            family_key="too-large",
            family_version="0.1.0",
            manifest_role=DEVELOPMENT,
            estimand="effect",
            budget=1,
            dimensions={"window": ["a", "b"]},
            members=[
                member(run, "a", "a"),
                member(run, "b", "b"),
            ],
            selection_policy={},
            dependence_policy={},
            negative_control_policy={},
        )

    family.estimand = "mutated"
    with pytest.raises(ValueError, match="SpecificationFamily is immutable"):
        db_session.flush()
    db_session.rollback()


def test_unavailable_member_requires_complete_requested_run_identity(db_session: Session) -> None:
    corpus, snapshot, population = make_context(db_session)
    service = SpecificationFamilyService(db_session)

    with pytest.raises(ValueError, match="requested_run_identity is incomplete"):
        service.register_family(
            corpus.id,
            population_manifest_id=population.id,
            family_key="window-family",
            family_version="0.1.0",
            manifest_role=CHALLENGE,
            estimand="effect",
            budget=2,
            dimensions={"window": ["rolling"]},
            members=[
                {
                    "member_id": "rolling",
                    "status": "unavailable",
                    "reason": "width_not_frozen",
                    "specification": {"window_policy": "rolling"},
                    "effect_scale": "cosine_distance",
                    "requested_run_identity": {
                        "snapshot_id": snapshot.id,
                        "run_type": "semantic-state",
                    },
                }
            ],
            selection_policy={},
            dependence_policy={},
            negative_control_policy={},
        )


def test_family_instances_are_content_addressed_within_one_population(
    db_session: Session,
) -> None:
    corpus, snapshot, population = make_context(db_session)
    tfidf_run = make_run(db_session, snapshot, window="adjacent_months")
    embedding_run = make_run(db_session, snapshot, window="adjacent_months")
    embedding_run.configuration = {
        **embedding_run.configuration,
        "representation": {
            "producer": "sentence-encoder",
            "revision": "pinned-revision",
        },
    }
    db_session.commit()

    first = register_basic_family(
        db_session,
        corpus,
        population,
        [member(tfidf_run, "adjacent-months", "adjacent_months")],
    )
    second = register_basic_family(
        db_session,
        corpus,
        population,
        [member(embedding_run, "adjacent-months", "adjacent_months")],
    )

    assert first.id != second.id
    assert first.content_hash != second.content_hash
    assert first.family_key == second.family_key
    assert first.family_version == second.family_version


def test_frozen_family_preserves_declarations_and_cannot_be_refrozen(
    db_session: Session,
) -> None:
    corpus, snapshot, population = make_context(db_session)
    source_run = make_run(db_session, snapshot, window="adjacent_months")
    service = SpecificationFamilyService(db_session)
    source = register_basic_family(
        db_session,
        corpus,
        population,
        [member(source_run, "adjacent-months", "adjacent_months")],
    )

    eval_snapshot = CorpusSnapshot(
        id=new_id(),
        corpus_id=corpus.id,
        source_hash="1" * 64,
        parent_snapshot_id=snapshot.id,
        manifest_hash="2" * 64,
        message_count=10,
        label="held-out",
    )
    db_session.add(eval_snapshot)
    db_session.flush()
    eval_population = PopulationManifest(
        id=new_id(),
        snapshot_id=eval_snapshot.id,
        selector=population.selector,
        selector_version=population.selector_version,
        resolved_dependency_runs={},
        membership_object_hash="3" * 64,
        exclusion_object_hash=None,
        population_hash="4" * 64,
        population_count=10,
        exclusion_count=0,
        source_lineage={"corpus_id": corpus.id, "snapshot_id": eval_snapshot.id},
        status="completed",
        content_hash="5" * 64,
    )
    db_session.add(eval_population)
    db_session.commit()
    eval_run = make_run(db_session, eval_snapshot, window="adjacent_months")

    frozen = service.freeze_family(
        source.id,
        population_manifest_id=eval_population.id,
        members=[member(eval_run, "adjacent-months", "adjacent_months")],
    )

    assert frozen.manifest_role == FROZEN_EVALUATION
    assert frozen.source_family_id == source.id
    assert frozen.population_hash == eval_population.population_hash

    changed = member(eval_run, "adjacent-months", "adjacent_months")
    changed["specification"] = {"window_policy": "rolling"}
    with pytest.raises(ValueError, match="cannot be iteratively redefined"):
        service.freeze_family(
            source.id,
            population_manifest_id=eval_population.id,
            members=[changed],
        )


def test_evaluation_reports_all_members_effect_range_and_no_winner(db_session: Session) -> None:
    corpus, snapshot, population = make_context(db_session)
    run_a = make_run(db_session, snapshot, window="adjacent_months")
    run_b = make_run(db_session, snapshot, window="calendar_quarters")
    service = SpecificationFamilyService(db_session)
    unavailable = {
        "member_id": "rolling",
        "status": "unavailable",
        "reason": "window_width_not_frozen",
        "specification": {"window_policy": "rolling"},
        "effect_scale": "cosine_distance",
        "requested_run_identity": {
            "snapshot_id": snapshot.id,
            "run_type": "semantic-state",
            "configuration": {"window_policy": "rolling", "window_width": None},
        },
    }
    family = register_basic_family(
        db_session,
        corpus,
        population,
        [
            member(run_a, "adjacent-months", "adjacent_months"),
            member(run_b, "calendar-quarters", "calendar_quarters"),
            unavailable,
        ],
    )

    evaluation = service.evaluate_family(
        family.id,
        member_results=[
            {"member_id": "adjacent-months", "status": "available", "effect_value": 0.06},
            {"member_id": "calendar-quarters", "status": "available", "effect_value": 0.14},
            {
                "member_id": "rolling",
                "status": "unavailable",
                "reason": "window_width_not_frozen",
            },
        ],
    )
    summary = evaluation.summary
    evaluation_run = db_session.get(AnalysisRun, evaluation.analysis_run_id)

    assert evaluation_run is not None
    preflight = evaluation_run.configuration["resource_preflight"]
    assert preflight["estimated_input"]["units"] == 3
    assert preflight["estimated_input"]["unit"] == "specification_family_members"
    assert preflight["estimated_input"]["messages"] is None
    assert summary["family_member_denominator"] == 3
    assert summary["status_counts"] == {"available": 2, "failed": 0, "unavailable": 1}
    assert summary["effect_range_and_sign"]["minimum"] == 0.06
    assert summary["effect_range_and_sign"]["maximum"] == 0.14
    assert summary["effect_range_and_sign"]["sign_consistency"] == "positive"
    assert summary["effect_range_and_sign"]["effect_denominator"] == 2
    assert summary["effect_range_and_sign"]["primary_member_denominator"] == 3
    assert summary["winner_selected"] is False
    assert summary["independent_replications_claimed"] is False
    assert summary["unavailable_member_ids"] == ["rolling"]
    producing = ExecutionProvenanceService(db_session).producing_execution(
        evaluation.analysis_run_id
    )
    assert producing is not None
    assert producing["status"] == "completed"

    repeated = service.evaluate_family(
        family.id,
        member_results=[
            {"member_id": "adjacent-months", "status": "available", "effect_value": 0.06},
            {"member_id": "calendar-quarters", "status": "available", "effect_value": 0.14},
            {
                "member_id": "rolling",
                "status": "unavailable",
                "reason": "window_width_not_frozen",
            },
        ],
    )
    assert repeated.id == evaluation.id


def test_run_identity_changes_are_rejected_and_placebo_failure_is_diagnostic(
    db_session: Session,
) -> None:
    corpus, snapshot, population = make_context(db_session)
    primary_run = make_run(db_session, snapshot, window="adjacent_months")
    control_run = make_run(
        db_session,
        snapshot,
        window="temporal_reversal",
        negative_control={
            "control_type": "temporal_reversal",
            "null_hypothesis": "future exposure should not explain prior semantic uptake",
            "source_population_hash": population.population_hash,
            "direction": "future_to_past",
        },
    )
    control_member = member(control_run, "future-to-past", "temporal_reversal")
    control_member["negative_control"] = {
        "control_type": "temporal_reversal",
        "claim_under_test": "past exposure precedes measured semantic uptake",
    }
    service = SpecificationFamilyService(db_session)
    family = register_basic_family(
        db_session,
        corpus,
        population,
        [
            member(primary_run, "adjacent-months", "adjacent_months"),
            control_member,
        ],
    )

    stored_control = next(item for item in family.members if item["member_id"] == "future-to-past")
    assert stored_control["negative_control"]["source_constraints"]["population_hash"] == (
        population.population_hash
    )
    assert stored_control["negative_control"]["application"]["direction"] == "future_to_past"
    assert "source_population_hash" not in stored_control["negative_control"]["application"]
    evaluation = service.evaluate_family(
        family.id,
        member_results=[
            {"member_id": "adjacent-months", "status": "available", "effect_value": 0.08},
            {
                "member_id": "future-to-past",
                "status": "available",
                "effect_value": 0.07,
                "control_outcome": "failed",
            },
        ],
    )
    diagnostic = evaluation.summary["placebo_diagnostics"][0]
    assert diagnostic["control_type"] == "temporal_reversal"
    assert diagnostic["interpretation"] == (
        "diagnostic_against_claimed_interpretation_not_proof_of_negation"
    )

    other_corpus, other_snapshot, other_population = make_context(db_session, label="other")
    other_run = make_run(db_session, other_snapshot, window="adjacent_months")
    other_family = register_basic_family(
        db_session,
        other_corpus,
        other_population,
        [member(other_run, "adjacent-months", "adjacent_months")],
    )
    other_run.configuration = {**other_run.configuration, "window_policy": "changed_after_freeze"}
    db_session.commit()
    with pytest.raises(ValueError, match="analysis run identity changed"):
        service.evaluate_family(
            other_family.id,
            member_results=[
                {"member_id": "adjacent-months", "status": "available", "effect_value": 0.2}
            ],
        )


def test_negative_control_run_binding_requires_null_and_legal_shuffle_blocks(
    db_session: Session,
) -> None:
    corpus, snapshot, population = make_context(db_session)
    run = make_run(
        db_session,
        snapshot,
        window="dyad_shuffle",
        negative_control={
            "control_type": "dyad_shuffle",
            "null_hypothesis": "receiver association vanishes under legal dyad relabeling",
            "source_population_hash": "0" * 64,
        },
    )
    control = member(run, "dyad-shuffle", "dyad_shuffle")
    control["negative_control"] = {
        "control_type": "dyad_shuffle",
        "claim_under_test": "receiver association depends on observed dyad identity",
    }

    with pytest.raises(ValueError, match="must use the family population source constraints"):
        register_basic_family(db_session, corpus, population, [control])

    run.configuration = {
        **run.configuration,
        "negative_control": {
            **run.configuration["negative_control"],
            "source_population_hash": population.population_hash,
        },
    }
    db_session.commit()
    with pytest.raises(ValueError, match="requires non-empty legal_block_keys"):
        register_basic_family(db_session, corpus, population, [control])

    run.configuration = {
        **run.configuration,
        "negative_control": {
            **run.configuration["negative_control"],
            "legal_block_keys": ["conversation_id", "sender_id"],
        },
    }
    db_session.commit()
    family = register_basic_family(db_session, corpus, population, [control])
    application = family.members[0]["negative_control"]["application"]
    assert application["legal_block_keys"] == ["conversation_id", "sender_id"]


def test_effect_ranges_are_never_pooled_across_effect_groups(db_session: Session) -> None:
    corpus, snapshot, population = make_context(db_session)
    semantic_run = make_run(db_session, snapshot, window="adjacent_months")
    behavioral_run = make_run(db_session, snapshot, window="calendar_quarters")
    semantic = member(semantic_run, "semantic", "adjacent_months")
    behavioral = member(behavioral_run, "behavioral", "calendar_quarters")
    semantic["effect_group"] = "semantic_shift"
    behavioral["effect_group"] = "reply_behavior"
    family = register_basic_family(
        db_session,
        corpus,
        population,
        [semantic, behavioral],
    )

    evaluation = SpecificationFamilyService(db_session).evaluate_family(
        family.id,
        member_results=[
            {"member_id": "semantic", "status": "available", "effect_value": 0.2},
            {"member_id": "behavioral", "status": "available", "effect_value": -0.1},
        ],
    )
    effects = evaluation.summary["effect_range_and_sign"]
    assert effects["status"] == "grouped"
    assert effects["group_count"] == 2
    assert effects["groups"]["semantic_shift"]["sign_consistency"] == "positive"
    assert effects["groups"]["reply_behavior"]["sign_consistency"] == "negative"
    assert "minimum" not in effects
