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
            include_hateoas=True,
            allow_handle_algebra=False,
            allow_typed_views=False,
            split_render_fact_card=True,
            require_return_shape_hints=False,
        )

    if resolved == ModelProfile.XS_HARNESS:
        # Keel + Noesis pattern: keep fact skeleton compact (<750 tok) so 1B-4B models do not
        # suffer context-induced hallucination or lost-in-the-middle degradation.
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
        # 7B-14B @ 4k-16k: 6 flat compound dossier tools, <=5 scalar params, Lean Markdown.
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
        # 24B-32B @ 16k-32k: 8 tools + Handle algebra + typed read-only analytical views.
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

    # L_DEEP: 70B+ @ 64k-128k+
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
    """Compile JSON Schema tool definitions into TSCG-style compact structured text.

    Reduces prompt schema overhead by ~50-65% for small models (4B-27B) while preserving
    exact parameter names, enum literals, required markers, and return-shape hints.
    """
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


_GATED_COMPOSITE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "influence_power",
        re.compile(
            r"\b(влиятельн\w*|влияни[еяю]|власт[ьи]|авторитетн\w*|лидер\s+мнений|"
            r"most\s+influential|influence\s+score|power\s+rank\w*)\b",
            re.I | re.U,
        ),
    ),
    (
        "toxicity_moral_label",
        re.compile(
            r"\b(токсичн\w*|агрессивн\w*\s+рейтинг|манипулятор\w*|манипуляци\w*|"
            r"most\s+toxic|toxicity\s+score|manipulat\w*)\b",
            re.I | re.U,
        ),
    ),
    (
        "persuasion_coalition",
        re.compile(
            r"\b(убедительн\w*|переубедил\w*|коалици\w*|фракци\w*\s+побед\w*|"
            r"persuasion\s+score|coalition\s+score)\b",
            re.I | re.U,
        ),
    ),
)

_CAUSAL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(докажи\s+причин\w*|что\s+именно\s+вызвал\w*|кто\s+виноват|причинно\s+вызвал\w*|"
        r"prove\s+caus\w*|what\s+caused|causal\s+effect)\b",
        re.I | re.U,
    ),
)


def check_epistemic_preflight(query_text: str) -> EpistemicGateDecision:
    """Detect banned gated composite metrics and unidentifiable causal overclaims up front.

    Never enables P1.6 automated interpretation authoring or promotes unvalidated composite
    indices (influence, power, persuasion, toxicity, coalitions).
    """
    normalized = unicodedata.normalize("NFC", query_text or "").strip()
    if not normalized:
        return EpistemicGateDecision(status="allowed", policy_code=None, reason_ru=None)

    for metric_family, pattern in _GATED_COMPOSITE_PATTERNS:
        if pattern.search(normalized):
            return EpistemicGateDecision(
                status="deferred_composite",
                policy_code=f"DEFER-COMPOSITE:{metric_family}",
                reason_ru=(
                    "Запрошенная композитная оценка (влияние / власть / токсичность / "
                    "убеждение / коалиции) заблокирована политикой Hetaira без прошедших "
                    "валидационных гейтов и не вычисляется как рейтинг участников."
                ),
                descriptive_alternatives=(
                    "Описательная доля явных ответов и внимания по участникам (inspect_community)",
                    "Направленное взаимодействие vs выраженное согласие в паре (inspect_pair)",
                    "Показательные и контрастные реплики участника в контексте (inspect_person)",
                ),
            )

    for pattern in _CAUSAL_PATTERNS:
        if pattern.search(normalized):
            return EpistemicGateDecision(
                status="causal_caution",
                policy_code="DEFER-CAUSAL:observational_archive",
                reason_ru=(
                    "Архив переписки является наблюдательным (L1/L2) и не позволяет "
                    "доказывать причинно-следственные (L4) утверждения без внешних допущений; "
                    "ниже приведены только наблюдаемые совпадения, хронология и границы Мански."
                ),
                descriptive_alternatives=(
                    "Разложение сдвига по периодам (Китагава + Мански + постоянная когорта)",
                    "Хронологическая трассировка темы и квалификаций (trace_idea_or_term)",
                ),
            )

    return EpistemicGateDecision(status="allowed", policy_code=None, reason_ru=None)
