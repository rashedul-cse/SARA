"""Regression checks for selector semantics and singleton filtering."""
from compare import *
def selectors():
    matches=sara.selector_matches
    assert matches({}, {}) and matches({}, {'x':'1'})
    assert not matches(None, {})
    assert matches({'matchLabels':{},'matchExpressions':[]},{'x':'y'})
    assert not matches({'matchLabels':{'x':'1'}},{})
    assert matches({'matchExpressions':[{'key':'x','operator':'DoesNotExist'}]}, {})
    assert not matches({'matchExpressions':[{'key':'x','operator':'In','values':['y']}]},{'x':'x'})
    assert matches({'matchExpressions':[{'key':'x','operator':'NotIn','values':['y']}]},{})
    try:matches({'matchExpressions':[{'key':'x','operator':'bad'}]}, {})
    except ValueError:pass
    else:raise AssertionError('invalid selector accepted')
    b=synthetic.binding('ClusterRoleBinding','','read',('ClusterRole','a'),['reader'])
    a=synthetic.role('ClusterRole','','a',[],agg=[{}])
    m=synthetic.role('ClusterRole','','m',[{'apiGroups':[''],'resources':['configmaps'],'verbs':['get']}])
    X={('ClusterRoleBinding','','read'):b,('ClusterRole','','a'):a}
    B={('ClusterRole','','m'):m}
    assert len(sara.effective(X|B))==1
    assert planner.plan(B,X,sara.Cover(set()))[0]==set()
    a['agg']=[]
    assert not sara.effective(X|B)
    assert planner.plan(B,X,sara.Cover(set()))[0]==set(B)
    num=0
    for path in Path('scenarios').glob('*/*.yaml'):
        for doc in cc.load_yaml(path):
            for s in (doc.get('aggregationRule') or {}).get('clusterRoleSelectors',[]):num+=s=={}
    print('Selector checks passed. Empty selectors in supplied scenario manifests',num)
def filters():
    rows=[]
    for h in [7,30,90]:
        for i in range(60):
            rng=random.Random(10000*h+i)
            B,u,t=synthetic.init_org(rng,n_users=42);C=copy.deepcopy(B)
            for _ in range(h//2):synthetic.churn_step(C,rng,u,t)
            cc.configure_model(B,C);P=sara.Cover(sara.effective(B)|sara.effective(C))
            changed=sorted(k for k in B if B[k]['sig']!=C[k]['sig'])
            K=rng.sample(changed,(len(changed)+1)//2)
            F={k for k in K if not P.uncovered(sara.effective(C|{k:B[k]}))}
            U=greedy(*conflicts(B,C,P,K))
            O=planner.plan({k:B[k] for k in K},C,P,True)[0]
            assert F==U==O and planner.universally_safe(B,C,P,F)
            rows.append(dict(h=h,seed=10000*h+i,requested=len(K),kept=len(F),keys=name(K),selected=name(F)))
        print(h,'requested, retained',sum(r['requested'] for r in rows[-60:]),sum(r['kept'] for r in rows[-60:]))
    with open('filter.csv','w') as f:
        w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
if __name__=='__main__':selectors();filters()
