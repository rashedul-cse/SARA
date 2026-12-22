
"""SARA planner v2: conflict extraction (Theorem 3b) + exact selection.
Deterministic: every iteration is over sorted keys."""
import itertools, numpy as np, scipy.sparse as sp, networkx as nx
from scipy.optimize import milp, LinearConstraint, Bounds
import sara
from sara import grant, role_key_of, agg_matches

BIND=("RoleBinding","ClusterRoleBinding")

def candidates(B, surviving, allow_overwrite, overwrite_keys=None):
    c=sorted(k for k in B if k not in surviving)
    if allow_overwrite:
        c+=sorted(k for k in B if k in surviving and surviving[k]["sig"]!=B[k]["sig"]
                  and (overwrite_keys is None or k in overwrite_keys))
    return c

def tuples(B, surviving, cand):
    """All grant tuples over offered versions. Yields (tagged_keys, grant_set) where
    tagged_keys = ((key, 'S'|'B'), ...)."""
    candset=set(cand)
    def opts(k):
        o=[]
        if k in surviving: o.append(("S",surviving[k]))
        if k in candset: o.append(("B",B[k]))
        return o
    keys=sorted(set(surviving)|candset)
    cr_keys=[k for k in keys if k[0]=="ClusterRole"]
    for kb in (k for k in keys if k[0] in BIND):
        for tb,bv in opts(kb):
            rk=role_key_of(bv)
            ro=opts(rk)
            if not ro and sara.OPTIONS["builtin"] and rk[0]=="ClusterRole" and rk not in sara.MANAGED: ro=[("K",sara.builtin_role(rk))]
            for tr,rv in ro:
                g=grant(bv,rv)          # own (or stored, for aggregators) rules
                if g: yield ((kb,tb),(rk,tr)), g
                if g and sara.OPTIONS["groups"]:
                    for s in sorted({a[0] for a in g if a[0][0]=="Group"}):
                        gk=("Group","",s[2])
                        for tg,gv in opts(gk):
                            ga={a for a in g if a[0]==s}
                            ug=sara.expand(ga,gv)-ga
                            if ug: yield ((kb,tb),(rk,tr),(gk,tg)), ug
                if rv.get("agg"):
                    for mk in cr_keys:
                        if mk==rk: continue
                        for tm,mv in opts(mk):
                            if agg_matches(rv,mv):
                                gm=grant(bv,rv,[mv])-g if g else grant(bv,rv,[mv])
                                if gm: yield ((kb,tb),(rk,tr),(mk,tm)), gm
                                if gm and sara.OPTIONS["groups"]:
                                    # four-object grants: a group bound to an aggregated role, permission from a member,
                                    # user from the Group object (binding, aggregator, member, Group)
                                    for s in sorted({a[0] for a in gm if a[0][0]=="Group"}):
                                        gk=("Group","",s[2])
                                        for tg,gv in opts(gk):
                                            ga={a for a in gm if a[0]==s}
                                            ug=sara.expand(ga,gv)-ga
                                            if ug: yield ((kb,tb),(rk,tr),(mk,tm),(gk,tg)), ug

def conflicts(B, surviving, P_cov, cand):
    forb=set(); edges=set(); hyper=set()
    for tk,g in tuples(B,surviving,cand):
        if any(not P_cov.covers(p) for p in g):
            need=tuple(sorted({k for k,t in tk if t=="B"}))
            if len(need)==0: raise RuntimeError("surviving state unsafe")
            elif len(need)==1: forb.add(need[0])
            elif len(need)==2: edges.add(need)
            else: hyper.add(need)
    edges={e for e in edges if not (set(e)&forb)}
    hyper={h for h in hyper if not (set(h)&forb) and not any(set(e)<=set(h) for e in edges)}
    return forb, sorted(edges), sorted(hyper)

def universally_safe(B, surviving, P_cov, S):
    """Theorem 3(b): plan S is safe under every interruption/failure pattern iff
    no offered-version tuple over S is unsafe."""
    f,e,h=conflicts(B,surviving,P_cov,sorted(S))
    return not f and not e and not h

def is_star_forest(nodes, edges):
    G=nx.Graph(); G.add_nodes_from(nodes); G.add_edges_from(edges)
    return all(nx.is_tree(G.subgraph(c)) and max(dict(G.subgraph(c).degree()).values(),default=0)>=len(c)-1 for c in nx.connected_components(G) if len(c)>1)

def solve_star(nodes, w, edges):
    """Exact MWIS on a star forest (Theorem 4): per star keep centre or all leaves."""
    G=nx.Graph(); G.add_nodes_from(nodes); G.add_edges_from(edges); S=set()
    for comp in sorted((sorted(c) for c in nx.connected_components(G))):
        if len(comp)==1: S|=set(comp); continue
        centre=max(comp, key=lambda v:(G.degree(v), v)) if len(comp)>2 else comp[0]
        leaves=[v for v in comp if v!=centre]
        if len(comp)==2:  # single edge: heavier end, ties -> lexicographically smaller key
            a,b=comp; S.add(a if (w[a],str(b))>=(w[b],str(a)) else b); continue
        if w[centre] > sum(w[v] for v in leaves): S.add(centre)
        else: S|=set(leaves)
    return S

