"""Run live FastAPI + PostgreSQL 18 + Headless Chromium Playwright E2E suite.

Creates an isolated disposable PostgreSQL 18 database, replays Alembic migrations
cleanly to head, seeds a 100% synthetic Russian 2-snapshot fixture (S1 -> S2),
launches real Uvicorn against PG18, runs `frontend/e2e/hetaira-pg18-e2e.mjs`
against the built `frontend/dist` bundle, and guarantees
`DROP DATABASE ... WITH (FORCE)` + temp directory cleanup in `finally`
(including on SIGTERM).
"""

from __future__ import annotations

import io
import json
import os
import pwd
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
FRONTEND_DIR = REPO_ROOT / "frontend"
DIST_DIR = FRONTEND_DIR / "dist"
E2E_SCRIPT = FRONTEND_DIR / "e2e" / "hetaira-pg18-e2e.mjs"

if str(BACKEND_DIR / "src") not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR / "src"))

from prometheus_observatory.analyzer import DeterministicAnalyzer
from prometheus_observatory.atlas import AtlasService
from prometheus_observatory.config import get_settings
from prometheus_observatory.database import create_configured_engine
from prometheus_observatory.importers import ImportService
from prometheus_observatory.knowledge_flow import KnowledgeFlowService
from prometheus_observatory.models import (
    Corpus,
    Message,
    SnapshotMessageRevision,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.outcomes import OutcomeService
from prometheus_observatory.semantic_identity import SemanticIdentityService


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_api(
    base_url: str,
    proc: subprocess.Popen[str],
    timeout_s: float = 30.0,
) -> None:
    deadline = time.monotonic() + timeout_s
    last_err: str = ""
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            out, err = proc.communicate(timeout=5)
            raise RuntimeError(
                f"Uvicorn exited early with code {proc.returncode}. "
                f"stderr={err.strip()!r} stdout={out.strip()!r}"
            )
        try:
            with urllib.request.urlopen(f"{base_url}/api/corpora", timeout=2.0) as resp:
                if resp.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_err = str(exc)
        time.sleep(0.25)
    proc.terminate()
    try:
        out, err = proc.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, err = proc.communicate(timeout=5)
    raise RuntimeError(
        f"FastAPI server at {base_url} did not become ready ({last_err}). "
        f"stderr={err.strip()!r} stdout={out.strip()!r}"
    )


def _seed_synthetic_russian_corpus(db_url: str, object_store_dir: Path) -> None:
    engine = create_configured_engine(db_url)
    store = ContentAddressedStore(object_store_dir)
    try:
        with Session(engine, expire_on_commit=False) as db:
            corpus = Corpus(
                name="Синтетический E2E Архив (PG18)",
                language="ru",
            )
            db.add(corpus)
            db.commit()

            messages_s1 = [
                {
                    "id": 1,
                    "type": "message",
                    "date": "2025-01-01T10:00:00+00:00",
                    "from": "Анна",
                    "from_id": "u101",
                    "text": (
                        "Коллеги, какую методологию и стандарт доказательств "
                        "мы используем для оценки сдвигов?"
                    ),
                },
                {
                    "id": 2,
                    "type": "message",
                    "date": "2025-01-01T10:15:00+00:00",
                    "from": "Борис",
                    "from_id": "u102",
                    "reply_to_message_id": 1,
                    "text": (
                        "Нужно обязательно разделять изменение внутри страт и сдвиг состава, "
                        "иначе сводная доля вводит в заблуждение."
                    ),
                },
                {
                    "id": 3,
                    "type": "message",
                    "date": "2025-01-01T10:30:00+00:00",
                    "from": "Вера",
                    "from_id": "u103",
                    "reply_to_message_id": 2,
                    "text": (
                        "Поддерживаю подход Бориса: разложение Китагавы "
                        "и точные границы пропусков снимают двусмысленность."
                    ),
                },
                {
                    "id": 4,
                    "type": "message",
                    "date": "2025-01-05T12:00:00+00:00",
                    "from": "Анна",
                    "from_id": "u101",
                    "reply_to_message_id": 2,
                    "text": (
                        "Проверяю формулировку методологии на втором эпизоде: "
                        "как фиксировать неразрешённые отклики?"
                    ),
                },
                {
                    "id": 5,
                    "type": "message",
                    "date": "2025-01-06T14:00:00+00:00",
                    "from": None,
                    "from_id": None,
                    "reply_to_message_id": 4,
                    "text": (
                        "Удалённый аккаунт отвечает на вопрос, чтобы проверить "
                        "исключение неразрешённых авторов из рейтингов."
                    ),
                },
                {
                    "id": 6,
                    "type": "message",
                    "date": "2025-01-12T16:00:00+00:00",
                    "from": "Борис",
                    "from_id": "u102",
                    "reply_to_message_id": 4,
                    "text": (
                        "Для неразрешённых случаев строим консервативный интервал "
                        "без молчаливого приравнивания тишины к согласию."
                    ),
                },
            ]
            payload_s1 = {
                "id": "e2e-synthetic-ru",
                "name": "Синтетический E2E чат",
                "messages": messages_s1,
            }
            obj1 = store.put_stream(
                io.BytesIO(json.dumps(payload_s1, ensure_ascii=False).encode("utf-8"))
            )
            ImportService(db).import_object(
                corpus, obj1, "synthetic_e2e_s1.json", "application/json", "telegram"
            )

            # Import Snapshot S2: edits msg #1 and adds msgs #7 & #8 so S1 (6 msgs) vs
            # S2 (8 msgs) exercises historical snapshot switching & edit preservation!
            messages_s2 = [
                {
                    **messages_s1[0],
                    "edited": "2025-01-13T09:00:00+00:00",
                    "text": (
                        "Коллеги, обновлённая методология и стандарт доказательств "
                        "для оценки сдвигов во втором снимке (S2)."
                    ),
                },
                *messages_s1[1:],
                {
                    "id": 7,
                    "type": "message",
                    "date": "2025-01-14T10:00:00+00:00",
                    "from": "Вера",
                    "from_id": "u103",
                    "reply_to_message_id": 6,
                    "text": (
                        "Добавим проверку устойчивости на втором снимке, "
                        "чтобы видеть влияние новых реплик на выводы."
                    ),
                },
                {
                    "id": 8,
                    "type": "message",
                    "date": "2025-01-15T11:30:00+00:00",
                    "from": "Анна",
                    "from_id": "u101",
                    "reply_to_message_id": 7,
                    "text": (
                        "Согласна, фиксируем сквозную ветку на снимке S2 "
                        "и сохраняем сравнение с историческим S1."
                    ),
                },
            ]
            payload_s2 = {
                "id": "e2e-synthetic-ru",
                "name": "Синтетический E2E чат",
                "messages": messages_s2,
            }
            obj2 = store.put_stream(
                io.BytesIO(json.dumps(payload_s2, ensure_ascii=False).encode("utf-8"))
            )
            res2 = ImportService(db).import_object(
                corpus, obj2, "synthetic_e2e_s2.json", "application/json", "telegram"
            )
            snap_id = res2.snapshot_id

            lookup = {
                int(ext): (mid, rid)
                for ext, mid, rid in db.execute(
                    select(
                        Message.external_id,
                        Message.id,
                        SnapshotMessageRevision.revision_id,
                    )
                    .join(
                        SnapshotMessageRevision,
                        SnapshotMessageRevision.message_id == Message.id,
                    )
                    .where(SnapshotMessageRevision.snapshot_id == snap_id)
                ).all()
            }

            AtlasService(db).create_thread(
                corpus.id,
                snapshot_id=snap_id,
                thread_key="evidence-standard-e2e",
                title="Спор о стандарте доказательств",
                topic_summary="Разделение внутристратового сдвига и сдвига состава.",
                debate_category="evidence_standard",
                memberships=[
                    {
                        "message_id": lookup[1][0],
                        "revision_id": lookup[1][1],
                        "episode_index": 1,
                        "transition_kind": "first_observed",
                    },
                    {
                        "message_id": lookup[2][0],
                        "revision_id": lookup[2][1],
                        "episode_index": 1,
                        "transition_kind": "distinction",
                    },
                    {
                        "message_id": lookup[6][0],
                        "revision_id": lookup[6][1],
                        "episode_index": 2,
                        "transition_kind": "qualification",
                    },
                ],
                links=[
                    {
                        "source_message_id": lookup[6][0],
                        "target_message_id": lookup[2][0],
                        "link_kind": "cross_episode_continuation",
                        "evidence_rationale": "Продолжение стандарта обработки пропусков.",
                    }
                ],
            )

            # Seed second synthetic Russian corpus for Flow 9 (CLOSE-04..07 domain workbenches)
            # Created AFTER corpus 1 so Flows 1-8 default workspace remains 100% unchanged!
            domain_corpus = Corpus(
                name="Доменный E2E Архив (PG18)",
                language="ru",
            )
            db.add(domain_corpus)
            db.commit()

            domain_messages = [
                {
                    "id": 1,
                    "type": "message",
                    "date": "2026-01-01T09:00:00+00:00",
                    "from": "Анна",
                    "from_id": "d101",
                    "text": "Нужно проверить красный план?",
                },
                {
                    "id": 2,
                    "type": "message",
                    "date": "2026-01-01T09:02:00+00:00",
                    "from": "Борис",
                    "from_id": "d102",
                    "reply_to_message_id": 1,
                    "text": "Анна подготовит красный план.",
                },
                {
                    "id": 3,
                    "type": "message",
                    "date": "2026-01-01T09:04:00+00:00",
                    "from": "Анна",
                    "from_id": "d101",
                    "text": "Анна подготовит красный план.",
                },
                {
                    "id": 4,
                    "type": "message",
                    "date": "2026-01-01T09:06:00+00:00",
                    "from": "Борис",
                    "from_id": "d102",
                    "text": "Борис подготовит красный план.",
                },
            ]
            domain_payload = {
                "id": "e2e-domain-ru",
                "name": "Доменный E2E чат",
                "messages": domain_messages,
            }
            domain_obj = store.put_stream(
                io.BytesIO(json.dumps(domain_payload, ensure_ascii=False).encode("utf-8"))
            )
            ImportService(db).import_object(
                domain_corpus,
                domain_obj,
                "synthetic_domain_e2e.json",
                "application/json",
                "telegram",
            )
            foundation_run = DeterministicAnalyzer(db).analyze(domain_corpus.id)
            identity_run = SemanticIdentityService(db).create(
                domain_corpus.id, foundation_run_id=foundation_run.id
            )
            outcome_run = OutcomeService(db).create(
                domain_corpus.id,
                foundation_run_id=foundation_run.id,
                semantic_identity_run_id=identity_run.id,
            )
            KnowledgeFlowService(db).create(
                domain_corpus.id,
                semantic_identity_run_id=identity_run.id,
                outcome_run_id=outcome_run.id,
            )
    finally:
        engine.dispose()


def _handle_sigterm(_signum: int, _frame: object) -> None:
    raise SystemExit(143)


def main() -> int:
    signal.signal(signal.SIGTERM, _handle_sigterm)
    if not (DIST_DIR / "index.html").exists():
        raise SystemExit(
            f"Missing production bundle at {DIST_DIR}. "
            "Run `cd frontend && ./node_modules/.bin/vite build` first."
        )

    admin_url_str = os.environ.get(
        "HETAIRA_POSTGRES_E2E_ADMIN_URL",
        "postgresql+psycopg://postgres:postgres@127.0.0.1:55432/postgres",
    )
    admin_url = make_url(admin_url_str)
    e2e_db_name = f"hetaira_e2e_{uuid.uuid4().hex[:10]}"
    e2e_db_url = admin_url.set(database=e2e_db_name).render_as_string(hide_password=False)

    tmp_dir = Path(tempfile.mkdtemp(prefix="hetaira-pg18-e2e-"))
    object_store_dir = tmp_dir / "objects"
    object_store_dir.mkdir(parents=True, exist_ok=True)

    admin_engine = create_engine(admin_url_str, isolation_level="AUTOCOMMIT", future=True)
    uvicorn_proc: subprocess.Popen[str] | None = None
    db_created = False

    try:
        with admin_engine.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{e2e_db_name}"'))
            db_created = True

        # Clean Alembic replay to head on disposable PG18 database
        # (alembic/env.py resolves URL via get_settings().database_url!)
        prev_db_env = os.environ.get("PROMETHEUS_DATABASE_URL")
        os.environ["PROMETHEUS_DATABASE_URL"] = e2e_db_url
        get_settings.cache_clear()
        try:
            alembic_cfg = Config(str(BACKEND_DIR / "alembic.ini"))
            alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
            alembic_cfg.set_main_option("sqlalchemy.url", e2e_db_url)
            command.upgrade(alembic_cfg, "head")
        finally:
            if prev_db_env is None:
                os.environ.pop("PROMETHEUS_DATABASE_URL", None)
            else:
                os.environ["PROMETHEUS_DATABASE_URL"] = prev_db_env
            get_settings.cache_clear()

        # Seed synthetic Russian corpus + ContinuingThread
        _seed_synthetic_russian_corpus(e2e_db_url, object_store_dir)

        api_port = _find_free_port()
        api_origin = f"http://127.0.0.1:{api_port}"
        uv_env = {
            **os.environ,
            "PROMETHEUS_DATABASE_URL": e2e_db_url,
            "PROMETHEUS_OBJECT_STORE": str(object_store_dir),
            "PROMETHEUS_SEED_DEMO": "false",
            "PROMETHEUS_ALLOW_SQLITE_CREATE_ALL": "false",
            "PROMETHEUS_CORS_ORIGINS": "http://127.0.0.1:4173,http://localhost:5173",
            "PYTHONPATH": str(BACKEND_DIR / "src"),
        }
        uvicorn_proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "prometheus_observatory.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(api_port),
                "--log-level",
                "warning",
            ],
            cwd=str(REPO_ROOT),
            env=uv_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        _wait_for_api(api_origin, uvicorn_proc)

        os_home = Path(pwd.getpwuid(os.getuid()).pw_dir)
        node_bin = shutil.which("node")
        if not node_bin:
            for base_home in (Path.home(), os_home):
                nvm_nodes = sorted(
                    (base_home / ".nvm" / "versions" / "node").glob("*/bin/node"),
                    reverse=True,
                )
                if nvm_nodes:
                    node_bin = str(nvm_nodes[0])
                    break
        if not node_bin:
            raise RuntimeError("`node` binary not found in PATH or ~/.nvm.")

        e2e_env = {
            **os.environ,
            "HETAIRA_E2E_API_ORIGIN": api_origin,
            "HETAIRA_E2E_DIST_DIR": str(DIST_DIR),
        }
        if not e2e_env.get("PLAYWRIGHT_BROWSERS_PATH"):
            for candidate in (
                Path.home() / "Library" / "Caches" / "ms-playwright",
                os_home / "Library" / "Caches" / "ms-playwright",
                Path.home() / ".cache" / "ms-playwright",
                os_home / ".cache" / "ms-playwright",
            ):
                if candidate.is_dir():
                    e2e_env["PLAYWRIGHT_BROWSERS_PATH"] = str(candidate)
                    break
        result = subprocess.run(
            [node_bin, str(E2E_SCRIPT)],
            cwd=str(REPO_ROOT),
            env=e2e_env,
            capture_output=True,
            text=True,
            timeout=150,
            check=False,
        )
        if result.stdout:
            print(result.stdout.rstrip())
        if result.stderr:
            print(result.stderr.rstrip(), file=sys.stderr)
        if result.returncode != 0:
            if uvicorn_proc.poll() is None:
                uvicorn_proc.terminate()
                out, err = uvicorn_proc.communicate(timeout=5)
                if err:
                    print("UVICORN_STDERR:", err.strip(), file=sys.stderr)
                if out:
                    print("UVICORN_STDOUT:", out.strip(), file=sys.stderr)
            return result.returncode
        return 0
    finally:
        if uvicorn_proc is not None and uvicorn_proc.poll() is None:
            uvicorn_proc.terminate()
            try:
                uvicorn_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                uvicorn_proc.kill()
                uvicorn_proc.wait(timeout=5)

        db_gone = True
        try:
            if db_created:
                with admin_engine.connect() as conn:
                    conn.execute(text(f'DROP DATABASE IF EXISTS "{e2e_db_name}" WITH (FORCE)'))
                    still_there = conn.scalar(
                        text("SELECT 1 FROM pg_database WHERE datname = :name"),
                        {"name": e2e_db_name},
                    )
                    db_gone = still_there is None
        finally:
            admin_engine.dispose()
            shutil.rmtree(tmp_dir, ignore_errors=True)
            tmp_gone = not tmp_dir.exists()
            print(f"CLEANUP_VERIFIED: db_gone={db_gone} tmp_gone={tmp_gone}")


if __name__ == "__main__":
    raise SystemExit(main())
