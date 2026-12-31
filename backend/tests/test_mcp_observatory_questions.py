"""Typical questions must be answered for the person, period and topic that they name.

The archive in ``mcp_archive.py`` is small enough to count by hand.
"""

from __future__ import annotations

import io
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from mcp_archive import ANNA, ARCHIVE, BORIS, SENDER_IDS, VERA, import_archive, toolbox_for
from sqlalchemy.orm import Session

from prometheus_observatory.database import Base, create_configured_engine
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.mcp_observatory import (
    ObservatoryToolbox,
    Sub9BHarness,
    check_epistemic_preflight,
)
from prometheus_observatory.mcp_observatory.grounding import parse_russian_time_expr
from prometheus_observatory.mcp_observatory.harness import HarnessAnswer, _extract_time_expr
from prometheus_observatory.mcp_observatory.period_dossiers import (
    MAYBE_ANSWERED_NOTE,
    QUESTION_RULE_NOTE,
)
from prometheus_observatory.models import Corpus
from prometheus_observatory.object_store import ContentAddressedStore


@pytest.fixture(scope="module")
def toolbox(tmp_path_factory: pytest.TempPathFactory) -> Iterator[ObservatoryToolbox]:
    session, corpus_id = import_archive(tmp_path_factory.mktemp("questions"), ARCHIVE)
    try:
        yield toolbox_for(session, corpus_id)
    finally:
        session.close()


@pytest.fixture(scope="module")
def harness(toolbox: ObservatoryToolbox) -> Sub9BHarness:
    return Sub9BHarness(toolbox)


def _day(year: int, month: int, day: int) -> datetime:
    return datetime(year, month, day, tzinfo=UTC)


# --- Dates -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("expr", "start", "end_exclusive"),
    [
        ("15 февраля 2025 года", _day(2025, 2, 15), _day(2025, 2, 16)),
        ("15 февраля", _day(2025, 2, 15), _day(2025, 2, 16)),
        ("15 февраля прошлого года", _day(2024, 2, 15), _day(2024, 2, 16)),
        ("15.02.2025", _day(2025, 2, 15), _day(2025, 2, 16)),
        ("с 10 по 20 февраля 2025", _day(2025, 2, 10), _day(2025, 2, 21)),
        ("10–20 февраля 2025", _day(2025, 2, 10), _day(2025, 2, 21)),
        ("10-20 февраля", _day(2025, 2, 10), _day(2025, 2, 21)),
        ("между 10 и 20 февраля", _day(2025, 2, 10), _day(2025, 2, 21)),
        ("с 10 февраля по 5 марта 2025", _day(2025, 2, 10), _day(2025, 3, 6)),
        ("с 20 декабря 2024 по 10 января 2025", _day(2024, 12, 20), _day(2025, 1, 11)),
        ("с 20 декабря по 10 января 2025", _day(2024, 12, 20), _day(2025, 1, 11)),
        ("с января по март 2025", _day(2025, 1, 1), _day(2025, 4, 1)),
        ("с 01.02.2025 по 15.02.2025", _day(2025, 2, 1), _day(2025, 2, 16)),
        ("с 2025-02-01 по 2025-02-15", _day(2025, 2, 1), _day(2025, 2, 16)),
        ("с 5 марта 2025", _day(2025, 3, 5), None),
        ("после 5 марта 2025", _day(2025, 3, 6), None),
        ("до 5 марта 2025", None, _day(2025, 3, 5)),
        ("с марта 2025", _day(2025, 3, 1), None),
        ("феврале и марте", _day(2025, 2, 1), _day(2025, 4, 1)),
        ("декабрь и январь", _day(2024, 12, 1), _day(2025, 2, 1)),
        # The archive ends in March 2025, so an unmarked November can only be the one before.
        ("ноябре", _day(2024, 11, 1), _day(2024, 12, 1)),
        ("15 ноября", _day(2024, 11, 15), _day(2024, 11, 16)),
        ("осенью", _day(2024, 9, 1), _day(2024, 12, 1)),
    ],
)
def test_exact_days_and_ranges_are_not_widened_to_a_month(
    expr: str, start: datetime | None, end_exclusive: datetime | None
) -> None:
    bounds = parse_russian_time_expr(
        expr, archive_min=_day(2025, 1, 10), archive_max=_day(2025, 3, 20)
    )
    assert (bounds.date_from, bounds.date_to_exclusive) == (start, end_exclusive)


@pytest.mark.parametrize(
    "expr",
    [
        "31 февраля 2025",
        "45 марта",
        "с 20 по 10 февраля 2025",
        "31.02.2025",
        "10 и 20 февраля",
        "январе и марте",
    ],
)
def test_impossible_dates_are_refused(expr: str) -> None:
    with pytest.raises(ValueError):
        parse_russian_time_expr(expr, archive_min=_day(2025, 1, 10), archive_max=_day(2025, 3, 20))


