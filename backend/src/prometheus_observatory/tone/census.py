"""FORM-02 lottery, FORM-03/03b prevalence, and REP-13 reading carry."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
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
from ..snapshot_facts import OWN_WORDS_COLUMNS, _as_utc
from ..text import text_hash
from .cues import CODEBOOK_VERSION, CUE_VERSION
from .tokens import nfc, split_tokens

CELL_ORDER = ("act", "sharp", "play", "none")
CELL_WEIGHTS = {"act": 0.20, "sharp": 0.20, "play": 0.20, "none": 0.40}
PART_READING_FLOOR = 150
FORM03_DRAWS = 10_000
CENSUS_PROTOCOL = "single_reader_census_v1"
VAL02_PROTOCOL = "val02_delayed_reread_v1"
VAL02_DEFAULT_SAMPLE = 150
VAL02_DEFAULT_DELAY_DAYS = 14
VAL02_MARKED_FLOOR = 40
VAL02_MARKED_QUOTA = 40
VAL02_OTHERS_QUOTA = 110
VAL02_PASS_MARK = 0.60
VAL02_SHOWN_MARK = 0.75
DISPLAY_CAP_NOTICE = "ещё не проверено"
SHAKY_MARKUP_NOTICE = "шаткая разметка: через две недели вы читали эти сообщения иначе"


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
    cue_version: str = CUE_VERSION,
    codebook_version: str = CODEBOOK_VERSION,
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


def _owned_snapshot(session: Session, corpus_id: str, snapshot_id: str) -> CorpusSnapshot:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        raise ValueError("snapshot_not_found")
    return snapshot


def _owned_set(
    session: Session, corpus_id: str, snapshot_id: str, annotation_set_id: str
) -> AnnotationSet:
    annotation_set = session.get(AnnotationSet, annotation_set_id)
    if (
        annotation_set is None
        or annotation_set.corpus_id != corpus_id
        or annotation_set.snapshot_id != snapshot_id
    ):
        raise ValueError("annotation_set_not_found")
    return annotation_set


def _protocol_of(annotation_set: AnnotationSet) -> str:
    spec = annotation_set.sampling_spec if isinstance(annotation_set.sampling_spec, dict) else {}
    return str(spec.get("judgment_protocol") or spec.get("protocol") or "")


def latest_census_set(
    session: Session, corpus_id: str, snapshot_id: str
) -> AnnotationSet | None:
    _owned_snapshot(session, corpus_id, snapshot_id)
    rows = list(
        session.scalars(
            select(AnnotationSet)
            .where(
                AnnotationSet.corpus_id == corpus_id,
                AnnotationSet.snapshot_id == snapshot_id,
            )
            .order_by(AnnotationSet.created_at.desc(), AnnotationSet.id.desc())
        )
    )
    for row in rows:
        if _protocol_of(row) == CENSUS_PROTOCOL:
            return row
    return None


def latest_val02_set(
    session: Session, corpus_id: str, snapshot_id: str, source_set_id: str | None = None
) -> AnnotationSet | None:
    _owned_snapshot(session, corpus_id, snapshot_id)
    rows = list(
        session.scalars(
            select(AnnotationSet)
            .where(
                AnnotationSet.corpus_id == corpus_id,
                AnnotationSet.snapshot_id == snapshot_id,
            )
            .order_by(AnnotationSet.created_at.desc(), AnnotationSet.id.desc())
        )
    )
    for row in rows:
        spec = row.sampling_spec if isinstance(row.sampling_spec, dict) else {}
        if spec.get("protocol") != VAL02_PROTOCOL and _protocol_of(row) != VAL02_PROTOCOL:
            continue
        if source_set_id and str(spec.get("source_set_id") or "") != source_set_id:
            continue
        return row
    return None


def _judgment_labels(
    session: Session, unit_id: str, task: str
) -> tuple[str | None, list[str], datetime | None]:
    judgment = session.scalar(
        select(GoldTaskJudgment).where(
            GoldTaskJudgment.unit_id == unit_id,
            GoldTaskJudgment.task == task,
            GoldTaskJudgment.slot == "FINAL",
        )
    )
    if judgment is None or judgment.status == "NOT_ANNOTATED":
        return None, [], None
    submitted = None if judgment.submitted_at is None else _as_utc(judgment.submitted_at)
    if judgment.status == "ABSTAIN":
        return "ABSTAIN", ["не понять"], submitted
    if judgment.status == "ABSENT":
        return "ABSENT", [], submitted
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
    return judgment.status, labels, submitted


def _primary_label(status: str | None, labels: list[str]) -> str | None:
    if status is None:
        return None
    if status == "ABSTAIN" or any(item == "не понять" for item in labels):
        return "не понять"
    if status == "ABSENT" or not labels:
        return ""
    return labels[0]


def _first_time_marked(status: str | None, labels: list[str]) -> bool:
    primary = _primary_label(status, labels)
    return primary not in {None, "", "не понять"}


def _val02_rank(seed: str, unit_id: str) -> str:
    return hashlib.sha256(f"{seed}:{unit_id}".encode()).hexdigest()


def _val02_quotas(sample_size: int) -> tuple[int, int]:
    if sample_size >= VAL02_DEFAULT_SAMPLE:
        return VAL02_MARKED_QUOTA, min(VAL02_OTHERS_QUOTA, sample_size - VAL02_MARKED_QUOTA)
    marked = min(
        VAL02_MARKED_QUOTA,
        max(1, round(sample_size * VAL02_MARKED_QUOTA / VAL02_DEFAULT_SAMPLE)),
    )
    marked = min(marked, sample_size)
    return marked, sample_size - marked


def _form13_positive_range(
    a: int, b: int, c: int, *, seed: str
) -> tuple[float | None, float | None, float | None]:
    """FORM-13 range as FORM-03: Beta draws of A/(A+B+C), mapped to 2p/(1+p)."""
    trials = a + b + c
    if trials <= 0:
        return None, None, None
    material = int(hashlib.sha256(seed.encode()).hexdigest()[:16], 16)
    rng = np.random.default_rng(material)
    draws = rng.beta(a + 0.5, (b + c) + 0.5, size=FORM03_DRAWS)
    positive = np.where(draws >= 1.0, 1.0, (2.0 * draws) / (1.0 + draws))
    p05, median, p95 = np.quantile(positive, [0.05, 0.50, 0.95])
    return float(p05), float(median), float(p95)


def _create_final_judgments(
    session: Session, annotation_set: AnnotationSet, units: list[AnnotationUnit]
) -> None:
    spec = annotation_set.sampling_spec if isinstance(annotation_set.sampling_spec, dict) else {}
    tasks = list(spec.get("required_tasks") or ["tone_key"])
    existing = {
        (unit_id, task, slot)
        for unit_id, task, slot in session.execute(
            select(
                GoldTaskJudgment.unit_id,
                GoldTaskJudgment.task,
                GoldTaskJudgment.slot,
            ).where(GoldTaskJudgment.annotation_set_id == annotation_set.id)
        )
    }
    for unit in units:
        for task in tasks:
            key = (unit.id, task, "FINAL")
            if key in existing:
                continue
            session.add(
                GoldTaskJudgment(
                    id=new_id(),
                    annotation_set_id=annotation_set.id,
                    unit_id=unit.id,
                    task=task,
                    slot="FINAL",
                    stage="adjudicated",
                    status="NOT_ANNOTATED",
                    provenance={
                        "snapshot_id": annotation_set.snapshot_id,
                        "codebook_key": annotation_set.codebook_key,
                        "codebook_version": annotation_set.codebook_version,
                        "judgment_protocol": spec.get("judgment_protocol") or spec.get("protocol"),
                    },
                )
            )


def expand_census_lottery(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    annotation_set_id: str,
    *,
    target_size: int,
) -> AnnotationSet:
    """Continue the same deterministic FORM-02 lottery from 100 toward 400."""
    annotation_set = _owned_set(session, corpus_id, snapshot_id, annotation_set_id)
    if _protocol_of(annotation_set) != CENSUS_PROTOCOL:
        raise ValueError("census expansion requires single_reader_census_v1")
    if target_size < int(annotation_set.target_size or 0):
        raise ValueError("target_size cannot shrink an existing census set")
    if target_size == int(annotation_set.target_size or 0):
        return annotation_set
    spec = dict(annotation_set.sampling_spec or {})
    seed = str(spec.get("seed") or "tone-census")
    selected, diagnostics = lottery_sample(
        session,
        corpus_id,
        snapshot_id,
        seed=seed,
        target_size=target_size,
        cue_version=str(spec.get("cue_version") or CUE_VERSION),
        codebook_version=str(spec.get("codebook_version") or CODEBOOK_VERSION),
    )
    existing_units = list(
        session.scalars(
            select(AnnotationUnit)
            .where(AnnotationUnit.annotation_set_id == annotation_set.id)
            .order_by(AnnotationUnit.ordinal, AnnotationUnit.id)
        )
    )
    existing_ids = {unit.object_id for unit in existing_units}
    next_ordinal = 0 if not existing_units else max(unit.ordinal for unit in existing_units) + 1
    added: list[AnnotationUnit] = []
    for row in selected:
        if row["message_id"] in existing_ids:
            continue
        message = session.get(Message, row["message_id"])
        if message is None:
            continue
        unit = AnnotationUnit(
            id=new_id(),
            annotation_set_id=annotation_set.id,
            object_type="message",
            object_id=row["message_id"],
            revision_id=row["revision_id"],
            group_id=message.conversation_id,
            ordinal=next_ordinal,
            split="census",
            strata=dict(row["strata"]),
            status="pending",
        )
        session.add(unit)
        added.append(unit)
        existing_ids.add(row["message_id"])
        next_ordinal += 1
    session.flush()
    _create_final_judgments(session, annotation_set, added)
    annotation_set.target_size = target_size
    annotation_set.sampling_spec = {
        **spec,
        **diagnostics,
        "target_size": target_size,
        "expanded_from": spec.get("target_size") or spec.get("expanded_from"),
        "cohort_complete": len(existing_ids) >= min(target_size, len(selected)),
        "actual_split_counts": {"census": len(existing_ids)},
    }
    session.flush()
    return annotation_set


def _read_units_for_set(
    session: Session, annotation_set_id: str, task: str = "tone_key"
) -> list[tuple[AnnotationUnit, str | None, list[str], datetime | None]]:
    units = list(
        session.scalars(
            select(AnnotationUnit)
            .where(AnnotationUnit.annotation_set_id == annotation_set_id)
            .order_by(AnnotationUnit.ordinal, AnnotationUnit.id)
        )
    )
    found: list[tuple[AnnotationUnit, str | None, list[str], datetime | None]] = []
    for unit in units:
        status, labels, submitted = _judgment_labels(session, unit.id, task)
        if status is None:
            continue
        found.append((unit, status, labels, submitted))
    return found


def schedule_val02_reread(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    source_set_id: str | None = None,
    sample_size: int = VAL02_DEFAULT_SAMPLE,
    min_delay_days: int = VAL02_DEFAULT_DELAY_DAYS,
    seed: str = "val02",
    now: datetime | None = None,
) -> dict[str, Any]:
    """VAL-02: deterministic blinded re-read of previously judged census units."""
    _owned_snapshot(session, corpus_id, snapshot_id)
    if sample_size < 1 or sample_size > 150:
        raise ValueError("val02 sample_size must be between 1 and 150")
    if min_delay_days < 0:
        raise ValueError("min_delay_days must be non-negative")
    source = (
        _owned_set(session, corpus_id, snapshot_id, source_set_id)
        if source_set_id
        else latest_census_set(session, corpus_id, snapshot_id)
    )
    if source is None or _protocol_of(source) != CENSUS_PROTOCOL:
        raise ValueError("census set not found")
    existing = latest_val02_set(session, corpus_id, snapshot_id, source.id)
    if existing is not None:
        spec = dict(existing.sampling_spec or {})
        return {
            "annotation_set_id": existing.id,
            "source_set_id": source.id,
            "protocol": VAL02_PROTOCOL,
            "sample_size": int(existing.target_size or 0),
            "eligible_after": spec.get("eligible_after"),
            "min_delay_days": int(spec.get("min_delay_days") or min_delay_days),
            "already_scheduled": True,
        }
    read_units = _read_units_for_set(session, source.id)
    if not read_units:
        raise ValueError("val02 requires previously read census units")
    marked_units = [
        item for item in read_units if _first_time_marked(item[1], item[2])
    ]
    other_units = [
        item for item in read_units if not _first_time_marked(item[1], item[2])
    ]
    marked_units.sort(key=lambda item: _val02_rank(seed, item[0].id))
    other_units.sort(key=lambda item: _val02_rank(seed, item[0].id))
    marked_quota, others_quota = _val02_quotas(sample_size)
    chosen_marked = marked_units[:marked_quota]
    chosen_others = other_units[:others_quota]
    leftover = marked_units[len(chosen_marked) :] + other_units[len(chosen_others) :]
    leftover.sort(key=lambda item: _val02_rank(seed, item[0].id))
    chosen = chosen_marked + chosen_others
    if len(chosen) < min(sample_size, len(read_units)):
        chosen.extend(leftover[: min(sample_size, len(read_units)) - len(chosen)])
    chosen = chosen[: min(sample_size, len(chosen))]
    last_read_at = max(
        (item[3] for item in read_units if item[3] is not None),
        default=_as_utc(now or datetime.now(UTC)),
    )
    eligible_after = last_read_at + timedelta(days=min_delay_days)
    run = AnalysisRun(
        id=new_id(),
        snapshot_id=snapshot_id,
        run_type="human-annotation",
        status=RunStatus.COMPLETED,
        progress=1,
        configuration={
            "purpose": "val02_delayed_reread",
            "source_set_id": source.id,
            "protocol": VAL02_PROTOCOL,
        },
        started_at=datetime.now(UTC),
        completed_at=datetime.now(UTC),
    )
    reread = AnnotationSet(
        id=new_id(),
        corpus_id=corpus_id,
        snapshot_id=snapshot_id,
        analysis_run_id=run.id,
        name=f"val02:{source.id}",
        language=source.language,
        codebook_key=source.codebook_key,
        codebook_version=source.codebook_version,
        codebook_artifact_hash=source.codebook_artifact_hash,
        status="draft",
        target_size=len(chosen),
        sampling_spec={
            "protocol": VAL02_PROTOCOL,
            "judgment_protocol": VAL02_PROTOCOL,
            "source_set_id": source.id,
            "eligible_after": eligible_after.isoformat(),
            "last_read_at": last_read_at.isoformat(),
            "min_delay_days": min_delay_days,
            "seed": seed,
            "sample_size": len(chosen),
            "marked_quota": marked_quota,
            "others_quota": others_quota,
            "marked_drawn": len(chosen_marked),
            "others_drawn": len(chosen_others),
            "required_tasks": list(
                (source.sampling_spec or {}).get("required_tasks") or ["tone_key"]
            ),
            "blinded": True,
        },
        manifest_hash=source.manifest_hash,
    )
    session.add_all([run, reread])
    session.flush()
    created_units: list[AnnotationUnit] = []
    for ordinal, (unit, _status, _labels, _submitted) in enumerate(chosen):
        blinded = AnnotationUnit(
            id=new_id(),
            annotation_set_id=reread.id,
            object_type=unit.object_type,
            object_id=unit.object_id,
            revision_id=unit.revision_id,
            group_id=unit.group_id,
            ordinal=ordinal,
            split="val02",
            strata={
                "blinded": True,
                "source_unit_id": unit.id,
                "source_set_id": source.id,
                "cell": (unit.strata or {}).get("cell"),
            },
            status="pending",
        )
        session.add(blinded)
        created_units.append(blinded)
    session.flush()
    _create_final_judgments(session, reread, created_units)
    session.flush()
    return {
        "annotation_set_id": reread.id,
        "source_set_id": source.id,
        "protocol": VAL02_PROTOCOL,
        "sample_size": len(created_units),
        "eligible_after": eligible_after.isoformat(),
        "min_delay_days": min_delay_days,
        "already_scheduled": False,
        "marked_drawn": len(chosen_marked),
        "others_drawn": len(chosen_others),
        "unit_ids": [unit.id for unit in created_units],
    }


def _positive_agreement(a: int, b: int, c: int) -> float | None:
    denom = 2 * a + b + c
    if denom <= 0:
        return None
    return (2 * a) / denom


def compute_val02_agreement(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    reread_set_id: str | None = None,
    now: datetime | None = None,
    task: str = "tone_key",
) -> dict[str, Any]:
    """FORM-13 positive agreement on the delayed blinded VAL-02 re-read."""
    _owned_snapshot(session, corpus_id, snapshot_id)
    reread = (
        _owned_set(session, corpus_id, snapshot_id, reread_set_id)
        if reread_set_id
        else latest_val02_set(session, corpus_id, snapshot_id)
    )
    moment = _as_utc(now or datetime.now(UTC))
    if reread is None:
        return {
            "val02_status": "unscheduled",
            "val02_positive_agreement": None,
            "val02_positive_agreement_low": None,
            "val02_n_repeats": 0,
            "val02_ready_at": None,
            "delay_satisfied": False,
            "form": "FORM-13",
            "classes": {},
            "overall_repeat_agreement": None,
            "marked_cases": 0,
            "screen": DISPLAY_CAP_NOTICE,
        }
    spec = dict(reread.sampling_spec or {})
    source_set_id = str(spec.get("source_set_id") or "")
    source = _owned_set(session, corpus_id, snapshot_id, source_set_id)
    ready_raw = spec.get("eligible_after")
    ready_at = None
    if isinstance(ready_raw, str) and ready_raw:
        ready_at = _as_utc(datetime.fromisoformat(ready_raw.replace("Z", "+00:00")))
    delay_satisfied = ready_at is not None and moment >= ready_at
    source_units = {
        unit.object_id: unit
        for unit in session.scalars(
            select(AnnotationUnit).where(AnnotationUnit.annotation_set_id == source.id)
        )
    }
    reread_units = list(
        session.scalars(
            select(AnnotationUnit)
            .where(AnnotationUnit.annotation_set_id == reread.id)
            .order_by(AnnotationUnit.ordinal, AnnotationUnit.id)
        )
    )
    pairs: list[tuple[str | None, str | None]] = []
    unread = 0
    for unit in reread_units:
        source_unit = source_units.get(unit.object_id)
        if source_unit is None:
            continue
        first_status, first_labels, _ = _judgment_labels(session, source_unit.id, task)
        second_status, second_labels, _ = _judgment_labels(session, unit.id, task)
        first = _primary_label(first_status, first_labels)
        second = _primary_label(second_status, second_labels)
        if second is None:
            unread += 1
            continue
        pairs.append((first, second))
    classes = sorted({label for pair in pairs for label in pair if label})
    class_scores: dict[str, Any] = {}
    marked_cases = 0
    for label in classes:
        a = b = c = 0
        for first, second in pairs:
            first_hit = first == label
            second_hit = second == label
            if first_hit and second_hit:
                a += 1
            elif first_hit and not second_hit:
                b += 1
            elif (not first_hit) and second_hit:
                c += 1
        marked_cases = max(marked_cases, a + b)
        low, median, high = _form13_positive_range(
            a, b, c, seed=f"form13:{reread.id}:{label}"
        )
        class_scores[label] = {
            "a": a,
            "b": b,
            "c": c,
            "positive_agreement": _positive_agreement(a, b, c),
            "positive_agreement_low": low,
            "positive_agreement_median": median,
            "positive_agreement_high": high,
            "marked_first": a + b,
        }
    overall_hits = sum(1 for first, second in pairs if first == second)
    overall = None if not pairs else overall_hits / len(pairs)
    agreements = [
        item["positive_agreement"]
        for item in class_scores.values()
        if item["positive_agreement"] is not None
    ]
    lowers = [
        item["positive_agreement_low"]
        for item in class_scores.values()
        if item["positive_agreement_low"] is not None
    ]
    positive = None if not agreements else float(sum(agreements) / len(agreements))
    positive_low = None if not lowers else float(min(lowers))
    if not delay_satisfied:
        status = "waiting_delay"
        screen = DISPLAY_CAP_NOTICE
    elif unread > 0 or not pairs or marked_cases < VAL02_MARKED_FLOOR:
        status = "in_progress"
        screen = DISPLAY_CAP_NOTICE
    elif (
        positive is not None
        and positive >= VAL02_SHOWN_MARK
        and positive_low is not None
        and positive_low >= VAL02_PASS_MARK
    ):
        status = "passed"
        screen = None
    elif positive is not None and positive >= VAL02_PASS_MARK:
        status = "shaky"
        screen = SHAKY_MARKUP_NOTICE
    else:
        status = "failed"
        screen = "повторное чтение не подтвердило метку"
    return {
        "val02_status": status,
        "val02_positive_agreement": positive,
        "val02_positive_agreement_low": positive_low,
        "val02_n_repeats": len(pairs),
        "val02_ready_at": None if ready_at is None else ready_at.isoformat(),
        "delay_satisfied": delay_satisfied,
        "form": "FORM-13",
        "classes": class_scores,
        "overall_repeat_agreement": overall,
        "marked_cases": marked_cases,
        "unread_reread_count": unread,
        "source_set_id": source.id,
        "annotation_set_id": reread.id,
        "screen": screen,
        "protocol": VAL02_PROTOCOL,
        "pass_table": {
            "shown_mark": VAL02_SHOWN_MARK,
            "shaky_mark": VAL02_PASS_MARK,
            "lower_end_mark": VAL02_PASS_MARK,
            "marked_floor": VAL02_MARKED_FLOOR,
        },
    }


def census_publication_state(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    reading_count: int,
    annotation_set_id: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    agreement = compute_val02_agreement(
        session,
        corpus_id,
        snapshot_id,
        reread_set_id=None,
        now=now,
    )
    val02_verified = agreement["val02_status"] == "passed"
    if reading_count <= 0:
        stage = "unread"
    elif reading_count < 100:
        stage = "under_100"
    elif reading_count < 400:
        stage = "bounded_100_399"
    elif val02_verified:
        stage = "verified_400"
    else:
        stage = "unverified_400"
    notice = None
    if reading_count >= 400 and agreement["val02_status"] == "shaky":
        notice = SHAKY_MARKUP_NOTICE
    elif reading_count >= 400 and not val02_verified:
        notice = DISPLAY_CAP_NOTICE
    return {
        "val02_status": agreement["val02_status"],
        "val02_positive_agreement": agreement["val02_positive_agreement"],
        "val02_positive_agreement_low": agreement.get("val02_positive_agreement_low"),
        "val02_n_repeats": agreement["val02_n_repeats"],
        "val02_ready_at": agreement["val02_ready_at"],
        "val02_verified": val02_verified,
        "census_stage": stage,
        "display_cap_notice": notice,
        "annotation_set_id": annotation_set_id,
        "reading_count": reading_count,
        "form13": agreement,
    }
