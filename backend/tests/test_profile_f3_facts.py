from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified
from sqlalchemy.pool import StaticPool

from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.models import (
    Base,
    Conversation,
    Corpus,
    ImportRun,
    Message,
    MessageRevision,
    Participant,
    PersonProfileSettings,
    PortraitTrial,
    ProfileCommunityAttribute,
    ProfileFactReconciliationLink,
    ProfilePeerFactClaim,
    ProfileSelfFactClaim,
    SnapshotToneFact,
    new_id,
    now_utc,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.person_profiles.alias_resolver import (
    build_alias_bindings,
    lookup_surface,
    resolve_track_b_target,
)
from prometheus_observatory.person_profiles.community_attrs import (
    FORBIDDEN_ROLE_WORDS,
    MEASURE_BURT,
    MEASURE_CORE,
    MEASURE_TIE,
    compute_community_attributes,
)
from prometheus_observatory.person_profiles.fact_extract import (
    DOMAINS,
    extract_track_a,
    run_fact_extraction,
)
from prometheus_observatory.person_profiles.fact_reconcile import (
    latest_reviews,
    reconcile_run,
    record_fact_review,
)
from prometheus_observatory.person_profiles.hypocoristics_ru import (
    AMBIGUOUS_FORMS,
    assert_table_invariants,
    candidates_for_form,
    canonical_for_unique_form,
    inflect_cases,
    is_ambiguous_form,
    licensed_surfaces,
    lookup_key,
    nfc,
)
from prometheus_observatory.person_profiles.scan import ScanScopeError, scan_snapshot
from prometheus_observatory.person_profiles.visibility import (
    filter_claims_for_read,
    get_visibility_policy,
    update_visibility_policy,
)
from prometheus_observatory.tone.cues import CUE_BITS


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
    chat_id: str = "f3-chat",
    filename: str = "export.json",
) -> str:
    store = ContentAddressedStore(tmp_path / f"store_{corpus.id}_{filename}")
    payload = {"id": chat_id, "name": "Клуб фактов", "messages": messages}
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


def _people(session: Session, corpus_id: str) -> dict[str, Participant]:
    rows = session.scalars(select(Participant).where(Participant.corpus_id == corpus_id)).all()
    return {row.display_name: row for row in rows}


def _revision_text(session: Session, message_id: str) -> str:
    revision = session.execute(
        select(MessageRevision)
        .where(MessageRevision.message_id == message_id)
        .order_by(MessageRevision.revision_number.desc())
    ).scalar_one()
    return revision.text


def test_hypocoristics_table_and_ambiguous_forms() -> None:
    assert_table_invariants()
    assert nfc("Лёша") != nfc("Леша")
    assert lookup_key("Лёша") != lookup_key("Леша")
    assert nfc("Алёна") != nfc("Алена")
    assert canonical_for_unique_form("Лёша") == "Алексей"
    assert canonical_for_unique_form("Леша") is None
    assert canonical_for_unique_form("Алёша") == "Алексей"
    assert is_ambiguous_form("Саша")
    assert is_ambiguous_form("Женя")
    assert is_ambiguous_form("Валя")
    assert is_ambiguous_form("Слава")
    assert is_ambiguous_form("Шура")
    assert canonical_for_unique_form("Саша") is None
    assert set(candidates_for_form("Саша")) == {"Александр", "Александра"}
    assert set(candidates_for_form("Женя")) == {"Евгений", "Евгения"}
    for form in AMBIGUOUS_FORMS:
        assert is_ambiguous_form(form)
    cases = inflect_cases("Лёша")
    assert "Лёша" in cases
    assert any(item.casefold().startswith("лёш") for item in cases)
    assert all(item.casefold() != "леша" or "ё" in item.casefold() for item in cases)


def test_alias_resolver_abstains_on_ambiguous_and_resolves_unique(
    tmp_path: Path,
) -> None:
    session = _session()
    corpus = Corpus(name="Псевдонимы", language="ru")
    session.add(corpus)
    session.commit()
    base = datetime(2025, 4, 1, 12, 0, tzinfo=UTC)
    snapshot_id = _import_json(
        session,
        tmp_path,
        corpus,
        [
            _msg(1, base, "Алексей", "u-alex", "Привет"),
            _msg(2, base + timedelta(minutes=1), "Мария", "u-maria", "Привет"),
            _msg(3, base + timedelta(minutes=2), "Александр", "u-aleks", "Привет"),
            _msg(4, base + timedelta(minutes=3), "Александра", "u-sandra", "Привет"),
        ],
    )
    build_alias_bindings(session, corpus.id, snapshot_id)
    people = _people(session, corpus.id)
    hit = lookup_surface(session, corpus.id, snapshot_id, "Лёша")
    assert hit is not None
    assert hit.participant_id == people["Алексей"].id
    assert lookup_surface(session, corpus.id, snapshot_id, "Леша") is None
    assert lookup_surface(session, corpus.id, snapshot_id, "Саша") is None
    maria = people["Мария"]
    resolution = resolve_track_b_target(
        session,
        corpus.id,
        snapshot_id,
        speaker_id=maria.id,
        conversation_id=session.execute(
            select(Conversation.id).where(Conversation.corpus_id == corpus.id)
        ).scalar_one(),
        reply_to_external_id=None,
        text="Саша работает программистом",
    )
    assert resolution.target_id is None
    unique = resolve_track_b_target(
        session,
        corpus.id,
        snapshot_id,
        speaker_id=maria.id,
        conversation_id=session.execute(
            select(Conversation.id).where(Conversation.corpus_id == corpus.id)
        ).scalar_one(),
        reply_to_external_id=None,
        text="Лёша работает программистом",
    )
    assert unique.target_id == people["Алексей"].id