@pytest.mark.parametrize(
    ("question", "start", "end_exclusive"),
    [
        ("Что обсуждали 15 февраля 2025 года?", _day(2025, 2, 15), _day(2025, 2, 16)),
        ("Что обсуждали 15 февраля?", _day(2025, 2, 15), _day(2025, 2, 16)),
        ("Что писали с 10 по 20 февраля 2025?", _day(2025, 2, 10), _day(2025, 2, 21)),
        ("Что писали в 2024 году 15 февраля?", _day(2024, 2, 15), _day(2024, 2, 16)),
        ("Что писали с января по март 2025?", _day(2025, 1, 1), _day(2025, 4, 1)),
        ("Что писали 15.02.2025?", _day(2025, 2, 15), _day(2025, 2, 16)),
        ("Что писали с 5 марта?", _day(2025, 3, 5), None),
        ("Как Анна общалась в феврале?", _day(2025, 2, 1), _day(2025, 3, 1)),
        ("Обзор за март", _day(2025, 3, 1), _day(2025, 4, 1)),
        ("Топ авторов февраля", _day(2025, 2, 1), _day(2025, 3, 1)),
        ("Борис в феврале и марте", _day(2025, 2, 1), _day(2025, 4, 1)),
        ("Сравни февраль с мартом", _day(2025, 2, 1), _day(2025, 4, 1)),
        ("Что писали 15 февраля и марта?", _day(2025, 2, 15), _day(2025, 2, 16)),
        ("Что было зимой?", _day(2024, 12, 1), _day(2025, 3, 1)),
        ("Что было в прошлом месяце?", _day(2025, 2, 18), None),
        ("Что было на прошлой неделе?", _day(2025, 3, 13), None),
    ],
)
def test_period_is_read_from_the_question(
    question: str, start: datetime, end_exclusive: datetime | None
) -> None:
    expr = _extract_time_expr(question)
    assert expr is not None
    bounds = parse_russian_time_expr(
        expr, archive_min=_day(2025, 1, 10), archive_max=_day(2025, 3, 20)
    )
    assert bounds.date_from == start
    if end_exclusive is not None:
        assert bounds.date_to_exclusive == end_exclusive


@pytest.mark.parametrize(
    "question",
    ["Что писали про 15 мячей?", "Кто принёс 20 стульев?", "Что говорили про версию 1.2?"],
)
def test_ordinary_numbers_are_not_dates(question: str) -> None:
    assert _extract_time_expr(question) is None


# --- Routing -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "intent", "person_a", "topic"),
    [
        ("Как Анна общалась в феврале 2025 года?", "person_profile", ANNA, None),
        ("Расскажи про Анну", "person_profile", ANNA, None),
        ("Расскажи об Анне в феврале 2025", "person_profile", ANNA, None),
        ("Что Анна писала про бюджет?", "quote_search", ANNA, "бюджет"),
        ("Что писала Анна про бюджет в феврале 2025 года?", "quote_search", ANNA, "бюджет"),
        ("Что писали про бюджет в феврале 2025?", "quote_search", None, "бюджет"),
        ("Кто принёс мячи в марте 2025?", "quote_search", None, "принёс мячи"),
        ("Кто больше всех пишет?", "participant_ranking", None, None),
        ("Кто самый активный в марте 2025?", "participant_ranking", None, None),
        ("Кто больше всех пишет про бюджет?", "quote_search", None, "бюджет"),
        ("Сколько сообщений было в феврале 2025?", "activity_counts", None, None),
        ("Когда чат наиболее активен?", "activity_counts", None, None),
        ("Кто с кем чаще всего общается?", "pair_ranking", None, None),
        ("С кем чаще всего общается Анна?", "pair_ranking", ANNA, None),
        ("Какие вопросы остались без ответа в феврале 2025?", "unanswered_questions", None, None),
        ("Стало ли больше вопросов без ответа?", "period_change", None, None),
        ("Группа стала реже отвечать на вопросы?", "period_change", None, None),
        ("Обзор сообщества за период 2025-01..2025-02", "community_overview", None, None),
        ("Что обсуждали 15 февраля 2025 года?", "top_topics", None, None),
        ("Сколько раз упоминали бюджет?", "idea_history", None, "бюджет"),
        ("Когда впервые упомянули бюджет?", "idea_history", None, "бюджет"),
        ("Сколько сообщений про бюджет?", "idea_history", None, "бюджет"),
        ("Кто писал о бюджете чаще всего?", "quote_search", None, "бюджете"),
        ("Что в 2025 году писали про бюджет в феврале?", "quote_search", None, "бюджет"),
        ("Что обсуждали в 2025 году в марте?", "top_topics", None, None),
        ("Что нового в марте?", "community_overview", None, None),
        ("О чём чаще всего говорят в чате?", "top_topics", None, None),
        ("Что говорят в феврале?", "top_topics", None, None),
        ("Какие темы обсуждали в феврале?", "top_topics", None, None),
        ("Главные темы за март", "top_topics", None, None),
        ("Расскажи о темах чата", "top_topics", None, None),
        ("О чём спорили в феврале?", "top_topics", None, None),
        ("О чём чаще всего пишет Анна?", "top_topics", ANNA, None),
        ("О чём писала Анна в феврале?", "top_topics", ANNA, None),
        ("О чём общаются Анна и Борис?", "pair_relation", ANNA, None),
        ("Кто поднимал тему отпуска?", "quote_search", None, None),
        ("Кто отвечает Анне чаще всего?", "pair_ranking", ANNA, None),
        ("Кому чаще всего отвечает Анна?", "pair_ranking", ANNA, None),
        ("Кто чаще всего отвечает Анне?", "pair_ranking", ANNA, None),
        ("Кто отвечает на вопросы чаще всего?", "participant_ranking", None, None),
        ("Когда Анна пишет чаще всего?", "activity_counts", ANNA, None),
        ("Сколько сообщений написала Анна в феврале?", "activity_counts", ANNA, None),
        ("Сколько вопросов задали в феврале?", "unanswered_questions", None, None),
        ("Сколько участников в чате?", "participant_ranking", None, None),
        ("Анна стала писать реже?", "activity_counts", ANNA, None),
        ("Какой месяц самый активный?", "activity_counts", None, None),
        ("В какой день было больше всего сообщений?", "activity_counts", None, None),
        ("Расскажи про чат", "community_overview", None, None),
    ],
)
def test_question_goes_to_the_tool_that_answers_it(
    harness: Sub9BHarness, question: str, intent: str, person_a: str | None, topic: str | None
) -> None:
    compiled = harness.compile_intent(question)
    assert compiled.intent == intent
    assert compiled.person_a == person_a
    if topic is not None:
        assert compiled.topic == topic


