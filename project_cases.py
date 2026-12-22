"""Export only the two RBAC keys involved in each of the six affected date pairs.
Use local synthetic service accounts, retaining overlap and the actual role rules."""
from history import *
def export():
    done=set();cases=[]
    for r in map(json.loads,open('history_traces.jsonl')):
        if not r['witnesses'] or r['pair'] in done:continue
        done.add(r['pair'])
        cl,b,c=r['pair'].split('/')
        B,C=[load(d,cl) for d in [b,c]]
        witness=r['witnesses'][0]
        affected=witness['affected']
        keys=set(witness['failed'])|(set(r['greedy'])-set(r['exact']))
        assert len(keys)==2
        keep=sorted(k for k in B.keys()&C.keys() if code(k) in keys)
        assert len(keep)==2 and B[keep[1]]['roleRef']==C[keep[1]]['roleRef']
        name='local-history-'+str(len(cases))
        ids={};out=dict(pair=r['pair'],name=name)
        for a,X in [('B',B),('C',C)]:
            d=[cc.from_model(X[k]) for k in keep]
            for doc in d:doc['metadata']={'name':name}
            d[1]['roleRef']['name']=name
            d[1]["subjects"]=[s for s in d[1]["subjects"] if s["kind"]=="ServiceAccount"]
            for sub in d[1]['subjects']:
                assert sub['kind']=='ServiceAccount'
                k=tag((sub['kind'],sub['namespace'],sub['name']))
                sub['name']=ids.setdefault(k,name+'-dummy-'+str(len(ids)))
                sub['namespace']='default'
            out[a]=d
        out['queries']=[['system:serviceaccount:default:'+ids[x[1]],x[3],x[4],x[5]] for x in affected]
        cases.append(out)
    Path('projected_cases.json').write_text(json.dumps(cases,indent=2))
if __name__=='__main__':export()
