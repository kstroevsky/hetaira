from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from tone_archive import build_tone_archive

from prometheus_observatory.model_gateway import EvidenceBundle, ModelPolicy, StructuredResult
from prometheus_observatory.models import AnalysisRun, AnalyticalArtifact, new_id
from prometheus_observatory.tone.model_lane import (
    ModelLaneDisabled,
    assert_loopback_endpoint,
    fit_temperature,
    lane_status,
    mock_raw_guess,
    run_model_lane,
    selective_guess,
)


class FakeGateway:
    def __init__(self) -> None:
        self.calls: list[EvidenceBundle] = []

    def generate_structured(
        self,
        task: str,
        bundle: EvidenceBundle,
        output_schema: dict[str, object],
        policy: ModelPolicy,
    ) -> StructuredResult:
        self.calls.append(bundle)
        text = bundle.items[0].text
        marked = "смех" in text.casefold() or "ахаха" in text.casefold()
        probability = 0.91 if marked else 0.12
        return StructuredResult(
            value={
                "label": "marked" if marked else "unmarked",
                "probability": probability,
            },
            provider="fake-loopback",
            model="fake",
            latency_ms=1,
            raw_response="{}",
            request_hash=bundle.request_hash(),
        )


def _census_readings() -> list[dict]:
    return [
        {
            "census_id": "a",
            "raw_probability": 0.9,
            "label": "marked",
            "text": "Ахаха, стенд.",
        },
        {
            "census_id": "b",
            "raw_probability": 0.8,
            "label": "marked",
            "text": "Смех после шутки.",
        },
        {
            "census_id": "c",
            "raw_probability": 0.2,
            "label": "unmarked",
            "text": "Стенд готов.",
        },
        {
            "census_id": "d",
            "raw_probability": 0.1,
            "label": "unmarked",
            "text": "Файл лежит.",
        },
        {
            "census_id": "e",
            "raw_probability": 0.55,
            "label": "unmarked",
            "text": "Ок.",
        },
        {
            "census_id": "f",
            "raw_probability": 0.52,
            "label": "marked",
            "text": "Ахаха.",
        },
    ]


def test_lane_default_off_writes_nothing() -> None:
    status = lane_status()
    assert status["enabled"] is False
    assert status["default_off"] is True
    result = run_model_lane(
        [{"message_id": "m1", "text": "Стенд готов."}],
        own_07_enabled=False,
    )
    assert result["status"] == "off"
    assert result["tables_written"] is False
    assert result["guesses"] == []
    assert result["message_badges"] == []


def test_loopback_refuses_remote_and_localhost_name() -> None:
    assert_loopback_endpoint("http://127.0.0.1:11434")
    assert_loopback_endpoint("http://[::1]:11434")
    with pytest.raises(ValueError, match="loopback"):
        assert_loopback_endpoint("http://localhost:11434")
    with pytest.raises(ValueError, match="loopback"):
        assert_loopback_endpoint("https://127.0.0.1:11434")
    with pytest.raises(ValueError, match="loopback"):
        assert_loopback_endpoint("http://8.8.8.8:11434")
    with pytest.raises(ValueError, match="loopback"):
        run_model_lane(
            [{"message_id": "m1", "text": "Стенд готов."}],
            own_07_enabled=True,
            endpoint="http://example.com:11434",
            census_readings=[
                {
                    "census_id": "c1",
                    "raw_probability": 0.2,
                    "label": "unmarked",
                }
            ],
        )


def test_own_07_required_for_internal_gate() -> None:
    with pytest.raises(ModelLaneDisabled):
        from prometheus_observatory.tone.model_lane import _require_gate

        _require_gate(False)


