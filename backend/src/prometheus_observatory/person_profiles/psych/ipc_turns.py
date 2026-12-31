"""Turn-by-turn Interpersonal Circumplex trajectories and complementarity."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from typing import Any

from sqlalchemy import delete
from sqlalchemy.orm import Session

from ...models import PsychIpcTurn, new_id
from .ipc import OCTANTS, octant_of
from .observables import CodedTurn, SnapshotCoding

IPC_TURN_FLOOR = 40
ANTI_AGENCY_CUT = 0.3
DAMP_CUT = 0.3


def _clip(value: float) -> float:
    return max(-1.0, min(1.0, float(value)))


def turn_axes(turn: CodedTurn, parent: CodedTurn | None) -> tuple[float, float]:
    agency = 0.0
    communion = 0.0
    if turn.reply_to_external_id is None:
        agency += 0.35
    if "direct" in turn.acts:
        agency += 0.40
    if "cold_reply" in turn.acts and turn.word_count >= 8:
        agency += 0.25
    if "hedge" in turn.acts and turn.is_question:
        agency -= 0.30
    if "withdraw" in turn.acts:
        agency -= 0.40
    if "thanks" in turn.acts:
        communion += 0.40
    if "repair" in turn.acts:
        communion += 0.35
    if "warm_reply" in turn.acts:
        communion += 0.30
    if parent is not None and "help_question" in parent.acts:
        communion += 0.25
    if "cold_reply" in turn.acts:
        communion -= 0.30
    if "humour_aggressive" in turn.acts:
        communion -= 0.40
    return _clip(agency), _clip(communion)


def complementarity(
    agency: float, communion: float, next_agency: float, next_communion: float
) -> dict[str, Any]:
    comp_c = 1.0 - abs(communion - next_communion) / 2.0
    comp_a = 1.0 - abs(agency + next_agency) / 2.0
    comp = (comp_c + comp_a) / 2.0
    anti = bool(agency > ANTI_AGENCY_CUT and next_agency > ANTI_AGENCY_CUT)
    damp = bool(
        abs(agency) > DAMP_CUT and abs(next_agency) < abs(agency) and next_communion >= communion
    )
    return {
        "comp": float(comp),
        "anti_agency": anti,
        "damp": damp,
    }


def _parent_index(coding: SnapshotCoding) -> dict[tuple[str, str], CodedTurn]:
    return {(turn.conversation_id, turn.external_id): turn for turn in coding.turns}


def extract_ipc_turns(coding: SnapshotCoding) -> list[dict[str, Any]]:
    parents = _parent_index(coding)
    rows: list[dict[str, Any]] = []
    for turn in coding.turns:
        if not turn.participant_id or not turn.reply_to_external_id:
            continue
        parent = parents.get((turn.conversation_id, turn.reply_to_external_id))
        if parent is None or not parent.participant_id:
            continue
        if parent.participant_id == turn.participant_id:
            continue
        agency, communion = turn_axes(parent, None)
        next_agency, next_communion = turn_axes(turn, parent)
        scores = complementarity(agency, communion, next_agency, next_communion)
        rows.append(
            {
                "participant_id": parent.participant_id,
                "partner_id": turn.participant_id,
                "message_id": parent.message_id,
                "revision_id": parent.revision_id,
                "next_message_id": turn.message_id,
                "next_revision_id": turn.revision_id,
                "talk_id": turn.talk_id,
                "agency": agency,
                "communion": communion,
                "next_agency": next_agency,
                "next_communion": next_communion,
                "comp": scores["comp"],
                "anti_agency": scores["anti_agency"],
                "damp": scores["damp"],
                "state": "kept",
            }
        )
    return rows


def complementarity_matrix(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Octant transition counts per dyad. Unresolved senders never enter."""
    import math

    counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    n = 0
    for row in rows:
        theta = math.atan2(float(row["communion"]), float(row["agency"]))
        next_theta = math.atan2(float(row["next_communion"]), float(row["next_agency"]))
        src = octant_of(theta)
        dst = octant_of(next_theta)
        counts[src][dst] += 1
        n += 1
    matrix = {
        src: {dst: int(counts[src][dst]) for dst in OCTANTS} for src in OCTANTS
    }
    return {"n": n, "octants": list(OCTANTS), "matrix": matrix}


def dyad_summary(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {"n": 0, "mean_comp": None, "p_anti": None, "p_damp": None, "state": "little_data"}
    n = len(rows)
    mean_comp = sum(float(row["comp"]) for row in rows) / n
    p_anti = sum(1 for row in rows if row["anti_agency"]) / n
    p_damp = sum(1 for row in rows if row["damp"]) / n
    state = "kept" if n >= IPC_TURN_FLOOR else "little_data"
    return {
        "n": n,
        "mean_comp": float(mean_comp),
        "p_anti": float(p_anti),
        "p_damp": float(p_damp),
        "state": state,
    }


def replace_ipc_turn_rows(
    session: Session,
    *,
    corpus_id: str,
    snapshot_id: str,
    run_id: str,
    rows: Sequence[dict[str, Any]],
) -> int:
    session.execute(
        delete(PsychIpcTurn).where(
            PsychIpcTurn.corpus_id == corpus_id,
            PsychIpcTurn.snapshot_id == snapshot_id,
        )
    )
    written = 0
    seen: set[tuple[str, str, str, str]] = set()
    for row in rows:
        key = (
            str(row["participant_id"]),
            str(row["partner_id"]),
            str(row["message_id"]),
            str(row["next_message_id"]),
        )
        if key in seen:
            continue
        seen.add(key)
        session.add(
            PsychIpcTurn(
                id=new_id(),
                corpus_id=corpus_id,
                run_id=run_id,
                snapshot_id=snapshot_id,
                participant_id=str(row["participant_id"]),
                partner_id=str(row["partner_id"]),
                message_id=str(row["message_id"]),
                next_message_id=str(row["next_message_id"]),
                agency=float(row["agency"]),
                communion=float(row["communion"]),
                next_agency=float(row["next_agency"]),
                next_communion=float(row["next_communion"]),
                comp=float(row["comp"]),
                anti_agency=bool(row["anti_agency"]),
                damp=bool(row["damp"]),
                state=str(row.get("state") or "kept")[:16],
            )
        )
        written += 1
    session.flush()
    return written
