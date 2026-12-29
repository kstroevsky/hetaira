"""What a local language model is asked when the rules recognise no measure in a question.

The model only names a measure. People, dates and words come from the rules, which check them
against the archive: small models put words such as «Кто» or «Сколько» where a name belongs.
"""

from __future__ import annotations

from typing import Any

_MEASURES = {
    "top_topics": "which topics or subjects the chat or one person talks about",
    "period_change": "whether people reply to questions more or less often than before",
    "culture_welcomes": "how newcomers are met",
    "unanswered_questions": (
        "which or how many questions got no reply; how often the chat replies to questions"
    ),
    "person_profile": (
        "what one named person is like as a participant: how much they write, how often others "
        "reply to them, their first or last message"
    ),
    "person_compare": (
        "how one named person's style differs from other people or changed over time"
    ),
    "participant_ranking": "which people write most or least; a list or number of participants",
    "pair_ranking": "who talks with whom most; who replies most to a named person",
    "activity_counts": "how many messages there are; how activity changes by month",
    "idea_history": (
        "who mentioned a word first or last, when it began, how many times it was mentioned"
    ),
    "quote_search": "what was said, decided or asked about a certain subject; who wrote about it",
}
# A measure that would lose the person named in the question is not offered. Neither is a general
# overview: the rules know those requests, and a model picks it when nothing seems to fit.
_FOR_A_PERSON = (
    "person_profile",
    "person_compare",
    "top_topics",
    "pair_ranking",
    "activity_counts",
    "quote_search",
)
_FOR_THE_CHAT = tuple(
    measure for measure in _MEASURES if measure not in {"person_profile", "person_compare"}
)


def measures_to_offer(*, person_named: bool) -> tuple[str, ...]:
    return _FOR_A_PERSON if person_named else _FOR_THE_CHAT


def measure_prompt(question: str, measures: tuple[str, ...]) -> str:
    # The question comes last, so that a server can reuse the part that never changes.
    choices = "\n".join(f"- {measure}: {_MEASURES[measure]}" for measure in measures)
    return (
        "Which kind of question about a group chat is this? Choose the closest kind.\n"
        f"{choices}\nQuestion in Russian: {question}"
    )


def measure_schema(measures: tuple[str, ...]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {"intent": {"type": "string", "enum": list(measures)}},
        "required": ["intent"],
        "additionalProperties": False,
    }
