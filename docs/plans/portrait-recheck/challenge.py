"""Synthetic diagnostics for the interrupted draft, run from the project root.

No HTTP, model, real corpus or persistent database. Checks anchor identity,
coverage and ordered membership. Risk observations are printed, not asserted
as desirable behavior. A later fix may change these observations.
"""

import io
import json
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from prometheus_observatory import archive_search
from prometheus_observatory.archive_search import (
    ArchiveSearchRestartRequired,
    ArchiveSearchService,
)
from prometheus_observatory.database import Base, create_configured_engine
from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import Corpus, Message, SnapshotMessageRevision
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.workspace import WorkspaceService
from sqlalchemy import select
from sqlalchemy.orm import Session


def run(root):
    engine = create_configured_engine(f"sqlite:///{root / 'fixture.db'}")
    Base.metadata.create_all(engine)
    store = ContentAddressedStore(root / "objects")
    with Session(engine, expire_on_commit=False) as db:
        corpus = Corpus(name="Test", language="ru")
        other = Corpus(name="Other", language="ru")
        db.add_all([corpus, other])
        db.commit()
        data = json.loads(Path("backend/tests/fixtures/telegram.json").read_text())
        rows = [
            dict(data["messages"][0], id=i, text="обсуждаем книги")
            for i in range(1, 204)
        ]
        rows.append(
            dict(
                rows[0],
                id=204,
                date="2025-01-02T09:00:00+00:00",
                text="📗 редкая книга. Е\u0308лка\r\n100%_тест",
            )
        )
        data["messages"] = rows

        def ingest():
            obj = store.put_stream(io.BytesIO(json.dumps(data).encode()))
            return (
                ImportService(db)
                .import_object(
                    corpus, obj, "telegram.json", "application/json", "telegram"
                )
                .snapshot_id
            )

        first = ingest()
        service = ArchiveSearchService(db)

        def search(q, **kwargs):
            return service.search_page(corpus.id, q, snapshot_id=first, **kwargs)

        def all_hits(q, **kwargs):
            hits = []
            cursor = None
            for _ in range(210):
                page = search(q, cursor=cursor, **kwargs)
                hits.extend(page.hits)
                assert page.candidate_set_complete and page.has_more == bool(
                    page.next_cursor
                )
                if not page.has_more:
                    return [(v.message_id, v.revision_id) for v in hits]
                cursor = page.next_cursor
            raise AssertionError("cursor failed to terminate")

        members = db.execute(
            select(Message.external_id, Message.id, SnapshotMessageRevision.revision_id)
            .join(
                SnapshotMessageRevision,
                Message.id == SnapshotMessageRevision.message_id,
            )
            .where(SnapshotMessageRevision.snapshot_id == first)
        ).all()
        lookup = {int(i): (m, r) for i, m, r in members}
        assert len(lookup) == 204
        visible = WorkspaceService(db).messages(corpus.id, first)
        assert len(visible) == 200 and lookup[204][0] not in {m.id for m in visible}
        marked = search("📗 редкая", mode="phrase", candidate_cap=1).hits
        assert [(x.message_id, x.revision_id) for x in marked] == [lookup[204]]
        ordered = sorted(lookup[i] for i in range(1, 204))
        assert (
            all_hits("обсуждаем", limit=19)
            == all_hits("обсуждаем", limit=100)
            == ordered
        )
        inflections = all_hits("книгу", limit=97)
        assert len(inflections) == 204 and set(inflections) == set(lookup.values())
        assert len(search("100%_", mode="phrase").hits) == 1
        absent = search("никогданесуществовало")
        assert absent.status == "complete" and not absent.hits and not absent.has_more
        assert search("   ").status == "empty_query"
        assert search("книгу", candidate_cap=1).status == "partial"
        cursor = search("обсуждаем", limit=2).next_cursor
        assert cursor
        try:
            search("книга", cursor=cursor)
        except ArchiveSearchRestartRequired:
            pass
        else:
            raise AssertionError("silently reused cursor")
        try:
            service.search_page(other.id, "книга", snapshot_id=first)
        except ValueError:
            pass
        else:
            raise AssertionError("foreign snapshot accepted")
        checks = {
            "members": len(members),
            "workspace": len(visible),
            "tied": len(ordered),
            "inflected": len(inflections),
            "absent_hits": len(absent.hits),
        }
        observations = {
            "composed_hits": len(search("Ёлка", mode="phrase").hits),
            "decomposed_hits": len(search("Е\u0308лка", mode="phrase").hits),
            "stored_revision": marked[0].text,
            "source_string": rows[-1]["text"],
        }
        try:
            page = search(
                " ",
                date_from=datetime(2025, 2, 1, tzinfo=timezone.utc),
                date_to_exclusive=datetime(2025, 1, 1, tzinfo=timezone.utc),
            )
            observations["empty_inverted"] = page.status
        except ValueError:
            observations["empty_inverted"] = "rejected"
        with patch.object(archive_search, "SQLITE_SCAN_CAP", 3):
            limited = search("🌀")
            observations["tokenless_under_forced_scan_cap"] = [
                limited.status,
                limited.status_message,
                limited.scanned_message_count,
            ]
        rows[0]["reactions"] = [{"emoji": "👍", "count": 1}]
        second = ingest()
        assert second != first
        revision = db.scalar(
            select(SnapshotMessageRevision.revision_id).where(
                SnapshotMessageRevision.snapshot_id == second,
                SnapshotMessageRevision.message_id == lookup[1][0],
            )
        )
        db.expire_all()
        observations["reaction_only_reimport"] = {
            "new_snapshot": second != first,
            "same_text_revision": revision == lookup[1][1],
            "incoming_count": len(rows[0]["reactions"]),
            "message_metadata_count": len(
                db.get(Message, lookup[1][0]).raw_metadata["reactions"]
            ),
        }
        rows[-1]["text"] = "правка"
        third = ingest()
        assert search("редкая", mode="phrase").hits[0].revision_id == lookup[204][1]
        assert not service.search_page(corpus.id, "редкая", snapshot_id=third).hits
        assert search("обсуждаем", cursor=cursor).snapshot_id == first
        print(
            json.dumps(
                {"asserted_examples": checks, "observations": observations},
                ensure_ascii=False,
                indent=2,
            )
        )
    engine.dispose()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable Python assertions")
    with TemporaryDirectory() as directory:
        run(Path(directory))
