"""Seeded reanalysis. After render.py, run from the analysis directory."""
from sarakit import common as cc
from compare import order,greedy
import sara,planner, json, csv,hashlib,random
from functools import lru_cache
from pathlib import Path
from collections import Counter
def tag(x):
    return hashlib.sha256(str(x).encode()).hexdigest()[:16]
def code(k):return k[0]+'-'+tag(k)
@lru_cache(None)
def load(date,cluster):
    docs=json.loads((Path('../rendered')/date/(cluster+'.json')).read_text())
    assert len({cc.key_of(d) for d in docs})==len(docs)
    return cc.to_model(docs)
def rules(B,C,keys,P):
    for t,g in planner.tuples(B,C,keys):
        bad=P.uncovered(g)
        if not bad:continue
        y=frozenset(k for k,v in t if v=='B')
        n=frozenset(k for k,v in t if v=='S' and k in keys)
        assert y
        yield y,n,bad
def grants(atoms):
    return sorted([a[0][0],tag(a[0]),'cluster' if a[1]=='*' else 'namespace-'+tag(a[1]),*a[2:5],('*' if a[5]=='*' else tag(a[5]))] for a in atoms)
def trace(B,C,P,K,clauses,pair,draw):
    def denied(S):
        return any(y<=S and not n&S for y,n,g in clauses)
    F={next(iter(y)) for y,n,g in clauses if len(y)==1}
    E=[y for y,n,g in clauses if len(y)>1 and not y&F]
    G=set()
    for k in sorted(K,key=order):
        if not denied(G|{k}):G.add(k)
    U=greedy(sorted(K-F,key=order),E)
    O=planner.plan({k:B[k] for k in K},C,P,True)[0]
    assert not any(y<=O or y<=U for y,n,g in clauses)
    assert not denied(G) and len(O)>=len(U)
    hits=[]
    if any(y<=G for y,n,g in clauses):
        # All successful except the required surviving keys of one witness.
        for fail in sorted({n&G for y,n,g in clauses if y<=G},key=lambda f:sorted(f)):
            assert fail
            final=C|{k:B[k] for k in G-fail}
            bad=P.uncovered(sara.effective(final))
            assert bad
            hits.append(dict(failed=sorted(map(code,fail)),successful=sorted(map(code,G-fail)),affected=grants(bad)))
    def sequence(S):return [code(k) for k in sorted(S,key=order)]
    return dict(pair=pair,draw=draw,requested=sequence(K),greedy=sequence(G),universal=sequence(U),exact=sequence(O),filter_safe=not any(y<=K-F for y in E),unchecked_unsafe=any(y<=K for y,n,g in clauses),witnesses=hits)
def main():
    incl=[];alltr=[];empty=0
    for idx,r in enumerate(csv.DictReader(open('per_cluster_closure.csv'))):
        b,c,cl=r['backup'],r['current'],r['cluster']
        B,C=load(b,cl),load(c,cl)
        cc.configure_model(B,C)
        P=sara.Cover(sara.effective(B)|sara.effective(C))
        common=B.keys()&C.keys()
        changed=sorted(k for k in common if B[k]['sig']!=C[k]['sig'])
        pair='/'.join([cl,b,c])
        incl.append(dict(pair=pair,gap=int(r['gap_months']),changed=len(changed),added=len(C.keys()-B.keys()),removed=len(B.keys()-C.keys()),reason='included' if changed else 'no_changed_common_key'))
        if changed:
            clauses=list(rules(B,C,set(changed),P))
            for i in range(5):
                rng=random.Random('SARA3/'+pair+'/'+str(i))
                K=set(rng.sample(changed,(len(changed)+1)//2))
                row=trace(B,C,P,K,clauses,pair,i)
                row['gap']=int(r['gap_months'])
                alltr.append(row)
        if idx%50==0:print(idx,flush=True)
    with open('eligibility.csv','w') as f:
        w=csv.DictWriter(f,fieldnames=incl[0]);w.writeheader();w.writerows(incl)
    with open('history_traces.jsonl','w') as f:
        for t in alltr:f.write(json.dumps(t,sort_keys=True)+'\n')
    for h in (1,3,6):
        a=[t for t in alltr if t['gap']==h];v=[t for t in a if t['witnesses']]
        print(h,'n',len(a),'greedy unsafe',len(v),'pairs',len({t['pair'] for t in v}),'unchecked',sum(t['unchecked_unsafe'] for t in a),'filter unsafe',sum(not t['filter_safe'] for t in a))
        print('total sizes', [sum(len(t[k]) for t in a) for k in ['requested','greedy','universal','exact']])
        print(Counter(t['pair'] for t in v))
    print('empty selectors',sum(s=={} for r in csv.DictReader(open('build_manifest.csv')) for o in load(r['month'],r['cluster']).values() for s in (o.get('agg') or [])))
if __name__=='__main__':main()