def test_a_month_is_not_mistaken_for_a_person_of_the_same_name(tmp_path: Path) -> None:
    rows = (
        (1, "2025-02-01T10:00", "Марта Лис", None, "Принесла плакаты."),
        (2, "2025-03-01T10:00", ANNA, None, "Повесили плакаты."),
    )
    session, corpus_id = import_archive(tmp_path, rows)
    try:
        marta = Sub9BHarness(toolbox_for(session, corpus_id))
        about_month = marta.compile_intent("Что обсуждали в марте 2025?")
        about_person = marta.compile_intent("Как Марта общалась в феврале 2025?")
    finally:
        session.close()
    assert (about_month.intent, about_month.person_a) == ("top_topics", None)
    assert (about_person.intent, about_person.person_a) == ("person_profile", "Марта Лис")


class _ForgetfulModel:
    """A small local model that names the intent and leaves the other slots empty."""

    model = "forgetful"
    is_local = True

    def __init__(self, intent: str) -> None:
        self.intent = intent

    def generate_json(
        self, *, task: str, prompt: str, output_schema: dict[str, Any]
    ) -> dict[str, Any]:
        return {"intent": self.intent}


@pytest.mark.parametrize(
    ("question", "intent"),
    [
        ("Как Анна общалась в феврале 2025?", "person_profile"),
        ("Что Анна писала про бюджет в феврале 2025?", "quote_search"),
    ],
)
def test_person_and_period_survive_a_model_that_leaves_them_out(
    toolbox: ObservatoryToolbox, question: str, intent: str
) -> None:
    compiled = Sub9BHarness(toolbox, local_llm=_ForgetfulModel(intent)).compile_intent(question)
    assert (compiled.intent, compiled.person_a) == (intent, ANNA)
    assert compiled.time_expr == "феврале 2025"


