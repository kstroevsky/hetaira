from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.config import get_settings
from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import (
    AnalysisRun,
    Annotation,
    ConceptCluster,
    ConceptClusterMembership,
    ConceptMention,
    Corpus,
    Message,
    MessageRevision,
    PropositionCluster,
    PropositionClusterMembership,
    PropositionMention,
    SemanticIdentityCandidate,
    SemanticIdentityRelation,
    SemanticIdentityReview,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.ontology import SemanticIdentityReference
from prometheus_observatory.schemas import SemanticIdentityReviewCreate, SemanticIdentityRunCreate
from prometheus_observatory.semantic_identity import (
    PROVISIONAL,
    REVIEWED,
    SemanticIdentityService,
    build_exact_proposition_identity,
)


def _exact(**updates: object):
    payload = {
        "text": "Анна отправит отчёт завтра на 5 страниц",
        "language": "ru",
        "predicate_arguments": [
            {
                "predicate": {"text": "отправит", "lemma": "отправить", "upos": "VERB"},
                "arguments": [
                    {
                        "role": "ARG0",
                        "token": {"text": "Анна", "lemma": "анна", "upos": "PROPN"},
                    },
                    {
                        "role": "ARG1",
                        "token": {"text": "отчёт", "lemma": "отчёт", "upos": "NOUN"},
                    },
                ],
            }
        ],
        "resolved_referents": [
            {"mention_id": "m1", "referent_type": "participant", "referent_id": "anna"}
        ],
        "attribution": {"status": "none_observed", "source_id": None},
        "negation": [],
        "modality": [],
        "temporal_qualifiers": [{"text": "завтра", "lemma": "завтра", "upos": "ADV"}],
        "numeric_qualifiers": [{"text": "5", "lemma": "5", "upos": "NUM"}],
        "unresolved_context": [],
    }
    payload.update(updates)
    return build_exact_proposition_identity(**payload)


def _import_identity_fixture(db_session: Session, tmp_path: Path) -> Corpus:
    get_settings().object_store = tmp_path / "analysis-objects"
    payload = {
        "id": "identity-chat",
        "name": "Semantic identity fixture",
        "messages": [
            {
                "id": 1,
                "type": "message",
                "date": "2026-01-01T10:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Анна отправит отчёт завтра на 5 страниц.",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-01-01T10:01:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "Борис отправит отчёт завтра на 6 страниц.",
            },
            {
                "id": 3,
                "type": "message",
                "date": "2026-01-01T10:02:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Она не отправит отчёт сегодня.",
            },
            {
                "id": 4,
                "type": "message",
                "date": "2026-01-01T10:03:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "Новый отчёт готов.",
            },
        ],
    }
    path = tmp_path / "semantic-identity.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name="Identity", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus,
        stored,
        path.name,
        "application/json",
        "telegram",
    )
    return corpus


def test_exact_identity_preserves_semantic_qualifiers_and_is_order_stable() -> None:
    baseline = _exact()
    reordered = _exact(
        resolved_referents=list(reversed(baseline.structure["resolved_referents"])),
        predicate_arguments=list(reversed(baseline.structure["predicate_arguments"])),
    )

    assert baseline.status == "available"
    assert baseline.identity_key is not None
    assert reordered.identity_key == baseline.identity_key

    variants = [
        _exact(
            predicate_arguments=[
                {
                    "predicate": {
                        "text": "отправит",
                        "lemma": "отправить",
                        "upos": "VERB",
                    },
                    "arguments": [
                        {
                            "role": "ARG0",
                            "token": {"text": "Борис", "lemma": "борис", "upos": "PROPN"},
                        }
                    ],
                }
            ]
        ),
        _exact(attribution={"status": "resolved", "source_id": "boris"}),
        _exact(negation=[{"marker": {"lemma": "не"}, "governed": {"lemma": "отправить"}}]),
        _exact(modality=[{"lemma": "мочь", "token": {"lemma": "мочь"}}]),
        _exact(temporal_qualifiers=[{"text": "сегодня", "lemma": "сегодня", "upos": "ADV"}]),
        _exact(numeric_qualifiers=[{"text": "6", "lemma": "6", "upos": "NUM"}]),
    ]

    assert all(item.identity_key is not None for item in variants)
    assert all(item.identity_key != baseline.identity_key for item in variants)


