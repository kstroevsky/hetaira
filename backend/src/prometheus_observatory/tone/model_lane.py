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

from sqlalchemy.orm import Session

from ..model_gateway import (
    EvidenceBundle,
    EvidenceItem,
    LocalOpenAICompatibleAdapter,
    ModelPolicy,
    StructuredResult,
)
from ..models import AnalyticalArtifact, CorpusSnapshot, new_id
from ..ontology import PrivacyPolicy
from .quantify import form18_adjusted_prevalence, single_message_badge

DEFAULT_ABSTAIN_THRESHOLD = 0.70
CONTEXT_VERSION = "ctx-tone-v1"
LANE_DEFAULT_OFF = True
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
) -> ToneGateway:
    injected = gateway if gateway is not None else client
    if injected is not None:
        return injected
    return LocalOpenAICompatibleAdapter(base_url=endpoint, model=model_id)


def _gateway_guess(gateway: ToneGateway, message: dict[str, Any]) -> dict[str, Any]:
    result = gateway.generate_structured(
        CONTEXT_VERSION,
        _context_bundle(message),
        TONE_OUTPUT_SCHEMA,
        ModelPolicy(privacy_policy=PrivacyPolicy.LOCAL_ONLY),
    )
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
    for row in readings:
        if "census_id" not in row:
            raise ValueError("calibration uses census ids only")
    live_gateway = _resolve_gateway(
        endpoint=endpoint, model_id=model_id, gateway=gateway, client=client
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
        "aggregate": {
            "form": "FORM-18",
            "used": used_n,
            "p_raw": p_raw,
            "diagnostic": diagnostic,
            "published_census_share": False,
        },
        "context_version": CONTEXT_VERSION,
        "mock": gateway is not None or client is not None,
        "gateway": "injected" if (gateway is not None or client is not None) else "loopback",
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
