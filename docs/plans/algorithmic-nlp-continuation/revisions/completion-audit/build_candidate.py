"""Rebuild the documentation proposal strictly from the locked base and appendix."""
from pathlib import Path
import hashlib,json,re,importlib.util
ROOT=Path(__file__).resolve().parents[5]
REV=Path(__file__).resolve().parent
SKILL=Path('/Users/kstroevsky/.codex/skills/lossless-plan-evolution')
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def write(p,x):p.write_text(json.dumps(x,ensure_ascii=False,indent=2)+'\n')
base=(REV/'base.md').read_text();ledger=json.loads((REV/'base-ledger.json').read_text());state=json.loads((REV/'state.json').read_text())
assert sha(REV/'base.md')==state['base_sha256']
old='Status: canonical continuation plan, frozen after the requested review amendments and verification.'
new='Status: proposed completion revision; pending user acceptance. The frozen base remains the approved implementation direction.'
assert base.count(old)==1
appendix=(REV/'completion-steps.md').read_text();assert appendix.startswith('## Completion audit and remaining delivery steps\n')
candidate=base.replace(old,new,1)+appendix
(ROOT/'docs/algorithmic-nlp-completion-plan.md').write_text(candidate)
(REV/'candidate.md').write_text(candidate)
base0=ledger['requirements'][0];assert base0['id']=='BASE-00-00';base0['normative_payload']['text']=base0['normative_payload']['text'].replace(old,new,1);base0['anchors']=[a.replace(old,new,1) for a in base0['anchors']]
base0['summary']='Proposed completion revision; pending acceptance; prior canonical implementation direction preserved.'
changes=[{'feedback_id':'CLOSE-STATUS','operation':'AMEND','requirement_ids':['BASE-00-00'],'payload_source':'feedback.md:user requests improved plan; skill requires acceptance distinction','allowed_sections':[['Algorithmic and statistical NLP roadmap']],'required_literals':[new],'allowed_new_numeric_tokens':[],'allowed_new_versioned_tokens':[],'reason':'Do not label an unaccepted proposal canonical.'}]
parts=re.split(r'(?m)(?=^### CLOSE-)',appendix)
for i,part in enumerate(parts):
 if i==0:
  ident='CLOSE-00';title='Completion audit and remaining delivery steps';path=['Algorithmic and statistical NLP roadmap',title];role='scope';depends=['PLAN-01','GOV-01','REL-01','TEST-01']
 else:
  heading=part.split('\n',1)[0];ident=re.search(r'CLOSE-\d+',heading).group();title=heading[4:];path=['Algorithmic and statistical NLP roadmap','Completion audit and remaining delivery steps',title];role='acceptance' if ident=='CLOSE-08' else 'evaluation' if ident=='CLOSE-09' else 'implementation';m=re.search(r'Dependencies: (.*?)\.',part);depends=re.findall(r'\b[A-Z]+-\d{2}(?:-[A-Z]+)?\b',m[1]) if m else []
 anchor=part.split('\n',1)[0]
 numbers=sorted(set(re.findall(r'\b\d+(?:\.\d+)?(?:%|/[\d.]+)?\b',part)));versions=sorted(set(re.findall(r'\b[A-Za-z][A-Za-z0-9_-]*(?:@\d+(?:\.\d+)*|[Vv]\d+|[-_]v\d+(?:\.\d+)*)\b',part)))
 payload={'text':part.strip(),'numeric_tokens':numbers,'versioned_tokens':versions,'ordering':'Closure repair order subordinate to preserved A–F and explicit dependencies','failure_action':'withhold applicable completion or claim; preserve history and typed unavailable reasons','scope':'Non-generative A–F completion; no scientific promotion or deferred activation'}
 ledger['requirements'].append({'id':ident,'status':'active','section':path,'summary':title,'role':role,'normative_payload':payload,'anchors':[part.strip()],'depends_on':depends})
 changes.append({'feedback_id':ident,'operation':'ADD','requirement_ids':[ident],'payload_source':'completion-steps.md plus documented repository audit and independent domain review','allowed_sections':[path],'required_literals':[anchor],'allowed_new_numeric_tokens':numbers,'allowed_new_versioned_tokens':versions,'reason':'Operationalize verified completion gaps within existing requirement scope.'})
if (REV/'repair-delta.json').exists():changes.extend(json.loads((REV/'repair-delta.json').read_text())['changes'])
write(REV/'target-ledger.json',ledger);delta={'schema_version':1,'base_sha256':state['base_sha256'],'scope':'User-authorized improved proposal; no changes beyond status and appended completion steps. Original contracts default NO_CHANGE.','changes':changes};write(REV/'delta.json',delta)
state.update(phase='PATCHING',candidate_sha256=sha(REV/'candidate.md'),delta_sha256=sha(REV/'delta.json'),completed_feedback_ids=[x['feedback_id'] for x in changes],new_steps=10);write(REV/'state.json',state)
print('candidate',sha(REV/'candidate.md'),'requirements',len(ledger['requirements']))
