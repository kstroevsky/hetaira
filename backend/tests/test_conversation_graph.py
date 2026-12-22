from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.analyzer import DeterministicAnalyzer
from prometheus_observatory.annotation_workbench import AnnotationWorkbenchService
from prometheus_observatory.conversation_graph import ConversationGraphService, MessageRow
from prometheus_observatory.importers import ImportService
from prometheus_observatory.linguistic_analysis import LinguisticAnalysisService
from prometheus_observatory.model_gateway import (
    EmbeddingResult,
    EvidenceBundle,
    LocalOpenAICompatibleEmbeddingAdapter,
    ModelPolicy,
)
from prometheus_observatory.models import (
    AnalysisRun,
    AnalysisTask,
    Annotation,
    AnnotationReview,
    Conversation,
    Corpus,
    CorpusSnapshot,
    DiscourseRelation,
    FeatureSetManifest,
    Message,
    MessageFeature,
    MessageRevision,
    ResponseRelation,
    SnapshotMessageRevision,
    new_id,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.text import text_hash

FIXTURE = Path(__file__).parent / "fixtures" / "telegram.json"


def imported_corpus(db_session: Session, tmp_path: Path) -> Corpus:
    corpus = Corpus(name="Граф диалога", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with FIXTURE.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, FIXTURE.name, "application/json", "telegram"
    )
    return corpus


def test_corpus_graph_keeps_source_reply_and_provisional_rankings_separate(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = imported_corpus(db_session, tmp_path)

    run = ConversationGraphService(db_session).create(corpus.id, include_encoder=False)
    result = ConversationGraphService(db_session).graph(corpus.id, run_id=run.id)

    assert run.status == "completed"
    assert run.configuration["candidate_limit"] == 40
    assert run.configuration["result_limit"] == 5
    assert run.configuration["gap_hours"] == 8
    assert run.configuration["candidate_policy"]["proposal_eligibility"] == {
        "source_native_reply_target_takes_precedence": True,
        "inferred_rank": 1,
        "minimum_lexical_similarity": 0.15,
        "score_semantics": "operational_threshold_not_probability",
    }
    assert len(result["explicit_replies"]) == 1
    explicit = result["explicit_replies"][0]
    assert explicit["relation_type"] == "REPLIES_TO"
    assert explicit["source_native"] is True
    assert explicit["markup_certainty"] == 1
    assert explicit["semantic_response_confidence"] is None
    assert explicit["score_semantics"] == "source_markup_certainty"
    assert explicit["legacy_confidence"] == explicit["confidence"] == 1
    explicit_uncertainty = explicit["measurement_uncertainty"]
    assert explicit_uncertainty["validity_state"] == "SOURCE_NATIVE"
    assert explicit_uncertainty["calibrated_probability"] is None
    assert explicit["probability_status"]["raw_score_is_probability"] is False
    assert explicit["sampling_eligibility"] == {
        "status": "unavailable",
        "reason": "calibrated_joint_or_conditional_model_unavailable",
    }
    assert len(result["response_candidates"]) == 1
    candidate = result["response_candidates"][0]
    assert candidate["method"].startswith("lexical-cosine")
    assert candidate["score_semantics"] == "uncalibrated_similarity"
    assert candidate["status"] == "provisional"
    candidate_uncertainty = candidate["measurement_uncertainty"]
    assert candidate_uncertainty["validity_state"] == "PROVISIONAL"
    assert candidate_uncertainty["endpoint_state"] == "NO_LINK_ALLOWED"
    assert candidate_uncertainty["calibrated_probability"] is None
    assert candidate_uncertainty["alternatives"]
    assert all(
        alternative["calibrated_probability"] is None
        for alternative in candidate_uncertainty["alternatives"]
    )
    assert candidate["probability_status"]["status"] == "unavailable"
    assert candidate["sampling_eligibility"]["status"] == "unavailable"
    feature_bundle = candidate["candidate_features"]
    assert feature_bundle["schema"] == "hetaira.reply-candidate-features.v1"
    assert feature_bundle["policy_version"] == "reply-candidate-features@0.2.0"
    assert feature_bundle["role"] == "challenger_features_only"
    assert feature_bundle["ranking_effect"] == "none"
    features = feature_bundle["features"]
    assert {
        "time_gap",
        "turn_distance",
        "speaker_pair",
        "explicit_mentions",
        "quoted_text_overlap",
        "named_entities",
        "noun_phrases",
        "question_answer_compatibility",
        "dialogue_act_compatibility",
        "prior_directional_reply_tendency",
        "topic_context_similarity",
        "second_person_address",
        "lexical_similarity",
    } == set(features)
    assert features["time_gap"]["availability"]["status"] == "AVAILABLE"
    assert features["turn_distance"]["availability"]["status"] == "AVAILABLE"
    assert features["named_entities"]["availability"] == {
        "status": "UNAVAILABLE",
        "reason": "pinned_linguistic_dependency_not_resolved",
    }
    assert features["noun_phrases"]["availability"]["status"] == "UNAVAILABLE"
    assert features["dialogue_act_compatibility"]["availability"]["status"] == (
        "UNAVAILABLE"
    )
    assert features["topic_context_similarity"]["availability"]["status"] == "UNAVAILABLE"
    assert features["prior_directional_reply_tendency"]["value"] == {
        "prior_directional_replies": 0,
        "prior_outbound_replies": 0,
        "rate": None,
    }
    annotation = db_session.get(Annotation, candidate["annotation_id"])
    assert annotation is not None
    assert annotation.raw_confidence is None
    assert annotation.value["accepted_edge"] is False
    assert annotation.value["feature_policy_version"] == "reply-candidate-features@0.2.0"
    assert annotation.alternatives[0]["value"]["candidate_features"] == feature_bundle
    assert {item["revision_id"] for item in annotation.evidence}
    assert db_session.scalar(select(ResponseRelation).where(ResponseRelation.run_id == run.id))
    assert db_session.scalar(select(DiscourseRelation).where(DiscourseRelation.run_id == run.id))
    discourse_annotation = db_session.scalar(
        select(Annotation).where(
            Annotation.run_id == run.id,
            Annotation.kind == "discourse_relation",
        )
    )
    assert discourse_annotation is not None
    for evidence in discourse_annotation.evidence:
        revision = db_session.get(MessageRevision, evidence["revision_id"])
        assert revision is not None
        exact = revision.text[evidence["start_codepoint"] : evidence["end_codepoint"]]
        assert text_hash(exact) == evidence["exact_text_hash"]
        assert len(exact) < len(revision.text) or exact == "?"
    assert (
        ConversationGraphService(db_session).create(corpus.id, include_encoder=False).id == run.id
    )


def test_candidate_reply_tendency_uses_only_strictly_prior_timestamps(
    db_session: Session, tmp_path: Path
) -> None:
    payload = {
        "name": "History group",
        "id": "history-chat",
        "messages": [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "from": "Анна",
                "from_id": "user-anna",
                "text": "Вопрос?",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2025-01-01T09:01:00+00:00",
                "from": "Борис",
                "from_id": "user-boris",
                "text": "Первый ответ",
                "reply_to_message_id": 1,
            },
            {
                "id": 3,
                "type": "message",
                "date": "2025-01-01T09:01:00+00:00",
                "from": "Борис",
                "from_id": "user-boris",
                "text": "Второй ответ в ту же минуту",
                "reply_to_message_id": 1,
            },
            {
                "id": 4,
                "type": "message",
                "date": "2025-01-01T09:02:00+00:00",
                "from": "Борис",
                "from_id": "user-boris",
                "text": "Третий ответ позже",
                "reply_to_message_id": 1,
            },
        ],
    }
    corpus = Corpus(name="История", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    source_path = tmp_path / "history.json"
    source_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    with source_path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "history-objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, source_path.name, "application/json", "telegram"
    )

    service = ConversationGraphService(db_session)
    run = service.create(corpus.id, include_encoder=False)
    graph = service.graph(corpus.id, run_id=run.id)
    external_by_id = {
        message.id: message.external_id for message in db_session.scalars(select(Message))
    }
    candidates = {
        external_by_id[item["source_message_id"]]: item
        for item in graph["response_candidates"]
        if external_by_id[item["target_message_id"]] == "1"
    }

    same_timestamp = candidates["3"]["candidate_features"]["features"][
        "prior_directional_reply_tendency"
    ]["value"]
    later = candidates["4"]["candidate_features"]["features"][
        "prior_directional_reply_tendency"
    ]["value"]
    assert same_timestamp == {
        "prior_directional_replies": 0,
        "prior_outbound_replies": 0,
        "rate": None,
    }
    assert later == {
        "prior_directional_replies": 2,
        "prior_outbound_replies": 2,
        "rate": 1,
    }


def test_candidate_features_pin_available_linguistic_and_dialogue_dependencies(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = imported_corpus(db_session, tmp_path)
    dialogue_run = DeterministicAnalyzer(db_session).analyze(corpus.id)
    linguistic_run = LinguisticAnalysisService(db_session).create(
        corpus.id, include_local_parser=False
    )

    service = ConversationGraphService(db_session)
    pending_run = service.create(corpus.id, include_encoder=False, execute=False)
    service.cancel(pending_run.id)
    run = service.resume(pending_run.id)
    result = service.graph(corpus.id, run_id=run.id)
    candidate = result["response_candidates"][0]
    features = candidate["candidate_features"]["features"]

    policy = run.configuration["candidate_feature_policy"]
    assert policy["linguistic_run_id"] == linguistic_run.id
    assert policy["dialogue_act_run_id"] == dialogue_run.id
    assert features["named_entities"]["availability"]["status"] == "AVAILABLE"
    assert features["noun_phrases"]["availability"]["status"] == "AVAILABLE"
    assert features["dialogue_act_compatibility"]["availability"]["status"] == "AVAILABLE"
    assert features["named_entities"]["provenance"]["dependency_run_id"] == linguistic_run.id
    assert features["dialogue_act_compatibility"]["provenance"][
        "dependency_run_id"
    ] == dialogue_run.id


def test_discourse_rule_evidence_keeps_repeated_unicode_cues_minimal() -> None:
    source = MessageRow(
        message_id="source",
        conversation_id="conversation",
        external_id="2",
        revision_id="source-revision",
        sender_id="sender",
        sent_at=datetime.now(UTC),
        text="Ок 👍, потом ОК — deploy готов.",
        text_hash="source-hash",
        reply_to_external_id="1",
    )
    target = MessageRow(
        message_id="target",
        conversation_id="conversation",
        external_id="1",
        revision_id="target-revision",
        sender_id="target-sender",
        sent_at=datetime.now(UTC) - timedelta(minutes=1),
        text="Deploy готов?",
        text_hash="target-hash",
        reply_to_external_id=None,
    )

    proposals = ConversationGraphService._discourse_proposals(source, target, 0.5)
    acknowledgment = next(item for item in proposals if item["relation_type"] == "ACKNOWLEDGES")

    assert [
        source.text[item["start_codepoint"] : item["end_codepoint"]]
        for item in acknowledgment["evidence"]
    ] == ["Ок", "ОК"]
    assert all(item["object_type"] == "message" for item in acknowledgment["evidence"])
    assert all(item["object_id"] == source.message_id for item in acknowledgment["evidence"])
    assert all(item["revision_id"] == source.revision_id for item in acknowledgment["evidence"])
    answer = next(item for item in proposals if item["relation_type"] == "ANSWERS")
    evidence = answer["evidence"][0]
    assert target.text[evidence["start_codepoint"] : evidence["end_codepoint"]] == "?"
    assert evidence["object_type"] == "message"
    assert evidence["object_id"] == target.message_id
    assert evidence["revision_id"] == target.revision_id
    assert answer["structural_basis"] == [
        "target_contains_question_mark",
        "source_contains_no_question_mark",
        "source_has_at_least_two_tokens",
    ]


def test_structural_discourse_rule_does_not_fabricate_highlighted_evidence() -> None:
    source = MessageRow(
        message_id="source",
        conversation_id="conversation",
        external_id="2",
        revision_id="source-revision",
        sender_id="sender",
        sent_at=datetime.now(UTC),
        text="Redis deploy работает стабильно после исправления",
        text_hash="source-hash",
        reply_to_external_id="1",
    )
    target = MessageRow(
        message_id="target",
        conversation_id="conversation",
        external_id="1",
        revision_id="target-revision",
        sender_id="target-sender",
        sent_at=datetime.now(UTC) - timedelta(minutes=1),
        text="Redis работает",
        text_hash="target-hash",
        reply_to_external_id=None,
    )

    proposal = next(
        item
        for item in ConversationGraphService._discourse_proposals(source, target, 0.5)
        if item["relation_type"] == "ELABORATES"
    )

    assert proposal["evidence"] == []
    assert proposal["structural_basis"] == [
        "positive_lexical_overlap",
        "source_token_count_exceeds_target",
    ]


def test_discourse_cue_offsets_hash_exact_mixed_script_text_after_emoji() -> None:
    source = MessageRow(
        message_id="source",
        conversation_id="conversation",
        external_id="2",
        revision_id="source-revision",
        sender_id="sender",
        sent_at=datetime.now(UTC),
        text='🙂 deploy готов — он написал «ОК», потом окей.',
        text_hash="source-hash",
        reply_to_external_id="1",
    )
    target = MessageRow(
        message_id="target",
        conversation_id="conversation",
        external_id="1",
        revision_id="target-revision",
        sender_id="target-sender",
        sent_at=datetime.now(UTC) - timedelta(minutes=1),
        text="deploy готов",
        text_hash="target-hash",
        reply_to_external_id=None,
    )

    proposal = next(
        item
        for item in ConversationGraphService._discourse_proposals(source, target, 0.5)
        if item["relation_type"] == "ACKNOWLEDGES"
    )
    reconstructed = [
        source.text[item["start_codepoint"] : item["end_codepoint"]]
        for item in proposal["evidence"]
    ]

    assert reconstructed == ["ОК", "окей"]
    assert all(
        text_hash(exact) == evidence["exact_text_hash"]
        for exact, evidence in zip(reconstructed, proposal["evidence"], strict=True)
    )


def test_negative_agreement_is_not_also_an_acceptance_relation() -> None:
    source = MessageRow(
        message_id="source",
        conversation_id="conversation",
        external_id="2",
        revision_id="source-revision",
        sender_id="sender",
        sent_at=datetime.now(UTC),
        text="Не согласен: это неверно.",
        text_hash="source-hash",
        reply_to_external_id="1",
    )
    target = MessageRow(
        message_id="target",
        conversation_id="conversation",
        external_id="1",
        revision_id="target-revision",
        sender_id="target-sender",
        sent_at=datetime.now(UTC) - timedelta(minutes=1),
        text="Это верно.",
        text_hash="target-hash",
        reply_to_external_id=None,
    )

    labels = {
        item["relation_type"]
        for item in ConversationGraphService._discourse_proposals(source, target, 0.2)
    }

    assert "REJECTS" in labels
    assert "ACCEPTS" not in labels


def test_lexical_graph_abstains_for_empty_source_text(
    db_session: Session, tmp_path: Path
) -> None:
    payload = {
        "id": "empty-source",
        "name": "Пустой источник",
        "messages": [
            {
                "id": 1,
                "type": "message",
                "date": "2026-01-01T10:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "проверяем данные",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-01-01T10:01:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "",
            },
        ],
    }
    source_path = tmp_path / "empty-source.json"
    source_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name="Пустой источник", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with source_path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects-empty-source").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, source_path.name, "application/json", "telegram"
    )

    run = ConversationGraphService(db_session).create(corpus.id, include_encoder=False)
    blank = db_session.scalar(select(Message).where(Message.external_id == "2"))

    assert blank is not None
    assert (
        db_session.scalar(
            select(ResponseRelation).where(
                ResponseRelation.run_id == run.id,
                ResponseRelation.source_message_id == blank.id,
            )
        )
        is None
    )


def test_graph_run_can_cancel_before_execution_and_resume_idempotently(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = imported_corpus(db_session, tmp_path)
    service = ConversationGraphService(db_session)
    run = service.create(corpus.id, include_encoder=False, execute=False)

    assert service.cancel(run.id).status == "cancelled"
    resumed = service.resume(run.id)
    assert resumed.status == "completed"
    first_count = len(
        list(db_session.scalars(select(ResponseRelation).where(ResponseRelation.run_id == run.id)))
    )
    assert service.resume(run.id).status == "completed"
    assert (
        len(
            list(
                db_session.scalars(
                    select(ResponseRelation).where(ResponseRelation.run_id == run.id)
                )
            )
        )
        == first_count
    )
    assert all(
        task.status in {"completed", "disabled"}
        for task in db_session.scalars(select(AnalysisTask).where(AnalysisTask.run_id == run.id))
    )


def test_default_graph_artifact_never_publishes_incomplete_run(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = imported_corpus(db_session, tmp_path)
    service = ConversationGraphService(db_session)
    completed = service.create(corpus.id, include_encoder=False)

    incomplete = AnalysisRun(
        snapshot_id=completed.snapshot_id,
        run_type="conversation-graph",
        status="failed",
        progress=0.5,
        configuration={"fingerprint": "incomplete"},
    )
    db_session.add(incomplete)
    db_session.commit()

    published = service.graph(corpus.id)
    assert published["run"]["id"] == completed.id
    with pytest.raises(LookupError, match="conversation graph run not found"):
        service.graph(corpus.id, run_id=incomplete.id)


def test_machine_graph_proposal_accepts_human_review_without_becoming_gold(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = imported_corpus(db_session, tmp_path)
    run = ConversationGraphService(db_session).create(corpus.id, include_encoder=False)
    annotation = db_session.scalar(
        select(Annotation).where(
            Annotation.run_id == run.id,
            Annotation.kind == "responds_to_candidates",
        )
    )
    assert annotation is not None

    review = AnnotationWorkbenchService(db_session).review(
        annotation.id, decision="confirmed", reviewer="human-reviewer"
    )

    assert isinstance(review, AnnotationReview)
    assert annotation.status == "provisional"
    graph = ConversationGraphService(db_session).graph(corpus.id, run_id=run.id)
    reviewed_candidate = next(
        candidate
        for candidate in graph["response_candidates"]
        if candidate["annotation_id"] == annotation.id
    )
    review_payload = reviewed_candidate["review"]
    assert review_payload is not None
    assert review_payload["reviewed_at"] is not None
    assert review_payload["available_at"] >= review_payload["reviewed_at"]
    assert review_payload["availability_basis"] == (
        "human_review_event_and_system_observation"
    )


def test_conversation_graph_reference_uses_single_final_and_full_conversation_groups(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = imported_corpus(db_session, tmp_path)
    service = AnnotationWorkbenchService(db_session)
    annotation_set = service.create_conversation_graph_reference(corpus.id)
    units = service.list_units(annotation_set.id, limit=100)

    assert annotation_set.sampling_spec["judgment_protocol"] == "single_final_reference_v1"
    assert annotation_set.sampling_spec["required_tasks"] == [
        "reply_target",
        "discourse_relation",
    ]
    assert len({unit["group_id"] for unit in units}) == 1
    context = service.unit_context(units[0]["id"], "FINAL")
    assert {judgment["slot"] for judgment in context["judgments"]} == {"FINAL"}
    with pytest.raises(LookupError):
        service.submit_task_judgment(
            units[0]["id"],
            "reply_target",
            "A",
            status="ABSENT",
            annotator="human",
            annotations=[],
        )


def test_full_conversation_search_is_independent_of_candidate_horizon(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = imported_corpus(db_session, tmp_path)
    message = db_session.scalar(select(Message).where(Message.external_id == "2"))
    assert message is not None

    items = ConversationGraphService(db_session).search_conversation_messages(
        corpus.id,
        message.conversation_id,
        query="проверим",
        before_message_id=message.id,
    )

    assert [item["external_id"] for item in items] == ["1"]


def test_frozen_single_human_reference_reports_endpoint_metrics(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = imported_corpus(db_session, tmp_path)
    graph_service = ConversationGraphService(db_session)
    run = graph_service.create(corpus.id, include_encoder=False)
    annotation_service = AnnotationWorkbenchService(db_session)
    annotation_set = annotation_service.create_conversation_graph_reference(corpus.id)
    units = annotation_service.list_units(annotation_set.id, limit=100)
    messages = {message.id: message for message in db_session.scalars(select(Message))}
    first = next(unit for unit in units if messages[unit["object_id"]].external_id == "1")
    second = next(unit for unit in units if messages[unit["object_id"]].external_id == "2")
    for task in ("reply_target", "discourse_relation"):
        annotation_service.submit_task_judgment(
            first["id"],
            task,
            "FINAL",
            status="ABSENT",
            annotator="single-human",
            annotations=[],
        )
    annotation_service.submit_task_judgment(
        second["id"],
        "reply_target",
        "FINAL",
        status="PRESENT",
        annotator="single-human",
        annotations=[
            {
                "kind": "reply_target",
                "value": {
                    "source_message_id": second["object_id"],
                    "target_message_id": first["object_id"],
                },
                "spans": [{"start_codepoint": 0, "end_codepoint": len(second["text"])}],
            }
        ],
    )
    annotation_service.submit_task_judgment(
        second["id"],
        "discourse_relation",
        "FINAL",
        status="PRESENT",
        annotator="single-human",
        annotations=[
            {
                "kind": "discourse_relation",
                "value": {
                    "source_message_id": second["object_id"],
                    "target_message_id": first["object_id"],
                    "relation_type": "ACCEPTS",
                },
                "spans": [{"start_codepoint": 0, "end_codepoint": len(second["text"])}],
            }
        ],
    )
    annotation_service.freeze(annotation_set.id)

    with pytest.raises(ValueError, match="no development units"):
        graph_service.evaluate_reference(annotation_set.id, run.id)
    report = graph_service.evaluate_reference(
        annotation_set.id,
        run.id,
        split=second["split"],
    )

    assert report["status"] == "single_human_provisional"
    assert report["schema"] == "hetaira.conversation-graph-evaluation.v2"
    assert report["reference_population"]["split"] == second["split"]
    assert report["candidate_policy"]["version"] == "strict-prior-reply-candidates@0.3.0"
    assert report["candidate_feature_policy"]["version"] == "reply-candidate-features@0.2.0"
    assert report["candidate_feature_policy"]["ranking_effect"] == "none"
    assert report["candidate_generation"]["availability_status"] == "AVAILABLE"
    assert report["candidate_generation"]["recall"] == 1
    assert report["candidate_generation"]["precision"] == 1
    lexical = report["reply_ranking"]["lexical-cosine-ru@0.1.0"]
    assert lexical["full_ranking_recall"] == 1
    assert lexical["full_ranking_precision"] == 1
    assert lexical["mean_reciprocal_rank"] == 1
    assert lexical["rank_tradeoff"] == [
        {
            "k": 1,
            "predicted_pairs": 1,
            "true_positive": 1,
            "precision": 1,
            "recall": 1,
        }
    ]
    assert report["discourse"]["by_label"]["ACCEPTS"]["recall"] == 1
    assert report["calibration"]["ece"] is None
    assert report["reference_availability"]["availability_status"] == "KNOWN"
    assert report["reference_availability"]["max_input_available_at"] is not None
    assert report["reference_availability"]["predictive_eligible"] is False


def test_candidate_generation_recall_is_independent_of_ranked_result_limit(
    db_session: Session, tmp_path: Path
) -> None:
    payload = {
        "id": "candidate-universe",
        "name": "Candidate universe",
        "messages": [
            {
                "id": 1,
                "type": "message",
                "date": "2026-01-01T09:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Совсем другая тема.",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-01-01T09:01:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "Альфа альфа отчёт.",
            },
            {
                "id": 3,
                "type": "message",
                "date": "2026-01-01T09:02:00+00:00",
                "from": "Вера",
                "from_id": "vera",
                "text": "Альфа отчёт.",
            },
            {
                "id": 4,
                "type": "message",
                "date": "2026-01-01T09:03:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Альфа альфа отчёт.",
            },
        ],
    }
    source_path = tmp_path / "candidate-universe.json"
    source_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name="Candidate universe", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with source_path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, source_path.name, "application/json", "telegram"
    )
    graph_service = ConversationGraphService(db_session)
    run = graph_service.create(
        corpus.id,
        include_encoder=False,
        candidate_limit=3,
        result_limit=1,
    )
    messages = {message.external_id: message for message in db_session.scalars(select(Message))}
    source_message = messages["4"]
    gold_target = messages["1"]
    selected_rows = list(
        db_session.scalars(
            select(ResponseRelation).where(
                ResponseRelation.run_id == run.id,
                ResponseRelation.source_message_id == source_message.id,
                ResponseRelation.scoring_method == "lexical-cosine-ru@0.1.0",
            )
        )
    )
    assert len(selected_rows) == 1
    assert selected_rows[0].target_message_id != gold_target.id

    annotation_service = AnnotationWorkbenchService(db_session)
    annotation_set = annotation_service.create_conversation_graph_reference(corpus.id)
    units = annotation_service.list_units(annotation_set.id, limit=100)
    unit_by_external = {
        messages_by_id.external_id: unit
        for unit in units
        if (messages_by_id := db_session.get(Message, unit["object_id"])) is not None
    }
    for external_id, unit in unit_by_external.items():
        if external_id == "4":
            annotation_service.submit_task_judgment(
                unit["id"],
                "reply_target",
                "FINAL",
                status="PRESENT",
                annotator="single-human",
                annotations=[
                    {
                        "kind": "reply_target",
                        "value": {
                            "source_message_id": source_message.id,
                            "target_message_id": gold_target.id,
                        },
                        "spans": [
                            {"start_codepoint": 0, "end_codepoint": len(unit["text"])}
                        ],
                    }
                ],
            )
        else:
            annotation_service.submit_task_judgment(
                unit["id"],
                "reply_target",
                "FINAL",
                status="ABSENT",
                annotator="single-human",
                annotations=[],
            )
        annotation_service.submit_task_judgment(
            unit["id"],
            "discourse_relation",
            "FINAL",
            status="ABSENT",
            annotator="single-human",
            annotations=[],
        )
    annotation_service.freeze(annotation_set.id)

    source_unit = unit_by_external["4"]
    report = graph_service.evaluate_reference(
        annotation_set.id,
        run.id,
        split=source_unit["split"],
    )

    assert report["candidate_generation"]["recall"] == 1
    lexical = report["reply_ranking"]["lexical-cosine-ru@0.1.0"]
    assert lexical["mean_reciprocal_rank"] == pytest.approx(1 / 3)
    assert lexical["rank_tradeoff"][0]["recall"] == 0
    assert lexical["rank_tradeoff"][-1]["recall"] == 1


def test_graph_records_empty_and_missing_context_without_crossing_time_horizon(
    db_session: Session,
) -> None:
    corpus = Corpus(name="Границы", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.flush()
    conversation = Conversation(
        corpus_id=corpus.id,
        platform="telegram",
        source_namespace="boundary",
        external_id="boundary-chat",
        title="Границы",
    )
    db_session.add(conversation)
    db_session.flush()
    snapshot = CorpusSnapshot(
        corpus_id=corpus.id,
        source_hash="a" * 64,
        manifest_hash="b" * 64,
        message_count=4,
        label="boundary",
    )
    db_session.add(snapshot)
    db_session.flush()
    started = datetime(2025, 1, 1, 9, tzinfo=UTC)
    inputs = [
        ("1", started, "Привет 🙂", None),
        ("2", started + timedelta(hours=9), "", None),
        ("3", started + timedelta(hours=9, minutes=1), "Это ответ", "missing"),
        ("4", started + timedelta(hours=9, minutes=2), "Да 🙂", None),
    ]
    message_ids: dict[str, str] = {}
    for external_id, sent_at, text, reply_to in inputs:
        message = Message(
            conversation_id=conversation.id,
            external_id=external_id,
            sender_id=None,
            sent_at=sent_at,
            source_local_timestamp=sent_at.isoformat(),
            source_timezone_assumption="UTC",
            resolved_timestamp=sent_at,
            reply_to_external_id=reply_to,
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
        message_ids[external_id] = message.id
    db_session.commit()

    service = ConversationGraphService(db_session)
    run = service.create(corpus.id, include_encoder=False)
    payload = service.run_payload(run.id)
    checkpoint = next(
        task["checkpoint"]
        for task in payload["tasks"]
        if task["task_key"] == "candidate_generation"
    )
    relations = list(
        db_session.scalars(select(ResponseRelation).where(ResponseRelation.run_id == run.id))
    )

    assert payload["execution_provenance"]["status"] == "completed"
    assert payload["execution_provenance"]["environment"]["content_hash"]
    assert checkpoint["diagnostics"] == {
        "empty_source_messages": 1,
        "missing_explicit_targets": 1,
    }
    assert all(relation.target_message_id != message_ids["1"] for relation in relations)
    final_annotation = db_session.scalar(
        select(Annotation).where(
            Annotation.run_id == run.id,
            Annotation.object_id == message_ids["4"],
            Annotation.kind == "responds_to_candidates",
        )
    )
    assert final_annotation is not None
    assert final_annotation.evidence[0]["end_codepoint"] == len("Да 🙂")


def test_response_history_excludes_equal_timestamp_messages_across_batches(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = {
        "id": "response-ties",
        "name": "Response ties",
        "messages": [
            {
                "id": 1,
                "type": "message",
                "date": "2026-01-01T00:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Совсем другая ранняя тема.",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-01-01T10:00:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "Проверим новый отчёт сегодня.",
            },
            {
                "id": 3,
                "type": "message",
                "date": "2026-01-01T10:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Новый отчёт проверим сегодня.",
                "reply_to_message_id": 1,
            },
        ],
    }
    source_path = tmp_path / "response-ties.json"
    source_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name="Response ties", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with source_path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, source_path.name, "application/json", "telegram"
    )
    service = ConversationGraphService(db_session)
    monkeypatch.setattr(service.settings, "conversation_graph_batch_size", 2)

    run = service.create(corpus.id, include_encoder=False, execute=False)
    original_is_cancelled = service._is_cancelled

    def stop_after_first_batch(run_id: str) -> bool:
        task = service._tasks(run_id)["candidate_generation"]
        return int(task.checkpoint["scan"]["processed"]) >= 2

    monkeypatch.setattr(service, "_is_cancelled", stop_after_first_batch)
    partial = service.execute(run.id)
    checkpoint = service._tasks(run.id)["candidate_generation"].checkpoint

    assert partial.status == "running"
    assert checkpoint["scan"]["processed"] == 2
    assert checkpoint["scan"]["snapshot_id"] == run.snapshot_id
    assert checkpoint["scan"]["manifest_hash"]
    assert checkpoint["scan"]["cursor"]["message_id"] == checkpoint["pending_history"][-1][
        "message_id"
    ]

    monkeypatch.setattr(service, "_is_cancelled", original_is_cancelled)
    run = service.resume(run.id)
    messages = {message.external_id: message for message in db_session.scalars(select(Message))}
    reference_search = service.search_conversation_messages(
        corpus.id,
        messages["3"].conversation_id,
        query="отчёт",
        before_message_id=messages["3"].id,
    )
    assert all(item["external_id"] != "2" for item in reference_search)
    tied_targets = list(
        db_session.scalars(
            select(ResponseRelation).where(
                ResponseRelation.run_id == run.id,
                ResponseRelation.source_message_id == messages["3"].id,
                ResponseRelation.target_message_id == messages["2"].id,
            )
        )
    )

    assert tied_targets == []
    explicit_target = db_session.scalar(
        select(ResponseRelation).where(
            ResponseRelation.run_id == run.id,
            ResponseRelation.source_message_id == messages["3"].id,
            ResponseRelation.target_message_id == messages["1"].id,
        )
    )
    assert explicit_target is not None
    relations = list(
        db_session.scalars(select(ResponseRelation).where(ResponseRelation.run_id == run.id))
    )
    assert len(relations) == 1
    completed_checkpoint = service._tasks(run.id)["candidate_generation"].checkpoint
    assert completed_checkpoint["scan"]["processed"] == 3
    assert completed_checkpoint["diagnostics"]["explicit_targets_outside_horizon"] == 1


def test_non_prior_source_native_target_stays_out_of_candidate_inference(
    db_session: Session, tmp_path: Path
) -> None:
    payload = {
        "id": "future-native-target",
        "name": "Future native target",
        "messages": [
            {
                "id": 1,
                "type": "message",
                "date": "2026-01-01T10:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Ответ раньше цели.",
                "reply_to_message_id": 2,
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-01-01T10:01:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "Будущая цель.",
            },
        ],
    }
    source_path = tmp_path / "future-native-target.json"
    source_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name="Future native target", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with source_path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, source_path.name, "application/json", "telegram"
    )

    service = ConversationGraphService(db_session)
    run = service.create(corpus.id, include_encoder=False)
    messages = {message.external_id: message for message in db_session.scalars(select(Message))}
    future_candidate = db_session.scalar(
        select(ResponseRelation).where(
            ResponseRelation.run_id == run.id,
            ResponseRelation.source_message_id == messages["1"].id,
            ResponseRelation.target_message_id == messages["2"].id,
        )
    )
    graph = service.graph(corpus.id, run_id=run.id)
    checkpoint = service._tasks(run.id)["candidate_generation"].checkpoint

    assert future_candidate is None
    assert checkpoint["diagnostics"]["non_prior_explicit_targets"] == 1
    assert any(
        edge["source_message_id"] == messages["1"].id
        and edge["target_message_id"] == messages["2"].id
        for edge in graph["explicit_replies"]
    )


def test_encoder_reranks_full_candidate_universe_beyond_lexical_result_limit(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = {
        "id": "encoder-full-universe",
        "name": "Encoder full universe",
        "messages": [
            {
                "id": 1,
                "type": "message",
                "date": "2026-01-01T09:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Далёкая цель.",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-01-01T09:01:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "Альфа бета источник.",
            },
            {
                "id": 3,
                "type": "message",
                "date": "2026-01-01T09:02:00+00:00",
                "from": "Вера",
                "from_id": "vera",
                "text": "Альфа источник.",
            },
            {
                "id": 4,
                "type": "message",
                "date": "2026-01-01T09:03:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Альфа бета источник.",
            },
        ],
    }
    source_path = tmp_path / "encoder-full-universe.json"
    source_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name="Encoder full universe", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with source_path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, source_path.name, "application/json", "telegram"
    )
    service = ConversationGraphService(db_session)
    monkeypatch.setattr(service.settings, "local_embedding_base_url", "http://127.0.0.1:8080/v1")
    monkeypatch.setattr(service.settings, "local_embedding_revision", "pinned-test-revision")
    monkeypatch.setattr(service.settings, "object_store", tmp_path / "feature-objects")
    messages = {message.external_id: message for message in db_session.scalars(select(Message))}
    revision_by_external = {
        external_id: db_session.scalar(
            select(MessageRevision).where(MessageRevision.message_id == message.id)
        )
        for external_id, message in messages.items()
    }
    revision_vectors = {
        revision_by_external["1"].id: [1.0, 0.0],
        revision_by_external["2"].id: [0.0, 1.0],
        revision_by_external["3"].id: [0.0, 1.0],
        revision_by_external["4"].id: [1.0, 0.0],
    }

    def embed(
        adapter: LocalOpenAICompatibleEmbeddingAdapter,
        bundle: EvidenceBundle,
        _policy: ModelPolicy,
    ) -> EmbeddingResult:
        return EmbeddingResult(
            vectors=[revision_vectors[item.evidence_id] for item in bundle.items],
            provider=adapter.provider,
            model=adapter.model,
            latency_ms=1,
            request_hash=bundle.request_hash(),
            truncated=[False] * len(bundle.items),
        )

    monkeypatch.setattr(LocalOpenAICompatibleEmbeddingAdapter, "embed", embed)

    run = service.create(
        corpus.id,
        include_encoder=True,
        candidate_limit=3,
        result_limit=1,
    )
    lexical = db_session.scalar(
        select(ResponseRelation).where(
            ResponseRelation.run_id == run.id,
            ResponseRelation.source_message_id == messages["4"].id,
            ResponseRelation.scoring_method == "lexical-cosine-ru@0.1.0",
        )
    )
    encoder = db_session.scalar(
        select(ResponseRelation).where(
            ResponseRelation.run_id == run.id,
            ResponseRelation.source_message_id == messages["4"].id,
            ResponseRelation.scoring_method == "multilingual-e5-cosine@0.1.0",
        )
    )
    encoder_annotation = db_session.get(Annotation, encoder.annotation_id) if encoder else None
    graph = service.graph(corpus.id, run_id=run.id)
    encoder_graph_candidate = next(
        candidate
        for candidate in graph["response_candidates"]
        if candidate["method"] == "multilingual-e5-cosine@0.1.0"
        and candidate["source_message_id"] == messages["4"].id
    )

    assert lexical is not None
    assert lexical.target_message_id == messages["2"].id
    assert encoder is not None
    assert encoder.target_message_id == messages["1"].id
    assert encoder_annotation is not None
    assert encoder_annotation.value["candidate_universe_size"] == 3
    assert len(encoder_annotation.alternatives) == 3
    assert encoder_graph_candidate["candidate_features"] is not None


def test_encoder_failure_preserves_completed_baseline(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus = imported_corpus(db_session, tmp_path)
    service = ConversationGraphService(db_session)
    monkeypatch.setattr(service.settings, "local_embedding_base_url", "http://127.0.0.1:9/v1")
    monkeypatch.setattr(service.settings, "local_embedding_revision", "pinned-test-revision")

    run = service.create(corpus.id, include_encoder=True)
    payload = service.run_payload(run.id)
    encoder = next(task for task in payload["tasks"] if task["task_key"] == "encoder_challenger")

    assert run.status == "completed"
    assert encoder["status"] == "failed"
    assert encoder["error"]
    assert db_session.scalar(
        select(ResponseRelation).where(
            ResponseRelation.run_id == run.id,
            ResponseRelation.scoring_method == "lexical-cosine-ru@0.1.0",
        )
    )


def test_local_encoder_challenger_caches_features_and_keeps_scores_uncalibrated(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus = imported_corpus(db_session, tmp_path)
    service = ConversationGraphService(db_session)
    monkeypatch.setattr(service.settings, "local_embedding_base_url", "http://127.0.0.1:8080/v1")
    monkeypatch.setattr(service.settings, "local_embedding_revision", "pinned-test-revision")
    monkeypatch.setattr(service.settings, "object_store", tmp_path / "feature-objects")

    def embed(
        adapter: LocalOpenAICompatibleEmbeddingAdapter,
        bundle: EvidenceBundle,
        _policy: ModelPolicy,
    ) -> EmbeddingResult:
        items = bundle.items
        return EmbeddingResult(
            vectors=[[1.0, float(index + 1)] for index, _item in enumerate(items)],
            provider=adapter.provider,
            model=adapter.model,
            latency_ms=1,
            request_hash=bundle.request_hash(),
            truncated=[False] * len(items),
        )

    monkeypatch.setattr(LocalOpenAICompatibleEmbeddingAdapter, "embed", embed)

    run = service.create(corpus.id, include_encoder=True)
    payload = service.run_payload(run.id)
    encoder = next(task for task in payload["tasks"] if task["task_key"] == "encoder_challenger")
    graph = service.graph(corpus.id, run_id=run.id)

    assert encoder["status"] == "completed"
    feature = db_session.scalar(select(MessageFeature).where(MessageFeature.run_id == run.id))
    assert feature is not None
    assert feature.values == []
    assert feature.payload_chunk_id is not None
    assert feature.payload_row_index is not None
    encoder_candidates = [
        candidate
        for candidate in graph["response_candidates"]
        if candidate["method"] == "multilingual-e5-cosine@0.1.0"
    ]
    assert encoder_candidates
    assert all(
        candidate["score_semantics"] == "uncalibrated_similarity"
        for candidate in encoder_candidates
    )


def test_encoder_storage_revision_does_not_reuse_legacy_json_feature_identity(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus = imported_corpus(db_session, tmp_path)
    service = ConversationGraphService(db_session)
    monkeypatch.setattr(service.settings, "local_embedding_base_url", "http://127.0.0.1:8080/v1")
    monkeypatch.setattr(service.settings, "local_embedding_revision", "pinned-test-revision")
    monkeypatch.setattr(service.settings, "object_store", tmp_path / "feature-objects")

    snapshot = db_session.scalar(
        select(CorpusSnapshot).where(CorpusSnapshot.corpus_id == corpus.id)
    )
    assert snapshot is not None
    legacy_run = AnalysisRun(
        id=new_id(),
        snapshot_id=snapshot.id,
        run_type="legacy-json-embedding-fixture",
        status="completed",
        progress=1,
        configuration={},
    )
    db_session.add(legacy_run)
    memberships = list(
        db_session.scalars(
            select(SnapshotMessageRevision).where(
                SnapshotMessageRevision.snapshot_id == snapshot.id
            )
        )
    )
    legacy_producer_hash = hashlib.sha256(
        (
            f"{service.settings.local_embedding_model}:pinned-test-revision:"
            "query-prefix:mean-normalized"
        ).encode()
    ).hexdigest()
    for membership in memberships:
        db_session.add(
            MessageFeature(
                id=new_id(),
                snapshot_id=snapshot.id,
                run_id=legacy_run.id,
                message_id=membership.message_id,
                revision_id=membership.revision_id,
                feature_type="sentence_embedding",
                producer_hash=legacy_producer_hash,
                dimensions=2,
                values=[1.0, 1.0],
                truncated=False,
            )
        )
    db_session.commit()

    embedded_revision_ids: list[str] = []

    def embed(
        adapter: LocalOpenAICompatibleEmbeddingAdapter,
        bundle: EvidenceBundle,
        _policy: ModelPolicy,
    ) -> EmbeddingResult:
        embedded_revision_ids.extend(item.evidence_id for item in bundle.items)
        return EmbeddingResult(
            vectors=[[1.0, float(index + 1)] for index, _item in enumerate(bundle.items)],
            provider=adapter.provider,
            model=adapter.model,
            latency_ms=1,
            request_hash=bundle.request_hash(),
            truncated=[False] * len(bundle.items),
        )

    monkeypatch.setattr(LocalOpenAICompatibleEmbeddingAdapter, "embed", embed)

    run = service.create(corpus.id, include_encoder=True)
    new_features = list(
        db_session.scalars(select(MessageFeature).where(MessageFeature.run_id == run.id))
    )
    manifest = db_session.scalar(
        select(FeatureSetManifest).where(FeatureSetManifest.run_id == run.id)
    )

    assert embedded_revision_ids
    assert new_features
    assert manifest is not None
    assert manifest.dtype == "float32"
    assert manifest.producer_run_ids == [run.id]
    assert all(feature.producer_hash != legacy_producer_hash for feature in new_features)
    assert all(feature.values == [] for feature in new_features)
    assert all(feature.payload_chunk_id is not None for feature in new_features)
    assert db_session.scalar(
        select(MessageFeature).where(MessageFeature.run_id == legacy_run.id).limit(1)
    ) is not None


def test_discourse_proposals_do_not_expand_across_all_ranked_candidates(
    db_session: Session, tmp_path: Path
) -> None:
    payload = {
        "id": "precision",
        "name": "Precision",
        "messages": [
            {
                "id": 1,
                "type": "message",
                "date": "2026-01-01T10:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Сервер и релиз.",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-01-01T10:01:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "Кофе и погода.",
            },
            {
                "id": 3,
                "type": "message",
                "date": "2026-01-01T10:02:00+00:00",
                "from": "Вера",
                "from_id": "vera",
                "text": "Согласна.",
            },
            {
                "id": 4,
                "type": "message",
                "date": "2026-01-01T10:03:00+00:00",
                "from": "Вера",
                "from_id": "vera",
                "reply_to_message_id": 1,
                "text": "Согласна, сервер и релиз.",
            },
        ],
    }
    path = tmp_path / "precision.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name="Precision", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, path.name, "application/json", "telegram"
    )

    service = ConversationGraphService(db_session)
    run = service.create(corpus.id, include_encoder=False)
    messages = {message.external_id: message for message in db_session.scalars(select(Message))}
    inferred = service.graph(corpus.id, run_id=run.id)
    third_candidates = [
        item
        for item in inferred["response_candidates"]
        if item["source_message_id"] == messages["3"].id
    ]
    fourth_relations = list(
        db_session.scalars(
            select(DiscourseRelation).where(
                DiscourseRelation.run_id == run.id,
                DiscourseRelation.source_message_id == messages["4"].id,
            )
        )
    )

    assert len(third_candidates) == 2
    assert all(item["proposal_eligible"] is False for item in third_candidates)
    assert not db_session.scalar(
        select(DiscourseRelation).where(
            DiscourseRelation.run_id == run.id,
            DiscourseRelation.source_message_id == messages["3"].id,
        )
    )
    assert fourth_relations
    assert {item.target_message_id for item in fourth_relations} == {messages["1"].id}
