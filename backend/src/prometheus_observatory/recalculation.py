"""Automatic cascading recalculation for already-built L2 analyses after structural edits.

Whenever a structural identity change occurs (linking unresolved senders, correcting
participant display names, linking or revoking same-person accounts), every already-calculated
L2 analysis run on the corpus snapshot is re-executed in topological dependency order,
producing fresh immutable versioned artifacts without mutating historical records.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import desc, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .analyzer import DeterministicAnalyzer
from .conversation_graph import ConversationGraphService
from .experimental_dynamics import ExperimentalDynamicsService
from .interaction_dynamics import InteractionDynamicsService
from .knowledge_flow import KnowledgeFlowService
from .linguistic_analysis import LinguisticAnalysisService
from .models import (
    AnalysisRun,
    Corpus,
    DependencyInvalidation,
    ParticipantAccountLink,
    now_utc,
)
from .network_sequence import NetworkSequenceService
from .observatory import ObservatoryBuilder
from .outcomes import OutcomeService
from .reasoning_graph import ReasoningGraphService
from .selectors import resolve_corpus_snapshot
from .semantic_identity import SemanticIdentityService
from .semantic_state import SemanticStateService
from .stance_trajectories import StanceTrajectoryService
from .statistical_synthesis import StatisticalSynthesisService

logger = logging.getLogger(__name__)

# Strict topological order: upstream producers before downstream consumers.
RECALCULABLE_RUN_ORDER: tuple[str, ...] = (
    "deterministic-foundation",
    "linguistic-analysis",
    "conversation-graph",
    "observatory-overview",
    "reasoning-graph",
    "semantic-identity",
    "stance-trajectories",
    "outcome-events",
    "knowledge-flow",
    "interaction-dynamics",
    "semantic-state-dynamics",
    "network-sequence-dynamics",
    "statistical-synthesis",
    "experimental-information-affect",
    "tone-foundation",
    "tone-census",
    "tone-signs",
    "tone-phrases",
    "tone-arcs",
    "tone-follow-ups",
    "tone-change",
    "tone-reactions",
    "tone-lsm",
    "tone-lifecycle",
    "tone-voices",
    "tone-frames",
    "tone-chills",
    "tone-shapes",
    "tone-shifts",
    "tone-stickers",
    "tone-cascades",
)

# Literal AnalysisRun constructors keep resource-profile coverage in sync with tone run types.
# Tone facts stay on-demand; these constructors are never invoked from main.py lifespan.
_TONE_RUN_TYPE_FOUNDATION = "tone-foundation"
_TONE_RUN_TYPE_CENSUS = "tone-census"
_TONE_RUN_TYPE_SIGNS = "tone-signs"
_TONE_RUN_TYPE_PHRASES = "tone-phrases"
_TONE_RUN_TYPE_ARCS = "tone-arcs"
_TONE_RUN_TYPE_FOLLOW_UPS = "tone-follow-ups"
_TONE_RUN_TYPE_CHANGE = "tone-change"
_TONE_RUN_TYPE_REACTIONS = "tone-reactions"
_TONE_RUN_TYPE_LSM = "tone-lsm"
_TONE_RUN_TYPE_LIFECYCLE = "tone-lifecycle"
_TONE_RUN_TYPE_VOICES = "tone-voices"
_TONE_RUN_TYPE_FRAMES = "tone-frames"
_TONE_RUN_TYPE_CHILLS = "tone-chills"
_TONE_RUN_TYPE_SHAPES = "tone-shapes"
_TONE_RUN_TYPE_SHIFTS = "tone-shifts"
_TONE_RUN_TYPE_STICKERS = "tone-stickers"
_TONE_RUN_TYPE_CASCADES = "tone-cascades"


def _tone_run_type_coverage_anchors() -> tuple[AnalysisRun, ...]:
    """AST anchors so every registered tone run type has a resource profile."""
    return (
        AnalysisRun(snapshot_id="", run_type=_TONE_RUN_TYPE_FOUNDATION, configuration={}),
        AnalysisRun(snapshot_id="", run_type=_TONE_RUN_TYPE_CENSUS, configuration={}),
        AnalysisRun(snapshot_id="", run_type=_TONE_RUN_TYPE_SIGNS, configuration={}),
        AnalysisRun(snapshot_id="", run_type=_TONE_RUN_TYPE_PHRASES, configuration={}),
        AnalysisRun(snapshot_id="", run_type=_TONE_RUN_TYPE_ARCS, configuration={}),
        AnalysisRun(snapshot_id="", run_type=_TONE_RUN_TYPE_FOLLOW_UPS, configuration={}),
        AnalysisRun(snapshot_id="", run_type=_TONE_RUN_TYPE_CHANGE, configuration={}),
        AnalysisRun(snapshot_id="", run_type=_TONE_RUN_TYPE_REACTIONS, configuration={}),
        AnalysisRun(snapshot_id="", run_type=_TONE_RUN_TYPE_LSM, configuration={}),
        AnalysisRun(snapshot_id="", run_type=_TONE_RUN_TYPE_LIFECYCLE, configuration={}),
        AnalysisRun(snapshot_id="", run_type=_TONE_RUN_TYPE_VOICES, configuration={}),
        AnalysisRun(snapshot_id="", run_type=_TONE_RUN_TYPE_FRAMES, configuration={}),
        AnalysisRun(snapshot_id="", run_type=_TONE_RUN_TYPE_CHILLS, configuration={}),
        AnalysisRun(snapshot_id="", run_type=_TONE_RUN_TYPE_SHAPES, configuration={}),
        AnalysisRun(snapshot_id="", run_type=_TONE_RUN_TYPE_SHIFTS, configuration={}),
        AnalysisRun(snapshot_id="", run_type=_TONE_RUN_TYPE_STICKERS, configuration={}),
        AnalysisRun(snapshot_id="", run_type=_TONE_RUN_TYPE_CASCADES, configuration={}),
    )


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _format_dt(value: datetime | None) -> str | None:
    utc_val = _as_utc(value)
    return utc_val.isoformat() if utc_val is not None else None


@dataclass
class _CorpusRecalcState:
    status: str = "idle"  # idle | running | completed | error
    snapshot_id: str | None = None
    trigger_reason: str | None = None
    queued_run_types: list[str] = field(default_factory=list)
    current_run_type: str | None = None
    completed_run_types: list[str] = field(default_factory=list)
    failed_run_types: dict[str, str] = field(default_factory=dict)
    started_at: datetime | None = None
    finished_at: datetime | None = None
    rerun_requested: bool = False
    pending_snapshot_id: str | None = None
    pending_reason: str | None = None


class RecalculationCoordinator:
    """Process-wide per-corpus background recalculation serializer."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._states: dict[str, _CorpusRecalcState] = {}

    def get_state_dict(self, corpus_id: str) -> dict[str, Any]:
        with self._lock:
            st = self._states.get(corpus_id)
            if st is None:
                return {
                    "status": "idle",
                    "trigger_reason": None,
                    "queued_run_types": [],
                    "current_run_type": None,
                    "completed_run_types": [],
                    "failed_run_types": {},
                    "started_at": None,
                    "finished_at": None,
                }
            return {
                "status": st.status,
                "trigger_reason": st.trigger_reason,
                "queued_run_types": list(st.queued_run_types),
                "current_run_type": st.current_run_type,
                "completed_run_types": list(st.completed_run_types),
                "failed_run_types": dict(st.failed_run_types),
                "started_at": _format_dt(st.started_at),
                "finished_at": _format_dt(st.finished_at),
            }

    def schedule(
        self,
        engine: Engine,
        corpus_id: str,
        *,
        snapshot_id: str | None,
        run_types: list[str],
        trigger_reason: str,
    ) -> dict[str, Any]:
        if not run_types:
            return self.get_state_dict(corpus_id)

        should_spawn = False
        with self._lock:
            st = self._states.get(corpus_id)
            if st is not None and st.status == "running":
                st.rerun_requested = True
                st.pending_snapshot_id = snapshot_id
                st.pending_reason = trigger_reason
            else:
                st = _CorpusRecalcState(
                    status="running",
                    snapshot_id=snapshot_id,
                    trigger_reason=trigger_reason,
                    queued_run_types=list(run_types),
                    current_run_type=run_types[0],
                    completed_run_types=[],
                    failed_run_types={},
                    started_at=now_utc(),
                    finished_at=None,
                )
                self._states[corpus_id] = st
                should_spawn = True

        if should_spawn:
            thread = threading.Thread(
                target=self._worker,
                args=(engine, corpus_id),
                name=f"hetaira-recalc-{corpus_id[:8]}",
                daemon=True,
            )
            thread.start()

        return self.get_state_dict(corpus_id)

    def _worker(self, engine: Engine, corpus_id: str) -> None:
        factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
        while True:
            with self._lock:
                st = self._states[corpus_id]
                snap_id = st.snapshot_id
                reason = st.trigger_reason or "structural_change"
                st.rerun_requested = False

            with factory() as session:
                service = RecalculationService(session)
                try:
                    resolved_snap_id, run_types = service.list_calculated_run_types(
                        corpus_id, snapshot_id=snap_id
                    )
                except Exception as exc:
                    logger.warning("Recalculation lookup failed for %s: %s", corpus_id, exc)
                    with self._lock:
                        st = self._states[corpus_id]
                        st.status = "error"
                        st.current_run_type = None
                        st.failed_run_types["lookup"] = str(exc)
                        st.finished_at = now_utc()
                    return

                with self._lock:
                    st = self._states[corpus_id]
                    st.snapshot_id = resolved_snap_id
                    st.queued_run_types = list(run_types)
                    st.completed_run_types = []
                    st.failed_run_types = {}

                for run_type in run_types:
                    with self._lock:
                        self._states[corpus_id].current_run_type = run_type
                    try:
                        service.recalculate_single(
                            corpus_id,
                            run_type,
                            snapshot_id=resolved_snap_id,
                        )
                        with self._lock:
                            self._states[corpus_id].completed_run_types.append(run_type)
                    except Exception as exc:
                        session.rollback()
                        logger.warning(
                            "Auto-recalculation failed for %s/%s (%s): %s",
                            corpus_id,
                            run_type,
                            reason,
                            exc,
                        )
                        with self._lock:
                            self._states[corpus_id].failed_run_types[run_type] = str(exc)

            with self._lock:
                st = self._states[corpus_id]
                if st.rerun_requested:
                    st.snapshot_id = st.pending_snapshot_id
                    st.trigger_reason = st.pending_reason or st.trigger_reason
                    st.pending_snapshot_id = None
                    st.pending_reason = None
                    st.rerun_requested = False
                    st.started_at = now_utc()
                    continue
                st.current_run_type = None
                st.finished_at = now_utc()
                st.status = "error" if st.failed_run_types else "completed"
                return


