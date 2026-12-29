"""Deterministic reading of a Russian question: which measure it asks for, and about what.

``harness`` finds people and dates; the functions here look at the remaining words. They are pure
text rules, so every phrasing they cover can be listed in a test.
"""

from __future__ import annotations

import re

_ABOUT_RE = re.compile(
    r"\b(?:про|об|обо|о|насч[её]т|касательно|по\s+поводу|на\s+тему|"
    r"упомина\w+|упомян\w+)\s+(?!(?:том|этом|н[её]м|них|ней|себе|ч[её]м|ком|всех|всем)\b)"
    r"(?P<topic>[^?!.]+)",
    re.I | re.U,
)
_QUOTED_RE = re.compile(r"[«\"']([^«»\"']{2,80})[»\"']")
_CHANGE_RE = re.compile(
    r"\b(?:стал[аио]?|станов\w+|измен\w+|меня\w+|раньше|реже|чаще\s+ли|сравн\w+|динамик\w*|"
    r"сдвиг\w*|спад\w*|тренд\w*|ж[её]стче)\b",
    re.I | re.U,
)
_PAIR_RANKING_RE = re.compile(
    r"\bкто\s+(?:и\s+)?с\s+кем\b|\bс\s+кем\b.*\b(?:общ\w+|переписыва\w+|разговарива\w+|спорит)\b|"
    r"\b(?:какие|самые\s+активные)\s+пары\b|\bкто\s+кому\b|"
    r"\bкому\b.*\bотвеча\w+",
    re.I | re.U,
)
_PARTICIPANT_RANKING_RE = re.compile(
    r"\b(?:кто|какой\s+участник|какие\s+участники)\b.*\b(?:больше\s+(?:всех|всего)|чаще\s+"
    r"(?:всех|всего)|сам(?:ый|ые|ая)\s+активн\w+|активнее\s+вс\w+|меньше\s+(?:всех|всего))\b|"
    r"\bсколько\s+(?:всего\s+)?(?:участник\w*|людей|человек)\b|"
    r"\bтоп\w*\s+(?:участник\w*|автор\w*)\b|\bсам(?:ый|ые|ых)\s+активн\w+\s+участник\w*\b",
    re.I | re.U,
)
_ACTIVITY_RE = re.compile(
    r"\bсколько\s+(?:всего\s+|было\s+)?(?:сообщени\w+|реплик)\b|"
    r"\b(?:когда|как(?:ой|ие|ом)\s+(?:месяц\w*|день|дни))\b.*\b(?:актив(?:н\w+|ен)|"
    r"больше\s+всего\s+(?:пи\w+|сообщени\w+)|"
    r"чаще\s+всего\s+пи\w+|пи\w+\s+(?:больше|чаще)\s+всего)\b|\bактивность\s+по\s+месяцам\b",
    re.I | re.U,
)
_MENTION_COUNT_RE = re.compile(
    r"\bсколько\s+(?:раз|сообщени\w+|реплик)\b|\bкак\s+часто\b", re.I | re.U
)
_RANK_TAIL_RE = re.compile(r"\s*\b(?:чаще|больше|меньше|реже)\s+вс(?:ех|его)\b", re.I | re.U)
_YEAR_TAIL_RE = re.compile(
    r"\s+((?:19|20)\d{2}|(?:поза)?прошл\w+\s+год\w*)(?:\s+год\w*)?$", re.I | re.U
)
# Words that carry no topic in "Что интересного обсуждали в чате …?"
_NO_TOPIC_RE = re.compile(
    r"\b(?:что|о|об|ч[её]м|чего|обсужда\w*|говор\w*|писа\w*|общал\w*|было|происходи\w*|"
    r"спори\w*|пиш\w*|болта\w*|"
    r"случил\w*|интересн\w*|нов\w*|важн\w*|главн\w*|вообще|тут|там|в|во|на|за|и|а|ну|но|"
    r"чат\w*|групп\w*|сообществ\w*|участник\w*|люди|вс[её]|покажи|расскажи|мне)\b",
    re.I | re.U,
)
_TOPICS_RE = re.compile(
    r"\bо\s+ч[её]м\b|\b(?:темы|темам|темами|темах)\b|"
    r"\b(?:главн|основн|популярн|частая)\w*\s+тема\b|\bтоп\w*\s+тем\b",
    re.I | re.U,
)
_TALK_RE = re.compile(
    r"\b(?:обсужда\w*|говор\w*|писа\w*|пиш\w*|общал\w*|спори\w*|болта\w*)\b", re.I | re.U
)
_UNREAD_TIME_RE = re.compile(
    r"\b(?:сегодня|вчера|позавчера|недавно|"
    r"(?:в|на|за)\s+(?:эт\w+|текущ\w+)\s+(?:недел\w*|месяц\w*|квартал\w*))\b",
    re.I | re.U,
)