class _MILP:
    """Tiny MILP builder on scipy.optimize.milp (HiGHS). Maximises."""
    def __init__(self): self.lb=[]; self.ub=[]; self.integ=[]; self.c=[]; self.rows=[]
    def var(self, binary=True, ub=1.0):
        self.lb.append(0.0); self.ub.append(ub); self.integ.append(1 if binary else 0); self.c.append(0.0); return len(self.c)-1
    def le(self, coeffs, rhs):          # sum coeffs <= rhs ; coeffs: dict var->coef
        self.rows.append((coeffs, -np.inf, rhs))
    def solve(self):
        n=len(self.c)
        if n==0: return np.zeros(0)
        cons=[]
        if self.rows:
            A=sp.lil_matrix((len(self.rows),n)); lo=[]; hi=[]
            for i,(cf,l,h) in enumerate(self.rows):
                for v,a in cf.items(): A[i,v]+=a
                lo.append(l); hi.append(h)
            cons=[LinearConstraint(A.tocsr(),lo,hi)]
        res=milp(c=-np.array(self.c),constraints=cons,integrality=np.array(self.integ),bounds=Bounds(self.lb,self.ub),options={"presolve":True,"mip_rel_gap":0.0})
        assert res.status==0, res.message
        return res.x

def _base_model(cand, edges, hyper):
    m=_MILP(); x={k:m.var() for k in cand}
    for a,b in edges: m.le({x[a]:1,x[b]:1},1)
    for hh in hyper: m.le({x[k]:1 for k in hh},len(hh)-1)
    return m,x

def plan(B, surviving, P_cov, allow_overwrite=False, objective="objects", AC=None, bundles=None, overwrite_keys=None):
    """Return (S, info). objective: 'objects' (one per restored object), 'permissions' (legitimate atoms
    of A(C) granted after restore), 'services' (lost bundles whose missing objects are all restored)."""
    import time as _t; t0=_t.perf_counter()
    cand=candidates(B,surviving,allow_overwrite,overwrite_keys)
    forb,edges,hyper=conflicts(B,surviving,P_cov,cand)
    free=[k for k in cand if k not in forb]
    info=dict(extract_ms=(_t.perf_counter()-t0)*1e3,candidates=len(cand),forbidden=len(forb),pairs=len(edges),triples=len(hyper))
    if objective=="objects" and not hyper and is_star_forest(free,edges):
        info["solver"]="star"; return solve_star(free,{k:1.0 for k in free},edges), info
    m,x=_base_model(free,edges,hyper)
    eps=1e-3/(len(free)+1)
    for k in free: m.c[x[k]]=eps
    if objective=="objects":
        for k in free: m.c[x[k]]=1.0
    elif objective=="services":
        for keys,wt in bundles:                       # keys = objects that must be written for the service
            missing=sorted(keys)
            if not missing or any(k not in x for k in missing): continue
            sv=m.var(); m.c[sv]=wt
            for k in missing: m.le({sv:1,x[k]:-1},0)
    elif objective=="permissions":
        legit=sorted(AC); bysub={}
        for i,q in enumerate(legit): bysub.setdefault(q[0],[]).append(i)
        cover=[[] for _ in legit]
        for tk,g in tuples(B,surviving,free):
            cov=set()
            for a in g:
                for i in bysub.get(a[0],()):
                    if all(aa=="*" or aa==qq for aa,qq in zip(a[1:],legit[i][1:])): cov.add(i)
            if not cov: continue
            y=m.var(binary=False)
            for k,t in tk:
                if t=="B": m.le({y:1,x[k]:-1},0)          # y <= x_k
                elif k in x: m.le({y:1,x[k]:1},1)        # y <= 1 - x_k (surviving version replaced)
            for i in cov: cover[i].append(y)
        for ys in cover:
            if not ys: continue
            z=m.var(binary=False); m.c[z]=1.0
            cf={z:1}; 
            for y in ys: cf[y]=cf.get(y,0)-1
            m.le(cf,0)
    sol=m.solve(); info["solver"]="ilp-"+objective
    return {k for k in free if sol[x[k]]>0.5}, info

def final_only(B, surviving, P_cov, allow_overwrite=False, overwrite_keys=None):
    """Greedy baseline: accept each candidate (Velero order) iff the resulting FINAL state stays within P."""
    st=dict(surviving); S=[]
    for kind in sara.VELERO_ORDER:
        for k in candidates(B,surviving,allow_overwrite,overwrite_keys):
            if k[0]!=kind: continue
            trial=dict(st); trial[k]=B[k]
            if not P_cov.uncovered(sara.effective(trial)): st=trial; S.append(k)
    return set(S)