def test_calibration_census_only_and_selective_abstention() -> None:
    with pytest.raises(ValueError, match="census"):
        fit_temperature([{"raw_probability": 0.9, "label": "marked"}])
    readings = [
        {"census_id": "a", "raw_probability": 0.9, "label": "marked"},
        {"census_id": "b", "raw_probability": 0.8, "label": "marked"},
        {"census_id": "c", "raw_probability": 0.2, "label": "unmarked"},
        {"census_id": "d", "raw_probability": 0.1, "label": "unmarked"},
        {"census_id": "e", "raw_probability": 0.55, "label": "unmarked"},
        {"census_id": "f", "raw_probability": 0.52, "label": "marked"},
    ]
    temperature = fit_temperature(readings)
    assert temperature > 0
    low = mock_raw_guess("ну", seed="abstain-seed")
    decided = selective_guess(low, temperature=1.0, threshold=0.99)
    assert decided["status"] in {"abstain", "used"}
    gateway = FakeGateway()
    result = run_model_lane(
        [
            {"message_id": "m1", "text": "ну", "census_id": "x"},
            {"message_id": "m2", "text": "Стенд готов.", "census_id": "y"},
            {"message_id": "m3", "text": "ок", "census_id": "z"},
        ],
        own_07_enabled=True,
        endpoint="http://127.0.0.1:9",
        census_readings=readings,
        seed="lane-test",
        gateway=gateway,
    )
    assert result["status"] == "on"
    assert result["printed_next_to_message"] is False
    assert result["message_badges"] == []
    assert result["aggregate"]["form"] == "FORM-18"
    assert result["aggregate"]["published_census_share"] is False
    assert all(item["badge"]["badge"] is None for item in result["guesses"])
    assert gateway.calls
    assert result["tables_written"] is False
    assert result["gateway"] == "injected"
    first = mock_raw_guess("Стенд готов.", seed="lane-test")
    second = mock_raw_guess("Стенд готов.", seed="lane-test")
    assert first == second


def test_form18_uses_gold_census_not_marked_share() -> None:
    gateway = FakeGateway()
    readings = _census_readings()
    result = run_model_lane(
        [
            {"message_id": "m1", "text": "Ахаха, стенд.", "census_id": "pool-1"},
            {"message_id": "m2", "text": "Ахаха, снова.", "census_id": "pool-2"},
            {"message_id": "m3", "text": "Ахаха, ещё.", "census_id": "pool-3"},
            {"message_id": "m4", "text": "Стенд готов.", "census_id": "pool-4"},
        ],
        own_07_enabled=True,
        endpoint="http://127.0.0.1:11434",
        census_readings=readings,
        seed="form18-gold",
        gateway=gateway,
    )
    diagnostic = result["aggregate"]["diagnostic"]
    assert diagnostic is not None
    assert diagnostic["gold_source"] == "census_readings"
    used_n = result["aggregate"]["used"]
    marked = sum(1 for item in result["guesses"] if item.get("label") == "marked")
    circular = None if used_n == 0 else marked / used_n
    assert diagnostic["sensitivity_n"] == 3
    assert diagnostic["specificity_n"] == 3
    assert diagnostic["sensitivity"] != circular or diagnostic["specificity"] != circular
    assert gateway.calls
    assert result["tables_written"] is False


def test_lane_persists_artifact_only_with_session(db_session: Session) -> None:
    archive = build_tone_archive(db_session, chat_id="chat-lane-persist")
    run = AnalysisRun(
        id=new_id(),
        snapshot_id=archive.snapshot.id,
        run_type="tone-lane",
        status="completed",
        progress=1,
        configuration={},
    )
    db_session.add(run)
    db_session.commit()
    gateway = FakeGateway()
    without = run_model_lane(
        [{"message_id": "m1", "text": "Стенд готов."}],
        own_07_enabled=True,
        census_readings=_census_readings(),
        gateway=gateway,
    )
    assert without["tables_written"] is False
    written = run_model_lane(
        [{"message_id": "m1", "text": "Стенд готов."}],
        own_07_enabled=True,
        census_readings=_census_readings(),
        gateway=gateway,
        session=db_session,
        corpus_id=archive.corpus.id,
        snapshot_id=archive.snapshot.id,
        run_id=run.id,
    )
    db_session.commit()
    assert written["tables_written"] is True
    rows = list(
        db_session.scalars(
            select(AnalyticalArtifact).where(
                AnalyticalArtifact.corpus_id == archive.corpus.id,
                AnalyticalArtifact.snapshot_id == archive.snapshot.id,
            )
        )
    )
    assert rows
    assert rows[0].artifact_type == "tone_model_lane"


def test_weight_download_refused() -> None:
    with pytest.raises(ValueError, match="download"):
        run_model_lane(
            [{"message_id": "m1", "text": "Стенд готов."}],
            own_07_enabled=True,
            model_id="https://huggingface.co/fake",
            census_readings=[
                {"census_id": "c1", "raw_probability": 0.4, "label": "unmarked"}
            ],
        )
