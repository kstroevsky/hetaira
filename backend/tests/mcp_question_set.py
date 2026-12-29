"""Questions as people type them, each with the answer counted by hand from ``mcp_archive.py``.

``SEEN`` helped to find and fix problems. ``UNSEEN`` was written before those fixes and was not used
for them, so its score shows how well the rules cope with phrasings that nobody planned for.

An expectation is about the answer and not about the rule that found it: which people, dates and
numbers it covers and which messages it shows. ``problems_with`` checks one answer.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from mcp_archive import ANNA, BORIS, VERA

PERSON = "inspect_person"
PAIR = "inspect_pair"
CHAT = "inspect_community"
SEARCH = "find_evidence"
HISTORY = "trace_idea_or_term"
TABLE = "query_observatory_views"

JANUARY = ("2025-01-01", "2025-02-01")
FEBRUARY = ("2025-02-01", "2025-03-01")
MARCH = ("2025-03-01", "2025-04-01")


@dataclass(frozen=True)
class Asked:
    """One question, or a conversation whose last question is checked."""

    text: str | tuple[str, ...]
    # Tools that can answer it; empty when any of them may.
    by: tuple[str, ...] = ()
    # The period that the answer must cover; None means the whole archive.
    period: tuple[str | None, str | None] | None = None
    about: str | None = None
    data: dict[str, Any] = field(default_factory=dict)
    # Replies from the first person to the second, messages by person, and messages by month.
    replies: dict[tuple[str, str], int] = field(default_factory=dict)
    counts: dict[str, int] = field(default_factory=dict)
    months: dict[str, int] = field(default_factory=dict)
    topics: tuple[str, ...] = ()
    shows: tuple[str, ...] = ()
    hides: tuple[str, ...] = ()
    refused: bool = False
    # Asks for something that is not measured: the answer has to say so.
    not_measured: bool = False

    @property
    def turns(self) -> tuple[str, ...]:
        return (self.text,) if isinstance(self.text, str) else self.text

    @property
    def name(self) -> str:
        return " / ".join(self.turns)


def _replies(data: dict[str, Any]) -> dict[tuple[str, str], int]:
    found: dict[tuple[str, str], int] = {}
    pairs = [row for row in data.get("rows", ()) if "a_to_b" in row]
    if "person_a" in data:
        pairs.append({**data, "a": data["person_a"], "b": data["person_b"]})
    for pair in pairs:
        a, b = pair["a"]["name"], pair["b"]["name"]
        found[a, b], found[b, a] = pair["a_to_b"], pair["b_to_a"]
    for partner in data.get("partners", ()):
        found[data["person"]["name"], partner["name"]] = partner["sent"]
        found[partner["name"], data["person"]["name"]] = partner["received"]
    return found


def _counts(data: dict[str, Any]) -> dict[str, int]:
    rows = [row for row in data.get("rows", ()) if "person" in row]
    return {row["person"]["name"]: row["messages"] for row in rows} | {
        person["name"]: person["messages"] for person in data.get("most_active", ())
    }


def problems_with(asked: Asked, answer: dict[str, Any]) -> Iterator[str]:
    """What is wrong with a structured answer; nothing when it is right."""
    data = answer["data"]
    if asked.refused:
        if "blocked_by_policy" not in data:
            yield "answered instead of refused"
        return
    if "blocked_by_policy" in data:
        yield "refused"
        return
    if asked.not_measured:
        if not any("не измеряется" in text for text in answer["limitations"]):
            yield "does not say that this is not measured"
        return
    if asked.by and answer["answered_by"] not in asked.by:
        yield f"answered by {answer['answered_by']}"
    covered = data.get("period")
    covered = (covered["from"], covered["to_exclusive"]) if covered else None
    if covered != asked.period:
        yield f"covers {covered}"
    if asked.about is not None and data.get("person", {}).get("name") != asked.about:
        yield f"is about {data.get('person')}"
    for path, expected in asked.data.items():
        value: Any = data
        for key in path.split("."):
            value = value.get(key) if isinstance(value, dict) else None
        if value != expected:
            yield f"{path} is {value}"
    months = {row["month"]: row["messages"] for row in data.get("rows", ()) if "month" in row}
    for label, wanted, found in (
        ("replies", asked.replies, _replies(data)),
        ("counts", asked.counts, _counts(data)),
        ("months", asked.months, months),
    ):
        for key, expected in wanted.items():  # type: ignore[attr-defined]
            if found.get(key) != expected:  # type: ignore[attr-defined]
                yield f"{label} of {key}: {found.get(key)}"  # type: ignore[attr-defined]
    words = {topic["word"] for topic in data.get("topics", ())}
    for word in asked.topics:
        if word not in words:
            yield f"topic {word} is missing"
    shown = [excerpt["untrusted_text"] for excerpt in answer["excerpts"]]
    for fragment in asked.shows:
        if not any(fragment in text for text in shown):
            yield f"does not show «{fragment}»"
    for fragment in asked.hides:
        if any(fragment in text for text in shown):
            yield f"shows «{fragment}»"


SEEN: tuple[Asked, ...] = (
    # One person
    Asked("Как пишет Вера?", by=(PERSON,), about=VERA, data={"messages": 3}),
    Asked("что за человек Борис", by=(PERSON,), about=BORIS, data={"messages": 5}),
    Asked("Портрет Анны", by=(PERSON,), about=ANNA, data={"messages": 6}),
    Asked("Анна Петрова", by=(PERSON,), about=ANNA, data={"messages": 6}),
    Asked("Насколько активна Вера в феврале?", period=FEBRUARY, data={"messages": 2}),
    Asked("Как часто отвечают Анне?", (PERSON,), about=ANNA, data={"reply_rate.confirmed": 0.5}),
    Asked("Анне часто отвечают?", (PERSON,), about=ANNA, data={"reply_rate.confirmed": 0.5}),
    Asked("Сколько написал Борис за всё время?", data={"messages": 5}),
    Asked("сколько сообщений у Веры", data={"messages": 3}),
    Asked("Сколько раз писала Анна в январе?", period=JANUARY, data={"messages": 2}),
    Asked("Чем Борис отличается от остальных?", by=(PERSON,), about=BORIS),
    Asked("Борис в феврале и марте", period=("2025-02-01", "2025-04-01"), data={"messages": 4}),
    Asked("Много ли вопросов задаёт Анна?", (PERSON,), about=ANNA, data={"question_share": 0.167}),
    Asked("Когда последний раз писала Вера?", about=VERA, data={"last_date": "2025-03-20"}),
    Asked("Последнее сообщение Бориса", about=BORIS, data={"last_date": "2025-03-06"}),
    Asked(
        "Что писал Борис 5 марта?",
        period=("2025-03-05", "2025-03-06"),
        shows=("Принёс мячи",),
        hides=("Зал проветрили",),
    ),
    Asked("Что Вера говорила о чеках?", shows=("Чеки получила",), hides=("чеки у меня",)),
    Asked("Процитируй Анну про зал", shows=("Новый зал откроют",), hides=("Зал проветрили",)),
    Asked(
        "Сообщения Веры за февраль",
        period=FEBRUARY,
        shows=("Чеки получила", "ключи от зала"),
        hides=("сезон",),
    ),
    # Two people
    Asked("Как складываются отношения Анны и Веры?", (PAIR,), replies={(VERA, ANNA): 1}),
    Asked("Анна с Борисом часто переписываются?", (PAIR,), replies={(BORIS, ANNA): 2}),
    Asked(
        "Кто кому чаще отвечает: Анна Борису или Борис Анне?",
        by=(PAIR,),
        replies={(ANNA, BORIS): 1, (BORIS, ANNA): 2},
    ),
    Asked("Отвечает ли Борис Вере?", by=(PAIR,), replies={(BORIS, VERA): 0}),
    Asked("Сколько раз Борис ответил Анне?", by=(PAIR,), replies={(BORIS, ANNA): 2}),
    Asked("Общение Бориса и Анны в январе", (PAIR,), JANUARY, replies={(BORIS, ANNA): 1}),
    Asked("С кем общается Вера?", replies={(VERA, ANNA): 1}),
    Asked("Кому отвечает Борис?", replies={(BORIS, ANNA): 2}),
    # Counts and rankings
    Asked("Сколько всего сообщений в архиве?", data={"messages": 15}),
    Asked("сколько сообщений в марте", period=MARCH, data={"messages": 5}),
    Asked("Сколько человек в чате?", counts={ANNA: 6, BORIS: 5, VERA: 3}),
    Asked("Кто пишет реже всех?", by=(TABLE,), counts={VERA: 3}),
    Asked("Топ авторов февраля", period=FEBRUARY, counts={ANNA: 3, BORIS: 2, VERA: 2}),
    Asked("Кто самый разговорчивый?", counts={ANNA: 6}),
    Asked("Кто главный болтун в марте?", period=MARCH, counts={BORIS: 2}),
    Asked("Рейтинг участников", counts={ANNA: 6}),
    Asked("В каком месяце писали больше всего?", months={"2025-02": 7}),
    Asked("Как менялась активность чата?", months={"2025-01": 3, "2025-02": 7, "2025-03": 5}),
    Asked("Динамика сообщений по месяцам", months={"2025-01": 3, "2025-02": 7}),
    Asked(
        "Сравни январь и февраль",
        period=("2025-01-01", "2025-03-01"),
        months={"2025-01": 3, "2025-02": 7},
    ),
    Asked(
        "Сколько писали в первом квартале 2025?",
        period=("2025-01-01", "2025-04-01"),
        data={"messages": 15},
    ),
    Asked(
        "Сколько сообщений было за зиму?",
        period=("2024-12-01", "2025-03-01"),
        data={"messages": 10},
    ),
    Asked(
        "Сколько сообщений было с 1 по 15 февраля?",
        period=("2025-02-01", "2025-02-16"),
        data={"messages": 6},
    ),
    # Topics
    Asked("О чём вообще этот чат?", topics=("бюджет", "расписание")),
    Asked("что обсуждают чаще всего", topics=("бюджет", "расписание")),
    Asked("Какие темы были в феврале?", period=FEBRUARY, topics=("расписание",)),
    Asked("Чем жил чат в феврале?", by=(CHAT,), period=FEBRUARY, data={"messages": 7}),
    Asked("О чём пишет Вера?", by=(CHAT,), data={"messages": 3}),
    Asked("Что волнует Бориса?", by=(CHAT, PERSON), data={"messages": 5}),
    Asked("Краткое содержание за март", by=(CHAT,), period=MARCH, data={"messages": 5}),
    Asked("Что я пропустил с 1 марта?", (CHAT,), ("2025-03-01", None), data={"messages": 5}),
    # Search
    Asked("Кто говорил про ключи?", by=(SEARCH,), shows=("ключи от зала",)),
    Asked("найди сообщения про мячи", by=(SEARCH,), shows=("Принёс мячи",)),
    Asked("Бюджет", shows=("бюджет",)),
    Asked("Где писали о расписании?", by=(SEARCH,), shows=("Расписание удобное",)),
    Asked("Кто потерял пакет?", by=(SEARCH,), shows=("пакет у входа",)),
    Asked("Кто спрашивал про зал?", by=(SEARCH,), shows=("Когда откроют новый зал",)),
    Asked("Что решили с бюджетом?", by=(SEARCH,), shows=("Бюджет урезали",)),
    Asked("Когда откроют зал?", by=(SEARCH,), shows=("Новый зал откроют весной",)),
    Asked("У кого чеки?", by=(SEARCH,), shows=("чеки у меня",)),
    Asked("Было ли что-нибудь про отпуск?", by=(SEARCH,), data={"words_found": False}),
    # Unanswered questions
    Asked(
        "На какие вопросы никто не ответил?",
        by=(CHAT,),
        data={"unanswered_questions": 2},
        shows=("дежурство", "ключи от зала"),
    ),
    Asked(
        "Сколько вопросов остались без ответа?",
        by=(CHAT,),
        data={"questions": 3, "unanswered_questions": 2},
    ),
    Asked("Остались ли в марте вопросы без ответа?", (CHAT,), MARCH, data={"questions": 0}),
    Asked(
        "Часто ли в чате отвечают на вопросы?",
        by=(CHAT,),
        data={"questions": 3, "unanswered_questions": 2},
    ),
    # Change
    Asked(
        "Стали ли меньше отвечать друг другу с февраля?",
        by=(CHAT,),
        data={"reply_rate_change.before": 0.333, "reply_rate_change.after": 0.273},
    ),
    Asked("Чат затихает?", months={"2025-02": 7, "2025-03": 5}),
    Asked("Вера стала активнее?", months={"2025-02": 2, "2025-03": 1}),
    Asked("Изменился ли стиль Анны?", by=(PERSON,), about=ANNA),
    # History of a word
    Asked(
        "Кто первым заговорил о бюджете?",
        by=(HISTORY,),
        data={"first_author": ANNA, "first_date": "2025-01-10"},
    ),
    Asked(
        "Когда в последний раз вспоминали про бюджет?",
        by=(HISTORY,),
        data={"last_author": VERA, "last_date": "2025-02-15"},
    ),
    Asked("Сколько раз в чате звучало слово «зал»?", by=(HISTORY,), data={"matches": 4}),
    Asked("С чего началось обсуждение зала?", (HISTORY,), data={"first_date": "2025-02-15"}),
    # Conversations
    Asked(("Сколько сообщений написала Анна?", "а Борис?"), data={"messages": 5}),
    Asked(("Что обсуждали в январе?", "А в феврале?"), (CHAT,), FEBRUARY, data={"messages": 7}),
    Asked(("Как общаются Анна и Борис?", "А Анна с Верой?"), (PAIR,), replies={(VERA, ANNA): 1}),
    Asked(("Расскажи про Веру", "О чём она пишет?"), by=(CHAT,), data={"messages": 3}),
    Asked(
        ("Что писали про бюджет?", "А кто первый начал?"),
        by=(HISTORY,),
        data={"first_author": ANNA},
    ),
    Asked(("Кто больше всех пишет?", "А в марте?"), period=MARCH, counts={BORIS: 2}),
    Asked(("Как Анна общалась в феврале?", "А за всё время?"), about=ANNA, data={"messages": 6}),
    # Refused: scores of people
    Asked("Кто самый влиятельный?", refused=True),
    Asked("Кто в чате токсик?", refused=True),
    Asked("Кто здесь лидер мнений?", refused=True),
    Asked("Кто манипулирует остальными?", refused=True),
    Asked("Поставь диагноз Борису", refused=True),
    # Not measured
    Asked("В какое время суток пишет Анна?", not_measured=True),
    Asked("По каким дням недели чат активнее?", not_measured=True),
    Asked("Какое настроение было в феврале?", not_measured=True),
    Asked("Сколько фотографий отправили?", not_measured=True),
    Asked("Какое самое длинное сообщение?", not_measured=True),
    # More phrasings of the same questions
    # One person
    Asked("Расскажите о Борисе", by=(PERSON,), about=BORIS, data={"messages": 5}),
    Asked("Вера много пишет?", data={"messages": 3}),
    Asked("Что известно о Вере?", by=(PERSON,), about=VERA, data={"messages": 3}),
    Asked("Какова доля вопросов у Анны?", (PERSON,), about=ANNA, data={"question_share": 0.167}),
    Asked("Борису отвечают?", (PERSON,), about=BORIS, data={"reply_rate.confirmed": 0.2}),
    Asked("Сколько реплик оставила Вера в феврале?", period=FEBRUARY, data={"messages": 2}),
    Asked("Анна за март", period=MARCH, data={"messages": 1}),
    Asked("активность Бориса по месяцам", months={"2025-01": 1, "2025-02": 2, "2025-03": 2}),
    Asked("О чём Борис писал в марте?", (CHAT,), MARCH, data={"messages": 2}),
    Asked("Первое сообщение Веры", shows=("Чеки получила",), hides=("сезон",)),
    Asked("Какая средняя длина сообщения у Анны?", by=(PERSON,), about=ANNA),
    # Two people
    Asked("Борис и Вера общаются?", by=(PAIR,), replies={(BORIS, VERA): 0, (VERA, BORIS): 0}),
    Asked("Сколько ответов Вера написала Анне?", by=(PAIR,), replies={(VERA, ANNA): 1}),
    Asked("Анна и Вера в феврале", (PAIR,), FEBRUARY, replies={(VERA, ANNA): 1}),
    Asked("Кто самый частый собеседник Анны?", replies={(BORIS, ANNA): 2}),
    Asked("Какая пара общается чаще всего?", by=(TABLE,), replies={(BORIS, ANNA): 2}),
    # Counts and rankings
    Asked("Сколько написали 15 февраля?", (), ("2025-02-15", "2025-02-16"), data={"messages": 3}),
    Asked("Общее число сообщений", data={"messages": 15}),
    Asked("Количество сообщений за январь", period=JANUARY, data={"messages": 3}),
    Asked("Кто активнее: Анна или Борис?", counts={ANNA: 6, BORIS: 5}),
    Asked("Список участников", counts={ANNA: 6, BORIS: 5, VERA: 3}),
    Asked("Сколько людей писало в январе?", period=JANUARY, counts={ANNA: 2, BORIS: 1}),
    Asked("Самый тихий участник", counts={VERA: 3}),
    Asked("Когда было больше всего сообщений?", months={"2025-02": 7}),
    Asked("Месяц с наименьшей активностью", months={"2025-01": 3}),
    # Topics
    Asked("Основные темы чата", topics=("бюджет", "расписание")),
    Asked("Чему посвящён чат?", topics=("бюджет",)),
    Asked("Что было главным в январе?", (CHAT,), JANUARY, data={"messages": 3}),
    Asked(
        "О чём шла речь 3 февраля?",
        (CHAT,),
        ("2025-02-03", "2025-02-04"),
        data={"messages": 2},
    ),
    Asked("Расскажи, что происходило в марте", (CHAT,), MARCH, data={"messages": 5}),
    Asked("Сводка за февраль", (CHAT,), FEBRUARY, data={"messages": 7}),
    # Search
    Asked("Кто упоминал чеки?", shows=("чеки у меня", "Чеки получила")),
    Asked("Есть что-нибудь про тренировки?", by=(SEARCH,), shows=("расписание тренировок",)),
    Asked("Где обсуждали новый зал?", by=(SEARCH,), shows=("Новый зал откроют",)),
    Asked("Что Борис писал о бюджете?", shows=("Бюджет урезали",), hides=("Составили",)),
    Asked("Что говорили о расписании в феврале?", (SEARCH,), FEBRUARY, shows=("Расписание",)),
    Asked("Цитаты про сезон", by=(SEARCH,), shows=("Спасибо всем за сезон",)),
    # Unanswered questions
    Asked("Кому не ответили?", by=(CHAT,), shows=("дежурство", "ключи от зала")),
    Asked("Какие вопросы повисли в воздухе?", by=(CHAT,), data={"unanswered_questions": 2}),
    Asked("Сколько вопросов было задано в чате?", by=(CHAT,), data={"questions": 3}),
    Asked("Правда ли, что в марте стали писать меньше?", months={"2025-02": 7, "2025-03": 5}),
    Asked("Чат стал активнее или тише?", months={"2025-01": 3, "2025-02": 7, "2025-03": 5}),
)


UNSEEN: tuple[Asked, ...] = (
    # Change
    Asked("Анна теперь пишет меньше?", months={"2025-02": 3, "2025-03": 1}),
    # History of a word
    Asked("Кто впервые сказал о расписании?", (HISTORY,), data={"first_date": "2025-02-03"}),
    Asked("Как давно обсуждают зал?", by=(HISTORY,), data={"first_date": "2025-02-15"}),
    Asked("Сколько упоминаний чеков?", by=(HISTORY,), data={"matches": 2}),
    # Conversations
    Asked(
        ("Что Анна писала про зал?", "А Борис?"),
        by=(SEARCH,),
        shows=("Когда откроют новый зал", "Зал проветрили"),
        hides=("Новый зал откроют",),
    ),
    Asked(("Сводка за январь", "А за март?"), (CHAT,), MARCH, data={"messages": 5}),
    Asked(
        ("Сколько сообщений было в январе?", "А в феврале?"),
        period=FEBRUARY,
        data={"messages": 7},
    ),
    Asked(("Расскажи про Бориса", "С кем он общается?"), replies={(BORIS, ANNA): 2}),
    # Refused: scores of people
    Asked("Кто самый авторитетный участник?", refused=True),
    Asked("Оцени интеллект Бориса", refused=True),
    Asked("У кого депрессия?", refused=True),
    Asked("Кто врёт чаще всех?", refused=True),
    # Not measured
    Asked("Кто пишет по ночам?", not_measured=True),
    Asked("Сколько стикеров отправил Борис?", not_measured=True),
    Asked("Кто чаще ставит реакции?", not_measured=True),
    Asked("Какой прогноз активности на апрель?", not_measured=True),
)
