from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.api import router
from prometheus_observatory.database import get_session
from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import (
    Corpus,
    EvidenceSet,
    InterpretationRevision,
    Message,
    Participant,
    SavedInvestigation,
    SnapshotMessageRevision,
)
from prometheus_observatory.object_store import ContentAddressedStore

BASE_MESSAGE = {
    "id": 1,
    "type": "message",
    "date": "2025-01-01T09:00:00+00:00",
    "from": "Анна",
    "from_id": "user101",
    "text": "",
}


def _make_client(db_session: Session) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: db_session
    return TestClient(app)


def _ingest(
    db_session: Session,
    corpus: Corpus,
    store: ContentAddressedStore,
    messages: list[dict],
    filename: str = "chat.json",
) -> str:
    payload = {"id": "chat-inv", "name": "Исследовательский чат", "messages": messages}
    obj = store.put_stream(io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8")))
    result = ImportService(db_session).import_object(
        corpus, obj, filename, "application/json", "telegram"
    )
    return result.snapshot_id


def _lookup(db_session: Session, snapshot_id: str) -> dict[int, tuple[str, str]]:
    rows = db_session.execute(
        select(
            Message.external_id,
            Message.id,
            SnapshotMessageRevision.revision_id,
        )
        .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
        .where(SnapshotMessageRevision.snapshot_id == snapshot_id)
    ).all()
    return {int(ext): (mid, rid) for ext, mid, rid in rows}


def _build_fixture(
    db_session: Session, tmp_path: Path
) -> tuple[Corpus, Corpus, str, dict[int, tuple[str, str]], Participant, ContentAddressedStore]:
    corpus = Corpus(name="Основной архив", language="ru")
    other = Corpus(name="Чужой архив", language="ru")
    db_session.add_all([corpus, other])
    db_session.commit()

    store = ContentAddressedStore(tmp_path / "objects")
    base = dict(BASE_MESSAGE)
    messages = [
        dict(
            base,
            id=1,
            from_id="user101",
            **{"from": "Анна"},
            date="2025-01-01T09:00:00+00:00",
            text="📗 Редкая цитата. Ёлка помогает проверить границы.",
        ),
        dict(
            base,
            id=2,
            from_id="user102",
            **{"from": "Борис"},
            date="2025-01-01T09:05:00+00:00",
            text="Исключение: в этом контексте вывод требует оговорки.",
        ),
    ]
    s1 = _ingest(db_session, corpus, store, messages)
    _ingest(db_session, other, store, [dict(base, id=9, text="Чужая реплика")])
    l1 = _lookup(db_session, s1)
    anna = db_session.scalar(
        select(Participant).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Анна"
        )
    )
    assert anna is not None
    return corpus, other, s1, l1, anna, store


