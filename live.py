"""RBAC probes on a new loopback-only test control plane. No external kubeconfig."""
from control import control
from sarakit import common as cc
import sara,copy,time,sys,json,csv,statistics as st
from pathlib import Path
from collections import Counter
def fixture(key,version):
    return cc.load_yaml(next(Path('scenarios').glob(key+'-*'))/(version+'.yaml'))
def path(d,one=True):
    md=d['metadata'];ns=md.get('namespace')
    base='/apis/rbac.authorization.k8s.io/v1/'+('namespaces/'+ns+'/' if ns else '')+d['kind'].lower()+'s'
    return base+('/'+md['name'] if one else '')
def decision(call,user,group,res,verb,ns='default',members=()):
    a,_,sub=res.partition('/')
    attr={'namespace':ns,'verb':verb,'group':group,'resource':a}
    if sub:attr['subresource']=sub
    data={'apiVersion':'authorization.k8s.io/v1','kind':'SubjectAccessReview','spec':{'user':user,'groups':list(members),'resourceAttributes':attr}}
    code,r,elapsed=call('POST','/apis/authorization.k8s.io/v1/subjectaccessreviews',data)
    assert not r['status'].get('evaluationError'),r['status']
    return r['status']['allowed']
def expected(docs,q):
    u,g,r,v,ns,groups=q
    X=cc.to_model(docs)
    cc.configure_model(X,X)
    if u.startswith('system:serviceaccount:'):
        _,_,n,name=u.split(':');sub=('ServiceAccount',n,name)
    else:sub=('User','',u)
    P=sara.Cover(sara.effective(X))
    return any(P.covers((s,ns,g,r,v,'*')) for s in [sub]+[('Group','',x) for x in groups])
