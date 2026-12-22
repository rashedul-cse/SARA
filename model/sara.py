
"""SARA: Security-Aware Recovery of Authorizations -- RBAC model, recovery-state
semantics, safety checks and planners. Pure Python (PyYAML, networkx)."""
import yaml, os, glob, itertools, random
from collections import defaultdict
import networkx as nx

RBAC_KINDS = {"Role", "ClusterRole", "RoleBinding", "ClusterRoleBinding"}
DEFAULT_NS = "_ns_"   # placeholder for namespaced objects without metadata.namespace

def _iter_docs(text):
    try:
        for d in yaml.safe_load_all(text):
            if isinstance(d, dict):
                if d.get("kind", "").endswith("List") and isinstance(d.get("items"), list):
                    for it in d["items"]:
                        if isinstance(it, dict): yield it
                else:
                    yield d
    except Exception:
        return

def _t(x):
    """hashable canonical form"""
    if isinstance(x, dict): return tuple(sorted((k, _t(v)) for k, v in x.items()))
    if isinstance(x, list): return tuple(_t(v) for v in x)
    return x

def load_config(directory):
    """Return dict key -> object, key = (kind, namespace, name)."""
    objs = {}
    for f in sorted(glob.glob(os.path.join(directory, "**", "*.y*ml"), recursive=True)):
        with open(f, errors="replace") as fh: text = fh.read()
        for d in _iter_docs(text):
            k = d.get("kind")
            if k not in RBAC_KINDS: continue
            md = d.get("metadata") or {}
            name = md.get("name")
            if not isinstance(name, str): continue
            ns = "" if k.startswith("Cluster") else (md.get("namespace") or DEFAULT_NS)
            if not isinstance(ns, str): continue
            o = {"kind": k, "ns": ns, "name": name,
                 "labels": {str(a): str(b) for a, b in (md.get("labels") or {}).items()} if isinstance(md.get("labels"), dict) else {}}
            if k in ("Role", "ClusterRole"):
                o["rules"] = d.get("rules") or []
                o["agg"] = (d.get("aggregationRule") or {}).get("clusterRoleSelectors") if k == "ClusterRole" else None
            else:
                rr = d.get("roleRef") or {}
                o["roleRef"] = (rr.get("kind"), rr.get("name"))
                o["subjects"] = d.get("subjects") or []
            o["sig"] = _t({kk: vv for kk, vv in o.items()})
            objs[(k, ns, name)] = o
    return objs

def _aslist(x):
    if x is None: return []
    return x if isinstance(x, list) else [x]

def rule_atoms(rule):
    """Expand a PolicyRule into (apiGroup, resource, verb, resourceName) atoms; '*' = wildcard."""
    if not isinstance(rule, dict): return set()
    out = set()
    verbs = [str(v) for v in _aslist(rule.get("verbs"))]
    if rule.get("nonResourceURLs"):
        for u in _aslist(rule["nonResourceURLs"]):
            for v in verbs: out.add(("#nonResource", str(u), v, "*"))
        return out
    groups = [str(g) for g in _aslist(rule.get("apiGroups"))] or [""]
    res = [str(r) for r in _aslist(rule.get("resources"))]
    names = [str(n) for n in _aslist(rule.get("resourceNames"))] or ["*"]
    for g in groups:
        for r in res:
            for v in verbs:
                for n in names: out.add((g, r, v, n))
    return out

def role_own_atoms(role):
    s = set()
    for r in role.get("rules") or []: s |= rule_atoms(r)
    return frozenset(s)

def selector_matches(sel, labels):
    if not isinstance(sel, dict): return False
    ml = sel.get("matchLabels") or {}
    if any(labels.get(str(a)) != str(b) for a, b in ml.items()): return False
    for e in sel.get("matchExpressions") or []:
        k, op, vals = str(e.get("key")), e.get("operator"), [str(v) for v in (e.get("values") or [])]
        if op not in ("In","NotIn","Exists","DoesNotExist"): raise ValueError("Unsupported selector operator")
        if op == "In" and labels.get(k) not in vals: return False
        if op == "NotIn" and labels.get(k) in vals: return False
        if op == "Exists" and k not in labels: return False
        if op == "DoesNotExist" and k in labels: return False
    return True  # Empty LabelSelector matches all. None and [] are distinct.

def agg_matches(agg_role, member):
    if member["kind"] != "ClusterRole" or member is agg_role: return False
    return any(selector_matches(s, member["labels"]) for s in (agg_role.get("agg") or []))

def subjects_of(b):
    out = []
    for s in b.get("subjects") or []:
        if not isinstance(s, dict): continue
        kind = s.get("kind"); name = s.get("name")
        ns = s.get("namespace") or (b["ns"] if kind == "ServiceAccount" else "")
        out.append((str(kind), str(ns), str(name)))
    return out

