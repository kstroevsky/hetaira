import json
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.importers import ImportService
from prometheus_observatory.model_gateway import (
    EvidenceBundle,
    LocalPairClassificationAdapter,
    ModelPolicy,
    PairClassificationResult,
)
from prometheus_observatory.models import Annotation, Corpus, PropositionRelation
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.reasoning_graph import ReasoningGraphService

FIXTURE = Path(__file__).parent / "fixtures" / "telegram.json"


def test_reasoning_graph_uses_propositions_and_keeps_nli_independent(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Reasoning", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with FIXTURE.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, FIXTURE.name, "application/json", "telegram"
    )

    service = ReasoningGraphService(db_session)
    run = service.create(corpus.id, include_nli=True)
    graph = service.graph(corpus.id, run_id=run.id)

    assert run.status == "completed"
    assert graph["propositions"]
    components = list(
        db_session.scalars(
            select(Annotation).where(
                Annotation.run_id == run.id,
                Annotation.kind == "argument_component",
            )
        )
    )
    candidates = list(
        db_session.scalars(
            select(Annotation).where(
                Annotation.run_id == run.id,
                Annotation.kind == "argument_relation_candidate",
            )
        )
    )
    assert components
    assert candidates
    assert all(item.value["accepted_relation"] is None for item in candidates)
    assert any(item["relation_type"] == "SUPPORTS" for item in graph["relations"])
    assert all(item["status"] == "provisional" for item in graph["relations"])
    nli_task = next(
        task
        for task in service.run_payload(run.id)["tasks"]
        if task["task_key"] == "nli_challenger"
    )
    assert nli_task["status"] == "unavailable"
    assert not list(
        db_session.scalars(
            select(PropositionRelation).where(
                PropositionRelation.run_id == run.id,
                PropositionRelation.relation_type.like("NLI_%"),
            )
        )
    )


def test_local_nli_is_persisted_as_a_non_truth_challenger(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus = Corpus(name="NLI", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with FIXTURE.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, FIXTURE.name, "application/json", "telegram"
    )
    service = ReasoningGraphService(db_session)
    monkeypatch.setattr(service.settings, "local_nli_base_url", "http://127.0.0.1:8082/v1")
    monkeypatch.setattr(service.settings, "local_nli_revision", "nli-revision-1")

    def classify(
        adapter: LocalPairClassificationAdapter,
        bundle: EvidenceBundle,
        pairs: list[dict[str, str]],
        _policy: ModelPolicy,
    ) -> PairClassificationResult:
        return PairClassificationResult(
            classifications=[
                {
                    "pair_id": pair["pair_id"],
                    "label": "ENTAILMENT",
                    "scores": {"ENTAILMENT": 0.8, "CONTRADICTION": 0.1, "NEUTRAL": 0.1},
                }
                for pair in pairs
            ],
            provider=adapter.provider,
            model=adapter.model,
            latency_ms=1,
            request_hash=bundle.request_hash(),
        )

    monkeypatch.setattr(LocalPairClassificationAdapter, "classify_pairs", classify)

    run = service.create(corpus.id, include_nli=True)
    nli = db_session.scalar(
        select(Annotation).where(Annotation.run_id == run.id, Annotation.kind == "nli_relation")
    )

    assert nli is not None
    assert nli.value["label"] == "ENTAILMENT"
    assert nli.value["truth_status"] == "not_determined"
    assert nli.calibrated_confidence is None


def test_ambiguous_multi_proposition_endpoints_remain_candidates_without_edges(
    db_session: Session, tmp_path: Path
) -> None:
    payload = {
        "id": "ambiguous-argument",
        "name": "Ambiguous argument",
        "messages": [
            {
                "id": 1,
                "type": "message",
                "date": "2026-01-01T10:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Релиз переносим на пятницу. Документацию обновляем сегодня.",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-01-01T10:01:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "reply_to_message_id": 1,
                "text": "Согласен, это разумно.",
            },
        ],
    }
    path = tmp_path / "ambiguous-reasoning.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name="Ambiguous", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, path.name, "application/json", "telegram"
    )

    service = ReasoningGraphService(db_session)
    run = service.create(corpus.id, include_nli=False)
    candidates = list(
        db_session.scalars(
            select(Annotation).where(
                Annotation.run_id == run.id,
                Annotation.kind == "argument_relation_candidate",
            )
        )
    )

    assert len(candidates) == 2
    assert all(item.value["proposal_eligible"] is False for item in candidates)
    assert all(
        item.value["abstention_reasons"] == ["ambiguous_multi_proposition_endpoints"]
        for item in candidates
    )
    assert not db_session.scalar(
        select(PropositionRelation).where(PropositionRelation.run_id == run.id)
    )


