"""Universal greedy and exact selection, with the same feasible set."""
from sarakit import common as cc
import sara,planner,synthetic,experiments2 as exp
import csv,copy,random,statistics as st,zlib,json
from collections import defaultdict,Counter
from pathlib import Path

def order(k):return (sara.VELERO_ORDER.index(k[0]),k)
def conflicts(B,X,P,K):
    f,e,h=planner.conflicts(B,X,P,K)
    return sorted(set(K)-f,key=order),[frozenset(t) for t in e+h]
def greedy(free,E):
    adj=defaultdict(list)
    for e in E:
        for k in e:adj[k].append(e)
    S=set()
    for k in free:
        S.add(k)
        if any(e<=S for e in adj[k]):S.remove(k)
    return S
def targeted(free,E,req,kind,B,X,AC):
    # Add whole bundles, or single writes with the largest current coverage increment.
    # Tie order for bundles is the canonical binding order. For writes it is restore order.
    S=set()
    if kind=='services':
        for D in req:
            if D<=set(free) and not any(e<=S|D for e in E):S|=D
        return S
    # Every synthetic grant has concrete scope, resource, verb and group, and
    # a common unrestricted resource name. Use a bitset of covered target atoms.
    ids={p:1<<i for i,p in enumerate(sorted(AC))}
    bysub=defaultdict(list)
    for p in AC:bysub[p[0]].append(p)
    rules=[]
    for t,G in planner.tuples(B,X,free):
        pos={k for k,tag in t if tag=='B'}
        neg={k for k,tag in t if tag=='S' and k in free}
        mask=0
        for atom in G:
            for p in bysub[atom[0]]:
                if all(x==y or x=='*' for x,y in zip(atom[1:],p[1:])):mask|=ids[p]
        if mask:rules.append((pos,neg,mask))
    def score(T):
        mask=0
        for y,n,z in rules:
            if y<=T and not n&T:mask|=z
        return mask.bit_count()
    while True:
        rem=[k for k in free if k not in S and not any(e<=S|{k} for e in E)]
        if not rem:break
        k=max(rem,key=lambda k:score(S|{k}))
        if score(S|{k})<score(S):break
        S.add(k)
    assert score(S)==len(AC)-len(sara.Cover(sara.effective(X|{k:B[k] for k in S})).uncovered(AC))
    return S
def generate(seed,n=6):
    rng=random.Random(zlib.crc32(f"30-{seed}-0.5-base-{n}".encode()))
    B,u,t=synthetic.init_org(rng,n_ns=n,n_users=7*n)
    C=copy.deepcopy(B)
    for _ in range(int(15*n/6)):synthetic.churn_step(C,rng,u,t)
    return rng,B,C
def name(S):return '|'.join(map(cc.kstr,sorted(S)))
def main():
    data=[];examples=[];sizes=[]
    for seed in range(60):
        rng,B,C=generate(seed)
        AC=sara.effective(C);P=sara.Cover(AC);bundles=exp.bundles_of(C)
        sizes.extend(map(len,bundles))
        for i,(kind,X,bad) in enumerate(exp.scenarios(C,rng)):
            K=planner.candidates(B,X,True,bad)
            free,E=conflicts(B,X,P,K);G=greedy(free,E)
            need=(C.keys()-X.keys())|bad
            req=[set(d)&need for d in bundles if set(d)&need]
            assert planner.universally_safe(B,X,P,G)
            def value(S,obj):
                if obj=='objects':return len(S)
                if obj=='services':return sum(d<=S for d in req)
                return len(AC)-len(sara.Cover(sara.effective(X|{k:B[k] for k in S})).uncovered(AC))
            for obj in ['objects','permissions','services']:
                O,info=planner.plan(B,X,P,True,obj,AC=AC,bundles=[(sorted(d),1) for d in req],overwrite_keys=bad)
                L=G if obj=='objects' else targeted(free,E,req,obj,B,X,AC)
                assert planner.universally_safe(B,X,P,L) and planner.universally_safe(B,X,P,O)
                g,l,o=[value(z,obj) for z in (G,L,O)]
                assert o>=max(g,l)
                data.append(dict(seed=seed,draw=i,scenario=kind,objective=obj,candidates=len(K),free=len(free),edges=len(E),max_edge=max(map(len,E),default=0),denominator={'objects':len(K),'permissions':len(AC),'services':len(req)}[obj],greedy=g,aware=l,exact=o,gain=o-g,aware_gain=o-max(g,l),fixed_keys=name(G),aware_keys=name(L),exact_keys=name(O)))
        if seed%10==0:print('seed',seed,flush=True)
    with open('loss_plans.csv','w') as f:
        w=csv.DictWriter(f,fieldnames=data[0]);w.writeheader();w.writerows(data)
    print('bundle sizes',Counter(sizes))
    for obj in ['objects','permissions','services']:
        a=[r for r in data if r['objective']==obj]
        print(obj,len(a),sum(r['edges']>0 for r in a),sum(r['max_edge']>=3 for r in a))
        print('totals',[sum(r[k] for r in a) for k in ['denominator','greedy','aware','exact','gain','aware_gain']])
        for k in ['gain','aware_gain']:
            print(k, sum(r[k]>0 for r in a), len(set(r['seed'] for r in a if r[k]>0)),max(r[k] for r in a),Counter(r['scenario'] for r in a if r[k]))
if __name__=='__main__':main()
