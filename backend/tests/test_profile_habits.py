from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from prometheus_observatory.identity import ParticipantIdentityService
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.models import (
    Base,
    Corpus,
    CorpusVisibilityPolicy,
    ExcludedPerson,
    Participant,
    ParticipantIdentity,
    PersonMeasure,
    PersonMessageFact,
    PersonProfileRun,
    PortraitTrial,
    new_id,
    now_utc,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.person_profiles.gate import (
    EvidenceRef,
    PersonActivity,
    benjamini_hochberg,
    chat_level_icc,
    comparison_group,
    day_bootstrap_interval,
    default_person_measures,
    differs_from_group,
    evaluate_day_series,
    range_is_narrow,
    seed_bytes,
    select_counterexamples,
)
from prometheus_observatory.person_profiles.habits import FINDING_HOURS, MEASURE_P7
from prometheus_observatory.person_profiles.service import (
    ProfileNotFoundError,
    _reserve_portrait_trials,
    get_person_profile,
    record_correction,
    run_profile_f1,
    update_profile_settings,
    w7_lottery_key,
)
from prometheus_observatory.person_rules.days import day_floor, reliability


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
    chat_id: str = "habit-chat",
) -> str:
    store = ContentAddressedStore(tmp_path / f"store_{corpus.id}")
    payload = {"id": chat_id, "name": "Клуб привычек", "messages": messages}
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


def _people_archive(days: int = 12) -> list[dict]:
    base = datetime(2025, 1, 6, 10, 0, tzinfo=UTC)
    messages: list[dict] = []
    msg_id = 1
    names = [("Анна", "u1"), ("Борис", "u2"), ("Вера", "u3"), ("Глеб", "u4")]
    for day in range(days):
        when = base + timedelta(days=day)
        question_id = msg_id
        messages.append(_msg(msg_id, when, "Анна", "u1", f"Как проверить шаг {day}?"))
        msg_id += 1
        messages.append(
            _msg(
                msg_id,
                when + timedelta(minutes=1),
                "Борис",
                "u2",
                "Сначала смотрим исходный фрагмент и только потом делаем вывод.",
                reply_to_message_id=question_id,
            )
        )
        msg_id += 1
        for name, uid in names[2:]:
            messages.append(
                _msg(
                    msg_id,
                    when + timedelta(minutes=3 + names.index((name, uid))),
                    name,
                    uid,
                    f"{name} добавляет короткое наблюдение {day}.",
                )
            )
            msg_id += 1
        messages.append(
            _msg(
                msg_id,
                when + timedelta(hours=2),
                None,
                None,
                "Реплика без установленного автора.",
            )
        )
        msg_id += 1
    return messages


def _complete_reserved_trials(session: Session, snapshot_id: str) -> None:
    rows = session.execute(
        select(PortraitTrial).where(
            PortraitTrial.snapshot_id == snapshot_id,
            PortraitTrial.state == "reserved",
        )
    ).scalars()
    for row in rows:
        row.state = "done"
    session.flush()


def _readable_participant(session: Session, corpus_id: str, snapshot_id: str) -> Participant:
    reserved = {
        row[0]
        for row in session.execute(
            select(PortraitTrial.participant_id).where(
                PortraitTrial.snapshot_id == snapshot_id,
                PortraitTrial.state == "reserved",
            )
        ).all()
    }
    people = list(
        session.execute(
            select(Participant)
            .where(Participant.corpus_id == corpus_id)
            .order_by(Participant.id.asc())
        ).scalars()
    )
    for person in people:
        if person.id not in reserved:
            return person
    raise AssertionError("expected a non-reserved participant")


def test_m3_bootstrap_is_deterministic() -> None:
    values = [0.1, 0.2, 0.15, 0.3, 0.25, 0.22, 0.18]
    seed = seed_bytes("run-a", "person-a", "p7_asks")
    first = day_bootstrap_interval(values, seed=seed, draws=1000, middle=0.90)
    second = day_bootstrap_interval(values, seed=seed, draws=1000, middle=0.90)
    other = day_bootstrap_interval(
        values, seed=seed_bytes("run-a", "person-b", "p7_asks"), draws=1000, middle=0.90
    )
    assert first == second
    assert first[1] is not None and first[2] is not None
    assert first[1] <= first[0] <= first[2]
    assert first != other


