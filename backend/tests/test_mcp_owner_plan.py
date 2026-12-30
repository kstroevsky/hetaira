from __future__ import annotations

from pathlib import Path

import jsonschema
import pytest
from mcp_archive import ANNA, ARCHIVE, import_archive, toolbox_for
from owner_archive import Chat, people
from sqlalchemy import text
from sqlalchemy.orm import Session

from prometheus_observatory.mcp_observatory import ModelProfile, ObservatoryToolbox
from prometheus_observatory.mcp_observatory.output_schemas import output_schema
from prometheus_observatory.mcp_observatory.structured_results import structured_result
from prometheus_observatory.mcp_observatory.tool_schemas import (
    all_tool_definitions,
    tool_names_for_profile,
)
from prometheus_observatory.owner_assistant import OwnerAssistantService


def test_owner_plan_is_offered_to_three_profiles() -> None:
    offering = {p for p in ModelProfile if "review_owner_plan" in tool_names_for_profile(p)}
    assert offering == {ModelProfile.S_TIGHT, ModelProfile.M_BALANCED, ModelProfile.L_DEEP}
    tool = all_tool_definitions()["review_owner_plan"]
    assert tool["title"] == "Показать мой план"
    assert tool["inputSchema"]["properties"] == {}


@pytest.mark.parametrize("profile", [ModelProfile.S_TIGHT, ModelProfile.L_DEEP])
def test_owner_plan_names_the_owner_by_alias(tmp_path: Path, profile: ModelProfile) -> None:
    session, corpus_id = import_archive(tmp_path, ARCHIVE)
    result = toolbox_for(session, corpus_id, profile=profile).call_tool("review_owner_plan", {})
    assert result.ok and result.skeleton is not None
    data = result.skeleton.structured_payload
    assert data["archive_last_date"] == "2025-03-20"
    assert data["owner"] == "@P1"
    assert data["goal"]["kind"] == "custom"
    assert [step["kind"] for step in data["steps"]] == [
        "reply_someone_new",
        "answer_and_ask",
        "shared_work",
    ]
    assert all(step["cautions"] for step in data["steps"])
    assert data["position"][0]["key"] == "messages"
    facts = "\n".join(result.skeleton.facts)
    assert "Причина:" in facts and "Осторожно:" in facts
    assert ANNA not in facts and ANNA not in result.text
    session.close()


def test_owner_plan_explains_what_is_missing(tmp_path: Path) -> None:
    session, corpus_id = import_archive(tmp_path, ARCHIVE)
    OwnerAssistantService(session).delete_profile(corpus_id)
    toolbox = toolbox_for(session, corpus_id)
    result = toolbox.call_tool("review_owner_plan", {})
    assert result.is_error and "Мой план" in result.text

    for table in ("owner_steps", "owner_goals", "owner_profiles"):
        session.execute(text(f"DROP TABLE {table}"))
    session.commit()
    result = toolbox.call_tool("review_owner_plan", {})
    assert result.is_error and "alembic upgrade head" in result.text
    assert toolbox.call_tool("inspect_community", {}).ok
    session.close()


def test_owner_plan_with_group_values(db_session: Session, tmp_path: Path) -> None:
    chat = Chat()
    for who in range(1, 13):
        for index in range(12 + who):
            like = [{"emoji": "👍", "count": 1}]
            chat.say(who, 20 - index * 0.5, minutes=who * 15, reactions=like)
    chat.say(2, 0)
    corpus_id = chat.store(db_session, tmp_path)
    OwnerAssistantService(db_session).save_profile(
        corpus_id, participant_id=people(db_session, corpus_id)[1]
    )
    toolbox = ObservatoryToolbox(
        db_session, corpus_id, profile=ModelProfile.L_DEEP, context_tokens=65_536
    )
    result = toolbox.call_tool("review_owner_plan", {})
    assert result.ok and result.packed is not None
    answer = structured_result(result.packed)
    jsonschema.validate(answer, output_schema("review_owner_plan"))
    assert answer["data"]["goal"] == {}
    assert answer["data"]["position"][0]["group"]["people"] == 11