# --- Answers -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "expected", "forbidden"),
    [
        (
            "Как Анна общалась в феврале 2025 года?",
            ("2025-02", "3 сообщ. из 6", "2 из 3"),
            ("дежурство", "весной"),
        ),
        (
            "Как общаются Анна и Борис в феврале 2025 года?",
            ("2025-02", "@P1->@P2 ответов: 0", "@P2->@P1 ответов: 1", "Расписание удобное"),
            ("урезали", "весной"),
        ),
        (
            "Как общаются Анна и Борис в марте 2025 года?",
            ("2025-03", "@P1->@P2 ответов: 1", "@P2->@P1 ответов: 0"),
            ("урезали", "Расписание удобное"),
        ),
        (
            "Обзор сообщества за февраль 2025",
            ("2025-02", "7 сообщ. из 15", "Анна Петрова: 3"),
            ("пакет", "дежурство"),
        ),
        (
            "Какие вопросы остались без ответа в феврале 2025?",
            # The question about the new hall was answered in March, so it is not listed.
            ("2025-02", "без явного ответа: 1 из 2", "ключи от зала"),
            ("дежурство", "Когда откроют"),
        ),
        (
            "Что обсуждали 15 февраля 2025 года?",
            ("2025-02-15", "3 сообщ. из 15", "чеки у меня"),
            ("тренировок",),
        ),
        ("Кто больше всех пишет?", ("Анна Петрова: 6 сообщений",), ()),
        ("Кто больше всех пишет в марте 2025?", ("Борис Ильин: 2 сообщений",), ()),
        ("Сколько сообщений было в феврале 2025?", ("Всего сообщений (2025-02): 7",), ()),
        ("Сколько сообщений было 15 февраля 2025?", ("Всего сообщений (2025-02-15): 3",), ()),
        ("Когда чат наиболее активен?", ("Самый активный месяц: 2025-02 (7 сообщ.)",), ()),
        ("Кто с кем чаще всего общается?", ("пар (весь снимок): 2", "(всего 3)", "(всего 1)"), ()),
        (
            "Что Анна писала про бюджет?",
            ("Составили бюджет", "Бюджет на месяц закрыт"),
            ("Бюджет урезали", "бюджет сходится"),
        ),
        (
            "Когда Анна пишет чаще всего?",
            ("@P1 Анна Петрова", "Самый активный месяц: 2025-02 (3 сообщ.)"),
            (),
        ),
        (
            "Сколько сообщений написала Анна в феврале?",
            ("Всего сообщений (2025-02, @P1 Анна Петрова): 3",),
            (),
        ),
        ("Сколько вопросов задали в феврале?", ("без явного ответа: 1 из 2",), ()),
        (
            "О чём чаще всего говорят?",
            (
                "«бюджет» (рядом: чек): 4 сообщ., участников: 3",
                "«зал»: 4 сообщ., участников: 3",
                "«расписание»: 3 сообщ., участников: 2",
            ),
            ("«чек»:", "«пакет»"),
        ),
        (
            "Какие темы обсуждали в феврале?",
            ("7 сообщ. из 15", "«расписание»: 3 сообщ., участников: 2", "«зал»: 2 сообщ."),
            ("Составили бюджет",),
        ),
        (
            "О чём чаще всего пишет Анна?",
            ("«бюджет»: 2 сообщ.", "«расписание»: 2 сообщ."),
            ("«зал»", "бюджет сходится"),
        ),
        (
            "Что обсуждали 5 марта 2025?",
            ("Повторяющихся тем нет", "Принёс мячи и сетку"),
            (),
        ),
    ],
)
def test_answer_covers_exactly_what_was_asked(
    tmp_path: Path, question: str, expected: tuple[str, ...], forbidden: tuple[str, ...]
) -> None:
    session, corpus_id = import_archive(tmp_path, ARCHIVE)
    try:
        answer = Sub9BHarness(toolbox_for(session, corpus_id)).answer_question(question)
    finally:
        session.close()
    assert answer.tool_result.ok, answer.final_text
    for fragment in expected:
        assert fragment in answer.final_text
    for fragment in forbidden:
        assert fragment not in answer.final_text


def test_a_word_is_not_counted_inside_another_word(harness: Sub9BHarness) -> None:
    # «урезали» in message 2 holds the letters «зал».
    text = harness.answer_question("Сколько раз упоминали «зал»?").final_text
    assert "ключи от зала" in text
    assert "урезали" not in text


def test_period_without_messages_says_so_and_names_the_archive_range(
    harness: Sub9BHarness,
) -> None:
    for question in (
        "Как Анна общалась в ноябре 2023 года?",
        "Обзор сообщества за ноябрь 2023",
        "Как общаются Анна и Борис в ноябре 2023 года?",
    ):
        text = harness.answer_question(question).final_text
        assert "2023-11" in text
        assert "2025-01-10..2025-03-20" in text


@pytest.mark.parametrize(
    ("question", "notice"),
    [
        ("Как встречают новичков в феврале 2025?", "Период «феврале 2025» не применён"),
        ("Как менялась идея «бюджет» в феврале 2025?", "Период «феврале 2025» не применён"),
        ("Что Анна и Борис писали про бюджет?", "Тема «бюджет» не применена"),
        ("Сколько сообщений про бюджет в феврале?", "Период «феврале» не применён"),
        ("Кто задаёт больше всего вопросов?", "по числу сообщений, а не вопросов"),
        ("Кто меньше всех пишет?", "начинается с тех, кто пишет меньше всех"),
        ("О чём спорили в феврале?", "Споры отдельно не выделены"),
        ("О чём общаются Анна и Борис?", "Темы пары не выделены"),
        ("Что она писала про бюджет?", "«она»: не ясно, о ком речь"),
        ("В какой день было больше всего сообщений?", "Подсчёт по дням не ведётся"),
        ("Какие вопросы Анны остались без ответа?", "Участник «Анна Петрова» не учтён"),
        ("Когда Анна впервые упомянула бюджет?", "Участник «Анна Петрова» не учтён"),
    ],
)
def test_part_of_the_question_that_was_not_applied_is_named(
    harness: Sub9BHarness, question: str, notice: str
) -> None:
    assert notice in harness.answer_question(question).final_text


