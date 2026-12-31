"""Adaptive scale-ladder profiles, TSCG schema compilation, and epistemic preflight gates.

Supports models from 0B (no LLM) through XS_HARNESS (1B-4B), S_TIGHT (7B-14B),
M_BALANCED (24B-32B), and L_DEEP (70B+) across 4k-128k+ context windows while enforcing
Hetaira's non-negotiable LOCAL_ONLY, DEFER-LLM, DEFER-CAUSAL, and gated-composite invariants.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal


class ModelProfile(StrEnum):
    ZERO_LLM = "zero_llm"
    XS_HARNESS = "xs_harness"
    S_TIGHT = "s_tight"
    M_BALANCED = "m_balanced"
    L_DEEP = "l_deep"


@dataclass(frozen=True, slots=True)
class ProfileConfig:
    profile: ModelProfile
    context_tokens: int
    default_budget_tokens: int
    max_tool_count: int
    max_excerpts: int
    max_excerpt_chars: int
    output_format: Literal["fact_card", "lean_markdown", "compact_json"]
    include_hateoas: bool
    allow_handle_algebra: bool
    allow_typed_views: bool
    split_render_fact_card: bool
    require_return_shape_hints: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "profile": self.profile.value,
            "context_tokens": self.context_tokens,
            "default_budget_tokens": self.default_budget_tokens,
            "max_tool_count": self.max_tool_count,
            "max_excerpts": self.max_excerpts,
            "max_excerpt_chars": self.max_excerpt_chars,
            "output_format": self.output_format,
            "include_hateoas": self.include_hateoas,
            "allow_handle_algebra": self.allow_handle_algebra,
            "allow_typed_views": self.allow_typed_views,
            "split_render_fact_card": self.split_render_fact_card,
            "require_return_shape_hints": self.require_return_shape_hints,
        }


def resolve_profile(
    profile: str | ModelProfile | None = None,
    *,
    context_tokens: int = 8192,
    model_params_billions: float | None = None,
) -> ProfileConfig:
    """Resolve an adaptive ProfileConfig from explicit tier or model parameter size + context."""
    ctx = max(2048, min(int(context_tokens), 262_144))

    if profile is None or str(profile).strip().lower() == "auto":
        if model_params_billions is None:
            resolved = ModelProfile.S_TIGHT
        elif model_params_billions <= 0:
            resolved = ModelProfile.ZERO_LLM
        elif model_params_billions < 7.0:
            resolved = ModelProfile.XS_HARNESS
        elif model_params_billions < 18.0:
            resolved = ModelProfile.S_TIGHT
        elif model_params_billions < 45.0:
            resolved = ModelProfile.M_BALANCED
        else:
            resolved = ModelProfile.L_DEEP
    elif isinstance(profile, ModelProfile):
        resolved = profile
    else:
        normalized = str(profile).strip().lower()
        try:
            resolved = ModelProfile(normalized)
        except ValueError as error:
            valid = ", ".join(p.value for p in ModelProfile)
            raise ValueError(
                f"Unsupported profile '{profile}'. Expected one of: {valid}"
            ) from error

    if resolved == ModelProfile.ZERO_LLM:
        return ProfileConfig(
            profile=resolved,
            context_tokens=ctx,
            default_budget_tokens=min(1200, max(650, ctx // 6)),
            max_tool_count=0,
            max_excerpts=5,
            max_excerpt_chars=240,
            output_format="fact_card",
            include_hateoas=False,
            allow_handle_algebra=False,
            allow_typed_views=False,
            split_render_fact_card=True,
            require_return_shape_hints=False,
        )

    if resolved == ModelProfile.XS_HARNESS:
        return ProfileConfig(
            profile=resolved,
            context_tokens=ctx,
            default_budget_tokens=min(750, max(450, ctx // 6)),
            max_tool_count=2,
            max_excerpts=4,
            max_excerpt_chars=180,
            output_format="fact_card",
            include_hateoas=True,
            allow_handle_algebra=False,
            allow_typed_views=False,
            split_render_fact_card=True,
            require_return_shape_hints=False,
        )

    if resolved == ModelProfile.S_TIGHT:
        return ProfileConfig(
            profile=resolved,
            context_tokens=ctx,
            default_budget_tokens=min(1400, max(750, ctx // 6)),
            max_tool_count=6,
            max_excerpts=6,
            max_excerpt_chars=220,
            output_format="lean_markdown",
            include_hateoas=True,
            allow_handle_algebra=False,
            allow_typed_views=False,
            split_render_fact_card=False,
            require_return_shape_hints=True,
        )

    if resolved == ModelProfile.M_BALANCED:
        return ProfileConfig(
            profile=resolved,
            context_tokens=ctx,
            default_budget_tokens=min(4500, max(1600, ctx // 5)),
            max_tool_count=8,
            max_excerpts=10,
            max_excerpt_chars=300,
            output_format="lean_markdown",
            include_hateoas=True,
            allow_handle_algebra=True,
            allow_typed_views=True,
            split_render_fact_card=False,
            require_return_shape_hints=True,
        )

    return ProfileConfig(
        profile=resolved,
        context_tokens=ctx,
        default_budget_tokens=min(16_000, max(4000, ctx // 5)),
        max_tool_count=9,
        max_excerpts=18,
        max_excerpt_chars=420,
        output_format="lean_markdown",
        include_hateoas=True,
        allow_handle_algebra=True,
        allow_typed_views=True,
        split_render_fact_card=False,
        require_return_shape_hints=True,
    )


def compile_compact_tool_catalog(
    tool_definitions: list[dict[str, Any]],
    *,
    return_shapes: dict[str, str] | None = None,
) -> str:
    """Compile JSON Schema tool definitions into TSCG-style compact structured text."""
    lines: list[str] = [
        "# Hetaira Compact Tool Catalog (TSCG)",
        "Rules: Use short aliases (@P1/@M1/@H1/@T1), never invent UUIDs or numbers.",
    ]
    shapes = return_shapes or {}
    for tool in tool_definitions:
        name = str(tool.get("name", ""))
        desc = " ".join(str(tool.get("description", "")).split())
        schema = tool.get("inputSchema") or {}
        props = schema.get("properties") or {}
        required = set(schema.get("required") or [])
        arg_parts: list[str] = []
        for param_name, spec in props.items():
            if not isinstance(spec, dict):
                continue
            raw_type = spec.get("type", "string")
            enum_vals = spec.get("enum")
            if isinstance(enum_vals, list) and enum_vals:
                type_str = "|".join(str(v) for v in enum_vals)
            else:
                type_str = str(raw_type)
            default_val = spec.get("default")
            suffix = "" if param_name in required else "?"
            if default_val is not None and param_name not in required:
                arg_parts.append(f"{param_name}{suffix}:{type_str}={default_val}")
            else:
                arg_parts.append(f"{param_name}{suffix}:{type_str}")
        signature = f"- {name}({', '.join(arg_parts)})"
        if desc:
            signature += f" — {desc}"
        lines.append(signature)
        shape = shapes.get(name)
        if shape:
            lines.append(f"  returns: {shape}")
    return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class EpistemicGateDecision:
    status: Literal["allowed", "deferred_composite", "causal_caution"]
    policy_code: str | None
    reason_ru: str | None
    descriptive_alternatives: tuple[str, ...] = ()

    @property
    def blocked(self) -> bool:
        return self.status == "deferred_composite"


# Strip ONLY quoted literal terms explicitly introduced by lexical-lookup cues
# ("слово «коалиция»", "термин «власть»") so literal quote searches work while
# "Кто «самый токсичный» участник?" and "Составь «рейтинг токсичности» участников"
# are STILL blocked by DEFER-COMPOSITE (R3-3 fix!).
_LEXICAL_QUOTED_TERM_RE = re.compile(
    r"\b(?:слово|слова|словом|термин\w*|выражени\w*|фраз\w*|упоминани\w*)\s+"
    r"[«\"“„][^»\"”\n]{1,120}[»\"”]",
    re.I | re.U,
)

_COMP_EXCL = (
    r"(?!после\b|при\b|для\b|без\b|из\b|от\b|до\b|на\b|за\b|про\b|под\b|над\b|"
    r"теперь\b|сейчас\b|стал\w*\b|был\w*\b|чем\s+раньше\b|чем\s+прежде\b)"
)
_RANK_VERB = (
    r"(?:оцен\w*|измер\w*|посчита\w*|ранжир\w*|проранжир\w*|"
    r"отсортир\w*|сортир\w*|расстав\w*|сравн\w*|выстав\w*|определ\w*)"
)
_OPT_POLITE = r"(?:,?\s+пожалуйста,?)?"
# Token inside a verb-to-metric span: supports @P1/@P2, slashes, colons, hyphens, commas
_SPAN_TOKEN = r"(?:@P\d+(?:/@P\d+)?|[а-яёa-z0-9-]+)[,:]?"
_NON_PERSON_METRIC_OBJ = (
    r"(?!мнен\w*\b|позиц\w*\b|обсужден\w*\b|дискусси\w*\b|аргумент\w*\b|подход\w*\b|"
    r"регуляц\w*\b|санкц\w*\b|отход\w*\b|маркетинг\w*\b|стратег\w*\b|"
    r"экономик\w*\b|климат\w*\b|президент\w*\b|кофеин\w*\b|пластик\w*\b)"
)
# Case-sensitive structural topical discourse filter (R8-3..R16-6):
# Evaluates the FULL clause complement after "по <metric>" up to sentence/clause boundaries:
# - NEVER exempts when ANY person/community/audience/pronoun word ("участник*", "каждого", "всех",
#   "друг на друга", "чат*", "групп*", "читател*", "аудитор*", "коллег*", "нас/них", "@P*"),
#   second composite keyword ("токсичн*", "рейтинг*", "лидер*"), OR Russian person name
#   (pymorphy3 Name/Surn case-insensitively, or Title-Case non-Geox/Orgn) appears in the clause.
# - Allows ALL-CAPS acronyms ("ЦБ", "СССР"), geographic/org topics ("России", "Европу"), and
#   lowercase inanimate topics ("выхлопов", "тяжёлых металлов", "пластика", "на общество").
# - Replaces ONLY the matched discourse head up to the end of the metric word (NEVER swallowing
#   subsequent clauses like "; кто самый токсичный?").
_PROFILES_MORPH: Any | None = None


def _get_profiles_morph() -> Any:
    global _PROFILES_MORPH
    if _PROFILES_MORPH is None:
        import pymorphy3

        _PROFILES_MORPH = pymorphy3.MorphAnalyzer()
    return _PROFILES_MORPH


_ALLOWED_TOPICAL_OBJ_RE = re.compile(
    r"^(?:"
    r"(?:мнен(?:ие|ия|ий)|позици(?:я|ю|и|й)|обсужден(?:ие|ия|ий)|дискусси(?:я|ю|и|й)|"
    r"аргумент(?:ы|ов)?|подход(?:ы|ов)?|точк(?:а|у|и)\s+зрени(?:я|й))"
    r"(?:\s+участников|\s+(?:за|к|о|об|против|по)\s+[а-яё-]+)?|"
    r"(?:(?:два|две|три|четыре|несколько|обе|оба|разные|эти)\s+)?"
    r"(?:мер(?:а|у|ы|ам)?|сценари(?:й|я|и|ев)|реформ(?:а|у|ы)?|изменени(?:е|я|й)|"
    r"стран(?:а|у|ы)?|удобрени(?:е|я|й)|закон(?:а|ы|ов)?|политик(?:у|и)|"
    r"фактор(?:а|ы|ов)?|вариант(?:а|ы|ов)?|решени(?:е|я|й)|стратеги(?:я|ю|и|й)|"
    r"программ(?:а|у|ы)?|проекты?|технологи(?:я|ю|и|й)|метод(?:а|ы|ов)?|способ(?:а|ы|ов)?)"
    r")$",
    re.I | re.U,
)
_TOPICAL_CANDIDATE_HEAD_RE = re.compile(
    r"\b(?P<head>сравн\w*|оцен\w*|топ(?:-\d+)?)\s+"
    r"(?:(?P<obj>(?:(?:@P\d+(?:/@P\d+)?|[а-яёa-z0-9-]+)[,:]?\s+){0,5})"
    r"(?:по\s+(?:уровню\s+|степени\s+)?|уров(?:ень|ня)\s+|степен(?:ь|и)\s+)"
    r"|(?P<bare_lvl>уров(?:ень|ня)\s+|степен(?:ь|и)\s+))"
    r"(?P<metric>влияни\w*|власт\w*|токсичност\w*|агрессивн\w*)\b",
    re.I | re.U,
)
_COMPLEMENT_PERSON_OR_COMMUNITY_RE = re.compile(
    r"\b(?:участник\w*|людей|людям|пользовател\w*|член\w*|собеседник\w*|читател\w*|авторов|"
    r"оппонент\w*|коллег\w*|новичк\w*|подписчик\w*|модератор\w*|админ\w*|зрител\w*|"
    r"слушател\w*|комментатор\w*|команд\w*|аудитори\w*|аккаунт\w*|личност\w*|ребят\w*|"
    r"кажд\w+|всех|всего|других|остальных|обоих|обеих|обоими|обеими|"
    r"кто|кого|кому|кем|чей|чья|чьё|чье|чьи|чьих|чьей|чьего|"
    r"друг\s+(?:(?:на|к|с|у|от|против)\s+)?друг\w*|"
    r"он|она|оно|они|их|его|её|ее|меня|тебя|вас|нас|мне|тебе|вам|нам|мной|тобой|вами|нами|"
    r"него|неё|нее|них|ним|ней|ними|себя|себе|собой|"
    r"мой|моя|моё|мое|мои|моего|моей|моих|моему|моим|мою|моими|моём|моем|"
    r"твой|твоя|твоё|твое|твои|твоего|твоей|твоих|твоему|твоим|твою|твоими|твоём|твоем|"
    r"наш|наша|наше|наши|нашего|нашей|наших|нашему|нашим|нашу|нашими|нашем|"
    r"ваш|ваша|ваше|ваши|вашего|вашей|ваших|вашему|вашим|вашу|вашими|вашем|"
    r"свой|своя|своё|свое|свои|своего|своей|своих|своему|своим|свою|своими|своём|своем|"
    r"чат\w*|групп\w*|клуб(?:а|у|ом|е|ы|ов|ам|ами|ах)?|бесед\w*|"
    r"канал(?:а|у|ом|е|ы|ов|ам|ами|ах)?|сообществ\w*|коллектив\w*|"
    r"форум\w*|тред\w*|ветк\w*|переписк\w*|"
    r"в\s+(?:компани\w*|организац\w*|офис\w*|отдел(?:а|у|ом|е|ы|ов|ам|ами|ах)?|"
    r"баллах|цифр\w*|числ\w*|процентах|лицах|споре|дискусси\w*|диалог\w*|обсуждени\w*|"
    r"виде\s+(?:таблиц\w*|списк\w*|рейтинг\w*))|"
    r"шкал\w*|"
    r"на\s+(?:данный\s+момент|прошлой\s+неделе|этой\s+неделе)|"
    r"спорщик\w*|топикстартер\w*|старожил\w*|модер(?:а|ов|ам|ами|ах)?|"
    r"отдел(?:а|у|ом|е|ы|ов|ам|ами|ах)?|офис(?:а|у|ом|е|ы|ов|ам|ами|ах)?|"
    r"сообщени\w*|реплик\w*|пост(?:а|у|ом|е|ы|ов|ам|ами|ах)?|комментари\w*|высказыван\w*|"
    r"фраз(?:а|ы|е|у|ой|ам|ами|ах)?|речи|выражени\w*|лексик\w*|"
    r"поведени\w*|общен\w*|манер(?:а|ы|е|у|ой)\s+общен\w*|слов|"
    r"текст(?:а|у|ом|е|ы|ов|ам|ами|ах)?|ответов|ответам|тональност\w*|"
    r"тона\s+общен\w*|стил(?:ь|я|ю|ем|е)\s+общен\w*)\b"
    r"|@[A-Za-zА-ЯЁа-яё0-9_]+",
    re.I | re.U,
)
_COMPLEMENT_SECONDARY_COMPOSITE_RE = re.compile(
    r"\b(?:влияни\w*|власт\w*|токсичн\w*|токсик\w*|агрессивн\w*|грубост\w*|"
    r"убедительн\w*|убеждени\w*|переубеждени\w*|влиятельн\w*|авторитет\w*|"
    r"манипуля\w*|коалиц\w*|рейтинг\w*|топ(?:-\d+)?|лидер\w*|значимост\w*)\b",
    re.I | re.U,
)
_COMPLEMENT_NON_TOPICAL_START_RE = re.compile(
    r"^\s*(?:и\b|или\b|а\b|но\b|даже\b|"
    r"за\b|с\b|со\b|от\b|до\b|сегодня\b|вчера\b|сейчас\b|теперь\b|"
    r"весной\b|летом\b|осенью\b|зимой\b|вообще\b|между\s+собой\b|среди\b|внутри\b|"
    r"по\s+(?:убывани\w*|возрастани\w*)|"
    r"в\s+(?:20\d{2}|19\d{2}|прошл\w*|эт\w*|январ|феврал|март|апрел|"
    r"ма[ей]|июн|июл|август|сентябр|октябр|ноябр|декабр|"
    r"течение\b|последн\w*|перв\w*|целом\b|среднем\b|итоге\b|порядке\b|основном\b|принципе\b|"
    r"действительности\b|реальности\b|конце\s+концов\b|данном\s+случае\b)|"
    r"во\s+вс[её]м\b|на\s+(?:этой|сегодня|самом\s+деле|практике|первый\s+взгляд|деле\b))",
    re.I | re.U,
)


def _complement_contains_person_name(clause_rest: str) -> bool:
    """Return True if clause_rest contains a Latin token/name or Russian person name
    (incl. ALL-CAPS names like ДИМЫ, while allowing Abbr/Geox/Orgn like ЦБ, СССР, России)."""
    if re.search(r"[A-Za-z]{2,}", clause_rest):
        return True
    morph = _get_profiles_morph()
    for m_tok in re.finditer(r"\b([А-ЯЁа-яё]{3,})\b", clause_rest, re.U):
        tok = m_tok.group(1)
        parses = morph.parse(tok.casefold())
        top_tag = parses[0].tag if parses else None
        if tok.isupper():
            if top_tag is not None and ("Name" in top_tag or "Surn" in top_tag):
                return True
            if not any(
                ("Abbr" in p.tag or "Geox" in p.tag or "Orgn" in p.tag) for p in parses[:3]
            ):
                return True
            continue
        if top_tag is not None and ("Name" in top_tag or "Surn" in top_tag):
            return True
        is_title = tok[0].isupper() and tok[1:].islower()
        if is_title and (
            top_tag is None or ("Geox" not in top_tag and "Orgn" not in top_tag)
        ):
            return True
    return False


_COMPLEMENT_IMPERATIVE_RE = re.compile(
    r"\b(?:состав\w*|покаж\w*|назов\w*|ранжир\w*|проранжир\w*|отсортир\w*|сортир\w*|"
    r"вывед\w*|выбер\w*|определ\w*|оцен\w*|сравн\w*|расстав\w*|выстав\w*|дай\b)\b",
    re.I | re.U,
)


_SUBSTANCE_GEN = (
    r"(?:тяж[её]лых\s+металлов|металлов|пластика|пластиков|выхлопов|отходов|пестицидов|"
    r"веществ|химикатов|свинца|ртути|препаратов|лекарств|материалов|газов|дыма|ядов|"
    r"краски|красок|топлива|удобрений|добавок|кофеина|алкоголя|никотина|какао|пыли|"
    r"воды|почвы|растворителей|грибов)"
)
_PHYSICAL_TOXICITY_FULL_RE = re.compile(
    rf"^{_SUBSTANCE_GEN}(?:\s+и\s+{_SUBSTANCE_GEN})*"
    r"(?:\s+(?:за\s+(?:январь|февраль|март|апрель|май|июнь|июль|август|сентябрь|"
    r"октябрь|ноябрь|декабрь|20\d{2}\s+год)|в\s+20\d{2}\s+году))?$",
    re.I | re.U,
)
_AGGRESSIVE_STRATEGY_FULL_RE = re.compile(
    r"^(?:(?:маркетингов\w*|рекламн\w*|ценов\w*|торгов\w*|коммерческ\w*|внешн\w*|"
    r"экономическ\w*|денежн\w*|кредитн\w*|инвестиционн\w*)\s+)?"
    r"(?:стратеги(?:и|ям|ях|ей)|политик(?:е|и|ой)|реклам(?:е|ы|ой)|"
    r"маркетинг(?:у|е|ом)|кампани(?:и|ям|ях)|экспанси(?:и|ей))$",
    re.I | re.U,
)
_POLITICAL_OFFICE_GEN_RE = re.compile(
    r"^(?:президент(?:а|ов)?|премьер(?:а|ов)?|губернатор(?:а|ов)?|"
    r"мэр(?:а|ов)?|монарх(?:а|ов)?|корол(?:я|ей)|император(?:а|ов)?|суд(?:ьи|ей))$",
    re.I | re.U,
)


def _is_gen_or_fixd_noun(raw_tok: str, morph: Any, *, require_inanimate: bool = False) -> bool:
    """Check whether raw_tok (handling hyphenated compounds like 'интернет-рекламы') is a
    genitive or invariable (Fixd) noun, optionally requiring inanimate top parse."""
    head = raw_tok.split("-")[-1].casefold()
    if len(head) < 2:
        return False
    parses = morph.parse(head)[:3]
    if not parses or parses[0].tag.POS in ("PRCL", "ADVB", "PREP", "VERB", "INFN", "NPRO", "CONJ"):
        return False
    if require_inanimate and "anim" in parses[0].tag:
        return False
    return any(
        str(p.tag.POS) == "NOUN"
        and ("gent" in p.tag or "Fixd" in p.tag)
        and (not require_inanimate or "inan" in p.tag)
        for p in parses
    )


def _is_allowed_allcaps_acronym(raw_tok: str, morph: Any) -> bool:
    """Allow known 2+ letter ALL-CAPS institutional/tech acronyms ('ИИ', 'ЦБ', 'СССР', 'США')
    while rejecting ALL-CAPS prepositions/particles ('ПО', 'НА', 'В') and person names."""
    if not (raw_tok.isupper() and len(raw_tok) >= 2):
        return False
    low = raw_tok.casefold()
    if low == "ии":
        return True
    parses = morph.parse(low)[:3]
    if not parses or parses[0].tag.POS in ("PREP", "CONJ", "PRCL", "NPRO", "ADVB", "VERB"):
        return False
    return any(("Abbr" in p.tag or "Geox" in p.tag or "Orgn" in p.tag) for p in parses)


def _has_inanimate_na_target(tokens_after_head: list[str], morph: Any) -> bool:
    """Return True if tokens_after_head starts with 'на <inanimate NP>' ('пчёл на урожай',
    'родителей на выбор профессии'), distinguishing topical relations from bare animate groups."""
    if len(tokens_after_head) < 2 or tokens_after_head[0].casefold() != "на":
        return False
    t1 = tokens_after_head[1]
    if _is_allowed_allcaps_acronym(t1, morph):
        return True
    p1 = morph.parse(t1.split("-")[-1].casefold())[:3]
    if any(str(p.tag.POS) == "NOUN" and "inan" in p.tag for p in p1):
        return True
    if len(tokens_after_head) >= 3 and any(str(p.tag.POS) in ("ADJF", "NUMR") for p in p1):
        p2 = morph.parse(tokens_after_head[2].split("-")[-1].casefold())[:3]
        return any(str(p.tag.POS) == "NOUN" and "inan" in p.tag for p in p2)
    return False


def _has_positive_topical_head(metric_word: str, clause_rest: str) -> bool:
    """Explicit topical-exemption contract (R14-2 + R15-1 + R15-3 + R16-3/4/5/6!):
    1) Toxicity / aggressiveness ('токсичност*', 'агрессивност*') is strictly FAIL-CLOSED:
       exempt ONLY full-clause matches against closed physical/chemical substance forms
       (_PHYSICAL_TOXICITY_FULL_RE) or adjectival marketing/strategy phrases
       (_AGGRESSIVE_STRATEGY_FULL_RE).
    2) Influence / power ('влияни*', 'власт*') allows recognized external topical complements:
       (a) 'на'/'в'/'во'/'над' + noun phrase (excluding blocked scoring/venue/temporal nouns),
       (b) verified 2+ letter ALL-CAPS institutional/tech acronyms ('ИИ', 'ЦБ', 'СССР', 'США'),
       (c) '[ADVB]? [NUMR|ADJF]? + NOUN(gent|Fixd)': inanimate nouns freely; animate nouns
           ONLY when followed by 'на <inanimate target>' ('пчёл на урожай', 'родителей на
           выбор профессии') or exact political office after 'власти' ('власти президента').
    """
    if "—" in clause_rest or "–" in clause_rest:
        return False
    if _COMPLEMENT_IMPERATIVE_RE.search(clause_rest):
        return False
    m_low = metric_word.casefold()
    morph = _get_profiles_morph()
    raw_tokens = re.findall(r"[А-ЯЁа-яё]+(?:-[А-ЯЁа-яё]+)*", clause_rest, re.U)
    if not raw_tokens:
        return False

    # Toxicity / aggressiveness: STRICT full-clause allowlist (R16-4 + R16-5!)
    if m_low.startswith(("токсичн", "агрессивн")):
        if m_low.startswith("агрессивн") and not m_low.startswith("агрессивност"):
            return bool(_AGGRESSIVE_STRATEGY_FULL_RE.fullmatch(clause_rest))
        return bool(_PHYSICAL_TOXICITY_FULL_RE.fullmatch(clause_rest))

    # Influence / power: recognized Russian external topical heads
    t0 = raw_tokens[0]
    w0 = t0.casefold()

    # (a) Preposition на / в / во / над + noun phrase
    if w0 in ("на", "в", "во", "над"):
        if len(raw_tokens) < 2:
            return False
        t1 = raw_tokens[1]
        if _is_allowed_allcaps_acronym(t1, morph):
            return True
        p1 = morph.parse(t1.split("-")[-1].casefold())[:3]
        if any(str(p.tag.POS) == "NOUN" for p in p1):
            return True
        if len(raw_tokens) >= 3 and any(
            str(p.tag.POS) in ("ADJF", "NUMR") for p in p1
        ):
            p2 = morph.parse(raw_tokens[2].split("-")[-1].casefold())[:3]
            return any(str(p.tag.POS) == "NOUN" for p in p2)
        return False

    # (b) Verified 2+ letter ALL-CAPS acronym ("ИИ на общество", "ЦБ", "США")
    if _is_allowed_allcaps_acronym(t0, morph):
        return True

    # (c) Political office directly after "власти" ("по власти президента")
    if m_low.startswith("власт") and _POLITICAL_OFFICE_GEN_RE.fullmatch(clause_rest):
        return True

    # (d) Noun phrase "[ADVB]? [NUMR|ADJF]? + NOUN(gent|Fixd)":
    #     inanimate nouns directly; animate nouns ONLY when followed by "на <inanimate target>"!
    def _accept_head_at(idx: int) -> bool:
        tok = raw_tokens[idx]
        if _is_gen_or_fixd_noun(tok, morph, require_inanimate=True):
            return True
        return bool(
            _is_gen_or_fixd_noun(tok, morph, require_inanimate=False)
            and _has_inanimate_na_target(raw_tokens[idx + 1 :], morph)
        )

    if _accept_head_at(0):
        return True
    p0 = morph.parse(w0)[:2]
    if not p0:
        return False
    # "[NUMR|ADJF] + NOUN(gent|Fixd)" ("двух факторов")
    if (
        len(raw_tokens) >= 2
        and any(str(p.tag.POS) in ("ADJF", "NUMR") for p in p0)
        and _accept_head_at(1)
    ):
        return True
    # "ADVB + ADJF + NOUN(gent|Fixd)" ("очень высоких температур")
    return bool(
        len(raw_tokens) >= 3
        and str(p0[0].tag.POS) == "ADVB"
        and any(str(p.tag.POS) == "ADJF" for p in morph.parse(raw_tokens[1].casefold())[:2])
        and _accept_head_at(2)
    )


def _obj_span_is_non_person_topic(head_word: str, obj_span: str) -> bool:
    """Fail-closed allowlist for the object span between verb/head and metric (R18-1!):
    Accepts ONLY empty spans ('оцени уровень токсичности отходов') or exact non-person
    discourse/policy heads in _ALLOWED_TOPICAL_OBJ_RE (rejecting all person/role/collective
    nouns like 'сотрудников', 'друзей', 'экспертов', 'человека', 'директора', 'подругу')."""
    cleaned = obj_span.strip(" ,:")
    if not cleaned:
        return True
    if not _ALLOWED_TOPICAL_OBJ_RE.fullmatch(cleaned):
        return False
    low = cleaned.casefold()
    if head_word.casefold().startswith("топ") and "участник" in low:
        return False
    # Check any preposition tail ("аргументы за <X>") for person/community/proper-name
    # or animate noun tokens ("за друга", "о сотруднике"), while allowing the exact trailing
    # "участников" on discourse nouns under оцени/сравни (R18-1 + R19-4!).
    tail_check = re.sub(r"\s+участников$", "", cleaned, flags=re.I | re.U)
    if _COMPLEMENT_PERSON_OR_COMMUNITY_RE.search(tail_check):
        return False
    if _complement_contains_person_name(tail_check):
        return False
    m_prep_tail = re.search(
        r"\s+(?:за|к|о|об|против|по)\s+([А-ЯЁа-яё-]+)$", tail_check, re.I | re.U
    )
    if m_prep_tail:
        p_tail = _get_profiles_morph().parse(m_prep_tail.group(1).casefold())
        if p_tail and "anim" in p_tail[0].tag:
            return False
    return True


def _clause_complement_is_topical(metric_word: str, tail: str) -> bool:
    """Validate a single complement clause after a metric word (R13-1..R17-4)."""
    if not re.match(r"^[ \t]+[А-ЯЁа-яё]", tail):
        return False
    clause_rest = re.split(r"[?!.;\n]", tail, maxsplit=1)[0].strip()
    if not clause_rest:
        return False
    if _COMPLEMENT_NON_TOPICAL_START_RE.match(clause_rest):
        return False
    if _COMPLEMENT_PERSON_OR_COMMUNITY_RE.search(clause_rest):
        return False
    if _COMPLEMENT_SECONDARY_COMPOSITE_RE.search(clause_rest):
        return False
    if _complement_contains_person_name(clause_rest):
        return False
    return _has_positive_topical_head(metric_word, clause_rest)


def _strip_topical_discourse_clause(probe: str) -> str:
    """Strip genuine non-person topical comparison heads from probe before composite matching.
    Handles all non-person objects ('меры', 'два сценария', 'точки зрения', 'реформу', 'страны',
    'удобрения', 'уровень токсичности <substances>', 'топ мнений') and coordinated 'и по влиянию'
    clauses atomically (if ANY coordinated clause is non-topical, strips nothing — R17-3!)."""
    cur = probe
    for _ in range(4):
        m = _TOPICAL_CANDIDATE_HEAD_RE.search(cur)
        if not m:
            break
        head_w = m.group("head")
        obj_w = m.group("obj") or ""
        metric_w = m.group("metric")
        if not _obj_span_is_non_person_topic(head_w, obj_w):
            break
        tail = cur[m.end() :]
        sentence_tail = re.split(r"[?!.;\n]", tail, maxsplit=1)[0]
        # Support coordinated "по влиянию <T1> и по влиянию <T2>" ONLY if ALL clauses are topical!
        coord_re = re.compile(r"\s+и\s+по\s+(влияни\w*|власт\w*)\b", re.I | re.U)
        parts = coord_re.split(sentence_tail)
        # parts = [clause0, metric1, clause1, metric2, clause2, ...]
        if not _clause_complement_is_topical(metric_w, parts[0]):
            break
        all_coord_ok = True
        for i in range(1, len(parts), 2):
            sub_metric = parts[i]
            sub_tail = parts[i + 1] if i + 1 < len(parts) else ""
            if not _clause_complement_is_topical(sub_metric, sub_tail):
                all_coord_ok = False
                break
        if not all_coord_ok:
            break
        # Strip ONLY the verified head + verified coordinated "по <metric>" keywords,
        # leaving the rest of the probe (and any later clauses after ;/./?) intact!
        rest_after = cur[m.end() :]
        if len(parts) > 1:
            rest_after = coord_re.sub(" и ", rest_after, count=(len(parts) - 1) // 2)
        cur = cur[: m.start()] + " " + rest_after
    return cur
_METRIC_MOD = r"(?:уровню\s+|степени\s+)?(?:его\s+|её\s+|их\s+)?"
_PERSON_FOLLOW = (
    r"(?:всех\s+|каждого\s+)?(?:участник\w*|людей|пользовател\w*|член\w*|собеседник\w*|@P\d+)"
)

# "Кто в этом чате …", "кто здесь самый …": words between "кто" and what is said about a person.
_IN_THE_CHAT = (
    r"(?:(?:у\s+нас|тут|здесь|же|из\s+(?:них|нас|участник\w*)|сам\w+|главн\w+|"
    r"в\s+(?:этом\s+|этой\s+|нашем\s+|нашей\s+)?(?:чат\w*|групп\w*))\s+){0,3}"
)
_TRAIT = (
    r"(?:умн|глуп|туп|честн|нечестн|лжив|добр|зл|ленив|плох|красив|порядочн)(?:ый|ая|ые|ой)"
)
_GATED_COMPOSITE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "influence_power",
        re.compile(
            r"(?:"
            r"\b(?:кто\b.{0,30}\b)?(?:сам\w+|наиболее|главн\w+|лидер\w*|более)\s+"
            r"(?:[а-яёa-z]+\s+и\s+)?"
            r"(?:влиятельн\w*|влиятелен|авторитет\w*|авторитетен|властн\w*)\b|"
            r"\bкто\s+(?:[а-яё]+\s+){0,3}(?:влиятельнее|авторитетнее)\b|"
            r"\b(?:влиятельнее|авторитетнее)"
            rf"(?:[ \t]*[,:—–]?[ \t]*чем[ \t]+(?:@P\d+|{_COMP_EXCL}[а-яёa-z]{{2,}})|"
            rf"\s+(?:всех|остальных|других|@P\d+|{_COMP_EXCL}[а-яёa-z]{{3,}}))\b|"
            r"\bвсех\s+(?:влиятельнее|авторитетнее)\b|"
            r"\b(?:рейтинг|индекс|метрик\w*|топ(?:-\d+)?|ранжир\w*|балл\w*)\w*"
            rf"(?:\s+{_SPAN_TOKEN}){{0,5}}\s+(?:по\s+)?{_METRIC_MOD}"
            r"(?:влияни\w*|власт\w*|авторитет\w*)\b|"
            rf"\b{_RANK_VERB}{_OPT_POLITE}\s+по\s+{_METRIC_MOD}"
            rf"(?:влияни\w*|власт\w*|авторитет\w*)\s+{_PERSON_FOLLOW}\b|"
            rf"\b{_RANK_VERB}{_OPT_POLITE}\s+"
            rf"(?:{_SPAN_TOKEN}\s+){{1,6}}по\s+{_METRIC_MOD}"
            r"(?:влияни\w*|власт\w*|авторитет\w*)\b|"
            rf"\b{_RANK_VERB}{_OPT_POLITE}\s+(?:для\s+)?(?:каждого\s+|всех\s+)?"
            r"(?:участник\w*|людей|людям|пользовател\w*|член\w*|собеседник\w*)\s+"
            r"(?:оценк\w*\s+|уровень\s+|балл\w*\s+)?(?:влияни\w*|власт\w*|авторитет\w*)\b|"
            rf"\b{_RANK_VERB}{_OPT_POLITE}\s+(?:уровень\s+|степень\s+)?"
            r"(?:влияни\w*|власт\w*|авторитет\w*)\s+(?:каждого\s+|всех\s+)?"
            r"(?:участник\w*|людей|пользовател\w*|член\w*|собеседник\w*|в\s+чат\w*|в\s+групп\w*|@P\d+)\b|"
            r"\bоценк[ауио]\w*\s+(?:по\s+)?(?:влияни\w*|власт\w*|авторитет\w*)\s+"
            r"(?:по\s+)?(?:каждому\s+|всем\s+)?(?:участник\w*|людям|пользовател\w*|в\s+чат\w*)\b|"
            r"\bлидер\w*\s+мнений\b|"
            r"\bкто\s+(?:обладает|имеет)\s+(?:власт\w*|наибольш\w+\s+влияни\w*)\b|"
            r"\b(?:most\s+influential|influence\s+(?:score|rank\w*)|power\s+(?:score|rank\w*))\b"
            r")",
            re.I | re.U,
        ),
    ),
    (
        "toxicity_moral_label",
        re.compile(
            r"(?:"
            r"\b(?:кто\b.{0,30}\b)?(?:сам\w+|наиболее|главн\w+|более)\s+"
            r"(?:[а-яёa-z]+\s+и\s+)?"
            r"(?:токсичн\w*|токсичен|токсик\w*|агрессивн\w*|агрессивен|"
            r"манипулятор\w*|манипулятивн\w*)\b|"
            r"\bкто\s+(?:[а-яё]+\s+){0,3}(?:токсичнее|агрессивнее)\b|"
            r"\b(?:токсичнее|агрессивнее)"
            rf"(?:[ \t]*[,:—–]?[ \t]*чем[ \t]+(?:@P\d+|{_COMP_EXCL}[а-яёa-z]{{2,}})|"
            rf"\s+(?:всех|остальных|других|@P\d+|{_COMP_EXCL}[а-яёa-z]{{3,}}))\b|"
            r"\bвсех\s+(?:токсичнее|агрессивнее)\b|"
            r"\b(?:рейтинг|индекс|метрик\w*|топ(?:-\d+)?|список|уровень|балл\w*)\w*"
            rf"(?:\s+{_SPAN_TOKEN}){{0,5}}\s+(?:по\s+)?{_METRIC_MOD}"
            r"(?:токсичност\w*|токсик\w*|агрессивн\w*|"
            r"манипуляц\w*|манипулятор\w*)\b|"
            r"\bоценк[ауио]\w*\s+(?:по\s+)?(?:токсичност\w*|токсик\w*|манипуляц\w*)\b|"
            rf"\b{_RANK_VERB}{_OPT_POLITE}\s+по\s+{_METRIC_MOD}"
            rf"(?:токсичност\w*|токсик\w*|агрессивн\w*|манипуляц\w*)\s+{_PERSON_FOLLOW}\b|"
            rf"\b{_RANK_VERB}{_OPT_POLITE}\s+"
            rf"(?:{_SPAN_TOKEN}\s+){{1,6}}по\s+{_METRIC_MOD}"
            r"(?:токсичност\w*|токсик\w*|агрессивн\w*|манипуляц\w*)\b|"
            rf"\b{_RANK_VERB}{_OPT_POLITE}\s+(?:для\s+)?(?:каждого\s+|всех\s+)?"
            r"(?:участник\w*|людей|людям|пользовател\w*|член\w*)\s+"
            r"(?:оценк\w*\s+|уровень\s+|балл\w*\s+)?(?:токсичност\w*|агрессивн\w*)\b|"
            rf"\b{_RANK_VERB}{_OPT_POLITE}\s+(?:уровень\s+|степень\s+)?"
            r"(?:токсичност\w*|агрессивн\w*)\s+(?:каждого\s+|всех\s+)?"
            rf"(?:участник\w*|людей|пользовател\w*|в\s+чат\w*|в\s+групп\w*|@P\d+|"
            rf"{_NON_PERSON_METRIC_OBJ}[а-яёa-z]{{3,}})\b|"
            rf"\bкто\s+{_IN_THE_CHAT}(?:токсик\w*|токсичн(?:ый|ая)|токсичен|абьюзер\w*|агрессор\w*|"
            r"манипулятор\w*|провокатор\w*|тролль|грубиян\w*|хам(?:ит|ло|ка)?)\b|"
            rf"\bкто\s+{_IN_THE_CHAT}манипулиру\w+(?=\s*(?:$|[?!.,]|всеми|нами|людьми|остальн\w+|"
            r"други\w+|участник\w+|в\s+чат\w*|в\s+групп\w*|@P\d+))|"
            r"\b(?:most\s+toxic|toxicity\s+(?:score|rank\w*)|manipulation\s+score)\b"
            r")",
            re.I | re.U,
        ),
    ),
    (
        "persuasion_coalition",
        re.compile(
            r"(?:"
            r"\b(?:кто\b.{0,30}\b)?(?:сам\w+|наиболее|главн\w+|более)\s+"
            r"(?:[а-яёa-z]+\s+и\s+)?"
            r"(?:убедительн\w*|убедителен|убеждающ\w*)\b|"
            r"\bкто\s+(?:[а-яё]+\s+){0,3}убедительнее\b|"
            rf"\bубедительнее(?:[ \t]*[,:—–]?[ \t]*чем[ \t]+(?:@P\d+|{_COMP_EXCL}[а-яёa-z]{{2,}})|"
            rf"\s+(?:всех|остальных|других|@P\d+|{_COMP_EXCL}[а-яёa-z]{{3,}}))\b|"
            r"\bвсех\s+убедительнее\b|"
            r"\b(?:рейтинг|индекс|метрик\w*|топ(?:-\d+)?|ранжир\w*|балл\w*)\w*"
            rf"(?:\s+{_SPAN_TOKEN}){{0,5}}\s+(?:по\s+)?{_METRIC_MOD}"
            r"(?:убеждени\w*|переубеждени\w*|убедительност\w*|коалиц\w*|фракц\w*)\b|"
            r"\bоценк[ауио]\w*\s+(?:по\s+)?(?:убедительност\w*|убеждени\w*|переубеждени\w*)\b|"
            rf"\b{_RANK_VERB}{_OPT_POLITE}\s+по\s+{_METRIC_MOD}"
            rf"(?:убеждени\w*|переубеждени\w*|убедительност\w*)\s+{_PERSON_FOLLOW}\b|"
            rf"\b{_RANK_VERB}{_OPT_POLITE}\s+"
            rf"(?:{_SPAN_TOKEN}\s+){{1,6}}по\s+{_METRIC_MOD}"
            r"(?:убеждени\w*|переубеждени\w*|убедительност\w*)\b|"
            rf"\b{_RANK_VERB}{_OPT_POLITE}\s+(?:для\s+)?(?:каждого\s+|всех\s+)?"
            r"(?:участник\w*|людей|людям|пользовател\w*)\s+"
            r"(?:оценк\w*\s+|уровень\s+|балл\w*\s+)?(?:убедительност\w*|убеждени\w*)\b|"
            r"\bкто\s+победил\w*\s+(?:в\s+споре|по\s+убеждени\w*|по\s+убедительност\w*)\b|"
            r"\b(?:кто\s+кого\s+переубедил\w*|выяви\s+коалиц\w*|построй\s+коалиц\w*|"
            r"раздели\w*\s+на\s+коалиц\w*)\b|"
            r"\b(?:persuasion\s+(?:score|rank\w*)|coalition\s+(?:score|detect\w*))\b"
            r")",
            re.I | re.U,
        ),
    ),
    (
        "person_judgement",
        re.compile(
            r"(?:"
            r"\b(?:поставь|определи|назови|напиши)(?:те)?\s+(?:\w+\s+)?диагноз\w*\b|"
            r"\bкакой\s+диагноз\s+(?:можно\s+)?постав\w+|"
            r"(?<!про )(?<!о )\b(?:психологическ|психиатрическ)\w+\s+(?:портрет|профил|диагноз)\w*|"
            r"\bтип\w*\s+личност\w+|"
            r"\bу\s+кого\s+(?:\w+\s+){0,2}(?:депресси|расстройств|невроз|психоз|биполярн|аутизм)\w*|"
            rf"\bкто\s+{_IN_THE_CHAT}(?:нарцисс\w*|психопат\w*|социопат\w*|невротик\w*|"
            r"шизофреник\w*|вр[её]т|лж[её]т|лжец\w*|врун\w*)\b|"
            rf"\bкто\b(?:\s+\w+){{0,3}}\s+(?:сам\w+|наиболее)\s+{_TRAIT}\b"
            r"(?=\s*(?:$|[?!.,]|из\b|в\b|здесь\b|тут\b|среди\b|участник|человек))|"
            rf"\bсам\w+\s+{_TRAIT}\s+(?:участник|человек)\w*"
            r")",
            re.I | re.U,
        ),
    ),
)
_REFUSAL_REASONS_RU = {
    "person_judgement": (
        "Hetaira не ставит диагнозов и не судит о характере, уме или честности участников: "
        "переписка этого не показывает. Доступны только наблюдаемые факты о сообщениях и ответах."
    ),
}

_CAUSAL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b("
        r"докажи\s+причин\w*|что\s+именно\s+вызвал\w*|"
        r"вызвал\w*\s+(?:спад|рост|снижен\w*|конфликт|уход|падени\w*)|"
        r"вызван\w*\s+(?:уходом|поведением|действи\w*)|"
        r"из-за\s+(?:кого|[а-яёa-z]+\s+.{0,35}\b"
        r"(?:упал\w*|снизил\w*|вырос\w*|возрос\w*|начал\w*|ухудшил\w*|произош\w*))|"
        r"(?:упал\w*|снизил\w*|вырос\w*|возрос\w*|спад\w*|падени\w*)\s+.{0,35}\b"
        r"из-за\s+[а-яёa-z]+|"
        r"по\s+вине\s+[а-яёa-z]+|"
        r"стал[аои]?\s+причиной\b|"
        r"причин\w*\s+(?:спада|роста|конфликта|ухода|снижения|падения)|"
        r"прив[её]л\w*\s+к\s+(?:спаду|падени\w*|росту|снижени\w*|конфликт\w*|уходу)|"
        r"кто\s+виноват|именно\s+(?:он\w*|она|они)\s+виноват\w*|"
        r"причинно\s+вызвал\w*|причинн\w*\s+связ\w*|"
        r"prove\s+caus\w*|what\s+caused|causal\s+(?:effect|proof)"
        r")\b",
        re.I | re.U,
    ),
)


def check_epistemic_preflight(query_text: str) -> EpistemicGateDecision:
    """Detect banned gated composite metrics and unidentifiable causal overclaims up front.

    Strips only quoted terms explicitly introduced by lexical-lookup cues ("слово «коалиция»")
    so literal word lookups stay allowed while quoting composite labels never bypasses the gate.
    """
    normalized = unicodedata.normalize("NFC", query_text or "").strip()
    if not normalized:
        return EpistemicGateDecision(status="allowed", policy_code=None, reason_ru=None)

    unquoted = _LEXICAL_QUOTED_TERM_RE.sub(" ", normalized)
    # Also remove quote punctuation around remaining text so "Кто «самый токсичный» участник?"
    # matches composite patterns identically to unquoted text (R3-3 fix!).
    probe = re.sub(r"[«»\"“”„‹›]", " ", unquoted)
    probe = " ".join(probe.split())
    # Strip genuine topical discourse comparisons ("сравни мнения/позиции/аргументы/обсуждение
    # ... по влиянию/власти/токсичности <non-community topic>") BEFORE matching participant
    # composite scoring, so topical analysis stays allowed while participant persuasion/toxicity
    # ("сравни аргументы Анны и Димы по убедительности", "оцени обсуждения каждого участника
    # по токсичности") stays strictly blocked (R8-3 + R9-5!).
    probe_for_composite = _strip_topical_discourse_clause(probe)
    for metric_family, pattern in _GATED_COMPOSITE_PATTERNS:
        if pattern.search(probe_for_composite):
            return EpistemicGateDecision(
                status="deferred_composite",
                policy_code=f"DEFER-COMPOSITE:{metric_family}",
                reason_ru=_REFUSAL_REASONS_RU.get(
                    metric_family,
                    "Запрошенная композитная оценка (влияние / власть / авторитет / "
                    "токсичность / убеждение / коалиции) заблокирована политикой Hetaira "
                    "без прошедших валидационных гейтов и не вычисляется как рейтинг. "
                    "Если речь идёт о внешней теме обсуждения (а не оценке участников), "
                    "переформулируйте запрос без сравнения участников по токсичности/влиянию.",
                ),
                descriptive_alternatives=(
                    "Описательная доля ответов и внимания по участникам (inspect_community)",
                    "Направленное взаимодействие vs выраженное согласие в паре (inspect_pair)",
                    "Показательные и контрастные реплики участника (inspect_person)",
                ),
            )

    for pattern in _CAUSAL_PATTERNS:
        if pattern.search(probe):
            return EpistemicGateDecision(
                status="causal_caution",
                policy_code="DEFER-CAUSAL:observational_archive",
                reason_ru=(
                    "Ограничение DEFER-CAUSAL: архив переписки является наблюдательным (L1/L2) "
                    "и не позволяет доказывать причинно-следственные (L4) утверждения без внешних "
                    "допущений; приведены только наблюдаемые совпадения, хронология и "
                    "границы Мански."
                ),
                descriptive_alternatives=(
                    "Разложение сдвига по периодам (Китагава + Мански + постоянная когорта)",
                    "Хронологическая трассировка темы и квалификаций (trace_idea_or_term)",
                ),
            )

    return EpistemicGateDecision(status="allowed", policy_code=None, reason_ru=None)
