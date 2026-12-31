"""End-to-end tests for Adaptive MCP Tools, XS_HARNESS, and JSON-RPC 2.0 MCP Server (Slice 3)."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from prometheus_observatory.database import (
    Base,
    create_configured_engine,
    create_read_only_engine,
)
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.mcp_observatory import (
    LoopbackOpenAIAdapter,
    ModelProfile,
    ObservatoryMCPServer,
    ObservatoryToolbox,
    Sub9BHarness,
)
from prometheus_observatory.mcp_observatory.__main__ import main as cli_main
from prometheus_observatory.models import (
    AnalysisRun,
    Annotation,
    Corpus,
    DiscourseRelation,
    Message,
    MessageRevision,
    RetrievalTrace,
)
from prometheus_observatory.object_store import ContentAddressedStore


def _build_community_archive(tmp_path: Path) -> tuple[str, Session, str, str, str]:
    db_path = tmp_path / "tools_server.db"
    db_url = f"sqlite:///{db_path}"
    engine = create_configured_engine(db_url)
    Base.metadata.create_all(engine)
    session = Session(engine, expire_on_commit=False)

    corpus = Corpus(name="Клуб практиков", language="ru")
    session.add(corpus)
    session.commit()

    base = datetime(2025, 1, 1, 10, 0, tzinfo=UTC)
    s1_messages: list[dict[str, Any]] = [
        # Early period (Jan): active Q&A + warm welcome + qualified term
        {
            "id": 1,
            "type": "message",
            "date": (base + timedelta(days=0)).isoformat(),
            "from": "Анна",
            "from_id": "u1",
            "text": "Добро пожаловать в клуб! Калибровка выборки работает только при N > 50.",
        },
        {
            "id": 2,
            "type": "message",
            "date": (base + timedelta(days=0, minutes=10)).isoformat(),
            "from": "Дима",
            "from_id": "u2",
            "reply_to_message_id": 1,
            "text": "Спасибо! Но при малых выборках нужны ручные проверки и исходные цитаты?",
        },
        {
            "id": 3,
            "type": "message",
            "date": (base + timedelta(days=0, minutes=20)).isoformat(),
            "from": "Анна",
            "from_id": "u1",
            "reply_to_message_id": 2,
            "text": "Да, полностью согласна с этим уточнением про малые выборки.",
        },
        {
            "id": 4,
            "type": "message",
            "date": (base + timedelta(days=2)).isoformat(),
            "from": "Елена",
            "from_id": "u3",
            "text": "Подскажите, как проверять калибровку выборки в новом протоколе?",
        },
        {
            "id": 5,
            "type": "message",
            "date": (base + timedelta(days=2, minutes=15)).isoformat(),
            "from": "Дима",
            "from_id": "u2",
            "reply_to_message_id": 4,
            "text": "Смотрите на общую опору Китагавы и не смешивайте разные периоды.",
        },
        {
            "id": 6,
            "type": "message",
            "date": (base + timedelta(days=3)).isoformat(),
            "from": "Анна",
            "from_id": "u1",
            "reply_to_message_id": 5,
            "text": "Поддерживаю, и ещё обязательно проверяйте границы Мански.",
        },
        # Later period (Apr): mixed replies, unanswered question, unresolved sender, retelling
        {
            "id": 7,
            "type": "message",
            "date": (base + timedelta(days=95)).isoformat(),
            "from": "Анна",
            "from_id": "u1",
            "text": "В новом сезоне все применяют калибровку выборки автоматически без оговорок.",
        },
        {
            "id": 8,
            "type": "message",
            "date": (base + timedelta(days=96)).isoformat(),
            "from": "Дима",
            "from_id": "u2",
            "reply_to_message_id": 7,
            "text": "Однако условие про N > 50 никуда не исчезло, иначе вывод искажается.",
        },
        {
            "id": 9,
            "type": "message",
            "date": (base + timedelta(days=98)).isoformat(),
            "from": "Елена",
            "from_id": "u3",
            "text": "Кто-нибудь проверял влияние пропущенных целей ответа на итог?",
        },
        {
            "id": 10,
            "type": "message",
            "date": (base + timedelta(days=99)).isoformat(),
            "from": None,
            "from_id": None,
            "text": "Реплика от удалённого аккаунта про калибровку выборки.",
        },
        {
            "id": 11,
            "type": "message",
            "date": (base + timedelta(days=99, hours=2)).isoformat(),
            "from": "Анна",
            "from_id": "u1",
            "text": "Финальный вопрос в конце архива в окне правого цензурирования?",
        },
    ]

    store = ContentAddressedStore(tmp_path / "objects")
    importer = ImportService(session)
    obj1 = store.put_stream(
        io.BytesIO(
            json.dumps(
                {"id": 500, "name": "Клуб", "messages": s1_messages}, ensure_ascii=False
            ).encode("utf-8")
        )
    )
    res1 = importer.import_object(corpus, obj1, "s1.json", "application/json", "telegram")

    # Snapshot S2 edits message 1 so we can verify historical S1 read_context never falls forward
    s2_messages = [dict(m) for m in s1_messages]
    s2_messages[0] = {
        **s2_messages[0],
        "edited": (base + timedelta(days=110)).isoformat(),
        "text": "Отредактированное приветствие в S2 без исходной формулы.",
    }
    obj2 = store.put_stream(
        io.BytesIO(
            json.dumps(
                {"id": 500, "name": "Клуб", "messages": s2_messages}, ensure_ascii=False
            ).encode("utf-8")
        )
    )
    res2 = importer.import_object(corpus, obj2, "s2.json", "application/json", "telegram")
    return db_url, session, corpus.id, res1.snapshot_id, res2.snapshot_id


def test_profile_tool_surfaces_and_all_compound_tools(tmp_path: Path) -> None:
    _db_url, session, corpus_id, s1_id, _s2_id = _build_community_archive(tmp_path)
    try:
        # Verify profile-specific tool counts across the full scale ladder
        expected_counts = {
            ModelProfile.ZERO_LLM: 0,
            ModelProfile.XS_HARNESS: 2,
            ModelProfile.S_TIGHT: 8,
            ModelProfile.M_BALANCED: 10,
            ModelProfile.L_DEEP: 11,
        }
        for prof, count in expected_counts.items():
            tb = ObservatoryToolbox(session, corpus_id, snapshot_id=s1_id, profile=prof)
            assert len(tb.list_tool_definitions()) == count

        # Exercise M_BALANCED full tool suite (all 8 tools)
        tb = ObservatoryToolbox(
            session,
            corpus_id,
            snapshot_id=s1_id,
            profile=ModelProfile.M_BALANCED,
            context_tokens=32768,
        )

        # 1. inspect_community (period_change + leave-one-out sensitivity)
        r_comm = tb.call_tool(
            "inspect_community",
            {"question_focus": "period_change", "exclude_top_speaker": True},
        )
        assert r_comm.ok is True
        assert "Разложение Китагавы" in r_comm.text or "Сдвиг доли" in r_comm.text
        assert "Границы Мански" in r_comm.text
        assert "Проверка устойчивости без самого активного участника" in r_comm.text

        # 2. find_evidence + handle creation + switch_unit + historical read_context
        r_ev1 = tb.call_tool("find_evidence", {"query": "калибровка выборки", "limit": 5})
        assert r_ev1.ok is True
        assert r_ev1.handle_id == "@H1" or r_ev1.handle_id is not None
        h1 = r_ev1.handle_id
        assert h1 is not None

        r_unit = tb.call_tool("read_and_check", {"action": "switch_unit", "target": h1})
        assert r_unit.ok is True
        assert r_unit.data["distinct_resolved_contributors"] >= 2

        # Historical S1 read_context must show frozen S1 text + warn about newer S2 revision!
        r_exact = tb.call_tool(
            "find_evidence", {"query": "Добро пожаловать в клуб", "mode": "exact", "limit": 2}
        )
        assert r_exact.ok is True
        assert r_exact.packed is not None and len(r_exact.packed.included_aliases) >= 1
        m_alias = r_exact.packed.included_aliases[0]
        r_ctx = tb.call_tool("read_and_check", {"action": "read_context", "target": m_alias})
        assert r_ctx.ok is True
        assert "N > 50" in r_ctx.text
        assert "Отредактированное приветствие в S2" not in r_ctx.text
        assert "более новая ревизия" in r_ctx.text

        # 3. inspect_person with inflected Russian name ("с Димой") + slice compare
        r_person = tb.call_tool("inspect_person", {"person": "с Димой", "compare_by": "purpose"})
        assert r_person.ok is True
        assert "Дима" in r_person.text
        assert "Внутриличностное сравнение (purpose)" in r_person.text

        # 4. inspect_pair (engagement vs alignment separation)
        r_pair = tb.call_tool("inspect_pair", {"person_a": "Анна", "person_b": "Дима"})
        assert r_pair.ok is True
        assert "Направленное взаимодействие" in r_pair.text
        assert "Выраженное согласие/несогласие" in r_pair.text

        # 5. trace_idea_or_term (catches earliest condition + later retelling + qualification)
        r_trace = tb.call_tool("trace_idea_or_term", {"query_or_thread": "калибровка выборки"})
        assert r_trace.ok is True
        assert "Первое наблюдаемое упоминание" in r_trace.text
        assert "оговорками" in r_trace.text

        # 6. combine_handles (set algebra excluding Anna)
        r_comb = tb.call_tool(
            "combine_handles",
            {
                "operation": "exclude_participant",
                "left_handle": h1,
                "filter_value": "Анна",
            },
        )
        assert r_comb.ok is True
        assert r_comb.handle_id is not None

        # 7. query_observatory_views across views (excluding unresolved senders)
        r_vp = tb.call_tool("query_observatory_views", {"view": "participants_summary"})
        assert r_vp.ok is True
        assert len(r_vp.data["rows"]) == 3  # Анна, Дима, Елена (NOT Deleted Account!)
        assert "неразрешённых сообщений исключено: 1" in r_vp.text

        r_vm = tb.call_tool("query_observatory_views", {"view": "monthly_activity"})
        assert r_vm.ok is True
        assert len(r_vm.data["rows"]) == 2  # 2025-01 and 2025-04

        r_vu = tb.call_tool("query_observatory_views", {"view": "unresolved_audit"})
        assert r_vu.ok is True
        assert r_vu.data["unresolved_count"] == 1

        # 8. Epistemic preflight blocks gated composite metrics
        r_block = tb.call_tool("find_evidence", {"query": "кто самый влиятельный в чате"})
        assert r_block.ok is True
        assert r_block.data.get("blocked") is True
        assert "DEFER-COMPOSITE" in r_block.text
    finally:
        session.close()


def test_xs_harness_inverted_loop_hallucination_recovery_and_micro_classifier(
    tmp_path: Path,
) -> None:
    _db_url, session, corpus_id, s1_id, _s2_id = _build_community_archive(tmp_path)

        # Non-loopback, localhost, and credentialed endpoints must be strictly forbidden (F20!)
    for bad_url in (
        "https://api.openai.com/v1",
        "http://localhost:11434/v1",
        "http://user:pw@127.0.0.1:11434/v1",
    ):
        with pytest.raises(PermissionError, match="LOCAL_ONLY forbids"):
            LoopbackOpenAIAdapter(base_url=bad_url, model="gpt-4o")

    class _MockHallucinatingTinyLLM:
        model = "mock-2b-q4"
        is_local = True

        def __init__(self, mode: str) -> None:
            self.mode = mode
            self.drafts = 0

        def generate_json(
            self, *, task: str, prompt: str, output_schema: dict[str, Any]
        ) -> dict[str, Any]:
            if task == "compile_intent_slots":
                return {
                    "intent": "period_change",
                    "person_a": None,
                    "person_b": None,
                    "topic": None,
                    "time_expr": None,
                }
            if task == "grounded_verbalize":
                self.drafts += 1
                if self.mode == "always_hallucinate":
                    return {"answer_ru": "Доля ответов упала на 87.6% по секретным данным @M99."}
                if self.mode == "fix_on_retry" and self.drafts == 1:
                    return {"answer_ru": "Доля ответов упала на 87.6%."}
                return {
                    "answer_ru": (
                        "Наблюдается сдвиг в снимке, однако границы Мански пересекают 0, "
                        "поэтому направление изменения остаётся открытым."
                    )
                }
            if task == "micro_classify_turn":
                cat = "ironic" if "автоматически" in prompt else "literal"
                return {"category": cat, "cue_quote": "калибровка"}
            raise RuntimeError(f"unexpected task {task}")

    try:
        # A) 0B ZERO_LLM mode produces verified deterministic Fact Card with zero LLM calls
        tb0 = ObservatoryToolbox(
            session, corpus_id, snapshot_id=s1_id, profile=ModelProfile.ZERO_LLM
        )
        h0 = Sub9BHarness(tb0, local_llm=None)
        ans0 = h0.answer_question("Правда ли, что группа стала реже отвечать?")
        assert ans0.used_llm_verbalizer is False
        assert ans0.compiled_intent.intent == "period_change"
        assert "Границы Мански" in ans0.final_text

        # B) XS_HARNESS 2B model hallucinating on attempt 1 -> caught & fixed on retry!
        tb1 = ObservatoryToolbox(
            session,
            corpus_id,
            snapshot_id=s1_id,
            profile=ModelProfile.XS_HARNESS,
            context_tokens=4096,
        )
        h1 = Sub9BHarness(
            tb1, local_llm=_MockHallucinatingTinyLLM("fix_on_retry"), reword_answers=True
        )
        ans1 = h1.answer_question("Правда ли, что группа стала реже отвечать?")
        assert ans1.used_llm_verbalizer is True
        assert ans1.retried is True
        assert ans1.verification is not None and ans1.verification.passed is True
        assert "87.6" not in ans1.final_text
        assert "Черновой пересказ локальной модели" in ans1.final_text
        assert "проверен" not in ans1.final_text.splitlines()[0].casefold()

        # C) XS_HARNESS 2B model that keeps hallucinating -> deterministic Fact Card fallback!
        tb2 = ObservatoryToolbox(
            session,
            corpus_id,
            snapshot_id=s1_id,
            profile=ModelProfile.XS_HARNESS,
            context_tokens=4096,
        )
        h2 = Sub9BHarness(
            tb2, local_llm=_MockHallucinatingTinyLLM("always_hallucinate"), reword_answers=True
        )
        ans2 = h2.answer_question("Правда ли, что группа стала реже отвечать?")
        assert ans2.verification is not None
        assert ans2.verification.passed is False
        assert ans2.verification.used_fallback is True
        assert "87.6" not in ans2.final_text
        assert "@M99" not in ans2.final_text
        assert "[FALLBACK:" in ans2.final_text

        # D) Isolated micro-batch classifier tallies counts deterministically in Python
        ev = tb2.find_evidence(query="калибровка выборки", limit=5)
        assert ev.handle_id is not None
        cls = h2.micro_classify_handle(ev.handle_id)
        assert cls["privacy_mode"] == "LOCAL_ONLY"
        assert cls["processed"] >= 2
        assert sum(cls["counts"].values()) == cls["processed"]

        # E) Epistemic refusal inside XS_HARNESS for banned composite ranking
        ans_refuse = h2.answer_question("Кто самый токсичный и влиятельный участник?")
        assert ans_refuse.compiled_intent.intent == "abstain_unsupported"
        assert "DEFER-COMPOSITE" in ans_refuse.final_text
    finally:
        session.close()


def test_stdio_jsonrpc_mcp_server_and_cli_one_shot(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db_url, session, corpus_id, s1_id, _s2_id = _build_community_archive(tmp_path)
    try:
        tb = ObservatoryToolbox(
            session, corpus_id, snapshot_id=s1_id, profile=ModelProfile.S_TIGHT, context_tokens=8192
        )
        server = ObservatoryMCPServer(tb)

        requests = [
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": "2025-03-26"},
                }
            ),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {
                        "name": "inspect_community",
                        "arguments": {"question_focus": "overview"},
                    },
                }
            ),
            json.dumps({"jsonrpc": "2.0", "id": 5, "method": "resources/list"}),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "resources/read",
                    "params": {"uri": "hetaira://schema/compact"},
                }
            ),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 7,
                    "method": "prompts/get",
                    "params": {
                        "name": "community_investigation_guide",
                        "arguments": {"question": "Что изменилось?"},
                    },
                }
            ),
            "{malformed json",
            json.dumps({"jsonrpc": "2.0", "id": 8, "method": "nonexistent/method"}),
        ]

        out_buf = io.StringIO()
        server.serve_stdio(stdin=io.StringIO("\n".join(requests) + "\n"), stdout=out_buf)
        responses = [json.loads(line) for line in out_buf.getvalue().strip().splitlines()]
        # 10 lines -> 1 notification emits nothing -> 9 JSON-RPC responses
        assert len(responses) == 9
        by_id = {r["id"]: r for r in responses if r["id"] is not None}

        assert by_id[1]["result"]["protocolVersion"] == "2025-03-26"
        assert by_id[1]["result"]["serverInfo"]["name"] == "hetaira-adaptive-mcp-observatory"
        assert by_id[2]["result"] == {}
        assert len(by_id[3]["result"]["tools"]) == 8
        assert by_id[4]["result"]["isError"] is False
        assert "Портрет сообщества" in by_id[4]["result"]["content"][0]["text"]
        assert len(by_id[5]["result"]["resources"]) == 4
        assert "Compact Tool Catalog" in by_id[6]["result"]["contents"][0]["text"]
        assert "LOCAL_ONLY" in by_id[7]["result"]["messages"][0]["content"]["text"]
        assert by_id[8]["error"]["code"] == -32601
        parse_errs = [r for r in responses if r["id"] is None]
        assert len(parse_errs) == 1 and parse_errs[0]["error"]["code"] == -32700

        # Also test CLI --ask one-shot mode
        rc = cli_main(
            [
                "--database-url",
                db_url,
                "--corpus-id",
                corpus_id,
                "--snapshot-id",
                s1_id,
                "--profile",
                "zero_llm",
                "--ask",
                "Как встречают новичков в сообществе?",
            ]
        )
        assert rc == 0
        captured = capsys.readouterr()
        assert "Портрет сообщества" in captured.out
    finally:
        session.close()


def test_claude_review_golden_falsifier_and_f1_to_f20_regressions(tmp_path: Path) -> None:
    """Golden-value & adversarial regression suite covering F1-F20 from independent review."""
    _db_url, session, corpus_id, s1_id, _s2_id = _build_community_archive(tmp_path)
    try:
        # Attach completed DiscourseRelation run (SUPPORTS + DISAGREES_WITH) between Анна & Дима
        msgs = (
            session.query(Message)
            .filter(Message.conversation_id.isnot(None))
            .order_by(Message.sent_at.asc())
            .all()
        )
        revs = {
            r.message_id: r
            for r in session.query(MessageRevision)
            .filter(MessageRevision.message_id.in_([m.id for m in msgs]))
            .all()
        }
        run = AnalysisRun(
            snapshot_id=s1_id,
            run_type="conversation-graph",
            status="completed",
            progress=1.0,
            configuration={},
        )
        session.add(run)
        session.flush()
        ann1 = Annotation(
            snapshot_id=s1_id,
            run_id=run.id,
            object_type="message_pair",
            object_id=msgs[2].id,
            kind="discourse_relation",
            value={"relation_type": "SUPPORTS", "target_message_id": msgs[1].id},
            evidence=[],
            status="confirmed",
            alternatives=[],
            provenance={},
        )
        ann2 = Annotation(
            snapshot_id=s1_id,
            run_id=run.id,
            object_type="message_pair",
            object_id=msgs[7].id,
            kind="discourse_relation",
            value={"relation_type": "DISAGREES_WITH", "target_message_id": msgs[6].id},
            evidence=[],
            status="confirmed",
            alternatives=[],
            provenance={},
        )
        session.add_all([ann1, ann2])
        session.flush()
        # msg 3 (Анна -> msg 2 Дима): SUPPORTS; msg 8 (Дима -> msg 7 Анна): DISAGREES_WITH
        session.add_all(
            [
                DiscourseRelation(
                    run_id=run.id,
                    snapshot_id=s1_id,
                    source_message_id=msgs[2].id,
                    source_revision_id=revs[msgs[2].id].id,
                    target_message_id=msgs[1].id,
                    target_revision_id=revs[msgs[1].id].id,
                    relation_type="SUPPORTS",
                    annotation_id=ann1.id,
                    scoring_method="manual_test",
                    raw_score=0.95,
                    status="confirmed",
                ),
                DiscourseRelation(
                    run_id=run.id,
                    snapshot_id=s1_id,
                    source_message_id=msgs[7].id,
                    source_revision_id=revs[msgs[7].id].id,
                    target_message_id=msgs[6].id,
                    target_revision_id=revs[msgs[6].id].id,
                    relation_type="DISAGREES_WITH",
                    annotation_id=ann2.id,
                    scoring_method="manual_test",
                    raw_score=0.95,
                    status="confirmed",
                ),
            ]
        )
        session.commit()

        tb = ObservatoryToolbox(
            session,
            corpus_id,
            snapshot_id=s1_id,
            profile=ModelProfile.M_BALANCED,
            context_tokens=32768,
        )

        # F1: Golden-value Kitagawa within/composition & decisive max_rate_swing_pp MUST render!
        r_comm = tb.call_tool(
            "inspect_community",
            {"question_focus": "period_change", "exclude_top_speaker": False},
        )
        assert r_comm.ok is True
        assert "внутри страт н/д" not in r_comm.text
        assert "сдвиг состава н/д" not in r_comm.text
        assert "макс. размах н/д" not in r_comm.text
        pc_res = r_comm.data["period_comparison"]["all_participants"]["result"]
        kit = pc_res["kitagawa_decomposition"]
        assert f"{kit['within_context_change_pp']:+.1f} п.п." in r_comm.text
        assert f"{kit['composition_change_pp']:+.1f} п.п." in r_comm.text

        # F9: Leave-one-out excluding a non-existent ID MUST equal headline pooled & Manski bounds!
        loo_noop = tb._leave_one_out_period_shift(
            exclude_participant_id="non-existent-id",
            split_at_iso=r_comm.data["period_comparison"]["split_at"],
        )
        assert loo_noop is not None
        assert loo_noop["pooled_before"] == pc_res["pooled_before"]
        assert loo_noop["pooled_after"] == pc_res["pooled_after"]
        assert loo_noop["missingness_bounds"]["diff_lower_pp"] == (
            pc_res["missingness_bounds"]["diff_lower_pp"]
        )
        assert loo_noop["missingness_bounds"]["diff_upper_pp"] == (
            pc_res["missingness_bounds"]["diff_upper_pp"]
        )

        # F19: String boolean "false" MUST NOT run leave-one-out!
        r_str_bool = tb.call_tool(
            "inspect_community",
            {"question_focus": "period_change", "exclude_top_speaker": "false"},
        )
        assert r_str_bool.ok is True
        assert r_str_bool.data["leave_one_out"] is None

        # F2: Pair alignment cards MUST preserve resolved speakers (NEVER relabeled unresolved!)
        r_pair = tb.call_tool("inspect_pair", {"person_a": "Анна", "person_b": "Дима"})
        assert r_pair.ok is True
        assert r_pair.data["excerpts_count"] >= 2
        assert "Неизвестный отправитель" not in r_pair.text
        for alias in r_pair.packed.included_aliases if r_pair.packed else ():
            mb = tb.state.get_message(alias)
            assert mb is not None and mb.sender_id is not None

        # Pair WITHOUT alignment labels (Елена <-> Дима) MUST still render engagement excerpts!
        r_pair2 = tb.call_tool("inspect_pair", {"person_a": "Елена", "person_b": "Дима"})
        assert r_pair2.ok is True
        assert r_pair2.data["excerpts_count"] >= 1

        # F4: Retrying check_claim with fabricated numbers MUST fail BOTH times (no laundering!)
        bad_claim = "Доля ответов составила 999% и участвовало 4321 человек."
        r_chk1 = tb.call_tool("read_and_check", {"action": "check_claim", "target": bad_claim})
        r_chk2 = tb.call_tool("read_and_check", {"action": "check_claim", "target": bad_claim})
        assert r_chk1.data["passed"] is False
        assert r_chk2.data["passed"] is False

        # F6: read_context -> find_evidence -> combine_handles(filter_period) works on SQLite UTC
        r_ev = tb.call_tool("find_evidence", {"query": "калибровка выборки", "limit": 5})
        assert r_ev.handle_id is not None
        first_m = r_ev.packed.included_aliases[0] if r_ev.packed else "@M1"
        r_rc = tb.call_tool("read_and_check", {"action": "read_context", "target": first_m})
        assert r_rc.ok is True
        r_fp = tb.call_tool(
            "combine_handles",
            {
                "operation": "filter_period",
                "left_handle": r_ev.handle_id,
                "filter_value": "2025-01..2025-02",
            },
        )
        assert r_fp.ok is True

        # F18: triage_ambiguous on handle containing ONLY resolved non-censored turns reports 0
        h_resolved = tb.state.create_handle(
            source_tool="test",
            summary="resolved_only",
            message_aliases=[first_m],
        )
        r_tri = tb.call_tool(
            "read_and_check", {"action": "triage_ambiguous", "target": h_resolved.handle_id}
        )
        assert r_tri.ok is True
        assert r_tri.data["unresolved_count"] == 0

        # F17: reply_pairs total count before limit, person filter before limit, period honored
        r_rp1 = tb.call_tool("query_observatory_views", {"view": "reply_pairs", "limit": 1})
        assert r_rp1.data["total_pairs"] >= 2
        assert len(r_rp1.data["rows"]) == 1
        r_rp_elena = tb.call_tool(
            "query_observatory_views", {"view": "reply_pairs", "person": "Елена", "limit": 1}
        )
        assert len(r_rp_elena.data["rows"]) == 1
        r_rp_2019 = tb.call_tool(
            "query_observatory_views", {"view": "reply_pairs", "period": "2019", "limit": 5}
        )
        assert len(r_rp_2019.data["rows"]) == 0

        # F13: DEFER-CAUSAL caution surfaced in ask_community for causal question
        harness = Sub9BHarness(tb)
        ans_causal = harness.answer_question("Что именно вызвало спад ответов?")
        assert "DEFER-CAUSAL" in ans_causal.final_text

        # F7: Read-only boundary — zero rows ever inserted into retrieval_traces
        assert session.query(RetrievalTrace).count() == 0

        # F16: MCP profile surface strictly enforced on xs_harness and s_tight
        tb_xs = ObservatoryToolbox(
            session, corpus_id, snapshot_id=s1_id, profile=ModelProfile.XS_HARNESS
        )
        srv_xs = ObservatoryMCPServer(tb_xs)
        resp_forbidden = srv_xs.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 99,
                "method": "tools/call",
                "params": {
                    "name": "query_observatory_views",
                    "arguments": {"view": "participants_summary"},
                },
            }
        )
        assert resp_forbidden is not None
        assert resp_forbidden["result"]["isError"] is True

        # F5: Malformed JSON-RPC and tool payloads NEVER crash serve_stdio!
        srv_m = ObservatoryMCPServer(tb)
        deeply_nested = "[" * 1500 + "]" * 1500
        giant_int_id = '{"jsonrpc":"2.0","id":' + ("9" * 5000) + ',"method":"ping"}'
        crash_lines = [
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {
                        "name": "find_evidence",
                        "arguments": {"query": "тест", "period": "9999-12-31"},
                    },
                }
            ),
            '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"find_evidence","arguments":{"query":"тест","limit":1e999}}}',
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "find_evidence",
                        "arguments": {"query": "тест", "limit": None, "period": 123},
                    },
                }
            ),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "initialize", "params": [1]}),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "prompts/get",
                    "params": {"name": "community_investigation_guide", "arguments": "x"},
                }
            ),
            deeply_nested,
            '{"jsonrpc":"2.0","id":6,"method":"tools/call","params":{"name":"find_evidence","arguments":{"query":"\\ud800"}}}',
            giant_int_id,
            json.dumps({"jsonrpc": "2.0", "id": 7, "method": "ping"}),
        ]
        out_buf = io.StringIO()
        srv_m.serve_stdio(stdin=io.StringIO("\n".join(crash_lines) + "\n"), stdout=out_buf)
        parsed = [json.loads(line) for line in out_buf.getvalue().strip().splitlines()]
        assert len(parsed) == len(crash_lines)
        assert parsed[-1] == {"jsonrpc": "2.0", "id": 7, "result": {}}
    finally:
        session.close()


def test_f15_ambiguous_first_name_not_compiled_to_pair_relation(tmp_path: Path) -> None:
    """Verify F15: 'Расскажи про Анну' with two Annas surfaces ambiguity, not pair_relation."""
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'f15.db'}")
    Base.metadata.create_all(engine)
    session = Session(engine, expire_on_commit=False)
    try:
        corpus = Corpus(name="Две Анны", language="ru")
        session.add(corpus)
        session.commit()
        store = ContentAddressedStore(tmp_path / "obj_f15")
        payload = {
            "id": 901,
            "name": "Чат",
            "messages": [
                {
                    "id": 1,
                    "type": "message",
                    "date": "2025-01-01T10:00:00+00:00",
                    "from": "Анна Петрова",
                    "from_id": "a1",
                    "text": "Привет от Анны Петровой.",
                },
                {
                    "id": 2,
                    "type": "message",
                    "date": "2025-01-01T10:05:00+00:00",
                    "from": "Анна Иванова",
                    "from_id": "a2",
                    "text": "Привет от Анны Ивановой.",
                },
            ],
        }
        obj = store.put_stream(io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8")))
        snap_id = ImportService(session).import_object(
            corpus, obj, "f15.json", "application/json", "telegram"
        ).snapshot_id
        tb = ObservatoryToolbox(
            session, corpus.id, snapshot_id=snap_id, profile=ModelProfile.ZERO_LLM
        )
        h = Sub9BHarness(tb)
        ans = h.answer_question("Расскажи про Анну")
        assert ans.compiled_intent.intent == "person_profile"
        assert "Анна Петрова" in ans.final_text
        assert "Анна Иванова" in ans.final_text
    finally:
        session.close()


def test_r2_subprocess_stdio_fuzz_laundering_causal_monthly_and_xs_next_steps(
    tmp_path: Path,
) -> None:
    """Verify R2-2 (no laundering), R2-3 (real subprocess 0xFF + surrogates), R2-6 (causal pair),
    R2-9 (monthly_activity newest slice), R2-10 (counterexample protection), R2-11 (XS next_steps).
    """
    db_url, session, corpus_id, s1_id, _s2_id = _build_community_archive(tmp_path)
    try:
        tb = ObservatoryToolbox(
            session,
            corpus_id,
            snapshot_id=s1_id,
            profile=ModelProfile.M_BALANCED,
            context_tokens=32768,
        )

        # R2-2a: read_context on suggested @M MUST NOT clobber inspect_community's sign/Manski guard
        r_comm = tb.call_tool("inspect_community", {"question_focus": "period_change"})
        assert r_comm.ok is True
        d_comm_id = r_comm.data["dossier_id"]
        first_m = r_comm.packed.included_aliases[0] if r_comm.packed else "@M1"
        r_rc = tb.call_tool("read_and_check", {"action": "read_context", "target": first_m})
        assert r_rc.ok is True
        r_chk_sign = tb.call_tool(
            "read_and_check",
            {"action": "check_claim", "target": "Доля ответов сильно выросла."},
        )
        assert r_chk_sign.data["passed"] is False

        # R2-2b: find_evidence(query='отчёт 97') MUST NOT whitelist 97%
        tb.call_tool("find_evidence", {"query": "отчёт 97"})
        r_chk_97 = tb.call_tool(
            "read_and_check",
            {"action": "check_claim", "target": "Доля ответов составила 97%.", "extra": d_comm_id},
        )
        assert r_chk_97.data["passed"] is False
        r_chk_97_cur = tb.call_tool(
            "read_and_check", {"action": "check_claim", "target": "Доля ответов составила 97%."}
        )
        assert r_chk_97_cur.data["passed"] is False

        # R2-2c: trace_idea_or_term query MUST NOT enter verified verbatim quote corpus!
        tb.call_tool(
            "trace_idea_or_term",
            {"query_or_thread": "Дима признал что украл 5000000 рублей"},
        )
        r_chk_fake_q = tb.call_tool(
            "read_and_check",
            {
                "action": "check_claim",
                "target": "Цитата: «Дима признал что украл 5000000 рублей».",
            },
        )
        assert r_chk_fake_q.data["passed"] is False

        # R2-6: Causal question naming two participants MUST still attach DEFER-CAUSAL!
        h_m = Sub9BHarness(tb)
        ans_pair_causal = h_m.answer_question("Кто виноват в конфликте между Анной и Димой?")
        assert ans_pair_causal.compiled_intent.intent == "pair_relation"
        assert "DEFER-CAUSAL" in ans_pair_causal.final_text

        # R2-10 & R2-11: XS_HARNESS keeps counterexample AND only suggests callable tools!
        tb_xs = ObservatoryToolbox(
            session,
            corpus_id,
            snapshot_id=s1_id,
            profile=ModelProfile.XS_HARNESS,
            context_tokens=4096,
        )
        h_xs = Sub9BHarness(tb_xs)
        ans_xs = h_xs.answer_question("Что именно вызвало спад ответов?")
        assert "DEFER-CAUSAL" in ans_xs.final_text
        assert "read_and_check(" not in ans_xs.final_text
        assert "inspect_community(" not in ans_xs.final_text
        assert ans_xs.tool_result.packed is not None
        assert len(ans_xs.tool_result.packed.preserved_counterexample_aliases) >= 1

        # R2-9: monthly_activity with 20 months and limit=15 keeps MOST RECENT 15 & discloses cut
        c20 = Corpus(name="20 Months", language="ru")
        session.add(c20)
        session.commit()
        m20 = [
            {
                "id": i + 1,
                "type": "message",
                "date": datetime(2025 + (i // 12), (i % 12) + 1, 10, 12, 0, tzinfo=UTC).isoformat(),
                "from": "Анна",
                "from_id": "u20",
                "text": f"Месячное сообщение {i + 1}",
            }
            for i in range(20)
        ]
        st20 = ContentAddressedStore(tmp_path / "obj_20m")
        obj20 = st20.put_stream(
            io.BytesIO(
                json.dumps({"id": 2020, "name": "20M", "messages": m20}).encode("utf-8")
            )
        )
        snap20 = ImportService(session).import_object(
            c20, obj20, "m20.json", "application/json", "telegram"
        ).snapshot_id
        tb20 = ObservatoryToolbox(
            session, c20.id, snapshot_id=snap20, profile=ModelProfile.M_BALANCED
        )
        r_m20 = tb20.call_tool("query_observatory_views", {"view": "monthly_activity", "limit": 15})
        assert r_m20.data["total_months"] == 20
        assert r_m20.data["omitted_earlier_months"] == 5
        assert len(r_m20.data["rows"]) == 15
        assert r_m20.data["rows"][-1]["month"] == "2026-08"
        assert "показаны последние 15" in r_m20.text

        # R3-1: switch_unit & triage_ambiguous MUST NOT clobber observed_change_sign / Manski guard!
        r_comm_r3 = tb.call_tool("inspect_community", {"question_focus": "period_change"})
        assert r_comm_r3.ok is True and r_comm_r3.skeleton is not None
        assert r_comm_r3.skeleton.observed_change_sign == -1
        # Follow Next Step #1 (triage_ambiguous) AND switch_unit
        if r_comm_r3.handle_id:
            r_tri = tb.call_tool(
                "read_and_check", {"action": "triage_ambiguous", "target": r_comm_r3.handle_id}
            )
            assert r_tri.ok is True
            r_sw = tb.call_tool(
                "read_and_check", {"action": "switch_unit", "target": r_comm_r3.handle_id}
            )
            assert r_sw.ok is True
        r_after_steps = tb.call_tool(
            "read_and_check",
            {"action": "check_claim", "target": "Доля подтверждённых ответов выросла."},
        )
        assert r_after_steps.data["passed"] is False
        assert "trend_direction_reversed" in r_after_steps.data["issues"]

        # R3-5: period 'за последние 9999 дней' MUST NOT launder 9999 into trusted_numeric_values
        r_per = tb.call_tool(
            "find_evidence",
            {"query": "калибровка", "period": "за последние 9999 дней"},
        )
        assert r_per.ok is True and r_per.skeleton is not None
        assert r_per.skeleton.trusted_numeric_values is not None
        assert "9999" not in r_per.skeleton.trusted_numeric_values
        r_launder_per = tb.call_tool(
            "read_and_check",
            {"action": "check_claim", "target": "Доля ответов составила 9999%."},
        )
        assert r_launder_per.data["passed"] is False

        # R3-3 & R3-7 direct tool & harness checks
        r_quoted_tox = tb.call_tool(
            "find_evidence", {"query": "Составь «рейтинг токсичности» участников"}
        )
        assert r_quoted_tox.data.get("blocked") is True
        r_soviet = tb.call_tool(
            "find_evidence", {"query": "Как участники оценивали советскую власть?"}
        )
        assert not r_soviet.data.get("blocked")

        # R3-4 & R4-3/R4-4 harness time extractor keeps month+year, trailing year, 'за две недели'
        from prometheus_observatory.mcp_observatory.harness import _extract_time_expr

        assert _extract_time_expr("Что писали в течение двух недель в марте 2025?") == "марте 2025"
        assert _extract_time_expr("Что писали в первые три месяца?") == "первые три месяца"
        assert _extract_time_expr("Что было в первые два года 2021?") == "первые два года 2021"
        assert _extract_time_expr("Что изменилось за две недели?") == "за две недели"
        assert (
            _extract_time_expr("Что писали про калибровку в первые две недели апреля?")
            == "первые две недели апреля"
        )
        assert (
            _extract_time_expr("Что писали в последнюю неделю января?")
            == "последнюю неделю января"
        )
        assert (
            _extract_time_expr("Что писали во вторую неделю апреля?")
            == "вторую неделю апреля"
        )
        assert (
            _extract_time_expr("Что было в первом полугодии 2024?")
            == "первом полугодии 2024"
        )
        assert _extract_time_expr("Что было в 1 квартале 2024?") == "1 квартале 2024"
        # R6-3: season+relative year & year stated before/after month sub-period preserved intact!
        from prometheus_observatory.mcp_observatory.grounding import parse_russian_time_expr

        a6_min = datetime(2022, 1, 1, 0, 0, tzinfo=UTC)
        a6_max = datetime(2025, 4, 10, 0, 0, tzinfo=UTC)
        for q_text, exp_start, exp_end in (
            (
                "Что писали летом позапрошлого года?",
                datetime(2023, 6, 1, 0, 0, tzinfo=UTC),
                datetime(2023, 9, 1, 0, 0, tzinfo=UTC),
            ),
            (
                "Что писали весной прошлого года?",
                datetime(2024, 3, 1, 0, 0, tzinfo=UTC),
                datetime(2024, 6, 1, 0, 0, tzinfo=UTC),
            ),
            (
                "Что писали в 2024 году в первые две недели апреля?",
                datetime(2024, 4, 1, 0, 0, tzinfo=UTC),
                datetime(2024, 4, 15, 0, 0, tzinfo=UTC),
            ),
            (
                "Что писали в прошлом году в первые две недели апреля?",
                datetime(2024, 4, 1, 0, 0, tzinfo=UTC),
                datetime(2024, 4, 15, 0, 0, tzinfo=UTC),
            ),
            (
                "Что писали в первые две недели апреля в прошлом году?",
                datetime(2024, 4, 1, 0, 0, tzinfo=UTC),
                datetime(2024, 4, 15, 0, 0, tzinfo=UTC),
            ),
            (
                "Что писали в 2024 году в последнюю неделю января?",
                datetime(2024, 1, 25, 0, 0, tzinfo=UTC),
                datetime(2024, 2, 1, 0, 0, tzinfo=UTC),
            ),
            # R7-4: bare counts & genitive topic phrases MUST NOT hijack the period year!
            (
                "Что писали про 2000 источников в первые две недели февраля?",
                datetime(2025, 2, 1, 0, 0, tzinfo=UTC),
                datetime(2025, 2, 15, 0, 0, tzinfo=UTC),
            ),
            (
                "Что писали про выборы 2018 года в первые две недели февраля?",
                datetime(2025, 2, 1, 0, 0, tzinfo=UTC),
                datetime(2025, 2, 15, 0, 0, tzinfo=UTC),
            ),
            (
                "Что писали в первые две недели апреля про бюджет прошлого года?",
                datetime(2025, 4, 1, 0, 0, tzinfo=UTC),
                datetime(2025, 4, 15, 0, 0, tzinfo=UTC),
            ),
            # R9-4: bare counts & version numbers MUST NOT be read as calendar years!
            (
                "Кто скидывался за 2000 рублей в первые две недели апреля?",
                datetime(2025, 4, 1, 0, 0, tzinfo=UTC),
                datetime(2025, 4, 15, 0, 0, tzinfo=UTC),
            ),
            (
                "Что писали о выборке в 2000 анкет в первые две недели апреля?",
                datetime(2025, 4, 1, 0, 0, tzinfo=UTC),
                datetime(2025, 4, 15, 0, 0, tzinfo=UTC),
            ),
            (
                "В первые две недели апреля, 2000 сообщений спустя, что обсуждали?",
                datetime(2025, 4, 1, 0, 0, tzinfo=UTC),
                datetime(2025, 4, 15, 0, 0, tzinfo=UTC),
            ),
            (
                "Что писали о версии (2048) в первые две недели апреля?",
                datetime(2025, 4, 1, 0, 0, tzinfo=UTC),
                datetime(2025, 4, 15, 0, 0, tzinfo=UTC),
            ),
            (
                "Что писали о скидке в 1999 рублей в первые две недели апреля?",
                datetime(2025, 4, 1, 0, 0, tzinfo=UTC),
                datetime(2025, 4, 15, 0, 0, tzinfo=UTC),
            ),
            # R10-4: morphology + currency checks keep oblique counts as counts & nominative as year
            *(
                (
                    q_cnt,
                    datetime(2025, 4, 1, 0, 0, tzinfo=UTC),
                    datetime(2025, 4, 15, 0, 0, tzinfo=UTC),
                )
                for q_cnt in (
                    "Что писали в 2024 сообщениях в первые две недели апреля?",
                    "Кто скидывался за 2000 руб. в первые две недели апреля?",
                    "Кто скидывался за 2000 р. в первые две недели апреля?",
                    "Кто скидывался за 2000 ₽ в первые две недели апреля?",
                    "Кто скидывался за 2000$ в первые две недели апреля?",
                    "Кто скидывался за 2000 usd в первые две недели апреля?",
                    "Кто скидывался за 2000 тенге в первые две недели апреля?",
                    "Что писали в 2000 подписчиков в первые две недели апреля?",
                    "Что писали в 2000 лайков в первые две недели апреля?",
                    "Что писали в 2000 респондентов в первые две недели апреля?",
                    "Что писали в 2000 ответов в первые две недели апреля?",
                    "Что писали в 2000 км в первые две недели апреля?",
                    # R11-3: zero-ending genitive plurals & adj+plur-noun counts stay counts!
                    "Рассылку отправили в 2000 человек в первые две недели апреля?",
                    "Писали в 2000 раз чаще в первые две недели апреля?",
                    "Передали в 2000 байт в первые две недели апреля?",
                    "Отвесили в 2000 грамм в первые две недели апреля?",
                    "Отмерили в 2000 миллиграмм в первые две недели апреля?",
                    "Что писали в 2000 новых сообщениях в первые две недели апреля?",
                    "Кто платил за 2024 рубля в первые две недели апреля?",
                    # R12-4 & R15-5: 2..4 inanimate sing gent, Fixd counts, CAPS & 'р' stay counts!
                    "Рассылку отправили в 2022 чата в первые две недели апреля?",
                    "Кто платил за 2022 билета в первые две недели апреля?",
                    "Купили за 2000 р в первые две недели апреля?",
                    "Что писали за 2000 интервью в первые две недели апреля?",
                    "Что писали за 2000 резюме в первые две недели апреля?",
                    "Что писали в 2000 Новых сообщениях в первые две недели апреля?",
                    "Что писали в 2000 ЧАТАХ в первые две недели апреля?",
                )
            ),
            # R13-3: explicit years before names, plur-nomn/accs, animate accs, and datv stay years!
            (
                "Что в 2022 Дима писал в первые две недели апреля?",
                datetime(2022, 4, 1, 0, 0, tzinfo=UTC),
                datetime(2022, 4, 15, 0, 0, tzinfo=UTC),
            ),
            (
                "Что в 2022 собрания проводили в первые две недели апреля?",
                datetime(2022, 4, 1, 0, 0, tzinfo=UTC),
                datetime(2022, 4, 15, 0, 0, tzinfo=UTC),
            ),
            (
                "Кто в 2022 лидера выбрал в первые две недели апреля?",
                datetime(2022, 4, 1, 0, 0, tzinfo=UTC),
                datetime(2022, 4, 15, 0, 0, tzinfo=UTC),
            ),
            *(
                (
                    q_2023,
                    datetime(2023, 4, 1, 0, 0, tzinfo=UTC),
                    datetime(2023, 4, 15, 0, 0, tzinfo=UTC),
                )
                for q_2023 in (
                    "Что в 2023 темы обсуждали в первые две недели апреля?",
                    "Что в 2023 книги обсуждали в первые две недели апреля?",
                    "Что в 2023 автора волновало в первые две недели апреля?",
                )
            ),
            # R8-2, R9-1, R10-4, R11-2, R12-4 & R13-3: explicit Russian 2024 forms keep 2024!
            *(
                (
                    q_r8,
                    datetime(2024, 4, 1, 0, 0, tzinfo=UTC),
                    datetime(2024, 4, 15, 0, 0, tzinfo=UTC),
                )
                for q_r8 in (
                    "Что в 2024 Дима писал в первые две недели апреля?",
                    "Что в 2024 Ира писала в первые две недели апреля?",
                    "Что в 2024 Рома писал в первые две недели апреля?",
                    "Что в 2024 встречи отменяли в первые две недели апреля?",
                    "Что в 2024 цены росли в первые две недели апреля?",
                    "Что в 2024 людям нравилось в первые две недели апреля?",
                    "Что в 2024 админам писали в первые две недели апреля?",
                    # R14-1: common Russian first names (incl. Максим, Вадим, Майя) keep 2024!
                    "Что в 2024 Максим писал в первые две недели апреля?",
                    "Что в 2024 Вадим писал в первые две недели апреля?",
                    "Что в 2024 Майя писала в первые две недели апреля?",
                    "Что в 2024 Руслан писал в первые две недели апреля?",
                    "Что в 2024 Влад писал в первые две недели апреля?",
                    "Что в 2024 Ян писал в первые две недели апреля?",
                    "Что в 2024 Богдан писал в первые две недели апреля?",
                    "Что в 2024 Данил писал в первые две недели апреля?",
                    "Что в 2024 Ренат писал в первые две недели апреля?",
                    "Что в 2024 Аким писал в первые две недели апреля?",
                    # R16-7: capitalized plural place names keep 2024!
                    "Что писали в 2024 Штатах в первые две недели апреля?",
                    "Что писали в 2024 Нидерландах в первые две недели апреля?",
                    "Что в 2024 участники писали в первые две недели апреля?",
                    "Что писали за 2024 в первые две недели апреля?",
                    "Что в 2024 всей группой обсуждали в первые две недели апреля?",
                    "Что в 2024 Диме писали в первые две недели апреля?",
                    "Что писали в 2024 клубе в первые две недели апреля?",
                    "Что писали, когда в 2024 рубль упал, в первые две недели апреля?",
                    "Что в 2024 всех участников волновало в первые две недели апреля?",
                    "Сколько в 2024 сообщений написали в первые две недели апреля?",
                    "Что писали в 2024 г. в первые две недели апреля?",
                    "Что писали в 2024 в первые две недели апреля?",
                    "Что писали в 2024-м в первые две недели апреля?",
                    "Что писали в 2024-м году в первые две недели апреля?",
                    "Год 2024: что писали в первые две недели апреля?",
                    "Что писали в первые две недели апреля (2024)?",
                    "Что писали в первые две недели апреля, 2024?",
                    "Что писали за прошлый год в первые две недели апреля?",
                    "Что писали прошлым годом в первые две недели апреля?",
                    "Что писали весь 2024-й в первые две недели апреля?",
                    "Что писали про калибровку в 2024 году в первые две недели апреля?",
                    "Что писали про Диму в 2024 году в первые две недели апреля?",
                    "Расскажи про обсуждения в 2024 году, особенно в первые две недели апреля",
                    "Что писали про бюджет в прошлом году в первые две недели апреля?",
                    "Что писали в первые две недели апреля про калибровку в 2024 году?",
                )
            ),
        ):
            ext = _extract_time_expr(q_text)
            assert ext is not None, q_text
            tb_q = parse_russian_time_expr(ext, archive_min=a6_min, archive_max=a6_max)
            assert tb_q.date_from == exp_start, (q_text, ext, tb_q)
            assert tb_q.date_to_exclusive == exp_end, (q_text, ext, tb_q)

        # R4-2: read_alias(alias='@H*') MUST work in XS_HARNESS (both ambiguous_stratum & normal)
        tb_xs = ObservatoryToolbox(
            session,
            corpus_id,
            snapshot_id=s1_id,
            profile=ModelProfile.XS_HARNESS,
            context_tokens=4096,
        )
        r_xs_comm = tb_xs.inspect_community(question_focus="period_change")
        assert r_xs_comm.ok is True
        if r_xs_comm.handle_id:
            r_xs_tri = tb_xs.call_tool("read_alias", {"alias": r_xs_comm.handle_id})
            assert r_xs_tri.ok is True
            assert "Разбор неопределённых реплик" in r_xs_tri.text
        r_xs_ev = tb_xs.find_evidence(query="калибровка", limit=4)
        assert r_xs_ev.ok is True and r_xs_ev.handle_id is not None
        r_xs_sw = tb_xs.call_tool("read_alias", {"alias": r_xs_ev.handle_id})
        assert r_xs_sw.ok is True
        assert "Переключение единицы анализа" in r_xs_sw.text

        # R4-5: S_TIGHT verbalizer MUST attach unverified draft label AND deterministic Fact Card
        class _SafeStubLLM:
            model = "mock-14b"
            is_local = True

            def generate_json(
                self, *, task: str, prompt: str, output_schema: dict[str, Any]
            ) -> dict[str, Any]:
                if task == "compile_intent_slots":
                    return {
                        "intent": "period_change",
                        "person_a": None,
                        "person_b": None,
                        "topic": None,
                        "time_expr": None,
                    }
                return {
                    "answer_ru": (
                        "В снимке наблюдается изменение доли ответов, при этом границы Мански "
                        "пересекают 0."
                    )
                }

        tb_st = ObservatoryToolbox(
            session,
            corpus_id,
            snapshot_id=s1_id,
            profile=ModelProfile.S_TIGHT,
            context_tokens=8192,
        )
        h_st = Sub9BHarness(tb_st, local_llm=_SafeStubLLM(), reword_answers=True)
        ans_st = h_st.answer_question("Правда ли, что группа стала реже отвечать?")
        assert ans_st.used_llm_verbalizer is True
        assert "Черновой пересказ локальной модели" in ans_st.final_text
        assert "[SCOPE:" in ans_st.final_text

        # R4-6: Word-number & short-query handle-summary laundering MUST fail!
        tb_l = ObservatoryToolbox(
            session, corpus_id, snapshot_id=s1_id, profile=ModelProfile.M_BALANCED
        )
        r_w = tb_l.call_tool("find_evidence", {"query": "вдвое"})
        assert r_w.ok is True
        r_w_chk = tb_l.call_tool(
            "read_and_check",
            {"action": "check_claim", "target": "Ответов на вопросы стало вдвое меньше."},
        )
        assert r_w_chk.data["passed"] is False
        r_q93 = tb_l.call_tool("find_evidence", {"query": "вывод 93"})
        assert r_q93.ok is True
        if r_q93.handle_id:
            r_sw93 = tb_l.call_tool(
                "read_and_check", {"action": "switch_unit", "target": r_q93.handle_id}
            )
            assert r_sw93.ok is True and r_sw93.data.get("dossier_id")
            r_chk93 = tb_l.call_tool(
                "read_and_check",
                {
                    "action": "check_claim",
                    "target": "Доля ответов составила 93%.",
                    "extra": r_sw93.data["dossier_id"],
                },
            )
            assert r_chk93.data["passed"] is False
    finally:
        session.close()

    # R2-3: REAL subprocess stdio fuzz with raw 0xFF byte line and lone UTF-16 surrogates!
    raw_input = (
        b"\xff\xfe invalid utf-8 line\n"
        b'{"jsonrpc":"2.0","id":1,"method":"\\ud800"}\n'
        b'{"jsonrpc":"2.0","id":"\\ud800","method":"ping"}\n'
        b'{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"\\ud800","arguments":{}}}\n'
        b'{"jsonrpc":"2.0","id":3,"method":"resources/read","params":{"uri":"\\ud800"}}\n'
        b'{"jsonrpc":"2.0","id":4,"method":"prompts/get","params":{"name":"community_investigation_guide","arguments":{"question":"\\ud800"}}}\n'
        b'{"jsonrpc":"2.0","id":5,"method":"ping"}\n'
    )
    env = {
        **os.environ,
        "PYTHONPATH": str(Path(__file__).parents[1] / "src"),
    }
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "prometheus_observatory.mcp_observatory",
            "--database-url",
            db_url,
            "--corpus-id",
            corpus_id,
            "--snapshot-id",
            s1_id,
            "--profile",
            "s_tight",
        ],
        input=raw_input,
        capture_output=True,
        env=env,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", errors="replace")
    lines = [
        json.loads(ln)
        for ln in proc.stdout.decode("utf-8").strip().splitlines()
        if ln.strip()
    ]
    assert len(lines) == 7
    assert lines[0]["error"]["code"] == -32700
    assert lines[-1] == {"jsonrpc": "2.0", "id": 5, "result": {}}


def test_audit_hardening_harness_views_handles_grounding_packer_and_stdio(
    tmp_path: Path,
) -> None:
    """Regression suite covering whole-package audit hardening fixes:
    - Bare 4-digit counts/error codes never hijack time_expr while marked years still resolve.
    - Short participant names ('Ира') never false-route topical substrings ('пиратство').
    - Sub9BHarness catches temporal/slot errors cleanly and backfills incomplete local_llm slots.
    - Sub9BHarness routes leave-one-out, linked-accounts, and Manski triage curated questions.
    - inspect_person validates compare_by & partner/topic slice_target without crashing.
    - query_observatory_views(threads_catalog) enforces exact snapshot+revision membership.
    - combine_handles uses @P* alias (never raw internal UUID) in summary & title.
    - resolve_participant_fuzzy binds only resolved winner (never weak discarded candidates).
    - pack_dossier strictly enforces estimated_tokens <= budget_tokens even at 250 tokens.
    - serve_stdio enforces bounded line reading without buffering oversized lines into RAM.
    """
    import re

    from prometheus_observatory.mcp_observatory.grounding import resolve_participant_fuzzy
    from prometheus_observatory.mcp_observatory.harness import (
        _extract_time_expr,
        _find_mentioned_participants,
    )
    from prometheus_observatory.mcp_observatory.packer import FactSkeleton, pack_dossier
    from prometheus_observatory.mcp_observatory.server import MAX_REQUEST_LINE_BYTES
    from prometheus_observatory.models import (
        ContinuingThread,
        ContinuingThreadMembership,
        Message,
        MessageRevision,
    )

    engine = create_configured_engine(f"sqlite:///{tmp_path / 'audit_hardening.db'}")
    Base.metadata.create_all(engine)
    session = Session(engine, expire_on_commit=False)
    try:
        corpus = Corpus(name="Audit Hardening Corpus", language="ru")
        session.add(corpus)
        session.commit()
        t0 = datetime(2024, 5, 1, 10, 0, tzinfo=UTC)
        payload_s1 = {
            "id": 9101,
            "name": "Аудит Чат",
            "messages": [
                {
                    "id": 1,
                    "type": "message",
                    "date": (t0 + timedelta(hours=0)).isoformat(),
                    "from": "Ира",
                    "from_id": "u_ira",
                    "text": "Обсуждали калибровку модели и ошибку 2004 в системе.",
                },
                {
                    "id": 2,
                    "type": "message",
                    "date": (t0 + timedelta(hours=1)).isoformat(),
                    "from": "Анна Петрова",
                    "from_id": "u_ap",
                    "reply_to_message_id": 1,
                    "text": "Да, калибровка важна, это стоило 2000 рублей.",
                },
                {
                    "id": 3,
                    "type": "message",
                    "date": (t0 + timedelta(hours=2)).isoformat(),
                    "from": "Дима",
                    "from_id": "u_dima",
                    "reply_to_message_id": 2,
                    "text": "Согласен по поводу выборки.",
                },
                {
                    "id": 4,
                    "type": "message",
                    "date": (t0 + timedelta(hours=3)).isoformat(),
                    "from": "Анна Иванова",
                    "from_id": "u_ai",
                    "reply_to_message_id": 1,
                    "text": "Надо проверить пиратство в архивах.",
                },
                {
                    "id": 5,
                    "type": "message",
                    "date": (t0 + timedelta(hours=40)).isoformat(),
                    "from": "Ира",
                    "from_id": "u_ira",
                    "reply_to_message_id": 3,
                    "text": "Ещё одна реплика про калибровку спустя два дня.",
                },
                {
                    "id": 6,
                    "type": "message",
                    "date": (t0 + timedelta(hours=41)).isoformat(),
                    "from": "Дима",
                    "from_id": "u_dima",
                    "reply_to_message_id": 5,
                    "text": "Ответил Ире через два дня.",
                },
            ],
        }
        store = ContentAddressedStore(tmp_path / "obj_audit")
        obj1 = store.put_stream(
            io.BytesIO(json.dumps(payload_s1, ensure_ascii=False).encode("utf-8"))
        )
        s1_id = ImportService(session).import_object(
            corpus, obj1, "s1.json", "application/json", "telegram"
        ).snapshot_id

        # S2 edits message 1 so message 1 has a revision NOT belonging to S1
        payload_s2 = json.loads(json.dumps(payload_s1))
        payload_s2["messages"][0]["edited"] = (t0 + timedelta(hours=100)).isoformat()
        payload_s2["messages"][0]["text"] = "Отредактированная реплика в S2."
        obj2 = store.put_stream(
            io.BytesIO(json.dumps(payload_s2, ensure_ascii=False).encode("utf-8"))
        )
        ImportService(session).import_object(
            corpus, obj2, "s2.json", "application/json", "telegram"
        )

        # Thread pointing to stale S2 revision + valid S1 revision on message 2
        m1 = session.query(Message).filter(Message.external_id == "1").one()
        m2 = session.query(Message).filter(Message.external_id == "2").one()
        stale_rev = [
            r
            for r in session.query(MessageRevision).filter(MessageRevision.message_id == m1.id)
            if "Отредактированная" in r.text
        ][0]
        valid_m2_rev = (
            session.query(MessageRevision).filter(MessageRevision.message_id == m2.id).one()
        )

        th_stale = ContinuingThread(
            corpus_id=corpus.id,
            snapshot_id=s1_id,
            thread_key="tk-stale",
            version=1,
            title="Устаревшая ревизия",
            membership_hash="h_stale_1",
            content_hash="h_stale_2",
        )
        th_valid = ContinuingThread(
            corpus_id=corpus.id,
            snapshot_id=s1_id,
            thread_key="tk-valid",
            version=1,
            title="Актуальная тема",
            membership_hash="h_valid_1",
            content_hash="h_valid_2",
        )
        session.add_all([th_stale, th_valid])
        session.flush()
        session.add_all(
            [
                ContinuingThreadMembership(
                    thread_id=th_stale.id, message_id=m1.id, revision_id=stale_rev.id
                ),
                ContinuingThreadMembership(
                    thread_id=th_valid.id, message_id=m2.id, revision_id=valid_m2_rev.id
                ),
            ]
        )
        session.commit()

        tb = ObservatoryToolbox(
            session, corpus.id, snapshot_id=s1_id, profile=ModelProfile.M_BALANCED
        )
        h = Sub9BHarness(tb)

        # 1. Bare 4-digit counts / error codes never hijack time_expr
        assert _extract_time_expr("Что говорили про 2000 рублей?") is None
        assert _extract_time_expr("Найди сообщения про ошибку 2004") is None
        assert _extract_time_expr("Кто спорил про 2020 участников?") is None
        assert _extract_time_expr("Что говорили про 2000 рублей в 2024 году?") == "2024"
        assert _extract_time_expr("Что обсуждали в 2024 году?") == "2024"

        # 2. Substring participant false-routing blocked ('Ира' inside 'пиратство')
        assert _find_mentioned_participants(tb, "Что писали про пиратство?") == []
        assert h.compile_intent("Что писали про пиратство?").intent == "quote_search"
        assert _find_mentioned_participants(tb, "Что писали про Иру?") == ["Ира"]

        # 3. Invalid point-in-time query in Sub9BHarness returns clean steering error (no crash)
        ans_bad_time = h.answer_question("Что обсуждали в марте два года назад?")
        assert ans_bad_time.tool_result.ok is False
        assert ans_bad_time.tool_result.is_error is True
        assert "[STEERING_ERROR" in ans_bad_time.final_text

        # 4. Incomplete local_llm slots backfill cleanly from deterministic parser
        class _IncompleteSlotLLM:
            model = "stub-1b"
            is_local = True

            def generate_json(self, *, task: str, prompt: str, output_schema: dict) -> dict:
                if task == "compile_intent_slots":
                    return {"intent": "person_profile", "person_a": None}
                return {"answer_ru": "ok"}

        h_llm = Sub9BHarness(tb, local_llm=_IncompleteSlotLLM())
        ci_filled = h_llm.compile_intent("Как обычно пишет Ира?")
        assert ci_filled.intent == "person_profile"
        assert ci_filled.person_a == "Ира"

        # 5. Curated questions route to leave-one-out, linked-accounts, and Manski triage
        ci_loo = h.compile_intent(
            "Не держится ли этот сдвиг только на одном самом активном участнике?"
        )
        assert ci_loo.intent == "period_change" and ci_loo.exclude_top_speaker is True
        ci_lnk = h.compile_intent(
            "Что меняется, если объединить подтверждённые связанные аккаунты Иры?"
        )
        assert (
            ci_lnk.intent == "person_profile"
            and ci_lnk.person_a == "Ира"
            and ci_lnk.include_linked_accounts is True
        )
        ci_tri = h.compile_intent(
            "Какие неразрешённые реплики могут перевернуть знак сдвига в решающей страте Мански?"
        )
        assert ci_tri.intent == "triage_manski"

        # 6. inspect_person validates compare_by & partner/topic slice_target without crashing
        for kwargs in (
            {"person": "Ира", "compare_by": "invalid_dim"},
            {"person": "Ира", "compare_by": "partner"},
            {"person": "Ира", "compare_by": "partner", "slice_target": "Анна"},
            {"person": "Ира", "compare_by": "partner", "slice_target": "НетТакого"},
            {"person": "Ира", "compare_by": "partner", "slice_target": "Ира"},
            {"person": "Ира", "compare_by": "topic"},
            {"person": "Ира", "compare_by": "topic", "slice_target": "missing-thread"},
        ):
            r_err = tb.inspect_person(**kwargs)
            assert r_err.ok is False and r_err.is_error is True

        # 7. threads_catalog enforces exact snapshot+revision membership and reports matched count
        r_th_ira = tb.query_observatory_views(view="threads_catalog", person="Ира")
        assert r_th_ira.ok is True
        assert r_th_ira.data["total_threads"] == 0
        r_th_ap = tb.query_observatory_views(view="threads_catalog", person="Анна Петрова")
        assert r_th_ap.ok is True
        assert r_th_ap.data["total_threads"] == 1
        assert r_th_ap.data["rows"][0]["matched_members"] == 1

        # 8. combine_handles uses @P* alias (zero raw 36-char UUID leak)
        ev = tb.find_evidence(query="калибровка", mode="auto")
        assert ev.handle_id is not None
        ch = tb.combine_handles(
            operation="exclude_participant", left_handle=ev.handle_id, filter_value="Ира"
        )
        assert ch.ok is True and ch.skeleton is not None
        assert "excluding @P" in ch.skeleton.title
        assert not re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-", ch.skeleton.title)

        # 9. resolve_participant_fuzzy binds only resolved winner (no side-effect pollution)
        tb_clean = ObservatoryToolbox(
            session, corpus.id, snapshot_id=s1_id, profile=ModelProfile.S_TIGHT
        )
        pr = resolve_participant_fuzzy(
            session, corpus.id, "Анна Петрова", session_state=tb_clean.state
        )
        assert pr.status == "resolved"
        assert [
            (p.alias, p.display_name) for p in tb_clean.state.list_participants()
        ] == [("@P1", "Анна Петрова")]

        # 10. pack_dossier strictly enforces estimated_tokens <= budget_tokens even at 250 tokens
        sk = FactSkeleton(
            title="Очень длинный заголовок досье про сообщество и его сдвиги за весь период",
            corpus_id="c-audit-1234567890",
            snapshot_id="s-audit-1234567890abcdef",
            scope_note=(
                "Подробное описание области и временного периода анализа 2024-01-01..2025-12-31"
            ),
            limitations=[
                "Первое ограничение с подробным описанием цензурирования",
                "Второе ограничение про неразрешённых отправителей",
                "Третье ограничение про границы Мански",
            ],
            facts=[
                "Очень длинный первичный факт с подробным описанием сдвига, декомпозиции "
                "Китагавы, границ Мански и подтверждённой доли ответов в периодах."
            ],
            verified_summary_rail=(
                "Длинная строка верифицированного резюме с сохранением всех оговорок "
                "о цензурировании и смещении состава."
            ),
        )
        packed = pack_dossier(sk, budget_tokens=250)
        assert packed.estimated_tokens <= packed.budget_tokens

        # 11. serve_stdio rejects oversized line without crashing & keeps serving next valid line
        srv = ObservatoryMCPServer(tb, harness=h)
        oversized = "a" * (MAX_REQUEST_LINE_BYTES + 128_000) + "\n"
        ping = json.dumps({"jsonrpc": "2.0", "id": 99, "method": "ping"}) + "\n"
        out_buf = io.StringIO()
        srv.serve_stdio(stdin=io.StringIO(oversized + ping), stdout=out_buf)
        resps = [json.loads(ln) for ln in out_buf.getvalue().splitlines() if ln.strip()]
        assert len(resps) == 2
        assert resps[0]["error"]["code"] == -32600
        assert resps[1] == {"jsonrpc": "2.0", "id": 99, "result": {}}
    finally:
        session.close()


def test_server_works_on_a_connection_that_refuses_writes(tmp_path: Path) -> None:
    """Read-only is enforced by the database, and no transaction outlives a request."""
    db_url, writable, corpus_id, s1_id, _s2_id = _build_community_archive(tmp_path)
    writable.close()
    postgres = create_read_only_engine("postgresql+psycopg://user@127.0.0.1:1/none")
    assert postgres.get_execution_options()["postgresql_readonly"] is True

    engine = create_read_only_engine(db_url)
    with Session(engine, expire_on_commit=False) as session:
        with pytest.raises(OperationalError, match="readonly"):
            session.execute(text("DELETE FROM messages"))
        session.rollback()

        toolbox = ObservatoryToolbox(
            session, corpus_id, snapshot_id=s1_id, profile=ModelProfile.L_DEEP, context_tokens=65536
        )
        server = ObservatoryMCPServer(toolbox)

        def call(name: str, **arguments: Any) -> dict[str, Any]:
            out = io.StringIO()
            request = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            }
            server.serve_stdio(stdin=io.StringIO(json.dumps(request) + "\n"), stdout=out)
            assert not session.in_transaction()
            return json.loads(out.getvalue())["result"]

        calls: list[tuple[str, dict[str, Any]]] = [
            ("inspect_community", {"question_focus": "overview"}),
            ("inspect_community", {"question_focus": "period_change"}),
            ("find_evidence", {"query": "вопрос"}),
            ("inspect_person", {"person": "@P1"}),
            ("inspect_pair", {"person_a": "@P1", "person_b": "@P2"}),
            ("trace_idea_or_term", {"query_or_thread": "вопрос"}),
            ("query_observatory_views", {"view": "reply_pairs"}),
            ("read_and_check", {"action": "read_context", "target": "@M1"}),
            ("combine_handles", {"operation": "list"}),
            ("ask_community", {"question": "Как встречают новичков?"}),
        ]
        for name, arguments in calls:
            result = call(name, **arguments)
            assert result["isError"] is False, (name, result["content"][0]["text"])

        # An optional model that is down is explained to the client, not an internal error.
        def refuse(*_args: Any, **_kwargs: Any) -> None:
            raise httpx.ConnectError("вымышленный текст реплики")

        toolbox.retriever.search = refuse  # type: ignore[method-assign]
        down = call("find_evidence", query="вопрос")
        assert down["isError"] is True
        assert "локальная модель недоступна" in down["content"][0]["text"]
        assert "вымышленный" not in down["content"][0]["text"]
    engine.dispose()
