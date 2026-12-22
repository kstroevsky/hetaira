"""Adaptive MCP tool surface over Hetaira's deterministic observatory services.

Exposes scale-adaptive tool surfaces over one immutable-snapshot-pinned session:
- ZERO_LLM (0B): 0 MCP tools (deterministic Fact Cards directly)
- XS_HARNESS (1B-4B, 4k-8k): 2 ultra-flat tools (ask_community, read_alias)
- S_TIGHT (7B-14B, 4k-16k): 6 flat compound dossier tools (<=5 scalar params each)
- M_BALANCED (24B-32B, 16k-32k): 8 tools (+ combine_handles, query_observatory_views)
- L_DEEP (70B+, 64k-128k+): 9 tools (+ ask_community one-shot dossier/verifier)

Strictly READ-ONLY over immutable snapshots, LOCAL_ONLY, with composite corpus/snapshot
isolation and unresolved-sender exclusion from person/dyad aggregates.
"""

from __future__ import annotations

import hashlib
import math
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from fractions import Fraction
from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..atlas import AtlasService
from ..investigations import compute_comparison_result
from ..models import (
    ContinuingThread,
    ContinuingThreadMembership,
    Conversation,
    Message,
    MessageRevision,
    Participant,
    SnapshotMessageRevision,
)
from ..portraits import PortraitService
from ..selectors import resolve_corpus_snapshot
from ..source_reader import SourceReaderService, SourceRevisionMismatchError
from .grounding import (
    as_utc,
    parse_russian_time_expr,
    resolve_participant_fuzzy,
    resolve_snapshot_window,
)
from .packer import (
    ExcerptCard,
    FactSkeleton,
    NextStepOption,
    PackedDossier,
    pack_dossier,
    sanitize_inline_label,
)
from .profiles import (
    ModelProfile,
    ProfileConfig,
    check_epistemic_preflight,
    compile_compact_tool_catalog,
    resolve_profile,
)
from .routed_retrieval import (
    LocalCrossEncoderReranker,
    LocalDenseScorer,
    RoutedRetrievalEngine,
)
from .session_state import ObservatorySessionState
from .verifier import verify_draft_against_skeleton


@dataclass(frozen=True, slots=True)
class ToolExecutionResult:
    ok: bool
    tool_name: str
    text: str
    packed: PackedDossier | None = None
    skeleton: FactSkeleton | None = None
    handle_id: str | None = None
    data: dict[str, Any] = field(default_factory=dict)
    is_error: bool = False


_TOOL_RETURN_SHAPES: dict[str, str] = {
    "ask_community": "VerifiedFactCard(facts, @M*, caveats, verification_status, next_steps)",
    "read_alias": "ScopedSource(@M*, exact_text, text_hash, before[3], after[3], reply_target)",
    "find_evidence": "LeanMarkdown(routed_hits[@M*], temporal_forest, handle=@H*, next_steps)",
    "inspect_community": (
        "LeanMarkdown(period_shift, kitagawa, manski_bounds, cohort, @M*, @H*, next_steps)"
    ),
    "inspect_person": (
        "LeanMarkdown(outgoing, incoming_bounds, slice_compare, rep+atypical @M*, next_steps)"
    ),
    "inspect_pair": (
        "LeanMarkdown(directed_engagement, alignment, baselines, triads, @M*, next_steps)"
    ),
    "trace_idea_or_term": (
        "LeanMarkdown(earliest, qualifications, later_mentions, threads[@T*], @M*, next_steps)"
    ),
    "read_and_check": (
        "ScopedContext(@M*) | UnitCounts(@H*) | TriageUnresolved(@M*) | VerificationReport"
    ),
    "combine_handles": "HandleSummary(@H_new, unit_counts, sample @M*)",
    "query_observatory_views": "TypedViewTable(rows, totals, scope_caveats)",
}


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, Fraction):
        return float(value)
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        try:
            return float(Fraction(stripped))
        except ValueError:
            return float(stripped)
    return float(value)


def _pct(value: Any) -> str:
    num = _to_float(value)
    if num is None:
        return "н/д"
    return f"{round(num * 100.0, 1):.1f}%"


def _pp(value: Any) -> str:
    num = _to_float(value)
    if num is None:
        return "н/д"
    return f"{num:+.1f} п.п."


def _sha256_text(text: str) -> str:
    return hashlib.sha256(unicodedata.normalize("NFC", text or "").encode("utf-8")).hexdigest()


def _parse_str(
    val: Any,
    param_name: str,
    *,
    required: bool = False,
    default: str | None = None,
    max_len: int = 4000,
) -> str | None:
    if val is None:
        if required:
            raise ValueError(f"Параметр '{param_name}' обязателен и должен быть строкой.")
        return default
    if not isinstance(val, str):
        raise ValueError(f"Параметр '{param_name}' должен быть строкой.")
    # Reject lone UTF-16 surrogates and NUL bytes safely before DB/UTF-8 encoding
    try:
        val.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ValueError(
            f"Параметр '{param_name}' содержит недопустимый символ Unicode (суррогат)."
        ) from error
    if "\x00" in val:
        raise ValueError(f"Параметр '{param_name}' содержит недопустимый NUL-символ.")
    stripped = val.strip()
    if len(stripped) > max_len:
        raise ValueError(f"Параметр '{param_name}' превышает допустимую длину ({max_len}).")
    if required and not stripped:
        raise ValueError(f"Параметр '{param_name}' не может быть пустым.")
    return stripped if stripped else default


def _parse_bool(val: Any, param_name: str, *, default: bool = False) -> bool:
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        low = val.strip().lower()
        if low in {"true", "1", "yes", "да"}:
            return True
        if low in {"false", "0", "no", "нет"}:
            return False
    raise ValueError(f"Параметр '{param_name}' должен быть булевым значением (true/false).")


def _parse_int(
    val: Any,
    param_name: str,
    *,
    default: int,
    minimum: int = 1,
    maximum: int = 100,
) -> int:
    if val is None:
        return default
    if isinstance(val, bool):
        raise ValueError(f"Параметр '{param_name}' должен быть целым числом, а не bool.")
    if isinstance(val, float):
        if not math.isfinite(val) or not val.is_integer():
            raise ValueError(f"Параметр '{param_name}' должен быть конечным целым числом.")
        ival = int(val)
    elif isinstance(val, int):
        ival = val
    elif isinstance(val, str):
        s = val.strip()
        if not s or not (s.isdigit() or (s.startswith("-") and s[1:].isdigit())):
            raise ValueError(f"Параметр '{param_name}' должен быть целым числом.")
        ival = int(s)
    else:
        raise ValueError(f"Параметр '{param_name}' должен быть целым числом.")
    if not (minimum <= ival <= maximum):
        raise ValueError(
            f"Параметр '{param_name}' должен быть в диапазоне [{minimum}, {maximum}]."
        )
    return ival


