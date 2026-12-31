"""E2 register-stratified textual / argumentative complexity. Never an IQ number."""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from sqlalchemy import and_, delete, select
from sqlalchemy.orm import Session

from ..models import (
    Annotation,
    AnnotationReview,
    Conversation,
    CorpusSnapshot,
    Message,
    MessageRevision,
    Participant,
    PropositionMention,
    PropositionRelation,
    SnapshotMessageRevision,
    Utterance,
)
from ..models_profiles import LabCognitiveIndicator
from ..models_profiles import new_id as profile_new_id
from .facts import LabScanRow, lemma_of, nfc, scan_lab_rows, tokenize
from .gate import (
    E2_COMPETING,
    E2_CONSTRUCT_CAVEAT,
    bootstrap_interval,
    finite_or_none,
    sanitize_lab_payload,
    seed_bytes,
    suppressed_participant_ids,
)

LONGFORM_WORDS = 40
MATTR_WINDOW = 50
REVIEWED_STATUSES = frozenset({"accepted", "reviewed", "confirmed", "human_reviewed"})
SENTENCE_SPLIT = re.compile(r"[.!?…]+")
SUBORDINATE = re.compile(
    r"\b(который|которая|которое|которые|потому что|если|хотя|чтобы|когда|пока)\b",
    re.IGNORECASE,
)
IC_CUES = re.compile(
    r"\b(с одной стороны|с другой стороны|однако|тем не менее|вместе с тем|"
    r"в то же время|напротив|при этом)\b",
    re.IGNORECASE,
)
LAUGHTER_ONLY = re.compile(r"^(?:[\s)\]\(]*[ахха]+[\s)\]\(]*|[)\]\(]+)$", re.IGNORECASE)


def _caveat_blob() -> dict[str, Any]:
    return {
        "construct_caveat": E2_CONSTRUCT_CAVEAT,
        "explanations": list(E2_COMPETING),
    }


def _is_banter(own: str, words: int) -> bool:
    if words < LONGFORM_WORDS:
        return True
    stripped = nfc(own).strip()
    return bool(stripped) and bool(LAUGHTER_ONLY.fullmatch(stripped))


def _mtld(tokens: list[str]) -> float | None:
    if len(tokens) < 10:
        return None
    factors = 0.0
    types: set[str] = set()
    token_count = 0
    for token in tokens:
        token_count += 1
        types.add(token)
        ttr = len(types) / token_count
        if ttr <= 0.72:
            factors += 1.0
            types = set()
            token_count = 0
    if token_count > 0:
        ttr = len(types) / token_count
        factors += (1.0 - ttr) / (1.0 - 0.72) if ttr < 1.0 else 0.0
    if factors <= 0:
        return float(len(tokens))
    return len(tokens) / factors


def _mattr(tokens: list[str], window: int = MATTR_WINDOW) -> float | None:
    if len(tokens) < window:
        if not tokens:
            return None
        return len(set(tokens)) / len(tokens)
    scores = []
    for start in range(0, len(tokens) - window + 1):
        chunk = tokens[start : start + window]
        scores.append(len(set(chunk)) / window)
    return sum(scores) / len(scores)


def _mean_sentence_length(text: str) -> float | None:
    parts = [part.strip() for part in SENTENCE_SPLIT.split(nfc(text)) if part.strip()]
    if not parts:
        return None
    lengths = [len(tokenize(part)) for part in parts]
    lengths = [item for item in lengths if item > 0]
    if not lengths:
        return None
    return sum(lengths) / len(lengths)


def _latest_review_decisions(
    session: Session, annotation_ids: list[str]
) -> dict[str, str]:
    if not annotation_ids:
        return {}
    latest: dict[str, AnnotationReview] = {}
    rows = session.execute(
        select(AnnotationReview)
        .where(AnnotationReview.annotation_id.in_(sorted(annotation_ids)))
        .order_by(
            AnnotationReview.annotation_id.asc(),
            AnnotationReview.reviewed_at.desc(),
            AnnotationReview.id.desc(),
        )
    ).scalars()
    for review in rows:
        latest.setdefault(review.annotation_id, review)
    return {
        annotation_id: (review.decision or "").casefold()
        for annotation_id, review in latest.items()
    }


def _edge_confirmed(
    annotation: Annotation,
    confirmed_ids: set[str],
    review_decisions: dict[str, str] | None = None,
) -> bool:
    if review_decisions and annotation.id in review_decisions:
        return review_decisions[annotation.id] == "confirmed"
    if annotation.id in confirmed_ids:
        return True
    return (annotation.status or "").casefold() in REVIEWED_STATUSES


