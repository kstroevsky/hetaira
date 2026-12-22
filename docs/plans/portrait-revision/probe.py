"""Run from repository root with PYTHONPATH=backend/src using backend/.venv/bin/python."""
import io, json, tempfile
from pathlib import Path
from sqlalchemy.orm import Session
from prometheus_observatory.database import Base, create_configured_engine
from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import Corpus
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.archive_search import ArchiveSearchService, ArchiveSearchRestartRequired

with tempfile.TemporaryDirectory() as td:
    engine = create_configured_engine("sqlite:///" + td + "/db")
    Base.metadata.create_all(engine)
    store = ContentAddressedStore(Path(td)/"objects")
    with Session(engine, expire_on_commit=False) as session:
        c = Corpus(name="Test",language="ru")
        session.add(c)
        session.commit()
        data = json.loads(Path("backend/tests/fixtures/telegram.json").read_text())
        data["messages"] = [dict(data["messages"][0], id=i, text="обсуждаем книги" if i<204 else "📗 редкая книга") for i in range(1,205)]
        data["messages"][-1]["date"]="2025-01-02T09:00:00+00:00"
        def ingest():
            obj=store.put_stream(io.BytesIO(json.dumps(data).encode()))
            return ImportService(session).import_object(c,obj,"telegram.json","application/json","telegram").snapshot_id
        old=ingest()
        svc=ArchiveSearchService(session)
        def search(q,**kw):
            return svc.search_page(c.id,q,**kw)
        print("facets",len(svc.facets(c.id)["participants"]))
        print("late phrase",search("📗 редкая",mode="phrase",candidate_cap=1).hits[0].text)
        print("inflection",len(search("книгу",limit=100).hits))
        p=search("обсуждаем",limit=100)
        ids=[]
        while True:
            ids.extend(h.message_id for h in p.hits)
            if not p.next_cursor: break
            p=search("обсуждаем",limit=100,cursor=p.next_cursor)
        print("tied rows",len(ids),len(set(ids)))
        try: search("книга",cursor=search("обсуждаем",limit=1).next_cursor)
        except ArchiveSearchRestartRequired: print("changed query restart")
        data["messages"][-1]["text"]="правка"
        new=ingest()
        print("phrase old/new",*[len(search("📗",mode="phrase",snapshot_id=s).hits) for s in (old,new)])
        print("empty, absent, capped",search(" ").status,search("xyz").status,search("книгу",candidate_cap=1).status)
