from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.config import get_settings
from prometheus_observatory.importers import ImportService
from prometheus_observatory.linguistic_analysis import LinguisticAnalysisService
from prometheus_observatory.model_gateway import (
    EvidenceBundle,
    LinguisticResult,
    LocalLinguisticAnalysisAdapter,
    ModelPolicy,
)
from prometheus_observatory.models import AnalysisRun, Annotation, Corpus, Message, MessageRevision
from prometheus_observatory.object_store import ContentAddressedStore


def import_linguistic_fixture(db_session: Session, tmp_path: Path) -> Corpus:
    get_settings().object_store = tmp_path / "analysis-objects"
    payload = {
        "id": "linguistic-chat",
        "name": "Лингвистический тест",
        "messages": [
            {
                "id": 1,
                "type": "message",
                "date": "2026-01-01T10:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Анна не проверила новый отчёт.",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-01-01T10:01:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "Она должна отправить его Борису.",
            },
        ],
    }
    source_path = tmp_path / "linguistic.json"
    source_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name="Лингвистика", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with source_path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, source_path.name, "application/json", "telegram"
    )
    return corpus


def test_morphology_entities_and_coreference_are_evidence_linked_and_provisional(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = import_linguistic_fixture(db_session, tmp_path)
    service = LinguisticAnalysisService(db_session)

    run = service.create(corpus.id, include_local_parser=False)
    repeated = service.create(corpus.id, include_local_parser=False)
    annotations = list(db_session.scalars(select(Annotation).where(Annotation.run_id == run.id)))
    linguistic = [item for item in annotations if item.kind == "linguistic_features"]
    mentions = [item for item in annotations if item.kind == "entity_mention"]
    coreference = [item for item in annotations if item.kind == "coreference_candidates"]

    assert run.status == "completed"
    assert repeated.id == run.id
    assert len(linguistic) == 2
    first = linguistic[0]
    hydrated = service.message_analysis(corpus.id, first.object_id, run_id=run.id)
    first_value = next(
        item["value"] for item in hydrated["annotations"] if item["id"] == first.id
    )
    assert first.status == "provisional"
    assert first.raw_confidence is None
    assert first.value["storage"] == "immutable_payload_chunk"
    assert first.payload_chunk_id is not None
    assert first.payload_row_index is not None
    assert first_value["capability_status"]["dependencies"] == (
        "unavailable_without_local_parser"
    )
    assert any(token["lemma"] == "не" for token in first_value["tokens"])
    assert first_value["negation_scopes"]
    for token in first_value["tokens"]:
        start, end = token["start_codepoint"], token["end_codepoint"]
        revision = db_session.get(MessageRevision, first.evidence[0]["revision_id"])
        assert revision is not None
        assert revision.text[start:end] == token["text"]
    assert {item.value["text"] for item in mentions} >= {"Анна", "Она", "Борису"}
    pronoun = next(
        item
        for item in coreference
        if item.value["mention_id"]
        in {mention.value["mention_id"] for mention in mentions if mention.value["text"] == "Она"}
    )
    assert pronoun.value["accepted_target"] is None
    assert pronoun.calibrated_confidence is None
    assert any(
        alternative["value"].get("target_message_id") for alternative in pronoun.alternatives
    )
    task = next(
        item for item in service.run_payload(run.id)["tasks"] if item["task_key"] == "local_parser"
    )
    assert task["status"] == "disabled"


def test_language_routing_preserves_mixed_spans_and_morphology_ambiguity(
    db_session: Session, tmp_path: Path
) -> None:
    get_settings().object_store = tmp_path / "analysis-objects"
    text = "Привет hello privet OpenAI blorf fooБар `x = y + 1` замок."
    payload = {
        "id": "mixed-language-chat",
        "name": "Смешанный язык",
        "messages": [
            {
                "id": 1,
                "type": "message",
                "date": "2026-01-01T10:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": text,
            }
        ],
    }
    source_path = tmp_path / "mixed-language.json"
    source_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name="Смешанный язык", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with source_path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, source_path.name, "application/json", "telegram"
    )

    service = LinguisticAnalysisService(db_session)
    run = service.create(corpus.id, include_local_parser=False)
    message = db_session.scalar(select(Message).where(Message.external_id == "1"))
    assert message is not None
    hydrated = service.message_analysis(corpus.id, message.id, run_id=run.id)
    routing = next(
        item["value"] for item in hydrated["annotations"] if item["kind"] == "language_routing"
    )
    features = next(
        item["value"]
        for item in hydrated["annotations"]
        if item["kind"] == "linguistic_features"
    )

    assert routing["schema"] == "hetaira.language-routing.v2"
    assert routing["policy_version"] == "language-routing-heuristic@0.2.0"
    assert routing["message_route"] == "MIXED"
    assert routing["language_id_status"] == "heuristic_only_not_validated"
    assert routing["score_semantics"] == "rule_evidence_not_probability"
    assert routing["route_counts"]["CODE"] == 1
    for span in routing["spans"]:
        start, end = span["start_codepoint"], span["end_codepoint"]
        assert text[start:end] == span["text"]
        assert span["routing_uncertainty"]["validated_language_id"] is False

    tokens = {token["text"]: token for token in features["tokens"]}
    assert tokens["Привет"]["language_route"]["route"] == "RUSSIAN"
    assert tokens["Привет"]["morphology"]["status"] == "available"
    assert tokens["hello"]["language_route"]["route"] == "ENGLISH"
    assert tokens["hello"]["morphology"]["status"] == "unavailable"
    assert tokens["privet"]["language_route"]["route"] == "TRANSLITERATED_RUSSIAN"
    assert tokens["OpenAI"]["language_route"]["route"] == "NAME_OR_PRODUCT"
    assert tokens["blorf"]["language_route"]["route"] == "UNCERTAIN"
    assert tokens["blorf"]["language_route"]["routing_uncertainty"] == {
        "status": "UNRESOLVED",
        "reason": "heuristic_rules_do_not_support_a_language_assignment",
        "validated_language_id": False,
    }
    assert tokens["blorf"]["morphology"]["status"] == "unavailable"
    assert tokens["fooБар"]["language_route"]["route"] == "MIXED"
    assert tokens["fooБар"]["language_route"]["routing_uncertainty"]["status"] == "UNRESOLVED"
    assert tokens["x"]["language_route"]["route"] == "CODE"
    assert tokens["y"]["language_route"]["route"] == "CODE"

    ambiguous = tokens["замок"]
    morphology = ambiguous["morphology"]
    assert morphology["policy_version"] == "pymorphy3-alternatives@0.1.0"
    assert morphology["selection_rule"] == "highest_pymorphy_score_first_returned_analysis"
    assert morphology["score_semantics"] == "pymorphy_rank_score_not_calibrated_probability"
    assert morphology["selected_index"] == 0
    assert len(morphology["alternatives"]) >= 2
    assert morphology["alternatives"][0]["lemma"] == ambiguous["lemma"]
    assert all(isinstance(item["score"], float) for item in morphology["alternatives"])
    assert ambiguous["pos_mapping"] == "OpenCorpora→UD-style POS conversion baseline"


