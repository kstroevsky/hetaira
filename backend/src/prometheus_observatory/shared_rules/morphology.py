"""Process-wide pymorphy3 analyzer and compact ``(lemma, pos)`` cache.

Tone / F5 consumers need only lemma and POS. Full ``Parse`` lists stay with
``linguistic_analysis``. Cache keys are NFC + ``casefold``; literal Russian
``е`` and ``ё`` remain distinct.
"""

from __future__ import annotations

import threading
import unicodedata
from functools import lru_cache

import pymorphy3

LEMMA_POS_CACHE_MAX = 200_000

_LOCK = threading.Lock()
_ANALYZER: pymorphy3.MorphAnalyzer | None = None


def nfc_casefold(word: str) -> str:
    return unicodedata.normalize("NFC", word or "").casefold()


def get_morph_analyzer() -> pymorphy3.MorphAnalyzer:
    """Return the process-wide MorphAnalyzer singleton."""
    global _ANALYZER
    analyzer = _ANALYZER
    if analyzer is not None:
        return analyzer
    with _LOCK:
        if _ANALYZER is None:
            _ANALYZER = pymorphy3.MorphAnalyzer()
        return _ANALYZER


@lru_cache(maxsize=LEMMA_POS_CACHE_MAX)
def lemma_pos(word_nfc_lower: str) -> tuple[str, str]:
    """Return immutable ``(lemma, pos)`` for an NFC-casefolded wordform."""
    key = nfc_casefold(word_nfc_lower)
    parsed = get_morph_analyzer().parse(key)
    if not parsed:
        return key, "UNKN"
    best = parsed[0]
    return str(best.normal_form), str(best.tag.POS or "UNKN")


def lemma_pos_cache_info():
    return lemma_pos.cache_info()


def clear_lemma_pos_cache() -> None:
    lemma_pos.cache_clear()
