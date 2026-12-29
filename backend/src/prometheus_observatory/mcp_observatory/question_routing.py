"""Deterministic reading of a Russian question: which measure it asks for, and about what.

``harness`` finds people and dates; the functions here look at the remaining words. They are pure
text rules, so every phrasing they cover can be listed in a test.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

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
_QUIET = r"(?:тих\w*|молчалив\w*|неактивн\w*|пассивн\w*|молчун\w*)"
_LOUD = r"(?:активн\w*|разговорчив\w*|болтлив\w*|общительн\w*|говорлив\w*|болтун\w*)"
_WRITES = r"(?:на)?пи(?:ш|с)\w+"
_MORE_OR_LESS = r"(?:больше|чаще|меньше|реже)"
_PAIR_RANKING_RE = re.compile(
    r"\bкто\s+(?:и\s+)?с\s+кем\b|\bс\s+кем\b.*\b(?:общ\w+|переписыва\w+|разговарива\w+|спорит)\b|"
    r"\b(?:как(?:ие|ая|ой)|самые\s+активные)\s+пар[аыеу]\b|\bкто\s+кому\b|"
    r"\bкому\b.*\bотвеча\w+|\b(?:топ|рейтинг|список)\S*\s+пар\b",
    re.I | re.U,
)
_PARTICIPANT_RANKING_RE = re.compile(
    r"\b(?:кто|какой\s+участник|какие\s+участники)\b.*\b(?:больше\s+(?:всех|всего)|чаще\s+"
    r"(?:всех|всего)|активнее\s+вс\w+|(?:меньше|реже)\s+(?:всех|всего)|"
    rf"(?:сам\w+|главн\w+|наиболее)\s+(?:{_LOUD}|{_QUIET}))\b|"
    rf"\b(?:сам\w+|наиболее)\s+(?:{_LOUD}|{_QUIET})\s+(?:участник|автор|человек|люди)\w*\b|"
    r"\bсам\w+\s+\w+\s+участник\w*\b|"
    r"\b(?:сколько|числ\w+|количеств\w+)\s+(?:всего\s+)?(?:участник\w*|людей|человек|автор\w*)\b|"
    r"\b(?:топ|рейтинг|список|перечень)\S*\s+(?:участник\w*|автор\w*|людей|пользовател\w*)\b",
    re.I | re.U,
)
# Everything in such a question that a count of messages does answer.
_RANKED_BY_MESSAGES_RE = re.compile(
    rf"\b(?:кто|как(?:ой|ие)|сколько|{_MORE_OR_LESS}|всех|всего|сам\w+|главн\w+|наиболее|{_LOUD}|"
    rf"{_QUIET}|активнее|участник\w*|автор\w*|людей|человек\w*|пользовател\w*|топ\S*|рейтинг\w*|"
    r"список\w*|перечень|числ\w+|количеств\w+|сообщени\w+|реплик\w*|у|нас|из|них|же|активност\w*)\b",
    re.I | re.U,
)
# "Кто активнее: Анна или Борис?" compares two people by how much they write.
_WHO_WRITES_MORE_RE = re.compile(
    r"(?!.*\b(?:кому|кем|отвеча\w*|ответ\w*|друг\w*)\b)(?=.*\b(?:или|чем)\b).*"
    r"\b(?:активнее|разговорчивее|болтливее|"
    rf"{_MORE_OR_LESS}\s+(?:сообщени\w+|{_WRITES})|{_WRITES}\s+{_MORE_OR_LESS})\b",
    re.I | re.U,
)
_LEAST_RE = re.compile(rf"\b(?:меньше|реже)\s+вс(?:ех|его)\b|\b{_QUIET}\b", re.I | re.U)
_ACTIVITY_RE = re.compile(
    r"\bсколько\s+(?:всего\s+|было\s+)?(?:сообщени\w+|реплик)\b|"
    rf"\bсколько\s+(?:всего\s+)?{_WRITES}\b|"
    r"\b(?:количеств\w+|числ\w+|объ[её]м\w*|динамик\w*)\s+(?:сообщени\w+|реплик|переписк\w+)\b|"
    r"\bактивност\w*\b|"
    r"\b(?:когда|как(?:ой|ие|ом)\s+(?:месяц\w*|день|дни))\b.*\b(?:актив(?:н\w+|ен)|"
    r"больше\s+всего\s+(?:пи\w+|сообщени\w+)|"
    r"чаще\s+всего\s+пи\w+|пи\w+\s+(?:больше|чаще)\s+всего)\b",
    re.I | re.U,
)
# "Стал активнее", "стали меньше писать", "чат затихает": more or fewer messages than before.
_VOLUME_RE = re.compile(
    rf"\b(?:активнее|пассивнее|тише|оживл[её]нн\w+|молчаливее|{_MORE_OR_LESS}\s+(?:сообщени\w+|"
    rf"{_WRITES})|(?:сообщени\w+|{_WRITES})\s+{_MORE_OR_LESS})\b",
    re.I | re.U,
)
_BECAME_RE = re.compile(r"\bстал[аио]?\b", re.I | re.U)
_FADING_RE = re.compile(
    r"\b(?:чат|групп\w+|переписк\w+|общени\w+|сообществ\w+)\b.*"
    r"\b(?:затих\w*|ожива\w*|ожив[её]т|ожил\w*|оживи\w*|замира\w*|замер\w*|угас\w*|умира\w*)\b|"
    r"\bчат\w*\s+(?:совсем\s+)?умер\b",
    re.I | re.U,
)
_MENTION_COUNT_RE = re.compile(
    r"\bсколько\s+(?:раз|сообщени\w+|реплик|писа\w+|говори\w+|обсужда\w+)\b|\bкак\s+часто\b",
    re.I | re.U,
)
# The first or the last time that something was said.
_FIRST_OR_LAST_RE = re.compile(
    r"\bкто\s+(?:\w+\s+)?(?:перв\w+|последн\w+|раньше\s+всех)\b|"
    r"\bкогда\s+(?:\w+\s+)?(?:в\s+)?(?:перв\w+|последн\w+)\s+раз\b|"
    r"\b(?:перв\w+|последн\w+)\s+упоминани\w+\b|\bс\s+чего\s+(?:вс[её]\s+)?нача\w+\b|"
    r"\bкогда\s+(?:нача\w+|переста\w+)\s+(?:говор|обсужд|пис)\w+\b|\bвпервые\b",
    re.I | re.U,
)
# "Когда начали обсуждать зал?": what follows is the topic.
_STARTED_SAYING_RE = re.compile(
    r"\bкогда\s+(?:нача\w+|переста\w+)\s+(?:говор|обсужд|пис)\w+\s+(?P<topic>[^?!.]+)", re.I | re.U
)
_STARTED_RE = re.compile(
    r"\b(?:нача\w+|заговор\w+|сказал\w*|упомяну\w+|поднял\w*|разговор\w*|обсуждени\w+)\b",
    re.I | re.U,
)
_SUBJECT_RE = re.compile(
    r"\b(?:обсуждени\w+|разговор\w*|истори\w+|слов\w+|термин\w*)\s+(?P<topic>[^?!.]+)", re.I | re.U
)
_PERSONS_MESSAGE_RE = re.compile(
    r"\b(?P<end>перв|последн)(?P<ending>\w+)\s+(?:сообщени\w+|реплик\w*|раз)\b", re.I | re.U
)
_UNANSWERED_RE = re.compile(
    r"\bбез\s+ответ\w*|\bне\s+отвечают\b|\bигнор|\bunanswered\b|\bсколько\s+вопросов\b|"
    r"\b(?:вопрос\w*|никто|кому)\b.*\bне\s+ответил\w*|\bвопрос\w*\b.*\bповис\w*|"
    r"\bникто\b.*\bне\s+отвеча\w+|"
    r"\bотвеча(?:ют|ли)\s+(?:\w+\s+)?на\s+(?:\w+\s+)?вопрос\w*",
    re.I | re.U,
)
# Asks for a summary. The words around it must name nothing else: "итоги голосования" is a search.
_DIGEST_RE = re.compile(
    r"\bкратк\w+\s+содержани\w*|"
    r"\b(?:содержани|сводк|резюме|дайджест|выжимк|итог|саммари|истори)\w*|"
    r"\bпереска\w+|\b(?:я\s+)?пропусти\w+|\bчем\s+(?:жил\w*|жив[её]т|занима\w+)\b",
    re.I | re.U,
)
_DIGEST_REST_RE = re.compile(
    r"\b(?:как(?:ой|ая|ие|ое|овы)|кратк\w+|коротк\w+|вкратце|подвед\w*|сделай\w*|дай\w*|"
    r"состав\w*|пожалуйста|период\w*|год\w*|месяц\w*|недел\w*|переписк\w*|я|мы)\b",
    re.I | re.U,
)
_RANK_TAIL_RE = re.compile(r"\s*\b(?:чаще|больше|меньше|реже)\s+вс(?:ех|его)\b", re.I | re.U)
_YEAR_TAIL_RE = re.compile(
    r"\s+((?:19|20)\d{2}|(?:поза)?прошл\w+\s+год\w*)(?:\s+год\w*)?$", re.I | re.U
)
# Words that carry no topic in "Что интересного обсуждали в чате …?"
_NO_TOPIC_RE = re.compile(
    r"\b(?:что|о|об|ч[её]м|чего|обсужда\w*|говор\w*|писа\w*|общал\w*|было|происходи\w*|"
    r"спори\w*|пиш\w*|болта\w*|чаще|больше|всего|обычно|"
    r"случил\w*|интересн\w*|нов\w*|важн\w*|главн\w*|вообще|тут|там|в|во|на|за|и|а|ну|но|"
    r"чат\w*|групп\w*|сообществ\w*|участник\w*|люди|вс[её]|покажи|расскажи|мне)\b",
    re.I | re.U,
)
_TOPICS_RE = re.compile(
    r"\bо\s+ч[её]м\b|\bчему\s+посвящ\w+|\b(?:темы|темам|темами|темах)\b|"
    r"\b(?:главн|основн|популярн|частая)\w*\s+тема\b|\b(?:топ|список|рейтинг)\S*\s+тем\b",
    re.I | re.U,
)
_TALK_RE = re.compile(
    r"\b(?:обсужда\w*|говор\w*|писа\w*|пиш\w*|общал\w*|спори\w*|болта\w*)\b", re.I | re.U
)
_UNREAD_TIME_RE = re.compile(
    r"\b(?:сегодня|вчера|позавчера|недавно|"
    r"(?:в|на|за)\s+(?:эт\w+|текущ\w+)\s+(?:недел\w*|месяц\w*|квартал\w*)|"
    r"(?<=итоги )(?:года|месяца|недели|квартала))\b",
    re.I | re.U,
)




@dataclass(frozen=True, slots=True)
class NotMeasured:
    """Something that the archive measures do not cover, and the measure that comes closest."""

    note: str
    closest_intent: str


_NOT_MEASURED: tuple[tuple[re.Pattern[str], NotMeasured], ...] = (
    (
        re.compile(
            r"\bврем\w+\s+(?:суток|дня)\b|\bв\s+(?:какое\s+время|каком\s+часу|какие\s+часы)\b|"
            r"\bпо\s+(?:часам|утрам|вечерам|ночам)\b|\b(?:утром|вечером|ночью)\b",
            re.I | re.U,
        ),
        NotMeasured("Активность по времени суток не измеряется.", "activity_counts"),
    ),
    (
        re.compile(
            r"\bдн\w+\s+недели\b|\bдень\s+недели\b|\bпо\s+(?:будням|выходным)\b|\bв\s+выходные\b",
            re.I | re.U,
        ),
        NotMeasured("Активность по дням недели не измеряется.", "activity_counts"),
    ),
    (
        re.compile(r"\b(?:настроени|эмоци|тональност|атмосфер)\w*", re.I | re.U),
        NotMeasured("Настроение не измеряется.", "community_overview"),
    ),
    (
        re.compile(
            r"(?=.*\b(?:сколько|количеств\w+|числ\w+|чаще|больше)\b).*\b(?:фото\w*|картин\w+|видео\w*|"
            r"стикер\w*|голосов\w+|кружочк\w+|реакци\w+|лайк\w*|смайл\w*|эмодзи|гифк\w+|мем\w*|"
            r"ссыл\w+)\b",
            re.I | re.U,
        ),
        NotMeasured("Число вложений, ссылок и реакций не измеряется.", "activity_counts"),
    ),
    (
        re.compile(
            r"\bсам\w+\s+(?!перв|последн|активн)\w+\s+(?:сообщени\w+|реплик\w*|пост\w*|шутк\w*)\b",
            re.I | re.U,
        ),
        NotMeasured(
            "Рейтинг отдельных сообщений (по длине, реакциям и так далее) не измеряется.",
            "community_overview",
        ),
    ),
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


def compares_how_much_they_write(question: str) -> bool:
    """True for "Кто активнее: Анна или Борис?"."""
    return bool(_WHO_WRITES_MORE_RE.search(question))


def asks_about_volume_change(question: str) -> bool:
    """True for "Чат стал активнее?": more or fewer messages, not a changed reply rate."""
    if _PARTICIPANT_RANKING_RE.search(question):  # "Кто пишет реже всех?"
        return False
    return bool(_FADING_RE.search(question)) or (
        asks_about_change(question) and bool(_VOLUME_RE.search(question))
    )


def compares_with_before(question: str) -> bool:
    """True when "в марте" in the question is one side of a comparison and not its scope."""
    return bool(_BECAME_RE.search(question)) or bool(_FADING_RE.search(question))


def only_compares_periods(question: str, time_expr: str | None) -> bool:
    """True for "Сравни январь и февраль": two periods and nothing to compare them by."""
    rest = without_time(question, time_expr)
    compared = re.sub(r"\bсравни\w*", " ", rest, flags=re.I | re.U)
    return time_expr is not None and compared != rest and _names_nothing(compared, None)


def comparison_topic(question: str, time_expr: str | None) -> str | None:
    """What "Сравни бюджет и расписание" compares, when it is neither periods nor activity."""
    if time_expr is not None or not re.match(r"\s*сравни\w*\s", question, re.I | re.U):
        return None
    rest = re.sub(r"^\s*сравни\w*\s+", "", question, flags=re.I | re.U).strip(" ?!.")
    measured = re.compile(
        r"\b(?:период|раньше|сейчас|теперь|до|после|год|месяц|квартал|половин|недел|отве|отклик|"
        r"актив|сообщени|чат|групп|сообществ|участник|люд)\w*",
        re.I | re.U,
    )
    return None if not rest or measured.search(rest) else rest


def asks_for_a_digest(question: str, time_expr: str | None) -> bool:
    """True for "Сводка за февраль" and "Что я пропустил с 1 марта?"."""
    rest = without_time(question, time_expr)
    without_digest = _DIGEST_RE.sub(" ", rest)
    return without_digest != rest and _names_nothing(
        _DIGEST_REST_RE.sub(" ", without_digest), None
    )


def asks_about_unanswered(question: str) -> bool:
    return bool(_UNANSWERED_RE.search(question))


def first_or_last_topic(
    question: str, time_expr: str | None, topic: str | None, earlier_topic: str | None = None
) -> str | None:
    """Whose first or last mention the question asks for: "Кто первым заговорил о бюджете?".

    ``earlier_topic`` serves "А кто первый начал?", which names nothing itself.
    """
    if not _FIRST_OR_LAST_RE.search(question):
        return None
    if topic is not None:
        return topic
    rest = without_time(question, time_expr)
    subject = _STARTED_SAYING_RE.search(rest) or _SUBJECT_RE.search(rest)
    if subject:
        return subject.group("topic").strip(" ,;:")
    rest = _STARTED_RE.sub(" ", _FIRST_OR_LAST_RE.sub(" ", rest))
    about_the_chat = re.search(r"\b(?:чат|групп|сообществ)\w*", rest, re.I | re.U)
    return earlier_topic if _names_nothing(rest, None) and not about_the_chat else None


def edge_messages(question: str) -> int:
    """Which of a person's messages are asked for: 1 is the first, -1 the last, -5 the last five."""
    match = _PERSONS_MESSAGE_RE.search(question)
    if match is None:
        return 0
    count = 5 if re.match(r"(?:ые|ие|ых|их)", match.group("ending"), re.I) else 1
    return count if match.group("end").casefold() == "перв" else -count


