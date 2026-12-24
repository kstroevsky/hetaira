from __future__ import annotations

import io
import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from prometheus_observatory import archive_search
from prometheus_observatory.api import router
from prometheus_observatory.archive_search import (
    POSTGRES_INDEXED_NORMALIZATION_POLICY,
    ArchiveSearchRestartRequired,
    ArchiveSearchService,
    _encode_cursor,
    find_literal_match_spans,
)
from prometheus_observatory.database import get_session
from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import (
    Conversation,
    Corpus,
    CorpusSnapshot,
    Message,
    MessageRevision,
    Participant,
    RetrievalTrace,
    SnapshotMessageRevision,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.workspace import WorkspaceService

FIXTURE = Path(__file__).parent / "fixtures" / "telegram.json"


def _make_client(db_session: Session) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: db_session
    return TestClient(app)


def _ingest_messages(
    db_session: Session,
    corpus: Corpus,
    store: ContentAddressedStore,
    messages: list[dict],
) -> str:
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    payload["messages"] = messages
    obj = store.put_stream(io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8")))
    result = ImportService(db_session).import_object(
        corpus, obj, "telegram.json", "application/json", "telegram"
    )
    return result.snapshot_id


def _build_204_corpus(db_session: Session, tmp_path: Path):
    corpus = Corpus(name="Архив 204", language="ru")
    other = Corpus(name="Чужой корпус", language="ru")
    db_session.add_all([corpus, other])
    db_session.commit()
    base = json.loads(FIXTURE.read_text(encoding="utf-8"))["messages"][0]
    rows = [dict(base, id=i, text="обсуждаем книги") for i in range(1, 204)]
    rows.append(
        dict(
            base,
            id=204,
            date="2025-01-02T09:00:00+00:00",
            text="📗 редкая книга. Е\u0308лка\r\n100%_тест",
        )
    )
    store = ContentAddressedStore(tmp_path / "objects")
    first_snapshot = _ingest_messages(db_session, corpus, store, rows)
    members = db_session.execute(
        select(Message.external_id, Message.id, SnapshotMessageRevision.revision_id)
        .join(SnapshotMessageRevision, Message.id == SnapshotMessageRevision.message_id)
        .where(SnapshotMessageRevision.snapshot_id == first_snapshot)
    ).all()
    lookup = {int(ext_id): (msg_id, rev_id) for ext_id, msg_id, rev_id in members}
    return corpus, other, store, rows, first_snapshot, lookup


def test_finds_late_message_beyond_workspace_page_under_tiny_lexical_cap(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, _store, _rows, first_snapshot, lookup = _build_204_corpus(
        db_session, tmp_path
    )
    visible = WorkspaceService(db_session).messages(corpus.id, first_snapshot)
    assert len(visible) == 200
    assert lookup[204][0] not in {item.id for item in visible}

    client = _make_client(db_session)
    response = client.post(
        f"/api/corpora/{corpus.id}/archive-search",
        json={
            "query": "📗 редкая",
            "mode": "phrase",
            "candidate_cap": 1,
            "snapshot_id": first_snapshot,
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "complete"
    assert body["effective_mode"] == "phrase"
    assert body["snapshot_id"] == first_snapshot
    assert body["snapshot_message_count"] == 204
    assert [(hit["message_id"], hit["revision_id"]) for hit in body["hits"]] == [lookup[204]]
    span = body["hits"][0]["match_spans"][0]
    assert span["start_codepoint"] == 0
    assert span["end_codepoint"] == len("📗 редкая")
    assert span["start_utf16"] == 0
    # Astral emoji 📗 occupies 2 UTF-16 code units in browsers.
    assert span["end_utf16"] == len("📗 редкая") + 1
    assert span["exact_text"] == "📗 редкая"


def test_tied_timestamps_page_deterministically_without_gaps_or_duplicates(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, _store, _rows, first_snapshot, lookup = _build_204_corpus(
        db_session, tmp_path
    )
    client = _make_client(db_session)

    def collect_all(limit: int) -> list[tuple[str, str]]:
        seen: list[tuple[str, str]] = []
        cursor: str | None = None
        for _ in range(30):
            res = client.post(
                f"/api/corpora/{corpus.id}/archive-search",
                json={
                    "query": "обсуждаем",
                    "limit": limit,
                    "snapshot_id": first_snapshot,
                    "cursor": cursor,
                },
            )
            assert res.status_code == 200
            data = res.json()
            assert data["candidate_set_complete"] is True
            assert data["has_more"] == bool(data["next_cursor"])
            seen.extend((h["message_id"], h["revision_id"]) for h in data["hits"])
            if not data["has_more"]:
                return seen
            cursor = data["next_cursor"]
        raise AssertionError("pagination did not terminate")

    expected = sorted(lookup[i] for i in range(1, 204))
    assert collect_all(19) == expected
    assert collect_all(100) == expected


def test_russian_inflections_recover_all_expected_matches_across_pages(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, _store, _rows, first_snapshot, lookup = _build_204_corpus(
        db_session, tmp_path
    )
    service = ArchiveSearchService(db_session)
    collected: list[tuple[str, str]] = []
    cursor: str | None = None
    while True:
        page = service.search_page(
            corpus.id, "книгу", limit=97, snapshot_id=first_snapshot, cursor=cursor
        )
        assert page.candidate_set_complete is True
        collected.extend((hit.message_id, hit.revision_id) for hit in page.hits)
        if not page.has_more:
            break
        cursor = page.next_cursor
    assert len(collected) == 204
    assert set(collected) == set(lookup.values())


def test_unicode_canonical_equivalence_preserves_yo_and_maps_offsets(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, _store, _rows, first_snapshot, lookup = _build_204_corpus(
        db_session, tmp_path
    )
    service = ArchiveSearchService(db_session)

    composed_phrase = service.search_page(
        corpus.id, "Ёлка", mode="phrase", snapshot_id=first_snapshot
    )
    decomposed_phrase = service.search_page(
        corpus.id, "Е\u0308лка", mode="phrase", snapshot_id=first_snapshot
    )
    assert [(h.message_id, h.revision_id) for h in composed_phrase.hits] == [lookup[204]]
    assert [(h.message_id, h.revision_id) for h in decomposed_phrase.hits] == [lookup[204]]
    # Exact span after emoji 📗 maps cleanly to original stored revision.
    span = decomposed_phrase.hits[0].match_spans[0]
    stored_text = decomposed_phrase.hits[0].text
    assert stored_text[span.start_codepoint : span.end_codepoint] == "Ёлка"
    assert span.start_utf16 == span.start_codepoint + 1
    assert span.end_utf16 == span.end_codepoint + 1

    # Lexical mode also handles NFD query without splitting at combining diaeresis.
    composed_lex = service.search_page(
        corpus.id, "Ёлка", mode="lexical", snapshot_id=first_snapshot
    )
    decomposed_lex = service.search_page(
        corpus.id, "Е\u0308лка", mode="lexical", snapshot_id=first_snapshot
    )
    assert [h.message_id for h in composed_lex.hits] == [lookup[204][0]]
    assert [h.message_id for h in decomposed_lex.hits] == [lookup[204][0]]

    # Literal mode preserves meaningful е vs ё distinction.
    plain_e_phrase = service.search_page(
        corpus.id, "елка", mode="phrase", snapshot_id=first_snapshot
    )
    assert plain_e_phrase.status == "complete"
    assert plain_e_phrase.hits == []

    # Direct NFD text span alignment maps back to original raw codepoints.
    nfd_source = "📗 Е\u0308лка и елка"
    spans = find_literal_match_spans(nfd_source, "Ёлка")
    assert len(spans) == 1
    assert nfd_source[spans[0].start_codepoint : spans[0].end_codepoint] == "Е\u0308лка"
    assert spans[0].start_utf16 == 3


def test_literal_sql_wildcards_match_literally(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, _store, _rows, first_snapshot, lookup = _build_204_corpus(
        db_session, tmp_path
    )
    page = ArchiveSearchService(db_session).search_page(
        corpus.id, "100%_", mode="phrase", snapshot_id=first_snapshot
    )
    assert page.status == "complete"
    assert [(h.message_id, h.revision_id) for h in page.hits] == [lookup[204]]


def test_empty_query_zero_hits_and_partial_are_distinct(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, _store, _rows, first_snapshot, _lookup = _build_204_corpus(
        db_session, tmp_path
    )
    client = _make_client(db_session)

    empty = client.post(
        f"/api/corpora/{corpus.id}/archive-search",
        json={"query": "   ", "snapshot_id": first_snapshot},
    ).json()
    assert empty["status"] == "empty_query"
    assert empty["trace_id"] is None
    assert empty["hits"] == []

    absent = client.post(
        f"/api/corpora/{corpus.id}/archive-search",
        json={"query": "никогданесуществовало", "snapshot_id": first_snapshot},
    ).json()
    assert absent["status"] == "complete"
    assert absent["hits"] == []
    assert absent["has_more"] is False
    assert absent["candidate_set_complete"] is True
    assert absent["truncation_reasons"] == []

    partial = client.post(
        f"/api/corpora/{corpus.id}/archive-search",
        json={"query": "книгу", "candidate_cap": 1, "snapshot_id": first_snapshot},
    ).json()
    assert partial["status"] == "partial"
    assert partial["candidate_set_complete"] is False
    assert "lexical_candidate_cap_reached" in partial["truncation_reasons"]
    assert partial["bounds"]["lexical_candidate_cap"] == 1


def test_inverted_date_range_rejected_even_on_blank_query_and_bounds_apply(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, _store, _rows, first_snapshot, lookup = _build_204_corpus(
        db_session, tmp_path
    )
    client = _make_client(db_session)

    inverted_blank = client.post(
        f"/api/corpora/{corpus.id}/archive-search",
        json={
            "query": " ",
            "snapshot_id": first_snapshot,
            "date_from": "2025-02-01T00:00:00Z",
            "date_to_exclusive": "2025-01-01T00:00:00Z",
        },
    )
    assert inverted_blank.status_code == 422

    equal_dates = client.post(
        f"/api/corpora/{corpus.id}/archive-search",
        json={
            "query": "",
            "snapshot_id": first_snapshot,
            "date_from": "2025-01-02T09:00:00Z",
            "date_to_exclusive": "2025-01-02T09:00:00Z",
        },
    )
    assert equal_dates.status_code == 422

    # Inclusive date_from and exclusive date_to_exclusive isolate message 204.
    bounded = client.post(
        f"/api/corpora/{corpus.id}/archive-search",
        json={
            "query": "книга",
            "snapshot_id": first_snapshot,
            "date_from": "2025-01-02T09:00:00Z",
            "date_to_exclusive": "2025-01-02T09:00:01Z",
        },
    )
    assert bounded.status_code == 200
    assert [h["message_id"] for h in bounded.json()["hits"]] == [lookup[204][0]]

    excluded_boundary = client.post(
        f"/api/corpora/{corpus.id}/archive-search",
        json={
            "query": "редкая",
            "snapshot_id": first_snapshot,
            "date_to_exclusive": "2025-01-02T09:00:00Z",
        },
    )
    assert excluded_boundary.status_code == 200
    assert excluded_boundary.json()["hits"] == []


def test_tokenless_query_under_scan_cap_preserves_truncation_and_fallback_warnings(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, _store, _rows, first_snapshot, _lookup = _build_204_corpus(
        db_session, tmp_path
    )
    client = _make_client(db_session)
    with patch.object(archive_search, "SQLITE_SCAN_CAP", 3):
        response = client.post(
            f"/api/corpora/{corpus.id}/archive-search",
            json={"query": "🌀", "mode": "lexical", "snapshot_id": first_snapshot},
        )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "partial"
    assert body["effective_mode"] == "substring_fallback"
    assert body["scanned_message_count"] == 3
    assert body["scan_complete"] is False
    assert body["hits"] == []
    assert "scan_cap_reached" in body["truncation_reasons"]
    assert "scan_cap_reached" in body["warnings"]
    assert "no_lexical_terms_substring_fallback" in body["warnings"]
    assert "bounded" in body["status_message"].lower()
    assert "substring" in body["status_message"].lower()


def test_cursor_restart_malformed_cursor_and_foreign_snapshot_handling(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, other, _store, _rows, first_snapshot, _lookup = _build_204_corpus(
        db_session, tmp_path
    )
    client = _make_client(db_session)
    first_page = client.post(
        f"/api/corpora/{corpus.id}/archive-search",
        json={"query": "обсуждаем", "limit": 2, "snapshot_id": first_snapshot},
    ).json()
    cursor = first_page["next_cursor"]
    assert cursor

    # Changed query -> HTTP 409 restart required.
    changed_query = client.post(
        f"/api/corpora/{corpus.id}/archive-search",
        json={"query": "книга", "limit": 2, "snapshot_id": first_snapshot, "cursor": cursor},
    )
    assert changed_query.status_code == 409
    assert changed_query.json()["detail"]["code"] == "search_restart_required"

    # Changed mode -> HTTP 409.
    changed_mode = client.post(
        f"/api/corpora/{corpus.id}/archive-search",
        json={
            "query": "обсуждаем",
            "mode": "phrase",
            "limit": 2,
            "snapshot_id": first_snapshot,
            "cursor": cursor,
        },
    )
    assert changed_mode.status_code == 409

    # Blank query with cursor -> HTTP 409.
    blank_with_cursor = client.post(
        f"/api/corpora/{corpus.id}/archive-search",
        json={"query": "  ", "snapshot_id": first_snapshot, "cursor": cursor},
    )
    assert blank_with_cursor.status_code == 409

    # Malformed cursor -> HTTP 422.
    malformed = client.post(
        f"/api/corpora/{corpus.id}/archive-search",
        json={"query": "обсуждаем", "snapshot_id": first_snapshot, "cursor": "%%%not-base64"},
    )
    assert malformed.status_code == 422

    # Missing/deleted snapshot in cursor -> HTTP 409.
    ghost_cursor = _encode_cursor(
        {
            "version": 2,
            "snapshot_id": "missing-snapshot-id",
            "request_hash": "b" * 64,
            "context_hash": "a" * 64,
            "after_message_id": "m1",
            "after_revision_id": "r1",
        }
    )
    ghost = client.post(
        f"/api/corpora/{corpus.id}/archive-search",
        json={"query": "обсуждаем", "cursor": ghost_cursor},
    )
    assert ghost.status_code == 409

    # Malformed non-SHA256 hashes inside cursor -> HTTP 422 (not 409).
    bad_hash_cursor = _encode_cursor(
        {
            "version": 2,
            "snapshot_id": first_snapshot,
            "request_hash": "?",
            "context_hash": "a" * 64,
            "after_message_id": "m1",
            "after_revision_id": "r1",
        }
    )
    assert (
        client.post(
            f"/api/corpora/{corpus.id}/archive-search",
            json={"query": "обсуждаем", "snapshot_id": first_snapshot, "cursor": bad_hash_cursor},
        ).status_code
        == 422
    )

    # Empty string cursor and trailing non-base64url characters -> HTTP 422.
    assert (
        client.post(
            f"/api/corpora/{corpus.id}/archive-search",
            json={"query": "обсуждаем", "snapshot_id": first_snapshot, "cursor": ""},
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/corpora/{corpus.id}/archive-search",
            json={
                "query": "обсуждаем",
                "snapshot_id": first_snapshot,
                "cursor": f"{cursor}!!!!",
            },
        ).status_code
        == 422
    )

    # Foreign corpus snapshot -> HTTP 422.
    foreign = client.post(
        f"/api/corpora/{other.id}/archive-search",
        json={"query": "книга", "snapshot_id": first_snapshot},
    )
    assert foreign.status_code == 422

    # Explicit unknown snapshot -> HTTP 422.
    unknown_snap = client.post(
        f"/api/corpora/{corpus.id}/archive-search",
        json={"query": "книга", "snapshot_id": "does-not-exist"},
    )
    assert unknown_snap.status_code == 422


def test_historical_snapshot_and_cursor_survive_later_edit_and_reimport(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, store, rows, first_snapshot, lookup = _build_204_corpus(
        db_session, tmp_path
    )
    service = ArchiveSearchService(db_session)
    cursor = service.search_page(
        corpus.id, "обсуждаем", limit=2, snapshot_id=first_snapshot
    ).next_cursor
    assert cursor is not None

    edited_rows = [dict(row) for row in rows]
    edited_rows[-1]["text"] = "новая правка без маркера"
    second_snapshot = _ingest_messages(db_session, corpus, store, edited_rows)
    assert second_snapshot != first_snapshot

    old_hits = service.search_page(
        corpus.id, "редкая", mode="phrase", snapshot_id=first_snapshot
    ).hits
    assert [(h.message_id, h.revision_id) for h in old_hits] == [lookup[204]]
    assert "редкая книга" in old_hits[0].text

    new_old_phrase = service.search_page(
        corpus.id, "редкая", mode="phrase", snapshot_id=second_snapshot
    )
    assert new_old_phrase.hits == []
    new_edited = service.search_page(
        corpus.id, "новая правка", mode="phrase", snapshot_id=second_snapshot
    )
    assert len(new_edited.hits) == 1
    assert new_edited.hits[0].message_id == lookup[204][0]
    assert new_edited.hits[0].revision_id != lookup[204][1]

    # Existing cursor stays bound to first_snapshot even after second_snapshot exists.
    resumed = service.search_page(corpus.id, "обсуждаем", limit=2, cursor=cursor)
    assert resumed.snapshot_id == first_snapshot
    assert len(resumed.hits) == 2

    # Explicitly passing second_snapshot with first_snapshot cursor requires restart.
    with pytest.raises(ArchiveSearchRestartRequired):
        service.search_page(
            corpus.id, "обсуждаем", limit=2, snapshot_id=second_snapshot, cursor=cursor
        )


def test_unresolved_and_service_senders_use_shared_display_policy(
    db_session: Session,
) -> None:
    corpus = Corpus(name="Отправители", language="ru")
    db_session.add(corpus)
    db_session.flush()
    conversation = Conversation(
        corpus_id=corpus.id,
        platform="telegram_html",
        source_namespace="test",
        external_id="conv-1",
        title="Чат",
    )
    snapshot = CorpusSnapshot(
        corpus_id=corpus.id,
        source_hash="a" * 64,
        manifest_hash="b" * 64,
        message_count=3,
        label="initial",
    )
    db_session.add_all([conversation, snapshot])
    db_session.flush()

    specs = [
        ("1", "message", {"source_sender_name": "Гость без ID"}, "маркер один"),
        ("2", "message", {}, "маркер два"),
        ("3", "service", {}, "маркер три"),
    ]
    ts = datetime(2025, 1, 1, 10, 0, tzinfo=UTC)
    for idx, (ext_id, msg_type, metadata, body_text) in enumerate(specs):
        msg = Message(
            conversation_id=conversation.id,
            external_id=ext_id,
            sender_id=None,
            sent_at=ts.replace(minute=idx),
            source_local_timestamp=ts.isoformat(),
            resolved_timestamp=ts.replace(minute=idx),
            message_type=msg_type,
            raw_metadata=metadata,
        )
        db_session.add(msg)
        db_session.flush()
        rev = MessageRevision(
            message_id=msg.id,
            revision_number=1,
            text=body_text,
            text_hash=f"{idx}" * 64,
            language="ru",
        )
        db_session.add(rev)
        db_session.flush()
        db_session.add(
            SnapshotMessageRevision(
                snapshot_id=snapshot.id, message_id=msg.id, revision_id=rev.id
            )
        )
    db_session.commit()

    page = ArchiveSearchService(db_session).search_page(
        corpus.id, "маркер", mode="phrase", snapshot_id=snapshot.id
    )
    assert [
        (h.sender_id, h.sender_name, h.sender_identity_status) for h in page.hits
    ] == [
        (None, "Гость без ID", "unresolved"),
        (None, "Неизвестный отправитель", "unresolved"),
        (None, "Система", "service"),
    ]


def test_facets_and_opaque_trace_endpoints(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, other, _store, _rows, first_snapshot, _lookup = _build_204_corpus(
        db_session, tmp_path
    )
    client = _make_client(db_session)

    facets_res = client.get(
        f"/api/corpora/{corpus.id}/archive-search/facets",
        params={"snapshot_id": first_snapshot},
    )
    assert facets_res.status_code == 200
    facets = facets_res.json()
    assert facets["snapshot_id"] == first_snapshot
    assert len(facets["participants"]) == 1
    assert len(facets["conversations"]) == 1
    assert facets["conversations"][0]["message_count"] == 204
    assert facets["date_bounds"]["min_sent_at"] is not None
    assert facets["date_bounds"]["max_sent_at"] is not None

    # Foreign snapshot on facets -> 422.
    assert (
        client.get(
            f"/api/corpora/{other.id}/archive-search/facets",
            params={"snapshot_id": first_snapshot},
        ).status_code
        == 422
    )
    # Corpus with no snapshots -> 404 on facets, unavailable on search.
    assert client.get(f"/api/corpora/{other.id}/archive-search/facets").status_code == 404
    empty_corpus_search = client.post(
        f"/api/corpora/{other.id}/archive-search", json={"query": "книга"}
    )
    assert empty_corpus_search.status_code == 200
    assert empty_corpus_search.json()["status"] == "unavailable"

    # Search produces opaque trace_id retrievable only within owning corpus.
    search_res = client.post(
        f"/api/corpora/{corpus.id}/archive-search",
        json={"query": "редкая", "mode": "phrase", "snapshot_id": first_snapshot},
    )
    trace_id = search_res.json()["trace_id"]
    assert trace_id is not None

    trace_res = client.get(f"/api/corpora/{corpus.id}/archive-search/traces/{trace_id}")
    assert trace_res.status_code == 200
    trace_body = trace_res.json()
    assert trace_body["trace_id"] == trace_id
    assert trace_body["snapshot_id"] == first_snapshot
    assert trace_body["returned_count"] == 1

    assert (
        client.get(f"/api/corpora/{other.id}/archive-search/traces/{trace_id}").status_code
        == 404
    )


def test_deterministic_lexical_truncation_tie_breaking_by_message_id(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, _store, _rows, first_snapshot, lookup = _build_204_corpus(
        db_session, tmp_path
    )
    expected_top_5 = sorted(lookup[i][0] for i in range(1, 204))[:5]
    # Use lexical query that does NOT match as exact substring so phrase_rows stays empty
    # and truncation happens strictly via lexical heapq.nlargest tie-breaking!
    page = ArchiveSearchService(db_session).search_page(
        corpus.id,
        "обсуждаемый",
        mode="lexical",
        candidate_cap=5,
        limit=5,
        snapshot_id=first_snapshot,
    )
    assert page.status == "partial"
    assert [hit.message_id for hit in page.hits] == expected_top_5


def test_postgres_branch_checks_ready_indexes_and_scopes_revision_count(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, other, store, rows, first_snapshot, _lookup = _build_204_corpus(
        db_session, tmp_path
    )
    # Add an unrelated corpus with extra revisions to confirm snapshot scoping.
    _ingest_messages(db_session, other, store, rows[:5])
    service = ArchiveSearchService(db_session)

    # Scoped revision count equals only first_snapshot's revisions (204), not 209.
    assert service._snapshot_revision_count(corpus.id, first_snapshot) == 204

    base_stmt = service._base_statement(
        corpus.id,
        first_snapshot,
        participant_id=None,
        conversation_id=None,
        date_from=None,
        date_to_exclusive=None,
    )
    with patch.object(service, "_postgres_ready_indexes", return_value=set()):
        unavailable_lex = service._postgres_candidates(
            base_stmt, corpus.id, first_snapshot, "книга", ["книга"], candidate_cap=10
        )
        unavailable_phrase = service._postgres_phrase_candidates(
            base_stmt, corpus.id, first_snapshot, "редкая книга"
        )
    assert unavailable_lex["status"] == "unavailable"
    assert unavailable_lex["index_status"] == "missing_required_indexes"
    assert unavailable_phrase["status"] == "unavailable"
    assert unavailable_phrase["index_status"] == "missing_required_indexes"

    # When resuming a cursor with a changed query while PG indexes vanish, return 409 (not 200).
    cursor = service.search_page(
        corpus.id, "обсуждаем", limit=2, snapshot_id=first_snapshot
    ).next_cursor
    assert cursor is not None
    client = _make_client(db_session)
    with (
        patch.object(db_session.get_bind().dialect, "name", "postgresql"),
        patch.object(ArchiveSearchService, "_postgres_ready_indexes", return_value=set()),
    ):
        changed_while_unavailable = client.post(
            f"/api/corpora/{corpus.id}/archive-search",
            json={
                "query": "другой запрос",
                "snapshot_id": first_snapshot,
                "cursor": cursor,
            },
        )
        same_while_unavailable = client.post(
            f"/api/corpora/{corpus.id}/archive-search",
            json={
                "query": "обсуждаем",
                "limit": 2,
                "snapshot_id": first_snapshot,
                "cursor": cursor,
            },
        )
        fresh_unavailable = client.post(
            f"/api/corpora/{corpus.id}/archive-search",
            json={
                "query": "обсуждаем",
                "snapshot_id": first_snapshot,
            },
        )
    assert changed_while_unavailable.status_code == 409
    assert same_while_unavailable.status_code == 409
    assert fresh_unavailable.status_code == 200
    assert fresh_unavailable.json()["status"] == "unavailable"
    assert (
        fresh_unavailable.json()["normalization_policy"] == POSTGRES_INDEXED_NORMALIZATION_POLICY
    )


def test_legacy_get_search_route_remains_compatible(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, _store, _rows, first_snapshot, _lookup = _build_204_corpus(
        db_session, tmp_path
    )
    client = _make_client(db_session)
    response = client.get(
        f"/api/corpora/{corpus.id}/search",
        params={"q": "редкая", "snapshot_id": first_snapshot},
    )
    assert response.status_code == 200
    body = response.json()
    assert "trace_id" in body and "coverage" in body and len(body["hits"]) == 1


def test_participant_and_conversation_filters_and_foreign_filter_rejection(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Фильтры", language="ru")
    other = Corpus(name="Другой", language="ru")
    db_session.add_all([corpus, other])
    db_session.commit()
    store = ContentAddressedStore(tmp_path / "objects")
    base_messages = json.loads(FIXTURE.read_text(encoding="utf-8"))["messages"]
    snap_corpus = _ingest_messages(db_session, corpus, store, base_messages)
    snap_other = _ingest_messages(db_session, other, store, base_messages)
    client = _make_client(db_session)

    facets_c = client.get(
        f"/api/corpora/{corpus.id}/archive-search/facets",
        params={"snapshot_id": snap_corpus},
    ).json()
    facets_o = client.get(
        f"/api/corpora/{other.id}/archive-search/facets",
        params={"snapshot_id": snap_other},
    ).json()
    assert len(facets_c["participants"]) == 2
    p0 = facets_c["participants"][0]["id"]
    p1 = facets_c["participants"][1]["id"]
    conv_c = facets_c["conversations"][0]["id"]
    foreign_p = facets_o["participants"][0]["id"]
    foreign_conv = facets_o["conversations"][0]["id"]

    # Filter to p0 vs p1 returns disjoint messages.
    hits_p0 = client.post(
        f"/api/corpora/{corpus.id}/archive-search",
        json={"query": "проверим", "participant_id": p0, "snapshot_id": snap_corpus},
    ).json()["hits"]
    hits_p1 = client.post(
        f"/api/corpora/{corpus.id}/archive-search",
        json={"query": "проверим", "participant_id": p1, "snapshot_id": snap_corpus},
    ).json()["hits"]
    assert all(h["sender_id"] == p0 for h in hits_p0)
    assert all(h["sender_id"] == p1 for h in hits_p1)
    assert {h["message_id"] for h in hits_p0}.isdisjoint({h["message_id"] for h in hits_p1})

    # Matching conversation filter succeeds; foreign participant/conversation rejected with 422.
    conv_res = client.post(
        f"/api/corpora/{corpus.id}/archive-search",
        json={"query": "проверим", "conversation_id": conv_c, "snapshot_id": snap_corpus},
    )
    assert conv_res.status_code == 200
    assert (
        client.post(
            f"/api/corpora/{corpus.id}/archive-search",
            json={"query": "проверим", "participant_id": foreign_p, "snapshot_id": snap_corpus},
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/corpora/{corpus.id}/archive-search",
            json={
                "query": "проверим",
                "conversation_id": foreign_conv,
                "snapshot_id": snap_corpus,
            },
        ).status_code
        == 422
    )


def test_deterministic_scoring_and_match_spans_across_repeated_occurrences(
    db_session: Session,
) -> None:
    spans = find_literal_match_spans("Ёлка, снова Е\u0308лка и ЁЛКА!", "е\u0308лка", max_spans=5)
    assert len(spans) == 3
    assert [s.exact_text for s in spans] == ["Ёлка", "Е\u0308лка", "ЁЛКА"]
    assert spans[0].start_codepoint == 0 and spans[0].end_codepoint == 4
    # NFD Е\u0308лка is 5 codepoints long in the original string.
    assert spans[1].end_codepoint - spans[1].start_codepoint == 5
    # Verify plain 'елка' does NOT match any 'ёлка' occurrence.
    assert find_literal_match_spans("Ёлка, снова Е\u0308лка и ЁЛКА!", "елка") == []

    # Hangul canonical Jamo composition and casefold expansion boundary checks.
    hangul_spans = find_literal_match_spans("📗 \u1100\u1161", "가")
    assert len(hangul_spans) == 1
    assert hangul_spans[0].exact_text == "\u1100\u1161"
    assert hangul_spans[0].start_codepoint == 2 and hangul_spans[0].end_codepoint == 4
    assert hangul_spans[0].start_utf16 == 3

    # Casefold expansion ('ß' -> 'ss') matches full 'ss' cleanly, rejects partial 's'.
    full_eszett = find_literal_match_spans("📗 ß", "SS")
    assert len(full_eszett) == 1 and full_eszett[0].exact_text == "ß"
    assert find_literal_match_spans("📗 ß", "s") == []


def test_cross_corpus_snapshot_membership_cannot_leak_foreign_messages_or_facets(
    db_session: Session, tmp_path: Path
) -> None:
    corpus_a, corpus_b, _store, _rows, first_snapshot, lookup = _build_204_corpus(
        db_session, tmp_path
    )
    # Deliberately link corpus_b's snapshot to corpus_a's message to verify isolation.
    bad_snapshot = CorpusSnapshot(
        corpus_id=corpus_b.id,
        source_hash="c" * 64,
        manifest_hash="d" * 64,
        message_count=1,
        label="corrupted-membership",
    )
    db_session.add(bad_snapshot)
    db_session.flush()
    db_session.add(
        SnapshotMessageRevision(
            snapshot_id=bad_snapshot.id,
            message_id=lookup[204][0],
            revision_id=lookup[204][1],
        )
    )
    db_session.commit()

    client = _make_client(db_session)
    search_b = client.post(
        f"/api/corpora/{corpus_b.id}/archive-search",
        json={"query": "редкая", "mode": "phrase", "snapshot_id": bad_snapshot.id},
    )
    assert search_b.status_code == 200
    assert search_b.json()["hits"] == []
    assert search_b.json()["snapshot_message_count"] == 0

    facets_b = client.get(
        f"/api/corpora/{corpus_b.id}/archive-search/facets",
        params={"snapshot_id": bad_snapshot.id},
    )
    assert facets_b.status_code == 200
    assert facets_b.json()["conversations"] == []
    assert facets_b.json()["participants"] == []

    # Corpus A remains unaffected.
    search_a = client.post(
        f"/api/corpora/{corpus_a.id}/archive-search",
        json={"query": "редкая", "mode": "phrase", "snapshot_id": first_snapshot},
    )
    assert len(search_a.json()["hits"]) == 1


def test_foreign_participant_and_mismatched_revision_cannot_leak_or_inflate_counts(
    db_session: Session, tmp_path: Path
) -> None:
    corpus_a, corpus_b, _store, _rows, _first_snapshot, lookup = _build_204_corpus(
        db_session, tmp_path
    )
    private_b = Participant(
        corpus_id=corpus_b.id,
        display_name="Секретный Участник B",
        pseudonym="Участник B",
    )
    conv_a = Conversation(
        corpus_id=corpus_a.id,
        platform="telegram",
        source_namespace="test-iso",
        external_id="conv-iso",
        title="Изоляция",
    )
    snap_a = CorpusSnapshot(
        corpus_id=corpus_a.id,
        source_hash="e" * 64,
        manifest_hash="f" * 64,
        message_count=2,
        label="iso-test",
    )
    db_session.add_all([private_b, conv_a, snap_a])
    db_session.flush()

    ts = datetime(2025, 1, 3, 12, 0, tzinfo=UTC)
    # Message 1 in corpus A points to corpus B's participant.
    msg_foreign_sender = Message(
        conversation_id=conv_a.id,
        external_id="iso-1",
        sender_id=private_b.id,
        sent_at=ts,
        source_local_timestamp=ts.isoformat(),
        resolved_timestamp=ts,
        message_type="message",
        raw_metadata={"source_sender_name": "Локальное имя"},
    )
    # Message 2 in corpus A gets linked in snapshot to a revision belonging to another message.
    msg_bad_rev = Message(
        conversation_id=conv_a.id,
        external_id="iso-2",
        sender_id=None,
        sent_at=ts,
        source_local_timestamp=ts.isoformat(),
        resolved_timestamp=ts,
        message_type="message",
        raw_metadata={},
    )
    db_session.add_all([msg_foreign_sender, msg_bad_rev])
    db_session.flush()
    rev_ok = MessageRevision(
        message_id=msg_foreign_sender.id,
        revision_number=1,
        text="проверка изоляции отправителя",
        text_hash="1" * 64,
        language="ru",
    )
    db_session.add(rev_ok)
    db_session.flush()
    db_session.add_all(
        [
            SnapshotMessageRevision(
                snapshot_id=snap_a.id,
                message_id=msg_foreign_sender.id,
                revision_id=rev_ok.id,
            ),
            SnapshotMessageRevision(
                snapshot_id=snap_a.id,
                message_id=msg_bad_rev.id,
                revision_id=lookup[204][1],
            ),
        ]
    )
    db_session.commit()

    client = _make_client(db_session)
    res = client.post(
        f"/api/corpora/{corpus_a.id}/archive-search",
        json={"query": "изоляции", "mode": "phrase", "snapshot_id": snap_a.id},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["snapshot_message_count"] == 1
    assert len(body["hits"]) == 1
    hit = body["hits"][0]
    assert hit["sender_id"] is None
    assert hit["sender_identity_status"] == "unresolved"
    assert hit["sender_name"] == "Локальное имя"
    assert "Секретный Участник B" not in hit["sender_name"]

    # Facets and scoped revision count also exclude the mismatched-revision row.
    facets = client.get(
        f"/api/corpora/{corpus_a.id}/archive-search/facets",
        params={"snapshot_id": snap_a.id},
    ).json()
    assert facets["participants"] == []
    assert facets["conversations"][0]["message_count"] == 1
    assert ArchiveSearchService(db_session)._snapshot_revision_count(corpus_a.id, snap_a.id) == 1


def test_empty_corpus_still_validates_dates_and_utc_overflow_returns_422(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, empty_corpus, _store, _rows, first_snapshot, _lookup = _build_204_corpus(
        db_session, tmp_path
    )
    client = _make_client(db_session)

    # Empty corpus with blank query and inverted dates MUST return 422, not 200 unavailable.
    inv_empty = client.post(
        f"/api/corpora/{empty_corpus.id}/archive-search",
        json={
            "query": " ",
            "date_from": "2026-01-01T00:00:00Z",
            "date_to_exclusive": "2025-01-01T00:00:00Z",
        },
    )
    assert inv_empty.status_code == 422

    # Extreme min datetime with positive offset overflows UTC conversion -> clean 422, not 500.
    overflow = client.post(
        f"/api/corpora/{corpus.id}/archive-search",
        json={
            "query": "книга",
            "snapshot_id": first_snapshot,
            "date_from": "0001-01-01T00:00:00+01:00",
        },
    )
    assert overflow.status_code == 422


def test_preview_finds_partial_words_and_stores_nothing(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, other, _store, _rows, snapshot_id, lookup = _build_204_corpus(db_session, tmp_path)
    client = _make_client(db_session)
    url = f"/api/corpora/{corpus.id}/archive-search"
    payload = {"query": "редк", "limit": 5, "snapshot_id": snapshot_id, "preview": True}

    body = client.post(url, json=payload).json()
    assert [(hit["message_id"], hit["revision_id"]) for hit in body["hits"]] == [lookup[204]]
    assert body["trace_id"] is None

    many = client.post(url, json={**payload, "query": "обсуж"}).json()
    assert len(many["hits"]) == 5
    assert many["has_more"] is True
    assert many["next_cursor"] is None
    # 203 messages match; the preview stops early and says so.
    assert many["status"] == "partial"
    assert many["candidate_set_complete"] is False
    assert many["candidate_count"] <= 2 * archive_search.PREVIEW_CANDIDATE_CAP
    assert db_session.scalar(select(func.count()).select_from(RetrievalTrace)) == 0

    # The same results come first in the full search, which does store its trace.
    full = client.post(url, json={**payload, "query": "обсуж", "preview": False}).json()
    assert [h["message_id"] for h in full["hits"]] == [h["message_id"] for h in many["hits"]]
    assert db_session.scalar(select(func.count()).select_from(RetrievalTrace)) == 1

    paged = client.post(url, json={**payload, "cursor": full["next_cursor"]})
    assert paged.status_code == 422
    foreign = client.post(f"/api/corpora/{other.id}/archive-search", json=payload)
    assert foreign.status_code == 422


def test_pg_russian_lexeme_expansion_covers_fleeting_vowels_suppletives_and_codes() -> None:
    from prometheus_observatory.archive_search import _expand_pg_russian_lexemes, _tokens

    # Fleeting vowels, suppletives, and irregular Russian verb forms expand into GIN tsquery tokens
    for query, expected_form in (
        ("калибровка выборки", "выборок"),
        ("человек в чате", "людьми"),
        ("ребёнок на офлайн-встрече", "детьми"),
        ("сжечь лимит времени", "сожгли"),
        ("лёд на дороге", "льдом"),
    ):
        ts_tokens, ilike_terms = _expand_pg_russian_lexemes(query.split(), _tokens(query))
        assert expected_form in ts_tokens, (query, expected_form)
        # Single-letter Russian stopwords ('в', 'на') must NOT flood ILIKE terms on content queries
        assert "в" not in ilike_terms
        assert "на" not in ilike_terms

    # Hyphenated / punctuated code tokens preserve escaped ILIKE coverage alongside split ts_tokens
    ts_code, ilike_code = _expand_pg_russian_lexemes(["ERR-4092"], _tokens("ERR-4092"))
    assert "ERR-4092" in ilike_code
    assert "4092" in ts_code

    # Stopword-only queries fall back cleanly to ILIKE without crashing
    ts_sw, ilike_sw = _expand_pg_russian_lexemes(["да"], _tokens("да"))
    assert ts_sw == []
    assert "да" in ilike_sw