def test_m3_bootstrap_uses_pooled_day_counts() -> None:
    pairs = [(1.0, 1.0)] + [(0.0, 9.0)] * 44
    point, low, high = day_bootstrap_interval(
        pairs, seed=seed_bytes("run-a", "person-a", "p7_asks"), draws=1000, middle=0.90
    )
    assert point is not None
    assert abs(point - (1.0 / 397.0)) < 1e-12
    mean_daily = (1.0 + 0.0 * 44) / 45.0
    assert abs(point - mean_daily) > 0.01
    assert low is not None and high is not None
    assert low <= point <= high


def test_m4_floors_and_reliability_gate() -> None:
    assert day_floor(0.40) == 20
    assert day_floor(0.10) == 40
    assert day_floor(0.01) == 80
    assert reliability(20, 0.2) >= 0.70
    short = evaluate_day_series(
        [0.2] * 10,
        run_id="run",
        person_id="p",
        measure="p7_asks",
        share=0.10,
    )
    assert short.state == "little_data"
    steady = evaluate_day_series(
        [0.20] * 50,
        run_id="run",
        person_id="p",
        measure="p7_asks",
        share=0.10,
    )
    assert steady.days == 50
    assert steady.state == "shown"
    assert steady.reliability == 0.0
    reliable = evaluate_day_series(
        [0.20] * 50,
        run_id="run",
        person_id="p",
        measure="p7_asks",
        share=0.10,
        rho1=0.20,
    )
    assert reliable.reliability >= 0.70
    assert reliable.state == "shown"
    assert range_is_narrow(0.39, 0.61, 0.50) is False
    assert range_is_narrow(0.10, 0.32, 0.20) is False
    assert range_is_narrow(0.18, 0.22, 0.20) is True
    equal = {f"p{i}": [0.20] * 45 for i in range(12)}
    assert chat_level_icc(equal) == 0.0


def test_m5_comparison_group_bands() -> None:
    months = frozenset({"2025-01", "2025-02"})
    target = PersonActivity("t", 100, months)
    close = [
        PersonActivity(f"p{i}", 90, months) for i in range(10)
    ]
    members, band = comparison_group(target, close)
    assert band == "primary"
    assert len(members) == 10
    few = [PersonActivity(f"q{i}", 40, months) for i in range(10)]
    members, band = comparison_group(target, few)
    assert band == "fallback"
    tiny = [PersonActivity("z", 10, months)]
    members, band = comparison_group(target, tiny)
    assert band == "no_group"


def test_m6_differs_requires_gate_and_ratio() -> None:
    assert differs_from_group(
        gate2=True,
        low_99=0.80,
        high_99=0.90,
        value=0.85,
        group_median=0.40,
        group_q1=0.30,
        group_q3=0.50,
    )
    assert not differs_from_group(
        gate2=False,
        low_99=0.80,
        high_99=0.90,
        value=0.85,
        group_median=0.40,
        group_q1=0.30,
        group_q3=0.50,
    )
    assert not differs_from_group(
        gate2=True,
        low_99=0.45,
        high_99=0.55,
        value=0.50,
        group_median=0.40,
        group_q1=0.30,
        group_q3=0.50,
    )


def test_m7_benjamini_hochberg() -> None:
    rejected = benjamini_hochberg([0.001, 0.02, 0.04, 0.80], fdr=0.10)
    assert rejected[0] is True
    assert rejected[3] is False
    assert benjamini_hochberg([]) == []


def test_m8_counterexamples_use_ids_only() -> None:
    base = datetime(2025, 1, 1, tzinfo=UTC)
    refs = [
        EvidenceRef("m1", "r1", 1, base, True),
        EvidenceRef("m2", "r2", 2, base + timedelta(days=1), True),
        EvidenceRef("m3", "r3", 3, base + timedelta(days=2), True),
        EvidenceRef("m4", "r4", 1, base + timedelta(hours=1), False),
        EvidenceRef("m5", "r5", 4, base + timedelta(days=3), False),
    ]
    evidence, counter = select_counterexamples(refs)
    assert len(evidence) == 3
    assert {item["message_id"] for item in evidence} == {"m1", "m2", "m3"}
    assert 1 <= len(counter) <= 2
    for item in evidence + counter:
        assert set(item) == {"message_id", "revision_id"}


