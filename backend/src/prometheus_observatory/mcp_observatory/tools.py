"""Adaptive MCP tool surface over Hetaira's deterministic observatory services.

Exposes scale-adaptive tool surfaces over one immutable-snapshot-pinned session:
- ZERO_LLM (0B): 0 MCP tools (deterministic Fact Cards directly)
- XS_HARNESS (1B-4B, 4k-8k): 2 ultra-flat tools (ask_community, read_alias)
- S_TIGHT (7B-14B, 4k-16k): 8 flat compound dossier tools (<=5 scalar params each)
- M_BALANCED (24B-32B, 16k-32k): 10 tools (+ combine_handles, query_observatory_views)
- L_DEEP (70B+, 64k-128k+): 11 tools (+ ask_community one-shot dossier/verifier)

Strictly READ-ONLY over immutable snapshots, LOCAL_ONLY, with composite corpus/snapshot
isolation and unresolved-sender exclusion from person/dyad aggregates.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from typing import Any

import httpx
from sqlalchemy import and_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..atlas import AtlasService
from ..identity import CONFIRMED_LINKS, active_linked_clusters
from ..investigations import compute_comparison_result
from ..models import (
    Conversation,
    Message,
    MessageRevision,
    Participant,
    SnapshotMessageRevision,
    SnapshotToneFact,
)
from ..portraits import PortraitService
from ..selectors import resolve_corpus_snapshot
from ..source_reader import SourceReaderService, SourceRevisionMismatchError
from ..tone.cues import CUE_BITS
from .analytical_views import execute_observatory_view
from .grounding import (
    as_utc,
    parse_russian_time_expr,
    resolve_participant_fuzzy,
    resolve_snapshot_window,
)
from .owner_plan import owner_plan_skeleton
from .packer import (
    ExcerptCard,
    FactSkeleton,
    NextStepOption,
    PackedDossier,
    pack_dossier,
    sanitize_inline_label,
)
from .period_dossiers import (
    QUESTION_RULE_NOTE,
    PeriodDossier,
    PeriodScope,
    QuestionIndex,
    community_in_period,
    first_and_last_fact,
    load_question_index,
    pair_in_period,
    person_in_period,
    topics_in_period,
    unanswered_questions,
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
from .structured_results import change, points, reply_rate, sample, share
from .structured_results import period as period_numbers
from .structured_results import person as person_ref
from .tool_schemas import (
    MCP_IN_APP_ONLY,
    all_tool_definitions,
    list_tool_definitions_for_profile,
    mcp_person_scope_refusal,
)
from .tool_schemas import (
    TOOL_RETURN_SHAPES as _TOOL_RETURN_SHAPES,
)
from .tool_schemas import (
    parse_bool as _parse_bool,
)
from .tool_schemas import (
    parse_int as _parse_int,
)
from .tool_schemas import (
    parse_str as _parse_str,
)
from .tool_schemas import (
    pct as _pct,
)
from .tool_schemas import (
    pp as _pp,
)
from .tool_schemas import (
    sha256_text as _sha256_text,
)
from .tool_schemas import (
    to_float as _to_float,
)
from .topics import TopicIndex, load_topic_index, topic_words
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
        ask_handler: Callable[[str, str | None], ToolExecutionResult] | None = None,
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
        self._topic_index: TopicIndex | None = None
        self._question_index: QuestionIndex | None = None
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
        # False while a request is served that may not rely on the requests before it.
        self.session_memory = True

    def set_ask_handler(
        self, handler: Callable[[str, str | None], ToolExecutionResult]
    ) -> None:
        self._ask_handler = handler

    # ------------------------------------------------------------------
    # Tool Schema Registry (Profile-Adaptive)
    # ------------------------------------------------------------------

    def _all_tool_definitions(self) -> dict[str, dict[str, Any]]:
        return all_tool_definitions()

    def list_tool_definitions(self) -> list[dict[str, Any]]:
        return list_tool_definitions_for_profile(self.profile_config.profile)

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
        session_memory: bool = True,
    ) -> ToolExecutionResult:
        self.session_memory = session_memory
        try:
            return self._call_tool(name, arguments, strict_profile=strict_profile)
        finally:
            self.session_memory = True

    def _call_tool(
        self, name: str, arguments: dict[str, Any] | None, *, strict_profile: bool
    ) -> ToolExecutionResult:
        if not isinstance(name, str) or not name.strip():
            return self._steering_error("unknown", "Имя инструмента должно быть строкой.")
        if arguments is not None and not isinstance(arguments, dict):
            return self._steering_error(name, "Аргументы инструмента должны быть JSON-объектом.")
        args = dict(arguments or {})

        refusal = mcp_person_scope_refusal(name, args)
        if refusal is not None:
            return self._privacy_refusal(name, refusal)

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
            if name == "inspect_community_tone":
                snapshot_id = (
                    _parse_str(args.get("snapshot_id"), "snapshot_id") or self.snapshot.id
                )
                return self.inspect_community_tone(
                    snapshot_id=snapshot_id,
                    period=_parse_str(args.get("period"), "period"),
                    topic=_parse_str(args.get("topic"), "topic"),
                )

            if name == "ask_community":
                question = _parse_str(args.get("question"), "question", required=True)
                assert question is not None
                if self._ask_handler is None:
                    return self._steering_error(
                        name, "ask_community handler не привязан к этой сессии."
                    )
                return self._ask_handler(
                    question, _parse_str(args.get("continues"), "continues")
                )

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
                    period=_parse_str(args.get("period"), "period"),
                    person=_parse_str(args.get("person"), "person"),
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
                    period=_parse_str(args.get("period"), "period"),
                )

            if name == "inspect_pair":
                person_a = _parse_str(args.get("person_a"), "person_a", required=True)
                person_b = _parse_str(args.get("person_b"), "person_b", required=True)
                assert person_a is not None and person_b is not None
                return self.inspect_pair(
                    person_a=person_a,
                    person_b=person_b,
                    topic=_parse_str(args.get("topic"), "topic"),
                    period=_parse_str(args.get("period"), "period"),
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

            if name == "review_owner_plan":
                return self.review_owner_plan()

            return self._steering_error(name, f"Неподдерживаемый инструмент '{name}'.")
        except (
            ValueError,
            LookupError,
            TypeError,
            OverflowError,
            SourceRevisionMismatchError,
        ) as e:
            return self._steering_error(name, str(e))
        except httpx.HTTPError as error:
            # Imported here: embeddings and tools both build on routed_retrieval.
            from .embeddings import describe_local_model_error

            return self._steering_error(
                name,
                f"Поиск не выполнен: {describe_local_model_error(error)}. Запустите локальный "
                "сервер эмбеддингов/реранкера или перезапустите MCP-сервер без него.",
            )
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

    def _privacy_refusal(self, tool_name: str, code: str) -> ToolExecutionResult:
        return ToolExecutionResult(
            ok=False,
            tool_name=tool_name,
            text=f"[MCP_REFUSAL code={code}]: {MCP_IN_APP_ONLY}",
            data={"refusal": code, "reason": MCP_IN_APP_ONLY, "person_rows": []},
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
        skeleton.answered_by = tool_name
        skeleton.next_steps = self._adapt_next_steps_for_profile(skeleton.next_steps)
        self._populate_trusted_numeric_values(skeleton)
        if record_as_last_skeleton:
            self.state.bind_dossier(skeleton, is_analytical=True)
            self.last_skeleton = skeleton
        elif (
            tool_name != "read_and_check"
            or skeleton.epistemic_level
            in (
                "L0_SOURCE",
                "L1_OBSERVATION",
                "L2_MEASUREMENT",
            )
        ) and skeleton.title != "Детерминированная проверка утверждения":
            # Bind immutable @D* for explicit inspection without clobbering the latest
            # analytical dossier (preserves observed_change_sign & Manski guards — R3-1!).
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

    def _messages_by_date(self, participant_ids: set[str]) -> list[tuple[str, str, datetime]]:
        """Message, its revision in this snapshot and its date, for everything these people sent."""
        rows = self.session.execute(
            select(Message.id, MessageRevision.id, Message.sent_at)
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
            .join(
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
                Message.sender_id.in_(participant_ids),
            )
            .order_by(Message.sent_at.asc(), Message.id.asc())
        ).all()
        dated = ((mid, rev_id, as_utc(sent_at)) for mid, rev_id, sent_at in rows)
        return [(mid, rev_id, sent) for mid, rev_id, sent in dated if sent is not None]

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
            structured_payload={"blocked_by_policy": gate.policy_code},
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
        # The other channels rank messages by similar meaning, so they always return something.
        words_found = any(name.startswith("archive_") for name in result.active_channels)
        safe_query = sanitize_inline_label(result.query, max_chars=60)
        summary = (
            f"По запросу «{safe_query}» найдено {result.total_candidates} кандидатов; "
            f"отобрано {len(result.hits)} реплик ({handle_id or 'без выборки'})."
            if words_found or not result.hits
            else f"Слова запроса «{safe_query}» в сообщениях не найдены; показаны близкие по "
            f"смыслу реплики: {len(result.hits)} ({handle_id or 'без выборки'})."
        )
        facts = [
            (
                f"{'Найдено' if words_found else 'Близких по смыслу'} кандидатов: "
                f"{result.total_candidates}, отобрано: {len(result.hits)} "
                f"(режим={result.effective_mode}, "
                f"каналы={','.join(result.active_channels) or 'none'})."
            ),
            f"Период: {tb.label} ({tb.anchor_note}){person_note}.",
            f"Временные деревья эпизодов: {forest_summary}.",
        ]
        numbers: dict[str, Any] = {
            "total_candidates": result.total_candidates,
            "returned": len(result.hits),
            "words_found": words_found,
            **period_numbers(tb.label, tb.date_from, tb.date_to_exclusive),
        }
        if handle_id:
            units = self.state.unit_counts(handle_id)
            numbers |= {
                name: count
                for name, count in sample(units).items()
                if name in {"episodes", "participants", "unresolved_sender_messages"}
            }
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
        if result.hits and not words_found:
            limitations.insert(
                0,
                "Ни одно слово запроса в сообщениях не найдено. Показаны сообщения, близкие по "
                "смыслу; они могут быть о другом.",
            )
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
            verified_summary_rail=summary,
            handle_id=handle_id,
            total_available_excerpts=result.total_candidates,
            next_steps=next_steps,
            structured_payload=numbers,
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
        period: str | None = None,
        person: str | None = None,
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
        if person and focus != "top_topics":
            return self._steering_error(
                "inspect_community",
                "person работает только с question_focus='top_topics'. "
                "Портрет одного участника даёт inspect_person.",
            )
        if period:
            if focus == "period_change" or split_period or exclude_top_speaker:
                return self._steering_error(
                    "inspect_community",
                    "period ограничивает обзор одним периодом. Для сравнения «до и после» "
                    "уберите period и укажите split_period.",
                )
            if focus == "culture_welcomes":
                return self._steering_error(
                    "inspect_community",
                    f"question_focus='{focus}' считается только по всему архиву: уберите period. "
                    "За период доступны overview, unanswered и top_topics.",
                )
        if focus == "top_topics":
            return self._topic_summary(person=person, period=period, causal_query=causal_query)
        if period:
            scope = self._period_scope(period)
            return self._pack_period_dossier(
                "inspect_community",
                f"Портрет сообщества ({focus}) за {scope.label}",
                community_in_period(
                    scope,
                    focus=focus,
                    person_label=partial(self._person_label, scope),
                    questions=self._questions(),
                ),
                causal_query=causal_query,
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

        numbers: dict[str, Any] = {
            "messages": ov["total_messages"],
            "participants": ov["resolved_participants_count"],
            "replies": ov["explicit_replies_in_snapshot"],
            "questions": ov["question_messages_count"],
            "unresolved_sender_messages": ov["unresolved_sender_messages"],
        }
        most_active: list[dict[str, Any]] = []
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
            most_active.append({**person_ref(pb.alias, pb.display_name), "messages": msg_cnt})
            top_part_aliases.append(
                f"{pb.alias} {safe_dn}: {msg_cnt} репл. "
                f"(ответов получено {_pct(prow.get('incoming_reply_rate_confirmed'))})"
            )

        facts: list[str] = [
            (
                f"Снимок: {ov['total_messages']} сообщений, "
                f"{ov['resolved_participants_count']} активных разрешённых участников, "
                f"{ov['explicit_replies_in_snapshot']} явных ответов, "
                f"{ov['question_messages_count']} вопросов и просьб о совете."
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
            shift: dict[str, Any] = {
                "split_at": pc["split_at"],
                **change(res),
                "direction_ambiguous": direction_ambiguous,
            }
            numbers["reply_rate_change"] = shift
            if kit.get("status") == "available":
                # Exact keys emitted by investigations.compute_comparison_result (F1 fix!)
                within_pp = kit.get("within_context_change_pp")
                comp_pp = kit.get("composition_change_pp")
                shift |= {"within_context_pp": points(within_pp), "composition_pp": points(comp_pp)}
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
                shift["continuing_participants"] = {
                    "participants": pc["continuing_participants_count"],
                    **change(cr),
                }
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
                numbers["reply_rate_change"]["without_most_active"] = {
                    "person": {key: most_active[0][key] for key in ("alias", "name")},
                    **change(loo_payload),
                }
                facts.append(
                    f"Проверка устойчивости без самого активного участника ({safe_top}): "
                    f"{_pct(loo_payload.get('pooled_before'))} -> "
                    f"{_pct(loo_payload.get('pooled_after'))} "
                    f"({_pp(loo_payload.get('total_change_pp'))}), границы Мански "
                    f"[{_pp(loo_bounds.get('diff_lower_pp'))}, "
                    f"{_pp(loo_bounds.get('diff_upper_pp'))}]."
                )

        if focus == "overview" and top_part_aliases:
            numbers["most_active"] = most_active[:4]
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
                f"Показано первых наблюдаемых приветствий: {len(welcomes)}, совместных "
                f"многосторонних обменов: {len(joint)} (не больше 5 каждого вида)."
            )
            for idx, w in enumerate(welcomes[:4]):
                card = self._bind_turn_dict(
                    w.get("opening_turn") or w,
                    role_tag="first_observed_welcome",
                    priority=9.0 - idx,
                )
                if card:
                    excerpts.append(card)
            newcomers_total = cult.get("newcomers_total", 0)
            newcomers_answered = cult.get("newcomers_answered_within_24h", 0)
            newcomers_unknown = cult.get("newcomers_outcome_unknown", 0)
            facts.append(
                f"Новички (первое сообщение позже 90 дней от начала архива): {newcomers_total}; "
                f"ответ за 24 ч получили {newcomers_answered}; исход неизвестен у "
                f"{newcomers_unknown}."
            )
            silent: list[dict[str, Any]] = []
            for idx, row in enumerate(cult.get("newcomers_without_reply", [])):
                pb = self.state.bind_participant(
                    corpus_id=self.corpus.id,
                    participant_id=row["participant_id"],
                    display_name=row["participant_name"],
                )
                silent.append(
                    {
                        **person_ref(pb.alias, pb.display_name),
                        "first_date": row["first_message_at"][:10],
                        "messages_in_first_7_days": row["messages_in_first_7_days"],
                    }
                )
                if idx < 3:
                    card = self._bind_turn_dict(
                        row["opening_turn"],
                        role_tag="newcomer_without_reply",
                        is_counterexample=True,
                        priority=5.5 - idx * 0.1,
                    )
                    if card:
                        excerpts.append(card)
            if silent:
                facts.append(
                    "Новички без ответа за 24 ч: "
                    + "; ".join(
                        f"{p['alias']} {p['name']} (с {p['first_date']}, "
                        f"{p['messages_in_first_7_days']} сообщ. за первые 7 дней)"
                        for p in silent
                    )
                    + "."
                )
            facts.append(
                "Считаются только ответы кнопкой «Ответить». "
                "Дата вступления неизвестна: взято первое сообщение."
            )
            numbers |= {
                "newcomers_total": newcomers_total,
                "newcomers_answered_within_24h": newcomers_answered,
                "newcomers_outcome_unknown": newcomers_unknown,
                "newcomers_without_reply": silent,
            }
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
            scope = self._period_scope(None)
            ids, counted, question_numbers = unanswered_questions(scope, self._questions())
            facts.append(counted)
            numbers |= question_numbers
            for idx, mid in enumerate(ids[:4]):
                card = self._bind_turn_dict(
                    {
                        "message_id": mid,
                        "revision_id": scope.messages[mid][1].id,
                    },
                    role_tag="unanswered_question",
                    priority=9.0 - idx,
                )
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

        limitations = [
            f"Неразрешённые отправители ({ov['unresolved_sender_messages']} сообщений) "
            "исключены из персональных и парных агрегатов.",
            "Все наблюдения ограничены этим снимком архива.",
        ]
        if focus == "unanswered":
            limitations.append(QUESTION_RULE_NOTE)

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
            structured_payload=numbers,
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

    def _period_scope(self, period: str | None) -> PeriodScope:
        bounds = parse_russian_time_expr(
            period, archive_min=self.window.archive_min, archive_max=self.window.archive_max
        )
        ctx = self.portraits._load_snapshot_context(
            self.corpus.id, self.snapshot, censor_window_hours=24.0, include_discourse=False
        )
        return PeriodScope(ctx, bounds)

    def _questions(self) -> QuestionIndex:
        if self._question_index is None:
            self._question_index = load_question_index(
                self.session, self.corpus.id, self.snapshot.id
            )
        return self._question_index

    def _topic_summary(
        self, *, person: str | None, period: str | None, causal_query: str | None
    ) -> ToolExecutionResult:
        scope = self._period_scope(period)
        person_id = label = None
        if person:
            found = resolve_participant_fuzzy(
                self.session, self.corpus.id, person, session_state=self.state
            )
            if found.status != "resolved" or not found.participant_id:
                return self._steering_error(
                    "inspect_community", found.steering_message or "Участник не найден."
                )
            person_id = found.participant_id
            label = self._person_label(scope, person_id)
        if self._topic_index is None:
            self._topic_index = load_topic_index(
                self.session,
                self.corpus.id,
                self.snapshot.id,
                names=[p.display_name or "" for p in scope.ctx["participants"]],
            )
        dossier = topics_in_period(
            scope, self._topic_index, person_id=person_id, subject=label
        )
        if not person and not period:
            dossier.facts.extend(self._saved_threads(scope))
        for word in dossier.data["topics"][:1]:
            slots = "".join(
                f", {name}='{value}'"
                for name, value in (
                    ("person", label.split(" ", 1)[0] if label else None),
                    ("period", scope.label if period else None),
                )
                if value
            )
            dossier.next_steps.append(
                (f"find_evidence(query='{word}'{slots})", "Показать сообщения по теме")
            )
        about = f" ({label})" if label else ""
        return self._pack_period_dossier(
            "inspect_community",
            f"Темы разговоров{about}: {scope.label}",
            dossier,
            causal_query=causal_query,
        )

    def _saved_threads(self, scope: PeriodScope) -> list[str]:
        """Threads that the user saved in the app, as one fact."""
        labels: list[str] = []
        for key, thread in list(scope.ctx["latest_threads_by_key"].items())[:5]:
            bound = self.state.bind_thread(
                corpus_id=self.corpus.id,
                snapshot_id=self.snapshot.id,
                thread_id=thread.id,
                thread_key=key,
                title=thread.title,
            )
            members = len(scope.ctx["thread_members_by_key"].get(key, ()))
            title = sanitize_inline_label(bound.title, max_chars=50)
            labels.append(f"{bound.alias} «{title}» ({members} репл.)")
        return [f"Темы, сохранённые в приложении: {'; '.join(labels)}."] if labels else []

    def _person_label(self, scope: PeriodScope, participant_id: str) -> str:
        bound = self.state.bind_participant(
            corpus_id=self.corpus.id,
            participant_id=participant_id,
            display_name=scope.name(participant_id),
        )
        return f"{bound.alias} {sanitize_inline_label(bound.display_name, max_chars=40)}"

    def _pack_period_dossier(
        self,
        tool_name: str,
        title: str,
        dossier: PeriodDossier,
        *,
        causal_query: str | None = None,
    ) -> ToolExecutionResult:
        excerpts = [
            card
            for idx, turn in enumerate(dossier.turns)
            if (
                card := self._bind_turn_dict(
                    {"message_id": turn.message_id, "revision_id": turn.revision_id},
                    role_tag=turn.role_tag,
                    is_counterexample=turn.is_counterexample,
                    priority=9.0 - idx,
                )
            )
        ]
        next_steps = [NextStepOption(call, reason) for call, reason in dossier.next_steps]
        if excerpts:
            next_steps.append(
                NextStepOption(
                    f"read_and_check(action='read_context', target='{excerpts[0].alias}')",
                    "Открыть исходный контекст ±3 реплики",
                )
            )
        skeleton = FactSkeleton(
            title=title,
            corpus_id=self.corpus.id,
            snapshot_id=self.snapshot.id,
            epistemic_level="L2_MEASUREMENT",
            causal_status="descriptive",
            facts=dossier.facts,
            limitations=dossier.limitations,
            untrusted_strings=dossier.untrusted,
            excerpts=excerpts,
            verified_summary_rail=dossier.facts[0],
            total_available_excerpts=len(excerpts),
            next_steps=next_steps,
            structured_payload=dossier.numbers,
        )
        if causal_query:
            self._apply_causal_caution(skeleton, causal_query)
        return self._pack_and_record(tool_name, skeleton, data=dossier.data)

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
        period: str | None = None,
        edge_messages: int = 0,
    ) -> ToolExecutionResult:
        """Portrait of one person.

        ``edge_messages`` is set by the harness and is not a tool argument: 1 shows only the
        person's first message, -1 only the last one.
        """
        res = resolve_participant_fuzzy(
            self.session, self.corpus.id, person, session_state=self.state
        )
        if res.status != "resolved" or res.participant_id is None:
            return self._steering_error(
                "inspect_person", res.steering_message or f"Участник '{person}' не найден."
            )

        accounts = {res.participant_id}
        if include_linked_accounts:
            accounts |= active_linked_clusters(
                self.session, self.corpus.id, kinds=CONFIRMED_LINKS
            ).get(res.participant_id, set())
        if period:
            if (compare_by or "none").strip().lower() != "none":
                return self._steering_error(
                    "inspect_person",
                    "period ограничивает портрет одним периодом и не сочетается с compare_by. "
                    "Для сравнения периодов укажите compare_by='period' и дату в slice_target.",
                )
            scope = self._period_scope(period)
            subject = self._person_label(scope, res.participant_id)
            return self._pack_period_dossier(
                "inspect_person",
                f"Портрет за {scope.label}: {subject}",
                person_in_period(
                    scope,
                    accounts,
                    participant_id=res.participant_id,
                    person_label=partial(self._person_label, scope),
                    edge_messages=edge_messages,
                ),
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
        numbers: dict[str, Any] = {
            "person": person_ref(res.alias or "", res.display_name or ""),
            "messages": out["messages_sent"],
            "question_share": share(out.get("question_rate")),
            "substantive_share": share(out.get("substantive_rate")),
            "median_length": out.get("median_message_chars"),
            "reply_rate": reply_rate(
                inc.get("incoming_reply_rate_confirmed"), inc.get("incoming_reply_rate_upper_bound")
            ),
            "messages_with_unknown_outcome": inc["unresolved_outcome_messages"],
            "replies_received": inc["explicit_replies_received"],
            "people_replying": inc["distinct_partners_replying"],
            "others": {
                "question_share": share(base.get("question_rate")),
                "substantive_share": share(base.get("substantive_rate")),
                "median_of_people": base["people"],
            },
            "partners": [],
        }

        facts: list[str] = [
            (
                f"Участник {res.alias} ({safe_dn}): {out['messages_sent']} сообщений "
                f"(из них пересланных {out['forwarded_messages']}, в доли не входят; "
                f"вопросов {_pct(out.get('question_rate'))}, содержательных "
                f"{_pct(out.get('substantive_rate'))}, "
                f"медиана длины {out.get('median_message_chars')} симв.). "
                + (
                    f"Медиана {base['people']} других участников: вопросов "
                    f"{_pct(base['question_rate'])}, содержательных "
                    f"{_pct(base['substantive_rate'])}."
                    if base["available"]
                    else "Сравнить с медианой нельзя: мало участников с достаточным числом реплик."
                )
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
                numbers["partners"].append(
                    {
                        **person_ref(pb.alias, pb.display_name),
                        "sent": tp.get("sent_to_partner", 0),
                        "received": tp.get("received_from_partner", 0),
                    }
                )
            facts.append("Основные собеседники: " + "; ".join(partner_parts) + ".")

        timeline = self._messages_by_date(accounts)
        if timeline:
            first, last = timeline[0][2].date().isoformat(), timeline[-1][2].date().isoformat()
            numbers |= {"first_date": first, "last_date": last}
            facts.append(first_and_last_fact(first, last))

        excerpts: list[ExcerptCard] = []
        if edge_messages:
            shown = timeline[:edge_messages] if edge_messages > 0 else timeline[edge_messages:]
            role = "first_message" if edge_messages > 0 else "last_message"
            for idx, (mid, rev_id, _sent_at) in enumerate(shown):
                card = self._bind_turn_dict(
                    {"message_id": mid, "revision_id": rev_id}, role_tag=role, priority=9.0 - idx
                )
                if card:
                    excerpts.append(card)
            out = {**out, "representative_turns": [], "atypical_or_exception_turns": []}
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
            comparison: dict[str, Any] = {
                "by": dim,
                **{
                    name: {
                        "label": sanitize_inline_label(part["label"], max_chars=80),
                        "messages": part["eligible_messages"],
                        "reply_rate": share(part.get("reply_rate_confirmed")),
                    }
                    for name, part in (("a", sa), ("b", sb))
                },
            }
            numbers["comparison"] = comparison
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
                comparison |= {
                    "change_pp": points(tot_pp),
                    "lower_pp": points(bounds.get("diff_lower_pp")),
                    "upper_pp": points(bounds.get("diff_upper_pp")),
                    "direction_ambiguous": direction_ambiguous,
                }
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
            structured_payload=numbers,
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
        period: str | None = None,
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

        if period:
            scope = self._period_scope(period)
            topic_members: set[str] | None = None
            if topic_key:
                if topic_key not in scope.ctx["latest_threads_by_key"]:
                    return self._steering_error(
                        "inspect_pair", f"Тема '{topic_key}' не найдена в этом снимке."
                    )
                topic_members = scope.ctx["thread_members_by_key"].get(topic_key, set())
            label_a = self._person_label(scope, ra.participant_id)
            label_b = self._person_label(scope, rb.participant_id)
            return self._pack_period_dossier(
                "inspect_pair",
                f"Пара за {scope.label}: {label_a} <-> {label_b}",
                pair_in_period(
                    scope,
                    ra.participant_id,
                    rb.participant_id,
                    person_label=partial(self._person_label, scope),
                    topic_members=topic_members,
                ),
            )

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
        # The atlas keeps a pair in one fixed order; the data follows the order of the question.
        sides = [
            (
                person_ref(pa_bind.alias, pa_bind.display_name),
                de["a_to_b_replies"],
                share(bl.get("a_share_directed_to_b")),
            ),
            (
                person_ref(pb_bind.alias, pb_bind.display_name),
                de["b_to_a_replies"],
                share(bl.get("b_share_directed_to_a")),
            ),
        ]
        if pa["participant_a"]["id"] != ra.participant_id:
            sides.reverse()
        (side_a, a_to_b, a_share), (side_b, b_to_a, b_share) = sides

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
            structured_payload={
                "person_a": side_a,
                "person_b": side_b,
                "a_to_b": a_to_b,
                "b_to_a": b_to_a,
                "a_share_to_b": a_share,
                "b_share_to_a": b_share,
                "sustained_exchanges": de["sustained_exchange_count"],
                "agreement_status": al["status"],
                "agreeing": al["agreeing_count"],
                "disagreeing": al["disagreeing_count"],
                "uncertain": al["uncertain_or_repair_count"],
                "three_way_episodes": len(triads),
            },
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
        numbers: dict[str, Any] = {}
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
            numbers["thread"] = {
                "alias": tb.alias,
                "title": sanitize_inline_label(tb.title, max_chars=50),
                "messages": len(turns),
                "branches": len(branches),
            }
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
        numbers |= {
            "matches": total_direct,
            "episodes": evo["distinct_episodes"],
            "participants": evo["distinct_resolved_speakers"],
            "qualifications": len(quals),
        }
        for end, hit in (("first", earliest), ("last", latest)):
            if hit is not None:
                numbers[f"{end}_date"] = hit.sent_at.date().isoformat()
                numbers[f"{end}_author"] = sanitize_inline_label(hit.sender_name, max_chars=48)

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
            structured_payload=numbers,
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
                structured_payload={
                    "message": {
                        "alias": binding.alias,
                        "sent_at": anchor_iso,
                        "author": safe_sender,
                        "author_status": anchor.sender_identity_status,
                        "revision": anchor.revision_number,
                        "newer_revision_exists": bool(scoped.newer_revision_exists),
                        "reply_target_status": scoped.reply_target_status,
                    }
                },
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
                structured_payload=sample(units),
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
                structured_payload={
                    "messages": len(handle.message_aliases),
                    "unresolved": len(unresolved_aliases),
                },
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
            elif not self.session_memory:
                return self._steering_error(
                    "read_and_check",
                    "Укажите в extra номер досье (@D*), по которому проверить утверждение.",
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
                structured_payload={
                    "passed": report.passed,
                    "issues": sorted({issue.code for issue in report.issues}),
                },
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
                structured_payload={
                    "samples": [
                        {
                            "handle_id": h.handle_id,
                            "messages": len(h.message_aliases),
                            "summary": sanitize_inline_label(h.summary, max_chars=50),
                        }
                        for h in handles
                    ]
                },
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
            structured_payload={
                "messages": units["message_count"],
                "episodes": units["distinct_episodes"],
                "participants": units["distinct_resolved_contributors"],
            },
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
        least_active_first: bool = False,
    ) -> ToolExecutionResult:
        """One table. ``least_active_first`` is set by the harness and is not a tool argument."""
        out = execute_observatory_view(
            session=self.session,
            atlas=self.atlas,
            corpus_id=self.corpus.id,
            snapshot_id=self.snapshot.id,
            window=self.window,
            state=self.state,
            bind_message_ids=self._bind_message_ids,
            view=view,
            period=period,
            person=person,
            limit=limit,
            least_active_first=least_active_first,
        )
        if not out.ok or out.skeleton is None:
            return self._steering_error(
                "query_observatory_views",
                out.error_message or "Ошибка построения аналитического представления.",
            )
        return self._pack_and_record(
            "query_observatory_views",
            out.skeleton,
            handle_id=out.handle_id,
            data=out.data,
        )

    def review_owner_plan(self) -> ToolExecutionResult:
        skeleton = owner_plan_skeleton(self.session, self.state, self.corpus.id, self.snapshot.id)
        if isinstance(skeleton, str):
            return self._steering_error("review_owner_plan", skeleton)
        return self._pack_and_record("review_owner_plan", skeleton)

    def inspect_community_tone(
        self,
        *,
        snapshot_id: str,
        period: str | None = None,
        topic: str | None = None,
    ) -> ToolExecutionResult:
        """Community/period/topic tone shares. Never person rows or message badges."""
        if snapshot_id != self.snapshot.id:
            return self._steering_error(
                "inspect_community_tone",
                "snapshot_id должен совпадать с закреплённым снимком этой сессии.",
            )
        stmt = (
            select(
                SnapshotToneFact.message_id,
                SnapshotToneFact.cues,
                SnapshotToneFact.cue_class,
                SnapshotToneFact.activity_day,
                SnapshotToneFact.talk_id,
                SnapshotToneFact.feeling,
                Message.sent_at,
                Message.sender_id,
            )
            .join(Message, Message.id == SnapshotToneFact.message_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(
                SnapshotMessageRevision,
                (SnapshotMessageRevision.message_id == Message.id)
                & (SnapshotMessageRevision.revision_id == SnapshotToneFact.revision_id),
            )
            .join(
                MessageRevision,
                (MessageRevision.id == SnapshotToneFact.revision_id)
                & (MessageRevision.message_id == Message.id),
            )
            .where(
                SnapshotToneFact.corpus_id == self.corpus.id,
                SnapshotToneFact.snapshot_id == self.snapshot.id,
                SnapshotMessageRevision.snapshot_id == self.snapshot.id,
                Conversation.corpus_id == self.corpus.id,
            )
            .order_by(Message.sent_at.asc(), Message.id.asc())
        )
        rows = list(self.session.execute(stmt).all())
        period_key = (period or "").strip()
        topic_key = (topic or "").strip()
        topic_ids: set[str] | None = None
        topic_filter = "none"
        if topic_key:
            try:
                if self._topic_index is None:
                    names = [
                        row[0]
                        for row in self.session.execute(
                            select(Participant.display_name).where(
                                Participant.corpus_id == self.corpus.id
                            )
                        ).all()
                    ]
                    self._topic_index = load_topic_index(
                        self.session,
                        self.corpus.id,
                        self.snapshot.id,
                        names=names,
                    )
                needle = topic_key.casefold()
                lemmas = topic_words(topic_key) or {needle}
                topic_ids = {
                    message_id
                    for message_id, message in self._topic_index.messages.items()
                    if lemmas & message.words or needle in message.words
                }
                topic_filter = "topic_index"
            except Exception:
                topic_ids = None
                topic_filter = "topic_index_unavailable"
        filtered: list[Any] = []
        for row in rows:
            sent_at = as_utc(row.sent_at)
            if period_key:
                stamp = sent_at.strftime("%Y-%m") if sent_at is not None else ""
                year = sent_at.strftime("%Y") if sent_at is not None else ""
                if period_key not in {stamp, year} and not stamp.startswith(period_key):
                    continue
            if topic_ids is not None and row.message_id not in topic_ids:
                continue
            filtered.append(row)

        total = len(filtered)
        class_counts: dict[str, int] = {}
        cue_counts: dict[str, int] = {name: 0 for name in CUE_BITS}
        feeling_named = 0
        unresolved = 0
        for row in filtered:
            class_counts[row.cue_class] = class_counts.get(row.cue_class, 0) + 1
            bits = int(row.cues or 0)
            for cue_name, bit in CUE_BITS.items():
                if bits & (1 << bit):
                    cue_counts[cue_name] += 1
            if row.feeling:
                feeling_named += 1
            if row.sender_id is None:
                unresolved += 1

        shares = {
            key: (count / total if total else None) for key, count in sorted(class_counts.items())
        }
        cue_shares = {
            key: (count / total if total else None)
            for key, count in sorted(cue_counts.items())
            if count
        }
        facts = [
            f"Сообщений с тоновыми фактами: {total}.",
            "Доли считаются по сообществу, периоду или теме, без колонок участников.",
            "Ярлык тона к одному сообщению не ставится.",
        ]
        if total == 0:
            facts.append("Тоновых фактов в этом срезе нет: доли не подставляются нулём.")
        if topic_filter == "topic_index_unavailable":
            facts.append("Индекс тем недоступен: фильтр topic не применялся к talk_id.")
        elif topic_filter == "topic_index":
            facts.append("Срез ограничен сообщениями темы из TopicIndex.")
        skeleton = FactSkeleton(
            title="Тон сообщества",
            corpus_id=self.corpus.id,
            snapshot_id=self.snapshot.id,
            epistemic_level="L2_MEASUREMENT",
            causal_status="descriptive",
            facts=facts,
            limitations=[
                "PROF-05: доли тона, названные чувства и чтения владельца об одном человеке "
                "через MCP не выдаются.",
                MCP_IN_APP_ONLY,
            ],
            structured_payload={
                "messages": total,
                "class_shares": shares,
                "cue_shares": cue_shares,
                "named_feeling_messages": feeling_named,
                "unresolved_sender_messages": unresolved,
                "single_message_badges": False,
                "person_columns": False,
                "period": period_key or None,
                "topic": topic_key or None,
                "topic_filter": topic_filter,
            },
        )
        return self._pack_and_record(
            "inspect_community_tone",
            skeleton,
            data={
                "messages": total,
                "class_shares": shares,
                "cue_shares": cue_shares,
                "named_feeling_messages": feeling_named,
                "unresolved_sender_messages": unresolved,
                "single_message_badges": False,
                "person_columns": False,
                "period": period_key or None,
                "topic": topic_key or None,
                "topic_filter": topic_filter,
            },
        )
