"""Sub-9B Inverted-Control-Loop Harness (ZERO_LLM 0B & XS_HARNESS 1B-4B).

Implements the Keel (arXiv:2612.27703) + Noēsis (arXiv:2609.07663) architecture:
  1. Single-step GBNF / JSON-Schema intent & slot compiler (~40 output tokens) with
     100% deterministic Russian fallback for 0B / no-LLM operation.
  2. Epistemic preflight (DEFER-COMPOSITE / DEFER-CAUSAL) + deterministic Russian
     morphological entity resolution & snapshot-anchored temporal grounding.
  3. Deterministic execution -> razor-thin Producer-Side Verbatim Fact Skeleton (<750 tok).
  4. Optional isolated single-turn GBNF micro-classifier (1 turn/call at T=0, tallied in Python).
  5. Single-shot grounded verbalizer (or split-rendered deterministic Fact Card).
  6. Model-Free Deterministic Output Verifier (Keel Layer 6) with 1 retry and safe fallback.

Strict LOCAL_ONLY boundary: delegates directly to Hetaira's LocalOpenAICompatibleAdapter
(literal loopback 127.0.0.1 / [::1], no credentials in URL, follow_redirects=False).
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, replace
from typing import Any, Protocol

import jsonschema
from sqlalchemy import select

from ..model_gateway import (
    EvidenceBundle,
    EvidenceItem,
    LocalOpenAICompatibleAdapter,
    ModelCapabilities,
    ModelPolicy,
)
from ..models import Participant
from ..ontology import PrivacyPolicy
from .calendar_dates import RU_MONTH_WORD_ALT, find_calendar_expression, from_first_to_last
from .follow_up import (
    bare_topic,
    borrowed_note,
    covers_all_time,
    has_only_new_slots,
    is_with,
    points_to_another,
    resolve_references,
    starts_as_follow_up,
)
from .grounding import _get_morph, _name_token_forms, _ru_name_forms
from .packer import pack_dossier, sanitize_archive_excerpt, sanitize_inline_label
from .profiles import ModelProfile, check_epistemic_preflight
from .question_routing import (
    asks_about_change,
    asks_about_the_whole_chat,
    asks_about_topics,
    asks_about_unanswered,
    asks_about_volume_change,
    asks_for_a_day,
    asks_for_a_digest,
    asks_for_the_least,
    asks_how_often_mentioned,
    asks_what_happened,
    compares_how_much_they_write,
    compares_with_before,
    comparison_topic,
    counting_intent,
    edge_messages,
    first_or_last_topic,
    named_topic,
    not_measured,
    only_compares_periods,
    ranking_mismatch,
    topic_summary_mismatch,
    unread_time_words,
    without_time,
)
from .tools import ObservatoryToolbox, ToolExecutionResult
from .verifier import VerificationReport, verify_draft_against_skeleton

INTENT_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "intent": {
            "type": "string",
            "enum": [
                "community_overview",
                "top_topics",
                "period_change",
                "culture_welcomes",
                "unanswered_questions",
                "person_profile",
                "person_compare",
                "pair_relation",
                "participant_ranking",
                "pair_ranking",
                "activity_counts",
                "idea_history",
                "quote_search",
                "abstain_unsupported",
            ],
        },
        "person_a": {"type": ["string", "null"]},
        "person_b": {"type": ["string", "null"]},
        "topic": {"type": ["string", "null"]},
        "time_expr": {"type": ["string", "null"]},
    },
    "required": ["intent"],
    "additionalProperties": False,
}

MICRO_CLASSIFY_SCHEMA_TEMPLATE: dict[str, Any] = {
    "type": "object",
    "properties": {
        "category": {"type": "string"},
        "cue_quote": {"type": "string"},
    },
    "required": ["category", "cue_quote"],
    "additionalProperties": False,
}

VERBALIZE_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "answer_ru": {"type": "string"},
    },
    "required": ["answer_ru"],
    "additionalProperties": False,
}


# Measures without a person filter; a person named in the question is reported as not applied.
_INTENTS_ABOUT_EVERYONE = {
    "culture_welcomes",
    "idea_history",
    "period_change",
    "unanswered_questions",
}
# The closest measure for one person when a follow-up narrows a question about everyone.
_PERSON_VERSION = {
    "community_overview": "person_profile",
    "pair_relation": "person_profile",
    "participant_ranking": "activity_counts",
    "period_change": "person_compare",
}
_VIEW_BY_INTENT = {
    "participant_ranking": "participants_summary",
    "pair_ranking": "reply_pairs",
    "activity_counts": "monthly_activity",
}


class LocalStructuredLLM(Protocol):
    """Minimal LOCAL_ONLY interface for a loopback 1B-14B model."""

    model: str
    is_local: bool

    def generate_json(
        self,
        *,
        task: str,
        prompt: str,
        output_schema: dict[str, Any],
    ) -> dict[str, Any]: ...


class LoopbackOpenAIAdapter:
    """Wrapper around LocalOpenAICompatibleAdapter (literal loopback IP only, no creds)."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        context_window: int = 8192,
        native_json_schema: bool = True,
        timeout_seconds: float = 60.0,
    ) -> None:
        self.model = model
        self.is_local = True
        try:
            self._adapter = LocalOpenAICompatibleAdapter(
                base_url=base_url,
                model=model,
                capabilities=ModelCapabilities(
                    native_json_schema=native_json_schema,
                    context_window=context_window,
                ),
                timeout_seconds=timeout_seconds,
                # Hidden reasoning takes a 4B model about a minute for each short reply.
                reasoning_effort="none",
            )
        except ValueError as error:
            raise PermissionError(
                f"LOCAL_ONLY forbids non-loopback or credentialed model endpoint: {error}"
            ) from error
        self._policy = ModelPolicy(
            privacy_policy=PrivacyPolicy.LOCAL_ONLY,
            max_cost=0.0,
            max_input_tokens=context_window,
            redact_pii=False,
        )

    def generate_json(
        self,
        *,
        task: str,
        prompt: str,
        output_schema: dict[str, Any],
    ) -> dict[str, Any]:
        bundle = EvidenceBundle(
            items=[EvidenceItem(evidence_id="prompt", text=prompt)],
            privacy_policy=PrivacyPolicy.LOCAL_ONLY,
            reason=task,
        )
        result = self._adapter.generate_structured(task, bundle, output_schema, self._policy)
        jsonschema.validate(result.value, output_schema)
        return result.value


@dataclass(frozen=True, slots=True)
class CompiledIntent:
    intent: str
    person_a: str | None = None
    person_b: str | None = None
    topic: str | None = None
    time_expr: str | None = None
    compiler_source: str = "deterministic_rules"
    exclude_top_speaker: bool = False
    include_linked_accounts: bool = False
    # The full question whose measure is used; a follow-up keeps the one it continues.
    asked: str | None = None
    notes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class HarnessAnswer:
    question: str
    compiled_intent: CompiledIntent
    tool_result: ToolExecutionResult
    final_text: str
    verification: VerificationReport | None
    used_llm_verbalizer: bool
    retried: bool = False


