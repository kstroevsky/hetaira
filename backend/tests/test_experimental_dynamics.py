import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from prometheus_observatory.experimental_dynamics import ExperimentalDynamicsService
from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import (
    AnalysisRun,
    Annotation,
    Corpus,
    DerivationEdge,
    Message,
    MessageRevision,
    SnapshotMessageRevision,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.populations import PopulationManifestService, PopulationMember
from prometheus_observatory.replay import _extract_numerical_metrics


def test_experimental_information_and_affect_keep_epistemic_boundaries(
    db_session: Session, tmp_path: Path
) -> None:
    participants = [("Анна", "anna"), ("Борис", "boris"), ("Вера", "vera")]
    messages = []
    started = datetime(2025, 1, 6, 10, tzinfo=UTC)
    for week in range(40):
        for offset, (name, sender_id) in enumerate(participants):
            topic = "сервер релиз ошибка" if (week + offset) % 2 else "модель данные обучение"
            affect = " отлично рад" if week % 5 == 0 else " проблема риск"
            messages.append(
                {
                    "id": len(messages) + 1,
                    "type": "message",
                    "date": (started + timedelta(weeks=week, minutes=offset)).isoformat(),
                    "from": name,
                    "from_id": sender_id,
                    "text": f"{topic}{affect}.",
                }
            )
    payload = {"id": "experimental", "name": "Experimental", "messages": messages}
    path = tmp_path / "experimental.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name="Experimental", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, path.name, "application/json", "telegram"
    )

    population_store = ContentAddressedStore(tmp_path / "population-objects")
    service = ExperimentalDynamicsService(db_session, population_store=population_store)
    artifact = service.build(corpus.id)
    repeated = service.build(corpus.id)
    result = artifact.payload

    legacy_rows = list(
        db_session.execute(
            select(Message, MessageRevision)
            .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
            .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
            .where(SnapshotMessageRevision.snapshot_id == artifact.snapshot_id)
            .order_by(Message.resolved_timestamp, Message.id)
        )
    )
    expected_members = [
        PopulationMember(
            object_type="message_revision",
            object_id=message.id,
            revision_id=revision.id,
            conversation_id=message.conversation_id,
        )
        for message, revision in legacy_rows
    ]
    population_id = result["population_manifest"]["id"]
    comparison = PopulationManifestService(
        db_session, population_store
    ).compare_membership(population_id, expected_members, page_size=11)
    assert comparison["matches"] is True
    population_edges = list(
        db_session.scalars(
            select(DerivationEdge).where(
                DerivationEdge.target_type == "analytical_artifact",
                DerivationEdge.target_id == artifact.id,
                DerivationEdge.relation == "USES_POPULATION_MANIFEST",
            )
        )
    )
    assert [(edge.source_type, edge.source_id) for edge in population_edges] == [
        ("population_manifest", population_id)
    ]
    assert db_session.scalar(
        select(DerivationEdge).where(
            DerivationEdge.target_id == artifact.id,
            DerivationEdge.relation == "USES_EXPERIMENTAL_STATE",
        )
    ) is None

    assert repeated.id == artifact.id
    assert artifact.validity_report is not None
    assert artifact.validity_report["scientific_validity"] == "provisional"
    assert result["temporal_scope"]["fit_availability_status"] == "NOT_APPLICABLE"
    assert result["snapshot_fit_temporal_scope"]["fit_availability_status"] == "KNOWN"
    assert result["temporal_scope"]["predictive_eligible"] is False
    information = result["semantic_information_dynamics"]
    assert information["temporal_scope"] == result["snapshot_fit_temporal_scope"]
    assert information["status"] == "available"
    assert information["causal_status"] == "predictive_association"
    assert information["bias_warning"] == "finite_sample_bias_and_discretization_sensitivity"
    assert information["transfer_entropy"]
    family = information["hypothesis_family"]
    assert family["family_key"] == "semantic-transfer-entropy@1"
    assert family["correction"]["method"] == "holm"
    assert information["family_size"] == 6
    assert len(information["transfer_entropy"]) == information["family_size"]
    assert information["available_tests"] == information["family_size"]
    planned_draws = family["monte_carlo"]["execution_draws"]
    assert planned_draws == 200
    assert information["minimum_attainable_p"] == 1 / (planned_draws + 1)
    assert len(information["member_seed_schedule"]) == information["family_size"]
    for estimate in information["transfer_entropy"]:
        assert estimate["status"] == "available"
        assert estimate["attempted_null_draws"] == planned_draws
        assert estimate["valid_null_draws"] == planned_draws
        assert estimate["raw_p"] == estimate["one_sided_p"]
        assert estimate["adjusted_p"] >= estimate["raw_p"]
        assert estimate["correction"] == "holm"
        assert "q_value" not in estimate
    run = db_session.get(AnalysisRun, artifact.run_id)
    assert run is not None
    assert run.configuration["te_hypothesis_family"]["id"] == family["id"]
    assert run.configuration["te_member_seed_schedule"] == information["member_seed_schedule"]
    assert information["partial_information"]
    affect = result["linguistic_affect_dynamics"]
    assert affect["temporal_scope"] == result["temporal_scope"]
    assert affect["status"] == "retired"
    assert affect["method"] == "lexicon_affect_retired"
    assert affect["interpretation"] == "lexicon_affect_retired_see_tone_surface"
    assert affect["messages"] == len(messages)
    assert affect["messages_with_nonzero_signal"] is None
    assert affect["monthly_trajectory"] == []
    assert affect["valence"] is None
    assert affect["arousal"] is None
    assert affect["redirect"] == "Обзор → Как мы говорим"
    assert affect["legacy_label"] == "старый словарный способ"
    assert "transparent_lexicon_rates" not in json.dumps(affect)
    metrics = _extract_numerical_metrics("experimental-information-affect", result)
    assert metrics["message_count"] == float(len(messages))
    assert "mean_affect_valence" not in metrics
    assert "messages_with_affect_signal" not in metrics
    assert db_session.scalar(
        select(func.count())
        .select_from(Annotation)
        .where(
            Annotation.run_id == artifact.run_id,
            Annotation.kind == "affect_signal",
        )
    ) == 0