def role_key_of(b):
    rk, rn = b["roleRef"]
    if rk == "ClusterRole": return ("ClusterRole", "", rn)
    return ("Role", b["ns"], rn)

def grant(b, role, members=()):
    """Permissions granted by binding object b through role object `role`
    (and, for an aggregated ClusterRole, the given member role objects).
    Atom = (subject, scope, apiGroup, resource, verb, resourceName)."""
    if b is None or role is None: return set()
    if role_key_of(b) != (role["kind"], role["ns"], role["name"]): return set()
    scope = b["ns"] if b["kind"] == "RoleBinding" else "*"
    atoms = set(role_own_atoms(role))   # for an aggregator: its stored (materialized) rules, live until reconciliation
    if role.get("agg"):
        for m in members:
            if m is not None and agg_matches(role, m): atoms |= role_own_atoms(m)
    return {(s, scope) + a for s in subjects_of(b) for a in atoms}

def effective(state):
    """A(state): effective permissions of a set of objects (dict key->obj)."""
    crs = [o for o in state.values() if o["kind"] == "ClusterRole"]
    out = set()
    for o in state.values():
        if o["kind"] not in ("RoleBinding", "ClusterRoleBinding"): continue
        r = state.get(role_key_of(o))
        if r is None: continue
        out |= grant(o, r, crs if r.get("agg") else ())
    return out

# ---------- coverage with wildcards ----------
class Cover:
    """Index of a permission set supporting 'is atom p implied by some q in Q'.
    Exact members are found by hashing; only members with a wildcard field are scanned (same answers, faster)."""
    def __init__(self, Q):
        self.exact = set(Q)
        self.by_subj = defaultdict(list)
        for q in Q:
            if "*" in q[1:]: self.by_subj[q[0]].append(q[1:])
    def covers(self, p):
        if p in self.exact: return True
        for q in self.by_subj.get(p[0], ()):
            if all(qq == "*" or qq == pp for qq, pp in zip(q, p[1:])): return True
        return False
    def uncovered(self, P):
        return {p for p in P if not self.covers(p)}

# ---------- reachable permissions over all mixtures (pairwise/triple closure) ----------
def reachable_all_mixtures(B, C):
    """Union of A(R) over every state R that takes each key's object from B, from C, or omits it.
    By union-decomposability (Lemma 1) this equals the union of grants over all
    (binding version, role version[, member version]) combinations."""
    keys = set(B) | set(C)
    versions = defaultdict(list)
    for k in keys:
        for X in (B, C):
            if k in X and all(X[k]["sig"] != v["sig"] for v in versions[k]): versions[k].append(X[k])
    crs = [v for k in keys if k[0] == "ClusterRole" for v in versions[k]]
    out = set(); src = {}
    for k in keys:
        if k[0] not in ("RoleBinding", "ClusterRoleBinding"): continue
        for bv in versions[k]:
            rk = role_key_of(bv)
            for rv in versions.get(rk, []):
                g = grant(bv, rv, crs if rv.get("agg") else ())
                out |= g
    return out

# ---------- recovery semantics ----------
def restore_state(B, surviving, policy):
    """Velero-like restore of backup B into a cluster holding `surviving` objects."""
    if policy == "none":      # default: skip existing, create missing
        R = dict(surviving)
        for k, o in B.items():
            if k not in R: R[k] = o
        return R
    if policy == "update":    # overwrite existing with backup version, create missing
        R = dict(surviving); R.update(B); return R
    if policy == "rollback":  # wipe and restore B
        return dict(B)
    raise ValueError(policy)

VELERO_ORDER = ["ClusterRole", "Role", "ClusterRoleBinding", "RoleBinding"]  # documented default priority order

def restore_sequence(B, surviving, policy):
    """Ordered list of (key, obj) write operations performed by a Velero-like restore."""
    ops = []
    for kind in VELERO_ORDER:
        for k in sorted(k for k in B if k[0] == kind):
            if k in surviving and policy == "none": continue
            if k in surviving and surviving[k]["sig"] == B[k]["sig"]: continue
            ops.append((k, B[k]))
    return ops

def prefix_states(surviving, ops):
    st = dict(surviving); yield dict(st)
    for k, o in ops:
        st[k] = o; yield dict(st)

