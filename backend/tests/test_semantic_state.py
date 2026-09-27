import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import AnalysisRun, Corpus
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.semantic_state import SemanticStateService


def without_computed_at(value):
    if isinstance(value, dict):
        return {
            key: without_computed_at(item)
            for key, item in value.items()
            if key != "computed_at"
        }
    if isinstance(value, list):
        return [without_computed_at(item) for item in value]
    return value


def test_semantic_state_challengers_expose_disagreement_and_unlabeled_states(
    db_session: Session, tmp_path: Path
) -> None:
    messages = []
    for month in range(1, 13):
        topic = "сервер релиз ошибка команда" if month <= 6 else "модель данные обучение команда"
        for index in range(2 + (month >= 7)):
            messages.append(
                {
                    "id": len(messages) + 1,
                    "type": "message",
                    "date": f"2025-{month:02d}-{index + 1:02d}T10:00:00+00:00",
                    "from": "Анна" if index % 2 == 0 else "Борис",
                    "from_id": "anna" if index % 2 == 0 else "boris",
                    "text": f"{topic} пример {index}." + (" Почему?" if index == 0 else ""),
                }
            )
    payload = {"id": "semantic-state", "name": "Semantic state", "messages": messages}
    path = tmp_path / "semantic-state.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name="Semantic state", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, path.name, "application/json", "telegram"
    )

    service = SemanticStateService(db_session)
    artifact = service.build(corpus.id)
    repeated = service.build(corpus.id)
    result = artifact.payload

    assert repeated.id == artifact.id
    assert result["topic_challengers"]["models"]["nmf"]["status"] == "available"
    assert result["topic_challengers"]["models"]["lda"]["status"] == "available"
    assert result["topic_challengers"]["agreement"]["interpretation"] == (
        "method_disagreement_is_uncertainty"
    )
    assert {item["method"] for item in result["change_points"]["message_activity"]} == {
        "binary_segmentation_sse",
        "cusum_max_deviation",
    }
    assert result["conversation_states"]["status"] == "available"
    assert result["conversation_states"]["method"] == (
        "two_state_diagonal_gaussian_hmm_hard_em_diagnostic"
    )
    assert result["conversation_states"]["states_are_unlabeled"] is True
    assert result["conversation_states"]["inference_mode"] == (
        "FULL_SERIES_VITERBI_SMOOTHING"
    )
    assert result["conversation_states"]["predictive_eligible"] is False
    state_eligibility = result["conversation_states"]["fit_eligibility"]
    assert state_eligibility["schema"] == "hetaira.fit-eligibility.v1"
    assert state_eligibility["computational_guard"]["status"] == "passed"
    assert state_eligibility["parameter_count"]["count"] == 22
    assert state_eligibility["optimization"]["status"] == "converged"
    assert state_eligibility["scientific_eligibility"]["status"] == "diagnostic_only"
    assert result["conversation_states"]["scientific_state_estimates"] == {
        "status": "unavailable",
        "reason": "LAB-01_recovery_contract_not_evaluated",
    }
    assert result["temporal_scope"]["mode"] == "RETROSPECTIVE_SNAPSHOT"
    assert result["temporal_scope"]["input_availability_status"] == "KNOWN"
    assert result["temporal_scope"]["fit_availability_status"] == "KNOWN"
    assert result["temporal_scope"]["computed_at"] is not None
    assert result["topic_challengers"]["temporal_scope"]["mode"] == "FIT_ON_FULL_SNAPSHOT"
    assert result["semantic_change"]["status"] == "available"
    assert result["semantic_change"]["representation"] == "tfidf_context_fallback"
    term_family = result["semantic_change"]["hypothesis_family"]
    assert term_family["family_key"] == "semantic-change-term-inference@1"
    assert term_family["test_universe"] == []
    assert term_family["correction"]["method"] == "none"
    assert term_family["correction"]["discovery_flag_policy"] == "disabled"
    assert result["semantic_change"]["inference_status"] == "unavailable"
    assert result["semantic_change"]["descriptive_only"] is True
    change_family = result["change_points"]["hypothesis_family"]
    assert change_family["family_key"] == "change-point-inference@1"
    assert change_family["test_universe"] == []
    assert change_family["correction"]["method"] == "none"
    assert result["change_points"]["inference_status"] == "unavailable"
    assert result["change_points"]["descriptive_only"] is True
    run = db_session.get(AnalysisRun, artifact.run_id)
    assert run is not None
    assert run.configuration["semantic_term_hypothesis_family"]["id"] == term_family["id"]
    assert run.configuration["change_point_hypothesis_family"]["id"] == change_family["id"]


