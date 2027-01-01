"""Step 5 optional local-only model lane. Default off. OWN-07 required.

Guesses exist only for calibrated aggregate quantification. A single message
never receives a printed badge (FORM-01 / MODEL-03).
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Protocol
from urllib.parse import urlparse

import httpx
import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..model_gateway import (
    EvidenceBundle,
    EvidenceItem,
    LocalOpenAICompatibleAdapter,
    ModelPolicy,
    StructuredResult,
)
from ..models import (
    AnalyticalArtifact,
    Annotation,
    AnnotationSet,
    AnnotationUnit,
    Conversation,
    CorpusSnapshot,
    GoldJudgmentAnnotation,
    GoldTaskJudgment,
    Message,
    MessageRevision,
    SnapshotMessageRevision,
    new_id,
)
from ..ontology import PrivacyPolicy
from .quantify import form18_adjusted_prevalence, single_message_badge

DEFAULT_ABSTAIN_THRESHOLD = 0.70
CONTEXT_VERSION = "ctx-tone-v1"
LANE_DEFAULT_OFF = True
CENSUS_PROTOCOL = "single_reader_census_v1"
MODEL05_MIN_FOLD = 8
MODEL05_RANGE_REDUCTION = 15.0
MODEL05_ERROR_GAP_PP = 10.0
TONE_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "label": {"type": "string"},
        "probability": {"type": "number"},
    },
    "required": ["label", "probability"],
}


class ToneGateway(Protocol):
    def generate_structured(
        self,
        task: str,
        bundle: EvidenceBundle,
        output_schema: dict[str, Any],
        policy: ModelPolicy,
    ) -> StructuredResult: ...


class ModelLaneDisabled(RuntimeError):
    """Raised when the lane is asked to write while OWN-07 is off."""


class ModelLaneUnavailable(RuntimeError):
    """Raised when the loopback model cannot be reached."""


class OfflineMockGateway:
    """Deterministic LOCAL_ONLY mock. Never opens a socket."""

    def __init__(self, *, seed: str = "tone-mock", model_id: str = "offline-mock") -> None:
        self.seed = seed
        self.model_id = model_id

    def generate_structured(
        self,
        task: str,
        bundle: EvidenceBundle,
        output_schema: dict[str, Any],
        policy: ModelPolicy,
    ) -> StructuredResult:
        del task, output_schema, policy
        text = bundle.items[0].text if bundle.items else ""
        guess = mock_raw_guess(text, seed=self.seed)
        return StructuredResult(
            value={"label": guess["label"], "probability": guess["raw_probability"]},
            provider="offline-mock",
            model=self.model_id,
            latency_ms=0,
            raw_response="{}",
            request_hash=bundle.request_hash(),
        )


def assert_loopback_endpoint(url: str) -> None:
    """Refuse any non-loopback endpoint. Matches ``model_gateway`` local adapters."""
    parsed = urlparse(url)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "::1"}:
        raise ValueError(
            "local model URL must use http and literal loopback 127.0.0.1 or [::1]"
        )
    if parsed.username or parsed.password:
        raise ValueError("credentials are not permitted in local model URLs")


def refuse_weight_download(model_id: str) -> None:
    lowered = model_id.casefold()
    if any(token in lowered for token in ("http://", "https://", "huggingface", "hf.co")):
        raise ValueError("model lane refuses weight downloads and remote model ids")


def lane_status(*, own_07_enabled: bool = False) -> dict[str, Any]:
    enabled = bool(own_07_enabled)
    return {
        "enabled": enabled,
        "default_off": True,
        "own_07_required": True,
        "tables_written": False if not enabled else None,
        "remote_egress": False,
        "weight_downloads": False,
    }


def _require_gate(own_07_enabled: bool) -> None:
    if not own_07_enabled:
        raise ModelLaneDisabled("OWN-07 written gate is required; model lane stays off")


def mock_raw_guess(text: str, *, seed: str = "tone-mock") -> dict[str, Any]:
    """Deterministic offline mock. No network, no weights."""
    digest = hashlib.sha256(f"{seed}:{text}".encode()).hexdigest()
    raw = int(digest[:8], 16) / 0xFFFFFFFF
    label = "marked" if raw >= 0.5 else "unmarked"
    confidence = abs(raw - 0.5) * 2.0
    return {
        "label": label,
        "raw_probability": raw,
        "raw_confidence": confidence,
        "provider": "offline-mock",
        "context_version": CONTEXT_VERSION,
    }


def _logit(probability: float) -> float:
    clipped = min(1.0 - 1e-6, max(1e-6, probability))
    return math.log(clipped / (1.0 - clipped))


def _sigmoid(value: float) -> float:
    if value >= 0:
        exp = math.exp(-value)
        return 1.0 / (1.0 + exp)
    exp = math.exp(value)
    return exp / (1.0 + exp)


def fit_temperature(census_rows: list[dict[str, Any]]) -> float:
    """Temperature scaling on owner census readings only."""
    if not census_rows:
        raise ValueError("calibration uses census ids only")
    best_t = 1.0
    best_nll = float("inf")
    for step in range(5, 51):
        temperature = step / 10.0
        nll = 0.0
        for row in census_rows:
            if "census_id" not in row:
                raise ValueError("calibration uses census ids only")
            probability = float(row["raw_probability"])
            label = 1.0 if row["label"] in {1, "marked"} else 0.0
            calibrated = _sigmoid(_logit(probability) / temperature)
            calibrated = min(1.0 - 1e-9, max(1e-9, calibrated))
            nll += -(label * math.log(calibrated) + (1.0 - label) * math.log(1.0 - calibrated))
        if nll < best_nll:
            best_nll = nll
            best_t = temperature
    return best_t


def apply_temperature(probability: float, temperature: float) -> float:
    if temperature <= 0:
        raise ValueError("temperature must be positive")
    return _sigmoid(_logit(probability) / temperature)


def fit_platt(census_rows: list[dict[str, Any]]) -> tuple[float, float]:
    """Two-parameter Platt scaling on census readings only."""
    if not census_rows:
        raise ValueError("calibration uses census ids only")
    a = 1.0
    b = 0.0
    rate = 0.15
    for _ in range(80):
        grad_a = 0.0
        grad_b = 0.0
        for row in census_rows:
            if "census_id" not in row:
                raise ValueError("calibration uses census ids only")
            logit = _logit(float(row["raw_probability"]))
            label = 1.0 if row["label"] in {1, "marked"} else 0.0
            predicted = _sigmoid(a * logit + b)
            error = predicted - label
            grad_a += error * logit
            grad_b += error
        n = float(len(census_rows))
        a -= rate * grad_a / n
        b -= rate * grad_b / n
    return a, b


def apply_platt(probability: float, a: float, b: float) -> float:
    return _sigmoid(a * _logit(probability) + b)


def freeze_abstention_threshold(
    calibrated_rows: list[dict[str, Any]],
    *,
    target: float = DEFAULT_ABSTAIN_THRESHOLD,
) -> float:
    """Freeze the threshold before any period comparison."""
    if not calibrated_rows:
        return target
    scores = sorted(float(row["calibrated_confidence"]) for row in calibrated_rows)
    index = min(len(scores) - 1, max(0, int(0.2 * (len(scores) - 1))))
    return max(target, scores[index]) if scores[index] > target else target


def selective_guess(
    raw: dict[str, Any],
    *,
    temperature: float,
    threshold: float,
    platt: tuple[float, float] | None = None,
) -> dict[str, Any]:
    calibrated_p = apply_temperature(float(raw["raw_probability"]), temperature)
    if platt is not None:
        calibrated_p = apply_platt(calibrated_p, platt[0], platt[1])
    confidence = abs(calibrated_p - 0.5) * 2.0
    if confidence < threshold:
        return {
            "status": "abstain",
            "label": None,
            "calibrated_probability": calibrated_p,
            "calibrated_confidence": confidence,
            "used": False,
        }
    return {
        "status": "used",
        "label": "marked" if calibrated_p >= 0.5 else "unmarked",
        "calibrated_probability": calibrated_p,
        "calibrated_confidence": confidence,
        "used": True,
    }


def _gold_marked(label: Any) -> bool:
    return label in {1, "marked", "всерьёз"}


def _has_laughter(text: str) -> bool:
    lowered = (text or "").casefold()
    return any(token in lowered for token in ("ахах", "хаха", "lol", ")))", "😂", "🤣"))


def _period_key(sent_at: Any) -> str | None:
    if sent_at is None:
        return None
    month = int(getattr(sent_at, "month", 0) or 0)
    year = int(getattr(sent_at, "year", 0) or 0)
    if year <= 0 or month <= 0:
        return None
    return f"{year}H{1 if month <= 6 else 2}"


def _context_bundle(message: dict[str, Any]) -> EvidenceBundle:
    items = [
        EvidenceItem(
            evidence_id=str(message.get("message_id") or message.get("census_id") or "message"),
            text=str(message.get("text") or ""),
        )
    ]
    answered = message.get("answered_text")
    if answered:
        items.append(EvidenceItem(evidence_id="answered", text=str(answered)))
    return EvidenceBundle(
        items=items,
        privacy_policy=PrivacyPolicy.LOCAL_ONLY,
        reason="tone-lane-ctx-tone-v1",
    )


def _parse_gateway_guess(result: StructuredResult) -> dict[str, Any]:
    value = dict(result.value or {})
    probability = value.get("probability", value.get("raw_probability", 0.5))
    raw = min(1.0, max(0.0, float(probability)))
    label = str(value.get("label") or ("marked" if raw >= 0.5 else "unmarked"))
    if label not in {"marked", "unmarked"}:
        label = "marked" if raw >= 0.5 else "unmarked"
    return {
        "label": label,
        "raw_probability": raw,
        "raw_confidence": abs(raw - 0.5) * 2.0,
        "provider": result.provider,
        "context_version": CONTEXT_VERSION,
    }


def _resolve_gateway(
    *,
    endpoint: str,
    model_id: str,
    gateway: ToneGateway | None,
    client: ToneGateway | None,
    seed: str = "tone-mock",
) -> ToneGateway:
    injected = gateway if gateway is not None else client
    if injected is not None:
        return injected
    if model_id == "offline-mock":
        return OfflineMockGateway(seed=seed, model_id=model_id)
    return LocalOpenAICompatibleAdapter(base_url=endpoint, model=model_id)


def _gateway_guess(gateway: ToneGateway, message: dict[str, Any]) -> dict[str, Any]:
    try:
        result = gateway.generate_structured(
            CONTEXT_VERSION,
            _context_bundle(message),
            TONE_OUTPUT_SCHEMA,
            ModelPolicy(privacy_policy=PrivacyPolicy.LOCAL_ONLY),
        )
    except (httpx.HTTPError, OSError, TimeoutError) as error:
        raise ModelLaneUnavailable("local model unavailable") from error
    return _parse_gateway_guess(result)


def _form18_from_gold(
    readings: list[dict[str, Any]],
    guesses_by_census: dict[str, dict[str, Any]],
    *,
    p_raw: float | None,
    seed: str,
) -> dict[str, Any] | None:
    sensitivity_hits = 0
    sensitivity_n = 0
    specificity_hits = 0
    specificity_n = 0
    for row in readings:
        census_id = str(row["census_id"])
        gold = _gold_marked(row.get("label"))
        guess = guesses_by_census.get(census_id)
        if guess is None:
            predicted = float(row.get("raw_probability") or 0.0) >= 0.5
        else:
            predicted = guess.get("label") == "marked" or (
                guess.get("used") and float(guess.get("calibrated_probability") or 0) >= 0.5
            )
            if guess.get("status") == "abstain":
                predicted = float(row.get("raw_probability") or 0.0) >= 0.5
        if gold:
            sensitivity_n += 1
            if predicted:
                sensitivity_hits += 1
        else:
            specificity_n += 1
            if not predicted:
                specificity_hits += 1
    if p_raw is None or sensitivity_n <= 0 or specificity_n <= 0:
        return None
    diagnostic = form18_adjusted_prevalence(
        p_raw=p_raw,
        sensitivity_hits=sensitivity_hits,
        sensitivity_n=sensitivity_n,
        specificity_hits=specificity_hits,
        specificity_n=specificity_n,
        seed=seed,
    )
    diagnostic["sensitivity_hits"] = sensitivity_hits
    diagnostic["sensitivity_n"] = sensitivity_n
    diagnostic["specificity_hits"] = specificity_hits
    diagnostic["specificity_n"] = specificity_n
    diagnostic["gold_source"] = "census_readings"
    return diagnostic


def _persist_lane_artifact(
    session: Session,
    *,
    corpus_id: str,
    snapshot_id: str,
    run_id: str,
    payload: dict[str, Any],
) -> bool:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        return False
    encoded = json.dumps(payload, sort_keys=True, default=str).encode()
    digest = hashlib.sha256(encoded).hexdigest()
    fingerprint = hashlib.sha256(
        f"{corpus_id}:{snapshot_id}:{run_id}:{digest}".encode()
    ).hexdigest()
    artifact = AnalyticalArtifact(
        id=new_id(),
        corpus_id=corpus_id,
        snapshot_id=snapshot_id,
        run_id=run_id,
        artifact_type="tone_model_lane",
        analysis_version=CONTEXT_VERSION,
        fingerprint=fingerprint,
        content_hash=digest,
        payload=payload,
    )
    session.add(artifact)
    session.flush()
    return True


def load_census_gold_readings(
    session: Session, corpus_id: str, snapshot_id: str, *, task: str = "tone_key"
) -> list[dict[str, Any]]:
    """Load owner census gold from single_reader_census_v1 judgments."""
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        return []
    statement = (
        select(
            GoldTaskJudgment,
            AnnotationUnit,
            MessageRevision.text,
            Message.sent_at,
        )
        .join(AnnotationSet, AnnotationSet.id == GoldTaskJudgment.annotation_set_id)
        .join(AnnotationUnit, AnnotationUnit.id == GoldTaskJudgment.unit_id)
        .join(Message, Message.id == AnnotationUnit.object_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(
            SnapshotMessageRevision,
            (SnapshotMessageRevision.message_id == Message.id)
            & (SnapshotMessageRevision.revision_id == AnnotationUnit.revision_id),
        )
        .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
        .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageRevision.snapshot_id)
        .where(
            AnnotationSet.corpus_id == corpus_id,
            AnnotationSet.snapshot_id == snapshot_id,
            Conversation.corpus_id == corpus_id,
            CorpusSnapshot.corpus_id == corpus_id,
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            MessageRevision.message_id == Message.id,
            GoldTaskJudgment.task == task,
            GoldTaskJudgment.slot == "FINAL",
            GoldTaskJudgment.status.in_(("PRESENT", "ABSENT")),
        )
    )
    readings: list[dict[str, Any]] = []
    for judgment, unit, text, sent_at in session.execute(statement):
        spec = {}
        annotation_set = session.get(AnnotationSet, judgment.annotation_set_id)
        if annotation_set is not None and isinstance(annotation_set.sampling_spec, dict):
            spec = annotation_set.sampling_spec
        if str(spec.get("judgment_protocol") or "") != CENSUS_PROTOCOL:
            continue
        label = "unmarked"
        if judgment.status == "PRESENT":
            labels: list[str] = []
            links = session.scalars(
                select(GoldJudgmentAnnotation).where(
                    GoldJudgmentAnnotation.judgment_id == judgment.id
                )
            )
            for link in links:
                annotation = session.get(Annotation, link.annotation_id)
                if annotation is None:
                    continue
                value = annotation.value or {}
                labels.append(str(value.get("label") or value.get(task) or ""))
            if any(item == "не понять" for item in labels):
                continue
            if any(item in {"шутка", "marked", "всерьёз"} or item for item in labels):
                label = "marked" if any(item != "" for item in labels) else "unmarked"
                if labels:
                    label = "marked"
        body = text or ""
        readings.append(
            {
                "census_id": unit.id,
                "message_id": unit.object_id,
                "revision_id": unit.revision_id,
                "text": body,
                "label": label,
                "raw_probability": 0.5,
                "laughter": _has_laughter(body),
                "length": len(body),
                "period": _period_key(sent_at),
            }
        )
    readings.sort(key=lambda row: str(row["census_id"]))
    return readings


def _beta_interval_width(successes: int, trials: int, *, seed: str) -> float | None:
    if trials <= 0:
        return None
    rng = np.random.default_rng(int(hashlib.sha256(seed.encode()).hexdigest()[:16], 16))
    draws = rng.beta(successes + 0.5, trials - successes + 0.5, size=2_000)
    p05, p95 = np.quantile(draws, [0.05, 0.95])
    return float(p95 - p05)


def _row_laughter(row: dict[str, Any]) -> bool | None:
    if "laughter" in row and row["laughter"] is not None:
        return bool(row["laughter"])
    if row.get("text"):
        return _has_laughter(str(row.get("text") or ""))
    return None


def _row_length(row: dict[str, Any]) -> int | None:
    if row.get("length") is not None:
        return int(row["length"])
    if row.get("text") is not None:
        return len(str(row.get("text") or ""))
    return None


def _stratified_held_out(gold: list[dict[str, Any]]) -> list[dict[str, Any]]:
    marked = sorted(
        [row for row in gold if _gold_marked(row.get("label"))],
        key=lambda row: str(row.get("census_id") or ""),
    )
    unmarked = sorted(
        [row for row in gold if not _gold_marked(row.get("label"))],
        key=lambda row: str(row.get("census_id") or ""),
    )
    return marked[1::2] + unmarked[1::2]


def _held_predictions(
    held: list[dict[str, Any]],
    *,
    temperature: float,
    platt: tuple[float, float] | None,
) -> list[dict[str, Any]]:
    scored: list[dict[str, Any]] = []
    for row in held:
        raw_p = float(row.get("raw_probability") or 0.5)
        calibrated_p = apply_temperature(raw_p, temperature)
        if platt is not None:
            calibrated_p = apply_platt(calibrated_p, platt[0], platt[1])
        gold_hit = _gold_marked(row.get("label"))
        predicted = calibrated_p >= 0.5
        scored.append(
            {
                **row,
                "gold_hit": gold_hit,
                "predicted": predicted,
                "calibrated_p": calibrated_p,
                "error": predicted != gold_hit,
            }
        )
    return scored


def _stratum_error_rate(rows: list[dict[str, Any]]) -> float | None:
    if not rows:
        return None
    return sum(1 for row in rows if row["error"]) / len(rows)


def _stratified_error_gap_pp(scored: list[dict[str, Any]]) -> float | None:
    """PLAN MODEL-05: max share-difference of error across laughter/length/period."""
    pairs: list[tuple[list[dict[str, Any]], list[dict[str, Any]]]] = []
    laughter = [row for row in scored if _row_laughter(row) is True]
    no_laughter = [row for row in scored if _row_laughter(row) is False]
    if laughter and no_laughter:
        pairs.append((laughter, no_laughter))
    lengths = [length for row in scored if (length := _row_length(row)) is not None]
    if lengths:
        ordered = sorted(lengths)
        median = ordered[len(ordered) // 2]
        short = [
            row
            for row in scored
            if (length := _row_length(row)) is not None and length <= median
        ]
        long = [
            row
            for row in scored
            if (length := _row_length(row)) is not None and length > median
        ]
        if short and long:
            pairs.append((short, long))
    periods = sorted({str(row["period"]) for row in scored if row.get("period")})
    if len(periods) >= 2:
        left = [row for row in scored if row.get("period") == periods[0]]
        right = [row for row in scored if row.get("period") == periods[-1]]
        if left and right:
            pairs.append((left, right))
    if not pairs:
        return None
    gaps = []
    for left, right in pairs:
        left_rate = _stratum_error_rate(left)
        right_rate = _stratum_error_rate(right)
        if left_rate is None or right_rate is None:
            continue
        gaps.append(abs(left_rate - right_rate) * 100.0)
    return None if not gaps else float(max(gaps))


def evaluate_model05(
    census_readings: list[dict[str, Any]],
    *,
    temperature: float,
    platt: tuple[float, float] | None,
) -> dict[str, Any]:
    """MODEL-05: narrower CI than census-only and held-out calibration gap ≤ 10 pp."""
    gold = [row for row in census_readings if "census_id" in row]
    if len(gold) < MODEL05_MIN_FOLD:
        return {
            "model05_passed": False,
            "range_reduction_pct": None,
            "error_gap_pp": None,
            "reason": "insufficient_gold",
            "gold_n": len(gold),
            "min_fold": MODEL05_MIN_FOLD,
        }
    held = _stratified_held_out(gold)
    held_marked = sum(1 for row in held if _gold_marked(row.get("label")))
    held_unmarked = len(held) - held_marked
    if (
        len(held) < max(2, MODEL05_MIN_FOLD // 2)
        or held_marked <= 0
        or held_unmarked <= 0
    ):
        return {
            "model05_passed": False,
            "range_reduction_pct": None,
            "error_gap_pp": None,
            "reason": "single_class_or_insufficient_held_out_fold",
            "gold_n": len(gold),
            "held_n": len(held),
            "held_marked": held_marked,
            "held_unmarked": held_unmarked,
        }
    census_marked = held_marked
    census_width = _beta_interval_width(census_marked, len(held), seed="model05-census")
    scored = _held_predictions(held, temperature=temperature, platt=platt)
    sensitivity_hits = sensitivity_n = specificity_hits = specificity_n = 0
    used_probs: list[float] = []
    for row in scored:
        used_probs.append(float(row["calibrated_p"]))
        if row["gold_hit"]:
            sensitivity_n += 1
            if row["predicted"]:
                sensitivity_hits += 1
        else:
            specificity_n += 1
            if not row["predicted"]:
                specificity_hits += 1
    p_raw = (
        None
        if not used_probs
        else sum(1 for item in used_probs if item >= 0.5) / len(used_probs)
    )
    diagnostic = None
    if p_raw is not None and sensitivity_n > 0 and specificity_n > 0:
        diagnostic = form18_adjusted_prevalence(
            p_raw=p_raw,
            sensitivity_hits=sensitivity_hits,
            sensitivity_n=sensitivity_n,
            specificity_hits=specificity_hits,
            specificity_n=specificity_n,
            seed="model05-form18",
        )
    model_width = None
    if diagnostic is not None and diagnostic.get("p_adj_p05") is not None:
        model_width = float(diagnostic["p_adj_p95"]) - float(diagnostic["p_adj_p05"])
    error_gap_pp = _stratified_error_gap_pp(scored)
    if (
        census_width is None
        or model_width is None
        or census_width <= 0
        or model_width <= 0
    ):
        return {
            "model05_passed": False,
            "range_reduction_pct": None,
            "error_gap_pp": error_gap_pp,
            "reason": "interval_collapsed",
            "gold_n": len(gold),
            "held_n": len(held),
            "census_ci_width": census_width,
            "model_ci_width": model_width,
        }
    if error_gap_pp is None:
        return {
            "model05_passed": False,
            "range_reduction_pct": None,
            "error_gap_pp": None,
            "reason": "stratified_gap_unavailable",
            "gold_n": len(gold),
            "held_n": len(held),
        }
    range_reduction_pct = 100.0 * (census_width - model_width) / census_width
    passed = (
        range_reduction_pct >= MODEL05_RANGE_REDUCTION and error_gap_pp <= MODEL05_ERROR_GAP_PP
    )
    return {
        "model05_passed": bool(passed),
        "range_reduction_pct": float(range_reduction_pct),
        "error_gap_pp": float(error_gap_pp),
        "census_ci_width": float(census_width),
        "model_ci_width": float(model_width),
        "held_n": len(held),
        "gold_n": len(gold),
        "reason": None if passed else "pass_mark_failed",
    }


def run_model_lane(
    messages: list[dict[str, Any]],
    *,
    own_07_enabled: bool = False,
    endpoint: str = "http://127.0.0.1:11434",
    census_readings: list[dict[str, Any]] | None = None,
    seed: str = "tone-mock",
    model_id: str = "offline-mock",
    gateway: ToneGateway | None = None,
    client: ToneGateway | None = None,
    session: Session | None = None,
    corpus_id: str | None = None,
    snapshot_id: str | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    status = lane_status(own_07_enabled=own_07_enabled)
    if not own_07_enabled:
        return {
            **status,
            "status": "off",
            "guesses": [],
            "tables_written": False,
            "message_badges": [],
            "aggregate": None,
        }
    _require_gate(own_07_enabled)
    refuse_weight_download(model_id)
    assert_loopback_endpoint(endpoint)
    readings = list(census_readings or [])
    if not readings and session is not None and corpus_id and snapshot_id:
        readings = load_census_gold_readings(session, corpus_id, snapshot_id)
    for row in readings:
        if "census_id" not in row:
            raise ValueError("calibration uses census ids only")
    live_gateway = _resolve_gateway(
        endpoint=endpoint,
        model_id=model_id,
        gateway=gateway,
        client=client,
        seed=seed,
    )
    calibrated_readings = []
    guesses_by_census: dict[str, dict[str, Any]] = {}
    for row in readings:
        if row.get("text"):
            raw = _gateway_guess(live_gateway, row)
            row = {**row, "raw_probability": raw["raw_probability"]}
        calibrated_readings.append(row)
    temperature = fit_temperature(calibrated_readings) if calibrated_readings else 1.0
    platt = fit_platt(calibrated_readings) if calibrated_readings else None
    preview = []
    for row in calibrated_readings:
        raw = {
            "raw_probability": row["raw_probability"],
            "raw_confidence": abs(float(row["raw_probability"]) - 0.5) * 2.0,
        }
        preview.append(
            {
                **raw,
                "calibrated_confidence": abs(
                    apply_temperature(float(row["raw_probability"]), temperature) - 0.5
                )
                * 2.0,
            }
        )
    threshold = freeze_abstention_threshold(preview)
    guesses: list[dict[str, Any]] = []
    abstained = 0
    for message in messages:
        raw = _gateway_guess(live_gateway, message)
        decided = selective_guess(
            raw, temperature=temperature, threshold=threshold, platt=platt
        )
        item = {
            "message_id": message.get("message_id"),
            "census_id": message.get("census_id"),
            **decided,
            "badge": single_message_badge(str(message.get("message_id") or "")),
        }
        guesses.append(item)
        if message.get("census_id"):
            guesses_by_census[str(message["census_id"])] = item
        if not decided["used"]:
            abstained += 1
    for row in calibrated_readings:
        census_id = str(row["census_id"])
        if census_id in guesses_by_census:
            continue
        if row.get("text"):
            raw = _gateway_guess(live_gateway, row)
            decided = selective_guess(
                raw, temperature=temperature, threshold=threshold, platt=platt
            )
            guesses_by_census[census_id] = decided
    marked = sum(1 for item in guesses if item.get("label") == "marked")
    used_n = sum(1 for item in guesses if item.get("used"))
    p_raw = None if used_n == 0 else marked / used_n
    diagnostic = _form18_from_gold(
        calibrated_readings, guesses_by_census, p_raw=p_raw, seed=seed
    )
    model05 = evaluate_model05(
        calibrated_readings, temperature=temperature, platt=platt
    )
    result = {
        **status,
        "status": "on",
        "enabled": True,
        "endpoint": endpoint,
        "loopback_only": True,
        "temperature": temperature,
        "platt": None if platt is None else {"a": platt[0], "b": platt[1]},
        "abstention_threshold": threshold,
        "abstained": abstained,
        "guesses": guesses,
        "tables_written": False,
        "message_badges": [],
        "printed_next_to_message": False,
        "census_gold_count": len(calibrated_readings),
        "model05_passed": model05["model05_passed"],
        "range_reduction_pct": model05["range_reduction_pct"],
        "error_gap_pp": model05["error_gap_pp"],
        "model05": model05,
        "aggregate": {
            "form": "FORM-18",
            "used": used_n,
            "p_raw": p_raw,
            "diagnostic": diagnostic,
            "published_census_share": False,
        },
        "context_version": CONTEXT_VERSION,
        "mock": gateway is not None or client is not None or model_id == "offline-mock",
        "gateway": (
            "injected"
            if (gateway is not None or client is not None)
            else ("offline-mock" if model_id == "offline-mock" else "loopback")
        ),
    }
    if (
        session is not None
        and corpus_id
        and snapshot_id
        and run_id
        and _persist_lane_artifact(
            session,
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            run_id=run_id,
            payload={
                "form": "FORM-18",
                "guess_count": len(guesses),
                "aggregate": result["aggregate"],
            },
        )
    ):
        result["tables_written"] = True
    return result
