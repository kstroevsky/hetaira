"""PIPE-02 cue rules ``tone-cues-ru@0.2.0``. Cues are forms, never labels."""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..shared_rules.morphology import get_morph_analyzer
from .tokens import Token, nfc, split_tokens, word_tokens

CUE_VERSION = "tone-cues-ru@0.2.0"
CODEBOOK_VERSION = "0.2.0"

CUE_BITS: dict[str, int] = {
    "laugh": 0,
    "smile": 1,
    "echo": 2,
    "play_words": 3,
    "deadpan": 4,
    "thanks": 5,
    "sorry": 6,
    "support": 7,
    "care": 8,
    "welcome": 9,
    "sharp_you": 10,
    "sharp_deny": 11,
    "argue": 12,
    "weak_no": 13,
    "soften": 14,
    "repair_ask": 15,
    "shout": 16,
    "swear": 17,
    "feeling": 18,
    "ellipsis": 19,
    "elong": 20,
    "dimin": 21,
    "codeswitch": 22,
    "hedge": 23,
    "quote_voice": 24,
}

ACT_CUES = frozenset({"thanks", "sorry", "support", "care", "welcome"})
SHARP_CUES = frozenset({"sharp_you", "sharp_deny", "argue"})
PLAY_CUES = frozenset({"laugh", "echo", "play_words", "deadpan"})

_PLAY_WORDS = frozenset({"шучу", "шутка", "прикол", "кек", "лол", "рофл", "стеб", "стёб"})
_THANKS = frozenset({"спасибо", "благодарю", "благодарим", "мерси"})
_SORRY = frozenset({"извини", "извините", "прости", "простите", "извиняюсь", "прошу прощения"})
_SUPPORT = frozenset({"держись", "держитесь", "поддерживаю", "молодец", "молодцы"})
_CARE = frozenset({"береги", "берегите", "как ты", "как вы", "выздоравливай"})
_WELCOME = frozenset({"привет", "здравствуй", "здравствуйте", "добро пожаловать", "салют"})
_SOFTEN = frozenset({"ладно", "проехали", "давай не будем"})
_HEDGE = frozenset({"кажется", "наверное", "возможно", "вроде", "пожалуй", "может"})
_SWEAR = frozenset({"бля", "блять", "сука", "хуй", "пизда", "ебать", "мудак", "гандон"})
_NEG = frozenset({"не", "нет", "ни", "совсем"})
_ACT_NEG = frozenset({"не", "нет", "ни"})
_CLAUSE_BREAK = frozenset({",", ";", ":", ".", "!", "?", "—", "–", "\n", "(", ")"})
_YOU = frozenset({"ты", "вы", "тебя", "вас", "тебе", "вам", "тобой", "вами"})
_NEGATIVE = frozenset(
    {"дурак", "идиот", "тупой", "бред", "чушь", "врёшь", "врешь", "плохой", "ужас"}
)
_FEELING_LEMMAS = {
    "злить": "злость",
    "злиться": "злость",
    "злость": "злость",
    "бесить": "злость",
    "пугать": "страх",
    "радовать": "радость",
    "расстраивать": "грусть",
    "расстроить": "грусть",
    "тревожить": "тревога",
    "напрягать": "тревога",
    "раздражать": "злость",
    "бояться": "страх",
    "страх": "страх",
    "страшно": "страх",
    "грустить": "грусть",
    "грусть": "грусть",
    "грустно": "грусть",
    "радоваться": "радость",
    "радость": "радость",
    "радостно": "радость",
    "обижаться": "обида",
    "обида": "обида",
    "обидно": "обида",
    "стыдно": "стыд",
    "стыд": "стыд",
    "тревожно": "тревога",
    "тревога": "тревога",
    "больно": "боль",
    "боль": "боль",
    "весело": "веселье",
    "скучно": "скука",
    "тяжело": "тяжесть",
    "устать": "усталость",
    "усталость": "усталость",
    "хорошо": "хорошо",
    "плохо": "плохо",
}
_SELF = frozenset(
    {"я", "мне", "меня", "мной", "мною", "себе", "мой", "моя", "моё", "мои"}
)
_OTHER_SUBJECT = frozenset(
    {
        "он",
        "она",
        "они",
        "оно",
        "ты",
        "вы",
        "его",
        "её",
        "ее",
        "их",
        "ему",
        "ей",
        "им",
        "тебе",
        "тебя",
        "вас",
        "вам",
    }
)
_IMPERSONAL_SELF = frozenset(
    {
        "бесит",
        "злит",
        "пугает",
        "радует",
        "расстраивает",
        "тревожит",
        "напрягает",
        "раздражает",
    }
)
_INTENSIFIER_FEAR = re.compile(r"\bстрашно\s+(интересно|смешно|хорошо|круто|здорово)\b", re.I)
_DONT_FEAR = re.compile(r"\bне\s+бойся\b|\bне\s+бойтесь\b", re.I)
_SHARP_DENY = re.compile(
    r"\b(бред|чушь|с чего ты взял|с чего вы взяли|при ч[её]м тут|не ври|не врите)\b",
    re.I,
)
_ARGUE = re.compile(r"\bне соглас\w*\b", re.I)
_REPAIR = re.compile(r"^(в смысле\??|не понял\w*|не поняла|что\??)$", re.I)
_WEAK_NO_START = re.compile(r"^(нет,|но\b)", re.I)
_WEAK_WORDS = frozenset({"ерунда", "неправда"})
_CONTENT_SKIP = frozenset(
    {"и", "в", "на", "не", "что", "это", "а", "но", "же", "ли", "бы", "то", "как"}
)


