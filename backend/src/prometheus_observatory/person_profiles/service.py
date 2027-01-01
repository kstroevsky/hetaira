"""F-1 profile run orchestration, settings, corrections, and scoped getters."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..excluded_people import excluded_participants
from ..models import (
    Conversation,
    CorpusSnapshot,
    Message,
    Participant,
    PersonCorrection,
    PersonFinding,
    PersonMeasure,
    PersonMessageFact,
    PersonProfileRun,
    PersonProfileSettings,
    PortraitTrial,
    SnapshotMessageRevision,
    new_id,
    now_utc,
)
from .gate import RULES_VERSION, default_person_measures
from .habits import FINDING_HOURS, MEASURE_HOURS, compute_habit_rows, hours_visible_for
from .message_facts import replace_message_facts
from .scan import ScanScopeError, scan_snapshot

W7_RESERVED = 20
W7_MIN_SHOWN = 3


class ProfileNotFoundError(LookupError):
    """Missing or foreign corpus, snapshot, participant, run, or finding."""


class ProfileConflictError(RuntimeError):
    """A profile run is already running for this corpus snapshot."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _identity_digest(session: Session, corpus_id: str, snapshot_id: str) -> str:
    excluded = sorted(excluded_participants(session, corpus_id))
    rows = session.execute(
        select(Message.id, SnapshotMessageRevision.revision_id, Message.sender_id)
        .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageRevision.snapshot_id)
        .where(
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            CorpusSnapshot.corpus_id == corpus_id,
            Conversation.corpus_id == corpus_id,
        )
        .order_by(Message.id, SnapshotMessageRevision.revision_id)
    ).all()
    payload = {
        "excluded": excluded,
        "senders": [
            [str(message_id), str(revision_id), None if sender_id is None else str(sender_id)]
            for message_id, revision_id, sender_id in rows
        ],
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _config_hash(
    corpus_id: str,
    snapshot_id: str,
    settings_blob: list[dict[str, Any]],
    owner_participant_id: str | None = None,
    identity_digest: str | None = None,
) -> str:
    payload = {
        "corpus_id": corpus_id,
        "snapshot_id": snapshot_id,
        "rules_version": RULES_VERSION,
        "settings": settings_blob,
        "owner_participant_id": owner_participant_id,
        "identity_digest": identity_digest,
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _require_snapshot(session: Session, corpus_id: str, snapshot_id: str) -> CorpusSnapshot:
    try:
        snapshot = session.get(CorpusSnapshot, snapshot_id)
    except Exception as exc:  # pragma: no cover - defensive
        raise ProfileNotFoundError("snapshot_not_found") from exc
    if snapshot is None or snapshot.corpus_id != corpus_id:
        raise ProfileNotFoundError("snapshot_not_found")
    return snapshot


def _require_participant(session: Session, corpus_id: str, participant_id: str) -> Participant:
    participant = session.get(Participant, participant_id)
    if participant is None or participant.corpus_id != corpus_id:
        raise ProfileNotFoundError("participant_not_found")
    return participant


def _settings_blob(session: Session, corpus_id: str) -> list[dict[str, Any]]:
    rows = session.execute(
        select(PersonProfileSettings)
        .where(PersonProfileSettings.corpus_id == corpus_id)
        .order_by(PersonProfileSettings.participant_id.asc())
    ).scalars()
    return [
        {
            "participant_id": row.participant_id,
            "profile_off": bool(row.profile_off),
            "local_portrait_llm": bool(row.local_portrait_llm),
        }
        for row in rows
    ]


def get_profile_settings(
    session: Session, corpus_id: str, participant_id: str
) -> dict[str, Any]:
    _require_participant(session, corpus_id, participant_id)
    row = session.execute(
        select(PersonProfileSettings).where(
            PersonProfileSettings.corpus_id == corpus_id,
            PersonProfileSettings.participant_id == participant_id,
        )
    ).scalar_one_or_none()
    if row is None:
        return {
            "corpus_id": corpus_id,
            "participant_id": participant_id,
            "profile_off": False,
            "local_portrait_llm": False,
        }
    return {
        "corpus_id": corpus_id,
        "participant_id": participant_id,
        "profile_off": bool(row.profile_off),
        "local_portrait_llm": bool(row.local_portrait_llm),
    }


def update_profile_settings(
    session: Session,
    corpus_id: str,
    participant_id: str,
    *,
    profile_off: bool | None = None,
    local_portrait_llm: bool | None = None,
) -> dict[str, Any]:
    _require_participant(session, corpus_id, participant_id)
    if profile_off is not None and not isinstance(profile_off, bool):
        raise ValueError("profile_off_must_be_bool")
    if local_portrait_llm is not None and not isinstance(local_portrait_llm, bool):
        raise ValueError("local_portrait_llm_must_be_bool")
    row = session.execute(
        select(PersonProfileSettings).where(
            PersonProfileSettings.corpus_id == corpus_id,
            PersonProfileSettings.participant_id == participant_id,
        )
    ).scalar_one_or_none()
    stamp = now_utc()
    if row is None:
        row = PersonProfileSettings(
            id=new_id(),
            corpus_id=corpus_id,
            participant_id=participant_id,
            profile_off=bool(profile_off) if profile_off is not None else False,
            local_portrait_llm=(
                bool(local_portrait_llm) if local_portrait_llm is not None else False
            ),
            updated_at=stamp,
        )
        session.add(row)
    else:
        if profile_off is not None:
            row.profile_off = profile_off
        if local_portrait_llm is not None:
            row.local_portrait_llm = local_portrait_llm
        row.updated_at = stamp
    session.flush()
    return get_profile_settings(session, corpus_id, participant_id)


def record_correction(
    session: Session,
    corpus_id: str,
    participant_id: str,
    *,
    kind: str,
    subject_key: str,
    action: str,
    made_by: str,
    note: str | None = None,
) -> dict[str, Any]:
    _require_participant(session, corpus_id, participant_id)
    if not kind or not subject_key or not action or not made_by:
        raise ValueError("correction_fields_required")
    if note is not None and len(note) > 500:
        raise ValueError("correction_note_too_long")
    row = PersonCorrection(
        id=new_id(),
        corpus_id=corpus_id,
        participant_id=participant_id,
        kind=kind[:40],
        subject_key=subject_key[:120],
        action=action[:16],
        note=note,
        made_by=made_by[:40],
        created_at=now_utc(),
    )
    session.add(row)
    session.flush()
    return {
        "id": row.id,
        "corpus_id": corpus_id,
        "participant_id": participant_id,
        "kind": row.kind,
        "subject_key": row.subject_key,
        "action": row.action,
        "note": row.note,
        "made_by": row.made_by,
    }


def _latest_run(
    session: Session, corpus_id: str, snapshot_id: str, *, status: str | None = None
) -> PersonProfileRun | None:
    stmt = select(PersonProfileRun).where(
        PersonProfileRun.corpus_id == corpus_id,
        PersonProfileRun.snapshot_id == snapshot_id,
    )
    if status is not None:
        stmt = stmt.where(PersonProfileRun.status == status)
    stmt = stmt.order_by(PersonProfileRun.created_at.desc(), PersonProfileRun.id.desc())
    return session.execute(stmt).scalars().first()


def _matching_fact_count(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    identity_digest: str | None = None,
) -> int:
    versions = session.execute(
        select(PersonMessageFact.rules_version)
        .where(
            PersonMessageFact.corpus_id == corpus_id,
            PersonMessageFact.snapshot_id == snapshot_id,
        )
        .distinct()
    ).all()
    if len(versions) != 1 or versions[0][0] != RULES_VERSION:
        return 0
    previous = _latest_run(session, corpus_id, snapshot_id, status="done")
    stored = None
    if previous is not None and isinstance(previous.summary, dict):
        stored = previous.summary.get("identity_digest")
    current = identity_digest or _identity_digest(session, corpus_id, snapshot_id)
    if stored != current:
        return 0
    count = session.execute(
        select(func.count())
        .select_from(PersonMessageFact)
        .where(
            PersonMessageFact.corpus_id == corpus_id,
            PersonMessageFact.snapshot_id == snapshot_id,
        )
    ).scalar_one()
    fact_pairs = {
        (str(message_id), str(revision_id))
        for message_id, revision_id in session.execute(
            select(PersonMessageFact.message_id, PersonMessageFact.revision_id).where(
                PersonMessageFact.corpus_id == corpus_id,
                PersonMessageFact.snapshot_id == snapshot_id,
            )
        )
    }
    live_pairs = {
        (str(message_id), str(revision_id))
        for message_id, revision_id, _sender_id in session.execute(
            select(Message.id, SnapshotMessageRevision.revision_id, Message.sender_id)
            .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(
                SnapshotMessageRevision.snapshot_id == snapshot_id,
                Conversation.corpus_id == corpus_id,
            )
        )
    }
    if fact_pairs != live_pairs:
        return 0
    return int(count or 0)


def w7_lottery_key(corpus_id: str, snapshot_id: str, participant_id: str) -> str:
    material = f"w7:{corpus_id}:{snapshot_id}:{participant_id}".encode()
    return hashlib.sha256(material).hexdigest()


def _shown_statement_counts(
    measures: list[dict[str, Any]], findings: list[dict[str, Any]]
) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in measures:
        if row.get("state") != "shown":
            continue
        person_id = row["participant_id"]
        counts[person_id] = counts.get(person_id, 0) + 1
    for row in findings:
        if row.get("state") != "shown":
            continue
        person_id = row["participant_id"]
        counts[person_id] = counts.get(person_id, 0) + 1
    return counts


def _reserve_portrait_trials(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    run_id: str,
    measures: list[dict[str, Any]],
    findings: list[dict[str, Any]],
    *,
    owner_participant_id: str | None = None,
) -> int:
    existing = session.execute(
        select(PortraitTrial.id).where(
            PortraitTrial.corpus_id == corpus_id,
            PortraitTrial.snapshot_id == snapshot_id,
        )
    ).first()
    if existing is not None:
        return 0
    off_ids = {
        row[0]
        for row in session.execute(
            select(PersonProfileSettings.participant_id).where(
                PersonProfileSettings.corpus_id == corpus_id,
                PersonProfileSettings.profile_off.is_(True),
            )
        ).all()
    }
    excluded = excluded_participants(session, corpus_id)
    shown = _shown_statement_counts(measures, findings)
    eligible: list[str] = []
    for (person_id,) in session.execute(
        select(Participant.id).where(Participant.corpus_id == corpus_id)
    ).all():
        if person_id in off_ids or person_id in excluded:
            continue
        if owner_participant_id is not None and person_id == owner_participant_id:
            continue
        if shown.get(person_id, 0) < W7_MIN_SHOWN:
            continue
        eligible.append(person_id)
    if len(eligible) < 2:
        return 0
    count = min(W7_RESERVED, len(eligible) // 2)
    ranked = sorted(
        eligible, key=lambda person_id: w7_lottery_key(corpus_id, snapshot_id, person_id)
    )
    reserved = 0
    for person_id in ranked[:count]:
        session.add(
            PortraitTrial(
                id=new_id(),
                corpus_id=corpus_id,
                run_id=run_id,
                snapshot_id=snapshot_id,
                participant_id=person_id,
                state="reserved",
                with_topics=False,
                candidates=None,
                chosen_id=None,
                correct=None,
            )
        )
        reserved += 1
    return reserved


def run_profile_f1(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    owner_participant_id: str | None = None,
) -> dict[str, Any]:
    _require_snapshot(session, corpus_id, snapshot_id)
    running = _latest_run(session, corpus_id, snapshot_id, status="running")
    if running is not None:
        raise ProfileConflictError("profile_run_running", "profile run already running")
    settings_blob = _settings_blob(session, corpus_id)
    identity_digest = _identity_digest(session, corpus_id, snapshot_id)
    config_hash = _config_hash(
        corpus_id, snapshot_id, settings_blob, owner_participant_id, identity_digest
    )
    existing = _latest_run(session, corpus_id, snapshot_id, status="done")
    if existing is not None and existing.config_hash == config_hash:
        return _run_payload(existing)

    previous_done_id = existing.id if existing is not None else None
    run = PersonProfileRun(
        id=new_id(),
        corpus_id=corpus_id,
        snapshot_id=snapshot_id,
        rules_version=RULES_VERSION,
        config_hash=config_hash,
        status="running",
        finished_at=None,
        error_code=None,
        summary=None,
        created_at=now_utc(),
    )
    session.add(run)
    session.flush()
    try:
        with session.begin_nested():
            scan = scan_snapshot(session, corpus_id, snapshot_id)
            reused = _matching_fact_count(
                session, corpus_id, snapshot_id, identity_digest=identity_digest
            )
            fact_count = reused if reused else replace_message_facts(session, scan)
            measures, findings = compute_habit_rows(session, scan, run_id=run.id)
            for row in measures:
                session.add(PersonMeasure(id=new_id(), **row))
            for row in findings:
                session.add(PersonFinding(id=new_id(), **row))
            reserved = _reserve_portrait_trials(
                session,
                corpus_id,
                snapshot_id,
                run.id,
                measures,
                findings,
                owner_participant_id=owner_participant_id,
            )
            if previous_done_id is not None:
                session.execute(
                    delete(PersonMeasure).where(
                        PersonMeasure.corpus_id == corpus_id,
                        PersonMeasure.run_id == previous_done_id,
                    )
                )
                session.execute(
                    delete(PersonFinding).where(
                        PersonFinding.corpus_id == corpus_id,
                        PersonFinding.run_id == previous_done_id,
                    )
                )
            run.status = "done"
            run.finished_at = now_utc()
            run.summary = {
                "facts": fact_count,
                "measures": len(measures),
                "findings": len(findings),
                "html_without_spans": scan.html_without_spans,
                "fact_tracks_off": scan.fact_tracks_off,
                "rules_version": RULES_VERSION,
                "portrait_trials_reserved": reserved,
                "identity_digest": identity_digest,
            }
            session.flush()
        return _run_payload(run)
    except ScanScopeError as exc:
        run.status = "failed"
        run.error_code = "scope"
        run.finished_at = now_utc()
        session.flush()
        raise ProfileNotFoundError("snapshot_not_found") from exc
    except Exception:
        run.status = "failed"
        run.error_code = "failed"
        run.finished_at = now_utc()
        session.flush()
        raise


def _run_payload(run: PersonProfileRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "corpus_id": run.corpus_id,
        "snapshot_id": run.snapshot_id,
        "rules_version": run.rules_version,
        "config_hash": run.config_hash,
        "status": run.status,
        "summary": run.summary,
    }


def _measure_dict(row: PersonMeasure) -> dict[str, Any]:
    return {
        "participant_id": row.participant_id,
        "measure": row.measure,
        "period": row.period,
        "value": row.value,
        "low": row.low,
        "high": row.high,
        "cases": row.cases,
        "days": row.days,
        "reliability": row.reliability,
        "state": row.state,
        "word": row.word,
        "group_median": row.group_median,
        "group_q1": row.group_q1,
        "group_q3": row.group_q3,
        "group_people": row.group_people,
        "differs": row.differs,
        "evidence": row.evidence,
        "counter": row.counter,
    }


def _latest_corrections(
    session: Session, corpus_id: str, participant_id: str
) -> dict[tuple[str, str], PersonCorrection]:
    rows = session.execute(
        select(PersonCorrection)
        .where(
            PersonCorrection.corpus_id == corpus_id,
            PersonCorrection.participant_id == participant_id,
        )
        .order_by(PersonCorrection.created_at.asc(), PersonCorrection.id.asc())
    ).scalars()
    latest: dict[tuple[str, str], PersonCorrection] = {}
    for row in rows:
        latest[(row.kind, row.subject_key)] = row
    return latest


def _apply_corrections(
    measures: list[dict[str, Any]],
    findings: list[dict[str, Any]],
    corrections: dict[tuple[str, str], PersonCorrection],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    kept_measures: list[dict[str, Any]] = []
    for row in measures:
        correction = corrections.get(("measure", row["measure"])) or corrections.get(
            ("measures", row["measure"])
        )
        if correction is None:
            kept_measures.append(row)
            continue
        if correction.action in {"hide", "dismiss"}:
            continue
        updated = dict(row)
        if correction.action == "note" and correction.note:
            updated["note"] = correction.note
        kept_measures.append(updated)
    kept_findings: list[dict[str, Any]] = []
    for row in findings:
        correction = (
            corrections.get((row["kind"], row["subject_key"]))
            or corrections.get(("finding", row["subject_key"]))
            or corrections.get(("finding", row["kind"]))
        )
        if correction is None:
            kept_findings.append(row)
            continue
        if correction.action in {"hide", "dismiss"}:
            continue
        updated = dict(row)
        if correction.action == "note" and correction.note:
            payload = dict(updated.get("payload") or {})
            payload["note"] = correction.note
            updated["payload"] = payload
        kept_findings.append(updated)
    return kept_measures, kept_findings


def _hide_hours(
    measures: list[dict[str, Any]], findings: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    hidden_measures: list[dict[str, Any]] = []
    for row in measures:
        if row["measure"] != MEASURE_HOURS:
            hidden_measures.append(row)
            continue
        updated = dict(row)
        updated["state"] = "off"
        updated["value"] = None
        updated["low"] = None
        updated["high"] = None
        hidden_measures.append(updated)
    hidden_findings: list[dict[str, Any]] = []
    for row in findings:
        if row["kind"] != FINDING_HOURS:
            hidden_findings.append(row)
            continue
        payload = dict(row.get("payload") or {})
        payload.pop("hour_histogram", None)
        payload.pop("peak_hours", None)
        payload["hours_visible"] = False
        updated = dict(row)
        updated["payload"] = payload
        updated["state"] = "off"
        hidden_findings.append(updated)
    return hidden_measures, hidden_findings


def _reserved_participant_ids(
    session: Session, corpus_id: str, snapshot_id: str
) -> set[str]:
    rows = session.execute(
        select(PortraitTrial.participant_id).where(
            PortraitTrial.corpus_id == corpus_id,
            PortraitTrial.snapshot_id == snapshot_id,
            PortraitTrial.state == "reserved",
        )
    ).all()
    return {row[0] for row in rows}


def get_person_profile(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    participant_id: str,
    *,
    compare_with: str | None = None,
) -> dict[str, Any]:
    _require_snapshot(session, corpus_id, snapshot_id)
    _require_participant(session, corpus_id, participant_id)
    requested = [participant_id]
    compare_off = False
    if compare_with is not None:
        _require_participant(session, corpus_id, compare_with)
        requested.append(compare_with)
        compare_off = bool(get_profile_settings(session, corpus_id, compare_with)["profile_off"])
        compare_excluded = compare_with in excluded_participants(session, corpus_id)
        if compare_excluded:
            compare_off = True
    if len(requested) > 2:
        raise ValueError("default_routes_return_at_most_two_people")
    settings = get_profile_settings(session, corpus_id, participant_id)
    excluded = excluded_participants(session, corpus_id)
    run = _latest_run(session, corpus_id, snapshot_id, status="done")
    if run is None:
        raise ProfileNotFoundError("profile_run_not_found")
    fact_count = session.execute(
        select(PersonMessageFact.message_id).where(
            PersonMessageFact.corpus_id == corpus_id,
            PersonMessageFact.snapshot_id == snapshot_id,
        )
    ).all()
    if participant_id in excluded:
        payload = {
            "corpus_id": corpus_id,
            "snapshot_id": snapshot_id,
            "participant_id": participant_id,
            "run_id": run.id,
            "profile_off": False,
            "measures": [],
            "findings": [],
            "facts": len(fact_count),
            "reason": "excluded",
        }
        if compare_with is not None:
            payload["compare_with"] = compare_with
            payload["compare_profile_off"] = compare_off
            payload["compare_excluded"] = compare_with in excluded
        return payload
    if settings["profile_off"]:
        return {
            "corpus_id": corpus_id,
            "snapshot_id": snapshot_id,
            "participant_id": participant_id,
            "run_id": run.id,
            "profile_off": True,
            "measures": [],
            "findings": [],
            "facts": len(fact_count),
            "reason": "profile_off",
        }
    reserved_ids = _reserved_participant_ids(session, corpus_id, snapshot_id)
    if participant_id in reserved_ids:
        payload = {
            "corpus_id": corpus_id,
            "snapshot_id": snapshot_id,
            "participant_id": participant_id,
            "run_id": run.id,
            "profile_off": False,
            "state": "reserved",
            "measures": [],
            "findings": [],
            "facts": len(fact_count),
            "reason": "reserved",
        }
        if compare_with is not None:
            payload["compare_with"] = compare_with
            payload["compare_profile_off"] = compare_off
            payload["compare_reserved"] = compare_with in reserved_ids
        return payload
    compare_reserved = compare_with is not None and compare_with in reserved_ids
    visible_ids = [participant_id]
    if compare_with is not None and not compare_off and not compare_reserved:
        visible_ids.append(compare_with)
    rows = list(
        session.execute(
            select(PersonMeasure).where(
                PersonMeasure.corpus_id == corpus_id,
                PersonMeasure.snapshot_id == snapshot_id,
                PersonMeasure.run_id == run.id,
                PersonMeasure.participant_id.in_(visible_ids),
            )
        ).scalars()
    )
    grouped: dict[str, list[dict[str, Any]]] = {pid: [] for pid in requested}
    for row in rows:
        grouped.setdefault(row.participant_id, []).append(_measure_dict(row))
    measures = list(default_person_measures(grouped, requested))
    findings = [
        {
            "id": item.id,
            "participant_id": item.participant_id,
            "kind": item.kind,
            "subject_key": item.subject_key,
            "payload": item.payload,
            "state": item.state,
            "evidence": item.evidence,
            "counter": item.counter,
        }
        for item in session.execute(
            select(PersonFinding)
            .where(
                PersonFinding.corpus_id == corpus_id,
                PersonFinding.snapshot_id == snapshot_id,
                PersonFinding.run_id == run.id,
                PersonFinding.participant_id == participant_id,
            )
            .order_by(PersonFinding.kind.asc(), PersonFinding.subject_key.asc())
        ).scalars()
    ]
    primary_measures = [row for row in measures if row["participant_id"] == participant_id]
    compare_measures = [
        row
        for row in measures
        if compare_with is not None and row["participant_id"] == compare_with
    ]
    primary_measures, findings = _apply_corrections(
        primary_measures, findings, _latest_corrections(session, corpus_id, participant_id)
    )
    if compare_with is not None and not compare_off and not compare_reserved:
        compare_measures, _unused = _apply_corrections(
            compare_measures,
            [],
            _latest_corrections(session, corpus_id, compare_with),
        )
    else:
        compare_measures = []
    measures = primary_measures + compare_measures
    if not hours_visible_for(session, corpus_id):
        measures, findings = _hide_hours(measures, findings)
    payload = {
        "corpus_id": corpus_id,
        "snapshot_id": snapshot_id,
        "participant_id": participant_id,
        "run_id": run.id,
        "profile_off": False,
        "measures": measures,
        "findings": findings,
        "facts": len(fact_count),
    }
    if compare_with is not None:
        payload["compare_with"] = compare_with
        payload["compare_profile_off"] = compare_off
        payload["compare_reserved"] = compare_reserved
        payload["compare_excluded"] = compare_with in excluded
    return payload


def latest_run(session: Session, corpus_id: str, snapshot_id: str) -> dict[str, Any]:
    _require_snapshot(session, corpus_id, snapshot_id)
    run = _latest_run(session, corpus_id, snapshot_id)
    if run is None:
        raise ProfileNotFoundError("profile_run_not_found")
    return _run_payload(run)
