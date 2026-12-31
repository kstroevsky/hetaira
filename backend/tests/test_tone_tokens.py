from __future__ import annotations

import unicodedata

from prometheus_observatory.tone.tokens import nfc, split_tokens, utf16_offset


def test_nfc_keeps_yo_distinct_from_ye() -> None:
    decomposed = "е\u0308лка"
    assert nfc(decomposed) == "ёлка"
    words = [token.text for token in split_tokens("елка ёлка") if token.kind == "word"]
    assert words == ["елка", "ёлка"]


def test_particles_and_interjections_are_kept() -> None:
    kinds = {(token.kind, token.text.casefold()) for token in split_tokens("ну же ой")}
    assert ("word", "ну") in kinds
    assert ("word", "же") in kinds
    assert ("word", "ой") in kinds


def test_matched_notes_and_numbered_parens_are_not_unmatched_brackets() -> None:
    tokens = split_tokens("смотри (см. ниже) и пункт 1) дальше")
    brackets = [token.text for token in tokens if token.kind == "bracket"]
    assert "(см. ниже)" not in brackets
    assert "1)" not in brackets


def test_unmatched_bracket_runs_are_kept() -> None:
    tokens = split_tokens("ладно))")
    assert any(token.kind == "bracket" and token.text == "))" for token in tokens)


def test_laughter_ellipsis_elongation_and_diminutive() -> None:
    tokens = split_tokens("ахах нууу домик...")
    kinds = {token.kind for token in tokens}
    assert "laugh" in kinds
    assert "ellipsis" in kinds
    assert "elong" in kinds
    assert "dimin" in kinds


def test_emoji_cluster_strips_skin_and_vs_for_key_but_keeps_span() -> None:
    text = "ура ❤\ufe0f ☺ ✨ 👍🏽"
    tokens = [token for token in split_tokens(text) if token.kind == "emoji"]
    keys = {token.key for token in tokens}
    assert "❤" in keys
    assert "☺" in keys
    assert "✨" in keys
    thumbs = next(token for token in tokens if "👍" in token.text)
    assert thumbs.key == "👍"
    assert thumbs.text == "👍🏽"
    assert text[thumbs.start : thumbs.end] == "👍🏽"


def test_codeswitch_and_custom_emoji_and_utf16() -> None:
    tokens = split_tokens("это custom:abc123 и hello")
    assert any(token.kind == "custom_emoji" for token in tokens)
    assert any(token.kind == "codeswitch" and token.text == "hello" for token in tokens)
    text = "ёж😀"
    assert utf16_offset(text, 0) == 0
    assert utf16_offset(text, 2) == 2
    assert utf16_offset(text, 3) == 4
    assert unicodedata.normalize("NFC", text) == text
