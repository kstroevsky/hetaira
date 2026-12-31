from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from prometheus_observatory.api import get_session, router
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.models import (
    AnalysisRun,
    Annotation,
    Base,
    Corpus,
    DiscourseRelation,
    Message,
    MessageRevision,
    Participant,
)
from prometheus_observatory.object_store import ContentAddressedStore


def _make_session() -> Session:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return Session(engine, expire_on_commit=False)


def _make_client(session: Session) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: session
    return TestClient(app)


def _import_json(
    session: Session,
    tmp_path: Path,
    corpus: Corpus,
    messages: list[dict],
    *,
    chat_id: str = "portrait-chat",
    chat_name: str = "Клуб исследователей",
    filename: str = "export.json",
) -> str:
    store = ContentAddressedStore(tmp_path / f"store_{corpus.id}")
    payload = {"id": chat_id, "name": chat_name, "messages": messages}
    obj = store.put_stream(io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8")))
    result = ImportService(session).import_object(
        corpus, obj, filename, "application/json", "telegram"
    )
    return result.snapshot_id


def test_group_portrait_kitagawa_reversal_and_discovery_leads(tmp_path: Path) -> None:
    """Group portrait detects a genuine Simpson/Kitagawa composition reversal across periods:
    within EVERY length stratum reply rates improve, yet the pooled reply rate falls because
    the later period shifts heavily toward the lower-response long stratum.
    """
    session = _make_session()
    client = _make_client(session)
    corpus = Corpus(name="Kitagawa Reversal", language="ru")
    session.add(corpus)
    session.commit()

    base = datetime(2025, 1, 1, 10, 0, tzinfo=UTC)
    long_body = "Очень подробный методический разбор критериев воспроизводимости наблюдений " * 4
    short_body = "Короткий тезис"

    msgs: list[dict] = []
    msg_id = 1

    # Early period (days 1..5):
    # - 10 short messages by Alice, 8 receive a reply from Bob (80%)
    # - 2 long messages by Alice, 0 receive a reply (0%)
    #   Wait: Bob's replies are also short messages (unreplied) -> make Bob's replies reply to Alice
    #   and let Carol reply to 6 of Bob's 8 short replies so we keep clean rates, OR simpler:
    #   Verify exact Kitagawa algebra directly from the returned strata!
    # Let's construct a clean reversal where BOTH Alice & Bob post short & long messages:
    # Early (days 1..4): 8 short messages (6 replied = 75%), 2 long messages (0 replied = 0%)
    # Late (days 10..14): 2 short messages (2 replied = 100%), 10 long messages (2 replied = 20%)
    # Replies themselves: put reply messages in the medium stratum (50..199 chars) OR check
    # exact direction reversal on the short + long + medium strata!
    # Build deterministic chains for a clean Simpson/Kitagawa reversal:
    # Early period (days 1..5):
    # - 5 chains of 3 short turns (m1 <- m2 <- m3): 15 short msgs, 10 confirmed (66.7%).
    # - 2 unreplied long messages (0/2 = 0% long replied).
    # Early pooled: 10/17 = 58.8%.
    for chain in range(5):
        t0 = base + timedelta(days=chain)
        m1 = msg_id
        msgs.append(
            {
                "id": m1,
                "type": "message",
                "date": t0.isoformat(),
                "from": "Анна",
                "from_id": "u1",
                "text": f"{short_body} #{chain}",
            }
        )
        msg_id += 1
        m2 = msg_id
        msgs.append(
            {
                "id": m2,
                "type": "message",
                "date": (t0 + timedelta(minutes=5)).isoformat(),
                "from": "Борис",
                "from_id": "u2",
                "reply_to_message_id": m1,
                "text": f"Ответ #{chain}",
            }
        )
        msg_id += 1
        m3 = msg_id
        msgs.append(
            {
                "id": m3,
                "type": "message",
                "date": (t0 + timedelta(minutes=10)).isoformat(),
                "from": "Вера",
                "from_id": "u3",
                "reply_to_message_id": m2,
                "text": f"Ок #{chain}",
            }
        )
        msg_id += 1

    for i in range(2):
        msgs.append(
            {
                "id": msg_id,
                "type": "message",
                "date": (base + timedelta(days=5, hours=i)).isoformat(),
                "from": "Анна",
                "from_id": "u1",
                "text": f"{long_body} ранний #{i}",
            }
        )
        msg_id += 1

    split_dt = base + timedelta(days=10)

    # Late period (days 11..15):
    # - 1 chain of 4 short messages: m1 <- m2 <- m3 <- m4 => 3/4 = 75% short replied (> 66.7%!)
    t_late = base + timedelta(days=11)
    prev_id = None
    authors = [("Анна", "u1"), ("Борис", "u2"), ("Вера", "u3"), ("Анна", "u1")]
    for idx, (name, uid) in enumerate(authors):
        entry: dict = {
            "id": msg_id,
            "type": "message",
            "date": (t_late + timedelta(minutes=5 * idx)).isoformat(),
            "from": name,
            "from_id": uid,
            "text": f"Коротко поздно {idx}",
        }
        if prev_id is not None:
            entry["reply_to_message_id"] = prev_id
        msgs.append(entry)
        prev_id = msg_id
        msg_id += 1

    # - 14 long messages where 3 get replied to by another long message => 3/14 = 21.4% (> 0%!)
    for idx in range(3):
        t_l = base + timedelta(days=12, hours=idx * 2)
        a_id = msg_id
        msgs.append(
            {
                "id": a_id,
                "type": "message",
                "date": t_l.isoformat(),
                "from": "Анна",
                "from_id": "u1",
                "text": f"{long_body} поздний вопрос #{idx}?",
            }
        )
        msg_id += 1
        msgs.append(
            {
                "id": msg_id,
                "type": "message",
                "date": (t_l + timedelta(minutes=15)).isoformat(),
                "from": "Борис",
                "from_id": "u2",
                "reply_to_message_id": a_id,
                "text": f"{long_body} поздний ответ #{idx}",
            }
        )
        msg_id += 1
    for idx in range(8):
        msgs.append(
            {
                "id": msg_id,
                "type": "message",
                "date": (base + timedelta(days=13, hours=idx)).isoformat(),
                "from": "Вера",
                "from_id": "u3",
                "text": f"{long_body} поздняя заметка #{idx}",
            }
        )
        msg_id += 1

    # Late pooled: 6/18 = 33.3% (< 58.8% early!), while BOTH short and long strata improved!
    _import_json(session, tmp_path, corpus, msgs)

    resp = client.get(
        f"/api/corpora/{corpus.id}/group-portrait",
        params={"split_at": split_dt.isoformat(), "censor_window_hours": 0},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()

    pc = data["period_comparison"]
    assert pc["available"] is True
    assert pc["split_strategy"] == "explicit"
    all_res = pc["all_participants"]["result"]
    kit = all_res["kitagawa_decomposition"]
    assert kit["status"] == "available"
    assert all_res["total_change_pp"] < 0
    assert kit["within_context_change_pp"] > 0
    assert kit["composition_change_pp"] < 0
    assert kit["direction_reversal"] is True
    assert any("парадокс Симпсона" in note for note in pc["reversals_or_notes"])
    assert any(lead["lead_id"] == "lead-kitagawa-reversal" for lead in data["discovery_leads"])


def test_group_portrait_continuing_cohort_unresolved_and_censoring(tmp_path: Path) -> None:
    """Verify continuing vs turnover cohorts, unresolved-sender exclusion + missingness bounds,
    right-censoring tail window, and missing external reply targets.
    """
    session = _make_session()
    client = _make_client(session)
    corpus = Corpus(name="Cohort & Coverage", language="ru")
    session.add(corpus)
    session.commit()

    base = datetime(2025, 3, 1, 10, 0, tzinfo=UTC)
    msgs = [
        # Early: Alice & Bob (continuing) + OldMember (before-only)
        {
            "id": 1,
            "type": "message",
            "date": base.isoformat(),
            "from": "Анна",
            "from_id": "u1",
            "text": "Старт обсуждения: как проверять источники?",
        },
        {
            "id": 2,
            "type": "message",
            "date": (base + timedelta(hours=1)).isoformat(),
            "from": "Борис",
            "from_id": "u2",
            "reply_to_message_id": 1,
            "text": "Сверяем с первоисточником и контекстом.",
        },
        {
            "id": 3,
            "type": "message",
            "date": (base + timedelta(hours=2)).isoformat(),
            "from": "Олег",
            "from_id": "u3",
            "text": "Я заглянул только в первый день.",
        },
        # Unresolved sender message replying to Oleg (#3) -> makes #3's outcome UNRESOLVED!
        {
            "id": 4,
            "type": "message",
            "date": (base + timedelta(hours=3)).isoformat(),
            "from": None,
            "from_id": None,
            "reply_to_message_id": 3,
            "text": "Анонимный отклик без привязанного автора.",
        },
        # Message with missing reply target (pre-export deleted message #9999)
        {
            "id": 5,
            "type": "message",
            "date": (base + timedelta(days=5)).isoformat(),
            "from": "Анна",
            "from_id": "u1",
            "reply_to_message_id": 9999,
            "text": "Отвечаю на сообщение, удалённое до экспорта.",
        },
        # Late: Alice, Bob (continuing) + NewMember (after-only), plus right-censored tail!
        {
            "id": 6,
            "type": "message",
            "date": (base + timedelta(days=10)).isoformat(),
            "from": "Дарья",
            "from_id": "u4",
            "text": "Привет! Первое моё сообщение здесь — подскажите по формату?",
        },
        {
            "id": 7,
            "type": "message",
            "date": (base + timedelta(days=10, minutes=10)).isoformat(),
            "from": "Борис",
            "from_id": "u2",
            "reply_to_message_id": 6,
            "text": "Добро пожаловать, Дарья! Вот короткая памятка.",
        },
        # Right-censored unreplied message within 24h of archive end (day 14)
        {
            "id": 8,
            "type": "message",
            "date": (base + timedelta(days=14)).isoformat(),
            "from": "Анна",
            "from_id": "u1",
            "text": "Новый вопрос перед самой выгрузкой архива?",
        },
    ]
    _import_json(session, tmp_path, corpus, msgs)

    split_dt = base + timedelta(days=4)
    resp = client.get(
        f"/api/corpora/{corpus.id}/group-portrait",
        params={"split_at": split_dt.isoformat(), "censor_window_hours": 24.0},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()

    cov = data["coverage"]
    assert cov["total_messages"] == 8
    assert cov["resolved_sender_messages"] == 7
    assert cov["unresolved_sender_messages"] == 1
    assert cov["missing_reply_targets_count"] == 1
    assert cov["right_censored_messages_count"] == 1
    assert cov["resolved_participants_count"] == 4

    # Unresolved sender must NOT appear in attention_and_roles.participants
    names = {p["display_name"] for p in data["attention_and_roles"]["participants"]}
    assert names == {"Анна", "Борис", "Олег", "Дарья"}
    assert data["attention_and_roles"]["unresolved_sender_messages_excluded"] == 1

    # Cohorts: Alice & Bob continuing (2), Oleg before-only (1), Darya after-only (1)
    pc = data["period_comparison"]
    assert pc["continuing_participants_count"] == 2
    assert pc["before_only_participants_count"] == 1
    assert pc["after_only_participants_count"] == 1
    assert pc["continuing_participants"]["available"] is True

    # Daily activity is the same measurement as the period comparison, split by day
    activity = data["reply_activity"]
    assert {
        d["date"]: (d["answered"], d["unanswered"], d["outcome_unknown"], d["unresolved_sender"])
        for d in activity["days"]
    } == {
        "2025-03-01": (1, 1, 1, 1),
        "2025-03-06": (0, 1, 0, 0),
        "2025-03-11": (1, 1, 0, 0),
        "2025-03-15": (0, 0, 1, 0),
    }
    totals = pc["all_participants"]["result"]["totals"]
    for field, total_key in (("answered", "confirmed"), ("outcome_unknown", "unresolved")):
        assert sum(d[field] for d in activity["days"]) == (
            totals["before"][total_key] + totals["after"][total_key]
        )
    assert len(activity["message_outcomes"]) == cov["total_messages"]

    # Missingness bounds include both unresolved-sender reply (#3) and right-censored (#8)
    bounds = pc["all_participants"]["result"]["missingness_bounds"]
    assert bounds["decisive_unresolved_count"] == 2
    assert bounds["diff_lower_pp"] < bounds["diff_upper_pp"]

    # Cultural/social entries: Darya's first observed message received Boris's reply
    welcomes = data["cultural_and_social_entries"]["first_observed_welcomes"]
    assert any(
        w["participant_name"] == "Дарья"
        and w["archive_bounded_first_observed"] is True
        and w["replies_count"] == 1
        for w in welcomes
    )


def test_group_portrait_joint_multi_person_exchange_and_unanswered_questions(
    tmp_path: Path,
) -> None:
    """Multi-person joint exchanges (>=3 distinct resolved participants) are counted as one event,
    and non-censored unanswered questions surface honestly without labeling silence as rejection.
    """
    session = _make_session()
    client = _make_client(session)
    corpus = Corpus(name="Joint & Unanswered", language="ru")
    session.add(corpus)
    session.commit()

    base = datetime(2025, 4, 1, 9, 0, tzinfo=UTC)
    msgs = [
        # 3-person joint exchange
        {
            "id": 1,
            "type": "message",
            "date": base.isoformat(),
            "from": "Анна",
            "from_id": "u1",
            "text": "Предлагаю обсудить общую схему разметки?",
        },
        {
            "id": 2,
            "type": "message",
            "date": (base + timedelta(minutes=5)).isoformat(),
            "from": "Борис",
            "from_id": "u2",
            "reply_to_message_id": 1,
            "text": "Поддерживаю, добавим поле области применимости.",
        },
        {
            "id": 3,
            "type": "message",
            "date": (base + timedelta(minutes=10)).isoformat(),
            "from": "Вера",
            "from_id": "u3",
            "reply_to_message_id": 2,
            "text": "И сохраним исключения рядом с поддержкой.",
        },
        # Unanswered question with full follow-up window (well before day 10)
        {
            "id": 4,
            "type": "message",
            "date": (base + timedelta(days=2)).isoformat(),
            "from": "Вера",
            "from_id": "u3",
            "text": "Кто-нибудь проверял старый протокол разметки за прошлый год?",
        },
        # Later turn on day 10 so day 2 is outside 24h censor tail
        {
            "id": 5,
            "type": "message",
            "date": (base + timedelta(days=10)).isoformat(),
            "from": "Анна",
            "from_id": "u1",
            "text": "Подведём итоги недели.",
        },
    ]
    _import_json(session, tmp_path, corpus, msgs)

    resp = client.get(f"/api/corpora/{corpus.id}/group-portrait")
    assert resp.status_code == 200, resp.text
    data = resp.json()

    joints = data["cultural_and_social_entries"]["joint_multi_person_exchanges"]
    assert len(joints) == 1
    assert joints[0]["distinct_participants_count"] == 3
    assert joints[0]["turn_count"] == 3
    assert joints[0]["counted_as_single_joint_event"] is True
    assert set(joints[0]["participant_names"]) == {"Анна", "Борис", "Вера"}

    unanswered = data["cultural_and_social_entries"]["unanswered_questions"]
    assert len(unanswered) == 1
    assert "старый протокол" in unanswered[0]["excerpt"]
    assert unanswered[0]["source_anchor"]["corpus_id"] == corpus.id


def test_group_portrait_tied_timestamps_and_validation_errors(tmp_path: Path) -> None:
    """Identical timestamps never get arbitrarily cut across periods; invalid params return 422."""
    session = _make_session()
    client = _make_client(session)
    corpus = Corpus(name="Tied Times", language="ru")
    session.add(corpus)
    session.commit()

    same_ts = "2025-05-01T12:00:00+00:00"
    msgs = [
        {
            "id": i,
            "type": "message",
            "date": same_ts,
            "from": f"U{i}",
            "from_id": f"u{i}",
            "text": f"msg {i}",
        }
        for i in range(1, 6)
    ]
    _import_json(session, tmp_path, corpus, msgs)

    resp = client.get(f"/api/corpora/{corpus.id}/group-portrait")
    assert resp.status_code == 200, resp.text
    pc = resp.json()["period_comparison"]
    assert pc["available"] is False
    assert "одинаковую метку времени" in pc["unavailable_reason"]

    # Invalid split_at, UTC overflow, bad censor window, bad lens -> 422
    assert (
        client.get(
            f"/api/corpora/{corpus.id}/group-portrait", params={"split_at": "not-a-date"}
        ).status_code
        == 422
    )
    assert (
        client.get(
            f"/api/corpora/{corpus.id}/group-portrait",
            params={"split_at": "0001-01-01T00:00:00+01:00"},
        ).status_code
        == 422
    )
    assert (
        client.get(
            f"/api/corpora/{corpus.id}/group-portrait", params={"censor_window_hours": -5}
        ).status_code
        == 422
    )
    assert (
        client.get(
            f"/api/corpora/{corpus.id}/group-portrait", params={"lens": "astrology"}
        ).status_code
        == 422
    )


def test_bidirectional_participant_portrait_and_alignment_separation(tmp_path: Path) -> None:
    """Participant portrait separates outgoing contributions from incoming requests/reception,
    computes other-participant baseline, separates expressed alignment from reply volume,
    and links canonical pair_keys & continuing threads.
    """
    session = _make_session()
    client = _make_client(session)
    corpus = Corpus(name="Bidirectional Portrait", language="ru")
    session.add(corpus)
    session.commit()

    base = datetime(2025, 6, 1, 9, 0, tzinfo=UTC)
    msgs = [
        {
            "id": 1,
            "type": "message",
            "date": base.isoformat(),
            "from": "Анна",
            "from_id": "u1",
            "text": (
                "Подробный разбор гипотезы: стоит различать прямую цитату "
                "и вторичный пересказ без сохранения оговорок."
            ),
        },
        {
            "id": 2,
            "type": "message",
            "date": (base + timedelta(minutes=10)).isoformat(),
            "from": "Борис",
            "from_id": "u2",
            "reply_to_message_id": 1,
            "text": "Анна, как именно отличить пересказ от независимой формулировки?",
        },
        {
            "id": 3,
            "type": "message",
            "date": (base + timedelta(minutes=20)).isoformat(),
            "from": "Вера",
            "from_id": "u3",
            "reply_to_message_id": 1,
            "text": "Не согласна с первой частью, там контекст другой.",
        },
        {
            "id": 4,
            "type": "message",
            "date": (base + timedelta(days=1)).isoformat(),
            "from": "Анна",
            "from_id": "u1",
            "reply_to_message_id": 2,
            "text": "Проверяем исходную дату и проверяем, была ли явная ссылка?",
        },
        {
            "id": 5,
            "type": "message",
            "date": (base + timedelta(days=2)).isoformat(),
            "from": "Анна",
            "from_id": "u1",
            "text": "Короткая заметка без отклика.",
        },
        {
            "id": 6,
            "type": "message",
            "date": (base + timedelta(days=6)).isoformat(),
            "from": "Борис",
            "from_id": "u2",
            "text": "Отдельное сообщение Бориса для базового уровня группы.",
        },
    ]
    snap_id = _import_json(session, tmp_path, corpus, msgs)
    parts = {
        p.display_name: p.id
        for p in session.scalars(select(Participant).where(Participant.corpus_id == corpus.id))
    }
    msg_by_ext = {
        int(m.external_id): m.id for m in session.scalars(select(Message)).all()
    }
    rev_by_msg = {
        r.message_id: r.id for r in session.scalars(select(MessageRevision)).all()
    }

    # Create a continuing thread including Alice's message #1 and Boris's #2
    th_resp = client.post(
        f"/api/corpora/{corpus.id}/threads",
        json={
            "snapshot_id": snap_id,
            "thread_key": "quotation-provenance",
            "title": "Пересказ и оговорки",
            "debate_category": "evidence_standard",
            "memberships": [
                {
                    "message_id": msg_by_ext[1],
                    "revision_id": rev_by_msg[msg_by_ext[1]],
                    "transition_kind": "first_observed",
                },
                {
                    "message_id": msg_by_ext[2],
                    "revision_id": rev_by_msg[msg_by_ext[2]],
                    "transition_kind": "qualification",
                },
            ],
        },
    )
    assert th_resp.status_code == 201, th_resp.text

    # Before any ConversationGraph DiscourseRelation run -> expressed alignment MUST be unavailable!
    resp1 = client.get(f"/api/corpora/{corpus.id}/participants/{parts['Анна']}/portrait")
    assert resp1.status_code == 200, resp1.text
    p1 = resp1.json()
    assert p1["participant"]["display_name"] == "Анна"
    out = p1["outgoing_contributions"]
    inc = p1["incoming_reception"]
    assert out["messages_sent"] == 3
    assert out["questions_asked"] == 1
    assert out["explicit_replies_sent"] == 1
    assert out["unsolicited_or_opening_messages"] == 2
    # Two other people with one or two messages each are not enough for a median person.
    assert out["group_baseline"]["available"] is False
    assert inc["explicit_replies_received"] == 2
    assert inc["questions_received_from_others"] == 1
    assert inc["messages_with_at_least_one_reply"] == 1
    assert inc["expressed_alignment_received"]["available"] is False
    assert "не заменяет" in inc["expressed_alignment_received"]["unavailable_reason"]
    assert len(inc["incoming_examples"]) == 2
    assert inc["incoming_examples"][0]["is_incoming_question"] is True
    assert len(p1["top_partners"]) == 2
    assert p1["top_threads"][0]["thread_key"] == "quotation-provenance"

    # Now add a completed DiscourseRelation run:
    # - #2 -> #1: CLARIFIES (uncertain/repair)
    # - #3 -> #1: REJECTS (disagreeing)
    # - #2 -> #1: ANSWERS (neutral -> must be IGNORED)
    # - #3 -> #1: ACCEPTS with status="rejected" (rejected -> must be IGNORED)
    run = AnalysisRun(
        snapshot_id=snap_id,
        run_type="conversation-graph",
        status="completed",
        progress=1.0,
        configuration={},
    )
    session.add(run)
    session.flush()
    ann = Annotation(
        snapshot_id=snap_id,
        run_id=run.id,
        object_type="message_pair",
        object_id=msg_by_ext[2],
        kind="discourse_relation",
        value={"relation_type": "CLARIFIES", "target_message_id": msg_by_ext[1]},
        evidence=[],
        status="provisional",
        alternatives=[],
        provenance={},
    )
    session.add(ann)
    session.flush()
    session.add_all(
        [
            DiscourseRelation(
                run_id=run.id,
                snapshot_id=snap_id,
                source_message_id=msg_by_ext[2],
                source_revision_id=rev_by_msg[msg_by_ext[2]],
                target_message_id=msg_by_ext[1],
                target_revision_id=rev_by_msg[msg_by_ext[1]],
                relation_type="CLARIFIES",
                annotation_id=ann.id,
                scoring_method="rules-ru-v1",
                raw_score=0.8,
                status="provisional",
            ),
            DiscourseRelation(
                run_id=run.id,
                snapshot_id=snap_id,
                source_message_id=msg_by_ext[3],
                source_revision_id=rev_by_msg[msg_by_ext[3]],
                target_message_id=msg_by_ext[1],
                target_revision_id=rev_by_msg[msg_by_ext[1]],
                relation_type="REJECTS",
                annotation_id=ann.id,
                scoring_method="rules-ru-v1",
                raw_score=0.9,
                status="provisional",
            ),
            DiscourseRelation(
                run_id=run.id,
                snapshot_id=snap_id,
                source_message_id=msg_by_ext[2],
                source_revision_id=rev_by_msg[msg_by_ext[2]],
                target_message_id=msg_by_ext[1],
                target_revision_id=rev_by_msg[msg_by_ext[1]],
                relation_type="ANSWERS",
                annotation_id=ann.id,
                scoring_method="rules-ru-v1",
                raw_score=0.7,
                status="provisional",
            ),
            DiscourseRelation(
                run_id=run.id,
                snapshot_id=snap_id,
                source_message_id=msg_by_ext[3],
                source_revision_id=rev_by_msg[msg_by_ext[3]],
                target_message_id=msg_by_ext[1],
                target_revision_id=rev_by_msg[msg_by_ext[1]],
                relation_type="ACCEPTS",
                annotation_id=ann.id,
                scoring_method="rules-ru-v1",
                raw_score=0.8,
                status="rejected",
            ),
        ]
    )
    session.commit()

    resp2 = client.get(f"/api/corpora/{corpus.id}/participants/{parts['Анна']}/portrait")
    assert resp2.status_code == 200, resp2.text
    align = resp2.json()["incoming_reception"]["expressed_alignment_received"]
    assert align["available"] is True
    assert align["agreeing_count"] == 0
    assert align["disagreeing_count"] == 1
    assert align["uncertain_or_repair_count"] == 1
    assert align["total_classified"] == 2


def test_participant_contextual_slice_comparisons_all_four_dimensions(tmp_path: Path) -> None:
    """Exercise within-person slice comparison across period, partner, topic, and purpose,
    verifying sparse-slice warnings, empty-slice honesty, and validation errors.
    """
    session = _make_session()
    client = _make_client(session)
    corpus = Corpus(name="Within-Person Slices", language="ru")
    session.add(corpus)
    session.commit()

    base = datetime(2025, 7, 1, 9, 0, tzinfo=UTC)
    msgs = [
        # Exchanges with Boris (Alice asks questions & gets replies)
        {
            "id": 1,
            "type": "message",
            "date": base.isoformat(),
            "from": "Борис",
            "from_id": "u2",
            "text": "Начинаем ветку по методам.",
        },
        {
            "id": 2,
            "type": "message",
            "date": (base + timedelta(hours=1)).isoformat(),
            "from": "Анна",
            "from_id": "u1",
            "reply_to_message_id": 1,
            "text": "Борис, какой порог для малой выборки?",
        },
        {
            "id": 3,
            "type": "message",
            "date": (base + timedelta(hours=2)).isoformat(),
            "from": "Борис",
            "from_id": "u2",
            "reply_to_message_id": 2,
            "text": "Минимум пять наблюдений в срезе.",
        },
        {
            "id": 4,
            "type": "message",
            "date": (base + timedelta(days=1)).isoformat(),
            "from": "Анна",
            "from_id": "u1",
            "reply_to_message_id": 3,
            "text": "А если срез пустой, мы не перенормируем?",
        },
        {
            "id": 5,
            "type": "message",
            "date": (base + timedelta(days=1, hours=1)).isoformat(),
            "from": "Борис",
            "from_id": "u2",
            "reply_to_message_id": 4,
            "text": "Верно, возвращаем unavailable.",
        },
        # Exchanges with Vera (Alice posts declarative statements, mostly unreplied)
        {
            "id": 6,
            "type": "message",
            "date": (base + timedelta(days=5)).isoformat(),
            "from": "Вера",
            "from_id": "u3",
            "text": "Поделюсь ссылкой на полевые заметки.",
        },
        {
            "id": 7,
            "type": "message",
            "date": (base + timedelta(days=5, hours=1)).isoformat(),
            "from": "Анна",
            "from_id": "u1",
            "reply_to_message_id": 6,
            "text": (
                "Спасибо за ссылку, зафиксирую основные отличия от прошлого года "
                "в подробном конспекте по наблюдениям."
            ),
        },
        {
            "id": 8,
            "type": "message",
            "date": (base + timedelta(days=6)).isoformat(),
            "from": "Анна",
            "from_id": "u1",
            "reply_to_message_id": 6,
            "text": "Добавила ещё пару примеров по второй теме без вопросов.",
        },
        # Later message so day 6 is outside 24h censor window
        {
            "id": 9,
            "type": "message",
            "date": (base + timedelta(days=10)).isoformat(),
            "from": "Вера",
            "from_id": "u3",
            "text": "Закрываем июльский цикл.",
        },
    ]
    snap_id = _import_json(session, tmp_path, corpus, msgs)
    parts = {
        p.display_name: p.id
        for p in session.scalars(select(Participant).where(Participant.corpus_id == corpus.id))
    }
    msg_by_ext = {
        int(m.external_id): m.id for m in session.scalars(select(Message)).all()
    }
    rev_by_msg = {
        r.message_id: r.id for r in session.scalars(select(MessageRevision)).all()
    }

    # Create continuing thread "methods" containing Alice's messages #2 and #4
    assert (
        client.post(
            f"/api/corpora/{corpus.id}/threads",
            json={
                "snapshot_id": snap_id,
                "thread_key": "methods-thread",
                "title": "Методы и пороги",
                "memberships": [
                    {"message_id": msg_by_ext[2], "revision_id": rev_by_msg[msg_by_ext[2]]},
                    {"message_id": msg_by_ext[4], "revision_id": rev_by_msg[msg_by_ext[4]]},
                ],
            },
        ).status_code
        == 201
    )

    alice_id = parts["Анна"]
    boris_id = parts["Борис"]
    vera_id = parts["Вера"]

    # 1) Partner comparison: Alice with Boris vs others (Vera)
    r_partner = client.get(
        f"/api/corpora/{corpus.id}/participants/{alice_id}/compare",
        params={"dimension": "partner", "slice_a": boris_id},
    )
    assert r_partner.status_code == 200, r_partner.text
    p_data = r_partner.json()
    assert p_data["comparison_available"] is True
    assert p_data["slice_a"]["eligible_messages"] == 2
    assert p_data["slice_a"]["question_rate"] == 1.0
    assert p_data["slice_a"]["reply_rate_confirmed"] == 1.0
    assert p_data["slice_a"]["sparse_warning"] is True
    assert p_data["slice_b"]["eligible_messages"] == 2
    assert p_data["slice_b"]["question_rate"] == 0.0
    assert p_data["slice_b"]["reply_rate_confirmed"] == 0.0
    assert any("Разреженный срез" in c for c in p_data["caveats"])

    # 2) Explicit partner A vs partner B
    r_partner_ab = client.get(
        f"/api/corpora/{corpus.id}/participants/{alice_id}/compare",
        params={"dimension": "partner", "slice_a": boris_id, "slice_b": vera_id},
    )
    assert r_partner_ab.status_code == 200, r_partner_ab.text
    assert r_partner_ab.json()["slice_b"]["label"] == "Адресовано собеседнику: Вера"

    # 3) Topic comparison: methods-thread vs outside
    r_topic = client.get(
        f"/api/corpora/{corpus.id}/participants/{alice_id}/compare",
        params={"dimension": "topic", "slice_a": "methods-thread"},
    )
    assert r_topic.status_code == 200, r_topic.text
    t_data = r_topic.json()
    assert t_data["comparison_available"] is True
    assert t_data["slice_a"]["eligible_messages"] == 2
    assert t_data["slice_b"]["eligible_messages"] == 2

    # 4) Period comparison (auto midpoint)
    r_period = client.get(
        f"/api/corpora/{corpus.id}/participants/{alice_id}/compare",
        params={"dimension": "period"},
    )
    assert r_period.status_code == 200, r_period.text
    assert r_period.json()["comparison_available"] is True
    assert r_period.json()["slice_a"]["eligible_messages"] == 2
    assert r_period.json()["slice_b"]["eligible_messages"] == 2

    # 5) Purpose comparison (questions vs statements)
    r_purpose = client.get(
        f"/api/corpora/{corpus.id}/participants/{alice_id}/compare",
        params={"dimension": "purpose"},
    )
    assert r_purpose.status_code == 200, r_purpose.text
    assert r_purpose.json()["comparison_available"] is True
    assert r_purpose.json()["slice_a"]["eligible_messages"] == 2
    assert r_purpose.json()["slice_b"]["eligible_messages"] == 2

    # Validation & 404 checks
    assert (
        client.get(
            f"/api/corpora/{corpus.id}/participants/{alice_id}/compare",
            params={"dimension": "invalid_dim"},
        ).status_code
        == 422
    )
    assert (
        client.get(
            f"/api/corpora/{corpus.id}/participants/{alice_id}/compare",
            params={"dimension": "partner", "slice_a": alice_id},
        ).status_code
        == 422
    )
    assert (
        client.get(
            f"/api/corpora/{corpus.id}/participants/{alice_id}/compare",
            params={"dimension": "topic", "slice_a": "nonexistent-thread"},
        ).status_code
        == 404
    )


def test_snapshot_pinning_zero_message_participant_and_cross_corpus_isolation(
    tmp_path: Path,
) -> None:
    """Historical S1 portrait remains pinned after S2 import; zero-message participants don't crash;
    foreign corpus snapshot/participant IDs are strictly rejected with 404.
    """
    session = _make_session()
    client = _make_client(session)
    corpus_a = Corpus(name="Corpus A", language="ru")
    corpus_b = Corpus(name="Corpus B", language="ru")
    session.add_all([corpus_a, corpus_b])
    session.commit()

    base = datetime(2025, 8, 1, 10, 0, tzinfo=UTC)
    s1_msgs = [
        {
            "id": 1,
            "type": "message",
            "date": base.isoformat(),
            "from": "Анна",
            "from_id": "u1",
            "text": "Первый снимок?",
        },
        {
            "id": 2,
            "type": "message",
            "date": (base + timedelta(hours=1)).isoformat(),
            "from": "Борис",
            "from_id": "u2",
            "reply_to_message_id": 1,
            "text": "Ответ в первом снимке.",
        },
    ]
    s1_id = _import_json(session, tmp_path, corpus_a, s1_msgs, filename="s1.json")

    s2_msgs = s1_msgs + [
        {
            "id": 3,
            "type": "message",
            "date": (base + timedelta(days=2)).isoformat(),
            "from": "Вера",
            "from_id": "u3",
            "text": "Появилась только во втором снимке.",
        },
    ]
    s2_id = _import_json(session, tmp_path, corpus_a, s2_msgs, filename="s2.json")

    b_snap_id = _import_json(
        session,
        tmp_path,
        corpus_b,
        [
            {
                "id": 1,
                "type": "message",
                "date": base.isoformat(),
                "from": "Секрет",
                "from_id": "ub1",
                "text": "Чужой корпус",
            }
        ],
        chat_id="chat-b",
        filename="b.json",
    )

    parts_a = {
        p.display_name: p.id
        for p in session.scalars(select(Participant).where(Participant.corpus_id == corpus_a.id))
    }
    part_b = session.scalar(select(Participant).where(Participant.corpus_id == corpus_b.id))
    assert part_b is not None

    # S1 stays pinned at 2 messages even after S2 has 3
    gp_s1 = client.get(f"/api/corpora/{corpus_a.id}/group-portrait", params={"snapshot_id": s1_id})
    gp_s2 = client.get(f"/api/corpora/{corpus_a.id}/group-portrait", params={"snapshot_id": s2_id})
    assert gp_s1.status_code == 200 and gp_s2.status_code == 200
    assert gp_s1.json()["coverage"]["total_messages"] == 2
    assert gp_s2.json()["coverage"]["total_messages"] == 3

    # Vera has 0 messages on S1 -> zero-safe portrait + empty-slice comparison returns unavailable
    vera_s1 = client.get(
        f"/api/corpora/{corpus_a.id}/participants/{parts_a['Вера']}/portrait",
        params={"snapshot_id": s1_id},
    )
    assert vera_s1.status_code == 200, vera_s1.text
    assert vera_s1.json()["outgoing_contributions"]["messages_sent"] == 0
    assert vera_s1.json()["outgoing_contributions"]["question_rate"] is None
    assert vera_s1.json()["incoming_reception"]["incoming_reply_rate_confirmed"] is None

    vera_cmp = client.get(
        f"/api/corpora/{corpus_a.id}/participants/{parts_a['Вера']}/compare",
        params={"dimension": "purpose", "snapshot_id": s1_id},
    )
    assert vera_cmp.status_code == 200, vera_cmp.text
    assert vera_cmp.json()["comparison_available"] is False

    # Cross-corpus ownership checks -> 404
    assert (
        client.get(
            f"/api/corpora/{corpus_a.id}/group-portrait", params={"snapshot_id": b_snap_id}
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/corpora/{corpus_a.id}/participants/{part_b.id}/portrait"
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/corpora/{corpus_a.id}/participants/{parts_a['Анна']}/compare",
            params={"dimension": "partner", "slice_a": part_b.id},
        ).status_code
        == 422
        or client.get(
            f"/api/corpora/{corpus_a.id}/participants/{parts_a['Анна']}/compare",
            params={"dimension": "partner", "slice_a": part_b.id},
        ).status_code
        == 404
    )
    # Specifically assert 404 for foreign participant in slice_a
    assert (
        client.get(
            f"/api/corpora/{corpus_a.id}/participants/{parts_a['Анна']}/compare",
            params={"dimension": "partner", "slice_a": part_b.id},
        ).status_code
        == 404
    )


def test_group_portrait_empty_explicit_split_and_small_snapshot(tmp_path: Path) -> None:
    """Explicit split_at outside archive bounds or < 4 messages returns available=False honestly."""
    session = _make_session()
    client = _make_client(session)
    corpus = Corpus(name="Small Corpus", language="ru")
    session.add(corpus)
    session.commit()

    base = datetime(2025, 9, 1, 10, 0, tzinfo=UTC)
    _import_json(
        session,
        tmp_path,
        corpus,
        [
            {
                "id": 1,
                "type": "message",
                "date": base.isoformat(),
                "from": "Анна",
                "from_id": "u1",
                "text": "Раз",
            },
            {
                "id": 2,
                "type": "message",
                "date": (base + timedelta(hours=1)).isoformat(),
                "from": "Борис",
                "from_id": "u2",
                "text": "Два",
            },
        ],
    )

    r_auto = client.get(f"/api/corpora/{corpus.id}/group-portrait")
    assert r_auto.status_code == 200
    assert r_auto.json()["period_comparison"]["available"] is False

    r_oob = client.get(
        f"/api/corpora/{corpus.id}/group-portrait",
        params={"split_at": "2020-01-01T00:00:00Z"},
    )
    assert r_oob.status_code == 200
    assert r_oob.json()["period_comparison"]["available"] is False
    assert "пустым" in r_oob.json()["period_comparison"]["unavailable_reason"]


def test_group_portrait_no_snapshots_returns_404() -> None:
    """Corpus without any imported snapshots returns clean 404."""
    session = _make_session()
    client = _make_client(session)
    corpus = Corpus(name="Empty No Snap", language="ru")
    session.add(corpus)
    session.commit()
    assert client.get(f"/api/corpora/{corpus.id}/group-portrait").status_code == 404
    assert client.get("/api/corpora/missing-corpus/group-portrait").status_code == 404


def test_participant_compare_topic_two_threads_and_duplicate_validation(tmp_path: Path) -> None:
    """Comparing two explicit continuing threads excludes overlapping turns from double-counting
    and rejects identical slice_a/slice_b with 422.
    """
    session = _make_session()
    client = _make_client(session)
    corpus = Corpus(name="Two Threads Compare", language="ru")
    session.add(corpus)
    session.commit()

    base = datetime(2025, 10, 1, 9, 0, tzinfo=UTC)
    snap_id = _import_json(
        session,
        tmp_path,
        corpus,
        [
            {
                "id": 1,
                "type": "message",
                "date": base.isoformat(),
                "from": "Анна",
                "from_id": "u1",
                "text": "Ветка А вопрос?",
            },
            {
                "id": 2,
                "type": "message",
                "date": (base + timedelta(minutes=5)).isoformat(),
                "from": "Борис",
                "from_id": "u2",
                "reply_to_message_id": 1,
                "text": "Ответ А",
            },
            {
                "id": 3,
                "type": "message",
                "date": (base + timedelta(days=1)).isoformat(),
                "from": "Анна",
                "from_id": "u1",
                "text": "Общая реплика А и Б",
            },
            {
                "id": 4,
                "type": "message",
                "date": (base + timedelta(days=2)).isoformat(),
                "from": "Анна",
                "from_id": "u1",
                "text": "Только ветка Б без ответа",
            },
            {
                "id": 5,
                "type": "message",
                "date": (base + timedelta(days=6)).isoformat(),
                "from": "Борис",
                "from_id": "u2",
                "text": "Хвост архива",
            },
        ],
    )
    parts = {
        p.display_name: p.id
        for p in session.scalars(select(Participant).where(Participant.corpus_id == corpus.id))
    }
    msg_by_ext = {int(m.external_id): m.id for m in session.scalars(select(Message)).all()}
    rev_by_msg = {r.message_id: r.id for r in session.scalars(select(MessageRevision)).all()}

    for key, title, ext_ids in (
        ("thread-a", "Ветка А", [1, 3]),
        ("thread-b", "Ветка Б", [3, 4]),
    ):
        assert (
            client.post(
                f"/api/corpora/{corpus.id}/threads",
                json={
                    "snapshot_id": snap_id,
                    "thread_key": key,
                    "title": title,
                    "memberships": [
                        {"message_id": msg_by_ext[e], "revision_id": rev_by_msg[msg_by_ext[e]]}
                        for e in ext_ids
                    ],
                },
            ).status_code
            == 201
        )

    alice_id = parts["Анна"]
    resp = client.get(
        f"/api/corpora/{corpus.id}/participants/{alice_id}/compare",
        params={"dimension": "topic", "slice_a": "thread-a", "slice_b": "thread-b"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    # Message #3 belongs to BOTH threads, so strict exclusive comparison puts #1 in A and #4 in B
    assert data["slice_a"]["eligible_messages"] == 1
    assert data["slice_b"]["eligible_messages"] == 1
    assert data["slice_a"]["reply_rate_confirmed"] == 1.0
    assert data["slice_b"]["reply_rate_confirmed"] == 0.0

    # Duplicate slice_a == slice_b -> 422
    assert (
        client.get(
            f"/api/corpora/{corpus.id}/participants/{alice_id}/compare",
            params={"dimension": "topic", "slice_a": "thread-a", "slice_b": "thread-a"},
        ).status_code
        == 422
    )


def test_participant_compare_explicit_period_split_and_validation(tmp_path: Path) -> None:
    """Explicit period slice_a timestamp works and rejects malformed/overflow dates with 422."""
    session = _make_session()
    client = _make_client(session)
    corpus = Corpus(name="Period Compare", language="ru")
    session.add(corpus)
    session.commit()

    base = datetime(2025, 11, 1, 9, 0, tzinfo=UTC)
    _import_json(
        session,
        tmp_path,
        corpus,
        [
            {
                "id": 1,
                "type": "message",
                "date": base.isoformat(),
                "from": "Анна",
                "from_id": "u1",
                "text": "Ноябрь 1",
            },
            {
                "id": 2,
                "type": "message",
                "date": (base + timedelta(days=5)).isoformat(),
                "from": "Анна",
                "from_id": "u1",
                "text": "Ноябрь 6",
            },
            {
                "id": 3,
                "type": "message",
                "date": (base + timedelta(days=10)).isoformat(),
                "from": "Борис",
                "from_id": "u2",
                "reply_to_message_id": 2,
                "text": "Ответ Бориса",
            },
        ],
    )
    alice_id = session.scalar(
        select(Participant.id).where(
            Participant.corpus_id == corpus.id,
            Participant.display_name == "Анна",
        )
    )
    assert alice_id is not None

    ok = client.get(
        f"/api/corpora/{corpus.id}/participants/{alice_id}/compare",
        params={"dimension": "period", "slice_a": "2025-11-04T00:00:00Z"},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["comparison_available"] is True
    assert ok.json()["slice_a"]["eligible_messages"] == 1
    assert ok.json()["slice_b"]["eligible_messages"] == 1

    bad = client.get(
        f"/api/corpora/{corpus.id}/participants/{alice_id}/compare",
        params={"dimension": "period", "slice_a": "0001-01-01T00:00:00+01:00"},
    )
    assert bad.status_code == 422


def test_group_and_participant_portraits_surface_live_claims_with_lens_filter(
    tmp_path: Path,
) -> None:
    """Group and participant portraits include scoped live_claims filtered by lens."""
    session = _make_session()
    client = _make_client(session)
    corpus = Corpus(name="Live Claims Portrait", language="ru")
    session.add(corpus)
    session.commit()

    base = datetime(2025, 12, 1, 10, 0, tzinfo=UTC)
    snap_id = _import_json(
        session,
        tmp_path,
        corpus,
        [
            {
                "id": 1,
                "type": "message",
                "date": base.isoformat(),
                "from": "Анна",
                "from_id": "u1",
                "text": "Поясню шутку для нового участника.",
            },
            {
                "id": 2,
                "type": "message",
                "date": (base + timedelta(minutes=5)).isoformat(),
                "from": "Борис",
                "from_id": "u2",
                "reply_to_message_id": 1,
                "text": "Спасибо, теперь понятно!",
            },
        ],
    )
    parts = {
        p.display_name: p.id
        for p in session.scalars(select(Participant).where(Participant.corpus_id == corpus.id))
    }
    msg_by_ext = {int(m.external_id): m.id for m in session.scalars(select(Message)).all()}
    rev_by_msg = {r.message_id: r.id for r in session.scalars(select(MessageRevision)).all()}

    ev = client.post(
        f"/api/corpora/{corpus.id}/evidence-sets",
        json={
            "snapshot_id": snap_id,
            "title": "Объяснение шутки",
            "question": "Как группа объясняет внутренние отсылки?",
            "items": [
                {
                    "message_id": msg_by_ext[1],
                    "revision_id": rev_by_msg[msg_by_ext[1]],
                    "role": "support",
                }
            ],
        },
    ).json()
    interp = client.post(
        f"/api/corpora/{corpus.id}/interpretations",
        json={
            "interpretation_key": "cultural-joke-explanation",
            "snapshot_id": snap_id,
            "evidence_set_id": ev["id"],
            "lens": "cultural",
            "subject_type": "group",
            "claim": "Участники поясняют локальные отсылки по запросу.",
            "scope_statement": "Снимок декабря 2025.",
            "placements": [
                {"view_type": "group", "subject_id": None, "lens": "cultural"},
                {"view_type": "participant", "subject_id": parts["Анна"], "lens": "cultural"},
            ],
        },
    )
    assert interp.status_code == 201, interp.text

    gp_cultural = client.get(
        f"/api/corpora/{corpus.id}/group-portrait", params={"lens": "cultural"}
    ).json()
    gp_hist = client.get(
        f"/api/corpora/{corpus.id}/group-portrait", params={"lens": "historical"}
    ).json()
    assert len(gp_cultural["live_claims"]["items"]) == 1
    assert len(gp_hist["live_claims"]["items"]) == 0

    pp_cultural = client.get(
        f"/api/corpora/{corpus.id}/participants/{parts['Анна']}/portrait",
        params={"lens": "cultural"},
    ).json()
    assert len(pp_cultural["live_claims"]["items"]) == 1
    assert pp_cultural["live_claims"]["items"][0]["revision"]["lens"] == "cultural"


def test_corrupted_foreign_sender_in_message_cannot_leak_into_portrait(tmp_path: Path) -> None:
    """Even if a message in corpus A has sender_id referencing a corpus B participant,
    group and participant portraits treat that message as unresolved and never leak B's identity.
    """
    session = _make_session()
    client = _make_client(session)
    corpus_a = Corpus(name="Safe A", language="ru")
    corpus_b = Corpus(name="Private B", language="ru")
    session.add_all([corpus_a, corpus_b])
    session.commit()

    base = datetime(2025, 12, 10, 9, 0, tzinfo=UTC)
    _import_json(
        session,
        tmp_path,
        corpus_a,
        [
            {
                "id": 1,
                "type": "message",
                "date": base.isoformat(),
                "from": "Анна",
                "from_id": "u1",
                "text": "Локальное сообщение А",
            },
            {
                "id": 2,
                "type": "message",
                "date": (base + timedelta(hours=1)).isoformat(),
                "from": "Борис",
                "from_id": "u2",
                "text": "Второе сообщение А",
            },
        ],
        chat_id="chat-a",
        filename="a.json",
    )
    _import_json(
        session,
        tmp_path,
        corpus_b,
        [
            {
                "id": 1,
                "type": "message",
                "date": base.isoformat(),
                "from": "СекретныйАгентБ",
                "from_id": "ub1",
                "text": "Секрет Б",
            },
        ],
        chat_id="chat-b",
        filename="b.json",
    )
    foreign_part = session.scalar(select(Participant).where(Participant.corpus_id == corpus_b.id))
    assert foreign_part is not None
    # Simulate corrupt DB row pointing message #2 in corpus A at corpus B's participant
    msg2 = session.scalar(select(Message).where(Message.external_id == "2"))
    assert msg2 is not None
    session.execute(
        text("UPDATE messages SET sender_id = :pid WHERE id = :mid"),
        {"pid": foreign_part.id, "mid": msg2.id},
    )
    session.commit()
    session.expire_all()

    gp = client.get(f"/api/corpora/{corpus_a.id}/group-portrait")
    assert gp.status_code == 200, gp.text
    payload_text = json.dumps(gp.json(), ensure_ascii=False)
    assert "СекретныйАгентБ" not in payload_text
    assert foreign_part.id not in payload_text
    assert gp.json()["coverage"]["unresolved_sender_messages"] == 1


def test_group_portrait_with_continuing_thread_and_lens_filter(tmp_path: Path) -> None:
    """Finding #1 regression: group-portrait succeeds with 200 and emits lead-idea using
    turn_count when a ContinuingThread exists on the snapshot; lens filters discovery_leads.
    """
    session = _make_session()
    client = _make_client(session)
    corpus = Corpus(name="Thread Group Portrait", language="ru")
    session.add(corpus)
    session.commit()

    base = datetime(2025, 1, 1, 10, 0, tzinfo=UTC)
    snap_id = _import_json(
        session,
        tmp_path,
        corpus,
        [
            {
                "id": 1,
                "type": "message",
                "date": base.isoformat(),
                "from": "Анна",
                "from_id": "u1",
                "text": "Старт долгой ветки о критериях.",
            },
            {
                "id": 2,
                "type": "message",
                "date": (base + timedelta(days=5)).isoformat(),
                "from": "Борис",
                "from_id": "u2",
                "reply_to_message_id": 1,
                "text": "Возвращаемся через пять дней с уточнением.",
            },
        ],
    )
    msg_by_ext = {int(m.external_id): m.id for m in session.scalars(select(Message)).all()}
    rev_by_msg = {r.message_id: r.id for r in session.scalars(select(MessageRevision)).all()}

    th = client.post(
        f"/api/corpora/{corpus.id}/threads",
        json={
            "snapshot_id": snap_id,
            "thread_key": "long-criteria-thread",
            "title": "Критерии доказательности",
            "memberships": [
                {"message_id": msg_by_ext[1], "revision_id": rev_by_msg[msg_by_ext[1]]},
                {"message_id": msg_by_ext[2], "revision_id": rev_by_msg[msg_by_ext[2]]},
            ],
        },
    )
    assert th.status_code == 201, th.text

    gp = client.get(f"/api/corpora/{corpus.id}/group-portrait")
    assert gp.status_code == 200, gp.text
    leads = gp.json()["discovery_leads"]
    idea_leads = [lead for lead in leads if lead["lead_id"] == "lead-idea-long-criteria-thread"]
    assert len(idea_leads) == 1
    assert "2 реплик" in idea_leads[0]["summary"]

    gp_intel = client.get(
        f"/api/corpora/{corpus.id}/group-portrait", params={"lens": "intellectual"}
    )
    assert gp_intel.status_code == 200
    assert all(lead["lens"] == "intellectual" for lead in gp_intel.json()["discovery_leads"])


def test_historical_snapshot_excludes_future_claims_and_pairs(tmp_path: Path) -> None:
    """Finding #2 regression: S2-only claims and S2-only zero-reply pairs must never leak into
    S1 group or participant portraits.
    """
    session = _make_session()
    client = _make_client(session)
    corpus = Corpus(name="S1 S2 Isolation", language="ru")
    session.add(corpus)
    session.commit()

    base = datetime(2025, 2, 1, 10, 0, tzinfo=UTC)
    s1_msgs = [
        {
            "id": 1,
            "type": "message",
            "date": base.isoformat(),
            "from": "Анна",
            "from_id": "u1",
            "text": "Сообщение в первом снимке.",
        },
        {
            "id": 2,
            "type": "message",
            "date": (base + timedelta(hours=1)).isoformat(),
            "from": "Борис",
            "from_id": "u2",
            "text": "Второе сообщение в первом снимке без ответа.",
        },
    ]
    s1_id = _import_json(session, tmp_path, corpus, s1_msgs, filename="s1.json")

    s2_msgs = s1_msgs + [
        {
            "id": 3,
            "type": "message",
            "date": (base + timedelta(days=3)).isoformat(),
            "from": "Вера",
            "from_id": "u3",
            "reply_to_message_id": 1,
            "text": "Вера появилась только во втором снимке.",
        }
    ]
    s2_id = _import_json(session, tmp_path, corpus, s2_msgs, filename="s2.json")

    parts = {
        p.display_name: p.id
        for p in session.scalars(select(Participant).where(Participant.corpus_id == corpus.id))
    }
    msg_by_ext = {int(m.external_id): m.id for m in session.scalars(select(Message)).all()}
    rev_by_msg = {r.message_id: r.id for r in session.scalars(select(MessageRevision)).all()}
    pair_key = ":".join(sorted([parts["Анна"], parts["Вера"]]))

    ev = client.post(
        f"/api/corpora/{corpus.id}/evidence-sets",
        json={
            "snapshot_id": s2_id,
            "title": "S2 evidence",
            "question": "Что появилось в S2?",
            "items": [
                {
                    "message_id": msg_by_ext[3],
                    "revision_id": rev_by_msg[msg_by_ext[3]],
                    "role": "support",
                }
            ],
        },
    ).json()
    interp = client.post(
        f"/api/corpora/{corpus.id}/interpretations",
        json={
            "interpretation_key": "s2-only-finding",
            "snapshot_id": s2_id,
            "evidence_set_id": ev["id"],
            "lens": "relational",
            "subject_type": "group",
            "claim": "Вывод только на основе S2.",
            "scope_statement": "Только снимок S2.",
            "placements": [
                {"view_type": "group", "subject_id": None, "lens": "relational"},
                {"view_type": "participant", "subject_id": parts["Анна"], "lens": "relational"},
                {"view_type": "pair", "subject_id": pair_key, "lens": "relational"},
            ],
        },
    )
    assert interp.status_code == 201, interp.text

    gp_s1 = client.get(
        f"/api/corpora/{corpus.id}/group-portrait", params={"snapshot_id": s1_id}
    ).json()
    assert gp_s1["live_claims"]["items"] == []
    assert gp_s1["coverage"]["live_group_claims_count"] == 0
    assert gp_s1["active_pairs_preview"] == []
    assert not any(lead["target_view"] == "pair" for lead in gp_s1["discovery_leads"])

    pp_s1 = client.get(
        f"/api/corpora/{corpus.id}/participants/{parts['Анна']}/portrait",
        params={"snapshot_id": s1_id},
    ).json()
    assert pp_s1["live_claims"]["items"] == []


def test_right_censoring_active_on_short_and_long_windows(tmp_path: Path) -> None:
    """Finding #3 regression: right-censoring is never silently disabled when
    archive_span < 2 * censor_window_hours.
    """
    session = _make_session()
    client = _make_client(session)
    corpus = Corpus(name="Short Span Censoring", language="ru")
    session.add(corpus)
    session.commit()

    base = datetime(2025, 3, 1, 0, 0, tzinfo=UTC)
    # 36h archive with default 24h censor window -> message at t=36h MUST be right-censored!
    _import_json(
        session,
        tmp_path,
        corpus,
        [
            {
                "id": 1,
                "type": "message",
                "date": base.isoformat(),
                "from": "Анна",
                "from_id": "u1",
                "text": "Ранний вопрос за 36 часов до конца архива?",
            },
            {
                "id": 2,
                "type": "message",
                "date": (base + timedelta(hours=36)).isoformat(),
                "from": "Борис",
                "from_id": "u2",
                "text": "Поздний вопрос прямо на границе выгрузки?",
            },
        ],
    )

    gp = client.get(
        f"/api/corpora/{corpus.id}/group-portrait", params={"censor_window_hours": 24.0}
    ).json()
    assert gp["coverage"]["right_censored_messages_count"] == 1
    unanswered = gp["cultural_and_social_entries"]["unanswered_questions"]
    assert len(unanswered) == 1
    assert "Ранний вопрос" in unanswered[0]["excerpt"]


def test_partner_compare_pre_outcome_selection_and_no_third_party_leak(tmp_path: Path) -> None:
    """Finding #4 regression: partner comparison selects turns strictly by outgoing addressing
    (never incoming replies) and scopes reply outcomes & expressed alignment to that partner.
    """
    session = _make_session()
    client = _make_client(session)
    corpus = Corpus(name="Partner Pre-Outcome", language="ru")
    session.add(corpus)
    session.commit()

    base = datetime(2025, 4, 1, 10, 0, tzinfo=UTC)
    snap_id = _import_json(
        session,
        tmp_path,
        corpus,
        [
            {
                "id": 1,
                "type": "message",
                "date": base.isoformat(),
                "from": "Борис",
                "from_id": "u2",
                "text": "Исходная реплика Бориса.",
            },
            {
                "id": 2,
                "type": "message",
                "date": (base + timedelta(minutes=10)).isoformat(),
                "from": "Анна",
                "from_id": "u1",
                "reply_to_message_id": 1,
                "text": "Анна отвечает Борису (Борис не ответил, вмешалась Вера).",
            },
            {
                "id": 3,
                "type": "message",
                "date": (base + timedelta(minutes=20)).isoformat(),
                "from": "Вера",
                "from_id": "u3",
                "reply_to_message_id": 2,
                "text": "Вера возражает на реплику Анны, адресованную Борису.",
            },
            {
                "id": 4,
                "type": "message",
                "date": (base + timedelta(days=1)).isoformat(),
                "from": "Анна",
                "from_id": "u1",
                "text": "Инициативное сообщение Анны (никому не адресовано).",
            },
            {
                "id": 5,
                "type": "message",
                "date": (base + timedelta(days=1, minutes=5)).isoformat(),
                "from": "Борис",
                "from_id": "u2",
                "reply_to_message_id": 4,
                "text": "Борис ответил на инициативное сообщение Анны.",
            },
            {
                "id": 6,
                "type": "message",
                "date": (base + timedelta(days=2)).isoformat(),
                "from": "Анна",
                "from_id": "u1",
                "reply_to_message_id": 3,
                "text": "Анна отвечает Вере.",
            },
            {
                "id": 7,
                "type": "message",
                "date": (base + timedelta(days=6)).isoformat(),
                "from": "Вера",
                "from_id": "u3",
                "text": "Завершение окна наблюдений.",
            },
        ],
    )
    parts = {
        p.display_name: p.id
        for p in session.scalars(select(Participant).where(Participant.corpus_id == corpus.id))
    }
    msg_by_ext = {int(m.external_id): m.id for m in session.scalars(select(Message)).all()}
    rev_by_msg = {r.message_id: r.id for r in session.scalars(select(MessageRevision)).all()}

    run = AnalysisRun(
        snapshot_id=snap_id,
        run_type="conversation-graph",
        status="completed",
        progress=1.0,
        configuration={},
    )
    session.add(run)
    session.flush()
    ann = Annotation(
        snapshot_id=snap_id,
        run_id=run.id,
        object_type="message_pair",
        object_id=msg_by_ext[3],
        kind="discourse_relation",
        value={"relation_type": "REJECTS", "target_message_id": msg_by_ext[2]},
        evidence=[],
        status="provisional",
        alternatives=[],
        provenance={},
    )
    session.add(ann)
    session.flush()
    session.add(
        DiscourseRelation(
            run_id=run.id,
            snapshot_id=snap_id,
            source_message_id=msg_by_ext[3],
            source_revision_id=rev_by_msg[msg_by_ext[3]],
            target_message_id=msg_by_ext[2],
            target_revision_id=rev_by_msg[msg_by_ext[2]],
            relation_type="REJECTS",
            annotation_id=ann.id,
            scoring_method="rules-ru-v1",
            raw_score=0.9,
            status="provisional",
        )
    )
    session.commit()

    cmp_resp = client.get(
        f"/api/corpora/{corpus.id}/participants/{parts['Анна']}/compare",
        params={"dimension": "partner", "slice_a": parts["Борис"]},
    )
    assert cmp_resp.status_code == 200, cmp_resp.text
    data = cmp_resp.json()
    # Only M2 (addressed to Boris) enters slice_a; opening turn M4 is NOT pulled in on outcome!
    assert data["slice_a"]["eligible_messages"] == 1
    # Boris did NOT reply to M2 (only Vera did), so Boris's reply_rate is 0.0 and Vera's REJECTS
    # does NOT leak into Boris's expressed_alignment!
    assert data["slice_a"]["reply_rate_confirmed"] == 0.0
    assert data["slice_a"]["expressed_alignment"]["disagreeing_count"] == 0
    assert data["slice_a"]["expressed_alignment"]["available"] is False


def test_turn_card_reply_count_excludes_self_and_unresolved_replies(tmp_path: Path) -> None:
    """Finding #5 regression: self-replies and unresolved-sender replies never inflate
    representative turn reply_count or override a turn replied to by another resolved participant.
    """
    session = _make_session()
    client = _make_client(session)
    corpus = Corpus(name="Clean Reply Count", language="ru")
    session.add(corpus)
    session.commit()

    base = datetime(2025, 5, 1, 10, 0, tzinfo=UTC)
    _import_json(
        session,
        tmp_path,
        corpus,
        [
            {
                "id": 1,
                "type": "message",
                "date": base.isoformat(),
                "from": "Анна",
                "from_id": "u1",
                "text": "Сообщение 1 с самоответом и анонимным ответом.",
            },
            {
                "id": 2,
                "type": "message",
                "date": (base + timedelta(minutes=1)).isoformat(),
                "from": "Анна",
                "from_id": "u1",
                "reply_to_message_id": 1,
                "text": "Дополнение самой Анны.",
            },
            {
                "id": 3,
                "type": "message",
                "date": (base + timedelta(minutes=2)).isoformat(),
                "from": None,
                "from_id": None,
                "reply_to_message_id": 1,
                "text": "Анонимный отклик.",
            },
            {
                "id": 4,
                "type": "message",
                "date": (base + timedelta(hours=1)).isoformat(),
                "from": "Анна",
                "from_id": "u1",
                "text": "Сообщение 4 с ответом Бориса.",
            },
            {
                "id": 5,
                "type": "message",
                "date": (base + timedelta(hours=1, minutes=5)).isoformat(),
                "from": "Борис",
                "from_id": "u2",
                "reply_to_message_id": 4,
                "text": "Борис отвечает Анне.",
            },
        ],
    )
    alice_id = session.scalar(
        select(Participant.id).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Анна"
        )
    )
    assert alice_id is not None

    pp = client.get(f"/api/corpora/{corpus.id}/participants/{alice_id}/portrait").json()
    assert pp["incoming_reception"]["explicit_replies_received"] == 1
    top_turn = pp["outgoing_contributions"]["representative_turns"][0]
    assert "Сообщение 4" in top_turn["excerpt"]
    assert top_turn["reply_count"] == 1


def test_kitagawa_reversal_lead_uses_common_support_change_when_strata_dropped(
    tmp_path: Path,
) -> None:
    """Finding #6 regression: when an unmatched stratum exists only in the late period,
    lead-kitagawa-reversal reports total_common_change_pp (matching within + composition).
    """
    session = _make_session()
    client = _make_client(session)
    corpus = Corpus(name="Dropped Stratum Kitagawa", language="ru")
    session.add(corpus)
    session.commit()

    base = datetime(2025, 6, 1, 10, 0, tzinfo=UTC)
    long_body = "Длинный аналитический комментарий с разбором аргументов " * 5
    med_body = (
        "Средний по длине комментарий строго между пятьюдесятью "
        "и двумястами символами для проверки исключённой страты."
    )
    msgs: list[dict] = []
    mid = 1

    # Early: 5 short chains (10/15 = 66.7%), 2 unreplied long (0/2 = 0%), ZERO medium
    for chain in range(5):
        t0 = base + timedelta(days=chain)
        m1 = mid
        msgs.append(
            {
                "id": m1,
                "type": "message",
                "date": t0.isoformat(),
                "from": "Анна",
                "from_id": "u1",
                "text": f"Тезис {chain}",
            }
        )
        mid += 1
        m2 = mid
        msgs.append(
            {
                "id": m2,
                "type": "message",
                "date": (t0 + timedelta(minutes=5)).isoformat(),
                "from": "Борис",
                "from_id": "u2",
                "reply_to_message_id": m1,
                "text": f"Ок {chain}",
            }
        )
        mid += 1
        msgs.append(
            {
                "id": mid,
                "type": "message",
                "date": (t0 + timedelta(minutes=10)).isoformat(),
                "from": "Вера",
                "from_id": "u3",
                "reply_to_message_id": m2,
                "text": f"Да {chain}",
            }
        )
        mid += 1
    for idx in range(2):
        msgs.append(
            {
                "id": mid,
                "type": "message",
                "date": (base + timedelta(days=5, hours=idx)).isoformat(),
                "from": "Анна",
                "from_id": "u1",
                "text": f"{long_body} {idx}",
            }
        )
        mid += 1

    split_dt = base + timedelta(days=10)

    # Late: 4-turn short chain (3/4 = 75%), 14 long (3/14 = 21.4%), PLUS 25 medium turns!
    t_late = base + timedelta(days=11)
    prev = None
    for idx, (n, u) in enumerate([("Анна", "u1"), ("Борис", "u2"), ("Вера", "u3"), ("Анна", "u1")]):
        rec: dict = {
            "id": mid,
            "type": "message",
            "date": (t_late + timedelta(minutes=5 * idx)).isoformat(),
            "from": n,
            "from_id": u,
            "text": f"Кратко {idx}",
        }
        if prev is not None:
            rec["reply_to_message_id"] = prev
        msgs.append(rec)
        prev = mid
        mid += 1
    for idx in range(3):
        a = mid
        msgs.append(
            {
                "id": a,
                "type": "message",
                "date": (base + timedelta(days=12, hours=idx)).isoformat(),
                "from": "Анна",
                "from_id": "u1",
                "text": f"{long_body} L{idx}",
            }
        )
        mid += 1
        msgs.append(
            {
                "id": mid,
                "type": "message",
                "date": (base + timedelta(days=12, hours=idx, minutes=5)).isoformat(),
                "from": "Борис",
                "from_id": "u2",
                "reply_to_message_id": a,
                "text": f"{long_body} R{idx}",
            }
        )
        mid += 1
    for idx in range(8):
        msgs.append(
            {
                "id": mid,
                "type": "message",
                "date": (base + timedelta(days=13, hours=idx)).isoformat(),
                "from": "Вера",
                "from_id": "u3",
                "text": f"{long_body} N{idx}",
            }
        )
        mid += 1
    # Late-only medium chain of 25 turns (24/25 = 96% -> makes pooled total_change_pp POSITIVE!)
    prev_m = None
    for idx in range(25):
        n, u = [("Анна", "u1"), ("Борис", "u2"), ("Вера", "u3")][idx % 3]
        rec_m: dict = {
            "id": mid,
            "type": "message",
            "date": (base + timedelta(days=14, minutes=idx)).isoformat(),
            "from": n,
            "from_id": u,
            "text": f"{med_body} #{idx}",
        }
        if prev_m is not None:
            rec_m["reply_to_message_id"] = prev_m
        msgs.append(rec_m)
        prev_m = mid
        mid += 1

    _import_json(session, tmp_path, corpus, msgs)
    gp = client.get(
        f"/api/corpora/{corpus.id}/group-portrait",
        params={"split_at": split_dt.isoformat(), "censor_window_hours": 0},
    ).json()
    res = gp["period_comparison"]["all_participants"]["result"]
    kit = res["kitagawa_decomposition"]
    assert res["total_change_pp"] > 0
    assert kit["total_common_change_pp"] < 0
    assert kit["direction_reversal"] is True
    lead = next(
        item for item in gp["discovery_leads"] if item["lead_id"] == "lead-kitagawa-reversal"
    )
    assert f"{kit['total_common_change_pp']:+.1f} п.п." in lead["summary"]


def test_invalid_split_at_and_whitespace_params_return_422_on_sparse_snapshot(
    tmp_path: Path,
) -> None:
    """Finding #7 regression: invalid dates and whitespace params return 422 even on 1-msg chat."""
    session = _make_session()
    client = _make_client(session)
    corpus = Corpus(name="Single Msg Validation", language="ru")
    session.add(corpus)
    session.commit()

    _import_json(
        session,
        tmp_path,
        corpus,
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-07-01T10:00:00+00:00",
                "from": "Анна",
                "from_id": "u1",
                "text": "Одна реплика",
            }
        ],
    )
    alice_id = session.scalar(select(Participant.id).where(Participant.corpus_id == corpus.id))
    assert alice_id is not None

    assert (
        client.get(
            f"/api/corpora/{corpus.id}/group-portrait", params={"split_at": "not-a-date"}
        ).status_code
        == 422
    )
    assert (
        client.get(
            f"/api/corpora/{corpus.id}/group-portrait", params={"split_at": "   "}
        ).status_code
        == 422
    )
    assert (
        client.get(
            f"/api/corpora/{corpus.id}/participants/{alice_id}/compare",
            params={"dimension": "period", "slice_a": "not-a-date"},
        ).status_code
        == 422
    )
    assert (
        client.get(
            f"/api/corpora/{corpus.id}/participants/{alice_id}/compare",
            params={"dimension": "purpose", "slice_b": "   "},
        ).status_code
        == 422
    )


def test_newer_completed_empty_cg_run_does_not_resurrect_stale_alignment(tmp_path: Path) -> None:
    """Finding #8 regression: if a newer completed conversation-graph run yields 0 DiscourseRelation
    rows, portraits report unavailable instead of falling back to an older completed run.
    """
    session = _make_session()
    client = _make_client(session)
    corpus = Corpus(name="Empty Newer CG Run", language="ru")
    session.add(corpus)
    session.commit()

    base = datetime(2025, 8, 1, 10, 0, tzinfo=UTC)
    snap_id = _import_json(
        session,
        tmp_path,
        corpus,
        [
            {
                "id": 1,
                "type": "message",
                "date": base.isoformat(),
                "from": "Анна",
                "from_id": "u1",
                "text": "Тезис Анны.",
            },
            {
                "id": 2,
                "type": "message",
                "date": (base + timedelta(minutes=5)).isoformat(),
                "from": "Борис",
                "from_id": "u2",
                "reply_to_message_id": 1,
                "text": "Согласен с Анной.",
            },
        ],
    )
    parts = {
        p.display_name: p.id
        for p in session.scalars(select(Participant).where(Participant.corpus_id == corpus.id))
    }
    msg_by_ext = {int(m.external_id): m.id for m in session.scalars(select(Message)).all()}
    rev_by_msg = {r.message_id: r.id for r in session.scalars(select(MessageRevision)).all()}

    old_run = AnalysisRun(
        snapshot_id=snap_id,
        run_type="conversation-graph",
        status="completed",
        progress=1.0,
        configuration={},
        created_at=base,
    )
    new_run = AnalysisRun(
        snapshot_id=snap_id,
        run_type="conversation-graph",
        status="completed",
        progress=1.0,
        configuration={},
        created_at=base + timedelta(hours=1),
    )
    session.add_all([old_run, new_run])
    session.flush()
    ann = Annotation(
        snapshot_id=snap_id,
        run_id=old_run.id,
        object_type="message_pair",
        object_id=msg_by_ext[2],
        kind="discourse_relation",
        value={"relation_type": "ACCEPTS", "target_message_id": msg_by_ext[1]},
        evidence=[],
        status="provisional",
        alternatives=[],
        provenance={},
    )
    session.add(ann)
    session.flush()
    session.add(
        DiscourseRelation(
            run_id=old_run.id,
            snapshot_id=snap_id,
            source_message_id=msg_by_ext[2],
            source_revision_id=rev_by_msg[msg_by_ext[2]],
            target_message_id=msg_by_ext[1],
            target_revision_id=rev_by_msg[msg_by_ext[1]],
            relation_type="ACCEPTS",
            annotation_id=ann.id,
            scoring_method="rules-ru-v1",
            raw_score=0.9,
            status="provisional",
        )
    )
    session.commit()

    pp = client.get(f"/api/corpora/{corpus.id}/participants/{parts['Анна']}/portrait").json()
    align = pp["incoming_reception"]["expressed_alignment_received"]
    assert align["available"] is False
    assert align["agreeing_count"] == 0
    assert align["total_classified"] == 0


def test_partner_compare_default_slice_b_excludes_bystander_replies_and_alignment(
    tmp_path: Path,
) -> None:
    """Round-2 Finding #1 regression: in a symmetric 4-party conversation where bystander Carol
    replies with REJECTS to both M2 (Alice->Boris) and M5 (Alice->Vera), default partner
    comparison (slice_b=None) matches explicit slice_b=Vera (0.0 vs 0.0, total_change_pp=0.0).
    """
    session = _make_session()
    client = _make_client(session)
    corpus = Corpus(name="Symmetric 4-Party Partner", language="ru")
    session.add(corpus)
    session.commit()

    base = datetime(2025, 9, 1, 10, 0, tzinfo=UTC)
    snap_id = _import_json(
        session,
        tmp_path,
        corpus,
        [
            {
                "id": 1,
                "type": "message",
                "date": base.isoformat(),
                "from": "Борис",
                "from_id": "u2",
                "text": "Реплика Бориса.",
            },
            {
                "id": 2,
                "type": "message",
                "date": (base + timedelta(minutes=5)).isoformat(),
                "from": "Анна",
                "from_id": "u1",
                "reply_to_message_id": 1,
                "text": "Ответ Анны Борису.",
            },
            {
                "id": 3,
                "type": "message",
                "date": (base + timedelta(minutes=10)).isoformat(),
                "from": "Карина",
                "from_id": "u4",
                "reply_to_message_id": 2,
                "text": "Карина вмешивается против M2.",
            },
            {
                "id": 4,
                "type": "message",
                "date": (base + timedelta(hours=1)).isoformat(),
                "from": "Вера",
                "from_id": "u3",
                "text": "Реплика Веры.",
            },
            {
                "id": 5,
                "type": "message",
                "date": (base + timedelta(hours=1, minutes=5)).isoformat(),
                "from": "Анна",
                "from_id": "u1",
                "reply_to_message_id": 4,
                "text": "Ответ Анны Вере.",
            },
            {
                "id": 6,
                "type": "message",
                "date": (base + timedelta(hours=1, minutes=10)).isoformat(),
                "from": "Карина",
                "from_id": "u4",
                "reply_to_message_id": 5,
                "text": "Карина вмешивается против M5.",
            },
            {
                "id": 7,
                "type": "message",
                "date": (base + timedelta(days=5)).isoformat(),
                "from": "Вера",
                "from_id": "u3",
                "text": "Конец окна наблюдений.",
            },
        ],
    )
    parts = {
        p.display_name: p.id
        for p in session.scalars(select(Participant).where(Participant.corpus_id == corpus.id))
    }
    msg_by_ext = {int(m.external_id): m.id for m in session.scalars(select(Message)).all()}
    rev_by_msg = {r.message_id: r.id for r in session.scalars(select(MessageRevision)).all()}

    run = AnalysisRun(
        snapshot_id=snap_id,
        run_type="conversation-graph",
        status="completed",
        progress=1.0,
        configuration={},
    )
    session.add(run)
    session.flush()
    ann = Annotation(
        snapshot_id=snap_id,
        run_id=run.id,
        object_type="message_pair",
        object_id=msg_by_ext[3],
        kind="discourse_relation",
        value={"relation_type": "REJECTS", "target_message_id": msg_by_ext[2]},
        evidence=[],
        status="provisional",
        alternatives=[],
        provenance={},
    )
    session.add(ann)
    session.flush()
    for src_ext, tgt_ext in ((3, 2), (6, 5)):
        session.add(
            DiscourseRelation(
                run_id=run.id,
                snapshot_id=snap_id,
                source_message_id=msg_by_ext[src_ext],
                source_revision_id=rev_by_msg[msg_by_ext[src_ext]],
                target_message_id=msg_by_ext[tgt_ext],
                target_revision_id=rev_by_msg[msg_by_ext[tgt_ext]],
                relation_type="REJECTS",
                annotation_id=ann.id,
                scoring_method="rules-ru-v1",
                raw_score=0.9,
                status="provisional",
            )
        )
    session.commit()

    default_cmp = client.get(
        f"/api/corpora/{corpus.id}/participants/{parts['Анна']}/compare",
        params={"dimension": "partner", "slice_a": parts["Борис"]},
    ).json()
    explicit_cmp = client.get(
        f"/api/corpora/{corpus.id}/participants/{parts['Анна']}/compare",
        params={
            "dimension": "partner",
            "slice_a": parts["Борис"],
            "slice_b": parts["Вера"],
        },
    ).json()

    for res in (default_cmp, explicit_cmp):
        assert res["slice_a"]["reply_rate_confirmed"] == 0.0
        assert res["slice_b"]["reply_rate_confirmed"] == 0.0
        assert res["slice_a"]["representative_turns"][0]["reply_count"] == 0
        assert res["slice_b"]["representative_turns"][0]["reply_count"] == 0
        assert res["slice_a"]["expressed_alignment"]["disagreeing_count"] == 0
        assert res["slice_b"]["expressed_alignment"]["disagreeing_count"] == 0
        assert res["reply_rate_comparison"]["result"]["total_change_pp"] == 0.0


def test_available_lenses_implicit_explicit_s2_consistency_and_target_reply_count(
    tmp_path: Path,
) -> None:
    """Round-2 Findings #2 & #3 regression:
    - available_lenses uses placement lenses BEFORE lens filtering;
    - GET /group-portrait and GET /group-portrait?snapshot_id={S2} agree identically on S2;
    - incoming_examples[0].target_turn.reply_count matches representative_turns[0].reply_count.
    """
    session = _make_session()
    client = _make_client(session)
    corpus = Corpus(name="Lenses & Turn Counts", language="ru")
    session.add(corpus)
    session.commit()

    base = datetime(2025, 10, 1, 10, 0, tzinfo=UTC)
    s1_msgs = [
        {
            "id": 1,
            "type": "message",
            "date": base.isoformat(),
            "from": "Анна",
            "from_id": "u1",
            "text": "Тезис Анны для двух откликов.",
        },
        {
            "id": 2,
            "type": "message",
            "date": (base + timedelta(minutes=5)).isoformat(),
            "from": "Борис",
            "from_id": "u2",
            "reply_to_message_id": 1,
            "text": "Первый ответ от Бориса?",
        },
        {
            "id": 3,
            "type": "message",
            "date": (base + timedelta(minutes=10)).isoformat(),
            "from": "Вера",
            "from_id": "u3",
            "reply_to_message_id": 1,
            "text": "Второй ответ от Веры.",
        },
    ]
    s1_id = _import_json(session, tmp_path, corpus, s1_msgs, filename="s1.json")
    s2_id = _import_json(
        session,
        tmp_path,
        corpus,
        s1_msgs
        + [
            {
                "id": 4,
                "type": "message",
                "date": (base + timedelta(days=3)).isoformat(),
                "from": "Борис",
                "from_id": "u2",
                "text": "Продолжение в S2.",
            }
        ],
        filename="s2.json",
    )
    parts = {
        p.display_name: p.id
        for p in session.scalars(select(Participant).where(Participant.corpus_id == corpus.id))
    }
    msg_by_ext = {int(m.external_id): m.id for m in session.scalars(select(Message)).all()}
    rev_by_msg = {r.message_id: r.id for r in session.scalars(select(MessageRevision)).all()}

    ev = client.post(
        f"/api/corpora/{corpus.id}/evidence-sets",
        json={
            "snapshot_id": s1_id,
            "title": "S1 evidence",
            "question": "Как участники откликаются?",
            "items": [
                {
                    "message_id": msg_by_ext[1],
                    "revision_id": rev_by_msg[msg_by_ext[1]],
                    "role": "support",
                }
            ],
        },
    ).json()
    for key, rev_lens, place_lens in (
        ("k-cult", "cultural", "cultural"),
        ("k-hist-rel", "historical", "relational"),
    ):
        resp = client.post(
            f"/api/corpora/{corpus.id}/interpretations",
            json={
                "interpretation_key": key,
                "snapshot_id": s1_id,
                "evidence_set_id": ev["id"],
                "lens": rev_lens,
                "subject_type": "group",
                "claim": f"Вывод {key}",
                "scope_statement": "Снимок S1",
                "placements": [
                    {"view_type": "group", "subject_id": None, "lens": place_lens},
                ],
            },
        )
        assert resp.status_code == 201, resp.text

    # Placement lenses preserved BEFORE lens filter
    gp_rel = client.get(
        f"/api/corpora/{corpus.id}/group-portrait",
        params={"snapshot_id": s1_id, "lens": "relational"},
    ).json()
    assert len(gp_rel["live_claims"]["items"]) == 1
    assert gp_rel["live_claims"]["available_lenses"] == ["cultural", "relational"]

    gp_empty = client.get(
        f"/api/corpora/{corpus.id}/group-portrait",
        params={"snapshot_id": s1_id, "lens": "personal"},
    ).json()
    assert gp_empty["live_claims"]["items"] == []
    assert gp_empty["live_claims"]["available_lenses"] == ["cultural", "relational"]

    # Implicit latest S2 and explicit snapshot_id=S2 agree identically
    gp_implicit_s2 = client.get(f"/api/corpora/{corpus.id}/group-portrait").json()
    gp_explicit_s2 = client.get(
        f"/api/corpora/{corpus.id}/group-portrait", params={"snapshot_id": s2_id}
    ).json()
    assert gp_implicit_s2["snapshot_id"] == s2_id
    assert len(gp_implicit_s2["live_claims"]["items"]) == 2
    assert len(gp_explicit_s2["live_claims"]["items"]) == 2
    assert gp_explicit_s2["live_claims"]["available_lenses"] == ["cultural", "relational"]

    # Finding #3: target_turn.reply_count matches representative_turns[0].reply_count == 2
    pp = client.get(
        f"/api/corpora/{corpus.id}/participants/{parts['Анна']}/portrait",
        params={"snapshot_id": s1_id},
    ).json()
    assert pp["outgoing_contributions"]["representative_turns"][0]["reply_count"] == 2
    assert pp["incoming_reception"]["incoming_examples"][0]["target_turn"]["reply_count"] == 2


def test_portrait_live_claims_echoes_requested_lens(tmp_path: Path) -> None:
    """Slice 11 regression: portraits echo live_claims['lens'] == requested lens."""
    session = _make_session()
    client = _make_client(session)
    corpus = Corpus(name="Lens Echo", language="ru")
    session.add(corpus)
    session.commit()

    base = datetime(2025, 11, 1, 10, 0, tzinfo=UTC)
    _import_json(
        session,
        tmp_path,
        corpus,
        [
            {
                "id": 1,
                "type": "message",
                "date": base.isoformat(),
                "from": "Анна",
                "from_id": "u1",
                "text": "Тестовое сообщение для проверки эха линзы.",
            }
        ],
    )
    alice_id = session.scalar(
        select(Participant.id).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Анна"
        )
    )
    assert alice_id is not None

    gp = client.get(
        f"/api/corpora/{corpus.id}/group-portrait", params={"lens": "relational"}
    ).json()
    assert gp["live_claims"]["lens"] == "relational"

    gp_all = client.get(f"/api/corpora/{corpus.id}/group-portrait").json()
    assert gp_all["live_claims"]["lens"] is None

    pp = client.get(
        f"/api/corpora/{corpus.id}/participants/{alice_id}/portrait",
        params={"lens": "cultural"},
    ).json()
    assert pp["live_claims"]["lens"] == "cultural"



def test_reply_activity_day_boundary_detail_limit_and_snapshot_isolation(tmp_path: Path) -> None:
    session = _make_session()
    client = _make_client(session)
    corpus = Corpus(name="Reply activity bounds", language="ru")
    session.add(corpus)
    session.commit()

    def _msg(i: int, date: str) -> dict:
        return {
            "id": i,
            "type": "message",
            "date": date,
            "from": "Анна",
            "from_id": "u1",
            "text": f"Синтетическая реплика {i}",
        }

    first = [_msg(1, "2025-03-01T23:59:59Z"), _msg(2, "2025-03-02T00:00:00Z")]
    _import_json(session, tmp_path, corpus, first)
    url = f"/api/corpora/{corpus.id}/group-portrait"
    s1 = client.get(url).json()
    assert [d["date"] for d in s1["reply_activity"]["days"]] == ["2025-03-01", "2025-03-02"]
    assert len(s1["reply_activity"]["message_outcomes"]) == 2
    # One second across midnight is one conversation, and there is no other to compare it with.
    assert s1["reply_activity"]["talk_words"] == [
        {"first_message_id": s1["reply_activity"]["message_outcomes"][0]["message_id"], "words": []}
    ]

    later = [_msg(i, f"2025-04-01T{i // 60:02d}:{i % 60:02d}:00Z") for i in range(3, 202)]
    _import_json(session, tmp_path, corpus, first + later)
    s2 = client.get(url).json()
    assert s2["snapshot_id"] != s1["snapshot_id"]
    assert s2["coverage"]["total_messages"] == 201
    assert s2["reply_activity"]["message_outcomes"] is None  # one message over the limit
    assert s2["reply_activity"]["talk_words"] is None

    pinned = client.get(url, params={"snapshot_id": s1["snapshot_id"]}).json()
    assert pinned["reply_activity"] == s1["reply_activity"]


def _archive_with_join_events() -> list[dict]:
    """Six messages of two people between two join events."""
    start = datetime(2025, 1, 1, 10, 0, tzinfo=UTC)
    people = [("Анна", "u1"), ("Борис", "u2")]
    messages: list[dict] = []
    for index, (name, sender) in enumerate(people, start=1):
        messages.append(
            {
                "id": index,
                "type": "service",
                "date": (start + timedelta(minutes=index)).isoformat(),
                "actor": name,
                "actor_id": sender,
                "action": "join_group_by_link",
                "text": "",
            }
        )
    for index in range(6):
        name, sender = people[index % 2]
        message = {
            "id": 10 + index,
            "type": "message",
            "date": (start + timedelta(days=1 + index)).isoformat(),
            "from": name,
            "from_id": sender,
            "text": f"Обсуждаем план номер {index}",
        }
        if index == 0:
            message["reply_to_message_id"] = 1
        messages.append(message)
    return messages


def _assert_service_events_are_not_counted(
    session: Session, corpus_id: str, snapshot_id: str
) -> None:
    from prometheus_observatory.facts_pack import _HEADER_STRUCT, FactsPackService
    from prometheus_observatory.mcp_observatory.grounding import parse_russian_time_expr
    from prometheus_observatory.mcp_observatory.period_dossiers import PeriodScope
    from prometheus_observatory.models import CorpusSnapshot
    from prometheus_observatory.portraits import PortraitService

    portraits = PortraitService(session)
    roster = portraits.list_participants_roster(corpus_id, snapshot_id=snapshot_id)
    group = portraits.get_group_portrait(corpus_id, snapshot_id=snapshot_id)
    people = [
        portraits.get_participant_portrait(corpus_id, row["id"], snapshot_id=snapshot_id)
        for row in roster["participants"]
    ]
    pack, _etag, _snapshot = FactsPackService(session).build_raw_pack(
        corpus_id, snapshot_id=snapshot_id
    )
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    assert snapshot is not None
    ctx = portraits._load_snapshot_context(
        corpus_id, snapshot, censor_window_hours=24.0, include_discourse=False
    )
    bounds = parse_russian_time_expr(
        "2025-01", archive_min=ctx["archive_min_dt"], archive_max=ctx["archive_max_dt"]
    )
    scope = PeriodScope(ctx, bounds)

    totals = {
        "roster": sum(row["snapshot_message_count"] for row in roster["participants"]),
        "group": group["coverage"]["total_messages"],
        "people": sum(p["coverage"]["participant_messages_count"] for p in people),
        "facts_pack": _HEADER_STRUCT.unpack_from(pack)[2],
        "period": len(scope.ids),
    }
    assert totals == dict.fromkeys(totals, 6)
    assert group["coverage"]["missing_reply_targets_count"] == 1
    assert group["coverage"]["explicit_replies_in_snapshot"] == 0
    assert group["archive_min_sent_at"].startswith("2025-01-02")


def test_service_events_do_not_count_as_messages(tmp_path: Path) -> None:
    from prometheus_observatory.atlas import AtlasService
    from prometheus_observatory.identity import ParticipantIdentityService

    session = _make_session()
    corpus = Corpus(name="Служебные события", language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(session, tmp_path, corpus, _archive_with_join_events())
    _assert_service_events_are_not_counted(session, corpus.id, snapshot_id)

    identity = ParticipantIdentityService(session)
    options = identity.list_unresolved_senders(corpus.id, snapshot_id=snapshot_id)["participants"]
    assert [row["snapshot_message_count"] for row in options] == [3, 3]
    _snap, counts = identity._snapshot_message_counts(corpus.id, snapshot_id)
    assert sorted(counts.values()) == [3, 3]
    first, second = (row["id"] for row in options)
    pair = AtlasService(session).get_pair_atlas(
        corpus.id, first, second, snapshot_id=snapshot_id
    )
    assert pair["baseline"]["a_total_messages"] == 3
    assert pair["baseline"]["b_total_messages"] == 3


def test_group_portrait_lists_newcomers_without_a_reply(tmp_path: Path) -> None:
    session = _make_session()
    client = _make_client(session)
    corpus = Corpus(name="Новички", language="ru")
    session.add(corpus)
    session.commit()
    start = datetime(2025, 1, 1, 10, 0, tzinfo=UTC)
    messages: list[dict] = []

    def say(person: str, after: timedelta, reply_to: int | None = None) -> int:
        message_id = len(messages) + 1
        message = {
            "id": message_id,
            "type": "message",
            "date": (start + after).isoformat(),
            "from": person,
            "from_id": f"id-{person}",
            "text": f"Сообщение участника {person}",
        }
        if reply_to is not None:
            message["reply_to_message_id"] = reply_to
        messages.append(message)
        return message_id

    day = timedelta(days=1)
    say("Хозяин", timedelta())
    say("Ранний", 30 * day)
    answered = say("Ответили", 100 * day)
    say("Хозяин", 100 * day + timedelta(hours=2), answered)
    ignored = say("Молчание", 110 * day)
    say("Молчание", 112 * day, ignored)
    say("Молчание", 130 * day)
    late = say("Поздно", 120 * day)
    say("Хозяин", 122 * day, late)
    say("Недавний", 150 * day)
    say("Хозяин", 150 * day + timedelta(hours=5))
    snapshot_id = _import_json(session, tmp_path, corpus, messages)

    data = client.get(f"/api/corpora/{corpus.id}/group-portrait?snapshot_id={snapshot_id}").json()
    entries = data["cultural_and_social_entries"]
    assert entries["newcomers_total"] == 4
    assert entries["newcomers_answered_within_24h"] == 1
    assert entries["newcomers_outcome_unknown"] == 1
    rows = entries["newcomers_without_reply"]
    assert [row["participant_name"] for row in rows] == ["Поздно", "Молчание"]
    assert [row["messages_in_first_7_days"] for row in rows] == [1, 2]
    assert rows[1]["first_message_at"] == (start + 110 * day).isoformat()
    welcome = entries["first_observed_welcomes"][0]
    assert set(rows[1]["opening_turn"]) == set(welcome["opening_turn"])
    assert rows[1]["opening_turn"]["sender_id"] == rows[1]["participant_id"]
    assert rows[1]["opening_turn"]["excerpt"] == "Сообщение участника Молчание"
    assert rows[0]["opening_turn"]["reply_count"] == 1


def test_newcomers_without_a_reply_are_limited_to_ten(tmp_path: Path) -> None:
    session = _make_session()
    client = _make_client(session)
    corpus = Corpus(name="Много новичков", language="ru")
    session.add(corpus)
    session.commit()
    start = datetime(2025, 1, 1, tzinfo=UTC)
    offsets = [0, *range(100, 112), 200]
    messages = [
        {
            "id": index + 1,
            "type": "message",
            "date": (start + timedelta(days=offset)).isoformat(),
            "from": f"Человек {offset}",
            "from_id": f"u{offset}",
            "text": "Привет всем",
        }
        for index, offset in enumerate(offsets)
    ]
    snapshot_id = _import_json(session, tmp_path, corpus, messages)
    data = client.get(f"/api/corpora/{corpus.id}/group-portrait?snapshot_id={snapshot_id}").json()
    entries = data["cultural_and_social_entries"]
    assert entries["newcomers_total"] == 13
    assert entries["newcomers_outcome_unknown"] == 1
    assert [row["participant_name"] for row in entries["newcomers_without_reply"]] == [
        f"Человек {offset}" for offset in range(111, 101, -1)
    ]


def test_participant_score_reads_the_whole_snapshot(tmp_path: Path) -> None:
    """The score plots only the latest turns, but its totals and statuses cover everything."""
    session = _make_session()
    client = _make_client(session)
    corpus = Corpus(name="Score", language="ru")
    session.add(corpus)
    session.commit()

    base = datetime(2025, 1, 1, 12, 0, tzinfo=UTC)
    messages: list[dict] = []

    def say(who: str, at: datetime, text: str, reply_to: int | None = None) -> int:
        number = len(messages) + 1
        item = {
            "id": number,
            "type": "message",
            "date": at.isoformat(),
            "from": who,
            "from_id": f"u-{who}",
            "text": text,
        }
        if reply_to is not None:
            item["reply_to_message_id"] = reply_to
        messages.append(item)
        return number

    # 30 days; every day Анна speaks once, Борис answers on even days only.
    for day in range(30):
        at = base + timedelta(days=day)
        own = say("Анна", at, f"Реплика Анны {day}")
        if day % 2 == 0:
            say("Борис", at + timedelta(minutes=1), f"Ответ {day}", reply_to=own)
        say("Вера", at + timedelta(minutes=2), f"Другое {day}")
    # The latest turn answers an old one of her own, which must not join the plotted turns.
    say("Вера", base + timedelta(days=40), "Конец архива")
    say("Анна", base + timedelta(days=41), "Реплика Анны 30", reply_to=1)
    _import_json(session, tmp_path, corpus, messages)

    anna = session.scalar(
        select(Participant.id).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Анна"
        )
    )
    score = client.get(f"/api/corpora/{corpus.id}/participants/{anna}/portrait").json()["score"]

    assert score["own_total"] == 31
    assert score["own_answered"] == 15
    assert score["own_unanswered"] == 15
    assert score["own_unknown"] == 1
    assert score["own_shown"] == 16

    shown = score["messages"]
    own_shown = [m for m in shown if m["own"]]
    assert [m["excerpt"] for m in own_shown] == [f"Реплика Анны {day}" for day in range(15, 31)]
    assert [m["status"] for m in own_shown[:2]] == ["unanswered", "answered"]
    assert all(m["status"] is None for m in shown if not m["own"])
    assert shown == sorted(shown, key=lambda m: m["sent_at"])

    by_id = {m["message_id"]: m for m in shown}
    assert len(score["replies"]) == 7
    for reply in score["replies"]:
        assert by_id[reply["source_id"]]["sender_name"] == "Борис"
        assert by_id[reply["target_id"]]["own"]

    url = f"/api/corpora/{corpus.id}/participants/{anna}/score"
    older = client.get(url, params={"page": 1}).json()
    assert (older["own_total"], older["own_offset"], older["own_shown"]) == (31, 16, 15)
    assert [m["excerpt"] for m in older["messages"] if m["own"]] == [
        f"Реплика Анны {day}" for day in range(15)
    ]
    assert client.get(url).json() == score
    assert client.get(url, params={"page": 2}).json()["messages"] == []
    assert client.get(url, params={"page": -1}).status_code == 422
