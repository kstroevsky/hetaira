from __future__ import annotations

import unicodedata

from prometheus_observatory.shared_rules.morphology import (
    clear_lemma_pos_cache,
    get_morph_analyzer,
    lemma_pos,
    lemma_pos_cache_info,
    nfc_casefold,
)
from prometheus_observatory.tone.cues import detect_cues
from prometheus_observatory.tone.stance import _weak_polarity
from prometheus_observatory.tone.tokens import _lemma_pos, _morph, nfc, split_tokens, utf16_offset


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


def test_russian_negation_suppresses_positive_act_cues() -> None:
    assert "thanks" in detect_cues("Спасибо за помощь.").names
    assert "thanks" not in detect_cues("Не спасибо.").names
    assert "thanks" not in detect_cues("Нет спасибо.").names
    assert "support" in detect_cues("Я поддерживаю это решение.").names
    assert "support" not in detect_cues("Не поддерживаю это решение.").names
    assert "sorry" in detect_cues("Извини за опоздание.").names
    assert "sorry" not in detect_cues("Не извини.").names
    assert _weak_polarity("Не поддерживаю этот срок.") != "weak_pos"
    assert _weak_polarity("Я согласен с этим.") == "weak_pos"
    assert _weak_polarity("Не согласен с этим.") != "weak_pos"


def test_russian_act_negation_respects_clause_breaks_and_ne_tolko() -> None:
    assert "thanks" in detect_cues("не только, спасибо").names
    assert _weak_polarity("Не только согласен.") == "weak_pos"
    mixed = detect_cues("Не поддерживаю, спасибо что сказал.").names
    assert "support" not in mixed
    assert "thanks" in mixed
    assert "thanks" not in detect_cues("Не спасибо.").names
    assert "support" not in detect_cues("Не поддерживаю.").names
    assert "sorry" not in detect_cues("Не извини.").names
    assert "support" not in detect_cues("Совсем не поддерживаю.").names
    assert _weak_polarity("Не поддерживаю.") != "weak_pos"


def test_shared_lemma_pos_cache_hits_and_keeps_ye_yo_distinct() -> None:
    clear_lemma_pos_cache()
    first = lemma_pos("ёлка")
    hits_before = lemma_pos_cache_info().hits
    second = lemma_pos("ёлка")
    assert first == second
    assert lemma_pos_cache_info().hits == hits_before + 1
    assert _morph() is get_morph_analyzer()
    assert nfc_casefold("елка") != nfc_casefold("ёлка")
    lemma_pos("елка")
    lemma_pos("ёлка")
    assert lemma_pos_cache_info().currsize >= 2
    ye_tokens = [token for token in split_tokens("елка") if token.kind == "word"]
    yo_tokens = [token for token in split_tokens("ёлка") if token.kind == "word"]
    assert ye_tokens[0].text == "елка"
    assert yo_tokens[0].text == "ёлка"
    assert _lemma_pos("Елка") == lemma_pos("елка")
    assert _lemma_pos("Ёлка") == lemma_pos("ёлка")
