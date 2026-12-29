"""Background preparation of the default group portrait, so the first overview opens fast.

One process-wide worker thread computes the portrait through the normal read-model cache path:
a request that arrives meanwhile joins the same calculation, and a result that is already stored
is loaded instead of being computed again. Warm-up is best-effort and never fails its caller.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict

from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .config import get_settings
from .database import is_memory_sqlite_engine
from .models import CorpusReadEpoch, CorpusSnapshot, SnapshotReadCache
from .portraits import PortraitService
from .read_cache import resolve_cached_json_bytes

logger = logging.getLogger(__name__)

THREAD_NAME = "hetaira-portrait-warm-up"


def most_recently_used_corpus_id(session: Session) -> str | None:
    """Return the imported corpus with the latest recorded write or freshly computed view.

    Views served from the cache leave no trace, so this is the best local evidence of use.
    """
    snapshot, epoch, view = CorpusSnapshot, CorpusReadEpoch, SnapshotReadCache
    imported_at, written_at, viewed_at = (
        {corpus_id: used_at for corpus_id, used_at in session.execute(statement).all()}
        for statement in (
            select(snapshot.corpus_id, func.max(snapshot.created_at)).group_by(snapshot.corpus_id),
            select(epoch.corpus_id, epoch.updated_at),
            select(view.corpus_id, func.max(view.created_at)).group_by(view.corpus_id),
        )
    )
    return max(
        imported_at,
        key=lambda corpus_id: (
            max(
                used_at[corpus_id]
                for used_at in (imported_at, written_at, viewed_at)
                if corpus_id in used_at
            ),
            corpus_id,
        ),
        default=None,
    )


class PortraitWarmUp:
    """Runs at most one warm-up at a time; the newest waiting snapshot of a corpus wins."""

    def __init__(self) -> None:
        self._changed = threading.Condition()
        # Keyed by corpus; the `None` key means "the most recently used corpus".
        self._waiting: OrderedDict[str | None, tuple[Engine, str | None]] = OrderedDict()
        self._thread: threading.Thread | None = None

    def schedule(
        self,
        engine: Engine,
        corpus_id: str | None = None,
        snapshot_id: str | None = None,
    ) -> None:
        """Queue a warm-up and return at once."""
        if not get_settings().warm_up_portraits or is_memory_sqlite_engine(engine):
            return
        with self._changed:
            self._waiting[corpus_id] = (engine, snapshot_id)
            if self._thread is not None:
                return
            thread = threading.Thread(target=self._work, name=THREAD_NAME, daemon=True)
            try:
                thread.start()
            except RuntimeError as exc:
                self._waiting.clear()
                logger.warning("Portrait warm-up could not start (%s)", type(exc).__name__)
                return
            self._thread = thread

    def wait_until_idle(self, timeout: float) -> bool:
        with self._changed:
            return self._changed.wait_for(lambda: self._thread is None, timeout)

    def stop(self, timeout: float) -> bool:
        """Drop waiting work and wait for the running calculation, up to `timeout` seconds."""
        with self._changed:
            self._waiting.clear()
            thread = self._thread
        if thread is None:
            return True
        thread.join(timeout)
        return not thread.is_alive()

    def _work(self) -> None:
        while True:
            with self._changed:
                if not self._waiting:
                    self._thread = None
                    self._changed.notify_all()
                    return
                corpus_id, (engine, snapshot_id) = self._waiting.popitem(last=False)
            started = time.monotonic()
            try:
                self._warm_up(engine, corpus_id, snapshot_id)
            except Exception as exc:
                # Database errors quote statement parameters, so only the type is safe to log.
                logger.warning(
                    "Portrait warm-up failed for corpus %s, snapshot %s (%s)",
                    corpus_id or "most recent",
                    snapshot_id or "latest",
                    type(exc).__name__,
                )
            else:
                logger.info("Portrait warm-up took %.2f s", time.monotonic() - started)

    @staticmethod
    def _warm_up(engine: Engine, corpus_id: str | None, snapshot_id: str | None) -> None:
        factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
        with factory() as session:
            target = corpus_id or most_recently_used_corpus_id(session)
            if target is None:
                return
            spec = PortraitService(session).get_group_portrait_cache_spec(
                target, snapshot_id=snapshot_id
            )
            resolve_cached_json_bytes(spec)


portrait_warm_up = PortraitWarmUp()
