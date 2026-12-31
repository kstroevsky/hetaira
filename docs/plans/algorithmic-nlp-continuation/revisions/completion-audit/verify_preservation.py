"""Verify exact documentation construction and ledger preservation; not runtime correctness."""
from pathlib import Path
import hashlib,json,re,subprocess
REV=Path(__file__).resolve().parent
ROOT=Path(__file__).resolve().parents[5]
old='Status: canonical continuation plan, frozen after the requested review amendments and verification.'
new='Status: proposed completion revision; pending user acceptance. The frozen base remains the approved implementation direction.'
base=(REV/'base.md').read_text();candidate=(REV/'candidate.md').read_text()
assert candidate==base.replace(old,new,1)+(REV/'completion-steps.md').read_text()
assert (ROOT/'docs/algorithmic-nlp-completion-plan.md').read_bytes()==(REV/'candidate.md').read_bytes()
assert (ROOT/'docs/algorithmic-nlp-continuation-plan.md').read_bytes()==(REV/'base.md').read_bytes()
assert (ROOT/'docs/plans/algorithmic-nlp-continuation/revisions/review-amendments/target-ledger.json').read_bytes()==(REV/'source-ledger.json').read_bytes()
before={x['id']:x for x in json.loads((REV/'base-ledger.json').read_text())['requirements']}
after={x['id']:x for x in json.loads((REV/'target-ledger.json').read_text())['requirements']}
unchanged=[k for k in before if before[k]==after.get(k)];modified=[k for k in before if before[k]!=after.get(k)];added=[k for k in after if k not in before]
assert len(unchanged)==124 and modified==['BASE-00-00'] and len(added)==10
assert all(after[k]==v for k,v in before.items() if v['status']=='deferred')
assert sum(x['status']=='deferred' for x in after.values())==25
assert not [(x['id'],d) for x in after.values() for d in x['depends_on'] if d not in after]
assert all(x['normative_payload']['text'] in candidate for x in after.values() if x['id'].startswith('CLOSE-'))
assert subprocess.check_output(['git','diff','--binary'],cwd=ROOT)==(REV/'inherited.patch').read_bytes()
assert json.loads((REV/'mechanical-verification.json').read_text())['status']=='PASS'
assert 'historical END validation' in after['CLOSE-04']['normative_payload']['text']
report={'status':'PASS','candidate_sha256':hashlib.sha256(candidate.encode()).hexdigest(),'passes':{'delta':'All closure records and bounded FWD-01 repair appear with original dependencies and behavioral acceptance.','preservation':'Exact original text except proposal status; 124 original records unchanged, 1 amended, 10 added, zero removed.','negative_control':'All25 deferrals structurally identical; no A–F/first-PR/default/scientific-threshold changes.','cross_interface':'Live review/frozen consumption boundaries retained; snapshot/identity/event chronology/goal action validation and availability traced to their consumers.','standalone':'Original normative text plus explicit step dependencies, policy-freeze procedures and observable exits. FWD-01 closes goal ordering/validation and backfill/tie cases.'},'original_unchanged_records':124,'original_amended_records':modified,'added_records':added,'independent_review':'See separately hashed forward-verifier report; this is parent verification, not independent proof.','scope':'Proposal preservation/semantic review only; implementation and scientific gates not certified.'}
(REV/'semantic-verification.json').write_text(json.dumps(report,indent=2)+'\n')
state=json.loads((REV/'state.json').read_text());state['phase']='SEMANTIC_VERIFIED';state['validation_results']={'mechanical':'PASS','semantic':'PASS','independent':'PENDING'};state.setdefault('repair_attempts_by_finding',{}).update({'candidate_builder_root_path':1,'ledger_dependency_parser':1,'FWD-01':1});state['open_findings']=[]
(REV/'state.json').write_text(json.dumps(state,indent=2)+'\n')
print('Exact construction, original contracts/deferrals, ledger/dependencies, goal repair, inherited source diff: PASS')
