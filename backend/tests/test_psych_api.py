"""HTTP coverage for psych settings, runs, questionnaires, and frontier reads."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from prometheus_observatory.api_psych import router
from prometheus_observatory.database import get_session
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.models import (
    Base,
    Corpus,
    ExcludedPerson,
    Participant,
    ParticipantIdentity,
    PersonConsent,
    PortraitTrial,
    PsychQuestionnaire,
    TraitResult,
    new_id,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.person_profiles.psych.coping_framing import COMPETING_COPE
from prometheus_observatory.person_profiles.psych.tier2 import TYPE_TOKEN
from prometheus_observatory.person_profiles.service import (
    run_profile_f1,
    update_profile_settings,
)


def _session() -> Session:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return Session(engine, expire_on_commit=False)


def _client(session: Session) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: session
    return TestClient(app, raise_server_exceptions=False)


def _import_json(
    session: Session,
    tmp_path: Path,
    corpus: Corpus,
    messages: list[dict],
    *,
    chat_id: str = "psych-api-chat",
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


def _archive(days: int = 12) -> list[dict]:
    base = datetime(2025, 1, 6, 10, 0, tzinfo=UTC)
    messages: list[dict] = []
    msg_id = 1
    for day in range(days):
        when = base + timedelta(days=day)
        question_id = msg_id
        messages.append(
            _msg(msg_id, when, "Анна", "u1", f"Как проверить шаг {day}? Нужна свобода выбора.")
        )
        msg_id += 1
        messages.append(
            _msg(
                msg_id,
                when + timedelta(minutes=1),
                "Борис",
                "u2",
                "Спасибо. Сначала смотрим исходный фрагмент и только потом делаем вывод.",
                reply_to_message_id=question_id,
            )
        )
        msg_id += 1
        messages.append(
            _msg(
                msg_id,
                when + timedelta(minutes=2),
                "Вера",
                "u3",
                "Кажется, равенство и забота здесь важны. Я INTJ, если это кому-то интересно.",
            )
        )
        msg_id += 1
        messages.append(
            _msg(
                msg_id,
                when + timedelta(minutes=3),
                "Глеб",
                "u4",
                "Борис говорит про справедливость и власть. Пожалуйста, продолжим.",
            )
        )
        msg_id += 1
        messages.append(
            _msg(
                msg_id,
                when + timedelta(hours=2),
                None,
                None,
                "Реплика без установленного автора про свободу.",
            )
        )
        msg_id += 1
    return messages


def _frontier_archive() -> list[dict]:
    base = datetime(2025, 3, 1, 11, 0, tzinfo=UTC)
    messages: list[dict] = []
    msg_id = 1
    for day in (0, 1, 2, 4, 5, 6, 7, 8):
        when = base + timedelta(days=day)
        anna_id = msg_id
        messages.append(
            _msg(
                msg_id,
                when,
                "Анна",
                "u1",
                "Я тогда помню: в тот день дома я решил остаться. "
                "Сначала было плохо, но потом стало лучше. Вместе с друзьями.",
            )
        )
        msg_id += 1
        messages.append(
            _msg(
                msg_id,
                when + timedelta(minutes=2),
                "Борис",
                "u2",
                "Анна, ты неправ в этом шаге. Давай разберём спокойно.",
                reply_to_message_id=anna_id,
            )
        )
        msg_id += 1
        boris_id = msg_id - 1
        messages.append(
            _msg(
                msg_id,
                when + timedelta(minutes=4),
                "Анна",
                "u1",
                "Признаю, давай разберём. С другой стороны это урок. Спасибо.",
                reply_to_message_id=boris_id,
            )
        )
        msg_id += 1
        messages.append(
            _msg(
                msg_id,
                when + timedelta(minutes=6),
                "Вера",
                "u3",
                "Давай решим: план такой, шаг первый. Ёлка и елка рядом.",
            )
        )
        msg_id += 1
        messages.append(
            _msg(
                msg_id,
                when + timedelta(hours=1),
                "Глеб",
                "u4",
                "Кажется, можно иначе. Подскажите, нужен совет.",
            )
        )
        msg_id += 1
    return messages


def _complete_reserved(session: Session, snapshot_id: str) -> None:
    rows = session.execute(
        select(PortraitTrial).where(
            PortraitTrial.snapshot_id == snapshot_id,
            PortraitTrial.state == "reserved",
        )
    ).scalars()
    for row in rows:
        row.state = "done"
    session.flush()


def _readable(session: Session, corpus_id: str, snapshot_id: str) -> Participant:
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


def _ready(
    session: Session, tmp_path: Path, *, days: int = 12, complete_reserved: bool = True
) -> tuple[Corpus, str]:
    corpus = Corpus(name="Псих API", language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(session, tmp_path, corpus, _archive(days=days))
    run_profile_f1(session, corpus.id, snapshot_id)
    session.commit()
    if complete_reserved:
        _complete_reserved(session, snapshot_id)
        session.commit()
    return corpus, snapshot_id


def _assert_no_ranking_or_types(payload: object) -> None:
    blob = json.dumps(payload, ensure_ascii=False)
    assert TYPE_TOKEN.search(blob) is None
    assert '"quadra"' not in blob.lower()
    lowered = blob.lower()
    for banned in ("clock_hour", "hour_histogram", "trait_label"):
        assert banned not in lowered


def test_settings_default_off_and_update(tmp_path: Path) -> None:
    session = _session()
    corpus, _snapshot = _ready(session, tmp_path, days=3)
    client = _client(session)
    got = client.get(f"/api/corpora/{corpus.id}/psych/settings")
    assert got.status_code == 200
    body = got.json()
    assert body["tier2_on"] is False
    assert body["llm_act_coding_on"] is False
    assert body["moral_discourse_others_on"] is False
    updated = client.put(
        f"/api/corpora/{corpus.id}/psych/settings",
        json={"tier2_on": True, "moral_discourse_others_on": True},
    )
    assert updated.status_code == 200
    assert updated.json()["tier2_on"] is True
    assert updated.json()["moral_discourse_others_on"] is True
    missing = client.get("/api/corpora/missing-corpus/psych/settings")
    assert missing.status_code == 404


def test_psych_run_requires_finished_profile_run(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Рано", language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(session, tmp_path, corpus, _archive(days=3))
    client = _client(session)
    created = client.post(
        f"/api/corpora/{corpus.id}/psych-runs", json={"snapshot_id": snapshot_id}
    )
    assert created.status_code == 409
    assert created.json()["detail"] == "profile_run_required"


def test_tier1_run_and_profile_without_trait_labels(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id = _ready(session, tmp_path)
    client = _client(session)
    created = client.post(
        f"/api/corpora/{corpus.id}/psych-runs", json={"snapshot_id": snapshot_id}
    )
    assert created.status_code == 200
    assert created.json()["status"] == "done"
    latest = client.get(
        f"/api/corpora/{corpus.id}/psych-runs", params={"snapshot_id": snapshot_id}
    )
    assert latest.status_code == 200
    assert latest.json()["id"] == created.json()["id"]
    person = _readable(session, corpus.id, snapshot_id)
    profile = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/psych",
        params={"snapshot_id": snapshot_id},
    )
    assert profile.status_code == 200
    body = profile.json()
    assert body["density"]
    assert "caps" in body
    assert "ipc" in body
    assert "discourse" in body
    assert "pairs" in body
    assert "lexicon_manifests" in body
    assert "tier2" not in body
    assert "lore" not in body
    _assert_no_ranking_or_types(body)
    for row in body["density"]:
        assert "hour" not in row


def test_tier2_default_off_then_opt_in_without_type_codes(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id = _ready(session, tmp_path)
    client = _client(session)
    assert (
        client.post(
            f"/api/corpora/{corpus.id}/psych-runs", json={"snapshot_id": snapshot_id}
        ).status_code
        == 200
    )
    person = _readable(session, corpus.id, snapshot_id)
    off = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/psych/tier2",
        params={"snapshot_id": snapshot_id},
    )
    assert off.status_code == 200
    assert off.json()["state"] == "off"
    assert off.json()["lenses"] == []
    client.put(f"/api/corpora/{corpus.id}/psych/settings", json={"tier2_on": True})
    rerun = client.post(
        f"/api/corpora/{corpus.id}/psych-runs", json={"snapshot_id": snapshot_id}
    )
    assert rerun.status_code == 200
    on = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/psych/tier2",
        params={"snapshot_id": snapshot_id},
    )
    assert on.status_code == 200
    payload = on.json()
    assert payload["tier2_on"] is True
    assert payload["lenses"]
    _assert_no_ranking_or_types(payload)
    vera = session.execute(
        select(Participant).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Вера"
        )
    ).scalar_one()
    lore = client.get(
        f"/api/corpora/{corpus.id}/participants/{vera.id}/psych/lore",
        params={"snapshot_id": snapshot_id},
    )
    assert lore.status_code == 200
    assert lore.json()["items"]


def test_moral_discourse_others_hidden_by_default(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id = _ready(session, tmp_path)
    client = _client(session)
    client.post(f"/api/corpora/{corpus.id}/psych-runs", json={"snapshot_id": snapshot_id})
    gleb = session.execute(
        select(Participant).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Глеб"
        )
    ).scalar_one()
    profile = client.get(
        f"/api/corpora/{corpus.id}/participants/{gleb.id}/psych",
        params={"snapshot_id": snapshot_id},
    )
    assert profile.status_code == 200
    body = profile.json()
    assert body["settings"]["moral_discourse_others_on"] is False
    assert all(hit.get("source") != "other" for hit in body["discourse_hits"])


def test_consent_questionnaire_and_withdraw_cascade(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id = _ready(session, tmp_path, days=3)
    person = session.execute(
        select(Participant).where(Participant.corpus_id == corpus.id)
    ).scalars().first()
    assert person is not None
    client = _client(session)
    denied = client.post(
        f"/api/corpora/{corpus.id}/participants/{person.id}/questionnaires",
        json={"consent_id": "missing-consent", "instrument": "bfi2_ru", "answers": [3] * 60},
    )
    assert denied.status_code == 404
    granted = client.post(
        f"/api/corpora/{corpus.id}/participants/{person.id}/consents", json={}
    )
    assert granted.status_code == 200
    consent_id = granted.json()["id"]
    bfi = client.post(
        f"/api/corpora/{corpus.id}/participants/{person.id}/questionnaires",
        json={"consent_id": consent_id, "instrument": "bfi2_ru", "answers": [3] * 60},
    )
    assert bfi.status_code == 200
    assert bfi.json()["bands"]
    hexaco = client.post(
        f"/api/corpora/{corpus.id}/participants/{person.id}/questionnaires",
        json={"consent_id": consent_id, "instrument": "hexaco_ru", "answers": [4] * 100},
    )
    assert hexaco.status_code == 200
    pvqrr = client.post(
        f"/api/corpora/{corpus.id}/participants/{person.id}/questionnaires",
        json={"consent_id": consent_id, "instrument": "pvqrr_ru", "answers": [3] * 57},
    )
    assert pvqrr.status_code == 200
    listed = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/questionnaires",
        params={"snapshot_id": snapshot_id},
    )
    assert listed.status_code == 200
    instruments = {row["instrument"] for row in listed.json()["items"]}
    assert {"bfi2_ru", "hexaco_ru", "pvqrr_ru"} <= instruments
    withdrawn = client.post(f"/api/corpora/{corpus.id}/consents/{consent_id}/withdraw")
    assert withdrawn.status_code == 200
    assert withdrawn.json()["suppressed"] is True
    assert list(session.execute(select(PsychQuestionnaire)).scalars()) == []
    assert list(session.execute(select(TraitResult)).scalars()) == []
    leftover = session.get(PersonConsent, consent_id)
    assert leftover is not None and leftover.withdrawn_at is not None
    empty = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/questionnaires",
        params={"snapshot_id": snapshot_id},
    )
    assert empty.status_code == 200
    assert empty.json()["items"] == []
    foreign = client.post("/api/corpora/missing-corpus/consents/missing/withdraw")
    assert foreign.status_code == 404


def test_frontier_routes(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Фронтир API", language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(
        session, tmp_path, corpus, _frontier_archive(), chat_id="frontier-api"
    )
    run_profile_f1(session, corpus.id, snapshot_id)
    session.commit()
    _complete_reserved(session, snapshot_id)
    session.commit()
    client = _client(session)
    created = client.post(
        f"/api/corpora/{corpus.id}/psych/frontier/runs",
        json={"snapshot_id": snapshot_id, "n_boot": 8, "enforce_floors": False},
    )
    assert created.status_code == 200
    people = list(
        session.execute(
            select(Participant)
            .where(Participant.corpus_id == corpus.id)
            .order_by(Participant.id.asc())
        ).scalars()
    )
    anna = next(row for row in people if row.display_name == "Анна")
    boris = next(row for row in people if row.display_name == "Борис")
    idio = client.get(
        f"/api/corpora/{corpus.id}/participants/{anna.id}/psych/idiographic",
        params={"snapshot_id": snapshot_id},
    )
    assert idio.status_code == 200
    assert "caveat" in idio.json()
    narrative = client.get(
        f"/api/corpora/{corpus.id}/participants/{anna.id}/psych/narrative",
        params={"snapshot_id": snapshot_id},
    )
    assert narrative.status_code == 200
    assert narrative.json()["trait_label"] is None
    coping = client.get(
        f"/api/corpora/{corpus.id}/participants/{anna.id}/psych/coping",
        params={"snapshot_id": snapshot_id},
    )
    assert coping.status_code == 200
    assert coping.json()["competing"] == list(COMPETING_COPE)
    framing = client.get(
        f"/api/corpora/{corpus.id}/participants/{anna.id}/psych/framing",
        params={"snapshot_id": snapshot_id},
    )
    assert framing.status_code == 200
    johari = client.get(
        f"/api/corpora/{corpus.id}/participants/{anna.id}/psych/johari",
        params={"snapshot_id": snapshot_id},
    )
    assert johari.status_code == 200
    caveat = johari.json()["caveat"] or ""
    assert "[HIGG87]" in caveat
    assert "[LUFT55]" in caveat
    turns = client.get(
        f"/api/corpora/{corpus.id}/participants/{anna.id}/psych/ipc-turns",
        params={"snapshot_id": snapshot_id, "partner_id": boris.id},
    )
    assert turns.status_code == 200
    items = turns.json()["items"]
    if items:
        assert items[0]["revision_id"]
        assert items[0]["next_revision_id"]


def test_profile_off_and_reserved_suppression(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id = _ready(session, tmp_path, days=4, complete_reserved=False)
    client = _client(session)
    created = client.post(
        f"/api/corpora/{corpus.id}/psych-runs", json={"snapshot_id": snapshot_id}
    )
    assert created.status_code == 200
    reserved = session.execute(
        select(PortraitTrial).where(
            PortraitTrial.snapshot_id == snapshot_id,
            PortraitTrial.state == "reserved",
        )
    ).scalars().first()
    if reserved is not None:
        hidden = client.get(
            f"/api/corpora/{corpus.id}/participants/{reserved.participant_id}/psych",
            params={"snapshot_id": snapshot_id},
        )
        assert hidden.status_code == 200
        assert hidden.json()["reason"] == "reserved"
        assert hidden.json()["density"] == []
        reserved_tier2 = client.get(
            f"/api/corpora/{corpus.id}/participants/{reserved.participant_id}/psych/tier2",
            params={"snapshot_id": snapshot_id},
        )
        assert reserved_tier2.status_code == 200
        assert reserved_tier2.json()["reason"] == "reserved"
    _complete_reserved(session, snapshot_id)
    session.commit()
    person = _readable(session, corpus.id, snapshot_id)
    update_profile_settings(session, corpus.id, person.id, profile_off=True)
    session.commit()
    off = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/psych",
        params={"snapshot_id": snapshot_id},
    )
    assert off.status_code == 200
    assert off.json()["reason"] == "profile_off"
    assert off.json()["density"] == []
    lore = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/psych/lore",
        params={"snapshot_id": snapshot_id},
    )
    assert lore.status_code == 200
    assert lore.json()["items"] == []
    questions = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/questionnaires",
        params={"snapshot_id": snapshot_id},
    )
    assert questions.status_code == 200
    assert questions.json()["reason"] == "profile_off"


def test_foreign_ids_are_404_and_sort_is_422(tmp_path: Path) -> None:
    session = _session()
    first, snap_a = _ready(session, tmp_path, days=4)
    second = Corpus(name="Другой", language="ru")
    session.add(second)
    session.commit()
    snap_b = _import_json(session, tmp_path, second, _archive(days=4), chat_id="other")
    run_profile_f1(session, second.id, snap_b)
    session.commit()
    _complete_reserved(session, snap_b)
    session.commit()
    client = _client(session)
    assert (
        client.post(
            f"/api/corpora/{first.id}/psych-runs", json={"snapshot_id": snap_a}
        ).status_code
        == 200
    )
    person = _readable(session, first.id, snap_a)
    foreign_person = session.execute(
        select(Participant).where(Participant.corpus_id == second.id)
    ).scalars().first()
    assert foreign_person is not None
    missing_corpus = client.get(
        f"/api/corpora/{first.id}/participants/{person.id}/psych",
        params={"snapshot_id": snap_b},
    )
    assert missing_corpus.status_code == 404
    foreign = client.get(
        f"/api/corpora/{first.id}/participants/{foreign_person.id}/psych",
        params={"snapshot_id": snap_a},
    )
    assert foreign.status_code == 404
    ranked = client.get(
        f"/api/corpora/{first.id}/participants/{person.id}/psych",
        params={"snapshot_id": snap_a, "sort": "density"},
    )
    assert ranked.status_code == 422
    ranked_runs = client.get(
        f"/api/corpora/{first.id}/psych-runs",
        params={"snapshot_id": snap_a, "rank": "1"},
    )
    assert ranked_runs.status_code == 422
    unknown = client.get("/api/corpora/no-such/psych/settings")
    assert unknown.status_code == 404
    assert unknown.status_code != 500


def test_questionnaire_requires_active_consent(tmp_path: Path) -> None:
    session = _session()
    corpus, _snapshot = _ready(session, tmp_path, days=3)
    person = session.execute(
        select(Participant).where(Participant.corpus_id == corpus.id)
    ).scalars().first()
    assert person is not None
    client = _client(session)
    granted = client.post(
        f"/api/corpora/{corpus.id}/participants/{person.id}/consents", json={}
    )
    assert granted.status_code == 200
    consent_id = granted.json()["id"]
    withdrawn = client.post(f"/api/corpora/{corpus.id}/consents/{consent_id}/withdraw")
    assert withdrawn.status_code == 200
    denied = client.post(
        f"/api/corpora/{corpus.id}/participants/{person.id}/questionnaires",
        json={"consent_id": consent_id, "instrument": "ipip50_ru", "answers": [3] * 50},
    )
    assert denied.status_code == 409
    fresh = client.post(
        f"/api/corpora/{corpus.id}/participants/{person.id}/consents", json={}
    )
    unknown = client.post(
        f"/api/corpora/{corpus.id}/participants/{person.id}/questionnaires",
        json={
            "consent_id": fresh.json()["id"],
            "instrument": "bfi2_ru",
            "answers": [9] * 60,
        },
    )
    assert unknown.status_code == 422


def test_missing_psych_run_and_foreign_frontier_are_404(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id = _ready(session, tmp_path, days=3)
    client = _client(session)
    missing_run = client.get(
        f"/api/corpora/{corpus.id}/psych-runs", params={"snapshot_id": snapshot_id}
    )
    assert missing_run.status_code == 404
    person = _readable(session, corpus.id, snapshot_id)
    missing_profile = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/psych",
        params={"snapshot_id": snapshot_id},
    )
    assert missing_profile.status_code == 404
    foreign = client.get(
        f"/api/corpora/{corpus.id}/participants/foreign-person/psych/idiographic",
        params={"snapshot_id": snapshot_id},
    )
    assert foreign.status_code == 404
    no_snapshot = client.get(f"/api/corpora/{corpus.id}/psych-runs")
    assert no_snapshot.status_code == 422


def test_pvq_and_ipip_questionnaires(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id = _ready(session, tmp_path, days=3)
    person = session.execute(
        select(Participant).where(Participant.corpus_id == corpus.id)
    ).scalars().first()
    assert person is not None
    client = _client(session)
    granted = client.post(
        f"/api/corpora/{corpus.id}/participants/{person.id}/consents", json={}
    )
    consent_id = granted.json()["id"]
    pvq = client.post(
        f"/api/corpora/{corpus.id}/participants/{person.id}/questionnaires",
        json={"consent_id": consent_id, "instrument": "pvq_ru", "answers": [3] * 40},
    )
    ipip = client.post(
        f"/api/corpora/{corpus.id}/participants/{person.id}/questionnaires",
        json={"consent_id": consent_id, "instrument": "ipip50_ru", "answers": [4] * 50},
    )
    assert pvq.status_code == 200
    assert ipip.status_code == 200
    listed = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/questionnaires",
        params={"snapshot_id": snapshot_id},
    )
    assert listed.status_code == 200
    instruments = {row["instrument"] for row in listed.json()["items"]}
    assert {"pvq_ru", "ipip50_ru"} <= instruments


FRONTIER_READS = (
    "idiographic",
    "narrative",
    "coping",
    "framing",
    "johari",
    "ipc-turns",
)


def _frontier_get(
    client: TestClient,
    corpus_id: str,
    participant_id: str,
    snapshot_id: str,
    route: str,
    partner_id: str,
):
    params = {"snapshot_id": snapshot_id}
    if route == "ipc-turns":
        params["partner_id"] = partner_id
    return client.get(
        f"/api/corpora/{corpus_id}/participants/{participant_id}/psych/{route}",
        params=params,
    )


def test_frontier_reads_suppress_profile_off_and_reserved(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Фронтир suppress", language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(
        session, tmp_path, corpus, _frontier_archive(), chat_id="frontier-suppress"
    )
    run_profile_f1(session, corpus.id, snapshot_id)
    session.commit()
    _complete_reserved(session, snapshot_id)
    session.commit()
    client = _client(session)
    created = client.post(
        f"/api/corpora/{corpus.id}/psych/frontier/runs",
        json={"snapshot_id": snapshot_id, "n_boot": 8, "enforce_floors": False},
    )
    assert created.status_code == 200
    people = list(
        session.execute(
            select(Participant)
            .where(Participant.corpus_id == corpus.id)
            .order_by(Participant.id.asc())
        ).scalars()
    )
    anna = next(row for row in people if row.display_name == "Анна")
    boris = next(row for row in people if row.display_name == "Борис")
    session.add(
        PortraitTrial(
            id=new_id(),
            corpus_id=corpus.id,
            run_id=created.json()["run_id"],
            snapshot_id=snapshot_id,
            participant_id=anna.id,
            state="reserved",
            with_topics=False,
        )
    )
    session.commit()
    for route in FRONTIER_READS:
        hidden = _frontier_get(client, corpus.id, anna.id, snapshot_id, route, boris.id)
        assert hidden.status_code == 200
        body = hidden.json()
        assert body["reason"] == "reserved"
        assert body["participant_id"] == anna.id
        assert body.get("items") == []
        if route == "ipc-turns":
            assert body["partner_id"] == boris.id
    _complete_reserved(session, snapshot_id)
    session.commit()
    update_profile_settings(session, corpus.id, anna.id, profile_off=True)
    session.commit()
    for route in FRONTIER_READS:
        hidden = _frontier_get(client, corpus.id, anna.id, snapshot_id, route, boris.id)
        assert hidden.status_code == 200
        body = hidden.json()
        assert body["reason"] == "profile_off"
        assert body["participant_id"] == anna.id
        assert body.get("items") == []
        ranked = client.get(
            f"/api/corpora/{corpus.id}/participants/{anna.id}/psych/{route}",
            params={
                "snapshot_id": snapshot_id,
                "sort": "1",
                **({"partner_id": boris.id} if route == "ipc-turns" else {}),
            },
        )
        assert ranked.status_code == 422


def test_foreign_consent_snapshot_and_frontier_prerequisite(tmp_path: Path) -> None:
    session = _session()
    first, snap_a = _ready(session, tmp_path, days=3)
    second = Corpus(name="Чужой", language="ru")
    session.add(second)
    session.commit()
    snap_b = _import_json(session, tmp_path, second, _archive(days=3), chat_id="foreign-q")
    run_profile_f1(session, second.id, snap_b)
    session.commit()
    person = session.execute(
        select(Participant).where(Participant.corpus_id == first.id)
    ).scalars().first()
    other = session.execute(
        select(Participant).where(Participant.corpus_id == second.id)
    ).scalars().first()
    assert person is not None and other is not None
    client = _client(session)
    granted = client.post(
        f"/api/corpora/{first.id}/participants/{person.id}/consents", json={}
    )
    consent_id = granted.json()["id"]
    foreign_consent = client.post(
        f"/api/corpora/{second.id}/participants/{other.id}/questionnaires",
        json={"consent_id": consent_id, "instrument": "ipip50_ru", "answers": [3] * 50},
    )
    assert foreign_consent.status_code == 404
    missing_consent = client.post(
        f"/api/corpora/{first.id}/participants/{person.id}/questionnaires",
        json={"consent_id": "missing-consent", "instrument": "ipip50_ru", "answers": [3] * 50},
    )
    assert missing_consent.status_code == 404
    withdrawn = client.post(f"/api/corpora/{first.id}/consents/{consent_id}/withdraw")
    assert withdrawn.status_code == 200
    denied = client.post(
        f"/api/corpora/{first.id}/participants/{person.id}/questionnaires",
        json={"consent_id": consent_id, "instrument": "ipip50_ru", "answers": [3] * 50},
    )
    assert denied.status_code == 409
    foreign_snapshot = client.get(
        f"/api/corpora/{first.id}/participants/{person.id}/questionnaires",
        params={"snapshot_id": snap_b},
    )
    assert foreign_snapshot.status_code == 404
    missing_snapshot = client.get(
        f"/api/corpora/{first.id}/participants/{person.id}/questionnaires"
    )
    assert missing_snapshot.status_code == 422
    bare = Corpus(name="Без профиля", language="ru")
    session.add(bare)
    session.commit()
    bare_snap = _import_json(session, tmp_path, bare, _archive(days=3), chat_id="no-profile")
    blocked = client.post(
        f"/api/corpora/{bare.id}/psych/frontier/runs",
        json={"snapshot_id": bare_snap, "n_boot": 8, "enforce_floors": False},
    )
    assert blocked.status_code == 409
    assert blocked.json()["detail"] == "profile_run_required"


def test_excluded_psych_suppression_and_consent_list(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id = _ready(session, tmp_path, days=3)
    person = _readable(session, corpus.id, snapshot_id)
    client = _client(session)
    granted = client.post(
        f"/api/corpora/{corpus.id}/participants/{person.id}/consents", json={}
    )
    assert granted.status_code == 200
    listed = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/psych/consents"
    )
    assert listed.status_code == 200
    body = listed.json()
    assert body["active_consent_id"] == granted.json()["id"]
    assert body["items"][0]["active"] is True
    assert body["items"][0]["instrument"]
    identity = session.scalar(
        select(ParticipantIdentity).where(ParticipantIdentity.participant_id == person.id)
    )
    assert identity is not None
    session.add(
        ExcludedPerson(id=new_id(), external_id=identity.external_id, checked_corpus_ids=[])
    )
    session.commit()
    hidden = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/psych",
        params={"snapshot_id": snapshot_id},
    )
    assert hidden.status_code == 200
    assert hidden.json()["reason"] == "excluded"
    consents = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/psych/consents"
    )
    assert consents.json()["items"] == []
    assert consents.json()["active_consent_id"] is None
    refused = client.post(
        f"/api/corpora/{corpus.id}/participants/{person.id}/consents", json={}
    )
    assert refused.status_code == 409
    questions = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/questionnaires",
        params={"snapshot_id": snapshot_id},
    )
    assert questions.json()["reason"] == "excluded"
    tier2 = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/psych/tier2",
        params={"snapshot_id": snapshot_id},
    )
    assert tier2.status_code == 200
    assert tier2.json()["reason"] == "excluded"
    assert tier2.json()["lenses"] == []
    lore = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/psych/lore",
        params={"snapshot_id": snapshot_id},
    )
    assert lore.status_code == 200
    assert lore.json()["reason"] == "excluded"
    assert lore.json()["items"] == []
    coerced = client.put(
        f"/api/corpora/{corpus.id}/psych/settings",
        json={"tier2_on": 1},
    )
    assert coerced.status_code == 422
    bool_answers = client.post(
        f"/api/corpora/{corpus.id}/participants/{person.id}/questionnaires",
        json={
            "consent_id": granted.json()["id"],
            "instrument": "bfi2_ru",
            "answers": [True] * 60,
        },
    )
    assert bool_answers.status_code == 422


def test_reserved_without_snapshot_blocks_consents_and_questionnaires(
    tmp_path: Path,
) -> None:
    session = _session()
    corpus, snapshot_id = _ready(session, tmp_path, days=3, complete_reserved=False)
    reserved = session.execute(
        select(PortraitTrial).where(
            PortraitTrial.snapshot_id == snapshot_id,
            PortraitTrial.state == "reserved",
        )
    ).scalars().first()
    if reserved is None:
        person = _readable(session, corpus.id, snapshot_id)
        reserved = PortraitTrial(
            id=new_id(),
            corpus_id=corpus.id,
            run_id=new_id(),
            snapshot_id=snapshot_id,
            participant_id=person.id,
            state="reserved",
            with_topics=False,
        )
        session.add(reserved)
        session.commit()
    client = _client(session)
    listed = client.get(
        f"/api/corpora/{corpus.id}/participants/{reserved.participant_id}/psych/consents"
    )
    assert listed.status_code == 200
    assert listed.json()["items"] == []
    assert listed.json()["active_consent_id"] is None
    assert listed.json()["reason"] == "reserved"
    refused = client.post(
        f"/api/corpora/{corpus.id}/participants/{reserved.participant_id}/consents",
        json={},
    )
    assert refused.status_code == 409
    assert refused.json()["detail"] == "reserved"
    blocked = client.post(
        f"/api/corpora/{corpus.id}/participants/{reserved.participant_id}/questionnaires",
        json={
            "consent_id": "missing-consent",
            "instrument": "bfi2_ru",
            "answers": [3] * 60,
        },
    )
    assert blocked.status_code == 409
    assert blocked.json()["detail"] == "reserved"
