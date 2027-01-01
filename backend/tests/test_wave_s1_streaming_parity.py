from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from prometheus_observatory.analyzer import STREAM_BATCH, DeterministicAnalyzer
from prometheus_observatory.config import get_settings
from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import (
    AnalysisRun,
    Annotation,
    Conversation,
    Corpus,
    EpistemicObservation,
    Message,
    MessageRevision,
    OutcomeObject,
    PropositionMention,
    SemanticIdentityCandidate,
    SnapshotMessageRevision,
    Span,
    StanceObservation,
    Utterance,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.outcomes import OutcomeService
from prometheus_observatory.reasoning_graph import ReasoningGraphService
from prometheus_observatory.semantic_identity import SemanticIdentityService

SRC_ROOT = Path(__file__).resolve().parents[1] / "src"


def _messages(prefix: str, count: int = 10) -> list[dict[str, object]]:
    texts = [
        ("Анна", "anna", f"{prefix}: давайте проверим данные перед решением.", None),
        ("Борис", "boris", f"{prefix}: согласен, это надёжнее.", 1),
        ("Анна", "anna", f"{prefix}: когда мы выпускаем релиз?", None),
        ("Борис", "boris", f"{prefix}: я посмотрю календарь.", 3),
        ("Анна", "anna", f"{prefix}: нужно три проверки сегодня.", None),
        ("Борис", "boris", f"{prefix}: не согласен, пятница слишком поздно.", 5),
        ("Анна", "anna", f"{prefix}: я проверю сборку. Потому что так надёжнее.", None),
        ("Борис", "boris", f"{prefix}: ок.", 7),
        ("Анна", "anna", f"{prefix}: возможно отчёт готов.", None),
        ("Deleted Account", None, f"{prefix}: историческое сообщение без автора.", None),
    ]
    rows: list[dict[str, object]] = []
    for index in range(count):
        name, from_id, text, reply = texts[index % len(texts)]
        message_id = index + 1
        row: dict[str, object] = {
            "id": message_id,
            "type": "message",
            "date": f"2026-01-01T09:{message_id:02d}:00+00:00",
            "from": name,
            "text": text if count <= len(texts) else f"{text} #{message_id}",
        }
        if from_id:
            row["from_id"] = from_id
        if reply is not None and reply <= count:
            row["reply_to_message_id"] = reply
        rows.append(row)
    return rows


def _import_corpus(
    session: Session,
    tmp_path: Path,
    messages: list[dict[str, object]],
    *,
    name: str,
) -> Corpus:
    get_settings().object_store = tmp_path / "analysis-objects"
    payload = {"id": name, "name": name, "messages": messages}
    path = tmp_path / f"{name}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name=name, language="ru", privacy_policy="LOCAL_ONLY")
    session.add(corpus)
    session.commit()
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(session).import_object(
        corpus, stored, path.name, "application/json", "telegram"
    )
    return corpus


def _run_engines(session: Session, corpus_id: str) -> dict[str, AnalysisRun]:
    foundation = DeterministicAnalyzer(session).analyze(corpus_id)
    graph = ReasoningGraphService(session).create(corpus_id, include_nli=False)
    identity = SemanticIdentityService(session).create(corpus_id)
    outcomes = OutcomeService(session).create(
        corpus_id,
        foundation_run_id=foundation.id,
        semantic_identity_run_id=identity.id,
    )
    return {
        "foundation": foundation,
        "graph": graph,
        "identity": identity,
        "outcomes": outcomes,
    }


def _canon(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=str, ensure_ascii=False)


def scientific_payload(
    session: Session, corpus_id: str, runs: dict[str, AnalysisRun]
) -> dict[str, Any]:
    foundation = runs["foundation"]
    snapshot_id = foundation.snapshot_id
    annotations = list(
        session.scalars(select(Annotation).where(Annotation.run_id == foundation.id))
    )
    utterances = list(
        session.scalars(
            select(Utterance)
            .join(MessageRevision, MessageRevision.id == Utterance.revision_id)
            .join(
                SnapshotMessageRevision,
                SnapshotMessageRevision.revision_id == MessageRevision.id,
            )
            .where(
                SnapshotMessageRevision.snapshot_id == snapshot_id,
                SnapshotMessageRevision.message_id == MessageRevision.message_id,
            )
        )
    )
    spans = list(
        session.scalars(
            select(Span)
            .join(MessageRevision, MessageRevision.id == Span.revision_id)
            .join(
                SnapshotMessageRevision,
                SnapshotMessageRevision.revision_id == MessageRevision.id,
            )
            .where(
                SnapshotMessageRevision.snapshot_id == snapshot_id,
                SnapshotMessageRevision.message_id == MessageRevision.message_id,
            )
        )
    )
    propositions = list(
        session.scalars(
            select(PropositionMention)
            .join(Annotation, Annotation.id == PropositionMention.annotation_id)
            .where(Annotation.run_id == foundation.id)
        )
    )
    epistemic = list(
        session.scalars(
            select(EpistemicObservation)
            .join(Annotation, Annotation.id == EpistemicObservation.annotation_id)
            .where(Annotation.run_id == foundation.id)
        )
    )
    stance = list(
        session.scalars(
            select(StanceObservation)
            .join(Annotation, Annotation.id == StanceObservation.annotation_id)
            .where(Annotation.run_id == foundation.id)
        )
    )
    graph = ReasoningGraphService(session).graph(corpus_id, run_id=runs["graph"].id)
    identity = SemanticIdentityService(session).payload(
        corpus_id, run_id=runs["identity"].id
    )
    outcomes = OutcomeService(session).payload(corpus_id, run_id=runs["outcomes"].id)
    prop_text = {item.id: item.normalized_text for item in propositions}
    return {
        "utterances": sorted(
            (item.start_codepoint, item.end_codepoint, item.exact_text, item.exact_text_hash)
            for item in utterances
        ),
        "spans": sorted(
            (item.start_codepoint, item.end_codepoint, item.exact_text, item.exact_text_hash)
            for item in spans
        ),
        "annotations": sorted(
            (
                item.kind,
                item.object_type,
                item.value.get("label") or item.value.get("position") or item.value.get("text"),
                item.status,
                item.raw_confidence,
            )
            for item in annotations
        ),
        "propositions": sorted(
            (item.normalized_text, item.proposition_type) for item in propositions
        ),
        "epistemic": sorted(
            (item.polarity, item.commitment, item.certainty, item.evidential_basis)
            for item in epistemic
        ),
        "stance": sorted(
            (item.position, item.strength, item.resolution_status, item.target_type)
            for item in stance
        ),
        "graph_components": sorted(
            (
                item["component_type"],
                prop_text.get(item["proposition_id"], item["proposition_id"]),
            )
            for item in graph["argument_components"]
        ),
        "graph_relations": sorted(
            (
                item["relation_type"],
                item["method"],
                item["status"],
                prop_text.get(item["source_proposition_id"]),
                prop_text.get(item["target_proposition_id"]),
            )
            for item in graph["relations"]
        ),
        "identity_mentions": sorted(
            (
                item["text"],
                item["start_codepoint"],
                item["end_codepoint"],
                (item.get("exact_identity") or {}).get("identity_key"),
            )
            for item in identity["proposition_mentions"]
        ),
        "identity_candidates": _candidate_similarity_profile(
            identity["candidate_pairs"], "PROPOSITION_MENTION"
        ),
        "concept_candidate_profile": _candidate_similarity_profile(
            identity["candidate_pairs"], "CONCEPT_MENTION"
        ),
        "concept_candidate_count": sum(
            1
            for item in identity["candidate_pairs"]
            if item.get("source_scope") == "CONCEPT_MENTION"
        ),
        "outcome_objects": sorted(
            (
                item["object_type"],
                item["source"]["exact_text"],
                item["source"]["exact_text_hash"],
                item["endpoint"].get("text"),
                item["endpoint"].get("kind"),
                item["endpoint"].get("status"),
                str(item.get("candidate_status")),
            )
            for item in outcomes["objects"]
        ),
    }


def _candidate_similarity_profile(
    pairs: list[dict[str, Any]], scope: str
) -> list[tuple[str, tuple[float, ...]]]:
    grouped: dict[str, list[float]] = {}
    for item in pairs:
        if item.get("source_scope") != scope:
            continue
        source_text = str(item.get("source_text") or "")
        grouped.setdefault(source_text, []).append(float(item["raw_similarity"]))
    return sorted(
        (source_text, tuple(sorted(scores, reverse=True)))
        for source_text, scores in grouped.items()
    )


def _digest(payload: dict[str, Any]) -> str:
    return hashlib.sha256(_canon(payload).encode()).hexdigest()


def test_wave_s1_engines_are_scientifically_stable_across_independent_imports(
    db_session: Session, tmp_path: Path
) -> None:
    first = _import_corpus(db_session, tmp_path, _messages("alpha"), name="s1-alpha")
    first_runs = _run_engines(db_session, first.id)
    first_payload = scientific_payload(db_session, first.id, first_runs)

    second_dir = tmp_path / "second"
    second_dir.mkdir()
    second = _import_corpus(db_session, second_dir, _messages("alpha"), name="s1-alpha-copy")
    second_runs = _run_engines(db_session, second.id)
    second_payload = scientific_payload(db_session, second.id, second_runs)

    assert first_payload["propositions"]
    assert first_payload["graph_components"]
    assert first_payload["identity_mentions"]
    assert first_payload["outcome_objects"]
    assert first_payload == second_payload


def test_wave_s1_foundation_reuses_class_b_utterances_and_spans(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = _import_corpus(db_session, tmp_path, _messages("reuse"), name="s1-reuse")
    first = DeterministicAnalyzer(db_session).analyze(corpus.id)
    utterance_ids = set(db_session.scalars(select(Utterance.id)))
    span_ids = set(db_session.scalars(select(Span.id)))
    second = DeterministicAnalyzer(db_session).analyze(corpus.id, force=True)
    assert second.id != first.id
    assert set(db_session.scalars(select(Utterance.id))) == utterance_ids
    assert set(db_session.scalars(select(Span.id))) == span_ids
    assert db_session.scalar(select(func.count()).select_from(Utterance)) == len(utterance_ids)
    assert db_session.scalar(select(func.count()).select_from(Span)) == len(span_ids)


def test_wave_s1_composite_corpus_snapshot_isolation(
    db_session: Session, tmp_path: Path
) -> None:
    left = _import_corpus(db_session, tmp_path, _messages("left-only"), name="s1-left")
    right_dir = tmp_path / "right"
    right_dir.mkdir()
    right = _import_corpus(db_session, right_dir, _messages("right-only"), name="s1-right")
    left_runs = _run_engines(db_session, left.id)
    right_runs = _run_engines(db_session, right.id)

    left_snapshot = left_runs["foundation"].snapshot_id
    right_snapshot = right_runs["foundation"].snapshot_id
    assert left_snapshot != right_snapshot

    left_annotations = list(
        db_session.scalars(
            select(Annotation).where(Annotation.run_id == left_runs["foundation"].id)
        )
    )
    assert left_annotations
    assert all(item.snapshot_id == left_snapshot for item in left_annotations)
    assert all(item.snapshot_id != right_snapshot for item in left_annotations)

    left_identity = SemanticIdentityService(db_session).payload(
        left.id, run_id=left_runs["identity"].id
    )
    right_identity = SemanticIdentityService(db_session).payload(
        right.id, run_id=right_runs["identity"].id
    )
    left_message_ids = set(
        db_session.scalars(
            select(Message.id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(Conversation.corpus_id == left.id)
        )
    )
    right_message_ids = set(
        db_session.scalars(
            select(Message.id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(Conversation.corpus_id == right.id)
        )
    )
    left_payload_messages = {
        item["message_id"] for item in left_identity["proposition_mentions"]
    }
    right_payload_messages = {
        item["message_id"] for item in right_identity["proposition_mentions"]
    }
    assert left_payload_messages
    assert right_payload_messages
    assert left_payload_messages <= left_message_ids
    assert right_payload_messages <= right_message_ids
    assert left_payload_messages.isdisjoint(right_message_ids)
    assert right_payload_messages.isdisjoint(left_message_ids)
    left_texts = {item["text"] for item in left_identity["proposition_mentions"]}
    right_texts = {item["text"] for item in right_identity["proposition_mentions"]}
    assert any("left-only" in text for text in left_texts)
    assert any("right-only" in text for text in right_texts)
    assert not any("right-only" in text for text in left_texts)
    assert not any("left-only" in text for text in right_texts)

    left_outcomes = list(
        db_session.scalars(
            select(OutcomeObject).where(
                OutcomeObject.discovery_run_id == left_runs["outcomes"].id
            )
        )
    )
    assert left_outcomes
    assert all(
        item.corpus_id == left.id and item.snapshot_id == left_snapshot
        for item in left_outcomes
    )

    left_candidates = list(
        db_session.scalars(
            select(SemanticIdentityCandidate).where(
                SemanticIdentityCandidate.run_id == left_runs["identity"].id
            )
        )
    )
    right_candidate_ids = {
        item.id
        for item in db_session.scalars(
            select(SemanticIdentityCandidate).where(
                SemanticIdentityCandidate.run_id == right_runs["identity"].id
            )
        )
    }
    assert {item.id for item in left_candidates}.isdisjoint(right_candidate_ids)

    with pytest.raises((LookupError, ValueError)):
        SemanticIdentityService(db_session).payload(
            left.id, run_id=right_runs["identity"].id
        )


def test_wave_s1_unresolved_sender_stays_out_of_person_level_foundation(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = _import_corpus(db_session, tmp_path, _messages("sender"), name="s1-sender")
    run = DeterministicAnalyzer(db_session).analyze(corpus.id)
    unresolved = db_session.scalar(select(Message).where(Message.sender_id.is_(None)))
    assert unresolved is not None
    epistemic_holders = {
        item.holder_id for item in db_session.scalars(select(EpistemicObservation))
    }
    assert None not in epistemic_holders
    stance_holders = {item.holder_id for item in db_session.scalars(select(StanceObservation))}
    assert None not in stance_holders
    annotations = list(
        db_session.scalars(select(Annotation).where(Annotation.run_id == run.id))
    )
    assert annotations


def test_wave_s1_foundation_query_count_scales_with_pages_not_messages(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("prometheus_observatory.analyzer.STREAM_BATCH", 5)
    corpus = _import_corpus(
        db_session, tmp_path, _messages("batch", count=20), name="s1-batch"
    )
    statements: list[str] = []
    engine = db_session.get_bind()

    def _capture(
        _conn: object,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: object,
        _executemany: bool,
    ) -> None:
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", _capture)
    try:
        DeterministicAnalyzer(db_session).analyze(corpus.id)
    finally:
        event.remove(engine, "before_cursor_execute", _capture)

    lowered = [item.lower() for item in statements]
    assert not any("raw_metadata" in item for item in lowered)
    utterance_selects = [
        item
        for item in lowered
        if item.lstrip().startswith("select") and "from utterances" in item
    ]
    span_selects = [
        item
        for item in lowered
        if item.lstrip().startswith("select") and "from spans" in item
    ]
    message_count = db_session.scalar(select(func.count()).select_from(Message)) or 0
    assert message_count == 20
    page_budget = (message_count + 4) // 5 + 2
    assert len(utterance_selects) <= page_budget
    assert len(span_selects) <= page_budget
    assert len(utterance_selects) < message_count
    assert len(span_selects) < message_count
    assert STREAM_BATCH == 250


def test_wave_s1_scientific_digest_is_invariant_across_pythonhashseed(
    tmp_path: Path,
) -> None:
    script = tmp_path / "s1_hashseed.py"
    script.write_text(
        "\n".join(
            [
                "import hashlib, json, tempfile",
                "from pathlib import Path",
                "from sqlalchemy.orm import sessionmaker",
                "from prometheus_observatory.config import get_settings",
                "from prometheus_observatory.database import Base, create_configured_engine",
                "from prometheus_observatory.importers import ImportService",
                "from prometheus_observatory.models import Corpus",
                "from prometheus_observatory.object_store import ContentAddressedStore",
                "from prometheus_observatory.analyzer import DeterministicAnalyzer",
                "from prometheus_observatory.reasoning_graph import ReasoningGraphService",
                "from prometheus_observatory.semantic_identity import SemanticIdentityService",
                "from prometheus_observatory.outcomes import OutcomeService",
                "from tests.test_wave_s1_streaming_parity import (",
                "    _digest,",
                "    _messages,",
                "    scientific_payload,",
                ")",
                "tmp = Path(tempfile.mkdtemp())",
                "get_settings().object_store = tmp / 'analysis-objects'",
                "engine = create_configured_engine(f'sqlite:///{tmp / \"hash.db\"}')",
                "Base.metadata.create_all(engine)",
                "session = sessionmaker(bind=engine, expire_on_commit=False)()",
                "messages = _messages('hash')",
                "payload = {'id': 's1-hash', 'name': 's1-hash', 'messages': messages}",
                "path = tmp / 's1-hash.json'",
                "path.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')",
                "corpus = Corpus(name='s1-hash', language='ru', privacy_policy='LOCAL_ONLY')",
                "session.add(corpus)",
                "session.commit()",
                "with path.open('rb') as source:",
                "    stored = ContentAddressedStore(tmp / 'objects').put_stream(source)",
                "ImportService(session).import_object(",
                "    corpus, stored, path.name, 'application/json', 'telegram'",
                ")",
                "foundation = DeterministicAnalyzer(session).analyze(corpus.id)",
                "graph = ReasoningGraphService(session).create(corpus.id, include_nli=False)",
                "identity = SemanticIdentityService(session).create(corpus.id)",
                "outcomes = OutcomeService(session).create(",
                "    corpus.id,",
                "    foundation_run_id=foundation.id,",
                "    semantic_identity_run_id=identity.id,",
                ")",
                "runs = {",
                "    'foundation': foundation,",
                "    'graph': graph,",
                "    'identity': identity,",
                "    'outcomes': outcomes,",
                "}",
                "print(_digest(scientific_payload(session, corpus.id, runs)))",
            ]
        ),
        encoding="utf-8",
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(
        [str(SRC_ROOT), str(Path(__file__).resolve().parent.parent)]
    )
    env["PROMETHEUS_SEED_DEMO"] = "false"
    env["PYTHONHASHSEED"] = "1"
    first = subprocess.check_output([sys.executable, str(script)], env=env, text=True).strip()
    env["PYTHONHASHSEED"] = "2"
    second = subprocess.check_output([sys.executable, str(script)], env=env, text=True).strip()
    assert first == second
    assert len(first) == 64
