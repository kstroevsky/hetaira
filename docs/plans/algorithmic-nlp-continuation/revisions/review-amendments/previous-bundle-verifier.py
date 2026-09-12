from pathlib import Path
import json,hashlib,collections,re
R=Path(__file__).resolve().parents[3];D=R/'docs/plans/algorithmic-nlp-continuation';C=R/'docs/algorithmic-nlp-continuation-plan.md'
h=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
manifest=json.loads((D/'source-manifest.json').read_text());inp=json.loads((D/'revision-input.json').read_text());target=json.loads((D/'target-ledger.json').read_text());base=json.loads((D/'base-ledger.json').read_text());delta=json.loads((D/'delta.json').read_text())
checks={}
checks['source_copies_match_frozen_hashes']=all(h(D/p)==v['sha256'] for p,v in manifest['sources'].items())
checks['original_repository_roadmap_unchanged']=h(R/'docs/algorithmic-nlp-roadmap.md')==manifest['sources']['base.md']['sha256']
checks['original_repository_ledger_unchanged']=h(R/'docs/algorithmic-nlp-requirements.json')==manifest['sources']['sources/original-ledger.json']['sha256']
checks['original_repository_verification_unchanged']=h(R/'docs/algorithmic-nlp-verification.json')==manifest['sources']['sources/original-verification.json']['sha256']
x=(D/'base.md').read_text()
for p in inp['patches']:
    assert x.count(p['before'])==1
    x=x.replace(p['before'],p['after'],1)
sections=list(dict.fromkeys(e['section'] for e in inp['entries']))
for section in sections:
    x+='\n## '+section+'\n\n'
    for e in inp['entries']:
        if e['section']==section:x+=f"**{e['id']} — {e['title']}.**\n\n{e['text']}\n\n"
x=x.rstrip()+'\n'
checks['candidate_equals_exact_base_plus_declared_payload']=x==C.read_text()
checks['all_40_numbered_audits_have_disposition']=set(a for e in inp['entries'] for a in e['audit_ids'])=={f'AUD-{i:02d}' for i in range(1,41)}
checks['every_source_area_has_baseline_and_deferred_child']=all(any(e['id']==f'NLP-{i:02d}-BASE' for e in inp['entries']) and any(e['id']==f'NLP-{i:02d}-LATER' for e in inp['entries']) for i in range(1,23))
ids={r['id'] for r in target['requirements']}; edges={r['id']:r.get('depends_on',[]) for r in target['requirements']}
checks['dependencies_resolve']=all(d in ids for a in edges.values() for d in a)
visited=set();stack=set()
def visit(node):
    if node in stack:raise ValueError('dependency cycle '+node)
    if node in visited:return
    stack.add(node)
    for dep in edges.get(node,[]):visit(dep)
    stack.remove(node);visited.add(node)
for node in edges:visit(node)
checks['dependencies_acyclic']=True
allowed={r for d in delta['changes'] for r in d['requirement_ids']}
bmap={r['id']:r for r in base['requirements']};tmap={r['id']:r for r in target['requirements']}
checks['base_records_unchanged_outside_delta']=all(tmap.get(i)==r or i in allowed for i,r in bmap.items())
checks['all_exact_payloads_anchored']=all(all(a in x for a in r.get('anchors',[])) for r in target['requirements'])
counts=dict(collections.Counter(r['status'] for r in target['requirements']))
report={'status':'PASS' if all(checks.values()) else 'FAIL','checks':checks,'candidate_sha256':h(C),'base_sha256':h(D/'base.md'),'counts':counts,'implemented_baseline_children':22,'source_areas':22,'audit_items_mapped':40,'interpretation':'Artifact coverage and proposed plan verification, not implementation or scientific validation.'}
(D/'supplemental-verification.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report,indent=2))
