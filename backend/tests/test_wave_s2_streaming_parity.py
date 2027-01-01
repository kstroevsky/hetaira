from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from itertools import combinations
from pathlib import Path
from statistics import NormalDist
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.analyzer import DeterministicAnalyzer
from prometheus_observatory.config import get_settings
from prometheus_observatory.hypothesis_families import adjust_family_p_values
from prometheus_observatory.importers import ImportService
from prometheus_observatory.interaction_dynamics import InteractionDynamicsService
from prometheus_observatory.knowledge_flow import KnowledgeFlowService
from prometheus_observatory.models import (
    AnalysisRun,
    Corpus,
    OpportunitySet,
    RiskSet,
)
from prometheus_observatory.null_models import NullModelEngine
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.opportunities import OpportunityService
from prometheus_observatory.semantic_identity import SemanticIdentityService
from prometheus_observatory.stance_trajectories import StanceTrajectoryService
from prometheus_observatory.statistical_synthesis import (
    StatisticalSynthesisService,
    mmctest_screen,
)


def _import_payload(
    db_session: Session,
    tmp_path: Path,
    messages: list[dict[str, object]],
    *,
    name: str,
) -> Corpus:
    get_settings().object_store = tmp_path / "analysis-objects"
    payload = {"id": name, "name": name, "messages": messages}
    path = tmp_path / f"{name}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name=name, language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus,
        stored,
        path.name,
        "application/json",
        "telegram",
    )
    return corpus


def _naive_agreement_candidates(
    stance_events: list[dict[str, Any]],
    time_support_seconds: int | None,
) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for event in stance_events:
        if event["speaker_position_eligible"] and event.get("target") is not None:
            grouped[event["target"]["comparison_key"]].append(event)
    candidates: list[dict[str, Any]] = []
    for comparison_key, rows in sorted(grouped.items()):
        for left, right in combinations(rows, 2):
            if left["holder_id"] == right["holder_id"]:
                continue
            left_time = datetime.fromisoformat(left["occurred_at"])
            right_time = datetime.fromisoformat(right["occurred_at"])
            gap = abs((right_time - left_time).total_seconds())
            within_support = (
                time_support_seconds is not None and gap <= time_support_seconds
            )
            signed = (
                StanceTrajectoryService._stance_sign(left.get("position")) is not None
                and StanceTrajectoryService._stance_sign(right.get("position")) is not None
            )
            candidates.append(
                {
                    "comparison_key": comparison_key,
                    "left_event_id": left["id"],
                    "right_event_id": right["id"],
                    "left_holder_id": left["holder_id"],
                    "right_holder_id": right["holder_id"],
                    "left_position": left["position"],
                    "right_position": right["position"],
                    "gap_seconds": gap,
                    "time_support_status": (
                        "COMPARABLE"
                        if within_support
                        else "OUTSIDE_OR_UNDECLARED_TIME_SUPPORT"
                    ),
                    "position_support_status": (
                        "SIGNED_COMPARABLE" if signed else "UNSIGNED_OBSERVED_POSITION"
                    ),
                }
            )
    return candidates