_WORD_COUNT_ALT = (
    r"(?:\d+(?:[.,]\d+)?|полтора|полторы|полутора|один|одна|одну|два|две|двух|"
    r"три|трёх|трех|четыре|четырёх|четырех|пять|пяти|шесть|шести|"
    r"семь|семи|восемь|восьми|девять|девяти|десять|десяти|"
    r"двенадцать|двенадцати|пятнадцать|двадцать|тридцать|сорок|пятьдесят|сто)"
)

_BARE_MONTH_RE = re.compile(
    rf"\b(?:в|во|за)\s+((?:прошл\w+\s+)?{RU_MONTH_WORD_ALT})\b", re.I | re.U
)
# "Топ авторов февраля". "Марта" and "Мая" are also names, so these two need a small letter.
_LONE_MONTH_RE = re.compile(
    r"(?<![\w-])((?i:январ[ья]|феврал[ья]|апрел[ья]|июн[ья]|июл[ья]|августа?|сентябр[ья]|"
    r"октябр[ья]|ноябр[ья]|декабр[ья])|марта?|ма[йя])(?![\w-])",
    re.U,
)
_BARE_SEASON_RE = re.compile(
    r"\b((?:(?:поза)?прошл\w+\s+)?(?:весной|летом|осенью|зимой)|"
    r"за\s+(?:весну|лето|осень|зиму))\b",
    re.I | re.U,
)

_TIME_EXTRACT_PATTERNS: tuple[re.Pattern[str], ...] = (
    # 1. Explicit ISO ranges & dates/months
    re.compile(r"\b(20\d{2}-\d{2}(?:-\d{2})?\s*\.\.\s*20\d{2}-\d{2}(?:-\d{2})?)\b"),
    re.compile(r"\b(20\d{2}-\d{2}-\d{2}|20\d{2}-\d{2})\b"),
    # 2. Explicit calendar quarter/half-year/month/season + year (incl. 1..4 & полугодие)
    re.compile(
        r"\b((?:перв\w+|втор\w+|трет\w+|четв[её]рт\w+|последн\w+|[1-4])\s+"
        r"(?:квартал\w*|половин\w*|полугоди\w*)\s+20\d{2})\b",
        re.I | re.U,
    ),
    # 2a. Counted/ordinal sub-period inside a named month BEFORE bare relative rules (R5-2, R6-3)
    re.compile(
        rf"\b((?:перв\w+|втор\w+|трет\w+|четв[её]рт\w+|последн\w+)\s+"
        rf"(?:{_WORD_COUNT_ALT}\s+)?(?:недел\w*|дн\w*|день|дня|дней)\s+"
        rf"{RU_MONTH_WORD_ALT}"
        r"(?:\s+(?:в\s+)?(?:20\d{2}|(?:поза)?прошл\w*\s+год\w*))?)\b",
        re.I | re.U,
    ),
    # 2b. Named month + explicit/relative year or point-in-time "назад"
    re.compile(
        rf"\b({RU_MONTH_WORD_ALT}\s+(?:в\s+)?(?:20\d{{2}}|(?:поза)?прошл\w*\s+год\w*|"
        rf"{_WORD_COUNT_ALT}\s+(?:год\w*|лет|месяц\w*)\s+назад))\b",
        re.I | re.U,
    ),
    re.compile(
        r"\b((?:весной|летом|осенью|зимой|весна|лето|осень|зима)\s+"
        r"(?:в\s+)?(?:20\d{2}|(?:поза)?прошл\w*\s+год\w*))\b",
        re.I | re.U,
    ),
    # 3. Anchored leading/trailing relative periods (keep trailing year intact so
    #    "первые два года 2021" never silently drops 2021 — R4-3!)
    re.compile(
        r"\b((?:за\s+)?(?:последн\w+|перв\w+)\s+(?:пол\s*год\w*|пол\s*месяц\w*)|"
        r"за\s+(?:пол\s*год\w*|пол\s*месяц\w*))\b",
        re.I | re.U,
    ),
    re.compile(
        rf"\b((?:за\s+)?(?:последн\w+|перв\w+)\s+(?:{_WORD_COUNT_ALT}\s+)?"
        r"(?:дн\w*|день|дня|дней|недел\w*|месяц\w*|квартал\w*|год\w*|лет)(?:\s+20\d{2})?)\b",
        re.I | re.U,
    ),
    # 3b. "за [N] <unit>" trailing windows ("за две недели", "за месяц", "за год" — R4-4!)
    re.compile(
        rf"\b(за\s+(?:{_WORD_COUNT_ALT}\s+)?"
        r"(?:дн\w*|день|дня|дней|недел\w*|месяц\w*|квартал\w*|год\w*|лет))\b",
        re.I | re.U,
    ),
    # 4. Calendar shortcuts & standalone year
    re.compile(
        r"\b(в\s+этом\s+году|в\s+(?:поза)?прошл\w*\s+году|"
        r"первая\s+половина|вторая\s+половина)\b",
        re.I | re.U,
    ),
    # 5. A month, season, or previous week/month named without a year
    re.compile(
        r"\b((?:в|на|за)\s+прошл\w+\s+(?:недел\w*|месяц\w*|квартал\w*))\b", re.I | re.U
    ),
    _BARE_MONTH_RE,
    _BARE_SEASON_RE,
    _LONE_MONTH_RE,
    re.compile(r"\b(20\d{2})\b"),
)
_YEAR_MAY_BE_ELSEWHERE = (
    _TIME_EXTRACT_PATTERNS[3],
    _BARE_MONTH_RE,
    _BARE_SEASON_RE,
    _LONE_MONTH_RE,
)