def test_coreference_history_excludes_equal_timestamp_messages_across_batches(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = {
        "id": "linguistic-ties",
        "name": "Лингвистические ничьи",
        "messages": [
            {
                "id": 1,
                "type": "message",
                "date": "2026-01-01T09:59:00+00:00",
                "from": "Мария",
                "from_id": "maria",
                "text": "Мария проверила отчёт.",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-01-01T10:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Анна открыла документ.",
            },
            {
                "id": 3,
                "type": "message",
                "date": "2026-01-01T10:00:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "Она его отправила.",
            },
        ],
    }
    source_path = tmp_path / "linguistic-ties.json"
    source_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name="Лингвистические ничьи", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with source_path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, source_path.name, "application/json", "telegram"
    )
    service = LinguisticAnalysisService(db_session)
    monkeypatch.setattr(service.settings, "linguistic_analysis_batch_size", 2)
    monkeypatch.setattr(service.settings, "object_store", tmp_path / "analysis-objects")

    run = service.create(corpus.id, include_local_parser=False, execute=False)
    original_is_cancelled = service._is_cancelled

    def stop_after_first_batch(run_id: str) -> bool:
        task = service._tasks(run_id)["morphosyntax"]
        return int(task.checkpoint["scan"]["processed"]) >= 2

    monkeypatch.setattr(service, "_is_cancelled", stop_after_first_batch)
    partial = service.execute(run.id)
    checkpoint = service._tasks(run.id)["morphosyntax"].checkpoint

    assert partial.status == "running"
    assert checkpoint["scan"]["processed"] == 2
    assert checkpoint["scan"]["snapshot_id"] == run.snapshot_id
    assert checkpoint["scan"]["manifest_hash"]
    cursor = checkpoint["scan"]["cursor"]
    pending = checkpoint["pending_mention_history"][-1]
    assert cursor["conversation_id"] == pending["conversation_id"]
    assert cursor["message_id"] == pending["message_id"]
    assert datetime.fromisoformat(cursor["resolved_timestamp"]).replace(tzinfo=None) == (
        datetime.fromisoformat(pending["sent_at"]).replace(tzinfo=None)
    )

    monkeypatch.setattr(service, "_is_cancelled", original_is_cancelled)
    run = service.resume(run.id)
    messages = {message.external_id: message for message in db_session.scalars(select(Message))}
    mentions = list(
        db_session.scalars(
            select(Annotation).where(
                Annotation.run_id == run.id,
                Annotation.kind == "entity_mention",
            )
        )
    )
    coreference = list(
        db_session.scalars(
            select(Annotation).where(
                Annotation.run_id == run.id,
                Annotation.kind == "coreference_candidates",
            )
        )
    )
    pronoun_ids = {
        mention.value["mention_id"] for mention in mentions if mention.value["text"] == "Она"
    }
    pronoun = next(item for item in coreference if item.value["mention_id"] in pronoun_ids)
    target_message_ids = {
        alternative["value"].get("target_message_id") for alternative in pronoun.alternatives
    }

    assert messages["1"].id in target_message_ids
    assert messages["2"].id not in target_message_ids
    linguistic = list(
        db_session.scalars(
            select(Annotation).where(
                Annotation.run_id == run.id,
                Annotation.kind == "linguistic_features",
            )
        )
    )
    assert len(linguistic) == 3
    assert {annotation.object_id for annotation in linguistic} == {
        message.id for message in messages.values()
    }


