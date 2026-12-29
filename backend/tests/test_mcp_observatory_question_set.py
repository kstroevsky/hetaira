"""The permanent question set, answered by the rules alone, without a language model."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from mcp_archive import ARCHIVE, BORIS, import_archive, toolbox_for
from mcp_question_set import SEEN, UNSEEN, Asked, problems_with
from sqlalchemy.orm import Session

from prometheus_observatory.mcp_observatory import Sub9BHarness
from prometheus_observatory.mcp_observatory.structured_results import structured_result

# Unseen questions that the rules must keep answering. Raise it when they answer more.
UNSEEN_FLOOR = 11


@pytest.fixture(scope="module")
def archive(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Session, str]]:
    session, corpus_id = import_archive(tmp_path_factory.mktemp("question_set"), ARCHIVE)
    try:
        yield session, corpus_id
    finally:
        session.close()


def _problems(archive: tuple[Session, str], asked: Asked) -> list[str]:
    harness = Sub9BHarness(toolbox_for(*archive))
    for question in asked.turns:
        answer = harness.answer_question(question).tool_result
    if answer.is_error or answer.packed is None:
        return [f"error: {answer.text}"]
    return list(problems_with(asked, structured_result(answer.packed)))


@pytest.mark.parametrize("asked", SEEN, ids=lambda asked: asked.name)
def test_a_question_gets_the_answer_counted_by_hand(
    archive: tuple[Session, str], asked: Asked
) -> None:
    assert _problems(archive, asked) == []


def test_most_phrasings_that_nobody_planned_for_work(archive: tuple[Session, str]) -> None:
    # Only the number: once its questions are read to fix the rules, they stop being unseen.
    answered = sum(not _problems(archive, asked) for asked in UNSEEN)
    assert answered >= UNSEEN_FLOOR


def test_no_question_stands_in_both_parts() -> None:
    names = [asked.name.casefold() for asked in (*SEEN, *UNSEEN)]
    assert len(names) == len(set(names))


# --- Neighbours of the new rules that must keep their old meaning -------------------------------


@pytest.mark.parametrize(
    ("question", "intent"),
    [
        ("Группа стала реже отвечать на вопросы?", "period_change"),
        ("Как менялась идея «бюджет»?", "idea_history"),
        ("Как изменился Борис?", "person_compare"),
        ("Кто писал про фотографии с занятия?", "quote_search"),
        ("Где фотографии с занятия?", "quote_search"),
        ("Кто обсуждал прогноз погоды?", "quote_search"),
        ("Какой месяц самый активный?", "activity_counts"),
        ("Кто самый активный за последний месяц?", "participant_ranking"),
        ("Какие итоги голосования?", "quote_search"),
        ("Что обсуждали Анна и Борис?", "pair_relation"),
        ("Что обсуждали люди в чате?", "top_topics"),
        ("Почему Борис не отвечает?", "person_profile"),
        ("Анне не отвечают?", "person_profile"),
        ("Почему никто не отвечает на вопросы?", "unanswered_questions"),
        ("Анна реже пишет Борису?", "pair_relation"),
        ("Анна пишет чаще, чем Борис?", "participant_ranking"),
        ("Сравни бюджет и расписание", "quote_search"),
        ("Сравни периоды", "period_change"),
        ("Сравни Анну и Бориса в феврале", "pair_relation"),
        ("Сравни Анну и Веру в январе и феврале", "pair_relation"),
        ("Сравни Анну с остальными в феврале", "person_compare"),
        ("Кто пропустил тренировку?", "quote_search"),
        ("Итоги года", "community_overview"),
        ("История чата", "community_overview"),
        ("История термина «бюджет»", "idea_history"),
        ("Список тем", "top_topics"),
        ("Список покупок", "quote_search"),
        ("Рейтинг пар", "pair_ranking"),
        ("Число участников", "participant_ranking"),
        ("Чат умер?", "activity_counts"),
        ("В группе умер цветок", "quote_search"),
        ("Как менялись темы?", "top_topics"),
        ("Когда начали обсуждать зал?", "idea_history"),
    ],
)
def test_a_similar_question_keeps_its_own_measure(
    archive: tuple[Session, str], question: str, intent: str
) -> None:
    assert Sub9BHarness(toolbox_for(*archive)).compile_intent(question).intent == intent


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Кто чаще всего шутит?", "«шутит» не измеряется"),
        ("Самый популярный участник", "«популярный» не измеряется"),
        ("Кто больше всех пишет?", None),
        ("Кто самый разговорчивый в чате?", None),
        ("Сколько людей в чате?", None),
        ("Топ-5 участников за февраль", None),
    ],
)
def test_a_ranking_by_messages_says_what_it_does_not_rank(
    archive: tuple[Session, str], question: str, expected: str | None
) -> None:
    text = Sub9BHarness(toolbox_for(*archive)).answer_question(question).final_text
    assert "Анна Петрова: " in text
    assert (expected in text) if expected else ("не измеряется" not in text)


def test_the_least_active_come_first(archive: tuple[Session, str]) -> None:
    text = Sub9BHarness(toolbox_for(*archive)).answer_question("Кто пишет реже всех?").final_text
    assert text.index("Вера Соколова: 3") < text.index("Анна Петрова: 6")
    assert "ни одного сообщения, не показаны" in text


@pytest.mark.parametrize(
    ("question", "shown", "hidden"),
    [
        ("Первое сообщение Бориса", ("Бюджет урезали",), ("Зал проветрили", "Принёс мячи")),
        ("Последнее сообщение Бориса в феврале", ("Когда откроют",), ("Расписание", "мячи")),
        ("Последние сообщения Бориса в марте", ("Принёс мячи", "Зал проветрили"), ("урезали",)),
    ],
)
def test_the_first_and_the_last_messages_are_shown_alone(
    archive: tuple[Session, str], question: str, shown: tuple[str, ...], hidden: tuple[str, ...]
) -> None:
    text = Sub9BHarness(toolbox_for(*archive)).answer_question(question).final_text
    assert "Первое сообщение: " in text
    for fragment in shown:
        assert fragment in text
    for fragment in hidden:
        assert fragment not in text


def test_the_topic_is_not_borrowed_when_the_question_is_about_the_chat(
    archive: tuple[Session, str],
) -> None:
    harness = Sub9BHarness(toolbox_for(*archive))
    harness.answer_question("Что писали про бюджет?")
    assert harness.compile_intent("Кто последний писал в чат?").topic != "бюджет"


def test_two_months_are_one_period_only_when_they_are_neighbours(
    archive: tuple[Session, str],
) -> None:
    harness = Sub9BHarness(toolbox_for(*archive))
    apart = harness.answer_question("Как Борис общался в январе и марте?")
    assert apart.tool_result.is_error
    assert "диапазон" in apart.final_text
    # A table shows each month on its own row, so nothing is mixed.
    compared = harness.answer_question("Сравни январь и март")
    assert "2025-01" in compared.final_text and "2025-03" in compared.final_text


def test_a_person_is_compared_between_two_months(archive: tuple[Session, str]) -> None:
    answer = Sub9BHarness(toolbox_for(*archive)).answer_question("Сравни Анну в январе и феврале")
    assert "2025-01: 2 сообщ." in answer.final_text
    assert "2025-02: 3 сообщ." in answer.final_text


def test_the_summary_does_not_claim_a_find_when_no_word_matches(
    archive: tuple[Session, str],
) -> None:
    harness = Sub9BHarness(toolbox_for(*archive))
    absent = harness.answer_question("Было ли что-нибудь про отпуск?").final_text
    assert "«отпуск» в сообщениях не найдены" in absent
    assert "найдено 15" not in absent
    present = harness.answer_question("Где писали о расписании?").final_text
    assert "не найдены" not in present


def test_a_name_that_looks_like_a_month_stays_a_name(tmp_path: Path) -> None:
    rows = (
        (1, "2025-02-01T10:00", "Марта Лис", None, "Принесла плакаты."),
        (2, "2025-03-01T10:00", BORIS, None, "Повесили плакаты."),
    )
    session, corpus_id = import_archive(tmp_path, rows)
    try:
        compiled = Sub9BHarness(toolbox_for(session, corpus_id)).compile_intent("Портрет Марты")
        compiled_genitive = Sub9BHarness(toolbox_for(session, corpus_id)).compile_intent(
            "Как пишет Марта?"
        )
    finally:
        session.close()
    assert (compiled.person_a, compiled.time_expr) == ("Марта Лис", None)
    assert (compiled_genitive.person_a, compiled_genitive.time_expr) == ("Марта Лис", None)