# ---------- SARA planner ----------
def plan_sara(B, surviving, P_allow_cover, weight=None, exact_limit=22, allow_overwrite=False):
    """Select restore operations S maximising total weight subject to the universal constraint:
    every subset T of S (any interruption point, any order) yields A(R(T)) within P_allow.
    Operations: create a key of B absent from `surviving`; if allow_overwrite, also overwrite a
    surviving key whose backup version differs. Uses the version-availability characterisation
    (Theorem 5): key k offers its surviving version (if any) and, if k is in S, its backup version;
    S is safe iff every combination of offered versions is safe. Returns (S, info)."""
    cand = [k for k in B if k not in surviving]
    if allow_overwrite:
        cand += [k for k in B if k in surviving and surviving[k]["sig"] != B[k]["sig"]]
    w = {k: (weight(k) if weight else 1.0) for k in cand}
    candset = set(cand)
    def opts(k):
        o = []
        if k in surviving: o.append(("S", surviving[k]))
        if k in candset: o.append(("B", B[k]))
        return o
    cr_keys = {k for k in set(surviving) | candset if k[0] == "ClusterRole"}
    def unsafe(g): return any(not P_allow_cover.covers(p) for p in g)
    forbidden = set(); edges = set(); hyper = set()
    def record(tagged):
        need = sorted({k for k, t in tagged if t == "B"})
        if len(need) == 0: raise RuntimeError("surviving state unsafe")
        if len(need) == 1: forbidden.add(need[0])
        elif len(need) == 2: edges.add(tuple(need))
        else: hyper.add(tuple(need))
    binds = [k for k in set(surviving) | candset if k[0] in ("RoleBinding", "ClusterRoleBinding")]
    for kb in binds:
        for tagb, bv in opts(kb):
            rk = role_key_of(bv)
            for tagr, rv in opts(rk):
                if not rv.get("agg"):
                    if unsafe(grant(bv, rv)): record([(kb, tagb), (rk, tagr)])
                else:
                    for mk in cr_keys:
                        if mk == rk: continue
                        for tagm, mv in opts(mk):
                            if agg_matches(rv, mv) and unsafe(grant(bv, rv, [mv])):
                                record([(kb, tagb), (rk, tagr), (mk, tagm)])
    free = [k for k in cand if k not in forbidden]
    E = [e for e in edges if e[0] not in forbidden and e[1] not in forbidden]
    H = [h for h in hyper if not any(x in forbidden for x in h)]
    S = mwis(free, w, E, H, exact_limit)
    return S, {"forbidden": len(forbidden), "pair_conflicts": len(E), "triple_conflicts": len(H), "candidates": len(cand)}

def plan_final_only(B, surviving, P_allow_cover, allow_overwrite=False):
    """Baseline: greedy plan that only checks the FINAL state (post-restore verification)."""
    cand = sorted(k for k in B if k not in surviving)
    if allow_overwrite:
        cand += sorted(k for k in B if k in surviving and surviving[k]["sig"] != B[k]["sig"])
    S = []
    for k in cand:
        R = dict(surviving); R.update({x: B[x] for x in S + [k]})
        if not P_allow_cover.uncovered(effective(R)): S.append(k)
    return set(S)

def mwis(nodes, w, E, H, exact_limit=22):
    """Max-weight set containing no edge of E and no hyperedge of H.
    Pairwise-only and bipartite -> exact min-cut (Theorem 3). Otherwise exact search on
    each conflict component up to exact_limit nodes, else greedy."""
    nodes = list(nodes)
    involved = set(x for e in E for x in e) | set(x for h in H for x in h)
    chosen = set(n for n in nodes if n not in involved)
    G = nx.Graph(); G.add_nodes_from(involved); G.add_edges_from(E)
    for h in H: G.add_edges_from(itertools.combinations(h, 2))
    for comp in nx.connected_components(G):
        comp = list(comp)
        Ec = [e for e in E if e[0] in comp]; Hc = [h for h in H if h[0] in comp]
        sub = G.subgraph(comp)
        if not Hc and nx.is_bipartite(sub):
            chosen |= bipartite_mwis(sub, w)
        elif len(comp) <= exact_limit:
            best, bw = set(), -1
            for mask in range(1 << len(comp)):
                Sx = {comp[i] for i in range(len(comp)) if mask >> i & 1}
                if any(a in Sx and b in Sx for a, b in Ec): continue
                if any(all(x in Sx for x in h) for h in Hc): continue
                sw = sum(w[x] for x in Sx)
                if sw > bw: best, bw = Sx, sw
            chosen |= best
        else:
            Sx = set(comp)
            while True:
                bad = [e for e in Ec if set(e) <= Sx] + [h for h in Hc if set(h) <= Sx]
                if not bad: break
                cnt = defaultdict(int)
                for c in bad:
                    for x in c: cnt[x] += 1
                Sx.discard(max(cnt, key=lambda x: cnt[x] / max(w[x], 1e-9)))
            chosen |= Sx
    return chosen

