import itertools
import threading
from collections.abc import Generator
from pathlib import Path

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import DeclarativeBase, ORMExecuteState, Session, sessionmaker
from sqlalchemy.sql.elements import TextClause

from .config import get_settings

_UID_LOCK = threading.Lock()
_CONN_UID_COUNTER = itertools.count(1)
_RAW_DML_PREFIXES = ("insert", "update", "delete", "replace", "merge")
_CTE_DML_KEYWORDS = frozenset({"insert", "update", "delete", "replace", "merge"})


def _is_raw_dml_sql(sql_text: str) -> bool:
    stripped = sql_text.lstrip()
    if not stripped:
        return False
    head = stripped.split(None, 1)[0].lower()
    if head in _RAW_DML_PREFIXES:
        return True
    if head == "with":
        tokens = set(stripped.lower().replace("(", " ").replace(")", " ").split())
        return bool(tokens & _CTE_DML_KEYWORDS)
    return False


def next_connection_uid() -> int:
    with _UID_LOCK:
        return next(_CONN_UID_COUNTER)


@event.listens_for(Engine, "connect")
def _tag_engine_connection_uid(_dbapi_connection, connection_record) -> None:
    if "hetaira_conn_uid" not in connection_record.info:
        connection_record.info["hetaira_conn_uid"] = next_connection_uid()


@event.listens_for(Session, "after_flush")
def _mark_session_flushed_writes(session: Session, _flush_context) -> None:
    session.info["_hetaira_has_flushed_writes"] = True


@event.listens_for(Session, "do_orm_execute")
def _mark_session_dml_execute(orm_execute_state: ORMExecuteState) -> None:
    stmt = orm_execute_state.statement
    is_dml = (
        orm_execute_state.is_update
        or orm_execute_state.is_delete
        or bool(getattr(stmt, "is_dml", False))
    )
    if not is_dml and isinstance(stmt, TextClause):
        is_dml = _is_raw_dml_sql(stmt.text)
    if is_dml:
        orm_execute_state.session.info["_hetaira_has_flushed_writes"] = True


@event.listens_for(Session, "after_transaction_end")
def _clear_session_flushed_on_root_tx_end(session: Session, transaction) -> None:
    # Only clear when the outermost root transaction commits or rolls back; nested
    # SAVEPOINT commits/rollbacks leave the outer uncommitted transaction active.
    if transaction.parent is None and not transaction.nested:
        session.info.pop("_hetaira_has_flushed_writes", None)


class Base(DeclarativeBase):
    pass


def _prepare_sqlite_path(url: str) -> None:
    prefix = "sqlite:///"
    if not url.startswith(prefix) or url.endswith(":memory:"):
        return
    path = Path(url.removeprefix(prefix))
    path.parent.mkdir(parents=True, exist_ok=True)


def is_memory_sqlite_engine(engine: Engine) -> bool:
    dialect = getattr(engine, "dialect", None)
    if getattr(dialect, "name", "") != "sqlite":
        return False
    url = getattr(engine, "url", None)
    database = getattr(url, "database", None)
    if database in (None, "", ":memory:"):
        return True
    return "mode=memory" in str(url or "")


def create_configured_engine(url: str) -> Engine:
    _prepare_sqlite_path(url)
    is_sqlite = url.startswith("sqlite")
    is_memory_sqlite = is_sqlite and (url.endswith(":memory:") or "mode=memory" in url)
    connect_args: dict[str, object]
    if is_sqlite:
        connect_args = {"check_same_thread": False}
    elif url.startswith("postgresql+psycopg"):
        # Enable psycopg3 server-side prepared statements immediately on pooled PG18 connections.
        connect_args = {"prepare_threshold": 1}
    else:
        connect_args = {}
    engine_kwargs: dict[str, object] = {
        "connect_args": connect_args,
        # Avoid paying an extra `SELECT 1` ping on every local SQLite checkout.
        "pool_pre_ping": not is_sqlite,
    }
    if not is_sqlite:
        engine_kwargs["pool_size"] = 15
        engine_kwargs["max_overflow"] = 20
    elif not is_memory_sqlite:
        # Keep desktop file-SQLite memory bounded while supporting concurrent WAL readers.
        engine_kwargs["pool_size"] = 8
        engine_kwargs["max_overflow"] = 8
    configured = create_engine(url, **engine_kwargs)
    if is_sqlite:
        wal_initialized = False
        wal_init_lock = threading.Lock()

        @event.listens_for(configured, "connect")
        def enable_sqlite_pragmas(dbapi_connection, _connection_record) -> None:
            nonlocal wal_initialized
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA temp_store=MEMORY")
            cursor.execute("PRAGMA cache_size=-16000")
            cursor.execute("PRAGMA busy_timeout=5000")
            if not is_memory_sqlite:
                if not wal_initialized:
                    with wal_init_lock:
                        if not wal_initialized:
                            cursor.execute("PRAGMA journal_mode=WAL")
                            cursor.execute("PRAGMA journal_size_limit=67108864")
                            wal_initialized = True
                cursor.execute("PRAGMA synchronous=NORMAL")
                cursor.execute("PRAGMA mmap_size=134217728")
            cursor.close()

    return configured


def create_read_only_engine(url: str) -> Engine:
    """Return an engine on which the database itself refuses every write."""
    configured = create_configured_engine(url)
    if configured.dialect.name == "postgresql":
        return configured.execution_options(postgresql_readonly=True)

    @event.listens_for(configured, "connect")
    def refuse_sqlite_writes(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA query_only=ON")
        cursor.close()

    return configured


def assert_postgres_migration_current(configured_engine: Engine) -> None:
    if configured_engine.dialect.name != "postgresql":
        return
    alembic_config = Config(str(Path(__file__).parents[2] / "alembic.ini"))
    script = ScriptDirectory.from_config(alembic_config)
    expected_heads = set(script.get_heads())
    with configured_engine.connect() as connection:
        current_heads = set(MigrationContext.configure(connection).get_current_heads())
    if not current_heads or current_heads != expected_heads:
        raise RuntimeError(
            "PostgreSQL schema is empty or not at the Alembic head; "
            "run `uv run alembic upgrade head`"
        )


settings = get_settings()
engine = create_configured_engine(settings.database_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_session() -> Generator[Session, None, None]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
