"""Idiographic day-state networks: lag-1 Ridge VAR, GIMME-style edges, loops.

Missing days stay missing. Empty days are never filled with zero. Loops are
descriptive archive dynamics, never causal proofs or clinical diagnoses.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

import igraph as ig
import numpy as np
from sklearn.linear_model import Ridge, RidgeCV
from sqlalchemy import delete
from sqlalchemy.orm import Session

from ...models import PsychIdioDayState, PsychIdioEdge, PsychIdioLoop, new_id
from .observables import CodedTurn, SnapshotCoding, nfc

IDIO_NODES = (
    "activity",
    "late_night",
    "hedge",
    "certain",
    "humour_affil",
    "humour_self",
    "warmth",
    "dominance",
    "conflict",
    "disclose",
    "withdraw",
    "analytic",
)
IDIO_DAY_FLOOR = 80
IDIO_NODE_DAY_FLOOR = 40
IDIO_NODE_FLOOR = 8
MLVAR_PEOPLE_FLOOR = 12
MLVAR_PERSON_DAYS = 40
BETWEEN_PEOPLE_FLOOR = 20
INCLUSION_KEEP = 0.70
SPLIT_HALF_GATE = 0.60
EDGE_ABS_FLOOR = 0.08
BOOT_BLOCK = 7
BOOT_DEFAULT = 200
RIDGE_ALPHAS = np.asarray((0.05, 0.1, 0.3, 1.0, 3.0, 10.0, 30.0), dtype=float)
LOOP_CAVEAT = (
    "Это устойчивая связь дней этого человека в этом архиве. Это не доказанная причина."
)
_ANALYTIC = ("потому что", "следовательно", "поэтому", "если", "значит", "вывод")
_HUMOUR_SELF = ("смеюсь над собой", "я сам виноват", "надо мной", "я дурак", "я глуп")
_LATE_HOURS = frozenset({0, 1, 2, 3, 4, 5, 23})


def _share(count: int, n: int) -> float:
    return float(count) / float(n) if n else 0.0


def _late_night(turn: CodedTurn) -> bool:
    return int(turn.sent_at.hour) in _LATE_HOURS


def _humour_self(turn: CodedTurn) -> bool:
    text = nfc(turn.own).lower()
    return any(cue in text for cue in _HUMOUR_SELF)


def _analytic(turn: CodedTurn) -> bool:
    text = nfc(turn.own).lower()
    return any(cue in text for cue in _ANALYTIC)


def day_node_values(turns: Sequence[CodedTurn]) -> dict[str, float]:
    n = len(turns)
    if n == 0:
        raise ValueError("empty_day_has_no_state")
    return {
        "activity": float(n),
        "late_night": _share(sum(1 for turn in turns if _late_night(turn)), n),
        "hedge": _share(sum(1 for turn in turns if "hedge" in turn.acts), n),
        "certain": _share(sum(1 for turn in turns if "certain" in turn.acts), n),
        "humour_affil": _share(sum(1 for turn in turns if "humour_affiliative" in turn.acts), n),
        "humour_self": _share(sum(1 for turn in turns if _humour_self(turn)), n),
        "warmth": _share(sum(1 for turn in turns if "warm_reply" in turn.acts), n),
        "dominance": _share(sum(1 for turn in turns if "direct" in turn.acts), n),
        "conflict": _share(sum(1 for turn in turns if "conflict" in turn.acts), n),
        "disclose": _share(sum(1 for turn in turns if "disclose" in turn.acts), n),
        "withdraw": _share(sum(1 for turn in turns if "withdraw" in turn.acts), n),
        "analytic": _share(sum(1 for turn in turns if _analytic(turn)), n),
    }


def extract_day_states(coding: SnapshotCoding) -> list[dict[str, Any]]:
    """Observed day states plus explicit missing calendar gaps. Never zero-impute."""
    rows: list[dict[str, Any]] = []
    for person_id in sorted(coding.by_person):
        by_day: dict[int, list[CodedTurn]] = defaultdict(list)
        for turn in coding.by_person[person_id]:
            by_day[turn.day].append(turn)
        if not by_day:
            continue
        observed = sorted(by_day)
        first, last = observed[0], observed[-1]
        observed_set = set(observed)
        for day in range(first, last + 1):
            if day not in observed_set:
                for node_id in IDIO_NODES:
                    rows.append(
                        {
                            "participant_id": person_id,
                            "node_id": node_id,
                            "day": day,
                            "value": None,
                            "n": 0,
                            "missing": True,
                        }
                    )
                continue
            turns = by_day[day]
            values = day_node_values(turns)
            n = len(turns)
            for node_id in IDIO_NODES:
                rows.append(
                    {
                        "participant_id": person_id,
                        "node_id": node_id,
                        "day": day,
                        "value": float(values[node_id]),
                        "n": n,
                        "missing": False,
                    }
                )
    return rows


def observed_matrix(
    day_rows: Sequence[Mapping[str, Any]],
    participant_id: str,
    nodes: Sequence[str] = IDIO_NODES,
) -> tuple[np.ndarray, np.ndarray]:
    """Return (days, Z) for observed days only. Missing days are omitted."""
    by_day: dict[int, dict[str, float]] = {}
    for row in day_rows:
        if row["participant_id"] != participant_id:
            continue
        if row.get("missing") or row.get("value") is None or int(row.get("n") or 0) <= 0:
            continue
        by_day.setdefault(int(row["day"]), {})[str(row["node_id"])] = float(row["value"])
    days = sorted(day for day, values in by_day.items() if all(node in values for node in nodes))
    if not days:
        return np.zeros((0,), dtype=int), np.zeros((0, len(nodes)), dtype=float)
    matrix = np.asarray([[by_day[day][node] for node in nodes] for day in days], dtype=float)
    return np.asarray(days, dtype=int), matrix


def person_standardize(matrix: np.ndarray) -> np.ndarray:
    if matrix.size == 0:
        return matrix
    centred = matrix - np.mean(matrix, axis=0, keepdims=True)
    scale = np.std(centred, axis=0, ddof=1, keepdims=True)
    scale = np.where(scale < 1e-9, 1.0, scale)
    return centred / scale


def lag1_pairs(days: np.ndarray, matrix: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Lag-1 pairs only when calendar days are consecutive. Gaps are skipped."""
    if days.size < 2:
        width = matrix.shape[1] if matrix.ndim == 2 else 0
        empty = np.zeros((0, width), dtype=float)
        return empty, empty
    xs: list[np.ndarray] = []
    ys: list[np.ndarray] = []
    for index in range(1, days.size):
        if int(days[index]) == int(days[index - 1]) + 1:
            xs.append(matrix[index - 1])
            ys.append(matrix[index])
    if not xs:
        width = matrix.shape[1]
        empty = np.zeros((0, width), dtype=float)
        return empty, empty
    return np.vstack(xs), np.vstack(ys)


