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

Strict LOCAL_ONLY boundary: loopback-only adapters (`127.0.0.1`, `localhost`, `::1`).
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlparse

import jsonschema
from sqlalchemy import select

from ..model_gateway import (
    EvidenceBundle,
    EvidenceItem,
    ModelCapabilities,
    ModelPolicy,
    OpenAICompatibleAdapter,
)
from ..models import Participant
from ..ontology import PrivacyPolicy
from .packer import pack_dossier
from .profiles import ModelProfile, check_epistemic_preflight
from .tools import ObservatoryToolbox, ToolExecutionResult
from .verifier import VerificationReport, verify_draft_against_skeleton

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

INTENT_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "intent": {
            "type": "string",
            "enum": [
                "community_overview",
                "period_change",
                "culture_welcomes",
                "unanswered_questions",
                "person_profile",
                "person_compare",
                "pair_relation",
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
    """Strictly loopback-only wrapper around Hetaira's OpenAICompatibleAdapter."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        context_window: int = 8192,
        native_json_schema: bool = True,
        timeout_seconds: float = 60.0,
    ) -> None:
        parsed = urlparse(base_url)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "http" or host not in _LOOPBACK_HOSTS:
            raise PermissionError(
                f"LOCAL_ONLY forbids non-loopback model endpoint '{base_url}'. "
                "Use http://127.0.0.1:<port>/v1 or http://localhost:<port>/v1."
            )
        self.model = model
        self.is_local = True
        self._adapter = OpenAICompatibleAdapter(
            base_url=base_url,
            model=model,
            provider="loopback-local-llm",
            capabilities=ModelCapabilities(
                native_json_schema=native_json_schema,
                context_window=context_window,
            ),
            timeout_seconds=timeout_seconds,
            is_local=True,
        )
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


@dataclass(frozen=True, slots=True)
class HarnessAnswer:
    question: str
    compiled_intent: CompiledIntent
    tool_result: ToolExecutionResult
    final_text: str
    verification: VerificationReport | None
    used_llm_verbalizer: bool
    retried: bool = False


_TIME_EXTRACT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(20\d{2}-\d{2}(?:-\d{2})?\s*\.\.\s*20\d{2}-\d{2}(?:-\d{2})?)\b"),
    re.compile(r"\b(20\d{2}-\d{2}-\d{2}|20\d{2}-\d{2})\b"),
    re.compile(r"\b((?:весной|летом|осенью|зимой|весна|лето|осень|зима)\s+20\d{2})\b", re.I | re.U),
    re.compile(
        r"\b((?:за\s+)?последн\w+\s+(?:\d+\s+)?(?:дн\w+|недел\w+|месяц\w+|квартал\w*|год\w*))\b",
        re.I | re.U,
    ),
    re.compile(
        r"\b(в\s+этом\s+году|в\s+прошлом\s+году|первая\s+половина|вторая\s+половина)\b", re.I | re.U
    ),
    re.compile(r"\b(20\d{2})\b"),
)


def _extract_time_expr(question: str) -> str | None:
    for pat in _TIME_EXTRACT_PATTERNS:
        m = pat.search(question)
        if m:
            return m.group(1).strip()
    return None


def _extract_quoted_or_topic(question: str) -> str | None:
    quoted = re.search(r"[«\"']([^«»\"']{2,80})[»\"']", question)
    if quoted:
        return quoted.group(1).strip()
    # Strip boilerplate question prefixes for search/tracing
    cleaned = re.sub(
        r"^(кто|что|как|когда|где|почему|правда\s+ли,?\s*что|покажи|найди|проследи|"
        r"расскажи\s+про|что\s+говорили\s+про|эволюция\s+термина|история\s+идеи)\s+",
        "",
        question.strip().rstrip("?!."),
        flags=re.I | re.U,
    ).strip()
    return cleaned if len(cleaned) >= 2 else None


def _find_mentioned_participants(toolbox: ObservatoryToolbox, question: str) -> list[str]:
    """Deterministically detect corpus participants mentioned in a Russian question."""
    q_cf = unicodedata.normalize("NFC", question).casefold()
    # Also check @P* aliases explicitly
    found: list[tuple[int, str]] = []
    for m in re.finditer(r"@P\d+\b", question):
        found.append((m.start(), m.group(0)))

    participants = list(
        toolbox.session.scalars(
            select(Participant)
            .where(Participant.corpus_id == toolbox.corpus.id)
            .order_by(Participant.display_name.asc(), Participant.id.asc())
        )
    )
    from .grounding import _name_token_forms, _ru_normal_forms

    q_tokens = list(re.finditer(r"[а-яёa-z0-9]{3,}", q_cf, re.I | re.U))
    token_forms: list[tuple[int, frozenset[str]]] = [
        (m.start(), _ru_normal_forms(m.group(0))) for m in q_tokens
    ]
    seen_names: set[str] = set()
    for p in participants:
        dn = (p.display_name or "").strip()
        if len(dn) < 3:
            continue
        p_forms = _name_token_forms(dn)
        for pos, tf in token_forms:
            if tf & p_forms:
                if dn not in seen_names:
                    seen_names.add(dn)
                    found.append((pos, dn))
                break

    found.sort(key=lambda item: item[0])
    return [name for _pos, name in found[:2]]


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
        self.toolbox.set_ask_handler(self._as_tool_result)

    def _as_tool_result(self, question: str) -> ToolExecutionResult:
        ans = self.answer_question(question)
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

    def compile_intent(self, question: str) -> CompiledIntent:
        """Step 1: Compile Russian question into flat intent+slots (LLM + rule fallback)."""
        clean = unicodedata.normalize("NFC", question or "").strip()
        gate = check_epistemic_preflight(clean)
        if gate.blocked:
            return CompiledIntent(
                intent="abstain_unsupported",
                topic=clean,
                compiler_source="epistemic_preflight",
            )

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
                return CompiledIntent(
                    intent=str(raw["intent"]),
                    person_a=raw.get("person_a") or None,
                    person_b=raw.get("person_b") or None,
                    topic=raw.get("topic") or None,
                    time_expr=raw.get("time_expr") or None,
                    compiler_source=f"local_llm:{self.local_llm.model}",
                )
            except Exception:
                # Deterministic fallback if tiny LLM emits invalid schema or is unavailable
                pass

        return self._compile_intent_deterministic(clean)

    def _compile_intent_deterministic(self, clean: str) -> CompiledIntent:
        low = clean.casefold()
        people = _find_mentioned_participants(self.toolbox, clean)
        time_expr = _extract_time_expr(clean)
        topic = _extract_quoted_or_topic(clean)

        if len(people) >= 2:
            return CompiledIntent(
                intent="pair_relation",
                person_a=people[0],
                person_b=people[1],
                topic=topic,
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
            return CompiledIntent(intent="culture_welcomes", time_expr=time_expr)

        if any(k in low for k in ("без ответа", "не отвечают", "игнор", "unanswered")):
            if any(
                k in low for k in ("стал", "измен", "раньше", "реже", "чаще", "сравн", "динамик")
            ):
                return CompiledIntent(intent="period_change", time_expr=time_expr)
            return CompiledIntent(intent="unanswered_questions", time_expr=time_expr)

        if any(
            k in low
            for k in (
                "эволюц",
                "впервые",
                "проследи",
                "история термина",
                "история идеи",
                "как менял",
                "оговорк",
                "условие",
            )
        ):
            return CompiledIntent(intent="idea_history", topic=topic or clean, time_expr=time_expr)

        if len(people) == 1:
            if any(k in low for k in ("сравн", "менял", "отлича", "раньше", "срез", "по периодам")):
                return CompiledIntent(
                    intent="person_compare",
                    person_a=people[0],
                    topic=topic,
                    time_expr=time_expr,
                )
            return CompiledIntent(
                intent="person_profile",
                person_a=people[0],
                topic=topic,
                time_expr=time_expr,
            )

        if any(
            k in low
            for k in (
                "стал",
                "изменил",
                "сдвиг",
                "тренд",
                "жёстче",
                "жестче",
                "реже отвечает",
                "период",
                "раньше",
                "сравн",
            )
        ):
            return CompiledIntent(intent="period_change", time_expr=time_expr)

        if any(k in low for k in ("обзор", "портрет сообществ", "общее", "статистик", "overview")):
            return CompiledIntent(intent="community_overview", time_expr=time_expr)

        return CompiledIntent(
            intent="quote_search",
            person_a=people[0] if people else None,
            topic=topic or clean,
            time_expr=time_expr,
        )

    def _execute_compiled_intent(
        self, question: str, compiled: CompiledIntent
    ) -> ToolExecutionResult:
        it = compiled.intent
        if it == "abstain_unsupported":
            blocked = self.toolbox._preflight_block_result("ask_community", question)
            if blocked is not None:
                return blocked
            return self.toolbox.inspect_community(question_focus="overview")
        if it == "community_overview":
            return self.toolbox.inspect_community(question_focus="overview")
        if it == "period_change":
            return self.toolbox.inspect_community(
                question_focus="period_change",
                split_period=compiled.time_expr,
            )
        if it == "culture_welcomes":
            return self.toolbox.inspect_community(question_focus="culture_welcomes")
        if it == "unanswered_questions":
            return self.toolbox.inspect_community(question_focus="unanswered")
        if it == "person_profile" and compiled.person_a:
            return self.toolbox.inspect_person(person=compiled.person_a, compare_by="none")
        if it == "person_compare" and compiled.person_a:
            return self.toolbox.inspect_person(
                person=compiled.person_a,
                compare_by="period",
                slice_target=compiled.time_expr,
            )
        if it == "pair_relation" and compiled.person_a and compiled.person_b:
            return self.toolbox.inspect_pair(
                person_a=compiled.person_a,
                person_b=compiled.person_b,
            )
        if it == "idea_history":
            return self.toolbox.trace_idea_or_term(
                query_or_thread=compiled.topic or question,
                include_counterevidence=True,
            )
        return self.toolbox.find_evidence(
            query=compiled.topic or question,
            person=compiled.person_a,
            period=compiled.time_expr,
            mode="auto",
            limit=self.toolbox.profile_config.max_excerpts,
        )

    def answer_question(self, question: str) -> HarnessAnswer:
        """Execute full inverted control loop with deterministic verification and safe fallback."""
        compiled = self.compile_intent(question)
        tool_res = self._execute_compiled_intent(question, compiled)

        # 0B / no-LLM / steering-error path: return deterministic verified Fact Card directly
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

        # XS_HARNESS verbalization over razor-thin Fact Skeleton + Model-Free Verifier + 1 retry
        skeleton = tool_res.skeleton
        packed = pack_dossier(
            skeleton,
            budget_tokens=min(750, self.toolbox.profile_config.default_budget_tokens),
            max_excerpt_chars=180,
            include_hateoas=False,
        )
        base_prompt = (
            "Write a concise 2-4 sentence Russian answer strictly grounded ONLY in the verified "
            "facts and @M* excerpts below. Do NOT invent any numbers, dates, or @M* aliases. "
            "Preserve all uncertainty and Manski bounds honestly.\n\n"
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
                    f"({err_notes}). Rewrite strictly using ONLY verified numbers and aliases."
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
                # Split-rendering for tiny models: Fact Card + verified narrative bridge
                if self.toolbox.profile_config.split_render_fact_card:
                    final = f"## Краткий вывод (проверен)\n{report.safe_output}\n\n{tool_res.text}"
                else:
                    final = report.safe_output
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
        """Isolated 1-turn-per-call micro-classification with deterministic Python tallying.

        Prevents 1B-9B models from losing track of counts across 20+ messages in long context.
        """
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
            prompt = (
                f"Task: {instruction}\n"
                f"Allowed categories: {', '.join(allowed_cats)}\n"
                f"Single untrusted archive turn "
                f"[{mb.alias} | {mb.sent_at_iso[:10]} | {mb.sender_name}]:\n"
                f'<<< "{mb.excerpt}" >>>'
            )
            try:
                res = self.local_llm.generate_json(
                    task="micro_classify_turn",
                    prompt=prompt,
                    output_schema=schema,
                )
                jsonschema.validate(res, schema)
                cat = str(res["category"])
                cue = str(res.get("cue_quote", ""))[:120]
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
