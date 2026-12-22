
"""Experiment driver v2 (revision): strategies, scenarios with corrupted survivors, three utilities."""
import sys, os, time, random, copy, zlib, numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sara, planner, synthetic
STRATS=["velero_none","velero_update","rollback","redeploy_oracle","final_only","final_only_update",
        "sara_create","sara_update","sara_perms","sara_services"]

def truncated(o):
    t=dict(o); t.pop("sig",None)
    if o["kind"] in ("Role","ClusterRole"): t["rules"]=[]
    else: t["subjects"]=[]
    return synthetic.seal(t)

def scenarios(C, rng, draws=5, corrupt_draws=3):
    keys=sorted(C)
    for f in (0.25,0.5):
        for d in range(draws):
            lost=set(rng.sample(keys, max(1,round(f*len(keys))))); yield f"random_{int(f*100)}", {k:v for k,v in C.items() if k not in lost}, set()
    yield "total_loss", {}, set()
    yield "roles_lost", {k:v for k,v in C.items() if k[0].endswith("Binding")}, set()
    yield "bindings_lost", {k:v for k,v in C.items() if not k[0].endswith("Binding")}, set()
    for d in range(corrupt_draws):   # 25% lost, 25% of survivors truncated (safe but non-functional), flagged as corrupted
        lost=set(rng.sample(keys, max(1,round(0.25*len(keys)))))
        surv={k:v for k,v in C.items() if k not in lost}
        bad=set(rng.sample(sorted(surv), max(1,round(0.25*len(surv))))) if surv else set()
        for k in bad: surv[k]=truncated(surv[k])
        yield "corrupt_25", surv, bad

def bundles_of(C):
    """A service = a binding plus the role it names (plus matched members for an aggregated role), as in C."""
    out=[]
    crs=[o for o in C.values() if o["kind"]=="ClusterRole"]
    for k in sorted(C):
        if k[0] not in planner.BIND: continue
        rk=sara.role_key_of(C[k]); keys={k}
        if rk in C:
            keys.add(rk)
            if C[rk].get("agg"):
                keys|={(m["kind"],m["ns"],m["name"]) for m in crs if sara.agg_matches(C[rk],m)}
        out.append(tuple(sorted(keys)))
    return out

def order(B,S): return [(k,B[k]) for kind in sara.VELERO_ORDER for k in sorted(S) if k[0]==kind]

def evaluate(B, C, surv, bad, P_cov, AC, AB, bundles, strategy):
    lost=[k for k in C if k not in surv]
    need=set(lost)|set(bad)          # objects whose current function must be recovered
    t=time.perf_counter(); info={}; S=None
    if strategy=="velero_none": ops=sara.restore_sequence(B,surv,"none")
    elif strategy=="velero_update": ops=sara.restore_sequence(B,surv,"update")
    elif strategy=="rollback": ops=order(B,B.keys())
    elif strategy=="redeploy_oracle": ops=[(k,C[k]) for kind in sara.VELERO_ORDER for k in sorted(need) if k[0]==kind]
    elif strategy=="final_only": S=planner.final_only(B,surv,P_cov,False)
    elif strategy=="final_only_update": S=planner.final_only(B,surv,P_cov,True,bad)
    elif strategy=="sara_create": S,info=planner.plan(B,surv,P_cov,False,"objects")
    elif strategy=="sara_update": S,info=planner.plan(B,surv,P_cov,True,"objects",overwrite_keys=bad)
    elif strategy=="sara_perms": S,info=planner.plan(B,surv,P_cov,True,"permissions",AC=AC,overwrite_keys=bad)
    elif strategy=="sara_services":
        req=[(tuple(k for k in keys if k in need),1.0) for keys in bundles if any(k in need for k in keys)]
        S,info=planner.plan(B,surv,P_cov,True,"services",bundles=req,overwrite_keys=bad)
    if S is not None: ops=order(B,S)
    plan_ms=(time.perf_counter()-t)*1e3
    start = {} if strategy=="rollback" else surv
    states=list(sara.prefix_states(start,ops)); n=len(states)
    unsafe=[bool(P_cov.uncovered(sara.effective(s))) for s in states]
    final=states[-1]; Af=sara.effective(final); viol=P_cov.uncovered(Af)
    emerg=sara.Cover(AB|AC).uncovered(Af)
    # universal (any subset of writes) safety, Theorem 3(b), for plans over backup objects
    if strategy=="redeploy_oracle": univ_unsafe=False
    elif strategy=="rollback": univ_unsafe=bool(P_cov.uncovered(sara.effective(B)))
    else:
        wr=sorted(k for k,_ in ops)
        univ_unsafe=not planner.universally_safe(B,start,P_cov,wr) if wr else False
    ok=lambda k: k in final and not (k in bad and final[k]["sig"]==surv[k]["sig"])
    aff=[b for b in bundles if any(k in need for k in b)]
    covf=sara.Cover(Af)
    return dict(strategy=strategy, final_violation=len(viol)>0, emergent_final=len(emerg)>0,
        prefix_unsafe=any(unsafe), interm_only=any(unsafe[:-1]) and not unsafe[-1], universal_unsafe=univ_unsafe,
        exposure=float(np.mean(unsafe[1:])) if n>1 else 0.0,
        objects_recovered=(sum(ok(k) for k in need)/len(need)) if need else 1.0,
        perms_recovered=(1-len(covf.uncovered(AC))/len(AC)) if AC else 1.0,
        services_recovered=(sum(all(ok(k) if k in need else k in final for k in b) for b in aff)/len(aff)) if aff else 1.0,
        repaired=(sum(ok(k) for k in bad)/len(bad)) if bad else np.nan,
        writes=len(ops), plan_ms=plan_ms, extract_ms=info.get("extract_ms",np.nan), solver=info.get("solver",""))

def run_org(args):
    horizon, seed, epd, mix, n_ns = args
    rng=random.Random(zlib.crc32(f"{horizon}-{seed}-{epd}-{mix}-{n_ns}".encode()))
    B,users,team=synthetic.init_org(rng, n_ns=n_ns, n_users=max(40, 7*n_ns))
    C=copy.deepcopy(B)
    for _ in range(int(epd*horizon*n_ns/6)): synthetic.churn_step(C,rng,users,team,mix)
    AB,AC=sara.effective(B),sara.effective(C); P_cov=sara.Cover(AC); bundles=bundles_of(C)
    reach=sara.reachable_all_mixtures(B,C)
    org=dict(horizon=horizon,seed=seed,epd=epd,mix=mix,n_ns=n_ns,objects=len(C),
             emergent_reachable=len(sara.Cover(AB|AC).uncovered(reach)),revoked=len(P_cov.uncovered(AB)))
    rows=[]
    for i,(scen,surv,bad) in enumerate(scenarios(C,rng)):
        for s in STRATS:
            r=evaluate(B,C,surv,bad,P_cov,AC,AB,bundles,s); r.update(org); r.update(scenario=scen,draw=i); rows.append(r)
    return org, rows