def test_m9_and_m10_states_and_no_ranking() -> None:
    off = evaluate_day_series(
        [0.2] * 50,
        run_id="run",
        person_id="p",
        measure="p7_asks",
        share=0.2,
        force_off=True,
    )
    assert off.state == "off"
    grouped = {
        "b": [{"participant_id": "b", "measure": "p7_asks"}],
        "a": [{"participant_id": "a", "measure": "p7_asks"}],
        "c": [{"participant_id": "c", "measure": "p7_asks"}],
    }
    payload = default_person_measures(grouped, ["b", "a"])
    assert [row["participant_id"] for row in payload] == ["b", "a"]
    try:
        default_person_measures(grouped, ["a", "b", "c"])
        raise AssertionError("more than two people must fail")
    except ValueError:
        pass


def test_run_excludes_unresolved_and_keeps_facts(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Привычки", language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(session, tmp_path, corpus, _people_archive())
    run_profile_f1(session, corpus.id, snapshot_id)
    session.commit()
    measures = list(
        session.execute(
            select(PersonMeasure).where(
                PersonMeasure.corpus_id == corpus.id,
                PersonMeasure.snapshot_id == snapshot_id,
            )
        ).scalars()
    )
    participant_ids = {
        row[0]
        for row in session.execute(
            select(Participant.id).where(Participant.corpus_id == corpus.id)
        ).all()
    }
    assert measures
    assert all(row.participant_id in participant_ids for row in measures)
    facts = list(
        session.execute(
            select(PersonMessageFact).where(PersonMessageFact.snapshot_id == snapshot_id)
        ).scalars()
    )
    assert len(facts) == len(_people_archive())
    names = {row.measure for row in measures}
    assert MEASURE_P7 in names
    person = _readable_participant(session, corpus.id, snapshot_id)
    profile = get_person_profile(session, corpus.id, snapshot_id, person.id)
    assert profile["profile_off"] is False
    assert profile["measures"]
    assert all(item["participant_id"] == person.id for item in profile["measures"])


def test_profile_off_suppresses_statements_keeps_facts(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Выкл", language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(session, tmp_path, corpus, _people_archive(days=4))
    person = session.execute(
        select(Participant).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Анна"
        )
    ).scalar_one()
    update_profile_settings(session, corpus.id, person.id, profile_off=True)
    session.commit()
    run_profile_f1(session, corpus.id, snapshot_id)
    session.commit()
    profile = get_person_profile(session, corpus.id, snapshot_id, person.id)
    assert profile["profile_off"] is True
    assert profile["measures"] == []
    facts = session.execute(
        select(PersonMessageFact).where(PersonMessageFact.snapshot_id == snapshot_id)
    ).all()
    assert facts
    stored = session.execute(
        select(PersonMeasure).where(
            PersonMeasure.snapshot_id == snapshot_id,
            PersonMeasure.participant_id == person.id,
        )
    ).all()
    assert stored == []


def test_confirmed_links_only_merge_accounts(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Связи", language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(session, tmp_path, corpus, _people_archive(days=3))
    identities = list(
        session.execute(
            select(ParticipantIdentity).where(ParticipantIdentity.corpus_id == corpus.id)
        ).scalars()
    )
    by_ext = {row.external_id: row.participant_id for row in identities}
    service = ParticipantIdentityService(session)
    service.create_account_link(
        corpus.id,
        participant_a_id=by_ext["u1"],
        participant_b_id=by_ext["u2"],
        relation_kind="same_person_suspected",
        reason="проверка неподтверждённой связи",
    )
    session.commit()
    run_profile_f1(session, corpus.id, snapshot_id)
    session.commit()
    suspected_people = {
        row.participant_id
        for row in session.execute(
            select(PersonMeasure).where(PersonMeasure.snapshot_id == snapshot_id)
        ).scalars()
    }
    assert by_ext["u1"] in suspected_people
    assert by_ext["u2"] in suspected_people

    service.create_account_link(
        corpus.id,
        participant_a_id=by_ext["u3"],
        participant_b_id=by_ext["u4"],
        relation_kind="same_person_confirmed",
        reason="проверка подтверждённой связи",
    )
    update_profile_settings(session, corpus.id, by_ext["u3"], local_portrait_llm=False)
    session.commit()
    run_profile_f1(session, corpus.id, snapshot_id)
    session.commit()
    confirmed_people = {
        row.participant_id
        for row in session.execute(
            select(PersonMeasure).where(PersonMeasure.snapshot_id == snapshot_id)
        ).scalars()
    }
    canonical = min(by_ext["u3"], by_ext["u4"])
    other = by_ext["u4"] if canonical == by_ext["u3"] else by_ext["u3"]
    assert canonical in confirmed_people
    assert other not in confirmed_people


def test_corrections_and_foreign_participant(tmp_path: Path) -> None:
    session = _session()
    first = Corpus(name="А", language="ru")
    second = Corpus(name="Б", language="ru")
    session.add_all([first, second])
    session.commit()
    snapshot_id = _import_json(session, tmp_path, first, _people_archive(days=2), chat_id="a")
    person = session.execute(
        select(Participant).where(Participant.corpus_id == first.id)
    ).scalars().first()
    assert person is not None
    recorded = record_correction(
        session,
        first.id,
        person.id,
        kind="measure",
        subject_key="p7_asks",
        action="hide",
        made_by="owner",
        note="проверить формулировку",
    )
    assert recorded["action"] == "hide"
    try:
        record_correction(
            session,
            second.id,
            person.id,
            kind="measure",
            subject_key="p7_asks",
            action="hide",
            made_by="owner",
        )
        raise AssertionError("foreign participant must fail")
    except ProfileNotFoundError:
        pass
    try:
        get_person_profile(session, first.id, snapshot_id, person.id)
        raise AssertionError("profile before a run must fail")
    except ProfileNotFoundError:
        pass
    run_profile_f1(session, first.id, snapshot_id)
    session.commit()
    _complete_reserved_trials(session, snapshot_id)
    session.commit()
    hidden = get_person_profile(session, first.id, snapshot_id, person.id)
    assert hidden.get("state") != "reserved"
    assert all(item["measure"] != "p7_asks" for item in hidden["measures"])


def test_run_is_idempotent_for_same_config(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Повтор", language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(session, tmp_path, corpus, _people_archive(days=2))
    first = run_profile_f1(session, corpus.id, snapshot_id)
    session.commit()
    second = run_profile_f1(session, corpus.id, snapshot_id)
    session.commit()
    assert first["id"] == second["id"]
    assert first["config_hash"] == second["config_hash"]
    assert first["status"] == "done"


def test_q1_forwarded_own_words_are_empty(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Свои слова", language="ru")
    session.add(corpus)
    session.commit()
    base = datetime(2025, 4, 1, 9, 0, tzinfo=UTC)
    messages = [
        _msg(1, base, "Анна", "u1", "Обычная реплика Анны."),
        _msg(
            2,
            base + timedelta(minutes=1),
            "Анна",
            "u1",
            "Чужой пересланный текст",
            forwarded_from="Вестник",
        ),
        _msg(3, base + timedelta(minutes=2), "Анна", "u1", "> чужая строка\nсвой ответ"),
        _msg(4, base + timedelta(minutes=3), "Анна", "u1", "смотри https://example.test/q1"),
        _msg(5, base + timedelta(minutes=4), "Анна", "u1", "код `x = 1` внутри"),
        _msg(6, base + timedelta(minutes=5), "Анна", "u1", "улыбка 🙂 остаётся"),
    ]
    snapshot_id = _import_json(session, tmp_path, corpus, messages)
    run_profile_f1(session, corpus.id, snapshot_id)
    session.commit()
    from prometheus_observatory.models import Message

    joined = list(
        session.execute(
            select(PersonMessageFact, Message)
            .join(Message, Message.id == PersonMessageFact.message_id)
            .where(PersonMessageFact.snapshot_id == snapshot_id)
        ).all()
    )
    by_ext = {message.external_id: fact for fact, message in joined}
    forwarded = [fact for fact, _message in joined if fact.forwarded]
    assert forwarded
    assert all(fact.own_words == 0 for fact in forwarded)
    assert by_ext["3"].own_words < by_ext["1"].own_words + 2
    assert by_ext["3"].own_words >= 2
    assert by_ext["4"].own_words <= 1
    assert by_ext["5"].own_words <= 2
    assert by_ext["6"].own_words >= 2


def _equal_people_archive(people: int = 12, days: int = 45) -> list[dict]:
    base = datetime(2025, 1, 6, 10, 0, tzinfo=UTC)
    messages: list[dict] = []
    msg_id = 1
    names = [(f"Человек{index}", f"u{index}") for index in range(1, people + 1)]
    for day in range(days):
        when = base + timedelta(days=day)
        for person_index, (name, uid) in enumerate(names):
            for slot in range(5):
                text = (
                    f"Как проверить шаг {day} у {name}?"
                    if slot == 0
                    else f"{name} пишет наблюдение {day}-{slot}."
                )
                messages.append(
                    _msg(
                        msg_id,
                        when + timedelta(minutes=person_index * 10 + slot),
                        name,
                        uid,
                        text,
                    )
                )
                msg_id += 1
    return messages


def test_q2_two_hundred_messages_four_days_stay_little_data(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Мало дней", language="ru")
    session.add(corpus)
    session.commit()
    base = datetime(2025, 5, 1, 11, 0, tzinfo=UTC)
    messages: list[dict] = []
    msg_id = 1
    for day in range(4):
        when = base + timedelta(days=day)
        for slot in range(50):
            name, uid = ("Анна", "u1") if slot % 2 == 0 else ("Борис", "u2")
            text = f"Как проверить {day}-{slot}?" if slot % 5 == 0 else f"Ответ {day}-{slot}."
            messages.append(_msg(msg_id, when + timedelta(minutes=slot), name, uid, text))
            msg_id += 1
    assert len(messages) == 200
    snapshot_id = _import_json(session, tmp_path, corpus, messages)
    run_profile_f1(session, corpus.id, snapshot_id)
    session.commit()
    rows = list(
        session.execute(
            select(PersonMeasure).where(
                PersonMeasure.snapshot_id == snapshot_id,
                PersonMeasure.measure == MEASURE_P7,
            )
        ).scalars()
    )
    assert rows
    assert all(row.state == "little_data" for row in rows)
    assert all(row.differs is False for row in rows)


def test_q2_equal_twelve_people_emit_shown_without_differs(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Равные", language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(session, tmp_path, corpus, _equal_people_archive())
    run_profile_f1(session, corpus.id, snapshot_id)
    session.commit()
    rows = list(
        session.execute(
            select(PersonMeasure).where(
                PersonMeasure.snapshot_id == snapshot_id,
                PersonMeasure.measure == MEASURE_P7,
            )
        ).scalars()
    )
    assert len(rows) == 12
    assert all(row.state == "shown" for row in rows)
    assert all(row.differs is False for row in rows)
    assert all(row.value is not None and abs(row.value - 0.20) < 1e-9 for row in rows)


def test_compare_with_profile_off_hides_other_person(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Сравнение", language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(session, tmp_path, corpus, _people_archive(days=4))
    run_profile_f1(session, corpus.id, snapshot_id)
    session.commit()
    anna = session.execute(
        select(Participant).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Анна"
        )
    ).scalar_one()
    boris = session.execute(
        select(Participant).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Борис"
        )
    ).scalar_one()
    update_profile_settings(session, corpus.id, boris.id, profile_off=True)
    session.commit()
    _complete_reserved_trials(session, snapshot_id)
    session.commit()
    profile = get_person_profile(
        session, corpus.id, snapshot_id, anna.id, compare_with=boris.id
    )
    assert profile["compare_profile_off"] is True
    assert all(item["participant_id"] != boris.id for item in profile["measures"])
    leaked = [item for item in profile["measures"] if item["participant_id"] == boris.id]
    assert leaked == []


def test_hours_visible_false_hides_hour_histogram(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Часы", language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(session, tmp_path, corpus, _people_archive(days=4))
    run_profile_f1(session, corpus.id, snapshot_id)
    session.commit()
    session.add(
        CorpusVisibilityPolicy(
            corpus_id=corpus.id,
            domains_visible={},
            public_safe_view=False,
            hours_visible=False,
            local_schema_extract=False,
            updated_at=now_utc(),
        )
    )
    session.commit()
    _complete_reserved_trials(session, snapshot_id)
    session.commit()
    person = _readable_participant(session, corpus.id, snapshot_id)
    profile = get_person_profile(session, corpus.id, snapshot_id, person.id)
    hours = [item for item in profile["findings"] if item["kind"] == FINDING_HOURS]
    assert hours
    assert "hour_histogram" not in hours[0]["payload"]
    assert hours[0]["state"] == "off"


def _seed_shown_measures(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    run_id: str,
    participant_id: str,
    *,
    cases: int,
) -> list[dict]:
    rows = []
    for index, measure in enumerate(("p2_starts_talks", "p3_answers_questions", "p7_asks")):
        payload = {
            "corpus_id": corpus_id,
            "run_id": run_id,
            "snapshot_id": snapshot_id,
            "participant_id": participant_id,
            "measure": measure,
            "period": "all",
            "value": 0.2,
            "low": 0.18,
            "high": 0.22,
            "cases": cases + index,
            "days": 40,
            "reliability": 0.8,
            "state": "shown",
            "word": None,
            "group_median": None,
            "group_q1": None,
            "group_q3": None,
            "group_people": None,
            "differs": False,
            "evidence": [],
            "counter": [],
        }
        session.add(PersonMeasure(id=new_id(), **payload))
        rows.append(payload)
    session.flush()
    return rows


def test_w7_lottery_reserves_half_and_excludes_owner(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Жребий", language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(session, tmp_path, corpus, _equal_people_archive(people=6, days=1))
    people = list(
        session.execute(
            select(Participant)
            .where(Participant.corpus_id == corpus.id)
            .order_by(Participant.id.asc())
        ).scalars()
    )
    assert len(people) == 6
    owner = people[0]
    run = PersonProfileRun(
        id=new_id(),
        corpus_id=corpus.id,
        snapshot_id=snapshot_id,
        rules_version="profile-f1-v1",
        config_hash="a" * 64,
        status="done",
        finished_at=now_utc(),
        error_code=None,
        summary=None,
        created_at=now_utc(),
    )
    session.add(run)
    session.flush()
    measures: list[dict] = []
    for index, person in enumerate(people):
        measures.extend(
            _seed_shown_measures(
                session,
                corpus.id,
                snapshot_id,
                run.id,
                person.id,
                cases=1000 - index,
            )
        )
    reserved = _reserve_portrait_trials(
        session,
        corpus.id,
        snapshot_id,
        run.id,
        measures,
        [],
        owner_participant_id=owner.id,
    )
    session.commit()
    eligible = [person.id for person in people if person.id != owner.id]
    assert reserved == len(eligible) // 2
    trials = list(
        session.execute(
            select(PortraitTrial).where(PortraitTrial.snapshot_id == snapshot_id)
        ).scalars()
    )
    reserved_ids = {row.participant_id for row in trials}
    assert owner.id not in reserved_ids
    expected = sorted(
        eligible, key=lambda person_id: w7_lottery_key(corpus.id, snapshot_id, person_id)
    )[:reserved]
    assert reserved_ids == set(expected)
    volume_ids = [
        person.id
        for person in sorted(people, key=lambda item: (-(1000 - people.index(item)), item.id))
        if person.id != owner.id
    ]
    if set(volume_ids[:reserved]) != set(expected):
        assert reserved_ids != set(volume_ids[:reserved])


def test_reserved_profile_hidden_until_trial_completes(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Скрытый резерв", language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(session, tmp_path, corpus, _people_archive(days=4))
    run_profile_f1(session, corpus.id, snapshot_id)
    session.commit()
    _complete_reserved_trials(session, snapshot_id)
    session.commit()
    people = list(
        session.execute(
            select(Participant)
            .where(Participant.corpus_id == corpus.id)
            .order_by(Participant.id.asc())
        ).scalars()
    )
    reserved_person = people[0]
    other = people[1]
    session.add(
        PortraitTrial(
            id=new_id(),
            corpus_id=corpus.id,
            run_id=session.execute(
                select(PersonProfileRun.id).where(PersonProfileRun.snapshot_id == snapshot_id)
            ).scalar_one(),
            snapshot_id=snapshot_id,
            participant_id=reserved_person.id,
            state="reserved",
            with_topics=False,
        )
    )
    session.commit()
    hidden = get_person_profile(session, corpus.id, snapshot_id, reserved_person.id)
    assert hidden["state"] == "reserved"
    assert hidden["measures"] == []
    assert hidden["findings"] == []
    compared = get_person_profile(
        session, corpus.id, snapshot_id, other.id, compare_with=reserved_person.id
    )
    assert compared.get("state") != "reserved"
    assert compared["compare_reserved"] is True
    assert all(item["participant_id"] != reserved_person.id for item in compared["measures"])
    trial = session.execute(
        select(PortraitTrial).where(
            PortraitTrial.snapshot_id == snapshot_id,
            PortraitTrial.participant_id == reserved_person.id,
        )
    ).scalar_one()
    trial.state = "done"
    session.commit()
    shown = get_person_profile(session, corpus.id, snapshot_id, reserved_person.id)
    assert shown.get("state") != "reserved"
    assert shown["measures"]
    open_other = get_person_profile(session, corpus.id, snapshot_id, other.id)
    assert open_other["measures"]


def test_failed_rerun_keeps_previous_done_run(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Сбой", language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(session, tmp_path, corpus, _people_archive(days=3))
    first = run_profile_f1(session, corpus.id, snapshot_id)
    session.commit()
    before_measures = session.execute(
        select(PersonMeasure).where(PersonMeasure.run_id == first["id"])
    ).all()
    before_facts = session.execute(
        select(PersonMessageFact).where(PersonMessageFact.snapshot_id == snapshot_id)
    ).all()
    person = session.execute(
        select(Participant).where(Participant.corpus_id == corpus.id)
    ).scalars().first()
    assert person is not None
    update_profile_settings(session, corpus.id, person.id, local_portrait_llm=True)
    session.commit()
    import prometheus_observatory.person_profiles.service as profile_service

    original = profile_service.compute_habit_rows

    def _boom(*_args: object, **_kwargs: object) -> tuple[list, list]:
        raise RuntimeError("forced rerun failure")

    profile_service.compute_habit_rows = _boom  # type: ignore[method-assign]
    try:
        try:
            run_profile_f1(session, corpus.id, snapshot_id)
            raise AssertionError("rerun must fail")
        except RuntimeError:
            session.commit()
    finally:
        profile_service.compute_habit_rows = original
    done = session.execute(
        select(PersonProfileRun).where(
            PersonProfileRun.snapshot_id == snapshot_id,
            PersonProfileRun.status == "done",
        )
    ).scalar_one()
    assert done.id == first["id"]
    after_measures = session.execute(
        select(PersonMeasure).where(PersonMeasure.run_id == first["id"])
    ).all()
    after_facts = session.execute(
        select(PersonMessageFact).where(PersonMessageFact.snapshot_id == snapshot_id)
    ).all()
    assert len(after_measures) == len(before_measures)
    assert len(after_facts) == len(before_facts)
    failed = session.execute(
        select(PersonProfileRun).where(
            PersonProfileRun.snapshot_id == snapshot_id,
            PersonProfileRun.status == "failed",
        )
    ).scalars().all()
    assert failed


def test_excluded_person_profile_is_suppressed(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Искл", language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(session, tmp_path, corpus, _people_archive(days=4))
    person = session.execute(
        select(Participant).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Анна"
        )
    ).scalar_one()
    identity = session.execute(
        select(ParticipantIdentity).where(
            ParticipantIdentity.corpus_id == corpus.id,
            ParticipantIdentity.participant_id == person.id,
        )
    ).scalar_one()
    run_profile_f1(session, corpus.id, snapshot_id)
    session.commit()
    session.add(ExcludedPerson(external_id=identity.external_id, checked_corpus_ids=[]))
    session.commit()
    profile = get_person_profile(session, corpus.id, snapshot_id, person.id)
    assert profile["reason"] == "excluded"
    assert profile["measures"] == []
    assert profile["findings"] == []


def test_sender_rewrite_invalidates_profile_run_cache(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Кэш", language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(session, tmp_path, corpus, _people_archive(days=4))
    first = run_profile_f1(session, corpus.id, snapshot_id)
    session.commit()
    again = run_profile_f1(session, corpus.id, snapshot_id)
    assert again["id"] == first["id"]
    anna = session.execute(
        select(Participant).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Анна"
        )
    ).scalar_one()
    identity = session.execute(
        select(ParticipantIdentity).where(
            ParticipantIdentity.corpus_id == corpus.id,
            ParticipantIdentity.participant_id == anna.id,
        )
    ).scalar_one()
    session.add(ExcludedPerson(external_id=identity.external_id, checked_corpus_ids=[]))
    session.commit()
    rebuilt = run_profile_f1(session, corpus.id, snapshot_id)
    session.commit()
    assert rebuilt["id"] != first["id"]
    assert rebuilt["config_hash"] != first["config_hash"]