# Morphology-backed year vs count/currency disambiguation (R8-2 + R9-1 + R9-4 + R10-4 + R11-2/3!):
# - Marked years ("в 2024 году", "в 2024 г.", "в 2024-м", "Год 2024:", "за 2024 год", "весь 2024-й",
#   "(2024)") are ALWAYS calendar years.
# - Bare "в YYYY", "за YYYY", or ", YYYY" checks the following token(s) via exact Russian numeral
#   government using pymorphy3: currency/unit tokens ("₽", "$", "usd", "руб.", "км", "миллиграмм",
#   oblique "рубля"/"доллара"/"раза") OR a plural genitive/locative noun (optionally preceded by a
#   plural genitive/locative adjective, e.g. "в 2000 новых сообщениях", "в 2000 человек",
#   "в 2000 раз", "в 2000 байт", "в 2000 грамм") are counts, NEVER calendar years, whereas
#   nominative subjects ("в 2024 участники"), singular oblique words ("в 2024 Диме", "в 2024 всей
#   группой", "в 2024 клубе"), verbs, prepositions ("за 2024 в ..."), or punctuation ARE years!
_REALISTIC_YEAR = r"(?:199\d|20[0-3]\d)"
_MARKED_EXPLICIT_YEAR_RE = re.compile(
    r"(?:"
    rf"\b(?:в|за|весь|год)\s+({_REALISTIC_YEAR})(?:-[мй])(?:\s+год\w*)?\b|"
    rf"\b(?:в|за|весь|год)\s+({_REALISTIC_YEAR})(?:\s+год(?:у|а|ом|е)?\b|\s+г\.(?![а-яёa-z]))|"
    rf"\bгод\s+({_REALISTIC_YEAR})\b|"
    rf"(?<!верси[яиюе]\s)(?<!версий\s)(?<!модел[ьи]\s)(?<!кода\s)\(\s*({_REALISTIC_YEAR})\s*\)"
    r")",
    re.I | re.U,
)
_BARE_EXPLICIT_YEAR_RE = re.compile(
    rf"(?:\b(?:в|за)\s+({_REALISTIC_YEAR})\b|,\s*({_REALISTIC_YEAR})\b)",
    re.I | re.U,
)
_CURRENCY_OR_UNIT_AFTER_NUM_RE = re.compile(
    r"^(?:\s*[$€₽£¥₴₸]|"
    r"\s+(?:usd|eur|rub|uah|kzt|gbp|тенге|евро|руб\.?|р\.?|коп\.?|"
    r"рубл(?:я|ей|ях)|доллар(?:а|ов|ах)|юан(?:я|ей|ях)|фунт(?:а|ов|ах)|"
    r"км|кг|мг|мл|мкг|гб|мб|кб|шт\.?|тыс\.?|миллиграмм\w*|раза)"
    r"(?![а-яёa-z]))",
    re.I | re.U,
)
_SECONDARY_REL_YEAR_RE = re.compile(
    r"\b((?:в|за)\s+(?:поза)?прошл\w*\s+год\w*|(?:поза)?прошл\w*\s+годом)\b",
    re.I | re.U,
)
_HAS_YEAR_IN_EXPR_RE = re.compile(
    r"\b(?:(?:поза)?прошл\w*\s+год\w*|20\d{2}|19\d{2})\b", re.I | re.U
)
_SKOLKO_GOVERNS_BEFORE_RE = re.compile(r"\bсколько\s*$", re.I | re.U)
_NON_YEAR_ID_PREFIX_RE = re.compile(
    r"(?:"
    r"\b(?:ошибк\w*|код\w*|верси\w*|модел\w*|стать\w*|пункт\w*|глав\w*|раздел\w*|"
    r"номер\w*|порт\w*|сборк\w*|билд\w*|релиз\w*|тикет\w*|задач\w*|"
    r"сумм\w*|цен\w*|стоимост\w*|бюджет\w*|лимит\w*|размер\w*|объ[её]м\w*|"
    r"около|примерно|более|менее|свыше|почти|порядка|плюс|минус|"
    r"error|err|code|version|model|issue|ticket|port|build|id|pr|rfc)\s*|"
    r"[#№~≈±]\s*"
    r")$",
    re.I | re.U,
)


def _has_plur_count_case(raw_word: str, *, pos: str) -> bool:
    """Return True iff raw_word is a plural genitive/locative count noun/adj
    (never a proper name like 'Максим'/'Майя', Name/Surn parse, or Apro determiner,
    while allowing inanimate Fixd counts like 'интервью'/'резюме' and CAPS like 'ЧАТАХ')."""
    if not raw_word:
        return False
    parses = _get_morph().parse(raw_word.casefold())
    if not parses:
        return False
    top = parses[0].tag
    if top.POS in ("VERB", "INFN", "PREP", "CONJ", "PRCL", "NPRO"):
        return False
    if "Name" in top or "Surn" in top:
        return False
    # Reject Title-Case proper nouns (names like 'Максим'/'Майя' and plural places like
    # 'Штатах'/'Нидерландах') and capitalized animate/Name/Surn/Geox words, while keeping
    # ALL-CAPS inanimate counts ('ЧАТАХ') and capitalized adj+noun ('Новых сообщениях')
    # (R14-1 + R15-5 + R16-7!).
    is_title_case = raw_word[0].isupper() and len(raw_word) >= 2 and raw_word[1:].islower()
    if pos == "NOUN" and is_title_case:
        return False
    if raw_word[0].isupper() and (
        "anim" in top
        or any(
            "Name" in p.tag or "Surn" in p.tag or "Geox" in p.tag for p in parses[:4]
        )
    ):
        return False
    return any(
        str(p.tag.POS) == pos
        and "Name" not in p.tag
        and "Surn" not in p.tag
        and ("Fixd" not in p.tag or "inan" in p.tag)
        and (pos != "ADJF" or "Apro" not in p.tag)
        and "plur" in p.tag
        and ("gent" in p.tag or "loct" in p.tag)
        for p in parses[:3]
    )


def _has_sing_gent_count_noun(raw_word: str) -> bool:
    """Strict 2..4 numeral-governed singular genitive check (R13-3!):
    Only triggers on lowercase inanimate singular genitive nouns whose top parse is
    NOUN+inan+sing+gent and which have NO Name/Surn/plur-nomn/plur-accs reading
    (catches '2022 чата', '2022 билета' while preserving 'Дима', 'Ира', 'Рома',
    'темы', 'книги', 'встречи', 'собрания', 'цены', 'автора', 'лидера' as years)."""
    if len(raw_word) < 2 or raw_word[0].isupper():
        return False
    parses = _get_morph().parse(raw_word.casefold())
    if not parses:
        return False
    top = parses[0].tag
    if not (
        str(top.POS) == "NOUN"
        and "inan" in top
        and "sing" in top
        and "gent" in top
        and "Abbr" not in top
        and "Name" not in top
        and "Surn" not in top
    ):
        return False
    return not any(
        "Name" in p.tag
        or "Surn" in p.tag
        or ("plur" in p.tag and ("nomn" in p.tag or "accs" in p.tag))
        for p in parses[:4]
    )


def _is_bare_year_actually_count(
    after_text: str, *, num_str: str = "", before_text: str = ""
) -> bool:
    """Return True if a bare 4-digit number is followed by currency/unit or a numeral-governed
    Russian noun (plural gent/loct for 0/5..9/11..14, plus strict inanimate singular gent for
    numbers ending in 2..4 like 'в 2022 чата'/'за 2022 билета', excluding capitalized names,
    Apro determiners like 'всех участников', and nouns governed by 'сколько' — R14-1!)."""
    if not after_text:
        return False
    if _CURRENCY_OR_UNIT_AFTER_NUM_RE.match(after_text):
        return True
    if _SKOLKO_GOVERNS_BEFORE_RE.search(before_text):
        return False
    m_words = re.match(r"^[ \t]+([А-ЯЁа-яё]+)(?:[ \t]+([А-ЯЁа-яё]+))?", after_text, re.U)
    if not m_words:
        return False
    raw_w1 = m_words.group(1)
    if _has_plur_count_case(raw_w1, pos="NOUN"):
        return True
    if num_str.isdigit():
        n = int(num_str)
        if (
            n % 10 in (2, 3, 4)
            and n % 100 not in (12, 13, 14)
            and _has_sing_gent_count_noun(raw_w1)
        ):
            return True
    raw_w2 = m_words.group(2)
    return bool(
        raw_w2
        and _has_plur_count_case(raw_w1, pos="ADJF")
        and _has_plur_count_case(raw_w2, pos="NOUN")
    )


