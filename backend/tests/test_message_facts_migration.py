"""Migrations of the tables that are derived from the messages of a snapshot."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import MetaData, Table, create_engine, func, inspect, select
from test_migration_reliability import _alembic

from prometheus_observatory.models import SnapshotMessageReactor

BEFORE = "c9d0e1f2a3b4"
OWN_WORDS = "d2e3f4a5b6c7"
REACTORS = "e3f4a5b6c7d8"


def _tables(url: str) -> tuple[Table, Table]:
    engine = create_engine(url)
    metadata = MetaData()
    tables = tuple(
        Table(name, metadata, autoload_with=engine, resolve_fks=False)
        for name in ("snapshot_message_facts", "snapshot_read_cache")
    )
    engine.dispose()
    return tables[0], tables[1]


def _put_rows(url: str, **extra: object) -> None:
    facts, cache = _tables(url)
    moment = datetime(2026, 1, 5, tzinfo=UTC)
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(
            facts.insert().values(
                snapshot_id="s", message_id="m", revision_id="r", conversation_id="c",
                sent_at=moment, day_utc="2026-01-05", char_count=1, length_stratum="short_lt50",
                is_question=False, message_type="message", external_id="1", **extra,
            )
        )  # fmt: skip
        values = {
            column.name: {"DATETIME": moment, "INTEGER": 1, "BLOB": b"x"}.get(
                str(column.type).split("(")[0], "s"
            )
            for column in cache.columns
        }
        connection.execute(cache.insert().values(**values))
    engine.dispose()


def _counts(url: str) -> list[int]:
    engine = create_engine(url)
    with engine.connect() as connection:
        found = [
            connection.scalar(select(func.count()).select_from(table)) or 0
            for table in _tables(url)
        ]
    engine.dispose()
    return found


def _columns(url: str) -> set[str]:
    engine = create_engine(url)
    names = {column["name"] for column in inspect(engine).get_columns("snapshot_message_facts")}
    engine.dispose()
    return names


def test_facts_and_stored_answers_are_emptied_in_both_directions(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'facts.db'}"
    _alembic(url, "upgrade", BEFORE)
    _put_rows(url)
    assert _counts(url) == [1, 1]

    _alembic(url, "upgrade", OWN_WORDS)
    assert {"is_forwarded", "own_char_count"} <= _columns(url)
    assert _counts(url) == [0, 0]

    _put_rows(url, is_forwarded=True, own_char_count=0)
    _alembic(url, "downgrade", BEFORE)
    assert not {"is_forwarded", "own_char_count"} & _columns(url)
    assert _counts(url) == [0, 0]


def test_the_table_of_people_who_reacted_comes_and_goes_with_data(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'reactors.db'}"
    _alembic(url, "upgrade", REACTORS)
    engine = create_engine(url)
    table = Table("snapshot_message_reactors", MetaData(), autoload_with=engine, resolve_fks=False)
    model = SnapshotMessageReactor.__table__
    assert [column.name for column in table.primary_key] == [c.name for c in model.primary_key]
    stored, declared = (
        {column.name: column.nullable for column in side.columns} for side in (table, model)
    )
    assert stored == declared
    assert {index.name for index in table.indexes} == {index.name for index in model.indexes}
    with engine.begin() as connection:
        connection.execute(
            table.insert().values(
                snapshot_id="s", message_id="m", reaction_key="👍", reactor_external_id="user1",
                source="json_recent", may_be_withdrawn=False,
            )
        )  # fmt: skip
    engine.dispose()
    _alembic(url, "downgrade", OWN_WORDS)
    engine = create_engine(url)
    assert not inspect(engine).has_table("snapshot_message_reactors")
    engine.dispose()
    _alembic(url, "upgrade", "head")
