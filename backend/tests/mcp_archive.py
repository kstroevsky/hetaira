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

from sqlalchemy.orm import Session

from prometheus_observatory.database import Base, create_configured_engine
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.mcp_observatory import ModelProfile, ObservatoryToolbox
from prometheus_observatory.models import Corpus
from prometheus_observatory.object_store import ContentAddressedStore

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
    return session, corpus.id


def toolbox_for(session: Session, corpus_id: str) -> ObservatoryToolbox:
    return ObservatoryToolbox(
        session, corpus_id, profile=ModelProfile.L_DEEP, context_tokens=65_536
    )
