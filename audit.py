"""Check cluster identity, dates, denominators and sensitivity using the supplied tables."""
import csv
import statistics as st
from datetime import date
def load(file):
    with open(file + '.csv', newline='') as f:
        return list(csv.DictReader(f))
def month(s):
    d = date.fromisoformat(s)
    assert d.day == 1
    return d.year * 12 + d.month
manifest = load('build_manifest')
assert len(manifest) == 189 and all(r['status']=='ok' and r['kustomize']=='v4' for r in manifest)
snapshot = {(r['cluster'], r['month']) for r in manifest if r['month'] >= '2021-06-01'}
assert len(snapshot) == 183 and len({c for c,d in snapshot}) == 12
pairs = load('per_cluster_closure')
assert len(pairs) == 436 and len({r['cluster'] for r in pairs})==11
assert max(int(r['max_tuple_size']) for r in pairs)<=3
for h in (1,3,6):
    rows = [r for r in pairs if int(r['gap_months'])==h]
    observed = {(r['cluster'],r['backup'],r['current']) for r in rows}
    eligible = {(c,b,t) for c,b in snapshot for v,t in snapshot if c==v and month(t)-month(b)==h}
    assert len(observed)==len(rows) and observed == eligible
    cl = sorted({r['cluster'] for r in rows})
    def emergence(rs):
        return 100*st.mean(int(r['emergent_atoms'])>0 for r in rs)
    loo = [emergence([r for r in rows if r['cluster']!=c]) for c in cl]
    print(h,'months | pairs',len(rows),'clusters',len(cl),'median membership changes',st.median(int(r['group_membership_changes']) for r in rows))
    for key in ['stale_atoms','emergent_atoms','emergent_user_atoms']:
        pos = [r for r in rows if int(r[key])>0]
        print(key,'pairs',len(pos),'dates',len({r['current'] for r in pos}),'clusters',len({r['cluster'] for r in pos}))
    print('Any emergence (%), full and leave-one-cluster-out extremes', *(round(x,3) for x in [emergence(rows),min(loo),max(loo)]))
rb = load('per_cluster_rollback_summary')
for r in rb:
    assert int(r['runs']) == 5*int(r['cluster_pairs'])
    if r['strategy']=='final_only_update':
        n=int(r['runs'])
        compatible = [i for i in range(n+1) if abs(i/n-float(r['univ_unsafe']))<=0.00005]
        assert len(compatible)==1
        print('Greedy rollback',r['gap_months'],'months | compatible count at four decimals',compatible[0],'of',n)