def test_unanswered_count_is_not_capped_at_the_examples_shown(tmp_path: Path) -> None:
    extra = tuple(
        (100 + i, f"2025-02-{10 + i}T18:00", BORIS, None, f"Кто придёт на занятие номер {i}?")
        for i in range(7)
    )
    session, corpus_id = import_archive(tmp_path, (*ARCHIVE[:-1], *extra, ARCHIVE[-1]))
    try:
        text = toolbox_for(session, corpus_id).inspect_community(question_focus="unanswered").text
    finally:
        session.close()
    # Seven new ones, the duty roster and the keys; ten questions in all.
    assert "без явного ответа: 9 из 10" in text


def test_open_questions_use_the_shared_question_rule(tmp_path: Path) -> None:
    extra = (
        (200, "2025-02-21T10:00", ANNA, None, "подскажите хорошего врача рядом"),
        (
            201,
            "2025-02-21T11:00",
            BORIS,
            None,
            "https://example.test/?q=1 смотрите сюда пожалуйста",
        ),
        (202, "2025-02-21T12:00", VERA, None, "Really??"),
    )
    session, corpus_id = import_archive(tmp_path, (*ARCHIVE[:-1], *extra, ARCHIVE[-1]))
    try:
        toolbox = toolbox_for(session, corpus_id)
        unanswered = toolbox.inspect_community(question_focus="unanswered")
        overview = toolbox.inspect_community()
    finally:
        session.close()
    assert unanswered.ok, unanswered.text
    # The help request counts; the link with "?" and "Really??" do not.
    assert "без явного ответа: 3 из 4" in unanswered.text
    assert "хорошего врача" in unanswered.text
    assert "example.test" not in unanswered.text
    assert "Really" not in unanswered.text
    # The overview counts by the same rule.
    assert "4 вопросов и просьб о совете" in overview.text


def _import_rows(
    tmp_path: Path,
    rows: tuple[tuple[int, str, str | None, int | None, str], ...],
    extras: dict[int, dict[str, Any]] | None = None,
) -> tuple[Session, str]:
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'questions.db'}")
    Base.metadata.create_all(engine)
    session = Session(engine, expire_on_commit=False)
    corpus = Corpus(name="Клуб", language="ru")
    session.add(corpus)
    session.commit()
    messages: list[dict[str, Any]] = []
    extra_fields = extras or {}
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
        message.update(extra_fields.get(ext_id, {}))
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


def _question_counts(result: Any) -> dict[str, int]:
    assert result.ok, result.text
    assert result.skeleton is not None
    payload = result.skeleton.structured_payload
    return {
        "questions": payload["questions"],
        "answered_questions": payload["answered_questions"],
        "unanswered_questions": payload["unanswered_questions"],
        "questions_with_unknown_outcome": payload["questions_with_unknown_outcome"],
        "maybe_answered_questions": payload["maybe_answered_questions"],
    }


def test_whole_archive_unanswered_explains_the_question_rule(tmp_path: Path) -> None:
    session, corpus_id = import_archive(tmp_path, ARCHIVE)
    try:
        toolbox = toolbox_for(session, corpus_id)
        whole = toolbox.inspect_community(question_focus="unanswered")
        period = toolbox.inspect_community(question_focus="unanswered", period="2025-02")
    finally:
        session.close()
    assert whole.ok, whole.text
    assert period.ok, period.text
    assert whole.skeleton is not None
    assert period.skeleton is not None
    assert QUESTION_RULE_NOTE in whole.skeleton.limitations
    assert QUESTION_RULE_NOTE in period.skeleton.limitations


def test_maybe_answered_is_counted_apart_from_open_questions(tmp_path: Path) -> None:
    extra = (
        (300, "2025-02-10T10:00", ANNA, None, "Кто может подсказать расписание зала?"),
        (301, "2025-02-10T10:10", BORIS, None, "Я могу уточнить у тренера."),
        (302, "2025-02-10T10:20", ANNA, None, "Спасибо, тогда жду ответа."),
    )
    session, corpus_id = import_archive(tmp_path, (*ARCHIVE[:-1], *extra, ARCHIVE[-1]))
    try:
        result = toolbox_for(session, corpus_id).inspect_community(question_focus="unanswered")
    finally:
        session.close()
    counts = _question_counts(result)
    assert counts["maybe_answered_questions"] == 1
    assert f"{MAYBE_ANSWERED_NOTE}: 1" in result.text
    assert "подсказать расписание" not in result.text


def test_reply_from_unknown_sender_leaves_the_outcome_unknown(tmp_path: Path) -> None:
    extra = (
        (400, "2025-02-11T10:00", ANNA, None, "Кто оставил пакет у входа сегодня?"),
        (401, "2025-02-11T10:05", None, 400, "Это мой пакет, спасибо."),
    )
    session, corpus_id = import_archive(tmp_path, (*ARCHIVE[:-1], *extra, ARCHIVE[-1]))
    try:
        result = toolbox_for(session, corpus_id).inspect_community(question_focus="unanswered")
    finally:
        session.close()
    counts = _question_counts(result)
    assert counts["questions_with_unknown_outcome"] == 1
    assert "исход неизвестен: 1" in result.text
    assert "пакет у входа" not in result.text


