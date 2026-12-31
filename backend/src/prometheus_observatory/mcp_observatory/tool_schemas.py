"""Profile-adaptive MCP tool schema registry and strict scalar argument parsers."""

from __future__ import annotations

import hashlib
import math
import unicodedata
from fractions import Fraction
from typing import Any

from .output_schemas import output_schema
from .profiles import ModelProfile

TOOL_RETURN_SHAPES: dict[str, str] = {
    "ask_community": "VerifiedFactCard(facts, @M*, caveats, verification_status, next_steps)",
    "read_alias": "ScopedSource(@M*, exact_text, text_hash, before[3], after[3], reply_target)",
    "find_evidence": "LeanMarkdown(routed_hits[@M*], temporal_forest, handle=@H*, next_steps)",
    "inspect_community": (
        "LeanMarkdown(period_shift, kitagawa, manski_bounds, cohort, @M*, @H*, next_steps)"
    ),
    "inspect_community_tone": (
        "LeanMarkdown(community_tone_shares, cue_summaries, period, topic, next_steps)"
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
    "review_owner_plan": "LeanMarkdown(archive_date, owner @P*, goal, week_steps, position)",
}

# Shown to the user, for example when a client asks for permission to run a tool.
_TOOL_TITLES: dict[str, str] = {
    "ask_community": "Ответить на вопрос об архиве",
    "read_alias": "Открыть сообщение или выборку",
    "find_evidence": "Найти сообщения",
    "inspect_community": "Показать сводку по сообществу",
    "inspect_community_tone": "Показать тон сообщества",
    "inspect_person": "Показать портрет участника",
    "inspect_pair": "Показать общение двух участников",
    "trace_idea_or_term": "Проследить тему во времени",
    "read_and_check": "Открыть контекст или проверить утверждение",
    "combine_handles": "Объединить или сузить выборки",
    "query_observatory_views": "Показать таблицу с подсчётами",
    "review_owner_plan": "Показать мой план",
}
# The server opens the database so that it refuses writes, and reads nothing but this archive.
_READ_ONLY = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}


def to_float(value: Any) -> float | None:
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


def pct(value: Any) -> str:
    num = to_float(value)
    if num is None:
        return "н/д"
    return f"{round(num * 100.0, 1):.1f}%"


def pp(value: Any) -> str:
    num = to_float(value)
    if num is None:
        return "н/д"
    return f"{num:+.1f} п.п."


def sha256_text(text: str) -> str:
    return hashlib.sha256(unicodedata.normalize("NFC", text or "").encode("utf-8")).hexdigest()


