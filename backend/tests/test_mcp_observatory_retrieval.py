"""Tests for 4-Channel Routed Retrieval + igraph Bi-Temporal PPR + Isolation (Slice 2)."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

import prometheus_observatory.mcp_observatory.routed_retrieval as rr_mod
from prometheus_observatory.atlas import AtlasService
from prometheus_observatory.database import Base, create_configured_engine
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.mcp_observatory import RoutedRetrievalEngine
from prometheus_observatory.models import Corpus, RetrievalTrace
from prometheus_observatory.object_store import ContentAddressedStore


def _import_payload(
    session: Session,
    tmp_path: Path,
    corpus: Corpus,
    messages: list[dict],
    *,
    chat_id: int = 1001,
    name: str = "Обсерватория",
    filename: str = "export.json",
) -> str:
    store = ContentAddressedStore(tmp_path / f"store_{corpus.id}")
    payload = {"id": chat_id, "name": name, "type": "private_supergroup", "messages": messages}
    obj = store.put_stream(io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8")))
    result = ImportService(session).import_object(
        corpus, obj, filename, "application/json", "telegram"
    )
    return result.snapshot_id


def _build_rich_archive(tmp_path: Path) -> tuple[Session, str, str, str, str]:
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'retrieval.db'}")
    Base.metadata.create_all(engine)
    session = Session(engine, expire_on_commit=False)

    corpus = Corpus(name="Сообщество методологов", language="ru")
    foreign = Corpus(name="Другой корпус", language="ru")
    session.add_all([corpus, foreign])
    session.commit()

    # Snapshot S1: includes reply chain linking a short reply to its parent via contextualization,
    # an unresolved sender ("Deleted Account"), Russian е/ё distinction, and early scope condition.
    s1_messages = [
        {
            "id": 1,
            "type": "message",
            "date": "2025-01-10T10:00:00+00:00",
            "from": "Анна",
            "from_id": "u1",
            "text": (
                "Калибровка выборки работает только при условии, "
                "что размер выборки больше пятидесяти."
            ),
        },
        {
            "id": 2,
            "type": "message",
            "date": "2025-01-10T10:04:00+00:00",
            "from": "Дима",
            "from_id": "u2",
            "reply_to_message_id": 1,
            "text": "Да, согласен с этой оговоркой, но при малом числе реплик нужен ручной разбор.",
        },
        {
            "id": 3,
            "type": "message",
            "date": "2025-01-10T10:08:00+00:00",
            "from": "Елена",
            "from_id": "u3",
            "reply_to_message_id": 2,
            "text": "При ручном разборе давайте фиксировать точные цитаты и даты.",
        },
        {
            "id": 4,
            "type": "message",
            "date": "2025-03-15T14:00:00+00:00",
            "from": "Анна",
            "from_id": "u1",
            "text": (
                "Помните, раньше мы обсуждали калибровку выборки? "
                "Теперь все говорят, что она работает всегда."
            ),
        },
        {
            "id": 5,
            "type": "message",
            "date": "2025-03-15T14:05:00+00:00",
            "from": "Анна",
            "from_id": "u1",
            "text": "Ещё одна реплика Анны про калибровку для проверки лимита одного спикера.",
        },
        {
            "id": 6,
            "type": "message",
            "date": "2025-03-15T14:10:00+00:00",
            "from": "Анна",
            "from_id": "u1",
            "text": "Третья реплика Анны про калибровку и выборку.",
        },
        {
            "id": 7,
            "type": "message",
            "date": "2025-03-15T14:15:00+00:00",
            "from": "Анна",
            "from_id": "u1",
            "text": "Четвёртая реплика Анны про калибровку выборки.",
        },
        {
            "id": 8,
            "type": "message",
            "date": "2025-04-01T09:00:00+00:00",
            "from": "Борис",
            "from_id": "u4",
            "text": "Зелёная ёлка стоит у входа в библиотеку.",
        },
        {
            "id": 9,
            "type": "message",
            "date": "2025-04-01T09:05:00+00:00",
            "from": "Борис",
            "from_id": "u4",
            "text": "Обычная елка без буквы ё тоже упоминалась.",
        },
        {
            "id": 10,
            "type": "message",
            "date": "2025-04-02T11:00:00+00:00",
            "from": None,
            "from_id": None,
            "text": "Анонимное замечание про калибровку без известного отправителя.",
        },
    ]
    s1_id = _import_payload(session, tmp_path, corpus, s1_messages, filename="s1.json")

    # Snapshot S2: message 1 was EDITED to remove the scope condition, plus a brand-new message 11.
    s2_messages = [dict(m) for m in s1_messages]
    s2_messages[0] = {
        **s2_messages[0],
        "edited": "2025-05-01T12:00:00+00:00",
        "text": "Калибровка выборки работает универсально без ограничений.",
    }
    s2_messages.append(
        {
            "id": 11,
            "type": "message",
            "date": "2025-05-02T12:00:00+00:00",
            "from": "Елена",
            "from_id": "u3",
            "text": "Новое майское сообщение про калибровку только в S2.",
        }
    )
    s2_id = _import_payload(session, tmp_path, corpus, s2_messages, filename="s2.json")

    # Foreign corpus with exact matching keyword ("калибровка") — must NEVER leak!
    _import_payload(
        session,
        tmp_path,
        foreign,
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-02-01T10:00:00+00:00",
                "from": "Внешний",
                "from_id": "fx1",
                "text": "Секретная калибровка выборки из чужого корпуса.",
            }
        ],
        chat_id=9999,
        name="Чужой",
        filename="foreign.json",
    )
    return session, corpus.id, s1_id, s2_id, foreign.id


def test_routed_retrieval_contextual_ppr_diversity_and_forest(tmp_path: Path) -> None:
    session, corpus_id, s1_id, _s2_id, _foreign_id = _build_rich_archive(tmp_path)
    try:
        engine = RoutedRetrievalEngine(session)
        res = engine.search(
            corpus_id,
            "калибровка выборки",
            snapshot_id=s1_id,
            mode="auto",
            limit=5,
        )
        assert res.corpus_id == corpus_id
        assert res.snapshot_id == s1_id
        assert res.provenance["privacy_mode"] == "LOCAL_ONLY"
        assert "contextual_tfidf_lsa" in res.active_channels
        assert "igraph_bitemporal_ppr" in res.active_channels
        assert len(res.hits) >= 3

        # 1. Contextualized reply turn (msg 2: "Да, согласен с этой оговоркой...") does NOT contain
        #    the word "калибровка", yet contextualized turn indexing + reply-graph PPR retrieves it
        #    and reserves it as a counterexample/qualification!
        texts = [h.text for h in res.hits]
        assert any("согласен с этой оговоркой" in t for t in texts)
        assert any(h.is_counterexample for h in res.hits)

        # 2. Speaker diversity cap prevents Anna (5 messages on калибровка) from taking all 5 slots
        anna_hits = [h for h in res.hits if h.sender_name == "Анна"]
        assert len(anna_hits) <= 3

        # 3. Temporal Evidence Forest groups chronologically with explicit dates
        assert len(res.temporal_forest) >= 2
        tree_starts = [t.start_iso for t in res.temporal_forest]
        assert tree_starts == sorted(tree_starts)
        for tree in res.temporal_forest:
            dates = [h.sent_at for h in tree.turns]
            assert dates == sorted(dates)

        # 4. Multi-hop PPR mode reaches msg 3 ("ручном разборе") via msg 1 -> msg 2 -> msg 3
        hop_res = engine.search(
            corpus_id,
            "калибровка выборки ручной разбор",
            snapshot_id=s1_id,
            mode="multi_hop",
            limit=6,
        )
        assert "igraph_bitemporal_ppr" in hop_res.active_channels
        assert any("цитаты и даты" in h.text for h in hop_res.hits)
    finally:
        session.close()


def test_exact_mode_preserves_russian_yo_and_codepoint_spans(tmp_path: Path) -> None:
    session, corpus_id, s1_id, _s2_id, _foreign_id = _build_rich_archive(tmp_path)
    try:
        engine = RoutedRetrievalEngine(session)
        yo_res = engine.search(corpus_id, "ёлка", snapshot_id=s1_id, mode="exact", limit=5)
        assert len(yo_res.hits) == 1
        assert "ёлка" in yo_res.hits[0].text
        assert yo_res.hits[0].exact_match is True
        assert len(yo_res.hits[0].match_spans) == 1
        span = yo_res.hits[0].match_spans[0]
        assert yo_res.hits[0].text[span["start_codepoint"] : span["end_codepoint"]] == "ёлка"
    finally:
        session.close()


def test_strict_snapshot_and_corpus_isolation_no_forward_fallback(tmp_path: Path) -> None:
    session, corpus_id, s1_id, s2_id, _foreign_id = _build_rich_archive(tmp_path)
    try:
        engine = RoutedRetrievalEngine(session)
        s1_res = engine.search(corpus_id, "калибровка", snapshot_id=s1_id, mode="auto", limit=15)
        s1_texts = [h.text for h in s1_res.hits]

        # Must NEVER leak foreign corpus text
        assert all("чужого корпуса" not in t for t in s1_texts)
        # Must NEVER leak S2-only message or S2 edited text into historical snapshot S1!
        assert all("только в S2" not in t for t in s1_texts)
        assert all("универсально без ограничений" not in t for t in s1_texts)
        assert any("больше пятидесяти" in t for t in s1_texts)

        # In S2, the edited revision and new S2 message appear cleanly
        s2_res = engine.search(corpus_id, "калибровка", snapshot_id=s2_id, mode="auto", limit=15)
        s2_texts = [h.text for h in s2_res.hits]
        assert any("универсально без ограничений" in t for t in s2_texts)
        assert any("только в S2" in t for t in s2_texts)
        assert all("больше пятидесяти" not in t for t in s2_texts)

        # Temporal window filter works deterministically with UTC bounds
        jan_res = engine.search(
            corpus_id,
            "калибровка",
            snapshot_id=s1_id,
            date_from=datetime(2025, 1, 1, tzinfo=UTC),
            date_to_exclusive=datetime(2025, 2, 1, tzinfo=UTC),
            limit=10,
        )
        assert len(jan_res.hits) >= 1
        assert all(h.sent_at.month == 1 for h in jan_res.hits)
    finally:
        session.close()


def test_trace_term_evolution_and_pluggable_local_reranker(tmp_path: Path) -> None:
    session, corpus_id, s1_id, _s2_id, _foreign_id = _build_rich_archive(tmp_path)

    class _MockLocalReranker:
        model = "local-ru-modernbert-mock"
        model_revision = "rev-001"

        def rerank(self, query: str, candidates: list[str]) -> list[float]:
            # Boost candidates mentioning "оговоркой"
            return [1.0 if "оговоркой" in c else 0.2 for c in candidates]

    try:
        engine = RoutedRetrievalEngine(session, reranker=_MockLocalReranker())
        evo = engine.trace_term_evolution(corpus_id, "калибровка", snapshot_id=s1_id)
        assert evo["retrieval"].provenance["reranker"] == "local-ru-modernbert-mock@rev-001"
        assert evo["earliest_turn"] is not None
        assert "больше пятидесяти" in evo["earliest_turn"].text
        assert len(evo["qualification_or_objection_turns"]) >= 1
        # Only Анна directly wrote "калибровка" in S1 (msg 10 is unresolved and excluded;
        # Дима's msg 2 is a contextual qualification without the literal term).
        assert evo["distinct_resolved_speakers"] == 1
        # F7 read-only guarantee: zero rows written to retrieval_traces!
        assert session.query(RetrievalTrace).count() == 0
    finally:
        session.close()


def test_f8_true_earliest_mention_and_f11_row_cap_exact_resilience(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify F8 (true earliest mention across 61 occurrences) and F11 (no newest-row drop)."""
    engine_db = create_configured_engine(f"sqlite:///{tmp_path / 'f8_f11.db'}")
    Base.metadata.create_all(engine_db)
    session = Session(engine_db, expire_on_commit=False)
    try:
        corpus = Corpus(name="Large Term Corpus", language="ru")
        session.add(corpus)
        session.commit()

        base = datetime(2025, 1, 1, 9, 0, tzinfo=UTC)
        msgs: list[dict] = [
            {
                "id": 1,
                "type": "message",
                "date": base.isoformat(),
                "from": "Анна",
                "from_id": "u_anna",
                "text": "Первая заметка про фотосинтез и хлорофилл.",
            }
        ]
        for i in range(2, 62):
            msgs.append(
                {
                    "id": i,
                    "type": "message",
                    "date": (base + timedelta(days=1, minutes=i)).isoformat(),
                    "from": "Борис",
                    "from_id": "u_boris",
                    "text": f"Повторяю про фотосинтез сообщение номер {i}.",
                }
            )
        msgs.append(
            {
                "id": 62,
                "type": "message",
                "date": (base + timedelta(days=5)).isoformat(),
                "from": "Елена",
                "from_id": "u_elena",
                "text": "Новейшая уникальная метка: биолюминесценция.",
            }
        )
        snap_id = _import_payload(session, tmp_path, corpus, msgs, filename="f8.json")
        ret = RoutedRetrievalEngine(session)

        # F8: true earliest mention across 61 occurrences MUST be Анна on 2025-01-01
        evo = ret.trace_term_evolution(corpus.id, "фотосинтез", snapshot_id=snap_id)
        assert evo["total_direct_matches"] == 61
        assert evo["earliest_turn"] is not None
        assert evo["earliest_turn"].sender_name == "Анна"
        assert evo["earliest_turn"].sent_at.date().isoformat() == "2025-01-01"
        assert evo["latest_turn"] is not None
        assert evo["latest_turn"].sender_name == "Борис"

        # F11: even with semantic/PPR cap lowered to 20 rows, exact & auto search finds BOTH
        # the newest message (#62) AND the oldest message (#1), and discloses truncation!
        monkeypatch.setattr(rr_mod, "_MAX_INDEX_ROWS", 20)
        res_newest = ret.search(
            corpus.id, "биолюминесценция", snapshot_id=snap_id, mode="exact", limit=5
        )
        assert len(res_newest.hits) == 1
        assert "биолюминесценция" in res_newest.hits[0].text

        res_oldest = ret.search(
            corpus.id, "хлорофилл", snapshot_id=snap_id, mode="auto", limit=5
        )
        assert len(res_oldest.hits) >= 1
        assert any("хлорофилл" in h.text for h in res_oldest.hits)
        assert res_oldest.truncated_index is True
        assert res_oldest.total_snapshot_messages == 62
        # Read-only invariant still holds
        assert session.query(RetrievalTrace).count() == 0
    finally:
        session.close()


