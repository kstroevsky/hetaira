"""Adaptive MCP tool surface over Hetaira's deterministic observatory services.

Exposes scale-adaptive tool surfaces over one immutable-snapshot-pinned session:
- XS_HARNESS (1B-4B, 4k-8k): 2 ultra-flat tools (ask_community, read_alias)
- S_TIGHT (7B-14B, 4k-16k): 6 flat compound dossier tools (<=5 scalar params each)
- M_BALANCED (24B-32B, 16k-32k): 8 tools (+ combine_handles, query_observatory_views)
- L_DEEP (70B+, 64k-128k+): 9 tools (+ ask_community one-shot dossier/verifier)

Strictly read-only over immutable snapshots, LOCAL_ONLY, with composite corpus/snapshot
isolation and unresolved-sender exclusion from person/dyad aggregates.
"""

from __future__ import annotations

import hashlib
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from fractions import Fraction
from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from ..atlas import AtlasService
from ..investigations import StratumInput, compute_comparison_result
from ..models import Conversation, Message, MessageRevision, Participant, SnapshotMessageRevision
from ..portraits import PortraitService
from ..selectors import resolve_corpus_snapshot
from ..source_reader import SourceReaderService, SourceRevisionMismatchError
from .grounding import (
    as_utc,
    parse_russian_time_expr,
    resolve_participant_fuzzy,
    resolve_snapshot_window,
)
from .packer import ExcerptCard, FactSkeleton, NextStepOption, PackedDossier, pack_dossier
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


