from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from prometheus_observatory.database import create_configured_engine
from prometheus_observatory.models import (
    IMMUTABLE_MODELS,
    Corpus,
    CorpusSnapshot,
    OwnerGoal,
    OwnerProfile,
    OwnerStep,
    Participant,
)
from prometheus_observatory.slicing import CorpusSliceService

ROOT = Path(__file__).parents[2]
TABLES = ("owner_profiles", "owner_goals", "owner_steps")


def _alembic(database_url: str, command: str, revision: str) -> None:
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "-c",
            str(ROOT / "backend" / "alembic.ini"),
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


def _seed(session: Session) -> tuple[Corpus, Participant, OwnerGoal]:
    corpus = Corpus(name="Invented owner corpus")
    session.add(corpus)
    session.flush()
    person = Participant(corpus_id=corpus.id, display_name="Owner", pseudonym="p1")
    session.add(person)
    session.flush()
    goal = OwnerGoal(corpus_id=corpus.id, kind="helpful")
    session.add_all([OwnerProfile(corpus_id=corpus.id, participant_id=person.id), goal])
    session.flush()
    return corpus, person, goal


def _step(goal: OwnerGoal, **extra: object) -> OwnerStep:
    return OwnerStep(
        corpus_id=goal.corpus_id,
        goal_id=goal.id,
        week_start=date(2026, 1, 5),
        kind="answer_and_ask",
        if_text="if",
        then_text="then",
        **extra,
    )


def _assert_constraints(session: Session) -> None:
    corpus, person, goal = _seed(session)
    profile = session.scalar(select(OwnerProfile).where(OwnerProfile.corpus_id == corpus.id))
    assert profile.include_linked_accounts is True
    assert profile.timezone == "UTC"
    assert profile.ignored_participant_ids == []
    session.add(OwnerGoal(corpus_id=corpus.id, kind="custom", text="old", status="closed"))
    session.add(_step(goal))
    session.commit()

    for duplicate in (
        OwnerGoal(corpus_id=corpus.id, kind="known_by_more"),
        OwnerProfile(corpus_id=corpus.id, participant_id=person.id),
        _step(goal),
    ):
        session.add(duplicate)
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

    profile.updated_at = datetime(2020, 1, 1, tzinfo=UTC)
    session.commit()
    profile.timezone = "Europe/Berlin"
    session.commit()
    assert profile.updated_at.year > 2020

    corpus_id = corpus.id
    CorpusSliceService(session).delete_corpus(corpus_id, confirm=True)
    for model in (OwnerProfile, OwnerGoal, OwnerStep):
        assert session.scalar(select(model).where(model.corpus_id == corpus_id)) is None


def _assert_round_trip(database_url: str) -> None:
    _alembic(database_url, "upgrade", "head")
    engine = create_configured_engine(database_url)
    inspector = inspect(engine)
    for name in TABLES:
        columns = {column["name"] for column in inspector.get_columns(name)}
        assert {"id", "corpus_id", "created_at", "updated_at"} <= columns
    with Session(engine, expire_on_commit=False) as session:
        _assert_constraints(session)
    engine.dispose()

    _alembic(database_url, "downgrade", "b8c9d0e1f2a3")
    engine = create_engine(database_url)
    assert not set(TABLES) & set(inspect(engine).get_table_names())
    engine.dispose()
    _alembic(database_url, "upgrade", "head")


def test_owner_tables_are_mutable_working_notes(db_session: Session) -> None:
    for model in (OwnerProfile, OwnerGoal, OwnerStep):
        assert model not in IMMUTABLE_MODELS
    _assert_constraints(db_session)


def test_step_keeps_living_without_its_snapshot(db_session: Session) -> None:
    corpus, _, goal = _seed(db_session)
    snapshot = CorpusSnapshot(corpus_id=corpus.id, source_hash="a" * 64, manifest_hash="b" * 64)
    db_session.add(snapshot)
    db_session.flush()
    step = _step(goal, snapshot_id=snapshot.id)
    db_session.add(step)
    db_session.commit()
    db_session.execute(CorpusSnapshot.__table__.delete().where(CorpusSnapshot.id == snapshot.id))
    db_session.commit()
    db_session.refresh(step)
    assert step.snapshot_id is None


def test_owner_tables_migration_on_sqlite(tmp_path: Path) -> None:
    _assert_round_trip(f"sqlite:///{tmp_path / 'owner.db'}")