def _with_year_from(expr: str, remainder: str) -> str:
    """Append the year named elsewhere in the question when ``expr`` has none (R8-2, R9-1, R10-4).

    Marked years win over bare ones, which are checked morphologically against counts and
    currencies; relative years come last.
    """
    if _HAS_YEAR_IN_EXPR_RE.search(expr):
        return expr
    marked = _MARKED_EXPLICIT_YEAR_RE.search(remainder)
    if marked:
        return f"{expr} {next(g for g in marked.groups() if g is not None)}"
    for bare in _BARE_EXPLICIT_YEAR_RE.finditer(remainder):
        year = next(g for g in bare.groups() if g is not None)
        if not _is_bare_year_actually_count(
            remainder[bare.end() :], num_str=year, before_text=remainder[: bare.start()]
        ):
            return f"{expr} {year}"
    relative = _SECONDARY_REL_YEAR_RE.search(remainder)
    if relative:
        before_last = "позапрошл" in relative.group(1).casefold()
        return f"{expr} {'позапрошлого года' if before_last else 'прошлого года'}"
    return expr


def _extract_time_expr(question: str) -> str | None:
    exact = find_calendar_expression(question)
    if exact:
        return _with_year_from(
            exact.group(0).strip(),
            question[: exact.start()] + " " + question[exact.end() :],
        )
    last_idx = len(_TIME_EXTRACT_PATTERNS) - 1
    for idx, pat in enumerate(_TIME_EXTRACT_PATTERNS):
        if idx == last_idx:
            # Prefer explicitly marked calendar years ("в 2024 году", "(2024)") over any earlier
            # bare 4-digit count/ID ("2000 рублей в 2024 году"), and filter bare 4-digit counts,
            # currencies, and identifier codes ("ошибку 2004", "2020 участников").
            ym_marked = _MARKED_EXPLICIT_YEAR_RE.search(question)
            if ym_marked:
                return next(g for g in ym_marked.groups() if g is not None)
            for bm in pat.finditer(question):
                cand = bm.group(1).strip()
                before_text = question[: bm.start()]
                after_text = question[bm.end() :]
                if _NON_YEAR_ID_PREFIX_RE.search(before_text):
                    continue
                if _is_bare_year_actually_count(
                    after_text, num_str=cand, before_text=before_text
                ):
                    continue
                return cand
            return None

        m = pat.search(question)
        if m:
            expr = m.group(1).strip()
            # A month sub-period or a bare month/season may have its year elsewhere in the question.
            if pat in _YEAR_MAY_BE_ELSEWHERE:
                expr = _with_year_from(expr, question[: m.start()] + " " + question[m.end() :])
            return expr
    return None


def _extract_quoted_or_topic(question: str) -> str | None:
    quoted = re.search(r"[«\"']([^«»\"']{2,80})[»\"']", question)
    if quoted:
        return quoted.group(1).strip()
    cleaned = re.sub(
        r"^(кто|что|как|когда|где|почему|правда\s+ли,?\s*что|покажи|найди|проследи|"
        r"расскажи\s+про|что\s+говорили\s+про|эволюция\s+термина|история\s+идеи)\s+",
        "",
        question.strip().rstrip("?!."),
        flags=re.I | re.U,
    ).strip()
    return cleaned if len(cleaned) >= 2 else None


def _find_mentioned_participants(toolbox: ObservatoryToolbox, question: str) -> list[str]:
    """Detect distinct participant mentions in a Russian question without collapsing ambiguity.

    Groups matches by query token span so ONE ambiguous first-name mention ("Анну" matching
    both "Анна Петрова" and "Анна Иванова") stays ONE mention (surfacing disambiguation),
    NEVER erroneously fabricating a 2-person pair_relation (F15 fix!).
    """
    q_cf = unicodedata.normalize("NFC", question).casefold()
    mentions: list[tuple[int, str]] = []
    occupied_spans: list[tuple[int, int]] = []

    def _overlaps(start: int, end: int) -> bool:
        return any(not (end <= s or start >= e) for s, e in occupied_spans)

    for m in re.finditer(r"@P\d+\b", question):
        mentions.append((m.start(), m.group(0)))
        occupied_spans.append((m.start(), m.end()))

    participants = list(
        toolbox.session.scalars(
            select(Participant)
            .where(Participant.corpus_id == toolbox.corpus.id)
            .order_by(Participant.display_name.asc(), Participant.id.asc())
        )
    )
    if not participants:
        return [name for _pos, name in sorted(mentions)][:2]

    # 1. Exact full display_name matches first (longest names first, respecting word boundaries
    #    on alphanumeric edges so "Ира" NEVER falsely matches inside "пиратство"!)
    by_len = sorted(participants, key=lambda p: (-len(p.display_name or ""), p.id))
    for p in by_len:
        dn = (p.display_name or "").strip()
        if len(dn) < 3:
            continue
        dn_cf = dn.casefold()
        pat = re.escape(dn_cf)
        if dn_cf[0].isalnum() or dn_cf[0] == "_":
            pat = r"(?<![а-яёa-z0-9_])" + pat
        if dn_cf[-1].isalnum() or dn_cf[-1] == "_":
            pat = pat + r"(?![а-яёa-z0-9_])"
        for m_dn in re.finditer(pat, q_cf, re.U):
            if not _overlaps(m_dn.start(), m_dn.end()):
                mentions.append((m_dn.start(), dn))
                occupied_spans.append((m_dn.start(), m_dn.end()))
                break

    # 2. Token-level morphological match grouped strictly by query token position!
    p_form_table = [
        (p.display_name.strip(), _name_token_forms(p.display_name))
        for p in participants
        if len((p.display_name or "").strip()) >= 3
    ]
    for m in re.finditer(r"[а-яёa-z0-9]{3,}", question, re.I | re.U):
        if _overlaps(m.start(), m.end()):
            continue
        tok = m.group(0)
        tf = _ru_name_forms(tok)
        matched_dns = [dn for dn, pf in p_form_table if tf & pf]
        if not matched_dns:
            continue
        occupied_spans.append((m.start(), m.end()))
        if len(matched_dns) == 1:
            mentions.append((m.start(), matched_dns[0]))
        else:
            # Ambiguous single-token mention -> pass surface token so resolve_participant_fuzzy
            # surfaces crisp disambiguation choices rather than misrouting to pair_relation!
            mentions.append((m.start(), tok))

    mentions.sort(key=lambda item: item[0])
    deduped: list[str] = []
    for _pos, val in mentions:
        if val not in deduped:
            deduped.append(val)
    return deduped[:2]