def _reviewed_argument_edges(
    session: Session, corpus_id: str, snapshot_id: str
) -> dict[str, int]:
    """Count reviewed argument edges per resolved participant in this snapshot."""
    relations = session.execute(
        select(PropositionRelation, Annotation)
        .join(Annotation, Annotation.id == PropositionRelation.annotation_id)
        .join(CorpusSnapshot, CorpusSnapshot.id == Annotation.snapshot_id)
        .where(
            Annotation.snapshot_id == snapshot_id,
            CorpusSnapshot.corpus_id == corpus_id,
            PropositionRelation.snapshot_id == snapshot_id,
        )
    ).all()
    counts: dict[str, int] = defaultdict(int)
    mention_ids: set[str] = set()
    kept: list[tuple[PropositionRelation, Annotation]] = []
    relation_annotation_ids = [annotation.id for _relation, annotation in relations]
    review_decisions = _latest_review_decisions(session, relation_annotation_ids)
    confirmed_ids = {
        annotation_id
        for annotation_id, decision in review_decisions.items()
        if decision == "confirmed"
    }
    for relation, annotation in relations:
        status = (relation.status or annotation.status or "").casefold()
        if annotation.id in review_decisions:
            if review_decisions[annotation.id] != "confirmed":
                continue
        elif annotation.id not in confirmed_ids and status not in REVIEWED_STATUSES:
            continue
        kept.append((relation, annotation))
        mention_ids.add(relation.source_proposition_id)
        mention_ids.add(relation.target_proposition_id)
    mentions = (
        {
            item.id: item
            for item in session.execute(
                select(PropositionMention).where(
                    PropositionMention.id.in_(sorted(mention_ids))
                )
            ).scalars()
        }
        if mention_ids
        else {}
    )
    utterance_ids = sorted({item.utterance_id for item in mentions.values()})
    utterances = {
        item.id: item
        for item in session.execute(
            select(Utterance).where(Utterance.id.in_(utterance_ids))
        ).scalars()
    } if utterance_ids else {}
    revision_ids = sorted({item.revision_id for item in utterances.values()})
    messages_by_revision: dict[str, Message] = {}
    if revision_ids:
        rows = session.execute(
            select(Message, SnapshotMessageRevision)
            .join(
                SnapshotMessageRevision,
                and_(
                    SnapshotMessageRevision.message_id == Message.id,
                    SnapshotMessageRevision.revision_id.in_(revision_ids),
                ),
            )
            .join(
                MessageRevision,
                and_(
                    MessageRevision.id == SnapshotMessageRevision.revision_id,
                    MessageRevision.message_id == Message.id,
                ),
            )
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageRevision.snapshot_id)
            .join(Participant, Participant.id == Message.sender_id)
            .where(
                SnapshotMessageRevision.snapshot_id == snapshot_id,
                CorpusSnapshot.corpus_id == corpus_id,
                Conversation.corpus_id == corpus_id,
                MessageRevision.message_id == Message.id,
                Participant.corpus_id == corpus_id,
            )
        ).all()
        for message, snap_rev in rows:
            messages_by_revision[snap_rev.revision_id] = message
    for relation, _annotation in kept:
        source = mentions.get(relation.source_proposition_id)
        if source is None:
            continue
        utterance = utterances.get(source.utterance_id)
        if utterance is None:
            continue
        message = messages_by_revision.get(utterance.revision_id)
        if message is None or message.sender_id is None:
            continue
        counts[message.sender_id] += 1
    reviewed_annotations = list(
        session.execute(
            select(Annotation)
            .join(CorpusSnapshot, CorpusSnapshot.id == Annotation.snapshot_id)
            .where(
                Annotation.snapshot_id == snapshot_id,
                CorpusSnapshot.corpus_id == corpus_id,
                Annotation.kind.in_(
                    ["argument_relation_candidate", "nli_relation", "argument_component"]
                ),
            )
            .order_by(Annotation.id.asc())
        ).scalars()
    )
    annotation_ids = [annotation.id for annotation in reviewed_annotations]
    review_decisions = _latest_review_decisions(session, annotation_ids)
    confirmed_annotation_ids = {
        annotation_id
        for annotation_id, decision in review_decisions.items()
        if decision == "confirmed"
    }
    message_ids: list[str] = []
    for annotation in reviewed_annotations:
        if not _edge_confirmed(annotation, confirmed_annotation_ids, review_decisions):
            continue
        for item in annotation.evidence or []:
            if isinstance(item, dict) and isinstance(item.get("message_id"), str):
                message_ids.append(item["message_id"])
    if message_ids:
        rows = session.execute(
            select(Message)
            .join(Participant, Participant.id == Message.sender_id)
            .join(
                SnapshotMessageRevision,
                and_(
                    SnapshotMessageRevision.message_id == Message.id,
                    SnapshotMessageRevision.snapshot_id == snapshot_id,
                ),
            )
            .join(
                MessageRevision,
                and_(
                    MessageRevision.id == SnapshotMessageRevision.revision_id,
                    MessageRevision.message_id == Message.id,
                ),
            )
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageRevision.snapshot_id)
            .where(
                Message.id.in_(sorted(set(message_ids))),
                Participant.corpus_id == corpus_id,
                Conversation.corpus_id == corpus_id,
                CorpusSnapshot.corpus_id == corpus_id,
                MessageRevision.message_id == Message.id,
            )
        ).scalars()
        for message in rows:
            if message.sender_id is None:
                continue
            counts[message.sender_id] += 1
    return dict(counts)


