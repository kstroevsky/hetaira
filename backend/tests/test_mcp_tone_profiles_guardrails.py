from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.database import Base, create_configured_engine
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.mcp_observatory import (
    ModelProfile,
    ObservatoryMCPServer,
    ObservatoryToolbox,
)
from prometheus_observatory.mcp_observatory.tool_schemas import (
    all_tool_definitions,
    community_tone_tool_definitions,
    mcp_person_scope_refusal,
)
from prometheus_observatory.models import (
    Corpus,
    ExcludedPerson,
    Participant,
    ParticipantIdentity,
    PersonProfileSettings,
    PortraitTrial,
    new_id,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.tone.facts import build_tone_facts


def _archive(tmp_path: Path) -> tuple[Session, str, str]:
    db_path = tmp_path / "mcp_tone.db"
    engine = create_configured_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    session = Session(engine, expire_on_commit=False)
    corpus = Corpus(name="Клуб тона", language="ru")
    session.add(corpus)
    session.commit()
    base = datetime(2025, 2, 1, 10, 0, tzinfo=UTC)
    messages = []
    msg_id = 1
    speakers = [("Анна", "u1"), ("Борис", "u2"), ("Вера", "u3")]
    for day in range(4):
        for index, (name, uid) in enumerate(speakers):
            messages.append(
                {
                    "id": msg_id,
                    "type": "message",
                    "date": (base + timedelta(days=day, minutes=index * 5)).isoformat(),
                    "from": name,
                    "from_id": uid,
                    "text": "Спасибо, кажется получилось. Хаха, держись.",
                }
            )
            msg_id += 1
        messages.append(
            {
                "id": msg_id,
                "type": "message",
                "date": (base + timedelta(days=day, hours=2)).isoformat(),
                "from": None,
                "from_id": None,
                "text": "Реплика без автора.",
            }
        )
        msg_id += 1
    store = ContentAddressedStore(tmp_path / "store")
    payload = {"id": "tone-chat", "name": "Клуб тона", "messages": messages}
    obj = store.put_stream(io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8")))
    result = ImportService(session).import_object(
        corpus, obj, "export.json", "application/json", "telegram"
    )
    session.commit()
    build_tone_facts(session, corpus.id, result.snapshot_id)
    session.commit()
    return session, corpus.id, result.snapshot_id


def test_existing_catalog_stays_frozen() -> None:
    names = set(all_tool_definitions())
    assert "inspect_community_tone" in names
    assert "inspect_community" in names
    extra = community_tone_tool_definitions()
    assert extra["inspect_community_tone"]["annotations"]["readOnlyHint"] is True
    assert extra["inspect_community_tone"]["inputSchema"]["required"] == ["snapshot_id"]


def test_community_tone_shares_without_person_columns(tmp_path: Path) -> None:
    session, corpus_id, snapshot_id = _archive(tmp_path)
    toolbox = ObservatoryToolbox(
        session, corpus_id, snapshot_id=snapshot_id, profile=ModelProfile.S_TIGHT
    )
    result = toolbox.call_tool(
        "inspect_community_tone",
        {"snapshot_id": snapshot_id, "period": "2025-02"},
    )
    assert result.ok is True
    assert result.data["person_columns"] is False
    assert result.data["single_message_badges"] is False
    assert "class_shares" in result.data
    blob = json.dumps(result.data, ensure_ascii=False)
    assert "participant_id" not in blob
    assert "Анна" not in result.text
    session.close()


def test_community_tone_requires_matching_snapshot(tmp_path: Path) -> None:
    session, corpus_id, snapshot_id = _archive(tmp_path)
    toolbox = ObservatoryToolbox(
        session, corpus_id, snapshot_id=snapshot_id, profile=ModelProfile.M_BALANCED
    )
    pinned = toolbox.call_tool("inspect_community_tone", {})
    assert pinned.ok is True
    foreign = toolbox.call_tool(
        "inspect_community_tone", {"snapshot_id": "foreign-snapshot"}
    )
    assert foreign.is_error is True
    session.close()


def test_person_tone_facts_psych_lab_are_refused(tmp_path: Path) -> None:
    session, corpus_id, snapshot_id = _archive(tmp_path)
    toolbox = ObservatoryToolbox(
        session, corpus_id, snapshot_id=snapshot_id, profile=ModelProfile.L_DEEP
    )
    cases = [
        ("inspect_community_tone", {"snapshot_id": snapshot_id, "person": "Анна"}),
        ("inspect_person", {"person": "Анна", "tone": "share"}),
        ("inspect_person", {"person": "Анна", "facts": "track_a"}),
        ("inspect_person_tone", {"person": "Анна"}),
        ("inspect_psych", {"person": "Анна"}),
        ("inspect_lab", {"person": "Анна"}),
        ("query_observatory_views", {"view": "psych", "person": "Анна"}),
    ]
    for name, arguments in cases:
        result = toolbox.call_tool(name, arguments)
        assert result.is_error is True, (name, result.text)
        assert result.data.get("refusal") == "mcp_person_scope_forbidden"
        assert result.data.get("person_rows") == []
        assert "Анна" not in json.dumps(result.data, ensure_ascii=False)
    assert mcp_person_scope_refusal("inspect_person", {"person": "Анна"}) is None
    session.close()


def test_existing_inspect_person_still_works(tmp_path: Path) -> None:
    session, corpus_id, snapshot_id = _archive(tmp_path)
    toolbox = ObservatoryToolbox(
        session, corpus_id, snapshot_id=snapshot_id, profile=ModelProfile.S_TIGHT
    )
    result = toolbox.call_tool("inspect_person", {"person": "Анна"})
    assert result.ok is True
    session.close()


def test_community_tone_topic_filter_stays_community_scoped(tmp_path: Path) -> None:
    session, corpus_id, snapshot_id = _archive(tmp_path)
    toolbox = ObservatoryToolbox(
        session, corpus_id, snapshot_id=snapshot_id, profile=ModelProfile.M_BALANCED
    )
    result = toolbox.call_tool(
        "inspect_community_tone",
        {"snapshot_id": snapshot_id, "topic": "missing-talk"},
    )
    assert result.ok is True
    assert result.data["person_columns"] is False
    assert result.data["single_message_badges"] is False
    assert result.data["topic_filter"] == "topic_index"
    assert result.data["messages"] == 0
    session.close()


def test_cross_corpus_tone_does_not_use_foreign_snapshot(tmp_path: Path) -> None:
    session, corpus_id, snapshot_id = _archive(tmp_path)
    other = Corpus(name="Чужой клуб", language="ru")
    session.add(other)
    session.commit()
    toolbox = ObservatoryToolbox(
        session, corpus_id, snapshot_id=snapshot_id, profile=ModelProfile.L_DEEP
    )
    result = toolbox.call_tool(
        "inspect_community_tone", {"snapshot_id": snapshot_id}
    )
    assert result.ok is True
    assert result.data["messages"] >= 1
    session.close()


def test_refusal_helper_allows_plain_person_portrait() -> None:
    assert mcp_person_scope_refusal("inspect_person", {"person": "Борис"}) is None
    assert (
        mcp_person_scope_refusal("inspect_person", {"person": "Борис", "psych": True})
        == "mcp_person_scope_forbidden"
    )


def test_community_tone_payload_has_no_message_badge(tmp_path: Path) -> None:
    session, corpus_id, snapshot_id = _archive(tmp_path)
    toolbox = ObservatoryToolbox(
        session, corpus_id, snapshot_id=snapshot_id, profile=ModelProfile.S_TIGHT
    )
    result = toolbox.inspect_community_tone(snapshot_id=snapshot_id)
    assert result.ok is True
    assert "badge" not in result.data
    assert result.data["single_message_badges"] is False
    session.close()


def test_live_tools_list_and_sessionless_call_advertise_community_tone(
    tmp_path: Path,
) -> None:
    session, corpus_id, snapshot_id = _archive(tmp_path)
    toolbox = ObservatoryToolbox(
        session, corpus_id, snapshot_id=snapshot_id, profile=ModelProfile.S_TIGHT
    )
    names = {item["name"] for item in toolbox.list_tool_definitions()}
    assert "inspect_community_tone" in names
    server = ObservatoryMCPServer(toolbox)
    listed = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/list",
            "params": {
                "_meta": {
                    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                    "io.modelcontextprotocol/clientCapabilities": {},
                }
            },
        }
    )
    assert listed is not None
    listed_names = {item["name"] for item in listed["result"]["tools"]}
    assert "inspect_community_tone" in listed_names
    called = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "inspect_community_tone",
                "arguments": {"snapshot_id": snapshot_id},
                "_meta": {
                    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                    "io.modelcontextprotocol/clientCapabilities": {},
                },
            },
        }
    )
    assert called is not None
    assert called["result"]["isError"] is False
    session.close()


