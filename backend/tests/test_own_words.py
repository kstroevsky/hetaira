"""Which part of a message the sender wrote. Invented messages only."""

from __future__ import annotations

from chat_rules import own_text


def test_plain_message_stays_as_it_is() -> None:
    assert own_text("  Завтра  встречаемся у входа \n") == "Завтра  встречаемся у входа"


def test_forwarded_message_has_no_own_words() -> None:
    assert own_text("Длинный чужой текст", forwarded=True) == ""


def test_quoted_lines_links_and_code_are_not_own_words() -> None:
    text = "> чужая строка?\nСогласен, вот https://example.test/?q=1 смотри `rm -r x`"
    assert own_text(text) == "Согласен, вот смотри"
    assert own_text("Вот:\n```\nprint('?')\n```\nпомогает") == "Вот:\nпомогает"


def test_a_message_that_is_only_a_link_is_empty() -> None:
    assert own_text("https://example.test/page") == ""


def test_marked_parts_are_cut_by_position() -> None:
    text = "Чужие слова\nмой ответ example.test"
    spans = [
        {"kind": "blockquote", "start": 0, "end": 11},
        {"kind": "link", "start": 22, "end": 34},
        {"kind": "bold", "start": 12, "end": 15},
    ]
    assert own_text(text, spans=spans) == "мой ответ"


def test_text_behind_a_named_link_is_kept() -> None:
    assert own_text("вот отчёт", spans=[{"kind": "text_link", "start": 4, "end": 9}]) == "вот отчёт"


def test_unusable_marks_are_ignored() -> None:
    spans = [
        {"kind": "code", "start": 5, "end": 2},
        {"kind": "code", "start": "0", "end": 3},
        {"kind": "code", "start": 0, "end": 900},
        {"start": 0, "end": 3},
        "code",
    ]
    assert own_text("мой текст", spans=spans) == "мой текст"