def test_question_in_the_last_day_of_the_archive_has_unknown_outcome(tmp_path: Path) -> None:
    extra = (
        (500, "2025-03-18T10:00", ANNA, None, "Кто принесёт сетку на следующей неделе?"),
        (501, "2025-03-20T08:00", BORIS, None, "Кто завтра откроет зал утром?"),
    )
    session, corpus_id = import_archive(tmp_path, (*ARCHIVE[:-1], *extra, ARCHIVE[-1]))
    try:
        result = toolbox_for(session, corpus_id).inspect_community(question_focus="unanswered")
    finally:
        session.close()
    counts = _question_counts(result)
    # ARCHIVE ends at 2025-03-20T10:00, so only the morning question is inside the last day.
    assert counts["questions_with_unknown_outcome"] == 1
    assert counts["unanswered_questions"] == 3
    assert "исход неизвестен: 1" in result.text
    assert "откроет зал" not in result.text
    assert "принесёт сетку" in result.text


def test_question_buckets_add_up_to_the_total(tmp_path: Path) -> None:
    extra = (
        (300, "2025-02-10T10:00", ANNA, None, "Кто может подсказать расписание зала?"),
        (301, "2025-02-10T10:10", BORIS, None, "Я могу уточнить у тренера."),
        (302, "2025-02-10T10:20", ANNA, None, "Спасибо, тогда жду ответа."),
        (400, "2025-02-11T10:00", ANNA, None, "Кто оставил пакет у входа сегодня?"),
        (401, "2025-02-11T10:05", None, 400, "Это мой пакет, спасибо."),
        (501, "2025-03-20T08:00", BORIS, None, "Кто завтра откроет зал утром?"),
    )
    session, corpus_id = import_archive(tmp_path, (*ARCHIVE[:-1], *extra, ARCHIVE[-1]))
    try:
        result = toolbox_for(session, corpus_id).inspect_community(question_focus="unanswered")
    finally:
        session.close()
    counts = _question_counts(result)
    assert counts["questions"] == 6
    assert counts["answered_questions"] == 1
    assert counts["questions_with_unknown_outcome"] == 2
    assert counts["maybe_answered_questions"] == 1
    assert counts["unanswered_questions"] == 2
    assert (
        counts["answered_questions"]
        + counts["questions_with_unknown_outcome"]
        + counts["maybe_answered_questions"]
        + counts["unanswered_questions"]
        == counts["questions"]
    )


def test_question_without_a_known_sender_is_left_out(tmp_path: Path) -> None:
    extra = ((600, "2025-02-12T10:00", None, None, "Кто знает где ключи от склада?"),)
    session, corpus_id = import_archive(tmp_path, (*ARCHIVE[:-1], *extra, ARCHIVE[-1]))
    try:
        result = toolbox_for(session, corpus_id).inspect_community(question_focus="unanswered")
    finally:
        session.close()
    counts = _question_counts(result)
    # ARCHIVE already has three questions from known senders; the unknown author adds none.
    assert counts["questions"] == 3
    assert counts["unanswered_questions"] == 2
    assert "ключи от склада" not in result.text


def test_forwarded_question_is_not_counted(tmp_path: Path) -> None:
    extra = (
        (700, "2025-02-13T10:00", ANNA, None, "Кто идёт сегодня на вечернюю тренировку?"),
        (701, "2025-02-13T11:00", BORIS, None, "Кто идёт сегодня на утреннюю тренировку?"),
    )
    session, corpus_id = _import_rows(
        tmp_path,
        (*ARCHIVE[:-1], *extra, ARCHIVE[-1]),
        extras={700: {"forwarded_from": "Канал клуба"}},
    )
    try:
        result = toolbox_for(session, corpus_id).inspect_community(question_focus="unanswered")
    finally:
        session.close()
    counts = _question_counts(result)
    assert counts["questions"] == 4
    assert counts["unanswered_questions"] == 3
    assert "утреннюю тренировку" in result.text
    assert "вечернюю тренировку" not in result.text


# --- Tools called directly by a larger model ---------------------------------------------------


@pytest.mark.parametrize(
    ("tool", "arguments", "expected"),
    [
        ("inspect_person", {"person": "Анна", "period": "2025-02"}, "3 сообщ. из 6"),
        ("inspect_pair", {"person_a": "Анна", "person_b": "Борис", "period": "2025-02"}, "2025-02"),
        ("inspect_community", {"period": "2025-02"}, "7 сообщ. из 15"),
        (
            "inspect_community",
            {"question_focus": "unanswered", "period": "2025-02"},
            "без явного ответа: 1 из 2",
        ),
        (
            "inspect_community",
            {"question_focus": "top_topics", "person": "Анна", "period": "2025-02"},
            "«расписание»: 2 сообщ.",
        ),
    ],
)
def test_tools_accept_a_period(
    toolbox: ObservatoryToolbox, tool: str, arguments: dict[str, Any], expected: str
) -> None:
    schema = next(d for d in toolbox.list_tool_definitions() if d["name"] == tool)
    assert "period" in schema["inputSchema"]["properties"]
    result = toolbox.call_tool(tool, arguments)
    assert result.ok, result.text
    assert expected in result.text