def _ridge_alpha(x: np.ndarray, y: np.ndarray) -> float:
    n = int(x.shape[0])
    if n < 4:
        return 1.0
    model = RidgeCV(alphas=RIDGE_ALPHAS, fit_intercept=True)
    model.fit(x, y)
    alpha = model.alpha_
    if isinstance(alpha, np.ndarray):
        return float(np.median(alpha))
    return float(alpha)


def fit_ridge_var(
    x: np.ndarray,
    y: np.ndarray,
    *,
    alpha: float | None = None,
) -> tuple[np.ndarray, np.ndarray, float]:
    """Fit z_t = B z_{t-1} + e with Ridge / RidgeCV. B[a, b] is b yesterday → a today."""
    k = int(x.shape[1]) if x.ndim == 2 else 0
    if x.shape[0] < 2 or k == 0:
        zeros = np.zeros((k, k), dtype=float)
        return zeros, np.zeros_like(y), 1.0
    chosen = float(alpha) if alpha is not None else _ridge_alpha(x, y)
    coef = np.zeros((k, k), dtype=float)
    intercept = np.zeros((k,), dtype=float)
    fitted = np.zeros_like(y)
    for target in range(k):
        model = Ridge(alpha=chosen, fit_intercept=True)
        model.fit(x, y[:, target])
        coef[target, :] = np.asarray(model.coef_, dtype=float)
        intercept[target] = float(model.intercept_)
        fitted[:, target] = model.predict(x)
    residual = y - fitted
    return coef, residual, chosen


