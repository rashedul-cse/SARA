"""Time direct, two-key control-plane recovery. Conditions rotate within each pair."""
from live import *
import planner
def benchmark(call):
    data=[]
    for j,case in enumerate(json.loads(Path('projected_cases.json').read_text())):
        B,C=[cc.to_model(case[x]) for x in ['B','C']]
        cc.configure_model(B,C)
        P=sara.Cover(sara.effective(B)|sara.effective(C))
        def send(d,create=False):
            if create:return call('POST',path(d,False),d)
            doc=copy.deepcopy(d)
            doc['metadata']['resourceVersion']=call('GET',path(d))[1]['metadata']['resourceVersion']
            return call('PUT',path(d),doc)
        for d in case['C']:send(d,True)
        def check(docs):
            actual=[call('GET',path(d))[1] for d in docs]
            assert [cc.canonical(d) for d in actual]==[cc.canonical(d) for d in docs]
        options=[('prefix',False),('exact',False),('prefix',True),('exact',True)]
        for rep in range(5):
            pos=(j+rep)%4
            for method,fail in options[pos:]+options[:pos]:
                for d in case['C']:send(d)
                check(case['C'])
                time.sleep(.05)
                t=time.perf_counter()
                S=planner.final_only(B,C,P,True) if method=='prefix' else planner.plan(B,C,P,True)[0]
                t1=time.perf_counter()
                W=[d for d in case['B'] if cc.key_of(d) in S and not (fail and d['kind']=='ClusterRole')]
                for d in W:send(d)
                t2=time.perf_counter()
                T={cc.key_of(d):d for d in W}
                check([T.get(cc.key_of(d),d) for d in case['C']])
                tc=time.perf_counter()
                got=[decision(call,*q) for q in case['queries']]
                t3=time.perf_counter()
                predicted=P.uncovered(sara.effective(C|{k:B[k] for k in T}))
                assert len(predicted)==(len(got) if fail and method=='prefix' else 0)
                data.append(dict(pair=j,rep=rep,method=method,omission=int(fail),planned=len(S),applied=len(W),plan_ms=(t1-t)*1000,through_writes_ms=(t2-t)*1000,with_readback_ms=(tc-t)*1000,through_probes_ms=(t3-t)*1000,queries=len(got),allowed=sum(got),expected=len(predicted)))
    with open('latency.csv','w') as f:
        w=csv.DictWriter(f,fieldnames=data[0]);w.writeheader();w.writerows(data)
    for method,fail in options:
        a=[r for r in data if r['method']==method and r['omission']==fail]
        print(method,fail,'plans',len(a),'applied',sum(r['applied'] for r in a),'allowed',sum(r['allowed'] for r in a),'queries',sum(r['queries'] for r in a),'mismatched plans',sum(r['allowed']!=r['expected'] for r in a))
        for metric in ['through_writes_ms','through_probes_ms']:
            times=sorted(r[metric] for r in a)
            print(metric,'median, nearest-rank p95',st.median(times),times[28])
if __name__=='__main__':
    with control(sys.argv[1]) as call:benchmark(call)