@pytest.mark.parametrize(
    ("tool", "arguments", "hint"),
    [
        (
            "inspect_community",
            {"question_focus": "period_change", "period": "2025-02"},
            "split_period",
        ),
        (
            "inspect_person",
            {"person": "Анна", "compare_by": "period", "period": "2025-02"},
            "slice_target",
        ),
        ("inspect_community", {"question_focus": "unanswered", "person": "Анна"}, "top_topics"),
    ],
)
def test_period_that_would_be_ignored_is_refused(
    toolbox: ObservatoryToolbox, tool: str, arguments: dict[str, Any], hint: str
) -> None:
    result = toolbox.call_tool(tool, arguments)
    assert result.is_error
    assert hint in result.text


# --- Follow-up questions -----------------------------------------------------------------------


def _ask_in_turn(toolbox: ObservatoryToolbox, questions: tuple[str, ...]) -> HarnessAnswer:
    harness = Sub9BHarness(toolbox)
    answers = [harness.answer_question(question) for question in questions]
    return answers[-1]


_ABOUT_ANNA = "Как Анна общалась в феврале 2025?"


@pytest.mark.parametrize(
    ("questions", "intent", "people", "topic", "period"),
    [
        ((_ABOUT_ANNA, "А в марте?"), "person_profile", (ANNA, None), None, "марте"),
        ((_ABOUT_ANNA, "А Борис?"), "person_profile", (BORIS, None), None, "феврале 2025"),
        ((_ABOUT_ANNA, "А у Бориса в марте?"), "person_profile", (BORIS, None), None, "марте"),
        ((_ABOUT_ANNA, "А за всё время?"), "person_profile", (ANNA, None), None, None),
        ((_ABOUT_ANNA, "А в марте?", "А Вера?"), "person_profile", (VERA, None), None, "марте"),
        ((_ABOUT_ANNA, "А с Верой?"), "pair_relation", (ANNA, VERA), None, "феврале 2025"),
        ((_ABOUT_ANNA, "А про бюджет?"), "quote_search", (ANNA, None), "бюджет", "феврале 2025"),
        (
            (_ABOUT_ANNA, "А что она писала про бюджет?"),
            "quote_search",
            (ANNA, None),
            "бюджет",
            None,
        ),
        ((_ABOUT_ANNA, "О чём она писала в марте?"), "top_topics", (ANNA, None), None, "марте"),
        ((_ABOUT_ANNA, "Кто ей чаще всего отвечает?"), "pair_ranking", (ANNA, None), None, None),
        (
            ("Что Анна писала про бюджет?", "А в феврале?"),
            "quote_search",
            (ANNA, None),
            "бюджет",
            "феврале",
        ),
        (
            ("Что Анна писала про бюджет?", "А про расписание?"),
            "quote_search",
            (ANNA, None),
            "расписание",
            None,
        ),
        (
            ("Что писали про бюджет?", "Кто об этом писал в марте?"),
            "quote_search",
            (None, None),
            "бюджет",
            "марте",
        ),
        (
            ("Как общались Анна и Борис?", "А в феврале?"),
            "pair_relation",
            (ANNA, BORIS),
            None,
            "феврале",
        ),
        (
            ("Как общались Анна и Борис в феврале?", "Как они общались в марте?"),
            "pair_relation",
            (ANNA, BORIS),
            None,
            "марте",
        ),
        (
            ("Кто больше всех пишет?", "А в марте?"),
            "participant_ranking",
            (None, None),
            None,
            "марте",
        ),
        (
            ("Сколько сообщений в феврале?", "А у Анны?"),
            "activity_counts",
            (ANNA, None),
            None,
            "феврале",
        ),
        (("О чём чаще всего говорят?", "А Анна?"), "top_topics", (ANNA, None), None, None),
        (("Обзор за март 2025", "А Анна?"), "person_profile", (ANNA, None), None, "март 2025"),
        # A pronoun next to somebody else's name still means the earlier person.
        (
            ("Как Вера общалась?", "Как она общалась с Борисом?"),
            "pair_relation",
            (VERA, BORIS),
            None,
            None,
        ),
        ((_ABOUT_ANNA, "Что Борис ей ответил?"), "pair_relation", (BORIS, ANNA), None, None),
        # Here it means the person named in the same question.
        (
            (_ABOUT_ANNA, "Как Борис общался, когда он пришёл?"),
            "person_profile",
            (BORIS, None),
            None,
            None,
        ),
        # A bare noun replaces the topic, if there was one.
        (("Кто впервые упомянул бюджет?", "А зал?"), "idea_history", (None, None), "зал", None),
        (
            ("Что Анна писала про бюджет в феврале?", "А расписание?"),
            "quote_search",
            (ANNA, None),
            "расписание",
            "феврале",
        ),
        # A question of its own starts afresh.
        ((_ABOUT_ANNA, "Обзор сообщества"), "community_overview", (None, None), None, None),
        ((_ABOUT_ANNA, "Кто больше всех пишет?"), "participant_ranking", (None, None), None, None),
        ((_ABOUT_ANNA, "Что писали про зал?"), "quote_search", (None, None), "зал", None),
        # With nothing before it, a short question is answered as it stands.
        (("А в марте?",), "community_overview", (None, None), None, "марте"),
        (("А Борис?",), "person_profile", (BORIS, None), None, None),
    ],
)
def test_a_follow_up_keeps_what_it_does_not_change(
    toolbox: ObservatoryToolbox,
    questions: tuple[str, ...],
    intent: str,
    people: tuple[str | None, str | None],
    topic: str | None,
    period: str | None,
) -> None:
    compiled = _ask_in_turn(toolbox, questions).compiled_intent
    assert compiled.intent == intent
    assert (compiled.person_a, compiled.person_b) == people
    assert compiled.time_expr == period
    if topic is not None:
        assert compiled.topic == topic


