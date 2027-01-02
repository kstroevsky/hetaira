"""Culture-memory run orchestration and snapshot-scoped readers."""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..models import (
    CorpusSnapshot,
    CultureItsResult,
    CultureLoreMoment,
    CultureNormEvent,
    CulturePhraseLineage,
)
from .lineages import (
    compute_phrase_lineages,
    hidden_person_ids,
    live_participant_ids,
    person_visible,
    scan_snapshot_rows,
)
from .lore import compute_lore_moments
from .norms_its import compute_its_for_event, compute_norm_its, visible_speakers

RULES_VERSION = "culture-memory@0.1.0"


class CultureNotFoundError(LookupError):
    """Missing or foreign corpus or snapshot."""


def _require_snapshot(session: Session, corpus_id: str, snapshot_id: str) -> CorpusSnapshot:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        raise CultureNotFoundError("snapshot_not_found")
    return snapshot


def _clear_snapshot(session: Session, corpus_id: str, snapshot_id: str) -> None:
    event_ids = list(
        session.scalars(
            select(CultureNormEvent.id).where(
                CultureNormEvent.corpus_id == corpus_id,
                CultureNormEvent.snapshot_id == snapshot_id,
            )
        )
    )
    if event_ids:
        session.execute(
            delete(CultureItsResult).where(
                CultureItsResult.corpus_id == corpus_id,
                CultureItsResult.snapshot_id == snapshot_id,
                CultureItsResult.event_id.in_(event_ids),
            )
        )
    session.execute(
        delete(CultureNormEvent).where(
            CultureNormEvent.corpus_id == corpus_id,
            CultureNormEvent.snapshot_id == snapshot_id,
        )
    )
    session.execute(
        delete(CultureLoreMoment).where(
            CultureLoreMoment.corpus_id == corpus_id,
            CultureLoreMoment.snapshot_id == snapshot_id,
        )
    )
    session.execute(
        delete(CulturePhraseLineage).where(
            CulturePhraseLineage.corpus_id == corpus_id,
            CulturePhraseLineage.snapshot_id == snapshot_id,
        )
    )