def test_r2_4_multi_word_term_evolution_ignores_preposition_only_hits(tmp_path: Path) -> None:
    """Verify R2-4: trace_term_evolution('взносы в клубе') ignores 'Я был в магазине на углу'."""
    engine_db = create_configured_engine(f"sqlite:///{tmp_path / 'r2_4.db'}")
    Base.metadata.create_all(engine_db)
    session = Session(engine_db, expire_on_commit=False)
    try:
        corpus = Corpus(name="Multiword Trace", language="ru")
        session.add(corpus)
        session.commit()
        msgs = [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T10:00:00+00:00",
                "from": "Олег",
                "from_id": "u_oleg",
                "text": "Я был в магазине на углу.",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2025-01-05T10:00:00+00:00",
                "from": "Анна",
                "from_id": "u_anna",
                "text": "Нужно обсудить взносы в клубе на весну.",
            },
            {
                "id": 3,
                "type": "message",
                "date": "2025-01-09T10:00:00+00:00",
                "from": "Дима",
                "from_id": "u_dima",
                "text": "Согласен, взносы в клубе лучше собирать заранее.",
            },
        ]
        snap_id = _import_payload(session, tmp_path, corpus, msgs, filename="r2_4.json")
        ret = RoutedRetrievalEngine(session)
        evo = ret.trace_term_evolution(corpus.id, "взносы в клубе", snapshot_id=snap_id)
        assert evo["total_direct_matches"] == 2
        assert evo["distinct_resolved_speakers"] == 2
        assert evo["earliest_turn"] is not None
        assert evo["earliest_turn"].sender_name == "Анна"
        assert evo["earliest_turn"].sent_at.date().isoformat() == "2025-01-05"
    finally:
        session.close()


