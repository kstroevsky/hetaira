"""Migrations of the tables that are derived from the messages of a snapshot."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import JSON, MetaData, Table, create_engine, func, inspect, select
from test_migration_reliability import _alembic

from prometheus_observatory.models import SnapshotMessageReactor, SnapshotReactionEvent

BEFORE = "c9d0e1f2a3b4"
OWN_WORDS = "d2e3f4a5b6c7"
REACTORS = "e3f4a5b6c7d8"
ALIGNED = "a4b5c6d7e8f9"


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
    assert [column.name for column in table.primary_key] == [
        "snapshot_id",
        "message_id",
        "reaction_key",
        "reactor_external_id",
    ]
    assert "may_be_withdrawn" in table.c
    assert table.c.reaction_key.type.length == 240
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
    engine = create_engine(url)
    aligned = Table(
        "snapshot_message_reactors", MetaData(), autoload_with=engine, resolve_fks=False
    )
    model = SnapshotMessageReactor.__table__
    stored, declared = (
        {column.name: column.nullable for column in side.columns} for side in (aligned, model)
    )
    assert stored == declared
    assert {index.name for index in aligned.indexes} == {index.name for index in model.indexes}
    events = Table(
        "snapshot_reaction_events", MetaData(), autoload_with=engine, resolve_fks=False
    )
    event_model = SnapshotReactionEvent.__table__
    assert {column.name for column in events.columns} == {
        column.name for column in event_model.columns
    }
    engine.dispose()
    _alembic(url, "downgrade", REACTORS)
    engine = create_engine(url)
    restored = Table(
        "snapshot_message_reactors", MetaData(), autoload_with=engine, resolve_fks=False
    )
    assert "corpus_id" not in restored.c
    assert "may_be_withdrawn" in restored.c
    assert restored.c.reaction_key.type.length == 240
    assert not inspect(engine).has_table("snapshot_reaction_events")
    engine.dispose()
    _alembic(url, "upgrade", "head")


def _required_values(table: Table, **known: object) -> dict[str, object]:
    moment = datetime(2026, 1, 5, tzinfo=UTC)
    values = dict(known)
    for column in table.columns:
        if column.name in values:
            continue
        if column.nullable or column.default is not None or column.server_default is not None:
            continue
        type_name = str(column.type).split("(")[0]
        if isinstance(column.type, JSON) or type_name == "JSON":
            values[column.name] = [] if column.name != "merge_provenance" else {}
        elif type_name in {"DATETIME", "TIMESTAMP"}:
            values[column.name] = moment
        elif type_name in {"INTEGER", "BIGINT", "BOOLEAN", "FLOAT"}:
            values[column.name] = 0 if type_name != "BOOLEAN" else False
        else:
            values[column.name] = "s"
    return values


def test_aligned_reactors_backfill_from_observations_and_downgrade_with_data(
    tmp_path: Path,
) -> None:
    url = f"sqlite:///{tmp_path / 'aligned-reactors.db'}"
    _alembic(url, "upgrade", REACTORS)
    engine = create_engine(url)
    metadata = MetaData()
    corpora = Table("corpora", metadata, autoload_with=engine, resolve_fks=False)
    snapshots = Table("corpus_snapshots", metadata, autoload_with=engine, resolve_fks=False)
    conversations = Table("conversations", metadata, autoload_with=engine, resolve_fks=False)
    messages = Table("messages", metadata, autoload_with=engine, resolve_fks=False)
    revisions = Table("message_revisions", metadata, autoload_with=engine, resolve_fks=False)
    memberships = Table(
        "snapshot_message_revisions", metadata, autoload_with=engine, resolve_fks=False
    )
    observations = Table(
        "snapshot_message_observations", metadata, autoload_with=engine, resolve_fks=False
    )
    reactors = Table(
        "snapshot_message_reactors", metadata, autoload_with=engine, resolve_fks=False
    )
    moment = datetime(2026, 1, 5, tzinfo=UTC)
    with engine.begin() as connection:
        connection.execute(
            corpora.insert().values(
                **_required_values(
                    corpora,
                    id="c1",
                    name="Чат",
                    language="ru",
                    source_type="synthetic",
                    privacy_policy="LOCAL_ONLY",
                    is_validated_language=True,
                    created_at=moment,
                )
            )
        )
        connection.execute(
            snapshots.insert().values(
                **_required_values(
                    snapshots,
                    id="s1",
                    corpus_id="c1",
                    source_hash="1" * 64,
                    manifest_hash="2" * 64,
                    message_count=2,
                    label="migration-fixture",
                    created_at=moment,
                )
            )
        )
        connection.execute(
            conversations.insert().values(
                **_required_values(
                    conversations,
                    id="cv1",
                    corpus_id="c1",
                    platform="telegram",
                    source_namespace="telegram",
                    external_id="5",
                    title="Чат",
                    created_at=moment,
                )
            )
        )
        for message_id, revision_id, external_id in (("m1", "r1", "1"), ("m2", "r2", "2")):
            connection.execute(
                messages.insert().values(
                    **_required_values(
                        messages,
                        id=message_id,
                        conversation_id="cv1",
                        external_id=external_id,
                        sent_at=moment,
                        source_local_timestamp="2026-01-05T10:00:00",
                        resolved_timestamp=moment,
                        created_at=moment,
                    )
                )
            )
            connection.execute(
                revisions.insert().values(
                    **_required_values(
                        revisions,
                        id=revision_id,
                        message_id=message_id,
                        revision_number=1,
                        text="Сообщение",
                        text_hash="a" * 64,
                        language="ru",
                        revision_kind="original",
                        created_at=moment,
                    )
                )
            )
            connection.execute(
                memberships.insert().values(
                    **_required_values(
                        memberships,
                        id=f"smr-{message_id}",
                        snapshot_id="s1",
                        message_id=message_id,
                        revision_id=revision_id,
                        created_at=moment,
                    )
                )
            )
        connection.execute(
            observations.insert().values(
                **_required_values(
                    observations,
                    id="o1",
                    snapshot_id="s1",
                    message_id="m1",
                    revision_id="r1",
                    presence_status="observed",
                    reactions=[
                        {"emoji": "👍", "count": 4, "type": "emoji", "listed": 2},
                        {"emoji": "🔥", "count": 2, "type": "emoji"},
                    ],
                    reactions_hash="b" * 64,
                    merge_provenance={},
                    created_at=moment,
                )
            )
        )
        connection.execute(
            observations.insert().values(
                **_required_values(
                    observations,
                    id="o2",
                    snapshot_id="s1",
                    message_id="m2",
                    revision_id="r2",
                    presence_status="observed",
                    reactions=[{"emoji": "👍", "count": 3, "type": "emoji"}],
                    reactions_hash="c" * 64,
                    merge_provenance={},
                    created_at=moment,
                )
            )
        )
        for reactor_external_id in ("user2", "user77"):
            connection.execute(
                reactors.insert().values(
                    snapshot_id="s1",
                    message_id="m1",
                    reaction_key="👍",
                    reactor_external_id=reactor_external_id,
                    source="json_recent",
                    may_be_withdrawn=False,
                )
            )
    engine.dispose()

    _alembic(url, "upgrade", ALIGNED)
    engine = create_engine(url)
    aligned = Table(
        "snapshot_message_reactors", MetaData(), autoload_with=engine, resolve_fks=False
    )
    events = Table(
        "snapshot_reaction_events", MetaData(), autoload_with=engine, resolve_fks=False
    )
    with engine.connect() as connection:
        reactor_rows = list(
            connection.execute(select(aligned).order_by(aligned.c.reactor_external_id))
        )
        assert len(reactor_rows) == 2
        for row in reactor_rows:
            assert row.corpus_id == "c1"
            assert row.revision_id == "r1"
            assert row.names_listed == 2
            assert row.names_total == 4
        event_rows = {
            (row.message_id, row.reaction_key): row
            for row in connection.execute(select(events))
        }
        assert set(event_rows) == {("m1", "👍"), ("m1", "🔥"), ("m2", "👍")}
        like_named = event_rows[("m1", "👍")]
        assert (like_named.corpus_id, like_named.revision_id) == ("c1", "r1")
        assert (like_named.names_listed, like_named.names_total) == (2, 4)
        fire = event_rows[("m1", "🔥")]
        assert (fire.names_listed, fire.names_total) == (0, 2)
        unnamed_like = event_rows[("m2", "👍")]
        assert (unnamed_like.corpus_id, unnamed_like.revision_id) == ("c1", "r2")
        assert (unnamed_like.names_listed, unnamed_like.names_total) == (0, 3)
    engine.dispose()

    _alembic(url, "downgrade", REACTORS)
    engine = create_engine(url)
    restored = Table(
        "snapshot_message_reactors", MetaData(), autoload_with=engine, resolve_fks=False
    )
    assert "corpus_id" not in restored.c
    assert "names_total" not in restored.c
    assert not inspect(engine).has_table("snapshot_reaction_events")
    with engine.connect() as connection:
        kept = list(
            connection.execute(
                select(restored.c.reactor_external_id).order_by(restored.c.reactor_external_id)
            )
        )
        assert [row[0] for row in kept] == ["user2", "user77"]
        observation_count = connection.scalar(
            select(func.count()).select_from(
                Table(
                    "snapshot_message_observations",
                    MetaData(),
                    autoload_with=engine,
                    resolve_fks=False,
                )
            )
        )
        assert observation_count == 2
    engine.dispose()
    _alembic(url, "upgrade", ALIGNED)