def run_culture_memory(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    declared_events: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    _require_snapshot(session, corpus_id, snapshot_id)
    _clear_snapshot(session, corpus_id, snapshot_id)
    rows = scan_snapshot_rows(session, corpus_id, snapshot_id)
    lineages = compute_phrase_lineages(session, corpus_id, snapshot_id, rows=rows)
    lore = compute_lore_moments(session, corpus_id, snapshot_id, rows=rows)
    events, its_rows = compute_norm_its(
        session, corpus_id, snapshot_id, declared_events=declared_events, rows=rows
    )
    for card in lineages:
        session.add(
            CulturePhraseLineage(
                corpus_id=corpus_id,
                snapshot_id=snapshot_id,
                phrase_key=card["phrase_key"],
                variant_keys=card["variant_keys"],
                origin_message_id=card["origin_message_id"],
                origin_revision_id=card["origin_revision_id"],
                origin_span_start=card["origin_span_start"],
                origin_span_end=card["origin_span_end"],
                origin_participant_id=card["origin_participant_id"],
                state_lifecycle=card["state_lifecycle"],
                peak_day=card["peak_day"],
                evidence=card["evidence"],
            )
        )
    for card in lore:
        session.add(
            CultureLoreMoment(
                corpus_id=corpus_id,
                snapshot_id=snapshot_id,
                message_id=card["message_id"],
                revision_id=card["revision_id"],
                talk_id=card["talk_id"],
                lore_score=card["lore_score"],
                backref_count=card["backref_count"],
                state=card["state"],
                evidence=card["evidence"],
            )
        )
    stored_events: list[CultureNormEvent] = []
    for card in events:
        row = CultureNormEvent(
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            talk_id=card["talk_id"],
            t0_day=card["t0_day"],
            pattern_hits=card["pattern_hits"],
            speaker_count=card["speaker_count"],
            behaviour_key=card["behaviour_key"],
            state=card["state"],
        )
        session.add(row)
        stored_events.append(row)
    session.flush()
    by_key = {(row.talk_id, row.behaviour_key): row for row in stored_events}
    for payload in its_rows:
        event = by_key.get((payload["talk_id"], payload["behaviour_key"]))
        if event is None:
            continue
        session.add(
            CultureItsResult(
                corpus_id=corpus_id,
                snapshot_id=snapshot_id,
                event_id=event.id,
                beta_level=payload["beta_level"],
                beta_slope=payload["beta_slope"],
                low=payload["low"],
                high=payload["high"],
                placebo_p=payload["placebo_p"],
                kitagawa_within=payload["kitagawa_within"],
                kitagawa_mix=payload["kitagawa_mix"],
                manski_low=payload["manski_low"],
                manski_high=payload["manski_high"],
                matched_cohort_delta=payload["matched_cohort_delta"],
                state=payload["state"],
            )
        )
    session.flush()
    return {
        "corpus_id": corpus_id,
        "snapshot_id": snapshot_id,
        "rules_version": RULES_VERSION,
        "lineage_count": len(lineages),
        "lore_count": len(lore),
        "event_count": len(events),
        "its_count": len(its_rows),
    }


def list_phrase_lineages(
    session: Session, corpus_id: str, snapshot_id: str
) -> list[dict[str, Any]]:
    _require_snapshot(session, corpus_id, snapshot_id)
    hidden = hidden_person_ids(session, corpus_id)
    live = live_participant_ids(session, corpus_id)
    rows = session.scalars(
        select(CulturePhraseLineage)
        .where(
            CulturePhraseLineage.corpus_id == corpus_id,
            CulturePhraseLineage.snapshot_id == snapshot_id,
        )
        .order_by(CulturePhraseLineage.phrase_key, CulturePhraseLineage.id)
    )
    output = []
    for row in rows:
        evidence = dict(row.evidence or {})
        adopters = [
            person
            for person in evidence.get("adopters") or []
            if person_visible(person, hidden, live)
        ]
        origin = row.origin_participant_id
        if origin is not None and not person_visible(origin, hidden, live):
            origin = None
        evidence["adopters"] = adopters
        evidence["adopter_count"] = len(adopters)
        if "n_adopters" in evidence:
            evidence["n_adopters"] = len(adopters)
        for key in ("first_adopters", "adopter_ids"):
            values = evidence.get(key)
            if isinstance(values, list):
                evidence[key] = [
                    person
                    for person in values
                    if person_visible(person, hidden, live)
                ]
        output.append(
            {
                "id": row.id,
                "phrase_key": row.phrase_key,
                "variant_keys": list(row.variant_keys or []),
                "origin_message_id": row.origin_message_id,
                "origin_revision_id": row.origin_revision_id,
                "origin_span_start": row.origin_span_start,
                "origin_span_end": row.origin_span_end,
                "origin_participant_id": origin,
                "state_lifecycle": row.state_lifecycle,
                "peak_day": row.peak_day,
                "evidence": evidence,
            }
        )
    return output


def list_lore_moments(session: Session, corpus_id: str, snapshot_id: str) -> list[dict[str, Any]]:
    _require_snapshot(session, corpus_id, snapshot_id)
    rows = session.scalars(
        select(CultureLoreMoment)
        .where(
            CultureLoreMoment.corpus_id == corpus_id,
            CultureLoreMoment.snapshot_id == snapshot_id,
        )
        .order_by(CultureLoreMoment.message_id, CultureLoreMoment.id)
    )
    output = []
    for row in rows:
        evidence = dict(row.evidence or {})
        evidence.pop("origin_participant_id", None)
        output.append(
            {
                "id": row.id,
                "message_id": row.message_id,
                "revision_id": row.revision_id,
                "talk_id": row.talk_id,
                "lore_score": row.lore_score,
                "backref_count": row.backref_count,
                "state": row.state,
                "evidence": evidence,
            }
        )
    return output


def list_norm_events(session: Session, corpus_id: str, snapshot_id: str) -> list[dict[str, Any]]:
    _require_snapshot(session, corpus_id, snapshot_id)
    hidden = hidden_person_ids(session, corpus_id)
    live = live_participant_ids(session, corpus_id)
    scan = scan_snapshot_rows(session, corpus_id, snapshot_id)
    events = list(
        session.scalars(
            select(CultureNormEvent)
            .where(
                CultureNormEvent.corpus_id == corpus_id,
                CultureNormEvent.snapshot_id == snapshot_id,
            )
            .order_by(CultureNormEvent.t0_day, CultureNormEvent.talk_id, CultureNormEvent.id)
        )
    )
    its_by_event = {
        row.event_id: row
        for row in session.scalars(
            select(CultureItsResult).where(
                CultureItsResult.corpus_id == corpus_id,
                CultureItsResult.snapshot_id == snapshot_id,
            )
        )
    }
    event_days = {int(event.t0_day) for event in events}
    output = []
    for event in events:
        its = its_by_event.get(event.id)
        live_fit = compute_its_for_event(
            scan,
            {"t0_day": event.t0_day, "behaviour_key": event.behaviour_key},
            other_norm_days=event_days - {int(event.t0_day)},
        )
        card: dict[str, Any] = {
            "id": event.id,
            "talk_id": event.talk_id,
            "t0_day": event.t0_day,
            "pattern_hits": event.pattern_hits,
            "speaker_count": event.speaker_count,
            "behaviour_key": event.behaviour_key,
            "state": event.state,
            "visible_speakers": visible_speakers(scan, event.talk_id, hidden, live),
            "causal_claim": False,
            "wording": "после этого разговора доля таких реплик изменилась рядом по времени",
            "competing_explanations": [
                "holiday",
                "newcomer_wave",
                "one_heavy_poster",
                "export_gap",
                "topic_shock",
            ],
        }
        if its is not None:
            card["its"] = {
                "beta_pre_slope": live_fit["beta_pre_slope"],
                "beta_level": its.beta_level,
                "beta_slope": its.beta_slope,
                "se_pre_slope": live_fit["se_pre_slope"],
                "se_level": live_fit["se_level"],
                "se_slope": live_fit["se_slope"],
                "low": its.low,
                "high": its.high,
                "low_slope": live_fit["low_slope"],
                "high_slope": live_fit["high_slope"],
                "placebo_p": its.placebo_p,
                "kitagawa_within": its.kitagawa_within,
                "kitagawa_mix": its.kitagawa_mix,
                "manski_low": its.manski_low,
                "manski_high": its.manski_high,
                "matched_cohort_delta": its.matched_cohort_delta,
                "missingness": live_fit["missingness"],
                "state": its.state,
            }
        output.append(card)
    return output
