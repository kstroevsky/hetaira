from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.models import (
    Base,
    Corpus,
    Message,
    Participant,
    PersonProfileSettings,
    PortraitTrial,
    ProfilePeerFactClaim,
    ProfileSelfFactClaim,
    SnapshotMessageRevision,
    new_id,
    now_utc,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.person_profiles.message_facts import replace_message_facts
from prometheus_observatory.person_profiles.portrait_templates_ru import (
    TEMPLATES,
    citation_valid,
    collect_findings,
    loopback_adapter_allowed,
    render_template,
    synthesize_narrative_portrait,
    verify_llm_sentences,
)
from prometheus_observatory.person_profiles.scan import scan_snapshot
from prometheus_observatory.person_profiles.service import run_profile_f1, update_profile_settings
from prometheus_observatory.person_profiles.stories import (
    StoriesScopeError,
    compute_f5_profile,
    load_f5_scan,
)

STORY_TEXT = (
    "Я вчера ходил в мастерскую и долго смотрел на старые чертежи. "
    "Потом я нашёл нужную деталь и принёс её домой вечером. "
    "Мы вместе собрали корпус и проверили крепления ещё раз. "
    "Я записал дату 12.03.2024 и ссылку https://example.test/story для архива. "
    "После этого я ещё раз перечитал записи и закрыл ящик."
)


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
    chat_id: str = "narrative-chat",
) -> str:
    store = ContentAddressedStore(tmp_path / f"store_{corpus.id}")
    payload = {"id": chat_id, "name": "Клуб рассказов", "messages": messages}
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
        messages.append(
            _msg(
                msg_id,
                when + timedelta(minutes=4),
                "Вера",
                "u3",
                f"Вера добавляет короткое наблюдение {day}.",
            )
        )
        msg_id += 1
        if day % 2 == 0:
            messages.append(
                _msg(
                    msg_id,
                    when + timedelta(minutes=6),
                    "Анна",
                    "u1",
                    "Я уточняю исходный фрагмент и отвечаю по шагу.",
                    reply_to_message_id=msg_id - 2,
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
    story_when = base + timedelta(days=days, hours=1)
    messages.append(_msg(msg_id, story_when, "Анна", "u1", STORY_TEXT))
    msg_id += 1
    messages.append(
        _msg(
            msg_id,
            story_when + timedelta(minutes=2),
            "Анна",
            "u1",
            "Я ещё раз сверил список и закрыл коробку после проверки.",
        )
    )
    return messages


def _prepare(session: Session, tmp_path: Path) -> tuple[Corpus, str, dict[str, str]]:
    corpus = Corpus(name="Клуб рассказов", language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(session, tmp_path, corpus, _archive())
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
    message = session.execute(
        select(Message).where(Message.sender_id == people["Анна"]).limit(1)
    ).scalar_one()
    revision_id = session.execute(
        select(SnapshotMessageRevision.revision_id).where(
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            SnapshotMessageRevision.message_id == message.id,
        )
    ).scalar_one()
    session.add(
        ProfileSelfFactClaim(
            id=new_id(),
            corpus_id=corpus.id,
            run_id="facts",
            snapshot_id=snapshot_id,
            speaker_id=people["Анна"],
            target_id=people["Анна"],
            message_id=message.id,
            revision_id=revision_id,
            span_start=0,
            span_end=4,
            domain="work",
            slot="job",
            thing_norm="мастерская",
            modality="literal_assertion",
            polarity="positive",
            observed_at=now_utc(),
            state="shown",
            rule="test",
            rules_version="test",
        )
    )
    session.add(
        ProfilePeerFactClaim(
            id=new_id(),
            corpus_id=corpus.id,
            run_id="facts",
            snapshot_id=snapshot_id,
            speaker_id=people["Борис"],
            target_id=people["Анна"],
            message_id=message.id,
            revision_id=revision_id,
            span_start=0,
            span_end=4,
            domain="work",
            slot="job",
            thing_norm="мастерская",
            modality="literal_assertion",
            polarity="positive",
            observed_at=now_utc(),
            state="shown",
            rule="test",
            rules_version="test",
            resolution_confidence=0.9,
            resolution_method="reply",
        )
    )
    session.commit()
    return corpus, snapshot_id, people


def test_forty_russian_templates_and_dual_provenance_wording() -> None:
    assert len(TEMPLATES) >= 40
    blob = " ".join(TEMPLATES.values())
    assert TEMPLATES["T-18"] == "Сказано о себе: {claim}."
    assert TEMPLATES["T-19"] == "Сказано другими: {speaker_claim}."
    assert "Сказано о себе" in blob
    assert "Сказано другими" in blob
    assert "брокер" not in blob.casefold()
    assert "экстраверт" not in blob.casefold()
    for text in TEMPLATES.values():
        assert any("а" <= char.casefold() <= "я" or char in "ёЁ" for char in text)


def test_f5_stories_path_contributions_and_unresolved_exclusion(
    tmp_path: Path,
) -> None:
    session = _session()
    corpus, snapshot_id, people = _prepare(session, tmp_path)
    payload = compute_f5_profile(session, corpus.id, snapshot_id, people["Анна"])
    assert payload["reason"] is None
    assert payload["unresolved_excluded"] is True
    assert payload["path"] is not None
    assert payload["path"]["leaving_forecast"] is None
    assert "trajectory" in payload["path"]
    assert payload["path"]["kitagawa"] is not None
    strata = (payload["path"]["kitagawa"].get("kitagawa_decomposition") or {}).get(
        "common_strata"
    ) or []
    assert payload["path"]["manski"]["lower"] is not None
    assert payload["path"]["manski"]["upper"] is not None
    assert isinstance(payload["path"]["manski"]["lower"], float)
    assert isinstance(payload["path"]["manski"]["upper"], float)
    assert strata
    assert all(item.get("stratum_key") != "activity" for item in strata)
    assert all(
        "|reply" not in str(item.get("stratum_key"))
        and "|open" not in str(item.get("stratum_key"))
        for item in strata
    )
    rates = []
    for item in strata:
        for key in ("rate_before", "rate_after"):
            raw = item.get(key)
            if raw is None:
                continue
            rates.append(float(Fraction(str(raw))))
    assert rates
    assert any(0.0 < rate < 1.0 for rate in rates)
    assert payload["stories"]
    story = payload["stories"][0]
    assert story["dates"]
    assert "example.test" in story["links"]
    assert story["evidence"]
    for ref in story["evidence"]:
        assert set(ref) >= {"message_id", "revision_id", "span_start", "span_end"}
        assert citation_valid(session, corpus.id, snapshot_id, ref)
    unresolved = session.execute(
        select(Message).where(Message.sender_id.is_(None))
    ).scalars().all()
    assert unresolved
    session.close()


def test_profile_off_and_reserved_suppress_f5_and_portrait(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id, people = _prepare(session, tmp_path)
    update_profile_settings(session, corpus.id, people["Анна"], profile_off=True)
    session.commit()
    hidden = compute_f5_profile(session, corpus.id, snapshot_id, people["Анна"])
    assert hidden["reason"] == "profile_off"
    assert hidden["stories"] == []
    portrait = synthesize_narrative_portrait(
        session, corpus.id, snapshot_id, people["Анна"]
    )
    assert portrait["reason"] == "profile_off"
    assert portrait["sentences"] == []

    update_profile_settings(session, corpus.id, people["Анна"], profile_off=False)
    session.add(
        PortraitTrial(
            id=new_id(),
            corpus_id=corpus.id,
            run_id="run-reserved",
            snapshot_id=snapshot_id,
            participant_id=people["Борис"],
            state="reserved",
            with_topics=False,
        )
    )
    session.commit()
    reserved = compute_f5_profile(session, corpus.id, snapshot_id, people["Борис"])
    assert reserved["reason"] == "reserved"
    reserved_portrait = synthesize_narrative_portrait(
        session, corpus.id, snapshot_id, people["Борис"]
    )
    assert reserved_portrait["reason"] == "reserved"
    session.close()


def test_cross_corpus_isolation(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id, people = _prepare(session, tmp_path)
    other = Corpus(name="Другой клуб", language="ru")
    session.add(other)
    session.commit()
    with pytest.raises(StoriesScopeError):
        compute_f5_profile(session, other.id, snapshot_id, people["Анна"])
    session.close()


def test_default_portrait_is_template_grounded_without_lab_or_prof05(
    tmp_path: Path,
) -> None:
    session = _session()
    corpus, snapshot_id, people = _prepare(session, tmp_path)
    settings = session.execute(
        select(PersonProfileSettings).where(
            PersonProfileSettings.participant_id == people["Анна"]
        )
    ).scalar_one_or_none()
    assert settings is None or settings.local_portrait_llm is False
    portrait = synthesize_narrative_portrait(
        session, corpus.id, snapshot_id, people["Анна"]
    )
    assert portrait["mode"] == "templates"
    assert portrait["state"] == "shown"
    assert portrait["local_portrait_llm"] is False
    assert portrait["lab_in_narrative_portraits"] is False
    assert 3 <= len(portrait["sentences"]) <= 12
    blob = " ".join(item["text"] for item in portrait["sentences"]).casefold()
    assert "брокер" not in blob
    assert "экстраверт" not in blob
    assert "experimental_lab" not in blob
    assert "доля тона" not in blob
    for sentence in portrait["sentences"]:
        assert sentence["evidence"]
        for citation in sentence["evidence"]:
            assert citation_valid(session, corpus.id, snapshot_id, citation)
    session.close()


def test_dual_provenance_sentences_stay_unfused(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id, people = _prepare(session, tmp_path)
    portrait = synthesize_narrative_portrait(
        session, corpus.id, snapshot_id, people["Анна"]
    )
    texts = [item["text"] for item in portrait["sentences"]]
    assert any(text.startswith("Сказано о себе:") for text in texts)
    assert any(text.startswith("Сказано другими:") for text in texts)
    assert not any(
        "Сказано о себе" in text and "Сказано другими" in text for text in texts
    )
    session.close()


class _LoopbackAdapter:
    is_loopback = True
    base_url = "http://127.0.0.1:9"

    def __init__(self, sentences: list[dict]) -> None:
        self._sentences = sentences

    def generate_portrait(self, _payload: dict) -> dict:
        return {"sentences": self._sentences}


class _RemoteAdapter:
    base_url = "http://example.test:9"

    def generate_portrait(self, _payload: dict) -> dict:
        raise AssertionError("remote adapter must not run")


def test_llm_mode_requires_flag_loopback_and_citations(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id, people = _prepare(session, tmp_path)
    portrait = synthesize_narrative_portrait(
        session, corpus.id, snapshot_id, people["Анна"]
    )
    citation = portrait["sentences"][0]["evidence"][0]
    finding_id = portrait["sentences"][0]["finding_id"]
    grounded = portrait["sentences"][0]["text"]
    update_profile_settings(
        session, corpus.id, people["Анна"], local_portrait_llm=True
    )
    session.commit()

    uncited = synthesize_narrative_portrait(
        session,
        corpus.id,
        snapshot_id,
        people["Анна"],
        llm_adapter=_LoopbackAdapter(
            [
                {"finding_id": finding_id, "text": "Выдуманное предложение без ссылки."},
                {"finding_id": finding_id, "text": "Ещё одно без цитаты."},
                {"finding_id": finding_id, "text": "И третье без цитаты."},
            ]
        ),
    )
    assert uncited["mode"] == "templates"

    cited = synthesize_narrative_portrait(
        session,
        corpus.id,
        snapshot_id,
        people["Анна"],
        llm_adapter=_LoopbackAdapter(
            [
                {
                    "finding_id": finding_id,
                    "text": grounded,
                    **citation,
                },
                {
                    "finding_id": finding_id,
                    "text": grounded,
                    **citation,
                },
                {
                    "finding_id": finding_id,
                    "text": grounded,
                    **citation,
                },
            ]
        ),
    )
    assert cited["mode"] == "local_llm"
    assert all(item["evidence"] for item in cited["sentences"])

    remote = synthesize_narrative_portrait(
        session,
        corpus.id,
        snapshot_id,
        people["Анна"],
        llm_adapter=_RemoteAdapter(),
    )
    assert remote["mode"] == "templates"
    assert loopback_adapter_allowed(_RemoteAdapter()) is False
    flagged = type("FlagOnly", (), {"is_loopback": True})()
    assert loopback_adapter_allowed(flagged) is False
    kept = verify_llm_sentences(
        session,
        corpus.id,
        snapshot_id,
        [{"id": finding_id, "kind": "story", "state": "shown"}],
        [{"finding_id": finding_id, "text": "без цитаты"}],
    )
    assert kept == []
    story_finding = next(
        item
        for item in portrait["sentences"]
        if item["template_id"] == "T-17"
    )
    negated = verify_llm_sentences(
        session,
        corpus.id,
        snapshot_id,
        [
            {
                "id": story_finding["finding_id"],
                "kind": "story",
                "state": "shown",
                "evidence": story_finding["evidence"],
            }
        ],
        [
            {
                "finding_id": story_finding["finding_id"],
                "text": "В архиве не есть собственные рассказы с датами и ссылками.",
                **story_finding["evidence"][0],
            }
        ],
    )
    assert negated == []
    session.close()


def test_render_template_rebuilds_frozen_sentence() -> None:
    text = render_template("T-01", {"days": 8})
    assert text == "В этом чате человек бывает активен примерно 8 дней в месяц."
    assert render_template("T-40") == TEMPLATES["T-40"]


def test_pairs_and_path_are_present_for_active_person(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id, people = _prepare(session, tmp_path)
    payload = compute_f5_profile(session, corpus.id, snapshot_id, people["Борис"])
    assert payload["reason"] is None
    assert isinstance(payload["pairs"], list)
    assert payload["path"]["cohort"]
    assert payload["path"]["leaving_forecast"] is None
    session.close()


def test_portrait_limit_sentence_is_always_present(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id, people = _prepare(session, tmp_path)
    portrait = synthesize_narrative_portrait(
        session, corpus.id, snapshot_id, people["Анна"]
    )
    assert portrait["sentences"]
    assert any(item["template_id"] == "T-40" for item in portrait["sentences"])
    limit = next(item for item in portrait["sentences"] if item["template_id"] == "T-40")
    owner = next(
        item for item in portrait["sentences"] if item["finding_id"] == limit["finding_id"]
        and item["template_id"] != "T-40"
    )
    assert limit["evidence"] == owner["evidence"]
    session.close()


def test_short_portrait_returns_little_data(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id, people = _prepare(session, tmp_path)
    portrait = synthesize_narrative_portrait(
        session, corpus.id, snapshot_id, people["Вера"]
    )
    assert portrait["state"] == "little_data"
    assert portrait["reason"] == "little_data"
    assert len(portrait["sentences"]) < 3
    session.close()


def test_llm_flag_off_ignores_adapter(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id, people = _prepare(session, tmp_path)
    portrait = synthesize_narrative_portrait(
        session,
        corpus.id,
        snapshot_id,
        people["Анна"],
        llm_adapter=_LoopbackAdapter(
            [{"finding_id": "x", "text": "не должно появиться"}]
        ),
    )
    assert portrait["mode"] == "templates"
    assert portrait["local_portrait_llm"] is False
    session.close()


def test_f5_shared_scan_and_precomputed_portrait_reuse(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id, people = _prepare(session, tmp_path)
    scan = load_f5_scan(session, corpus.id, snapshot_id)
    anna = compute_f5_profile(session, corpus.id, snapshot_id, people["Анна"], scan=scan)
    boris = compute_f5_profile(session, corpus.id, snapshot_id, people["Борис"], scan=scan)
    anna_fresh = compute_f5_profile(session, corpus.id, snapshot_id, people["Анна"])
    assert anna["reason"] is None
    assert boris["reason"] is None
    assert anna["stories"] == anna_fresh["stories"]
    assert anna["path"]["cohort"] == anna_fresh["path"]["cohort"]
    portrait = synthesize_narrative_portrait(
        session, corpus.id, snapshot_id, people["Анна"], f5=anna, scan=scan
    )
    findings = collect_findings(
        session, corpus.id, snapshot_id, people["Анна"], f5=anna, scan=scan
    )
    assert findings
    assert portrait["participant_id"] == people["Анна"]
    assert anna["corpus_id"] == corpus.id
    assert anna["snapshot_id"] == snapshot_id
    session.close()


def test_precomputed_f5_scope_mismatch_is_rejected(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id, people = _prepare(session, tmp_path)
    anna = compute_f5_profile(session, corpus.id, snapshot_id, people["Анна"])
    other = Corpus(name="Другой клуб портрета", language="ru")
    session.add(other)
    session.commit()
    with pytest.raises(ValueError, match="f5_scope_mismatch"):
        synthesize_narrative_portrait(
            session, other.id, snapshot_id, people["Анна"], f5=anna
        )
    with pytest.raises(ValueError, match="f5_scope_mismatch"):
        synthesize_narrative_portrait(
            session, corpus.id, snapshot_id, people["Борис"], f5=anna
        )
    update_profile_settings(session, corpus.id, people["Анна"], profile_off=True)
    session.commit()
    suppressed = compute_f5_profile(session, corpus.id, snapshot_id, people["Анна"])
    assert suppressed["reason"] == "profile_off"
    assert suppressed["corpus_id"] == corpus.id
    assert suppressed["snapshot_id"] == snapshot_id
    assert suppressed["participant_id"] == people["Анна"]
    session.close()
