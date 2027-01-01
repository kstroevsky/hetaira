from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.models import (
    AnalysisRun,
    Base,
    ConceptCluster,
    ConceptClusterMembership,
    ConceptMention,
    Conversation,
    Corpus,
    Participant,
    PersonFinding,
    PersonProfileSettings,
    PortraitTrial,
    new_id,
    now_utc,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.person_profiles.gate import benjamini_hochberg
from prometheus_observatory.person_profiles.if_then import (
    KIND_IF_THEN,
    KIND_PAIR,
    build_if_then_tables,
    compute_dyad_findings,
    compute_if_then_findings,
    day_permutation_p,
    persist_if_then_findings,
)
from prometheus_observatory.person_profiles.message_facts import replace_message_facts
from prometheus_observatory.person_profiles.recognition import (
    TRIAL_COMPLETED,
    generate_recognition_trials,
    recognition_accuracy,
    submit_recognition_guess,
)
from prometheus_observatory.person_profiles.scan import scan_snapshot
from prometheus_observatory.person_profiles.service import get_person_profile, run_profile_f1
from prometheus_observatory.person_profiles.topics import (
    KIND_TOPIC,
    compute_topic_findings,
    noun_tokens,
)
from prometheus_observatory.person_profiles.voice import (
    KIND_OWN_WORD,
    KIND_P9,
    compute_voice_findings,
    persist_findings,
    person_p9,
)
from prometheus_observatory.person_rules.harmless import is_harmless
from prometheus_observatory.tone.facts import build_tone_facts
from prometheus_observatory.tone.signs import build_sign_snapshot_index, person_expression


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
    chat_id: str = "f2-chat",
) -> str:
    store = ContentAddressedStore(tmp_path / f"store_{corpus.id}")
    payload = {"id": chat_id, "name": "Клуб профилей", "messages": messages}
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