def test_semantic_state_reports_unavailable_models_for_small_corpus(
    db_session: Session, tmp_path: Path
) -> None:
    payload = {
        "id": "small",
        "name": "Small",
        "messages": [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T10:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Один документ.",
            }
        ],
    }
    path = tmp_path / "small.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name="Small", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, path.name, "application/json", "telegram"
    )

    payload = SemanticStateService(db_session).build(corpus.id).payload

    assert payload["topic_challengers"]["models"]["nmf"]["status"] == "unavailable"
    assert payload["conversation_states"]["status"] == "unavailable"
    assert payload["conversation_states"]["fit_eligibility"]["computational_guard"][
        "status"
    ] == "failed"
    assert payload["conversation_states"]["fit_eligibility"]["parameter_count"]["count"] == 22
    assert payload["conversation_states"]["fit_eligibility"]["scientific_eligibility"][
        "status"
    ] == "unavailable"
    assert payload["change_points"]["message_activity"] == []
    assert payload["semantic_change"]["hypothesis_family"]["test_universe"] == []
    assert payload["change_points"]["hypothesis_family"]["test_universe"] == []


def test_predictive_semantic_state_is_prefix_invariant_after_future_append(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Predictive semantic", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()

    prefix_messages = []
    for month in range(1, 9):
        for index in range(2):
            prefix_messages.append(
                {
                    "id": len(prefix_messages) + 1,
                    "type": "message",
                    "date": f"2025-{month:02d}-{index + 1:02d}T10:00:00+00:00",
                    "from": "Анна" if index == 0 else "Борис",
                    "from_id": "anna" if index == 0 else "boris",
                    "text": (
                        "сервер релиз ошибка команда почему"
                        if month <= 4
                        else "модель данные обучение команда результат"
                    ),
                }
            )

    def import_version(messages: list[dict], name: str) -> None:
        path = tmp_path / name
        path.write_text(
            json.dumps(
                {"id": "predictive-semantic", "name": "Predictive semantic", "messages": messages},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        with path.open("rb") as source:
            stored = ContentAddressedStore(tmp_path / "objects-prefix").put_stream(source)
        ImportService(db_session).import_object(
            corpus, stored, path.name, "application/json", "telegram"
        )

    prediction_time = datetime(2025, 8, 31, 23, 59, tzinfo=UTC)
    import_version(prefix_messages, "semantic-prefix.json")
    first = SemanticStateService(db_session).build(
        corpus.id,
        prediction_time=prediction_time,
    ).payload

    future_messages = [
        *prefix_messages,
        {
            "id": len(prefix_messages) + 1,
            "type": "message",
            "date": "2025-09-01T10:00:00+00:00",
            "from": "Анна",
            "from_id": "anna",
            "text": "совершенно новая будущая тема финансы бюджет",
        },
        {
            "id": len(prefix_messages) + 2,
            "type": "message",
            "date": "2025-10-01T10:00:00+00:00",
            "from": "Борис",
            "from_id": "boris",
            "text": "будущие слова не должны менять прошлый fit",
        },
    ]
    import_version(future_messages, "semantic-appended.json")
    second = SemanticStateService(db_session).build(
        corpus.id,
        prediction_time=prediction_time,
    ).payload

    assert first["temporal_scope"]["mode"] == "PREDICTIVE_AS_OF"
    assert first["temporal_scope"]["fit_availability_status"] == "KNOWN"
    assert first["temporal_scope"]["computed_at"] is not None
    assert without_computed_at(first["temporal_scope"]) == without_computed_at(
        second["temporal_scope"]
    )
    assert without_computed_at(first["topic_challengers"]) == without_computed_at(
        second["topic_challengers"]
    )
    assert without_computed_at(first["semantic_change"]) == without_computed_at(
        second["semantic_change"]
    )
    assert without_computed_at(first["change_points"]) == without_computed_at(
        second["change_points"]
    )
    assert without_computed_at(first["conversation_states"]) == without_computed_at(
        second["conversation_states"]
    )
    assert first["conversation_states"]["inference_mode"] == (
        "FORWARD_FILTER_AT_PREDICTION_TIME"
    )
    assert first["conversation_states"]["predictive_eligible"] is True
    assert len(first["conversation_states"]["sequence"]) == 1


def test_predictive_semantic_state_blocks_unknown_revision_availability(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="WhatsApp predictive", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    path = tmp_path / "predictive-whatsapp.txt"
    path.write_text(
        "[01/01/2025, 10:00] Anna: Исторический текст\n",
        encoding="utf-8",
    )
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects-whatsapp").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, path.name, "text/plain", "whatsapp"
    )

    retrospective = SemanticStateService(db_session).build(corpus.id).payload

    assert retrospective["temporal_scope"]["mode"] == "RETROSPECTIVE_SNAPSHOT"
    assert retrospective["temporal_scope"]["input_availability_status"] == "UNKNOWN"
    assert retrospective["temporal_scope"]["fit_availability_status"] == "UNKNOWN"
    assert retrospective["temporal_scope"]["max_input_available_at"] is None
    assert retrospective["temporal_scope"]["retrospective_observed_by"] is not None
    assert retrospective["temporal_scope"]["predictive_eligible"] is False

    with pytest.raises(ValueError, match="unknown revision availability"):
        SemanticStateService(db_session).build(
            corpus.id,
            prediction_time=datetime(2025, 1, 2, tzinfo=UTC),
        )