def test_matching_surface_with_unresolved_context_is_not_exact_identity() -> None:
    resolved = _exact()
    unresolved = _exact(unresolved_context=["unresolved_referent"])
    missing_arguments = _exact(predicate_arguments=None)

    assert resolved.identity_key is not None
    assert unresolved.status == "unavailable"
    assert unresolved.identity_key is None
    assert unresolved.unavailable_reasons == ("unresolved_referent",)
    assert missing_arguments.identity_key is None
    assert "predicate_arguments_unresolved" in missing_arguments.unavailable_reasons


def test_provisional_identity_reference_cannot_impersonate_an_accepted_cluster() -> None:
    with pytest.raises(ValueError, match="provisional semantic neighborhoods"):
        SemanticIdentityReference(
            identity_level=PROVISIONAL,
            cluster_id="cluster-1",
            cluster_key="key-1",
            cluster_version=1,
            identity_key_version="v1",
            validation_status="UNEVALUATED",
        )


def test_semantic_identity_request_contract_requires_explicit_embedding_selection() -> None:
    assert SemanticIdentityRunCreate().feature_requirement() is None
    requirement = SemanticIdentityRunCreate(feature_set_id="feature-set-1").feature_requirement()
    assert requirement is not None
    assert requirement.feature_type == "sentence_embedding"
    assert requirement.feature_set_id == "feature-set-1"

    with pytest.raises(ValueError, match="requires a relation_type"):
        SemanticIdentityReviewCreate(reviewer="reviewer", decision="CONFIRMED")
    with pytest.raises(ValueError, match="only confirmed"):
        SemanticIdentityReviewCreate(
            reviewer="reviewer",
            decision="DISPUTED",
            relation_type="RELATED",
        )