def test_inspect_person_refuses_profile_off_reserved_and_excluded(tmp_path: Path) -> None:
    session, corpus_id, snapshot_id = _archive(tmp_path)
    toolbox = ObservatoryToolbox(
        session, corpus_id, snapshot_id=snapshot_id, profile=ModelProfile.S_TIGHT
    )
    anna = session.scalar(
        select(Participant).where(
            Participant.corpus_id == corpus_id, Participant.display_name == "Анна"
        )
    )
    boris = session.scalar(
        select(Participant).where(
            Participant.corpus_id == corpus_id, Participant.display_name == "Борис"
        )
    )
    vera = session.scalar(
        select(Participant).where(
            Participant.corpus_id == corpus_id, Participant.display_name == "Вера"
        )
    )
    assert anna is not None and boris is not None and vera is not None
    session.add(
        PersonProfileSettings(
            corpus_id=corpus_id,
            participant_id=anna.id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=datetime.now(UTC),
        )
    )
    session.add(
        PortraitTrial(
            id=new_id(),
            corpus_id=corpus_id,
            run_id=new_id(),
            snapshot_id=snapshot_id,
            participant_id=boris.id,
            state="reserved",
            with_topics=False,
            candidates={"with_topics": False, "options": []},
        )
    )
    identity = session.scalar(
        select(ParticipantIdentity).where(ParticipantIdentity.participant_id == vera.id)
    )
    assert identity is not None
    session.add(
        ExcludedPerson(id=new_id(), external_id=identity.external_id, checked_corpus_ids=[])
    )
    session.commit()
    for name in ("Анна", "Борис", "Вера"):
        result = toolbox.call_tool("inspect_person", {"person": name})
        assert result.is_error is True, name
        blob = json.dumps(result.data, ensure_ascii=False)
        assert "participant_id" not in blob
        assert result.data.get("person_rows") in (None, [])
    session.close()
