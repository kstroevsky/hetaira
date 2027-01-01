from __future__ import annotations

import itertools
import json
import math
import random
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from prometheus_observatory.config import get_settings
from prometheus_observatory.experimental_dynamics import (
    ExperimentalDynamicsService,
    fit_minibatch_kmeans_states,
    load_experimental_snapshot_rows,
)
from prometheus_observatory.experimental_dynamics import (
    fit_sparse_tfidf_two_pass as experimental_tfidf,
)
from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import Corpus, CorpusSnapshot
from prometheus_observatory.network_sequence import (
    NetworkSequenceService,
    count_delta_temporal_motifs,
    hawkes_exponential_loglik_and_intensity,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.semantic_state import (
    MAX_EXACT_SEMANTIC_PAIRS,
    SemanticScanMessage,
    SemanticScanRevision,
    SemanticStateService,
    fit_online_nmf_topics,
    fit_sparse_tfidf_two_pass,
    load_semantic_snapshot_rows,
)


def _import_payload(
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
        stored = ContentAddressedStore(tmp_path / f"objects-{name}").put_stream(source)
    ImportService(session).import_object(
        corpus,
        stored,
        path.name,
        "application/json",
        "telegram",
    )
    return corpus


def _semantic_messages() -> list[dict[str, object]]:
    messages: list[dict[str, object]] = []
    for month in range(1, 9):
        topic = "сервер релиз ошибка команда" if month <= 4 else "модель данные обучение команда"
        for index in range(3):
            messages.append(
                {
                    "id": len(messages) + 1,
                    "type": "message",
                    "date": f"2025-{month:02d}-{index + 1:02d}T10:00:00+00:00",
                    "from": "Анна" if index % 2 == 0 else "Борис",
                    "from_id": "anna" if index % 2 == 0 else "boris",
                    "text": f"{topic} пример {index}.",
                }
            )
    return messages


def _network_messages() -> list[dict[str, object]]:
    names = [("Анна", "anna"), ("Борис", "boris"), ("Вера", "vera"), ("Глеб", "gleb")]
    messages: list[dict[str, object]] = []
    for index in range(36):
        name, sender_id = names[index % len(names)]
        item: dict[str, object] = {
            "id": index + 1,
            "type": "message",
            "date": f"2025-01-{index // 12 + 1:02d}T{index % 12:02d}:00:00+00:00",
            "from": name,
            "from_id": sender_id,
            "text": (
                "проверяем данные перед решением"
                if index % 2 == 0
                else "согласен это надёжнее"
            ),
        }
        if index:
            item["reply_to_message_id"] = index
        messages.append(item)
    return messages


def _experimental_messages(*, skip_week: int | None = None) -> list[dict[str, object]]:
    participants = [("Анна", "anna"), ("Борис", "boris"), ("Вера", "vera")]
    messages: list[dict[str, object]] = []
    started = datetime(2025, 1, 6, 10, tzinfo=UTC)
    for week in range(24):
        if skip_week is not None and week == skip_week:
            continue
        for offset, (name, sender_id) in enumerate(participants):
            if skip_week is None and sender_id == "vera" and week == 3:
                continue
            topic = "сервер релиз ошибка" if (week + offset) % 2 else "модель данные обучение"
            messages.append(
                {
                    "id": len(messages) + 1,
                    "type": "message",
                    "date": (started + timedelta(weeks=week, minutes=offset)).isoformat(),
                    "from": name,
                    "from_id": sender_id,
                    "text": f"{topic}.",
                }
            )
    return messages


def _assert_no_raw_metadata(statements: list[str]) -> None:
    lowered = [item.lower() for item in statements]
    assert statements
    assert not any("raw_metadata" in item for item in lowered)


def _assert_no_orm_message_revision_hydration(statements: list[str]) -> None:
    hydrated = [
        item
        for item in statements
        if "messages.raw_metadata" in item.lower() and "message_revisions.text" in item.lower()
    ]
    assert hydrated == []


def _brute_motif_counts(edges: list[tuple[str, str, str]]) -> dict[str, int]:
    by_conversation: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for conversation_id, left, right in edges:
        if left != right:
            by_conversation[conversation_id].add((left, right))
    reciprocal = 0
    transitive = 0
    for edge_set in by_conversation.values():
        reciprocal += sum((right, left) in edge_set for left, right in edge_set) // 2
        vertices = {node for edge in edge_set for node in edge}
        transitive += sum(
            (left, right) in edge_set
            and (right, third) in edge_set
            and (left, third) in edge_set
            for left, right, third in itertools.permutations(vertices, 3)
        )
    return {"reciprocal_dyads": reciprocal, "transitive_triads": transitive}


def _naive_hawkes(
    timestamps: list[float],
    mu: float,
    alpha: float,
    beta: float,
) -> tuple[float, list[float]]:
    intensity = []
    for index, time in enumerate(timestamps):
        intensity.append(
            mu + alpha * sum(math.exp(-beta * (time - previous)) for previous in timestamps[:index])
        )
    horizon = timestamps[-1]
    compensator = mu * horizon + (alpha / beta) * sum(
        1.0 - math.exp(-beta * (horizon - time)) for time in timestamps
    )
    log_likelihood = sum(math.log(value) for value in intensity) - compensator
    return log_likelihood, intensity


def test_semantic_state_scalar_scan_and_sparse_tfidf_parity(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = _import_payload(db_session, tmp_path, _semantic_messages(), name="s3-semantic")
    snapshot = db_session.scalar(
        select(CorpusSnapshot)
        .where(CorpusSnapshot.corpus_id == corpus.id)
        .order_by(CorpusSnapshot.created_at.desc())
    )
    assert snapshot is not None
    rows = load_semantic_snapshot_rows(
        db_session, corpus_id=corpus.id, snapshot_id=snapshot.id
    )
    artifact = SemanticStateService(
        db_session,
        population_store=ContentAddressedStore(tmp_path / "population-semantic"),
    ).build(corpus.id)
    documents = [revision.text for _message, revision in rows]
    matrix, vectorizer = fit_sparse_tfidf_two_pass(documents, min_df=2)
    assert matrix.format == "csr"
    assert vectorizer.vocabulary_
    topic_count = min(5, max(2, round(math.sqrt(len(documents) / 2))), matrix.shape[1])
    planned = SemanticStateService._planned_topic_count(documents)
    assert planned == topic_count
    online = fit_online_nmf_topics(documents, topic_count=topic_count, batch_size=8)
    assert online["frequent_directions"] == "forbidden_for_nmf"
    assert online["registered_path"] is False
    payload = artifact.payload
    assert payload["topic_challengers"]["models"]["nmf"]["status"] in {"available", "unavailable"}
    assert "toarray" not in json.dumps(payload)


def _listen_sql(session: Session) -> tuple[list[str], Any, Any]:
    statements: list[str] = []

    def _listener(
        _conn: Any,
        _cursor: Any,
        statement: str,
        _parameters: Any,
        _context: Any,
        _executemany: bool,
    ) -> None:
        statements.append(statement)

    engine = session.get_bind()
    event.listen(engine, "before_cursor_execute", _listener)
    return statements, engine, _listener


def test_semantic_state_build_reads_zero_raw_metadata(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = _import_payload(db_session, tmp_path, _semantic_messages(), name="s3-semantic-sql")
    snapshot = db_session.scalar(
        select(CorpusSnapshot)
        .where(CorpusSnapshot.corpus_id == corpus.id)
        .order_by(CorpusSnapshot.created_at.desc())
    )
    assert snapshot is not None
    statements, engine, listener = _listen_sql(db_session)
    try:
        load_semantic_snapshot_rows(
            db_session, corpus_id=corpus.id, snapshot_id=snapshot.id
        )
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    _assert_no_raw_metadata(statements)

    statements, engine, listener = _listen_sql(db_session)
    try:
        SemanticStateService(
            db_session,
            population_store=ContentAddressedStore(tmp_path / "population-semantic-sql"),
        ).build(corpus.id)
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    _assert_no_orm_message_revision_hydration(statements)


def test_network_sequence_scalar_scan_reads_zero_raw_metadata(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = _import_payload(db_session, tmp_path, _network_messages(), name="s3-network")
    service = NetworkSequenceService(
        db_session,
        population_store=ContentAddressedStore(tmp_path / "population-network"),
    )
    snapshot = db_session.scalar(
        select(CorpusSnapshot)
        .where(CorpusSnapshot.corpus_id == corpus.id)
        .order_by(CorpusSnapshot.created_at.desc())
    )
    assert snapshot is not None
    statements, engine, listener = _listen_sql(db_session)
    try:
        messages = service._messages(snapshot.id)
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    _assert_no_raw_metadata(statements)
    assert messages

    statements, engine, listener = _listen_sql(db_session)
    try:
        artifact = service.build(corpus.id)
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    _assert_no_orm_message_revision_hydration(statements)
    motifs = artifact.payload["network_motifs"]
    assert motifs["conversation_pooling_policy"] == "motifs_counted_within_conversation_then_summed"
    excitation = artifact.payload["excitation_moment_baseline"]
    assert excitation["method"] == "exponential_excitation_moment_baseline"


def test_experimental_dynamics_scalar_scan_reads_zero_raw_metadata(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = _import_payload(
        db_session, tmp_path, _experimental_messages(), name="s3-experimental"
    )
    snapshot = db_session.scalar(
        select(CorpusSnapshot)
        .where(CorpusSnapshot.corpus_id == corpus.id)
        .order_by(CorpusSnapshot.created_at.desc())
    )
    assert snapshot is not None
    statements, engine, listener = _listen_sql(db_session)
    try:
        rows = load_experimental_snapshot_rows(
            db_session, corpus_id=corpus.id, snapshot_id=snapshot.id
        )
        artifact = ExperimentalDynamicsService(
            db_session,
            population_store=ContentAddressedStore(tmp_path / "population-experimental"),
        ).build(corpus.id)
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    _assert_no_raw_metadata(statements)
    _assert_no_orm_message_revision_hydration(statements)
    ordered = [(message.resolved_timestamp, message.id) for message, _revision in rows]
    assert ordered == sorted(ordered)
    matrix = experimental_tfidf([revision.text for _message, revision in rows if revision.text])
    assert matrix.format == "csr"
    helper = fit_minibatch_kmeans_states(
        [revision.text for _message, revision in rows if revision.text],
        state_count=2,
        batch_size=16,
    )
    assert helper["registered_path"] is False
    information = artifact.payload["semantic_information_dynamics"]
    assert information["hypothesis_family"]["correction"]["method"] == "holm"


@pytest.mark.parametrize("seed", [1, 7, 19, 41])
def test_fast_motif_counts_match_permutation_bruteforce(seed: int) -> None:
    rng = random.Random(seed)
    for vertex_count, density, conversations in (
        (3, 0.0, 1),
        (4, 1.0, 1),
        (5, 0.25, 2),
        (7, 0.55, 3),
        (9, 0.8, 2),
        (11, 0.15, 4),
    ):
        nodes = [f"n{index}" for index in range(vertex_count)]
        edges: list[tuple[str, str, str]] = []
        for conversation in range(conversations):
            for left in nodes:
                for right in nodes:
                    if left != right and rng.random() < density:
                        edges.append((f"c{conversation}", left, right))
        assert NetworkSequenceService._motif_counts(edges) == _brute_motif_counts(edges)


def test_hawkes_recursion_matches_naive_double_sum() -> None:
    timestamps = [0.15, 0.42, 0.9, 1.35, 1.8, 2.55, 3.1, 3.1, 4.0]
    mu, alpha, beta = 0.35, 0.22, 1.4
    recursive = hawkes_exponential_loglik_and_intensity(timestamps, mu, alpha, beta)
    naive_ll, naive_intensity = _naive_hawkes(timestamps, mu, alpha, beta)
    assert recursive["status"] == "available"
    np.testing.assert_allclose(recursive["intensity"], naive_intensity, atol=1e-10, rtol=0)
    assert recursive["log_likelihood"] == pytest.approx(naive_ll, abs=1e-10)


@pytest.mark.parametrize(
    ("timestamps", "mu", "alpha", "beta"),
    [
        ([0.1, 0.4, 0.9], 0.3, -0.01, 1.2),
        ([0.1, 0.4, 0.9], 0.0, 0.2, 1.2),
        ([0.1, 0.4, 0.9], -0.3, 0.2, 1.2),
        ([0.1, 0.4, 0.9], 0.3, 0.2, 0.0),
        ([0.1, 0.4, 0.9], 0.3, 0.2, -1.2),
        ([0.1, 0.4, 0.9], math.nan, 0.2, 1.2),
        ([0.1, 0.4, 0.9], 0.3, math.nan, 1.2),
        ([0.1, 0.4, 0.9], 0.3, 0.2, math.nan),
        ([0.1, 0.4, 0.9], math.inf, 0.2, 1.2),
        ([0.1, math.nan, 0.9], 0.3, 0.2, 1.2),
        ([0.9, 0.4, 0.1], 0.3, 0.2, 1.2),
    ],
)
def test_hawkes_rejects_invalid_parameters_and_timestamps(
    timestamps: list[float],
    mu: float,
    alpha: float,
    beta: float,
) -> None:
    with pytest.raises(ValueError):
        hawkes_exponential_loglik_and_intensity(timestamps, mu, alpha, beta)


def test_delta_temporal_motif_counts_respect_window() -> None:
    events = [
        ("a", "b", 0.0),
        ("b", "c", 1.0),
        ("a", "c", 2.0),
        ("c", "a", 10.0),
    ]
    tight = count_delta_temporal_motifs(events, delta_seconds=2.5)
    loose = count_delta_temporal_motifs(events, delta_seconds=10.0)
    assert tight["version"].startswith("delta-temporal-motifs-paranjape-benson-leskovec")
    assert tight["registered_static_motif_path"] is False
    assert tight["instance_count"] == 1
    assert tight["motif_counts"]["0->1|1->2|0->2"] == 1
    assert loose["instance_count"] > tight["instance_count"]


def test_experimental_iso_week_bins_are_compressed_and_missing_weeks_drop_te(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = _import_payload(
        db_session,
        tmp_path,
        _experimental_messages(skip_week=5),
        name="s3-iso-gap",
    )
    service = ExperimentalDynamicsService(
        db_session,
        population_store=ContentAddressedStore(tmp_path / "population-iso"),
    )
    artifact = service.build(corpus.id)
    snapshot = db_session.get(CorpusSnapshot, artifact.snapshot_id)
    assert snapshot is not None
    rows = load_experimental_snapshot_rows(
        db_session, corpus_id=corpus.id, snapshot_id=snapshot.id
    )
    preparation = ExperimentalDynamicsService._prepare_information(rows)
    assert preparation["status"] == "available"
    bins = preparation["bins"]
    assert bins == sorted(set(bins))
    weeks = {
        (
            message.resolved_timestamp.isocalendar().year,
            message.resolved_timestamp.isocalendar().week,
        )
        for message, revision in rows
        if message.sender_id and revision.text
    }
    assert len(bins) == len(weeks)
    skipped = datetime(2025, 1, 6, 10, tzinfo=UTC) + timedelta(weeks=5)
    skipped_key = f"{skipped.isocalendar().year}-W{skipped.isocalendar().week:02d}"
    assert skipped_key not in bins
    participants = preparation["participants"]
    streams = preparation["streams"]
    for pair, triples in preparation["triples_by_pair"].items():
        source, target = pair
        rebuilt = [
            (streams[target][index + 1], streams[source][index], streams[target][index])
            for index in range(len(bins) - 1)
            if streams[target][index + 1] is not None
            and streams[source][index] is not None
            and streams[target][index] is not None
        ]
        assert triples == rebuilt
        assert all(all(value is not None for value in triple) for triple in triples)
    information = artifact.payload["semantic_information_dynamics"]
    assert information["family_size"] == len(participants) * (len(participants) - 1)

    missing_week_corpus = _import_payload(
        db_session,
        tmp_path,
        _experimental_messages(),
        name="s3-none-week",
    )
    missing_artifact = ExperimentalDynamicsService(
        db_session,
        population_store=ContentAddressedStore(tmp_path / "population-none-week"),
    ).build(missing_week_corpus.id)
    missing_snapshot = db_session.get(CorpusSnapshot, missing_artifact.snapshot_id)
    assert missing_snapshot is not None
    missing_rows = load_experimental_snapshot_rows(
        db_session,
        corpus_id=missing_week_corpus.id,
        snapshot_id=missing_snapshot.id,
    )
    missing_prep = ExperimentalDynamicsService._prepare_information(missing_rows)
    vera = next(
        participant
        for participant in missing_prep["participants"]
        if any(value is None for value in missing_prep["streams"][participant])
    )
    assert None in missing_prep["streams"][vera]


def test_semantic_prefix_invariance_and_calendar_gap_refusal(
    db_session: Session, tmp_path: Path
) -> None:
    prefix = []
    for month in range(1, 9):
        for index in range(2):
            prefix.append(
                {
                    "id": len(prefix) + 1,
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
    corpus = Corpus(name="s3-prefix", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()

    def _import(messages: list[dict[str, object]], name: str) -> None:
        path = tmp_path / name
        path.write_text(
            json.dumps(
                {"id": "s3-prefix", "name": "s3-prefix", "messages": messages},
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
    _import(prefix, "prefix.json")
    first = SemanticStateService(db_session).build(
        corpus.id, prediction_time=prediction_time
    ).payload
    future = [
        *prefix,
        {
            "id": len(prefix) + 1,
            "type": "message",
            "date": "2025-09-01T10:00:00+00:00",
            "from": "Анна",
            "from_id": "anna",
            "text": "совершенно новая будущая тема финансы бюджет",
        },
    ]
    _import(future, "future.json")
    second = SemanticStateService(db_session).build(
        corpus.id, prediction_time=prediction_time
    ).payload

    def _without_computed_at(value: Any) -> Any:
        if isinstance(value, dict):
            return {
                key: _without_computed_at(item)
                for key, item in value.items()
                if key != "computed_at"
            }
        if isinstance(value, list):
            return [_without_computed_at(item) for item in value]
        return value

    assert _without_computed_at(first["topic_challengers"]) == _without_computed_at(
        second["topic_challengers"]
    )
    assert _without_computed_at(first["semantic_change"]) == _without_computed_at(
        second["semantic_change"]
    )

    gap_corpus = _import_payload(
        db_session,
        tmp_path,
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-05T10:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Январское наблюдение сервер.",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2025-03-05T10:00:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "Мартовское наблюдение модель.",
            },
        ],
        name="s3-gap",
    )
    change_points = SemanticStateService(db_session).build(gap_corpus.id).payload["change_points"]
    assert {"month": "2025-02", "status": "calendar_gap", "message_activity": None} in (
        change_points["calendar_timeline"]
    )
    assert change_points["search_aware_inference"]["tests"][0]["reason"] == (
        "calendar_gap_or_unobserved_month_in_series"
    )


def test_apd_unavailable_guard_above_100k_pairs() -> None:
    left_rows = []
    right_rows = []
    vectors: dict[str, np.ndarray] = {}
    timestamp = datetime(2025, 1, 1, tzinfo=UTC)
    for index in range(317):
        left_id = f"L{index}"
        right_id = f"R{index}"
        left_rows.append(
            (
                SemanticScanMessage(
                    id=left_id,
                    conversation_id="c1",
                    sender_id="anna",
                    resolved_timestamp=timestamp,
                    source_timezone_assumption=None,
                    reply_to_external_id=None,
                ),
                SemanticScanRevision(id=f"lr{index}", text="сервер релиз"),
            )
        )
        right_rows.append(
            (
                SemanticScanMessage(
                    id=right_id,
                    conversation_id="c1",
                    sender_id="boris",
                    resolved_timestamp=timestamp,
                    source_timezone_assumption=None,
                    reply_to_external_id=None,
                ),
                SemanticScanRevision(id=f"rr{index}", text="сервер релиз"),
            )
        )
        vectors[left_id] = np.asarray([1.0, 0.0])
        vectors[right_id] = np.asarray([0.0, 1.0])
    assert MAX_EXACT_SEMANTIC_PAIRS < 317 * 317
    comparison = SemanticStateService._semantic_month_comparison(
        "c1",
        {
            "month": "2025-01",
            "coverage": {"status": "UNKNOWN"},
            "distinct_participants": 1,
        },
        {
            "month": "2025-02",
            "coverage": {"status": "UNKNOWN"},
            "distinct_participants": 1,
        },
        left_rows,
        right_rows,
        vectors,
        SemanticStateService._unavailable_semantic_window_eligibility_policy(),
        term_filter={"сервер"},
    )
    blocked = comparison["unavailable_terms"] + comparison.get("terms", [])
    server = next(item for item in blocked if item["term"] == "сервер")
    assert server["status"] == "unavailable"
    assert server["reason"] == "exact_pair_count_exceeds_bounded_computational_guard"
    assert server["possible_pair_count"] == 317 * 317