def test_semantic_identity_run_preserves_source_spans_and_keeps_similarity_provisional(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus = _import_identity_fixture(db_session, tmp_path)
    service = SemanticIdentityService(db_session)

    run = service.create(corpus.id)
    repeated = service.create(
        corpus.id,
        snapshot_id=run.snapshot_id,
        foundation_run_id=run.configuration["foundation_run_id"],
        linguistic_run_id=run.configuration["linguistic_run_id"],
    )
    payload = service.payload(corpus.id, run_id=run.id)

    assert run.status == "completed"
    assert repeated.id == run.id
    assert payload["identity_contract"]["similarity_is_transitive"] is False
    assert payload["identity_contract"]["provisional_neighborhoods_are_clusters"] is False
    assert payload["candidate_pairs"]
    assert all(item["candidate_state"] == PROVISIONAL for item in payload["candidate_pairs"])
    assert all(item["calibrated_probability"] is None for item in payload["candidate_pairs"])
    assert all(
        item["score_semantics"] == "operational_similarity_evidence_not_probability"
        for item in payload["candidate_pairs"]
    )
    assert all(
        item["measurement_uncertainty"]["validity_state"] == "PROVISIONAL"
        and item["measurement_uncertainty"]["endpoint_state"] == "ALTERNATIVE_SET"
        and item["measurement_uncertainty"]["raw_score"] == item["raw_similarity"]
        and item["probability_status"]["status"] == "unavailable"
        and item["sampling_eligibility"]["status"] == "unavailable"
        for item in payload["candidate_pairs"]
    )
    assert all(item["source_annotation_id"] for item in payload["proposition_mentions"])
    assert all(
        item["producer"]["analysis_run_id"] == run.configuration["foundation_run_id"]
        and item["producer"]["model_provider"] == "deterministic"
        and item["producer"]["model"]
        for item in payload["proposition_mentions"]
    )
    assert any(
        alternative["target_text"]
        for candidate in payload["candidate_pairs"]
        for alternative in candidate["alternatives"]
    )

    mentions = list(
        db_session.scalars(select(ConceptMention).where(ConceptMention.run_id == run.id))
    )
    assert mentions
    for mention in mentions:
        message_revision = db_session.get(MessageRevision, mention.revision_id)
        assert message_revision is not None
        source_text = message_revision.text[mention.start_codepoint : mention.end_codepoint]
        assert source_text == mention.exact_text

    key_annotations = list(
        db_session.scalars(
            select(Annotation).where(
                Annotation.run_id == run.id,
                Annotation.kind == "proposition_identity_key",
            )
        )
    )
    assert key_annotations
    verbal = [
        item
        for item in key_annotations
        if "отправ" in str(item.value["structure"]["normalized_proposition"])
    ]
    assert verbal
    assert all(item.value["status"] == "unavailable" for item in verbal)
    assert all(
        "predicate_arguments_unresolved" in item.value["unavailable_reasons"] for item in verbal
    )


def test_only_reviewed_equivalence_unions_identity_and_review_history_is_append_only(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus = _import_identity_fixture(db_session, tmp_path)
    service = SemanticIdentityService(db_session)
    run = service.create(corpus.id)
    candidates = list(
        db_session.scalars(
            select(SemanticIdentityCandidate)
            .where(SemanticIdentityCandidate.run_id == run.id)
            .order_by(SemanticIdentityCandidate.created_at, SemanticIdentityCandidate.id)
        )
    )
    assert candidates
    candidate = candidates[0]

    before_clusters = list(
        db_session.scalars(select(PropositionCluster).where(PropositionCluster.run_id == run.id))
    )
    related = service.review_candidate(
        candidate.id,
        reviewer="reviewer-a",
        decision="CONFIRMED",
        relation_type="RELATED",
        evidence=[{"basis": "human_semantic_review"}],
    )
    after_related = list(
        db_session.scalars(select(PropositionCluster).where(PropositionCluster.run_id == run.id))
    )
    assert len(after_related) == len(before_clusters)
    relation = db_session.scalar(
        select(SemanticIdentityRelation).where(SemanticIdentityRelation.review_id == related.id)
    )
    assert relation is not None
    assert relation.relation_type == "RELATED"

    equivalent = service.review_candidate(
        candidate.id,
        reviewer="reviewer-b",
        decision="CONFIRMED",
        relation_type="SEMANTICALLY_EQUIVALENT",
        evidence=[{"basis": "human_semantic_review"}],
    )
    reviews = list(
        db_session.scalars(
            select(SemanticIdentityReview)
            .where(SemanticIdentityReview.candidate_id == candidate.id)
            .order_by(SemanticIdentityReview.review_sequence)
        )
    )
    assert [item.id for item in reviews] == [related.id, equivalent.id]
    assert [item.review_sequence for item in reviews] == [1, 2]

    reviewed_clusters = list(
        db_session.scalars(
            select(PropositionCluster).where(
                PropositionCluster.run_id == run.id,
                PropositionCluster.identity_level == REVIEWED,
            )
        )
    )
    assert reviewed_clusters
    latest = reviewed_clusters[-1]
    memberships = list(
        db_session.scalars(
            select(PropositionClusterMembership).where(
                PropositionClusterMembership.cluster_id == latest.id
            )
        )
    )
    assert {item.proposition_id for item in memberships} >= {
        candidate.source_id,
        candidate.target_id,
    }
    assert latest.validation_status == "UNEVALUATED"
    assert latest.validation_evidence["human_review_does_not_establish_scientific_validation"]

    payload = service.payload(corpus.id, run_id=run.id)
    assert payload["temporal_scope"]["mode"] == "RETROSPECTIVE_SNAPSHOT"
    assert payload["temporal_scope"]["predictive_eligible"] is False
    assert payload["temporal_scope"]["current_state_review_count"] == 2

    candidate_payload = next(
        item for item in payload["candidate_pairs"] if item["id"] == candidate.id
    )
    equivalent_payload = next(
        item for item in candidate_payload["reviews"] if item["id"] == equivalent.id
    )
    assert candidate_payload["measurement_uncertainty"]["validity_state"] == "REVIEWED"
    assert candidate_payload["measurement_uncertainty"]["score_semantics"] == (
        "operational_similarity_evidence_not_probability"
    )
    assert candidate_payload["probability_status"]["status"] == "unavailable"
    assert equivalent_payload["measurement_uncertainty"]["validity_state"] == "REVIEWED"
    assert equivalent_payload["measurement_uncertainty"]["score_semantics"] == (
        "human_confirmation_not_probability"
    )
    assert equivalent_payload["probability_status"]["status"] == "unavailable"
    review_available_at = datetime.fromisoformat(
        equivalent_payload["availability"]["available_at"]
    )
    assert review_available_at >= equivalent.reviewed_at

    cluster_payload = next(
        item for item in payload["proposition_clusters"] if item["id"] == latest.id
    )
    cluster_available_at = datetime.fromisoformat(cluster_payload["availability"]["available_at"])
    assert cluster_payload["availability"]["availability_status"] == "KNOWN"
    assert equivalent.id in cluster_payload["availability"]["review_ids"]
    assert cluster_available_at >= review_available_at

    relation_payload = next(
        item for item in payload["relations"] if item["review_id"] == equivalent.id
    )
    assert relation_payload["measurement_uncertainty"]["validity_state"] == "REVIEWED"
    assert relation_payload["probability_status"]["status"] == "unavailable"
    assert datetime.fromisoformat(relation_payload["availability"]["available_at"]) >= (
        review_available_at
    )
    assert datetime.fromisoformat(payload["temporal_scope"]["available_at"]) >= review_available_at

    reviewed_references = [
        item["identity_reference"]
        for item in payload["proposition_mentions"]
        if item["identity_reference"]
        and item["identity_reference"]["identity_level"] == REVIEWED
    ]
    assert reviewed_references
    assert all(
        reference["availability"]["availability_status"] == "KNOWN"
        and datetime.fromisoformat(reference["availability"]["available_at"])
        >= review_available_at
        for reference in reviewed_references
    )


def test_concept_equivalence_is_reviewed_and_split_history_is_reversible(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus = _import_identity_fixture(db_session, tmp_path)
    service = SemanticIdentityService(db_session)
    run = service.create(corpus.id)
    candidates = list(
        db_session.scalars(
            select(SemanticIdentityCandidate)
            .where(
                SemanticIdentityCandidate.run_id == run.id,
                SemanticIdentityCandidate.source_scope == "CONCEPT_MENTION",
            )
            .order_by(SemanticIdentityCandidate.created_at, SemanticIdentityCandidate.id)
        )
    )
    assert candidates
    candidate = next(
        item
        for item in candidates
        if (
            db_session.get(ConceptMention, item.source_id).mention_kind == "NOUN_PHRASE"
            or db_session.get(ConceptMention, item.target_id).mention_kind == "NOUN_PHRASE"
        )
    )
    assert candidate.candidate_state == PROVISIONAL
    assert candidate.calibrated_probability is None
    assert candidate.srl_signal["status"] == "unavailable"
    assert candidate.srl_signal["reason"] == "not_applicable_to_concept_mentions"

    review = service.review_candidate(
        candidate.id,
        reviewer="reviewer-concept",
        decision="CONFIRMED",
        relation_type="SEMANTICALLY_EQUIVALENT",
        evidence=[{"basis": "human_semantic_review"}],
    )
    reviewed_clusters = list(
        db_session.scalars(
            select(ConceptCluster).where(
                ConceptCluster.run_id == run.id,
                ConceptCluster.identity_level == REVIEWED,
            )
        )
    )
    assert reviewed_clusters
    parent = reviewed_clusters[-1]
    memberships = list(
        db_session.scalars(
            select(ConceptClusterMembership).where(
                ConceptClusterMembership.cluster_id == parent.id
            )
        )
    )
    member_ids = sorted(item.mention_id for item in memberships)
    assert {candidate.source_id, candidate.target_id}.issubset(member_ids)
    assert parent.validation_status == "UNEVALUATED"
    assert parent.validation_evidence["human_review_does_not_establish_scientific_validation"]
    assert any(item.review_id == review.id for item in memberships)

    left = service.append_concept_cluster_version(
        run_id=run.id,
        predecessor_ids=[parent.id],
        mention_ids=[member_ids[0]],
        decision_type="SPLIT",
        identity_level=REVIEWED,
    )
    right = service.append_concept_cluster_version(
        run_id=run.id,
        predecessor_ids=[parent.id],
        mention_ids=member_ids[1:],
        decision_type="SPLIT",
        identity_level=REVIEWED,
    )
    db_session.commit()

    assert db_session.get(ConceptCluster, parent.id) is not None
    assert db_session.get(ConceptCluster, left.id) is not None
    assert db_session.get(ConceptCluster, right.id) is not None
    assert left.predecessor_ids == [parent.id]
    assert right.predecessor_ids == [parent.id]

    payload = service.payload(corpus.id, run_id=run.id)
    candidate_payload = next(
        item for item in payload["candidate_pairs"] if item["id"] == candidate.id
    )
    assert candidate_payload["source_scope"] == "CONCEPT_MENTION"
    assert candidate_payload["score_semantics"] == (
        "operational_similarity_evidence_not_probability"
    )
    cluster_ids = {item["id"] for item in payload["concept_clusters"]}
    assert {parent.id, left.id, right.id}.issubset(cluster_ids)
    parent_payload = next(item for item in payload["concept_clusters"] if item["id"] == parent.id)
    assert parent_payload["validation_evidence"][
        "human_review_does_not_establish_scientific_validation"
    ]
    chronological_concepts = payload["chronological_concept_mentions"]
    assert chronological_concepts == sorted(
        chronological_concepts,
        key=lambda item: (item["occurred_at"], item["message_id"], item["start_codepoint"]),
    )
    reviewed_mentions = {
        item["id"]: item
        for item in chronological_concepts
        if item["id"] in {candidate.source_id, candidate.target_id}
    }
    assert set(reviewed_mentions) == {candidate.source_id, candidate.target_id}
    assert all(item["identity_reference"] is not None for item in reviewed_mentions.values())
    assert all(
        item["identity_reference"]["identity_level"] == REVIEWED
        and item["identity_reference"]["cluster_version"] >= 1
        and item["identity_reference"]["identity_key_version"] == (
            "concept-exact-identity@0.1.0"
        )
        for item in reviewed_mentions.values()
    )


def test_cluster_split_appends_versions_and_keeps_old_targets_resolvable(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus = _import_identity_fixture(db_session, tmp_path)
    service = SemanticIdentityService(db_session)
    run = service.create(corpus.id)
    proposition_ids = list(
        db_session.scalars(
            select(PropositionMention.id)
            .join(Annotation, Annotation.id == PropositionMention.annotation_id)
            .where(Annotation.run_id == run.configuration["foundation_run_id"])
            .order_by(PropositionMention.id)
        )
    )
    assert len(proposition_ids) >= 2
    parent = service.append_proposition_cluster_version(
        run_id=run.id,
        predecessor_ids=[],
        proposition_ids=proposition_ids[:2],
        decision_type="CREATE",
        identity_level=REVIEWED,
    )
    db_session.commit()

    left = service.append_proposition_cluster_version(
        run_id=run.id,
        predecessor_ids=[parent.id],
        proposition_ids=[proposition_ids[0]],
        decision_type="SPLIT",
        identity_level=REVIEWED,
    )
    right = service.append_proposition_cluster_version(
        run_id=run.id,
        predecessor_ids=[parent.id],
        proposition_ids=[proposition_ids[1]],
        decision_type="SPLIT",
        identity_level=REVIEWED,
    )
    db_session.commit()

    assert left.id != right.id != parent.id
    assert db_session.get(PropositionCluster, parent.id) is not None
    assert db_session.get(PropositionCluster, left.id) is not None
    assert db_session.get(PropositionCluster, right.id) is not None
    assert left.predecessor_ids == [parent.id]
    assert right.predecessor_ids == [parent.id]


def test_original_proposition_mentions_are_immutable(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus = _import_identity_fixture(db_session, tmp_path)
    service = SemanticIdentityService(db_session)
    run = service.create(corpus.id)
    proposition = db_session.scalar(
        select(PropositionMention)
        .join(Annotation, Annotation.id == PropositionMention.annotation_id)
        .where(Annotation.run_id == run.configuration["foundation_run_id"])
    )
    assert proposition is not None
    proposition.normalized_text = "mutated"

    with pytest.raises(ValueError, match="PropositionMention is immutable"):
        db_session.flush()


def test_failed_semantic_identity_build_recovers_on_retry_and_preserves_failed_attempt(
    db_session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    corpus = _import_identity_fixture(db_session, tmp_path)
    service = SemanticIdentityService(db_session)

    def _boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("injected transient candidate stage failure")

    monkeypatch.setattr(SemanticIdentityService, "_commit_candidate_neighborhoods", _boom)
    with pytest.raises(RuntimeError, match="injected transient candidate stage failure"):
        service.create(corpus.id)

    failed_runs = list(
        db_session.scalars(
            select(AnalysisRun).where(
                AnalysisRun.run_type == "semantic-identity",
                AnalysisRun.status == "failed",
            )
        )
    )
    assert len(failed_runs) == 1
    failed_run_id = failed_runs[0].id

    monkeypatch.undo()
    recovered = service.create(corpus.id)
    assert recovered.status == "completed"
    assert recovered.id != failed_run_id
    assert recovered.configuration["attempt_number"] == 2
    assert recovered.configuration["recovered_from_failed_run_ids"] == [failed_run_id]

    # Failed-attempt provenance remains preserved intact in DB; subsequent call reuses completed run
    failed_row = db_session.get(AnalysisRun, failed_run_id)
    assert failed_row is not None
    assert failed_row.status == "failed"
    reused = service.create(corpus.id)
    assert reused.id == recovered.id


def test_relative_deictic_time_resolves_local_date_separates_days_and_abstains_on_unknown_tz(
    db_session: Session,
    tmp_path: Path,
) -> None:
    get_settings().object_store = tmp_path / "analysis-objects"
    payload = {
        "id": "deictic-time-chat",
        "name": "Deictic time fixture",
        "messages": [
            {
                "id": 1,
                "type": "message",
                "date": "2026-01-01T09:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Красный план нужен сегодня.",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-01-01T15:00:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "Красный план нужен сегодня.",
            },
            {
                "id": 3,
                "type": "message",
                "date": "2026-01-02T09:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Красный план нужен сегодня.",
            },
            {
                "id": 4,
                "type": "message",
                "date": "2026-01-01T09:30:00",
                "from": "Вера",
                "from_id": "vera",
                "text": "Красный план нужен сегодня.",
            },
            {
                "id": 5,
                "type": "message",
                "date": "2026-01-01T10:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Красный план нужен сейчас.",
            },
            {
                "id": 6,
                "type": "message",
                "date": "2026-01-01T10:05:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Красный план нужен позже.",
            },
            {
                "id": 7,
                "type": "message",
                "date": "2026-01-02T10:05:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "Красный план нужен раньше.",
            },
            {
                "id": 8,
                "type": "message",
                "date": "2026-01-01T10:10:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Красный план нужен на следующей неделе.",
            },
            {
                "id": 9,
                "type": "message",
                "date": "2026-01-02T10:15:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Вчерашний красный план нужен.",
            },
            {
                "id": 10,
                "type": "message",
                "date": "2026-01-03T10:15:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "Вчерашний красный план нужен.",
            },
            {
                "id": 11,
                "type": "message",
                "date": "2026-01-01T10:20:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Красный план нужен утром.",
            },
            {
                "id": 12,
                "type": "message",
                "date": "2025-12-31T10:25:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Красный план нужен в будущем году.",
            },
            {
                "id": 13,
                "type": "message",
                "date": "2026-01-01T10:25:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "Красный план нужен с прошлого года.",
            },
            {
                "id": 14,
                "type": "message",
                "date": "2026-01-01T10:30:00+00:00",
                "from": "Вера",
                "from_id": "vera",
                "text": "Красный план нужен через неделю.",
            },
        ],
    }
    path = tmp_path / "deictic-time.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name="Deictic", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus,
        stored,
        path.name,
        "application/json",
        "telegram",
    )

    service = SemanticIdentityService(db_session)
    run = service.create(corpus.id)
    result = service.payload(corpus.id, run_id=run.id)

    ext_by_msg_id = {
        row.id: row.external_id
        for row in db_session.scalars(select(MessageRevision.message_id))
        for row in [db_session.get(Message, row)]
        if row is not None
    }
    by_ext = {
        ext_by_msg_id[item["message_id"]]: item
        for item in result["proposition_mentions"]
        if item["message_id"] in ext_by_msg_id
    }

    # Same-day Jan 1 repetition shares exact key and cluster with resolved_reference_date=2026-01-01
    assert by_ext["1"]["exact_identity"]["status"] == "available"
    assert by_ext["2"]["exact_identity"]["status"] == "available"
    assert by_ext["1"]["exact_identity"]["identity_key"] == (
        by_ext["2"]["exact_identity"]["identity_key"]
    )
    assert by_ext["1"]["identity_reference"]["cluster_id"] == (
        by_ext["2"]["identity_reference"]["cluster_id"]
    )

    # Different-day Jan 2 utterance has resolved_reference_date=2026-01-02 -> distinct exact key!
    assert by_ext["3"]["exact_identity"]["status"] == "available"
    assert by_ext["3"]["exact_identity"]["identity_key"] != (
        by_ext["1"]["exact_identity"]["identity_key"]
    )
    assert by_ext["3"]["identity_reference"]["cluster_id"] != (
        by_ext["1"]["identity_reference"]["cluster_id"]
    )

    # Unknown-timezone naive timestamp -> abstains on deictic "сегодня"
    assert by_ext["4"]["exact_identity"]["status"] == "unavailable"
    assert by_ext["4"]["exact_identity"]["identity_key"] is None
    assert "unresolved_deictic_time_unknown_timezone" in (
        by_ext["4"]["exact_identity"]["unavailable_reasons"]
    )

    # Unresolvable relative temporal deictics ("сейчас", "позже", "раньше",
    # "на следующей неделе", "утром", "в будущем году", "с прошлого года", "через неделю")
    # abstain rather than collapsing across dates
    for ext_id in ("5", "6", "7", "8", "11", "12", "13", "14"):
        assert by_ext[ext_id]["exact_identity"]["status"] == "unavailable"
        assert by_ext[ext_id]["exact_identity"]["identity_key"] is None
        assert "unresolved_deictic_time" in by_ext[ext_id]["exact_identity"]["unavailable_reasons"]

    # Deictic day adjectives ("вчерашний") bind resolved local reference date & separate days
    assert by_ext["9"]["exact_identity"]["status"] == "available"
    assert by_ext["10"]["exact_identity"]["status"] == "available"
    assert by_ext["9"]["exact_identity"]["identity_key"] != (
        by_ext["10"]["exact_identity"]["identity_key"]
    )


def test_running_semantic_identity_run_blocks_duplicate_concurrent_attempt(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus = _import_identity_fixture(db_session, tmp_path)
    service = SemanticIdentityService(db_session)
    completed = service.create(corpus.id)
    # Mark the existing run as still running to verify active-task conflict protection
    completed.status = "running"
    completed.completed_at = None
    db_session.commit()

    with pytest.raises(ValueError, match="already in progress"):
        service.create(corpus.id)