def _day_indicator_values(
    rows: list[LabScanRow], register: str
) -> dict[str, list[float]]:
    by_day: dict[int, list[LabScanRow]] = defaultdict(list)
    # activity day is UTC date ordinal; enough for grouping within a run
    for row in rows:
        by_day[row.sent_at.date().toordinal()].append(row)
    values: dict[str, list[float]] = defaultdict(list)
    for day in sorted(by_day):
        tokens: list[str] = []
        sentences: list[float] = []
        sub_hits = 0
        ic_hits = 0
        turns = 0
        for row in by_day[day]:
            words = tokenize(row.own)
            banter = _is_banter(row.own, len(words))
            if register == "banter" and not banter:
                continue
            if register == "longform" and banter:
                continue
            turns += 1
            lemmas = [lemma_of(token.casefold()) for token in words]
            tokens.extend(lemmas)
            sent_len = _mean_sentence_length(row.own)
            if sent_len is not None:
                sentences.append(sent_len)
            if SUBORDINATE.search(nfc(row.own)):
                sub_hits += 1
            if IC_CUES.search(nfc(row.own)):
                ic_hits += 1
        if turns == 0:
            continue
        mtld = _mtld(tokens)
        mattr = _mattr(tokens)
        if mtld is not None:
            values["mtld_longform" if register == "longform" else "mtld_banter"].append(mtld)
        if mattr is not None:
            values["mattr_longform" if register == "longform" else "mattr_banter"].append(mattr)
        if sentences:
            key = (
                "mean_sentence_length_longform"
                if register == "longform"
                else "mean_sentence_length_banter"
            )
            values[key].append(sum(sentences) / len(sentences))
        values[
            "subordination_rate" if register == "longform" else "subordination_rate_banter"
        ].append(sub_hits / turns)
        values[
            "ic_differentiation_cues" if register == "longform" else "ic_cues_banter"
        ].append(ic_hits / turns)
        values["_turns"].append(float(turns))
        values["_tokens"].append(float(len(tokens)))
        values["_days"].append(1.0)
    return values


