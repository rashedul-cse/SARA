import pandas as pd, os, sys
R=''
r=pd.read_csv(R+'live4_runs.csv'); w=pd.read_csv(R+'live4_writes.csv'); fl=pd.read_csv(R+'live4_faults.csv'); rs=pd.read_csv(R+'live4_resurrected.csv'); m=pd.read_csv(R+'live4_fixtures.csv')
S=r[r.method=='sara']; V=r[r.method=='velero_update']; P=r[r.method=='phased']
probes=lambda g:int(g.exec_probes.sum()+g.gate_probes.sum()+g.after_probes.sum())
forb=lambda g:int(g.exec_policy_violation.sum()+g.gate_policy_violation.sum()+g.after_policy_violation.sum())
N=dict(
 writes=len(w[w.request!='DELETE']), match=int(w[w.request!='DELETE'].version_match.sum()), lab=int(w[(w.request!='DELETE')].velero_labels.sum()),
 failed=int((w.observed=='L').sum()), pred_ok=int((w.predicted==w.observed).sum()), total_w=len(w),
 sprobes=probes(S), vprobes=probes(V), pprobes=probes(P), sforb=forb(S)+forb(P), vforb=forb(V), vforb_runs=int(((V.exec_policy_violation+V.gate_policy_violation)>0).sum()),
 outside=int(r.outside_envelope.sum()), lag_allow=int(r.lag_allow.sum()), lag_in_env=int(r.lag_allow_in_envelope.sum()), lag_in_state=int(r.lag_allow_in_state_model.sum()), lag_deny=int(r.lag_deny.sum()),
 amb=int(r.ambiguous.sum()), vfinal=int((V.final_policy_ok==0).sum()), vhalt=int(((V.gate=='HALT')&(V.reason=='policy')).sum()),
 vreopen_bad=int(((V.gate=='REOPEN')&(V.final_policy_ok==0)).sum()), sreopen=int((S.gate=='REOPEN').sum()), after_mm=int(r.after_mismatch.sum()),
 s_gate=S.gate_ms.median(), s_total=S.total_ms.median(), p_total=P.total_ms.median() if len(P) else 0, s_total_p=S[S.fixture.isin(P.fixture)].total_ms.median() if len(P) else 0,
 s_exec=S.exec_ms.median(), inj=int(fl.injected.sum()), inj_halt=int(((fl.injected==1)&(fl.gate=='HALT')).sum()),
 res=len(rs[rs.key.notna() & (rs.key!='')]) if 'key' in rs else 0, res_fix=rs[rs.key.notna() & (rs.key!='')].fixture.nunique() if 'key' in rs else 0,
 vselect=int(m.velero_selectors.sum()), nfix=len(m), nphased=len(P), sweeps=S.sweeps.median(), velero_runs_unsafe_exec=int((V.exec_policy_violation>0).sum()),
 vreopen=int((V.gate=='REOPEN').sum()), phased_forb=forb(P))
print(N)
import json; json.dump({k:(float(v) if not isinstance(v,int) else v) for k,v in N.items()}, open('results_r4/live_numbers.json','w'), indent=1)