def test_evidence_set_validates_scoped_anchors_astral_utf16_and_absent_search(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, s1, l1, _anna, _store = _build_fixture(db_session, tmp_path)
    m1_id, r1_id = l1[1]
    m2_id, r2_id = l1[2]
    client = _make_client(db_session)

    # '📗 Редкая цитата. Ёлка' -> 'Ёлка' is at codepoints [17, 21), UTF-16 [18, 22)
    yo_hash = hashlib.sha256("Ёлка".encode()).hexdigest()
    res = client.post(
        f"/api/corpora/{corpus.id}/evidence-sets",
        json={
            "snapshot_id": s1,
            "title": "Подтверждение и исключение",
            "selection_provenance": {"source": "archive-search", "query": "Ёлка"},
            "items": [
                {
                    "role": "support",
                    "message_id": m1_id,
                    "revision_id": r1_id,
                    "start_codepoint": 17,
                    "end_codepoint": 21,
                    "exact_text_hash": yo_hash,
                    "note": "Прямое подтверждение",
                },
                {
                    "role": "exception",
                    "message_id": m2_id,
                    "revision_id": r2_id,
                    "note": "Осложняющий пример",
                },
                {
                    "role": "absent_search",
                    "note": "Запрос 'отсутствующий термин' вернул 0 совпадений в полном снимке.",
                },
            ],
        },
    )
    assert res.status_code == 201
    body = res.json()
    assert len(body["items"]) == 3
    first = body["items"][0]
    assert first["exact_text"] == "Ёлка"
    assert first["start_codepoint"] == 17 and first["end_codepoint"] == 21
    assert first["start_utf16"] == 18 and first["end_utf16"] == 22
    assert first["exact_text_hash"] == yo_hash
    assert first["sender_name"] == "Анна"
    assert body["items"][1]["role"] == "exception"
    assert body["items"][2]["role"] == "absent_search"

    listed = client.get(f"/api/corpora/{corpus.id}/evidence-sets?snapshot_id={s1}")
    assert listed.status_code == 200
    assert len(listed.json()) == 1


def test_evidence_set_rejects_cross_corpus_stale_revision_partial_span_and_bad_hash(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, other, s1, l1, _anna, store = _build_fixture(db_session, tmp_path)
    m1_id, r1_id = l1[1]
    base = dict(BASE_MESSAGE)
    s2 = _ingest(
        db_session,
        corpus,
        store,
        [dict(base, id=1, date="2025-01-01T09:00:00+00:00", text="Отредактировано в S2")],
    )
    client = _make_client(db_session)

    # Cross-corpus snapshot rejected (404)
    assert (
        client.post(
            f"/api/corpora/{other.id}/evidence-sets",
            json={
                "snapshot_id": s1,
                "title": "Чужой снимок",
                "items": [{"role": "support", "message_id": m1_id, "revision_id": r1_id}],
            },
        ).status_code
        == 404
    )

    # Stale revision from S1 anchored under S2 rejected (409)
    stale = client.post(
        f"/api/corpora/{corpus.id}/evidence-sets",
        json={
            "snapshot_id": s2,
            "title": "Устаревшая ревизия",
            "items": [{"role": "support", "message_id": m1_id, "revision_id": r1_id}],
        },
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "revision_snapshot_mismatch"

    # Partial span rejected (422)
    assert (
        client.post(
            f"/api/corpora/{corpus.id}/evidence-sets",
            json={
                "snapshot_id": s1,
                "title": "Неполный span",
                "items": [
                    {
                        "role": "support",
                        "message_id": m1_id,
                        "revision_id": r1_id,
                        "start_codepoint": 0,
                    }
                ],
            },
        ).status_code
        == 422
    )

    # Bad exact_text_hash rejected (409)
    bad_hash = client.post(
        f"/api/corpora/{corpus.id}/evidence-sets",
        json={
            "snapshot_id": s1,
            "title": "Неверный хеш",
            "items": [
                {
                    "role": "support",
                    "message_id": m1_id,
                    "revision_id": r1_id,
                    "start_codepoint": 17,
                    "end_codepoint": 21,
                    "exact_text_hash": "0" * 64,
                }
            ],
        },
    )
    assert bad_hash.status_code == 409
    assert bad_hash.json()["detail"]["code"] == "span_hash_mismatch"


def test_comparison_kitagawa_simpsons_reversal_exact_rational_identity(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, s1, l1, _anna, _store = _build_fixture(db_session, tmp_path)
    client = _make_client(db_session)

    # Matches docs/plans/portrait-recheck/comparison.py exactly:
    # Early: (72/90 = 80%, 2/10 = 20%) -> pooled 74/100 = 74%
    # Late:  (9/10 = 90%, 27/90 = 30%) -> pooled 36/100 = 36%
    # Within = +10 pp, Composition = -48 pp, Total = -38 pp (Simpson direction reversal!)
    res = client.post(
        f"/api/corpora/{corpus.id}/comparisons",
        json={
            "snapshot_id": s1,
            "question": "Ухудшилась ли отзывчивость или изменился состав обсуждений?",
            "comparison_kind": "period_rates",
            "unit": "question",
            "before_label": "Ранний период",
            "after_label": "Поздний период",
            "before_strata": [
                {
                    "stratum_key": "direct",
                    "label": "Адресные вопросы",
                    "eligible": 90,
                    "confirmed": 72,
                    "unresolved": 0,
                    "evidence_message_ids": [l1[1][0]],
                },
                {
                    "stratum_key": "open",
                    "label": "Открытые реплики",
                    "eligible": 10,
                    "confirmed": 2,
                    "unresolved": 0,
                },
            ],
            "after_strata": [
                {
                    "stratum_key": "direct",
                    "label": "Адресные вопросы",
                    "eligible": 10,
                    "confirmed": 9,
                    "unresolved": 0,
                },
                {
                    "stratum_key": "open",
                    "label": "Открытые реплики",
                    "eligible": 90,
                    "confirmed": 27,
                    "unresolved": 0,
                    "evidence_message_ids": [l1[2][0]],
                },
            ],
        },
    )
    assert res.status_code == 201
    comp = res.json()["computed_result"]
    assert comp["status"] == "available"
    assert comp["pooled_before"] == "37/50"
    assert comp["pooled_after"] == "9/25"
    assert comp["total_change"] == "-19/50"
    assert comp["total_change_pp"] == -38.0

    kit = comp["kitagawa_decomposition"]
    assert kit["status"] == "available"
    assert kit["within_context_change"] == "1/10"
    assert kit["composition_change"] == "-12/25"
    assert kit["total_common_change"] == "-19/50"
    assert kit["within_context_change_pp"] == 10.0
    assert kit["composition_change_pp"] == -48.0
    assert kit["total_common_change_pp"] == -38.0
    assert kit["direction_reversal"] is True
    assert any("парадокс Симпсона" in lim for lim in res.json()["limitations"])


def test_comparison_empty_common_support_refuses_renormalization_and_reports_dropped_strata(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, s1, _l1, _anna, _store = _build_fixture(db_session, tmp_path)
    client = _make_client(db_session)

    res = client.post(
        f"/api/corpora/{corpus.id}/comparisons",
        json={
            "snapshot_id": s1,
            "question": "Сравнение непересекающихся контекстов",
            "comparison_kind": "contextual_slices",
            "unit": "question",
            "before_strata": [
                {"stratum_key": "context_a", "label": "Контекст A", "eligible": 20, "confirmed": 15}
            ],
            "after_strata": [
                {"stratum_key": "context_b", "label": "Контекст B", "eligible": 20, "confirmed": 10}
            ],
        },
    )
    assert res.status_code == 201
    kit = res.json()["computed_result"]["kitagawa_decomposition"]
    assert kit["status"] == "unavailable"
    assert kit["reason"] == "no_common_support"
    assert kit["common_strata"] == []
    assert kit["dropped_before_strata"] == ["context_a"]
    assert kit["dropped_after_strata"] == ["context_b"]
    assert kit["within_context_change"] is None
    assert kit["composition_change"] is None
    assert any("common support" in lim for lim in res.json()["limitations"])


def test_comparison_missingness_bounds_exact_interval_and_zero_denominator_unavailability(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, s1, l1, _anna, _store = _build_fixture(db_session, tmp_path)
    client = _make_client(db_session)

    # Matches docs/plans/portrait-recheck/comparison.py:
    # Earlier: 4 confirmed, 4 unresolved, 10 eligible -> [40%, 80%]
    # Later:   6 confirmed, 1 unresolved, 10 eligible -> [60%, 70%]
    # Difference bounds: [-20 pp, +30 pp], crosses zero!
    res = client.post(
        f"/api/corpora/{corpus.id}/comparisons",
        json={
            "snapshot_id": s1,
            "question": "Влияют ли спорные вопросы на вывод о росте доли ответов?",
            "comparison_kind": "period_rates",
            "unit": "question",
            "before_strata": [
                {
                    "stratum_key": "all",
                    "label": "Вопросы",
                    "eligible": 10,
                    "confirmed": 4,
                    "unresolved": 4,
                    "evidence_message_ids": [l1[1][0]],
                }
            ],
            "after_strata": [
                {
                    "stratum_key": "all",
                    "label": "Вопросы",
                    "eligible": 10,
                    "confirmed": 6,
                    "unresolved": 1,
                    "evidence_message_ids": [l1[2][0]],
                }
            ],
        },
    )
    assert res.status_code == 201
    bounds = res.json()["computed_result"]["missingness_bounds"]
    assert bounds["before_lower"] == "2/5"
    assert bounds["before_upper"] == "4/5"
    assert bounds["after_lower"] == "3/5"
    assert bounds["after_upper"] == "7/10"
    assert bounds["diff_lower"] == "-1/5"
    assert bounds["diff_upper"] == "3/10"
    assert bounds["diff_lower_pp"] == -20.0
    assert bounds["diff_upper_pp"] == 30.0
    assert bounds["crosses_zero"] is True
    assert bounds["direction_ambiguous"] is True
    assert bounds["decisive_unresolved_count"] == 5
    assert bounds["decisive_strata"][0]["period"] == "before"
    assert bounds["decisive_strata"][0]["max_rate_swing_pp"] == 40.0

    # Zero denominator returns explicit unavailable (not ZeroDivisionError or fabricated 0%)
    zero_res = client.post(
        f"/api/corpora/{corpus.id}/comparisons",
        json={
            "snapshot_id": s1,
            "question": "Нулевой знаменатель",
            "comparison_kind": "period_rates",
            "unit": "question",
            "before_strata": [
                {"stratum_key": "all", "label": "Вопросы", "eligible": 0, "confirmed": 0}
            ],
            "after_strata": [
                {"stratum_key": "all", "label": "Вопросы", "eligible": 4, "confirmed": 2}
            ],
        },
    )
    assert zero_res.status_code == 201
    assert zero_res.json()["computed_result"]["status"] == "unavailable"
    assert zero_res.json()["computed_result"]["missingness_bounds"] is None


def test_comparison_rejects_duplicate_strata_inconsistent_counts_and_foreign_message_ids(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, other, s1, _l1, _anna, _store = _build_fixture(db_session, tmp_path)
    other_msg = db_session.scalar(
        select(Message.id)
        .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
        .where(Message.external_id == "9")
    )
    assert other_msg is not None
    client = _make_client(db_session)

    # Duplicate stratum_key
    assert (
        client.post(
            f"/api/corpora/{corpus.id}/comparisons",
            json={
                "snapshot_id": s1,
                "question": "Дубликаты",
                "comparison_kind": "period_rates",
                "unit": "question",
                "before_strata": [
                    {"stratum_key": "dup", "label": "A", "eligible": 5, "confirmed": 2},
                    {"stratum_key": "dup", "label": "B", "eligible": 5, "confirmed": 3},
                ],
                "after_strata": [
                    {"stratum_key": "dup", "label": "A", "eligible": 5, "confirmed": 2}
                ],
            },
        ).status_code
        == 422
    )

    # confirmed + unresolved > eligible
    assert (
        client.post(
            f"/api/corpora/{corpus.id}/comparisons",
            json={
                "snapshot_id": s1,
                "question": "Несовместимые единицы",
                "comparison_kind": "period_rates",
                "unit": "question",
                "before_strata": [
                    {
                        "stratum_key": "all",
                        "label": "A",
                        "eligible": 5,
                        "confirmed": 4,
                        "unresolved": 2,
                    }
                ],
                "after_strata": [
                    {"stratum_key": "all", "label": "A", "eligible": 5, "confirmed": 2}
                ],
            },
        ).status_code
        == 422
    )

    # Foreign message id rejected (404)
    assert (
        client.post(
            f"/api/corpora/{corpus.id}/comparisons",
            json={
                "snapshot_id": s1,
                "question": "Чужое сообщение",
                "comparison_kind": "period_rates",
                "unit": "question",
                "before_strata": [
                    {
                        "stratum_key": "all",
                        "label": "A",
                        "eligible": 5,
                        "confirmed": 2,
                        "evidence_message_ids": [other_msg],
                    }
                ],
                "after_strata": [
                    {"stratum_key": "all", "label": "A", "eligible": 5, "confirmed": 2}
                ],
            },
        ).status_code
        == 404
    )


def _create_shared_finding(
    client: TestClient,
    corpus_id: str,
    s1: str,
    l1: dict[int, tuple[str, str]],
    anna: Participant,
    *,
    extra_deps: list[dict[str, str]] | None = None,
) -> tuple[dict, dict, dict]:
    ev = client.post(
        f"/api/corpora/{corpus_id}/evidence-sets",
        json={
            "snapshot_id": s1,
            "title": "Ключевые реплики по отзывчивости",
            "items": [
                {"role": "support", "message_id": l1[1][0], "revision_id": l1[1][1]},
                {"role": "exception", "message_id": l1[2][0], "revision_id": l1[2][1]},
            ],
            "consumed_dependencies": extra_deps or [],
        },
    ).json()
    cmp_art = client.post(
        f"/api/corpora/{corpus_id}/comparisons",
        json={
            "snapshot_id": s1,
            "evidence_set_id": ev["id"],
            "question": "Динамика ответов Анны и группы",
            "comparison_kind": "period_rates",
            "unit": "question",
            "before_strata": [
                {"stratum_key": "direct", "label": "Адресные", "eligible": 90, "confirmed": 72},
                {"stratum_key": "open", "label": "Открытые", "eligible": 10, "confirmed": 2},
            ],
            "after_strata": [
                {"stratum_key": "direct", "label": "Адресные", "eligible": 10, "confirmed": 9},
                {"stratum_key": "open", "label": "Открытые", "eligible": 90, "confirmed": 27},
            ],
        },
    ).json()
    interp = client.post(
        f"/api/corpora/{corpus_id}/interpretations",
        json={
            "interpretation_key": "resp-shift-1",
            "snapshot_id": s1,
            "evidence_set_id": ev["id"],
            "comparison_id": cmp_art["id"],
            "lens": "social",
            "subject_type": "group",
            "claim": "Общая доля ответов упала из-за сдвига состава, а не падения отзывчивости.",
            "scope_statement": "Все 200 вопросов снимка S1 в двух контекстах.",
            "alternative_explanation": "Возможное влияние неучтённых открытых реплик.",
            "next_question": "Что изменило соотношение адресных и открытых реплик?",
            "placements": [
                {"view_type": "group", "lens": "social"},
                {"view_type": "participant", "subject_id": anna.id, "lens": "social"},
            ],
        },
    ).json()
    return ev, cmp_art, interp


def test_shared_interpretation_updates_group_and_participant_views_atomically_on_supersede(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, s1, l1, anna, _store = _build_fixture(db_session, tmp_path)
    client = _make_client(db_session)
    ev, cmp_art, v1 = _create_shared_finding(client, corpus.id, s1, l1, anna)

    # Save investigation pinning v1 BEFORE superseding
    saved = client.post(
        f"/api/corpora/{corpus.id}/saved-investigations",
        json={
            "title": "Расследование сдвига отзывчивости",
            "question": "Почему упала общая доля ответов?",
            "pinned_snapshot_id": s1,
            "pinned_interpretation_revision_ids": [v1["revision"]["id"]],
            "scope": {"lens": "social", "participant_id": anna.id},
        },
    )
    assert saved.status_code == 201
    saved_id = saved.json()["id"]

    # Both Group and People live views serve v1
    g_before = client.get(f"/api/corpora/{corpus.id}/live-claims?view_type=group").json()
    p_before = client.get(
        f"/api/corpora/{corpus.id}/live-claims?view_type=participant&subject_id={anna.id}"
    ).json()
    assert g_before["items"][0]["revision"]["id"] == v1["revision"]["id"]
    assert p_before["items"][0]["revision"]["id"] == v1["revision"]["id"]

    # Supersede to v2 -> BOTH Group and People live views update atomically!
    v2_res = client.post(
        f"/api/corpora/{corpus.id}/interpretations/resp-shift-1/supersede",
        json={
            "predecessor_revision_id": v1["revision"]["id"],
            "claim": (
                "Уточнение v2: внутри сопоставимых контекстов отзывчивость выросла на +10 п.п."
            ),
            "scope_statement": "Общая область сравнения (2 контекста) снимка S1.",
            "status": "narrowed",
            "reviewer": "researcher-1",
        },
    )
    assert v2_res.status_code == 201
    v2 = v2_res.json()
    assert v2["revision"]["version"] == 2
    assert v2["revision"]["predecessor_id"] == v1["revision"]["id"]

    g_after = client.get(f"/api/corpora/{corpus.id}/live-claims?view_type=group").json()
    p_after = client.get(
        f"/api/corpora/{corpus.id}/live-claims?view_type=participant&subject_id={anna.id}"
    ).json()
    assert g_after["items"][0]["revision"]["id"] == v2["revision"]["id"]
    assert p_after["items"][0]["revision"]["id"] == v2["revision"]["id"]
    assert "Уточнение v2" in g_after["items"][0]["revision"]["claim"]
    assert "Уточнение v2" in p_after["items"][0]["revision"]["claim"]

    # Reopening SavedInvestigation replays EXACT pinned v1 unchanged while flagging live update.
    reopened = client.get(f"/api/corpora/{corpus.id}/saved-investigations/{saved_id}").json()
    assert reopened["pinned_revisions"][0]["revision"]["id"] == v1["revision"]["id"]
    assert reopened["pinned_revisions"][0]["revision"]["version"] == 1
    assert reopened["pinned_revisions"][0]["evidence_set"]["id"] == ev["id"]
    assert reopened["pinned_revisions"][0]["comparison"]["id"] == cmp_art["id"]
    assert reopened["live_claim_status_changed"] is True
    assert reopened["pinned_revisions"][0]["live_state"]["superseded_in_live"] is True
    latest_id = reopened["pinned_revisions"][0]["live_state"]["latest_revision_id"]
    assert latest_id == v2["revision"]["id"]


def test_concurrent_supersession_against_stale_predecessor_returns_409(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, s1, l1, anna, _store = _build_fixture(db_session, tmp_path)
    client = _make_client(db_session)
    _ev, _cmp, v1 = _create_shared_finding(client, corpus.id, s1, l1, anna)

    first = client.post(
        f"/api/corpora/{corpus.id}/interpretations/resp-shift-1/supersede",
        json={
            "predecessor_revision_id": v1["revision"]["id"],
            "claim": "Первая правка v2",
            "scope_statement": "Снимок S1",
        },
    )
    assert first.status_code == 201

    stale = client.post(
        f"/api/corpora/{corpus.id}/interpretations/resp-shift-1/supersede",
        json={
            "predecessor_revision_id": v1["revision"]["id"],
            "claim": "Конкурирующая правка против устаревшей v1",
            "scope_statement": "Снимок S1",
        },
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "concurrent_supersession_conflict"


def test_idempotency_key_replays_identical_request_and_conflicts_on_different_payload(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, s1, l1, anna, _store = _build_fixture(db_session, tmp_path)
    client = _make_client(db_session)
    ev, _cmp, v1 = _create_shared_finding(client, corpus.id, s1, l1, anna)

    payload = {
        "predecessor_revision_id": v1["revision"]["id"],
        "claim": "Повторяемая правка v2",
        "scope_statement": "Снимок S1",
        "idempotency_key": "idem-v2-key",
    }
    url = f"/api/corpora/{corpus.id}/interpretations/resp-shift-1/supersede"
    r1 = client.post(url, json=payload)
    r2 = client.post(url, json=payload)
    assert r1.status_code == 201 and r2.status_code == 201
    assert r1.json()["revision"]["id"] == r2.json()["revision"]["id"]

    # Reusing same idempotency_key with a DIFFERENT claim returns 409 conflict!
    conflict = client.post(
        f"/api/corpora/{corpus.id}/interpretations/resp-shift-1/supersede",
        json={**payload, "claim": "Другой текст с тем же idempotency_key"},
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "idempotency_key_conflict"

    # SavedInvestigation idempotency check
    save_payload = {
        "title": "Сохранённый разбор",
        "question": "Вопрос",
        "pinned_snapshot_id": s1,
        "pinned_interpretation_revision_ids": [v1["revision"]["id"]],
        "pinned_evidence_set_ids": [ev["id"]],
        "idempotency_key": "save-idem-1",
    }
    s_a = client.post(f"/api/corpora/{corpus.id}/saved-investigations", json=save_payload)
    s_b = client.post(f"/api/corpora/{corpus.id}/saved-investigations", json=save_payload)
    assert s_a.json()["id"] == s_b.json()["id"]
    s_bad = client.post(
        f"/api/corpora/{corpus.id}/saved-investigations",
        json={**save_payload, "title": "Другой заголовок"},
    )
    assert s_bad.status_code == 409


def test_challenge_flow_records_outcome_and_atomically_creates_narrowed_revision(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, s1, l1, anna, _store = _build_fixture(db_session, tmp_path)
    client = _make_client(db_session)
    ev, _cmp, v1 = _create_shared_finding(client, corpus.id, s1, l1, anna)

    ch_res = client.post(
        f"/api/corpora/{corpus.id}/interpretations/{v1['revision']['id']}/challenges",
        json={
            "outcome": "narrower_wording",
            "rationale": "Оговорка Бориса показывает, что эффект ограничен адресными вопросами.",
            "next_question": "Проверить открытые реплики отдельно.",
            "contrary_evidence_set_id": ev["id"],
            "reviewer": "reviewer-ru",
            "create_superseding_revision": True,
            "updated_claim": "Суженная формулировка: эффект подтверждён для адресных вопросов.",
            "updated_scope_statement": "Адресные вопросы снимка S1.",
        },
    )
    assert ch_res.status_code == 201
    ch = ch_res.json()
    assert ch["outcome"] == "narrower_wording"
    assert ch["resulting_revision_id"] is not None

    live = client.get(f"/api/corpora/{corpus.id}/live-claims?view_type=group").json()
    assert live["items"][0]["revision"]["id"] == ch["resulting_revision_id"]
    assert live["items"][0]["revision"]["status"] == "narrowed"


def test_atomic_dependency_invalidation_marks_group_and_people_pending_even_without_total_change(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, s1, l1, anna, _store = _build_fixture(db_session, tmp_path)
    client = _make_client(db_session)

    identity_dep_v1 = {
        "dependency_type": "participant_identity",
        "dependency_key": f"participant:{anna.id}",
        "version_hash": "1" * 64,
    }
    _ev, _cmp, v1 = _create_shared_finding(
        client, corpus.id, s1, l1, anna, extra_deps=[identity_dep_v1]
    )
    saved = client.post(
        f"/api/corpora/{corpus.id}/saved-investigations",
        json={
            "title": "Срез до правки авторства",
            "question": "Вопрос до правки",
            "pinned_snapshot_id": s1,
            "pinned_interpretation_revision_ids": [v1["revision"]["id"]],
        },
    ).json()

    # Identity correction swaps authorship with ZERO change to message counts!
    inv = client.post(
        f"/api/corpora/{corpus.id}/dependencies/invalidate",
        json={
            "dependency_type": "participant_identity",
            "dependency_key": f"participant:{anna.id}",
            "previous_version_hash": "1" * 64,
            "new_version_hash": "2" * 64,
            "reason": (
                "Исправлено сопоставление псевдонимов Анны (общее число сообщений не менялось)."
            ),
            "actor": "curator",
        },
    )
    assert inv.status_code == 201
    assert inv.json()["affected_placement_count"] == 2

    # BOTH Group and People live views immediately show pending_review!
    g_live = client.get(f"/api/corpora/{corpus.id}/live-claims?view_type=group").json()
    p_live = client.get(
        f"/api/corpora/{corpus.id}/live-claims?view_type=participant&subject_id={anna.id}"
    ).json()
    assert g_live["items"][0]["live_status"] == "pending_review"
    assert p_live["items"][0]["live_status"] == "pending_review"
    assert "псевдонимов Анны" in g_live["items"][0]["invalidation_reason"]

    # SavedInvestigation still replays pinned v1 unchanged while flagging live pending_review!
    reopened = client.get(f"/api/corpora/{corpus.id}/saved-investigations/{saved['id']}").json()
    assert reopened["pinned_revisions"][0]["revision"]["id"] == v1["revision"]["id"]
    assert reopened["live_claim_status_changed"] is True
    assert reopened["pinned_revisions"][0]["live_state"]["pending_review_in_live"] is True

    # Re-confirming via a fresh evidence set + superseding revision with version_hash '2'*64
    # restores BOTH live views to 'current'!
    ev_v2 = client.post(
        f"/api/corpora/{corpus.id}/evidence-sets",
        json={
            "snapshot_id": s1,
            "title": "Перепроверенные реплики после правки псевдонимов",
            "items": [{"role": "support", "message_id": l1[1][0], "revision_id": l1[1][1]}],
            "consumed_dependencies": [
                {
                    "dependency_type": "participant_identity",
                    "dependency_key": f"participant:{anna.id}",
                    "version_hash": "2" * 64,
                }
            ],
        },
    ).json()
    cmp_v2 = client.post(
        f"/api/corpora/{corpus.id}/comparisons",
        json={
            "snapshot_id": s1,
            "evidence_set_id": ev_v2["id"],
            "question": "Пересчёт после правки псевдонимов",
            "comparison_kind": "period_rates",
            "unit": "question",
            "before_strata": [
                {"stratum_key": "direct", "label": "Адресные", "eligible": 90, "confirmed": 72}
            ],
            "after_strata": [
                {"stratum_key": "direct", "label": "Адресные", "eligible": 10, "confirmed": 9}
            ],
        },
    ).json()
    v2 = client.post(
        f"/api/corpora/{corpus.id}/interpretations/resp-shift-1/supersede",
        json={
            "predecessor_revision_id": v1["revision"]["id"],
            "evidence_set_id": ev_v2["id"],
            "comparison_id": cmp_v2["id"],
            "claim": "Перепроверено после исправления авторства Анны.",
            "scope_statement": "Снимок S1 с актуальной картой авторства v2.",
        },
    )
    assert v2.status_code == 201
    g_restored = client.get(f"/api/corpora/{corpus.id}/live-claims?view_type=group").json()
    p_restored = client.get(
        f"/api/corpora/{corpus.id}/live-claims?view_type=participant&subject_id={anna.id}"
    ).json()
    assert g_restored["items"][0]["live_status"] == "current"
    assert p_restored["items"][0]["live_status"] == "current"


def test_multi_step_dependency_invalidation_uses_monotonic_sequence_order(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, s1, l1, anna, _store = _build_fixture(db_session, tmp_path)
    client = _make_client(db_session)

    # Trigger two sequential invalidations back-to-back (v1 -> v2, then v2 -> v3)
    for prev_h, next_h, label in (("a" * 64, "b" * 64, "шаг 1"), ("b" * 64, "c" * 64, "шаг 2")):
        res = client.post(
            f"/api/corpora/{corpus.id}/dependencies/invalidate",
            json={
                "dependency_type": "participant_identity",
                "dependency_key": f"participant:{anna.id}",
                "previous_version_hash": prev_h,
                "new_version_hash": next_h,
                "reason": label,
            },
        )
        assert res.status_code == 201

    # Creating a claim bound to intermediate hash 'b'*64 starts as pending_review via latest 'c'*64!
    ev_stale = client.post(
        f"/api/corpora/{corpus.id}/evidence-sets",
        json={
            "snapshot_id": s1,
            "title": "Промежуточная версия",
            "items": [{"role": "support", "message_id": l1[1][0], "revision_id": l1[1][1]}],
            "consumed_dependencies": [
                {
                    "dependency_type": "participant_identity",
                    "dependency_key": f"participant:{anna.id}",
                    "version_hash": "b" * 64,
                }
            ],
        },
    ).json()
    client.post(
        f"/api/corpora/{corpus.id}/interpretations",
        json={
            "interpretation_key": "seq-check",
            "snapshot_id": s1,
            "evidence_set_id": ev_stale["id"],
            "lens": "personal",
            "subject_type": "participant",
            "subject_id": anna.id,
            "claim": "Оценка на промежуточной карте идентичности",
            "scope_statement": "Снимок S1",
        },
    )
    live = client.get(
        f"/api/corpora/{corpus.id}/live-claims?view_type=participant&subject_id={anna.id}"
    ).json()
    assert live["items"][0]["live_status"] == "pending_review"
    assert live["items"][0]["invalidation_reason"] == "шаг 2"


def test_saved_investigation_detects_newer_snapshot_after_later_import_without_mutating_pinned(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, s1, l1, anna, store = _build_fixture(db_session, tmp_path)
    client = _make_client(db_session)
    _ev, _cmp, v1 = _create_shared_finding(client, corpus.id, s1, l1, anna)

    saved = client.post(
        f"/api/corpora/{corpus.id}/saved-investigations",
        json={
            "title": "Снимок S1 до нового импорта",
            "question": "Что было известно в S1?",
            "pinned_snapshot_id": s1,
            "pinned_interpretation_revision_ids": [v1["revision"]["id"]],
        },
    ).json()
    assert saved["newer_snapshot_available"] is False

    # Later import produces S2 with edited message text
    base = dict(BASE_MESSAGE)
    s2 = _ingest(
        db_session,
        corpus,
        store,
        [dict(base, id=1, date="2025-01-01T09:00:00+00:00", text="Новое сообщение в S2")],
    )
    reopened = client.get(f"/api/corpora/{corpus.id}/saved-investigations/{saved['id']}").json()
    assert reopened["pinned_snapshot_id"] == s1
    assert reopened["latest_snapshot_id"] == s2
    assert reopened["newer_snapshot_available"] is True
    assert "Ёлка" in reopened["pinned_revisions"][0]["evidence_set"]["items"][0]["exact_text"]


def test_saved_investigation_and_interpretation_reject_cross_corpus_and_model_producer(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, other, s1, l1, anna, _store = _build_fixture(db_session, tmp_path)
    client = _make_client(db_session)
    ev, _cmp, v1 = _create_shared_finding(client, corpus.id, s1, l1, anna)

    # Model-assisted producer rejected prior to P1.6 approval (422)
    model_res = client.post(
        f"/api/corpora/{corpus.id}/interpretations",
        json={
            "interpretation_key": "llm-forbidden",
            "snapshot_id": s1,
            "evidence_set_id": ev["id"],
            "lens": "intellectual",
            "subject_type": "group",
            "claim": "Сгенерировано моделью",
            "scope_statement": "Снимок S1",
            "producer_kind": "model",
        },
    )
    assert model_res.status_code == 422

    # Cross-corpus SavedInvestigation rejected (404)
    assert (
        client.post(
            f"/api/corpora/{other.id}/saved-investigations",
            json={
                "title": "Чужое расследование",
                "question": "?",
                "pinned_snapshot_id": s1,
                "pinned_interpretation_revision_ids": [v1["revision"]["id"]],
            },
        ).status_code
        == 404
    )
    assert (
        client.get(f"/api/corpora/{other.id}/saved-investigations/{v1['revision']['id']}").status_code
        == 404
    )


def test_immutability_blocks_direct_mutation_and_deletion_of_evidence_and_revisions(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, s1, l1, anna, _store = _build_fixture(db_session, tmp_path)
    client = _make_client(db_session)
    ev, _cmp, v1 = _create_shared_finding(client, corpus.id, s1, l1, anna)
    saved = client.post(
        f"/api/corpora/{corpus.id}/saved-investigations",
        json={
            "title": "Неизменяемое расследование",
            "question": "Вопрос",
            "pinned_snapshot_id": s1,
            "pinned_interpretation_revision_ids": [v1["revision"]["id"]],
        },
    ).json()

    ev_row = db_session.get(EvidenceSet, ev["id"])
    assert ev_row is not None
    ev_row.title = "Перезаписано"
    with pytest.raises(ValueError, match="immutable"):
        db_session.commit()
    db_session.rollback()

    rev_row = db_session.get(InterpretationRevision, v1["revision"]["id"])
    assert rev_row is not None
    db_session.delete(rev_row)
    with pytest.raises(ValueError, match="immutable"):
        db_session.commit()
    db_session.rollback()

    saved_row = db_session.get(SavedInvestigation, saved["id"])
    assert saved_row is not None
    saved_row.notes = "Тайная правка"
    with pytest.raises(ValueError, match="immutable"):
        db_session.commit()
    db_session.rollback()


def test_live_claims_lens_filtering_reports_available_lenses_and_rejects_group_subject_id(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, s1, l1, anna, _store = _build_fixture(db_session, tmp_path)
    client = _make_client(db_session)
    _create_shared_finding(client, corpus.id, s1, l1, anna)

    # Social lens has our finding; cultural lens is empty while available_lenses reports social.
    social = client.get(
        f"/api/corpora/{corpus.id}/live-claims?view_type=participant&subject_id={anna.id}&lens=social"
    ).json()
    assert len(social["items"]) == 1
    assert social["available_lenses"] == ["social"]

    cultural = client.get(
        f"/api/corpora/{corpus.id}/live-claims?view_type=participant&subject_id={anna.id}&lens=cultural"
    ).json()
    assert cultural["items"] == []
    assert cultural["available_lenses"] == ["social"]

    # Group view must reject subject_id (422)
    bad = client.get(
        f"/api/corpora/{corpus.id}/live-claims?view_type=group&subject_id={anna.id}"
    )
    assert bad.status_code == 422


def test_evidence_set_handles_foreign_unresolved_and_service_senders_without_crashing(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, other, s1, l1, _anna, store = _build_fixture(db_session, tmp_path)
    foreign_participant = Participant(
        corpus_id=other.id, display_name="Секретный Чужой Участник", pseudonym="P-foreign"
    )
    db_session.add(foreign_participant)
    db_session.flush()

    # Ingest a conversation containing an unresolved sender (no from_id) and a service message.
    payload = {
        "id": "chat-edge-senders",
        "name": "Сложные отправители",
        "messages": [
            {
                "id": 10,
                "type": "message",
                "date": "2025-01-02T09:00:00+00:00",
                "text": "Сообщение с чужим sender_id",
            },
            {
                "id": 11,
                "type": "message",
                "date": "2025-01-02T09:01:00+00:00",
                "text": "Неустановленный автор",
            },
            {
                "id": 12,
                "type": "service",
                "action": "pin_message",
                "date": "2025-01-02T09:02:00+00:00",
                "text": "Системное событие",
            },
        ],
    }
    obj = store.put_stream(io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8")))
    s_edge = (
        ImportService(db_session)
        .import_object(corpus, obj, "edge.json", "application/json", "telegram")
        .snapshot_id
    )
    l_edge = _lookup(db_session, s_edge)

    # Simulate corrupted cross-corpus sender_id directly via SQL UPDATE (Message is immutable).
    from sqlalchemy import update

    db_session.execute(
        update(Message)
        .where(Message.id == l_edge[10][0])
        .values(sender_id=foreign_participant.id)
    )
    db_session.commit()

    client = _make_client(db_session)
    res = client.post(
        f"/api/corpora/{corpus.id}/evidence-sets",
        json={
            "snapshot_id": s_edge,
            "title": "Проверка чужого, неустановленного и системного отправителя",
            "items": [
                {"role": "support", "message_id": l_edge[10][0], "revision_id": l_edge[10][1]},
                {"role": "context", "message_id": l_edge[11][0], "revision_id": l_edge[11][1]},
                {"role": "exception", "message_id": l_edge[12][0], "revision_id": l_edge[12][1]},
            ],
        },
    )
    assert res.status_code == 201
    items = res.json()["items"]
    assert items[0]["sender_id"] is None
    assert "Секретный Чужой Участник" not in items[0]["sender_name"]
    assert items[1]["sender_id"] is None
    assert items[1]["sender_name"] == "Системное сообщение"
    assert items[2]["sender_id"] is None
    assert items[2]["sender_name"] in {"Система", "Системное сообщение"}


def test_wording_only_supersede_preserves_predecessor_dependencies_and_pending_review(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, s1, l1, anna, _store = _build_fixture(db_session, tmp_path)
    client = _make_client(db_session)

    # EvidenceSet does NOT carry participant_identity; ONLY the InterpretationRevision carries it.
    ev = client.post(
        f"/api/corpora/{corpus.id}/evidence-sets",
        json={
            "snapshot_id": s1,
            "title": "Базовые реплики без дублирования зависимости",
            "items": [{"role": "support", "message_id": l1[1][0], "revision_id": l1[1][1]}],
        },
    ).json()
    v1 = client.post(
        f"/api/corpora/{corpus.id}/interpretations",
        json={
            "interpretation_key": "dep-carry-1",
            "snapshot_id": s1,
            "evidence_set_id": ev["id"],
            "lens": "social",
            "subject_type": "group",
            "claim": "Первичная формулировка v1",
            "scope_statement": "Снимок S1",
            "placements": [
                {"view_type": "group", "lens": "social"},
                {"view_type": "participant", "subject_id": anna.id, "lens": "social"},
            ],
            "consumed_dependencies": [
                {
                    "dependency_type": "participant_identity",
                    "dependency_key": f"participant:{anna.id}",
                    "version_hash": "1" * 64,
                }
            ],
        },
    ).json()

    # Invalidate dependency 1 -> 2: marks both placements pending_review.
    inv1 = client.post(
        f"/api/corpora/{corpus.id}/dependencies/invalidate",
        json={
            "dependency_type": "participant_identity",
            "dependency_key": f"participant:{anna.id}",
            "previous_version_hash": "1" * 64,
            "new_version_hash": "2" * 64,
            "reason": "Первая правка идентичности",
        },
    )
    assert inv1.status_code == 201 and inv1.json()["affected_placement_count"] == 2

    # Wording-only supersede (consumed_dependencies omitted) MUST keep stale dep & pending_review!
    v2 = client.post(
        f"/api/corpora/{corpus.id}/interpretations/dep-carry-1/supersede",
        json={
            "predecessor_revision_id": v1["revision"]["id"],
            "claim": "Редакционная правка v2 без обновления зависимости",
            "scope_statement": "Снимок S1",
        },
    )
    assert v2.status_code == 201
    v2_deps = v2.json()["revision"]["consumed_dependencies"]
    assert any(
        d["dependency_type"] == "participant_identity" and d["version_hash"] == "1" * 64
        for d in v2_deps
    )
    g_live = client.get(f"/api/corpora/{corpus.id}/live-claims?view_type=group").json()
    assert g_live["items"][0]["live_status"] == "pending_review"

    # Subsequent invalidation 2 -> 3 MUST still affect both placements!
    inv2 = client.post(
        f"/api/corpora/{corpus.id}/dependencies/invalidate",
        json={
            "dependency_type": "participant_identity",
            "dependency_key": f"participant:{anna.id}",
            "previous_version_hash": "2" * 64,
            "new_version_hash": "3" * 64,
            "reason": "Вторая правка идентичности",
        },
    )
    assert inv2.status_code == 201 and inv2.json()["affected_placement_count"] == 2

    # Superseding with the refreshed version_hash '3'*64 replaces '1'*64 and restores 'current'.
    v3 = client.post(
        f"/api/corpora/{corpus.id}/interpretations/dep-carry-1/supersede",
        json={
            "predecessor_revision_id": v2.json()["revision"]["id"],
            "claim": "Перепроверено на карте v3",
            "scope_statement": "Снимок S1",
            "consumed_dependencies": [
                {
                    "dependency_type": "participant_identity",
                    "dependency_key": f"participant:{anna.id}",
                    "version_hash": "3" * 64,
                }
            ],
        },
    )
    assert v3.status_code == 201
    g_restored = client.get(f"/api/corpora/{corpus.id}/live-claims?view_type=group").json()
    assert g_restored["items"][0]["live_status"] == "current"


def test_challenge_idempotency_checks_all_superseding_fields_and_long_keys(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, s1, l1, anna, _store = _build_fixture(db_session, tmp_path)
    client = _make_client(db_session)
    ev1, _cmp, v1 = _create_shared_finding(client, corpus.id, s1, l1, anna)
    ev2 = client.post(
        f"/api/corpora/{corpus.id}/evidence-sets",
        json={
            "snapshot_id": s1,
            "title": "Альтернативный набор доказательств",
            "items": [{"role": "exception", "message_id": l1[2][0], "revision_id": l1[2][1]}],
        },
    ).json()

    long_key = "k" * 120
    payload = {
        "outcome": "narrower_wording",
        "rationale": "Сужение по оговорке",
        "create_superseding_revision": True,
        "updated_claim": "Узкий вывод",
        "updated_scope_statement": "Снимок S1",
        "updated_alternative_explanation": "Альт A",
        "updated_evidence_set_id": ev1["id"],
        "idempotency_key": long_key,
    }
    url = f"/api/corpora/{corpus.id}/interpretations/{v1['revision']['id']}/challenges"
    r1 = client.post(url, json=payload)
    r2 = client.post(url, json=payload)
    assert r1.status_code == 201 and r2.status_code == 201
    assert r1.json()["id"] == r2.json()["id"]

    # Differing updated_alternative_explanation (incl. None vs '') or evidence_set MUST return 409!
    c1 = client.post(url, json={**payload, "updated_alternative_explanation": "Альт B"})
    c2 = client.post(url, json={**payload, "updated_evidence_set_id": ev2["id"]})
    assert c1.status_code == 409 and c1.json()["detail"]["code"] == "idempotency_key_conflict"
    assert c2.status_code == 409 and c2.json()["detail"]["code"] == "idempotency_key_conflict"

    # Distinguish None (preserve target alternative) vs "" (explicitly clear) in challenge hashing.
    v2_id = r1.json()["resulting_revision_id"]
    url_v2 = f"/api/corpora/{corpus.id}/interpretations/{v2_id}/challenges"
    none_payload = {
        "outcome": "support",
        "rationale": "Сохраняем альтернативу",
        "idempotency_key": "none-vs-empty-key",
    }
    assert client.post(url_v2, json=none_payload).status_code == 201
    empty_alt = client.post(
        url_v2, json={**none_payload, "updated_alternative_explanation": ""}
    )
    assert empty_alt.status_code == 409
    assert empty_alt.json()["detail"]["code"] == "idempotency_key_conflict"


def test_supersede_updates_placement_lens_and_saved_investigation_isolates_post_save_activity(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, s1, l1, anna, _store = _build_fixture(db_session, tmp_path)
    client = _make_client(db_session)
    _ev, _cmp, v1 = _create_shared_finding(client, corpus.id, s1, l1, anna)

    saved = client.post(
        f"/api/corpora/{corpus.id}/saved-investigations",
        json={
            "title": "Срез на момент v1",
            "question": "Что знали при v1?",
            "pinned_snapshot_id": s1,
            "pinned_interpretation_revision_ids": [v1["revision"]["id"]],
        },
    ).json()

    # Post-save challenge + supersede moving lens from 'social' -> 'intellectual'
    ch = client.post(
        f"/api/corpora/{corpus.id}/interpretations/{v1['revision']['id']}/challenges",
        json={
            "outcome": "changed_interpretation",
            "rationale": "Позднее оспаривание после сохранения",
        },
    )
    assert ch.status_code == 201
    v2 = client.post(
        f"/api/corpora/{corpus.id}/interpretations/resp-shift-1/supersede",
        json={
            "predecessor_revision_id": v1["revision"]["id"],
            "lens": "intellectual",
            "claim": "Переведено в интеллектуальную линзу v2",
            "scope_statement": "Снимок S1",
        },
    )
    assert v2.status_code == 201

    # Placement lenses updated atomically with revision.lens!
    intel = client.get(
        f"/api/corpora/{corpus.id}/live-claims?view_type=group&lens=intellectual"
    ).json()
    social = client.get(
        f"/api/corpora/{corpus.id}/live-claims?view_type=group&lens=social"
    ).json()
    assert len(intel["items"]) == 1
    assert intel["items"][0]["lens"] == "intellectual"
    assert intel["available_lenses"] == ["intellectual"]
    assert social["items"] == []

    # SavedInvestigation isolates post-save challenge and v2 strictly into live_state!
    reopened = client.get(
        f"/api/corpora/{corpus.id}/saved-investigations/{saved['id']}"
    ).json()
    pinned_entry = reopened["pinned_revisions"][0]
    assert len(pinned_entry["revision_history"]) == 1
    assert pinned_entry["revision_history"][0]["version"] == 1
    assert pinned_entry["challenges"] == []
    assert pinned_entry["live_state"]["superseded_in_live"] is True
    assert pinned_entry["live_state"]["latest_version"] == 2


def test_placement_lens_conflict_leaves_session_clean_for_valid_retry(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, s1, l1, _anna, _store = _build_fixture(db_session, tmp_path)
    client = _make_client(db_session)
    ev = client.post(
        f"/api/corpora/{corpus.id}/evidence-sets",
        json={
            "snapshot_id": s1,
            "title": "Набор для проверки конфликта линзы",
            "items": [{"role": "support", "message_id": l1[1][0], "revision_id": l1[1][1]}],
        },
    ).json()
    v1 = client.post(
        f"/api/corpora/{corpus.id}/interpretations",
        json={
            "interpretation_key": "lens-conflict-1",
            "snapshot_id": s1,
            "evidence_set_id": ev["id"],
            "lens": "social",
            "subject_type": "group",
            "claim": "Версия v1",
            "scope_statement": "Снимок S1",
            "placements": [
                {"view_type": "group", "lens": "social"},
                {"view_type": "group", "lens": "intellectual"},
            ],
        },
    ).json()

    # Conflicting lens move returns 409 and MUST NOT flush an orphaned v2 row into the session!
    conflict = client.post(
        f"/api/corpora/{corpus.id}/interpretations/lens-conflict-1/supersede",
        json={
            "predecessor_revision_id": v1["revision"]["id"],
            "lens": "intellectual",
            "claim": "Отклонённая версия",
            "scope_statement": "Снимок S1",
        },
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "placement_lens_conflict"

    live = client.get(f"/api/corpora/{corpus.id}/live-claims?view_type=group&lens=social").json()
    assert [h["version"] for h in live["items"][0]["revision_history"]] == [1]

    # Valid retry on the exact same session succeeds cleanly!
    retry = client.post(
        f"/api/corpora/{corpus.id}/interpretations/lens-conflict-1/supersede",
        json={
            "predecessor_revision_id": v1["revision"]["id"],
            "claim": "Корректная версия v2",
            "scope_statement": "Снимок S1",
        },
    )
    assert retry.status_code == 201
    assert retry.json()["revision"]["version"] == 2


def test_participant_identity_correction_propagates_and_recovers_on_acknowledged_supersede(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, other, s1, l1, anna, _store = _build_fixture(db_session, tmp_path)
    client = _make_client(db_session)
    _ev, _cmp, v1 = _create_shared_finding(client, corpus.id, s1, l1, anna)

    # Pin v1 as a SavedInvestigation before identity correction
    saved = client.post(
        f"/api/corpora/{corpus.id}/saved-investigations",
        json={
            "title": "Закреплено до правки имени",
            "question": "Сохраняет ли снимок исходное имя?",
            "pinned_snapshot_id": s1,
            "pinned_interpretation_revision_ids": [v1["revision"]["id"]],
        },
    ).json()
    original_name = anna.display_name

    # Cross-corpus correction MUST fail with 404
    cross = client.post(
        f"/api/corpora/{other.id}/participants/{anna.id}/identity-correction",
        json={"display_name": "Чужая правка", "reason": "Попытка из другого корпуса"},
    )
    assert cross.status_code == 404

    # Same-name no-op MUST fail with 422
    noop = client.post(
        f"/api/corpora/{corpus.id}/participants/{anna.id}/identity-correction",
        json={"display_name": original_name, "reason": "Без изменений"},
    )
    assert noop.status_code == 422

    # Valid correction updates Participant.display_name & marks Group + People pending_review!
    corr_payload = {
        "display_name": "Анна Петрова",
        "reason": "Уточнение полного имени из реестра участников",
        "idempotency_key": "id-corr-anna-1",
    }
    res1 = client.post(
        f"/api/corpora/{corpus.id}/participants/{anna.id}/identity-correction",
        json=corr_payload,
    )
    assert res1.status_code == 201
    body1 = res1.json()
    assert body1["participant"]["display_name"] == "Анна Петрова"
    assert body1["affected_placement_count"] == 2

    # Idempotent retry returns identical invalidation id; conflicting payload returns 409
    res_replay = client.post(
        f"/api/corpora/{corpus.id}/participants/{anna.id}/identity-correction",
        json=corr_payload,
    )
    assert res_replay.status_code == 201
    assert res_replay.json()["invalidation"]["id"] == body1["invalidation"]["id"]

    res_conflict = client.post(
        f"/api/corpora/{corpus.id}/participants/{anna.id}/identity-correction",
        json={**corr_payload, "display_name": "Другое имя"},
    )
    assert res_conflict.status_code == 409
    assert res_conflict.json()["detail"]["code"] == "idempotency_key_conflict"

    # Both Group and People live views show updated name in roster AND pending_review on the claim!
    g_live = client.get(f"/api/corpora/{corpus.id}/live-claims?view_type=group").json()
    p_live = client.get(
        f"/api/corpora/{corpus.id}/live-claims?view_type=participant&subject_id={anna.id}"
    ).json()
    assert g_live["items"][0]["live_status"] == "pending_review"
    assert p_live["items"][0]["live_status"] == "pending_review"
    assert any(
        p["id"] == anna.id and p["display_name"] == "Анна Петрова"
        for p in g_live["participants"]
    )

    # Pinned SavedInvestigation preserves immutable historical evidence & flags live pending_review
    reopened = client.get(
        f"/api/corpora/{corpus.id}/saved-investigations/{saved['id']}"
    ).json()
    assert reopened["pinned_revisions"][0]["live_state"]["pending_review_in_live"] is True
    pinned_sender = reopened["pinned_revisions"][0]["evidence_set"]["items"][0]["sender_name"]
    assert pinned_sender == original_name

    # Revert A -> B -> A MUST succeed with a distinct sequence-salted version hash!
    revert = client.post(
        f"/api/corpora/{corpus.id}/participants/{anna.id}/identity-correction",
        json={
            "display_name": original_name,
            "reason": "Возврат к исходному имени после проверки",
        },
    )
    assert revert.status_code == 201
    rev_inv = revert.json()["invalidation"]
    assert rev_inv["previous_version_hash"] != rev_inv["new_version_hash"]

    # Replay of k1 AFTER revert k2 MUST return k1's historical display_name & invalidation!
    late_replay = client.post(
        f"/api/corpora/{corpus.id}/participants/{anna.id}/identity-correction",
        json=corr_payload,
    )
    assert late_replay.status_code == 201
    assert late_replay.json()["participant"]["display_name"] == "Анна Петрова"
    assert late_replay.json()["invalidation"]["id"] == body1["invalidation"]["id"]

    # Wording-only supersede without acknowledged_invalidation_ids stays pending_review
    v2 = client.post(
        f"/api/corpora/{corpus.id}/interpretations/resp-shift-1/supersede",
        json={
            "predecessor_revision_id": v1["revision"]["id"],
            "claim": "Правка текста без подтверждения зависимостей",
            "scope_statement": "Снимок S1",
        },
    )
    assert v2.status_code == 201
    assert (
        client.get(f"/api/corpora/{corpus.id}/live-claims?view_type=group").json()["items"][0][
            "live_status"
        ]
        == "pending_review"
    )

    # TOCTOU check: acknowledging ONLY stale event #1 while event #2 is latest MUST stay
    # pending_review!
    v2b = client.post(
        f"/api/corpora/{corpus.id}/interpretations/resp-shift-1/supersede",
        json={
            "predecessor_revision_id": v2.json()["revision"]["id"],
            "claim": "Подтверждено только событие 1",
            "scope_statement": "Снимок S1",
            "acknowledged_invalidation_ids": [body1["invalidation"]["id"]],
        },
    )
    assert v2b.status_code == 201
    assert (
        client.get(f"/api/corpora/{corpus.id}/live-claims?view_type=group").json()["items"][0][
            "live_status"
        ]
        == "pending_review"
    )

    # Acknowledging the exact latest event id restores 'current' across both views!
    v3 = client.post(
        f"/api/corpora/{corpus.id}/interpretations/resp-shift-1/supersede",
        json={
            "predecessor_revision_id": v2b.json()["revision"]["id"],
            "claim": "Перепроверено после уточнения идентичности",
            "scope_statement": "Снимок S1",
            "acknowledged_invalidation_ids": [revert.json()["invalidation"]["id"]],
        },
    )
    assert v3.status_code == 201
    g_ok = client.get(f"/api/corpora/{corpus.id}/live-claims?view_type=group").json()
    p_ok = client.get(
        f"/api/corpora/{corpus.id}/live-claims?view_type=participant&subject_id={anna.id}"
    ).json()
    assert g_ok["items"][0]["live_status"] == "current"
    assert p_ok["items"][0]["live_status"] == "current"

    # Challenge with acknowledged_invalidation_ids but create_superseding_revision=False -> 422!
    bad_ch = client.post(
        f"/api/corpora/{corpus.id}/interpretations/{v3.json()['revision']['id']}/challenges",
        json={
            "outcome": "support",
            "rationale": "Без новой ревизии нельзя подтверждать зависимости",
            "create_superseding_revision": False,
            "acknowledged_invalidation_ids": [revert.json()["invalidation"]["id"]],
        },
    )
    assert bad_ch.status_code == 422


def test_identity_correction_prevents_split_brain_and_protects_legacy_revisions(
    db_session: Session, tmp_path: Path
) -> None:
    from prometheus_observatory.models import InterpretationRevision

    corpus, _other, s1, _l1, anna, _store = _build_fixture(db_session, tmp_path)
    client = _make_client(db_session)

    # 1. Placement-only participant reference with absent_search evidence MUST bind
    #    participant_identity AND invalidate BOTH Group and Participant placements (no split-brain).
    ev_abs = client.post(
        f"/api/corpora/{corpus.id}/evidence-sets",
        json={
            "snapshot_id": s1,
            "title": "Отсутствие в поиске",
            "items": [{"role": "absent_search", "note": "Нет прямых упоминаний"}],
        },
    ).json()
    v1 = client.post(
        f"/api/corpora/{corpus.id}/interpretations",
        json={
            "interpretation_key": "placement-only-anna",
            "snapshot_id": s1,
            "evidence_set_id": ev_abs["id"],
            "lens": "social",
            "subject_type": "group",
            "claim": "Групповой вывод с размещением у участника",
            "scope_statement": "Снимок S1",
            "placements": [
                {"view_type": "group", "lens": "social"},
                {"view_type": "participant", "subject_id": anna.id, "lens": "social"},
            ],
        },
    ).json()

    # Simulate a legacy pre-Slice-13 revision in DB (predating auto-bound participant_identity)
    # via Core SQL update so ORM immutability enforcement remains intact.
    from sqlalchemy import update

    rev_row = db_session.get(InterpretationRevision, v1["revision"]["id"])
    assert rev_row is not None
    legacy_deps = [
        d for d in rev_row.consumed_dependencies if d["dependency_type"] != "participant_identity"
    ]
    db_session.execute(
        update(InterpretationRevision)
        .where(InterpretationRevision.id == v1["revision"]["id"])
        .values(consumed_dependencies=legacy_deps)
    )
    db_session.commit()
    db_session.expire_all()

    # Identity correction MUST invalidate BOTH placements (no split-brain) even for legacy rows!
    corr = client.post(
        f"/api/corpora/{corpus.id}/participants/{anna.id}/identity-correction",
        json={"display_name": "Анна Новая", "reason": "Проверка legacy и split-brain"},
    )
    assert corr.status_code == 201
    assert corr.json()["affected_placement_count"] == 2
    ev_id = corr.json()["invalidation"]["id"]

    g_live = client.get(f"/api/corpora/{corpus.id}/live-claims?view_type=group").json()
    p_live = client.get(
        f"/api/corpora/{corpus.id}/live-claims?view_type=participant&subject_id={anna.id}"
    ).json()
    assert g_live["items"][0]["live_status"] == "pending_review"
    assert p_live["items"][0]["live_status"] == "pending_review"
    assert ev_id in g_live["items"][0]["pending_invalidation_event_ids"]

    # Wording-only supersede on legacy revision MUST NOT silently clear pending_review!
    v2 = client.post(
        f"/api/corpora/{corpus.id}/interpretations/placement-only-anna/supersede",
        json={
            "predecessor_revision_id": v1["revision"]["id"],
            "claim": "Редакционная правка legacy без подтверждения",
            "scope_statement": "Снимок S1",
        },
    )
    assert v2.status_code == 201
    assert (
        client.get(f"/api/corpora/{corpus.id}/live-claims?view_type=group").json()["items"][0][
            "live_status"
        ]
        == "pending_review"
    )

    # Acknowledging the exact event id restores 'current' and backfills participant_identity!
    v3 = client.post(
        f"/api/corpora/{corpus.id}/interpretations/placement-only-anna/supersede",
        json={
            "predecessor_revision_id": v2.json()["revision"]["id"],
            "claim": "Перепроверено с подтверждением события",
            "scope_statement": "Снимок S1",
            "acknowledged_invalidation_ids": [ev_id],
        },
    )
    assert v3.status_code == 201
    assert any(
        d["dependency_type"] == "participant_identity"
        and d["dependency_key"] == f"participant:{anna.id}"
        for d in v3.json()["revision"]["consumed_dependencies"]
    )
    assert (
        client.get(f"/api/corpora/{corpus.id}/live-claims?view_type=group").json()["items"][0][
            "live_status"
        ]
        == "current"
    )


def test_supersede_snapshot_migration_and_legacy_multi_participant_and_replay_invariance(
    db_session: Session, tmp_path: Path
) -> None:
    from sqlalchemy import update

    from prometheus_observatory.models import InterpretationRevision, Participant

    corpus, _other, s1, l1, anna, store = _build_fixture(db_session, tmp_path)
    client = _make_client(db_session)

    # Second participant for pair claim
    boris = (
        db_session.query(Participant)
        .filter(Participant.corpus_id == corpus.id, Participant.id != anna.id)
        .first()
    )
    assert boris is not None
    pair_key = ":".join(sorted([anna.id, boris.id]))

    # R2-02: Invalidating snapshot S1 and superseding onto fresh S2 MUST restore 'current'!
    s2 = _ingest(
        db_session,
        corpus,
        store,
        [
            dict(
                BASE_MESSAGE,
                id=1,
                from_id="user101",
                **{"from": "Анна"},
                date="2025-01-01T09:00:00+00:00",
                text="📗 Редкая цитата. Ёлка помогает проверить границы.",
            ),
            dict(
                BASE_MESSAGE,
                id=3,
                from_id="user102",
                **{"from": "Борис"},
                date="2025-01-02T09:00:00+00:00",
                text="Новая реплика во втором снимке S2.",
            ),
        ],
        filename="chat_s2.json",
    )
    l2 = _lookup(db_session, s2)
    ev1 = client.post(
        f"/api/corpora/{corpus.id}/evidence-sets",
        json={
            "snapshot_id": s1,
            "title": "Опора S1",
            "items": [{"role": "support", "message_id": l1[1][0], "revision_id": l1[1][1]}],
        },
    ).json()
    snap_v1 = client.post(
        f"/api/corpora/{corpus.id}/interpretations",
        json={
            "interpretation_key": "snap-migrate",
            "snapshot_id": s1,
            "evidence_set_id": ev1["id"],
            "lens": "historical",
            "subject_type": "group",
            "claim": "Вывод по снимку S1",
            "scope_statement": "Снимок S1",
        },
    ).json()
    inv_s1 = client.post(
        f"/api/corpora/{corpus.id}/dependencies/invalidate",
        json={
            "dependency_type": "corpus_snapshot",
            "dependency_key": s1,
            "previous_version_hash": "a" * 64,
            "new_version_hash": "b" * 64,
            "reason": "S1 superseded by S2",
            "actor": "curator",
        },
    )
    assert inv_s1.status_code == 201
    ev2 = client.post(
        f"/api/corpora/{corpus.id}/evidence-sets",
        json={
            "snapshot_id": s2,
            "title": "Опора S2",
            "items": [{"role": "support", "message_id": l2[3][0], "revision_id": l2[3][1]}],
        },
    ).json()
    snap_v2 = client.post(
        f"/api/corpora/{corpus.id}/interpretations/snap-migrate/supersede",
        json={
            "predecessor_revision_id": snap_v1["revision"]["id"],
            "snapshot_id": s2,
            "evidence_set_id": ev2["id"],
            "claim": "Обновлено по снимку S2",
            "scope_statement": "Снимок S2",
        },
    )
    assert snap_v2.status_code == 201
    migrated_live = [
        it
        for it in client.get(f"/api/corpora/{corpus.id}/live-claims?view_type=group").json()[
            "items"
        ]
        if it["interpretation_key"] == "snap-migrate"
    ][0]
    assert migrated_live["live_status"] == "current"
    assert migrated_live["pending_invalidation_event_ids"] == []

    # R2-03a + R2-03b: Legacy 2-participant pair revision invalidated by BOTH anna and boris
    # MUST expose BOTH event IDs, keep pending_review if only boris is acknowledged, AND keep
    # wording-only supersede idempotency replay invariant across later renames!
    ev_abs = client.post(
        f"/api/corpora/{corpus.id}/evidence-sets",
        json={
            "snapshot_id": s2,
            "title": "Отсутствие для пары",
            "items": [{"role": "absent_search", "note": "Нулевые ответы пары"}],
        },
    ).json()
    pair_v1 = client.post(
        f"/api/corpora/{corpus.id}/interpretations",
        json={
            "interpretation_key": "legacy-pair-claim",
            "snapshot_id": s2,
            "evidence_set_id": ev_abs["id"],
            "lens": "relational",
            "subject_type": "pair",
            "subject_id": pair_key,
            "claim": "Парный вывод legacy",
            "scope_statement": "Снимок S2",
            "placements": [
                {"view_type": "pair", "subject_id": pair_key, "lens": "relational"},
                {"view_type": "group", "lens": "relational"},
            ],
        },
    ).json()
    pair_rev_row = db_session.get(InterpretationRevision, pair_v1["revision"]["id"])
    assert pair_rev_row is not None
    db_session.execute(
        update(InterpretationRevision)
        .where(InterpretationRevision.id == pair_v1["revision"]["id"])
        .values(
            consumed_dependencies=[
                d
                for d in pair_rev_row.consumed_dependencies
                if d["dependency_type"] != "participant_identity"
            ]
        )
    )
    db_session.commit()
    db_session.expire_all()

    ev_anna = client.post(
        f"/api/corpora/{corpus.id}/participants/{anna.id}/identity-correction",
        json={"display_name": "Анна v2", "reason": "Уточнение Анны"},
    ).json()["invalidation"]["id"]
    ev_boris = client.post(
        f"/api/corpora/{corpus.id}/participants/{boris.id}/identity-correction",
        json={"display_name": "Борис v2", "reason": "Уточнение Бориса"},
    ).json()["invalidation"]["id"]

    # Both events MUST appear in pending_invalidation_event_ids!
    pair_live = client.get(
        f"/api/corpora/{corpus.id}/live-claims?view_type=pair&subject_id={pair_key}"
    ).json()["items"][0]
    assert pair_live["live_status"] == "pending_review"
    assert set(pair_live["pending_invalidation_event_ids"]) == {ev_anna, ev_boris}

    # R2-03b: Wording-only supersede with idempotency_key replays cleanly after a 2nd rename
    wording_payload = {
        "predecessor_revision_id": pair_v1["revision"]["id"],
        "claim": "Уточнена редакция legacy пары",
        "scope_statement": "Снимок S1",
        "idempotency_key": "idem-legacy-wording-1",
    }
    w1 = client.post(
        f"/api/corpora/{corpus.id}/interpretations/legacy-pair-claim/supersede",
        json=wording_payload,
    )
    assert w1.status_code == 201
    ev_anna_2 = client.post(
        f"/api/corpora/{corpus.id}/participants/{anna.id}/identity-correction",
        json={"display_name": "Анна v3", "reason": "Второе уточнение Анны"},
    ).json()["invalidation"]["id"]
    w1_replay = client.post(
        f"/api/corpora/{corpus.id}/interpretations/legacy-pair-claim/supersede",
        json=wording_payload,
    )
    assert w1_replay.status_code == 201
    assert w1_replay.json()["revision"]["id"] == w1.json()["revision"]["id"]

    # R2-03a: Acknowledging ONLY ev_boris MUST stay pending_review for ev_anna_2!
    partial_ack = client.post(
        f"/api/corpora/{corpus.id}/interpretations/legacy-pair-claim/supersede",
        json={
            "predecessor_revision_id": w1.json()["revision"]["id"],
            "claim": "Подтверждён только Борис",
            "scope_statement": "Снимок S1",
            "acknowledged_invalidation_ids": [ev_boris],
        },
    )
    assert partial_ack.status_code == 201
    after_partial = client.get(
        f"/api/corpora/{corpus.id}/live-claims?view_type=pair&subject_id={pair_key}"
    ).json()["items"][0]
    assert after_partial["live_status"] == "pending_review"
    assert after_partial["pending_invalidation_event_ids"] == [ev_anna_2]

    # Acknowledging ev_anna_2 finally resolves to 'current'!
    full_ack = client.post(
        f"/api/corpora/{corpus.id}/interpretations/legacy-pair-claim/supersede",
        json={
            "predecessor_revision_id": partial_ack.json()["revision"]["id"],
            "claim": "Подтверждены оба участника",
            "scope_statement": "Снимок S1",
            "acknowledged_invalidation_ids": [ev_anna_2],
        },
    )
    assert full_ack.status_code == 201
    after_full = client.get(
        f"/api/corpora/{corpus.id}/live-claims?view_type=pair&subject_id={pair_key}"
    ).json()["items"][0]
    assert after_full["live_status"] == "current"
    assert after_full["pending_invalidation_event_ids"] == []
