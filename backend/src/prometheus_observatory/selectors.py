from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import (
    AnalysisRun,
    AnalyticalArtifact,
    Corpus,
    CorpusSnapshot,
    OpportunitySet,
    SegmentationRun,
)
from .opportunities import OpportunityService
from .segmentation import SnapshotSegmentationService


def resolve_corpus_snapshot(
    session: Session,
    corpus_id: str,
    snapshot_id: str | None = None,
) -> tuple[Corpus, CorpusSnapshot]:
    corpus = session.get(Corpus, corpus_id)
    if corpus is None:
        raise LookupError("corpus not found")
    if snapshot_id is not None:
        snapshot = session.get(CorpusSnapshot, snapshot_id)
        if snapshot is None:
            raise LookupError("corpus snapshot not found")
        if snapshot.corpus_id != corpus_id:
            raise ValueError("selected snapshot does not belong to the corpus")
        return corpus, snapshot
    snapshot = session.scalar(
        select(CorpusSnapshot)
        .where(CorpusSnapshot.corpus_id == corpus_id)
        .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
    )
    if snapshot is None:
        raise LookupError("corpus snapshot not found")
    return corpus, snapshot


def resolve_completed_dependency_run(
    session: Session,
    *,
    snapshot_id: str,
    run_type: str,
    run_id: str | None = None,
    allow_missing: bool = False,
    require_unambiguous: bool = False,
) -> AnalysisRun | None:
    if run_id is not None:
        run = session.get(AnalysisRun, run_id)
        if run is None:
            raise LookupError(f"{run_type} run not found")
        if run.snapshot_id != snapshot_id or run.run_type != run_type:
            raise ValueError(f"selected run is not a {run_type} run for this snapshot")
        if run.status != "completed":
            raise ValueError(f"selected {run_type} run is not completed")
        return run
    runs = list(
        session.scalars(
            select(AnalysisRun)
            .where(
                AnalysisRun.snapshot_id == snapshot_id,
                AnalysisRun.run_type == run_type,
                AnalysisRun.status == "completed",
            )
            .order_by(AnalysisRun.created_at.desc(), AnalysisRun.id.desc())
        )
    )
    if not runs:
        if allow_missing:
            return None
        raise ValueError(f"completed {run_type} run not found for snapshot")
    if require_unambiguous and len(runs) > 1:
        raise ValueError(
            f"multiple completed {run_type} runs exist for snapshot; supply explicit run selector"
        )
    return runs[0]


def resolve_segmentation_run(
    session: Session,
    snapshot_id: str,
    segmentation_run_id: str | None = None,
) -> SegmentationRun:
    if segmentation_run_id is not None:
        run = session.get(SegmentationRun, segmentation_run_id)
        if run is None:
            raise LookupError("segmentation run not found")
        if run.snapshot_id != snapshot_id:
            raise ValueError("selected segmentation run does not belong to the snapshot")
        if run.status != "completed":
            raise ValueError("selected segmentation run is not completed")
        return run
    return SnapshotSegmentationService(session).build(snapshot_id)


def resolve_opportunity_set(
    session: Session,
    snapshot_id: str,
    opportunity_set_id: str | None = None,
) -> OpportunitySet:
    if opportunity_set_id is not None:
        opportunity_set = session.get(OpportunitySet, opportunity_set_id)
        if opportunity_set is None:
            raise LookupError("opportunity set not found")
        if opportunity_set.snapshot_id != snapshot_id:
            raise ValueError("selected opportunity set does not belong to the snapshot")
        return opportunity_set
    return OpportunityService(session).build(snapshot_id)


def select_analytical_artifact(
    session: Session,
    *,
    corpus_id: str,
    artifact_type: str,
    snapshot_id: str | None = None,
    artifact_id: str | None = None,
    run_id: str | None = None,
) -> AnalyticalArtifact | None:
    if snapshot_id is not None:
        snapshot = session.get(CorpusSnapshot, snapshot_id)
        if snapshot is None:
            raise LookupError("corpus snapshot not found")
        if snapshot.corpus_id != corpus_id:
            raise ValueError("selected snapshot does not belong to the corpus")
    statement = select(AnalyticalArtifact).where(
        AnalyticalArtifact.corpus_id == corpus_id,
        AnalyticalArtifact.artifact_type == artifact_type,
    )
    if snapshot_id is not None:
        statement = statement.where(AnalyticalArtifact.snapshot_id == snapshot_id)
    if artifact_id is not None:
        statement = statement.where(AnalyticalArtifact.id == artifact_id)
    if run_id is not None:
        statement = statement.where(AnalyticalArtifact.run_id == run_id)
    return session.scalar(
        statement.order_by(AnalyticalArtifact.created_at.desc(), AnalyticalArtifact.id.desc())
    )
