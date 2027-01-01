"""A 15-message archive that is small enough to count by hand.

            Анна  Борис  Вера  unresolved  total
  2025-01     2      1     0           0      3
  2025-02     3      2     2           0      7
  2025-03     1      2     1           1      5

Replies: Борис to Анна twice (messages 2 and 5), Вера to Анна once (8), Анна to Борис once (11).
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.atlas import AtlasService
from prometheus_observatory.database import Base, create_configured_engine
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.mcp_observatory import ModelProfile, ObservatoryToolbox
from prometheus_observatory.models import Corpus, CorpusSnapshot, Message, ParticipantIdentity
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.owner_assistant import OwnerAssistantService

ANNA, BORIS, VERA = "Анна Петрова", "Борис Ильин", "Вера Соколова"
SENDER_IDS = {ANNA: "u1", BORIS: "u2", VERA: "u3", "Марта Лис": "u4"}

ARCHIVE: tuple[tuple[int, str, str | None, int | None, str], ...] = (
    (1, "2025-01-10T10:00", ANNA, None, "Составили бюджет на квартал, посмотрите таблицу."),
    (2, "2025-01-10T10:10", BORIS, 1, "Бюджет урезали, остаток меньше обычного."),
    (3, "2025-01-12T10:00", ANNA, None, "Кто возьмёт дежурство на выходных?"),
    (4, "2025-02-03T10:00", ANNA, None, "Обновили расписание тренировок."),
    (5, "2025-02-03T10:15", BORIS, 4, "Расписание удобное, спасибо."),
    (6, "2025-02-05T10:00", ANNA, None, "Добавила вторую группу в расписание."),
    (7, "2025-02-15T09:00", ANNA, None, "Бюджет на месяц закрыт, чеки у меня."),
    (8, "2025-02-15T09:20", VERA, 7, "Чеки получила, бюджет сходится."),
    (9, "2025-02-15T12:00", VERA, None, "Кто принесёт ключи от зала?"),
    (10, "2025-02-20T10:00", BORIS, None, "Когда откроют новый зал?"),
    (11, "2025-03-02T10:00", ANNA, 10, "Новый зал откроют весной."),
    (12, "2025-03-05T10:00", BORIS, None, "Принёс мячи и сетку."),
    (13, "2025-03-06T10:00", BORIS, None, "Зал проветрили, всё готово."),
    (14, "2025-03-10T10:00", None, None, "Оставили пакет у входа."),
    (15, "2025-03-20T10:00", VERA, None, "Спасибо всем за сезон."),
)


# Every tool with each kind of question that it answers in its own way. The first two calls give
# the names @M1 and @H1 that later calls use, and the third gives the answer @D3.
EVERY_CALL: tuple[tuple[str, dict[str, Any]], ...] = (
    ("find_evidence", {"query": "бюджет", "mode": "exact"}),
    ("find_evidence", {"query": "расписание", "period": "2025-02"}),
    ("ask_community", {"question": "Как Анна общалась в феврале 2025?"}),
    ("ask_community", {"question": "Кто больше всех пишет?"}),
    ("ask_community", {"question": "Кто самый токсичный участник чата?"}),
    ("read_alias", {"alias": "@M1"}),
    ("read_alias", {"alias": "@H1"}),
    ("inspect_community", {}),
    ("inspect_community", {"period": "2025-02"}),
    ("inspect_community", {"period": "2020-02"}),
    ("inspect_community", {"question_focus": "culture_welcomes"}),
    ("inspect_community", {"question_focus": "unanswered"}),
    ("inspect_community", {"question_focus": "unanswered", "period": "2025-02"}),
    (
        "inspect_community",
        {
            "question_focus": "period_change",
            "split_period": "2025-02-01",
            "exclude_top_speaker": True,
        },
    ),
    ("inspect_community", {"question_focus": "top_topics"}),
    ("inspect_community", {"question_focus": "top_topics", "person": "Анна"}),
    ("inspect_community_tone", {}),
    ("inspect_community_tone", {"period": "2025-02"}),
    ("inspect_community_tone", {"topic": "бюджет"}),
    ("inspect_person", {"person": "Анна"}),
    ("inspect_person", {"person": "Анна", "period": "2025-02"}),
    ("inspect_person", {"person": "Анна", "period": "2020-02"}),
    ("inspect_person", {"person": "Анна", "compare_by": "period"}),
    ("inspect_person", {"person": "Анна", "compare_by": "partner", "slice_target": "Борис"}),
    ("inspect_pair", {"person_a": "Анна", "person_b": "Борис"}),
    ("inspect_pair", {"person_a": "Анна", "person_b": "Борис", "period": "2025-02"}),
    ("trace_idea_or_term", {"query_or_thread": "бюджет"}),
    ("trace_idea_or_term", {"query_or_thread": "жираф"}),
    ("trace_idea_or_term", {"query_or_thread": "расписание"}),
    ("trace_idea_or_term", {"query_or_thread": "Кто самый токсичный участник чата?"}),
    ("find_evidence", {"query": "Кто самый токсичный участник чата?"}),
    ("read_and_check", {"action": "read_context", "target": "@M1"}),
    ("read_and_check", {"action": "switch_unit", "target": "@H1"}),
    ("read_and_check", {"action": "triage_ambiguous", "target": "@H1"}),
    (
        "read_and_check",
        {"action": "check_claim", "target": "Анна написала 77 сообщений.", "extra": "@D3"},
    ),
    ("combine_handles", {"operation": "list"}),
    ("combine_handles", {"operation": "union", "left_handle": "@H1", "right_handle": "@H2"}),
    ("query_observatory_views", {"view": "participants_summary"}),
    ("query_observatory_views", {"view": "monthly_activity"}),
    ("query_observatory_views", {"view": "reply_pairs"}),
    ("query_observatory_views", {"view": "threads_catalog"}),
    ("query_observatory_views", {"view": "threads_catalog", "period": "2025-02"}),
    ("query_observatory_views", {"view": "unresolved_audit"}),
    ("review_owner_plan", {}),
)


def import_archive(
    tmp_path: Path, rows: tuple[tuple[int, str, str | None, int | None, str], ...]
) -> tuple[Session, str]:
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'questions.db'}")
    Base.metadata.create_all(engine)
    session = Session(engine, expire_on_commit=False)
    corpus = Corpus(name="Клуб", language="ru")
    session.add(corpus)
    session.commit()
    messages: list[dict[str, Any]] = []
    for ext_id, sent_at, sender, reply_to, body in rows:
        message: dict[str, Any] = {
            "id": ext_id,
            "type": "message",
            "date": f"{sent_at}:00+00:00",
            "from": sender,
            "from_id": SENDER_IDS[sender] if sender else None,
            "text": body,
        }
        if reply_to is not None:
            message["reply_to_message_id"] = reply_to
        messages.append(message)
    stored = ContentAddressedStore(tmp_path / "objects").put_stream(
        io.BytesIO(
            json.dumps(
                {"id": 700, "name": "Клуб", "messages": messages}, ensure_ascii=False
            ).encode("utf-8")
        )
    )
    ImportService(session).import_object(
        corpus, stored, "archive.json", "application/json", "telegram"
    )
    _save_owner_plan(session, corpus.id, tmp_path / "no-replay.json")
    return session, corpus.id


def _save_owner_plan(session: Session, corpus_id: str, replay_path: Path) -> None:
    """The first sender's plan, for ``review_owner_plan``."""
    owner = session.scalars(
        select(ParticipantIdentity.participant_id)
        .where(ParticipantIdentity.corpus_id == corpus_id)
        .order_by(ParticipantIdentity.external_id)
    ).first()
    if owner is None:
        return
    service = OwnerAssistantService(session, replay_path=replay_path)
    service.save_profile(corpus_id, participant_id=owner)
    goal = service.create_goal(corpus_id, kind="custom", text="Чаще помогать в клубе")
    service.plan_week(corpus_id, goal_id=goal["id"])


def save_thread(session: Session, corpus_id: str) -> None:
    """Save messages 4, 5 and 6 as a continuing thread, as a user does in the app."""
    members = session.scalars(
        select(Message.id).where(Message.external_id.in_(["4", "5", "6"])).order_by(Message.sent_at)
    ).all()
    snapshot_id = session.scalars(select(CorpusSnapshot.id)).one()
    AtlasService(session).create_thread(
        corpus_id,
        snapshot_id=snapshot_id,
        thread_key="schedule",
        title="Расписание тренировок",
        memberships=[{"message_id": message_id} for message_id in members],
    )


def toolbox_for(
    session: Session, corpus_id: str, *, profile: ModelProfile = ModelProfile.L_DEEP
) -> ObservatoryToolbox:
    context_tokens = 65_536 if profile == ModelProfile.L_DEEP else 8_192
    return ObservatoryToolbox(session, corpus_id, profile=profile, context_tokens=context_tokens)