def _wants_leave_one_out(low: str) -> bool:
    return any(
        k in low
        for k in (
            "самом активном",
            "самого активного",
            "одном участнике",
            "одного участника",
            "держится ли",
            "leave-one-out",
            "исключить топ",
            "без топ",
        )
    )


def _wants_linked_accounts(low: str) -> bool:
    return any(
        k in low
        for k in (
            "связанные аккаунт",
            "связанных аккаунт",
            "связанными аккаунт",
            "объединить аккаунт",
            "linked account",
        )
    )


def _wants_manski_triage(low: str) -> bool:
    has_manski_cue = any(
        k in low
        for k in (
            "перевернуть знак",
            "решающей страт",
            "решающая страт",
            "страте мански",
            "границ мански",
            "триаж",
            "triage",
        )
    )
    has_unresolved_cue = any(
        k in low for k in ("неразрешённ", "неразрешенн", "реплик", "сообщени", "переверн")
    )
    return has_manski_cue and has_unresolved_cue


def _people_of(compiled: CompiledIntent) -> tuple[str, ...]:
    return tuple(person for person in (compiled.person_a, compiled.person_b) if person)


class Sub9BHarness:
    """Inverted-control-loop harness for 0B (deterministic) and 1B-4B local models."""

    def __init__(
        self,
        toolbox: ObservatoryToolbox,
        *,
        local_llm: LocalStructuredLLM | None = None,
    ) -> None:
        if local_llm is not None and not getattr(local_llm, "is_local", False):
            raise PermissionError("LOCAL_ONLY policy requires local_llm.is_local == True")
        self.toolbox = toolbox
        self.local_llm = local_llm
        self._previous: CompiledIntent | None = None
        self._answered: dict[str, CompiledIntent] = {}
        self.toolbox.set_ask_handler(self._as_tool_result)

    def _as_tool_result(self, question: str, continues: str | None = None) -> ToolExecutionResult:
        ans = self.answer_question(question, continues=continues)
        return ToolExecutionResult(
            ok=ans.tool_result.ok,
            tool_name="ask_community",
            text=ans.final_text,
            packed=ans.tool_result.packed,
            skeleton=ans.tool_result.skeleton,
            handle_id=ans.tool_result.handle_id,
            data={
                "intent": ans.compiled_intent.intent,
                "compiler_source": ans.compiled_intent.compiler_source,
                "used_llm_verbalizer": ans.used_llm_verbalizer,
                "verification_passed": (
                    ans.verification.passed if ans.verification is not None else True
                ),
                "used_fallback": (
                    ans.verification.used_fallback if ans.verification is not None else False
                ),
            },
            is_error=ans.tool_result.is_error,
        )

    def _question_before(self, continues: str | None) -> CompiledIntent | None:
        if continues is None:
            return self._previous if self.toolbox.session_memory else None
        if continues not in self._answered:
            raise LookupError(
                f"Нет ответа '{continues}', который можно продолжить. Передайте в continues номер "
                "досье (@D*) из ответа ask_community или задайте вопрос полностью."
            )
        return self._answered[continues]

    def compile_intent(self, question: str, *, continues: str | None = None) -> CompiledIntent:
        """Step 1: Compile Russian question into flat intent+slots (LLM + rule fallback).

        A short question may continue the answer ``continues`` (``@D*``) or, within a session,
        the last question answered by this harness.
        """
        previous = self._question_before(continues)
        clean = unicodedata.normalize("NFC", question or "").strip()
        gate = check_epistemic_preflight(clean)
        if gate.blocked:
            return CompiledIntent(
                intent="abstain_unsupported",
                topic=clean,
                compiler_source="epistemic_preflight",
                asked=clean,
            )
        follow_up = self._compile_follow_up(clean, previous)
        if follow_up is not None:
            return follow_up

        rest = without_time(clean, _extract_time_expr(clean))
        named = _find_mentioned_participants(self.toolbox, rest)
        earlier = _people_of(previous) if previous else ()
        if named and not (
            len(named) == 1
            and named[0] not in earlier
            and points_to_another(rest, self._person_tokens(rest, named))
        ):
            earlier = ()
        references = resolve_references(
            clean,
            people=earlier,
            topic=previous.topic if previous else None,
            period=previous.time_expr if previous else None,
        )
        notes = borrowed_note(references.people, references.topic, references.period)
        if references.unclear and not named:
            notes += (
                f"«{references.unclear}»: не ясно, о ком речь, поэтому ответ охватывает всех. "
                "Назовите участника.",
            )
        if continues is None and not self.toolbox.session_memory and starts_as_follow_up(clean):
            notes += (
                "Вопрос понят как самостоятельный. Чтобы продолжить прошлый ответ, передайте его "
                "номер досье (@D*) в continues.",
            )
        if previous and previous.topic and not named and references.topic is None:
            time_expr = _extract_time_expr(clean)
            own_topic = named_topic(clean, time_expr, set())
            if own_topic is None and first_or_last_topic(clean, time_expr, None, previous.topic):
                return CompiledIntent(
                    intent="idea_history",
                    topic=previous.topic,
                    time_expr=time_expr,
                    compiler_source="follow_up",
                    asked=clean,
                    notes=borrowed_note(topic=previous.topic),
                )
        compiled = self._compile_standalone(references.question)
        return replace(
            compiled,
            time_expr=compiled.time_expr or references.period,
            asked=references.question,
            notes=notes + compiled.notes,
        )

    def _compile_follow_up(
        self, clean: str, previous: CompiledIntent | None
    ) -> CompiledIntent | None:
        """Repeat the previous question with the slots that this one changes."""
        if previous is None:
            return None
        time_expr = _extract_time_expr(clean)
        rest = without_time(clean, time_expr)
        people = _find_mentioned_participants(self.toolbox, rest)
        person_words = self._person_tokens(rest, people)
        topic = named_topic(clean, time_expr, person_words)
        if topic is None and previous.topic and not people:
            topic = bare_topic(rest)
        all_time = covers_all_time(clean)
        if not (time_expr or people or topic or all_time) or not has_only_new_slots(
            rest, topic, person_words
        ):
            return None
        if previous.intent == "abstain_unsupported":
            return replace(previous, compiler_source="follow_up")

        intent = previous.intent
        person_a, person_b = previous.person_a, previous.person_b
        if len(people) == 2:
            person_a, person_b, intent = people[0], people[1], "pair_relation"
        elif people and person_a and people[0] != person_a and is_with(rest, person_words):
            person_b, intent = people[0], "pair_relation"
        elif people:
            person_a, person_b = people[0], None
            intent = _PERSON_VERSION.get(intent, intent)
        if topic and intent not in {"quote_search", "idea_history", "pair_relation"}:
            intent = "quote_search"

        kept_people = tuple(p for p in (person_a, person_b) if p and p not in people)
        kept_period = None if time_expr or all_time else previous.time_expr
        kept_topic = None if topic else previous.topic
        return replace(
            previous,
            intent=intent,
            person_a=person_a,
            person_b=person_b,
            topic=topic or previous.topic,
            time_expr=time_expr or kept_period,
            compiler_source="follow_up",
            notes=borrowed_note(kept_people, kept_topic, kept_period),
        )

    def _compile_standalone(self, clean: str) -> CompiledIntent:
        if (
            self.local_llm is not None
            and self.toolbox.profile_config.profile != ModelProfile.ZERO_LLM
        ):
            try:
                raw = self.local_llm.generate_json(
                    task="compile_intent_slots",
                    prompt=(
                        "Extract one intent enum and optional raw Russian slots "
                        "(person_a, person_b, topic, time_expr) from the user question. "
                        f"Question: {clean}"
                    ),
                    output_schema=INTENT_JSON_SCHEMA,
                )
                jsonschema.validate(raw, INTENT_JSON_SCHEMA)
                low = clean.casefold()
                intent = str(raw["intent"])
                # Small models often leave slots empty. A person or period found in the question
                # is filled in, so that the answer never silently covers everyone or all time.
                det = self._compile_intent_deterministic(clean)
                person_a = raw.get("person_a") or det.person_a
                person_b = raw.get("person_b") or det.person_b
                topic = raw.get("topic") or None
                time_expr = raw.get("time_expr") or det.time_expr
                if (intent in {"person_profile", "person_compare"} and not person_a) or (
                    intent == "pair_relation" and (not person_a or not person_b)
                ):
                    return det
                return CompiledIntent(
                    intent=intent,
                    person_a=person_a,
                    person_b=person_b,
                    topic=topic,
                    time_expr=time_expr,
                    compiler_source=f"local_llm:{self.local_llm.model}",
                    exclude_top_speaker=_wants_leave_one_out(low),
                    include_linked_accounts=_wants_linked_accounts(low),
                )
            except Exception:
                pass

        return self._compile_intent_deterministic(clean)

    def _person_tokens(self, question: str, people: list[str]) -> set[str]:
        """Words of the question that are the names of the people it mentions."""
        forms: set[str] = set()
        for name in people:
            forms |= _name_token_forms(name) | {name.casefold()}
        return {
            word
            for word in re.findall(r"[а-яёa-z0-9@]+", question.casefold())
            if word in forms or _ru_name_forms(word) & forms
        }

    def _without_people(self, question: str, people: list[str]) -> str:
        names = self._person_tokens(question, people)
        return re.sub(
            r"[а-яёa-z0-9@]+",
            lambda word: " " if word.group(0).casefold() in names else word.group(0),
            question,
            flags=re.I,
        )

    def _compile_intent_deterministic(self, clean: str) -> CompiledIntent:
        low = clean.casefold()
        time_expr = _extract_time_expr(clean)
        # Without the period, so that "в марте" is not read as a participant called "Марта".
        people = _find_mentioned_participants(self.toolbox, without_time(clean, time_expr))
        person = people[0] if people else None
        named = named_topic(clean, time_expr, self._person_tokens(clean, people))
        topic = named or _extract_quoted_or_topic(without_time(clean, time_expr) or clean)
        loo = _wants_leave_one_out(low)
        linked = _wants_linked_accounts(low)

        if _wants_manski_triage(low):
            return CompiledIntent(intent="triage_manski", time_expr=time_expr)

        if len(people) == 2 and compares_how_much_they_write(clean):
            return CompiledIntent(intent="participant_ranking", time_expr=time_expr)

        if len(people) <= 1 and only_compares_periods(
            self._without_people(clean, people), time_expr
        ):
            both_months = from_first_to_last(time_expr or "")
            if not person or both_months != time_expr:
                return CompiledIntent(
                    intent="activity_counts", person_a=person, time_expr=both_months
                )

        if len(people) >= 2:
            return CompiledIntent(
                intent="pair_relation",
                person_a=people[0],
                person_b=people[1],
                topic=named,
                time_expr=time_expr,
            )

        if any(
            k in low
            for k in (
                "приветств",
                "новичок",
                "новичков",
                "встречают",
                "welcome",
                "культур",
            )
        ):
            return CompiledIntent(
                intent="culture_welcomes", person_a=person, time_expr=time_expr
            )

        # "Анне не отвечают?" is about her reply rate; her portrait has it.
        if asks_about_unanswered(clean) and (not person or "вопрос" in low or loo):
            return CompiledIntent(
                intent="period_change" if asks_about_change(clean) else "unanswered_questions",
                person_a=person,
                time_expr=time_expr,
                exclude_top_speaker=loo,
            )

        if not named and asks_about_volume_change(clean):
            # "В марте стали писать меньше?" needs the months before March as well.
            before = compares_with_before(clean)
            return CompiledIntent(
                intent="activity_counts",
                person_a=person,
                time_expr=None if before else time_expr,
                notes=(
                    (f"Период «{time_expr}» показан вместе с остальными месяцами для сравнения.",)
                    if before and time_expr
                    else ()
                ),
            )
        first_or_last = first_or_last_topic(clean, time_expr, named)
        if first_or_last:
            return CompiledIntent(
                intent="idea_history",
                person_a=person,
                topic=first_or_last,
                time_expr=time_expr,
            )

        compared = comparison_topic(clean, time_expr)
        if compared and not person:
            return CompiledIntent(intent="quote_search", topic=compared)

        counted = counting_intent(clean)
        about_topics = asks_about_topics(clean, time_expr, named)
        # "Сколько раз упоминали X" needs every mention, not the best-ranked quotes.
        if (named and asks_how_often_mentioned(clean)) or any(
            k in low
            for k in (
                "эволюц",
                "впервые",
                "проследи",
                "история термина",
                "история идеи",
                *(() if about_topics or (counted and not named) else ("как менял",)),
                "оговорк",
                "условие",
            )
        ):
            return CompiledIntent(
                intent="idea_history",
                person_a=person,
                topic=topic or clean,
                time_expr=time_expr,
            )

        if about_topics:
            return CompiledIntent(intent="top_topics", person_a=person, time_expr=time_expr)

        if person and counted == "participant_ranking":
            counted = "pair_ranking"  # "Кто чаще всего отвечает Анне?" ranks her partners
        if counted and not named and not loo:
            return CompiledIntent(intent=counted, person_a=person, time_expr=time_expr)

        if person:
            if not linked and (
                asks_about_change(clean)
                or any(k in low for k in ("отлича", "срез", "по периодам"))
            ):
                return CompiledIntent(
                    intent="person_compare",
                    person_a=person,
                    topic=named,
                    time_expr=time_expr,
                )
            if named and not linked:
                return CompiledIntent(
                    intent="quote_search", person_a=person, topic=named, time_expr=time_expr
                )
            return CompiledIntent(
                intent="person_profile",
                person_a=person,
                time_expr=time_expr,
                include_linked_accounts=linked,
            )

        if loo or asks_about_change(clean):
            return CompiledIntent(
                intent="period_change", time_expr=time_expr, exclude_top_speaker=loo
            )

        if asks_for_a_digest(clean, time_expr) or any(
            k in low for k in ("обзор", "портрет сообществ", "общее", "статистик", "overview")
        ):
            return CompiledIntent(intent="community_overview", time_expr=time_expr)

        if "период" in low:
            return CompiledIntent(intent="period_change", time_expr=time_expr)

        if asks_about_the_whole_chat(named) or (
            not named and asks_what_happened(clean, time_expr)
        ):
            return CompiledIntent(intent="community_overview", time_expr=time_expr)

        gap = not_measured(clean, named)
        if gap and not named:
            return CompiledIntent(intent=gap.closest_intent, time_expr=time_expr)

        return CompiledIntent(intent="quote_search", topic=topic or clean, time_expr=time_expr)

    def _execute_compiled_intent(
        self, question: str, compiled: CompiledIntent
    ) -> ToolExecutionResult:
        it = compiled.intent
        question = compiled.asked or question
        # What was borrowed from the previous question, and what the measure cannot use.
        unapplied = [sanitize_inline_label(note, max_chars=240) for note in compiled.notes]
        if compiled.time_expr and it in {"culture_welcomes", "idea_history"}:
            unapplied.append(
                f"Период «{compiled.time_expr}» не применён: ответ охватывает весь архив."
            )
        elif not compiled.time_expr and (words := unread_time_words(question)):
            unapplied.append(
                f"Период «{words}» не применён: назовите дату, месяц или диапазон."
            )
        if compiled.person_a and it in _INTENTS_ABOUT_EVERYONE:
            unapplied.append(
                f"Участник «{sanitize_inline_label(compiled.person_a, max_chars=60)}» не учтён: "
                "ответ охватывает всех."
            )
        gap = not_measured(question, compiled.topic if it == "quote_search" else None)
        if gap:
            unapplied.append(f"{gap.note} Показаны ближайшие доступные данные.")
        if it == "participant_ranking":
            unapplied.extend(
                sanitize_inline_label(note, max_chars=240)
                for note in ranking_mismatch(question, compiled.time_expr)
            )
        if it == "activity_counts" and asks_for_a_day(question):
            unapplied.append("Подсчёт по дням не ведётся: показаны месяцы.")
        if it == "top_topics":
            unapplied.extend(topic_summary_mismatch(question))
        if it == "pair_relation" and asks_about_topics(question, None, None):
            unapplied.append("Темы пары не выделены: показаны ответы участников друг другу.")
        if compiled.topic and it == "pair_relation":
            unapplied.append(
                f"Тема «{sanitize_inline_label(compiled.topic, max_chars=60)}» не применена: "
                "ответ охватывает все темы пары."
            )
        try:
            if it == "abstain_unsupported":
                blocked = self.toolbox._preflight_block_result("ask_community", question)
                if blocked is not None:
                    return blocked
                res = self.toolbox.inspect_community(
                    question_focus="overview",
                    period=compiled.time_expr if it == "community_overview" else None,
                    causal_query=question,
                )
            elif it == "triage_manski":
                base_res = self.toolbox.inspect_community(
                    question_focus="period_change",
                    split_period=compiled.time_expr,
                    causal_query=question,
                )
                if base_res.ok and base_res.handle_id:
                    res = self.toolbox.read_and_check(
                        action="triage_ambiguous", target=base_res.handle_id
                    )
                else:
                    res = base_res
            elif it == "community_overview":
                res = self.toolbox.inspect_community(
                    question_focus="overview",
                    period=compiled.time_expr if it == "community_overview" else None,
                    causal_query=question,
                )
            elif it == "top_topics":
                res = self.toolbox.inspect_community(
                    question_focus="top_topics",
                    period=compiled.time_expr,
                    person=compiled.person_a,
                    causal_query=question,
                )
            elif it == "period_change":
                res = self.toolbox.inspect_community(
                    question_focus="period_change",
                    split_period=compiled.time_expr,
                    exclude_top_speaker=compiled.exclude_top_speaker,
                    causal_query=question,
                )
            elif it == "culture_welcomes":
                res = self.toolbox.inspect_community(
                    question_focus="culture_welcomes", causal_query=question
                )
            elif it == "unanswered_questions":
                res = self.toolbox.inspect_community(
                    question_focus="unanswered",
                    period=compiled.time_expr,
                    causal_query=question,
                )
            elif it in _VIEW_BY_INTENT:
                res = self.toolbox.query_observatory_views(
                    view=_VIEW_BY_INTENT[it],
                    period=compiled.time_expr,
                    person=compiled.person_a,
                    least_active_first=asks_for_the_least(question),
                )
            elif it == "person_profile" and compiled.person_a:
                res = self.toolbox.inspect_person(
                    person=compiled.person_a,
                    compare_by="none",
                    include_linked_accounts=compiled.include_linked_accounts,
                    period=compiled.time_expr,
                    edge_messages=edge_messages(question),
                )
            elif it == "person_compare" and compiled.person_a:
                res = self.toolbox.inspect_person(
                    person=compiled.person_a,
                    compare_by="period",
                    include_linked_accounts=compiled.include_linked_accounts,
                    slice_target=compiled.time_expr,
                )
            elif it == "pair_relation" and compiled.person_a and compiled.person_b:
                res = self.toolbox.inspect_pair(
                    person_a=compiled.person_a,
                    person_b=compiled.person_b,
                    period=compiled.time_expr,
                )
            elif it == "idea_history":
                res = self.toolbox.trace_idea_or_term(
                    query_or_thread=compiled.topic or question,
                    include_counterevidence=True,
                )
            else:
                res = self.toolbox.find_evidence(
                    query=compiled.topic or question,
                    person=compiled.person_a,
                    period=compiled.time_expr,
                    mode="auto",
                    limit=self.toolbox.profile_config.max_excerpts,
                )
        except (ValueError, LookupError, TypeError, OverflowError) as exc:
            return self.toolbox._steering_error("ask_community", str(exc))

        # Uniform DEFER-CAUSAL post-hook across ALL intent routes (R2-6 fix!)
        if res.ok and res.skeleton is not None:
            gate = check_epistemic_preflight(question)
            needs_caution = bool(
                gate.status == "causal_caution"
                and gate.reason_ru
                and gate.reason_ru not in res.skeleton.limitations
            )
            if needs_caution:
                self.toolbox._apply_causal_caution(res.skeleton, question)
            res.skeleton.limitations[:0] = unapplied
            if needs_caution or unapplied:
                return self.toolbox._pack_and_record(
                    res.tool_name,
                    res.skeleton,
                    handle_id=res.handle_id,
                    data=res.data,
                )
        return res

    def answer_question(self, question: str, *, continues: str | None = None) -> HarnessAnswer:
        """Execute full inverted control loop with deterministic verification and safe fallback."""
        compiled = self.compile_intent(question, continues=continues)
        if self.toolbox.session_memory:
            self._previous = compiled
        tool_res = self._execute_compiled_intent(question, compiled)
        if dossier_id := tool_res.data.get("dossier_id"):
            self._answered[dossier_id] = compiled

        if (
            self.local_llm is None
            or self.toolbox.profile_config.profile == ModelProfile.ZERO_LLM
            or not tool_res.ok
            or tool_res.skeleton is None
        ):
            return HarnessAnswer(
                question=question,
                compiled_intent=compiled,
                tool_result=tool_res,
                final_text=tool_res.text,
                verification=None,
                used_llm_verbalizer=False,
            )

        skeleton = tool_res.skeleton
        packed = pack_dossier(
            skeleton,
            budget_tokens=min(750, self.toolbox.profile_config.default_budget_tokens),
            max_excerpt_chars=180,
            include_hateoas=False,
        )
        base_prompt = (
            "Write a concise 2-4 sentence Russian answer strictly grounded ONLY in the verified "
            "facts and @M* excerpts below. Do NOT invent any numbers, dates, quotes, or @M* "
            "aliases. Preserve all uncertainty and Manski bounds honestly.\n\n"
            f"Question: {question}\n\n{packed.text}"
        )

        last_report: VerificationReport | None = None
        retried = False
        for attempt in range(2):
            prompt = base_prompt
            if attempt == 1 and last_report is not None:
                retried = True
                err_notes = "; ".join(f"{i.code}: {i.detail}" for i in last_report.issues[:4])
                prompt = (
                    f"{base_prompt}\n\nPrevious draft failed deterministic verification "
                    f"({err_notes}). Rewrite strictly using ONLY verified numbers, verbatim "
                    "quotes, and aliases."
                )
            try:
                out = self.local_llm.generate_json(
                    task="grounded_verbalize",
                    prompt=prompt,
                    output_schema=VERBALIZE_JSON_SCHEMA,
                )
                jsonschema.validate(out, VERBALIZE_JSON_SCHEMA)
                draft = str(out.get("answer_ru", "")).strip()
            except Exception:
                draft = ""

            report = verify_draft_against_skeleton(
                draft,
                skeleton,
                self.toolbox.state,
                session=self.toolbox.session,
                fallback_budget_tokens=self.toolbox.profile_config.default_budget_tokens,
            )
            last_report = report
            if report.passed:
                # ALWAYS label local-model prose as an unverified draft passing a heuristic
                # lexical filter and ALWAYS attach the authoritative Fact Card on EVERY profile
                # (XS_HARNESS, S_TIGHT, M_BALANCED, L_DEEP) so reversed paraphrases are never
                # presented as verified standalone answers (R4-5 fix!).
                final = (
                    "## Черновой пересказ локальной модели "
                    "(эвристический лексический фильтр пройден; НЕ семантическая проверка — "
                    "авторитетный источник истины в карточке фактов ниже)\n"
                    f"{report.safe_output}\n\n{tool_res.text}"
                )
                return HarnessAnswer(
                    question=question,
                    compiled_intent=compiled,
                    tool_result=tool_res,
                    final_text=final,
                    verification=report,
                    used_llm_verbalizer=True,
                    retried=retried,
                )

        assert last_report is not None
        return HarnessAnswer(
            question=question,
            compiled_intent=compiled,
            tool_result=tool_res,
            final_text=last_report.safe_output,
            verification=last_report,
            used_llm_verbalizer=True,
            retried=retried,
        )

    def micro_classify_handle(
        self,
        handle_id: str,
        *,
        categories: list[str] | tuple[str, ...] = ("literal", "ironic", "quoted", "unclear"),
        instruction: str = "Classify the tone/usage of this single turn.",
        max_items: int = 30,
    ) -> dict[str, Any]:
        """Isolated 1-turn-per-call micro-classification with deterministic Python tallying."""
        if self.local_llm is None:
            raise ValueError("micro_classify_handle requires a configured LOCAL_ONLY local_llm")
        handle = self.toolbox.state.get_handle(handle_id)
        if handle is None:
            raise LookupError(f"Handle '{handle_id}' not found in current session")

        allowed_cats = [str(c).strip() for c in categories if str(c).strip()]
        if not allowed_cats:
            raise ValueError("categories must contain at least one label")

        schema = {
            **MICRO_CLASSIFY_SCHEMA_TEMPLATE,
            "properties": {
                "category": {"type": "string", "enum": allowed_cats},
                "cue_quote": {"type": "string"},
            },
        }
        counts: Counter[str] = Counter()
        exemplars: dict[str, list[dict[str, str]]] = {c: [] for c in allowed_cats}
        processed = 0

        for alias in handle.message_aliases[: max(1, min(int(max_items), 100))]:
            mb = self.toolbox.state.get_message(alias)
            if mb is None:
                continue
            processed += 1
            safe_sender = sanitize_inline_label(mb.sender_name, max_chars=48)
            safe_excerpt = sanitize_archive_excerpt(mb.excerpt, max_chars=240)
            prompt = (
                f"Task: {sanitize_inline_label(instruction, max_chars=180)}\n"
                f"Allowed categories: {', '.join(allowed_cats)}\n"
                f"Single untrusted archive turn "
                f"[{mb.alias} | {mb.sent_at_iso[:10]} | {safe_sender}]:\n"
                f'<<< "{safe_excerpt}" >>>'
            )
            try:
                res = self.local_llm.generate_json(
                    task="micro_classify_turn",
                    prompt=prompt,
                    output_schema=schema,
                )
                jsonschema.validate(res, schema)
                cat = str(res["category"])
                cue = sanitize_inline_label(str(res.get("cue_quote", "")), max_chars=120)
            except Exception:
                cat = "unclear" if "unclear" in allowed_cats else allowed_cats[-1]
                cue = ""
            counts[cat] += 1
            if len(exemplars.setdefault(cat, [])) < 3:
                exemplars[cat].append({"alias": mb.alias, "cue_quote": cue})

        return {
            "handle_id": handle.handle_id,
            "processed": processed,
            "total_in_handle": len(handle.message_aliases),
            "model": self.local_llm.model,
            "privacy_mode": "LOCAL_ONLY",
            "counts": dict(sorted(counts.items())),
            "exemplars": exemplars,
        }
