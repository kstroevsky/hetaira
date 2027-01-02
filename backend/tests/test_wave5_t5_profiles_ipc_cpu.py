"""Wave 5 T5: IPC bootstrap, F2 query, and F5/portrait CPU regressions."""

from __future__ import annotations

import io
import json
import math
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.models import (
    Base,
    Corpus,
    Participant,
    PersonFinding,
    PortraitTrial,
    new_id,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.person_profiles.gate import BOOTSTRAP_90, seed_bytes
from prometheus_observatory.person_profiles.if_then import (
    build_if_then_tables,
    compute_dyad_findings,
    compute_if_then_findings,
)
from prometheus_observatory.person_profiles.message_facts import replace_message_facts
from prometheus_observatory.person_profiles.portrait_templates_ru import (
    synthesize_narrative_portrait,
    synthesize_template_portrait,
)
from prometheus_observatory.person_profiles.psych.ipc import (
    _axes,
    _bootstrap_axes,
    _ipc_bootstrap_stats,
    _pack_ipc_native_tables,
    _person_raw,
    _raw_on_draw,
    _vectorized_draw_axes,
    circular_mean,
    circular_wedge,
    compute_ipc_pair_rows,
    compute_ipc_person_rows,
    ipc_population,
)
from prometheus_observatory.person_profiles.psych.observables import CodedTurn, SnapshotCoding
from prometheus_observatory.person_profiles.scan import scan_snapshot
from prometheus_observatory.person_profiles.service import run_profile_f1
from prometheus_observatory.person_profiles.stories import compute_f5_profile, load_f5_scan
from prometheus_observatory.person_profiles.topics import compute_topic_findings
from prometheus_observatory.person_profiles.voice import compute_voice_findings
from prometheus_observatory.tone.facts import build_tone_facts

ATOL = 1e-12


def _session() -> Session:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return Session(engine, expire_on_commit=False)


def _import_json(
    session: Session,
    tmp_path: Path,
    corpus: Corpus,
    messages: list[dict],
    *,
    chat_id: str = "w5t5-chat",
) -> str:
    store = ContentAddressedStore(tmp_path / f"store_{corpus.id}")
    payload = {"id": chat_id, "name": "Клуб ускорения", "messages": messages}
    obj = store.put_stream(io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8")))
    result = ImportService(session).import_object(
        corpus, obj, "export.json", "application/json", "telegram"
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


def _turn(
    index: int,
    participant_id: str,
    day: int,
    *,
    reply_to: str | None = None,
    acts: tuple[str, ...] = (),
    word_count: int = 4,
) -> CodedTurn:
    when = datetime(2025, 1, 1, 10, 0, tzinfo=UTC) + timedelta(days=day, minutes=index)
    return CodedTurn(
        message_id=f"m{index}",
        revision_id=f"r{index}",
        participant_id=participant_id,
        conversation_id="c1",
        external_id=str(index),
        reply_to_external_id=reply_to,
        sent_at=when,
        day=day,
        text="текст",
        own="текст",
        talk_id="t1",
        kinds=0,
        acts=frozenset(acts),
        nouns=(),
        word_count=word_count,
        is_question="help_question" in acts,
    )


def _coding(turns: list[CodedTurn], people: tuple[str, ...]) -> SnapshotCoding:
    by_person: dict[str, list[CodedTurn]] = {pid: [] for pid in people}
    for turn in turns:
        by_person[turn.participant_id].append(turn)
    return SnapshotCoding(
        corpus_id="corp",
        snapshot_id="snap",
        h0=0,
        turns=tuple(turns),
        unresolved=(),
        by_person=by_person,
        first_day={pid: 0 for pid in people},
    )


def _background(people: tuple[str, ...], days: int = 20) -> tuple[list[CodedTurn], int]:
    turns: list[CodedTurn] = []
    index = 0
    for day in range(days):
        for pid in people:
            acts: list[str] = []
            slot = int(pid[1:])
            if (day + slot) % 3 == 0:
                acts.append("direct")
            if (day + slot) % 4 == 0:
                acts.append("thanks")
            if (day + slot) % 5 == 0:
                acts.append("repair")
            turns.append(_turn(index, pid, day, acts=tuple(acts)))
            index += 1
    return turns, index


def _reference_bootstrap_axes(
    coding: SnapshotCoding,
    person_id: str,
    population: list[str],
    run_id: str,
) -> tuple[float, ...]:
    turns = coding.by_person.get(person_id, [])
    days = sorted({turn.day for turn in turns})
    raw = _person_raw(coding)
    agency, communion = _axes(raw, person_id, population)
    theta = math.atan2(communion, agency)
    if len(days) < 2:
        return (agency, agency, agency, communion, communion, communion, theta, theta, theta)
    rng = np.random.Generator(
        np.random.PCG64(int.from_bytes(seed_bytes(run_id, person_id, "ipc")[:8], "big"))
    )
    samples_a = np.empty(BOOTSTRAP_90, dtype=float)
    samples_c = np.empty(BOOTSTRAP_90, dtype=float)
    samples_t = np.empty(BOOTSTRAP_90, dtype=float)
    stats = _ipc_bootstrap_stats(coding)
    for draw in range(BOOTSTRAP_90):
        picked = [days[int(i)] for i in rng.integers(0, len(days), size=len(days))]
        multiplicity: dict[int, int] = {}
        for day in picked:
            multiplicity[day] = multiplicity.get(day, 0) + 1
        fake_raw = _raw_on_draw(stats, person_id, set(multiplicity), multiplicity)
        a, c = _axes(fake_raw, person_id, population)
        samples_a[draw] = a
        samples_c[draw] = c
        samples_t[draw] = math.atan2(c, a)
    a_low = float(np.quantile(samples_a, 0.05, method="linear"))
    a_high = float(np.quantile(samples_a, 0.95, method="linear"))
    c_low = float(np.quantile(samples_c, 0.05, method="linear"))
    c_high = float(np.quantile(samples_c, 0.95, method="linear"))
    t_low, t_high = circular_wedge(samples_t, circular_mean(samples_t))
    return (agency, a_low, a_high, communion, c_low, c_high, theta, t_low, t_high)


def _assert_close(got: tuple[float, ...], expected: tuple[float, ...], label: str) -> None:
    assert len(got) == len(expected)
    for left, right in zip(got, expected, strict=True):
        assert math.isclose(left, right, abs_tol=ATOL, rel_tol=0.0), (
            f"{label}: {got} != {expected}"
        )


def _assert_bootstrap_parity(coding: SnapshotCoding, person_id: str) -> None:
    raw = _person_raw(coding)
    population = ipc_population(raw)
    expected = _reference_bootstrap_axes(coding, person_id, population, "w5t5-ipc")
    got = _bootstrap_axes(coding, person_id, population, "w5t5-ipc")
    _assert_close(got, expected, person_id)


def test_ipc_vectorized_bootstrap_matches_reference_fixtures() -> None:
    people = tuple(f"p{i}" for i in range(15))
    turns, index = _background(people)
    help_id = str(index)
    turns.append(_turn(index, "p0", 0, acts=("help_question",)))
    index += 1
    turns.append(_turn(index, "p0", 1, reply_to=help_id))
    index += 1
    cross_id = str(index)
    turns.append(_turn(index, "p0", 2, acts=("help_question",)))
    index += 1
    turns.append(_turn(index, "p1", 3, reply_to=cross_id))
    index += 1
    turns.append(_turn(index, "p2", 4, reply_to="missing-parent"))
    index += 1
    parent_id = str(index)
    turns.append(_turn(index, "p3", 5))
    index += 1
    turns.append(_turn(index, "p4", 5, reply_to=parent_id))
    coding = _coding(turns, people)
    raw = _person_raw(coding)
    assert raw["p0"]["answers_help"] is not None and raw["p0"]["answers_help"] > 0.0
    assert raw["p1"]["answers_help"] is not None and raw["p1"]["answers_help"] > 0.0
    assert raw["p2"]["answers_help"] == 0.0
    assert raw["p14"]["ignores_direct_address"] is None
    for person_id in ("p0", "p1", "p2", "p3", "p14"):
        _assert_bootstrap_parity(coding, person_id)
    rows = compute_ipc_person_rows(coding, run_id="w5t5-ipc")
    assert len(rows) == 15
    pairs = compute_ipc_pair_rows(coding)
    assert len(pairs) == 15 * 14


def test_ipc_pcg64_stream_matches_sequential_day_draws() -> None:
    people = tuple(f"p{i}" for i in range(15))
    turns, _index = _background(people)
    coding = _coding(turns, people)
    person_id = "p0"
    days = sorted({turn.day for turn in coding.by_person[person_id]})
    rng = np.random.Generator(
        np.random.PCG64(int.from_bytes(seed_bytes("w5t5-ipc", person_id, "ipc")[:8], "big"))
    )
    sequential = [
        rng.integers(0, len(days), size=len(days)).tolist() for _ in range(BOOTSTRAP_90)
    ]
    replay = np.random.Generator(
        np.random.PCG64(int.from_bytes(seed_bytes("w5t5-ipc", person_id, "ipc")[:8], "big"))
    )
    batched = replay.integers(0, len(days), size=(BOOTSTRAP_90, len(days))).tolist()
    assert batched == sequential
    _assert_bootstrap_parity(coding, person_id)


def _f2_archive(people: int, days: int) -> list[dict]:
    base = datetime(2025, 3, 1, 10, 0, tzinfo=UTC)
    names = [(f"Участник{index}", f"u{index}") for index in range(people)]
    messages: list[dict] = []
    msg_id = 1
    for day in range(days):
        when = base + timedelta(days=day)
        question_id = msg_id
        speaker, uid = names[day % people]
        messages.append(_msg(msg_id, when, speaker, uid, f"Как проверить шаг {day}?"))
        msg_id += 1
        reply_name, reply_uid = names[(day + 1) % people]
        messages.append(
            _msg(
                msg_id,
                when + timedelta(minutes=2),
                reply_name,
                reply_uid,
                "Сначала смотрим исходный фрагмент и только потом делаем вывод.",
                reply_to_message_id=question_id,
            )
        )
        msg_id += 1
        for index, (name, person_uid) in enumerate(names):
            messages.append(
                _msg(
                    msg_id,
                    when + timedelta(minutes=4 + index),
                    name,
                    person_uid,
                    f"{name} пишет про маршрут велосипед чай хлеб {day} кстати.",
                )
            )
            msg_id += 1
        messages.append(_msg(msg_id, when + timedelta(hours=2), None, None, "Реплика без автора."))
        msg_id += 1
    return messages


def _prepare_f2(session: Session, tmp_path: Path, people: int, days: int):
    corpus = Corpus(name=f"F2-{people}-{days}", language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(session, tmp_path, corpus, _f2_archive(people, days))
    run = run_profile_f1(session, corpus.id, snapshot_id)
    session.commit()
    scan = scan_snapshot(session, corpus.id, snapshot_id)
    replace_message_facts(session, scan)
    build_tone_facts(session, corpus.id, snapshot_id)
    session.flush()
    return corpus, snapshot_id, run, scan


def _count_queries(session: Session, callback) -> int:
    sql_count = 0

    def _count(_conn, _cursor, _statement, _parameters, _context, _executemany) -> None:
        nonlocal sql_count
        sql_count += 1

    bind = session.get_bind()
    event.listen(bind, "before_cursor_execute", _count)
    try:
        callback()
    finally:
        event.remove(bind, "before_cursor_execute", _count)
    return sql_count


def test_f2_query_count_is_constant_in_participant_count(tmp_path: Path) -> None:
    session_small = _session()
    _corpus_s, _snap_s, run_s, scan_s = _prepare_f2(session_small, tmp_path / "small", 8, 12)
    session_large = _session()
    _corpus_l, _snap_l, run_l, scan_l = _prepare_f2(session_large, tmp_path / "large", 20, 12)

    def _run(session: Session, scan, run_id: str) -> None:
        compute_voice_findings(session, scan, run_id=run_id)
        compute_topic_findings(session, scan, run_id=run_id)
        tables = build_if_then_tables(session, scan)
        compute_if_then_findings(session, scan, run_id=run_id, tables=tables, n_perm=20)
        compute_dyad_findings(session, scan, run_id=run_id, tables=tables, n_perm=20)

    q_small = _count_queries(
        session_small, lambda: _run(session_small, scan_s, run_s["id"])
    )
    q_large = _count_queries(
        session_large, lambda: _run(session_large, scan_l, run_l["id"])
    )
    session_small.close()
    session_large.close()
    assert q_small > 0
    assert q_large <= q_small + 4, f"F2 queries grew with P: {q_small} -> {q_large}"
    assert q_large < 80, f"F2 query count {q_large} is not O(1) in P"


def _story_archive(people: int, days: int) -> list[dict]:
    base = datetime(2025, 1, 6, 10, 0, tzinfo=UTC)
    names = [(f"Герой{index}", f"h{index}") for index in range(people)]
    messages: list[dict] = []
    msg_id = 1
    for day in range(days):
        when = base + timedelta(days=day)
        question_id = msg_id
        messages.append(_msg(msg_id, when, names[0][0], names[0][1], f"Как проверить шаг {day}?"))
        msg_id += 1
        for index, (name, uid) in enumerate(names[1:], start=1):
            messages.append(
                _msg(
                    msg_id,
                    when + timedelta(minutes=index),
                    name,
                    uid,
                    "Сначала смотрим исходный фрагмент и только потом делаем вывод.",
                    reply_to_message_id=question_id,
                )
            )
            msg_id += 1
        messages.append(_msg(msg_id, when + timedelta(hours=3), None, None, "Без автора."))
        msg_id += 1
    story_when = base + timedelta(days=days, hours=1)
    story = (
        "Я вчера ходил в мастерскую и долго смотрел на старые чертежи. "
        "Потом я нашёл нужную деталь и принёс её домой вечером. "
        "Мы вместе собрали корпус и проверили крепления ещё раз. "
        "Я записал дату 12.03.2024 и ссылку https://example.test/story для архива. "
        "После этого я ещё раз перечитал записи и закрыл ящик."
    )
    messages.append(_msg(msg_id, story_when, names[0][0], names[0][1], story))
    return messages


def test_f5_and_narrative_portrait_parity_and_speed(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Клуб рассказов ускорения", language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(session, tmp_path, corpus, _story_archive(12, 40))
    run_profile_f1(session, corpus.id, snapshot_id)
    scan = scan_snapshot(session, corpus.id, snapshot_id)
    replace_message_facts(session, scan)
    session.commit()
    people = {
        row.display_name: row.id
        for row in session.execute(
            select(Participant).where(Participant.corpus_id == corpus.id)
        ).scalars()
    }
    for trial in session.execute(
        select(PortraitTrial).where(PortraitTrial.snapshot_id == snapshot_id)
    ).scalars():
        trial.state = "done"
    session.commit()

    started = time.perf_counter()
    loaded = load_f5_scan(session, corpus.id, snapshot_id)
    first = compute_f5_profile(
        session, corpus.id, snapshot_id, people["Герой0"], scan=loaded
    )
    fresh = compute_f5_profile(session, corpus.id, snapshot_id, people["Герой0"])
    portraits = [
        synthesize_narrative_portrait(
            session, corpus.id, snapshot_id, people[f"Герой{index}"], scan=loaded
        )
        for index in range(5)
    ]
    elapsed = time.perf_counter() - started
    assert first["stories"] == fresh["stories"]
    assert first["path"]["cohort"] == fresh["path"]["cohort"]
    assert first["pairs"] == fresh["pairs"]
    assert first["contributions"] == fresh["contributions"]
    assert len(portraits) == 5
    assert elapsed < 8.0, f"F5/portrait path took {elapsed:.3f}s"

    evidence = first["path"]["evidence"]
    findings = [
        {
            "id": "common-a",
            "kind": "habit",
            "subject": "days",
            "state": "shown",
            "payload": {"days": 4, "value": 4.0, "subject_key": "days"},
            "evidence": evidence,
        }
    ]
    session.add(
        PersonFinding(
            id=new_id(),
            corpus_id=corpus.id,
            run_id="w5t5",
            snapshot_id=snapshot_id,
            participant_id=people["Герой0"],
            about_participant_id=None,
            kind="habit",
            subject_key="days",
            payload={"days": 4, "value": 4.0},
            state="shown",
            evidence=findings[0]["evidence"],
            counter=[],
        )
    )
    for index in range(1, 8):
        session.add(
            PersonFinding(
                id=new_id(),
                corpus_id=corpus.id,
                run_id="w5t5",
                snapshot_id=snapshot_id,
                participant_id=people[f"Герой{index}"],
                about_participant_id=None,
                kind="habit",
                subject_key="days",
                payload={"days": 4, "value": 4.0},
                state="shown",
                evidence=findings[0]["evidence"],
                counter=[],
            )
        )
    session.flush()
    stats: dict[str, int] = {}
    sentences = synthesize_template_portrait(
        session,
        corpus.id,
        snapshot_id,
        people["Герой0"],
        findings,
        stats=stats,
    )
    portrait = synthesize_narrative_portrait(
        session,
        corpus.id,
        snapshot_id,
        people["Герой0"],
        findings=findings,
        scan=loaded,
        f5=first,
    )
    assert stats["suppressed_barnum_count"] >= 1
    assert portrait["suppressed_barnum_count"] >= 1
    assert all(item.get("template_id") != "T-01" for item in sentences)
    session.close()


def test_ipc_person_rows_speed_on_medium_fixture() -> None:
    people = tuple(f"p{i}" for i in range(24))
    turns: list[CodedTurn] = []
    index = 0
    last: dict[str, str] = {}
    for day in range(30):
        for slot, pid in enumerate(people):
            reply = last.get(people[(slot + 1) % len(people)])
            acts = ("help_question",) if index % 9 == 0 else ()
            turn = _turn(index, pid, day, reply_to=reply, acts=acts)
            turns.append(turn)
            last[pid] = str(index)
            index += 1
    coding = _coding(turns, people)
    started = time.perf_counter()
    rows = compute_ipc_person_rows(coding, run_id="w5t5-speed")
    pairs = compute_ipc_pair_rows(coding)
    elapsed = time.perf_counter() - started
    assert len(rows) == 24
    assert len(pairs) == 24 * 23
    assert elapsed < 6.0, f"IPC medium fixture took {elapsed:.3f}s"


def test_ipc_person_rows_native_rust_matches_python_and_accelerates(monkeypatch) -> None:
    from prometheus_observatory.shared_rules import native_accel

    if not native_accel.native_available():
        pytest.skip("optional native accelerator is not built")

    people = tuple(f"p{i}" for i in range(18))
    turns: list[CodedTurn] = []
    index = 0
    last: dict[str, str] = {}
    for day in range(28):
        for slot, pid in enumerate(people):
            # Include missing parents, self-replies, cross-person help, and ignore events.
            if index % 11 == 0:
                reply = "missing-ext-id"
            elif index % 7 == 0:
                reply = last.get(pid)
            else:
                reply = last.get(people[(slot + 1) % len(people)])
            acts = ("help_question",) if index % 8 == 0 else ()
            turn = _turn(index, pid, day, reply_to=reply, acts=acts)
            turns.append(turn)
            last[pid] = str(index)
            index += 1
    coding = _coding(turns, people)

    t0 = time.perf_counter()
    native_rows = compute_ipc_person_rows(coding, run_id="w5-native-parity")
    native_elapsed = time.perf_counter() - t0

    monkeypatch.setattr(native_accel, "native_available", lambda: False)
    t1 = time.perf_counter()
    python_rows = compute_ipc_person_rows(coding, run_id="w5-native-parity")
    python_elapsed = time.perf_counter() - t1

    assert len(native_rows) == len(python_rows) == 18
    for nat, py in zip(native_rows, python_rows, strict=True):
        assert nat["participant_id"] == py["participant_id"]
        assert nat["state"] == py["state"]
        assert nat["octant"] == py["octant"]
        assert nat["wedge_octants"] == py["wedge_octants"]
        for key in (
            "agency",
            "communion",
            "agency_low",
            "agency_high",
            "communion_low",
            "communion_high",
            "theta",
            "theta_low",
            "theta_high",
        ):
            assert math.isclose(float(nat[key]), float(py[key]), abs_tol=1e-12), (
                f"mismatch on {nat['participant_id']}.{key}: {nat[key]} vs {py[key]}"
            )
    assert native_elapsed < python_elapsed, (
        f"expected native Rust IPC ({native_elapsed:.3f}s) < Python ({python_elapsed:.3f}s)"
    )


def test_ipc_native_matches_python_bit_exact_above_128_population() -> None:
    from prometheus_observatory.shared_rules import native_accel

    if not native_accel.native_available():
        pytest.skip("optional native accelerator is not built")

    # Exercises pairwise_sum_f64 n > 128 split (n=253 and n=276 match NumPy mid -= mid % 8).
    for n_people in (253, 276):
        people = tuple(f"p{i}" for i in range(n_people))
        turns: list[CodedTurn] = []
        idx = 0
        for day in range(6):
            for slot, pid in enumerate(people):
                acts = ("direct",) if (slot + day) % 5 == 0 else ()
                turns.append(_turn(idx, pid, day, reply_to=None, acts=acts))
                idx += 1
        coding = _coding(turns, people)
        stats = _ipc_bootstrap_stats(coding)
        packed = _pack_ipc_native_tables(stats)
        assert packed is not None
        days = sorted({t.day for t in coding.by_person["p0"]})
        pop = list(people)
        rng_py = np.random.Generator(np.random.PCG64(9001 + n_people))
        sa_py, sc_py, _ = _vectorized_draw_axes(stats, "p0", pop, days, rng_py)
        rng_rs = np.random.Generator(np.random.PCG64(9001 + n_people))
        draws = rng_rs.integers(0, len(days), size=(BOOTSTRAP_90, len(days))).astype(
            np.uint32, copy=False
        )
        pop_idx = np.asarray([packed.index_of[p] for p in pop], dtype=np.uint32)
        sa_rs, sc_rs = native_accel.ipc_bootstrap_person_draws(
            day_ids=np.asarray(days, dtype=np.int32),
            draws=draws,
            target_person=packed.index_of["p0"],
            person_day_offsets=packed.person_day_offsets,
            person_days=packed.person_days,
            person_n=packed.person_n,
            person_flags=packed.person_flags,
            person_n_total=packed.person_n_total,
            person_flags_total=packed.person_flags_total,
            person_answers_help=packed.person_answers_help,
            help_speaker=packed.help_speaker,
            help_child_day=packed.help_child_day,
            help_parent_speaker=packed.help_parent_speaker,
            help_parent_day=packed.help_parent_day,
            help_parent_is_help=packed.help_parent_is_help,
            ignore_addressee=packed.ignore_addressee,
            ignore_addresser=packed.ignore_addresser,
            ignore_parent_day=packed.ignore_parent_day,
            ignore_addresser_day=packed.ignore_addresser_day,
            ignore_reply_offsets=packed.ignore_reply_offsets,
            ignore_reply_days=packed.ignore_reply_days,
            population=pop_idx,
            use_native=True,
        )
        assert float(np.max(np.abs(sa_py - sa_rs))) == 0.0
        assert float(np.max(np.abs(sc_py - sc_rs))) == 0.0