@pytest.mark.parametrize(
    ("text", "target_text", "discourse", "expected_reason"),
    [
        (
            "It did not",
            "Why did Redis cause the outage?",
            {"ANSWERS"},
            "discourse_features_insufficient_for_argument_edge",
        ),
        (
            "A is faster, B is cheaper",
            "Which option should we choose?",
            {"CONTRASTS"},
            "discourse_features_insufficient_for_argument_edge",
        ),
        (
            'Он написал «не согласен», затем ушёл.',
            "Redis caused the outage",
            {"REJECTS"},
            "discourse_features_insufficient_for_argument_edge",
        ),
    ],
)
def test_discourse_or_quoted_cues_cannot_create_argument_edges(
    text: str, target_text: str, discourse: set[str], expected_reason: str
) -> None:
    relation, reasons, cues = ReasoningGraphService._relation_signal(
        text,
        target_text,
        discourse,
        False,
        source_native=True,
    )

    assert relation is None
    assert reasons == [expected_reason]
    assert cues == []


def test_unquoted_negative_agreement_is_an_attack_not_a_conflicting_signal() -> None:
    relation, reasons, cues = ReasoningGraphService._relation_signal(
        "Не согласен: это неверно.",
        "Это верно.",
        {"REJECTS"},
        False,
        source_native=True,
    )

    assert relation == "ATTACKS"
    assert reasons == []
    assert {cue["kind"] for cue in cues} == {"attack"}
    assert all(cue["target_bound"] is True for cue in cues)


def test_unrelated_clause_cue_cannot_license_argument_edge() -> None:
    relation, reasons, cues = ReasoningGraphService._relation_signal(
        "Согласен с отчётом; PostgreSQL обновим завтра.",
        "Redis нужно отключить.",
        {"ACCEPTS"},
        False,
        source_native=True,
    )

    assert relation is None
    assert reasons == ["argument_cue_not_target_bound"]
    assert cues
    assert all(cue["target_bound"] is False for cue in cues)
    assert all(cue["binding_basis"] == "cue_clause_has_no_target_binding" for cue in cues)


def test_standalone_cue_on_inferred_reply_pair_is_not_target_bound() -> None:
    relation, reasons, cues = ReasoningGraphService._relation_signal(
        "Согласен.",
        "Redis нужно отключить.",
        {"ACCEPTS"},
        False,
        source_native=False,
    )

    assert relation is None
    assert reasons == ["argument_cue_not_target_bound"]
    assert cues
    assert cues[0]["binding_basis"] == "standalone_cue_requires_source_native_target"


def test_inferred_reply_argument_candidate_is_retained_without_relation_edge(
    db_session: Session, tmp_path: Path
) -> None:
    payload = {
        "id": "inferred-argument",
        "name": "Inferred argument",
        "messages": [
            {
                "id": 1,
                "type": "message",
                "date": "2026-01-01T10:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Redis отключаем сегодня.",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-01-01T10:01:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "Согласен с отчётом; Redis отключаем сегодня.",
            },
        ],
    }
    path = tmp_path / "inferred-argument.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name="Inferred", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects-inferred").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, path.name, "application/json", "telegram"
    )

    run = ReasoningGraphService(db_session).create(corpus.id, include_nli=False)
    candidates = list(
        db_session.scalars(
            select(Annotation).where(
                Annotation.run_id == run.id,
                Annotation.kind == "argument_relation_candidate",
            )
        )
    )
    argument_edges = list(
        db_session.scalars(
            select(PropositionRelation).where(
                PropositionRelation.run_id == run.id,
                PropositionRelation.relation_type.in_(["SUPPORTS", "ATTACKS"]),
            )
        )
    )

    assert candidates
    assert any(
        candidate.value["abstention_reasons"] == ["argument_cue_not_target_bound"]
        and candidate.value["candidate_features"]["source_native_reply_target"] is False
        for candidate in candidates
    )
    assert argument_edges == []