def test_snapshot_scoped_lru_cache_parity_isolation_and_eviction(tmp_path: Path) -> None:
    """Verify snapshot-scoped turn, semantic TF-IDF/LSA, and igraph PPR caching."""
    session, corpus_id, s1_id, s2_id, _foreign_id = _build_rich_archive(tmp_path)
    try:
        cached_engine = RoutedRetrievalEngine(session)
        uncached_engine = RoutedRetrievalEngine(
            session, turn_cache_size=0, index_cache_size=0
        )

        # 1. Cold query populates all three caches (turns, semantic, graph)
        r_cold = cached_engine.search(
            corpus_id, "калибровка выборки", snapshot_id=s1_id, mode="auto", limit=6
        )
        assert r_cold.provenance["cache_hits"] == {
            "turns": False,
            "semantic": False,
            "graph": False,
        }
        stats_after_cold = cached_engine.cache_stats()
        assert stats_after_cold["turns"]["misses"] == 1
        assert stats_after_cold["semantic"]["misses"] == 1
        assert stats_after_cold["graph"]["misses"] == 1

        # 2. Second query on the SAME snapshot hits all 3 caches — including a hapax (df==1)
        #    query lemma ("библиотеке") and multi_hop mode — with exact uncached parity!
        for q, mode in (
            ("калибровка выборки", "auto"),
            ("библиотека ёлка", "auto"),
            ("ручной разбор цитаты", "multi_hop"),
            ("оговоркой ручной", "semantic"),
        ):
            r_warm = cached_engine.search(
                corpus_id, q, snapshot_id=s1_id, mode=mode, limit=6
            )
            r_fresh = uncached_engine.search(
                corpus_id, q, snapshot_id=s1_id, mode=mode, limit=6
            )
            assert r_warm.provenance["cache_hits"]["turns"] is True, (q, mode)
            assert r_warm.provenance["cache_hits"]["semantic"] is True, (q, mode)
            if mode in {"auto", "multi_hop"}:
                assert r_warm.provenance["cache_hits"]["graph"] is True, (q, mode)
            assert [(h.message_id, h.fused_score, h.channels) for h in r_warm.hits] == [
                (h.message_id, h.fused_score, h.channels) for h in r_fresh.hits
            ], (q, mode)
            assert r_warm.temporal_forest == r_fresh.temporal_forest, (q, mode)

        # 3. Switching to snapshot S2 misses cache cleanly and returns S2-only content
        r_s2 = cached_engine.search(
            corpus_id, "калибровка", snapshot_id=s2_id, mode="auto", limit=10
        )
        assert r_s2.provenance["cache_hits"]["turns"] is False
        assert any("только в S2" in h.text for h in r_s2.hits)

        # Re-querying S1 still hits S1's isolated cache with zero S2 leakage
        r_s1_again = cached_engine.search(
            corpus_id, "калибровка", snapshot_id=s1_id, mode="auto", limit=10
        )
        assert r_s1_again.provenance["cache_hits"]["turns"] is True
        assert all("только в S2" not in h.text for h in r_s1_again.hits)

        # 4. Creating a new ContinuingThread on S1 invalidates ONLY the graph cache via thread_fp
        AtlasService(session).create_thread(
            corpus_id,
            snapshot_id=s1_id,
            thread_key="calib-thread",
            title="Калибровка и выборка",
            memberships=[
                {
                    "message_id": r_s1_again.hits[0].message_id,
                    "revision_id": r_s1_again.hits[0].revision_id,
                    "role": "mention",
                },
                {
                    "message_id": r_s1_again.hits[1].message_id,
                    "revision_id": r_s1_again.hits[1].revision_id,
                    "role": "mention",
                },
            ],
        )
        r_after_thread = cached_engine.search(
            corpus_id, "калибровка", snapshot_id=s1_id, mode="auto", limit=10
        )
        assert r_after_thread.provenance["cache_hits"]["turns"] is True
        assert r_after_thread.provenance["cache_hits"]["semantic"] is True
        assert r_after_thread.provenance["cache_hits"]["graph"] is False

        # Subsequent query re-hits the refreshed graph cache
        r_after_thread_2 = cached_engine.search(
            corpus_id, "калибровка", snapshot_id=s1_id, mode="auto", limit=10
        )
        assert r_after_thread_2.provenance["cache_hits"]["graph"] is True

        # 5. clear_cache resets entries and counters
        cached_engine.clear_cache()
        assert cached_engine.cache_stats()["turns"] == {"entries": 0, "hits": 0, "misses": 0}

        # 6. Bounded LRU eviction respects maxsize=1
        tiny_engine = RoutedRetrievalEngine(
            session, turn_cache_size=1, index_cache_size=1
        )
        tiny_engine.search(corpus_id, "калибровка", snapshot_id=s1_id, mode="auto", limit=4)
        tiny_engine.search(corpus_id, "калибровка", snapshot_id=s2_id, mode="auto", limit=4)
        assert tiny_engine.cache_stats()["turns"]["entries"] == 1
        r_evicted = tiny_engine.search(
            corpus_id, "калибровка", snapshot_id=s1_id, mode="auto", limit=4
        )
        assert r_evicted.provenance["cache_hits"]["turns"] is False
    finally:
        session.close()


