import json
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.importers import ImportService
from prometheus_observatory.interaction_dynamics import InteractionDynamicsService
from prometheus_observatory.models import Corpus, MeasurementResult
from prometheus_observatory.object_store import ContentAddressedStore

FIXTURE = Path(__file__).parent / "fixtures" / "telegram.json"


def test_interaction_dynamics_reports_units_controls_censoring_and_missingness(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Dynamics", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with FIXTURE.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, FIXTURE.name, "application/json", "telegram"
    )

    service = InteractionDynamicsService(db_session)
    run = service.create(corpus.id)
    repeated = service.create(corpus.id)
    result = service.result(corpus.id, run_id=run.id)

    assert run.status == "completed"
    assert repeated.id == run.id
    coordination = result["measurements"]["directional-coordination@0.1.0"]
    assert coordination["denominator"] == 1
    assert coordination["sample_size"] == 1
    assert coordination["controls"] == [
        "responder_snapshot_baseline",
        "ordered_pair",
        "immediately_replied_message",
    ]
    survival = result["measurements"]["response-survival@0.2.0"]
    assert survival["numerator"] == 0
    assert survival["denominator"] == 1
    assert survival["response_opportunity_denominator"] == 1
    assert survival["missingness"]["messages_without_response_opportunity"] == 1
    assert survival["estimate"]["survival_curve"]
    assert survival["uncertainty"] == {
        "status": "unavailable",
        "method": None,
        "reason": "pointwise_interval_fields_not_implemented",
    }
    assert "greenwood" not in str(survival["uncertainty"]).casefold()
    validity = result["validity_reports"]["response-survival@0.2.0"]
    assert validity["schema"] == "hetaira.validity-report.v1"
    assert validity["scientific_validity"] == "provisional"
    assert "pointwise_interval_fields_not_implemented" in validity["unavailable_reasons"]
    relational = result["measurements"]["relational-event-choice@0.2.0"]
    assert relational["causal_status"] == "associational"
    assert relational["uncertainty"]["reason"] == "fewer_than_10_informative_risk_sets"
    assert relational["missingness"]["uninformative_choice_set"] == 1
    assert relational["opportunity"]["opportunity_set_id"] == run.configuration[
        "opportunity_set_id"
    ]
    assert (
        len(
            list(
                db_session.scalars(
                    select(MeasurementResult).where(MeasurementResult.run_id == run.id)
                )
            )
        )
        == 3
    )


def test_relational_fit_is_withheld_for_observed_receiver_outside_proxy_risk_set(
    db_session: Session, tmp_path: Path
) -> None:
    payload = {
        "id": "tie-mismatch",
        "name": "Tie mismatch",
        "messages": [
            {
                "id": 1,
                "type": "message",
                "date": "2026-01-01T10:00:00+00:00",
                "from": "A",
                "from_id": "a",
                "text": "first",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-01-01T10:00:00+00:00",
                "from": "B",
                "from_id": "b",
                "reply_to_message_id": 1,
                "text": "same-time reply",
            },
        ],
    }
    path = tmp_path / "tie.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    corpus = Corpus(name="Tie", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects-tie").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, path.name, "application/json", "telegram"
    )

    service = InteractionDynamicsService(db_session)
    run = service.create(corpus.id)
    relational = service.result(corpus.id, run_id=run.id)["measurements"][
        "relational-event-choice@0.2.0"
    ]

    assert relational["estimate"] == {}
    assert relational["uncertainty"]["reason"] == (
        "observed_receiver_outside_proxy_risk_set"
    )
    assert relational["missingness"]["observed_receiver_outside_proxy_risk_set"] == 1
    assert relational["opportunity"]["observed_receiver_mismatch_count"] == 1
