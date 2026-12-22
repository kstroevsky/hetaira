import json
from io import BytesIO
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import (
    AnalysisRun,
    AnalyticalArtifact,
    Corpus,
    DerivationEdge,
    Finding,
    MeasurementResult,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.observatory import ObservatoryBuilder

FIXTURE = Path(__file__).parent / "fixtures" / "telegram.json"


def test_observatory_persists_multidimensional_snapshot_and_reuses_fingerprint(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Observatory", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with FIXTURE.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    imported = ImportService(db_session).import_object(
        corpus, stored, FIXTURE.name, "application/json", "telegram"
    )
    builder = ObservatoryBuilder(db_session)
    first = builder.build(corpus.id)
    second = builder.build(corpus.id)
    assert first.id == second.id
    assert first.snapshot_id == imported.snapshot_id
    assert first.content_hash and len(first.content_hash) == 64
    assert set(first.payload["dimensions"]) == {
        "source",
        "temporal",
        "participation",
        "reply_structure",
        "network",
        "roles",
        "lexical_evolution",
        "semantic_themes",
        "health_primitives",
        "data_quality",
    }
    assert first.payload["epistemic_status"] == "descriptive_provisional"
    assert first.validity_report is not None
    assert first.validity_report["scientific_validity"] == "provisional"
    assert first.payload["temporal_scope"]["mode"] == "RETROSPECTIVE_SNAPSHOT"
    assert first.payload["temporal_scope"]["fit_availability_status"] == "NOT_APPLICABLE"
    assert first.payload["snapshot_fit_temporal_scope"]["fit_availability_status"] == "KNOWN"
    assert first.payload["snapshot_fit_temporal_scope"]["predictive_eligible"] is False
    assert first.payload["dimensions"]["network"]["temporal_scope"] == (
        first.payload["snapshot_fit_temporal_scope"]
    )
    assert first.payload["dimensions"]["health_primitives"]["aggregate_score"] is None
    displayed_names = {
        item["participant"]
        for item in first.payload["dimensions"]["participation"]["top_participants"]
    }
    assert displayed_names <= {"Анна", "Борис"}
    assert not any(name.startswith("Участник ") for name in displayed_names)
    assert first.payload["dimensions"]["semantic_themes"]["status"] in {
        "provisional_semantic_navigation",
        "insufficient_data",
    }
    temporal_family = first.payload["dimensions"]["temporal"]["hypothesis_family"]
    assert temporal_family["family_key"] == "observatory-activity-change-inference@1"
    assert temporal_family["test_universe"] == []
    assert temporal_family["correction"]["method"] == "none"
    assert first.payload["dimensions"]["temporal"]["descriptive_only"] is True
    assert first.payload["dimensions"]["temporal"]["inference_status"] == "unavailable"
    semantic = first.payload["dimensions"]["semantic_themes"]
    assert semantic["term_hypothesis_family"]["test_universe"] == []
    assert semantic["change_hypothesis_family"]["test_universe"] == []
    assert semantic["term_inference_status"] == "unavailable"
    assert semantic["change_inference_status"] == "unavailable"
    run = db_session.get(AnalysisRun, first.run_id)
    assert run is not None
    assert run.configuration["activity_change_hypothesis_family"]["id"] == temporal_family["id"]
    assert run.configuration["semantic_term_hypothesis_family"]["id"] == (
        semantic["term_hypothesis_family"]["id"]
    )
    assert run.configuration["semantic_change_hypothesis_family"]["id"] == (
        semantic["change_hypothesis_family"]["id"]
    )
    assert db_session.scalar(select(func.count()).select_from(AnalyticalArtifact)) == 1
    assert db_session.scalar(select(func.count()).select_from(MeasurementResult)) == 10
    measurements = list(
        db_session.scalars(
            select(MeasurementResult).where(MeasurementResult.run_id == first.run_id)
        )
    )
    assert all(item.validity_report for item in measurements)
    assert db_session.scalar(select(func.count()).select_from(Finding)) >= 2
    assert db_session.scalar(select(func.count()).select_from(DerivationEdge)) >= 10
    forced = builder.build(corpus.id, force=True)
    assert forced.id != first.id


def test_observatory_discovers_episode_themes_with_source_evidence(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Тематический тест", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    topic_texts = (
        "психотерапия терапевтический сеанс интеграция переживание поддержка",
        "рецептор серотонин молекула фармакология исследование нейробиология",
    )
    messages = []
    message_id = 1
    for episode_index in range(8):
        day = episode_index + 1
        topic = topic_texts[episode_index % 2]
        for message_index in range(6):
            messages.append(
                {
                    "id": message_id,
                    "type": "message",
                    "date": f"2025-01-{day:02d}T{message_index:02d}:00:00+00:00",
                    "from": "Анна" if message_index % 2 == 0 else "Борис",
                    "from_id": "user-anna" if message_index % 2 == 0 else "user-boris",
                    "text": f"{topic} пример {message_index}",
                }
            )
            message_id += 1
    encoded = json.dumps(
        {"name": "Тематическая группа", "id": "theme-chat", "messages": messages},
        ensure_ascii=False,
    ).encode()
    stored = ContentAddressedStore(tmp_path / "objects").put_stream(BytesIO(encoded))
    ImportService(db_session).import_object(
        corpus, stored, "themes.json", "application/json", "telegram"
    )

    artifact = ObservatoryBuilder(db_session).build(corpus.id)
    semantic = artifact.payload["dimensions"]["semantic_themes"]

    assert semantic["status"] == "provisional_semantic_navigation"
    assert semantic["episode_count"] == 8
    assert semantic["cluster_count"] >= 2
    assert semantic["silhouette"] is not None
    assert semantic["separation_quality"] == "high"
    assert all(theme["representative_message_ids"] for theme in semantic["themes"])
    assert {
        participant["participant"]
        for theme in semantic["themes"]
        for participant in theme["top_participants"]
    } == {"Анна", "Борис"}


def test_observatory_streaming_missingness_bounds_with_missing_reply_targets(
    db_session: Session, tmp_path: Path
) -> None:
    """Reply missingness bounds enclose exact worst/best cases for deleted reply targets."""
    from prometheus_observatory.analysis_resources import AnalysisResourceService

    corpus = Corpus(name="Missing targets", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    messages = [
        {
            "id": 10,
            "type": "message",
            "date": "2025-02-01T10:00:00+00:00",
            "from": "Анна",
            "from_id": "user-a",
            "text": "Исходная реплика.",
        },
        {
            "id": 11,
            "type": "message",
            "date": "2025-02-01T10:02:00+00:00",
            "from": "Борис",
            "from_id": "user-b",
            "reply_to_message_id": 10,
            "text": "Явный ответ Анне.",
        },
        {
            "id": 12,
            "type": "message",
            "date": "2025-02-01T10:05:00+00:00",
            "from": "Анна",
            "from_id": "user-a",
            "reply_to_message_id": 99999,  # deleted pre-export
            "text": "Ответ на сообщение, удалённое до экспорта.",
        },
    ]
    encoded = json.dumps(
        {"name": "Bounds chat", "id": "bounds-chat", "messages": messages},
        ensure_ascii=False,
    ).encode()
    stored = ContentAddressedStore(tmp_path / "objects").put_stream(BytesIO(encoded))
    imported = ImportService(db_session).import_object(
        corpus, stored, "bounds.json", "application/json", "telegram"
    )
    from prometheus_observatory.models import CorpusSnapshot

    snapshot = db_session.get(CorpusSnapshot, imported.snapshot_id)
    assert snapshot is not None
    preflight = AnalysisResourceService(db_session).preflight(snapshot, "observatory-overview")
    assert preflight["execution_class"] == "STREAMING"
    assert preflight["allowed"] is True

    artifact = ObservatoryBuilder(db_session).build(corpus.id)
    reply = artifact.payload["dimensions"]["reply_structure"]
    bounds = reply["missingness_bounds"]
    assert bounds["missing_reply_targets"] == 1
    assert bounds["resolved_reply_rate_lower"] == 1 / 3
    assert bounds["resolved_reply_rate_upper"] == 2 / 3
    # 1 resolved directed edge (B->A, unreciprocated: R=0, D=1) + 1 missing reply (M=1):
    # worst case R/(D+M)=0.0, best case missing edge reciprocates B->A => 2/(1+1)=1.0
    assert bounds["dyadic_reciprocity_lower"] == 0.0
    assert bounds["dyadic_reciprocity_upper"] == 1.0
    assert bounds["dyadic_reciprocity_lower"] <= reply["weighted_dyadic_reciprocity"]
    assert reply["weighted_dyadic_reciprocity"] <= bounds["dyadic_reciprocity_upper"]

