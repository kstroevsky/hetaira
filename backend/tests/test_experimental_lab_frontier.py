from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from prometheus_observatory.experimental_lab.frontier_archetypes import (
    STABILITY_FLOOR,
    choose_k,
    fit_archetypes,
    project_simplex,
)
from prometheus_observatory.experimental_lab.frontier_balance import (
    PERMUTATIONS as BALANCE_PERMUTATIONS,
)
from prometheus_observatory.experimental_lab.frontier_balance import (
    _edges_from_day_counts,
    compute_signed_balance,
    count_triads,
    day_bootstrap_balance_ci,
    day_hard_pair_counts,
    manski_interval,
    signed_graph,
)
from prometheus_observatory.experimental_lab.frontier_bt import (
    BOOTSTRAP_DRAWS as BT_BOOTSTRAP_DRAWS,
)
from prometheus_observatory.experimental_lab.frontier_bt import (
    bootstrap_bt,
    fit_bradley_terry,
)
from prometheus_observatory.experimental_lab.frontier_csd import (
    BOOTSTRAP_DRAWS as CSD_BOOTSTRAP_DRAWS,
)
from prometheus_observatory.experimental_lab.frontier_csd import (
    PERMUTATIONS as CSD_PERMUTATIONS,
)
from prometheus_observatory.experimental_lab.frontier_csd import (
    active_day_values,
    day_bootstrap_rise_ci,
    kendall_tau,
    lag1_acf,
    rolling_variance,
)
from prometheus_observatory.experimental_lab.frontier_service import (
    get_archetypes,
    get_csd,
    get_signed_balance,
    get_uptake_board,
    run_experimental_lab_frontier,
)
from prometheus_observatory.experimental_lab.gate import (
    CONSENT_TEXT_VERSION,
    LabDisabledError,
    LabNotFoundError,
    LabSubmoduleDisabledError,
    intervals_overlap,
)
from prometheus_observatory.experimental_lab.service import update_lab_settings
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.models import (
    AnalysisRun,
    Annotation,
    Corpus,
    Message,
    Participant,
    PersonProfileSettings,
    new_id,
    now_utc,
)
from prometheus_observatory.models_profiles import (
    LabArchetype,
    LabArchetypeWeight,
    LabBtScore,
    LabCsdWindow,
    PortraitTrial,
    SignedTriadDiagnostic,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.tone.stance import (
    build_stance_snapshot_context,
    pair_signs,
)

REPO = Path(__file__).resolve().parents[2]
PYTHON = sys.executable


def _import_json(
    session: Session,
    tmp_path: Path,
    corpus: Corpus,
    messages: list[dict],
    *,
    chat_id: str = "lab-frontier",
    filename: str = "export.json",
) -> str:
    store = ContentAddressedStore(tmp_path / f"store_{corpus.id}_{filename}")
    payload = {"id": chat_id, "name": "Фронтир", "messages": messages}
    obj = store.put_stream(io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8")))
    result = ImportService(session).import_object(
        corpus, obj, filename, "application/json", "telegram"
    )
    session.commit()
    return result.snapshot_id


def _msg(
    msg_id: int,
    when: datetime,
    name: str | None,
    uid: str | None,
    text: str,
    **extra: object,
) -> dict:
    row: dict = {
        "id": msg_id,
        "type": "message",
        "date": when.isoformat(),
        "from": name,
        "from_id": uid,
        "text": text,
    }
    row.update(extra)
    return row


def _enable(session: Session, corpus_id: str, **flags: bool) -> None:
    payload: dict = {
        "lab_enabled": True,
        "consent_text_version": CONSENT_TEXT_VERSION,
        "consented_at": datetime(2024, 6, 1, tzinfo=UTC),
        "consent_boxes": [True, True, True, True],
        "csd_patterns": False,
        "bradley_terry": False,
        "cutler_breiman": False,
        "signed_balance": False,
    }
    payload.update(flags)
    update_lab_settings(session, corpus_id, **payload)
    session.commit()


def _person(session: Session, corpus_id: str, name: str) -> Participant:
    person = session.scalar(
        select(Participant).where(
            Participant.corpus_id == corpus_id, Participant.display_name == name
        )
    )
    assert person is not None
    return person


def _annotate_tone(session: Session, snapshot_id: str, message_id: str, label: str) -> None:
    run = AnalysisRun(
        snapshot_id=snapshot_id,
        run_type="frontier-stance",
        status="completed",
        configuration={},
    )
    session.add(run)
    session.flush()
    session.add(
        Annotation(
            snapshot_id=snapshot_id,
            run_id=run.id,
            object_type="message",
            object_id=message_id,
            kind="tone_of_thing",
            value={"label": label},
            evidence=[],
            status="confirmed",
            provenance={"source": "invented-test"},
        )
    )
    session.flush()


def _csd_archive(*, skip_odd_calendar: bool = False) -> list[dict]:
    base = datetime(2024, 6, 1, 12, 0, tzinfo=UTC)
    rows: list[dict] = []
    msg_id = 1
    active = 0
    calendar = 0
    while active < 56:
        if skip_odd_calendar and calendar % 2 == 1:
            calendar += 1
            continue
        when = base + timedelta(days=calendar)
        if active < 40:
            copies = 2
            hour = 12
            text = "Спокойная дневная реплика про заметки."
        else:
            copies = 2 + (active % 7)
            hour = 2 if active % 2 == 0 else 12
            text = "Кажется я устал и пишу длиннее обычного вечером."
        for copy in range(copies):
            rows.append(
                _msg(
                    msg_id,
                    when.replace(hour=hour, minute=copy),
                    "Анна",
                    "u1",
                    text,
                )
            )
            msg_id += 1
        rows.append(
            _msg(msg_id, when.replace(hour=13), "Борис", "u2", "Короткий ответ Бориса.")
        )
        msg_id += 1
        active += 1
        calendar += 1
    rows.append(
        _msg(msg_id, base + timedelta(days=calendar), "Deleted Account", None, "без автора")
    )
    return rows


def _csd_counts(*, drifting: bool) -> list[int]:
    counts: list[int] = []
    for day in range(56):
        if day < 40:
            counts.append(3 + (day % 2))
        elif drifting:
            counts.append(4 + (day - 40) + (3 if day % 3 == 0 else 0))
        else:
            counts.append(3 + (day % 2))
    return counts


def _csd_pattern_archive(*, chat_wide: bool) -> list[dict]:
    base = datetime(2024, 6, 1, 12, 0, tzinfo=UTC)
    people = [("Анна", "u1"), ("Борис", "u2"), ("Вера", "u3"), ("Глеб", "u4")]
    rows: list[dict] = []
    msg_id = 1
    anna_counts = _csd_counts(drifting=True)
    stable_counts = _csd_counts(drifting=False)
    for day in range(56):
        when = base + timedelta(days=day)
        for name, uid in people:
            copies = anna_counts[day] if name == "Анна" or chat_wide else stable_counts[day]
            hour = 2 if (name == "Анна" or chat_wide) and day >= 40 and day % 2 == 0 else 12
            for copy in range(copies):
                rows.append(
                    _msg(
                        msg_id,
                        when.replace(hour=hour, minute=copy),
                        name,
                        uid,
                        "Реплика про заметки этого дня.",
                    )
                )
                msg_id += 1
    return rows


def _bt_archive() -> list[dict]:
    base = datetime(2024, 6, 1, 12, 0, tzinfo=UTC)
    rows: list[dict] = []
    msg_id = 1
    for day in range(22):
        when = base + timedelta(days=day)
        anna_id = msg_id
        rows.append(_msg(msg_id, when.replace(hour=12), "Анна", "u1", "Тема Анны."))
        msg_id += 1
        boris_id = msg_id
        rows.append(_msg(msg_id, when.replace(hour=13), "Борис", "u2", "Тема Бориса."))
        msg_id += 1
        rows.append(_msg(msg_id, when.replace(hour=14), "Вера", "u3", "Тема Веры."))
        msg_id += 1
        rows.append(
            _msg(
                msg_id,
                when.replace(hour=15),
                "Борис",
                "u2",
                "Ответ Бориса Анне.",
                reply_to_message_id=anna_id,
            )
        )
        msg_id += 1
        rows.append(
            _msg(
                msg_id,
                when.replace(hour=16),
                "Вера",
                "u3",
                "Ответ Веры Анне.",
                reply_to_message_id=anna_id,
            )
        )
        msg_id += 1
        rows.append(
            _msg(
                msg_id,
                when.replace(hour=17),
                "Вера",
                "u3",
                "Ответ Веры Борису.",
                reply_to_message_id=boris_id,
            )
        )
        msg_id += 1
    return rows


def _aa_archive() -> list[dict]:
    base = datetime(2024, 6, 1, 12, 0, tzinfo=UTC)
    rows: list[dict] = []
    msg_id = 1
    styles = {
        "Анна": ("u1", "Я подробно разбираю длинную мысль и держу нить несколько предложений."),
        "Борис": ("u2", "Ок."),
        "Вера": ("u3", "Кажется может быть я не уверена в этой короткой реплике."),
        "Глеб": ("u4", "Ночная запись после полуночи про тишину."),
    }
    hours = {"Анна": 12, "Борис": 13, "Вера": 14, "Глеб": 2}
    for day in range(22):
        when = base + timedelta(days=day)
        for name, (uid, text) in styles.items():
            copies = 4 if name == "Анна" else 1
            for copy in range(copies):
                rows.append(
                    _msg(
                        msg_id,
                        when.replace(hour=hours[name], minute=copy),
                        name,
                        uid,
                        text,
                    )
                )
                msg_id += 1
    return rows


def _bt_topic_continuation_archive() -> list[dict]:
    base = datetime(2024, 6, 1, 12, 0, tzinfo=UTC)
    rows: list[dict] = []
    msg_id = 1
    for day in range(22):
        when = base + timedelta(days=day)
        rows.append(_msg(msg_id, when.replace(hour=12, minute=0), "Анна", "u1", "Тема дня."))
        msg_id += 1
        rows.append(
            _msg(msg_id, when.replace(hour=12, minute=2), "Борис", "u2", "Продолжаю ту же тему.")
        )
        msg_id += 1
        rows.append(
            _msg(msg_id, when.replace(hour=12, minute=4), "Вера", "u3", "И я продолжаю тему.")
        )
        msg_id += 1
        rows.append(
            _msg(msg_id, when.replace(hour=12, minute=6), "Анна", "u1", "Ещё одно продолжение.")
        )
        msg_id += 1
    return rows


def _bt_split_talk_archive() -> list[dict]:
    base = datetime(2024, 6, 1, 12, 0, tzinfo=UTC)
    rows: list[dict] = []
    msg_id = 1
    speakers = [("Анна", "u1"), ("Борис", "u2"), ("Вера", "u3"), ("Анна", "u1")]
    for day in range(22):
        when = base + timedelta(days=day)
        for index, (name, uid) in enumerate(speakers):
            rows.append(
                _msg(
                    msg_id,
                    when.replace(hour=12, minute=index * 15),
                    name,
                    uid,
                    f"Отдельная реплика {name}.",
                )
            )
            msg_id += 1
    return rows


def _prior_speaker_balance_archive() -> list[dict]:
    base = datetime(2024, 6, 1, 12, 0, tzinfo=UTC)
    rows: list[dict] = []
    msg_id = 1
    for day in range(4):
        when = base + timedelta(days=day)
        boris_id = msg_id
        rows.append(_msg(msg_id, when.replace(hour=12), "Борис", "u2", "Реплика Бориса."))
        msg_id += 1
        rows.append(_msg(msg_id, when.replace(hour=13), "Вера", "u3", "Реплика Веры."))
        msg_id += 1
        rows.append(
            _msg(
                msg_id,
                when.replace(hour=14),
                "Анна",
                "u1",
                "Ответ Анны Борису.",
                reply_to_message_id=boris_id,
            )
        )
        msg_id += 1
        rows.append(_msg(msg_id, when.replace(hour=15), "Борис", "u2", "Продолжение Бориса."))
        msg_id += 1
        rows.append(_msg(msg_id, when.replace(hour=16), "Вера", "u3", "Продолжение Веры."))
        msg_id += 1
    return rows


def _balance_archive(*, cue_only: bool) -> list[dict]:
    base = datetime(2024, 6, 1, 12, 0, tzinfo=UTC)
    rows: list[dict] = []
    msg_id = 1
    names = [("Анна", "u1"), ("Борис", "u2"), ("Вера", "u3")]
    text = "согласен, поддерживаю" if cue_only else "ответ по существу"
    last_ids: dict[str, int] = {}
    for day in range(4):
        when = base + timedelta(days=day)
        last_ids = {}
        for hour, (name, uid) in enumerate(names, start=12):
            rows.append(_msg(msg_id, when.replace(hour=hour), name, uid, f"Реплика {name}."))
            last_ids[name] = msg_id
            msg_id += 1
        pairs = [("Анна", "Борис"), ("Борис", "Вера"), ("Вера", "Анна")]
        for offset, (src, dst) in enumerate(pairs):
            uid = dict(names)[src]
            rows.append(
                _msg(
                    msg_id,
                    when.replace(hour=16, minute=offset),
                    src,
                    uid,
                    text,
                    reply_to_message_id=last_ids[dst],
                )
            )
            msg_id += 1
    return rows


def test_csd_pure_indicators_detect_drift_and_skip_missing_days() -> None:
    stable = [1.0, 1.1, 0.9, 1.05, 0.95, 1.02, 0.98, 1.0]
    drifting = [0.2, 0.4, 0.9, 1.6, 2.4, 3.5, 4.8, 6.2, 7.9, 9.5]
    assert rolling_variance(drifting) > rolling_variance(stable)
    assert lag1_acf(drifting) is not None
    assert lag1_acf(drifting) > 0.8
    assert kendall_tau(drifting) is not None
    assert kendall_tau(drifting) > 0.9
    assert CSD_PERMUTATIONS == 1000
    assert CSD_BOOTSTRAP_DRAWS == 1000
    rise = day_bootstrap_rise_ci(
        [3.0, 4.0] * 20,
        [float(4 + i) for i in range(14)],
        seed=b"csd-boot",
        draws=80,
    )
    assert rise["var_low"] is not None
    assert rise["var_high"] is not None
    assert rise["var_low"] <= rise["var_high"]
    day_map = {0: 2.0, 2: 3.0, 4: 2.5}
    days, values = active_day_values(day_map)
    assert days == [0, 2, 4]
    assert values == [2.0, 3.0, 2.5]
    assert 0.0 not in values
    assert rolling_variance(values) == rolling_variance([2.0, 3.0, 2.5])


def test_bradley_terry_recovers_ranking_and_simplex_weights() -> None:
    people = ["a", "b", "c"]
    comparisons = [("a", "b")] * 12 + [("a", "c")] * 10 + [("b", "c")] * 8
    scores = fit_bradley_terry(people, comparisons)
    assert scores["a"] > scores["b"] > scores["c"]
    assert BT_BOOTSTRAP_DRAWS == 1000
    bands = bootstrap_bt(people, comparisons, seed=b"bt-bands", draws=40)
    assert bands["a"]["rank_low"] is not None
    close = [("a", "b")] * 6 + [("b", "a")] * 5 + [("b", "c")] * 6 + [("c", "b")] * 5
    close += [("a", "c")] * 6 + [("c", "a")] * 5
    closed = bootstrap_bt(["a", "b", "c"], close, seed=b"bt-close", draws=80)
    if intervals_overlap(
        closed["a"]["pi_low"],
        closed["a"]["pi_high"],
        closed["b"]["pi_low"],
        closed["b"]["pi_high"],
    ) and intervals_overlap(
        closed["b"]["pi_low"],
        closed["b"]["pi_high"],
        closed["c"]["pi_low"],
        closed["c"]["pi_high"],
    ):
        assert closed["a"]["rank_low"] == closed["c"]["rank_low"]
        assert closed["a"]["rank_high"] == closed["c"]["rank_high"]
    weights = project_simplex(np.array([0.2, -0.4, 1.3]))
    assert np.all(weights >= -1e-12)
    assert abs(float(np.sum(weights)) - 1.0) < 1e-9
    matrix = np.array(
        [
            [0.0, 0.0],
            [1.0, 0.0],
            [0.0, 1.0],
            [0.9, 0.1],
            [0.1, 0.9],
        ],
        dtype=float,
    )
    _z, mix, _c, rss = fit_archetypes(matrix, 3, seed=b"01234567")
    assert rss >= 0.0
    for col in range(mix.shape[1]):
        column = mix[:, col]
        assert np.all(column >= -1e-9)
        assert abs(float(np.sum(column)) - 1.0) < 1e-6


def test_signed_triad_counts_on_hard_triangle() -> None:
    people = ["a", "b", "c"]
    plus = {("a", "b"): 1, ("a", "c"): 1, ("b", "c"): 1}
    counts = count_triads(people, plus)
    assert counts["t_ppp"] == 1
    assert counts["hard_triangles"] == 1
    mixed = {("a", "b"): 1, ("a", "c"): 1, ("b", "c"): -1}
    mixed_counts = count_triads(people, mixed)
    assert mixed_counts["t_ppm"] == 1
    assert BALANCE_PERMUTATIONS == 1000
    manski_low, manski_high = manski_interval(
        ["a", "b", "c", "d"],
        plus,
        [("a", "d"), ("b", "d"), ("c", "d")],
    )
    assert manski_low is not None and manski_high is not None
    assert 0.0 < manski_low <= manski_high <= 1.0
    assert not (manski_low == 0.0 and manski_high == 1.0)


def test_default_off_and_per_toggle_gating(db_session: Session, tmp_path: Path) -> None:
    corpus = Corpus(name="Фронтир выкл")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(db_session, tmp_path, corpus, _bt_archive())
    with pytest.raises(LabDisabledError) as raised:
        run_experimental_lab_frontier(db_session, corpus.id, snapshot_id)
    assert raised.value.http_status == 404
    _enable(db_session, corpus.id, bradley_terry=False, csd_patterns=False)
    run_experimental_lab_frontier(db_session, corpus.id, snapshot_id)
    db_session.commit()
    person = _person(db_session, corpus.id, "Анна")
    with pytest.raises(LabSubmoduleDisabledError) as blocked:
        get_csd(db_session, corpus.id, snapshot_id, person.id)
    assert blocked.value.http_status == 404
    with pytest.raises(LabSubmoduleDisabledError):
        get_uptake_board(db_session, corpus.id, snapshot_id)
    with pytest.raises(LabSubmoduleDisabledError):
        get_archetypes(db_session, corpus.id, snapshot_id)
    with pytest.raises(LabSubmoduleDisabledError):
        get_signed_balance(db_session, corpus.id, snapshot_id)


def test_csd_run_records_shift_without_zero_imputation(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="CSD ряд")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(
        db_session, tmp_path, corpus, _csd_archive(skip_odd_calendar=True)
    )
    _enable(db_session, corpus.id, csd_patterns=True)
    run_experimental_lab_frontier(db_session, corpus.id, snapshot_id)
    db_session.commit()
    anna = _person(db_session, corpus.id, "Анна")
    payload = get_csd(db_session, corpus.id, snapshot_id, anna.id)
    assert payload["items"]
    activity = next(item for item in payload["items"] if item["signal_key"] == "activity")
    assert activity["evidence"]["imputed_missing_days"] is False
    assert activity["evidence"]["active_days"] == 56
    assert activity["evidence"]["calendar_span"] > activity["evidence"]["active_days"]
    assert activity["var_window"] is not None
    assert activity["acf_window"] is not None
    assert "kendall_tau_var" in activity["evidence"]
    assert "perm_p_var" in activity["evidence"]
    if activity["state"] != "little_data":
        assert activity["boot_low"] is not None
        assert activity["boot_high"] is not None
        assert activity["evidence"]["bootstrap_draws"] == 1000
        assert activity["boot_low"] != activity["evidence"].get("var_rise_mad")
    assert activity["competing"]["clinical_use"] is False
    assert activity["competing"]["explanations"]
    unresolved = db_session.scalar(
        select(func.count()).select_from(LabCsdWindow).where(
            LabCsdWindow.snapshot_id == snapshot_id,
            LabCsdWindow.participant_id.is_(None),
        )
    )
    assert unresolved == 0


def test_bt_ranking_recovery_and_bootstrap_bands(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="BT доска")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(db_session, tmp_path, corpus, _bt_archive())
    _enable(db_session, corpus.id, bradley_terry=True)
    run_experimental_lab_frontier(db_session, corpus.id, snapshot_id)
    db_session.commit()
    board = get_uptake_board(db_session, corpus.id, snapshot_id)
    shown = [item for item in board["items"] if item["state"] == "shown"]
    assert len(shown) == 3
    by_name = {
        _person(db_session, corpus.id, name).id: name for name in ("Анна", "Борис", "Вера")
    }
    ranked = sorted(shown, key=lambda item: -(item["pi"] or 0.0))
    assert by_name[ranked[0]["participant_id"]] == "Анна"
    for item in shown:
        assert item["rank_low"] is not None
        assert item["rank_high"] is not None
        assert item["rank_low"] <= item["rank_high"]
        assert "власть" not in item["caveat"] or "не власть" in item["caveat"]
        assert item["pi_note"] == "reply_uptake"


def test_bt_topic_continuation_counts_without_reply_or_quote(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="BT продолжение темы")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(
        db_session,
        tmp_path,
        corpus,
        _bt_topic_continuation_archive(),
        chat_id="bt-topic",
        filename="bt-topic.json",
    )
    _enable(db_session, corpus.id, bradley_terry=True)
    run_experimental_lab_frontier(db_session, corpus.id, snapshot_id)
    db_session.commit()
    board = get_uptake_board(db_session, corpus.id, snapshot_id)
    shown = [item for item in board["items"] if item["state"] == "shown"]
    assert len(shown) == 3
    assert any(int(item["n_comparisons"] or 0) > 0 for item in shown)
    assert any(item["pi"] is not None for item in shown)
    stored = list(
        db_session.scalars(select(LabBtScore).where(LabBtScore.snapshot_id == snapshot_id))
    )
    assert stored
    assert any(int(row.n_comparisons or 0) > 0 for row in stored)
    assert any(row.pi is not None for row in stored)

    split_corpus = Corpus(name="BT разрыв нити")
    db_session.add(split_corpus)
    db_session.commit()
    split_snap = _import_json(
        db_session,
        tmp_path,
        split_corpus,
        _bt_split_talk_archive(),
        chat_id="bt-split",
        filename="bt-split.json",
    )
    _enable(db_session, split_corpus.id, bradley_terry=True)
    run_experimental_lab_frontier(db_session, split_corpus.id, split_snap)
    db_session.commit()
    split_board = get_uptake_board(db_session, split_corpus.id, split_snap)
    split_shown = [item for item in split_board["items"] if item["state"] == "shown"]
    assert split_shown
    assert all(int(item["n_comparisons"] or 0) == 0 for item in split_shown)


def test_archetype_weights_are_convex(db_session: Session, tmp_path: Path) -> None:
    corpus = Corpus(name="AA углы")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(db_session, tmp_path, corpus, _aa_archive())
    _enable(db_session, corpus.id, cutler_breiman=True)
    run_experimental_lab_frontier(db_session, corpus.id, snapshot_id)
    db_session.commit()
    payload = get_archetypes(db_session, corpus.id, snapshot_id)
    assert payload["corners"]
    assert payload["people"]
    for person in payload["people"]:
        weights = [item["weight"] for item in person["weights"]]
        assert weights
        assert all(weight >= -1e-9 for weight in weights)
        assert abs(sum(weights) - 1.0) < 1e-6
        assert "мягкая смесь" in person["caveat"]
    stored = list(
        db_session.scalars(
            select(LabArchetypeWeight).where(LabArchetypeWeight.snapshot_id == snapshot_id)
        )
    )
    assert stored
    assert all(row.weight >= -1e-9 for row in stored)


def test_signed_balance_ignores_weak_cues_and_counts_hard_signs(
    db_session: Session, tmp_path: Path
) -> None:
    weak_corpus = Corpus(name="Баланс слабый")
    db_session.add(weak_corpus)
    db_session.commit()
    weak_snap = _import_json(
        db_session, tmp_path, weak_corpus, _balance_archive(cue_only=True), chat_id="weak"
    )
    _enable(db_session, weak_corpus.id, signed_balance=True)
    run_experimental_lab_frontier(db_session, weak_corpus.id, weak_snap)
    db_session.commit()
    weak = get_signed_balance(db_session, weak_corpus.id, weak_snap)
    assert weak["state"] == "unavailable"
    assert weak["t_ppp"] == 0
    assert weak["t_ppm"] == 0
    assert weak["balance_rate"] is None

    hard_corpus = Corpus(name="Баланс жёсткий")
    db_session.add(hard_corpus)
    db_session.commit()
    hard_snap = _import_json(
        db_session,
        tmp_path,
        hard_corpus,
        _balance_archive(cue_only=False),
        chat_id="hard",
        filename="hard.json",
    )
    messages = list(
        db_session.scalars(
            select(Message)
            .join(Participant, Participant.id == Message.sender_id)
            .where(Participant.corpus_id == hard_corpus.id)
            .order_by(Message.sent_at.asc(), Message.id.asc())
        )
    )
    reply_messages = [row for row in messages if row.reply_to_external_id]
    assert reply_messages
    for row in reply_messages:
        _annotate_tone(db_session, hard_snap, row.id, "хорошо")
    db_session.commit()
    _enable(db_session, hard_corpus.id, signed_balance=True)
    run_experimental_lab_frontier(db_session, hard_corpus.id, hard_snap)
    db_session.commit()
    hard = get_signed_balance(db_session, hard_corpus.id, hard_snap)
    assert hard["t_ppp"] == 1
    assert hard["t_ppm"] == 0
    assert hard["t_pmm"] == 0
    assert hard["t_mmm"] == 0
    assert hard["state"] in {"little_data", "shown"}
    stored = db_session.scalar(
        select(SignedTriadDiagnostic).where(SignedTriadDiagnostic.snapshot_id == hard_snap)
    )
    assert stored is not None
    assert stored.t_ppp == 1
    assert hard["low"] is not None
    assert hard["high"] is not None
    assert hard["low"] <= hard["balance_rate"] <= hard["high"]
    assert hard["null_p"] is not None


def test_signed_balance_bootstrap_uses_prior_speaker_addressing(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus = Corpus(name="Баланс prior speaker")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(
        db_session,
        tmp_path,
        corpus,
        _prior_speaker_balance_archive(),
        chat_id="prior-speaker",
        filename="prior-speaker.json",
    )
    messages = list(
        db_session.scalars(
            select(Message)
            .join(Participant, Participant.id == Message.sender_id)
            .where(Participant.corpus_id == corpus.id)
            .order_by(Message.sent_at.asc(), Message.id.asc())
        )
    )
    anna = _person(db_session, corpus.id, "Анна")
    boris = _person(db_session, corpus.id, "Борис")
    vera = _person(db_session, corpus.id, "Вера")
    for row in messages:
        if (row.sender_id == anna.id and row.reply_to_external_id) or row.sender_id in {
            boris.id,
            vera.id,
        }:
            _annotate_tone(db_session, snapshot_id, row.id, "хорошо")
    db_session.commit()
    anna_vera = pair_signs(db_session, corpus.id, snapshot_id, anna.id, vera.id)
    assert int(anna_vera["hard_pos"]) > 0
    people = sorted([anna.id, boris.id, vera.id])
    _enable(db_session, corpus.id, signed_balance=True)
    run_experimental_lab_frontier(db_session, corpus.id, snapshot_id)
    db_session.commit()
    point_edges, _meta, _unresolved = signed_graph(
        db_session, corpus.id, snapshot_id, people
    )
    day_counts = day_hard_pair_counts(db_session, corpus.id, snapshot_id, people)
    summed = _edges_from_day_counts(day_counts, sorted(day_counts))
    assert summed == point_edges
    assert len(point_edges) == 3
    hard = get_signed_balance(db_session, corpus.id, snapshot_id)
    assert hard["t_ppp"] == 1
    assert hard["balance_rate"] is not None
    boot_low, boot_high = day_bootstrap_balance_ci(people, day_counts, seed=b"prior-boot")
    if boot_low is None or boot_high is None:
        assert hard["low"] is None
        assert hard["high"] is None
    else:
        assert hard["low"] is not None
        assert hard["high"] is not None

    monkeypatch.setattr(
        "prometheus_observatory.experimental_lab.frontier_balance.day_bootstrap_balance_ci",
        lambda *args, **kwargs: (None, None),
    )
    run_experimental_lab_frontier(db_session, corpus.id, snapshot_id)
    db_session.commit()
    missing = get_signed_balance(db_session, corpus.id, snapshot_id)
    assert missing["balance_rate"] is not None
    assert missing["low"] is None
    assert missing["high"] is None


def test_reserved_profile_off_and_null_sender_excluded(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Исключения")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(db_session, tmp_path, corpus, _bt_archive())
    anna = _person(db_session, corpus.id, "Анна")
    boris = _person(db_session, corpus.id, "Борис")
    db_session.add(
        PersonProfileSettings(
            id=new_id(),
            corpus_id=corpus.id,
            participant_id=anna.id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=now_utc(),
        )
    )
    db_session.add(
        PortraitTrial(
            id=new_id(),
            corpus_id=corpus.id,
            run_id=new_id(),
            snapshot_id=snapshot_id,
            participant_id=boris.id,
            state="reserved",
            with_topics=False,
        )
    )
    db_session.commit()
    _enable(db_session, corpus.id, bradley_terry=True, csd_patterns=True)
    run_experimental_lab_frontier(db_session, corpus.id, snapshot_id)
    db_session.commit()
    bt_ids = {
        row.participant_id
        for row in db_session.scalars(
            select(LabBtScore).where(LabBtScore.snapshot_id == snapshot_id)
        )
    }
    assert anna.id not in bt_ids
    assert boris.id not in bt_ids
    with pytest.raises(LabNotFoundError):
        get_csd(db_session, corpus.id, snapshot_id, anna.id)
    board = get_uptake_board(db_session, corpus.id, snapshot_id)
    board_ids = {item["participant_id"] for item in board["items"]}
    assert anna.id not in board_ids
    assert boris.id not in board_ids


def test_cross_corpus_isolation(db_session: Session, tmp_path: Path) -> None:
    first = Corpus(name="Корпус А")
    second = Corpus(name="Корпус Б")
    db_session.add_all([first, second])
    db_session.commit()
    snap_a = _import_json(
        db_session, tmp_path, first, _bt_archive(), chat_id="a", filename="a.json"
    )
    snap_b = _import_json(
        db_session, tmp_path, second, _bt_archive(), chat_id="b", filename="b.json"
    )
    _enable(db_session, first.id, bradley_terry=True)
    _enable(db_session, second.id, bradley_terry=True)
    run_experimental_lab_frontier(db_session, first.id, snap_a)
    db_session.commit()
    rows_b = list(
        db_session.scalars(select(LabBtScore).where(LabBtScore.corpus_id == second.id))
    )
    assert rows_b == []
    with pytest.raises(LabNotFoundError):
        get_uptake_board(db_session, first.id, snap_b)
    board = get_uptake_board(db_session, first.id, snap_a)
    assert board["items"]
    for item in board["items"]:
        person = db_session.get(Participant, item["participant_id"])
        assert person is not None
        assert person.corpus_id == first.id


def test_pythonhashseed_determinism(db_session: Session, tmp_path: Path) -> None:
    corpus = Corpus(name="Детерминизм")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(db_session, tmp_path, corpus, _bt_archive())
    _enable(db_session, corpus.id, bradley_terry=True)
    run_experimental_lab_frontier(db_session, corpus.id, snapshot_id)
    db_session.commit()
    first = get_uptake_board(db_session, corpus.id, snapshot_id)
    digest = hashlib.sha256(
        json.dumps(first, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    ).hexdigest()
    script = (
        "import json,hashlib,sys;"
        "from sqlalchemy.orm import Session;"
        "from prometheus_observatory.database import create_configured_engine;"
        "from prometheus_observatory.experimental_lab.frontier_service import get_uptake_board;"
        f"engine=create_configured_engine('sqlite:///{tmp_path / 'test.db'}');"
        "session=Session(engine);"
        f"payload=get_uptake_board(session,'{corpus.id}','{snapshot_id}');"
        "print(hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False,"
        "default=str).encode()).hexdigest())"
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = str(REPO / "backend" / "src")
    env["PYTHONHASHSEED"] = "1"
    one = subprocess.check_output([PYTHON, "-c", script], env=env, text=True).strip()
    env["PYTHONHASHSEED"] = "2"
    two = subprocess.check_output([PYTHON, "-c", script], env=env, text=True).strip()
    assert one == two == digest


def test_csd_shown_requires_bootstrap_ci_and_chat_wide_veto(
    db_session: Session, tmp_path: Path
) -> None:
    shown_corpus = Corpus(name="CSD показано")
    db_session.add(shown_corpus)
    db_session.commit()
    shown_snap = _import_json(
        db_session,
        tmp_path,
        shown_corpus,
        _csd_pattern_archive(chat_wide=False),
        chat_id="csd-shown",
        filename="csd-shown.json",
    )
    _enable(db_session, shown_corpus.id, csd_patterns=True)
    run_experimental_lab_frontier(db_session, shown_corpus.id, shown_snap)
    db_session.commit()
    anna = _person(db_session, shown_corpus.id, "Анна")
    payload = get_csd(db_session, shown_corpus.id, shown_snap, anna.id)
    activity = next(item for item in payload["items"] if item["signal_key"] == "activity")
    assert activity["boot_low"] is not None
    assert activity["boot_high"] is not None
    assert activity["evidence"]["bootstrap_draws"] == 1000
    assert activity["evidence"]["chat_wide_joint_rise"] is False
    assert activity["state"] == "shown"
    assert activity["evidence"]["pattern"] == "csd_pattern"
    assert activity["boot_low"] > 0

    veto_corpus = Corpus(name="CSD чат")
    db_session.add(veto_corpus)
    db_session.commit()
    veto_snap = _import_json(
        db_session,
        tmp_path,
        veto_corpus,
        _csd_pattern_archive(chat_wide=True),
        chat_id="csd-veto",
        filename="csd-veto.json",
    )
    _enable(db_session, veto_corpus.id, csd_patterns=True)
    run_experimental_lab_frontier(db_session, veto_corpus.id, veto_snap)
    db_session.commit()
    veto_anna = _person(db_session, veto_corpus.id, "Анна")
    veto = get_csd(db_session, veto_corpus.id, veto_snap, veto_anna.id)
    veto_activity = next(item for item in veto["items"] if item["signal_key"] == "activity")
    assert veto_activity["evidence"]["chat_wide_joint_rise"] is True
    assert veto_activity["state"] != "shown"


def test_unstable_archetypes_write_zero_weights(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    noise = np.random.default_rng(0).normal(size=(6, 4))
    _k, _rss, stab, state = choose_k(noise, seed=b"aa-noise")
    if state != "shown":
        assert _k == 0
        assert all(value < STABILITY_FLOOR for value in stab.values())
    monkeypatch.setattr(
        "prometheus_observatory.experimental_lab.frontier_archetypes.STABILITY_FLOOR",
        1.01,
    )
    corpus = Corpus(name="AA неустойчиво")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(db_session, tmp_path, corpus, _aa_archive())
    _enable(db_session, corpus.id, cutler_breiman=True)
    run_experimental_lab_frontier(db_session, corpus.id, snapshot_id)
    db_session.commit()
    payload = get_archetypes(db_session, corpus.id, snapshot_id)
    weights = list(
        db_session.scalars(
            select(LabArchetypeWeight).where(LabArchetypeWeight.snapshot_id == snapshot_id)
        )
    )
    corners = list(
        db_session.scalars(select(LabArchetype).where(LabArchetype.snapshot_id == snapshot_id))
    )
    assert corners
    assert weights == []
    assert payload["people"] == []
    assert all(row.state in {"unstable", "unavailable"} for row in corners)


def _count_sql(session: Session, fn):
    engine = session.get_bind()
    counted = {"n": 0}

    def _before(*_args, **_kwargs) -> None:
        counted["n"] += 1

    event.listen(engine, "before_cursor_execute", _before)
    try:
        result = fn()
    finally:
        event.remove(engine, "before_cursor_execute", _before)
    return result, counted["n"]


def test_signed_balance_batch_parity_and_constant_queries(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Баланс batch")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(
        db_session,
        tmp_path,
        corpus,
        _prior_speaker_balance_archive(),
        chat_id="balance-batch",
        filename="balance-batch.json",
    )
    anna = _person(db_session, corpus.id, "Анна")
    boris = _person(db_session, corpus.id, "Борис")
    vera = _person(db_session, corpus.id, "Вера")
    people = sorted([anna.id, boris.id, vera.id])
    context = build_stance_snapshot_context(db_session, corpus.id, snapshot_id)
    for src in people:
        for dst in people:
            if src == dst:
                continue
            assert pair_signs(
                db_session, corpus.id, snapshot_id, src, dst, context=context
            ) == pair_signs(db_session, corpus.id, snapshot_id, src, dst)
    _enable(db_session, corpus.id, signed_balance=True)

    def _graph():
        return signed_graph(db_session, corpus.id, snapshot_id, people)

    _edges, graph_queries = _count_sql(db_session, _graph)
    assert graph_queries <= 20, f"signed_graph issued {graph_queries} SQL queries"

    def _balance():
        return compute_signed_balance(db_session, corpus.id, snapshot_id, new_id())

    _written, balance_queries = _count_sql(db_session, _balance)
    db_session.commit()
    assert balance_queries <= 40, (
        f"compute_signed_balance issued {balance_queries} SQL queries"
    )