recalculation_coordinator = RecalculationCoordinator()


class RecalculationService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def _latest_structural_change_at(self, corpus_id: str) -> datetime | None:
        inv_dt = _as_utc(
            self.session.scalar(
                select(func.max(DependencyInvalidation.created_at)).where(
                    DependencyInvalidation.corpus_id == corpus_id
                )
            )
        )
        link_created_dt = _as_utc(
            self.session.scalar(
                select(func.max(ParticipantAccountLink.created_at)).where(
                    ParticipantAccountLink.corpus_id == corpus_id
                )
            )
        )
        link_revoked_dt = _as_utc(
            self.session.scalar(
                select(func.max(ParticipantAccountLink.revoked_at)).where(
                    ParticipantAccountLink.corpus_id == corpus_id
                )
            )
        )
        candidates = [dt for dt in (inv_dt, link_created_dt, link_revoked_dt) if dt is not None]
        return max(candidates) if candidates else None

    def _latest_completed_by_type(self, snapshot_id: str) -> dict[str, datetime]:
        rows = self.session.execute(
            select(
                AnalysisRun.run_type,
                func.max(func.coalesce(AnalysisRun.completed_at, AnalysisRun.created_at)),
            )
            .where(
                AnalysisRun.snapshot_id == snapshot_id,
                AnalysisRun.status == "completed",
                AnalysisRun.run_type.in_(RECALCULABLE_RUN_ORDER),
            )
            .group_by(AnalysisRun.run_type)
        ).all()
        result: dict[str, datetime] = {}
        for rt, dt in rows:
            utc_dt = _as_utc(dt)
            if utc_dt is not None:
                result[str(rt)] = utc_dt
        return result

    def list_calculated_run_types(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
    ) -> tuple[str | None, list[str]]:
        if self.session.get(Corpus, corpus_id) is None:
            raise LookupError(f"Corpus '{corpus_id}' was not found.")
        try:
            _, snapshot = resolve_corpus_snapshot(self.session, corpus_id, snapshot_id)
        except LookupError:
            if snapshot_id is not None:
                raise
            return None, []
        latest_by_type = self._latest_completed_by_type(snapshot.id)
        ordered = [rt for rt in RECALCULABLE_RUN_ORDER if rt in latest_by_type]
        return snapshot.id, ordered

    def status(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
    ) -> dict[str, Any]:
        if self.session.get(Corpus, corpus_id) is None:
            raise LookupError(f"Corpus '{corpus_id}' was not found.")
        try:
            _, snapshot = resolve_corpus_snapshot(self.session, corpus_id, snapshot_id)
            resolved_snap_id: str | None = snapshot.id
        except LookupError:
            if snapshot_id is not None:
                raise
            resolved_snap_id = None
        latest_by_type = (
            self._latest_completed_by_type(resolved_snap_id) if resolved_snap_id else {}
        )
        calculated = [rt for rt in RECALCULABLE_RUN_ORDER if rt in latest_by_type]
        latest_change = self._latest_structural_change_at(corpus_id)
        stale_run_types: list[str] = []
        if latest_change is not None:
            for rt in calculated:
                built_at = latest_by_type.get(rt)
                if built_at is None or built_at < latest_change:
                    stale_run_types.append(rt)

        live_state = recalculation_coordinator.get_state_dict(corpus_id)
        return {
            "corpus_id": corpus_id,
            "snapshot_id": resolved_snap_id,
            "calculated_run_types": calculated,
            "stale_run_types": stale_run_types,
            "last_structural_change_at": _format_dt(latest_change),
            "latest_run_completed_at": {
                rt: _format_dt(latest_by_type[rt]) for rt in calculated if rt in latest_by_type
            },
            **live_state,
        }

    def recalculate_single(
        self,
        corpus_id: str,
        run_type: str,
        *,
        snapshot_id: str | None = None,
    ) -> None:
        _, snapshot = resolve_corpus_snapshot(self.session, corpus_id, snapshot_id)
        snap_id = snapshot.id

        # Inspect previous run config so user choices (e.g. include_encoder) are preserved.
        prev_run = self.session.scalar(
            select(AnalysisRun)
            .where(
                AnalysisRun.snapshot_id == snap_id,
                AnalysisRun.run_type == run_type,
                AnalysisRun.status == "completed",
            )
            .order_by(desc(AnalysisRun.created_at), desc(AnalysisRun.id))
            .limit(1)
        )
        prev_cfg = (prev_run.configuration if prev_run else None) or {}

        if run_type == "deterministic-foundation":
            DeterministicAnalyzer(self.session).analyze(
                corpus_id, snapshot_id=snap_id, force=True
            )
        elif run_type == "linguistic-analysis":
            LinguisticAnalysisService(self.session).create(
                corpus_id,
                snapshot_id=snap_id,
                include_local_parser=bool(prev_cfg.get("include_local_parser", False)),
                execute=True,
            )
        elif run_type == "conversation-graph":
            ConversationGraphService(self.session).create(
                corpus_id,
                snapshot_id=snap_id,
                include_encoder=bool(prev_cfg.get("include_encoder", False)),
                candidate_limit=int(prev_cfg.get("candidate_limit", 12)),
                result_limit=int(prev_cfg.get("result_limit", 5)),
                execute=True,
                mode=str(prev_cfg.get("mode", "full")),
                force=True,
            )
        elif run_type == "observatory-overview":
            ObservatoryBuilder(self.session).build(
                corpus_id, snapshot_id=snap_id, force=True
            )
        elif run_type == "reasoning-graph":
            ReasoningGraphService(self.session).create(
                corpus_id,
                snapshot_id=snap_id,
                include_nli=bool(prev_cfg.get("include_nli", False)),
            )
        elif run_type == "semantic-identity":
            SemanticIdentityService(self.session).create(
                corpus_id, snapshot_id=snap_id
            )
        elif run_type == "stance-trajectories":
            StanceTrajectoryService(self.session).create(
                corpus_id, snapshot_id=snap_id
            )
        elif run_type == "outcome-events":
            OutcomeService(self.session).create(
                corpus_id, snapshot_id=snap_id
            )
        elif run_type == "knowledge-flow":
            KnowledgeFlowService(self.session).create(
                corpus_id, snapshot_id=snap_id
            )
        elif run_type == "interaction-dynamics":
            InteractionDynamicsService(self.session).create(
                corpus_id, snapshot_id=snap_id
            )
        elif run_type == "semantic-state-dynamics":
            SemanticStateService(self.session).build(
                corpus_id, snapshot_id=snap_id
            )
        elif run_type == "network-sequence-dynamics":
            NetworkSequenceService(self.session).build(
                corpus_id, snapshot_id=snap_id
            )
        elif run_type == "statistical-synthesis":
            StatisticalSynthesisService(self.session).build(
                corpus_id, snapshot_id=snap_id
            )
        elif run_type == "experimental-information-affect":
            ExperimentalDynamicsService(self.session).build(
                corpus_id, snapshot_id=snap_id
            )
        elif run_type in {
            "tone-foundation",
            "tone-census",
            "tone-signs",
            "tone-phrases",
            "tone-arcs",
            "tone-follow-ups",
            "tone-change",
            "tone-reactions",
            "tone-lsm",
            "tone-lifecycle",
            "tone-voices",
            "tone-frames",
            "tone-chills",
            "tone-shapes",
            "tone-shifts",
            "tone-stickers",
            "tone-cascades",
        }:
            from .tone.compute import recalculate_tone_run

            recalculate_tone_run(self.session, corpus_id, snap_id, run_type)
        else:
            raise ValueError(f"Unsupported recalculation run_type '{run_type}'")

    def recalculate_sync(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        trigger_reason: str = "manual_recalculation",
    ) -> dict[str, Any]:
        resolved_snap_id, run_types = self.list_calculated_run_types(
            corpus_id, snapshot_id=snapshot_id
        )
        completed: list[str] = []
        failed: dict[str, str] = {}
        for rt in run_types:
            try:
                self.recalculate_single(corpus_id, rt, snapshot_id=resolved_snap_id)
                completed.append(rt)
            except Exception as exc:
                self.session.rollback()
                logger.warning("Sync recalculation failed for %s/%s: %s", corpus_id, rt, exc)
                failed[rt] = str(exc)
        st = self.status(corpus_id, snapshot_id=resolved_snap_id)
        return {
            **st,
            "status": "error" if failed else "completed",
            "trigger_reason": trigger_reason,
            "queued_run_types": run_types,
            "current_run_type": None,
            "completed_run_types": completed,
            "failed_run_types": failed,
        }

    def trigger_after_structural_change(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        trigger_reason: str = "structural_change",
    ) -> dict[str, Any]:
        """Automatically recalculate all already-calculated L2 runs after a structural change.

        Uses a serialized background worker on PostgreSQL (MVCC concurrent writers) so HTTP
        responses remain snappy while recalculation runs asynchronously. Runs synchronously on
        SQLite because SQLite permits only one active writer at a time and background analysis
        transactions would otherwise lock out subsequent user writes.
        """
        resolved_snap_id, run_types = self.list_calculated_run_types(
            corpus_id, snapshot_id=snapshot_id
        )
        if not run_types:
            return {
                "status": "idle",
                "snapshot_id": resolved_snap_id,
                "trigger_reason": trigger_reason,
                "queued_run_types": [],
                "completed_run_types": [],
                "failed_run_types": {},
            }

        bind = self.session.get_bind()
        engine = bind.engine if hasattr(bind, "engine") else bind
        if engine.dialect.name == "sqlite":
            return self.recalculate_sync(
                corpus_id,
                snapshot_id=resolved_snap_id,
                trigger_reason=trigger_reason,
            )

        return recalculation_coordinator.schedule(
            engine,
            corpus_id,
            snapshot_id=resolved_snap_id,
            run_types=run_types,
            trigger_reason=trigger_reason,
        )