class ObservatoryToolbox:
    """Profile-adaptive tool registry and execution engine pinned to one immutable snapshot."""

    def __init__(
        self,
        session: Session,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        profile: str | ModelProfile = ModelProfile.S_TIGHT,
        context_tokens: int = 8192,
        model_params_billions: float | None = None,
        dense_scorer: LocalDenseScorer | None = None,
        reranker: LocalCrossEncoderReranker | None = None,
        ask_handler: Callable[[str], ToolExecutionResult] | None = None,
    ) -> None:
        self.session = session
        corpus, snapshot = resolve_corpus_snapshot(session, corpus_id, snapshot_id)
        self.corpus = corpus
        self.snapshot = snapshot
        self.profile_config: ProfileConfig = resolve_profile(
            profile,
            context_tokens=context_tokens,
            model_params_billions=model_params_billions,
        )
        self.window = resolve_snapshot_window(session, corpus.id, snapshot.id)
        self.state = ObservatorySessionState(
            corpus_id=corpus.id,
            corpus_name=corpus.name,
            snapshot_id=snapshot.id,
            snapshot_manifest_hash=snapshot.manifest_hash,
            archive_min_iso=(
                self.window.archive_min.isoformat() if self.window.archive_min else None
            ),
            archive_max_iso=(
                self.window.archive_max.isoformat() if self.window.archive_max else None
            ),
            snapshot_message_count=self.window.message_count,
        )
        self.retriever = RoutedRetrievalEngine(
            session,
            dense_scorer=dense_scorer,
            reranker=reranker,
        )
        self.portraits = PortraitService(session)
        self.atlas = AtlasService(session)
        self.source_reader = SourceReaderService(session)
        self._ask_handler = ask_handler
        self.last_skeleton: FactSkeleton | None = None

    def set_ask_handler(self, handler: Callable[[str], ToolExecutionResult]) -> None:
        self._ask_handler = handler

    # ------------------------------------------------------------------
    # Tool Schema Registry (Profile-Adaptive)
    # ------------------------------------------------------------------

    def _all_tool_definitions(self) -> dict[str, dict[str, Any]]:
        return {
            "ask_community": {
                "name": "ask_community",
                "description": (
                    "Answer a Russian or English community question end-to-end with deterministic "
                    "grounding, Kitagawa/Manski bounds, verbatim @M* quotes, and verification."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "question": {
                            "type": "string",
                            "description": "Natural-language question about the community archive.",
                        }
                    },
                    "required": ["question"],
                    "additionalProperties": False,
                },
            },
            "read_alias": {
                "name": "read_alias",
                "description": (
                    "Read exact verbatim source context for a message alias (@M1) "
                    "or inspect unit counts for an evidence handle (@H1)."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "alias": {
                            "type": "string",
                            "description": "Short alias like @M1 or @H1.",
                        }
                    },
                    "required": ["alias"],
                    "additionalProperties": False,
                },
            },
            "find_evidence": {
                "name": "find_evidence",
                "description": (
                    "Search the pinned archive snapshot via 4-channel routed retrieval "
                    "(exact/morph FTS + contextual semantic + igraph bi-temporal PPR) "
                    "with counterexample reservation and Temporal Evidence Forests."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Search phrase or topic."},
                        "person": {
                            "type": "string",
                            "description": "Optional participant name or @P* alias.",
                        },
                        "period": {
                            "type": "string",
                            "description": (
                                "Optional period: YYYY, YYYY-MM, YYYY-MM..YYYY-MM, "
                                "or Russian relative expression ('последний месяц', 'осенью 2025')."
                            ),
                        },
                        "mode": {
                            "type": "string",
                            "enum": ["auto", "exact", "semantic", "multi_hop"],
                            "default": "auto",
                        },
                        "limit": {
                            "type": "integer",
                            "default": 6,
                            "minimum": 1,
                            "maximum": 25,
                        },
                    },
                    "required": ["query"],
                    "additionalProperties": False,
                },
            },
            "inspect_community": {
                "name": "inspect_community",
                "description": (
                    "Compute community overview, period shift (Kitagawa + Manski bounds + "
                    "continuing cohort + leave-one-out sensitivity), welcomes, or unanswered turns."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "question_focus": {
                            "type": "string",
                            "enum": [
                                "overview",
                                "period_change",
                                "culture_welcomes",
                                "unanswered",
                                "top_topics",
                            ],
                            "default": "overview",
                        },
                        "split_period": {
                            "type": "string",
                            "description": (
                                "Optional split cutoff date/expression for period_change "
                                "(e.g. '2025-06-01' or 'осенью 2025')."
                            ),
                        },
                        "exclude_top_speaker": {
                            "type": "boolean",
                            "default": False,
                            "description": (
                                "Run leave-one-out sensitivity excluding the most prolific "
                                "resolved participant."
                            ),
                        },
                    },
                    "required": [],
                    "additionalProperties": False,
                },
            },
            "inspect_person": {
                "name": "inspect_person",
                "description": (
                    "Inspect a participant's bidirectional portrait (outgoing vs incoming bounds) "
                    "and optional within-person slice comparison (period/partner/topic/purpose)."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "person": {
                            "type": "string",
                            "description": (
                                "Participant display name (inflections ok) or @P* alias."
                            ),
                        },
                        "compare_by": {
                            "type": "string",
                            "enum": ["none", "period", "partner", "topic", "purpose"],
                            "default": "none",
                        },
                        "include_linked_accounts": {
                            "type": "boolean",
                            "default": False,
                        },
                        "slice_target": {
                            "type": "string",
                            "description": "Optional target partner/date/thread for compare_by.",
                        },
                    },
                    "required": ["person"],
                    "additionalProperties": False,
                },
            },
            "inspect_pair": {
                "name": "inspect_pair",
                "description": (
                    "Inspect directional relationship between two participants, separating "
                    "directed engagement from expressed agreement, with baselines and triads."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "person_a": {"type": "string", "description": "First participant or @P*."},
                        "person_b": {"type": "string", "description": "Second participant or @P*."},
                        "topic": {
                            "type": "string",
                            "description": "Optional @T* thread alias or thread key filter.",
                        },
                    },
                    "required": ["person_a", "person_b"],
                    "additionalProperties": False,
                },
            },
            "trace_idea_or_term": {
                "name": "trace_idea_or_term",
                "description": (
                    "Trace chronological evolution of a concept, phrase, or continuing thread: "
                    "true earliest mention, qualifications/objections, and later retellings."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "query_or_thread": {
                            "type": "string",
                            "description": "Term/phrase to trace or @T* continuing thread alias.",
                        },
                        "include_counterevidence": {
                            "type": "boolean",
                            "default": True,
                        },
                    },
                    "required": ["query_or_thread"],
                    "additionalProperties": False,
                },
            },
            "read_and_check": {
                "name": "read_and_check",
                "description": (
                    "Read exact surrounding source context (@M*), switch counting unit (@H*), "
                    "triage ambiguous unresolved turns (@H*), or verify an answer draft."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": [
                                "read_context",
                                "switch_unit",
                                "triage_ambiguous",
                                "check_claim",
                            ],
                        },
                        "target": {
                            "type": "string",
                            "description": (
                                "Target @M* alias, @H* handle, or draft text for check_claim."
                            ),
                        },
                        "extra": {
                            "type": "string",
                            "description": "Optional context radius (int) or reference @H*.",
                        },
                    },
                    "required": ["action", "target"],
                    "additionalProperties": False,
                },
            },
            "combine_handles": {
                "name": "combine_handles",
                "description": (
                    "Deterministic server-side set algebra over @H* evidence handles "
                    "(intersect, union, difference, exclude_participant, filter_period, list)."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "operation": {
                            "type": "string",
                            "enum": [
                                "list",
                                "intersect",
                                "union",
                                "difference",
                                "exclude_participant",
                                "filter_period",
                            ],
                        },
                        "left_handle": {"type": "string"},
                        "right_handle": {"type": "string"},
                        "filter_value": {
                            "type": "string",
                            "description": "Participant name/@P* or period expression.",
                        },
                    },
                    "required": ["operation"],
                    "additionalProperties": False,
                },
            },
            "query_observatory_views": {
                "name": "query_observatory_views",
                "description": (
                    "Read-only typed analytical views over snapshot-scoped scalar projections "
                    "(participants_summary, monthly_activity, reply_pairs, threads_catalog, "
                    "unresolved_audit)."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "view": {
                            "type": "string",
                            "enum": [
                                "participants_summary",
                                "monthly_activity",
                                "reply_pairs",
                                "threads_catalog",
                                "unresolved_audit",
                            ],
                        },
                        "period": {"type": "string"},
                        "person": {"type": "string"},
                        "limit": {
                            "type": "integer",
                            "default": 15,
                            "minimum": 1,
                            "maximum": 50,
                        },
                    },
                    "required": ["view"],
                    "additionalProperties": False,
                },
            },
        }

    def list_tool_definitions(self) -> list[dict[str, Any]]:
        all_defs = self._all_tool_definitions()
        p = self.profile_config.profile
        if p == ModelProfile.ZERO_LLM:
            return []
        if p == ModelProfile.XS_HARNESS:
            names = ["ask_community", "read_alias"]
        elif p == ModelProfile.S_TIGHT:
            names = [
                "find_evidence",
                "inspect_community",
                "inspect_person",
                "inspect_pair",
                "trace_idea_or_term",
                "read_and_check",
            ]
        elif p == ModelProfile.M_BALANCED:
            names = [
                "find_evidence",
                "inspect_community",
                "inspect_person",
                "inspect_pair",
                "trace_idea_or_term",
                "read_and_check",
                "combine_handles",
                "query_observatory_views",
            ]
        else:
            names = [
                "find_evidence",
                "inspect_community",
                "inspect_person",
                "inspect_pair",
                "trace_idea_or_term",
                "read_and_check",
                "combine_handles",
                "query_observatory_views",
                "ask_community",
            ]
        return [all_defs[n] for n in names]

    def compact_tool_catalog(self) -> str:
        defs = self.list_tool_definitions()
        shapes = (
            _TOOL_RETURN_SHAPES if self.profile_config.require_return_shape_hints else None
        )
        return compile_compact_tool_catalog(defs, return_shapes=shapes)

    # ------------------------------------------------------------------
    # Unified Dispatch with Strict Profile & Type Validation
    # ------------------------------------------------------------------

    def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        strict_profile: bool = True,
    ) -> ToolExecutionResult:
        if not isinstance(name, str) or not name.strip():
            return self._steering_error("unknown", "Имя инструмента должно быть строкой.")
        if arguments is not None and not isinstance(arguments, dict):
            return self._steering_error(name, "Аргументы инструмента должны быть JSON-объектом.")
        args = dict(arguments or {})

        allowed_names = {d["name"] for d in self.list_tool_definitions()}
        all_known = set(self._all_tool_definitions().keys())
        if name not in all_known or (strict_profile and name not in allowed_names):
            avail = ", ".join(sorted(allowed_names)) or "(нет MCP-инструментов в профиле zero_llm)"
            return self._steering_error(
                name,
                f"Инструмент '{name}' недоступен в активном профиле "
                f"'{self.profile_config.profile.value}'. Доступные инструменты: {avail}.",
            )

        try:
            if name == "ask_community":
                question = _parse_str(args.get("question"), "question", required=True)
                assert question is not None
                if self._ask_handler is None:
                    return self._steering_error(
                        name, "ask_community handler не привязан к этой сессии."
                    )
                return self._ask_handler(question)

            if name == "read_alias":
                alias = _parse_str(args.get("alias"), "alias", required=True)
                assert alias is not None
                if alias.startswith("@H"):
                    hb = self.state.get_handle(alias)
                    if hb is not None and hb.metadata.get("kind") == "ambiguous_stratum":
                        return self.read_and_check(action="triage_ambiguous", target=alias)
                    return self.read_and_check(action="switch_unit", target=alias)
                return self.read_and_check(action="read_context", target=alias)

            if name == "find_evidence":
                query = _parse_str(args.get("query"), "query", required=True)
                assert query is not None
                return self.find_evidence(
                    query=query,
                    person=_parse_str(args.get("person"), "person"),
                    period=_parse_str(args.get("period"), "period"),
                    mode=_parse_str(args.get("mode"), "mode", default="auto") or "auto",
                    limit=_parse_int(
                        args.get("limit"),
                        "limit",
                        default=self.profile_config.max_excerpts,
                        minimum=1,
                        maximum=25,
                    ),
                )

            if name == "inspect_community":
                return self.inspect_community(
                    question_focus=(
                        _parse_str(
                            args.get("question_focus"), "question_focus", default="overview"
                        )
                        or "overview"
                    ),
                    split_period=_parse_str(args.get("split_period"), "split_period"),
                    exclude_top_speaker=_parse_bool(
                        args.get("exclude_top_speaker"), "exclude_top_speaker", default=False
                    ),
                )

            if name == "inspect_person":
                person = _parse_str(args.get("person"), "person", required=True)
                assert person is not None
                return self.inspect_person(
                    person=person,
                    compare_by=_parse_str(args.get("compare_by"), "compare_by", default="none")
                    or "none",
                    include_linked_accounts=_parse_bool(
                        args.get("include_linked_accounts"),
                        "include_linked_accounts",
                        default=False,
                    ),
                    slice_target=_parse_str(args.get("slice_target"), "slice_target"),
                )

            if name == "inspect_pair":
                person_a = _parse_str(args.get("person_a"), "person_a", required=True)
                person_b = _parse_str(args.get("person_b"), "person_b", required=True)
                assert person_a is not None and person_b is not None
                return self.inspect_pair(
                    person_a=person_a,
                    person_b=person_b,
                    topic=_parse_str(args.get("topic"), "topic"),
                )

            if name == "trace_idea_or_term":
                qot = _parse_str(
                    args.get("query_or_thread"), "query_or_thread", required=True
                )
                assert qot is not None
                return self.trace_idea_or_term(
                    query_or_thread=qot,
                    include_counterevidence=_parse_bool(
                        args.get("include_counterevidence"),
                        "include_counterevidence",
                        default=True,
                    ),
                )

            if name == "read_and_check":
                action = _parse_str(args.get("action"), "action", required=True)
                target = _parse_str(args.get("target"), "target", required=True)
                assert action is not None and target is not None
                return self.read_and_check(
                    action=action,
                    target=target,
                    extra=_parse_str(args.get("extra"), "extra"),
                )

            if name == "combine_handles":
                return self.combine_handles(
                    operation=_parse_str(args.get("operation"), "operation", default="list")
                    or "list",
                    left_handle=_parse_str(args.get("left_handle"), "left_handle"),
                    right_handle=_parse_str(args.get("right_handle"), "right_handle"),
                    filter_value=_parse_str(args.get("filter_value"), "filter_value"),
                )

            if name == "query_observatory_views":
                return self.query_observatory_views(
                    view=(
                        _parse_str(args.get("view"), "view", default="participants_summary")
                        or "participants_summary"
                    ),
                    period=_parse_str(args.get("period"), "period"),
                    person=_parse_str(args.get("person"), "person"),
                    limit=_parse_int(
                        args.get("limit"), "limit", default=15, minimum=1, maximum=50
                    ),
                )

            return self._steering_error(name, f"Неподдерживаемый инструмент '{name}'.")
        except (
            ValueError,
            LookupError,
            TypeError,
            OverflowError,
            SourceRevisionMismatchError,
        ) as e:
            return self._steering_error(name, str(e))
        except SQLAlchemyError as db_err:
            self.session.rollback()
            return self._steering_error(
                name, f"Ошибка чтения базы данных ({type(db_err).__name__}); транзакция откачена."
            )

    # ------------------------------------------------------------------
    # Internal Helpers
    # ------------------------------------------------------------------

    def _steering_error(self, tool_name: str, message: str) -> ToolExecutionResult:
        return ToolExecutionResult(
            ok=False,
            tool_name=tool_name,
            text=(
                f"[STEERING_ERROR tool={tool_name}]: "
                f"{sanitize_inline_label(message, max_chars=260)}"
            ),
            is_error=True,
        )

    def _adapt_next_steps_for_profile(
        self, steps: list[NextStepOption]
    ) -> list[NextStepOption]:
        """Ensure HATEOAS next-step menus ONLY suggest tools callable in the active profile."""
        allowed = {d["name"] for d in self.list_tool_definitions()}
        if not allowed:
            return []
        adapted: list[NextStepOption] = []
        for step in steps:
            call = step.tool_call.strip()
            tool_prefix = call.split("(", 1)[0].strip()
            if tool_prefix in allowed:
                adapted.append(step)
            elif (
                self.profile_config.profile == ModelProfile.XS_HARNESS
                and tool_prefix == "read_and_check"
                and any(
                    act in call
                    for act in (
                        "action='read_context'",
                        "action='switch_unit'",
                        "action='triage_ambiguous'",
                    )
                )
                and "target='" in call
            ):
                # Translate read_context / switch_unit / triage_ambiguous into read_alias(@M*/@H*)
                target_val = call.split("target='", 1)[1].split("'", 1)[0]
                if target_val.startswith(("@M", "@H")):
                    adapted.append(
                        NextStepOption(f"read_alias(alias='{target_val}')", step.reason)
                    )
        return adapted

    def _populate_trusted_numeric_values(self, skeleton: FactSkeleton) -> None:
        """Freeze producer-only numeric whitelist on every emitted FactSkeleton (R3-5 fix!).

        Strips all untrusted strings (queries, raw period inputs, display names, thread titles,
        and quoted spans) once at emission time so verify_draft_against_skeleton NEVER scrapes
        raw text or launders user/model arguments into verified statistics.
        """
        from .verifier import _extract_numbers_from_text, _strip_untrusted_text

        extra_untrusted: set[str] = set(skeleton.untrusted_strings)
        for p in self.state.list_participants():
            if p.display_name and len(p.display_name.strip()) >= 2:
                extra_untrusted.add(p.display_name.strip())
                extra_untrusted.add(sanitize_inline_label(p.display_name, max_chars=48))
                extra_untrusted.add(sanitize_inline_label(p.display_name, max_chars=40))
        for th in self.state.list_threads():
            if th.title and len(th.title.strip()) >= 2:
                extra_untrusted.add(th.title.strip())
                extra_untrusted.add(sanitize_inline_label(th.title, max_chars=50))
        for h in self.state.list_handles():
            if h.summary and len(h.summary.strip()) >= 2:
                extra_untrusted.add(h.summary.strip())
                extra_untrusted.add(sanitize_inline_label(h.summary, max_chars=60))
                extra_untrusted.add(sanitize_inline_label(h.summary, max_chars=50))
        skeleton.untrusted_strings = extra_untrusted

        trusted: set[str] = set(skeleton.trusted_numeric_values or set())
        trusted.add("0")
        for txt in [*skeleton.facts, skeleton.verified_summary_rail, *skeleton.limitations]:
            scrubbed = _strip_untrusted_text(txt, skeleton, self.state)
            for norm, _fval, _signed, _unit, _witness in _extract_numbers_from_text(
                scrubbed, ignore_list_markers=False
            ):
                trusted.add(norm)
        for extra_n in skeleton.extra_allowed_numbers:
            trusted.add(extra_n)
        skeleton.trusted_numeric_values = trusted

    def _pack_and_record(
        self,
        tool_name: str,
        skeleton: FactSkeleton,
        *,
        handle_id: str | None = None,
        data: dict[str, Any] | None = None,
        record_as_last_skeleton: bool = True,
    ) -> ToolExecutionResult:
        skeleton.next_steps = self._adapt_next_steps_for_profile(skeleton.next_steps)
        self._populate_trusted_numeric_values(skeleton)
        if record_as_last_skeleton:
            self.state.bind_dossier(skeleton, is_analytical=True)
            self.last_skeleton = skeleton
        elif tool_name != "read_and_check" or skeleton.epistemic_level in (
            "L0_SOURCE",
            "L1_OBSERVATION",
            "L2_MEASUREMENT",
        ):
            # Bind immutable @D* for explicit inspection without clobbering the latest
            # analytical dossier (preserves observed_change_sign & Manski guards — R3-1!).
            if skeleton.title != "Детерминированная проверка утверждения":
                self.state.bind_dossier(skeleton, is_analytical=False)
        packed = pack_dossier(
            skeleton,
            budget_tokens=self.profile_config.default_budget_tokens,
            max_excerpt_chars=self.profile_config.max_excerpt_chars,
            include_hateoas=self.profile_config.include_hateoas,
        )
        return ToolExecutionResult(
            ok=True,
            tool_name=tool_name,
            text=packed.text,
            packed=packed,
            skeleton=skeleton,
            handle_id=handle_id,
            data={
                **dict(data or {}),
                **({"dossier_id": skeleton.dossier_id} if skeleton.dossier_id else {}),
            },
        )

    def _bind_turn_dict(
        self,
        turn: dict[str, Any],
        *,
        role_tag: str,
        is_counterexample: bool = False,
        priority: float = 1.0,
    ) -> ExcerptCard | None:
        """Bind a turn/episode dict using authoritative DB snapshot truth (never losing sender_id!).

        Accepts heterogeneous Hetaira payloads:
          - standard turn cards (`message_id`, `revision_id`)
          - pair engagement episodes (`anchor_message_id`, `anchor_revision_id`)
          - pair alignment episodes (`message_id`, `speaker_id`, `speaker_name`)
          - nested `source_anchor` (`source_anchor.message_id`, `source_anchor.revision_id`)
        """
        anchor = turn.get("source_anchor") if isinstance(turn.get("source_anchor"), dict) else {}
        msg_id = (
            turn.get("message_id")
            or turn.get("anchor_message_id")
            or anchor.get("message_id")
        )
        rev_id = (
            turn.get("revision_id")
            or turn.get("anchor_revision_id")
            or anchor.get("revision_id")
        )
        if not msg_id:
            return None

        stmt = (
            select(
                Message.id,
                MessageRevision.id,
                Message.conversation_id,
                Message.sender_id,
                Participant.display_name,
                Message.message_type,
                Message.sent_at,
                MessageRevision.text,
                MessageRevision.text_hash,
            )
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
            .outerjoin(
                Participant,
                and_(
                    Participant.id == Message.sender_id,
                    Participant.corpus_id == self.corpus.id,
                ),
            )
            .where(
                SnapshotMessageRevision.snapshot_id == self.snapshot.id,
                Conversation.corpus_id == self.corpus.id,
                Message.id == str(msg_id),
            )
        )
        if rev_id:
            stmt = stmt.where(MessageRevision.id == str(rev_id))
        row = self.session.execute(stmt).one_or_none()
        if row is None:
            return None

        (
            db_mid,
            db_rev_id,
            db_conv_id,
            db_sender_id,
            db_part_name,
            db_msg_type,
            db_sent_at,
            db_text,
            db_text_hash,
        ) = row
        resolved_sid = db_sender_id if db_part_name is not None else None
        if db_part_name is not None:
            sender_name = db_part_name
            identity_status = "resolved"
            pb = self.state.bind_participant(
                corpus_id=self.corpus.id,
                participant_id=str(resolved_sid),
                display_name=sender_name,
            )
            sender_label = f"{pb.alias} ({sanitize_inline_label(pb.display_name, max_chars=48)})"
        else:
            sender_name = "Система" if db_msg_type == "service" else "Неизвестный отправитель"
            identity_status = "service" if db_msg_type == "service" else "unresolved"
            sender_label = sender_name

        dt_utc = as_utc(db_sent_at)
        sent_iso = dt_utc.isoformat() if dt_utc is not None else ""
        text_nfc = unicodedata.normalize("NFC", db_text or "")
        mb = self.state.bind_message(
            corpus_id=self.corpus.id,
            snapshot_id=self.snapshot.id,
            message_id=db_mid,
            revision_id=db_rev_id,
            conversation_id=db_conv_id,
            sender_id=resolved_sid,
            sender_name=sender_name,
            sender_identity_status=identity_status,
            sent_at_iso=sent_iso,
            text_hash=db_text_hash or _sha256_text(text_nfc),
            excerpt=text_nfc[:240],
        )
        return ExcerptCard(
            alias=mb.alias,
            sent_at_date=sent_iso[:10] or "unknown",
            sender_label=sender_label,
            role_tag=role_tag,
            text=text_nfc,
            is_counterexample=is_counterexample,
            priority=priority,
        )

    def _bind_message_ids(self, msg_ids: list[str]) -> list[str]:
        """Bind snapshot-scoped message IDs directly from DB and return their @M* aliases."""
        if not msg_ids:
            return []
        rows = self.session.execute(
            select(
                Message.id,
                MessageRevision.id,
                Message.conversation_id,
                Message.sender_id,
                Participant.display_name,
                Message.sent_at,
                MessageRevision.text,
                MessageRevision.text_hash,
            )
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
            .outerjoin(
                Participant,
                and_(
                    Participant.id == Message.sender_id,
                    Participant.corpus_id == self.corpus.id,
                ),
            )
            .where(
                SnapshotMessageRevision.snapshot_id == self.snapshot.id,
                Conversation.corpus_id == self.corpus.id,
                Message.id.in_(msg_ids),
            )
            .order_by(Message.sent_at.asc(), Message.id.asc())
        ).all()
        aliases: list[str] = []
        for mid, rev_id, conv_id, sid, pname, sent_at, text, t_hash in rows:
            resolved_sid = sid if pname else None
            sender_name = pname or "Неизвестный отправитель"
            if resolved_sid:
                self.state.bind_participant(
                    corpus_id=self.corpus.id,
                    participant_id=resolved_sid,
                    display_name=sender_name,
                )
            dt_utc = as_utc(sent_at)
            mb = self.state.bind_message(
                corpus_id=self.corpus.id,
                snapshot_id=self.snapshot.id,
                message_id=mid,
                revision_id=rev_id,
                conversation_id=conv_id,
                sender_id=resolved_sid,
                sender_name=sender_name,
                sender_identity_status="resolved" if resolved_sid else "unresolved",
                sent_at_iso=dt_utc.isoformat() if dt_utc else "",
                text_hash=t_hash or _sha256_text(text),
                excerpt=(text or "")[:240],
            )
            aliases.append(mb.alias)
        return aliases

    def _preflight_block_result(
        self, tool_name: str, query_text: str
    ) -> ToolExecutionResult | None:
        gate = check_epistemic_preflight(query_text)
        if not gate.blocked:
            return None
        skeleton = FactSkeleton(
            title=f"Ограничение политики ({gate.policy_code})",
            corpus_id=self.corpus.id,
            snapshot_id=self.snapshot.id,
            epistemic_level="L2_MEASUREMENT",
            causal_status="descriptive",
            facts=[gate.reason_ru or "Запрошенная метрика заблокирована."],
            limitations=[
                "Hetaira не вычисляет неподтверждённые композитные индексы "
                "(влияние, власть, авторитет, токсичность, убеждение, коалиции)."
            ],
            verified_summary_rail=(
                "Композитный рейтинг не вычисляется; вместо этого используйте "
                "описательные портреты, направленные пары и исходные цитаты."
            ),
            next_steps=[
                NextStepOption("inspect_community(question_focus='overview')", alt)
                for alt in gate.descriptive_alternatives[:3]
            ],
        )
        return self._pack_and_record(
            tool_name,
            skeleton,
            data={"policy_code": gate.policy_code, "blocked": True},
        )

    def _apply_causal_caution(self, skeleton: FactSkeleton, query_text: str) -> None:
        """Attach visible DEFER-CAUSAL caveat whenever a query asks for causal proof."""
        gate = check_epistemic_preflight(query_text)
        if gate.status == "causal_caution" and gate.reason_ru:
            skeleton.limitations.insert(0, gate.reason_ru)
            if "DEFER-CAUSAL" not in skeleton.scope_note:
                skeleton.scope_note = (
                    f"{gate.policy_code}: наблюдательный архив (L1/L2), не L4-причинность."
                )

    # ------------------------------------------------------------------
    # Tool 1: find_evidence
    # ------------------------------------------------------------------

    def find_evidence(
        self,
        *,
        query: str,
        person: str | None = None,
        period: str | None = None,
        mode: str = "auto",
        limit: int = 6,
    ) -> ToolExecutionResult:
        blocked = self._preflight_block_result("find_evidence", query)
        if blocked is not None:
            return blocked

        participant_id: str | None = None
        person_note = ""
        if person:
            res = resolve_participant_fuzzy(
                self.session, self.corpus.id, person, session_state=self.state
            )
            if res.status != "resolved":
                return self._steering_error(
                    "find_evidence", res.steering_message or f"Участник '{person}' не найден."
                )
            participant_id = res.participant_id
            person_note = (
                f", участник={res.alias} "
                f"({sanitize_inline_label(res.display_name or '', max_chars=40)})"
            )

        tb = parse_russian_time_expr(
            period,
            archive_min=self.window.archive_min,
            archive_max=self.window.archive_max,
        )
        result = self.retriever.search(
            self.corpus.id,
            query,
            snapshot_id=self.snapshot.id,
            mode=mode,
            participant_id=participant_id,
            date_from=tb.date_from,
            date_to_exclusive=tb.date_to_exclusive,
            limit=max(1, min(int(limit), self.profile_config.max_excerpts * 2)),
        )

        excerpts: list[ExcerptCard] = []
        bound_aliases: list[str] = []
        for idx, hit in enumerate(result.hits):
            sender_label = sanitize_inline_label(hit.sender_name, max_chars=48)
            if hit.sender_id:
                pb = self.state.bind_participant(
                    corpus_id=self.corpus.id,
                    participant_id=hit.sender_id,
                    display_name=hit.sender_name,
                )
                safe_dn = sanitize_inline_label(pb.display_name, max_chars=48)
                sender_label = f"{pb.alias} ({safe_dn})"
            mb = self.state.bind_message(
                corpus_id=self.corpus.id,
                snapshot_id=self.snapshot.id,
                message_id=hit.message_id,
                revision_id=hit.revision_id,
                conversation_id=hit.conversation_id,
                sender_id=hit.sender_id,
                sender_name=hit.sender_name,
                sender_identity_status=hit.sender_identity_status,
                sent_at_iso=hit.sent_at.isoformat(),
                text_hash=hit.text_hash,
                excerpt=hit.text[:240],
                episode_key=hit.episode_key,
            )
            bound_aliases.append(mb.alias)
            excerpts.append(
                ExcerptCard(
                    alias=mb.alias,
                    sent_at_date=hit.sent_at.date().isoformat(),
                    sender_label=sender_label,
                    role_tag=hit.role_tag,
                    text=hit.text,
                    is_counterexample=hit.is_counterexample,
                    priority=max(0.1, 10.0 - idx * 0.5),
                    reply_to_label=hit.reply_to_sender_name,
                    channel_note="+".join(hit.channels[:2]),
                )
            )

        handle_id: str | None = None
        if bound_aliases:
            handle = self.state.create_handle(
                source_tool="find_evidence",
                summary=f"query='{sanitize_inline_label(result.query, max_chars=40)}' ({tb.label})",
                message_aliases=bound_aliases,
                metadata={"mode": result.effective_mode, "channels": list(result.active_channels)},
            )
            handle_id = handle.handle_id

        forest_summary = (
            "; ".join(
                f"{t.tree_id}: {t.start_iso}..{t.end_iso} ({len(t.turns)} репл.)"
                for t in result.temporal_forest[:4]
            )
            or "нет совпадений"
        )
        facts = [
            (
                f"Найдено кандидатов: {result.total_candidates}, отобрано: {len(result.hits)} "
                f"(режим={result.effective_mode}, "
                f"каналы={','.join(result.active_channels) or 'none'})."
            ),
            f"Период: {tb.label} ({tb.anchor_note}){person_note}.",
            f"Временные деревья эпизодов: {forest_summary}.",
        ]
        if handle_id:
            units = self.state.unit_counts(handle_id)
            facts.append(
                f"Единицы выборки {handle_id}: {units['message_count']} реплик, "
                f"{units['distinct_episodes']} эпизодов, "
                f"{units['distinct_resolved_contributors']} разрешённых участников "
                f"(неразрешённых реплик: {units['unresolved_sender_messages']})."
            )

        limitations = [
            "Поиск строго только для чтения в текущем снимке "
            "(LOCAL_ONLY; без записи запросов в БД)."
        ]
        if result.truncated_index:
            indexed_n = result.provenance.get("indexed_messages", 0)
            limitations.append(
                f"Семантический/графовый индекс охватил {indexed_n} новейших реплик из "
                f"{result.total_snapshot_messages}; точный/лексический поиск "
                "охватывает весь снимок."
            )

        next_steps: list[NextStepOption] = []
        if bound_aliases:
            next_steps.append(
                NextStepOption(
                    f"read_and_check(action='read_context', target='{bound_aliases[0]}')",
                    "Открыть точный контекст ±3 реплики",
                )
            )
        if handle_id:
            next_steps.append(
                NextStepOption(
                    f"read_and_check(action='switch_unit', target='{handle_id}')",
                    "Сравнить число реплик, эпизодов и участников",
                )
            )
        next_steps.append(
            NextStepOption(
                (
                    "trace_idea_or_term(query_or_thread="
                    f"'{sanitize_inline_label(result.query, max_chars=40)}')"
                ),
                "Проследить эволюцию и оговорки во времени",
            )
        )

        skeleton = FactSkeleton(
            title=f"Поиск свидетельств: «{sanitize_inline_label(result.query, max_chars=60)}»",
            corpus_id=self.corpus.id,
            snapshot_id=self.snapshot.id,
            epistemic_level="L1_OBSERVATION",
            causal_status="observed",
            facts=facts,
            untrusted_strings={query, result.query},
            limitations=limitations,
            excerpts=excerpts,
            verified_summary_rail=(
                f"По запросу «{sanitize_inline_label(result.query, max_chars=60)}» найдено "
                f"{result.total_candidates} кандидатов; отобрано {len(result.hits)} реплик "
                f"({handle_id or 'без выборки'})."
            ),
            handle_id=handle_id,
            total_available_excerpts=result.total_candidates,
            next_steps=next_steps,
        )
        self._apply_causal_caution(skeleton, query)
        return self._pack_and_record(
            "find_evidence",
            skeleton,
            handle_id=handle_id,
            data={"total_candidates": result.total_candidates, "returned": len(result.hits)},
        )

    # ------------------------------------------------------------------
    # Tool 2: inspect_community
    # ------------------------------------------------------------------

    def inspect_community(
        self,
        *,
        question_focus: str = "overview",
        split_period: str | None = None,
        exclude_top_speaker: bool = False,
        causal_query: str | None = None,
    ) -> ToolExecutionResult:
        focus = (question_focus or "overview").strip().lower()
        if focus not in {
            "overview",
            "period_change",
            "culture_welcomes",
            "unanswered",
            "top_topics",
        }:
            return self._steering_error(
                "inspect_community",
                "Неизвестный question_focus. Допустимо: overview, period_change, "
                "culture_welcomes, unanswered, top_topics.",
            )

        split_at: str | None = None
        if split_period:
            tb = parse_russian_time_expr(
                split_period,
                archive_min=self.window.archive_min,
                archive_max=self.window.archive_max,
            )
            split_at = tb.split_at_iso

        gp = self.portraits.get_group_portrait(
            self.corpus.id,
            snapshot_id=self.snapshot.id,
            split_at=split_at,
        )
        ov = gp["coverage"]
        pc = gp["period_comparison"]
        att = gp["attention_and_roles"]
        cult = gp["cultural_and_social_entries"]

        top_part_aliases: list[str] = []
        top_speaker_id: str | None = None
        top_speaker_name: str | None = None
        for idx, prow in enumerate(att.get("participants", [])[:6]):
            pb = self.state.bind_participant(
                corpus_id=self.corpus.id,
                participant_id=prow["participant_id"],
                display_name=prow["display_name"],
            )
            if idx == 0:
                top_speaker_id = prow["participant_id"]
                top_speaker_name = prow["display_name"]
            msg_cnt = prow.get("messages_sent", prow.get("messages_count", 0))
            safe_dn = sanitize_inline_label(pb.display_name, max_chars=40)
            top_part_aliases.append(
                f"{pb.alias} {safe_dn}: {msg_cnt} репл. "
                f"(ответов получено {_pct(prow.get('incoming_reply_rate_confirmed'))})"
            )

        facts: list[str] = [
            (
                f"Снимок: {ov['total_messages']} сообщений, "
                f"{ov['resolved_participants_count']} активных разрешённых участников, "
                f"{ov['explicit_replies_in_snapshot']} явных ответов, "
                f"{ov['question_messages_count']} вопросов."
            ),
            (
                f"Пропуски и цензурирование: {ov['unresolved_sender_messages']} сообщений "
                f"с неразрешённым отправителем, {ov['missing_reply_targets_count']} потерянных "
                f"целей ответа, {ov['right_censored_messages_count']} право-цензурированных "
                f"(окно {ov['censor_window_hours']} ч)."
            ),
        ]

        direction_ambiguous = False
        observed_change_sign: int | None = None
        decisive_handle_id: str | None = None
        summary_rail_parts: list[str] = []

        if pc.get("available") and pc.get("all_participants"):
            res = pc["all_participants"]["result"]
            kit = res.get("kitagawa_decomposition") or {}
            bounds = res.get("missingness_bounds") or {}
            direction_ambiguous = bool(bounds.get("direction_ambiguous"))
            tot_pp = _to_float(res.get("total_change_pp"))
            if tot_pp is not None:
                observed_change_sign = -1 if tot_pp < 0 else (1 if tot_pp > 0 else 0)
            facts.append(
                f"Сдвиг доли подтверждённых ответов (отсечка {pc['split_at']}): "
                f"{_pct(res.get('pooled_before'))} -> {_pct(res.get('pooled_after'))} "
                f"({_pp(res.get('total_change_pp'))})."
            )
            if kit.get("status") == "available":
                # Exact keys emitted by investigations.compute_comparison_result (F1 fix!)
                within_pp = kit.get("within_context_change_pp")
                comp_pp = kit.get("composition_change_pp")
                facts.append(
                    f"Разложение Китагавы (общая опора): внутри страт "
                    f"{_pp(within_pp)}, сдвиг состава {_pp(comp_pp)}"
                    + (
                        " [ОБРАЩЕНИЕ ЗНАКА / ПАРАДОКС СИМПСОНА]"
                        if kit.get("direction_reversal")
                        else ""
                    )
                    + "."
                )
            cont = pc.get("continuing_participants") or {}
            if cont.get("available") and cont.get("result"):
                cr = cont["result"]
                facts.append(
                    f"Постоянная когорта ({pc['continuing_participants_count']} участников в обоих "
                    f"периодах): {_pct(cr.get('pooled_before'))} -> {_pct(cr.get('pooled_after'))} "
                    f"({_pp(cr.get('total_change_pp'))})."
                )
            if bounds:
                ambig_tag = (
                    "НАПРАВЛЕНИЕ НЕОДНОЗНАЧНО (пересекает 0)"
                    if direction_ambiguous
                    else "знак устойчив к пропускам"
                )
                facts.append(
                    f"Границы Мански с учётом пропусков: "
                    f"[{_pp(bounds.get('diff_lower_pp'))}, {_pp(bounds.get('diff_upper_pp'))}] "
                    f"— {ambig_tag}."
                )
                decisive = bounds.get("decisive_strata") or []
                if decisive:
                    top_dec = decisive[0]
                    ev_ids = list(top_dec.get("evidence_message_ids") or [])
                    if ev_ids:
                        dec_aliases = self._bind_message_ids(ev_ids)
                        if dec_aliases:
                            dec_h = self.state.create_handle(
                                source_tool="inspect_community",
                                summary=(
                                    f"decisive stratum {top_dec.get('period')}/"
                                    f"{top_dec.get('stratum_key')}"
                                ),
                                message_aliases=dec_aliases,
                                metadata={"kind": "ambiguous_stratum", "stratum": top_dec},
                            )
                            decisive_handle_id = dec_h.handle_id
                    # Exact key emitted by investigations.compute_comparison_result (F1 fix!)
                    swing_pp = top_dec.get("max_rate_swing_pp")
                    facts.append(
                        f"Решающая страта неопределённости: {top_dec.get('period')}/"
                        f"{top_dec.get('stratum_key')} (неразрешённых: "
                        f"{top_dec.get('unresolved')}, макс. размах "
                        f"{_pp(swing_pp)})"
                        + (f" -> {decisive_handle_id}." if decisive_handle_id else ".")
                    )
            for note in pc.get("reversals_or_notes", []):
                facts.append(f"Диагностика: {note}")
            summary_rail_parts.append(
                f"Подтверждённая доля ответов: {_pct(res.get('pooled_before'))} -> "
                f"{_pct(res.get('pooled_after'))} ({_pp(res.get('total_change_pp'))})"
                + (
                    f"; границы Мански [{_pp(bounds.get('diff_lower_pp'))}, "
                    f"{_pp(bounds.get('diff_upper_pp'))}] пересекают 0."
                    if direction_ambiguous
                    else "."
                )
            )
        elif pc.get("unavailable_reason"):
            facts.append(f"Сравнение периодов недоступно: {pc['unavailable_reason']}")

        loo_payload: dict[str, Any] | None = None
        if exclude_top_speaker and top_speaker_id is not None and pc.get("available"):
            loo_payload = self._leave_one_out_period_shift(
                exclude_participant_id=top_speaker_id,
                split_at_iso=pc["split_at"],
            )
            if loo_payload is not None:
                loo_bounds = loo_payload.get("missingness_bounds") or {}
                safe_top = sanitize_inline_label(top_speaker_name or "", max_chars=40)
                facts.append(
                    f"Проверка устойчивости без самого активного участника ({safe_top}): "
                    f"{_pct(loo_payload.get('pooled_before'))} -> "
                    f"{_pct(loo_payload.get('pooled_after'))} "
                    f"({_pp(loo_payload.get('total_change_pp'))}), границы Мански "
                    f"[{_pp(loo_bounds.get('diff_lower_pp'))}, "
                    f"{_pp(loo_bounds.get('diff_upper_pp'))}]."
                )

        if focus in {"overview", "top_topics"} and top_part_aliases:
            facts.append(
                "Топ разрешённых участников по активности: "
                + "; ".join(top_part_aliases[:4])
                + "."
            )

        excerpts: list[ExcerptCard] = []
        welcomes = cult.get("first_observed_welcomes", [])
        unanswered = cult.get("unanswered_questions", [])
        joint = cult.get("joint_multi_person_exchanges", [])

        if focus == "culture_welcomes":
            facts.append(
                f"Первые наблюдаемые приветствия в снимке: {len(welcomes)}; "
                f"совместные многосторонние обмены: {len(joint)}."
            )
            for idx, w in enumerate(welcomes[:4]):
                card = self._bind_turn_dict(
                    w.get("opening_turn") or w,
                    role_tag="first_observed_welcome",
                    priority=9.0 - idx,
                )
                if card:
                    excerpts.append(card)
            for idx, u in enumerate(unanswered[:2]):
                card = self._bind_turn_dict(
                    u,
                    role_tag="unanswered_question",
                    is_counterexample=True,
                    priority=5.0 - idx,
                )
                if card:
                    excerpts.append(card)
        elif focus == "unanswered":
            facts.append(f"Наблюдаемых вопросов без явного ответа в снимке: {len(unanswered)}.")
            for idx, u in enumerate(unanswered[:4]):
                card = self._bind_turn_dict(u, role_tag="unanswered_question", priority=9.0 - idx)
                if card:
                    excerpts.append(card)
            for idx, w in enumerate(welcomes[:2]):
                card = self._bind_turn_dict(
                    w.get("opening_turn") or w,
                    role_tag="warm_welcome",
                    is_counterexample=True,
                    priority=5.0 - idx,
                )
                if card:
                    excerpts.append(card)
        else:
            for idx, u in enumerate(unanswered[:2]):
                card = self._bind_turn_dict(u, role_tag="unanswered_question", priority=8.0 - idx)
                if card:
                    excerpts.append(card)
            for idx, w in enumerate(welcomes[:2]):
                card = self._bind_turn_dict(
                    w.get("opening_turn") or w,
                    role_tag="first_observed_welcome",
                    is_counterexample=True,
                    priority=7.0 - idx,
                )
                if card:
                    excerpts.append(card)

        if focus == "top_topics":
            threads_prev = gp.get("continuing_threads_preview", [])
            if threads_prev:
                t_labels: list[str] = []
                for th in threads_prev[:5]:
                    tb_bind = self.state.bind_thread(
                        corpus_id=self.corpus.id,
                        snapshot_id=self.snapshot.id,
                        thread_id=th["id"],
                        thread_key=th["thread_key"],
                        title=th["title"],
                    )
                    safe_tt = sanitize_inline_label(tb_bind.title, max_chars=50)
                    t_labels.append(
                        f"{tb_bind.alias} «{safe_tt}» ({th.get('member_count', 0)} репл.)"
                    )
                facts.append("Продолжающиеся темы: " + "; ".join(t_labels) + ".")
            else:
                facts.append("В снимке нет сохранённых продолжающихся тем (ContinuingThread).")

        limitations = [
            f"Неразрешённые отправители ({ov['unresolved_sender_messages']} сообщений) "
            "исключены из персональных и парных агрегатов.",
            "Все наблюдения ограничены этим снимком архива.",
        ]

        next_steps: list[NextStepOption] = []
        if decisive_handle_id:
            next_steps.append(
                NextStepOption(
                    f"read_and_check(action='triage_ambiguous', target='{decisive_handle_id}')",
                    "Просмотреть неразрешённые реплики из решающей страты Мански",
                )
            )
        if not exclude_top_speaker and top_speaker_name:
            next_steps.append(
                NextStepOption(
                    f"inspect_community(question_focus='{focus}', exclude_top_speaker=true)",
                    (
                        "Проверить устойчивость без "
                        f"{sanitize_inline_label(top_speaker_name, max_chars=30)}"
                    ),
                )
            )
        if excerpts:
            next_steps.append(
                NextStepOption(
                    f"read_and_check(action='read_context', target='{excerpts[0].alias}')",
                    "Открыть исходный контекст ±3 реплики",
                )
            )

        skeleton = FactSkeleton(
            title=f"Портрет сообщества ({focus})",
            corpus_id=self.corpus.id,
            snapshot_id=self.snapshot.id,
            epistemic_level="L2_MEASUREMENT",
            causal_status="descriptive",
            facts=facts,
            limitations=limitations,
            excerpts=excerpts,
            verified_summary_rail=" ".join(summary_rail_parts) or facts[0],
            handle_id=decisive_handle_id,
            total_available_excerpts=len(excerpts),
            next_steps=next_steps,
            direction_ambiguous=direction_ambiguous,
            observed_change_sign=observed_change_sign,
        )
        if causal_query:
            self._apply_causal_caution(skeleton, causal_query)
        return self._pack_and_record(
            "inspect_community",
            skeleton,
            handle_id=decisive_handle_id,
            data={
                "coverage": ov,
                "period_comparison": pc,
                "leave_one_out": loo_payload,
                "direction_ambiguous": direction_ambiguous,
            },
        )

    def _leave_one_out_period_shift(
        self,
        *,
        exclude_participant_id: str,
        split_at_iso: str,
        censor_window_hours: float = 24.0,
    ) -> dict[str, Any] | None:
        """Recompute period shift excluding one participant using PortraitService's exact context.

        Preserves ResponseRelation edges, right-censoring, missing reply targets, and
        unresolved-sender reply bounds identically to PortraitService.get_group_portrait (F9 fix!).
        """
        ctx = self.portraits._load_snapshot_context(
            self.corpus.id, self.snapshot, censor_window_hours=censor_window_hours
        )
        msg_map = ctx["msg_map"]
        ordered_ids = ctx["ordered_ids"]
        eligible_ids = [
            mid
            for mid in ordered_ids
            if msg_map[mid][2] is not None and msg_map[mid][2].id != exclude_participant_id
        ]
        before_ids, after_ids, _resolved_split, _strategy, split_reason = (
            self.portraits._split_chronological(eligible_ids, msg_map, split_at=split_at_iso)
        )
        if split_reason is not None or not before_ids or not after_ids:
            return None
        before_strata = self.portraits._build_length_strata(before_ids, ctx)
        after_strata = self.portraits._build_length_strata(after_ids, ctx)
        comp, _ = compute_comparison_result(before_strata, after_strata)
        return comp

    # ------------------------------------------------------------------
    # Tool 3: inspect_person
    # ------------------------------------------------------------------

    def inspect_person(
        self,
        *,
        person: str,
        compare_by: str = "none",
        include_linked_accounts: bool = False,
        slice_target: str | None = None,
    ) -> ToolExecutionResult:
        res = resolve_participant_fuzzy(
            self.session, self.corpus.id, person, session_state=self.state
        )
        if res.status != "resolved" or res.participant_id is None:
            return self._steering_error(
                "inspect_person", res.steering_message or f"Участник '{person}' не найден."
            )

        pp = self.portraits.get_participant_portrait(
            self.corpus.id,
            res.participant_id,
            snapshot_id=self.snapshot.id,
            include_linked_accounts=include_linked_accounts,
        )
        out = pp["outgoing_contributions"]
        inc = pp["incoming_reception"]
        base = out["group_baseline"]
        safe_dn = sanitize_inline_label(res.display_name or "", max_chars=48)

        facts: list[str] = [
            (
                f"Участник {res.alias} ({safe_dn}): {out['messages_sent']} сообщений "
                f"(вопросов {_pct(out.get('question_rate'))} vs база других "
                f"{_pct(base.get('question_rate'))}; содержательных "
                f"{_pct(out.get('substantive_rate'))} vs база "
                f"{_pct(base.get('substantive_rate'))}; "
                f"медиана длины {out.get('median_message_chars')} симв.)."
            ),
            (
                f"Входящий отклик: подтверждённая доля ответов "
                f"{_pct(inc.get('incoming_reply_rate_confirmed'))}, "
                f"границы Мански [{_pct(inc.get('incoming_reply_rate_lower_bound'))}, "
                f"{_pct(inc.get('incoming_reply_rate_upper_bound'))}] "
                f"(явных ответов получено: {inc['explicit_replies_received']}, "
                f"от {inc['distinct_partners_replying']} собеседников, "
                f"неразрешённых исходов: {inc['unresolved_outcome_messages']})."
            ),
        ]

        top_partners = pp.get("top_partners") or []
        if top_partners:
            partner_parts: list[str] = []
            for tp in top_partners[:4]:
                pb = self.state.bind_participant(
                    corpus_id=self.corpus.id,
                    participant_id=tp["participant_id"],
                    display_name=tp["display_name"],
                )
                partner_parts.append(
                    f"{pb.alias} {sanitize_inline_label(pb.display_name, max_chars=36)} "
                    f"(отправил {tp.get('sent_to_partner', 0)}, "
                    f"получил {tp.get('received_from_partner', 0)})"
                )
            facts.append("Основные собеседники: " + "; ".join(partner_parts) + ".")

        excerpts: list[ExcerptCard] = []
        for idx, t in enumerate(out.get("representative_turns", [])[:3]):
            card = self._bind_turn_dict(t, role_tag="representative", priority=9.0 - idx)
            if card:
                excerpts.append(card)
        for idx, t in enumerate(out.get("atypical_or_exception_turns", [])[:2]):
            card = self._bind_turn_dict(
                t, role_tag="atypical_exception", is_counterexample=True, priority=7.5 - idx
            )
            if card:
                excerpts.append(card)

        direction_ambiguous = False
        observed_change_sign: int | None = None
        dim = (compare_by or "none").strip().lower()
        if dim not in {"none", "period", "partner", "topic", "purpose"}:
            return self._steering_error(
                "inspect_person",
                f"Неизвестный режим compare_by='{compare_by}'. "
                "Допустимо: none, period, partner, topic, purpose.",
            )
        if dim != "none":
            slice_a_arg: str | None = None
            if dim == "partner":
                if not slice_target:
                    hint = ""
                    if top_partners:
                        p0 = self.state.get_participant(top_partners[0]["participant_id"])
                        if p0:
                            hint = f" Например, slice_target='{p0.alias}'."
                    return self._steering_error(
                        "inspect_person",
                        f"Для compare_by='partner' укажите собеседника в slice_target.{hint}",
                    )
                pr = resolve_participant_fuzzy(
                    self.session, self.corpus.id, slice_target, session_state=self.state
                )
                if pr.status != "resolved" or pr.participant_id is None:
                    return self._steering_error(
                        "inspect_person",
                        pr.steering_message or f"Собеседник '{slice_target}' не найден.",
                    )
                if pr.participant_id == res.participant_id:
                    return self._steering_error(
                        "inspect_person",
                        "Для compare_by='partner' укажите другого собеседника, "
                        "отличного от самого участника.",
                    )
                slice_a_arg = pr.participant_id
            elif dim == "period":
                if slice_target:
                    tb = parse_russian_time_expr(
                        slice_target,
                        archive_min=self.window.archive_min,
                        archive_max=self.window.archive_max,
                    )
                    slice_a_arg = tb.split_at_iso
            elif dim == "topic":
                if not slice_target:
                    return self._steering_error(
                        "inspect_person",
                        "Для compare_by='topic' укажите slice_target (@T* или ключ темы).",
                    )
                th = self.state.get_thread(slice_target)
                slice_a_arg = th.thread_key if th else slice_target

            try:
                sc = self.portraits.compare_participant_slices(
                    self.corpus.id,
                    res.participant_id,
                    dimension=dim,
                    snapshot_id=self.snapshot.id,
                    slice_a=slice_a_arg,
                )
            except (ValueError, LookupError) as exc:
                return self._steering_error("inspect_person", str(exc))
            sa = sc["slice_a"]
            sb = sc["slice_b"]
            facts.append(
                f"Внутриличностное сравнение ({dim}): «{sa['label']}» "
                f"({sa['eligible_messages']} репл., ответы {_pct(sa.get('reply_rate_confirmed'))}) "
                f"vs «{sb['label']}» "
                f"({sb['eligible_messages']} репл., ответы {_pct(sb.get('reply_rate_confirmed'))})."
            )
            if sc.get("comparison_available") and sc.get("reply_rate_comparison"):
                comp = sc["reply_rate_comparison"]["result"]
                bounds = comp.get("missingness_bounds") or {}
                direction_ambiguous = bool(bounds.get("direction_ambiguous"))
                tot_pp = _to_float(comp.get("total_change_pp"))
                if tot_pp is not None:
                    observed_change_sign = -1 if tot_pp < 0 else (1 if tot_pp > 0 else 0)
                facts.append(
                    f"Сдвиг между срезами: {_pp(comp.get('total_change_pp'))}; "
                    f"границы Мански [{_pp(bounds.get('diff_lower_pp'))}, "
                    f"{_pp(bounds.get('diff_upper_pp'))}]."
                )
            for idx, t in enumerate(sa.get("complicating_turns", [])[:1]):
                card = self._bind_turn_dict(
                    t, role_tag="slice_complicating", is_counterexample=True, priority=7.0 - idx
                )
                if card:
                    excerpts.append(card)

        next_steps: list[NextStepOption] = []
        if top_partners:
            p0 = self.state.get_participant(top_partners[0]["participant_id"])
            if p0:
                next_steps.append(
                    NextStepOption(
                        f"inspect_pair(person_a='{res.alias}', person_b='{p0.alias}')",
                        (
                            f"Разобрать пару {safe_dn} <-> "
                            f"{sanitize_inline_label(p0.display_name, max_chars=30)}"
                        ),
                    )
                )
        if dim == "none":
            next_steps.append(
                NextStepOption(
                    f"inspect_person(person='{res.alias}', compare_by='period')",
                    "Сравнить ранний и поздний периоды участника",
                )
            )
        if excerpts:
            next_steps.append(
                NextStepOption(
                    f"read_and_check(action='read_context', target='{excerpts[0].alias}')",
                    "Открыть контекст показательной реплики",
                )
            )

        skeleton = FactSkeleton(
            title=f"Двунаправленный портрет: {res.alias} ({safe_dn})",
            corpus_id=self.corpus.id,
            snapshot_id=self.snapshot.id,
            epistemic_level="L2_MEASUREMENT",
            causal_status="descriptive",
            facts=facts,
            limitations=[
                "Сопоставление с базой других разрешённых участников; "
                "неразрешённые отправители исключены из агрегатов.",
            ],
            excerpts=excerpts,
            verified_summary_rail=facts[0],
            total_available_excerpts=len(excerpts),
            next_steps=next_steps,
            direction_ambiguous=direction_ambiguous,
            observed_change_sign=observed_change_sign,
        )
        return self._pack_and_record(
            "inspect_person",
            skeleton,
            data={"participant_id": res.participant_id, "alias": res.alias},
        )

    # ------------------------------------------------------------------
    # Tool 4: inspect_pair
    # ------------------------------------------------------------------

    def inspect_pair(
        self,
        *,
        person_a: str,
        person_b: str,
        topic: str | None = None,
    ) -> ToolExecutionResult:
        ra = resolve_participant_fuzzy(
            self.session, self.corpus.id, person_a, session_state=self.state
        )
        if ra.status != "resolved" or ra.participant_id is None:
            return self._steering_error(
                "inspect_pair", ra.steering_message or f"Участник '{person_a}' не найден."
            )
        rb = resolve_participant_fuzzy(
            self.session, self.corpus.id, person_b, session_state=self.state
        )
        if rb.status != "resolved" or rb.participant_id is None:
            return self._steering_error(
                "inspect_pair", rb.steering_message or f"Участник '{person_b}' не найден."
            )
        if ra.participant_id == rb.participant_id:
            return self._steering_error(
                "inspect_pair", "Для анализа пары нужны два разных участника."
            )

        topic_key: str | None = None
        if topic:
            tb = self.state.get_thread(topic)
            topic_key = tb.thread_key if tb else topic.strip()

        pa = self.atlas.get_pair_atlas(
            self.corpus.id,
            ra.participant_id,
            rb.participant_id,
            snapshot_id=self.snapshot.id,
            topic_thread_key=topic_key,
        )
        pa_bind = self.state.bind_participant(
            corpus_id=self.corpus.id,
            participant_id=pa["participant_a"]["id"],
            display_name=pa["participant_a"]["display_name"],
        )
        pb_bind = self.state.bind_participant(
            corpus_id=self.corpus.id,
            participant_id=pa["participant_b"]["id"],
            display_name=pa["participant_b"]["display_name"],
        )
        safe_a = sanitize_inline_label(pa_bind.display_name, max_chars=40)
        safe_b = sanitize_inline_label(pb_bind.display_name, max_chars=40)
        de = pa["engagement"]
        al = pa["expressed_alignment"]
        bl = pa["baseline"]
        triads = pa.get("triad_episodes") or []

        facts: list[str] = [
            (
                f"Направленное взаимодействие {pa_bind.alias} ({safe_a}) <-> "
                f"{pb_bind.alias} ({safe_b}): "
                f"{pa_bind.alias}->{pb_bind.alias} ответов: {de['a_to_b_replies']}, "
                f"{pb_bind.alias}->{pa_bind.alias} ответов: {de['b_to_a_replies']}, "
                f"устойчивых обменов: {de['sustained_exchange_count']}."
            ),
            (
                f"Личные базы: доля всех явных ответов {pa_bind.alias}, адресованных "
                f"{pb_bind.alias}, составляет {_pct(bl.get('a_share_directed_to_b'))}; "
                f"доля {pb_bind.alias} к {pa_bind.alias} — "
                f"{_pct(bl.get('b_share_directed_to_a'))}."
            ),
            (
                f"Выраженное согласие/несогласие (отдельно от вовлечённости, "
                f"статус={al['status']}): "
                f"согласие={al['agreeing_count']}, несогласие={al['disagreeing_count']}, "
                f"уточнение/ремонт={al['uncertain_or_repair_count']}."
            ),
            f"Трёхсторонние эпизоды с участием третьих лиц: {len(triads)}.",
        ]

        # Bind BOTH alignment episodes (speaker_id/message_id) AND engagement episodes
        # (anchor_message_id/anchor_revision_id) through authoritative DB lookup (F2 fix!).
        excerpts: list[ExcerptCard] = []
        seen_aliases: set[str] = set()
        for idx, ep in enumerate((al.get("agreeing_episodes") or [])[:2]):
            card = self._bind_turn_dict(ep, role_tag="agreeing_exchange", priority=8.5 - idx)
            if card and card.alias not in seen_aliases:
                excerpts.append(card)
                seen_aliases.add(card.alias)
        for idx, ep in enumerate((al.get("disagreeing_episodes") or [])[:2]):
            card = self._bind_turn_dict(
                ep, role_tag="disagreeing_exchange", is_counterexample=True, priority=8.0 - idx
            )
            if card and card.alias not in seen_aliases:
                excerpts.append(card)
                seen_aliases.add(card.alias)
        if not excerpts:
            for idx, ep in enumerate((de.get("episodes") or [])[:4]):
                card = self._bind_turn_dict(
                    ep,
                    role_tag="directed_exchange",
                    is_counterexample=(idx == 1),
                    priority=8.0 - idx,
                )
                if card and card.alias not in seen_aliases:
                    excerpts.append(card)
                    seen_aliases.add(card.alias)

        next_steps = [
            NextStepOption(
                (
                    f"inspect_person(person='{pa_bind.alias}', compare_by='partner', "
                    f"slice_target='{pb_bind.alias}')"
                ),
                f"Сравнить стиль {safe_a} с {safe_b} vs остальные",
            ),
        ]
        if excerpts:
            next_steps.append(
                NextStepOption(
                    f"read_and_check(action='read_context', target='{excerpts[0].alias}')",
                    "Открыть контекст обменного эпизода",
                )
            )

        skeleton = FactSkeleton(
            title=f"Атлас пары: {pa_bind.alias} ({safe_a}) <-> {pb_bind.alias} ({safe_b})",
            corpus_id=self.corpus.id,
            snapshot_id=self.snapshot.id,
            epistemic_level="L2_MEASUREMENT",
            causal_status="descriptive",
            facts=facts,
            limitations=[
                "Вовлечённость (число ответов) строго отделена от выраженного согласия; "
                "многосторонние обмены учитываются с участием триад, а не как независимые диады."
            ],
            excerpts=excerpts,
            verified_summary_rail=facts[0],
            total_available_excerpts=len(excerpts),
            next_steps=next_steps,
        )
        return self._pack_and_record(
            "inspect_pair",
            skeleton,
            data={"pair_key": pa.get("pair_key"), "excerpts_count": len(excerpts)},
        )

    # ------------------------------------------------------------------
    # Tool 5: trace_idea_or_term
    # ------------------------------------------------------------------

    def trace_idea_or_term(
        self,
        *,
        query_or_thread: str,
        include_counterevidence: bool = True,
    ) -> ToolExecutionResult:
        raw = unicodedata.normalize("NFC", query_or_thread or "").strip()
        if not raw:
            return self._steering_error(
                "trace_idea_or_term", "Укажите термин, фразу или алиас темы (@T*)."
            )
        blocked = self._preflight_block_result("trace_idea_or_term", raw)
        if blocked is not None:
            return blocked

        facts: list[str] = []
        excerpts: list[ExcerptCard] = []
        bound_aliases: list[str] = []

        matched_thread: dict[str, Any] | None = None
        bound_t = self.state.get_thread(raw)
        threads = self.atlas.list_threads(self.corpus.id, snapshot_id=self.snapshot.id)
        if bound_t is not None:
            matched_thread = self.atlas.get_thread(self.corpus.id, bound_t.thread_id)
        else:
            raw_cf = raw.casefold()
            for th in threads:
                if (
                    th["thread_key"].casefold() == raw_cf
                    or raw_cf in (th.get("title") or "").casefold()
                ):
                    matched_thread = self.atlas.get_thread(self.corpus.id, th["id"])
                    break

        if matched_thread is not None:
            tb = self.state.bind_thread(
                corpus_id=self.corpus.id,
                snapshot_id=self.snapshot.id,
                thread_id=matched_thread["id"],
                thread_key=matched_thread["thread_key"],
                title=matched_thread["title"],
            )
            turns = matched_thread.get("turns") or []
            branches = matched_thread.get("branches") or []
            facts.append(
                f"Сохранённая продолжающаяся тема {tb.alias} "
                f"«{sanitize_inline_label(tb.title, max_chars=50)}»: "
                f"{len(turns)} реплик, веток: {len(branches)}."
            )
            for idx, turn in enumerate(turns[:5]):
                t_kind = str(turn.get("transition_kind") or "thread_turn")
                is_ce = t_kind in {"objection", "qualification"}
                card = self._bind_turn_dict(
                    turn,
                    role_tag=f"thread:{t_kind}",
                    is_counterexample=is_ce,
                    priority=9.0 - idx * 0.4,
                )
                if card:
                    excerpts.append(card)
                    bound_aliases.append(card.alias)

        query_str = matched_thread["title"] if matched_thread is not None else raw
        evo = self.retriever.trace_term_evolution(
            self.corpus.id,
            query_str,
            snapshot_id=self.snapshot.id,
            limit=10,
        )
        chrono = evo["chronological_hits"]
        earliest = evo["earliest_turn"]
        latest = evo["latest_turn"]
        quals = evo["qualification_or_objection_turns"]
        total_direct = evo.get("total_direct_matches", len(chrono))

        safe_q = sanitize_inline_label(query_str, max_chars=60)
        facts.append(
            f"Хронологическая трассировка «{safe_q}»: прямых совпадений в снимке — "
            f"{total_direct}, в {evo['distinct_episodes']} эпизодах от "
            f"{evo['distinct_resolved_speakers']} разрешённых участников."
        )
        if earliest is not None:
            facts.append(
                f"Первое наблюдаемое упоминание в снимке: {earliest.sent_at.date().isoformat()} "
                f"({sanitize_inline_label(earliest.sender_name, max_chars=40)})."
            )
        if latest is not None and earliest is not None and latest.message_id != earliest.message_id:
            facts.append(
                f"Последнее наблюдаемое упоминание: {latest.sent_at.date().isoformat()} "
                f"({sanitize_inline_label(latest.sender_name, max_chars=40)})."
            )
        facts.append(f"Реплик с оговорками, уточнениями или возражениями: {len(quals)}.")

        existing_ids = {
            mb.message_id
            for a in bound_aliases
            if (mb := self.state.get_message(a)) is not None
        }
        selected_for_cards = []
        if earliest is not None:
            selected_for_cards.append(("earliest_observed", False, 10.0, earliest))
        if include_counterevidence:
            for q_hit in quals[:2]:
                selected_for_cards.append(("qualification_or_objection", True, 9.0, q_hit))
        if latest is not None:
            selected_for_cards.append(("later_retelling", False, 8.5, latest))
        for hit in chrono:
            selected_for_cards.append((hit.role_tag, hit.is_counterexample, 6.0, hit))

        for role_tag, is_ce, prio, hit in selected_for_cards:
            if hit.message_id in existing_ids:
                continue
            existing_ids.add(hit.message_id)
            sender_label = sanitize_inline_label(hit.sender_name, max_chars=48)
            if hit.sender_id:
                pb = self.state.bind_participant(
                    corpus_id=self.corpus.id,
                    participant_id=hit.sender_id,
                    display_name=hit.sender_name,
                )
                safe_dn = sanitize_inline_label(pb.display_name, max_chars=48)
                sender_label = f"{pb.alias} ({safe_dn})"
            mb = self.state.bind_message(
                corpus_id=self.corpus.id,
                snapshot_id=self.snapshot.id,
                message_id=hit.message_id,
                revision_id=hit.revision_id,
                conversation_id=hit.conversation_id,
                sender_id=hit.sender_id,
                sender_name=hit.sender_name,
                sender_identity_status=hit.sender_identity_status,
                sent_at_iso=hit.sent_at.isoformat(),
                text_hash=hit.text_hash,
                excerpt=hit.text[:240],
                episode_key=hit.episode_key,
            )
            bound_aliases.append(mb.alias)
            excerpts.append(
                ExcerptCard(
                    alias=mb.alias,
                    sent_at_date=hit.sent_at.date().isoformat(),
                    sender_label=sender_label,
                    role_tag=role_tag,
                    text=hit.text,
                    is_counterexample=is_ce,
                    priority=prio,
                )
            )

        handle_id: str | None = None
        if bound_aliases:
            handle = self.state.create_handle(
                source_tool="trace_idea_or_term",
                summary=f"evolution of '{safe_q[:32]}'",
                message_aliases=bound_aliases,
            )
            handle_id = handle.handle_id

        next_steps: list[NextStepOption] = []
        if bound_aliases:
            next_steps.append(
                NextStepOption(
                    f"read_and_check(action='read_context', target='{bound_aliases[0]}')",
                    "Проверить исходный контекст первого упоминания",
                )
            )
        if handle_id:
            next_steps.append(
                NextStepOption(
                    f"read_and_check(action='switch_unit', target='{handle_id}')",
                    "Проверить распределение по эпизодам и участникам",
                )
            )

        skeleton = FactSkeleton(
            title=f"Трассировка идеи / термина: «{safe_q}»",
            corpus_id=self.corpus.id,
            snapshot_id=self.snapshot.id,
            epistemic_level="L1_OBSERVATION",
            causal_status="observed",
            facts=facts,
            untrusted_strings={raw, query_str},
            limitations=[
                "«Первое упоминание» означает первое наблюдаемое в данном снимке, "
                "а не абсолютное происхождение идеи за пределами архива."
            ],
            excerpts=excerpts,
            verified_summary_rail=facts[0],
            handle_id=handle_id,
            total_available_excerpts=max(total_direct, len(excerpts)),
            next_steps=next_steps,
        )
        self._apply_causal_caution(skeleton, raw)
        return self._pack_and_record(
            "trace_idea_or_term",
            skeleton,
            handle_id=handle_id,
            data={
                "total_direct_matches": total_direct,
                "earliest_date": earliest.sent_at.date().isoformat() if earliest else None,
                "earliest_sender": earliest.sender_name if earliest else None,
            },
        )

    # ------------------------------------------------------------------
    # Tool 6: read_and_check
    # ------------------------------------------------------------------

    def read_and_check(
        self,
        *,
        action: str,
        target: str,
        extra: str | None = None,
    ) -> ToolExecutionResult:
        act = (action or "").strip().lower()
        tgt = (target or "").strip()

        if act == "read_context":
            binding = self.state.get_message(tgt)
            if binding is None:
                return self._steering_error(
                    "read_and_check",
                    f"Алиас сообщения '{tgt}' не найден в текущей сессии. "
                    "Сначала получите @M* через find_evidence / inspect_*.",
                )
            radius = 3
            if extra and str(extra).strip().isdigit():
                radius = max(0, min(int(str(extra).strip()), 10))
            scoped = self.source_reader.read_scoped_source(
                self.corpus.id,
                self.snapshot.id,
                binding.message_id,
                revision_id=binding.revision_id,
                context_before=radius,
                context_after=radius,
            )
            anchor = scoped.anchor
            anchor_dt_utc = as_utc(anchor.sent_at)
            anchor_iso = anchor_dt_utc.isoformat() if anchor_dt_utc else ""
            safe_sender = sanitize_inline_label(anchor.sender_name, max_chars=48)
            facts = [
                (
                    f"Точная реплика {binding.alias}: отправитель={safe_sender} "
                    f"(статус={anchor.sender_identity_status}), дата={anchor_iso}, "
                    f"ревизия=#{anchor.revision_number} ({anchor.revision_kind}), "
                    f"sha256={anchor.text_hash[:16]}…."
                ),
                f"Статус цели ответа: {scoped.reply_target_status}.",
            ]
            if scoped.newer_revision_exists:
                facts.append(
                    "ВНИМАНИЕ: вне данного исторического снимка существует более новая ревизия; "
                    "показан строго замороженный текст снимка без подмены."
                )

            excerpts: list[ExcerptCard] = []
            for turn in scoped.neighbors_before:
                c = self._bind_turn_dict(
                    turn.model_dump(mode="json"), role_tag="context_before", priority=6.0
                )
                if c:
                    excerpts.append(c)
            excerpts.append(
                ExcerptCard(
                    alias=binding.alias,
                    sent_at_date=anchor_iso[:10] or "unknown",
                    sender_label=safe_sender,
                    role_tag="ANCHOR_EXACT",
                    text=anchor.text,
                    priority=10.0,
                )
            )
            for turn in scoped.neighbors_after:
                c = self._bind_turn_dict(
                    turn.model_dump(mode="json"), role_tag="context_after", priority=6.0
                )
                if c:
                    excerpts.append(c)

            skeleton = FactSkeleton(
                title=f"Исходный контекст {binding.alias}",
                corpus_id=self.corpus.id,
                snapshot_id=self.snapshot.id,
                epistemic_level="L0_SOURCE",
                causal_status="observed",
                facts=facts,
                limitations=["Показан точный неизменяемый текст ревизии, закреплённой в снимке."],
                excerpts=excerpts,
                verified_summary_rail=facts[0],
                total_available_excerpts=len(excerpts),
            )
            # L0 read_context MUST NOT overwrite the active analytical dossier (R2-2a fix!)
            return self._pack_and_record(
                "read_and_check",
                skeleton,
                record_as_last_skeleton=False,
                data={"message_id": anchor.message_id, "revision_id": anchor.revision_id},
            )

        if act == "switch_unit":
            units = self.state.unit_counts(tgt)
            top_str = ", ".join(
                f"{sanitize_inline_label(item['contributor'], max_chars=40)}: {item['messages']}"
                for item in units["top_contributors"]
            )
            facts = [
                (
                    f"Выборка {units['handle_id']} "
                    f"({sanitize_inline_label(units['summary'], max_chars=60)}):"
                ),
                (
                    f"Сообщений: {units['message_count']} | "
                    f"Диалогов: {units['distinct_conversations']} | "
                    f"Эпизодов: {units['distinct_episodes']} | Разрешённых участников: "
                    f"{units['distinct_resolved_contributors']} | Неразрешённых реплик: "
                    f"{units['unresolved_sender_messages']}."
                ),
                (
                    f"Доля самого частого разрешённого автора: "
                    f"{_pct(units['dominant_contributor_share'])}."
                ),
            ]
            if top_str:
                facts.append(f"Топ авторов в выборке: {top_str}.")
            skeleton = FactSkeleton(
                title=f"Переключение единицы анализа ({units['handle_id']})",
                corpus_id=self.corpus.id,
                snapshot_id=self.snapshot.id,
                epistemic_level="L2_MEASUREMENT",
                causal_status="descriptive",
                facts=facts,
                untrusted_strings={
                    units["summary"],
                    sanitize_inline_label(units["summary"], max_chars=60),
                },
                limitations=[
                    "Неразрешённые отправители учтены отдельно и не входят в число участников."
                ],
                verified_summary_rail=facts[1],
            )
            return self._pack_and_record(
                "read_and_check",
                skeleton,
                handle_id=tgt,
                data=units,
                record_as_last_skeleton=False,
            )

        if act == "triage_ambiguous":
            handle = self.state.get_handle(tgt)
            if handle is None:
                return self._steering_error(
                    "read_and_check", f"Выборка '{tgt}' не найдена в сессии."
                )
            # Verify genuine unresolved/right-censored outcome status from snapshot context (F18!)
            ctx = self.portraits._load_snapshot_context(
                self.corpus.id, self.snapshot, censor_window_hours=24.0
            )
            outcomes = ctx["reply_outcome_by_msg"]
            unresolved_aliases: list[tuple[str, str]] = []
            for alias in handle.message_aliases:
                mb = self.state.get_message(alias)
                if mb is None:
                    continue
                state_lbl, reason = outcomes.get(mb.message_id, ("negative", None))
                if state_lbl == "unresolved" or mb.sender_id is None:
                    tag = reason or ("unresolved_sender" if mb.sender_id is None else "unresolved")
                    unresolved_aliases.append((alias, tag))

            excerpts = []
            for idx, (alias, reason_tag) in enumerate(unresolved_aliases[:5]):
                mb = self.state.get_message(alias)
                if mb is None:
                    continue
                excerpts.append(
                    ExcerptCard(
                        alias=mb.alias,
                        sent_at_date=mb.sent_at_iso[:10],
                        sender_label=sanitize_inline_label(mb.sender_name, max_chars=48),
                        role_tag=f"unresolved:{reason_tag}",
                        text=mb.excerpt,
                        is_counterexample=(idx == 0),
                        priority=9.0 - idx,
                    )
                )
            if not unresolved_aliases:
                facts = [
                    f"В выборке {handle.handle_id} ({len(handle.message_aliases)} реплик) "
                    "нет неразрешённых или право-цензурированных реплик (все имеют подтверждённый "
                    "или отрицательный исход в снимке)."
                ]
            else:
                facts = [
                    f"Выборка {handle.handle_id}: найдено {len(unresolved_aliases)} "
                    f"неразрешённых/право-цензурированных реплик из {len(handle.message_aliases)}; "
                    f"показано {len(excerpts)}."
                ]
            skeleton = FactSkeleton(
                title=f"Разбор неопределённых реплик ({handle.handle_id})",
                corpus_id=self.corpus.id,
                snapshot_id=self.snapshot.id,
                epistemic_level="L1_OBSERVATION",
                causal_status="observed",
                facts=facts,
                limitations=[
                    "Показаны исключительно реплики со статусом unresolved/right_censored "
                    "или без разрешённого отправителя."
                ],
                excerpts=excerpts,
                verified_summary_rail=facts[0],
                handle_id=handle.handle_id,
                total_available_excerpts=len(unresolved_aliases),
                next_steps=[
                    NextStepOption(
                        f"read_and_check(action='read_context', target='{excerpts[0].alias}')",
                        "Открыть контекст первой неопределённой реплики",
                    )
                ]
                if excerpts
                else [],
            )
            return self._pack_and_record(
                "read_and_check",
                skeleton,
                handle_id=handle.handle_id,
                data={"unresolved_count": len(unresolved_aliases)},
                record_as_last_skeleton=False,
            )

        if act == "check_claim":
            dossier_ref = extra.strip() if extra and extra.strip().startswith("@D") else None
            if dossier_ref is not None:
                ref_skeleton = self.state.get_dossier(dossier_ref)
                if ref_skeleton is None:
                    return self._steering_error(
                        "read_and_check",
                        f"Досье '{dossier_ref}' не найдено в текущей сессии.",
                    )
            else:
                ref_skeleton = self.state.get_dossier() or self.last_skeleton
            if ref_skeleton is None:
                ref_skeleton = FactSkeleton(
                    title="Проверка утверждения по сессии",
                    corpus_id=self.corpus.id,
                    snapshot_id=self.snapshot.id,
                )
            report = verify_draft_against_skeleton(
                tgt,
                ref_skeleton,
                self.state,
                session=self.session,
                fallback_budget_tokens=self.profile_config.default_budget_tokens,
            )
            facts = [
                (
                    f"Статус эвристического фильтра: {'PASSED' if report.passed else 'FAILED'} "
                    "(лексическая проверка; авторитетный источник истины — карточка фактов)."
                ),
                f"Подтверждённые алиасы: {', '.join(report.verified_aliases) or 'нет'}.",
            ]
            if report.unverified_aliases:
                facts.append(f"Неподтверждённые алиасы: {', '.join(report.unverified_aliases)}.")
            if report.fabricated_numbers:
                facts.append(
                    f"Числа/даты вне фактов снимка: {', '.join(report.fabricated_numbers)}."
                )
            if report.speaker_mismatches:
                facts.append("Ошибки атрибуции автора: " + "; ".join(report.speaker_mismatches))
            if report.policy_violations:
                facts.append(
                    "Нарушения эпистемической политики: " + ", ".join(report.policy_violations)
                )
            for issue in report.issues:
                if issue.code == "fabricated_quote":
                    facts.append(f"Выдуманная цитата: {issue.witness[:80]}")
            skeleton = FactSkeleton(
                title="Детерминированная проверка утверждения",
                corpus_id=self.corpus.id,
                snapshot_id=self.snapshot.id,
                epistemic_level="L2_MEASUREMENT",
                causal_status="observed",
                facts=facts,
                verified_summary_rail=facts[0],
            )
            # CRITICAL (F4 fix): NEVER overwrite self.last_skeleton with the check_claim report!
            return self._pack_and_record(
                "read_and_check",
                skeleton,
                record_as_last_skeleton=False,
                data={
                    "passed": report.passed,
                    "issues": [i.code for i in report.issues],
                    "safe_output": report.safe_output,
                },
            )

        return self._steering_error(
            "read_and_check",
            "Неизвестное действие. Допустимо: read_context, switch_unit, "
            "triage_ambiguous, check_claim.",
        )

    # ------------------------------------------------------------------
    # Tool 7 (M_BALANCED+): combine_handles
    # ------------------------------------------------------------------

    def combine_handles(
        self,
        *,
        operation: str = "list",
        left_handle: str | None = None,
        right_handle: str | None = None,
        filter_value: str | None = None,
    ) -> ToolExecutionResult:
        op = (operation or "list").strip().lower()
        if op == "list":
            handles = self.state.list_handles()
            facts = [f"Активных выборок в сессии: {len(handles)}."]
            for h in handles:
                facts.append(
                    f"{h.handle_id}: {len(h.message_aliases)} репл. "
                    f"({sanitize_inline_label(h.summary, max_chars=50)})"
                )
            skeleton = FactSkeleton(
                title="Реестр выборок (@H*)",
                corpus_id=self.corpus.id,
                snapshot_id=self.snapshot.id,
                epistemic_level="L1_OBSERVATION",
                causal_status="observed",
                facts=facts,
                verified_summary_rail=facts[0],
            )
            return self._pack_and_record(
                "combine_handles", skeleton, record_as_last_skeleton=False
            )

        if not left_handle:
            return self._steering_error("combine_handles", "Укажите left_handle (например, @H1).")

        exclude_pid: str | None = None
        exclude_label: str | None = None
        date_from: datetime | None = None
        date_to_exclusive: datetime | None = None
        if op == "exclude_participant":
            if not filter_value:
                return self._steering_error(
                    "combine_handles", "Укажите filter_value с именем или @P*."
                )
            pr = resolve_participant_fuzzy(
                self.session, self.corpus.id, filter_value, session_state=self.state
            )
            if pr.status != "resolved" or pr.participant_id is None:
                return self._steering_error(
                    "combine_handles", pr.steering_message or "Участник не найден."
                )
            exclude_pid = pr.participant_id
            exclude_label = pr.alias
        elif op == "filter_period":
            tb = parse_russian_time_expr(
                filter_value,
                archive_min=self.window.archive_min,
                archive_max=self.window.archive_max,
            )
            date_from = tb.date_from
            date_to_exclusive = tb.date_to_exclusive

        new_h = self.state.combine_handles(
            operation=op,
            left_handle_id=left_handle,
            right_handle_id=right_handle,
            exclude_participant_id=exclude_pid,
            exclude_label=exclude_label,
            date_from=date_from,
            date_to_exclusive=date_to_exclusive,
        )
        units = self.state.unit_counts(new_h.handle_id)
        excerpts: list[ExcerptCard] = []
        for idx, alias in enumerate(new_h.message_aliases[:4]):
            mb = self.state.get_message(alias)
            if mb:
                excerpts.append(
                    ExcerptCard(
                        alias=mb.alias,
                        sent_at_date=mb.sent_at_iso[:10],
                        sender_label=sanitize_inline_label(mb.sender_name, max_chars=48),
                        role_tag="combined_handle",
                        text=mb.excerpt,
                        priority=8.0 - idx,
                    )
                )
        skeleton = FactSkeleton(
            title=(
                f"Алгебра выборок: {new_h.handle_id} = "
                f"{sanitize_inline_label(new_h.summary, max_chars=50)}"
            ),
            corpus_id=self.corpus.id,
            snapshot_id=self.snapshot.id,
            epistemic_level="L2_MEASUREMENT",
            causal_status="observed",
            facts=[
                (
                    f"Создана выборка {new_h.handle_id}: {units['message_count']} реплик, "
                    f"{units['distinct_episodes']} эпизодов, "
                    f"{units['distinct_resolved_contributors']} разрешённых участников."
                )
            ],
            excerpts=excerpts,
            verified_summary_rail=f"{new_h.handle_id}: {units['message_count']} реплик.",
            handle_id=new_h.handle_id,
            total_available_excerpts=len(new_h.message_aliases),
        )
        return self._pack_and_record(
            "combine_handles", skeleton, handle_id=new_h.handle_id, data=units
        )

    # ------------------------------------------------------------------
    # Tool 8 (M_BALANCED+): query_observatory_views
    # ------------------------------------------------------------------

    def query_observatory_views(
        self,
        *,
        view: str = "participants_summary",
        period: str | None = None,
        person: str | None = None,
        limit: int = 15,
    ) -> ToolExecutionResult:
        v = (view or "participants_summary").strip().lower()
        lim = max(1, min(int(limit), 50))
        tb = parse_russian_time_expr(
            period,
            archive_min=self.window.archive_min,
            archive_max=self.window.archive_max,
        )

        participant_id: str | None = None
        if person:
            pr = resolve_participant_fuzzy(
                self.session, self.corpus.id, person, session_state=self.state
            )
            if pr.status != "resolved":
                return self._steering_error(
                    "query_observatory_views", pr.steering_message or "Участник не найден."
                )
            participant_id = pr.participant_id

        # Load lightweight snapshot-scoped scalar columns ONLY (never loading MessageRevision.text,
        # while still joining MessageRevision to enforce composite snapshot/revision integrity).
        stmt = (
            select(
                Message.id,
                Message.conversation_id,
                Message.external_id,
                Message.reply_to_external_id,
                Message.sender_id,
                Participant.display_name,
                Message.sent_at,
            )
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
            .outerjoin(
                Participant,
                and_(
                    Participant.id == Message.sender_id,
                    Participant.corpus_id == self.corpus.id,
                ),
            )
            .where(
                SnapshotMessageRevision.snapshot_id == self.snapshot.id,
                Conversation.corpus_id == self.corpus.id,
                Message.message_type == "message",
            )
            .order_by(Message.sent_at.asc(), Message.id.asc())
        )
        if participant_id is not None and v != "reply_pairs":
            stmt = stmt.where(Message.sender_id == participant_id)
        all_rows = self.session.execute(stmt).all()

        if v == "reply_pairs":
            # Build lookup over full snapshot for reply target resolution, then filter directed
            # reply turns strictly by period and participant BEFORE applying limit (F17 fix!).
            by_conv_ext: dict[tuple[str, str], tuple[str, str | None, str | None]] = {}
            part_names: dict[str, str] = {}
            for mid, cid, ext_id, _rep, sid, pname, _dt in all_rows:
                rsid = sid if pname else None
                if rsid and pname:
                    part_names[rsid] = pname
                if ext_id:
                    by_conv_ext[(cid, ext_id)] = (mid, rsid, pname)

            pair_counts: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
            for _mid, cid, _ext, rep_ext, sid, pname, sent_at in all_rows:
                dt_utc = as_utc(sent_at)
                assert dt_utc is not None
                if tb.date_from is not None and dt_utc < tb.date_from:
                    continue
                if tb.date_to_exclusive is not None and dt_utc >= tb.date_to_exclusive:
                    continue
                src_id = sid if pname else None
                if src_id is None or not rep_ext:
                    continue
                tgt = by_conv_ext.get((cid, rep_ext))
                if tgt is None or tgt[1] is None or tgt[1] == src_id:
                    continue
                tgt_id = tgt[1]
                if participant_id is not None and participant_id not in {src_id, tgt_id}:
                    continue
                a_id, b_id = (src_id, tgt_id) if src_id < tgt_id else (tgt_id, src_id)
                if src_id == a_id:
                    pair_counts[(a_id, b_id)][0] += 1
                else:
                    pair_counts[(a_id, b_id)][1] += 1

            ranked_pairs = sorted(
                pair_counts.items(),
                key=lambda kv: (-(kv[1][0] + kv[1][1]), kv[0][0], kv[0][1]),
            )
            total_pairs = len(ranked_pairs)
            rows_out: list[dict[str, Any]] = []
            facts = [
                f"Всего активных направленных пар ({tb.label}): {total_pairs} "
                f"(показано до {min(lim, total_pairs)})."
            ]
            for (a_id, b_id), (ab, ba) in ranked_pairs[:lim]:
                pa_b = self.state.bind_participant(
                    corpus_id=self.corpus.id,
                    participant_id=a_id,
                    display_name=part_names[a_id],
                )
                pb_b = self.state.bind_participant(
                    corpus_id=self.corpus.id,
                    participant_id=b_id,
                    display_name=part_names[b_id],
                )
                safe_a = sanitize_inline_label(pa_b.display_name, max_chars=36)
                safe_b = sanitize_inline_label(pb_b.display_name, max_chars=36)
                row = {
                    "a": f"{pa_b.alias} ({safe_a})",
                    "b": f"{pb_b.alias} ({safe_b})",
                    "a_to_b": ab,
                    "b_to_a": ba,
                    "total": ab + ba,
                }
                rows_out.append(row)
                facts.append(
                    f"{row['a']} <-> {row['b']}: {ab} / {ba} (всего {ab + ba})"
                )
            skeleton = FactSkeleton(
                title=f"Представление: направленные пары ({tb.label})",
                corpus_id=self.corpus.id,
                snapshot_id=self.snapshot.id,
                facts=facts,
                limitations=["Только разрешённые участники; вовлечённость ≠ согласие."],
                verified_summary_rail=facts[0],
            )
            return self._pack_and_record(
                "query_observatory_views",
                skeleton,
                data={"rows": rows_out, "total_pairs": total_pairs},
            )

        if v == "threads_catalog":
            threads = self.atlas.list_threads(self.corpus.id, snapshot_id=self.snapshot.id)
            # Filter by period / person using exact snapshot+revision memberships BEFORE limit!
            allowed_mids: set[str] | None = None
            if tb.date_from is not None or tb.date_to_exclusive is not None or participant_id:
                allowed_mids = set()
                for mid, _cid, _ext, _rep, sid, pname, sent_at in all_rows:
                    dt_utc = as_utc(sent_at)
                    assert dt_utc is not None
                    if tb.date_from is not None and dt_utc < tb.date_from:
                        continue
                    if tb.date_to_exclusive is not None and dt_utc >= tb.date_to_exclusive:
                        continue
                    rsid = sid if pname else None
                    if participant_id is not None and rsid != participant_id:
                        continue
                    allowed_mids.add(mid)

            filtered_threads: list[tuple[dict[str, Any], int | None]] = []
            if allowed_mids is None:
                filtered_threads = [(th, None) for th in threads]
            else:
                th_ids = [t["id"] for t in threads]
                mems_by_th: dict[str, set[str]] = defaultdict(set)
                if th_ids:
                    for th_id, mid in self.session.execute(
                        select(
                            ContinuingThreadMembership.thread_id,
                            ContinuingThreadMembership.message_id,
                        )
                        .join(
                            ContinuingThread,
                            ContinuingThread.id == ContinuingThreadMembership.thread_id,
                        )
                        .join(
                            SnapshotMessageRevision,
                            and_(
                                SnapshotMessageRevision.snapshot_id == self.snapshot.id,
                                SnapshotMessageRevision.message_id
                                == ContinuingThreadMembership.message_id,
                                SnapshotMessageRevision.revision_id
                                == ContinuingThreadMembership.revision_id,
                            ),
                        )
                        .where(
                            ContinuingThread.corpus_id == self.corpus.id,
                            ContinuingThread.snapshot_id == self.snapshot.id,
                            ContinuingThread.id.in_(th_ids),
                        )
                    ).all():
                        mems_by_th[th_id].add(mid)
                for th in threads:
                    matched_n = len(mems_by_th[th["id"]] & allowed_mids)
                    if matched_n > 0:
                        filtered_threads.append((th, matched_n))

            total_threads = len(filtered_threads)
            facts = [
                f"Продолжающихся тем ({tb.label}): {total_threads} "
                f"(показано до {min(lim, total_threads)})."
            ]
            rows_out = []
            for th, matched_n in filtered_threads[:lim]:
                tb_bind = self.state.bind_thread(
                    corpus_id=self.corpus.id,
                    snapshot_id=self.snapshot.id,
                    thread_id=th["id"],
                    thread_key=th["thread_key"],
                    title=th["title"],
                )
                safe_t = sanitize_inline_label(tb_bind.title, max_chars=50)
                total_members = th.get("member_count", 0)
                row: dict[str, Any] = {
                    "alias": tb_bind.alias,
                    "title": safe_t,
                    "members": total_members,
                }
                if matched_n is not None:
                    row["matched_members"] = matched_n
                    facts.append(
                        f"{tb_bind.alias} «{safe_t}» "
                        f"(в фильтре {matched_n} из {total_members} репл. темы)"
                    )
                else:
                    facts.append(f"{tb_bind.alias} «{safe_t}» ({total_members} репл.)")
                rows_out.append(row)
            skeleton = FactSkeleton(
                title=f"Представление: каталог тем ({tb.label})",
                corpus_id=self.corpus.id,
                snapshot_id=self.snapshot.id,
                facts=facts,
                verified_summary_rail=facts[0],
            )
            return self._pack_and_record(
                "query_observatory_views",
                skeleton,
                data={"rows": rows_out, "total_threads": total_threads},
            )

        filtered = []
        for mid, _cid, _ext, _rep, sid, pname, sent_at in all_rows:
            dt_utc = as_utc(sent_at)
            assert dt_utc is not None
            if tb.date_from is not None and dt_utc < tb.date_from:
                continue
            if tb.date_to_exclusive is not None and dt_utc >= tb.date_to_exclusive:
                continue
            resolved_sid = sid if pname else None
            if participant_id is not None and resolved_sid != participant_id:
                continue
            filtered.append((mid, resolved_sid, pname, dt_utc))

        if v == "participants_summary":
            counts: Counter[tuple[str, str]] = Counter()
            unresolved_cnt = 0
            for _mid, rsid, pname, _dt in filtered:
                if rsid is None or not pname:
                    unresolved_cnt += 1
                else:
                    counts[(rsid, pname)] += 1
            ranked = sorted(
                counts.items(), key=lambda kv: (-kv[1], kv[0][1].casefold(), kv[0][0])
            )
            facts = [
                f"Сводка участников ({tb.label}): {len(ranked)} разрешённых участников, "
                f"неразрешённых сообщений исключено: {unresolved_cnt}."
            ]
            rows_out = []
            for (pid, pname), cnt in ranked[:lim]:
                pb = self.state.bind_participant(
                    corpus_id=self.corpus.id, participant_id=pid, display_name=pname
                )
                safe_p = sanitize_inline_label(pname, max_chars=40)
                rows_out.append({"alias": pb.alias, "name": safe_p, "messages": cnt})
                facts.append(f"{pb.alias} {safe_p}: {cnt} сообщений")
            skeleton = FactSkeleton(
                title=f"Представление: участники ({tb.label})",
                corpus_id=self.corpus.id,
                snapshot_id=self.snapshot.id,
                facts=facts,
                limitations=["Неразрешённые отправители исключены из таблицы участников."],
                verified_summary_rail=facts[0],
            )
            return self._pack_and_record(
                "query_observatory_views",
                skeleton,
                data={"rows": rows_out, "total_participants": len(ranked)},
            )

        if v == "monthly_activity":
            by_month: dict[str, list[int]] = defaultdict(lambda: [0, 0])
            month_authors: dict[str, set[str]] = defaultdict(set)
            for _mid, rsid, _pname, dt_utc in filtered:
                ym = dt_utc.strftime("%Y-%m")
                by_month[ym][0] += 1
                if rsid is not None:
                    month_authors[ym].add(rsid)
                else:
                    by_month[ym][1] += 1
            ordered_months = sorted(by_month)
            total_months = len(ordered_months)
            # Keep the MOST RECENT `lim` months and disclose truncation honestly (R2-9 fix!)
            shown_months = ordered_months[-lim:] if total_months > lim else ordered_months
            omitted_months = total_months - len(shown_months)
            if omitted_months > 0:
                summary_line = (
                    f"Помесячная активность ({tb.label}): всего месяцев — {total_months}, "
                    f"показаны последние {len(shown_months)} "
                    f"(более ранние {omitted_months} скрыты по лимиту limit={lim})."
                )
            else:
                summary_line = (
                    f"Помесячная активность ({tb.label}): месяцев с сообщениями — {total_months}."
                )
            facts = [summary_line]
            rows_out = []
            for ym in shown_months:
                total_m, unres_m = by_month[ym]
                authors_n = len(month_authors[ym])
                rows_out.append(
                    {
                        "month": ym,
                        "messages": total_m,
                        "resolved_authors": authors_n,
                        "unresolved_messages": unres_m,
                    }
                )
                facts.append(
                    f"{ym}: {total_m} сообщ., {authors_n} разреш. авторов, "
                    f"{unres_m} неразреш. сообщ."
                )
            skeleton = FactSkeleton(
                title=f"Представление: активность по месяцам ({tb.label})",
                corpus_id=self.corpus.id,
                snapshot_id=self.snapshot.id,
                facts=facts,
                limitations=(
                    [
                        f"Показаны последние {len(shown_months)} из {total_months} месяцев; "
                        "увеличьте limit или сузьте period для просмотра более ранних месяцев."
                    ]
                    if omitted_months > 0
                    else []
                ),
                verified_summary_rail=summary_line,
            )
            return self._pack_and_record(
                "query_observatory_views",
                skeleton,
                data={
                    "rows": rows_out,
                    "total_months": total_months,
                    "omitted_earlier_months": omitted_months,
                },
            )

        if v == "unresolved_audit":
            unres_ids = [mid for mid, rsid, _p, _dt in filtered if rsid is None]
            aliases = self._bind_message_ids(unres_ids[:lim])
            handle_id = None
            if aliases:
                handle_id = self.state.create_handle(
                    source_tool="query_observatory_views",
                    summary=f"unresolved_audit ({tb.label})",
                    message_aliases=aliases,
                    metadata={"kind": "unresolved_senders"},
                ).handle_id
            facts = [
                f"Аудит неразрешённых отправителей ({tb.label}): "
                f"{len(unres_ids)} из {len(filtered)} сообщений "
                f"({_pct(len(unres_ids) / max(len(filtered), 1))})."
            ]
            skeleton = FactSkeleton(
                title=f"Представление: аудит неразрешённых отправителей ({tb.label})",
                corpus_id=self.corpus.id,
                snapshot_id=self.snapshot.id,
                facts=facts,
                limitations=[
                    "Эти реплики доступны в исходном контексте, но исключены "
                    "из персональных рейтингов."
                ],
                verified_summary_rail=facts[0],
                handle_id=handle_id,
            )
            return self._pack_and_record(
                "query_observatory_views",
                skeleton,
                handle_id=handle_id,
                data={"unresolved_count": len(unres_ids), "total_count": len(filtered)},
            )

        return self._steering_error(
            "query_observatory_views",
            f"Неизвестное представление '{view}'. Допустимо: participants_summary, "
            "monthly_activity, reply_pairs, threads_catalog, unresolved_audit.",
        )