def _length_stratum_key(text: str) -> tuple[str, str]:
    n = len((text or "").strip())
    if n < 50:
        return ("short_lt50", "Короткие (<50 симв.)")
    if n < 200:
        return ("medium_50_199", "Средние (50-199 симв.)")
    return ("long_ge200", "Развёрнутые (>=200 симв.)")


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
                            "description": ("Optional target partner/date/thread for compare_by."),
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
                    "earliest turn, qualifications/objections, and later retellings."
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
        shapes = _TOOL_RETURN_SHAPES if self.profile_config.require_return_shape_hints else None
        return compile_compact_tool_catalog(defs, return_shapes=shapes)

    # ------------------------------------------------------------------
    # Unified Dispatch
    # ------------------------------------------------------------------

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> ToolExecutionResult:
        args = dict(arguments or {})
        allowed_names = {d["name"] for d in self.list_tool_definitions()}
        # Allow programmatic calls to core tools even in ZERO_LLM mode, while enforcing
        # strict tool-name validation for MCP calls.
        all_known = set(self._all_tool_definitions().keys())
        if name not in all_known:
            return ToolExecutionResult(
                ok=False,
                tool_name=name,
                text=(
                    f"Неизвестный инструмент '{name}'. "
                    f"Доступные инструменты: {', '.join(sorted(allowed_names))}."
                ),
                is_error=True,
            )

        try:
            if name == "ask_community":
                question = str(args.get("question", "")).strip()
                if not question:
                    return self._steering_error(name, "Параметр 'question' обязателен.")
                if self._ask_handler is None:
                    return self._steering_error(
                        name, "ask_community handler не привязан к этой сессии."
                    )
                return self._ask_handler(question)

            if name == "read_alias":
                alias = str(args.get("alias", "")).strip()
                if alias.startswith("@H"):
                    return self.read_and_check(action="switch_unit", target=alias)
                return self.read_and_check(action="read_context", target=alias)

            if name == "find_evidence":
                return self.find_evidence(
                    query=str(args.get("query", "")),
                    person=args.get("person"),
                    period=args.get("period"),
                    mode=str(args.get("mode", "auto")),
                    limit=int(args.get("limit", self.profile_config.max_excerpts)),
                )

            if name == "inspect_community":
                return self.inspect_community(
                    question_focus=str(args.get("question_focus", "overview")),
                    split_period=args.get("split_period"),
                    exclude_top_speaker=bool(args.get("exclude_top_speaker", False)),
                )

            if name == "inspect_person":
                return self.inspect_person(
                    person=str(args.get("person", "")),
                    compare_by=str(args.get("compare_by", "none")),
                    include_linked_accounts=bool(args.get("include_linked_accounts", False)),
                    slice_target=args.get("slice_target"),
                )

            if name == "inspect_pair":
                return self.inspect_pair(
                    person_a=str(args.get("person_a", "")),
                    person_b=str(args.get("person_b", "")),
                    topic=args.get("topic"),
                )

            if name == "trace_idea_or_term":
                return self.trace_idea_or_term(
                    query_or_thread=str(args.get("query_or_thread", "")),
                    include_counterevidence=bool(args.get("include_counterevidence", True)),
                )

            if name == "read_and_check":
                return self.read_and_check(
                    action=str(args.get("action", "")),
                    target=str(args.get("target", "")),
                    extra=args.get("extra"),
                )

            if name == "combine_handles":
                return self.combine_handles(
                    operation=str(args.get("operation", "list")),
                    left_handle=args.get("left_handle"),
                    right_handle=args.get("right_handle"),
                    filter_value=args.get("filter_value"),
                )

            if name == "query_observatory_views":
                return self.query_observatory_views(
                    view=str(args.get("view", "participants_summary")),
                    period=args.get("period"),
                    person=args.get("person"),
                    limit=int(args.get("limit", 15)),
                )

            return self._steering_error(name, f"Неподдерживаемый инструмент '{name}'.")
        except (ValueError, LookupError, SourceRevisionMismatchError) as error:
            return self._steering_error(name, str(error))

    # ------------------------------------------------------------------
    # Internal Helpers
    # ------------------------------------------------------------------

    def _steering_error(self, tool_name: str, message: str) -> ToolExecutionResult:
        return ToolExecutionResult(
            ok=False,
            tool_name=tool_name,
            text=f"[STEERING_ERROR tool={tool_name}]: {message}",
            is_error=True,
        )

    def _pack_and_record(
        self,
        tool_name: str,
        skeleton: FactSkeleton,
        *,
        handle_id: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> ToolExecutionResult:
        self.last_skeleton = skeleton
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
            data=dict(data or {}),
        )

    def _bind_turn_dict(
        self,
        turn: dict[str, Any],
        *,
        role_tag: str,
        is_counterexample: bool = False,
        priority: float = 1.0,
    ) -> ExcerptCard | None:
        msg_id = turn.get("message_id")
        rev_id = turn.get("revision_id")
        if not msg_id or not rev_id:
            return None
        text = str(turn.get("text") or turn.get("excerpt") or "")
        sender_id = turn.get("sender_id")
        sender_name = str(turn.get("sender_name") or "Неизвестный отправитель")
        sender_label = sender_name
        if sender_id:
            pb = self.state.bind_participant(
                corpus_id=self.corpus.id,
                participant_id=str(sender_id),
                display_name=sender_name,
            )
            sender_label = f"{pb.alias} ({pb.display_name})"
        sent_at = str(turn.get("sent_at") or "")
        # Look up exact stored text_hash for immutable DB verification
        stored_hash = self.session.scalar(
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
                SnapshotMessageRevision.snapshot_id == self.snapshot.id,
                Conversation.corpus_id == self.corpus.id,
                Message.id == msg_id,
                MessageRevision.id == rev_id,
            )
        )
        if stored_hash is None:
            return None
        conv_id = str(turn.get("conversation_id") or "")
        if not conv_id:
            conv_id = str(
                self.session.scalar(select(Message.conversation_id).where(Message.id == msg_id))
                or ""
            )
        mb = self.state.bind_message(
            corpus_id=self.corpus.id,
            snapshot_id=self.snapshot.id,
            message_id=str(msg_id),
            revision_id=str(rev_id),
            conversation_id=conv_id,
            sender_id=str(sender_id) if sender_id else None,
            sender_name=sender_name,
            sender_identity_status="resolved" if sender_id else "unresolved",
            sent_at_iso=sent_at,
            text_hash=stored_hash,
            excerpt=text[:240],
        )
        return ExcerptCard(
            alias=mb.alias,
            sent_at_date=sent_at[:10] or "unknown",
            sender_label=sender_label,
            role_tag=role_tag,
            text=text,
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
                "(влияние, власть, токсичность, убеждение, коалиции)."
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
            person_note = f", участник={res.alias} ({res.display_name})"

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
            sender_label = hit.sender_name
            if hit.sender_id:
                pb = self.state.bind_participant(
                    corpus_id=self.corpus.id,
                    participant_id=hit.sender_id,
                    display_name=hit.sender_name,
                )
                sender_label = f"{pb.alias} ({pb.display_name})"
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
                summary=f"query='{result.query}' ({tb.label})",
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
            "Поиск ограничен текущим снимком архива (LOCAL_ONLY; без внешнего контекста)."
        ]
        if result.truncated_index:
            limitations.append(
                "Локальный семантический индекс ограничен потолком сканирования снимка."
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
                f"trace_idea_or_term(query_or_thread='{result.query[:40]}')",
                "Проследить эволюцию и оговорки во времени",
            )
        )

        skeleton = FactSkeleton(
            title=f"Поиск свидетельств: «{result.query}»",
            corpus_id=self.corpus.id,
            snapshot_id=self.snapshot.id,
            epistemic_level="L1_OBSERVATION",
            causal_status="observed",
            facts=facts,
            limitations=limitations,
            excerpts=excerpts,
            verified_summary_rail=(
                f"По запросу «{result.query}» найдено {result.total_candidates} кандидатов "
                f"в снимке; отобрано {len(result.hits)} реплик ({handle_id or 'без выборки'})."
            ),
            handle_id=handle_id,
            total_available_excerpts=result.total_candidates,
            next_steps=next_steps,
        )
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

        # Bind top participants so aliases @P1..@P5 are ready for follow-up calls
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
            top_part_aliases.append(
                f"{pb.alias} {pb.display_name}: {msg_cnt} репл. "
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
        decisive_handle_id: str | None = None
        summary_rail_parts: list[str] = []

        if pc.get("available") and pc.get("all_participants"):
            res = pc["all_participants"]["result"]
            kit = res.get("kitagawa_decomposition") or {}
            bounds = res.get("missingness_bounds") or {}
            direction_ambiguous = bool(bounds.get("direction_ambiguous"))
            facts.append(
                f"Сдвиг доли подтверждённых ответов (отсечка {pc['split_at']}): "
                f"{_pct(res.get('pooled_before'))} -> {_pct(res.get('pooled_after'))} "
                f"({_pp(res.get('total_change_pp'))})."
            )
            if kit.get("status") == "available":
                facts.append(
                    f"Разложение Китагавы (общая опора): внутри страт "
                    f"{_pp(kit.get('rate_effect_pp'))}, сдвиг состава "
                    f"{_pp(kit.get('composition_effect_pp'))}"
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
                                metadata={"stratum": top_dec},
                            )
                            decisive_handle_id = dec_h.handle_id
                    facts.append(
                        f"Решающая страта неопределённости: {top_dec.get('period')}/"
                        f"{top_dec.get('stratum_key')} (неразрешённых: "
                        f"{top_dec.get('unresolved')}, макс. размах "
                        f"{_pp(top_dec.get('max_swing_pp'))})"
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

        # Leave-one-out sensitivity excluding top resolved speaker
        if exclude_top_speaker and top_speaker_id is not None and pc.get("available"):
            loo = self._leave_one_out_period_shift(
                exclude_participant_id=top_speaker_id,
                split_at_iso=pc["split_at"],
            )
            if loo is not None:
                facts.append(
                    f"Проверка устойчивости без самого активного участника ({top_speaker_name}): "
                    f"{_pct(loo.get('pooled_before'))} -> {_pct(loo.get('pooled_after'))} "
                    f"({_pp(loo.get('total_change_pp'))})."
                )

        if focus in {"overview", "top_topics"} and top_part_aliases:
            facts.append(
                "Топ разрешённых участников по активности: " + "; ".join(top_part_aliases[:4]) + "."
            )

        # Bind focus-relevant excerpts + counterexamples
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
                    t_labels.append(
                        f"{tb_bind.alias} «{tb_bind.title}» ({th.get('member_count', 0)} репл.)"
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
                    f"Проверить устойчивость без самого активного спикера ({top_speaker_name})",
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
        )
        return self._pack_and_record(
            "inspect_community",
            skeleton,
            handle_id=decisive_handle_id,
            data={"overview": ov, "direction_ambiguous": direction_ambiguous},
        )

    def _leave_one_out_period_shift(
        self,
        *,
        exclude_participant_id: str,
        split_at_iso: str,
    ) -> dict[str, Any] | None:
        """Deterministically recompute period reply shift excluding one participant."""
        cutoff = as_utc(datetime.fromisoformat(split_at_iso.replace("Z", "+00:00")))
        if cutoff is None:
            return None
        rows = self.session.execute(
            select(
                Message.id,
                Message.conversation_id,
                Message.external_id,
                Message.reply_to_external_id,
                Message.sender_id,
                Participant.display_name,
                Message.sent_at,
                MessageRevision.text,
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
        ).all()
        by_conv_ext: dict[tuple[str, str], str] = {}
        msg_sender: dict[str, str | None] = {}
        for mid, cid, ext_id, _rep, sid, pname, _dt, _txt in rows:
            if ext_id:
                by_conv_ext[(cid, ext_id)] = mid
            msg_sender[mid] = sid if pname else None

        replied_by_other: set[str] = set()
        for mid, cid, _ext, rep_ext, _sid, _pname, _dt, _txt in rows:
            if not rep_ext:
                continue
            tgt = by_conv_ext.get((cid, rep_ext))
            if (
                tgt
                and tgt != mid
                and msg_sender.get(mid) is not None
                and msg_sender.get(mid) != msg_sender.get(tgt)
            ):
                replied_by_other.add(tgt)

        buckets: dict[str, dict[str, list[int]]] = {
            "before": defaultdict(lambda: [0, 0]),
            "after": defaultdict(lambda: [0, 0]),
        }
        for mid, _cid, _ext, _rep, sid, pname, sent_at, txt in rows:
            resolved_sid = sid if pname else None
            if resolved_sid is None or resolved_sid == exclude_participant_id:
                continue
            dt_utc = as_utc(sent_at)
            assert dt_utc is not None
            period = "before" if dt_utc < cutoff else "after"
            skey, _ = _length_stratum_key(txt or "")
            buckets[period][skey][0] += 1
            if mid in replied_by_other:
                buckets[period][skey][1] += 1

        if not buckets["before"] or not buckets["after"]:
            return None
        b_strata = [
            StratumInput(stratum_key=k, label=k, eligible=v[0], confirmed=v[1], unresolved=0)
            for k, v in sorted(buckets["before"].items())
        ]
        a_strata = [
            StratumInput(stratum_key=k, label=k, eligible=v[0], confirmed=v[1], unresolved=0)
            for k, v in sorted(buckets["after"].items())
        ]
        comp, _ = compute_comparison_result(b_strata, a_strata)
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

        facts: list[str] = [
            (
                f"Участник {res.alias} ({res.display_name}): {out['messages_sent']} сообщений "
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
                    f"{pb.alias} {pb.display_name} "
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
        dim = (compare_by or "none").strip().lower()
        if dim != "none":
            slice_a_arg: str | None = None
            if slice_target:
                if dim == "partner":
                    pr = resolve_participant_fuzzy(
                        self.session, self.corpus.id, slice_target, session_state=self.state
                    )
                    if pr.status == "resolved":
                        slice_a_arg = pr.participant_id
                elif dim == "period":
                    tb = parse_russian_time_expr(
                        slice_target,
                        archive_min=self.window.archive_min,
                        archive_max=self.window.archive_max,
                    )
                    slice_a_arg = tb.split_at_iso
                else:
                    th = self.state.get_thread(slice_target)
                    slice_a_arg = th.thread_key if th else slice_target

            sc = self.portraits.compare_participant_slices(
                self.corpus.id,
                res.participant_id,
                dimension=dim,
                snapshot_id=self.snapshot.id,
                slice_a=slice_a_arg,
            )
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
                        f"Разобрать направленную пару {res.display_name} <-> {p0.display_name}",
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
            title=f"Двунаправленный портрет: {res.alias} ({res.display_name})",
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
        # Preserve exact canonical A/B orientation returned by AtlasService so directional
        # counts and shares can NEVER be accidentally swapped.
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
        de = pa["engagement"]
        al = pa["expressed_alignment"]
        bl = pa["baseline"]
        triads = pa.get("triad_episodes") or []

        facts: list[str] = [
            (
                f"Направленное взаимодействие {pa_bind.alias} ({pa_bind.display_name}) <-> "
                f"{pb_bind.alias} ({pb_bind.display_name}): "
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

        excerpts: list[ExcerptCard] = []
        for idx, ep in enumerate((al.get("agreeing_episodes") or [])[:2]):
            card = self._bind_turn_dict(ep, role_tag="agreeing_exchange", priority=8.5 - idx)
            if card:
                excerpts.append(card)
        for idx, ep in enumerate((al.get("disagreeing_episodes") or [])[:2]):
            card = self._bind_turn_dict(
                ep, role_tag="disagreeing_exchange", is_counterexample=True, priority=8.0 - idx
            )
            if card:
                excerpts.append(card)
        if not excerpts:
            for idx, ep in enumerate((de.get("episodes") or [])[:4]):
                turn = ep.get("opening_turn") or ep
                card = self._bind_turn_dict(
                    turn,
                    role_tag="directed_exchange",
                    is_counterexample=(idx == 1),
                    priority=8.0 - idx,
                )
                if card:
                    excerpts.append(card)

        next_steps = [
            NextStepOption(
                (
                    f"inspect_person(person='{ra.alias}', compare_by='partner', "
                    f"slice_target='{rb.alias}')"
                ),
                f"Сравнить стиль {ra.display_name} с {rb.display_name} vs остальные",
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
            title=f"Атлас пары: {ra.alias} ({ra.display_name}) <-> {rb.alias} ({rb.display_name})",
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
            data={"pair_key": pa.get("pair_key")},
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

        # 1. Check snapshot-scoped ContinuingThreads first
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
                f"Сохранённая продолжающаяся тема {tb.alias} «{tb.title}»: "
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

        # 2. Trace term evolution via 4-channel routed retrieval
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

        facts.append(
            f"Хронологическая трассировка «{query_str}»: найдено {len(chrono)} релевантных реплик "
            f"в {evo['distinct_episodes']} эпизодах от {evo['distinct_resolved_speakers']} "
            f"разрешённых участников."
        )
        if earliest is not None:
            facts.append(
                f"Первое наблюдаемое упоминание в снимке: {earliest.sent_at.date().isoformat()} "
                f"({earliest.sender_name})."
            )
        if latest is not None and latest.message_id != earliest.message_id:
            facts.append(
                f"Последнее наблюдаемое упоминание: {latest.sent_at.date().isoformat()} "
                f"({latest.sender_name})."
            )
        facts.append(f"Реплик с оговорками, уточнениями или возражениями: {len(quals)}.")

        existing_ids = {
            self.state.get_message(a).message_id for a in bound_aliases if self.state.get_message(a)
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
            sender_label = hit.sender_name
            if hit.sender_id:
                pb = self.state.bind_participant(
                    corpus_id=self.corpus.id,
                    participant_id=hit.sender_id,
                    display_name=hit.sender_name,
                )
                sender_label = f"{pb.alias} ({pb.display_name})"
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
                summary=f"evolution of '{query_str[:32]}'",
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
            title=f"Трассировка идеи / термина: «{query_str}»",
            corpus_id=self.corpus.id,
            snapshot_id=self.snapshot.id,
            epistemic_level="L1_OBSERVATION",
            causal_status="observed",
            facts=facts,
            limitations=[
                "«Первое упоминание» означает первое наблюдаемое в данном снимке, "
                "а не абсолютное происхождение идеи за пределами архива."
            ],
            excerpts=excerpts,
            verified_summary_rail=facts[0],
            handle_id=handle_id,
            total_available_excerpts=len(excerpts),
            next_steps=next_steps,
        )
        return self._pack_and_record("trace_idea_or_term", skeleton, handle_id=handle_id)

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
            facts = [
                (
                    f"Точная реплика {binding.alias}: отправитель={anchor.sender_name} "
                    f"(статус={anchor.sender_identity_status}), дата={anchor.sent_at.isoformat()}, "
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
            anchor_card = ExcerptCard(
                alias=binding.alias,
                sent_at_date=anchor.sent_at.date().isoformat(),
                sender_label=anchor.sender_name,
                role_tag="ANCHOR_EXACT",
                text=anchor.text,
                priority=10.0,
            )
            excerpts.append(anchor_card)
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
            return self._pack_and_record(
                "read_and_check",
                skeleton,
                data={"message_id": anchor.message_id, "revision_id": anchor.revision_id},
            )

        if act == "switch_unit":
            units = self.state.unit_counts(tgt)
            top_str = ", ".join(
                f"{item['contributor']}: {item['messages']}" for item in units["top_contributors"]
            )
            facts = [
                f"Выборка {units['handle_id']} ({units['summary']}):",
                (
                    f"Сообщений: {units['message_count']} | "
                    f"Диалогов: {units['distinct_conversations']} | "
                    f"Эпизодов: {units['distinct_episodes']} | Разрешённых участников: "
                    f"{units['distinct_resolved_contributors']} | Неразрешённых реплик: "
                    f"{units['unresolved_sender_messages']}."
                ),
                f"Доля самого частого разрешённого автора: "
                f"{_pct(units['dominant_contributor_share'])}.",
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
                limitations=[
                    "Неразрешённые отправители учтены отдельно и не входят в число участников."
                ],
                verified_summary_rail=facts[1],
            )
            return self._pack_and_record("read_and_check", skeleton, handle_id=tgt, data=units)

        if act == "triage_ambiguous":
            handle = self.state.get_handle(tgt)
            if handle is None:
                return self._steering_error(
                    "read_and_check", f"Выборка '{tgt}' не найдена в сессии."
                )
            excerpts = []
            for idx, alias in enumerate(handle.message_aliases[:5]):
                mb = self.state.get_message(alias)
                if mb is None:
                    continue
                excerpts.append(
                    ExcerptCard(
                        alias=mb.alias,
                        sent_at_date=mb.sent_at_iso[:10],
                        sender_label=mb.sender_name,
                        role_tag="ambiguous_unresolved",
                        text=mb.excerpt,
                        is_counterexample=(idx == 0),
                        priority=9.0 - idx,
                    )
                )
            skeleton = FactSkeleton(
                title=f"Разбор неопределённых реплик ({handle.handle_id})",
                corpus_id=self.corpus.id,
                snapshot_id=self.snapshot.id,
                epistemic_level="L1_OBSERVATION",
                causal_status="observed",
                facts=[
                    f"Выборка {handle.handle_id} ({handle.summary}): показано {len(excerpts)} "
                    f"из {len(handle.message_aliases)} неразрешённых/цензурированных реплик."
                ],
                limitations=[
                    "Ручной просмотр помогает оценить, могли ли пропущенные "
                    "ответы изменить знак сдвига."
                ],
                excerpts=excerpts,
                verified_summary_rail=(
                    f"Показано {len(excerpts)} неразрешённых реплик из {handle.handle_id}."
                ),
                handle_id=handle.handle_id,
                total_available_excerpts=len(handle.message_aliases),
                next_steps=[
                    NextStepOption(
                        f"read_and_check(action='read_context', target='{excerpts[0].alias}')",
                        "Открыть контекст первой реплики",
                    )
                ]
                if excerpts
                else [],
            )
            return self._pack_and_record("read_and_check", skeleton, handle_id=handle.handle_id)

        if act == "check_claim":
            ref_skeleton = self.last_skeleton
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
                f"Статус проверки: {'PASSED' if report.passed else 'FAILED'}.",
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
            skeleton = FactSkeleton(
                title="Детерминированная проверка утверждения",
                corpus_id=self.corpus.id,
                snapshot_id=self.snapshot.id,
                epistemic_level="L2_MEASUREMENT",
                causal_status="observed",
                facts=facts,
                verified_summary_rail=facts[0],
            )
            return self._pack_and_record(
                "read_and_check",
                skeleton,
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
                facts.append(f"{h.handle_id}: {len(h.message_aliases)} репл. ({h.summary})")
            skeleton = FactSkeleton(
                title="Реестр выборок (@H*)",
                corpus_id=self.corpus.id,
                snapshot_id=self.snapshot.id,
                epistemic_level="L1_OBSERVATION",
                causal_status="observed",
                facts=facts,
                verified_summary_rail=facts[0],
            )
            return self._pack_and_record("combine_handles", skeleton)

        if not left_handle:
            return self._steering_error("combine_handles", "Укажите left_handle (например, @H1).")

        exclude_pid: str | None = None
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
                        sender_label=mb.sender_name,
                        role_tag="combined_handle",
                        text=mb.excerpt,
                        priority=8.0 - idx,
                    )
                )
        skeleton = FactSkeleton(
            title=f"Алгебра выборок: {new_h.handle_id} = {new_h.summary}",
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

        if v == "reply_pairs":
            pairs = self.atlas.list_pairs(self.corpus.id, snapshot_id=self.snapshot.id, limit=lim)
            rows_out: list[dict[str, Any]] = []
            facts = [f"Всего активных направленных пар в снимке: {len(pairs['pairs'])}."]
            for item in pairs["pairs"][:lim]:
                pa_b = self.state.bind_participant(
                    corpus_id=self.corpus.id,
                    participant_id=item["participant_a"]["id"],
                    display_name=item["participant_a"]["display_name"],
                )
                pb_b = self.state.bind_participant(
                    corpus_id=self.corpus.id,
                    participant_id=item["participant_b"]["id"],
                    display_name=item["participant_b"]["display_name"],
                )
                if participant_id and participant_id not in {
                    pa_b.participant_id,
                    pb_b.participant_id,
                }:
                    continue
                row = {
                    "a": f"{pa_b.alias} ({pa_b.display_name})",
                    "b": f"{pb_b.alias} ({pb_b.display_name})",
                    "a_to_b": item["a_to_b_replies"],
                    "b_to_a": item["b_to_a_replies"],
                    "total": item["total_directed_replies"],
                }
                rows_out.append(row)
                facts.append(
                    f"{row['a']} <-> {row['b']}: {row['a_to_b']} / {row['b_to_a']} "
                    f"(всего {row['total']})"
                )
            skeleton = FactSkeleton(
                title="Представление: направленные пары (reply_pairs)",
                corpus_id=self.corpus.id,
                snapshot_id=self.snapshot.id,
                facts=facts,
                limitations=["Только разрешённые участники; вовлечённость ≠ согласие."],
                verified_summary_rail=facts[0],
            )
            return self._pack_and_record(
                "query_observatory_views", skeleton, data={"rows": rows_out}
            )

        if v == "threads_catalog":
            threads = self.atlas.list_threads(self.corpus.id, snapshot_id=self.snapshot.id)
            facts = [f"Продолжающихся тем в снимке: {len(threads)}."]
            rows_out = []
            for th in threads[:lim]:
                tb_bind = self.state.bind_thread(
                    corpus_id=self.corpus.id,
                    snapshot_id=self.snapshot.id,
                    thread_id=th["id"],
                    thread_key=th["thread_key"],
                    title=th["title"],
                )
                row = {
                    "alias": tb_bind.alias,
                    "title": tb_bind.title,
                    "members": th.get("member_count", 0),
                }
                rows_out.append(row)
                facts.append(f"{tb_bind.alias} «{tb_bind.title}» ({row['members']} репл.)")
            skeleton = FactSkeleton(
                title="Представление: каталог тем (threads_catalog)",
                corpus_id=self.corpus.id,
                snapshot_id=self.snapshot.id,
                facts=facts,
                verified_summary_rail=facts[0],
            )
            return self._pack_and_record(
                "query_observatory_views", skeleton, data={"rows": rows_out}
            )

        # Scalar-tuple query for participants_summary / monthly_activity / unresolved_audit
        stmt = (
            select(
                Message.id,
                Message.sender_id,
                Participant.display_name,
                Message.sent_at,
                MessageRevision.text,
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
        raw_rows = self.session.execute(stmt).all()
        filtered = []
        for mid, sid, pname, sent_at, txt in raw_rows:
            dt_utc = as_utc(sent_at)
            assert dt_utc is not None
            if tb.date_from is not None and dt_utc < tb.date_from:
                continue
            if tb.date_to_exclusive is not None and dt_utc >= tb.date_to_exclusive:
                continue
            resolved_sid = sid if pname else None
            if participant_id is not None and resolved_sid != participant_id:
                continue
            filtered.append((mid, resolved_sid, pname, dt_utc, txt or ""))

        if v == "participants_summary":
            counts: Counter[tuple[str, str]] = Counter()
            unresolved_cnt = 0
            for _mid, rsid, pname, _dt, _txt in filtered:
                if rsid is None or not pname:
                    unresolved_cnt += 1
                else:
                    counts[(rsid, pname)] += 1
            ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0][1].casefold(), kv[0][0]))
            facts = [
                f"Сводка участников ({tb.label}): {len(ranked)} разрешённых участников, "
                f"неразрешённых сообщений исключено: {unresolved_cnt}."
            ]
            rows_out = []
            for (pid, pname), cnt in ranked[:lim]:
                pb = self.state.bind_participant(
                    corpus_id=self.corpus.id, participant_id=pid, display_name=pname
                )
                rows_out.append({"alias": pb.alias, "name": pname, "messages": cnt})
                facts.append(f"{pb.alias} {pname}: {cnt} сообщений")
            skeleton = FactSkeleton(
                title=f"Представление: участники ({tb.label})",
                corpus_id=self.corpus.id,
                snapshot_id=self.snapshot.id,
                facts=facts,
                limitations=["Неразрешённые отправители исключены из таблицы участников."],
                verified_summary_rail=facts[0],
            )
            return self._pack_and_record(
                "query_observatory_views", skeleton, data={"rows": rows_out}
            )

        if v == "monthly_activity":
            by_month: dict[str, list[int]] = defaultdict(lambda: [0, 0])
            month_authors: dict[str, set[str]] = defaultdict(set)
            for _mid, rsid, _pname, dt_utc, _txt in filtered:
                ym = dt_utc.strftime("%Y-%m")
                by_month[ym][0] += 1
                if rsid is not None:
                    month_authors[ym].add(rsid)
                else:
                    by_month[ym][1] += 1
            facts = [
                f"Помесячная активность ({tb.label}): месяцев с сообщениями — {len(by_month)}."
            ]
            rows_out = []
            for ym in sorted(by_month)[:lim]:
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
                verified_summary_rail=facts[0],
            )
            return self._pack_and_record(
                "query_observatory_views", skeleton, data={"rows": rows_out}
            )

        if v == "unresolved_audit":
            unres_ids = [mid for mid, rsid, _p, _dt, _t in filtered if rsid is None]
            aliases = self._bind_message_ids(unres_ids[:lim])
            handle_id = None
            if aliases:
                handle_id = self.state.create_handle(
                    source_tool="query_observatory_views",
                    summary=f"unresolved_audit ({tb.label})",
                    message_aliases=aliases,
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