@dataclass(frozen=True, slots=True)
class FeelingHit:
    feeling: str | None
    whose: str | None
    negated: bool | None


@dataclass(frozen=True, slots=True)
class CueResult:
    cues: int
    names: frozenset[str]
    cue_class: str
    deadpan_candidate: bool
    feeling: FeelingHit
    ellipsis: bool
    elong: bool
    dimin: bool
    codeswitch: bool
    tokens: tuple[Token, ...]
    warmth_label: None = None


def cue_mask(*names: str) -> int:
    mask = 0
    for name in names:
        mask |= 1 << CUE_BITS[name]
    return mask


def has_cue(mask: int, name: str) -> bool:
    return bool(mask & (1 << CUE_BITS[name]))


def left_act_negated(source: str, words: list[Token], index: int) -> bool:
    """True when a 1–2 token left negation still scopes over this cue hit.

    Punctuation is absent from ``words``, so the raw slice between the negation
    and the hit decides whether a clause break cancelled the negation. ``не
    только`` is additive, not a denial of the following act.
    """
    hit = words[index]
    for neg_index in range(max(0, index - 2), index):
        token = words[neg_index]
        if token.text.casefold() not in _ACT_NEG:
            continue
        nxt = words[neg_index + 1].text.casefold() if neg_index + 1 < len(words) else ""
        if nxt == "только":
            continue
        between = source[token.end : hit.start]
        if any(char in _CLAUSE_BREAK for char in between):
            continue
        return True
    return False


def play_cue_bits(mask: int) -> dict[str, bool]:
    """Single play-veto bits. ``smile`` is not a veto; ``cue_class`` is unused."""
    return {
        "laugh": has_cue(mask, "laugh"),
        "echo": has_cue(mask, "echo"),
        "play_words": has_cue(mask, "play_words"),
        "deadpan": has_cue(mask, "deadpan"),
    }


def _lemmas(tokens: list[Token]) -> list[str]:
    return [(token.lemma or token.text).casefold() for token in word_tokens(tokens)]


def _content_lemmas(tokens: list[Token]) -> list[str]:
    return [lemma for lemma in _lemmas(tokens) if lemma not in _CONTENT_SKIP and len(lemma) > 1]


def _morph():
    return get_morph_analyzer()


def _verb_person(surface: str) -> str | None:
    parsed = _morph().parse(surface)
    if not parsed:
        return None
    person = parsed[0].tag.person
    return str(person) if person else None


