"""Seeded create-only loss scenarios. Reuses the local rendered histories."""
from history import *
import copy
def run():
    rows=[]
    for r in csv.DictReader(open('per_cluster_closure.csv')):
        b,c,cl=r['backup'],r['current'],r['cluster']
        B,C=load(b,cl),load(c,cl)
        cc.configure_model(B,C)
        AB,AC=sara.effective(B),sara.effective(C)
        P=sara.Cover(AC);both=sara.Cover(AB|AC)
        pair='/'.join([cl,b,c])
        rng=random.Random('create/'+pair)
        allkeys=sorted(C)
        lostsets=[]
        for frac in [.25,.5]:
            for _ in range(2):lostsets.append(('random'+str(frac),set(rng.sample(allkeys,max(1,round(frac*len(C))))),set()))
        for kind,ks in [('roles',{'ClusterRole','Role'}),('bindings',{'RoleBinding','ClusterRoleBinding'}),('total',set(k[0] for k in allkeys)),('groups',{'Group'})]:
            lostsets.append((kind,{k for k in allkeys if k[0] in ks},set()))
        for _ in range(2):
            lost=set(rng.sample(allkeys,max(1,round(.25*len(C)))))
            pool=sorted(C.keys()-lost)
            bad=set(rng.sample(pool,min(len(pool),max(1,round(.25*len(pool))))))
            lostsets.append(('corrupt',lost,bad))
        for i,(kind,lost,bad) in enumerate(lostsets):
            X={k:v for k,v in C.items() if k not in lost}
            for k in bad:
                field='users' if k[0]=='Group' else ('subjects' if k[0].endswith('Binding') else 'rules')
                X[k]=dict(X[k]);X[k][field]=[]
            K=set(B)-X.keys()
            final=sara.effective({**B,**X})
            badatoms=P.uncovered(final);em=both.uncovered(final)
            assert em<=badatoms
            rows.append(dict(pair=pair,gap=int(r['gap_months']),scenario=kind,draw=i,lost='|'.join(map(code,sorted(lost))),flagged='|'.join(map(code,sorted(bad))),writes='|'.join(map(code,sorted(K))),emergent=len(em),stale=len(badatoms-em)))
    with open('create_series.csv','w') as f:
        w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
    for gap in [1,3,6]:
        a=[r for r in rows if r['gap']==gap]
        print(gap,len(a),Counter((r['emergent']>0,r['stale']>0) for r in a))
if __name__=='__main__':run()