def bipartite_mwis(G, w):
    """Exact maximum-weight independent set of a bipartite graph via min s-t cut
    (complement of a minimum-weight vertex cover; König/Egerváry)."""
    if G.number_of_edges() == 0: return set(G.nodes())
    left, right = nx.bipartite.sets(G)
    F = nx.DiGraph()
    for u in left: F.add_edge("s", ("L", u), capacity=w[u])
    for v in right: F.add_edge(("R", v), "t", capacity=w[v])
    for u, v in G.edges():
        if u in right: u, v = v, u
        F.add_edge(("L", u), ("R", v), capacity=float("inf"))
    _, (S_side, T_side) = nx.minimum_cut(F, "s", "t")
    cover = {u for u in left if ("L", u) in T_side} | {v for v in right if ("R", v) in S_side}
    return set(G.nodes()) - cover

def state_from_plan(B, surviving, S):
    R = dict(surviving)
    for k in S: R[k] = B[k]
    return R


def delta_grants(state, obj):
    """Permissions added when `obj` is created in `state` (its key absent from state).
    By Lemma 1, A(state + obj) = A(state) | delta_grants(state, obj)."""
    crs = [o for o in state.values() if o["kind"] == "ClusterRole"]
    out = set(); k = (obj["kind"], obj["ns"], obj["name"])
    if obj["kind"] in ("RoleBinding", "ClusterRoleBinding"):
        r = state.get(role_key_of(obj))
        if r is not None: out |= grant(obj, r, crs if r.get("agg") else ())
        return out
    for b in state.values():
        if b["kind"] not in ("RoleBinding", "ClusterRoleBinding"): continue
        rk = role_key_of(b)
        if rk == k:
            out |= grant(b, obj, crs if obj.get("agg") else ())
        elif obj["kind"] == "ClusterRole" and rk[0] == "ClusterRole":
            a = state.get(rk)
            if a is not None and a.get("agg") and agg_matches(a, obj):
                out |= grant(b, a, [obj])
    return out

def plan_final_only_fast(B, surviving, P_allow_cover):
    """Greedy create-only baseline that keeps a candidate iff the final state stays within P
    (incremental: uses delta_grants, valid because creates are monotone)."""
    st = dict(surviving); S = set()
    for kind in ("ClusterRole", "Role", "ClusterRoleBinding", "RoleBinding"):
        for k in sorted(x for x in B if x[0] == kind and x not in surviving):
            d = delta_grants(st, B[k])
            if not P_allow_cover.uncovered(d):
                st[k] = B[k]; S.add(k)
    return S


# ---------- optional extensions (revision): OpenShift Group objects and built-in ClusterRoles ----------
OPTIONS={"groups":False,"builtin":False}
MANAGED=set()   # role keys managed by the configurations under study; others may be built-in
GROUP_KIND="Group"
def builtin_role(rk):
    """A ClusterRole referenced but not managed in the configuration (admin, edit, view, ...): constant, symbolic rules."""
    o={"kind":"ClusterRole","ns":"","name":rk[2],"labels":{},"rules":[{"apiGroups":["builtin"],"resources":[rk[2]],"verbs":["*"]}],"agg":None,"builtin":True}
    o["sig"]=_t({k:v for k,v in o.items()}); return o
def make_group(name, users):
    o={"kind":GROUP_KIND,"ns":"","name":name,"labels":{},"users":tuple(sorted(users))}
    o["sig"]=_t(o); return o
def expand(g, state_or_groupver):
    """Replace Group-subject atoms by user atoms for the given group version(s); keeps the group atom too."""
    out=set(g)
    for a in g:
        s=a[0]
        if s[0]=="Group":
            gv=state_or_groupver if state_or_groupver.get("kind")==GROUP_KIND else state_or_groupver.get(("Group","",s[2]))
            if gv is not None:
                out|={(("User","",u),)+a[1:] for u in gv["users"]}
    return out
_effective_base=effective
def effective(state):
    if not (OPTIONS["groups"] or OPTIONS["builtin"]): return _effective_base(state)
    crs=[o for o in state.values() if o["kind"]=="ClusterRole"]; out=set()
    for o in state.values():
        if o["kind"] not in ("RoleBinding","ClusterRoleBinding"): continue
        rk=role_key_of(o); r=state.get(rk)
        if r is None and OPTIONS["builtin"] and rk[0]=="ClusterRole" and rk not in MANAGED: r=builtin_role(rk)
        if r is None: continue
        g=grant(o,r,crs if r.get("agg") else ())
        out|=expand(g,state) if OPTIONS["groups"] else g
    return out
