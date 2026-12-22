"""Model-Free Deterministic Output Guardrail (Keel Layer 6).

Best-effort deterministic lexical guardrail checking LLM-generated drafts strictly against:
1. Bound session aliases (@M*, @P*, @T*, @H*, @D*) + homoglyph/fullwidth/spaced/glued alias
   rejection + immutable snapshot MessageRevision SHA-256 verification.
2. Verbatim quote verification («...», "...", “...”, „...“ >= 6 chars) strictly against
   archive excerpts (NEVER user query strings or titles!), masking verified quotes before
   numeric checks so legitimate quoted numbers pass (R2-8!).
3. Producer-only quantitative numbers, signed deltas, from->to rate ordering, dates, and
   Russian word-form numbers (NEVER whitelisting numbers from chat text, user queries, or
   participant display names like "Вася 97%" — closing R2-2!).
4. Speaker-to-alias attribution consistency using full names + distinctive tokens AND
   rejecting attribution of unresolved senders (sender_id IS NULL) to named participants.
5. Hetaira epistemic boundaries (composite/comparative labels, causal claims, trend sign
   reversals including negated-pair forms, and ignored Manski ambiguity warnings).

Note: Because this guardrail is lexical/rule-based rather than a formal semantic prover,
the verified Fact Card remains the primary source of truth.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from ..models import Conversation, Message, MessageRevision, SnapshotMessageRevision
from .grounding import _get_morph, _ru_normal_forms
from .packer import FactSkeleton, pack_dossier
from .session_state import ObservatorySessionState

_ALIAS_RE = re.compile(r"@([MPTHD]\d+)(?![A-Za-zА-Яа-яЁё0-9])", re.U)
# Catch fullwidth ＠, Cyrillic homoglyphs (@М9), lowercase (@m7), spaced (@ M3, @M 1),
# or glued trailing letters (@M999а)
_SUSPICIOUS_ALIAS_RE = re.compile(
    r"(?:"
    r"\uff20\s*[A-Za-zА-Яа-яЁё]\s*\d+|"
    r"@\s+[A-Za-zА-Яа-яЁё]\s*\d+|"
    r"@[MPTHD]\s+\d+|"
    r"@[mpthdМРТНДмртнд]\s*\d+|"
    r"@[MPTHD]\d+[A-Za-zА-Яа-яЁё]+"
    r")",
    re.U,
)
_NUMBER_RE = re.compile(
    r"(?<![@A-Za-zА-Яа-яЁё_\d])"
    r"([+-]?(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:[ \u00a0]\d{3})*(?:[.,]\d+)?))"
    r"\s*(%|п\.п\.|pp)?",
    re.U,
)
_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?\n])\s+")
_QUOTED_SPAN_RE = re.compile(
    r"«([^»]{6,})»|"
    r"\"([^\"]{6,})\"|"
    r"“([^”]{6,})”|"
    r"„([^“”\"]{6,})[“”\"]|"
    r"‹([^›]{6,})›|"
    r"'(?=[^'\n]*\s)([^'\n]{12,})'"
)
_RATE_TRANSITION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:с|от|from)\s+(\d+(?:[.,]\d+)?)\s*%?\s+(?:до|на|к|to)\s+(\d+(?:[.,]\d+)?)\s*%",
        re.I | re.U,
    ),
    re.compile(
        r"\b(?:было|раньше|до)\s+(\d+(?:[.,]\d+)?)\s*%[^.!?\n]{0,30}"
        r"\b(?:стало|теперь|после)\s+(\d+(?:[.,]\d+)?)\s*%",
        re.I | re.U,
    ),
    re.compile(
        r"(\d+(?:[.,]\d+)?)\s*%\s*(?:->|→|=>)\s*(\d+(?:[.,]\d+)?)\s*%",
        re.I | re.U,
    ),
)

_RUSSIAN_WORD_NUMBER_RE = re.compile(
    r"\b("
    r"(?:двадцат\w*|тридцат\w*|сорок\w*|пятьдесят\w*|шестьдесят\w*|"
    r"семьдесят\w*|восемьдесят\w*|девяност\w*)"
    r"(?:\s+(?:один|одна|одного|два|две|двух|три|трёх|трех|четыре|четырёх|четырех|"
    r"пять|пяти|шесть|шести|семь|семи|восемь|восьми|девять|девяти))?\s+процент\w*|"
    r"(?:один|одна|одного|два|две|двух|три|трёх|трех|четыре|четырёх|четырех|"
    r"пять|пяти|шесть|шести|семь|семи|восемь|восьми|девять|девяти|"
    r"десят\w*|одиннадцат\w*|двенадцат\w*|тринадцат\w*|четырнадцат\w*|"
    r"пятнадцат\w*|шестнадцат\w*|семнадцат\w*|восемнадцат\w*|девятнадцат\w*|"
    r"сто|ста|сотн\w*)\s+процент\w*|"
    r"вдвое|втрое|вчетверо|"
    r"в\s+(?:полтора|полторы|два\s+с\s+половиной|"
    r"два|три|четыре|пять|шесть|семь|восемь|девять|десять)\s+раз\w*|"
    r"кажд\w+\s+(?:втор\w+|трет\w+|четв[её]рт\w+|пят\w+)\s+"
    r"(?:вопрос\w*|сообщени\w*|реплик\w*|участник\w*|ответ\w*)|"
    r"(?:половин\w*|треть|четверть)\s+(?:сообщений|реплик|участников|ответов|вопросов)|"
    r"две\s+трети|три\s+четверти"
    r")\b",
    re.I | re.U,
)

_FORBIDDEN_OVERCLAIM_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "gated_composite_overclaim",
        re.compile(
            r"\b("
            r"(?:сам\w+|наиболее|главн\w+|более|менее)\s+(?:[а-яёa-z]+\s+и\s+)?"
            r"(?:влиятельн\w*|влиятелен|токсичн\w*|токсичен|токсик\w*|"
            r"авторитет\w*|авторитетен|убедительн\w*|убедителен|"
            r"убеждающ\w*|манипулятивн\w*|агрессивен)|"
            r"(?:сам\w+|наиболее|главн\w+|менее)\s+(?:[а-яёa-z]+\s+и\s+)?агрессивн\w*|"
            r"(?:более|менее)\s+агрессивн\w*[ \t]*[,:—–]?[ \t]*(?:чем|нежели)[ \t]+"
            r"(?!(?:прежн\w*|прежде|раньше)[ \t]*(?=[.!?…\r\n]|$))(?:@P\d+|[а-яёa-z]{2,})|"
            r"(?:влиятельнее|токсичнее|убедительнее|авторитетнее|агрессивнее)"
            r"(?:[ \t]*[,:—–]?[ \t]*(?:чем|нежели)[ \t]+"
            r"(?!(?:прежн\w*|прежде|раньше)[ \t]*(?=[.!?…\r\n]|$))(?:@P\d+|[а-яёa-z]{2,})|"
            r"\s+(?:всех|остальных|других|@P\d+|"
            r"(?!(?:прежн\w*|прежде|раньше)[ \t]*(?=[.!?…\r\n]|$))[а-яёa-z]{3,}))|"
            r"всех\s+(?:влиятельнее|токсичнее|убедительнее|авторитетнее|агрессивнее)|"
            r"(?:влиятельнее|токсичнее|авторитетнее)"
            r"(?=[.,!?;:…\r\n]|$|\s+прежн\w*|\s+прежде|\s+раньше)|"
            r"по\s+(?:убывани\w*|возрастани\w*)\s+"
            r"(?:влиян\w*|токсичност\w*|токсик\w*|власт\w*|убедительност\w*|агрессивност\w*)|"
            r"лидер\w*\s+мнений|"
            r"(?:рейтинг|индекс|оценка)\s+(?:влиян\w*|токсичност\w*|токсик\w*|власт\w*|убежден\w*)|"
            r"most\s+(?:influential|toxic)|(?:influence|toxicity|persuasion)\s+score"
            r")\b",
            re.I | re.U,
        ),
    ),
    (
        "causal_overclaim",
        re.compile(
            r"\b("
            r"это\s+доказывает,?\s+что\s+причина|причинно\s+вызвал\w*|"
            r"однозначно\s+стало\s+причиной|"
            r"вызвал\w*\s+(?:спад|рост|снижен\w*|конфликт|уход|падени\w*)|"
            r"(?:вызван\w*|обусловлен\w*)\s+(?:уходом|действи\w*|поведени\w*)|"
            r"из-за\s+(?:ухода\s+)?[а-яёa-z]+\s+.{0,45}\b"
            r"(?:упал\w*|снизил\w*|вырос\w*|возрос\w*|стали\s+(?:меньше|реже|больше|чаще))|"
            r"(?:упал\w*|снизил\w*|вырос\w*|возрос\w*|спад\w*|падени\w*)\s+.{0,40}\b"
            r"из-за\s+[а-яёa-z]+|"
            r"стал[аои]?\s+причиной\s+(?:спада|роста|конфликта|ухода|снижения|падения)|"
            r"причиной\s+(?:спада|роста|конфликта|ухода|снижения|падения)\s+стал\w*|"
            r"по\s+вине\s+[а-яёa-z]+|"
            r"прив[её]л\w*\s+к\s+(?:спаду|падени\w*|росту|снижени\w*|конфликт\w*|уходу)|"
            r"именно\s+(?:он\w*|она|они)\s+виноват\w*|"
            r"proves\s+that\s+.+?\s+caused|causal\s+proof"
            r")\b",
            re.I | re.U,
        ),
    ),
)

_DEFINITIVE_TREND_RE = re.compile(
    r"\b(однозначно\s+(?:вырос\w*|возрос\w*|снизил\w*|упал\w*|ухудшил\w*|улучшил\w*)|"
    r"точно\s+(?:вырос\w*|возрос\w*|снизил\w*|упал\w*)|"
    r"definitely\s+(?:increased|decreased|dropped|rose))\b",
    re.I | re.U,
)
_AMBIGUITY_ACK_RE = re.compile(
    r"\b(неоднознач\w*|пересека\w*\s+(?:0|ноль|нуль)|открыт\w*|границ\w*\s+мански|"
    r"ambiguous|crosses\s+zero|bounds|интервал\w*)\b",
    re.I | re.U,
)
# Exact upward verb/noun forms — NEVER use loose `рос\w*` (matches Россия/Ростов) or
# transitive `поднял\w*` (matches "подняла вопрос") (R3-6 fix!).
_UPWARD_VERB_RE = re.compile(
    r"\b("
    r"вырос\w*|возрос\w*|раст[её]т|растут|рос|росла|росло|росли|"
    r"увеличи\w*|увеличени\w*|повыси\w*|повышени\w*|"
    r"поднял(?:ся|ась|ось|ись)|подскочи\w*|взлете\w*|прибави\w*|прирост\w*|"
    r"стал[аои]?\s+(?:заметно\s+|существенно\s+|значительно\s+)?(?:выше|больше|чаще)|"
    r"rose|increased|grew|higher"
    r")\b",
    re.I | re.U,
)
_DOWNWARD_VERB_RE = re.compile(
    r"\b("
    r"снизи\w*|снижени\w*|упа\w*|падени\w*|уменьши\w*|уменьшени\w*|"
    r"сократи\w*|сокращени\w*|просел\w*|"
    r"стал[аои]?\s+(?:заметно\s+|существенно\s+|значительно\s+)?(?:ниже|меньше|реже)|"
    r"dropped|decreased|fell|lower"
    r")\b",
    re.I | re.U,
)
_DENIED_DOWNWARD_RE = re.compile(
    r"\b(?:не\s+(?:снизи\w*|упа\w*|уменьши\w*|сократи\w*|просел\w*)|"
    r"(?:никакого|нет)\s+(?:снижени\w*|падени\w*|спада)(?:\s+не\s+было)?)\b",
    re.I | re.U,
)
_DENIED_UPWARD_RE = re.compile(
    r"\b(?:не\s+(?:вырос\w*|возрос\w*|увеличи\w*|повыси\w*|подскочи\w*)|"
    r"(?:никакого|нет)\s+(?:роста|увеличени\w*)(?:\s+не\s+было)?)\b",
    re.I | re.U,
)
_NEGATED_CLAUSE_RE = re.compile(
    r"\b(?:а\s+)?не\s+(?:упа\w*|снизи\w*|уменьши\w*|сократи\w*|вырос\w*|возрос\w*|увеличи\w*)",
    re.I | re.U,
)
_CLAUSE_SPLIT_RE = re.compile(r",\s*(?:а|но|однако|при\s+этом)\s+", re.I | re.U)
_CONCESSIVE_START_RE = re.compile(
    r"^\s*(?:хотя|несмотря\s+на|при\s+том\s+что|даже\s+если)\b", re.I | re.U
)
_ANAPHORIC_START_RE = re.compile(
    r"^\s*(?:это|он|она|его|её|та|тот|именно\s+это|речь\s+про)\b", re.I | re.U
)
# Context-aware Russian abbreviation masking for quote attribution (R5-4 + R6-2 + R7-1 +
# R7-2 + R8-1 + R9-3):
# 1) Never-final abbreviations ("т.е.", "т.к.", "т.н.", "т.ч.", "напр.", "пос.", "ул.", "проф.",
#    "акад.", "доц.", "ст.", "стр.", "рис.", "табл.") are ALWAYS masked.
# 2) List/unit-ending abbreviations ("и т.д.", "и т.п.", "и др.", "т.д.", "т.п.", "п.п.", "гг.")
#    preserve a real sentence break before whitespace + ANY uppercase letter ("0 п.п. Пример",
#    "и т.д. Вот", "и т.д. Дима") while masking inline occurrences.
# 3) "г." and "см." are masked inline UNLESS preceding a bound participant ("в другом г. Дима",
#    "см. Дима") or follow a year digit before an uppercase letter ("в 2024 г. Дима").
_ABBR_NEVER_FINAL_RE = re.compile(
    r"\b(?:т\.\s*е\.|т\.\s*к\.|т\.\s*н\.|т\.\s*наз\.|т\.\s*ч\.|напр\.|ср\.|"
    r"пос\.|ул\.|проф\.|акад\.|доц\.|ст\.|стр\.|рис\.|табл\.)",
    re.I | re.U,
)
_ABBR_SENT_END_RE = re.compile(
    r"\b(?i:и\s+т\.\s*д\.|и\s+т\.\s*п\.|и\s+др\.|т\.\s*д\.|т\.\s*п\.|п\.\s*п\.|гг\.)"
    r"(?!\s+[А-ЯЁA-Z])",
    re.U,
)
_ABBR_G_OR_SM_RE = re.compile(r"\b(?:г|см)\.", re.I | re.U)

# Post-quote dash lines default to ATTRIBUTION (fail-closed — R11-1 + R12-2!).
# Treated as stance commentary ONLY on a FULL-LINE, CASE-SENSITIVE match where:
# 1) The subject span (?P<subj>) is a bound participant name/alias (rejecting "Мнение Димы",
#    "Тезис Димы", "Мысль Димы", "Горячо", "Резко", "Это", "Так").
# 2) The entire rest of the line is a closed single-clause stance/reaction predicate (no trailing
#    clauses after comma/colon/conjunction like ", это его слова" or "и сам это говорил").
_STANCE_CONJ = r"(?:(?:А|Но|Однако|При\s+этом|Впрочем|а|но|однако|при\s+этом|впрочем)\s+)?"
_STANCE_SUBJ_CAP = (
    r"(?P<subj>@P\d+|"
    r"[А-ЯЁA-Z][А-ЯЁа-яёA-Za-z0-9_-]*(?:\s+[А-ЯЁA-Z][А-ЯЁа-яёA-Za-z0-9_-]*)?)"
)
_OWNER_HEAD_PREFIX_RE = re.compile(
    r"^(?:(?:а|но|однако|и)\s+)?(?:(?:это|вот|эт(?:у|а|от|и))\s+)?(?:[а-яё]+\s+){0,2}"
    r"(?:"
    r"мысл(?:ь|и)|слова|слово|тезис(?:ы)?|реплик(?:а|у|и)|цитат(?:а|у|ы)|"
    r"мнени(?:е|я)|позици(?:я|ю|и)|иде(?:я|ю|и)|высказывани(?:е|я)|"
    r"пост(?:ы)?|сообщени(?:е|я)|фраз(?:а|у|ы)|комментари(?:й|и)|ответ(?:ы)?"
    r")\b",
    re.I | re.U,
)
_OWNER_STOP_PREP_RE = re.compile(
    r"^(?:на|от|о|об|про|для|к|с|со|из|по|в|во|у|без|при|после|перед|до|через|против)$",
    re.I | re.U,
)
_PRE_QUOTE_SPEECH_ATTR_RE = re.compile(
    r"\b(?:написал\w*|писал\w*|пишет|сказал\w*|ответил\w*|отвеча\w*|спросил\w*|"
    r"заявил\w*|отметил\w*|подчеркнул\w*|подчёркива\w*|сообщил\w*|добавил\w*|"
    r"уточнил\w*|заметил\w*|указал\w*|пояснил\w*)\s*:\s*$",
    re.I | re.U,
)
# Case-sensitive immediate 'от <Name>' check (NO re.I — prevents lowercase nouns like
# 'от апреля Анна' from consuming 'апреля' as part of the name — R18-3!).
_EXPLICIT_FROM_IMMEDIATE_RE = re.compile(
    r"^(?:от|От)[ \t]+(@P\d+|[А-ЯЁA-Z][А-ЯЁа-яёA-Za-z0-9_-]+"
    r"(?:[ \t]+[А-ЯЁA-Z][А-ЯЁа-яёA-Za-z0-9_-]+)?)",
    re.U,
)
# Shared Unicode dash set across both own-line and same-line quote signatures (R20-4!).
_QUOTE_DASH_CHARS = "—–―‒−"
# Strip ONLY word-edge emphasis runs ('__токсичен__', '_агрессивен_', '**Дима**', '__Димы__'),
# preserving intraword '*', '**', '_', '__' even in partial/inflected mentions ('Sam*K',
# 'Саши*К', 'Kate__M', 'foo__bar', 'Маши__К', 'Max**Payne' — R23-1!).
_MD_EMPHASIS_STRIP_RE = re.compile(
    r"(?<![^\W_])(?<![*_])[*_]+|(?<![*_])[*_]+(?![^\W_])(?![*_])",
    re.U,
)
_INITIAL_OR_ELLIPSIS_RE = re.compile(r"\b[А-ЯЁA-Z]\.|\.{2,}", re.U)
# Exempt names made exclusively of prose punctuation, sentence terminators, dashes, ellipses,
# quotes, or Markdown emphasis markers, plus explicit '^_^' and '->>', so ordinary prose and
# Markdown syntax never trigger false participant matches while emoji and ASCII/Unicode symbols
# ('$$$', '+++', '===', '~~~', '###', '&&&', '^^^', ':)))', '>>>', '@@@', '|||', '%%%',
# '•••', '☆★☆', '🔥🔥🔥', '🌸_🌸', '✨*✨', '_🌸_', '*✨*', '-☆-', '__🔥__') stay visible
# (R25-1 + R26-2 + R27-2 + R27-3).
_EXEMPT_NOISE_NAMES = frozenset({"^_^", "->>"})
_PROSE_PUNCT_ONLY_RE = re.compile(
    r"^[\s*_.,!?:;\-—–―‒−…«»\"'„“‘’¡¿！？。，、；：‼⁈⁉]+$"
)


def _is_meaningful_display_name(dn: str) -> bool:
    s = dn.strip()
    if not s or s in _EXEMPT_NOISE_NAMES:
        return False
    return _PROSE_PUNCT_ONLY_RE.match(s) is None


def _strip_emphasis_preserving_names(text: str, display_names: list[str]) -> str:
    """Mask bound display names containing '*'/'_' (skipping marker/punctuation-only names),
    strip word-edge Markdown emphasis, and restore exact display names (R22-2..R27-2!)."""
    if "*" not in text and "_" not in text:
        return text
    placeholders: list[tuple[str, str]] = []
    masked = text
    special_names = sorted(
        {
            dn.strip()
            for dn in display_names
            if dn and ("*" in dn or "_" in dn) and _is_meaningful_display_name(dn)
        },
        key=len,
        reverse=True,
    )
    for idx, dn in enumerate(special_names):
        ph = f"\x00DN{idx}\x00"
        replaced, count = re.subn(re.escape(dn), ph, masked, flags=re.I | re.U)
        if count:
            masked = replaced
            placeholders.append((ph, dn))
    stripped = _MD_EMPHASIS_STRIP_RE.sub("", masked)
    for ph, dn in placeholders:
        stripped = stripped.replace(ph, dn)
    return stripped
# Structural person + composite-stem rule (R19-1 + R19-2 + R19-5 + R20-1/2/3!):
# Any sentence (after stripping */_ Markdown emphasis and masking abbreviations like 'см.')
# that names a bound participant or @P alias AND contains any gated composite stem fails.
_PERSON_COMPOSITE_STEM_RE = re.compile(
    r"\b(?:токсичн\w*|токсичен|токсичнее|токсик(?:а|у|ом|е|и|ов|ам|ами|ах)?|"
    r"агрессивн\w*|агрессивен|агрессивнее|"
    r"влиятельн\w*|влиятелен|влиятельнее|"
    r"авторитетн\w*|авторитетен|авторитетнее|"
    r"убедительн\w*|убедителен|убедительнее|"
    r"манипулятор\w*|манипулятивн\w*)\b",
    re.I | re.U,
)
# Closed set of truthful same-line continuation predicates after a quote that is ALREADY
# attributed to the true sender ("Анна написала: Q — ответ Димы не заставил себя ждать.")
# (R15-2 + R16-1 fail-closed contract: everything else on a same-line dash defaults to attribution).
_SAME_LINE_TRUTHFUL_CONTINUATION_RE = re.compile(
    r"^(?:не\s+заставил\w*|появил\w*|после\s+этого\s+не\b|"
    r"по\s+этому\s+поводу\s+был\w*|это\s+не\s+изменил\w*|"
    r"он[аи]?\s+процитировал\w*|(?:её|ее|его|их)\s+не\s+убедил\w*|"
    r"на\s+(?:её|ее|его)\s+вопрос\b)",
    re.I | re.U,
)


def _is_cyrillic_genitive_word(word: str) -> bool:
    parses = _get_morph().parse(word.casefold())[:4]
    if not parses:
        return False
    top = parses[0].tag
    if (
        str(top.POS) == "NOUN"
        and "Fixd" not in top
        and ("nomn" in top or "datv" in top)
        and "gent" not in top
    ):
        return False
    return any(str(p.tag.POS) == "NOUN" and "gent" in p.tag for p in parses)


def _is_cyrillic_dative_only_word(word: str) -> bool:
    parses = _get_morph().parse(word.casefold())[:4]
    if not parses:
        return False
    top = parses[0].tag
    return (
        str(top.POS) == "NOUN"
        and "datv" in top
        and not any(str(p.tag.POS) == "NOUN" and "gent" in p.tag for p in parses)
    )


def _is_genitive_owner_token(tok: str) -> bool:
    """Return True iff tok is @P*, a non-declining Latin/symbol/nickname token (no Cyrillic, or
    contains non-letter symbols/digits such as 'Kate', 'John Smith', 'ivan_petrov', 'Sam*K',
    'Марии_К', '🔥Дима', excluding unambiguously dative Cyrillic parts like 'Пётр_Семёнову'),
    or a Cyrillic name in genitive case (NEVER dative 'Диме' or nominative 'Дима' — R23-3)."""
    if tok.startswith("@P"):
        return True
    if not re.search(r"[А-ЯЁа-яё]", tok):
        return True
    if "*" in tok or re.search(r"\d", tok):
        return True
    if re.search(r"[^А-ЯЁа-яёA-Za-z\s-]", tok):
        cyr_parts = [
            p for p in re.findall(r"[А-ЯЁа-яё]{2,}", tok, re.U)
        ]
        return not any(_is_cyrillic_dative_only_word(part) for part in cyr_parts)
    return _is_cyrillic_genitive_word(tok)
_STANCE_INTRO = r"(?:,\s*(?:однако|напротив|наоборот|кстати),)?\s+"
_STANCE_PRE_MOD = (
    r"(?:(?:с\s+этим|с\s+ним|с\s+ней|этого|это|об\s+этом|тоже|также|позже|в\s+ответ|"
    r"впрочем|уже|всё\s+ещё|все\s+еще)\s+){0,2}"
)
_STANCE_PRED_FULL = (
    r"(?:"
    r"(?:не\s+был[аои]?\s+|не\s+)?соглас(?:ен|на|ны|ил(?:ся|ась|ись))"
    r"(?:\s+(?:с\s+этим|с\s+ним|с\s+ней))?|"
    r"(?:тоже\s+)?против(?:\s+(?:этого|такого\s+подхода))?|"
    r"того\s+же\s+мнения|разделя(?:ет|ют|л|ла|ли)\s+эт(?:о|у)\s+(?:мнение|позицию|мысль)|"
    r"не\s+(?:говорил[аои]?|писал[аои]?|утверждал[аои]?)(?:\s+(?:этого|об\s+этом|такого))?|"
    r"(?:не\s+)?(?:поддержал[аои]?|поддержива(?:ет|ют|л|ла|ли)|оспорил[аои]?|"
    r"оспарива(?:ет|ют|л|ла|ли)|опроверга(?:ет|ют|л|ла|ли)|опроверг(?:ла|ли|ло)?|"
    r"критиковал[аои]?)"
    r"(?:\s+(?:эт(?:у|о|от|и)\s+(?:мысль|идею|позицию|подход|тезис|мнение|выводы)|это))?|"
    r"возразил[аои]?|возража(?:ет|ют|л|ла|ли)|спорил[аои]?|спорит|сомнева(?:ет|ют)ся|"
    r"счита(?:ет|ют|л|ла|ли)\s+(?:иначе|это\s+(?:спорн\w+|ошибочн\w+|неверн\w+|верн\w+|правильн\w+))|"
    r"предложил[аои]?\s+друг(?:ой|ую|ое|ие)\s+(?:подход|вариант|решение|идею)"
    r")"
)
_POST_QUOTE_STANCE_COMMENTARY_RE = re.compile(
    rf"^{_STANCE_CONJ}{_STANCE_SUBJ_CAP}{_STANCE_INTRO}{_STANCE_PRE_MOD}{_STANCE_PRED_FULL}[.!?…]*$",
    re.U,
)
_PAREN_SIGNATURE_RE = re.compile(
    r"^[ \t]*(?:\r?\n[ \t]*){1,2}(?:>[ \t]*)?\([ \t]*"
    r"[*_]*(?:@P\d+|[А-ЯЁA-Z][а-яёa-z-]+(?:[ \t]+[А-ЯЁA-Z][а-яёa-z-]+){0,2})[*_]*"
    r"(?:,[ \t]*[^)\n]{1,30})?[ \t]*\)[ \t.,!?;:]*(?:\r?\n|$)"
)
_EXPLICIT_TWO_PARTY_REPLY_RE = re.compile(
    r"(->|→|ответил\w*|отвечает|адресован\w*|обратил\w*|replied\s+to)",
    re.I | re.U,
)


@dataclass(frozen=True, slots=True)
class VerificationIssue:
    code: str
    severity: Literal["error", "warning"]
    detail: str
    witness: str


@dataclass(frozen=True, slots=True)
class VerificationReport:
    passed: bool
    issues: tuple[VerificationIssue, ...]
    verified_aliases: tuple[str, ...]
    unverified_aliases: tuple[str, ...]
    fabricated_numbers: tuple[str, ...]
    speaker_mismatches: tuple[str, ...]
    policy_violations: tuple[str, ...]
    appended_caveats: tuple[str, ...]
    safe_output: str
    used_fallback: bool


def _normalize_number_token(raw_num: str) -> tuple[str, float, bool] | None:
    cleaned = raw_num.strip().replace("\u00a0", "").replace(" ", "")
    if not cleaned:
        return None
    explicitly_signed = cleaned[0] in "+-"
    if "," in cleaned and "." not in cleaned:
        parts = cleaned.split(",")
        if (
            len(parts) == 2
            and len(parts[1]) == 3
            and parts[1].isdigit()
            and len(parts[0].lstrip("+-")) <= 3
        ):
            cleaned = parts[0] + parts[1]
        elif len(parts) == 2:
            cleaned = f"{parts[0]}.{parts[1]}"
        else:
            cleaned = "".join(parts)
    elif "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(",", "")
    try:
        val = float(cleaned)
    except ValueError:
        return None
    if val == 0.0:
        return ("0", 0.0, False)
    if val.is_integer():
        return (str(int(val)), val, explicitly_signed)
    return (f"{val:.4f}".rstrip("0").rstrip("."), val, explicitly_signed)


def _extract_numbers_from_text(
    text: str, *, ignore_list_markers: bool = False
) -> list[tuple[str, float, bool, str, str]]:
    masked = _ISO_DATE_RE.sub(" ", text)
    masked = _ALIAS_RE.sub(" ", masked)
    masked = _SUSPICIOUS_ALIAS_RE.sub(" ", masked)
    results: list[tuple[str, float, bool, str, str]] = []
    for line in masked.splitlines():
        stripped_line = line
        if ignore_list_markers:
            stripped_line = re.sub(r"^\s*\d{1,2}\.\s+", "", stripped_line)
        for m in _NUMBER_RE.finditer(stripped_line):
            parsed = _normalize_number_token(m.group(1))
            if parsed is None:
                continue
            norm, fval, signed = parsed
            unit = (m.group(2) or "").strip().lower()
            results.append((norm, fval, signed, unit, m.group(0).strip()))
    return results


_ANY_QUOTED_UNTRUSTED_RE = re.compile(
    r"«[^»\n]*»|\"[^\"\n]*\"|“[^”\n]*”|„[^“”\"\n]*[“”\"]|‹[^›\n]*›|'[^'\n]*'"
)


def _strip_untrusted_text(
    text: str,
    skeleton: FactSkeleton,
    session_state: ObservatorySessionState,
) -> str:
    """Remove ALL quoted strings (incl. short single quotes), queries, handle summaries,
    and participant/thread labels before numeric or word-number whitelisting (R4-6!)."""
    cleaned = _ANY_QUOTED_UNTRUSTED_RE.sub(" ", text or "")
    scrub_targets: set[str] = set(skeleton.untrusted_strings)
    for p in session_state.list_participants():
        if p.display_name and len(p.display_name.strip()) >= 2:
            scrub_targets.add(p.display_name.strip())
    for th in session_state.list_threads():
        if th.title and len(th.title.strip()) >= 2:
            scrub_targets.add(th.title.strip())
    for h in session_state.list_handles():
        if h.summary and len(h.summary.strip()) >= 2:
            scrub_targets.add(h.summary.strip())
    for t in sorted(scrub_targets, key=len, reverse=True):
        if t:
            cleaned = cleaned.replace(t, " ")
    return cleaned


def _collect_allowed_numbers(
    skeleton: FactSkeleton,
    session_state: ObservatorySessionState,
) -> tuple[set[str], set[str]]:
    """Collect verified numbers strictly from producer stats (NEVER queries/names/chat text!)."""
    exact_allowed: set[str] = {"0"}
    negative_magnitudes: set[str] = set()

    def _add_val(norm: str, fval: float) -> None:
        exact_allowed.add(norm)
        rounded1 = f"{fval:.1f}".rstrip("0").rstrip(".") or "0"
        exact_allowed.add(rounded1)
        if fval < 0:
            mag = f"{abs(fval):.4f}".rstrip("0").rstrip(".")
            mag1 = f"{abs(fval):.1f}".rstrip("0").rstrip(".")
            negative_magnitudes.add(mag)
            negative_magnitudes.add(mag1)
            if abs(fval).is_integer():
                negative_magnitudes.add(str(int(abs(fval))))

    if skeleton.trusted_numeric_values is not None:
        for raw in skeleton.trusted_numeric_values:
            parsed = _normalize_number_token(raw)
            if parsed is not None:
                _add_val(parsed[0], parsed[1])
    else:
        producer_texts = [
            *skeleton.facts,
            skeleton.verified_summary_rail,
            *skeleton.limitations,
        ]
        for txt in producer_texts:
            scrubbed = _strip_untrusted_text(txt, skeleton, session_state)
            for norm, fval, _signed, _unit, _witness in _extract_numbers_from_text(
                scrubbed, ignore_list_markers=False
            ):
                _add_val(norm, fval)

    for extra in skeleton.extra_allowed_numbers:
        parsed = _normalize_number_token(extra)
        if parsed is not None:
            _add_val(parsed[0], parsed[1])
    return exact_allowed, negative_magnitudes


def _collect_allowed_dates(
    skeleton: FactSkeleton, session_state: ObservatorySessionState
) -> set[str]:
    dates: set[str] = set()
    for txt in [
        skeleton.scope_note,
        skeleton.verified_summary_rail,
        *skeleton.facts,
        *skeleton.limitations,
    ]:
        scrubbed = _strip_untrusted_text(txt, skeleton, session_state)
        dates.update(_ISO_DATE_RE.findall(scrubbed))
    for card in skeleton.excerpts:
        dates.update(_ISO_DATE_RE.findall(card.sent_at_date))
    for msg in session_state.list_messages():
        dates.update(_ISO_DATE_RE.findall(msg.sent_at_iso))
    if session_state.archive_min_iso:
        dates.update(_ISO_DATE_RE.findall(session_state.archive_min_iso))
    if session_state.archive_max_iso:
        dates.update(_ISO_DATE_RE.findall(session_state.archive_max_iso))
    return dates


def _normalize_for_quote_match(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text or "").casefold().split())


def verify_draft_against_skeleton(
    draft_text: str,
    skeleton: FactSkeleton,
    session_state: ObservatorySessionState,
    *,
    session: Session | None = None,
    fallback_budget_tokens: int = 750,
) -> VerificationReport:
    """Deterministically check an LLM draft against the immutable FactSkeleton and snapshot."""
    clean_draft = unicodedata.normalize("NFC", draft_text or "").strip()
    issues: list[VerificationIssue] = []
    verified_aliases: list[str] = []
    unverified_aliases: list[str] = []
    fabricated_numbers: list[str] = []
    speaker_mismatches: list[str] = []
    policy_violations: list[str] = []

    if not clean_draft:
        issues.append(
            VerificationIssue(
                code="empty_draft",
                severity="error",
                detail="LLM draft is empty.",
                witness="",
            )
        )

    # 1a. Reject malformed / fullwidth / homoglyph / spaced / glued aliases
    for bad_m in _SUSPICIOUS_ALIAS_RE.finditer(clean_draft):
        token = bad_m.group(0)
        unverified_aliases.append(token)
        issues.append(
            VerificationIssue(
                code="malformed_or_fake_alias",
                severity="error",
                detail=f"Malformed or homoglyph alias '{token}' is not a valid session alias.",
                witness=token,
            )
        )

    # 1b. Verify canonical symbolic aliases (@M*, @P*, @T*, @H*, @D*) + live DB SHA-256 hash
    seen_aliases: set[str] = set()
    for m in _ALIAS_RE.finditer(clean_draft):
        alias = f"@{m.group(1)}"
        if alias in seen_aliases:
            continue
        seen_aliases.add(alias)
        prefix = alias[1]
        if prefix == "M":
            binding = session_state.get_message(alias)
            if binding is None:
                unverified_aliases.append(alias)
                issues.append(
                    VerificationIssue(
                        code="unknown_message_alias",
                        severity="error",
                        detail=f"Referenced message alias {alias} does not exist in session.",
                        witness=alias,
                    )
                )
            else:
                if session is not None:
                    db_hash = session.scalar(
                        select(MessageRevision.text_hash)
                        .select_from(SnapshotMessageRevision)
                        .join(Message, Message.id == SnapshotMessageRevision.message_id)
                        .join(Conversation, Conversation.id == Message.conversation_id)
                        .join(
                            MessageRevision,
                            and_(
                                MessageRevision.id == SnapshotMessageRevision.revision_id,
                                MessageRevision.message_id == Message.id,
                            ),
                        )
                        .where(
                            SnapshotMessageRevision.snapshot_id == session_state.snapshot_id,
                            Conversation.corpus_id == session_state.corpus_id,
                            Message.id == binding.message_id,
                            MessageRevision.id == binding.revision_id,
                        )
                    )
                    if db_hash != binding.text_hash:
                        unverified_aliases.append(alias)
                        issues.append(
                            VerificationIssue(
                                code="revision_hash_mismatch",
                                severity="error",
                                detail=(
                                    f"Alias {alias} does not match immutable snapshot "
                                    "revision hash."
                                ),
                                witness=alias,
                            )
                        )
                        continue
                verified_aliases.append(alias)
        elif prefix == "P":
            if session_state.get_participant(alias) is None:
                unverified_aliases.append(alias)
                issues.append(
                    VerificationIssue(
                        code="unknown_participant_alias",
                        severity="error",
                        detail=f"Referenced participant alias {alias} does not exist in session.",
                        witness=alias,
                    )
                )
            else:
                verified_aliases.append(alias)
        elif prefix == "T":
            if session_state.get_thread(alias) is None:
                unverified_aliases.append(alias)
                issues.append(
                    VerificationIssue(
                        code="unknown_thread_alias",
                        severity="error",
                        detail=f"Referenced thread alias {alias} does not exist in session.",
                        witness=alias,
                    )
                )
            else:
                verified_aliases.append(alias)
        elif prefix == "H":
            if session_state.get_handle(alias) is None:
                unverified_aliases.append(alias)
                issues.append(
                    VerificationIssue(
                        code="unknown_handle_alias",
                        severity="error",
                        detail=f"Referenced handle alias {alias} does not exist in session.",
                        witness=alias,
                    )
                )
            else:
                verified_aliases.append(alias)
        elif prefix == "D":
            if session_state.get_dossier(alias) is None:
                unverified_aliases.append(alias)
                issues.append(
                    VerificationIssue(
                        code="unknown_dossier_alias",
                        severity="error",
                        detail=f"Referenced dossier alias {alias} does not exist in session.",
                        witness=alias,
                    )
                )
            else:
                verified_aliases.append(alias)

    # Build participant lookup tables once for both quote attribution and @M* speaker checks
    all_participants = session_state.list_participants()
    all_display_names = [p.display_name for p in all_participants if p.display_name]
    pid_to_name = {p.participant_id: p.display_name for p in all_participants}
    dn_to_pids: dict[str, set[str]] = {}
    raw_dn_to_key: dict[str, str] = {}
    for p in all_participants:
        dn_clean = (p.display_name or "").strip()
        if len(dn_clean) >= 3 and _is_meaningful_display_name(dn_clean):
            dn_key = dn_clean.casefold()
            dn_to_pids.setdefault(dn_key, set()).add(p.participant_id)
            raw_dn_to_key[dn_clean] = dn_key
    sorted_raw_dns = sorted(raw_dn_to_key.items(), key=lambda kv: len(kv[0]), reverse=True)
    hspace_cls = r"[ \t\u00a0\u2007\u2009\u202f]"

    def _compile_name_re(dn_raw: str, *, allow_underscore_edge: bool) -> re.Pattern[str]:
        edge = r"[А-ЯЁа-яёA-Za-z0-9]" if allow_underscore_edge else r"[А-ЯЁа-яёA-Za-z0-9_]"
        prefix_b = rf"(?<!{edge})" if re.match(r"[А-ЯЁа-яёA-Za-z0-9]", dn_raw) else ""
        suffix_b = rf"(?!{edge})" if re.search(r"[А-ЯЁа-яёA-Za-z0-9]$", dn_raw) else ""
        parts = re.split(rf"{hspace_cls}+|(?<=\.)(?=[А-ЯЁа-яёA-Za-z])", dn_raw)
        if len(parts) > 1:
            pieces = [re.escape(parts[0])]
            for prev_p, cur_p in zip(parts, parts[1:], strict=False):
                sep = f"{hspace_cls}*" if prev_p.endswith(".") else f"{hspace_cls}+"
                pieces.append(sep + re.escape(cur_p))
            body = "".join(pieces)
        else:
            body = re.escape(dn_raw)
        return re.compile(prefix_b + body + suffix_b, re.I | re.U)

    punct_name_regexes = [
        (dn_raw, dn_key, _compile_name_re(dn_raw, allow_underscore_edge=True))
        for dn_raw, dn_key in sorted_raw_dns
        if any(ch in dn_raw for ch in ".!?")
    ]
    owner_name_regexes = [
        (dn_raw, dn_key, _compile_name_re(dn_raw, allow_underscore_edge=False))
        for dn_raw, dn_key in sorted_raw_dns
    ]
    token_to_pids: dict[str, set[str]] = {}
    for p in all_participants:
        for tok in re.findall(r"[а-яёa-z]{3,}", (p.display_name or "").casefold(), re.U):
            for nf in _ru_normal_forms(tok):
                token_to_pids.setdefault(nf, set()).add(p.participant_id)

    def _extract_mentioned_pids(fragment: str) -> set[str]:
        found: set[str] = set()
        for pm in _ALIAS_RE.finditer(fragment):
            if pm.group(1).startswith("P"):
                pb = session_state.get_participant(f"@{pm.group(1)}")
                if pb is not None:
                    found.add(pb.participant_id)
        f_low = fragment.casefold()
        f_low_ws = re.sub(rf"{hspace_cls}+", " ", f_low)
        for p in all_participants:
            dn = (p.display_name or "").strip().casefold()
            if len(dn) >= 3 and _is_meaningful_display_name(dn) and (
                dn in f_low or dn in f_low_ws
            ):
                found.add(p.participant_id)
        for _dn_raw, dn_key, pat_re in punct_name_regexes:
            if pat_re.search(fragment):
                found.update(dn_to_pids[dn_key])
        for tok in re.findall(r"[а-яёa-z]{3,}", f_low, re.U):
            for nf in _ru_normal_forms(tok):
                pids = token_to_pids.get(nf)
                if pids and len(pids) == 1:
                    found.update(pids)
        if "*" in f_low or "_" in f_low:
            # Also check emphasis-stripped views so intraword Markdown ('Ди**ма**',
            # '**Д**има', '__Ди__ма', 'Ди_ма_', 'iv**an**_petrov', 'Пётр_Сем**ёнов**')
            # never hides a participant mention in composite or speaker checks (R24-1/R24-2!).
            alt_views: list[tuple[str, bool]] = []
            if "*" in f_low:
                alt_views.append((re.sub(r"\*+", "", f_low), True))
            alt_views.append((re.sub(r"[*_]+", "", f_low), False))
            for alt_low, keep_underscore in alt_views:
                for p in all_participants:
                    dn = (p.display_name or "").strip().casefold()
                    if len(dn) < 3 or not _is_meaningful_display_name(dn):
                        continue
                    if "*" in dn or (not keep_underscore and "_" in dn):
                        continue
                    bound = r"[а-яёa-z0-9_]" if keep_underscore else r"[а-яёa-z0-9]"
                    if re.search(rf"(?<!{bound}){re.escape(dn)}(?!{bound})", alt_low, re.U):
                        found.add(p.participant_id)
                for tok in re.findall(r"[а-яёa-z]{3,}", alt_low, re.U):
                    for nf in _ru_normal_forms(tok):
                        pids = token_to_pids.get(nf)
                        if pids and len(pids) == 1:
                            found.update(pids)
        return found

    # 2. Verify verbatim quoted spans STRICTLY against archive excerpts (NEVER facts/queries!),
    #    verify quote-level speaker attribution even without @M* aliases (R3-9!), and mask
    #    VERIFIED quotes out of draft_unquoted so legitimate quoted numbers pass (R2-8!).
    quote_sources: list[tuple[str, str | None, str]] = []
    seen_q_src: set[tuple[str, str | None]] = set()
    for card in skeleton.excerpts:
        mb = session_state.get_message(card.alias)
        sid = mb.sender_id if mb is not None else None
        sname = mb.sender_name if mb is not None else card.sender_label
        norm_src = _normalize_for_quote_match(card.text)
        if norm_src and (norm_src, sid) not in seen_q_src:
            seen_q_src.add((norm_src, sid))
            quote_sources.append((norm_src, sid, sname))
    for alias in verified_aliases:
        if alias.startswith("@M"):
            mb = session_state.get_message(alias)
            if mb is not None:
                norm_src = _normalize_for_quote_match(mb.excerpt)
                if norm_src and (norm_src, mb.sender_id) not in seen_q_src:
                    seen_q_src.add((norm_src, mb.sender_id))
                    quote_sources.append((norm_src, mb.sender_id, mb.sender_name))

    verified_quote_spans: list[tuple[int, int]] = []
    for qm in _QUOTED_SPAN_RE.finditer(clean_draft):
        quote_raw = next(g for g in qm.groups() if g is not None)
        quote_norm = _normalize_for_quote_match(quote_raw)
        if not quote_norm:
            continue
        matched_sources = [
            (sid, sname) for src, sid, sname in quote_sources if quote_norm in src
        ]
        if matched_sources:
            verified_quote_spans.append((qm.start(), qm.end()))
            # Single clean context-aware abbreviation masking (R8-1 + R9-3!) + decorated
            # dash/parenthetical quote signature bridging (R8-4 + R9-2!).
            left_raw = clean_draft[: qm.start()]
            right_raw = clean_draft[qm.end() :]

            def _mask_context_abbrs(
                raw_s: str, *, trailing_mode: Literal["unsplit", "split", "unres"]
            ) -> tuple[str, set[int]]:
                s1 = _ABBR_NEVER_FINAL_RE.sub(lambda m: " " * len(m.group(0)), raw_s)
                s2 = _ABBR_SENT_END_RE.sub(lambda m: " " * len(m.group(0)), s1)
                chars_s = list(s2)
                for gm in _ABBR_G_OR_SM_RE.finditer(s2):
                    tok_low = gm.group(0).casefold()
                    after_g = s2[gm.end() :]
                    before_g = s2[: gm.start()]
                    # Check if followed by whitespace + an uppercase word
                    nxt = re.match(r"^[ \t]+([А-ЯЁA-Z][а-яёa-z-]+)", after_g)
                    is_sentence_break = False
                    if nxt is not None:
                        nxt_word = nxt.group(1)
                        # Preserve sentence break if followed by a known participant name
                        # ("в другом г. Дима", "см. Дима") OR year+"г." before uppercase!
                        if _extract_mentioned_pids(nxt_word) or (
                            tok_low == "г." and re.search(r"\d\s*$", before_g)
                        ):
                            is_sentence_break = True
                    if not is_sentence_break:
                        for idx_c in range(gm.start(), gm.end()):
                            chars_s[idx_c] = " "
                # Also mask '.', '!', '?' inside exact bound display names ('И. Петров',
                # 'J. Weiss', 'Dr. Who', 'Дима К.'). For trailing punctuation, 'unsplit'
                # masks it, 'split' preserves a break before any uppercase/@P* opener, and
                # 'unres' preserves real sentence breaks while blocking mid-sentence roles
                # and appositives (R30-1..R34-2!).
                trailing_name_punct_ends: set[int] = set()
                for _dn_raw, _dn_key, pat_re in punct_name_regexes:
                    for bm in pat_re.finditer(raw_s):
                        for idx_c in range(bm.start(), bm.end()):
                            if raw_s[idx_c] not in ".!?":
                                continue
                            if idx_c == bm.end() - 1 and trailing_mode != "unsplit":
                                tail = raw_s[bm.end() :]
                                keep_break = False
                                if trailing_mode == "split":
                                    keep_break = bool(
                                        re.match(
                                            r"^(?:[^\w\r\n]|_)*?(?:[А-ЯЁA-Z]|@P\d+)",
                                            tail,
                                        )
                                    )
                                else:
                                    keep_break = bool(
                                        re.match(
                                            rf"^(?:[^\w\r\n,/&#@(\[—–\-:;]|_)*"
                                            rf"{hspace_cls}+[*_`~«\"'„“]*[А-ЯЁA-Z][а-яёa-z]",
                                            tail,
                                        )
                                        or re.match(
                                            rf"^(?:[*_`~])*?{hspace_cls}*"
                                            rf"(?:\([^)\r\n]{{1,40}}\)|\[[^\]\r\n]{{1,40}}\])"
                                            rf"{hspace_cls}+[*_`~«\"'„“]*[А-ЯЁA-Z][а-яёa-z]",
                                            tail,
                                        )
                                        or re.match(
                                            rf"^(?:[*_`~])*?{hspace_cls}*[—–-]{hspace_cls}+"
                                            r"(?![^—–\r\n]*[—–])[А-ЯЁ][а-яё]",
                                            tail,
                                        )
                                    )
                                if keep_break:
                                    trailing_name_punct_ends.add(idx_c)
                                    continue
                            chars_s[idx_c] = " "
                return "".join(chars_s), trailing_name_punct_ends

            right_s_base, _ = _mask_context_abbrs(right_raw, trailing_mode="unsplit")
            bridge_right = False
            post_quote_dash_body: str | None = None
            # Case A: Parenthetical standalone signature ("«…»\n(Дима)", "«…»\n(ivan_petrov)",
            # "«…»\n(Дима К.)", "«…»\n(🔥Дима)" — R30-1!).
            if _PAREN_SIGNATURE_RE.match(right_s_base):
                bridge_right = True
            else:
                m_paren_line = re.match(
                    r"^[ \t]*(?:\r?\n[ \t]*){1,2}(?:>[ \t]*)?\([ \t]*([^\r\n]+?)[ \t]*\)"
                    r"[ \t.,!?;:]*(?:\r?\n|$)",
                    right_raw,
                )
                if m_paren_line is not None:
                    paren_body = _strip_emphasis_preserving_names(
                        m_paren_line.group(1).strip(), all_display_names
                    ).strip()
                    paren_cands = [paren_body]
                    if "," in paren_body:
                        head_c, tail_c = paren_body.split(",", 1)
                        if len(tail_c.strip()) <= 30:
                            paren_cands.append(head_c.strip())
                    if any(
                        (
                            re.fullmatch(r"@P\d+", cand)
                            and session_state.get_participant(cand) is not None
                        )
                        or re.sub(rf"{hspace_cls}+", " ", cand).casefold() in dn_to_pids
                        or any(
                            pat_re.fullmatch(cand) is not None
                            for _dn_raw, _dn_key, pat_re in punct_name_regexes
                        )
                        or any(cand.lower() == dn_raw.lower() for dn_raw, _ in sorted_raw_dns)
                        for cand in paren_cands
                    ):
                        bridge_right = True
            if not bridge_right:
                # Case B: Post-quote dash lines default to ATTRIBUTION (fail-closed — R11-1!),
                # treating a line as commentary ONLY for narrow stance/reaction constructions
                # (never authorship/speech verbs unless explicitly negated like "не говорил")
                # or multi-item bullet lists ("- Дима\n- Иван") (R11-1 + R11-5 fix!).
                dash_line_m = re.match(
                    rf"^([ \t]*(?:\r?\n[ \t]*(?:>[ \t]*)?){{1,2}})[*_]*"
                    rf"([{_QUOTE_DASH_CHARS}~]|--|-)[ \t]*([^\r\n]+)",
                    right_s_base,
                )
                if dash_line_m is not None:
                    dash_sym = dash_line_m.group(2)
                    line_body = right_raw[dash_line_m.start(3) : dash_line_m.end(3)].strip()
                    after_line = right_s_base[dash_line_m.end() :]
                    is_multi_bullet = dash_sym == "-" and bool(
                        re.match(r"^[ \t]*\r?\n[ \t]*-[ \t]+\S", after_line)
                    )
                    m_stance = _POST_QUOTE_STANCE_COMMENTARY_RE.match(line_body)
                    is_stance_commentary = False
                    if m_stance is not None:
                        subj_str = m_stance.group("subj").strip()
                        exact_p_names = {
                            (p.display_name or "").strip().casefold() for p in all_participants
                        }
                        if subj_str.casefold() in exact_p_names:
                            is_stance_commentary = True
                        else:
                            subj_tokens = subj_str.split()
                            if subj_tokens and all(
                                (
                                    session_state.get_participant(st) is not None
                                    if st.startswith("@P")
                                    else all(
                                        any(
                                            nf in token_to_pids
                                            for nf in _ru_normal_forms(part)
                                        )
                                        for part in re.findall(
                                            r"[а-яёa-z0-9]{2,}", st.casefold(), re.U
                                        )
                                    )
                                    and bool(
                                        re.findall(r"[а-яёa-z0-9]{2,}", st.casefold(), re.U)
                                    )
                                )
                                for st in subj_tokens
                            ):
                                is_stance_commentary = True
                    if not is_multi_bullet and not is_stance_commentary:
                        bridge_right = True
                        post_quote_dash_body = line_body

            def _build_quote_window(
                trailing_mode: Literal["unsplit", "split", "unres"],
                *,
                l_raw: str = left_raw,
                r_raw: str = right_raw,
                r_base: str = right_s_base,
                do_bridge: bool = bridge_right,
                q_start: int = qm.start(),
                q_end: int = qm.end(),
            ) -> tuple[str, int]:
                left_m, _ = _mask_context_abbrs(l_raw, trailing_mode=trailing_mode)
                stripped_tail = re.sub(r"(?:[>\-*•\s]|[*_])+$", "", left_m)
                if stripped_tail and (
                    stripped_tail[-1] in (":", "—", "–")
                    or re.search(r"\bследующ\w*$", stripped_tail, re.I | re.U)
                ):
                    bridge_pos = len(stripped_tail)
                    left_m = (
                        left_m[:bridge_pos]
                        + left_m[bridge_pos:].replace("\n", " ").replace("\r", " ")
                    )
                w_start = max(
                    left_m.rfind("\n"),
                    left_m.rfind("."),
                    left_m.rfind("!"),
                    left_m.rfind("?"),
                )
                right_m, r_trailing = (
                    (r_base, set())
                    if trailing_mode == "unsplit"
                    else _mask_context_abbrs(r_raw, trailing_mode=trailing_mode)
                )
                if do_bridge:
                    m_nl = re.match(r"^([ \t]*(?:\r?\n[ \t]*(?:>[ \t]*)?){1,2})", right_m)
                    if m_nl:
                        span_len = len(m_nl.group(1))
                        right_m = (
                            right_m[:span_len].replace("\n", " ").replace("\r", " ")
                            + right_m[span_len:]
                        )
                r_cuts = [
                    pos
                    for pos in (
                        right_m.find("\n"),
                        right_m.find("."),
                        right_m.find("!"),
                        right_m.find("?"),
                    )
                    if pos != -1
                ]
                if r_cuts:
                    first_cut = min(r_cuts)
                    if first_cut in r_trailing:
                        first_cut += 1
                    w_end = q_end + first_cut
                else:
                    w_end = q_end + len(r_raw)
                return (
                    clean_draft[w_start + 1 : q_start] + " " + clean_draft[q_end:w_end],
                    w_start,
                )

            win_unsplit, s_start_unsplit = _build_quote_window("unsplit")
            if punct_name_regexes:
                win_split, s_start_split = _build_quote_window("split")
            else:
                win_split, s_start_split = win_unsplit, s_start_unsplit
            s_start = s_start_split
            win_text = win_unsplit
            def _is_genitive_owner_for_pids(tok: str, pids: set[str]) -> bool:
                """Strip intraword emphasis markers that do not belong to the bound
                participant's display name before checking genitive vs dative/nominative
                (so 'Ди**мы**' is genitive, 'Ди**ме**'/'Пётр_Сем**ёнову**' stay dative,
                and 'Саши*К'/'Sam*K'/'Пётр_Семёнова' keep literal '*'/'_' — R24-2!)."""
                has_star_name = any("*" in (pid_to_name.get(pid) or "") for pid in pids)
                has_under_name = any("_" in (pid_to_name.get(pid) or "") for pid in pids)
                check_tok = tok
                if not has_star_name:
                    check_tok = check_tok.replace("*", "")
                if not has_under_name:
                    check_tok = check_tok.replace("_", "")
                return _is_genitive_owner_token(check_tok)

            def _extract_owner_lead(lead_text: str) -> tuple[str, set[str], str] | None:
                """Match '<owner noun> [up to 3 modifier/role words] <owner participant>'
                stopping at punctuation or prepositions, preserving bound display names with
                '*'/'_' while handling intraword Markdown emphasis on either the head noun
                or the owner name without mangling trailing 'от <handle>' (R19-3..R24-2!)."""
                clean_lead = _strip_emphasis_preserving_names(lead_text, all_display_names)
                m_head = _OWNER_HEAD_PREFIX_RE.match(clean_lead)
                if m_head is not None:
                    head_end = m_head.end()
                elif "*" in clean_lead or "_" in clean_lead:
                    orig_indices = [i for i, ch in enumerate(clean_lead) if ch not in "*_"]
                    flat_lead = "".join(clean_lead[i] for i in orig_indices)
                    m_head_flat = _OWNER_HEAD_PREFIX_RE.match(flat_lead)
                    if m_head_flat is None:
                        return None
                    head_end = (
                        orig_indices[m_head_flat.end()]
                        if m_head_flat.end() < len(orig_indices)
                        else len(clean_lead)
                    )
                else:
                    return None
                rest_after_head = clean_lead[head_end:]
                if not re.match(r"^[ \t]+", rest_after_head):
                    return None
                line_rest = re.split(r"[\r\n]", rest_after_head, maxsplit=1)[0]
                # Step 1: Locate exact meaningful bound display names first (longest-first,
                # non-overlapping) so symbol-decorated / multi-symbol / ASCII-symbol names
                # ('🔥Li', '`🔥Li`', '@Li', '🔥 🔥', '🌸 ✨', '_🌸_', '*✨*', '-☆-', '__🔥__',
                # '🔥Kate', 'Kate🌸', '$$$', ':)))') stay intact as single tokens (R27-1/R27-2!).
                bound_spans: list[tuple[int, int, str, set[str]]] = []
                for _dn_raw, dn_key, pat_re in owner_name_regexes:
                    for bm in pat_re.finditer(line_rest):
                        bs, be = bm.start(), bm.end()
                        if any(not (be <= s or bs >= e) for s, e, _, _ in bound_spans):
                            continue
                        bound_spans.append((bs, be, bm.group(0), dn_to_pids[dn_key]))
                # Stop at the first clause punctuation char OUTSIDE any matched bound name
                # (so ':)))' stays intact while 'наших коллег: Анна' still stops at ':').
                clause_end = len(line_rest)
                for idx_ch, ch in enumerate(line_rest):
                    if ch in ".,!?;:" and not any(
                        s <= idx_ch < e for s, e, _, _ in bound_spans
                    ):
                        clause_end = idx_ch
                        break
                bound_in_seg = sorted(
                    (sp for sp in bound_spans if sp[1] <= clause_end), key=lambda x: x[0]
                )
                # Step 2: Tokenize ONLY the gaps between bound names with word/alias tokens
                # (so non-bound symbols like '`Димы`', '🔥Димы', '-Димы', '&', '👉' never glue
                # onto Cyrillic words or waste [:4] window slots — R26-1 + R27-1!).
                tokens: list[tuple[int, int, str, set[str] | None]] = []
                gap_re = re.compile(
                    r"@P\d+|[А-ЯЁа-яёA-Za-z0-9_*]+(?:-[А-ЯЁа-яёA-Za-z0-9_*]+)*",
                    re.U,
                )
                cursor = 0
                for bs, be, btxt, bpids in bound_in_seg:
                    for gm in gap_re.finditer(line_rest, cursor, bs):
                        tokens.append((gm.start(), gm.end(), gm.group(0), None))
                    tokens.append((bs, be, btxt, bpids))
                    cursor = be
                for gm in gap_re.finditer(line_rest, cursor, clause_end):
                    tokens.append((gm.start(), gm.end(), gm.group(0), None))

                exact_dn_set = set(dn_to_pids)
                for idx_t, (t_start, t_end, tok, exact_pids) in enumerate(tokens[:4]):
                    if exact_pids is None and _OWNER_STOP_PREP_RE.match(tok):
                        break
                    if exact_pids is not None:
                        if not _is_genitive_owner_for_pids(tok, exact_pids):
                            return None
                        return (tok, exact_pids, clean_lead[head_end + t_end :].lstrip())
                    # Check 2-token full display name first (e.g. 'Jo**hn** Smith')
                    if idx_t + 1 < len(tokens) and tokens[idx_t + 1][3] is None:
                        t2_end = tokens[idx_t + 1][1]
                        span2 = line_rest[t_start:t2_end]
                        pids2 = _extract_mentioned_pids(span2)
                        if pids2 and (
                            span2.casefold() in exact_dn_set
                            or re.sub(r"[*_]+", "", span2).casefold() in exact_dn_set
                        ):
                            if not _is_genitive_owner_for_pids(span2, pids2):
                                return None
                            return (span2, pids2, clean_lead[head_end + t2_end :].lstrip())
                    pids = _extract_mentioned_pids(tok)
                    if pids:
                        if not _is_genitive_owner_for_pids(tok, pids):
                            return None
                        return (tok, pids, clean_lead[head_end + t_end :].lstrip())
                return None

            def _has_explicit_true_from(
                after_owner_text: str, sids: set[str | None]
            ) -> bool:
                """Return True iff after_owner_text starts with 'от <true sender>' — accepting
                either capitalized/alias names via _EXPLICIT_FROM_IMMEDIATE_RE OR an exact
                case-insensitive match to the true sender's bound display name (supporting
                lowercase handles like 'от ivan_petrov' — R23-2!)."""
                m_from = _EXPLICIT_FROM_IMMEDIATE_RE.match(after_owner_text)
                if m_from and (_extract_mentioned_pids(m_from.group(1)) & sids):
                    return True
                m_ot = re.match(r"^от[ \t]+", after_owner_text, re.I)
                if m_ot is not None:
                    after_ot = after_owner_text[m_ot.end() :]
                    for sid in sids:
                        if sid is None:
                            continue
                        dn = (pid_to_name.get(sid) or "").strip()
                        if dn and re.match(
                            rf"^{re.escape(dn)}(?![А-ЯЁа-яёA-Za-z0-9_])",
                            after_ot,
                            re.I | re.U,
                        ):
                            return True
                return False

            matched_sids = {sid for sid, _sname in matched_sources}
            quote_flagged_mismatch = False
            if matched_sids == {None}:
                win_unres = (
                    _build_quote_window("unres")[0] if punct_name_regexes else win_unsplit
                )
                q_pids_unres = _extract_mentioned_pids(win_unres)
                if q_pids_unres:
                    wrong_pid = next(iter(q_pids_unres))
                    wrong_name = pid_to_name.get(wrong_pid, wrong_pid)
                    mismatch = (
                        "Verbatim quote comes from an unresolved sender (sender_id IS NULL), "
                        f"but draft attributes it to '{wrong_name}'"
                    )
                    speaker_mismatches.append(mismatch)
                    quote_flagged_mismatch = True
                    issues.append(
                        VerificationIssue(
                            code="unresolved_sender_misattributed",
                            severity="error",
                            detail=mismatch,
                            witness=win_unres.strip()[:120],
                        )
                    )
            else:
                q_pids_split = _extract_mentioned_pids(win_split)
                q_pids = (
                    _extract_mentioned_pids(win_unsplit)
                    if win_unsplit != win_split
                    else q_pids_split
                )
                bad_q_pids: set[str] | None = None
                bad_win = win_text
                if q_pids_split and not (q_pids_split & matched_sids):
                    bad_q_pids = q_pids_split
                    bad_win = win_split
                elif q_pids and not (q_pids & matched_sids):
                    bad_q_pids = q_pids
                    bad_win = win_unsplit
                if bad_q_pids:
                    wrong_pid = next(iter(bad_q_pids))
                    wrong_name = pid_to_name.get(wrong_pid, wrong_pid)
                    actual_name = matched_sources[0][1]
                    mismatch = (
                        f"Verbatim quote attributed to '{wrong_name}', "
                        f"actual sender: '{actual_name}'"
                    )
                    speaker_mismatches.append(mismatch)
                    quote_flagged_mismatch = True
                    issues.append(
                        VerificationIssue(
                            code="speaker_attribution_mismatch",
                            severity="error",
                            detail=mismatch,
                            witness=bad_win.strip()[:120],
                        )
                    )
                elif len(q_pids) > 1 and post_quote_dash_body:
                    own_hit = _extract_owner_lead(post_quote_dash_body)
                    if own_hit is not None:
                        _tok, owner_pids, after_owner = own_hit
                        if (
                            not _has_explicit_true_from(after_owner, matched_sids)
                            and owner_pids
                            and not (owner_pids & matched_sids)
                        ):
                            wrong_pid = next(iter(owner_pids))
                            wrong_name = pid_to_name.get(wrong_pid, wrong_pid)
                            actual_name = matched_sources[0][1]
                            mismatch = (
                                f"Verbatim quote attributed to '{wrong_name}', "
                                f"actual sender: '{actual_name}'"
                            )
                            speaker_mismatches.append(mismatch)
                            quote_flagged_mismatch = True
                            issues.append(
                                VerificationIssue(
                                    code="speaker_attribution_mismatch",
                                    severity="error",
                                    detail=mismatch,
                                    witness=win_text.strip()[:120],
                                )
                            )
            # Same-line dash/parenthetical owner attribution check (R16-1 + R17-2 + R19-3!):
            # Handles all Unicode dashes (—–―‒−, -, --) and parenthetical '(слова Димы, ...)'.
            if (
                not quote_flagged_mismatch
                and matched_sids != {None}
                and not post_quote_dash_body
            ):
                m_same_dash = re.match(
                    rf"^[ \t]*[.,]?[ \t]*(?:[{_QUOTE_DASH_CHARS}]|-{{1,2}})[ \t]*([^\r\n]+)",
                    right_raw,
                )
                same_body: str | None = None
                if m_same_dash is not None:
                    same_body = m_same_dash.group(1).strip()
                else:
                    m_same_paren = re.match(
                        r"^[ \t]*\([ \t]*([^\r\n]+)\)", right_raw, re.U
                    )
                    if m_same_paren is not None:
                        same_body = m_same_paren.group(1).strip()
                if same_body:
                    own_same = _extract_owner_lead(same_body)
                    if own_same is not None:
                        _tok_s, owner_pids, after_owner = own_same
                        pre_quote_str = clean_draft[s_start + 1 : qm.start()]
                        pre_quote_pids = _extract_mentioned_pids(pre_quote_str)
                        is_truthful_cont = bool(
                            (pre_quote_pids & matched_sids)
                            and _PRE_QUOTE_SPEECH_ATTR_RE.search(pre_quote_str)
                            and _SAME_LINE_TRUTHFUL_CONTINUATION_RE.match(after_owner)
                        )
                        if (
                            not is_truthful_cont
                            and not _has_explicit_true_from(after_owner, matched_sids)
                            and owner_pids
                            and not (owner_pids & matched_sids)
                        ):
                            wrong_pid = next(iter(owner_pids))
                            wrong_name = pid_to_name.get(wrong_pid, wrong_pid)
                            actual_name = matched_sources[0][1]
                            mismatch = (
                                f"Verbatim quote attributed to '{wrong_name}', "
                                f"actual sender: '{actual_name}'"
                            )
                            speaker_mismatches.append(mismatch)
                            issues.append(
                                VerificationIssue(
                                    code="speaker_attribution_mismatch",
                                    severity="error",
                                    detail=mismatch,
                                    witness=same_body[:120],
                                )
                            )
        else:
            issues.append(
                VerificationIssue(
                    code="fabricated_quote",
                    severity="error",
                    detail="Quoted text in draft does not appear verbatim in verified excerpts.",
                    witness=quote_raw[:100],
                )
            )

    # Mask verified verbatim quote spans before checking numbers/word-numbers (R2-8 fix!)
    if verified_quote_spans:
        chars = list(clean_draft)
        for s_idx, e_idx in verified_quote_spans:
            for pos in range(s_idx, e_idx):
                chars[pos] = " "
        draft_unquoted = "".join(chars)
    else:
        draft_unquoted = clean_draft

    # 3. Verify ISO dates against skeleton & session messages
    allowed_dates = _collect_allowed_dates(skeleton, session_state)
    for date_str in _ISO_DATE_RE.findall(draft_unquoted):
        if date_str not in allowed_dates:
            fabricated_numbers.append(date_str)
            issues.append(
                VerificationIssue(
                    code="fabricated_date",
                    severity="error",
                    detail=f"Date '{date_str}' is absent from verified Fact Skeleton.",
                    witness=date_str,
                )
            )

    # Strip word-edge emphasis (preserving bound names containing '*'/'_') once so Markdown
    # closing markers like '**Дима много пишет.** В ...' or '**Число вопросов выросло.** ...'
    # never merge adjacent sentences across Steps 4a, 5, and 6 (R24-3 + R25-3!).
    draft_unquoted_kept = _strip_emphasis_preserving_names(draft_unquoted, all_display_names)

    # 4a. Verify all numbers/percentages against producer-only whitelist + sign polarity
    exact_allowed, negative_magnitudes = _collect_allowed_numbers(skeleton, session_state)
    for sentence in _SENTENCE_SPLIT_RE.split(draft_unquoted_kept):
        dir_probe = _NEGATED_CLAUSE_RE.sub(" ", sentence)
        has_upward = bool(_UPWARD_VERB_RE.search(dir_probe))
        has_downward = bool(_DOWNWARD_VERB_RE.search(dir_probe))

        # Check ALL explicit before->after percentage transition patterns (R3-2 fix!)
        if skeleton.observed_change_sign is not None:
            for trans_re in _RATE_TRANSITION_PATTERNS:
                for ft in trans_re.finditer(sentence):
                    p_from = _normalize_number_token(ft.group(1))
                    p_to = _normalize_number_token(ft.group(2))
                    if p_from and p_to:
                        if skeleton.observed_change_sign < 0 and p_to[1] > p_from[1]:
                            policy_violations.append("trend_direction_reversed")
                            issues.append(
                                VerificationIssue(
                                    code="trend_direction_reversed",
                                    severity="error",
                                    detail=(
                                        "Draft reversed before->after rate order relative "
                                        "to observed decline."
                                    ),
                                    witness=ft.group(0),
                                )
                            )
                        elif skeleton.observed_change_sign > 0 and p_to[1] < p_from[1]:
                            policy_violations.append("trend_direction_reversed")
                            issues.append(
                                VerificationIssue(
                                    code="trend_direction_reversed",
                                    severity="error",
                                    detail=(
                                        "Draft reversed before->after rate order relative "
                                        "to observed rise."
                                    ),
                                    witness=ft.group(0),
                                )
                            )

        for norm, fval, signed, _unit, witness in _extract_numbers_from_text(
            sentence, ignore_list_markers=True
        ):
            if norm in exact_allowed:
                if fval < 0 and has_upward and not has_downward:
                    fabricated_numbers.append(witness)
                    issues.append(
                        VerificationIssue(
                            code="sign_direction_mismatch",
                            severity="error",
                            detail=f"Negative value '{witness}' paired with upward trend verb.",
                            witness=sentence[:120],
                        )
                    )
                continue
            if (
                not signed
                and norm in negative_magnitudes
                and has_downward
                and not has_upward
            ):
                continue
            fabricated_numbers.append(witness)
            issues.append(
                VerificationIssue(
                    code=(
                        "sign_direction_mismatch"
                        if norm in negative_magnitudes
                        else "fabricated_number"
                    ),
                    severity="error",
                    detail=(
                        f"Number '{witness}' (normalized={norm}) mismatches or is absent "
                        "from verified producer facts."
                    ),
                    witness=witness,
                )
            )

    # 4b. Verify Russian word-form numbers/proportions outside verified quotes against
    #     SCRUBBED producer facts ONLY (never query strings or handle summaries — R4-6 fix!).
    producer_joined = " ".join(
        _strip_untrusted_text(txt, skeleton, session_state)
        for txt in [skeleton.verified_summary_rail, *skeleton.facts, *skeleton.limitations]
    ).casefold()
    for wm in _RUSSIAN_WORD_NUMBER_RE.finditer(draft_unquoted):
        word_claim = wm.group(0).strip()
        if word_claim.casefold() not in producer_joined:
            fabricated_numbers.append(word_claim)
            issues.append(
                VerificationIssue(
                    code="fabricated_word_number",
                    severity="error",
                    detail=f"Quantitative word claim '{word_claim}' is absent from verified facts.",
                    witness=word_claim,
                )
            )

    # 5. Speaker-swap & unresolved-sender checks across ALL @M* aliases + anaphora (R3-9)
    prev_sentence_pids: set[str] = set()
    for sentence in _SENTENCE_SPLIT_RE.split(draft_unquoted_kept):
        m_aliases = [
            f"@{m.group(1)}"
            for m in _ALIAS_RE.finditer(sentence)
            if m.group(1).startswith("M")
        ]
        mentioned_pids = _extract_mentioned_pids(sentence)
        effective_pids = mentioned_pids
        if (
            m_aliases
            and not effective_pids
            and prev_sentence_pids
            and _ANAPHORIC_START_RE.match(sentence)
        ):
            effective_pids = set(prev_sentence_pids)
        prev_sentence_pids = set(mentioned_pids) if mentioned_pids else set()

        if not m_aliases or not effective_pids:
            continue

        for m_alias in m_aliases:
            mb = session_state.get_message(m_alias)
            if mb is None:
                continue

            # Unresolved sender (sender_id IS NULL) MUST NEVER be attributed to a named participant!
            if mb.sender_id is None:
                wrong_pid = next(iter(effective_pids))
                wrong_name = pid_to_name.get(wrong_pid, wrong_pid)
                mismatch = (
                    f"{m_alias} has unresolved sender (sender_id IS NULL), "
                    f"but draft attributes it to '{wrong_name}'"
                )
                speaker_mismatches.append(mismatch)
                issues.append(
                    VerificationIssue(
                        code="unresolved_sender_misattributed",
                        severity="error",
                        detail=mismatch,
                        witness=sentence[:120],
                    )
                )
                continue

            # Exempt two-party reply phrasing ONLY when the true sender is among those named!
            if (
                mb.sender_id in effective_pids
                and len(effective_pids) >= 2
                and _EXPLICIT_TWO_PARTY_REPLY_RE.search(sentence)
            ):
                continue

            if mb.sender_id not in effective_pids:
                wrong_pid = next(iter(effective_pids))
                wrong_name = pid_to_name.get(wrong_pid, wrong_pid)
                mismatch = (
                    f"{m_alias} attributed to '{wrong_name}', "
                    f"actual sender: '{mb.sender_name}'"
                )
                speaker_mismatches.append(mismatch)
                issues.append(
                    VerificationIssue(
                        code="speaker_attribution_mismatch",
                        severity="error",
                        detail=mismatch,
                        witness=sentence[:120],
                    )
                )

    # 6. Epistemic overclaim, trend reversal (whole + clause + direct denial), and Manski checks
    # Check overclaim patterns against BOTH name-preserving and fully-stripped prose so intraword
    # emphasis ('агрессив*ен*', 'токсич**ен**', 'Ди**ма** токсичен') is always caught while
    # partial/inflected/decorated names ('Sam*K 🎸', 'Саши*К', 'Kate__M 🌸', 'foo__bar',
    # 'Маши__К') stay matched and word-edge '**' after '.' never merges sentences (R23/R24!).
    draft_unquoted_flat = re.sub(r"[*_]+", "", draft_unquoted)
    for code, pattern in _FORBIDDEN_OVERCLAIM_PATTERNS:
        hit = pattern.search(draft_unquoted_kept) or pattern.search(draft_unquoted_flat)
        if hit:
            policy_violations.append(code)
            issues.append(
                VerificationIssue(
                    code=code,
                    severity="error",
                    detail=f"Draft violates Hetaira epistemic policy ({code}).",
                    witness=hit.group(0),
                )
            )
    if "gated_composite_overclaim" not in policy_violations:
        masked_for_comp = _ABBR_NEVER_FINAL_RE.sub(
            lambda m: m.group(0).replace(".", " "), draft_unquoted_kept
        )
        masked_for_comp = _ABBR_SENT_END_RE.sub(
            lambda m: m.group(0).replace(".", " "), masked_for_comp
        )
        masked_for_comp = _ABBR_G_OR_SM_RE.sub(
            lambda m: m.group(0).replace(".", " "), masked_for_comp
        )
        masked_for_comp = _INITIAL_OR_ELLIPSIS_RE.sub(
            lambda m: m.group(0).replace(".", " "), masked_for_comp
        )
        for sent_kept in _SENTENCE_SPLIT_RE.split(masked_for_comp):
            sent_flat = re.sub(r"[*_]+", "", sent_kept)
            comp_hit = _PERSON_COMPOSITE_STEM_RE.search(sent_kept) or (
                _PERSON_COMPOSITE_STEM_RE.search(sent_flat)
            )
            if comp_hit and (
                _extract_mentioned_pids(sent_kept) | _extract_mentioned_pids(sent_flat)
            ):
                policy_violations.append("gated_composite_overclaim")
                issues.append(
                    VerificationIssue(
                        code="gated_composite_overclaim",
                        severity="error",
                        detail=(
                            "Draft violates Hetaira epistemic policy "
                            "(gated_composite_overclaim)."
                        ),
                        witness=comp_hit.group(0),
                    )
                )
                break

    has_ambig_ack = bool(
        _AMBIGUITY_ACK_RE.search(draft_unquoted_kept)
        or _AMBIGUITY_ACK_RE.search(draft_unquoted_flat)
    )
    if (
        skeleton.direction_ambiguous
        and (
            _DEFINITIVE_TREND_RE.search(draft_unquoted_kept)
            or _DEFINITIVE_TREND_RE.search(draft_unquoted_flat)
        )
        and not has_ambig_ack
    ):
        policy_violations.append("manski_ambiguity_dropped")
        issues.append(
            VerificationIssue(
                code="manski_ambiguity_dropped",
                severity="error",
                detail=(
                    "Manski missingness bounds cross zero (direction_ambiguous=True), "
                    "but draft asserts a definitive directional shift without caveats."
                ),
                witness=draft_unquoted[:140],
            )
        )

    if skeleton.observed_change_sign is not None:
        if (
            skeleton.observed_change_sign < 0
            and (
                _DENIED_DOWNWARD_RE.search(draft_unquoted_kept)
                or _DENIED_DOWNWARD_RE.search(draft_unquoted_flat)
            )
            and not has_ambig_ack
        ):
            policy_violations.append("trend_direction_reversed")
            issues.append(
                VerificationIssue(
                    code="trend_direction_reversed",
                    severity="error",
                    detail="Draft directly denies an observed decline without uncertainty framing.",
                    witness=draft_unquoted[:120],
                )
            )
        elif (
            skeleton.observed_change_sign > 0
            and (
                _DENIED_UPWARD_RE.search(draft_unquoted_kept)
                or _DENIED_UPWARD_RE.search(draft_unquoted_flat)
            )
            and not has_ambig_ack
        ):
            policy_violations.append("trend_direction_reversed")
            issues.append(
                VerificationIssue(
                    code="trend_direction_reversed",
                    severity="error",
                    detail="Draft directly denies an observed rise without uncertainty framing.",
                    witness=draft_unquoted[:120],
                )
            )

        dir_all = _NEGATED_CLAUSE_RE.sub(" ", draft_unquoted_flat)
        up_all = bool(_UPWARD_VERB_RE.search(dir_all))
        down_all = bool(_DOWNWARD_VERB_RE.search(dir_all))
        if skeleton.observed_change_sign < 0 and up_all and not down_all:
            policy_violations.append("trend_direction_reversed")
            issues.append(
                VerificationIssue(
                    code="trend_direction_reversed",
                    severity="error",
                    detail="Draft describes negative shift as upward growth.",
                    witness=draft_unquoted[:120],
                )
            )
        elif skeleton.observed_change_sign > 0 and down_all and not up_all:
            policy_violations.append("trend_direction_reversed")
            issues.append(
                VerificationIssue(
                    code="trend_direction_reversed",
                    severity="error",
                    detail="Draft describes positive shift as a decline.",
                    witness=draft_unquoted[:120],
                )
            )
        else:
            # Clause-level check catches "Доля ответов увеличилась, а число вопросов снизилось."
            for sentence in _SENTENCE_SPLIT_RE.split(draft_unquoted_flat):
                clauses = _CLAUSE_SPLIT_RE.split(sentence)
                if len(clauses) < 2:
                    continue
                primary = clauses[0]
                if _CONCESSIVE_START_RE.match(primary):
                    continue
                p_clean = _NEGATED_CLAUSE_RE.sub(" ", primary)
                p_up = bool(_UPWARD_VERB_RE.search(p_clean))
                p_down = bool(_DOWNWARD_VERB_RE.search(p_clean))
                if skeleton.observed_change_sign < 0 and p_up and not p_down:
                    policy_violations.append("trend_direction_reversed")
                    issues.append(
                        VerificationIssue(
                            code="trend_direction_reversed",
                            severity="error",
                            detail="Primary clause describes negative shift as upward growth.",
                            witness=primary[:120],
                        )
                    )
                elif skeleton.observed_change_sign > 0 and p_down and not p_up:
                    policy_violations.append("trend_direction_reversed")
                    issues.append(
                        VerificationIssue(
                            code="trend_direction_reversed",
                            severity="error",
                            detail="Primary clause describes positive shift as a decline.",
                            witness=primary[:120],
                        )
                    )

    has_errors = any(issue.severity == "error" for issue in issues)
    appended_caveats: list[str] = []
    if not has_errors:
        draft_low = clean_draft.casefold()
        for lim in skeleton.limitations:
            key_probe = lim[:24].casefold()
            if key_probe and key_probe not in draft_low:
                appended_caveats.append(lim)
        if skeleton.direction_ambiguous and not _AMBIGUITY_ACK_RE.search(clean_draft):
            appended_caveats.append(
                "Ограничение Мански: с учётом неразрешённых/цензурированных наблюдений "
                "интервал сдвига пересекает 0 (направление остаётся неопределённым)."
            )
        safe_output = clean_draft
        if appended_caveats:
            caveat_block = "\n".join(f"- {c}" for c in appended_caveats)
            safe_output = f"{clean_draft}\n\n[Обязательные оговорки снимка]\n{caveat_block}"
        used_fallback = False
    else:
        packed = pack_dossier(
            skeleton,
            budget_tokens=fallback_budget_tokens,
            max_excerpt_chars=180,
            include_hateoas=True,
        )
        safe_output = (
            "[FALLBACK: черновик модели не прошёл детерминированную проверку; "
            "возвращена проверенная карточка фактов снимка]\n\n"
            + packed.text
        )
        used_fallback = True

    return VerificationReport(
        passed=not has_errors,
        issues=tuple(issues),
        verified_aliases=tuple(verified_aliases),
        unverified_aliases=tuple(unverified_aliases),
        fabricated_numbers=tuple(dict.fromkeys(fabricated_numbers)),
        speaker_mismatches=tuple(speaker_mismatches),
        policy_violations=tuple(policy_violations),
        appended_caveats=tuple(appended_caveats),
        safe_output=safe_output,
        used_fallback=used_fallback,
    )
