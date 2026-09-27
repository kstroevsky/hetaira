import json
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import Corpus, DependencyFingerprint
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.statistical_synthesis import StatisticalSynthesisService


def test_statistical_synthesis_runs_nulls_and_hierarchical_reply_model(
    db_session: Session, tmp_path: Path
) -> None:
    names = [("Анна", "anna"), ("Борис", "boris"), ("Вера", "vera"), ("Глеб", "gleb")]
    messages = []
    for index in range(60):
        name, sender_id = names[index % len(names)]
        item = {
            "id": index + 1,
            "type": "message",
            "date": f"2025-01-{index // 24 + 1:02d}T{index % 24:02d}:00:00+00:00",
            "from": name,
            "from_id": sender_id,
            "text": "Почему проверяем данные?"
            if index % 4 == 0
            else "Проверяем данные перед решением.",
        }
        if index % 2 == 1:
            item["reply_to_message_id"] = index
        messages.append(item)
    payload = {"id": "stats", "name": "Stats", "messages": messages}
    path = tmp_path / "stats.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name="Stats", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, path.name, "application/json", "telegram"
    )

    service = StatisticalSynthesisService(db_session)
    artifact = service.build(corpus.id)
    repeated = service.build(corpus.id)
    result = artifact.payload

    assert repeated.id == artifact.id
    assert result["temporal_scope"]["fit_availability_status"] == "NOT_APPLICABLE"
    assert result["snapshot_fit_temporal_scope"]["fit_availability_status"] == "KNOWN"
    assert result["temporal_scope"]["predictive_eligible"] is False
    nulls = result["null_models"]
    assert nulls["temporal_scope"] == result["temporal_scope"]
    assert nulls["status"] == "available"
    assert nulls["unit"] == "explicit_reply_event"
    assert nulls["null"] == "opportunity-receiver-label-permutation-v1"
    assert nulls["sampling"] == (
        "uniform_receiver_label_permutation_with_whole_proposal_rejection"
    )
    assert nulls["accepted_draws"] == 200
    assert nulls["accepted_worlds"] == 200
    assert nulls["attempted_proposals"] >= 200
    assert nulls["distinct_worlds"] <= nulls["accepted_draws"]
    assert nulls["duplicate_draws"] == nulls["accepted_draws"] - nulls["distinct_worlds"]
    assert nulls["block_policy"] == "full_conversation_observation_block-v1"
    assert nulls["blocks"]
    assert "event_time_eligible_receiver_sets" in nulls["preserves"]
    assert "source_event_times_and_order" in nulls["preserves"]
    assert "receiver_event_totals_within_declared_block" in nulls["preserves"]
    assert nulls["opportunity"]["opportunity_set_id"] == result["opportunity_set_id"]
    assert nulls["tests"][0]["permutations"] == 200
    assert nulls["tests"][0]["valid_null_draws"] == 200
    if nulls["tests"][0]["null_sd"] == 0:
        assert nulls["tests"][0]["z_score"] is None
        assert nulls["tests"][0]["standardized_score_reason"] == "zero_null_variance"
    model = result["hierarchical_reply_model"]
    assert model["temporal_scope"] == result["snapshot_fit_temporal_scope"]
    assert model["status"] == "available"
    assert model["unit"] == "message"
    assert model["causal_status"] == "associational"
    assert model["outcome"] == (
        "message_receives_reply_from_previously_observed_participant"
    )
    assert model["opportunity"]["opportunity_set_id"] == result["opportunity_set_id"]
    assert set(model["fixed_effects"]) == {
        "intercept",
        "log_length_z",
        "question",
        "hour_sin",
        "hour_cos",
    }
    assert model["uncertainty"]["intervals"].startswith("unavailable")
    opportunity_dependencies = list(
        db_session.scalars(
            select(DependencyFingerprint).where(
                DependencyFingerprint.dependency_type == "opportunity_set"
            )
        )
    )
    assert len(opportunity_dependencies) == 1
    assert opportunity_dependencies[0].dependency_key == result["opportunity_set_id"]
    assert opportunity_dependencies[0].fingerprint == result["opportunity_set_hash"]
