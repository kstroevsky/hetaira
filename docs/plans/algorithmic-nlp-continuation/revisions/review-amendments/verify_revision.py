"""Verify the exact amendment artifact; this is not a software/scientific test suite."""
from pathlib import Path
import collections
import hashlib
import json
import re

D = Path(__file__).resolve().parent
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
read = lambda name: json.loads((D / name).read_text())
source = read('source-manifest.json')
base = (D / 'base.md').read_text()
candidate = (D / 'candidate.md').read_text()
revision = read('revision-input.json')
bl = read('base-ledger.json')
tl = read('target-ledger.json')
bm = {r['id']: r for r in bl['requirements']}
tm = {r['id']: r for r in tl['requirements']}
delta = read('delta.json')
checks = {}
checks['locked_source_hashes'] = all(sha(D / name) == r['sha256'] for name, r in source.items())
checks['reviewed_base_hash'] = sha(D / 'base.md') == revision['base_sha256'] == 'b3ef2110e2d7f077f72df726e85a0f1d81069fded809b005a9d43c78a6cc0711'
x = base
for p in revision['patches']:
    assert x.count(p['before']) == 1, p['feedback_id']
    value = p['after'] + p['before'] if p['operation'] == 'insert_before' else p['after']
    x = x.replace(p['before'], value, 1)
checks['exact_base_plus_declared_delta'] = x == candidate
hb = (D / 'higher-roadmap-base.md').read_text()
hc = (D / 'higher-roadmap-candidate.md').read_text()
checks['higher_roadmap_exact_unchanged_prefix_and_append'] = hc == hb + revision['higher_roadmap_append']
authorized = {i for c in delta['changes'] for i in c['requirement_ids']}
checks['unamended_records_structurally_identical'] = all(tm.get(i) == r for i, r in bm.items() if i not in authorized)
checks['no_inherited_requirement_removed'] = set(bm) <= set(tm)
checks['all_full_anchors_present'] = all(all(a in candidate for a in r['anchors']) for r in tl['requirements'])
checks['all_original_audit_ids_retained'] = {a for r in bm.values() for a in r.get('audit_ids', [])} <= {a for r in tm.values() for a in r.get('audit_ids', [])}
checks['new_deferred_causal_not_activated'] = tm['DEFER-CAUSAL']['status'] == 'deferred' and 'no causal implementation in A–F' in tm['DEFER-CAUSAL']['normative_payload']['text']
for name in ['PLAN-01', 'GOV-02', 'REF-01', 'FIX-01', 'FIX-02', 'FIX-03', 'TEST-01', 'DEFER-LLM', 'DEFER-CALIBRATION']:
    checks['preserved_' + name] = tm[name] == bm[name] and all(a in candidate for a in bm[name]['anchors'])
checks['all_source_area_inventory_unchanged'] = all(tm[i] == r for i, r in bm.items() if i.startswith('NLP-') and (i.endswith('-BASE') or i.endswith('-LATER')))
expected = {
    'implementation_state': ['PLANNED', 'PARTIAL', 'IMPLEMENTED'],
    'method_role': ['BASELINE', 'CHALLENGER', 'PRODUCTION'],
    'evaluation_state': ['UNEVALUATED', 'REFERENCE_EVALUATED', 'VALIDATED'],
    'promotion_state': ['PROVISIONAL', 'PROMOTED', 'RETIRED'],
    'contract_state': ['UNSPECIFIED', 'CONTRACT_DEFINED'],
}
gov = tm['GOV-01']['normative_payload']['text']
observed = {k: [x.strip() for x in v.split(',')] for k, v in re.findall(r'^(\w+): \[([^]]+)\]$', gov, re.M)}
checks['exact_five_orthogonal_schema_axes'] = observed == expected == tm['GOV-01']['normative_payload']['lifecycle_schema']
def fields(req, name):
    body = tm[req]['normative_payload']['text']
    match = re.search(re.escape(name) + r' \{\n([^}]+)\n\}', body)
    return [line.strip() for line in match.group(1).splitlines()] if match else []
checks['exact_environment_manifest_fields'] = fields('RUN-04', 'ExecutionEnvironmentManifest') == ['git_commit','dependency_lock_hash','python_version','os','architecture','numeric_backend','thread_configuration','hardware','model_runtime_versions','deterministic_expected','determinism_notes']
checks['exact_drift_manifest_fields'] = fields('REF-03', 'ReferenceDriftCheck') == ['original_judgment','repeated_judgment','washout_period','codebook_version','annotator_identity','exact_match','endpoint_match','disagreement_reason']
checks['all_ten_feedback_items_mapped'] = set(c['feedback_id'] for c in delta['changes']) | set(c['feedback_id'] for c in read('higher-delta.json')['changes']) == {f'AMEND-{i:02d}' for i in range(1, 11)} | {'AMEND-FREEZE'}
edges = {i: r.get('depends_on', []) for i, r in tm.items()}
checks['dependencies_resolve'] = all(d in tm for ds in edges.values() for d in ds)
stack = set()
done = set()
def visit(n):
    if n in stack:
        raise ValueError('dependency cycle ' + n)
    if n in done:
        return
    stack.add(n)
    for d in edges[n]:
        visit(d)
    stack.remove(n)
    done.add(n)
for i in edges:
    visit(i)
checks['dependencies_acyclic'] = True
result = {
    'status': 'PASS' if all(checks.values()) else 'FAIL',
    'base_sha256': sha(D / 'base.md'),
    'candidate_sha256': sha(D / 'candidate.md'),
    'higher_roadmap_candidate_sha256': sha(D / 'higher-roadmap-candidate.md'),
    'checks': checks,
    'ledger_counts': {**{'active': 0, 'deferred': 0, 'superseded': 0}, **dict(collections.Counter(r['status'] for r in tm.values()))},
    'unchanged_base_requirement_records': sum(tm.get(i) == r for i, r in bm.items()),
    'modified_base_requirement_records': [i for i, r in bm.items() if tm.get(i) != r],
    'added_requirements': sorted(set(tm) - set(bm)),
    'limitation': 'Document preservation/schema check, not implementation validation.',
}
(D / 'supplemental-verification.json').write_text(json.dumps(result, indent=2) + '\n')
print(json.dumps(result, indent=2))
raise SystemExit(0 if result['status'] == 'PASS' else 1)