def parse_str(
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


def parse_bool(val: Any, param_name: str, *, default: bool = False) -> bool:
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


def parse_int(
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


def all_tool_definitions() -> dict[str, dict[str, Any]]:
    """Return canonical MCP JSON Schema definitions for all Adaptive Observatory tools."""
    return {
        name: {
            **tool,
            "title": _TOOL_TITLES[name],
            "annotations": dict(_READ_ONLY),
            "outputSchema": output_schema(name),
        }
        for name, tool in _tool_inputs().items()
    }


def _tool_inputs() -> dict[str, dict[str, Any]]:
    return {
        "ask_community": {
            "name": "ask_community",
            "description": (
                "Answer a Russian or English community question end-to-end with deterministic "
                "grounding, Kitagawa/Manski bounds, verbatim @M* quotes, and verification. "
                "A short follow-up ('А в марте?') needs 'continues': the @D* id of the last answer."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "question": {
                        "type": "string",
                        "description": "Natural-language question about the community archive.",
                    },
                    "continues": {
                        "type": "string",
                        "description": (
                            "For a follow-up: the dossier id (@D*) of the ask_community answer "
                            "that it continues."
                        ),
                    },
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
                            "'15 февраля 2025', 'с 10 по 20 февраля', 'последний месяц'."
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
        "inspect_community_tone": {
            "name": "inspect_community_tone",
            "description": (
                "Read-only community, period, and topic tone shares and cue summaries "
                "for one pinned snapshot. Person-level tone, facts, psych, and lab "
                "payloads are refused. snapshot_id is required and must match the session."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "snapshot_id": {
                        "type": "string",
                        "description": "Required pinned snapshot id.",
                    },
                    "period": {
                        "type": "string",
                        "description": "Optional period: YYYY or YYYY-MM.",
                    },
                    "topic": {
                        "type": "string",
                        "description": "Optional TopicIndex topic key.",
                    },
                },
                "required": ["snapshot_id"],
                "additionalProperties": False,
            },
        },
        "inspect_community": {
            "name": "inspect_community",
            "description": (
                "Compute community overview, period shift (Kitagawa + Manski bounds + "
                "continuing cohort + leave-one-out sensitivity), welcomes, unanswered turns, "
                "or top_topics: what everyone or one person talks about."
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
                    "period": {
                        "type": "string",
                        "description": (
                            "Limit overview, unanswered or top_topics to one period. "
                            "Examples: '2025-02', '15 февраля 2025', 'с 10 по 20 февраля'."
                        ),
                    },
                    "person": {
                        "type": "string",
                        "description": "Only with top_topics: the topics of one participant.",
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
                    "period": {
                        "type": "string",
                        "description": (
                            "Limit the portrait to one period (only with compare_by='none'). "
                            "Examples: '2025-02', '15 февраля 2025', 'с 10 по 20 февраля'."
                        ),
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
                    "period": {
                        "type": "string",
                        "description": (
                            "Count only replies sent in one period. "
                            "Examples: '2025-02', '15 февраля 2025', 'с 10 по 20 февраля'."
                        ),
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
                        "description": (
                            "read_context: how many messages around it (0-10). "
                            "check_claim: the @D* answer to check against."
                        ),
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
        "review_owner_plan": {
            "name": "review_owner_plan",
            "description": (
                "Show the owner's own plan: archive date, active goal, this week's steps with "
                "reasons and cautions, and the owner's position over the last 28 days."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
        },
    }


def tool_names_for_profile(profile: ModelProfile) -> tuple[str, ...]:
    """Return ordered tool names exposed to the given model scale profile."""
    if profile == ModelProfile.ZERO_LLM:
        return ()
    if profile == ModelProfile.XS_HARNESS:
        return ("ask_community", "read_alias")
    if profile == ModelProfile.S_TIGHT:
        return (
            "find_evidence",
            "inspect_community",
            "inspect_community_tone",
            "inspect_person",
            "inspect_pair",
            "trace_idea_or_term",
            "read_and_check",
            "review_owner_plan",
        )
    if profile == ModelProfile.M_BALANCED:
        return (
            "find_evidence",
            "inspect_community",
            "inspect_community_tone",
            "inspect_person",
            "inspect_pair",
            "trace_idea_or_term",
            "read_and_check",
            "combine_handles",
            "query_observatory_views",
            "review_owner_plan",
        )
    return (
        "find_evidence",
        "inspect_community",
        "inspect_community_tone",
        "inspect_person",
        "inspect_pair",
        "trace_idea_or_term",
        "read_and_check",
        "combine_handles",
        "query_observatory_views",
        "review_owner_plan",
        "ask_community",
    )


def list_tool_definitions_for_profile(profile: ModelProfile) -> list[dict[str, Any]]:
    """The tools of a profile. Only the largest one gets the output schemas.

    They take several times more room than the rest of the list, and a client may show the whole
    list to its model. Every profile gets the structured results themselves.
    """
    all_defs = all_tool_definitions()
    offered = [all_defs[n] for n in tool_names_for_profile(profile)]
    if profile is not ModelProfile.L_DEEP:
        for tool in offered:
            del tool["outputSchema"]
    return offered


COMMUNITY_TONE_TOOL_NAMES = ("inspect_community_tone",)
MCP_REFUSAL_CODE = "mcp_person_scope_forbidden"
MCP_IN_APP_ONLY = "Это есть только в приложении: Участники → имя."
_PERSON_SCOPE_KEYS = frozenset(
    {
        "person",
        "person_a",
        "person_b",
        "participant_id",
        "participant",
        "about_person",
    }
)
_FORBIDDEN_TOOL_MARKERS = (
    "person_tone",
    "inspect_person_tone",
    "person_feeling",
    "person_facts",
    "inspect_facts",
    "track_a",
    "track_b",
    "psych",
    "experimental_lab",
    "inspect_lab",
    "lab_",
)
_FORBIDDEN_FOCUS = frozenset(
    {
        "person_tone",
        "tone_person",
        "feelings",
        "facts",
        "psych",
        "lab",
        "experimental_lab",
        "portrait",
    }
)


def community_tone_tool_definitions() -> dict[str, dict[str, Any]]:
    """Read-only community/period/topic tone shares. Never person-scoped."""
    return {"inspect_community_tone": all_tool_definitions()["inspect_community_tone"]}


def mcp_person_scope_refusal(tool_name: str, arguments: dict[str, Any] | None) -> str | None:
    """Return a typed refusal reason when a call asks for person-scoped private payloads."""
    name = (tool_name or "").strip().lower()
    args = arguments or {}
    if any(marker in name for marker in _FORBIDDEN_TOOL_MARKERS):
        return MCP_REFUSAL_CODE
    focus = str(args.get("question_focus") or args.get("focus") or args.get("scope") or "")
    if focus.strip().lower() in _FORBIDDEN_FOCUS:
        return MCP_REFUSAL_CODE
    wants_tone = any(
        str(args.get(key) or "").strip()
        for key in ("tone", "feeling", "feelings", "mood", "tone_share")
    )
    wants_private = any(
        str(args.get(key) or "").strip()
        for key in ("facts", "psych", "lab", "experimental_lab", "track")
    )
    has_person = any(args.get(key) not in (None, "", False) for key in _PERSON_SCOPE_KEYS)
    if name in COMMUNITY_TONE_TOOL_NAMES and has_person:
        return MCP_REFUSAL_CODE
    if (wants_tone or wants_private) and has_person:
        return MCP_REFUSAL_CODE
    if name == "inspect_person" and (wants_tone or wants_private):
        return MCP_REFUSAL_CODE
    if name == "inspect_pair" and (wants_tone or wants_private):
        return MCP_REFUSAL_CODE
    view = str(args.get("view") or "").strip().lower()
    if view in {"person_tone", "facts", "psych", "lab", "experimental_lab"}:
        return MCP_REFUSAL_CODE
    return None
