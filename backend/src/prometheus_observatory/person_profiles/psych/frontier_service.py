"""Wave 6 frontier psych orchestration and corpus+snapshot-scoped readers."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...excluded_people import excluded_participants
from ...models import (
    Conversation,
    CorpusSnapshot,
    Message,
    MessageRevision,
    Participant,
    PersonProfileSettings,
    PortraitTrial,
    PsychCopeAct,
    PsychFrameAct,
    PsychIdioDayState,
    PsychIdioEdge,
    PsychIdioLoop,
    PsychIpcTurn,
    PsychJohariCell,
    PsychNarrativeEpisode,
    SnapshotMessageRevision,
    new_id,
)
from .coping_framing import (
    CODING_SOURCE,
    COMPETING_COPE,
    extract_cope_acts,
    extract_frame_acts,
    replace_cope_rows,
    replace_frame_rows,
)
from .idiographic import (
    LOOP_CAVEAT,
    extract_day_states,
    fit_group_var,
    fit_person_network,
    replace_idio_rows,
)
from .ipc_turns import (
    complementarity_matrix,
    dyad_summary,
    extract_ipc_turns,
    replace_ipc_turn_rows,
)
from .johari import JOHARI_CAVEAT, compute_johari_cells, replace_johari_rows
from .narrative import extract_narrative_episodes, replace_narrative_rows, snapshot_own_spans
from .observables import code_snapshot

FRONTIER_RULES_VERSION = "psych-frontier-w6-v1"


class FrontierNotFoundError(LookupError):
    """Missing or foreign corpus, snapshot, or participant."""


def _require_snapshot(session: Session, corpus_id: str, snapshot_id: str) -> CorpusSnapshot:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        raise FrontierNotFoundError("snapshot_not_found")
    return snapshot


def _require_participant(session: Session, corpus_id: str, participant_id: str) -> Participant:
    participant = session.get(Participant, participant_id)
    if participant is None or participant.corpus_id != corpus_id:
        raise FrontierNotFoundError("participant_not_found")
    return participant


def profile_off_ids(session: Session, corpus_id: str) -> set[str]:
    rows = session.execute(
        select(PersonProfileSettings.participant_id).where(
            PersonProfileSettings.corpus_id == corpus_id,
            PersonProfileSettings.profile_off.is_(True),
        )
    ).all()
    return {row[0] for row in rows}


def reserved_ids(session: Session, corpus_id: str, snapshot_id: str) -> set[str]:
    rows = session.execute(
        select(PortraitTrial.participant_id).where(
            PortraitTrial.corpus_id == corpus_id,
            PortraitTrial.snapshot_id == snapshot_id,
            PortraitTrial.state == "reserved",
        )
    ).all()
    return {row[0] for row in rows}


def suppressed_ids(session: Session, corpus_id: str, snapshot_id: str) -> set[str]:
    blocked = set(excluded_participants(session, corpus_id))
    blocked.update(profile_off_ids(session, corpus_id))
    blocked.update(reserved_ids(session, corpus_id, snapshot_id))
    return blocked


def _blocked_reason(
    session: Session, corpus_id: str, snapshot_id: str, participant_id: str
) -> str | None:
    if participant_id in excluded_participants(session, corpus_id):
        return "excluded"
    if participant_id in profile_off_ids(session, corpus_id):
        return "profile_off"
    if participant_id in reserved_ids(session, corpus_id, snapshot_id):
        return "reserved"
    return None


def _keep_person(row: dict[str, Any], blocked: set[str], key: str = "participant_id") -> bool:
    person_id = row.get(key)
    return bool(person_id) and str(person_id) not in blocked


def run_psych_frontier(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    n_boot: int = 80,
    enforce_floors: bool = True,
) -> dict[str, Any]:
    _require_snapshot(session, corpus_id, snapshot_id)
    coding = code_snapshot(session, corpus_id, snapshot_id)
    own_spans = snapshot_own_spans(session, corpus_id, snapshot_id)
    blocked = suppressed_ids(session, corpus_id, snapshot_id)
    run_id = new_id()
    day_rows = [
        row for row in extract_day_states(coding) if _keep_person(row, blocked)
    ]
    people = sorted({str(row["participant_id"]) for row in day_rows})
    group_b = fit_group_var(day_rows, people)
    networks = [
        fit_person_network(
            day_rows,
            person_id,
            group_b=group_b,
            n_boot=n_boot,
            seed_parts=(run_id, corpus_id, snapshot_id),
            enforce_floors=enforce_floors,
        )
        for person_id in people
    ]
    idio_counts = replace_idio_rows(
        session,
        corpus_id=corpus_id,
        snapshot_id=snapshot_id,
        run_id=run_id,
        day_rows=day_rows,
        networks=networks,
    )
    narrative_rows = [
        row
        for row in extract_narrative_episodes(coding, own_spans)
        if _keep_person(row, blocked)
    ]
    cope_rows = [
        row for row in extract_cope_acts(coding, own_spans) if _keep_person(row, blocked)
    ]
    frame_rows = [
        row for row in extract_frame_acts(coding, own_spans) if _keep_person(row, blocked)
    ]
    ipc_rows = [
        row
        for row in extract_ipc_turns(coding)
        if _keep_person(row, blocked) and str(row["partner_id"]) not in blocked
    ]
    johari_rows: list[dict[str, Any]] = []
    for person_id in people:
        johari_rows.extend(
            compute_johari_cells(
                session,
                coding,
                person_id,
                blocked_speakers=blocked,
                spans_by_message=own_spans,
            )
        )
    counts = {
        **idio_counts,
        "narrative": replace_narrative_rows(
            session,
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            run_id=run_id,
            rows=narrative_rows,
        ),
        "cope": replace_cope_rows(
            session,
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            run_id=run_id,
            rows=cope_rows,
        ),
        "frame": replace_frame_rows(
            session,
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            run_id=run_id,
            rows=frame_rows,
        ),
        "johari": replace_johari_rows(
            session,
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            run_id=run_id,
            rows=johari_rows,
        ),
        "ipc_turns": replace_ipc_turn_rows(
            session,
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            run_id=run_id,
            rows=ipc_rows,
        ),
    }
    session.flush()
    return {
        "run_id": run_id,
        "corpus_id": corpus_id,
        "snapshot_id": snapshot_id,
        "rules_version": FRONTIER_RULES_VERSION,
        "coding_source": CODING_SOURCE,
        "counts": counts,
        "people": people,
        "caveat_loops": LOOP_CAVEAT,
        "caveat_johari": JOHARI_CAVEAT,
    }


def _latest_run_id(session: Session, corpus_id: str, snapshot_id: str) -> str | None:
    row = session.execute(
        select(PsychIdioDayState.run_id)
        .where(
            PsychIdioDayState.corpus_id == corpus_id,
            PsychIdioDayState.snapshot_id == snapshot_id,
        )
        .order_by(PsychIdioDayState.run_id.desc())
    ).first()
    if row is not None:
        return str(row[0])
    for model in (
        PsychNarrativeEpisode,
        PsychCopeAct,
        PsychFrameAct,
        PsychJohariCell,
        PsychIpcTurn,
    ):
        found = session.execute(
            select(model.run_id).where(
                model.corpus_id == corpus_id,
                model.snapshot_id == snapshot_id,
            )
        ).first()
        if found is not None:
            return str(found[0])
    return None


def get_idio_network(
    session: Session, corpus_id: str, snapshot_id: str, participant_id: str
) -> dict[str, Any]:
    _require_snapshot(session, corpus_id, snapshot_id)
    _require_participant(session, corpus_id, participant_id)
    reason = _blocked_reason(session, corpus_id, snapshot_id, participant_id)
    if reason is not None:
        return {"reason": reason, "items": [], "caveat": LOOP_CAVEAT}
    run_id = _latest_run_id(session, corpus_id, snapshot_id)
    if run_id is None:
        return {"reason": "no_run", "items": [], "caveat": LOOP_CAVEAT}
    days = list(
        session.execute(
            select(PsychIdioDayState)
            .where(
                PsychIdioDayState.corpus_id == corpus_id,
                PsychIdioDayState.snapshot_id == snapshot_id,
                PsychIdioDayState.run_id == run_id,
                PsychIdioDayState.participant_id == participant_id,
            )
            .order_by(PsychIdioDayState.day.asc(), PsychIdioDayState.node_id.asc())
        ).scalars()
    )
    edges = list(
        session.execute(
            select(PsychIdioEdge)
            .where(
                PsychIdioEdge.corpus_id == corpus_id,
                PsychIdioEdge.snapshot_id == snapshot_id,
                PsychIdioEdge.run_id == run_id,
                PsychIdioEdge.participant_id == participant_id,
            )
            .order_by(
                PsychIdioEdge.network_kind.asc(),
                PsychIdioEdge.from_node.asc(),
                PsychIdioEdge.to_node.asc(),
            )
        ).scalars()
    )
    loops = list(
        session.execute(
            select(PsychIdioLoop)
            .where(
                PsychIdioLoop.corpus_id == corpus_id,
                PsychIdioLoop.snapshot_id == snapshot_id,
                PsychIdioLoop.run_id == run_id,
                PsychIdioLoop.participant_id == participant_id,
            )
            .order_by(PsychIdioLoop.loop_hash.asc())
        ).scalars()
    )
    missing_zero = [
        row
        for row in days
        if row.missing and row.value is not None and float(row.value) == 0.0
    ]
    floor = "little_data"
    if edges:
        states = {edge.state for edge in edges}
        if "kept" in states:
            floor = "kept"
        elif "unstable" in states:
            floor = "unstable"
    return {
        "run_id": run_id,
        "participant_id": participant_id,
        "day_states": [
            {
                "node_id": row.node_id,
                "day": row.day,
                "value": row.value,
                "n": row.n,
                "missing": bool(row.missing),
            }
            for row in days
        ],
        "edges": [
            {
                "network_kind": row.network_kind,
                "from_node": row.from_node,
                "to_node": row.to_node,
                "weight": row.weight,
                "boot_inclusion": row.boot_inclusion,
                "state": row.state,
            }
            for row in edges
        ],
        "loops": [
            {
                "loop_hash": row.loop_hash,
                "node_cycle": row.node_cycle,
                "strength": row.strength,
                "state": row.state,
            }
            for row in loops
        ],
        "floor": floor,
        "missing_zero_imputed": bool(missing_zero),
        "caveat": LOOP_CAVEAT,
        "causal": False,
        "diagnosis": False,
    }


def get_narrative(
    session: Session, corpus_id: str, snapshot_id: str, participant_id: str
) -> dict[str, Any]:
    _require_snapshot(session, corpus_id, snapshot_id)
    _require_participant(session, corpus_id, participant_id)
    reason = _blocked_reason(session, corpus_id, snapshot_id, participant_id)
    if reason is not None:
        return {"reason": reason, "items": []}
    rows = list(
        session.execute(
            select(PsychNarrativeEpisode)
            .where(
                PsychNarrativeEpisode.corpus_id == corpus_id,
                PsychNarrativeEpisode.snapshot_id == snapshot_id,
                PsychNarrativeEpisode.participant_id == participant_id,
            )
            .order_by(
                PsychNarrativeEpisode.message_id.asc(),
                PsychNarrativeEpisode.span_start.asc(),
            )
        ).scalars()
    )
    return {
        "participant_id": participant_id,
        "items": [
            {
                "message_id": row.message_id,
                "revision_id": row.revision_id,
                "span_start": row.span_start,
                "span_end": row.span_end,
                "redemption": row.redemption,
                "contamination": row.contamination,
                "agency": row.agency,
                "communion": row.communion,
                "exploratory": row.exploratory,
                "defensive_closure": row.defensive_closure,
                "state": row.state,
            }
            for row in rows
        ],
        "trait_label": None,
    }


def get_coping(
    session: Session, corpus_id: str, snapshot_id: str, participant_id: str
) -> dict[str, Any]:
    _require_snapshot(session, corpus_id, snapshot_id)
    _require_participant(session, corpus_id, participant_id)
    reason = _blocked_reason(session, corpus_id, snapshot_id, participant_id)
    if reason is not None:
        return {
            "reason": reason,
            "items": [],
            "coding_source": CODING_SOURCE,
            "competing": list(COMPETING_COPE),
        }
    rows = list(
        session.execute(
            select(PsychCopeAct)
            .where(
                PsychCopeAct.corpus_id == corpus_id,
                PsychCopeAct.snapshot_id == snapshot_id,
                PsychCopeAct.participant_id == participant_id,
            )
            .order_by(PsychCopeAct.message_id.asc(), PsychCopeAct.span_start.asc())
        ).scalars()
    )
    return {
        "participant_id": participant_id,
        "coding_source": CODING_SOURCE,
        "competing": list(COMPETING_COPE),
        "items": [
            {
                "message_id": row.message_id,
                "revision_id": row.revision_id,
                "span_start": row.span_start,
                "span_end": row.span_end,
                "trigger_kind": row.trigger_kind,
                "family": row.family,
                "window_id": row.window_id,
                "state": row.state,
                "competing": list(COMPETING_COPE),
            }
            for row in rows
        ],
    }


def get_framing(
    session: Session, corpus_id: str, snapshot_id: str, participant_id: str
) -> dict[str, Any]:
    _require_snapshot(session, corpus_id, snapshot_id)
    _require_participant(session, corpus_id, participant_id)
    reason = _blocked_reason(session, corpus_id, snapshot_id, participant_id)
    if reason is not None:
        return {"reason": reason, "items": []}
    rows = list(
        session.execute(
            select(PsychFrameAct)
            .where(
                PsychFrameAct.corpus_id == corpus_id,
                PsychFrameAct.snapshot_id == snapshot_id,
                PsychFrameAct.participant_id == participant_id,
            )
            .order_by(PsychFrameAct.message_id.asc(), PsychFrameAct.span_start.asc())
        ).scalars()
    )
    return {
        "participant_id": participant_id,
        "items": [
            {
                "message_id": row.message_id,
                "revision_id": row.revision_id,
                "span_start": row.span_start,
                "span_end": row.span_end,
                "act_id": row.act_id,
                "family": row.family,
                "state": row.state,
            }
            for row in rows
        ],
    }


def get_johari(
    session: Session, corpus_id: str, snapshot_id: str, participant_id: str
) -> dict[str, Any]:
    _require_snapshot(session, corpus_id, snapshot_id)
    _require_participant(session, corpus_id, participant_id)
    reason = _blocked_reason(session, corpus_id, snapshot_id, participant_id)
    if reason is not None:
        return {"reason": reason, "items": [], "caveat": JOHARI_CAVEAT}
    rows = list(
        session.execute(
            select(PsychJohariCell)
            .where(
                PsychJohariCell.corpus_id == corpus_id,
                PsychJohariCell.snapshot_id == snapshot_id,
                PsychJohariCell.participant_id == participant_id,
            )
            .order_by(PsychJohariCell.construct_key.asc())
        ).scalars()
    )
    return {
        "participant_id": participant_id,
        "caveat": JOHARI_CAVEAT,
        "instrument": False,
        "items": [
            {
                "construct_key": row.construct_key,
                "stream_a": row.stream_a,
                "stream_b": row.stream_b,
                "stream_c": row.stream_c,
                "quadrant": row.quadrant,
                "competing": row.competing,
                "evidence": row.evidence,
                "state": row.state,
            }
            for row in rows
        ],
    }


def _snapshot_revisions(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    message_ids: list[str],
) -> dict[str, str]:
    ids = sorted({item for item in message_ids if item})
    if not ids:
        return {}
    rows = session.execute(
        select(SnapshotMessageRevision.message_id, SnapshotMessageRevision.revision_id)
        .join(Message, Message.id == SnapshotMessageRevision.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
        .where(
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            SnapshotMessageRevision.message_id.in_(ids),
            Conversation.corpus_id == corpus_id,
            MessageRevision.message_id == Message.id,
        )
    ).all()
    return {str(message_id): str(revision_id) for message_id, revision_id in rows}


def get_ipc_turns(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    participant_id: str,
    partner_id: str,
) -> dict[str, Any]:
    _require_snapshot(session, corpus_id, snapshot_id)
    _require_participant(session, corpus_id, participant_id)
    _require_participant(session, corpus_id, partner_id)
    for person_id in (participant_id, partner_id):
        reason = _blocked_reason(session, corpus_id, snapshot_id, person_id)
        if reason is not None:
            return {"reason": reason, "items": []}
    rows = list(
        session.execute(
            select(PsychIpcTurn)
            .where(
                PsychIpcTurn.corpus_id == corpus_id,
                PsychIpcTurn.snapshot_id == snapshot_id,
                PsychIpcTurn.participant_id == participant_id,
                PsychIpcTurn.partner_id == partner_id,
            )
            .order_by(PsychIpcTurn.message_id.asc(), PsychIpcTurn.next_message_id.asc())
        ).scalars()
    )
    revision_of = _snapshot_revisions(
        session,
        corpus_id,
        snapshot_id,
        [row.message_id for row in rows] + [row.next_message_id for row in rows],
    )
    payload = [
        {
            "message_id": row.message_id,
            "revision_id": revision_of.get(row.message_id),
            "next_message_id": row.next_message_id,
            "next_revision_id": revision_of.get(row.next_message_id),
            "agency": row.agency,
            "communion": row.communion,
            "next_agency": row.next_agency,
            "next_communion": row.next_communion,
            "comp": row.comp,
            "anti_agency": bool(row.anti_agency),
            "damp": bool(row.damp),
            "state": row.state,
        }
        for row in rows
    ]
    return {
        "participant_id": participant_id,
        "partner_id": partner_id,
        "items": payload,
        "summary": dyad_summary(payload),
        "matrix": complementarity_matrix(payload),
    }


def frontier_digest(session: Session, corpus_id: str, snapshot_id: str) -> str:
    payload: dict[str, Any] = {"corpus_id": corpus_id, "snapshot_id": snapshot_id}
    days = session.execute(
        select(
            PsychIdioDayState.participant_id,
            PsychIdioDayState.node_id,
            PsychIdioDayState.day,
            PsychIdioDayState.value,
            PsychIdioDayState.n,
            PsychIdioDayState.missing,
        ).where(
            PsychIdioDayState.corpus_id == corpus_id,
            PsychIdioDayState.snapshot_id == snapshot_id,
        )
    ).all()
    payload["days"] = sorted(
        [
            [
                row[0],
                row[1],
                int(row[2]),
                None if row[3] is None else round(float(row[3]), 8),
                int(row[4]),
                bool(row[5]),
            ]
            for row in days
        ]
    )
    edges = session.execute(
        select(
            PsychIdioEdge.participant_id,
            PsychIdioEdge.network_kind,
            PsychIdioEdge.from_node,
            PsychIdioEdge.to_node,
            PsychIdioEdge.weight,
            PsychIdioEdge.state,
        ).where(
            PsychIdioEdge.corpus_id == corpus_id,
            PsychIdioEdge.snapshot_id == snapshot_id,
        )
    ).all()
    payload["edges"] = sorted(
        [
            [
                row[0],
                row[1],
                row[2],
                row[3],
                None if row[4] is None else round(float(row[4]), 8),
                row[5],
            ]
            for row in edges
        ]
    )
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()