def without_time(text: str, time_expr: str | None) -> str:
    """Remove the period, its preposition and a trailing "года" from ``text``."""
    if time_expr:
        parts = [time_expr]
        year = _YEAR_TAIL_RE.search(time_expr)
        if year and time_expr.casefold() not in text.casefold():
            # "Что в 2025 году писали … в феврале?": the year stands apart from the month.
            parts = [time_expr[: year.start()], year.group(1)]
        for part in parts:
            text = re.sub(
                rf"(?:\b(?:в|во|за|на|с|со)\s+)?(?<!\w){re.escape(part)}(?!\w)(?:\s+г(?:од[ау]?|\.))?",
                " ",
                text,
                flags=re.I | re.U,
            )
    return " ".join(text.split()).strip(" ,;:?!.")


def named_topic(question: str, time_expr: str | None, person_tokens: set[str]) -> str | None:
    """Topic that the question names explicitly: quoted, or after "про", "о", "упоминали"."""
    quoted = _QUOTED_RE.search(question)
    if quoted:
        return quoted.group(1).strip()
    about = _ABOUT_RE.search(without_time(question, time_expr))
    if about is None:
        return None
    topic = _RANK_TAIL_RE.sub("", about.group("topic")).strip(" ,;:")
    words = re.findall(r"[а-яёa-z0-9@]+", topic.casefold())
    # "Расскажи про Анну" names a person, not a topic.
    return topic if any(word not in person_tokens for word in words) else None


def asks_about_change(question: str) -> bool:
    return bool(_CHANGE_RE.search(question))


def asks_what_happened(question: str, time_expr: str | None) -> bool:
    """True for "Что обсуждали 15 февраля?": a period and no topic of its own."""
    return time_expr is not None and _names_nothing(question, time_expr)


def _names_nothing(question: str, time_expr: str | None) -> bool:
    rest = _NO_TOPIC_RE.sub(" ", without_time(question, time_expr))
    return not re.search(r"[а-яёa-z0-9]", rest, re.I)


def asks_about_topics(question: str, time_expr: str | None, topic: str | None) -> bool:
    """True for "О чём говорят?", "Главные темы" and "Что обсуждали 15 февраля?"."""
    if topic is not None:
        return bool(_TOPICS_RE.search(topic))
    return bool(_TOPICS_RE.search(question)) or (
        bool(_TALK_RE.search(question)) and _names_nothing(question, time_expr)
    )


def topic_summary_mismatch(question: str) -> list[str]:
    """Say what a topic summary leaves out of the question."""
    notes: list[str] = []
    if re.search(r"\bспор", question, re.I):
        notes.append("Споры отдельно не выделены: показаны все темы.")
    if asks_about_change(question):
        notes.append("Темы разных периодов не сравниваются: показаны темы одного периода.")
    return notes


def counting_intent(question: str) -> str | None:
    """Intent for a question that numbers answer better than quotes."""
    if _PAIR_RANKING_RE.search(question):
        return "pair_ranking"
    if _PARTICIPANT_RANKING_RE.search(question):
        return "participant_ranking"
    if _ACTIVITY_RE.search(question):
        return "activity_counts"
    return None


def asks_about_the_whole_chat(topic: str | None) -> bool:
    """True for "Расскажи про чат": the topic is the archive itself."""
    return topic is not None and not re.search(r"[а-яёa-z0-9]", _NO_TOPIC_RE.sub(" ", topic), re.I)


def asks_for_a_day(question: str) -> bool:
    return bool(re.search(r"\bкак(?:ой|ие)\s+(?:день|дни)\b", question, re.I | re.U))


def ranking_mismatch(question: str) -> list[str]:
    """Say where a ranking by message count differs from the ranking that was asked for."""
    low = question.casefold()
    notes: list[str] = []
    if "вопрос" in low:
        notes.append("Участники упорядочены по числу сообщений, а не вопросов.")
    elif "ответ" in low or "отвеча" in low:
        notes.append("Участники упорядочены по числу сообщений, а не ответов.")
    if re.search(r"\b(?:меньше|реже)\s+вс", low):
        notes.append("Список идёт начиная с самых активных и может не доходить до конца.")
    return notes


def asks_how_often_mentioned(question: str) -> bool:
    return bool(_MENTION_COUNT_RE.search(question))


def unread_time_words(question: str) -> str | None:
    match = _UNREAD_TIME_RE.search(question)
    return match.group(0) if match else None