def test_linguistic_run_can_cancel_and_resume_from_its_checkpoint(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = import_linguistic_fixture(db_session, tmp_path)
    service = LinguisticAnalysisService(db_session)
    run = service.create(corpus.id, include_local_parser=False, execute=False)

    assert service.cancel(run.id).status == "cancelled"
    assert service.resume(run.id).status == "completed"
    assert service.create(corpus.id, include_local_parser=False).id == run.id


def test_default_linguistic_artifact_never_publishes_incomplete_run(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = import_linguistic_fixture(db_session, tmp_path)
    service = LinguisticAnalysisService(db_session)
    completed = service.create(corpus.id, include_local_parser=False)
    message = db_session.scalar(select(Message).order_by(Message.external_id))
    assert message is not None

    incomplete = AnalysisRun(
        snapshot_id=completed.snapshot_id,
        run_type="linguistic-analysis",
        status="cancelled",
        progress=0.5,
        configuration={"fingerprint": "incomplete"},
    )
    db_session.add(incomplete)
    db_session.commit()

    published = service.message_analysis(corpus.id, message.id)
    assert published["run"]["id"] == completed.id
    with pytest.raises(LookupError, match="linguistic analysis run not found"):
        service.message_analysis(corpus.id, message.id, run_id=incomplete.id)


def test_pinned_local_parser_output_is_validated_and_persisted(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus = import_linguistic_fixture(db_session, tmp_path)
    service = LinguisticAnalysisService(db_session)
    monkeypatch.setattr(service.settings, "local_linguistic_base_url", "http://127.0.0.1:8081/v1")
    monkeypatch.setattr(service.settings, "local_linguistic_revision", "parser-revision-1")

    def analyze(
        adapter: LocalLinguisticAnalysisAdapter,
        bundle: EvidenceBundle,
        _policy: ModelPolicy,
    ) -> LinguisticResult:
        analyses = []
        for item in bundle.items:
            analyses.append(
                {
                    "evidence_id": item.evidence_id,
                    "tokens": [
                        {
                            "id": 1,
                            "text": item.text,
                            "start_codepoint": 0,
                            "end_codepoint": len(item.text),
                        }
                    ],
                    "dependencies": [{"dependent_id": 1, "head_id": 0, "relation": "root"}],
                    "entities": [],
                    "semantic_roles": [],
                    "coreference": [],
                }
            )
        return LinguisticResult(
            analyses=analyses,
            provider=adapter.provider,
            model=adapter.model,
            latency_ms=1,
            request_hash=bundle.request_hash(),
        )

    monkeypatch.setattr(LocalLinguisticAnalysisAdapter, "analyze", analyze)

    run = service.create(corpus.id, include_local_parser=True)
    parser_annotations = list(
        db_session.scalars(
            select(Annotation).where(
                Annotation.run_id == run.id,
                Annotation.kind == "linguistic_parser_output",
            )
        )
    )
    task = next(
        item for item in service.run_payload(run.id)["tasks"] if item["task_key"] == "local_parser"
    )

    assert run.status == "completed"
    assert task["status"] == "completed"
    assert len(parser_annotations) == 2
    for item in parser_annotations:
        hydrated = service.message_analysis(corpus.id, item.object_id, run_id=run.id)
        value = next(
            candidate["value"]
            for candidate in hydrated["annotations"]
            if candidate["id"] == item.id
        )
        assert value["capability_status"]["semantic_roles"] == "available"
        assert item.value["storage"] == "immutable_payload_chunk"
        assert item.payload_chunk_id is not None


def test_invalid_local_parser_offsets_fail_only_the_optional_stage(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus = import_linguistic_fixture(db_session, tmp_path)
    service = LinguisticAnalysisService(db_session)
    monkeypatch.setattr(service.settings, "local_linguistic_base_url", "http://127.0.0.1:8081/v1")
    monkeypatch.setattr(service.settings, "local_linguistic_revision", "parser-revision-1")

    def analyze(
        adapter: LocalLinguisticAnalysisAdapter,
        bundle: EvidenceBundle,
        _policy: ModelPolicy,
    ) -> LinguisticResult:
        return LinguisticResult(
            analyses=[
                {
                    "evidence_id": item.evidence_id,
                    "tokens": [
                        {"id": 1, "text": "wrong", "start_codepoint": 0, "end_codepoint": 5}
                    ],
                    "dependencies": [],
                    "entities": [],
                    "semantic_roles": [],
                }
                for item in bundle.items
            ],
            provider=adapter.provider,
            model=adapter.model,
            latency_ms=1,
            request_hash=bundle.request_hash(),
        )

    monkeypatch.setattr(LocalLinguisticAnalysisAdapter, "analyze", analyze)

    run = service.create(corpus.id, include_local_parser=True)
    task = next(
        item for item in service.run_payload(run.id)["tasks"] if item["task_key"] == "local_parser"
    )

    assert run.status == "completed"
    assert task["status"] == "failed"
    assert "offsets" in task["error"]
    assert db_session.scalar(
        select(Annotation).where(
            Annotation.run_id == run.id,
            Annotation.kind == "linguistic_features",
        )
    )


def test_corpus_linguistics_summary_aggregates_words_and_enforces_corpus_isolation(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = import_linguistic_fixture(db_session, tmp_path)
    other_corpus = Corpus(name="Чужой корпус", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(other_corpus)
    db_session.commit()

    service = LinguisticAnalysisService(db_session)
    run = service.create(corpus.id, include_local_parser=False)
    summary = service.corpus_summary(corpus.id, run_id=run.id)

    assert summary["corpus_id"] == corpus.id
    assert summary["run_id"] == run.id
    assert summary["totals"]["messages_analyzed"] == 2
    assert summary["totals"]["total_words"] == (
        summary["totals"]["dict_count"]
        + summary["totals"]["guessed_count"]
        + summary["totals"]["unparsed_count"]
    )
    assert summary["totals"]["total_words"] > 0
    assert len(summary["messages"]) == 2
    assert all(msg["external_id"] in {"1", "2"} for msg in summary["messages"])

    with pytest.raises(LookupError):
        service.corpus_summary(other_corpus.id)