def main(call):
    print('version',call('GET','/version')[1]['gitVersion'],flush=True)
    rows=[];writes=[]
    def write(d,mode='POST',reject=False):
        body=copy.deepcopy(d);uri=path(d,mode!='POST')
        if mode=='PUT':
            body['metadata']['resourceVersion']=call('GET',uri)[1]['metadata']['resourceVersion']
        mime='application/merge-patch+json' if mode=='PATCH' else 'application/json'
        status,a,ms=call(mode,uri,body if mode!='DELETE' else None,mime,(422,) if reject else (200,201,202))
        if reject:assert 'roleRef' in a['message']
        writes.append(dict(case=case,rep=rep,kind=d['kind'],method=mode,status=status,ms=ms))
        return ms
    def probe(state,docs,queries,mark=None):
        # The first sweep begins immediately. Recheck at least 250 ms after the starting mark.
        if mark is None:mark=time.perf_counter()
        first=[decision(call,*q) for q in queries]
        t=(time.perf_counter()-mark)*1e3
        time.sleep(max(0,.25-t/1000))
        late=[decision(call,*q) for q in queries]
        delay=(time.perf_counter()-mark)*1e3
        for q,i,l in zip(queries,first,late):
            rows.append(dict(case=case,rep=rep,state=state,user=q[0],api=q[1],resource=q[2],verb=q[3],groups=','.join(q[5]),expected=int(expected(docs,q)),first=int(i),late=int(l),first_sweep_ms=t,late_sweep_ms=delay))
    case='t1';rep=-1
    B,C=[fixture('t1',s) for s in 'BC']
    # Use two native API resources for the paper's abstract reports and invoices.
    ns=C[0]['metadata']['namespace']
    call('POST','/api/v1/namespaces',{'apiVersion':'v1','kind':'Namespace','metadata':{'name':ns}})
    for d,g,r in [(B[0],'apps','deployments'),(C[0],'batch','jobs')]:
        d['rules'][0].update(apiGroups=[g],resources=[r])
    queries=[(u[1]['subjects'][0]['name'],g,r,'get',ns,()) for u in (B,C) for g,r in [('apps','deployments'),('batch','jobs')]]
    for d in C:write(d)
    probe('start',C,queries)
    for rep in range(20):
        i=rep%2
        case='role-first' if i==0 else 'binding-first'
        write(B[i],'PUT')
        docs=list(C);docs[i]=B[i]
        probe('intermediate',docs,queries)
        write(B[1-i],'PUT')
        probe('complete',B,queries)
        for d in C:write(d,'PUT')
        probe('reset',C,queries)
    case='t4';rep=-1
    B,C=[fixture('t4',s) for s in 'BC']
    for d in C:write(d)
    queries=[('t4-roleref.erin','',r,'get','default',()) for r in ('pods','configmaps')]
    probe('start',C,queries)
    for rep in range(10):
        write(B[-1],['PUT','PATCH'][rep%2],True)
        probe('rejected',C,queries)
        assert call('GET',path(C[-1]))[1]['roleRef']==C[-1]['roleRef']
    case='t3';rep=-1
    B,C=[fixture('t3',s) for s in 'BC']
    for d in C[:2]:write(d)
    queries=[('t3-group-agg.u','','secrets','get','default',g) for g in [(),('t3-group-agg.g',)]]
    probe('start',C[:2],queries)
    settling=[]
    for rep in range(10):
        for on in [True,False]:
            write(B[0],'POST' if on else 'DELETE')
            t=time.perf_counter()
            first=[decision(call,*q) for q in queries]
            elapsed=(time.perf_counter()-t)*1000
            while bool(call('GET',path(C[0]))[1].get('rules'))!=on:
                if time.perf_counter()-t>8:raise RuntimeError('aggregation timeout')
                time.sleep(.005)
            settle=1000*(time.perf_counter()-t)
            settling.append(dict(rep=rep,action='add' if on else 'remove',observed_ms=settle))
            time.sleep(max(.02,.25-settle/1000))
            late=[decision(call,*q) for q in queries]
            delay=(time.perf_counter()-t)*1000
            docs=C[:2]+([B[0]] if on else [])
            for q,i,l in zip(queries,first,late):
                rows.append(dict(case=case,rep=rep,state='add' if on else 'remove',user=q[0],api=q[1],resource=q[2],verb=q[3],groups=','.join(q[5]),expected=int(expected(docs,q)),first=int(i),late=int(l),first_sweep_ms=elapsed,late_sweep_ms=delay))
    for rep,record in enumerate(json.loads(Path('projected_cases.json').read_text())):
        case='historical'
        B,C=record['B'],record['C']
        for d in C:write(d)
        queries=[tuple(q)+('default',()) for q in record['queries']]
        probe('current',C,queries)
        write(B[1],'PUT')
        probe('omitted-role',[C[0],B[1]],queries)
        write(B[0],'PUT')
        probe('backup',B,queries)
    for name,values in [('live_decisions',rows),('live_writes',writes),('live_settling',settling)]:
        with open(name+'.csv','w') as f:
            w=csv.DictWriter(f,fieldnames=values[0]);w.writeheader();w.writerows(values)
    print('decisions',len(rows))
    for case,state in dict.fromkeys((r['case'],r['state']) for r in rows):
        a=[r for r in rows if r['case']==case and r['state']==state]
        print(case,state,len(a),'allowed',sum(r['expected'] for r in a),'mismatch first/late',sum(r['expected']!=r['first'] for r in a),sum(r['expected']!=r['late'] for r in a))
    for k in ['add','remove']:
        a=[r['observed_ms'] for r in settling if r['action']==k]
        print(k,'median,max',st.median(a),max(a))
    print('write status',Counter(r['status'] for r in writes))
    for k in ['role-first','binding-first','t4','historical']:
        a=[r['ms'] for r in writes if r['case']==k and r['method'] in ['PUT','PATCH']]
        print(k,'median,max API write time',st.median(a),max(a))
if __name__=='__main__':
    with control(sys.argv[1]) as call:main(call)