def detect_feeling(text: str, tokens: list[Token] | None = None) -> FeelingHit:
    """DEF-07 named feeling with morphology and negation. Never a person score."""
    source = nfc(text)
    folded = source.casefold()
    if _DONT_FEAR.search(folded) or _INTENSIFIER_FEAR.search(folded):
        return FeelingHit(None, None, None)
    tokens = tokens if tokens is not None else split_tokens(source)
    words = word_tokens(tokens)
    lemmas = [(token.lemma or token.text).casefold() for token in words]
    surfaces = [token.text.casefold() for token in words]
    self_named = any(item in _SELF for item in surfaces)
    other_subject = any(item in _OTHER_SUBJECT for item in surfaces)
    first_person_verb = any(_verb_person(item) == "1per" for item in surfaces)
    negated = False
    found: str | None = None
    for index, lemma in enumerate(lemmas):
        feeling = _FEELING_LEMMAS.get(lemma) or _FEELING_LEMMAS.get(surfaces[index])
        if feeling is None:
            continue
        window = surfaces[max(0, index - 3) : index]
        negated = any(item in _NEG for item in window) or (
            index > 0 and surfaces[index - 1] in _NEG
        )
        found = feeling
        break
    if found is None:
        if "не хорошо" in folded or "совсем не хорошо" in folded:
            if other_subject and not self_named:
                return FeelingHit("хорошо", "other", True)
            return FeelingHit("хорошо", "self", True)
        return FeelingHit(None, None, None)
    if not self_named and found == "страх" and "бойся" in folded:
        return FeelingHit(None, None, None)
    if other_subject and not self_named:
        return FeelingHit(found, "other", negated)
    impersonal_self = any(item in _IMPERSONAL_SELF for item in surfaces)
    if self_named or first_person_verb or (impersonal_self and not other_subject):
        return FeelingHit(found, "self", negated)
    if found in {"хорошо", "плохо"} and not other_subject:
        return FeelingHit(found, "self", negated)
    return FeelingHit(found, "other", negated)


def detect_echo(
    text: str,
    prior_text: str | None,
    *,
    lemma_df: dict[str, int] | None = None,
    message_count: int = 1,
) -> tuple[bool, bool]:
    """FORM-07 echo. Returns ``(echo, echo_question)``."""
    if not prior_text:
        return False, False
    answer = nfc(text).strip()
    original = nfc(prior_text).strip()
    if not answer or not original:
        return False, False
    answer_tokens = split_tokens(answer)
    original_tokens = split_tokens(original)
    answer_content = _content_lemmas(answer_tokens)
    original_content = _content_lemmas(original_tokens)
    if not answer_content or not original_content:
        return False, False
    if len(answer) > len(original):
        return False, False
    shared = [lemma for lemma in answer_content if lemma in set(original_content)]
    rare = False
    if lemma_df and message_count > 0:
        rare = any(lemma_df.get(lemma, 0) / message_count <= 0.001 for lemma in shared)
    row = False
    for index in range(len(answer_content) - 1):
        pair = answer_content[index : index + 2]
        for other in range(len(original_content) - 1):
            if original_content[other : other + 2] == pair:
                row = True
                break
    if not shared:
        return False, False
    if not rare and not row and len(shared) < 1:
        return False, False
    if len(shared) / len(answer_content) < 0.5 and not row:
        return False, False
    if not rare and not row:
        # Require either a rare shared lemma or a two-lemma row.
        return False, False
    question = answer.endswith("?")
    return (not question), question


def _second_sharp_cue(text: str, names: set[str], tokens: list[Token]) -> bool:
    surfaces = {token.text.casefold() for token in word_tokens(tokens)}
    if surfaces & _YOU:
        return True
    if "!!" in text or "??" in text:
        return True
    return bool(names & SHARP_CUES)