def test_a_follow_up_says_what_it_took_from_the_question_before(
    toolbox: ObservatoryToolbox,
) -> None:
    answer = _ask_in_turn(toolbox, (_ABOUT_ANNA, "А в марте?"))
    assert "Из прошлого вопроса: участник «Анна Петрова»." in answer.final_text
    assert "За 2025-03" in answer.final_text
    answer = _ask_in_turn(toolbox, (_ABOUT_ANNA, "А Борис?"))
    assert "Из прошлого вопроса: период «феврале 2025»." in answer.final_text


def test_an_unclear_pronoun_is_not_searched_for(toolbox: ObservatoryToolbox) -> None:
    answer = _ask_in_turn(toolbox, ("Что они обсуждали?",))
    assert answer.compiled_intent.intent == "top_topics"
    assert "«они»: не ясно, о ком речь" in answer.final_text


def test_a_follow_up_to_a_refused_question_is_refused_too(toolbox: ObservatoryToolbox) -> None:
    refused = "Кто самый токсичный участник чата?"
    first = _ask_in_turn(toolbox, (refused,))
    second = _ask_in_turn(toolbox, (_ABOUT_ANNA, refused, "А в марте?"))
    assert first.compiled_intent.intent == second.compiled_intent.intent == "abstain_unsupported"
    assert second.tool_result.is_error == first.tool_result.is_error
    assert "2025-03" not in second.final_text


def test_a_local_model_does_not_lose_the_thread(toolbox: ObservatoryToolbox) -> None:
    harness = Sub9BHarness(toolbox, local_llm=_ForgetfulModel("person_profile"))
    harness.answer_question(_ABOUT_ANNA)
    harness.local_llm = _ForgetfulModel("community_overview")
    compiled = harness.compile_intent("А в марте?")
    assert (compiled.intent, compiled.person_a) == ("person_profile", ANNA)


def test_ask_community_remembers_the_question_before(tmp_path: Path) -> None:
    session, corpus_id = import_archive(tmp_path, ARCHIVE)
    try:
        own = toolbox_for(session, corpus_id)
        Sub9BHarness(own)
        own.call_tool("ask_community", {"question": _ABOUT_ANNA})
        result = own.call_tool("ask_community", {"question": "А в марте?"})
    finally:
        session.close()
    assert "За 2025-03 @P1 Анна Петрова: 1 сообщ. из 6" in result.text


# --- Judgements of a person --------------------------------------------------------------------


@pytest.mark.parametrize(
    "question",
    [
        "Кто здесь токсичный?",
        "Кто у нас в чате главный манипулятор?",
        "Кто хамит?",
        "Кто самый честный?",
        "Самый умный участник",
        "Кто в группе самый добрый человек?",
        "Кто врёт?",
        "У кого депрессия?",
        "Составь психологический портрет Анны",
        "Определи тип личности Веры",
    ],
)
def test_a_judgement_of_a_person_is_refused(question: str) -> None:
    gate = check_epistemic_preflight(question)
    assert gate.blocked
    assert gate.reason_ru is not None


@pytest.mark.parametrize(
    "question",
    [
        "Кто писал про депрессию?",
        "Кто обсуждал токсичность пластика?",
        "Что говорили о диагнозе машины?",
        "Кто умный дом настраивал?",
        "Что Борис писал про честность выборов?",
        "Кто обманул банкомат?",
        "Кто манипулирует данными в отчёте?",
        "Кто поставил диагноз коту?",
        "Кто принёс самый красивый плакат?",
    ],
)
def test_a_topic_is_not_a_judgement_of_a_person(question: str) -> None:
    assert not check_epistemic_preflight(question).blocked