def test_transfer_entropy_family_retains_pairs_that_fail_transition_guard(
    db_session: Session, tmp_path: Path
) -> None:
    participants = [("Анна", "anna"), ("Борис", "boris")]
    messages = []
    started = datetime(2025, 1, 6, 10, tzinfo=UTC)
    for week in range(30):
        for offset, (name, sender_id) in enumerate(participants):
            messages.append(
                {
                    "id": len(messages) + 1,
                    "type": "message",
                    "date": (started + timedelta(weeks=week, minutes=offset)).isoformat(),
                    "from": name,
                    "from_id": sender_id,
                    "text": "сервер релиз ошибка" if week % 2 else "модель данные обучение",
                }
            )
        if week < 5:
            messages.append(
                {
                    "id": len(messages) + 1,
                    "type": "message",
                    "date": (started + timedelta(weeks=week, minutes=3)).isoformat(),
                    "from": "Вера",
                    "from_id": "vera",
                    "text": "модель сервер данные",
                }
            )
    payload = {"id": "te-guard", "name": "TE guard", "messages": messages}
    path = tmp_path / "te-guard.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name="TE guard", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects-te-guard").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, path.name, "application/json", "telegram"
    )

    information = ExperimentalDynamicsService(db_session).build(corpus.id).payload[
        "semantic_information_dynamics"
    ]

    assert information["family_size"] == 6
    assert len(information["transfer_entropy"]) == 6
    available = [item for item in information["transfer_entropy"] if item["status"] == "available"]
    unavailable = [
        item for item in information["transfer_entropy"] if item["status"] == "unavailable"
    ]
    assert len(available) == 2
    assert len(unavailable) == 4
    assert information["correction_status"] == "unavailable_members_retained_in_family_size"
    assert all(item["reason"] == "fewer_than_20_complete_transitions" for item in unavailable)
    assert all(item["attempted_null_draws"] == 0 for item in unavailable)
    assert all(item["valid_null_draws"] == 0 for item in unavailable)
    assert all(item["raw_p"] is None and item["adjusted_p"] is None for item in unavailable)
    assert all(item["adjusted_p"] >= item["raw_p"] for item in available)