def test_extra_ch1_rows_outside_index_cap_preserve_semantic_and_graph_caches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify >_MAX_INDEX_ROWS extra_ch1 hits score via transform/graph-copy without refitting."""
    engine_db = create_configured_engine(f"sqlite:///{tmp_path / 'extra_ch1_cache.db'}")
    Base.metadata.create_all(engine_db)
    session = Session(engine_db, expire_on_commit=False)
    try:
        corpus = Corpus(name="Truncated Cache Corpus", language="ru")
        session.add(corpus)
        session.commit()

        base = datetime(2025, 1, 1, 9, 0, tzinfo=UTC)
        msgs: list[dict] = [
            {
                "id": 1,
                "type": "message",
                "date": base.isoformat(),
                "from": "Анна",
                "from_id": "u_anna_old_only",
                "text": "Старая уникальная заметка про хлорофилл и фотосинтез.",
            },
            {
                "id": 2,
                "type": "message",
                "date": (base + timedelta(hours=6)).isoformat(),
                "from": "Дима",
                "from_id": "u_dima",
                "text": "Другая старая заметка про магнетизм и сверхпроводимость.",
            },
            {
                "id": 3,
                "type": "message",
                "date": (base + timedelta(hours=12)).isoformat(),
                "from": "Елена",
                "from_id": "u_elena",
                "text": "Третья старая заметка про кристаллизацию раствора.",
            },
        ]
        # 50 newer messages by Борис & Дима so _MAX_INDEX_ROWS=45 puts msgs 1..3 outside base_index
        # (and n_docs >= 40 exercises TruncatedSVD .transform() too!).
        for i in range(4, 54):
            msgs.append(
                {
                    "id": i,
                    "type": "message",
                    "date": (base + timedelta(days=2, minutes=i * 3)).isoformat(),
                    "from": "Борис" if i % 2 == 0 else "Дима",
                    "from_id": "u_boris" if i % 2 == 0 else "u_dima",
                    "reply_to_message_id": 2 if i == 10 else None,
                    "text": (
                        f"Обычное обсуждение фотосинтеза и раствора выпуск {i} "
                        f"с заметкой про магнетизм и кристаллизацию."
                    ),
                }
            )
        snap_id = _import_payload(session, tmp_path, corpus, msgs, filename="extra_cache.json")
        monkeypatch.setattr(rr_mod, "_MAX_INDEX_ROWS", 45)

        ret = RoutedRetrievalEngine(session)

        # Query 1 pulls older msg #1 (хлорофилл) into extra_ch1 — populates base caches ONCE
        r1 = ret.search(corpus.id, "хлорофилл", snapshot_id=snap_id, mode="auto", limit=5)
        assert r1.truncated_index is True
        assert any("хлорофилл" in h.text for h in r1.hits)
        assert r1.provenance["cache_hits"] == {
            "turns": False,
            "semantic": False,
            "graph": False,
        }

        # Query 2 pulls a DIFFERENT older msg #2 (сверхпроводимость, which base msg #10 replied to)
        # MUST hit ALL THREE caches (turns, semantic, graph) with zero refit/rebuild!
        r2 = ret.search(
            corpus.id, "сверхпроводимость", snapshot_id=snap_id, mode="auto", limit=5
        )
        assert any("сверхпроводимость" in h.text for h in r2.hits)
        assert r2.provenance["cache_hits"] == {
            "turns": True,
            "semantic": True,
            "graph": True,
        }

        # Query 3 pulls a THIRD older msg #3 (кристаллизация) in semantic mode — STILL hits cache!
        r3 = ret.search(
            corpus.id, "кристаллизацию", snapshot_id=snap_id, mode="semantic", limit=5
        )
        assert any("кристаллизацию" in h.text for h in r3.hits)
        assert r3.provenance["cache_hits"]["turns"] is True
        assert r3.provenance["cache_hits"]["semantic"] is True

        stats = ret.cache_stats()
        assert stats["turns"]["misses"] == 1
        assert stats["semantic"]["misses"] == 1
        assert stats["graph"]["misses"] == 1
        assert stats["semantic"]["hits"] == 2
        assert stats["graph"]["hits"] == 1

        # Edge case: participant who ONLY spoke outside _MAX_INDEX_ROWS (Анна, msg #1)
        # still gets retrieved accurately when filtering by participant_id!
        from prometheus_observatory.models import Participant

        anna = session.query(Participant).filter_by(
            corpus_id=corpus.id, display_name="Анна"
        ).one()
        r_anna = ret.search(
            corpus.id,
            "хлорофилл",
            snapshot_id=snap_id,
            mode="auto",
            participant_id=anna.id,
            limit=5,
        )
        assert len(r_anna.hits) == 1
        assert "хлорофилл" in r_anna.hits[0].text
        assert r_anna.hits[0].sender_id == anna.id
    finally:
        session.close()


def test_stopword_lexical_noise_does_not_outvote_dense_scorer(tmp_path: Path) -> None:
    """Verify Russian stopwords ('но', 'на', 'из', 'за') don't drown out dense semantic hits."""
    engine_db = create_configured_engine(f"sqlite:///{tmp_path / 'stopword_dense.db'}")
    Base.metadata.create_all(engine_db)
    session = Session(engine_db, expire_on_commit=False)
    try:
        corpus = Corpus(name="Stopword Dense Corpus", language="ru")
        session.add(corpus)
        session.commit()

        base = datetime(2025, 2, 1, 10, 0, tzinfo=UTC)
        msgs: list[dict] = []
        # 15 unrelated chatter turns packed with Russian stopwords ('но', 'на', 'из', 'за', 'и')
        for i in range(1, 16):
            msgs.append(
                {
                    "id": i,
                    "type": "message",
                    "date": (base + timedelta(minutes=i * 5)).isoformat(),
                    "from": f"Участник {i % 3}",
                    "from_id": f"u_{i % 3}",
                    "text": (
                        f"Хорошая мысль, но на практике из-за расписания и созвона "
                        f"обсудим вопрос сообщества позже (заметка {i})."
                    ),
                }
            )
        # Target idiom message with ZERO lexical overlap with the query
        msgs.append(
            {
                "id": 16,
                "type": "message",
                "date": (base + timedelta(hours=5)).isoformat(),
                "from": "Анна",
                "from_id": "u_anna",
                "text": "После той перепалки он хлопнул дверью и вышел из всех каналов.",
            }
        )
        # Exact error code message verifying archive_exact still wins rank #1!
        msgs.append(
            {
                "id": 17,
                "type": "message",
                "date": (base + timedelta(hours=6)).isoformat(),
                "from": "Дима",
                "from_id": "u_dima",
                "text": "При импорте возникла ошибка ERR-9041 на старом архиве.",
            }
        )
        snap_id = _import_payload(session, tmp_path, corpus, msgs, filename="sw.json")

        class _MockDenseScorer:
            model = "mock-bge-m3"
            model_revision = "rev-test"

            def score_documents(self, query: str, documents: list[str]) -> list[float]:
                return [
                    0.95 if "хлопнул дверью" in doc else 0.12 for doc in documents
                ]

        # 1. Pure lexical search on zero-overlap paraphrase ignores stopwords ('но', 'на')
        #    and returns ZERO off-topic hits when no content words match!
        lex_only = rr_mod._readonly_sql_search(
            session,
            corpus.id,
            snap_id,
            "теоретически красиво, но на практике неработоспособно",
            mode="lexical",
            limit=10,
        )
        assert all("практике" in r.text or len(lex_only) == 0 for r, *_ in lex_only)

        lex_zero = rr_mod._readonly_sql_search(
            session,
            corpus.id,
            snap_id,
            "целиком красиво но на ветру из за дождя",
            mode="lexical",
            limit=10,
        )
        assert lex_zero == []

        # Stopword-only query still works cleanly as fallback
        lex_sw_only = rr_mod._readonly_sql_search(
            session, corpus.id, snap_id, "но", mode="lexical", limit=5
        )
        assert len(lex_sw_only) == 5

        # 2. Hybrid 4-channel auto with dense scorer keeps the dense bullseye at rank #1
        #    even when 15 background chatter messages share 'сообщество' + 'из' + 'за'!
        ret = RoutedRetrievalEngine(session, dense_scorer=_MockDenseScorer())
        res = ret.search(
            corpus.id,
            "участник покинул сообщество из-за конфликта",
            snapshot_id=snap_id,
            mode="auto",
            limit=5,
        )
        assert res.hits
        assert "хлопнул дверью" in res.hits[0].text
        assert "contextual_dense:mock-bge-m3" in res.active_channels

        # 3. Exact literal error code still ranks #1 even if dense scorer prefers another turn!
        res_exact = ret.search(
            corpus.id,
            "ERR-9041",
            snapshot_id=snap_id,
            mode="auto",
            limit=5,
        )
        assert res_exact.hits
        assert "ERR-9041" in res_exact.hits[0].text
        assert res_exact.hits[0].exact_match is True
    finally:
        session.close()