def _prepare(session: Session, tmp_path: Path, messages: list[dict], name: str = "F2"):
    corpus = Corpus(name=name, language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(session, tmp_path, corpus, messages)
    run = run_profile_f1(session, corpus.id, snapshot_id)
    session.commit()
    scan = scan_snapshot(session, corpus.id, snapshot_id)
    replace_message_facts(session, scan)
    session.flush()
    return corpus, snapshot_id, run, scan


def _voice_archive(days: int = 12) -> list[dict]:
    base = datetime(2025, 2, 3, 11, 0, tzinfo=UTC)
    messages: list[dict] = []
    msg_id = 1
    others = [("Борис", "u2"), ("Вера", "u3"), ("Глеб", "u4")]
    for day in range(days):
        when = base + timedelta(days=day)
        messages.append(
            _msg(msg_id, when, "Анна", "u1", f"Кстати проверка шага {day} идёт своим ходом.")
        )
        msg_id += 1
        messages.append(
            _msg(
                msg_id,
                when + timedelta(minutes=2),
                "Анна",
                "u1",
                "Ещё раз кстати смотрим исходный фрагмент.",
            )
        )
        msg_id += 1
        for index, (name, uid) in enumerate(others):
            messages.append(
                _msg(
                    msg_id,
                    when + timedelta(minutes=4 + index),
                    name,
                    uid,
                    f"{name} добавляет короткое наблюдение {day}.",
                )
            )
            msg_id += 1
        messages.append(
            _msg(msg_id, when + timedelta(hours=3), None, None, "Реплика без автора.")
        )
        msg_id += 1
    return messages


def _topic_archive(days: int = 24) -> list[dict]:
    base = datetime(2025, 1, 6, 10, 0, tzinfo=UTC)
    messages: list[dict] = []
    msg_id = 1
    people = [("Анна", "u1"), ("Борис", "u2"), ("Вера", "u3"), ("Глеб", "u4")]
    for day in range(days):
        when = base + timedelta(days=day)
        first = msg_id
        messages.append(
            _msg(msg_id, when, "Анна", "u1", f"Сегодня снова велосипед и маршрут {day}.")
        )
        msg_id += 1
        messages.append(
            _msg(
                msg_id,
                when + timedelta(minutes=3),
                "Борис",
                "u2",
                "Велосипед держит цепь, если её смазать.",
                reply_to_message_id=first,
            )
        )
        msg_id += 1
        for index, (name, uid) in enumerate(people[2:]):
            messages.append(
                _msg(
                    msg_id,
                    when + timedelta(minutes=6 + index),
                    name,
                    uid,
                    f"{name} пишет про чай и хлеб {day}.",
                )
            )
            msg_id += 1
    return messages


def _if_then_archive(days: int = 16, extra_people: int = 0) -> list[dict]:
    base = datetime(2025, 4, 1, 9, 0, tzinfo=UTC)
    messages: list[dict] = []
    msg_id = 1
    people = [("Анна", "u1"), ("Борис", "u2"), ("Вера", "u3"), ("Глеб", "u4")]
    extras = [("Даша", "u5"), ("Егор", "u6"), ("Женя", "u7"), ("Зина", "u8")]
    people.extend(extras[:extra_people])
    for day in range(days):
        when = base + timedelta(days=day)
        question_id = msg_id
        messages.append(_msg(msg_id, when, "Борис", "u2", f"Как проверить шаг {day}?"))
        msg_id += 1
        messages.append(
            _msg(
                msg_id,
                when + timedelta(minutes=1),
                "Анна",
                "u1",
                "Как лучше ответить на этот вопрос сегодня?",
                reply_to_message_id=question_id,
            )
        )
        msg_id += 1
        messages.append(
            _msg(
                msg_id,
                when + timedelta(minutes=2),
                "Анна",
                "u1",
                "Обычная короткая реплика без вопроса.",
            )
        )
        msg_id += 1
        for index, (name, uid) in enumerate(people[2:]):
            messages.append(
                _msg(
                    msg_id,
                    when + timedelta(minutes=5 + index),
                    name,
                    uid,
                    f"{name} добавляет спокойное наблюдение {day}.",
                )
            )
            msg_id += 1
        messages.append(
            _msg(msg_id, when + timedelta(hours=2), None, None, "Сообщение без автора.")
        )
        msg_id += 1
    return messages


def _null_archive(days: int = 16) -> list[dict]:
    base = datetime(2025, 5, 1, 9, 0, tzinfo=UTC)
    messages: list[dict] = []
    msg_id = 1
    people = [("Анна", "u1"), ("Борис", "u2"), ("Вера", "u3"), ("Глеб", "u4"), ("Даша", "u5")]
    for day in range(days):
        when = base + timedelta(days=day)
        for index, (name, uid) in enumerate(people):
            text = f"{name} пишет ровную реплику {day}."
            if day % 2 == 0:
                text = f"{name} спрашивает ровно {day}?"
            messages.append(_msg(msg_id, when + timedelta(minutes=index), name, uid, text))
            msg_id += 1
    return messages


def test_p8_distinctive_word_and_harmless_gate(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id, run, scan = _prepare(session, tmp_path, _voice_archive(days=24))
    findings = compute_voice_findings(session, scan, run_id=run["id"])
    anna = session.execute(
        select(Participant).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Анна"
        )
    ).scalar_one()
    own = [
        row
        for row in findings
        if row["participant_id"] == anna.id and row["kind"] == KIND_OWN_WORD
    ]
    tokens = {row["subject_key"] for row in own if row["state"] != "little_data"}
    assert "кстати" in tokens
    assert "проверка" not in tokens
    assert all(is_harmless(token) or token.startswith("p8_") for token in tokens)
    for row in own:
        payload_state = (row.get("payload") or {}).get("state")
        if payload_state is not None:
            assert row["state"] == payload_state


def test_p8_html_archive_turns_own_words_off(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id, run, _scan = _prepare(session, tmp_path, _voice_archive())
    conversation = session.execute(
        select(Conversation).where(Conversation.corpus_id == corpus.id)
    ).scalar_one()
    conversation.platform = "telegram_html"
    session.flush()
    scan = scan_snapshot(session, corpus.id, snapshot_id)
    assert scan.html_without_spans is True
    findings = compute_voice_findings(session, scan, run_id=run["id"])
    own = [row for row in findings if row["kind"] == KIND_OWN_WORD]
    assert own
    assert all(row["state"] == "off" for row in own)


def test_p8_sensitive_token_hidden_for_non_owner(tmp_path: Path) -> None:
    session = _session()
    messages = _voice_archive()
    messages[0]["text"] = "Кстати вич здесь только как маркер фильтра."
    corpus, snapshot_id, run, scan = _prepare(session, tmp_path, messages)
    findings = compute_voice_findings(session, scan, run_id=run["id"])
    tokens = {row["subject_key"] for row in findings if row["kind"] == KIND_OWN_WORD}
    assert "вич" not in tokens
    anna = session.execute(
        select(Participant).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Анна"
        )
    ).scalar_one()
    owner_findings = compute_voice_findings(
        session, scan, run_id=run["id"], owner_participant_id=anna.id
    )
    owner_tokens = {
        row["subject_key"]
        for row in owner_findings
        if row["kind"] == KIND_OWN_WORD and row["participant_id"] == anna.id
    }
    assert "вич" in owner_tokens or "кстати" in owner_tokens


def test_p9_off_without_tone_and_on_with_facts(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id, run, scan = _prepare(session, tmp_path, _voice_archive())
    anna = session.execute(
        select(Participant).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Анна"
        )
    ).scalar_one()
    absent = person_p9(session, corpus.id, snapshot_id, anna.id)
    assert absent["state"] == "off"
    assert absent["reason"] == "tone_absent"
    findings = compute_voice_findings(session, scan, run_id=run["id"])
    p9_rows = [row for row in findings if row["kind"] == KIND_P9]
    assert p9_rows
    assert all(row["state"] == "off" for row in p9_rows)
    build_tone_facts(session, corpus.id, snapshot_id)
    session.flush()
    present = person_p9(session, corpus.id, snapshot_id, anna.id)
    assert present["reason"] != "tone_absent"
    blob = json.dumps(present, ensure_ascii=False)
    assert "person_share" not in blob
    assert "chat_share" not in blob
    assert "feeling" not in blob
    for item in present.get("items") or []:
        assert "person_share" not in item
        assert "chat_share" not in item
    for item in present.get("reactions") or []:
        assert "posterior" not in item
        assert "named_counts" not in item


def test_p11_topic_profile_and_null_sender_excluded(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id, run, scan = _prepare(session, tmp_path, _topic_archive())
    findings = compute_topic_findings(session, scan, run_id=run["id"])
    anna = session.execute(
        select(Participant).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Анна"
        )
    ).scalar_one()
    topics = [
        row
        for row in findings
        if row["participant_id"] == anna.id and row["kind"] == KIND_TOPIC
    ]
    assert topics
    keys = {row["subject_key"] for row in topics}
    shown_keys = {row["subject_key"] for row in topics if row["state"] == "shown"}
    assert "сегодня" not in shown_keys
    assert "снова" not in shown_keys
    assert "велосипед" in keys or any(row["state"] == "shown" for row in topics)
    participant_ids = {
        row[0]
        for row in session.execute(
            select(Participant.id).where(Participant.corpus_id == corpus.id)
        ).all()
    }
    assert all(row["participant_id"] in participant_ids for row in findings)


def test_p11_profile_off_suppresses_topics(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id, run, scan = _prepare(session, tmp_path, _topic_archive())
    anna = session.execute(
        select(Participant).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Анна"
        )
    ).scalar_one()
    session.add(
        PersonProfileSettings(
            id=new_id(),
            corpus_id=corpus.id,
            participant_id=anna.id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=now_utc(),
        )
    )
    session.flush()
    findings = compute_topic_findings(session, scan, run_id=run["id"])
    assert all(row["participant_id"] != anna.id for row in findings)


def test_bh_fdr_rejects_and_keeps() -> None:
    mask = benjamini_hochberg([0.001, 0.002, 0.80, 0.90], fdr=0.10)
    assert mask[0] is True
    assert mask[1] is True
    assert mask[2] is False
    empty = benjamini_hochberg([0.40, 0.50, 0.60], fdr=0.10)
    assert empty == [False, False, False]


def test_p12_if_then_bh_and_default_floors(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id, run, scan = _prepare(session, tmp_path, _if_then_archive())
    short = compute_if_then_findings(session, scan, run_id=run["id"])
    assert short
    assert all(row["kind"] == KIND_IF_THEN for row in short)
    assert any(row["state"] == "little_data" for row in short)
    relaxed = compute_if_then_findings(
        session,
        scan,
        run_id=run["id"],
        min_days_in=4,
        min_days_out=4,
        n_perm=80,
    )
    persist_if_then_findings(session, relaxed)
    stored = list(
        session.execute(
            select(PersonFinding).where(
                PersonFinding.corpus_id == corpus.id,
                PersonFinding.snapshot_id == snapshot_id,
                PersonFinding.kind == KIND_IF_THEN,
            )
        ).scalars()
    )
    assert stored
    assert all(row.corpus_id == corpus.id and row.snapshot_id == snapshot_id for row in stored)
    shown = [row for row in relaxed if row["state"] == "shown"]
    for row in shown:
        assert row["payload"]["bh_pass"] is True
        assert "p1" in row["payload"]
        assert "p0" in row["payload"]


def test_p12_null_chat_false_discovery_control(tmp_path: Path) -> None:
    session = _session()
    _corpus, _snapshot_id, run, scan = _prepare(session, tmp_path, _null_archive())
    findings = compute_if_then_findings(
        session,
        scan,
        run_id=run["id"],
        min_days_in=4,
        min_days_out=4,
        n_perm=80,
    )
    shown = [row for row in findings if row["state"] == "shown"]
    people = {row["participant_id"] for row in findings}
    assert len(shown) <= max(1, len(people) // 4)


def test_p14_dyads_partner_off_and_null_sender(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id, run, scan = _prepare(session, tmp_path, _if_then_archive())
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
    findings = compute_dyad_findings(
        session, scan, run_id=run["id"], day_floor=4, n_perm=40
    )
    assert findings
    assert all(row["kind"] == KIND_PAIR for row in findings)
    participant_ids = {
        row[0]
        for row in session.execute(
            select(Participant.id).where(Participant.corpus_id == corpus.id)
        ).all()
    }
    assert all(row["participant_id"] in participant_ids for row in findings)
    assert all(row["about_participant_id"] in participant_ids for row in findings)
    session.add(
        PersonProfileSettings(
            id=new_id(),
            corpus_id=corpus.id,
            participant_id=boris.id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=now_utc(),
        )
    )
    session.flush()
    hidden = compute_dyad_findings(
        session, scan, run_id=run["id"], day_floor=4, n_perm=40
    )
    assert all(row["participant_id"] != boris.id for row in hidden)
    assert all(row["about_participant_id"] != boris.id for row in hidden)
    assert any(row["participant_id"] == anna.id for row in findings)


def test_w7_recognition_trial_unlocks_profile(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id, run, _scan = _prepare(session, tmp_path, _topic_archive(days=12))
    people = list(
        session.execute(
            select(Participant)
            .where(Participant.corpus_id == corpus.id)
            .order_by(Participant.id.asc())
        ).scalars()
    )
    assert len(people) >= 4
    reserved = people[:4]
    for person in reserved:
        session.add(
            PortraitTrial(
                id=new_id(),
                corpus_id=corpus.id,
                run_id=run["id"],
                snapshot_id=snapshot_id,
                participant_id=person.id,
                state="reserved",
                with_topics=False,
                candidates=None,
                chosen_id=None,
                correct=None,
            )
        )
    session.flush()
    locked = get_person_profile(session, corpus.id, snapshot_id, reserved[0].id)
    assert locked["reason"] == "reserved"
    generated = generate_recognition_trials(
        session, corpus.id, snapshot_id, run["id"], with_topics=False
    )
    assert generated
    reserved_ids = {person.id for person in reserved}
    for trial in generated:
        blob = json.dumps(trial, ensure_ascii=False)
        assert "participant_id" not in trial
        for person in reserved:
            assert person.display_name not in blob
            assert person.id not in blob
        options = trial["candidates"]["options"]
        assert options
        assert all("candidate_id" in item and "lines" in item for item in options)
        assert all(str(item["candidate_id"]).startswith("cand_") for item in options)
        assert all(item["candidate_id"] not in reserved_ids for item in options)
    round_one = list(
        session.execute(
            select(PortraitTrial).where(
                PortraitTrial.corpus_id == corpus.id,
                PortraitTrial.snapshot_id == snapshot_id,
                PortraitTrial.with_topics.is_(False),
            )
        ).scalars()
    )
    for trial in round_one:
        token_map = (trial.candidates or {}).get("token_map") or {}
        chosen = next(
            token for token, person_id in token_map.items() if person_id == trial.participant_id
        )
        submit_recognition_guess(session, corpus.id, snapshot_id, trial.id, chosen)
    session.flush()
    after_round_one = recognition_accuracy(session, corpus.id, snapshot_id, run["id"])
    assert after_round_one["rounds_finished"] is False
    assert after_round_one["accuracy"] is None
    still_locked = get_person_profile(session, corpus.id, snapshot_id, reserved[0].id)
    assert still_locked["reason"] == "reserved"
    generate_recognition_trials(
        session, corpus.id, snapshot_id, run["id"], with_topics=True
    )
    trials = list(
        session.execute(
            select(PortraitTrial).where(
                PortraitTrial.corpus_id == corpus.id,
                PortraitTrial.snapshot_id == snapshot_id,
            )
        ).scalars()
    )
    hidden = recognition_accuracy(session, corpus.id, snapshot_id, run["id"])
    assert hidden["rounds_finished"] is False
    assert hidden["accuracy"] is None
    for trial in trials:
        if trial.state == TRIAL_COMPLETED:
            continue
        token_map = (trial.candidates or {}).get("token_map") or {}
        chosen = next(
            (
                token
                for token, person_id in token_map.items()
                if person_id == trial.participant_id
            ),
            None,
        )
        if chosen is None:
            options = (trial.candidates or {}).get("options") or []
            chosen = options[0]["candidate_id"] if options else "cand_1"
        submit_recognition_guess(session, corpus.id, snapshot_id, trial.id, chosen)
    session.flush()
    done = list(
        session.execute(
            select(PortraitTrial).where(PortraitTrial.snapshot_id == snapshot_id)
        ).scalars()
    )
    assert done
    assert all(row.state == TRIAL_COMPLETED for row in done)
    unlocked = get_person_profile(session, corpus.id, snapshot_id, reserved[0].id)
    assert unlocked.get("reason") != "reserved"
    assert unlocked["profile_off"] is False
    scored = recognition_accuracy(
        session, corpus.id, snapshot_id, run["id"], with_topics=False
    )
    assert scored["rounds_finished"] is True
    assert scored["n"] >= 1
    assert scored["accuracy"] is not None
    assert scored["wilson_90"]["low"] is not None
    assert scored["clopper_pearson_90"]["high"] is not None
    assert scored["wilson_90"]["low"] <= scored["accuracy"] <= scored["wilson_90"]["high"]


def test_cross_corpus_findings_stay_isolated(tmp_path: Path) -> None:
    session = _session()
    first, snap_a, run_a, scan_a = _prepare(
        session, tmp_path, _voice_archive(), name="Первый"
    )
    second = Corpus(name="Второй", language="ru")
    session.add(second)
    session.commit()
    snap_b = _import_json(
        session, tmp_path, second, _voice_archive(), chat_id="other-chat"
    )
    run_b = run_profile_f1(session, second.id, snap_b)
    session.commit()
    findings = compute_voice_findings(session, scan_a, run_id=run_a["id"])
    persist_if_then_findings(session, findings)
    foreign = list(
        session.execute(
            select(PersonFinding).where(
                PersonFinding.corpus_id == second.id,
                PersonFinding.kind == KIND_OWN_WORD,
            )
        ).scalars()
    )
    assert foreign == []
    local = list(
        session.execute(
            select(PersonFinding).where(
                PersonFinding.corpus_id == first.id,
                PersonFinding.snapshot_id == snap_a,
                PersonFinding.kind == KIND_OWN_WORD,
            )
        ).scalars()
    )
    assert local
    del run_b


def _stable_payload(value: object, names: dict[str, str]) -> object:
    if isinstance(value, dict):
        return {
            str(key): _stable_payload(item, names)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
            if key not in {"message_id", "revision_id", "partner_id"}
        }
    if isinstance(value, list):
        return [_stable_payload(item, names) for item in value]
    if isinstance(value, str) and value in names:
        return names[value]
    return value


def _finding_digest(findings: list[dict], names: dict[str, str]) -> str:
    rows = sorted(
        (
            {
                "person": names.get(row["participant_id"], "unknown"),
                "about": names.get(row.get("about_participant_id") or ""),
                "kind": row["kind"],
                "subject_key": names.get(row["subject_key"], row["subject_key"]),
                "state": row["state"],
                "payload": _stable_payload(row.get("payload") or {}, names),
                "evidence": _stable_payload(row.get("evidence") or [], names),
                "counter": _stable_payload(row.get("counter") or [], names),
            }
            for row in findings
        ),
        key=lambda item: (
            item["person"],
            item["kind"],
            item["subject_key"],
            item["state"],
            json.dumps(item["payload"], sort_keys=True, ensure_ascii=False),
        ),
    )
    return hashlib.sha256(
        json.dumps(rows, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def _all_f2_findings(session: Session, scan, run_id: str) -> list[dict]:
    findings = []
    findings.extend(compute_voice_findings(session, scan, run_id=run_id))
    findings.extend(compute_topic_findings(session, scan, run_id=run_id))
    findings.extend(compute_if_then_findings(session, scan, run_id=run_id, n_perm=40))
    findings.extend(compute_dyad_findings(session, scan, run_id=run_id, n_perm=40))
    return findings


def test_pythonhashseed_f2_digest(tmp_path: Path) -> None:
    session = _session()
    corpus, _snapshot_id, run, scan = _prepare(session, tmp_path, _voice_archive())
    names = {
        row.id: row.display_name
        for row in session.execute(
            select(Participant).where(Participant.corpus_id == corpus.id)
        ).scalars()
    }
    findings = _all_f2_findings(session, scan, run["id"])
    digest = _finding_digest(findings, names)
    script = r"""
import hashlib, json, sys, io
from pathlib import Path
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.models import Base, Corpus, Participant
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.person_profiles.if_then import (
    compute_dyad_findings, compute_if_then_findings,
)
from prometheus_observatory.person_profiles.message_facts import replace_message_facts
from prometheus_observatory.person_profiles.scan import scan_snapshot
from prometheus_observatory.person_profiles.service import run_profile_f1
from prometheus_observatory.person_profiles.topics import compute_topic_findings
from prometheus_observatory.person_profiles.voice import compute_voice_findings

def stable_payload(value, names):
    if isinstance(value, dict):
        return {
            str(key): stable_payload(item, names)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
            if key not in {"message_id", "revision_id", "partner_id"}
        }
    if isinstance(value, list):
        return [stable_payload(item, names) for item in value]
    if isinstance(value, str) and value in names:
        return names[value]
    return value

engine = create_engine(
    "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
)
Base.metadata.create_all(engine)
session = Session(engine, expire_on_commit=False)
corpus = Corpus(name="F2", language="ru")
session.add(corpus)
session.commit()
messages = json.loads(sys.argv[1])
store = ContentAddressedStore(Path(sys.argv[2]))
payload = {"id": "f2-chat", "name": "Клуб профилей", "messages": messages}
obj = store.put_stream(io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8")))
result = ImportService(session).import_object(
    corpus, obj, "export.json", "application/json", "telegram"
)
session.commit()
run = run_profile_f1(session, corpus.id, result.snapshot_id)
scan = scan_snapshot(session, corpus.id, result.snapshot_id)
replace_message_facts(session, scan)
names = {
    row.id: row.display_name
    for row in session.execute(
        select(Participant).where(Participant.corpus_id == corpus.id)
    ).scalars()
}
findings = []
findings.extend(compute_voice_findings(session, scan, run_id=run["id"]))
findings.extend(compute_topic_findings(session, scan, run_id=run["id"]))
findings.extend(compute_if_then_findings(session, scan, run_id=run["id"], n_perm=40))
findings.extend(compute_dyad_findings(session, scan, run_id=run["id"], n_perm=40))
rows = sorted(
    (
        {
            "person": names.get(row["participant_id"], "unknown"),
            "about": names.get(row.get("about_participant_id") or "", None),
            "kind": row["kind"],
            "subject_key": names.get(row["subject_key"], row["subject_key"]),
            "state": row["state"],
            "payload": stable_payload(row.get("payload") or {}, names),
            "evidence": stable_payload(row.get("evidence") or [], names),
            "counter": stable_payload(row.get("counter") or [], names),
        }
        for row in findings
    ),
    key=lambda item: (
        item["person"],
        item["kind"],
        item["subject_key"],
        item["state"],
        json.dumps(item["payload"], sort_keys=True, ensure_ascii=False),
    ),
)
digest = hashlib.sha256(
    json.dumps(rows, sort_keys=True, ensure_ascii=False).encode("utf-8")
).hexdigest()
print(digest)
"""
    env = os.environ.copy()
    env["PYTHONHASHSEED"] = "1"
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    first = subprocess.check_output(
        [sys.executable, "-c", script, json.dumps(_voice_archive()), str(tmp_path / "h1")],
        env=env,
        text=True,
    ).strip()
    env["PYTHONHASHSEED"] = "2"
    second = subprocess.check_output(
        [sys.executable, "-c", script, json.dumps(_voice_archive()), str(tmp_path / "h2")],
        env=env,
        text=True,
    ).strip()
    assert first == second == digest


def test_p8_twelve_day_gate_stays_little_data(tmp_path: Path) -> None:
    session = _session()
    corpus, _snapshot_id, run, scan = _prepare(session, tmp_path, _voice_archive(days=12))
    findings = compute_voice_findings(session, scan, run_id=run["id"])
    anna = session.execute(
        select(Participant).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Анна"
        )
    ).scalar_one()
    own = [
        row
        for row in findings
        if row["participant_id"] == anna.id and row["kind"] == KIND_OWN_WORD
    ]
    assert own
    assert all(row["state"] != "shown" for row in own)
    for row in own:
        payload_state = (row.get("payload") or {}).get("state")
        if payload_state is not None:
            assert row["state"] == payload_state
            assert payload_state != "shown"


def test_p8_strips_topic_nouns_before_scoring(tmp_path: Path) -> None:
    session = _session()
    corpus, _snapshot_id, run, scan = _prepare(session, tmp_path, _voice_archive(days=24))
    findings = compute_voice_findings(session, scan, run_id=run["id"])
    anna = session.execute(
        select(Participant).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Анна"
        )
    ).scalar_one()
    tokens = {
        row["subject_key"]
        for row in findings
        if row["participant_id"] == anna.id and row["kind"] == KIND_OWN_WORD
    }
    for noun in ("проверка", "шаг", "ход"):
        assert noun not in tokens
        assert noun_tokens(noun)


def test_w7_public_trial_hides_ids_and_own_words(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id, run, scan = _prepare(session, tmp_path, _voice_archive(days=24))
    persist_findings(session, compute_voice_findings(session, scan, run_id=run["id"]))
    people = list(
        session.execute(
            select(Participant)
            .where(Participant.corpus_id == corpus.id)
            .order_by(Participant.id.asc())
        ).scalars()
    )
    reserved = people[:4]
    for person in reserved:
        session.add(
            PortraitTrial(
                id=new_id(),
                corpus_id=corpus.id,
                run_id=run["id"],
                snapshot_id=snapshot_id,
                participant_id=person.id,
                state="reserved",
                with_topics=False,
                candidates=None,
                chosen_id=None,
                correct=None,
            )
        )
    session.flush()
    generated = generate_recognition_trials(
        session, corpus.id, snapshot_id, run["id"], with_topics=False
    )
    blob = json.dumps(generated, ensure_ascii=False)
    assert "own_word" not in blob
    assert "кстати" not in blob
    for trial in generated:
        assert "participant_id" not in trial
        for person in reserved:
            assert person.id not in json.dumps(trial, ensure_ascii=False)
            assert person.display_name not in json.dumps(trial["candidates"], ensure_ascii=False)


def test_p11_nouns_only_and_each_half_rule(tmp_path: Path) -> None:
    session = _session()
    messages = _topic_archive(days=24)
    for index, row in enumerate(messages):
        if row.get("from") == "Анна" and index < 8:
            row["text"] = "Сегодня снова велосипед только в начале."
    corpus, _snapshot_id, run, scan = _prepare(session, tmp_path, messages)
    findings = compute_topic_findings(session, scan, run_id=run["id"])
    anna = session.execute(
        select(Participant).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Анна"
        )
    ).scalar_one()
    shown = [
        row["subject_key"]
        for row in findings
        if row["participant_id"] == anna.id and row["state"] == "shown"
    ]
    assert "сегодня" not in shown
    assert "снова" not in shown
    assert "чай" not in shown
    assert "хлеб" not in shown
    assert noun_tokens("сегодня") == set()
    assert noun_tokens("снова") == set()


def test_p11_cluster_join_uses_message_id(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id, run, scan = _prepare(session, tmp_path, _topic_archive(days=24))
    anna = session.execute(
        select(Participant).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Анна"
        )
    ).scalar_one()
    anna_rows = [row for row in scan.rows if row.sender_id == anna.id]
    analysis = AnalysisRun(
        id=new_id(),
        snapshot_id=snapshot_id,
        run_type="concepts",
        status="done",
        configuration={},
    )
    session.add(analysis)
    session.flush()
    cluster = ConceptCluster(
        id=new_id(),
        run_id=analysis.id,
        cluster_key="clusterbike",
        version=1,
        identity_level="lemma",
        identity_key_version="v1",
        content_hash=hashlib.sha256(b"clusterbike").hexdigest(),
    )
    session.add(cluster)
    session.flush()
    for row in anna_rows:
        mention = ConceptMention(
            id=new_id(),
            snapshot_id=snapshot_id,
            run_id=analysis.id,
            message_id=row.message_id,
            revision_id=row.revision_id,
            start_codepoint=0,
            end_codepoint=4,
            exact_text="вело",
            exact_text_hash=hashlib.sha256(row.message_id.encode()).hexdigest(),
            normalized_text="велосипед",
            mention_kind="concept",
            producer="test",
            content_hash=hashlib.sha256(f"mention:{row.message_id}".encode()).hexdigest(),
        )
        session.add(mention)
        session.flush()
        session.add(
            ConceptClusterMembership(
                id=new_id(),
                cluster_id=cluster.id,
                mention_id=mention.id,
                membership_basis="exact",
                content_hash=hashlib.sha256(f"member:{row.message_id}".encode()).hexdigest(),
            )
        )
    session.flush()
    findings = compute_topic_findings(session, scan, run_id=run["id"])
    anna_topics = [
        row
        for row in findings
        if row["participant_id"] == anna.id and row["kind"] == KIND_TOPIC
    ]
    assert any((row.get("payload") or {}).get("source") == "clusters" for row in anna_topics)
    assert any(row["subject_key"] == "clusterbike" for row in anna_topics)


def test_p12_frozen_statistic_situations_and_group_floor(tmp_path: Path) -> None:
    session = _session()
    _corpus, _snapshot_id, run, scan = _prepare(
        session, tmp_path, _if_then_archive(days=16, extra_people=2)
    )
    findings = compute_if_then_findings(
        session, scan, run_id=run["id"], min_days_in=4, min_days_out=4, n_perm=40
    )
    situations = {str(row["payload"].get("situation") or "") for row in findings}
    assert any(item.startswith("topic:") for item in situations)
    assert "newcomer" in situations
    scored = [row for row in findings if "T" in (row.get("payload") or {})]
    if scored:
        assert all("s_e" in row["payload"] for row in scored)
    four = _prepare(session, tmp_path, _if_then_archive(), name="Four")
    four_findings = compute_if_then_findings(
        session, four[3], run_id=four[2]["id"], min_days_in=4, min_days_out=4, n_perm=20
    )
    eligible_days = [
        row
        for row in four_findings
        if int(row["payload"].get("days_in") or 0) >= 4
        and int(row["payload"].get("days_out") or 0) >= 4
    ]
    assert eligible_days
    assert all(row["state"] == "no_group" for row in eligible_days)


def test_p12_profile_off_partner_skipped(tmp_path: Path) -> None:
    session = _session()
    corpus, _snapshot_id, run, scan = _prepare(session, tmp_path, _if_then_archive())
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
    session.add(
        PersonProfileSettings(
            id=new_id(),
            corpus_id=corpus.id,
            participant_id=boris.id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=now_utc(),
        )
    )
    session.flush()
    findings = compute_if_then_findings(
        session, scan, run_id=run["id"], min_days_in=4, min_days_out=4, n_perm=20
    )
    leaked = [
        row
        for row in findings
        if row["participant_id"] == anna.id
        and (
            row.get("about_participant_id") == boris.id
            or str(row["subject_key"]).endswith(boris.id)
        )
    ]
    assert leaked == []


def test_p14_pair_test_floor_and_baseline(tmp_path: Path) -> None:
    session = _session()
    corpus, _snapshot_id, run, scan = _prepare(session, tmp_path, _if_then_archive())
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
    defaulted = compute_dyad_findings(session, scan, run_id=run["id"], n_perm=20)
    anna_boris = [
        row
        for row in defaulted
        if row["participant_id"] == anna.id and row["about_participant_id"] == boris.id
    ]
    assert anna_boris
    assert all(row["state"] == "little_data" for row in anna_boris)
    relaxed = compute_dyad_findings(
        session, scan, run_id=run["id"], day_floor=4, n_perm=20
    )
    pair = next(
        row
        for row in relaxed
        if row["participant_id"] == anna.id and row["about_participant_id"] == boris.id
    )
    assert pair["payload"]["pair_test"] == "p12_writes_to_j"
    assert "p0" in pair["payload"]
    assert pair["payload"].get("p0") is not None
    assert "days_out" in pair["payload"]


def test_p12_overlap_day_label_shuffle_is_nonsignificant() -> None:
    in_rates = {day: 0.45 for day in range(0, 30)}
    out_rates = {day: 0.45 for day in range(20, 50)}
    _t_stat, p_value = day_permutation_p(
        in_rates,
        out_rates,
        expected=0.05,
        expected_se=0.0,
        seed=b"overlap-fixture",
        n_perm=400,
    )
    assert p_value > 0.10
    equal_in = {day: 0.4 for day in range(0, 30)}
    equal_out = {day: 0.4 for day in range(20, 50)}
    _equal_t, equal_p = day_permutation_p(
        equal_in,
        equal_out,
        expected=0.0,
        expected_se=0.0,
        seed=b"equal-rate-chat",
        n_perm=400,
    )
    assert equal_p > 0.10


def test_p12_permutation_power_separated_and_mixed_days() -> None:
    separated_in = {day: 0.85 + (day % 5) * 0.02 for day in range(0, 30)}
    separated_out = {day: 0.10 + (day % 5) * 0.02 for day in range(30, 90)}
    sep_t, sep_p = day_permutation_p(
        separated_in,
        separated_out,
        expected=0.0,
        expected_se=0.0,
        seed=b"separated-power",
        n_perm=400,
    )
    mixed_in = {day: 0.85 + (day % 5) * 0.02 for day in range(0, 40)}
    mixed_out = {day: 0.10 + (day % 5) * 0.02 for day in range(0, 40)}
    mix_t, mix_p = day_permutation_p(
        mixed_in,
        mixed_out,
        expected=0.0,
        expected_se=0.0,
        seed=b"mixed-power",
        n_perm=400,
    )
    assert abs(sep_t) > 10
    assert abs(mix_t) > 10
    assert sep_p < 0.02
    assert mix_p < 0.02


def _power_if_then_archive(days: int = 45) -> list[dict]:
    base = datetime(2025, 6, 1, 9, 0, tzinfo=UTC)
    messages: list[dict] = []
    msg_id = 1
    others = [("Вера", "u3"), ("Глеб", "u4"), ("Даша", "u5"), ("Егор", "u6"), ("Женя", "u7")]
    for day in range(days):
        when = base + timedelta(days=day)
        question_id = msg_id
        messages.append(_msg(msg_id, when, "Борис", "u2", f"Как проверить шаг {day}?"))
        msg_id += 1
        messages.append(
            _msg(
                msg_id,
                when + timedelta(minutes=1),
                "Анна",
                "u1",
                "Как лучше ответить на этот вопрос сегодня?",
                reply_to_message_id=question_id,
            )
        )
        msg_id += 1
        anna_out = (
            "Как ещё раз спросить про обычный день?"
            if day % 10 == 0
            else "Обычная короткая реплика без вопроса."
        )
        messages.append(_msg(msg_id, when + timedelta(minutes=2), "Анна", "u1", anna_out))
        msg_id += 1
        for index, (name, uid) in enumerate(others):
            if day < 20:
                messages.append(
                    _msg(
                        msg_id,
                        when + timedelta(minutes=4 + index),
                        name,
                        uid,
                        f"{name} спокойно отвечает без вопроса {day}.",
                        reply_to_message_id=question_id,
                    )
                )
                msg_id += 1
            messages.append(
                _msg(
                    msg_id,
                    when + timedelta(minutes=12 + index),
                    name,
                    uid,
                    f"{name} добавляет спокойное наблюдение {day}.",
                )
            )
            msg_id += 1
    return messages


def test_p12_strong_pattern_reaches_shown_after_bh(tmp_path: Path) -> None:
    session = _session()
    corpus, _snapshot_id, run, scan = _prepare(
        session, tmp_path, _power_if_then_archive()
    )
    findings = compute_if_then_findings(
        session,
        scan,
        run_id=run["id"],
        min_days_in=10,
        min_days_out=10,
        n_perm=200,
    )
    anna = session.execute(
        select(Participant).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Анна"
        )
    ).scalar_one()
    shown = [
        row
        for row in findings
        if row["participant_id"] == anna.id and row["state"] == "shown"
    ]
    assert shown
    assert all(row["payload"].get("bh_pass") is True for row in shown)
    assert any(float(row["payload"].get("p_value") or 1.0) < 0.02 for row in shown)
    _null_corpus, _null_snap, null_run, null_scan = _prepare(
        session, tmp_path, _null_archive(days=45), name="NullPower"
    )
    null_findings = compute_if_then_findings(
        session,
        null_scan,
        run_id=null_run["id"],
        min_days_in=10,
        min_days_out=10,
        n_perm=80,
    )
    assert all(row["state"] != "shown" for row in null_findings)


def test_p12_equal_rate_mixed_days_with_chat_baseline_stay_null() -> None:
    in_rates = {day: 0.4 for day in range(40)}
    out_rates = {day: 0.4 for day in range(40)}
    t_stat, p_value = day_permutation_p(
        in_rates,
        out_rates,
        expected=1e-4,
        expected_se=0.0064,
        seed=b"equal-rate-mixed-ese",
        n_perm=400,
    )
    assert abs(t_stat) < 0.02
    assert p_value > 0.20


def _homogeneous_zero_ask_archive(days: int = 90) -> list[dict]:
    base = datetime(2025, 7, 1, 9, 0, tzinfo=UTC)
    messages: list[dict] = []
    msg_id = 1
    people = [
        ("Анна", "u1"),
        ("Борис", "u2"),
        ("Вера", "u3"),
        ("Глеб", "u4"),
        ("Даша", "u5"),
        ("Егор", "u6"),
        ("Женя", "u7"),
    ]
    for day in range(days):
        when = base + timedelta(days=day)
        morning = people[:2] if day < 45 else people
        for index, (name, uid) in enumerate(morning):
            messages.append(
                _msg(
                    msg_id,
                    when + timedelta(minutes=index),
                    name,
                    uid,
                    f"{name} пишет ровную реплику {day}.",
                )
            )
            msg_id += 1
        evening = people if day < 45 else people[:2]
        for index, (name, uid) in enumerate(evening):
            messages.append(
                _msg(
                    msg_id,
                    when + timedelta(hours=3, minutes=index),
                    name,
                    uid,
                    f"{name} добавляет спокойное наблюдение {day}.",
                )
            )
            msg_id += 1
    return messages


def test_p12_homogeneous_zero_counts_stay_null(tmp_path: Path) -> None:
    session = _session()
    _corpus, _snapshot_id, run, scan = _prepare(
        session, tmp_path, _homogeneous_zero_ask_archive()
    )
    findings = compute_if_then_findings(
        session,
        scan,
        run_id=run["id"],
        min_days_in=10,
        min_days_out=10,
        n_perm=200,
    )
    scored = [
        row
        for row in findings
        if row["payload"].get("p1") == 0
        and row["payload"].get("p0") == 0
        and "p_value" in row["payload"]
    ]
    assert scored
    assert all(float(row["payload"]["p_value"]) > 0.20 for row in scored)
    assert all(row["state"] != "shown" for row in findings)


def test_p11_member_name_vera_is_not_a_topic(tmp_path: Path) -> None:
    assert "вера" not in noun_tokens("Вера")
    assert "велосипед" in noun_tokens("Велосипед")
    session = _session()
    messages = _topic_archive(days=24)
    for row in messages:
        if row.get("from") == "Анна":
            row["text"] = f"{row['text']} Вера рядом."
    corpus, _snapshot_id, run, scan = _prepare(session, tmp_path, messages)
    findings = compute_topic_findings(session, scan, run_id=run["id"])
    shown = {row["subject_key"] for row in findings if row["state"] == "shown"}
    assert "вера" not in shown
    if_then = compute_if_then_findings(
        session, scan, run_id=run["id"], min_days_in=4, min_days_out=4, n_perm=20
    )
    situations = {str(row["payload"].get("situation") or "") for row in if_then}
    assert "topic:вера" not in situations
    reused = compute_dyad_findings(
        session,
        scan,
        run_id=run["id"],
        day_floor=4,
        n_perm=20,
        source_findings=if_then,
    )
    recomputed = compute_dyad_findings(
        session, scan, run_id=run["id"], day_floor=4, n_perm=20
    )
    assert [row["subject_key"] for row in reused] == [
        row["subject_key"] for row in recomputed
    ]
    del corpus


def test_f2_shared_tables_match_standalone_dyads_on_45_day_archive(tmp_path: Path) -> None:
    session = _session()
    _corpus, _snapshot_id, run, scan = _prepare(
        session, tmp_path, _if_then_archive(days=45, extra_people=4)
    )
    tables = build_if_then_tables(session, scan)
    if_then = compute_if_then_findings(session, scan, run_id=run["id"], tables=tables)
    shared = compute_dyad_findings(session, scan, run_id=run["id"], tables=tables)
    standalone = compute_dyad_findings(session, scan, run_id=run["id"])
    drifted = compute_dyad_findings(
        session, scan, run_id=run["id"], source_findings=if_then
    )
    assert shared == standalone
    assert shared
    assert any(row["state"] != "little_data" for row in shared)
    assert drifted
    assert all(row["state"] == "little_data" for row in drifted)
    session.close()


def _p9_floor_archive(days: int = 12) -> list[dict]:
    base = datetime(2025, 2, 3, 11, 0, tzinfo=UTC)
    messages: list[dict] = []
    msg_id = 1
    people = [("Анна", "u1"), ("Борис", "u2"), ("Вера", "u3"), ("Глеб", "u4")]
    texts = {
        "Анна": "наш стенд снова)",
        "Борис": "ахаха вот это да",
        "Вера": "тоже стенд)",
        "Глеб": "обычный ответ про стенд",
    }
    for day in range(days):
        when = base + timedelta(days=day)
        for turn in range(2):
            for index, (name, uid) in enumerate(people):
                messages.append(
                    _msg(
                        msg_id,
                        when + timedelta(minutes=turn * 4 + index),
                        name,
                        uid,
                        texts[name],
                    )
                )
                msg_id += 1
    return messages


def test_p9_shared_sign_index_matches_standalone_and_caps_queries(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id, run, scan = _prepare(session, tmp_path, _p9_floor_archive())
    build_tone_facts(session, corpus.id, snapshot_id)
    session.flush()
    people = list(
        session.scalars(select(Participant).where(Participant.corpus_id == corpus.id))
    )
    index = build_sign_snapshot_index(session, corpus.id, snapshot_id)
    for person in people:
        standalone = person_expression(session, corpus.id, snapshot_id, person.id)
        shared = person_expression(
            session, corpus.id, snapshot_id, person.id, index=index
        )
        assert shared == standalone
        p9_standalone = person_p9(session, corpus.id, snapshot_id, person.id)
        p9_shared = person_p9(session, corpus.id, snapshot_id, person.id, index=index)
        assert p9_shared["items"] == p9_standalone["items"]
        assert p9_shared["reason"] == p9_standalone["reason"]

    sql_count = 0
    sign_scans = 0

    def _count(_conn, _cursor, statement, _parameters, _context, _executemany) -> None:
        nonlocal sql_count, sign_scans
        sql_count += 1
        if "snapshot_sign_uses" in statement.lower():
            sign_scans += 1

    bind = session.get_bind()
    event.listen(bind, "before_cursor_execute", _count)
    try:
        for person in people:
            person_expression(
                session, corpus.id, snapshot_id, person.id, index=index
            )
    finally:
        event.remove(bind, "before_cursor_execute", _count)
    assert sign_scans == 0
    assert sql_count == 0

    sign_scans = 0
    event.listen(bind, "before_cursor_execute", _count)
    try:
        compute_voice_findings(session, scan, run_id=run["id"])
    finally:
        event.remove(bind, "before_cursor_execute", _count)
    assert sign_scans <= 2
    session.close()
