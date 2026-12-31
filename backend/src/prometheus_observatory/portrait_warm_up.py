"""Background preparation of default group portraits, so the first overview opens fast.

One process-wide worker thread computes the portraits through the normal read-model cache path:
a request that arrives meanwhile joins the same calculation, and a result that is already stored
is loaded instead of being computed again. Warm-up is best-effort and never fails its caller.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from .config import get_settings
from .database import is_memory_sqlite_engine
from .models import CorpusReadEpoch, CorpusSnapshot, SnapshotReadCache
from .portraits import PortraitService
from .read_cache import SNAPSHOT_CONTEXT_CACHE, resolve_cached_json_bytes

logger = logging.getLogger(__name__)

THREAD_NAME = "hetaira-portrait-warm-up"


@dataclass(frozen=True, slots=True)
class _Task:
    engine: Engine
    snapshot_id: str | None = None  # None: the latest snapshot when the task runs
    keep_messages: bool = True


def corpus_ids_by_recent_use(session: Session) -> list[str]:
    """Return imported corpora, starting with the latest recorded write or fresh view.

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
    return sorted(
        imported_at,
        key=lambda corpus_id: (
            max(
                used_at[corpus_id]
                for used_at in (imported_at, written_at, viewed_at)
                if corpus_id in used_at
            ),
            corpus_id,
        ),
        reverse=True,
    )


class PortraitWarmUp:
    """Runs at most one warm-up at a time; the newest waiting snapshot of a corpus wins."""

    def __init__(self) -> None:
        self._changed = threading.Condition()
        # Keyed by corpus; the `None` key asks the worker to queue every imported corpus.
        self._waiting: OrderedDict[str | None, _Task] = OrderedDict()
        self._thread: threading.Thread | None = None
        self._stops = 0

    def schedule(self, engine: Engine, corpus_id: str, snapshot_id: str) -> None:
        """Queue an imported snapshot ahead of all waiting work and return at once."""
        self._enqueue(corpus_id, _Task(engine, snapshot_id))

    def schedule_all(self, engine: Engine) -> None:
        """Queue every imported corpus, most recently used first, and return at once."""
        self._enqueue(None, _Task(engine))

    def _enqueue(self, corpus_id: str | None, task: _Task) -> None:
        if not get_settings().warm_up_portraits or is_memory_sqlite_engine(task.engine):
            return
        with self._changed:
            self._waiting[corpus_id] = task
            self._waiting.move_to_end(corpus_id, last=False)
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
            self._stops += 1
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
                corpus_id, task = self._waiting.popitem(last=False)
                stops = self._stops
            started = time.monotonic()
            try:
                if corpus_id is None:
                    self._queue_all(task.engine, stops)
                    continue
                self._warm_up(corpus_id, task)
            except Exception as exc:
                # Database errors quote statement parameters, so only the type is safe to log.
                logger.warning(
                    "Portrait warm-up failed for corpus %s, snapshot %s (%s)",
                    corpus_id or "list",
                    task.snapshot_id or "latest",
                    type(exc).__name__,
                )
            else:
                logger.info("Portrait warm-up took %.2f s", time.monotonic() - started)

    def _queue_all(self, engine: Engine, stops: int) -> None:
        with Session(engine) as session:
            corpus_ids = corpus_ids_by_recent_use(session)
        with self._changed:
            if self._stops != stops:
                return
            for position, corpus_id in enumerate(corpus_ids):
                # A waiting import of the same corpus already names its newest snapshot.
                self._waiting.setdefault(corpus_id, _Task(engine, keep_messages=position == 0))

    @staticmethod
    def _warm_up(corpus_id: str, task: _Task) -> None:
        loaded_before = SNAPSHOT_CONTEXT_CACHE.current_keys()
        with Session(task.engine, autoflush=False, expire_on_commit=False) as session:
            spec = PortraitService(session).get_group_portrait_cache_spec(
                corpus_id, snapshot_id=task.snapshot_id
            )
            resolve_cached_json_bytes(spec)
        if not task.keep_messages:
            # Only the small result is needed: message contexts take about 1 MB per 1,000
            # messages and would push out those of the corpora that are really open.
            SNAPSHOT_CONTEXT_CACHE.discard(
                key
                for key in SNAPSHOT_CONTEXT_CACHE.current_keys() - loaded_before
                if key[2] == corpus_id
            )


portrait_warm_up = PortraitWarmUp()
