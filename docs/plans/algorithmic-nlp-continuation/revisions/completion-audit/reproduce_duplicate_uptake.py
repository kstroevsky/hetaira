import sys,json,tempfile
from pathlib import Path
root=Path(__file__).resolve().parents[5];sys.path[:0]=[str(root/'backend/src'),str(root/'backend/tests')]
from sqlalchemy.orm import Session
from prometheus_observatory.database import Base,create_configured_engine
from test_knowledge_flow import _knowledge_fixture
with tempfile.TemporaryDirectory(prefix='hetaira-uptake-audit-') as d:
 p=Path(d);engine=create_configured_engine('sqlite:///'+str(p/'audit.db'));Base.metadata.create_all(engine)
 with Session(engine,expire_on_commit=False) as session:
  corpus,identity,service,identity_id,run_id=_knowledge_fixture(session,p)
  before=service.payload(corpus.id,run_id=run_id)
  reused=next(x for x in before['events'] if x['event_type']=='REUSED' and x['subject_scope']=='PROPOSITION_MENTION')
  def counts(payload):
   s=next(x for x in payload['uptake_summaries'] if x['identity_reference']==reused['identity_reference']);return [(x['exposure_level'],x['first_uptake'],x['repeat_uptake'],x['denominator']) for x in s['strata']]
  a=counts(before)
  service.create_manual_event(corpus.id,run_id=run_id,event_type='REUSED',subject_scope=reused['subject_scope'],subject_id=reused['subject_id'],reviewer='audit-real-review-seam',actor_id=reused['actor_id'])
  after=service.payload(corpus.id,run_id=run_id);b=counts(after)
  out={'scenario':'Manual confirmed record on an existing deterministic REUSED span','before':a,'after':b,'same_source_revision_span':True,'finding':'No event-review identity API; same occurrence is treated as an additional repeat uptake','reproduced':sum(x[2] for x in b)==sum(x[2] for x in a)+1}
  print(json.dumps(out,indent=2));assert out['reproduced']
