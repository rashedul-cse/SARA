import sys,random,copy,zlib
sys.path.insert(0,'model')
import experiments2 as exp, synthetic
for horizon in [7,30,90]:
 vals=[];cnt=0;delta=0
 for seed in range(60):
  rng=random.Random(zlib.crc32(f"{horizon}-{seed}-0.5-base-6".encode()))
  B,u,t=synthetic.init_org(rng,n_users=42);C=copy.deepcopy(B)
  for _ in range(horizon//2): synthetic.churn_step(C,rng,u,t)
  for name,surv,bad in exp.scenarios(C,rng):
   need=(set(C)-set(surv))|bad
   F=surv|{k:C[k] for k in need}
   assert F==C
   uncredited=[k for k in bad if F[k]['sig']==surv[k]['sig']]
   cnt+=len(uncredited);delta+=bool(uncredited)
   vals.append(1-len(uncredited)/len(need))
 print(horizon,len(vals),cnt,delta,100*sum(vals)/len(vals))
