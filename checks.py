"""Offline model checks only. Run from this directory with Python 3.12."""
from pathlib import Path
from sarakit import common as cc
import sara,planner,synthetic
import csv,random,copy,json,time,itertools,statistics
from collections import defaultdict
from functools import lru_cache
def scenario(p):
 s=json.loads((p/'spec.json').read_text())
 B,C=[cc.to_model(cc.load_yaml(p/(a+'.yaml'))) for a in 'BC']
 cc.configure_model(B,C)
 ex={(tuple(x[0]),*x[1:]) for x in s['extra_allowed']}
 P=sara.Cover(sara.effective(C) | (sara.effective(B) if s['policy']=='union' else set()) | ex)
 R={cc.kparse(x) for x in s['rollback']}
 return {k:B[k] for k in R},C,P
def clauses(B,C,P,K):
 K=set(K)
 for tk,g in planner.tuples(B,C,K):
  if P.uncovered(g):
   yield (frozenset(k for k,t in tk if t=='B'),frozenset(k for k,t in tk if t=='S' and k in K))
def inc(B,C,P):
 # Cache only the unsafe tuples, indexed by the write that might activate them.
 adj=defaultdict(list)
 for y,n in clauses(B,C,P,B):
  assert y
  for k in y:adj[k].append((y,n))
 X=set()
 for k in sorted(B,key=lambda k:(sara.VELERO_ORDER.index(k[0]),k)):
  X.add(k)
  if any(y<=X and not (n&X) for y,n in adj[k]):X.remove(k)
 return X
def risk(B,C,P,S,q):
 @lru_cache(None)
 def prob(F):
  if not F:return 0.
  if (frozenset(),frozenset()) in F:return 1.
  k=min(set().union(*(y|n for y,n in F)))
  return (1-q)*prob(frozenset((y-{k},n) for y,n in F if k not in n))+q*prob(frozenset((y,n-{k}) for y,n in F if k not in y))
 return prob(frozenset(clauses(B,C,P,S)))
def invalid(B,C):
 return {k for k in B if k in C and k[0].endswith('Binding') and B[k]['roleRef']!=C[k]['roleRef']}
def check(B,C,P,name):
 rows=[]
 for typ,fn in [('greedy',lambda:planner.final_only(B,C,P,True)),('incremental',lambda:inc(B,C,P)),('SARA',lambda:planner.plan(B,C,P,True)[0])]:
  t=time.perf_counter(); S=fn(); ms=1e3*(time.perf_counter()-t)
  if typ=='greedy':base=S
  if typ=='incremental':assert S==base
  if typ=='SARA':assert not list(clauses(B,C,P,S))
  S2=S-invalid(B,C)
  row=dict(case=name,method=typ,ops=len(S),rejected=len(S)-len(S2),unsafe=int(bool(list(clauses(B,C,P,S)))),ms=ms)
  for q in (0,.001,.01,.05,.1,.2):
   row[str(q)]=risk(B,C,P,S2,q)
  if len(S2)<=8:
   a=0.
   for i in range(len(S2)+1):
    for subset in itertools.combinations(sorted(S2),i):
     if P.uncovered(sara.effective(C|{k:B[k] for k in subset})):a+=.9**i*.1**(len(S2)-i)
   assert abs(row['0.1']-a)<1e-9
  rows.append(row)
 return rows
def main():
 rows=[]
 for p in sorted(Path('scenarios').glob('t*')):
  B,C,P=scenario(p)
  if not B:
   B,C=[cc.to_model(cc.load_yaml(p/(k+'.yaml'))) for k in 'BC']
   print(p.name,'immutable changes:',len(invalid(B,C)));continue
  K=sorted(B);ok=0
  for i in range(len(K)+1):
   for subset in itertools.combinations(K,i):
    ok+=not bool(P.uncovered(sara.effective(C|{k:B[k] for k in subset})))
  print(p.name,len(B),ok, 'safe endpoint subsets, max tuple',max(len(t) for t,g in planner.tuples(B,C,B)), 'selected',len(planner.plan(B,C,P,True)[0]))
 for p in sorted(Path('scenarios').glob('*-rollback')):
  rows+=check(*scenario(p),p.name)
 for h in (7,30,90):
  for i in range(60):
   rng=random.Random(10000*h+i)
   B,u,t=synthetic.init_org(rng,n_users=42);C=copy.deepcopy(B)
   for j in range(h//2):synthetic.churn_step(C,rng,u,t)
   cc.configure_model(B,C);P=sara.Cover(sara.effective(B)|sara.effective(C))
   changed=sorted(k for k in B if B[k]['sig']!=C[k]['sig'])
   K=rng.sample(changed,(len(changed)+1)//2)
   rows+=check({k:B[k] for k in K},C,P,'h%d_%02d'%(h,i))
 with open('offline_risk.csv','w') as f:
  w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
 for tag in ['h7_','h30_','h90_','h','opf','syn']:
  for method in ['greedy','incremental','SARA']:
   a=[r for r in rows if r['case'].startswith(tag) and r['method']==method]
   print(tag,method,len(a),sum(r['unsafe'] for r in a),sum(r['rejected'] for r in a),sum(bool(r['0']) for r in a),[round(100*statistics.mean(r[k] for r in a),5) for k in ['0','0.001','0.01','0.05','0.1','0.2']],round(statistics.median(r['ms'] for r in a),3))

if __name__=='__main__':
 main()
