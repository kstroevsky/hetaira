"""End-to-end tests for Adaptive MCP Tools, XS_HARNESS, and JSON-RPC 2.0 MCP Server (Slice 3)."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session

from prometheus_observatory.database import Base, create_configured_engine
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.mcp_observatory import (
    LoopbackOpenAIAdapter,
    ModelProfile,
    ObservatoryMCPServer,
    ObservatoryToolbox,
    Sub9BHarness,
)
from prometheus_observatory.mcp_observatory.__main__ import main as cli_main
from prometheus_observatory.models import Corpus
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
            ModelProfile.S_TIGHT: 6,
            ModelProfile.M_BALANCED: 8,
            ModelProfile.L_DEEP: 9,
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

    # Non-loopback external endpoints must be strictly forbidden by LOCAL_ONLY
    with pytest.raises(PermissionError, match="LOCAL_ONLY forbids non-loopback"):
        LoopbackOpenAIAdapter(base_url="https://api.openai.com/v1", model="gpt-4o")

    class _MockHallucinatingTinyLLM:
        model = "mock-2b-q4"
        is_local = True

        def __init__(self, mode: str) -> None:
            self.mode = mode
            self.calls = 0

        def generate_json(
            self, *, task: str, prompt: str, output_schema: dict[str, Any]
        ) -> dict[str, Any]:
            self.calls += 1
            if task == "compile_intent_slots":
                return {
                    "intent": "period_change",
                    "person_a": None,
                    "person_b": None,
                    "topic": None,
                    "time_expr": None,
                }
            if task == "grounded_verbalize":
                if self.mode == "always_hallucinate":
                    return {"answer_ru": "Доля ответов упала на 87.6% по секретным данным @M99."}
                if self.mode == "fix_on_retry" and self.calls == 2:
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
        h1 = Sub9BHarness(tb1, local_llm=_MockHallucinatingTinyLLM("fix_on_retry"))
        ans1 = h1.answer_question("Правда ли, что группа стала реже отвечать?")
        assert ans1.used_llm_verbalizer is True
        assert ans1.retried is True
        assert ans1.verification is not None and ans1.verification.passed is True
        assert "87.6" not in ans1.final_text
        assert "Краткий вывод (проверен)" in ans1.final_text

        # C) XS_HARNESS 2B model that keeps hallucinating -> deterministic Fact Card fallback!
        tb2 = ObservatoryToolbox(
            session,
            corpus_id,
            snapshot_id=s1_id,
            profile=ModelProfile.XS_HARNESS,
            context_tokens=4096,
        )
        h2 = Sub9BHarness(tb2, local_llm=_MockHallucinatingTinyLLM("always_hallucinate"))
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
        assert len(by_id[3]["result"]["tools"]) == 6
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
