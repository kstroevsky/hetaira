"""Chat-tone text engine. Does not import ``tone.reactions`` so this package stands alone."""

from .census import carry_readings, form03_prevalence, lottery_sample
from .cues import CUE_VERSION, detect_cues, play_cue_bits
from .facts import build_tone_facts, play_cues
from .phrases import catchphrases, lexical_lifecycle, rituals, stories
from .signs import person_acts, person_expression, put_gloss, sign_card
from .tokens import split_tokens, utf16_offset

__all__ = [
    "CUE_VERSION",
    "build_tone_facts",
    "carry_readings",
    "catchphrases",
    "detect_cues",
    "form03_prevalence",
    "lexical_lifecycle",
    "lottery_sample",
    "person_acts",
    "person_expression",
    "play_cue_bits",
    "play_cues",
    "put_gloss",
    "rituals",
    "sign_card",
    "split_tokens",
    "stories",
    "utf16_offset",
]