def compute_cognitive_indicators(
    session: Session, corpus_id: str, snapshot_id: str, run_id: str
) -> int:
    session.execute(
        delete(LabCognitiveIndicator).where(
            LabCognitiveIndicator.corpus_id == corpus_id,
            LabCognitiveIndicator.snapshot_id == snapshot_id,
            LabCognitiveIndicator.run_id == run_id,
        )
    )
    scan = scan_lab_rows(session, corpus_id, snapshot_id)
    by_person: dict[str, list[LabScanRow]] = defaultdict(list)
    for row in scan:
        if row.sender_id is None or row.forwarded:
            continue
        if row.sender_id in suppressed_participant_ids(session, corpus_id, snapshot_id):
            continue
        by_person[row.sender_id].append(row)
    edge_counts = _reviewed_argument_edges(session, corpus_id, snapshot_id)
    written = 0
    for participant_id in sorted(by_person):
        rows = by_person[participant_id]
        longform_turns = sum(
            1 for row in rows if not _is_banter(row.own, len(tokenize(row.own)))
        )
        for register in ("longform", "banter"):
            day_values = _day_indicator_values(rows, register)
            turns = int(sum(day_values.get("_turns", [])))
            tokens = int(sum(day_values.get("_tokens", [])))
            days = int(sum(day_values.get("_days", [])))
            indicator_keys = [
                key for key in sorted(day_values) if not key.startswith("_")
            ]
            if register == "banter":
                # Banter never receives a cognitive score.
                session.add(
                    LabCognitiveIndicator(
                        id=profile_new_id(),
                        corpus_id=corpus_id,
                        run_id=run_id,
                        snapshot_id=snapshot_id,
                        participant_id=participant_id,
                        register="banter",
                        indicator_key="register_notice",
                        value=None,
                        boot_low=None,
                        boot_high=None,
                        days=days,
                        turns=turns,
                        tokens=tokens,
                        coverage=None,
                        state="shown",
                        evidence=_caveat_blob(),
                    )
                )
                written += 1
                continue
            if not indicator_keys:
                session.add(
                    LabCognitiveIndicator(
                        id=profile_new_id(),
                        corpus_id=corpus_id,
                        run_id=run_id,
                        snapshot_id=snapshot_id,
                        participant_id=participant_id,
                        register="longform",
                        indicator_key="mtld_longform",
                        value=None,
                        boot_low=None,
                        boot_high=None,
                        days=days,
                        turns=turns,
                        tokens=tokens,
                        coverage=0.0,
                        state="little_data",
                        evidence=_caveat_blob(),
                    )
                )
                written += 1
            for indicator_key in indicator_keys:
                series = day_values[indicator_key]
                seed = seed_bytes(run_id, participant_id, register, indicator_key)
                point, low, high = bootstrap_interval(series, seed=seed)
                state = "shown" if days >= 3 and point is not None else "little_data"
                session.add(
                    LabCognitiveIndicator(
                        id=profile_new_id(),
                        corpus_id=corpus_id,
                        run_id=run_id,
                        snapshot_id=snapshot_id,
                        participant_id=participant_id,
                        register=register,
                        indicator_key=indicator_key,
                        value=finite_or_none(point),
                        boot_low=finite_or_none(low),
                        boot_high=finite_or_none(high),
                        days=days,
                        turns=turns,
                        tokens=tokens,
                        coverage=(longform_turns / max(len(rows), 1)),
                        state=state,
                        evidence=_caveat_blob(),
                    )
                )
                written += 1
        edges = float(edge_counts.get(participant_id, 0))
        density = edges / max(longform_turns, 1)
        state = "shown" if edges > 0 else "unavailable"
        session.add(
            LabCognitiveIndicator(
                id=profile_new_id(),
                corpus_id=corpus_id,
                run_id=run_id,
                snapshot_id=snapshot_id,
                participant_id=participant_id,
                register="longform",
                indicator_key="argument_edge_density",
                value=finite_or_none(density if edge_counts else None),
                boot_low=None,
                boot_high=None,
                days=len({row.sent_at.date() for row in rows}),
                turns=longform_turns,
                tokens=sum(len(tokenize(row.own)) for row in rows),
                coverage=1.0 if edges > 0 else 0.0,
                state=state,
                evidence={
                    **_caveat_blob(),
                    "reviewed_edges": int(edges),
                    "graph_present": edges > 0,
                },
            )
        )
        written += 1
    session.flush()
    return written


def read_cognitive_indicators(
    session: Session, corpus_id: str, snapshot_id: str, run_id: str, participant_id: str
) -> list[dict[str, Any]]:
    rows = session.execute(
        select(LabCognitiveIndicator)
        .where(
            LabCognitiveIndicator.corpus_id == corpus_id,
            LabCognitiveIndicator.snapshot_id == snapshot_id,
            LabCognitiveIndicator.run_id == run_id,
            LabCognitiveIndicator.participant_id == participant_id,
        )
        .order_by(
            LabCognitiveIndicator.register.asc(),
            LabCognitiveIndicator.indicator_key.asc(),
        )
    ).scalars()
    payload = []
    for row in rows:
        item = {
            "id": row.id,
            "participant_id": row.participant_id,
            "register": row.register,
            "indicator_key": row.indicator_key,
            "value": row.value,
            "boot_low": row.boot_low,
            "boot_high": row.boot_high,
            "days": row.days,
            "turns": row.turns,
            "tokens": row.tokens,
            "coverage": row.coverage,
            "state": row.state,
            "caveats": row.evidence or _caveat_blob(),
        }
        payload.append(sanitize_lab_payload(item))
    return payload
