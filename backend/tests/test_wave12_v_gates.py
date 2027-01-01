"""Wave 12A cross-plan V-gates: deletion, privacy, falsification, and PG18 parity.

All archives are invented. Tests exercise the live ``create_app()`` HTTP surface
and real backend engines. PostgreSQL 18 parity skips unless
``HETAIRA_POSTGRES_TEST_URL`` is set.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, inspect, select, text
from sqlalchemy.engine.url import make_url
from sqlalchemy.orm import Session, sessionmaker

from prometheus_observatory.api_profiles import router as profiles_router
from prometheus_observatory.culture.service import run_culture_memory
from prometheus_observatory.database import Base, create_configured_engine, get_session
from prometheus_observatory.epistemic.packets import build_challenge_packet
from prometheus_observatory.experimental_lab.gate import CONSENT_TEXT_VERSION
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.main import create_app
from prometheus_observatory.mcp_observatory import ModelProfile, ObservatoryToolbox
from prometheus_observatory.models import (
    Conversation,
    Corpus,
    Message,
    Participant,
    ParticipantIdentity,
    PersonFinding,
    PortraitTrial,
    SnapshotMessageRevision,
    new_id,
)
from prometheus_observatory.models_profiles import LabSensitivityRow, ProfileNilCluster
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.person_profiles.person_resolver import run_person_resolve
from prometheus_observatory.person_profiles.service import run_profile_f1
from prometheus_observatory.person_removal import purge_person
from prometheus_observatory.slicing import CorpusSliceService
from prometheus_observatory.tone.census import form03_prevalence
from prometheus_observatory.tone.facts import build_tone_facts
from prometheus_observatory.tone.model_lane import assert_loopback_endpoint
from prometheus_observatory.tone.reactions import community_reaction_cards
from prometheus_observatory.tone.shifts import lemma_key
from prometheus_observatory.tone.tokens import split_tokens

ROOT = Path(__file__).parents[2]
ALEMBIC_CONFIG = ROOT / "backend" / "alembic.ini"
BASE = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)

WAVE46_TABLES = (
    "person_message_facts",
    "person_profile_runs",
    "person_measures",
    "person_findings",
    "person_profile_settings",
    "person_corrections",
    "portrait_trials",
    "snapshot_tone_facts",
    "snapshot_sign_uses",
    "chat_dictionary_entries",
    "reaction_gloss_entries",
    "profile_fact_runs",
    "profile_self_fact_claims",
    "profile_peer_fact_claims",
    "profile_fact_reconciliation_links",
    "profile_alias_bindings",
    "corpus_visibility_policy",
    "profile_community_attributes",
    "profile_fact_reviews",
    "person_consents",
    "trait_results",
    "psych_runs",
    "psych_day_observables",
    "psych_density_params",
    "psych_caps_signatures",
    "psych_ipc_person",
    "psych_ipc_pair",
    "psych_discourse_hits",
    "psych_discourse_counts",
    "psych_pair_measures",
    "psych_settings",
    "psych_lexicon_manifests",
    "psych_llm_act_codes",
    "psych_tier2_lenses",
    "psych_lore_tags",
    "psych_questionnaires",
    "experimental_lab_settings",
    "experimental_lab_runs",
    "lab_message_facts",
    "lab_clinical_windows",
    "lab_cognitive_indicators",
    "lab_sensitivity_rows",
    "lab_rank_estimates",
    "compute_watermarks",
    "llm_job_queue",
    "snapshot_voice_facts",
    "snapshot_irony_pairs",
    "snapshot_frame_facts",
    "snapshot_reply_opportunities",
    "snapshot_talk_shapes",
    "snapshot_lemma_shift",
    "snapshot_reaction_cascades",
    "profile_mention_resolutions",
    "profile_alias_posteriors",
    "profile_alias_discoveries",
    "profile_nil_clusters",
    "identity_merge_candidates",
    "profile_disambiguation_queue",
    "psych_idio_day_states",
    "psych_idio_edges",
    "psych_idio_loops",
    "psych_narrative_episodes",
    "psych_cope_acts",
    "psych_frame_acts",
    "psych_johari_cells",
    "psych_ipc_turns",
    "multiplex_pair_edges",
    "multiplex_role_signatures",
    "signed_triad_diagnostics",
    "culture_phrase_lineages",
    "culture_lore_moments",
    "culture_norm_events",
    "culture_its_results",
    "lab_csd_windows",
    "lab_bt_scores",
    "lab_archetypes",
    "lab_archetype_weights",
    "claim_challenge_packets",
    "claim_challenge_reviews",
)

PERSON_ID_COLUMNS = (
    "participant_id",
    "about_participant_id",
    "speaker_id",
    "target_id",
    "target_participant_id",
    "candidate_id",
    "proposed_participant_id",
    "origin_participant_id",
    "src_id",
    "dst_id",
    "partner_id",
    "participant_a_id",
    "participant_b_id",
    "decided_target_id",
    "condition_key",
)

CENSUS_KEEP_ON_PURGE = frozenset(
    {
        "person_message_facts",
        "snapshot_tone_facts",
        "snapshot_sign_uses",
        "lab_message_facts",
        "snapshot_voice_facts",
        "snapshot_irony_pairs",
        "snapshot_frame_facts",
        "snapshot_reply_opportunities",
        "snapshot_talk_shapes",
        "snapshot_lemma_shift",
        "snapshot_reaction_cascades",
        "snapshot_reaction_events",
        "snapshot_message_facts",
    }
)

# purge_person drops derived person traces; identity rows and source messages stay.
IDENTITY_KEEP_ON_PURGE = frozenset(
    {
        "participants",
        "participant_identities",
        "messages",
        "conversations",
        "message_revisions",
        "snapshot_message_revisions",
        "snapshot_message_observations",
    }
)

LAB_OFF_ROUTES = (
    ("POST", "/runs"),
    ("GET", "/runs"),
    ("GET", "/runs/latest"),
    ("DELETE", "/derived"),
    ("GET", "/e1-clinical"),
    ("GET", "/e2-cognitive"),
    ("GET", "/e3-sensitivity"),
    ("GET", "/e4-rankings"),
    ("POST", "/frontier/runs"),
    ("GET", "/frontier/csd"),
    ("GET", "/frontier/bradley-terry"),
    ("GET", "/frontier/archetypes"),
    ("GET", "/frontier/signed-balance"),
)

BANNED_TONE_KEYS = (
    "sentiment",
    "valence",
    "lexicon_score",
    "message_badge",
    "per_message_sentiment",
)


def _msg(
    msg_id: int,
    when: datetime,
    name: str | None,
    uid: str | None,
    text: str,
    **extra: object,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": msg_id,
        "type": "message",
        "date": when.isoformat(),
        "from": name,
        "from_id": uid,
        "text": text,
    }
    row.update(extra)
    return row


def _rich_archive(*, days: int = 16, chat_id: str = "wave12-rich") -> list[dict[str, Any]]:
    people = (
        ("Алексей", "u-alex"),
        ("Анна", "u-anna"),
        ("Борис", "u-boris"),
        ("Вера", "u-vera"),
    )
    texts = (
        "Я живу в Казани и я работаю программистом. Помнишь елка у мастерской?",
        "Я работаю программистом и сегодня проверяю сборку чертежей.",
        "Ахаха, кажется получилось. Хаха, держись.",
        "Короткий вопрос про чертежи мастерской?",
        "Ответ готов, можно продолжать разговор про ёлка.",
        "Я вчера ходил в мастерскую и долго смотрел на старые чертежи.",
        "Саша пришла и сказала, что Анна уже в мастерской.",
        "По пятницам мы снова говорим про одни и те же чертежи.",
    )
    rows: list[dict[str, Any]] = []
    msg_id = 1
    for day in range(days):
        for index, (name, uid) in enumerate(people):
            when = BASE + timedelta(days=day, minutes=index * 7)
            extra: dict[str, Any] = {}
            if msg_id > 1:
                extra["reply_to_message_id"] = msg_id - 1
            if index == 0:
                extra["reactions"] = [
                    {"emoji": "👍", "recent": [{"from": "Анна", "from_id": "u-anna"}]}
                ]
            rows.append(_msg(msg_id, when, name, uid, texts[(msg_id - 1) % len(texts)], **extra))
            msg_id += 1
        rows.append(
            _msg(
                msg_id,
                BASE + timedelta(days=day, hours=3),
                None,
                None,
                "Реплика удалённого аккаунта остаётся в источнике.",
            )
        )
        msg_id += 1
    del chat_id
    return rows


def _null_archive(*, days: int = 12) -> list[dict[str, Any]]:
    people = (("Алексей", "u-alex"), ("Анна", "u-anna"), ("Борис", "u-boris"))
    rows: list[dict[str, Any]] = []
    msg_id = 1
    for day in range(days):
        for index, (name, uid) in enumerate(people):
            when = BASE + timedelta(days=day, minutes=index * 5)
            extra: dict[str, Any] = {}
            if msg_id > 1:
                extra["reply_to_message_id"] = msg_id - 1
            rows.append(
                _msg(msg_id, when, name, uid, "Сегодня обычный день без сдвига тона.", **extra)
            )
            msg_id += 1
    return rows


def _unicode_archive() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    msg_id = 1
    people = (
        ("Алексей", "u-alex", "Елка", "елка"),
        ("Анна", "u-anna", "Елка", "елка"),
        ("Борис", "u-boris", "Ёлка", "ёлка"),
        ("Вера", "u-vera", "Ёлка", "ёлка"),
    )
    for day in range(16):
        for index, (name, uid, city, token) in enumerate(people):
            when = BASE + timedelta(days=day, hours=index * 2)
            rows.append(
                _msg(
                    msg_id,
                    when,
                    name,
                    uid,
                    f"Я живу в {city}. Я вижу {token} у мастерской и повторяю {token}.",
                )
            )
            msg_id += 1
    return rows


def _import_json(
    session: Session,
    tmp_path: Path,
    corpus: Corpus,
    messages: list[dict[str, Any]],
    *,
    chat_id: str,
) -> str:
    store = ContentAddressedStore(tmp_path / f"store_{corpus.id}_{chat_id}")
    payload = {"id": chat_id, "name": "Клуб Wave 12", "messages": messages}
    obj = store.put_stream(io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8")))
    result = ImportService(session).import_object(
        corpus, obj, "export.json", "application/json", "telegram"
    )
    session.commit()
    return result.snapshot_id


def _live_client(session: Session) -> TestClient:
    application = create_app()
    application.dependency_overrides[get_session] = lambda: session
    return TestClient(application, raise_server_exceptions=False)


def _people(session: Session, corpus_id: str) -> dict[str, Participant]:
    return {
        row.display_name: row
        for row in session.scalars(select(Participant).where(Participant.corpus_id == corpus_id))
    }


def _prepare(
    session: Session,
    tmp_path: Path,
    *,
    name: str,
    messages: list[dict[str, Any]],
    chat_id: str,
) -> tuple[Corpus, str, dict[str, Participant]]:
    corpus = Corpus(name=name, language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(session, tmp_path, corpus, messages, chat_id=chat_id)
    return corpus, snapshot_id, _people(session, corpus.id)


def _ok(response: Any, allowed: set[int] | None = None) -> dict[str, Any]:
    allowed = allowed or {200, 201}
    assert response.status_code in allowed, response.text
    if not response.content:
        return {}
    payload = response.json()
    return payload if isinstance(payload, dict) else {"items": payload}


def _lab_enable_body(**flags: bool) -> dict[str, Any]:
    body: dict[str, Any] = {
        "lab_enabled": True,
        "consent_box_signals_not_diagnoses": True,
        "consent_box_competing_explanations": True,
        "consent_box_default_off_and_erasable": True,
        "consent_box_isolated_from_portraits": True,
        "consent_text_version": CONSENT_TEXT_VERSION,
        "consented_at": BASE.isoformat(),
        "clinical_signals": True,
        "cognitive_complexity": True,
        "sensitivity_triggers": True,
        "comparative_rankings": True,
        "csd_patterns": True,
        "bradley_terry": True,
        "cutler_breiman": True,
        "signed_balance": True,
    }
    body.update(flags)
    return body


def _count_corpus(session: Session, table_name: str, corpus_id: str) -> int:
    table = Base.metadata.tables.get(table_name)
    if table is None:
        return 0
    if "corpus_id" in table.c:
        value = session.scalar(
            select(func.count()).select_from(table).where(table.c.corpus_id == corpus_id)
        )
        return int(value or 0)
    if "snapshot_id" in table.c:
        snapshot_ids = list(
            session.scalars(
                text("SELECT id FROM corpus_snapshots WHERE corpus_id = :cid"),
                {"cid": corpus_id},
            )
        )
        if not snapshot_ids:
            return 0
        value = session.scalar(
            select(func.count()).select_from(table).where(table.c.snapshot_id.in_(snapshot_ids))
        )
        return int(value or 0)
    return 0


def _row_mentions_person(row: dict[str, Any], participant_id: str) -> bool:
    for column in PERSON_ID_COLUMNS:
        if column in row and row[column] == participant_id:
            return True
    blob = json.dumps(row, ensure_ascii=False, default=str)
    return participant_id in blob


def _seed_http_stack(
    client: TestClient,
    session: Session,
    corpus: Corpus,
    snapshot_id: str,
    people: dict[str, Participant],
) -> dict[str, Any]:
    params = {"snapshot_id": snapshot_id}
    _ok(
        client.post(
            f"/api/corpora/{corpus.id}/tone/facts/build",
            json={"snapshot_id": snapshot_id},
        )
    )
    census = _ok(
        client.post(
            f"/api/corpora/{corpus.id}/tone/census/sets",
            json={
                "snapshot_id": snapshot_id,
                "name": "wave12-census",
                "target_size": 8,
                "seed": "wave12",
            },
        )
    )
    _ok(client.get(f"/api/corpora/{corpus.id}/tone/reactions", params=params))
    _ok(client.get(f"/api/corpora/{corpus.id}/tone/voices", params=params))
    _ok(client.get(f"/api/corpora/{corpus.id}/tone/chills", params=params))
    _ok(client.get(f"/api/corpora/{corpus.id}/tone/frames", params=params))
    _ok(client.get(f"/api/corpora/{corpus.id}/tone/irony-pairs", params=params))
    run = _ok(
        client.post(f"/api/corpora/{corpus.id}/profile-runs", json={"snapshot_id": snapshot_id})
    )
    _ok(
        client.post(
            f"/api/corpora/{corpus.id}/profile-runs/{run['id']}/f2",
            json={"generate_trials": True, "with_topics": False},
        )
    )
    _ok(
        client.post(
            f"/api/corpora/{corpus.id}/profile-runs/{run['id']}/f2",
            json={"generate_trials": True, "with_topics": True},
        )
    )
    _ok(
        client.post(
            f"/api/corpora/{corpus.id}/profile-fact-runs",
            json={"snapshot_id": snapshot_id},
        )
    )
    _ok(client.post(f"/api/corpora/{corpus.id}/cpie/runs", json={"snapshot_id": snapshot_id}))
    person = people["Алексей"]
    _ok(
        client.get(
            f"/api/corpora/{corpus.id}/participants/{person.id}/stories",
            params=params,
        )
    )
    _ok(
        client.put(
            f"/api/corpora/{corpus.id}/psych/settings",
            json={"tier2_on": True, "llm_act_coding_on": False},
        )
    )
    _ok(client.post(f"/api/corpora/{corpus.id}/psych-runs", json={"snapshot_id": snapshot_id}))
    consent = _ok(
        client.post(
            f"/api/corpora/{corpus.id}/participants/{person.id}/consents",
            json={"purpose": "questionnaire", "text_version": "v1", "given_via": "local_html"},
        )
    )
    _ok(
        client.post(
            f"/api/corpora/{corpus.id}/participants/{person.id}/questionnaires",
            json={
                "consent_id": consent["id"],
                "instrument": "bfi2_ru",
                "answers": [3] * 60,
            },
        )
    )
    _ok(
        client.post(
            f"/api/corpora/{corpus.id}/psych/frontier/runs",
            json={"snapshot_id": snapshot_id, "n_boot": 8, "enforce_floors": False},
        )
    )
    _ok(client.post(f"/api/corpora/{corpus.id}/culture/runs", json={"snapshot_id": snapshot_id}))
    multiplex = client.post(
        f"/api/corpora/{corpus.id}/multiplex/runs",
        json={"snapshot_id": snapshot_id},
    )
    assert multiplex.status_code == 201, multiplex.text
    finding = session.scalar(
        select(PersonFinding)
        .where(
            PersonFinding.corpus_id == corpus.id,
            PersonFinding.snapshot_id == snapshot_id,
            PersonFinding.participant_id == person.id,
        )
        .order_by(PersonFinding.id.asc())
    )
    assert finding is not None
    packet = _ok(
        client.post(
            f"/api/corpora/{corpus.id}/epistemic/challenge-packets",
            json={"snapshot_id": snapshot_id, "claim_id": finding.id},
        )
    )
    client.post(
        f"/api/corpora/{corpus.id}/epistemic/challenge-packets/{packet['packet_id']}/reviews",
        json={
            "snapshot_id": snapshot_id,
            "action": "keep",
            "contradictions_viewed": True,
            "competing_considered": True,
            "rationale": "invented wave12 review",
        },
    )
    enabled = client.put(
        f"/api/corpora/{corpus.id}/experimental-lab/settings",
        json=_lab_enable_body(),
    )
    assert enabled.status_code == 200, enabled.text
    _ok(
        client.post(
            f"/api/corpora/{corpus.id}/experimental-lab/runs",
            json={"snapshot_id": snapshot_id},
        )
    )
    _ok(
        client.post(
            f"/api/corpora/{corpus.id}/experimental-lab/frontier/runs",
            json={"snapshot_id": snapshot_id},
        )
    )
    session.expire_all()
    return {"run": run, "census": census, "packet": packet, "person": person}


def test_standalone_profiles_router_runs_multiplex_without_main_monkeypatch(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, _people_map = _prepare(
        db_session,
        tmp_path,
        name="Standalone multiplex",
        messages=_rich_archive(days=6, chat_id="wave12-standalone"),
        chat_id="wave12-standalone",
    )
    application = FastAPI()
    application.include_router(profiles_router)
    application.dependency_overrides[get_session] = lambda: db_session
    client = TestClient(application, raise_server_exceptions=False)
    started = client.post(
        f"/api/corpora/{corpus.id}/multiplex/runs",
        json={"snapshot_id": snapshot_id},
    )
    assert started.status_code == 201, started.text
    live = _live_client(db_session)
    mounted = live.post(
        f"/api/corpora/{corpus.id}/multiplex/runs",
        json={"snapshot_id": snapshot_id},
    )
    assert mounted.status_code == 201, mounted.text


def test_v_del_w6_purge_person_and_delete_corpus(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, people = _prepare(
        db_session,
        tmp_path,
        name="Удаление Wave 12",
        messages=_rich_archive(days=12, chat_id="wave12-del"),
        chat_id="wave12-del",
    )
    client = _live_client(db_session)
    seeded = _seed_http_stack(client, db_session, corpus, snapshot_id, people)
    corpus_id = corpus.id
    target = seeded["person"]
    speaker_only = people["Анна"]
    survivor = people["Борис"]
    required_present = (
        "snapshot_tone_facts",
        "person_message_facts",
        "person_measures",
        "person_findings",
        "profile_fact_runs",
        "psych_runs",
        "multiplex_pair_edges",
        "experimental_lab_runs",
        "lab_message_facts",
        "profile_alias_discoveries",
        "culture_phrase_lineages",
    )
    for name in required_present:
        assert _count_corpus(db_session, name, corpus_id) >= 1, name

    community_before = {
        name: _count_corpus(db_session, name, corpus_id)
        for name in (
            "snapshot_tone_facts",
            "culture_phrase_lineages",
            "psych_runs",
            "person_profile_runs",
        )
    }
    for name, before in community_before.items():
        assert before > 0, name
    survivor_measures_before = db_session.scalar(
        select(func.count())
        .select_from(Base.metadata.tables["person_measures"])
        .where(Base.metadata.tables["person_measures"].c.participant_id == survivor.id)
    )
    assert int(survivor_measures_before or 0) > 0
    purged_ids = (target.id, speaker_only.id)
    partner_row_id = new_id()
    db_session.add(
        LabSensitivityRow(
            id=partner_row_id,
            corpus_id=corpus_id,
            run_id=new_id(),
            snapshot_id=snapshot_id,
            participant_id=survivor.id,
            condition_kind="interlocutor",
            condition_key=target.id,
            shift_key="reply_rate",
            state="shown",
        )
    )
    db_session.add(
        ProfileNilCluster(
            id=new_id(),
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            nil_kind="unknown",
            label_nfc=target.display_name,
            speaker_id=None,
            evidence_message_ids=[],
            created_at=datetime.now(UTC),
        )
    )
    db_session.commit()
    external_ids: list[str] = []
    for participant_id in purged_ids:
        identity = db_session.execute(
            text(
                "SELECT external_id FROM participant_identities "
                "WHERE corpus_id = :cid AND participant_id = :pid"
            ),
            {"cid": corpus_id, "pid": participant_id},
        ).first()
        assert identity is not None
        external_ids.append(identity[0])
    purge_person(db_session, external_ids)
    db_session.commit()
    db_session.expire_all()

    leftovers: list[str] = []
    for table in Base.metadata.sorted_tables:
        if table.name in CENSUS_KEEP_ON_PURGE or table.name in IDENTITY_KEEP_ON_PURGE:
            continue
        if "corpus_id" not in table.c:
            continue
        rows = db_session.execute(
            select(table).where(table.c.corpus_id == corpus_id)
        ).mappings()
        for row in rows:
            payload = dict(row)
            if any(_row_mentions_person(payload, participant_id) for participant_id in purged_ids):
                leftovers.append(table.name)
                break
    assert leftovers == [], leftovers
    leftover_partner = db_session.get(LabSensitivityRow, partner_row_id)
    assert leftover_partner is None
    leftover_nil = list(
        db_session.scalars(
            select(ProfileNilCluster).where(
                ProfileNilCluster.corpus_id == corpus_id,
                ProfileNilCluster.speaker_id.is_(None),
                ProfileNilCluster.label_nfc == target.display_name,
            )
        )
    )
    assert leftover_nil == []
    alias_rows = db_session.execute(
        text(
            "SELECT speaker_ids, proposed_participant_id FROM profile_alias_discoveries "
            "WHERE corpus_id = :cid"
        ),
        {"cid": corpus_id},
    )
    for speaker_ids, proposed_id in alias_rows:
        blob = json.dumps(
            {"speaker_ids": speaker_ids, "proposed_participant_id": proposed_id},
            ensure_ascii=False,
            default=str,
        )
        for participant_id in purged_ids:
            assert participant_id not in blob

    culture_after = client.get(
        f"/api/corpora/{corpus_id}/culture/lineages",
        params={"snapshot_id": snapshot_id},
    )
    assert culture_after.status_code == 200, culture_after.text
    culture_blob = json.dumps(culture_after.json(), ensure_ascii=False)
    for participant_id in purged_ids:
        assert participant_id not in culture_blob

    survivor_measures_after = db_session.scalar(
        select(func.count())
        .select_from(Base.metadata.tables["person_measures"])
        .where(Base.metadata.tables["person_measures"].c.participant_id == survivor.id)
    )
    assert int(survivor_measures_after or 0) == int(survivor_measures_before or 0)
    assert int(survivor_measures_after or 0) > 0
    for name, before in community_before.items():
        after = _count_corpus(db_session, name, corpus_id)
        assert after > 0, name
        if name != "culture_phrase_lineages":
            assert after == before, name

    CorpusSliceService(db_session).delete_corpus(corpus_id, confirm=True)
    db_session.expire_all()
    remaining_corpus_tables: list[str] = []
    for table in Base.metadata.sorted_tables:
        if "corpus_id" not in table.c:
            continue
        if _count_corpus(db_session, table.name, corpus_id) != 0:
            remaining_corpus_tables.append(table.name)
    assert remaining_corpus_tables == [], remaining_corpus_tables
    for name in WAVE46_TABLES:
        assert _count_corpus(db_session, name, corpus_id) == 0, name


def test_purge_person_scrubs_display_names_from_derived_json(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, people = _prepare(
        db_session,
        tmp_path,
        name="Имена Wave 12",
        messages=_rich_archive(days=8, chat_id="wave12-names"),
        chat_id="wave12-names",
    )
    target = people["Анна"]
    survivor = people["Борис"]
    finding = PersonFinding(
        id=new_id(),
        corpus_id=corpus.id,
        run_id=new_id(),
        snapshot_id=snapshot_id,
        participant_id=survivor.id,
        about_participant_id=None,
        kind="voice",
        subject_key="about-name",
        payload={"about": target.display_name, "other": "safe"},
        state="shown",
        evidence=None,
        counter=None,
    )
    db_session.add(finding)
    db_session.commit()
    identity = db_session.execute(
        text(
            "SELECT external_id FROM participant_identities "
            "WHERE corpus_id = :cid AND participant_id = :pid"
        ),
        {"cid": corpus.id, "pid": target.id},
    ).first()
    assert identity is not None
    purge_person(db_session, [identity[0]])
    db_session.commit()
    db_session.expire_all()
    leftover = db_session.get(PersonFinding, finding.id)
    assert leftover is not None
    assert leftover.payload == {"about": None, "other": "safe"}


def test_purge_person_keeps_structural_json_enums_named_like_people(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, people = _prepare(
        db_session,
        tmp_path,
        name="Короткие имена Wave 12",
        messages=_rich_archive(days=8, chat_id="wave12-short-names"),
        chat_id="wave12-short-names",
    )
    target = people["Анна"]
    survivor = people["Борис"]
    target.display_name = "ok"
    identity = db_session.execute(
        select(ParticipantIdentity).where(
            ParticipantIdentity.corpus_id == corpus.id,
            ParticipantIdentity.participant_id == target.id,
        )
    ).scalar_one()
    identity.display_name = "ok"
    finding = PersonFinding(
        id=new_id(),
        corpus_id=corpus.id,
        run_id=new_id(),
        snapshot_id=snapshot_id,
        participant_id=survivor.id,
        about_participant_id=None,
        kind="voice",
        subject_key="structural-ok",
        payload={"state": "ok", "act": "asks", "about": "ok"},
        state="shown",
        evidence=None,
        counter=None,
    )
    db_session.add(finding)
    db_session.commit()
    purge_person(db_session, [identity.external_id])
    db_session.commit()
    db_session.expire_all()
    leftover = db_session.get(PersonFinding, finding.id)
    assert leftover is not None
    assert leftover.payload == {"state": "ok", "act": "asks", "about": None}

    target.display_name = "asks"
    identity.display_name = "asks"
    finding.payload = {"state": "ok", "act": "asks", "about": "asks"}
    db_session.commit()
    purge_person(db_session, [identity.external_id])
    db_session.commit()
    db_session.expire_all()
    leftover = db_session.get(PersonFinding, finding.id)
    assert leftover is not None
    assert leftover.payload == {"state": "ok", "act": "asks", "about": None}


def test_privacy_suppression_and_seam_matrix(db_session: Session, tmp_path: Path) -> None:
    corpus, snapshot_id, people = _prepare(
        db_session,
        tmp_path,
        name="Приватность Wave 12",
        messages=_rich_archive(days=12, chat_id="wave12-priv"),
        chat_id="wave12-priv",
    )
    client = _live_client(db_session)
    seeded = _seed_http_stack(client, db_session, corpus, snapshot_id, people)
    params = {"snapshot_id": snapshot_id}
    person = people["Борис"]
    partner = people["Анна"]

    rejected = client.put(
        f"/api/corpora/{corpus.id}/participants/{person.id}/profile-settings",
        json={"profile_off": "yes"},
    )
    assert rejected.status_code == 422, rejected.text

    turned_off = client.put(
        f"/api/corpora/{corpus.id}/participants/{person.id}/profile-settings",
        json={"profile_off": True},
    )
    assert turned_off.status_code == 200, turned_off.text

    profile = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/profile",
        params=params,
    )
    assert profile.status_code == 200
    assert profile.json()["reason"] == "profile_off" or profile.json()["profile_off"] is True
    facts = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/facts",
        params=params,
    )
    assert facts.json()["track_a"]["reason"] == "profile_off"
    stories = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/stories",
        params=params,
    )
    assert stories.json()["reason"] == "profile_off"
    psych = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/psych",
        params=params,
    )
    assert psych.json()["reason"] == "profile_off"
    narrative = client.get(
        f"/api/corpora/{corpus.id}/participants/{person.id}/psych/narrative",
        params=params,
    )
    assert narrative.json().get("reason") == "profile_off"
    finding = db_session.scalar(
        select(PersonFinding).where(
            PersonFinding.corpus_id == corpus.id,
            PersonFinding.participant_id == person.id,
        )
    )
    assert finding is not None
    packet = _ok(
        client.post(
            f"/api/corpora/{corpus.id}/epistemic/challenge-packets",
            json={"snapshot_id": snapshot_id, "claim_id": finding.id},
        )
    )
    suppressed_accept = client.post(
        f"/api/corpora/{corpus.id}/epistemic/challenge-packets/{packet['packet_id']}/reviews",
        json={
            "snapshot_id": snapshot_id,
            "action": "accept",
            "contradictions_viewed": True,
            "competing_considered": True,
            "rationale": "forced view",
        },
    )
    assert suppressed_accept.status_code == 422, suppressed_accept.text
    assert "packet_suppressed" in suppressed_accept.text
    lab_e1 = client.get(
        f"/api/corpora/{corpus.id}/experimental-lab/e1-clinical",
        params={**params, "participant_id": person.id},
    )
    assert lab_e1.status_code == 404, lab_e1.text
    assert "profile_off" in lab_e1.text
    edges = client.get(
        f"/api/corpora/{corpus.id}/multiplex/edges",
        params={**params, "participant_id": person.id},
    )
    assert edges.status_code == 200
    for item in edges.json()["items"]:
        assert item["src_id"] != person.id
        assert item["dst_id"] != person.id
    gloss = client.get(
        f"/api/corpora/{corpus.id}/tone/signs/laugh",
        params={**params, "person": person.id},
    )
    assert gloss.status_code == 200, gloss.text
    person_payload = gloss.json().get("person") or {}
    assert person_payload.get("reason") == "profile_off" or person_payload.get("items") == []

    reserved = db_session.scalar(
        select(PortraitTrial).where(
            PortraitTrial.corpus_id == corpus.id,
            PortraitTrial.snapshot_id == snapshot_id,
            PortraitTrial.state == "reserved",
        )
    )
    if reserved is None:
        reserved = PortraitTrial(
            corpus_id=corpus.id,
            run_id=seeded["run"]["id"],
            snapshot_id=snapshot_id,
            participant_id=partner.id,
            state="reserved",
            with_topics=False,
            candidates={"with_topics": False, "options": []},
        )
        db_session.add(reserved)
        db_session.commit()
    reserved_id = reserved.participant_id
    reserved_profile = client.get(
        f"/api/corpora/{corpus.id}/participants/{reserved_id}/profile",
        params=params,
    )
    assert reserved_profile.json()["reason"] == "reserved"
    reserved_psych = client.get(
        f"/api/corpora/{corpus.id}/participants/{reserved_id}/psych",
        params=params,
    )
    assert reserved_psych.json()["reason"] == "reserved"
    reserved_edges = client.get(
        f"/api/corpora/{corpus.id}/multiplex/role-signatures",
        params={**params, "participant_id": reserved_id},
    )
    assert reserved_edges.json()["items"] == []
    reserved_lab = client.get(
        f"/api/corpora/{corpus.id}/experimental-lab/e4-rankings",
        params=params,
    )
    assert reserved_lab.status_code == 200, reserved_lab.text
    dumped = json.dumps(reserved_lab.json(), ensure_ascii=False)
    assert reserved_id not in dumped

    trials = list(
        db_session.scalars(
            select(PortraitTrial).where(
                PortraitTrial.corpus_id == corpus.id,
                PortraitTrial.snapshot_id == snapshot_id,
                PortraitTrial.run_id == seeded["run"]["id"],
            )
        )
    )
    pending = [row for row in trials if row.state == "reserved"]
    if pending and any(row.with_topics for row in trials) and any(
        not row.with_topics for row in trials
    ):
        for trial in pending:
            raw = trial.candidates if isinstance(trial.candidates, dict) else {}
            options = raw.get("options") or []
            chosen = None
            if options and isinstance(options[0], dict):
                chosen = options[0].get("candidate_id")
            token_map = raw.get("token_map") if isinstance(raw.get("token_map"), dict) else {}
            if chosen is None and token_map:
                chosen = next(iter(token_map))
            if chosen is None:
                continue
            submitted = client.post(
                f"/api/corpora/{corpus.id}/recognition-trials/{trial.id}/submit",
                json={"snapshot_id": snapshot_id, "chosen_id": chosen},
            )
            assert submitted.status_code in {200, 201}, submitted.text
        db_session.expire_all()
        still_reserved = db_session.scalar(
            select(func.count())
            .select_from(PortraitTrial)
            .where(
                PortraitTrial.corpus_id == corpus.id,
                PortraitTrial.snapshot_id == snapshot_id,
                PortraitTrial.state == "reserved",
            )
        )
        if int(still_reserved or 0) == 0:
            revealed = client.get(
                f"/api/corpora/{corpus.id}/participants/{reserved_id}/profile",
                params=params,
            )
            assert revealed.json().get("reason") != "reserved"

    unresolved_count = db_session.scalar(
        select(func.count())
        .select_from(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(Conversation.corpus_id == corpus.id, Message.sender_id.is_(None))
    )
    assert int(unresolved_count or 0) > 0
    deleted = db_session.scalar(
        select(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(Conversation.corpus_id == corpus.id, Message.sender_id.is_(None))
        .order_by(Message.sent_at.asc(), Message.id.asc())
    )
    assert deleted is not None
    assert deleted.sender_id is None
    pin = db_session.scalar(
        select(SnapshotMessageRevision).where(
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            SnapshotMessageRevision.message_id == deleted.id,
        )
    )
    assert pin is not None
    source = client.get(
        f"/api/corpora/{corpus.id}/snapshots/{snapshot_id}/messages/{deleted.id}/source"
    )
    assert source.status_code == 200, source.text
    source_blob = json.dumps(source.json(), ensure_ascii=False)
    assert "Реплика удалённого аккаунта" in source_blob
    for path in (
        f"/api/corpora/{corpus.id}/participants/{people['Алексей'].id}/profile",
        f"/api/corpora/{corpus.id}/participants/{people['Алексей'].id}/psych",
        f"/api/corpora/{corpus.id}/experimental-lab/e4-rankings",
        f"/api/corpora/{corpus.id}/tone/voices",
        f"/api/corpora/{corpus.id}/tone/chills",
    ):
        response = client.get(path, params=params)
        assert response.status_code == 200, response.text
        dumped = json.dumps(response.json(), ensure_ascii=False)
        assert deleted.id not in dumped
        assert "Deleted Account" not in dumped
    cpie_targets = db_session.execute(
        text(
            "SELECT target_participant_id FROM profile_mention_resolutions "
            "WHERE corpus_id = :cid AND snapshot_id = :sid"
        ),
        {"cid": corpus.id, "sid": snapshot_id},
    )
    for (target_id,) in cpie_targets:
        if target_id is None:
            continue
        owner = db_session.get(Participant, target_id)
        assert owner is not None
        assert owner.corpus_id == corpus.id

    for path, query in (
        (f"/api/corpora/{corpus.id}/profile-runs", {**params, "sort": "activity"}),
        (
            f"/api/corpora/{corpus.id}/participants/{people['Алексей'].id}/profile",
            {**params, "rank_by": "hours"},
        ),
        (f"/api/corpora/{corpus.id}/psych/settings", {"sort": "person"}),
        (f"/api/corpora/{corpus.id}/tone/overview", {**params, "sort": "person"}),
        (f"/api/corpora/{corpus.id}/tone/voices", {**params, "rank_by": "person"}),
        (f"/api/corpora/{corpus.id}/tone/overview", {**params, "rank_by": "share"}),
    ):
        ranked = client.get(path, params=query)
        assert ranked.status_code == 422, (path, ranked.text)

    lab_settings = client.get(f"/api/corpora/{corpus.id}/experimental-lab/settings")
    # Lab was enabled during seed; disable and re-check V-EL-5 from a fresh corpus below.

    overview = client.get(f"/api/corpora/{corpus.id}/tone/overview", params=params)
    assert overview.status_code == 200
    overview_blob = json.dumps(overview.json(), ensure_ascii=False).casefold()
    assert overview.json()["message_badges"] == []
    assert overview.json()["form01"]["badge"] is None
    for key in BANNED_TONE_KEYS:
        assert f'"{key}"' not in overview_blob
    built_dynamics = client.post(
        f"/api/corpora/{corpus.id}/experimental-dynamics",
        json={"snapshot_id": snapshot_id},
    )
    assert built_dynamics.status_code == 201, built_dynamics.text
    dynamics = client.get(
        f"/api/corpora/{corpus.id}/experimental-dynamics",
        params=params,
    )
    assert dynamics.status_code == 200, dynamics.text
    dynamics_blob = json.dumps(dynamics.json(), ensure_ascii=False)
    assert "lexicon_affect_retired" in dynamics_blob or "retired" in dynamics_blob.casefold()
    del lab_settings


def test_v_el_5_lab_gate_and_derived_wipe(db_session: Session, tmp_path: Path) -> None:
    corpus, snapshot_id, people = _prepare(
        db_session,
        tmp_path,
        name="Лаборатория Wave 12",
        messages=_rich_archive(days=8, chat_id="wave12-lab"),
        chat_id="wave12-lab",
    )
    client = _live_client(db_session)
    params = {"snapshot_id": snapshot_id, "participant_id": people["Алексей"].id}
    probe = client.get(f"/api/corpora/{corpus.id}/experimental-lab/settings")
    assert probe.status_code == 200
    assert probe.json()["lab_enabled"] is False
    for method, suffix in LAB_OFF_ROUTES:
        path = f"/api/corpora/{corpus.id}/experimental-lab{suffix}"
        if method == "GET":
            response = client.get(path, params=params)
        elif method == "DELETE":
            response = client.delete(path, params={"snapshot_id": snapshot_id})
        else:
            response = client.post(path, json={"snapshot_id": snapshot_id})
        if method == "DELETE" and suffix == "/derived":
            assert response.status_code == 200, suffix
            continue
        assert response.status_code == 404, suffix
    partial = _lab_enable_body()
    partial["consent_box_isolated_from_portraits"] = False
    refused = client.put(
        f"/api/corpora/{corpus.id}/experimental-lab/settings",
        json=partial,
    )
    assert refused.status_code == 422, refused.text
    enabled = client.put(
        f"/api/corpora/{corpus.id}/experimental-lab/settings",
        json=_lab_enable_body(),
    )
    assert enabled.status_code == 200, enabled.text
    assert enabled.json()["lab_enabled"] is True
    ran = client.post(
        f"/api/corpora/{corpus.id}/experimental-lab/runs",
        json={"snapshot_id": snapshot_id},
    )
    assert ran.status_code == 200, ran.text
    before = _count_corpus(db_session, "lab_message_facts", corpus.id)
    assert before >= 1
    disabled = client.put(
        f"/api/corpora/{corpus.id}/experimental-lab/settings",
        json={"lab_enabled": False},
    )
    assert disabled.status_code == 200
    hidden = client.get(
        f"/api/corpora/{corpus.id}/experimental-lab/e1-clinical",
        params=params,
    )
    assert hidden.status_code == 404
    assert _count_corpus(db_session, "lab_message_facts", corpus.id) == before
    reenabled = client.put(
        f"/api/corpora/{corpus.id}/experimental-lab/settings",
        json=_lab_enable_body(),
    )
    assert reenabled.status_code == 200
    wiped = client.delete(
        f"/api/corpora/{corpus.id}/experimental-lab/derived",
        params={"snapshot_id": snapshot_id},
    )
    assert wiped.status_code == 200, wiped.text
    assert _count_corpus(db_session, "lab_message_facts", corpus.id) == 0


def test_null_archive_falsification_and_unread_census(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, people = _prepare(
        db_session,
        tmp_path,
        name="Нулевой архив",
        messages=_null_archive(days=12),
        chat_id="wave12-null",
    )
    client = _live_client(db_session)
    params = {"snapshot_id": snapshot_id}
    _ok(
        client.post(
            f"/api/corpora/{corpus.id}/tone/facts/build",
            json={"snapshot_id": snapshot_id},
        )
    )
    run = _ok(
        client.post(f"/api/corpora/{corpus.id}/profile-runs", json={"snapshot_id": snapshot_id})
    )
    _ok(
        client.post(
            f"/api/corpora/{corpus.id}/profile-runs/{run['id']}/f2",
            json={"generate_trials": False, "with_topics": False},
        )
    )
    shown = list(
        db_session.scalars(
            select(PersonFinding).where(
                PersonFinding.corpus_id == corpus.id,
                PersonFinding.snapshot_id == snapshot_id,
                PersonFinding.kind == "if_then",
                PersonFinding.state == "shown",
            )
        )
    )
    assert shown == []
    change = client.get(
        f"/api/corpora/{corpus.id}/tone/change",
        params={
            **params,
            "cue_name": "laugh",
            "before_start": BASE.isoformat(),
            "before_end": (BASE + timedelta(days=6)).isoformat(),
            "after_start": (BASE + timedelta(days=6)).isoformat(),
            "after_end": (BASE + timedelta(days=13)).isoformat(),
        },
    )
    assert change.status_code == 200, change.text
    bounds = change.json().get("manski_bounds") or {}
    if change.json().get("status") != "unavailable":
        assert bounds.get("crosses_zero") is True
        total = change.json().get("total_diff")
        if isinstance(total, (int, float)):
            assert abs(float(total)) < 0.15
    census = _ok(
        client.post(
            f"/api/corpora/{corpus.id}/tone/census/sets",
            json={
                "snapshot_id": snapshot_id,
                "name": "unread",
                "target_size": 6,
                "seed": "null-census",
            },
        )
    )
    shares = client.get(
        f"/api/corpora/{corpus.id}/tone/census/shares",
        params={
            **params,
            "annotation_set_id": census["annotation_set_id"],
        },
    )
    assert shares.status_code == 200, shares.text
    share = shares.json()["share"]
    assert share["primary_median"] is None
    assert share["manski_upper"] == 1.0
    unread = form03_prevalence(
        {
            "act": {"N": 10, "n": 0, "a": 0, "b": 0, "u": 0},
            "sharp": {"N": 10, "n": 0, "a": 0, "b": 0, "u": 0},
            "play": {"N": 0, "n": 0, "a": 0, "b": 0, "u": 0},
            "none": {"N": 0, "n": 0, "a": 0, "b": 0, "u": 0},
        },
        seed="wave12-unread",
    )
    assert unread["primary_median"] is None
    assert unread["manski_upper"] == 1.0
    del people


def test_unicode_nfc_ye_yo_invariance(db_session: Session, tmp_path: Path) -> None:
    corpus, snapshot_id, _people_map = _prepare(
        db_session,
        tmp_path,
        name="Юникод",
        messages=_unicode_archive(),
        chat_id="wave12-unicode",
    )
    client = _live_client(db_session)
    _ok(
        client.post(
            f"/api/corpora/{corpus.id}/tone/facts/build",
            json={"snapshot_id": snapshot_id},
        )
    )
    _ok(client.post(f"/api/corpora/{corpus.id}/profile-runs", json={"snapshot_id": snapshot_id}))
    _ok(
        client.post(
            f"/api/corpora/{corpus.id}/profile-fact-runs",
            json={"snapshot_id": snapshot_id},
        )
    )
    _ok(client.post(f"/api/corpora/{corpus.id}/culture/runs", json={"snapshot_id": snapshot_id}))
    tone_texts = [
        row[0]
        for row in db_session.execute(
            text(
                "SELECT message_revisions.text FROM snapshot_tone_facts "
                "JOIN snapshot_message_revisions ON "
                "snapshot_message_revisions.snapshot_id = snapshot_tone_facts.snapshot_id "
                "AND snapshot_message_revisions.message_id = snapshot_tone_facts.message_id "
                "JOIN message_revisions ON message_revisions.id = "
                "snapshot_message_revisions.revision_id "
                "WHERE snapshot_tone_facts.corpus_id = :cid"
            ),
            {"cid": corpus.id},
        )
    ]
    joined = "\n".join(tone_texts)
    assert "елка" in joined
    assert "ёлка" in joined
    tokens = [
        token.text.casefold()
        for text_value in tone_texts
        for token in split_tokens(text_value)
        if token.kind == "word"
    ]
    assert "елка" in tokens
    assert "ёлка" in tokens
    assert lemma_key("елка") != lemma_key("ёлка")
    fact_norms = [
        str(row[0]).casefold()
        for row in db_session.execute(
            text(
                "SELECT thing_norm FROM profile_self_fact_claims WHERE corpus_id = :cid"
            ),
            {"cid": corpus.id},
        )
    ]
    assert "елка" in fact_norms
    assert "ёлка" in fact_norms
    lineage_keys = [
        str(row[0])
        for row in db_session.execute(
            text(
                "SELECT phrase_key FROM culture_phrase_lineages WHERE corpus_id = :cid"
            ),
            {"cid": corpus.id},
        )
    ]
    assert "елка" in lineage_keys
    assert "ёлка" in lineage_keys


def test_cross_corpus_and_snapshot_isolation(db_session: Session, tmp_path: Path) -> None:
    first, snap_a, people_a = _prepare(
        db_session,
        tmp_path,
        name="Корпус A",
        messages=_rich_archive(days=6, chat_id="wave12-c1"),
        chat_id="wave12-c1",
    )
    second, snap_b, people_b = _prepare(
        db_session,
        tmp_path,
        name="Корпус B",
        messages=_rich_archive(days=6, chat_id="wave12-c2"),
        chat_id="wave12-c2",
    )
    snap_a2 = _import_json(
        db_session,
        tmp_path,
        first,
        _rich_archive(days=4, chat_id="wave12-c1-s2"),
        chat_id="wave12-c1-s2",
    )
    client = _live_client(db_session)
    _ok(client.post(f"/api/corpora/{first.id}/tone/facts/build", json={"snapshot_id": snap_a}))
    _ok(client.post(f"/api/corpora/{first.id}/profile-runs", json={"snapshot_id": snap_a}))
    foreign_calls = (
        client.get(
            f"/api/corpora/{first.id}/tone/overview",
            params={"snapshot_id": snap_b},
        ),
        client.post(
            f"/api/corpora/{first.id}/profile-runs",
            json={"snapshot_id": snap_b},
        ),
        client.get(
            f"/api/corpora/{first.id}/participants/{people_b['Анна'].id}/profile",
            params={"snapshot_id": snap_a},
        ),
        client.get(
            f"/api/corpora/{first.id}/participants/{people_a['Анна'].id}/psych",
            params={"snapshot_id": snap_b},
        ),
        client.get(
            f"/api/corpora/{first.id}/culture/lineages",
            params={"snapshot_id": snap_b},
        ),
        client.get(
            f"/api/corpora/{first.id}/multiplex/edges",
            params={"snapshot_id": snap_b},
        ),
        client.get("/api/corpora/missing-corpus/experimental-lab/settings"),
        client.post(
            f"/api/corpora/{first.id}/epistemic/challenge-packets",
            json={"snapshot_id": snap_b, "claim_id": "missing-claim"},
        ),
        client.get(
            f"/api/corpora/{first.id}/experimental-lab/e1-clinical",
            params={"snapshot_id": snap_b, "participant_id": people_a["Анна"].id},
        ),
    )
    for response in foreign_calls:
        assert response.status_code == 404, response.text
    s2_profile = client.get(
        f"/api/corpora/{first.id}/participants/{people_a['Анна'].id}/profile",
        params={"snapshot_id": snap_a2},
    )
    assert s2_profile.status_code == 404, s2_profile.text
    missing = client.get(
        "/api/corpora/missing-corpus/tone/overview",
        params={"snapshot_id": snap_a},
    )
    assert missing.status_code == 404


def test_mcp_privacy_catalog_and_local_only_lanes(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, snapshot_id, people = _prepare(
        db_session,
        tmp_path,
        name="MCP Wave 12",
        messages=_rich_archive(days=4, chat_id="wave12-mcp"),
        chat_id="wave12-mcp",
    )
    client = _live_client(db_session)
    _ok(
        client.post(
            f"/api/corpora/{corpus.id}/tone/facts/build",
            json={"snapshot_id": snapshot_id},
        )
    )
    toolbox = ObservatoryToolbox(
        db_session, corpus.id, snapshot_id=snapshot_id, profile=ModelProfile.S_TIGHT
    )
    names = {item["name"] for item in toolbox.list_tool_definitions()}
    assert "inspect_community_tone" in names
    refused = toolbox.call_tool(
        "inspect_community_tone",
        {"snapshot_id": snapshot_id, "person": people["Анна"].display_name},
    )
    assert refused.is_error is True
    assert refused.data.get("refusal") == "mcp_person_scope_forbidden"
    status = client.get(
        f"/api/corpora/{corpus.id}/tone/compute/status",
        params={"snapshot_id": snapshot_id},
    )
    assert status.status_code == 200
    assert status.json()["model_lane"]["enabled"] is False
    assert status.json()["model_lane"]["default_off"] is True
    off = client.post(
        f"/api/corpora/{corpus.id}/tone/model-lane/run",
        json={"snapshot_id": snapshot_id, "own_07_enabled": False},
    )
    assert off.status_code == 409, off.text
    remote = client.post(
        f"/api/corpora/{corpus.id}/tone/model-lane/run",
        json={
            "snapshot_id": snapshot_id,
            "own_07_enabled": True,
            "endpoint": "http://example.com:11434",
        },
    )
    assert remote.status_code == 422, remote.text
    with pytest.raises(ValueError):
        assert_loopback_endpoint("http://8.8.8.8:11434")
    psych = client.get(f"/api/corpora/{corpus.id}/psych/settings")
    assert psych.status_code == 200
    assert psych.json()["llm_act_coding_on"] is False
    visibility = client.get(f"/api/corpora/{corpus.id}/visibility-policy")
    assert visibility.status_code == 200
    assert visibility.json()["local_schema_extract"] is False
    settings = client.get(
        f"/api/corpora/{corpus.id}/participants/{people['Анна'].id}/profile-settings"
    )
    assert settings.status_code == 200
    assert settings.json()["local_portrait_llm"] is False
    cpie = client.post(
        f"/api/corpora/{corpus.id}/cpie/runs",
        json={"snapshot_id": snapshot_id},
    )
    assert cpie.status_code == 201, cpie.text
    assert cpie.json().get("llm_reranker") in {None, "offline"}


def _postgres_url() -> str:
    url = os.environ.get("HETAIRA_POSTGRES_TEST_URL")
    if not url:
        pytest.skip("HETAIRA_POSTGRES_TEST_URL is not configured")
    return url


def _alembic(database_url: str, command: str, revision: str) -> None:
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "-c",
            str(ALEMBIC_CONFIG),
            command,
            revision,
        ],
        cwd=ROOT,
        env={**os.environ, "PROMETHEUS_DATABASE_URL": database_url},
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr


def _admin_url(database_url: str) -> str:
    parsed = make_url(database_url)
    return parsed.set(database="postgres").render_as_string(hide_password=False)


def _replace_db_name(database_url: str, name: str) -> str:
    parsed = urlparse(database_url)
    return urlunparse(parsed._replace(path=f"/{name}"))


def _engine_counts(session: Session, corpus_id: str, snapshot_id: str) -> dict[str, int]:
    build_tone_facts(session, corpus_id, snapshot_id)
    community_reaction_cards(session, corpus_id, snapshot_id)
    run_profile_f1(session, corpus_id, snapshot_id)
    run_person_resolve(session, corpus_id, snapshot_id)
    run_culture_memory(session, corpus_id, snapshot_id)
    finding = session.scalar(
        select(PersonFinding).where(
            PersonFinding.corpus_id == corpus_id,
            PersonFinding.snapshot_id == snapshot_id,
        )
    )
    assert finding is not None
    build_challenge_packet(session, corpus_id, snapshot_id, finding.id)
    session.commit()
    counts = {
        "tone": _count_corpus(session, "snapshot_tone_facts", corpus_id),
        "profiles": _count_corpus(session, "person_measures", corpus_id),
        "cpie": _count_corpus(session, "profile_mention_resolutions", corpus_id),
        "culture": _count_corpus(session, "culture_phrase_lineages", corpus_id)
        + _count_corpus(session, "culture_lore_moments", corpus_id),
        "packets": _count_corpus(session, "claim_challenge_packets", corpus_id),
    }
    CorpusSliceService(session).delete_corpus(corpus_id, confirm=True)
    counts["after_delete_tone"] = _count_corpus(session, "snapshot_tone_facts", corpus_id)
    return counts


@pytest.mark.skipif(
    not os.getenv("HETAIRA_POSTGRES_TEST_URL"),
    reason="HETAIRA_POSTGRES_TEST_URL is not configured",
)
def test_postgres18_wave12_engine_parity(tmp_path: Path) -> None:
    source_url = _postgres_url()
    db_name = "hetaira_wave12a_vgates"
    admin = create_engine(_admin_url(source_url), isolation_level="AUTOCOMMIT")
    pg_url = _replace_db_name(source_url, db_name)
    sqlite_engine = create_configured_engine(f"sqlite:///{tmp_path / 'parity.db'}")
    Base.metadata.create_all(sqlite_engine)
    sqlite_factory = sessionmaker(bind=sqlite_engine, expire_on_commit=False)
    try:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)'))
            conn.execute(text(f'CREATE DATABASE "{db_name}"'))
        _alembic(pg_url, "upgrade", "head")
        pg_engine = create_configured_engine(pg_url)
        pg_factory = sessionmaker(bind=pg_engine, expire_on_commit=False)
        messages = _rich_archive(days=6, chat_id="wave12-pg")
        with sqlite_factory() as sqlite_session, pg_factory() as pg_session:
            sqlite_corpus = Corpus(name="SQLite parity", language="ru")
            pg_corpus = Corpus(name="PG parity", language="ru")
            sqlite_session.add(sqlite_corpus)
            pg_session.add(pg_corpus)
            sqlite_session.commit()
            pg_session.commit()
            sqlite_snap = _import_json(
                sqlite_session,
                tmp_path,
                sqlite_corpus,
                messages,
                chat_id="wave12-sqlite-parity",
            )
            pg_snap = _import_json(
                pg_session,
                tmp_path,
                pg_corpus,
                messages,
                chat_id="wave12-pg-parity",
            )
            sqlite_counts = _engine_counts(sqlite_session, sqlite_corpus.id, sqlite_snap)
            pg_counts = _engine_counts(pg_session, pg_corpus.id, pg_snap)
        assert sqlite_counts["tone"] == pg_counts["tone"]
        assert sqlite_counts["tone"] >= 1
        assert sqlite_counts["profiles"] == pg_counts["profiles"]
        assert sqlite_counts["cpie"] == pg_counts["cpie"]
        assert sqlite_counts["after_delete_tone"] == 0
        assert pg_counts["after_delete_tone"] == 0
        inspector = inspect(pg_engine)
        assert inspector.has_table("snapshot_tone_facts")
        pg_engine.dispose()
    finally:
        sqlite_engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)'))
        admin.dispose()
