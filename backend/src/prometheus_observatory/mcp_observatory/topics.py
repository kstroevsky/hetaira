"""Topic summaries: the words that people in the archive pick up from each other.

A frequent word is not yet a topic, since everyday words are frequent everywhere. Here a word is
a topic when another person repeats it in the same conversation, within the next few messages or
in a reply, clearly more often than its overall frequency would give by chance. For one person or
one period, a word also counts when it is used there clearly more often than in the rest.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache

from sqlalchemy.orm import Session

from ..local_semantic import RUSSIAN_STOPWORDS, TOKEN_RE, _lemmatize_token_with_pos
from .grounding import _get_morph
from .routed_retrieval import _base_scoped_select, _row_from_tuple

_NEXT_MESSAGES = 10
_CONVERSATION_GAP_SECONDS = 4 * 3600
_MAX_RELATED = 3
# A weight of ln(1.35): picked up, or used in the scope, at least a third above chance.
_MIN_WEIGHT = 0.3
_LINK_RE = re.compile(r"https?://\S+|www\.\S+|@\w+", re.I)
# Everyday nouns that people do repeat after each other without making them a topic.
_EVERYDAY_NOUNS = frozenset(
    [
        "год",
        "месяц",
        "неделя",
        "день",
        "час",
        "минута",
        "секунда",
        "время",
        "утро",
        "вечер",
        "ночь",
        "сегодня",
        "завтра",
        "вчера",
        "момент",
        "период",
        "человек",
        "люди",
        "мужик",
        "парень",
        "друг",
        "тип",
        "раз",
        "случай",
        "пример",
        "вариант",
        "способ",
        "образ",
        "вид",
        "тема",
        "вопрос",
        "ответ",
        "слово",
        "сообщение",
        "ссылка",
        "чат",
        "группа",
        "канал",
        "пост",
        "мнение",
        "смысл",
        "мысль",
        "идея",
        "факт",
        "причина",
        "результат",
        "итог",
        "начало",
        "конец",
        "середина",
        "часть",
        "половина",
        "сторона",
        "место",
        "точка",
        "уровень",
        "степень",
        "количество",
        "число",
        "штука",
        "вещь",
        "дело",
        "ситуация",
        "проблема",
        "жизнь",
        "мир",
        "голова",
        "рука",
        "глаз",
        "лицо",
        "ребята",
        "привет",
        "пока",
        "спасибо",
        "пожалуйста",
        "хрен",
        "фиг",
        "блин",
        "черт",
        "чёрт",
        "бог",
        "господь",
        "ладно",
        "правда",
        "отношение",
        "понимание",
        "помощь",
        "путь",
        "процесс",
        "порядок",
        "принцип",
        "сила",
        "счёт",
        "счет",
        "ряд",
        "пара",
        "куча",
    ]
)


@dataclass(frozen=True, slots=True)
class TopicMessage:
    message_id: str
    revision_id: str
    conversation_id: str
    sender_id: str | None
    sent_at: datetime
    words: frozenset[str]
    reply_to: str | None


@dataclass(frozen=True, slots=True)
class Topic:
    word: str
    related: tuple[str, ...]
    messages: int
    people: int
    message_ids: tuple[str, ...]


def topic_words(text: str, *, skip: Collection[str] = frozenset()) -> set[str]:
    """Nouns and non-Russian words of a message in their dictionary form."""
    tokens = {match.casefold() for match in TOKEN_RE.findall(_LINK_RE.sub(" ", text))}
    words = {_topic_word(token) for token in tokens if token not in skip}
    return {word for word in words if word is not None and word not in skip}


@lru_cache(maxsize=300_000)
def _topic_word(token: str) -> str | None:
    """Dictionary form of a word that can name a topic, or ``None``."""
    if len(re.findall(r"[^\W\d_]", token)) < 3:
        return None
    if not re.search(r"[а-яё]", token):
        return None if token in RUSSIAN_STOPWORDS else token
    parsed = _get_morph().parse(token)[0]
    lemma = parsed.normal_form
    if parsed.tag.POS != "NOUN" or "Name" in parsed.tag or "Patr" in parsed.tag:
        return None
    if len(lemma) < 3 or lemma in RUSSIAN_STOPWORDS or lemma in _EVERYDAY_NOUNS:
        return None
    return lemma


class TopicIndex:
    """Words of every message in a snapshot, and how often other people pick each word up."""

    def __init__(self, messages: Iterable[TopicMessage]) -> None:
        self.messages: dict[str, TopicMessage] = {
            m.message_id: m for m in sorted(messages, key=lambda m: (m.sent_at, m.message_id))
        }
        self.mentions: Counter[str] = Counter()
        for message in self.messages.values():
            self.mentions.update(message.words)
        self._pick_up = self._measure_pick_up()

    def _measure_pick_up(self) -> dict[str, float]:
        replies: dict[str, list[TopicMessage]] = defaultdict(list)
        chats: dict[str, list[TopicMessage]] = defaultdict(list)
        for message in self.messages.values():
            chats[message.conversation_id].append(message)
            if message.reply_to in self.messages:
                replies[str(message.reply_to)].append(message)

        observed: Counter[str] = Counter()
        expected: defaultdict[str, float] = defaultdict(float)
        total = max(len(self.messages), 1)
        for chat in chats.values():
            for position, message in enumerate(chat):
                if not message.words:
                    continue
                others = self._answering(message, chat, position, replies[message.message_id])
                if not others:
                    continue
                heard = frozenset[str]().union(*(other.words for other in others))
                for word in message.words:
                    observed[word] += word in heard
                    rate = self.mentions[word] / total
                    expected[word] += 1 - (1 - rate) ** len(others)
        return {
            word: math.log((observed[word] + 0.5) / (expected[word] + 0.5)) for word in expected
        }

    @staticmethod
    def _answering(
        message: TopicMessage,
        chat: Sequence[TopicMessage],
        position: int,
        replies: Sequence[TopicMessage],
    ) -> list[TopicMessage]:
        """Messages by other people that follow in the same conversation, and replies."""
        found = {
            reply.message_id: reply for reply in replies if reply.sender_id != message.sender_id
        }
        previous = message
        for following in chat[position + 1 : position + 1 + _NEXT_MESSAGES]:
            gap = (following.sent_at - previous.sent_at).total_seconds()
            if gap > _CONVERSATION_GAP_SECONDS:
                break
            previous = following
            if following.sender_id != message.sender_id:
                found[following.message_id] = following
        return list(found.values())

    def weight(self, word: str, in_scope: int, scope_size: int) -> float:
        """How far a word stands out: picked up by others, or used more here than elsewhere."""
        by_chance = self.mentions[word] * scope_size / max(len(self.messages), 1)
        used_more_here = math.log((in_scope + 0.5) / (by_chance + 0.5))
        return max(self._pick_up.get(word, 0.0), used_more_here)


def summarise_topics(
    index: TopicIndex, message_ids: Iterable[str], *, one_person: bool = False, limit: int = 8
) -> list[Topic]:
    """Topics of the given messages, most mentioned first."""
    scope = [index.messages[mid] for mid in message_ids if mid in index.messages]
    by_word: dict[str, list[TopicMessage]] = defaultdict(list)
    for message in scope:
        for word in message.words:
            by_word[word].append(message)

    scored: list[tuple[float, str]] = []
    for word, found in by_word.items():
        people = {m.sender_id for m in found if m.sender_id is not None}
        if len(found) < 2 or (not one_person and len(people) < 2):
            continue
        weight = index.weight(word, len(found), len(scope))
        if weight < _MIN_WEIGHT:
            continue
        # One person's many messages on one day count once, so they cannot make a chat topic.
        breadth = (
            len(found) if one_person else len({(m.sender_id, m.sent_at.date()) for m in found})
        )
        scored.append((breadth * weight, word))
    scored.sort(key=lambda item: (-item[0], item[1]))

    strong = [word for _score, word in scored]
    topics: list[Topic] = []
    used: set[str] = set()
    for word in strong:
        if len(topics) == limit:
            break
        if word in used:
            continue
        found = by_word[word]
        together = Counter(w for m in found for w in m.words if w != word)
        related = [
            w
            for w in strong
            if w not in used
            and together[w] >= 2
            and w != word
            and together[w] * 2 >= len(by_word[w])
        ]
        related.sort(key=lambda w: (-together[w], w))
        used |= {word, *related}
        topics.append(
            Topic(
                word=word,
                related=tuple(related[:_MAX_RELATED]),
                messages=len(found),
                people=len({m.sender_id for m in found if m.sender_id is not None}),
                message_ids=tuple(m.message_id for m in found),
            )
        )
    return sorted(topics, key=lambda t: (-t.messages, -t.people, t.word))


def load_topic_index(
    session: Session, corpus_id: str, snapshot_id: str, *, names: Iterable[str]
) -> TopicIndex:
    """Read the pinned snapshot once. Only words are kept, never the text of a message."""
    skip = {
        form
        for name in names
        for token in TOKEN_RE.findall(name.casefold())
        for form in (token, _lemmatize_token_with_pos(token)[0])
    }
    rows = [
        _row_from_tuple(raw)
        for raw in session.execute(
            _base_scoped_select(corpus_id, snapshot_id).execution_options(
                stream_results=True, yield_per=2000
            )
        )
    ]
    by_external = {(row.conversation_id, row.external_id): row.message_id for row in rows}
    return TopicIndex(
        TopicMessage(
            message_id=row.message_id,
            revision_id=row.revision_id,
            conversation_id=row.conversation_id,
            sender_id=row.sender_id,
            sent_at=row.sent_at,
            words=frozenset(topic_words(row.text, skip=skip)),
            reply_to=by_external.get((row.conversation_id, row.reply_to_external_id or "")),
        )
        for row in rows
    )
