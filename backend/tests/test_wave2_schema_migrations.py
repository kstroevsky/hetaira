"""Wave 2 schema: linear Alembic head, ORM alignment, delete_corpus, purge_person."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Boolean, Integer, create_engine, func, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from prometheus_observatory.database import Base, create_configured_engine
from prometheus_observatory.models import (
    IMMUTABLE_MODELS,
    ChatDictionaryEntry,
    Conversation,
    Corpus,
    CorpusSnapshot,
    Message,
    MessageRevision,
    Participant,
    ParticipantIdentity,
    PersonMessageFact,
    ProfilePeerFactClaim,
    ProfileSelfFactClaim,
    ReactionGlossEntry,
    SnapshotMessageRevision,
)
from prometheus_observatory.person_removal import purge_person
from prometheus_observatory.slicing import CorpusSliceService

ROOT = Path(__file__).parents[2]
ALEMBIC_CONFIG = ROOT / "backend" / "alembic.ini"
WAVE1_HEAD = "a4b5c6d7e8f9"
WAVE2_HEAD = "e5f6a7b8c9d2"
NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)

WAVE2_TABLES = (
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

PERSON_TABLES = (
    "person_measures",
    "person_findings",
    "person_profile_settings",
    "person_corrections",
    "portrait_trials",
    "chat_dictionary_entries",
    "reaction_gloss_entries",
    "profile_self_fact_claims",
    "profile_peer_fact_claims",
    "profile_fact_reconciliation_links",
    "profile_alias_bindings",
    "profile_community_attributes",
    "person_consents",
    "trait_results",
    "psych_day_observables",
    "psych_density_params",
    "psych_caps_signatures",
    "psych_ipc_person",
    "psych_ipc_pair",
    "psych_discourse_hits",
    "psych_discourse_counts",
    "psych_pair_measures",
    "psych_llm_act_codes",
    "psych_tier2_lenses",
    "psych_lore_tags",
    "psych_questionnaires",
    "lab_clinical_windows",
    "lab_cognitive_indicators",
    "lab_sensitivity_rows",
    "lab_rank_estimates",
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
    "culture_phrase_lineages",
    "lab_csd_windows",
    "lab_bt_scores",
    "lab_archetype_weights",
    "claim_challenge_packets",
    "claim_challenge_reviews",
)

CENSUS_TABLES = (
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
)


def _alembic(database_url: str, command: str, revision: str) -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(ALEMBIC_CONFIG), command, revision],
        cwd=ROOT,
        env={**os.environ, "PROMETHEUS_DATABASE_URL": database_url},
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr


def _heads() -> list[str]:
    script = ScriptDirectory.from_config(Config(str(ALEMBIC_CONFIG)))
    return list(script.get_heads())


def _session(tmp_path: Path) -> Session:
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'wave2.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory()


def _seed_archive(session: Session, label: str) -> dict[str, str]:
    corpus = Corpus(name=f"Корпус {label}", language="ru")
    session.add(corpus)
    session.flush()
    snapshot = CorpusSnapshot(
        corpus_id=corpus.id,
        source_hash="a" * 64,
        manifest_hash="b" * 64,
        message_count=2,
        label="initial",
    )
    session.add(snapshot)
    session.flush()
    conversation = Conversation(
        corpus_id=corpus.id,
        platform="telegram",
        source_namespace="telegram",
        external_id=f"chat-{label}",
        title=f"Чат {label}",
    )
    session.add(conversation)
    session.flush()
    people = []
    for idx, name in enumerate(("А", "Б"), start=1):
        person = Participant(corpus_id=corpus.id, display_name=name, pseudonym=f"{label}-{idx}")
        session.add(person)
        session.flush()
        session.add(
            ParticipantIdentity(
                corpus_id=corpus.id,
                participant_id=person.id,
                platform="telegram",
                source_namespace="telegram",
                external_id=f"user-{label}-{idx}",
                display_name=name,
            )
        )
        people.append(person)
    messages = []
    revisions = []
    for idx, person in enumerate(people, start=1):
        message = Message(
            conversation_id=conversation.id,
            external_id=str(idx),
            sender_id=person.id,
            sent_at=NOW,
            source_local_timestamp="2026-06-01T12:00:00",
            resolved_timestamp=NOW,
        )
        session.add(message)
        session.flush()
        revision = MessageRevision(
            message_id=message.id,
            text=f"текст {label} {idx}",
            text_hash=f"{idx}" * 64,
        )
        session.add(revision)
        session.flush()
        session.add(
            SnapshotMessageRevision(
                snapshot_id=snapshot.id,
                message_id=message.id,
                revision_id=revision.id,
            )
        )
        messages.append(message)
        revisions.append(revision)
    session.flush()
    return {
        "corpus_id": corpus.id,
        "snapshot_id": snapshot.id,
        "conversation_id": conversation.id,
        "participant_a": people[0].id,
        "participant_b": people[1].id,
        "external_a": f"user-{label}-1",
        "message_a": messages[0].id,
        "message_b": messages[1].id,
        "revision_a": revisions[0].id,
        "revision_b": revisions[1].id,
        "talk_id": messages[0].id,
    }


def _value_for(column: Any, ctx: dict[str, str], table: str, person_key: str) -> Any:
    name = column.name
    other = "participant_b" if person_key == "participant_a" else "participant_a"
    mapping = {
        "corpus_id": ctx["corpus_id"],
        "snapshot_id": ctx["snapshot_id"],
        "conversation_id": ctx["conversation_id"],
        "participant_id": ctx[person_key],
        "speaker_id": ctx[person_key],
        "target_id": ctx[person_key] if table == "profile_self_fact_claims" else ctx[other],
        "about_participant_id": ctx[other],
        "partner_id": ctx[other],
        "src_id": ctx[person_key],
        "dst_id": ctx[other],
        "participant_a_id": ctx[person_key],
        "participant_b_id": ctx[other],
        "proposed_participant_id": ctx[person_key],
        "target_participant_id": ctx[other],
        "decided_target_id": ctx[other],
        "origin_participant_id": ctx[person_key],
        "candidate_id": ctx[person_key],
        "message_id": ctx["message_a"] if person_key == "participant_a" else ctx["message_b"],
        "next_message_id": ctx["message_b"] if person_key == "participant_a" else ctx["message_a"],
        "first_message_id": ctx["message_a"],
        "origin_message_id": ctx["message_a"],
        "revision_id": ctx["revision_a"] if person_key == "participant_a" else ctx["revision_b"],
        "origin_revision_id": ctx["revision_a"],
        "talk_id": ctx["talk_id"] if person_key == "participant_a" else ctx["message_b"],
        "run_id": ctx[f"run_{person_key}"],
        "consent_id": ctx[f"consent_{person_key}"],
        "event_id": ctx[f"event_{person_key}"],
        "packet_id": ctx[f"packet_{person_key}"],
        "claim_id": ctx[f"claim_{person_key}"],
        "profile_run_id": ctx[f"run_{person_key}"],
        "window_id": ctx[f"run_{person_key}"],
        "last_message_id": ctx["message_a"],
        "nil_cluster_id": None,
    }
    if name in mapping:
        return mapping[name]
    if name == "id":
        return ctx[f"id_{table}_{person_key}"]
    if isinstance(column.type, Boolean) or column.type.__class__.__name__ == "Boolean":
        return False
    if isinstance(column.type, Integer) or column.type.__class__.__name__ in {
        "Integer",
        "BigInteger",
    }:
        return 1
    type_name = column.type.__class__.__name__
    if type_name in {"Float", "REAL", "DOUBLE_PRECISION"}:
        return 0.5
    if type_name == "JSON":
        return {}
    if type_name in {"DateTime", "DATETIME", "TIMESTAMP"}:
        return NOW
    if name == "status":
        return "done" if table in {"compute_watermarks", "llm_job_queue"} else "active"
    if name == "lane":
        return "tone_facts"
    if name == "hardware_tier":
        return "cpu_only"
    if name == "claim_table":
        return "self" if table == "profile_fact_reviews" else "person_findings"
    if name == "sign_key":
        return f"знак-{person_key}"
    if name == "surface_nfc":
        return f"имя-{person_key}"
    if name == "phrase_key":
        return f"фраза-{person_key}"
    if name == "lemma":
        return f"лемма-{person_key}"
    if name == "topic_key":
        return f"тема-{person_key}"
    if (
        name.endswith("_id")
        or name.endswith("_key")
        or name
        in {
            "state",
            "kind",
            "measure",
            "period",
            "domain",
            "slot",
            "thing_norm",
            "modality",
            "polarity",
            "rule",
            "rules_version",
            "config_hash",
            "purpose",
            "text_version",
            "given_via",
            "instrument",
            "family_id",
            "act_id",
            "situation_kind",
            "situation_key",
            "scheme",
            "label",
            "source",
            "lens",
            "system",
            "tag",
            "attribution",
            "register",
            "indicator_key",
            "condition_kind",
            "condition_key",
            "shift_key",
            "signal_key",
            "archetype_key",
            "board_key",
            "mention_kind",
            "decision",
            "method",
            "miner",
            "nil_kind",
            "label_nfc",
            "candidate_kind",
            "network_kind",
            "from_node",
            "to_node",
            "loop_hash",
            "trigger_kind",
            "family",
            "construct_key",
            "stream_a",
            "stream_b",
            "stream_c",
            "quadrant",
            "layer",
            "signature_key",
            "behaviour_key",
            "state_lifecycle",
            "action",
            "cue_version",
            "codebook_version",
            "cue_class",
            "before_class",
            "after_class",
            "sign_kind",
            "place",
            "sign_version",
            "voice_kind",
            "voice_basis",
            "frame_code",
            "frame_basis",
            "archetype",
            "period_a",
            "period_b",
            "gloss",
            "note",
            "actor",
            "reason",
            "made_by",
            "subject_key",
            "lexicon_version",
            "sha256",
            "model_id",
            "prompt_hash",
            "llm_model_id",
            "error_code",
            "time_slice",
        }
    ):
        width = getattr(column.type, "length", None) or 40
        token = f"{name[:8]}-{person_key[-1]}"
        return token[:width]
    width = getattr(column.type, "length", None)
    if width:
        return "x" * min(width, 8)
    return "x"


CORPUS_SINGLETONS = {
    "corpus_visibility_policy",
    "psych_settings",
    "experimental_lab_settings",
}


def _insert_wave2_rows(
    session: Session, ctx: dict[str, str], person_key: str, *, skip_singletons: bool = False
) -> None:
    ctx[f"run_{person_key}"] = f"run-{ctx['corpus_id'][:8]}-{person_key[-1]}"
    ctx[f"consent_{person_key}"] = f"cns-{ctx['corpus_id'][:8]}-{person_key[-1]}"
    ctx[f"event_{person_key}"] = f"evt-{ctx['corpus_id'][:8]}-{person_key[-1]}"
    ctx[f"packet_{person_key}"] = f"pkt-{ctx['corpus_id'][:8]}-{person_key[-1]}"
    ctx[f"claim_{person_key}"] = f"clm-{ctx['corpus_id'][:8]}-{person_key[-1]}"
    for table_name in WAVE2_TABLES:
        ctx[f"id_{table_name}_{person_key}"] = (
            f"{table_name[:10]}-{ctx['corpus_id'][:6]}-{person_key[-1]}"
        )[:36]
    # Stable ids required by later FKs.
    ctx[f"id_person_consents_{person_key}"] = ctx[f"consent_{person_key}"]
    ctx[f"id_culture_norm_events_{person_key}"] = ctx[f"event_{person_key}"]
    ctx[f"id_claim_challenge_packets_{person_key}"] = ctx[f"packet_{person_key}"]
    ctx[f"id_profile_self_fact_claims_{person_key}"] = ctx[f"claim_{person_key}"]

    for table in Base.metadata.sorted_tables:
        if table.name not in WAVE2_TABLES:
            continue
        if skip_singletons and table.name in CORPUS_SINGLETONS:
            continue
        payload: dict[str, Any] = {}
        for column in table.columns:
            if column.nullable and column.name not in {
                "participant_id",
                "speaker_id",
                "target_id",
                "partner_id",
                "origin_participant_id",
            }:
                if column.name in {
                    "about_participant_id",
                    "target_participant_id",
                    "proposed_participant_id",
                    "decided_target_id",
                    "candidate_id",
                }:
                    payload[column.name] = _value_for(column, ctx, table.name, person_key)
                continue
            payload[column.name] = _value_for(column, ctx, table.name, person_key)
        if table.name in {"chat_dictionary_entries", "reaction_gloss_entries"}:
            payload["participant_id"] = ctx[person_key]
            payload["status"] = "active"
        if table.name == "profile_peer_fact_claims":
            payload["speaker_id"] = ctx[person_key]
            payload["target_id"] = ctx[
                "participant_b" if person_key == "participant_a" else "participant_a"
            ]
        if table.name == "claim_challenge_packets":
            payload["participant_id"] = ctx[person_key]
            payload["claim_id"] = ctx[f"claim_{person_key}"]
        session.execute(table.insert().values(**payload))
    session.flush()


def _count(session: Session, table_name: str, corpus_id: str) -> int:
    table = Base.metadata.tables[table_name]
    if "corpus_id" in table.c:
        return int(
            session.scalar(
                select(func.count()).select_from(table).where(table.c.corpus_id == corpus_id)
            )
            or 0
        )
    return int(session.scalar(select(func.count()).select_from(table)) or 0)


def test_alembic_has_single_wave2_head() -> None:
    assert _heads() == [WAVE2_HEAD]


def test_sqlite_upgrade_downgrade_reupgrade(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'wave2-mig.db'}"
    _alembic(url, "upgrade", "head")
    engine = create_engine(url)
    inspector = inspect(engine)
    for name in WAVE2_TABLES:
        assert inspector.has_table(name), name
    engine.dispose()
    _alembic(url, "downgrade", WAVE1_HEAD)
    engine = create_engine(url)
    inspector = inspect(engine)
    for name in WAVE2_TABLES:
        assert not inspector.has_table(name), name
    engine.dispose()
    _alembic(url, "upgrade", "head")
    engine = create_engine(url)
    inspector = inspect(engine)
    for name in WAVE2_TABLES:
        assert inspector.has_table(name), name
    engine.dispose()


def test_orm_metadata_matches_new_tables(tmp_path: Path) -> None:
    session = _session(tmp_path)
    inspector = inspect(session.get_bind())
    for name in WAVE2_TABLES:
        assert name in Base.metadata.tables
        orm_cols = set(Base.metadata.tables[name].c.keys())
        db_cols = {col["name"] for col in inspector.get_columns(name)}
        assert orm_cols == db_cols, name
        pk = inspect(Base.metadata.tables[name]).primary_key
        assert pk.columns, name
        fks = inspector.get_foreign_keys(name)
        corpus_fks = [fk for fk in fks if fk["constrained_columns"] == ["corpus_id"]]
        assert corpus_fks, name
        assert corpus_fks[0]["referred_table"] == "corpora"
    session.close()


def test_new_tables_are_not_immutable(tmp_path: Path) -> None:
    immutable_tables = {model.__tablename__ for model in IMMUTABLE_MODELS}
    for name in WAVE2_TABLES:
        assert name not in immutable_tables
    session = _session(tmp_path)
    ctx = _seed_archive(session, "imm")
    session.add(
        PersonMessageFact(
            snapshot_id=ctx["snapshot_id"],
            message_id=ctx["message_a"],
            corpus_id=ctx["corpus_id"],
            revision_id=ctx["revision_a"],
            rules_version="r1",
            day=1,
            own_words=3,
            forwarded=False,
            kinds=0,
            talk_id=ctx["talk_id"],
        )
    )
    session.commit()
    row = session.get(PersonMessageFact, (ctx["snapshot_id"], ctx["message_a"]))
    assert row is not None
    row.own_words = 4
    session.commit()
    session.delete(row)
    session.commit()
    session.close()


def test_check_and_partial_unique_constraints(tmp_path: Path) -> None:
    session = _session(tmp_path)
    ctx = _seed_archive(session, "chk")
    session.commit()
    session.add(
        ProfileSelfFactClaim(
            corpus_id=ctx["corpus_id"],
            run_id="run-self",
            snapshot_id=ctx["snapshot_id"],
            speaker_id=ctx["participant_a"],
            target_id=ctx["participant_b"],
            message_id=ctx["message_a"],
            revision_id=ctx["revision_a"],
            span_start=0,
            span_end=2,
            domain="work",
            slot="job",
            thing_norm="роль",
            modality="assert",
            polarity="pos",
            observed_at=NOW,
            state="stated",
            rule="self",
            rules_version="r1",
        )
    )
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()
    session.add(
        ProfilePeerFactClaim(
            corpus_id=ctx["corpus_id"],
            run_id="run-peer",
            snapshot_id=ctx["snapshot_id"],
            speaker_id=ctx["participant_a"],
            target_id=ctx["participant_a"],
            message_id=ctx["message_a"],
            revision_id=ctx["revision_a"],
            span_start=0,
            span_end=2,
            resolution_method="exact",
            resolution_confidence=1.0,
            domain="work",
            slot="job",
            thing_norm="роль",
            modality="assert",
            polarity="pos",
            observed_at=NOW,
            state="stated",
            rule="peer",
            rules_version="r1",
        )
    )
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()
    session.add(
        ChatDictionaryEntry(
            corpus_id=ctx["corpus_id"],
            sign_key="ага",
            gloss="согласие",
            evidence=[],
            status="active",
        )
    )
    session.commit()
    session.add(
        ChatDictionaryEntry(
            corpus_id=ctx["corpus_id"],
            sign_key="ага",
            gloss="ещё раз",
            evidence=[],
            status="active",
        )
    )
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()
    session.add(
        ReactionGlossEntry(
            corpus_id=ctx["corpus_id"],
            sign_key="👍",
            gloss="поддержка",
            ironic_flag=False,
            evidence=[],
            status="active",
        )
    )
    session.commit()
    session.add(
        ReactionGlossEntry(
            corpus_id=ctx["corpus_id"],
            sign_key="👍",
            gloss="ирония",
            ironic_flag=True,
            evidence=[],
            status="active",
        )
    )
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()
    session.close()


def test_delete_corpus_clears_every_new_table(tmp_path: Path) -> None:
    session = _session(tmp_path)
    first = _seed_archive(session, "del-a")
    second = _seed_archive(session, "del-b")
    _insert_wave2_rows(session, first, "participant_a")
    _insert_wave2_rows(session, second, "participant_a")
    session.commit()
    for name in WAVE2_TABLES:
        assert _count(session, name, first["corpus_id"]) >= 1, name
        assert _count(session, name, second["corpus_id"]) >= 1, name
    CorpusSliceService(session).delete_corpus(first["corpus_id"], confirm=True)
    for name in WAVE2_TABLES:
        assert _count(session, name, first["corpus_id"]) == 0, name
        assert _count(session, name, second["corpus_id"]) >= 1, name
    session.close()


def test_purge_person_clears_person_rows_and_keeps_census(tmp_path: Path) -> None:
    session = _session(tmp_path)
    first = _seed_archive(session, "prg-a")
    second = _seed_archive(session, "prg-b")
    _insert_wave2_rows(session, first, "participant_a")
    _insert_wave2_rows(session, first, "participant_b", skip_singletons=True)
    _insert_wave2_rows(session, second, "participant_a")
    session.commit()
    census_before = {name: _count(session, name, first["corpus_id"]) for name in CENSUS_TABLES}
    corpus_b_before = {name: _count(session, name, second["corpus_id"]) for name in WAVE2_TABLES}
    other_person_before = {}
    for name in PERSON_TABLES:
        table = Base.metadata.tables[name]
        kept = 0
        rows = session.execute(
            select(table).where(table.c.corpus_id == first["corpus_id"])
        ).mappings()
        for row in rows:
            blob = " ".join(str(value) for value in row.values() if value is not None)
            if first["participant_b"] in blob and first["participant_a"] not in blob:
                kept += 1
        other_person_before[name] = kept
    purge_person(session, [first["external_a"]])
    session.commit()
    for name in PERSON_TABLES:
        table = Base.metadata.tables[name]
        remaining_a = 0
        remaining_b = 0
        rows = session.execute(
            select(table).where(table.c.corpus_id == first["corpus_id"])
        ).mappings()
        for row in rows:
            blob = " ".join(str(value) for value in row.values() if value is not None)
            if first["participant_a"] in blob:
                remaining_a += 1
            if first["participant_b"] in blob and first["participant_a"] not in blob:
                remaining_b += 1
        assert remaining_a == 0, name
        assert remaining_b == other_person_before[name], name
        assert _count(session, name, second["corpus_id"]) == corpus_b_before[name], name
    for name in CENSUS_TABLES:
        assert _count(session, name, first["corpus_id"]) == census_before[name], name
    session.close()
