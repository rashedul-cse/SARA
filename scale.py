"""Paired synthetic timing at 6,149 objects. Rotating run order."""
from compare import *
import time
def incremental(B,X,P,K):
    adj=defaultdict(list)
    for t,g in planner.tuples(B,X,K):
        if P.uncovered(g):
            y={k for k,v in t if v=='B'}
            n={k for k,v in t if v=='S'}
            assert y
            for k in y:adj[k].append((y,n))
    S=set()
    for k in sorted(K,key=order):
        S.add(k)
        if any(yes<=S and not no&S for yes,no in adj[k]):S.remove(k)
    return S
def main():
    data=[]
    for seed in range(10):
        rng,B,C=generate(seed,768); P=sara.Cover(sara.effective(C))
        assert len(C)==6149
        for j,(kind,X,bad) in enumerate(exp.scenarios(C,rng,draws=1,corrupt_draws=1)):
            if kind not in ['random_25','total_loss','corrupt_25']:continue
            tasks=['prefix','universal','exact']
            start=(seed+j)%3
            variants={}
            for method in tasks[start:]+tasks[:start]:
                t=time.perf_counter()
                if method=='exact':S=planner.plan(B,X,P,True,overwrite_keys=bad)[0]
                else:
                    K=planner.candidates(B,X,True,bad)
                    if method=='prefix':S=incremental(B,X,P,K)
                    else:S=greedy(*conflicts(B,X,P,K))
                ms=1000*(time.perf_counter()-t)
                variants[method]=S
                data.append(dict(seed=seed,scenario=kind,n=len(C),method=method,ms=ms,writes=len(S)))
            for method,S in variants.items():
                assert not P.uncovered(sara.effective(X|{k:B[k] for k in S}))
                if method!='prefix':assert planner.universally_safe(B,X,P,S)
            assert len(variants['exact'])>=len(variants['universal'])
        print(seed,flush=True)
    with open('scale.csv','w') as f:
        w=csv.DictWriter(f,fieldnames=data[0]);w.writeheader();w.writerows(data)
    for method in tasks:
        print(method,st.median(r['ms'] for r in data if r['method']==method))
if __name__=='__main__':main()