def test_track_a_and_track_b_ledgers_and_check_constraints(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Дорожки", language="ru")
    session.add(corpus)
    session.commit()
    base = datetime(2025, 4, 2, 9, 0, tzinfo=UTC)
    snapshot_id = _import_json(
        session,
        tmp_path,
        corpus,
        [
            _msg(1, base, "Алексей", "u-alex", "Я живу в Казани и я работаю программистом"),
            _msg(2, base + timedelta(minutes=1), "Мария", "u-maria", "Я играю на гитаре"),
            _msg(
                3,
                base + timedelta(minutes=2),
                "Мария",
                "u-maria",
                "Лёша работает программистом",
            ),
        ],
    )
    result = run_fact_extraction(session, corpus.id, snapshot_id)
    session.commit()
    people = _people(session, corpus.id)
    self_rows = session.scalars(
        select(ProfileSelfFactClaim).where(
            ProfileSelfFactClaim.corpus_id == corpus.id,
            ProfileSelfFactClaim.run_id == result["run_id"],
        )
    ).all()
    peer_rows = session.scalars(
        select(ProfilePeerFactClaim).where(
            ProfilePeerFactClaim.corpus_id == corpus.id,
            ProfilePeerFactClaim.run_id == result["run_id"],
        )
    ).all()
    assert self_rows
    assert all(row.speaker_id == row.target_id for row in self_rows)
    assert any(row.domain == "identity" and row.slot == "city" for row in self_rows)
    assert any(row.domain == "work" for row in self_rows)
    assert any(row.domain == "interest" for row in self_rows)
    assert peer_rows
    assert all(row.speaker_id != row.target_id for row in peer_rows)
    assert all(row.target_id == people["Алексей"].id for row in peer_rows)
    assert all(row.resolution_method for row in peer_rows)

    bad_self = ProfileSelfFactClaim(
        id=new_id(),
        corpus_id=corpus.id,
        run_id=result["run_id"],
        snapshot_id=snapshot_id,
        speaker_id=people["Алексей"].id,
        target_id=people["Мария"].id,
        message_id=self_rows[0].message_id,
        revision_id=self_rows[0].revision_id,
        span_start=0,
        span_end=1,
        domain="lore",
        slot="nickname",
        thing_norm="x",
        modality="literal_assertion",
        polarity="asserted",
        observed_at=base,
        state="queued",
        rule="bad",
        rules_version="test",
    )
    session.add(bad_self)
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()

    bad_peer = ProfilePeerFactClaim(
        id=new_id(),
        corpus_id=corpus.id,
        run_id=result["run_id"],
        snapshot_id=snapshot_id,
        speaker_id=people["Мария"].id,
        target_id=people["Мария"].id,
        message_id=peer_rows[0].message_id,
        revision_id=peer_rows[0].revision_id,
        span_start=0,
        span_end=1,
        resolution_method="direct_reply",
        resolution_confidence=1.0,
        domain="work",
        slot="profession",
        thing_norm="x",
        modality="literal_assertion",
        polarity="asserted",
        observed_at=base,
        state="queued",
        rule="bad",
        rules_version="test",
    )
    session.add(bad_peer)
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_codepoint_spans_keep_yo_and_emoji(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Юникод", language="ru")
    session.add(corpus)
    session.commit()
    base = datetime(2025, 4, 3, 10, 0, tzinfo=UTC)
    text = "🏠 Я живу в Казани и Лёша рядом"
    snapshot_id = _import_json(
        session,
        tmp_path,
        corpus,
        [_msg(1, base, "Анна", "u-anna", text)],
    )
    scan = scan_snapshot(session, corpus.id, snapshot_id)
    row = scan.rows[0]
    claims = extract_track_a(row)
    assert claims
    city = next(item for item in claims if item.slot == "city")
    stored = nfc(_revision_text(session, row.message_id))
    sliced = stored[city.span_start : city.span_end]
    assert "Казани" in sliced
    assert stored[city.span_start : city.span_end] == sliced
    assert "🏠" in stored
    assert city.span_start == stored.index("Я живу")
    assert "ё" in stored
    assert "Лёша" in stored
    assert stored.index("Лёша") != stored.index("Леша") if "Леша" in stored else True


def test_nine_domains_extract_when_stated(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Онтология", language="ru")
    session.add(corpus)
    session.commit()
    base = datetime(2025, 4, 4, 11, 0, tzinfo=UTC)
    snapshot_id = _import_json(
        session,
        tmp_path,
        corpus,
        [
            _msg(1, base, "Анна", "u-anna", "Я живу в Казани"),
            _msg(2, base + timedelta(minutes=1), "Анна", "u-anna", "Я работаю программистом"),
            _msg(3, base + timedelta(minutes=2), "Анна", "u-anna", "Я играю на гитаре"),
            _msg(4, base + timedelta(minutes=3), "Анна", "u-anna", "Я болею гриппом"),
            _msg(5, base + timedelta(minutes=4), "Анна", "u-anna", "Я курю редко"),
            _msg(6, base + timedelta(minutes=5), "Анна", "u-anna", "Моя жена дома"),
            _msg(7, base + timedelta(minutes=6), "Анна", "u-anna", "Я атеист"),
            _msg(8, base + timedelta(minutes=7), "Анна", "u-anna", "Я голосую за тишину"),
            _msg(9, base + timedelta(minutes=8), "Анна", "u-anna", "Моя зарплата скромная"),
        ],
    )
    result = run_fact_extraction(session, corpus.id, snapshot_id)
    session.commit()
    domains = {
        row.domain
        for row in session.scalars(
            select(ProfileSelfFactClaim).where(ProfileSelfFactClaim.run_id == result["run_id"])
        )
    }
    assert set(DOMAINS) <= domains


def _insert_tone_fact(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    message: Message,
    revision_id: str,
    cues: int,
) -> None:
    session.add(
        SnapshotToneFact(
            snapshot_id=snapshot_id,
            message_id=message.id,
            revision_id=revision_id,
            corpus_id=corpus_id,
            cue_version="tone-cues-ru@0.2.0",
            codebook_version="0.2.0",
            cues=cues,
            cue_class="play",
            talk_id=message.id,
            activity_day=1,
            next_turn_missing=True,
            before_class="обычное",
            after_class="никто не ответил",
            ellipsis=False,
            elong=False,
            dimin=False,
            codeswitch=False,
            deadpan_candidate=False,
            target_present=False,
        )
    )


def test_play_cue_veto_bits_and_smile_does_not_veto(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Игра", language="ru")
    session.add(corpus)
    session.commit()
    base = datetime(2025, 4, 5, 12, 0, tzinfo=UTC)
    snapshot_id = _import_json(
        session,
        tmp_path,
        corpus,
        [
            _msg(1, base, "Анна", "u-anna", "Я играю на гитаре ахах"),
            _msg(2, base + timedelta(minutes=1), "Анна", "u-anna", "Я живу в Казани 🙂"),
            _msg(3, base + timedelta(minutes=2), "Анна", "u-anna", "Я работаю программистом"),
        ],
    )
    messages = list(
        session.scalars(
            select(Message)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(Conversation.corpus_id == corpus.id)
            .order_by(Message.sent_at, Message.id)
        )
    )
    revisions = {
        row.message_id: row.revision_id
        for row in scan_snapshot(session, corpus.id, snapshot_id).rows
    }
    laugh_mask = 1 << CUE_BITS["laugh"]
    smile_mask = 1 << CUE_BITS["smile"]
    echo_mask = 1 << CUE_BITS["echo"]
    _insert_tone_fact(
        session, corpus.id, snapshot_id, messages[0], revisions[messages[0].id], laugh_mask
    )
    _insert_tone_fact(
        session, corpus.id, snapshot_id, messages[1], revisions[messages[1].id], smile_mask
    )
    _insert_tone_fact(
        session, corpus.id, snapshot_id, messages[2], revisions[messages[2].id], echo_mask
    )
    session.commit()
    result = run_fact_extraction(session, corpus.id, snapshot_id)
    session.commit()
    claims = list(
        session.scalars(
            select(ProfileSelfFactClaim).where(ProfileSelfFactClaim.run_id == result["run_id"])
        )
    )
    by_message = {row.message_id: row for row in claims}
    assert by_message[messages[0].id].state == "vetoed_play"
    assert by_message[messages[1].id].state != "vetoed_play"
    assert by_message[messages[2].id].state == "vetoed_play"


def test_play_veto_stays_off_without_tone_facts(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Без тона", language="ru")
    session.add(corpus)
    session.commit()
    base = datetime(2025, 4, 6, 12, 0, tzinfo=UTC)
    snapshot_id = _import_json(
        session,
        tmp_path,
        corpus,
        [_msg(1, base, "Анна", "u-anna", "Я живу в Казани")],
    )
    result = run_fact_extraction(session, corpus.id, snapshot_id)
    session.commit()
    assert result["status"] == "finished"
    claims = list(
        session.scalars(
            select(ProfileSelfFactClaim).where(ProfileSelfFactClaim.run_id == result["run_id"])
        )
    )
    assert claims
    assert all(row.state != "vetoed_play" for row in claims)


def test_reconciliation_states_and_reviews(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Сверка", language="ru")
    session.add(corpus)
    session.commit()
    base = datetime(2025, 4, 7, 13, 0, tzinfo=UTC)
    snapshot_id = _import_json(
        session,
        tmp_path,
        corpus,
        [
            _msg(1, base, "Алексей", "u-alex", "Я работаю программистом"),
            _msg(2, base + timedelta(minutes=1), "Мария", "u-maria", "Лёша работает программистом"),
            _msg(3, base + timedelta(minutes=2), "Иван", "u-ivan", "Лёша работает программистом"),
            _msg(4, base + timedelta(minutes=3), "Анна", "u-anna", "Я живу в Казани"),
            _msg(5, base + timedelta(minutes=4), "Мария", "u-maria", "Анна живёт в Казани"),
            _msg(6, base + timedelta(minutes=5), "Иван", "u-ivan", "Анна живёт в Москве"),
        ],
    )
    result = run_fact_extraction(session, corpus.id, snapshot_id)
    links = reconcile_run(session, corpus.id, snapshot_id, result["run_id"])
    session.commit()
    states = {row.state for row in links}
    assert "self_and_peer_aligned" in states or "peer_corroborated_multi" in states
    people = _people(session, corpus.id)
    alex_links = [row for row in links if row.target_id == people["Алексей"].id]
    assert any(row.state == "self_and_peer_aligned" for row in alex_links)
    anna_links = [row for row in links if row.target_id == people["Анна"].id]
    assert any(row.state == "self_peer_tension" for row in anna_links)
    assert "corroborated" not in states
    assert "contradicted" not in states
    assert "superseded" not in states

    self_claim = session.scalars(
        select(ProfileSelfFactClaim).where(
            ProfileSelfFactClaim.run_id == result["run_id"],
            ProfileSelfFactClaim.target_id == people["Алексей"].id,
        )
    ).first()
    assert self_claim is not None
    record_fact_review(
        session,
        corpus.id,
        snapshot_id,
        claim_table="self",
        claim_id=self_claim.id,
        action="confirm",
        note="проверено",
    )
    record_fact_review(
        session,
        corpus.id,
        snapshot_id,
        claim_table="self",
        claim_id=self_claim.id,
        action="note",
        note="позже",
    )
    session.commit()
    latest = latest_reviews(session, corpus.id, snapshot_id)
    assert latest[("self", self_claim.id)].action == "note"
    visible = filter_claims_for_read(
        session,
        corpus.id,
        snapshot_id,
        people["Алексей"].id,
        provenance="self_disclosed",
        run_id=result["run_id"],
    )
    assert visible["items"]
    record_fact_review(
        session,
        corpus.id,
        snapshot_id,
        claim_table="self",
        claim_id=self_claim.id,
        action="reject",
    )
    session.commit()
    hidden = filter_claims_for_read(
        session,
        corpus.id,
        snapshot_id,
        people["Алексей"].id,
        provenance="self_disclosed",
        run_id=result["run_id"],
    )
    assert all(item["id"] != self_claim.id for item in hidden["items"])


def test_peer_corroborated_multi_without_self_claim(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Хор", language="ru")
    session.add(corpus)
    session.commit()
    base = datetime(2025, 4, 8, 14, 0, tzinfo=UTC)
    snapshot_id = _import_json(
        session,
        tmp_path,
        corpus,
        [
            _msg(1, base, "Алексей", "u-alex", "Привет всем"),
            _msg(2, base + timedelta(minutes=1), "Мария", "u-maria", "Лёша работает программистом"),
            _msg(3, base + timedelta(minutes=2), "Иван", "u-ivan", "Лёша работает программистом"),
        ],
    )
    result = run_fact_extraction(session, corpus.id, snapshot_id)
    links = reconcile_run(session, corpus.id, snapshot_id, result["run_id"])
    session.commit()
    people = _people(session, corpus.id)
    alex = [row for row in links if row.target_id == people["Алексей"].id]
    assert any(row.state == "peer_corroborated_multi" for row in alex)
    multi = [row for row in alex if row.state == "peer_corroborated_multi"]
    assert all(row.independent_peer_sources >= 2 for row in multi)
    stored = session.scalars(
        select(ProfileFactReconciliationLink).where(
            ProfileFactReconciliationLink.run_id == result["run_id"]
        )
    ).all()
    assert stored
    assert all(not hasattr(row, "fused_text") for row in stored)


def test_visibility_toggles_public_safe_profile_off_and_reserved(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Видимость", language="ru")
    session.add(corpus)
    session.commit()
    base = datetime(2025, 4, 9, 15, 0, tzinfo=UTC)
    snapshot_id = _import_json(
        session,
        tmp_path,
        corpus,
        [
            _msg(1, base, "Анна", "u-anna", "Я живу в Казани"),
            _msg(2, base + timedelta(minutes=1), "Анна", "u-anna", "Я болею гриппом"),
            _msg(3, base + timedelta(minutes=2), "Анна", "u-anna", "Моя зарплата скромная"),
        ],
    )
    result = run_fact_extraction(session, corpus.id, snapshot_id)
    session.commit()
    people = _people(session, corpus.id)
    anna = people["Анна"]
    policy = get_visibility_policy(session, corpus.id)
    assert policy["domains_visible"] == {domain: True for domain in DOMAINS}
    assert policy["public_safe_view"] is False
    assert policy["hours_visible"] is True
    update_visibility_policy(
        session,
        corpus.id,
        domains_visible={domain: domain != "identity" for domain in DOMAINS},
    )
    session.commit()
    hidden_identity = filter_claims_for_read(
        session,
        corpus.id,
        snapshot_id,
        anna.id,
        provenance="self_disclosed",
        run_id=result["run_id"],
    )
    assert all(item["domain"] != "identity" for item in hidden_identity["items"])
    remaining = session.scalars(
        select(ProfileSelfFactClaim).where(
            ProfileSelfFactClaim.run_id == result["run_id"],
            ProfileSelfFactClaim.domain == "identity",
        )
    ).all()
    assert remaining

    update_visibility_policy(
        session,
        corpus.id,
        domains_visible={domain: True for domain in DOMAINS},
        public_safe_view=True,
    )
    session.commit()
    safe = filter_claims_for_read(
        session,
        corpus.id,
        snapshot_id,
        anna.id,
        provenance="self_disclosed",
        run_id=result["run_id"],
    )
    assert all(item["domain"] != "health" for item in safe["items"])
    assert any(item["domain"] == "lore" for item in safe["items"])
    health_rows = session.scalars(
        select(ProfileSelfFactClaim).where(
            ProfileSelfFactClaim.run_id == result["run_id"],
            ProfileSelfFactClaim.domain == "health",
        )
    ).all()
    assert health_rows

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
    session.commit()
    off = filter_claims_for_read(
        session,
        corpus.id,
        snapshot_id,
        anna.id,
        provenance="self_disclosed",
        run_id=result["run_id"],
    )
    assert off["reason"] == "profile_off"
    assert off["items"] == []

    session.execute(
        select(PersonProfileSettings).where(PersonProfileSettings.participant_id == anna.id)
    ).scalar_one().profile_off = False
    session.add(
        PortraitTrial(
            id=new_id(),
            corpus_id=corpus.id,
            run_id=result["run_id"],
            snapshot_id=snapshot_id,
            participant_id=anna.id,
            state="reserved",
            with_topics=False,
        )
    )
    session.commit()
    reserved = filter_claims_for_read(
        session,
        corpus.id,
        snapshot_id,
        anna.id,
        provenance="self_disclosed",
        run_id=result["run_id"],
    )
    assert reserved["reason"] == "reserved"
    assert reserved["items"] == []


def test_html_archive_keeps_fact_tracks_off(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="HTML", language="ru")
    session.add(corpus)
    session.commit()
    base = datetime(2025, 4, 10, 16, 0, tzinfo=UTC)
    snapshot_id = _import_json(
        session,
        tmp_path,
        corpus,
        [_msg(1, base, "Анна", "u-anna", "Я живу в Казани")],
    )
    conversation = session.execute(
        select(Conversation).where(Conversation.corpus_id == corpus.id)
    ).scalar_one()
    conversation.platform = "telegram_html"
    session.commit()
    result = run_fact_extraction(session, corpus.id, snapshot_id)
    session.commit()
    assert result["status"] == "off"
    assert result["summary"]["fact_tracks_off"] is True
    claims = session.scalars(
        select(ProfileSelfFactClaim).where(ProfileSelfFactClaim.snapshot_id == snapshot_id)
    ).all()
    assert claims == []


def test_unresolved_sender_and_cross_corpus_isolation(tmp_path: Path) -> None:
    session = _session()
    first = Corpus(name="Первый", language="ru")
    second = Corpus(name="Второй", language="ru")
    session.add_all([first, second])
    session.commit()
    base = datetime(2025, 4, 11, 17, 0, tzinfo=UTC)
    snap_a = _import_json(
        session,
        tmp_path,
        first,
        [
            _msg(1, base, "Анна", "u-anna", "Я живу в Казани"),
            _msg(2, base + timedelta(minutes=1), None, None, "Я работаю программистом"),
        ],
        chat_id="chat-a",
        filename="a.json",
    )
    snap_b = _import_json(
        session,
        tmp_path,
        second,
        [_msg(1, base, "Борис", "u-boris", "Я играю на гитаре")],
        chat_id="chat-b",
        filename="b.json",
    )
    result_a = run_fact_extraction(session, first.id, snap_a)
    result_b = run_fact_extraction(session, second.id, snap_b)
    session.commit()
    unresolved = session.scalars(select(Message).where(Message.sender_id.is_(None))).all()
    assert unresolved
    self_a = list(
        session.scalars(
            select(ProfileSelfFactClaim).where(ProfileSelfFactClaim.run_id == result_a["run_id"])
        )
    )
    assert self_a
    assert all(row.corpus_id == first.id for row in self_a)
    assert all(row.message_id != unresolved[0].id for row in self_a)
    leaked = session.scalars(
        select(ProfileSelfFactClaim).where(
            ProfileSelfFactClaim.corpus_id == first.id,
            ProfileSelfFactClaim.snapshot_id == snap_b,
        )
    ).all()
    assert leaked == []
    with pytest.raises(ScanScopeError):
        run_fact_extraction(session, first.id, snap_b)
    self_b = list(
        session.scalars(
            select(ProfileSelfFactClaim).where(ProfileSelfFactClaim.run_id == result_b["run_id"])
        )
    )
    assert all(row.corpus_id == second.id for row in self_b)


def test_community_attributes_burt_coreness_without_role_names(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Сеть", language="ru")
    session.add(corpus)
    session.commit()
    base = datetime(2025, 1, 1, 10, 0, tzinfo=UTC)
    names = [("Анна", "u1"), ("Борис", "u2"), ("Вера", "u3"), ("Глеб", "u4")]
    messages: list[dict] = []
    msg_id = 1
    last_of: dict[str, int] = {}
    for day in range(21):
        when = base + timedelta(days=day)
        for index, (name, uid) in enumerate(names):
            extra = {}
            others = [item[0] for item in names if item[0] != name]
            target = others[day % len(others)]
            if target in last_of:
                extra["reply_to_message_id"] = last_of[target]
            messages.append(
                _msg(
                    msg_id,
                    when + timedelta(minutes=index),
                    name,
                    uid,
                    f"день {day}",
                    **extra,
                )
            )
            last_of[name] = msg_id
            msg_id += 1
    snapshot_id = _import_json(session, tmp_path, corpus, messages)
    result = run_fact_extraction(session, corpus.id, snapshot_id)
    rows = compute_community_attributes(session, corpus.id, snapshot_id, result["run_id"])
    session.commit()
    assert rows
    stored = list(
        session.scalars(
            select(ProfileCommunityAttribute).where(
                ProfileCommunityAttribute.run_id == result["run_id"]
            )
        )
    )
    measures = {row.measure for row in stored}
    assert MEASURE_BURT in measures
    assert MEASURE_CORE in measures
    blob = json.dumps(
        [
            {
                "measure": row.measure,
                "payload": row.payload,
                "state": row.state,
            }
            for row in stored
        ],
        ensure_ascii=False,
    ).casefold()
    for word in FORBIDDEN_ROLE_WORDS:
        assert word not in blob
    assert "брокер" not in blob
    burt_rows = [row for row in stored if row.measure == MEASURE_BURT]
    assert any(row.state == "shown" and row.value is not None for row in burt_rows)
    core_rows = [row for row in stored if row.measure == MEASURE_CORE]
    assert core_rows
    assert all(row.state == "too_few" for row in core_rows)
    people_ids = {row.participant_id for row in stored}
    assert None not in people_ids


def test_gendered_nominative_does_not_bind_opposite_canonical(tmp_path: Path) -> None:
    surfaces_f = {lookup_key(item) for item in licensed_surfaces("Евгения")}
    surfaces_m = {lookup_key(item) for item in licensed_surfaces("Валентин")}
    assert "евгений" not in surfaces_f
    assert "валентина" not in surfaces_m
    assert "евгений" not in {lookup_key(item) for item in inflect_cases("Евгения")}
    assert "валентина" not in {lookup_key(item) for item in inflect_cases("Валентин")}

    session = _session()
    corpus = Corpus(name="Род", language="ru")
    session.add(corpus)
    session.commit()
    base = datetime(2025, 5, 1, 10, 0, tzinfo=UTC)
    snapshot_id = _import_json(
        session,
        tmp_path,
        corpus,
        [
            _msg(1, base, "Евгения", "u-evg-f", "Привет"),
            _msg(2, base + timedelta(minutes=1), "Мария", "u-maria", "Привет"),
            _msg(
                3,
                base + timedelta(minutes=2),
                "Мария",
                "u-maria",
                "Евгений работает программистом",
            ),
        ],
    )
    build_alias_bindings(session, corpus.id, snapshot_id)
    people = _people(session, corpus.id)
    assert lookup_surface(session, corpus.id, snapshot_id, "Евгений") is None
    result = run_fact_extraction(session, corpus.id, snapshot_id)
    session.commit()
    peer = list(
        session.scalars(
            select(ProfilePeerFactClaim).where(ProfilePeerFactClaim.run_id == result["run_id"])
        )
    )
    assert all(row.target_id != people["Евгения"].id for row in peer)
    assert all(row.state != "shown" or row.thing_norm != "программистом" for row in peer)

    session_v = _session()
    corpus_v = Corpus(name="Валентин", language="ru")
    session_v.add(corpus_v)
    session_v.commit()
    snap_v = _import_json(
        session_v,
        tmp_path,
        corpus_v,
        [
            _msg(1, base, "Валентина", "u-val-f", "Привет"),
            _msg(2, base + timedelta(minutes=1), "Мария", "u-maria", "Привет"),
            _msg(
                3,
                base + timedelta(minutes=2),
                "Мария",
                "u-maria",
                "Валентин работает программистом",
            ),
        ],
        filename="val.json",
    )
    build_alias_bindings(session_v, corpus_v.id, snap_v)
    people_v = _people(session_v, corpus_v.id)
    assert lookup_surface(session_v, corpus_v.id, snap_v, "Валентин") is None
    result_v = run_fact_extraction(session_v, corpus_v.id, snap_v)
    session_v.commit()
    peer_v = list(
        session_v.scalars(
            select(ProfilePeerFactClaim).where(ProfilePeerFactClaim.run_id == result_v["run_id"])
        )
    )
    assert all(row.target_id != people_v["Валентина"].id for row in peer_v)


def test_merged_archive_without_spans_keeps_fact_tracks_off(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Склейка", language="ru")
    session.add(corpus)
    session.commit()
    base = datetime(2025, 5, 2, 11, 0, tzinfo=UTC)
    snapshot_id = _import_json(
        session,
        tmp_path,
        corpus,
        [_msg(1, base, "Анна", "u-anna", "Я живу в Казани")],
    )
    run = session.scalars(
        select(ImportRun).where(
            ImportRun.corpus_id == corpus.id,
            ImportRun.snapshot_id == snapshot_id,
        )
    ).first()
    assert run is not None
    payload = dict(run.checkpoint or {})
    payload["import_mode"] = "merged_export"
    run.checkpoint = payload
    flag_modified(run, "checkpoint")
    session.commit()
    scan = scan_snapshot(session, corpus.id, snapshot_id)
    assert scan.merged_archive is True
    assert scan.html_without_spans is False
    result = run_fact_extraction(session, corpus.id, snapshot_id)
    session.commit()
    assert result["status"] == "off"
    assert result["summary"]["fact_tracks_off"] is True
    assert result["summary"]["reason"] == "merged_without_spans"
    claims = session.scalars(
        select(ProfileSelfFactClaim).where(ProfileSelfFactClaim.snapshot_id == snapshot_id)
    ).all()
    peer = session.scalars(
        select(ProfilePeerFactClaim).where(ProfilePeerFactClaim.snapshot_id == snapshot_id)
    ).all()
    assert claims == []
    assert peer == []


def test_default_person_fact_read_omits_queued_health(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Очередь", language="ru")
    session.add(corpus)
    session.commit()
    base = datetime(2025, 5, 3, 12, 0, tzinfo=UTC)
    snapshot_id = _import_json(
        session,
        tmp_path,
        corpus,
        [
            _msg(1, base, "Анна", "u-anna", "Я живу в Казани"),
            _msg(2, base + timedelta(minutes=1), "Анна", "u-anna", "Я болею гриппом"),
        ],
    )
    result = run_fact_extraction(session, corpus.id, snapshot_id)
    session.commit()
    people = _people(session, corpus.id)
    health = session.scalars(
        select(ProfileSelfFactClaim).where(
            ProfileSelfFactClaim.run_id == result["run_id"],
            ProfileSelfFactClaim.domain == "health",
        )
    ).all()
    assert health
    assert all(row.state == "queued" for row in health)
    visible = filter_claims_for_read(
        session,
        corpus.id,
        snapshot_id,
        people["Анна"].id,
        provenance="self_disclosed",
        run_id=result["run_id"],
    )
    assert all(item["domain"] != "health" for item in visible["items"])
    assert all(item["state"] in {"shown", "confirmed"} for item in visible["items"])
    queued = filter_claims_for_read(
        session,
        corpus.id,
        snapshot_id,
        people["Анна"].id,
        provenance="self_disclosed",
        run_id=result["run_id"],
        include_queued=True,
    )
    assert any(item["domain"] == "health" and item["state"] == "queued" for item in queued["items"])
    record_fact_review(
        session,
        corpus.id,
        snapshot_id,
        claim_table="self",
        claim_id=health[0].id,
        action="confirm",
    )
    session.commit()
    confirmed = filter_claims_for_read(
        session,
        corpus.id,
        snapshot_id,
        people["Анна"].id,
        provenance="self_disclosed",
        run_id=result["run_id"],
    )
    assert any(
        item["domain"] == "health" and item["state"] == "confirmed" for item in confirmed["items"]
    )


def test_coreness_requires_two_hundred_resolved_messages(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Порог", language="ru")
    session.add(corpus)
    session.commit()
    base = datetime(2025, 1, 1, 10, 0, tzinfo=UTC)
    names = [("Анна", "u1"), ("Борис", "u2"), ("Вера", "u3"), ("Глеб", "u4")]
    messages: list[dict] = []
    msg_id = 1
    last_of: dict[str, int] = {}
    for day in range(32):
        when = base + timedelta(days=day)
        for index, (name, uid) in enumerate(names):
            extra = {}
            others = [item[0] for item in names if item[0] != name]
            target = others[day % len(others)]
            if target in last_of:
                extra["reply_to_message_id"] = last_of[target]
            messages.append(
                _msg(msg_id, when + timedelta(minutes=index), name, uid, f"день {day}", **extra)
            )
            last_of[name] = msg_id
            msg_id += 1
    assert len(messages) < 200
    snapshot_id = _import_json(session, tmp_path, corpus, messages, filename="few.json")
    result = run_fact_extraction(session, corpus.id, snapshot_id)
    rows = compute_community_attributes(session, corpus.id, snapshot_id, result["run_id"])
    session.commit()
    core_rows = [row for row in rows if row.measure == MEASURE_CORE]
    assert core_rows
    assert all(row.state == "too_few" for row in core_rows)
    assert all(row.payload["resolved_messages"] < 200 for row in core_rows)

    session_ok = _session()
    corpus_ok = Corpus(name="Порог ок", language="ru")
    session_ok.add(corpus_ok)
    session_ok.commit()
    many: list[dict] = []
    msg_id = 1
    last_of = {}
    for day in range(50):
        when = base + timedelta(days=day)
        for index, (name, uid) in enumerate(names):
            extra = {}
            others = [item[0] for item in names if item[0] != name]
            target = others[day % len(others)]
            if target in last_of:
                extra["reply_to_message_id"] = last_of[target]
            many.append(
                _msg(msg_id, when + timedelta(minutes=index), name, uid, f"день {day}", **extra)
            )
            last_of[name] = msg_id
            msg_id += 1
    assert len(many) >= 200
    snap_ok = _import_json(session_ok, tmp_path, corpus_ok, many, filename="many.json")
    result_ok = run_fact_extraction(session_ok, corpus_ok.id, snap_ok)
    rows_ok = compute_community_attributes(
        session_ok, corpus_ok.id, snap_ok, result_ok["run_id"]
    )
    session_ok.commit()
    core_ok = [row for row in rows_ok if row.measure == MEASURE_CORE]
    assert any(row.state == "shown" and row.value is not None for row in core_ok)


def test_tie_strength_uses_real_recency_decay(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Давность", language="ru")
    session.add(corpus)
    session.commit()
    base = datetime(2025, 1, 1, 10, 0, tzinfo=UTC)
    names = [
        ("Анна", "u1"),
        ("Борис", "u2"),
        ("Вера", "u3"),
        ("Глеб", "u4"),
        ("Дина", "u5"),
        ("Егор", "u6"),
    ]
    messages: list[dict] = []
    msg_id = 1
    last_of: dict[str, int] = {}
    for day in range(21):
        when = base + timedelta(days=day)
        active = names if day < 2 else names[:3]
        pool = names if day < 2 else names[:3]
        repeats = 1 if day < 2 else 4
        for _repeat in range(repeats):
            for index, (name, uid) in enumerate(active):
                extra = {}
                others = [item[0] for item in pool if item[0] != name]
                target = others[(day + _repeat) % len(others)]
                if target in last_of:
                    extra["reply_to_message_id"] = last_of[target]
                messages.append(
                    _msg(
                        msg_id,
                        when + timedelta(minutes=index + 10 * _repeat),
                        name,
                        uid,
                        f"день {day}",
                        **extra,
                    )
                )
                last_of[name] = msg_id
                msg_id += 1
    snapshot_id = _import_json(session, tmp_path, corpus, messages, filename="tie.json")
    result = run_fact_extraction(session, corpus.id, snapshot_id)
    rows = compute_community_attributes(session, corpus.id, snapshot_id, result["run_id"])
    session.commit()
    ties = [row for row in rows if row.measure == MEASURE_TIE and row.state == "shown"]
    assert ties
    assert any((row.payload.get("mid", 0) + row.payload.get("weak", 0)) > 0 for row in ties)
    assert any(row.payload.get("strong", 0) < 5 for row in ties)


def test_reconciliation_emits_plan_ironic_state(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Ирония", language="ru")
    session.add(corpus)
    session.commit()
    base = datetime(2025, 5, 4, 13, 0, tzinfo=UTC)
    snapshot_id = _import_json(
        session,
        tmp_path,
        corpus,
        [_msg(1, base, "Анна", "u-anna", "Я играю на гитаре ахах")],
    )
    messages = list(
        session.scalars(
            select(Message)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(Conversation.corpus_id == corpus.id)
        )
    )
    revisions = {
        row.message_id: row.revision_id
        for row in scan_snapshot(session, corpus.id, snapshot_id).rows
    }
    laugh_mask = 1 << CUE_BITS["laugh"]
    _insert_tone_fact(
        session, corpus.id, snapshot_id, messages[0], revisions[messages[0].id], laugh_mask
    )
    session.commit()
    result = run_fact_extraction(session, corpus.id, snapshot_id)
    links = reconcile_run(session, corpus.id, snapshot_id, result["run_id"])
    session.commit()
    assert any(row.state == "ironic_or_teasing_suspected" for row in links)
    assert all(not hasattr(row, "fused_text") for row in links)


def test_public_safe_view_lemmatizes_inflected_span(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Лемма", language="ru")
    session.add(corpus)
    session.commit()
    base = datetime(2025, 5, 5, 14, 0, tzinfo=UTC)
    text = "мой ник Раком"
    snapshot_id = _import_json(
        session,
        tmp_path,
        corpus,
        [_msg(1, base, "Анна", "u-anna", text)],
    )
    result = run_fact_extraction(session, corpus.id, snapshot_id)
    session.commit()
    people = _people(session, corpus.id)
    claims = list(
        session.scalars(
            select(ProfileSelfFactClaim).where(ProfileSelfFactClaim.run_id == result["run_id"])
        )
    )
    assert claims
    claim = claims[0]
    claim.thing_norm = "раком"
    claim.state = "shown"
    session.commit()
    update_visibility_policy(session, corpus.id, public_safe_view=True)
    session.commit()
    safe = filter_claims_for_read(
        session,
        corpus.id,
        snapshot_id,
        people["Анна"].id,
        provenance="self_disclosed",
        run_id=result["run_id"],
    )
    assert all(item["thing_norm"] != "раком" for item in safe["items"])
    stored = session.scalars(
        select(ProfileSelfFactClaim).where(ProfileSelfFactClaim.id == claim.id)
    ).first()
    assert stored is not None


def test_cyrillic_at_name_is_not_a_telegram_handle(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Собака", language="ru")
    session.add(corpus)
    session.commit()
    base = datetime(2025, 5, 6, 15, 0, tzinfo=UTC)
    snapshot_id = _import_json(
        session,
        tmp_path,
        corpus,
        [
            _msg(1, base, "Мария", "u-maria", "Привет"),
            _msg(2, base + timedelta(minutes=1), "Иван", "u-ivan", "Привет"),
            _msg(
                3,
                base + timedelta(minutes=2),
                "Иван",
                "u-ivan",
                "@Мария работает программистом",
            ),
        ],
    )
    people = _people(session, corpus.id)
    conversation_id = session.execute(
        select(Conversation.id).where(Conversation.corpus_id == corpus.id)
    ).scalar_one()
    resolution = resolve_track_b_target(
        session,
        corpus.id,
        snapshot_id,
        speaker_id=people["Иван"].id,
        conversation_id=conversation_id,
        reply_to_external_id=None,
        text="@Мария работает программистом",
    )
    assert resolution.target_id is None
    result = run_fact_extraction(session, corpus.id, snapshot_id)
    session.commit()
    peer = list(
        session.scalars(
            select(ProfilePeerFactClaim).where(ProfilePeerFactClaim.run_id == result["run_id"])
        )
    )
    assert all(row.target_id != people["Мария"].id for row in peer)
