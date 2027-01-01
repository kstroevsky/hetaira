"""FORM-02 lottery, FORM-03/03b prevalence, and REP-13 reading carry."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Any

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..excluded_people import excluded_participants
from ..models import (
    AnalysisRun,
    Annotation,
    AnnotationSet,
    AnnotationSetAnnotation,
    AnnotationUnit,
    Conversation,
    CorpusSnapshot,
    GoldJudgmentAnnotation,
    GoldTaskJudgment,
    Message,
    MessageRevision,
    Participant,
    SnapshotMessageRevision,
    new_id,
)
from ..models_tone import SnapshotToneFact
from ..ontology import RunStatus
from ..shared_rules.own_words import own_text
from ..snapshot_facts import OWN_WORDS_COLUMNS
from ..text import text_hash
from .tokens import nfc, split_tokens

CELL_ORDER = ("act", "sharp", "play", "none")
CELL_WEIGHTS = {"act": 0.20, "sharp": 0.20, "play": 0.20, "none": 0.40}
PART_READING_FLOOR = 150
FORM03_DRAWS = 10_000


def lottery_key(seed: str, chat_id: str, telegram_message_id: str) -> str:
    return hashlib.sha256(f"{seed}:{chat_id}:{telegram_message_id}".encode()).hexdigest()


def snapshot_tone_facts_ready(session: Session, corpus_id: str, snapshot_id: str) -> bool:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        return False
    fact_count = session.scalar(
        select(func.count())
        .select_from(SnapshotToneFact)
        .where(
            SnapshotToneFact.snapshot_id == snapshot_id,
            SnapshotToneFact.corpus_id == corpus_id,
        )
    )
    return int(fact_count or 0) >= int(snapshot.message_count or 0) and int(
        snapshot.message_count or 0
    ) > 0


def _has_word_or_sign(own: str) -> bool:
    tokens = split_tokens(own)
    return any(
        token.kind in {"word", "laugh", "emoji", "custom_emoji", "bracket", "codeswitch"}
        for token in tokens
    )


def population_rows(
    session: Session, corpus_id: str, snapshot_id: str
) -> list[dict[str, Any]]:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        return []
    excluded = excluded_participants(session, corpus_id)
    statement = (
        select(
            Message.id,
            MessageRevision.id,
            Participant.id,
            Message.message_type,
            Message.external_id,
            MessageRevision.text,
            Conversation.external_id,
            SnapshotToneFact.cue_class,
            SnapshotToneFact.cues,
            *OWN_WORDS_COLUMNS,
        )
        .select_from(SnapshotMessageRevision)
        .join(Message, Message.id == SnapshotMessageRevision.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
        .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageRevision.snapshot_id)
        .outerjoin(
            Participant,
            (Participant.id == Message.sender_id) & (Participant.corpus_id == corpus_id),
        )
        .outerjoin(
            SnapshotToneFact,
            (SnapshotToneFact.snapshot_id == snapshot_id)
            & (SnapshotToneFact.message_id == Message.id)
            & (SnapshotToneFact.corpus_id == corpus_id),
        )
        .where(
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            CorpusSnapshot.corpus_id == corpus_id,
            Conversation.corpus_id == corpus_id,
            MessageRevision.message_id == Message.id,
        )
        .order_by(Message.conversation_id, Message.sent_at, Message.id)
        .execution_options(yield_per=1000)
    )
    rows: list[dict[str, Any]] = []
    for item in session.execute(statement):
        (
            message_id,
            revision_id,
            sender_id,
            message_type,
            external_id,
            body,
            chat_id,
            cue_class,
            cues,
            forwarded_from,
            forwarded_from_id,
            spans,
            spans_of,
        ) = item
        if (message_type or "message") != "message":
            continue
        if sender_id is not None and sender_id in excluded:
            continue
        forwarded = bool(forwarded_from or forwarded_from_id)
        if forwarded:
            continue
        if not isinstance(spans, list) or spans_of != text_hash(body or ""):
            spans = ()
        own = nfc(own_text(body or "", forwarded=False, spans=spans))
        if not _has_word_or_sign(own):
            continue
        cell = cue_class
        if cell not in CELL_WEIGHTS:
            continue
        rows.append(
            {
                "message_id": message_id,
                "revision_id": revision_id,
                "sender_id": sender_id,
                "telegram_message_id": str(external_id),
                "chat_id": str(chat_id),
                "cue_class": cell,
                "cues": int(cues or 0),
                "text": body or "",
            }
        )
    return rows


def allocate_counts(target_size: int, cell_sizes: dict[str, int]) -> dict[str, int]:
    raw = {cell: target_size * CELL_WEIGHTS[cell] for cell in CELL_ORDER}
    allocated = {cell: min(cell_sizes.get(cell, 0), int(raw[cell])) for cell in CELL_ORDER}
    remaining = target_size - sum(allocated.values())
    for cell in CELL_ORDER:
        if remaining <= 0:
            break
        spare = cell_sizes.get(cell, 0) - allocated[cell]
        take = min(spare, remaining)
        allocated[cell] += take
        remaining -= take
    return allocated


def lottery_sample(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    seed: str,
    target_size: int,
    cue_version: str,
    codebook_version: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if not snapshot_tone_facts_ready(session, corpus_id, snapshot_id):
        raise ValueError("census lottery requires populated snapshot_tone_facts for this snapshot")
    population = population_rows(session, corpus_id, snapshot_id)
    by_cell: dict[str, list[dict[str, Any]]] = {cell: [] for cell in CELL_ORDER}
    for row in population:
        by_cell[row["cue_class"]].append(row)
    for cell in CELL_ORDER:
        by_cell[cell].sort(
            key=lambda row: lottery_key(seed, row["chat_id"], row["telegram_message_id"])
        )
    sizes = {cell: len(by_cell[cell]) for cell in CELL_ORDER}
    take = allocate_counts(target_size, sizes)
    selected: list[dict[str, Any]] = []
    for cell in CELL_ORDER:
        for order, row in enumerate(by_cell[cell][: take[cell]]):
            selected.append(
                {
                    **row,
                    "strata": {
                        "cell": cell,
                        "cell_size": sizes[cell],
                        "order": order,
                        "seed": seed,
                        "cue_version": cue_version,
                        "codebook_version": codebook_version,
                        "n_h": take[cell],
                        "N_h": sizes[cell],
                    },
                }
            )
    diagnostics = {
        "strategy": "probability-by-cue-v1",
        "population_U": len(population),
        "N_h": sizes,
        "n_h": take,
        "seed": seed,
    }
    return selected, diagnostics


def _beta_draws(a: int, n: int, rng: np.random.Generator) -> np.ndarray:
    return rng.beta(a + 0.5, n - a + 0.5, size=FORM03_DRAWS)


def form03_prevalence(
    cells: dict[str, dict[str, int]],
    *,
    seed: str = "form03",
) -> dict[str, Any]:
    """FORM-03 / FORM-03b. ``не понять`` is not marked in the primary share."""
    total_n = sum(item["N"] for item in cells.values())
    if total_n <= 0:
        return {
            "primary_median": None,
            "primary_p05": None,
            "primary_p95": None,
            "primary_low": None,
            "primary_high": None,
            "secondary_median": None,
            "manski_lower": None,
            "manski_upper": None,
            "unresolved_share": None,
            "material_unresolved": False,
            "unresolved_material": False,
        }
    material_seed = int(hashlib.sha256(seed.encode()).hexdigest()[:16], 16)
    rng = np.random.default_rng(material_seed)
    primary = np.zeros(FORM03_DRAWS)
    secondary = np.zeros(FORM03_DRAWS)
    unresolved = 0.0
    lower = 0.0
    upper = 0.0
    unread_mass = False
    for item in cells.values():
        weight = item["N"] / total_n
        n_h = item["n"]
        a_h = item["a"]
        u_h = item["u"]
        if item["N"] > 0 and n_h <= 0:
            unread_mass = True
            unresolved += weight
            upper += weight * 1.0
            continue
        if n_h <= 0:
            continue
        primary += weight * _beta_draws(a_h, n_h, rng)
        secondary += weight * _beta_draws(a_h + u_h, n_h, rng)
        unresolved += weight * (u_h / n_h)
        lower += weight * (a_h / n_h)
        upper += weight * ((a_h + u_h) / n_h)
    if unread_mass:
        return {
            "primary_median": None,
            "primary_p05": None,
            "primary_p95": None,
            "primary_low": None,
            "primary_high": None,
            "secondary_median": None,
            "secondary_p05": None,
            "secondary_p95": None,
            "manski_lower": float(lower),
            "manski_upper": float(upper),
            "unresolved_share": float(unresolved),
            "material_unresolved": True,
            "unresolved_material": True,
            "primary_range": None,
        }
    p05, median, p95 = np.quantile(primary, [0.05, 0.50, 0.95])
    s05, smed, s95 = np.quantile(secondary, [0.05, 0.50, 0.95])
    width = float(p95 - p05)
    material = abs(float(smed) - float(median)) > width or (upper - lower) > width
    return {
        "primary_median": float(median),
        "primary_p05": float(p05),
        "primary_p95": float(p95),
        "primary_low": float(p05),
        "primary_high": float(p95),
        "secondary_median": float(smed),
        "secondary_p05": float(s05),
        "secondary_p95": float(s95),
        "manski_lower": float(lower),
        "manski_upper": float(upper),
        "unresolved_share": float(unresolved),
        "material_unresolved": bool(material),
        "unresolved_material": bool(material),
        "primary_range": width,
    }


def part_share_allowed(reading_count: int) -> bool:
    return reading_count >= PART_READING_FLOOR


def _latest_snapshot(session: Session, corpus_id: str) -> CorpusSnapshot | None:
    return session.scalar(
        select(CorpusSnapshot)
        .where(CorpusSnapshot.corpus_id == corpus_id)
        .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
    )


def _snapshot_messages(
    session: Session, corpus_id: str, snapshot_id: str
) -> dict[tuple[str, str], tuple[str, str, str]]:
    rows = session.execute(
        select(
            Conversation.external_id,
            Message.external_id,
            Message.id,
            MessageRevision.id,
            MessageRevision.text_hash,
        )
        .join(Message, Message.conversation_id == Conversation.id)
        .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
        .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
        .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageRevision.snapshot_id)
        .where(
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            CorpusSnapshot.corpus_id == corpus_id,
            Conversation.corpus_id == corpus_id,
            MessageRevision.message_id == Message.id,
        )
    )
    mapping: dict[tuple[str, str], tuple[str, str, str]] = {}
    for chat_id, telegram_id, message_id, revision_id, digest in rows:
        mapping[(str(chat_id), str(telegram_id))] = (message_id, revision_id, digest)
    return mapping


def _copy_annotation(
    session: Session,
    annotation: Annotation,
    *,
    snapshot_id: str,
    run_id: str,
    object_id: str,
) -> Annotation:
    copied = Annotation(
        id=new_id(),
        snapshot_id=snapshot_id,
        run_id=run_id,
        object_type=annotation.object_type,
        object_id=object_id,
        kind=annotation.kind,
        value=dict(annotation.value or {}),
        evidence=list(annotation.evidence or []),
        status=annotation.status,
        raw_confidence=annotation.raw_confidence,
        calibrated_confidence=annotation.calibrated_confidence,
        alternatives=list(annotation.alternatives or []),
        provenance={
            **dict(annotation.provenance or {}),
            "carried_from_annotation_id": annotation.id,
        },
    )
    session.add(copied)
    session.flush()
    return copied


def carry_readings(
    session: Session,
    old_corpus_id: str,
    new_corpus_id: str,
    target_snapshot_id: str | None = None,
) -> dict[str, Any]:
    """REP-13: carry readings by chat id + message id + text_hash. Gaps re-read."""
    old_sets = list(
        session.scalars(select(AnnotationSet).where(AnnotationSet.corpus_id == old_corpus_id))
    )
    if target_snapshot_id is None:
        new_snapshot = _latest_snapshot(session, new_corpus_id)
    else:
        new_snapshot = session.get(CorpusSnapshot, target_snapshot_id)
        if new_snapshot is None or new_snapshot.corpus_id != new_corpus_id:
            raise ValueError("snapshot_not_found")
    carried: list[dict[str, str]] = []
    gaps: list[dict[str, str]] = []
    if new_snapshot is None:
        return {
            "carried": carried,
            "gaps": gaps,
            "carried_count": 0,
            "gap_count": 0,
            "gap_message_ids": [],
        }
    new_index = _snapshot_messages(session, new_corpus_id, new_snapshot.id)
    for annotation_set in old_sets:
        old_index = _snapshot_messages(session, old_corpus_id, annotation_set.snapshot_id)
        reverse_old = {ids[0]: key for key, ids in old_index.items()}
        units = list(
            session.scalars(
                select(AnnotationUnit)
                .where(AnnotationUnit.annotation_set_id == annotation_set.id)
                .order_by(AnnotationUnit.ordinal)
            )
        )
        matched: list[tuple[AnnotationUnit, tuple[str, str], tuple[str, str, str]]] = []
        for unit in units:
            key = reverse_old.get(unit.object_id)
            if key is None:
                gaps.append(
                    {
                        "unit_id": unit.id,
                        "message_id": unit.object_id,
                        "reason": "old_message_missing",
                    }
                )
                continue
            new_hit = new_index.get(key)
            old_hit = old_index.get(key)
            if new_hit is None or old_hit is None or new_hit[2] != old_hit[2]:
                gaps.append(
                    {
                        "chat_id": key[0],
                        "telegram_message_id": key[1],
                        "message_id": None if new_hit is None else new_hit[0],
                        "reason": "missing_or_text_changed",
                    }
                )
                continue
            matched.append((unit, key, new_hit))
        if not matched:
            continue
        carried_name = f"carried:{annotation_set.id}"
        existing = session.scalar(
            select(AnnotationSet).where(
                AnnotationSet.snapshot_id == new_snapshot.id,
                AnnotationSet.name == carried_name,
            )
        )
        if existing is not None:
            continue
        run = AnalysisRun(
            id=new_id(),
            snapshot_id=new_snapshot.id,
            run_type="human-annotation",
            status=RunStatus.COMPLETED,
            progress=1,
            configuration={
                "purpose": "carry_readings",
                "source_annotation_set_id": annotation_set.id,
                "source_corpus_id": old_corpus_id,
            },
            started_at=datetime.now(UTC),
            completed_at=datetime.now(UTC),
        )
        carried_set = AnnotationSet(
            id=new_id(),
            corpus_id=new_corpus_id,
            snapshot_id=new_snapshot.id,
            analysis_run_id=run.id,
            name=carried_name,
            language=annotation_set.language,
            codebook_key=annotation_set.codebook_key,
            codebook_version=annotation_set.codebook_version,
            codebook_artifact_hash=annotation_set.codebook_artifact_hash,
            status=annotation_set.status,
            target_size=len(matched),
            sampling_spec={
                **dict(annotation_set.sampling_spec or {}),
                "carried_from_annotation_set_id": annotation_set.id,
                "carried_from_corpus_id": old_corpus_id,
            },
            manifest_hash=annotation_set.manifest_hash,
            frozen_at=annotation_set.frozen_at,
        )
        session.add_all([run, carried_set])
        session.flush()
        for ordinal, (unit, key, new_hit) in enumerate(matched):
            new_unit = AnnotationUnit(
                id=new_id(),
                annotation_set_id=carried_set.id,
                object_type=unit.object_type,
                object_id=new_hit[0],
                revision_id=new_hit[1],
                group_id=unit.group_id,
                ordinal=ordinal,
                split=unit.split,
                strata=dict(unit.strata or {}),
                status=unit.status,
            )
            session.add(new_unit)
            session.flush()
            judgments = list(
                session.scalars(
                    select(GoldTaskJudgment).where(GoldTaskJudgment.unit_id == unit.id)
                )
            )
            for judgment in judgments:
                new_judgment = GoldTaskJudgment(
                    id=new_id(),
                    annotation_set_id=carried_set.id,
                    unit_id=new_unit.id,
                    task=judgment.task,
                    slot=judgment.slot,
                    stage=judgment.stage,
                    status=judgment.status,
                    annotator=judgment.annotator,
                    submitted_at=judgment.submitted_at,
                    provenance={
                        **dict(judgment.provenance or {}),
                        "carried_from_judgment_id": judgment.id,
                    },
                )
                session.add(new_judgment)
                session.flush()
                links = list(
                    session.scalars(
                        select(GoldJudgmentAnnotation).where(
                            GoldJudgmentAnnotation.judgment_id == judgment.id
                        )
                    )
                )
                for link in links:
                    annotation = session.get(Annotation, link.annotation_id)
                    if annotation is None:
                        continue
                    copied = _copy_annotation(
                        session,
                        annotation,
                        snapshot_id=new_snapshot.id,
                        run_id=run.id,
                        object_id=new_hit[0],
                    )
                    session.add(
                        GoldJudgmentAnnotation(
                            id=new_id(),
                            judgment_id=new_judgment.id,
                            annotation_id=copied.id,
                        )
                    )
                    session.add(
                        AnnotationSetAnnotation(
                            id=new_id(),
                            annotation_set_id=carried_set.id,
                            unit_id=new_unit.id,
                            annotation_id=copied.id,
                            role="human",
                        )
                    )
            carried.append(
                {
                    "chat_id": key[0],
                    "telegram_message_id": key[1],
                    "old_message_id": unit.object_id,
                    "new_message_id": new_hit[0],
                    "text_hash": new_hit[2],
                    "judgment_count": str(len(judgments)),
                    "annotation_set_id": carried_set.id,
                }
            )
    session.flush()
    gap_message_ids = [
        str(item["message_id"]) for item in gaps if item.get("message_id")
    ]
    return {
        "carried": carried,
        "gaps": gaps,
        "carried_count": len(carried),
        "gap_count": len(gaps),
        "gap_message_ids": gap_message_ids,
    }


def readings_for_label(
    session: Session,
    annotation_set_id: str,
    task: str,
    label: str,
) -> dict[str, dict[str, int]]:
    units = list(
        session.scalars(
            select(AnnotationUnit).where(
                AnnotationUnit.annotation_set_id == annotation_set_id
            )
        )
    )
    cells: dict[str, dict[str, int]] = {
        cell: {"N": 0, "n": 0, "a": 0, "b": 0, "u": 0} for cell in CELL_ORDER
    }
    for unit in units:
        cell = str((unit.strata or {}).get("cell") or "none")
        if cell not in cells:
            cell = "none"
        cells[cell]["N"] = int((unit.strata or {}).get("N_h") or cells[cell]["N"])
        judgment = session.scalar(
            select(GoldTaskJudgment).where(
                GoldTaskJudgment.unit_id == unit.id,
                GoldTaskJudgment.task == task,
                GoldTaskJudgment.slot == "FINAL",
            )
        )
        if judgment is None or judgment.status == "NOT_ANNOTATED":
            continue
        cells[cell]["n"] += 1
        if judgment.status == "ABSTAIN":
            cells[cell]["u"] += 1
            continue
        labels: list[str] = []
        links = session.scalars(
            select(GoldJudgmentAnnotation).where(GoldJudgmentAnnotation.judgment_id == judgment.id)
        )
        for link in links:
            annotation = session.get(Annotation, link.annotation_id)
            if annotation is None:
                continue
            value = annotation.value or {}
            labels.append(str(value.get("label") or value.get(task) or ""))
        if any(item == "не понять" for item in labels):
            cells[cell]["u"] += 1
        elif any(item == label for item in labels):
            cells[cell]["a"] += 1
        else:
            cells[cell]["b"] += 1
    return cells
