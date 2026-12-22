"""Summaries and end-to-end consistency checks for the new series."""
import pandas as pd, numpy as np, json
x=pd.read_csv('loss_plans.csv')
for obj,g in x.groupby('objective'):
    assert len(g)==960 and (g.exact>=g.aware).all() and (g.exact>=g.greedy).all()
    for k in ['greedy','aware']:
        gain=g.exact-g[k]
        org=g.assign(won=(gain>0)).groupby('seed').won.mean().to_numpy()
        draws=np.random.default_rng(2327).choice(org,size=(5000,60)).mean(1)
        print(obj,k,'wins',sum(gain>0),'total units',gain.sum(),'wins % and CI',np.round(100*np.r_[org.mean(),np.quantile(draws,[.025,.975])],2))
m=pd.read_csv('eligibility.csv')
assert len(m)==436
assert list(m[m.changed>0].groupby('gap').size())==[128,132,107]
print('exclusions',m[m.changed==0].groupby('gap').size().to_list())
z=[json.loads(s) for s in open('history_traces.jsonl')]
assert len(z)==1835
assert all(t['universal']==t['exact'] and t['filter_safe'] for t in z)
affected=[t for t in z if t['witnesses']]
print('witnesses',len(affected),'pairs',len({t['pair'] for t in affected}))
print('draws containing states with 11 / 6 grants', [sum(len(t['witnesses'][0]['affected'])==n for t in affected) for n in [11,6]])
d=pd.read_csv('live_decisions.csv')
print('first and later disagreements',len(d),(d.expected!=d['first']).sum(),(d.expected!=d.late).sum())
print('latency trials and decision sets')
l=pd.read_csv('latency.csv')
print(l.groupby(['method','omission'])[['queries','expected','allowed']].sum())
print('rejected',pd.read_csv('live_writes.csv').query("status==422").groupby('method').size())
print('full-size medians',pd.read_csv('scale.csv').groupby('method').ms.median())