def contemporaneous_pcorr(residual: np.ndarray, *, alpha: float = 1.0) -> np.ndarray:
    k = int(residual.shape[1]) if residual.ndim == 2 else 0
    if residual.shape[0] < 3 or k == 0:
        return np.zeros((k, k), dtype=float)
    cov = np.cov(residual, rowvar=False, ddof=1)
    if cov.ndim == 0:
        cov = np.asarray([[float(cov)]], dtype=float)
    ridge = cov + float(alpha) * np.eye(k)
    try:
        precision = np.linalg.inv(ridge)
    except np.linalg.LinAlgError:
        precision = np.linalg.pinv(ridge)
    pcorr = np.zeros((k, k), dtype=float)
    for i in range(k):
        for j in range(k):
            if i == j:
                continue
            denom = math.sqrt(max(precision[i, i], 1e-12) * max(precision[j, j], 1e-12))
            pcorr[i, j] = float(-precision[i, j] / denom)
    return pcorr


def _rng(seed_parts: Sequence[str]) -> np.random.Generator:
    digest = hashlib.sha256("|".join(seed_parts).encode("utf-8")).digest()
    seed = int.from_bytes(digest[:8], "little")
    return np.random.default_rng(seed)


def moving_block_inclusion(
    days: np.ndarray,
    matrix: np.ndarray,
    *,
    alpha: float,
    n_boot: int,
    seed_parts: Sequence[str],
    block: int = BOOT_BLOCK,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    k = matrix.shape[1]
    inclusion = np.zeros((k, k), dtype=float)
    low = np.zeros((k, k), dtype=float)
    high = np.zeros((k, k), dtype=float)
    x, y = lag1_pairs(days, matrix)
    if x.shape[0] < 4 or n_boot <= 0:
        return inclusion, low, high
    rng = _rng(seed_parts)
    samples = np.zeros((n_boot, k, k), dtype=float)
    n = int(days.size)
    block = max(2, min(int(block), n))
    n_blocks = int(math.ceil(n / block))
    for boot in range(n_boot):
        starts = rng.integers(0, max(n - block + 1, 1), size=n_blocks)
        picked: list[int] = []
        for start in starts:
            picked.extend(range(int(start), min(int(start) + block, n)))
        picked = picked[:n]
        boot_days = days[picked]
        boot_mat = matrix[picked]
        order = np.argsort(boot_days, kind="mergesort")
        bx, by = lag1_pairs(boot_days[order], boot_mat[order])
        if bx.shape[0] < 2:
            samples[boot] = 0.0
            continue
        coef, _, _ = fit_ridge_var(bx, by, alpha=alpha)
        samples[boot] = coef
    for i in range(k):
        for j in range(k):
            series = samples[:, i, j]
            inclusion[i, j] = float(np.mean(np.abs(series) >= EDGE_ABS_FLOOR))
            low[i, j] = float(np.quantile(series, 0.05))
            high[i, j] = float(np.quantile(series, 0.95))
    return inclusion, low, high


def split_half_stability(days: np.ndarray, matrix: np.ndarray, *, alpha: float) -> float:
    x, y = lag1_pairs(days, matrix)
    n = int(x.shape[0])
    if n < 8:
        return 0.0
    mid = n // 2
    left, _, _ = fit_ridge_var(x[:mid], y[:mid], alpha=alpha)
    right, _, _ = fit_ridge_var(x[mid:], y[mid:], alpha=alpha)
    a = left.ravel()
    b = right.ravel()
    if float(np.std(a)) < 1e-12 or float(np.std(b)) < 1e-12:
        return 0.0
    corr = float(np.corrcoef(a, b)[0, 1])
    if not math.isfinite(corr):
        return 0.0
    return (2.0 * corr) / (1.0 + corr) if corr > -0.999 else 0.0


def day_floor_state(days: np.ndarray, matrix: np.ndarray) -> str:
    n_days = int(days.size)
    if n_days < IDIO_DAY_FLOOR:
        return "little_data"
    live_nodes = 0
    for col in range(matrix.shape[1]):
        if int(np.sum(np.isfinite(matrix[:, col]))) >= IDIO_NODE_DAY_FLOOR:
            live_nodes += 1
    if live_nodes < IDIO_NODE_FLOOR:
        return "little_data"
    return "ok"


def classify_gimme_edges(
    person_b: np.ndarray,
    group_b: np.ndarray,
    *,
    abs_floor: float = EDGE_ABS_FLOOR,
) -> list[dict[str, Any]]:
    """Group-to-individual GIMME-style shared vs person-specific edges."""
    rows: list[dict[str, Any]] = []
    k = int(person_b.shape[0])
    for to_i in range(k):
        for from_j in range(k):
            person_w = float(person_b[to_i, from_j])
            group_w = float(group_b[to_i, from_j])
            person_on = abs(person_w) >= abs_floor
            group_on = abs(group_w) >= abs_floor
            if not person_on:
                continue
            if group_on:
                kind = "group"
                weight = person_w
            else:
                kind = "individual"
                weight = person_w
            rows.append(
                {
                    "network_kind": kind,
                    "from_node": IDIO_NODES[from_j],
                    "to_node": IDIO_NODES[to_i],
                    "weight": weight,
                }
            )
    return rows


def _canonical_cycle(nodes: Sequence[str]) -> tuple[str, ...]:
    cycle = list(nodes)
    if cycle and cycle[0] == cycle[-1]:
        cycle = cycle[:-1]
    if not cycle:
        return tuple()
    rotations = [tuple(cycle[i:] + cycle[:i]) for i in range(len(cycle))]
    return min(rotations)


def detect_loops(
    edges: Sequence[Mapping[str, Any]],
    *,
    days: Sequence[int],
) -> list[dict[str, Any]]:
    kept = [
        edge
        for edge in edges
        if edge.get("network_kind") in {"temporal", "group", "individual"}
        and edge.get("state") == "kept"
        and edge.get("weight") is not None
    ]
    if not kept:
        return []
    names = list(IDIO_NODES)
    index = {name: i for i, name in enumerate(names)}
    graph = ig.Graph(n=len(names), directed=True)
    weight_of: dict[tuple[str, str], float] = {}
    for edge in kept:
        src = str(edge["from_node"])
        dst = str(edge["to_node"])
        if src not in index or dst not in index:
            continue
        graph.add_edge(index[src], index[dst])
        weight_of[(src, dst)] = abs(float(edge["weight"]))
    found: dict[str, dict[str, Any]] = {}
    cycles = graph.simple_cycles()
    for cycle in cycles:
        if len(cycle) < 2 or len(cycle) > 5:
            continue
        labels = [names[i] for i in cycle]
        canon = _canonical_cycle(labels)
        if len(canon) < 2:
            continue
        strength = 1.0
        closed = list(canon) + [canon[0]]
        ok = True
        for left, right in zip(closed, closed[1:], strict=False):
            weight = weight_of.get((left, right))
            if weight is None:
                ok = False
                break
            strength *= weight
        if not ok:
            continue
        payload = json.dumps(list(canon), ensure_ascii=False, separators=(",", ":"))
        loop_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        found[loop_hash] = {
            "loop_hash": loop_hash,
            "node_cycle": list(canon),
            "strength": float(strength),
            "evidence_days": [int(day) for day in days],
            "state": "kept",
            "caveat": LOOP_CAVEAT,
        }
    return [found[key] for key in sorted(found)]


def _edge_state(
    *,
    floor: str,
    split_half: float,
    inclusion: float,
    low: float,
    high: float,
    weight: float,
) -> str:
    if floor != "ok":
        return "little_data"
    if split_half < SPLIT_HALF_GATE:
        return "unstable"
    excludes_zero = (low > 0.0 and high > 0.0) or (low < 0.0 and high < 0.0)
    if inclusion >= INCLUSION_KEEP and excludes_zero and abs(weight) >= EDGE_ABS_FLOOR:
        return "kept"
    return "dropped"


def fit_person_network(
    day_rows: Sequence[Mapping[str, Any]],
    participant_id: str,
    *,
    group_b: np.ndarray | None = None,
    n_boot: int = BOOT_DEFAULT,
    seed_parts: Sequence[str] = (),
    enforce_floors: bool = True,
) -> dict[str, Any]:
    days, raw = observed_matrix(day_rows, participant_id)
    if enforce_floors:
        floor = day_floor_state(days, raw)
    else:
        floor = "ok" if days.size >= 8 else "little_data"
    empty = {
        "participant_id": participant_id,
        "floor": floor,
        "alpha": 1.0,
        "split_half": 0.0,
        "B": np.zeros((len(IDIO_NODES), len(IDIO_NODES))),
        "edges": [],
        "loops": [],
        "days": days,
    }
    if days.size < 3:
        return empty
    z = person_standardize(raw)
    x, y = lag1_pairs(days, z)
    if x.shape[0] < 2:
        return empty
    coef, residual, alpha = fit_ridge_var(x, y)
    split_half = split_half_stability(days, z, alpha=alpha)
    inclusion, low, high = moving_block_inclusion(
        days,
        z,
        alpha=alpha,
        n_boot=n_boot if floor == "ok" or not enforce_floors else min(n_boot, 40),
        seed_parts=tuple(seed_parts) + (participant_id,),
    )
    pcorr = contemporaneous_pcorr(residual, alpha=alpha)
    edges: list[dict[str, Any]] = []
    k = len(IDIO_NODES)
    for to_i in range(k):
        for from_j in range(k):
            weight = float(coef[to_i, from_j])
            state = _edge_state(
                floor=floor,
                split_half=split_half,
                inclusion=float(inclusion[to_i, from_j]),
                low=float(low[to_i, from_j]),
                high=float(high[to_i, from_j]),
                weight=weight,
            )
            if abs(weight) < EDGE_ABS_FLOOR and state == "kept":
                state = "dropped"
            edges.append(
                {
                    "network_kind": "temporal",
                    "from_node": IDIO_NODES[from_j],
                    "to_node": IDIO_NODES[to_i],
                    "weight": weight,
                    "boot_inclusion": float(inclusion[to_i, from_j]),
                    "boot_low": float(low[to_i, from_j]),
                    "boot_high": float(high[to_i, from_j]),
                    "state": state,
                }
            )
            contemp = float(pcorr[to_i, from_j])
            if to_i != from_j and abs(contemp) >= EDGE_ABS_FLOOR:
                edges.append(
                    {
                        "network_kind": "contemp",
                        "from_node": IDIO_NODES[from_j],
                        "to_node": IDIO_NODES[to_i],
                        "weight": contemp,
                        "boot_inclusion": None,
                        "boot_low": None,
                        "boot_high": None,
                        "state": "kept" if floor == "ok" else floor,
                    }
                )
    group = group_b if group_b is not None else coef
    for row in classify_gimme_edges(coef, group):
        match = next(
            (
                edge
                for edge in edges
                if edge["network_kind"] == "temporal"
                and edge["from_node"] == row["from_node"]
                and edge["to_node"] == row["to_node"]
            ),
            None,
        )
        edges.append(
            {
                "network_kind": row["network_kind"],
                "from_node": row["from_node"],
                "to_node": row["to_node"],
                "weight": row["weight"],
                "boot_inclusion": None if match is None else match["boot_inclusion"],
                "boot_low": None if match is None else match["boot_low"],
                "boot_high": None if match is None else match["boot_high"],
                "state": "little_data" if floor != "ok" else (match["state"] if match else "kept"),
            }
        )
    loops = detect_loops(edges, days=days.tolist()) if floor == "ok" or not enforce_floors else []
    return {
        "participant_id": participant_id,
        "floor": floor,
        "alpha": alpha,
        "split_half": split_half,
        "B": coef,
        "edges": edges,
        "loops": loops,
        "days": days,
    }


def fit_group_var(
    day_rows: Sequence[Mapping[str, Any]],
    people: Sequence[str],
) -> np.ndarray:
    xs: list[np.ndarray] = []
    ys: list[np.ndarray] = []
    for person_id in people:
        days, raw = observed_matrix(day_rows, person_id)
        if days.size < 3:
            continue
        z = person_standardize(raw)
        x, y = lag1_pairs(days, z)
        if x.shape[0] == 0:
            continue
        xs.append(x)
        ys.append(y)
    k = len(IDIO_NODES)
    if not xs:
        return np.zeros((k, k), dtype=float)
    coef, _, _ = fit_ridge_var(np.vstack(xs), np.vstack(ys))
    return coef


def recover_lag_edge(
    series: np.ndarray,
    *,
    source: int,
    target: int,
) -> float:
    """Convenience recovery helper for synthetic lag-1 tests."""
    days = np.arange(series.shape[0], dtype=int)
    z = person_standardize(series)
    x, y = lag1_pairs(days, z)
    coef, _, _ = fit_ridge_var(x, y)
    return float(coef[target, source])


def replace_idio_rows(
    session: Session,
    *,
    corpus_id: str,
    snapshot_id: str,
    run_id: str,
    day_rows: Sequence[Mapping[str, Any]],
    networks: Sequence[Mapping[str, Any]],
) -> dict[str, int]:
    session.execute(
        delete(PsychIdioDayState).where(
            PsychIdioDayState.corpus_id == corpus_id,
            PsychIdioDayState.snapshot_id == snapshot_id,
        )
    )
    session.execute(
        delete(PsychIdioEdge).where(
            PsychIdioEdge.corpus_id == corpus_id,
            PsychIdioEdge.snapshot_id == snapshot_id,
        )
    )
    session.execute(
        delete(PsychIdioLoop).where(
            PsychIdioLoop.corpus_id == corpus_id,
            PsychIdioLoop.snapshot_id == snapshot_id,
        )
    )
    n_days = 0
    for row in day_rows:
        session.add(
            PsychIdioDayState(
                id=new_id(),
                corpus_id=corpus_id,
                run_id=run_id,
                snapshot_id=snapshot_id,
                participant_id=str(row["participant_id"]),
                node_id=str(row["node_id"]),
                day=int(row["day"]),
                value=None if row.get("value") is None else float(row["value"]),
                n=int(row["n"]),
                missing=bool(row["missing"]),
            )
        )
        n_days += 1
    n_edges = 0
    n_loops = 0
    for network in networks:
        person_id = str(network["participant_id"])
        for edge in network.get("edges") or []:
            session.add(
                PsychIdioEdge(
                    id=new_id(),
                    corpus_id=corpus_id,
                    run_id=run_id,
                    snapshot_id=snapshot_id,
                    participant_id=person_id,
                    network_kind=str(edge["network_kind"])[:24],
                    from_node=str(edge["from_node"])[:40],
                    to_node=str(edge["to_node"])[:40],
                    weight=None if edge.get("weight") is None else float(edge["weight"]),
                    boot_inclusion=(
                        None
                        if edge.get("boot_inclusion") is None
                        else float(edge["boot_inclusion"])
                    ),
                    boot_low=None if edge.get("boot_low") is None else float(edge["boot_low"]),
                    boot_high=None if edge.get("boot_high") is None else float(edge["boot_high"]),
                    state=str(edge["state"])[:16],
                )
            )
            n_edges += 1
        for loop in network.get("loops") or []:
            session.add(
                PsychIdioLoop(
                    id=new_id(),
                    corpus_id=corpus_id,
                    run_id=run_id,
                    snapshot_id=snapshot_id,
                    participant_id=person_id,
                    loop_hash=str(loop["loop_hash"])[:64],
                    node_cycle=list(loop["node_cycle"]),
                    strength=float(loop["strength"]),
                    evidence_days=list(loop["evidence_days"]),
                    state=str(loop["state"])[:16],
                )
            )
            n_loops += 1
    session.flush()
    return {"day_states": n_days, "edges": n_edges, "loops": n_loops}