def not_measured(question: str, topic: str | None = None) -> NotMeasured | None:
    """What the question asks for that no tool measures; words of its topic do not count."""
    if topic:
        question = question.replace(topic, " ")
    return next((gap for pattern, gap in _NOT_MEASURED if pattern.search(question)), None)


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


def asks_for_the_least(question: str) -> bool:
    return bool(_LEAST_RE.search(question))


def ranking_mismatch(question: str, time_expr: str | None) -> list[str]:
    """Say where a ranking by message count differs from the ranking that was asked for."""
    low = question.casefold()
    notes: list[str] = []
    if "вопрос" in low:
        notes.append("Участники упорядочены по числу сообщений, а не вопросов.")
    elif "ответ" in low or "отвеча" in low:
        notes.append("Участники упорядочены по числу сообщений, а не ответов.")
    elif not compares_how_much_they_write(question):
        rest = _RANKED_BY_MESSAGES_RE.sub(" ", without_time(question, time_expr))
        other = " ".join(re.findall(r"[а-яёa-z]+", _NO_TOPIC_RE.sub(" ", rest), re.I))
        if other:
            notes.append(f"«{other}» не измеряется: участники упорядочены по числу сообщений.")
    return notes


def asks_how_often_mentioned(question: str) -> bool:
    return bool(_MENTION_COUNT_RE.search(question))


def unread_time_words(question: str) -> str | None:
    match = _UNREAD_TIME_RE.search(question)
    return match.group(0) if match else None