def detect_cues(
    text: str,
    *,
    prior_text: str | None = None,
    is_reply: bool = False,
    lemma_df: dict[str, int] | None = None,
    message_count: int = 1,
) -> CueResult:
    source = nfc(text)
    tokens = split_tokens(source)
    names: set[str] = set()
    words = word_tokens(tokens)
    surfaces = [token.text.casefold() for token in words]
    lemmas = [(token.lemma or token.text).casefold() for token in words]
    joined = " ".join(surfaces)

    if any(token.kind == "laugh" for token in tokens) or any(
        is_laugh for is_laugh in (token.kind == "laugh" for token in tokens)
    ):
        names.add("laugh")
    if any(token.kind == "bracket" and set(token.text) <= {")"} for token in tokens):
        names.add("smile")
    if any(token.kind == "ellipsis" for token in tokens):
        names.add("ellipsis")
    if any(token.kind == "elong" for token in tokens):
        names.add("elong")
    if any(token.kind == "dimin" for token in tokens):
        names.add("dimin")
    if any(token.kind == "codeswitch" for token in tokens):
        names.add("codeswitch")
    if any(token.kind == "quote" for token in tokens):
        names.add("quote_voice")
    if any(token.kind in {"bangs", "capitals"} for token in tokens) or "!!!" in source:
        names.add("shout")

    pairs = list(zip(surfaces, lemmas, strict=True))

    def hit(cue_words: frozenset[str] | set[str]) -> bool:
        return any(item in cue_words or lemma in cue_words for item, lemma in pairs)

    def hit_unnegated(cue_words: frozenset[str] | set[str]) -> bool:
        return any(
            (item in cue_words or lemma in cue_words) and not left_act_negated(source, words, index)
            for index, (item, lemma) in enumerate(pairs)
        )

    if hit(_PLAY_WORDS):
        names.add("play_words")
    if hit_unnegated(_THANKS):
        names.add("thanks")
    sorry_hit = hit_unnegated(_SORRY) or any(
        lemma in {"извинить", "простить"} and not left_act_negated(source, words, index)
        for index, (_item, lemma) in enumerate(pairs)
    )
    if sorry_hit:
        names.add("sorry")
    if hit_unnegated(_SUPPORT):
        names.add("support")
    if "как ты" in joined or "как вы" in joined or any(item in _CARE for item in surfaces):
        names.add("care")
    if hit(_WELCOME):
        names.add("welcome")
    if hit(_SWEAR):
        names.add("swear")
    if hit(_HEDGE):
        names.add("hedge")
    if (
        any(item in _SOFTEN for item in surfaces)
        or "давай не будем" in joined
        or "ты прав" in joined
    ):
        names.add("soften")
    if _REPAIR.fullmatch(source.strip()):
        names.add("repair_ask")
    if _SHARP_DENY.search(source):
        names.add("sharp_deny")
    if _ARGUE.search(source):
        names.add("argue")

    for index, surface in enumerate(surfaces):
        if surface not in _YOU:
            continue
        window = surfaces[max(0, index - 3) : index + 4]
        lemmas_window = lemmas[max(0, index - 3) : index + 4]
        if any(item in _NEGATIVE or item in _SWEAR for item in window + lemmas_window):
            names.add("sharp_you")
            break

    weak = bool(_WEAK_NO_START.search(source.strip())) or any(
        item in _WEAK_WORDS for item in surfaces
    )
    if weak:
        names.add("weak_no")

    echo, echo_question = detect_echo(
        source, prior_text, lemma_df=lemma_df, message_count=message_count
    )
    if echo:
        names.add("echo")
    if echo_question:
        names.discard("echo")

    feeling = detect_feeling(source, tokens)
    if feeling.feeling and feeling.whose == "self":
        names.add("feeling")

    deadpan = False
    if "laugh" not in names and prior_text:
        prior_cues = detect_cues(prior_text, lemma_df=lemma_df, message_count=message_count)
        incongruent = ("laugh" in prior_cues.names or "play_words" in prior_cues.names) and (
            "sharp_deny" in names or "argue" in names or source.strip().endswith(".")
        )
        if "echo" in names or incongruent:
            deadpan = True
            names.add("deadpan")

    sharp_active = bool(names & SHARP_CUES)
    if "weak_no" in names and _second_sharp_cue(source, names, tokens):
        sharp_active = True
    elif "weak_no" in names:
        # Alone, weak_no stays everyday planning and does not enter the sharp cell.
        pass

    if names & ACT_CUES:
        cue_class = "act"
    elif sharp_active:
        cue_class = "sharp"
    elif names & PLAY_CUES:
        cue_class = "play"
    else:
        cue_class = "none"

    mask = cue_mask(*sorted(names, key=lambda name: CUE_BITS[name])) if names else 0
    return CueResult(
        cues=mask,
        names=frozenset(names),
        cue_class=cue_class,
        deadpan_candidate=deadpan,
        feeling=feeling,
        ellipsis="ellipsis" in names,
        elong="elong" in names,
        dimin="dimin" in names,
        codeswitch="codeswitch" in names,
        tokens=tuple(tokens),
        warmth_label=None,
    )
