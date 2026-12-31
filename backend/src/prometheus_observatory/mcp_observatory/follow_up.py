"""What a short question borrows from the question before it.

Two cases are handled. "А в марте?" has nothing but new slots, so it repeats the previous question
with those slots replaced. "Что она писала про бюджет?" is a question of its own in which a pronoun
points back. Everything borrowed is named in the answer, so a wrong guess is visible.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .grounding import _get_morph

_ALL_TIME_RE = re.compile(
    r"\bза\s+вс[её]\s+время\b|\bза\s+весь\s+(?:архив|период)\b|\bпо\s+всему\s+архиву\b|"
    r"\bв\s+целом\b",
    re.I | re.U,
)
# Words that a follow-up may contain besides a person, a topic and a period.
_CONNECTING_RE = re.compile(
    r"а|и|но|ну|же|или|если|то|как|что|насч[её]т|теперь|тоже|также|именно|только|у|для|со?|по|за|"
    r"на|во?|из|от|к|про|об?|обо|упоминал[аи]?|тем[ауе]|там|тут",
    re.U,
)
_ONE_PERSON_RE = re.compile(r"\b(?:он|она|его|её|ее|ему|ей|ней|нему|него|неё|нее|ним|нём)\b", re.I)
# Forms that name another person even after somebody's name: "Что Борис ей ответил?".
_TO_ONE_PERSON_RE = re.compile(r"\b(?:ему|ей|ней|нему|ним)\b", re.I)
_TWO_PEOPLE_RE = re.compile(r"\b(?:они|их|им|ими|ними|них)\b", re.I)
_SAME_TOPIC_RE = re.compile(
    r"\b(?:об\s+этом|про\s+это|(?:на\s+)?эту\s+тему|(?:об?\s+|по\s+)?этой\s+теме)\b", re.I | re.U
)
_SAME_PERIOD_RE = re.compile(
    r"\bтогда\b|\b(?:в|за)\s+(?:этот|тот)\s+(?:же\s+)?(?:период|месяц|день|год)\b|"
    r"\bв\s+(?:это|то)\s+(?:же\s+)?время\b",
    re.I | re.U,
)
_ABOUT_START_RE = re.compile(
    r"\b(?:про|о|об|обо|насч[её]т)\s+(?!(?:н[её]м|ней|них|этом|том|ч[её]м|ком)\b)", re.I
)
_BARE_START_RE = re.compile(r"^\s*(?:ну\s+)?(?:а|и)\s+", re.I | re.U)


@dataclass(frozen=True, slots=True)
class References:
    """A question with its pronouns replaced, and what they were taken to mean."""

    question: str
    people: tuple[str, ...] = ()
    topic: str | None = None
    period: str | None = None
    unclear: str | None = None


def starts_as_follow_up(question: str) -> bool:
    return bool(_BARE_START_RE.match(question))


def covers_all_time(question: str) -> bool:
    return bool(_ALL_TIME_RE.search(question))


def has_only_new_slots(rest: str, topic: str | None, person_words: set[str]) -> bool:
    """True when ``rest`` (the question without its period) asks nothing of its own."""
    rest = _ALL_TIME_RE.sub(" ", rest)
    if topic:
        rest = rest.replace(topic, " ")
    words = re.findall(r"[а-яёa-z0-9@]+", rest.casefold())
    return all(_CONNECTING_RE.fullmatch(word) or word in person_words for word in words)


def bare_topic(rest: str) -> str | None:
    """The noun of "А зал?", which can only replace the topic of the previous question."""
    start = _BARE_START_RE.match(rest)
    phrase = rest[start.end() :].strip(" ,;:?!.") if start else ""
    words = re.findall(r"[а-яёa-z0-9]+", phrase.casefold())
    if not 1 <= len(words) <= 3:
        return None
    tags = [_get_morph().parse(word)[0].tag for word in words]
    # "А почему?" and "А летом?" are not topics.
    nouns = [tag for tag in tags if tag.POS == "NOUN" and tag.case in {"nomn", "accs"}]
    return phrase if nouns and all(tag.POS in {"NOUN", "ADJF"} for tag in tags) else None


def points_to_another(question: str, person_words: set[str]) -> bool:
    """True when a pronoun cannot mean the one person whom the question names."""
    pronoun = _ONE_PERSON_RE.search(question)
    names = [
        found.start()
        for found in re.finditer(r"[а-яёa-z0-9@]+", question.casefold())
        if found.group(0) in person_words
    ]
    if pronoun is None or not names:
        return False
    return pronoun.start() < names[0] or bool(_TO_ONE_PERSON_RE.search(question))


def is_with(question: str, person_words: set[str]) -> bool:
    """True for "А с Верой?", which adds a second person instead of replacing the first."""
    found = re.search(r"\b(?:с|со)\s+([а-яёa-z0-9@]+)", question.casefold())
    return found is not None and found.group(1) in person_words


def resolve_references(
    question: str, *, people: tuple[str, ...], topic: str | None, period: str | None
) -> References:
    """Replace words that point back with the previous question's people, topic and period."""
    text = question
    used_people: tuple[str, ...] = ()
    unclear: str | None = None
    # "Что писали про бюджет и кто его урезал?": here the pronoun means the topic.
    about = _ABOUT_START_RE.search(question)
    limit = about.start() if about else len(question)
    one, two = _ONE_PERSON_RE.search(question, 0, limit), _TWO_PEOPLE_RE.search(question, 0, limit)
    if two and len(people) == 2:
        used_people = people
        text = f"{text[: two.start()]}{people[0]} и {people[1]}{text[two.end() :]}"
    elif one and len(people) == 1:
        used_people = people
        text = f"{text[: one.start()]}{people[0]}{text[one.end() :]}"
    elif one or two:
        found = one or two
        assert found is not None
        unclear = found.group(0).casefold()
        if unclear in {"он", "она", "они"}:
            text = f"{text[: found.start()]}{text[found.end() :]}"

    used_topic = topic if topic and _SAME_TOPIC_RE.search(text) else None
    if used_topic:
        text = _SAME_TOPIC_RE.sub(lambda _match: f"про «{used_topic}»", text, count=1)
    used_period = period if period and _SAME_PERIOD_RE.search(text) else None
    if used_period:
        text = _SAME_PERIOD_RE.sub(" ", text, count=1)
    return References(text, used_people, used_topic, used_period, unclear)


def borrowed_note(
    people: tuple[str, ...] = (), topic: str | None = None, period: str | None = None
) -> tuple[str, ...]:
    """One sentence that names everything taken from the previous question."""
    parts: list[str] = []
    if len(people) == 1:
        parts.append(f"участник «{people[0]}»")
    elif people:
        parts.append(f"участники «{people[0]}» и «{people[1]}»")
    if topic:
        parts.append(f"тема «{topic}»")
    if period:
        parts.append(f"период «{period}»")
    return (f"Из прошлого вопроса: {', '.join(parts)}.",) if parts else ()