def _naive_matched_nonresponse(
    messages: dict[str, dict[str, Any]],
    *,
    target: dict[str, Any],
    responder_id: str,
    explicit_reply_source_ids: set[str],
    dialogue_acts: dict[str, frozenset[str]],
    dialogue_act_dependency: dict[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    target_acts = dialogue_acts.get(target["id"])
    require_dialogue_act = dialogue_act_dependency.get("status") == "resolved"
    if require_dialogue_act and target_acts is None:
        return None, "target_dialogue_act_unavailable"
    pre_event = [
        message
        for message in messages.values()
        if message["conversation_id"] == target["conversation_id"]
        and message["sender_id"] == responder_id
        and message["text"]
        and message["sent_at"] < target["sent_at"]
        and message["id"] not in explicit_reply_source_ids
    ]
    if require_dialogue_act:
        matched_pool = [
            message
            for message in pre_event
            if dialogue_acts.get(message["id"]) == target_acts
        ]
        if not matched_pool:
            if pre_event:
                return None, "no_pre_event_dialogue_act_match"
            return None, "no_pre_event_responder_nonresponse"
        return max(matched_pool, key=lambda item: (item["sent_at"], item["id"])), None
    if not pre_event:
        return None, "no_pre_event_responder_nonresponse"
    return max(pre_event, key=lambda item: (item["sent_at"], item["id"])), None


def _naive_kaplan_meier(observations: list[tuple[float, bool]]) -> list[dict[str, Any]]:
    at_risk = len(observations)
    survival = 1.0
    greenwood_sum = 0.0
    z_value = NormalDist().inv_cdf(0.975)
    output: list[dict[str, Any]] = []
    by_time: dict[float, list[bool]] = defaultdict(list)
    for duration, observed in observations:
        by_time[duration].append(observed)
    for time in sorted(by_time):
        deaths = sum(1 for observed in by_time[time] if observed)
        censored = sum(1 for observed in by_time[time] if not observed)
        if deaths and at_risk:
            survival *= 1 - deaths / at_risk
            if deaths < at_risk:
                greenwood_sum += deaths / (at_risk * (at_risk - deaths))
        lower: float | None = None
        upper: float | None = None
        interval_status = "unavailable"
        if survival <= 0:
            variance: float | None = None
            interval_reason = "greenwood_undefined_at_survival_zero"
        else:
            variance = survival * survival * greenwood_sum
            if survival >= 1:
                interval_reason = "log_log_interval_undefined_at_survival_one"
            else:
                log_survival = math.log(survival)
                log_log_survival = math.log(-log_survival)
                standard_error = math.sqrt(greenwood_sum) / abs(log_survival)
                lower = math.exp(-math.exp(log_log_survival + z_value * standard_error))
                upper = math.exp(-math.exp(log_log_survival - z_value * standard_error))
                interval_status = "available"
                interval_reason = None
        output.append(
            {
                "minutes": time,
                "survival": survival,
                "variance": variance,
                "lower": lower,
                "upper": upper,
                "interval_status": interval_status,
                "interval_reason": interval_reason,
                "at_risk": at_risk,
                "events": deaths,
                "replies": deaths,
                "censored": censored,
            }
        )
        at_risk -= deaths + censored
    return output


def test_stance_comparison_candidates_keep_outside_support_pairs(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus = _import_payload(
        db_session,
        tmp_path,
        [
            {
                "id": 1,
                "type": "message",
                "date": "2026-01-01T09:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "План полностью готов.",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-01-01T09:02:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "reply_to_message_id": 1,
                "text": "Согласен, это разумно.",
            },
            {
                "id": 3,
                "type": "message",
                "date": "2026-01-01T09:20:00+00:00",
                "from": "Карла",
                "from_id": "carla",
                "reply_to_message_id": 1,
                "text": "Не согласна, это рискованно.",
            },
        ],
        name="stance-streaming-parity",
    )
    foundation = DeterministicAnalyzer(db_session).analyze(corpus.id)
    identity = SemanticIdentityService(db_session).create(corpus.id)
    service = StanceTrajectoryService(db_session)
    artifact = service.create(
        corpus.id,
        foundation_run_id=foundation.id,
        semantic_identity_run_id=identity.id,
        time_support_seconds=180,
    )
    payload = service.payload(corpus.id, run_id=artifact.run_id)
    expected = _naive_agreement_candidates(payload["stance_events"], 180)
    actual = payload["agreement_graph"]["comparison_candidates"]
    assert [
        {key: item[key] for key in expected[0]}
        for item in actual
    ] == expected
    assert any(
        item["time_support_status"] == "OUTSIDE_OR_UNDECLARED_TIME_SUPPORT"
        for item in actual
    )
    assert all(
        edge["time_support_status"] == "COMPARABLE"
        for edge in payload["agreement_graph"]["edges"]
    )
    outside_ids = {
        (item["left_event_id"], item["right_event_id"])
        for item in actual
        if item["time_support_status"] == "OUTSIDE_OR_UNDECLARED_TIME_SUPPORT"
    }
    edge_ids = {
        (item["left_event_id"], item["right_event_id"])
        for item in payload["agreement_graph"]["edges"]
    }
    assert outside_ids
    assert outside_ids.isdisjoint(edge_ids)


def test_knowledge_flow_preserves_introduced_reused_and_eligible_receiver_ids(
    db_session: Session,
    tmp_path: Path,
) -> None:
    corpus = _import_payload(
        db_session,
        tmp_path,
        [
            {
                "id": 1,
                "type": "message",
                "date": "2026-01-01T08:59:00+00:00",
                "from": "Карла",
                "from_id": "carla",
                "text": "Доброе утро.",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-01-01T09:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Красный план нужен сегодня.",
            },
            {
                "id": 3,
                "type": "message",
                "date": "2026-01-01T09:01:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "reply_to_message_id": 2,
                "text": "Понял.",
            },
            {
                "id": 4,
                "type": "message",
                "date": "2026-01-01T09:02:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "Красный план нужен сегодня.",
            },
            {
                "id": 5,
                "type": "message",
                "date": "2026-01-01T09:03:00+00:00",
                "from": "Карла",
                "from_id": "carla",
                "text": "Продолжаем.",
            },
            {
                "id": 6,
                "type": "message",
                "date": "2026-01-01T09:04:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "Красный план нужен сегодня.",
            },
        ],
        name="knowledge-streaming-parity",
    )
    identity = SemanticIdentityService(db_session).create(corpus.id)
    service = KnowledgeFlowService(db_session)
    run = service.create(corpus.id, semantic_identity_run_id=identity.id)
    payload = service.payload(corpus.id, run_id=run.id)
    introduced = [item for item in payload["events"] if item["event_type"] == "INTRODUCED"]
    reused = [item for item in payload["events"] if item["event_type"] == "REUSED"]
    assert introduced
    assert reused
    for event in [*introduced, *reused]:
        assert event["source_message_id"]
        assert event["source_revision_id"]
        assert event["source_start_codepoint"] is not None
        assert event["source_end_codepoint"] is not None
        span = next(item for item in event["evidence"] if item["kind"] == "EXACT_SOURCE_SPAN")
        assert span["message_id"] == event["source_message_id"]
        assert span["revision_id"] == event["source_revision_id"]
        assert span["start_codepoint"] == event["source_start_codepoint"]
        assert span["end_codepoint"] == event["source_end_codepoint"]
    for event in reused:
        prior_sources = [
            item for item in event["alternatives"] if item["kind"] == "POSSIBLE_PRIOR_SOURCE"
        ]
        assert prior_sources
        assert all(item["message_id"] and item["revision_id"] for item in prior_sources)

    run_row = db_session.get(AnalysisRun, run.id)
    assert run_row is not None
    opportunity_set_id = str(run_row.configuration["opportunity_set_id"])
    risk_sets = list(
        db_session.scalars(
            select(RiskSet).where(RiskSet.opportunity_set_id == opportunity_set_id)
        )
    )
    assert risk_sets
    for risk in risk_sets:
        assert isinstance(risk.eligible_receiver_ids, list)
        assert all(isinstance(item, str) for item in risk.eligible_receiver_ids)
        assert risk.eligible_receiver_ids == list(risk.eligible_receiver_ids)
    risk_by_message = {item.event_message_id: item for item in risk_sets}
    proxy_rows = [
        item
        for item in payload["exposure_evidence"]
        if item["basis"] == "RECEIVER_CHOICE_OPPORTUNITY_PROXY"
    ]
    for row in proxy_rows:
        risk = risk_by_message[str(row["source_message_id"])]
        assert row["participant_id"] in risk.eligible_receiver_ids


def test_interaction_bisect_matching_and_kaplan_meier_parity() -> None:
    target_at = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    target = {
        "id": "target",
        "conversation_id": "conversation",
        "sender_id": "a",
        "sent_at": target_at,
        "text": "Какой вариант выберем?",
    }
    messages = {
        "early": {
            "id": "early",
            "conversation_id": "conversation",
            "sender_id": "b",
            "sent_at": target_at - timedelta(minutes=8),
            "text": "Ранний комментарий.",
        },
        "tie-a": {
            "id": "tie-a",
            "conversation_id": "conversation",
            "sender_id": "b",
            "sent_at": target_at - timedelta(minutes=2),
            "text": "Первый одновременный.",
        },
        "tie-b": {
            "id": "tie-b",
            "conversation_id": "conversation",
            "sender_id": "b",
            "sent_at": target_at - timedelta(minutes=2),
            "text": "Второй одновременный.",
        },
        "reply-source": {
            "id": "reply-source",
            "conversation_id": "conversation",
            "sender_id": "b",
            "sent_at": target_at - timedelta(minutes=1),
            "text": "Это ответ.",
        },
        "empty": {
            "id": "empty",
            "conversation_id": "conversation",
            "sender_id": "b",
            "sent_at": target_at - timedelta(seconds=30),
            "text": "",
        },
        "other-chat": {
            "id": "other-chat",
            "conversation_id": "other",
            "sender_id": "b",
            "sent_at": target_at - timedelta(minutes=1),
            "text": "Другой чат.",
        },
        "target": target,
    }
    dialogue_acts = {
        "target": frozenset({"QUESTION"}),
        "early": frozenset({"STATEMENT"}),
        "tie-a": frozenset({"QUESTION"}),
        "tie-b": frozenset({"QUESTION"}),
        "reply-source": frozenset({"QUESTION"}),
        "empty": frozenset({"QUESTION"}),
        "other-chat": frozenset({"QUESTION"}),
    }
    cases = [
        (set(), {"status": "unavailable"}),
        ({"reply-source"}, {"status": "unavailable"}),
        (set(), {"status": "resolved"}),
        ({"reply-source"}, {"status": "resolved"}),
    ]
    for reply_ids, dependency in cases:
        expected = _naive_matched_nonresponse(
            messages,
            target=target,
            responder_id="b",
            explicit_reply_source_ids=reply_ids,
            dialogue_acts=dialogue_acts,
            dialogue_act_dependency=dependency,
        )
        actual = InteractionDynamicsService._matched_nonresponse(
            messages,
            target=target,
            responder_id="b",
            explicit_reply_source_ids=reply_ids,
            dialogue_acts=dialogue_acts,
            dialogue_act_dependency=dependency,
        )
        assert actual[1] == expected[1]
        assert (None if actual[0] is None else actual[0]["id"]) == (
            None if expected[0] is None else expected[0]["id"]
        )

    observations = [
        (1.0, True),
        (1.0, False),
        (2.5, True),
        (4.0, False),
        (4.0, True),
        (7.0, True),
    ]
    actual_curve = InteractionDynamicsService._kaplan_meier(observations)
    expected_curve = _naive_kaplan_meier(observations)
    assert actual_curve == expected_curve
    assert InteractionDynamicsService._survival_at(actual_curve, 0.5) == 1.0
    assert InteractionDynamicsService._survival_at(actual_curve, 2.5) == expected_curve[1][
        "survival"
    ]
    assert InteractionDynamicsService._survival_at(actual_curve, 9.0) == expected_curve[-1][
        "survival"
    ]


def test_statistical_synthesis_registered_monte_carlo_fields_match_naive_scoring(
    db_session: Session,
    tmp_path: Path,
) -> None:
    names = [("Анна", "anna"), ("Борис", "boris"), ("Вера", "vera"), ("Глеб", "gleb")]
    messages = []
    for index in range(60):
        name, sender_id = names[index % len(names)]
        item: dict[str, object] = {
            "id": index + 1,
            "type": "message",
            "date": f"2025-01-{index // 24 + 1:02d}T{index % 24:02d}:00:00+00:00",
            "from": name,
            "from_id": sender_id,
            "text": (
                "Почему проверяем данные?"
                if index % 4 == 0
                else "Проверяем данные перед решением."
            ),
        }
        if index % 2 == 1:
            item["reply_to_message_id"] = index
        messages.append(item)
    corpus = _import_payload(db_session, tmp_path, messages, name="stats-streaming-parity")
    service = StatisticalSynthesisService(
        db_session,
        population_store=ContentAddressedStore(tmp_path / "population-objects"),
    )
    artifact = service.build(corpus.id)
    payload = artifact.payload
    nulls = payload["null_models"]
    assert "mmctest" not in json.dumps(payload, ensure_ascii=False)
    assert nulls["status"] == "available"

    snapshot_messages = service._messages(artifact.snapshot_id)
    events = service._events(artifact.snapshot_id, snapshot_messages)
    opportunity_set = db_session.get(OpportunitySet, payload["opportunity_set_id"])
    assert opportunity_set is not None
    risk_sets = OpportunityService(db_session).risk_sets_by_message(opportunity_set.id)
    family = StatisticalSynthesisService._dyad_family(events, risk_sets, opportunity_set)
    sample = NullModelEngine.receiver_worlds(
        events,
        risk_sets,
        opportunity_set,
        requested_draws=family.monte_carlo.execution_draws,
        seed=family.monte_carlo.seed_schedule[0],
        proposal_cap=family.monte_carlo.proposal_cap or family.monte_carlo.execution_draws,
    )
    observed = Counter(
        (event.sender_id, event.observed_receiver_id) for event in sample.events
    )
    tests_by_member = {item["family_member_id"]: item for item in nulls["tests"]}
    raw_p_by_member: dict[str, float | None] = {}
    for member in family.test_universe:
        source = member.metadata["source_id"]
        target = member.metadata["target_id"]
        count = observed.get((source, target), 0)
        null = [
            float(
                sum(
                    event.sender_id == source and receiver_id == target
                    for event, receiver_id in zip(sample.events, world, strict=True)
                )
            )
            for world in sample.worlds
        ]
        mean = sum(null) / len(null)
        sd = float(np.std(null, ddof=1)) if len(null) > 1 else 0.0
        extreme = sum(value >= count for value in null)
        raw_p = (extreme + 1) / (len(null) + 1)
        raw_p_by_member[member.id] = raw_p
        actual = tests_by_member[member.id]
        assert actual["event_count"] == count
        assert actual["observed"] == float(count)
        assert actual["null_mean"] == mean
        assert actual["null_sd"] == sd
        assert actual["z_score"] == ((count - mean) / sd if sd else None)
        assert actual["one_sided_p"] == raw_p
        assert actual["valid_null_draws"] == len(null)
    corrections, correction_status = adjust_family_p_values(raw_p_by_member, family)
    assert nulls["correction_status"] == correction_status
    for member_id, correction in corrections.items():
        actual = tests_by_member[member_id]
        assert actual["adjusted_p"] == correction["adjusted_p"]
        assert actual["raw_p"] == correction["raw_p"]
        assert actual["correction"] == "holm"


def test_mmctest_screen_clear_rejections() -> None:
    worlds = [[0.0, 0.0, 0.0] for _ in range(2000)]
    result = mmctest_screen(["alpha", "beta", "gamma"], [9.0, 9.0, 9.0], worlds, b_max=2000)
    assert result["algorithm"] == "mmctest_gandy_hahn_2014"
    assert result["rejected"] == ["alpha", "beta", "gamma"]
    assert result["non_rejected"] == []
    assert result["undecided"] == []
    assert result["truncated"] is False
    assert result["decision_only"] is True


def test_mmctest_screen_clear_non_rejections() -> None:
    worlds = [[8.0, 8.0] for _ in range(200)]
    result = mmctest_screen(["left", "right"], [0.0, 0.0], worlds, b_max=200)
    assert result["algorithm"] == "mmctest_gandy_hahn_2014"
    assert result["rejected"] == []
    assert result["non_rejected"] == ["left", "right"]
    assert result["undecided"] == []
    assert result["truncated"] is False


def test_mmctest_screen_borderline_undecided_at_cap() -> None:
    worlds = [[0.0] for _ in range(12)]
    result = mmctest_screen(["border"], [4.0], worlds, b_max=12)
    assert result["algorithm"] == "mmctest_gandy_hahn_2014"
    assert result["rejected"] == []
    assert result["non_rejected"] == []
    assert result["undecided"] == ["border"]
    assert result["realized_draws"] == 12
    assert result["truncated"] is True


def test_mmctest_screen_holm_and_bh_are_decision_only_and_do_not_replace_registered_p(
    db_session: Session,
    tmp_path: Path,
) -> None:
    names = [("Анна", "anna"), ("Борис", "boris"), ("Вера", "vera"), ("Глеб", "gleb")]
    messages = []
    for index in range(60):
        name, sender_id = names[index % len(names)]
        item: dict[str, object] = {
            "id": index + 1,
            "type": "message",
            "date": f"2025-01-{index // 24 + 1:02d}T{index % 24:02d}:00:00+00:00",
            "from": name,
            "from_id": sender_id,
            "text": (
                "Почему проверяем данные?"
                if index % 4 == 0
                else "Проверяем данные перед решением."
            ),
        }
        if index % 2 == 1:
            item["reply_to_message_id"] = index
        messages.append(item)
    corpus = _import_payload(db_session, tmp_path, messages, name="stats-mmctest-safety")
    service = StatisticalSynthesisService(
        db_session,
        population_store=ContentAddressedStore(tmp_path / "population-objects"),
    )
    artifact = service.build(corpus.id)
    registered = [
        {
            "family_member_id": item["family_member_id"],
            "one_sided_p": item["one_sided_p"],
            "null_mean": item["null_mean"],
            "null_sd": item["null_sd"],
            "z_score": item["z_score"],
            "adjusted_p": item["adjusted_p"],
            "correction": item["correction"],
        }
        for item in artifact.payload["null_models"]["tests"]
    ]

    worlds = []
    for index in range(8000):
        worlds.append(
            [
                1.0 if (index % 100) == 0 else 0.0,
                1.0 if (index % 100) < 3 else 0.0,
                1.0 if (index % 100) < 4 else 0.0,
            ]
        )
    holm = mmctest_screen(
        ["a", "b", "c"],
        [1.0, 1.0, 1.0],
        worlds,
        procedure="holm",
        b_max=8000,
    )
    bh = mmctest_screen(
        ["a", "b", "c"],
        [1.0, 1.0, 1.0],
        worlds,
        procedure="bh_fdr",
        b_max=8000,
    )
    replayed = service.build(corpus.id)
    replayed_registered = [
        {
            "family_member_id": item["family_member_id"],
            "one_sided_p": item["one_sided_p"],
            "null_mean": item["null_mean"],
            "null_sd": item["null_sd"],
            "z_score": item["z_score"],
            "adjusted_p": item["adjusted_p"],
            "correction": item["correction"],
        }
        for item in replayed.payload["null_models"]["tests"]
    ]

    assert holm["algorithm"] == "mmctest_gandy_hahn_2014"
    assert bh["algorithm"] == "mmctest_gandy_hahn_2014"
    assert set(holm) >= {"rejected", "non_rejected", "undecided", "algorithm"}
    assert set(bh) >= {"rejected", "non_rejected", "undecided", "algorithm"}
    assert "one_sided_p" not in holm
    assert "adjusted_p" not in holm
    assert "null_mean" not in bh
    assert holm["rejected"] != bh["rejected"] or holm["undecided"] != bh["undecided"]
    assert replayed.id == artifact.id
    assert replayed_registered == registered
    assert all(item["correction"] == "holm" for item in registered)
    assert "mmctest" not in json.dumps(replayed.payload, ensure_ascii=False)
