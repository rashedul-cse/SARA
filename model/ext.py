"""Revision 4 extensions to the SARA model and planner.

Everything here is additive: the original modules (sara.py, planner.py, experiments2.py) are unchanged,
so the earlier tables still reproduce. The extensions cover

* API feasibility: an in-place update cannot change a binding's roleRef (HTTP 422), so such overwrites are
  either removed before optimisation or turned into a delete followed by a create (phased recovery);
* the Velero v1.18 update path: one atomic JSON merge patch per object, and on failure a label-only patch
  that adds velero.io/backup-name and velero.io/restore-name; created objects carry the same labels;
* a generic offered-version tuple enumerator (the planner's Theorem 3(b) check with arbitrary version tags);
* representation-invariant (canonical) permission semantics over a finite request universe;
* recovery metrics that separate exact version recovery, availability, effective permissions and service
  requests;
* perturbed policies, a general phased baseline and correlated write-failure models.
"""
import itertools, math, random
from collections import defaultdict
from functools import lru_cache
import numpy as np
import sara, planner
from sara import grant, role_key_of, agg_matches

BIND = ("RoleBinding", "ClusterRoleBinding")
VELERO_LABELS = {"velero.io/backup-name": "sara-backup", "velero.io/restore-name": "sara-restore"}


# ------------------------------------------------------------------ API feasibility
def roleref_change(B, surv, k):
    """True when writing B[k] over the surviving binding would change its immutable roleRef."""
    return k in surv and k[0] in BIND and B[k]["roleRef"] != surv[k]["roleRef"]


def feasible_candidates(B, surv, allow_overwrite, overwrite_keys=None, mode="inplace"):
    """Candidate writes after the API feasibility rule.
    mode='model'    : the original abstraction (every overwrite may succeed);
    mode='inplace'  : roleRef-changing overwrites are removed before optimisation (they would return 422);
    mode='recreate' : they stay, but must be executed as delete + create (needs the delete verb).
    Returns (candidates, infeasible_keys)."""
    cand = planner.candidates(B, surv, allow_overwrite, overwrite_keys)
    bad = [k for k in cand if roleref_change(B, surv, k)]
    if mode == "inplace":
        cand = [k for k in cand if k not in set(bad)]
    return cand, bad


# ------------------------------------------------------------------ Velero write model
def with_labels(o, labels=VELERO_LABELS):
    t = dict(o); t.pop("sig", None)
    lab = dict(o.get("labels") or {}); lab.update(labels); t["labels"] = lab
    t["sig"] = sara._t({k: v for k, v in t.items()})
    return t


def offered_versions(B, surv, cand, write_model="whole"):
    """Offered versions per key, tagged by what the planner must do for them to occur.
    'S' survivor (no write), 'B' backup version (write succeeded), 'L' survivor plus Velero labels
    (patch failed, label-only fallback applied), 'K' fixed built-in role.
    write_model='whole': the original abstraction. write_model='velero': the Velero v1.18 update path."""
    candset = set(cand); out = {}
    for k in sorted(set(surv) | candset):
        o = []
        if k in surv: o.append(("S", surv[k]))
        if k in candset:
            if write_model == "velero":
                o.append(("B", with_labels(B[k])))
                if k in surv: o.append(("L", with_labels(surv[k])))
            else:
                o.append(("B", B[k]))
        out[k] = o
    return out


def tuples_offered(offered):
    """All grant tuples over offered versions (pairs, triples with a member or Group, four-object tuples).
    Mirrors planner.tuples, but with an arbitrary version table. Yields (((key, tag), ...), grants)."""
    keys = sorted(offered)
    cr_keys = [k for k in keys if k[0] == "ClusterRole"]
    opts = lambda k: offered.get(k, [])
    for kb in (k for k in keys if k[0] in BIND):
        for tb, bv in opts(kb):
            rk = role_key_of(bv)
            ro = opts(rk)
            if not ro and sara.OPTIONS["builtin"] and rk[0] == "ClusterRole" and rk not in sara.MANAGED:
                ro = [("K", sara.builtin_role(rk))]
            for tr, rv in ro:
                g = grant(bv, rv)
                if g: yield ((kb, tb), (rk, tr)), g
                if g and sara.OPTIONS["groups"]:
                    for s in sorted({a[0] for a in g if a[0][0] == "Group"}):
                        gk = ("Group", "", s[2])
                        for tg, gv in opts(gk):
                            ga = {a for a in g if a[0] == s}
                            ug = sara.expand(ga, gv) - ga
                            if ug: yield ((kb, tb), (rk, tr), (gk, tg)), ug
                if rv.get("agg"):
                    for mk in cr_keys:
                        if mk == rk: continue
                        for tm, mv in opts(mk):
                            if agg_matches(rv, mv):
                                gm = grant(bv, rv, [mv]) - g if g else grant(bv, rv, [mv])
                                if gm: yield ((kb, tb), (rk, tr), (mk, tm)), gm
                                if gm and sara.OPTIONS["groups"]:
                                    for s in sorted({a[0] for a in gm if a[0][0] == "Group"}):
                                        gk = ("Group", "", s[2])
                                        for tg, gv in opts(gk):
                                            ga = {a for a in gm if a[0] == s}
                                            ug = sara.expand(ga, gv) - ga
                                            if ug: yield ((kb, tb), (rk, tr), (mk, tm), (gk, tg)), ug


ATTEMPT_TAGS = {"B", "L"}


def conflicts_offered(offered, P_cov):
    """Forbidden writes, conflict edges and hyperedges over an arbitrary offered-version table.
    A tag in ATTEMPT_TAGS requires the write of that key to be attempted."""
    forb, edges, hyper = set(), set(), set()
    for tk, g in tuples_offered(offered):
        if any(not P_cov.covers(p) for p in g):
            need = tuple(sorted({k for k, t in tk if t in ATTEMPT_TAGS}))
            if not need: raise RuntimeError("surviving state unsafe")
            if len(need) == 1: forb.add(need[0])
            elif len(need) == 2: edges.add(need)
            else: hyper.add(need)
    edges = {e for e in edges if not (set(e) & forb)}
    hyper = {h for h in hyper if not (set(h) & forb) and not any(set(e) <= set(h) for e in edges)}
    return forb, sorted(edges), sorted(hyper)


def velero_label_selectors(*configs):
    """Aggregation selectors that mention a velero.io label key. Only these can make the label-only
    fallback (or the labels Velero adds on create) change an authorization decision."""
    hits = []
    for X in configs:
        for k, o in X.items():
            for s in (o.get("agg") or []):
                keys = set((s or {}).get("matchLabels") or {}) | {e.get("key") for e in (s or {}).get("matchExpressions") or []}
                if any(str(x).startswith("velero.io/") for x in keys): hits.append(k)
    return sorted(set(hits))


def plan_constrained(B, surv, P_cov, allow_overwrite=True, objective="objects", AC=None, bundles=None,
                     overwrite_keys=None, feasibility="inplace", write_model="whole", weights=None):
    """SARA with the API feasibility rule and an optional Velero write model.
    For feasibility='inplace' the roleRef-changing overwrites are fixed to zero before optimisation."""
    cand, bad = feasible_candidates(B, surv, allow_overwrite, overwrite_keys, feasibility)
    if write_model == "whole" and weights is None:
        Bc = {k: B[k] for k in B if k in set(cand) or k not in surv}
        ok = overwrite_keys if (overwrite_keys is None or feasibility != "inplace") else set(overwrite_keys) - set(bad)
        S, info = planner.plan(Bc, surv, P_cov, allow_overwrite, objective, AC=AC, bundles=bundles, overwrite_keys=ok)
        info["infeasible"] = len(bad)
        return S, info
    off = offered_versions(B, surv, cand, write_model)
    forb, edges, hyper = conflicts_offered(off, P_cov)
    free = [k for k in cand if k not in forb]
    w = weights or {k: 1.0 for k in free}
    S = exact_select(free, edges, hyper, {k: w.get(k, 1.0) for k in free})
    return S, dict(candidates=len(cand), forbidden=len(forb), pairs=len(edges), triples=len(hyper), infeasible=len(bad))


def exact_select(free, edges, hyper, w):
    m, x = planner._base_model(free, edges, hyper)
    for k in free: m.c[x[k]] = w[k]
    if not free: return set()
    sol = m.solve()
    return {k for k in free if sol[x[k]] > 0.5}


# ------------------------------------------------------------------ converged semantics
def settle(X):
    """The configuration after the aggregation controller has reconciled: every aggregated ClusterRole's stored
    rules are replaced by the union of the rules of the ClusterRoles in X that match its selectors."""
    Y = dict(X)
    crs = [o for o in X.values() if o["kind"] == "ClusterRole"]
    for k, o in X.items():
        if o["kind"] == "ClusterRole" and o.get("agg"):
            atoms = set()
            for m in crs:
                if agg_matches(o, m): atoms |= sara.role_own_atoms(m)
            t = dict(o); t.pop("sig", None)
            t["rules"] = [{"apiGroups": [g], "resources": [r], "verbs": [v]} | ({"resourceNames": [n]} if n != "*" else {})
                          for g, r, v, n in sorted(atoms) if g != "#nonResource"] + \
                         [{"nonResourceURLs": [r], "verbs": [v]} for g, r, v, n in sorted(atoms) if g == "#nonResource"]
            t["sig"] = sara._t({kk: vv for kk, vv in t.items()})
            Y[k] = t
    return Y


def effective_converged(X):
    """A*(X): authorization once controllers have converged. A*(X) is contained in A(X) (Assumption 1(ii))."""
    return sara.effective(settle(X))


# ------------------------------------------------------------------ canonical permission semantics
OTHER = "\u22a5other"   # stands for every value of a field that no manifest names
K8S_VERBS = ("get", "list", "watch", "create", "update", "patch", "delete", "deletecollection",
             "escalate", "bind", "impersonate", "approve", "sign", "use", "proxy")


def vocabulary(*atom_sets, extra_verbs=K8S_VERBS):
    """Finite value sets per field (scope, group, resource, verb, name) plus the OTHER token."""
    voc = [set() for _ in range(5)]
    for A in atom_sets:
        for a in A:
            for i, v in enumerate(a[1:]):
                if v != "*": voc[i].add(v)
    voc[3] |= set(extra_verbs)
    return tuple(frozenset(v | {OTHER}) for v in voc)


def _volume(boxes, voc, i):
    """Number of concrete requests (over voc[i:]) covered by the union of boxes (tuples of values or '*')."""
    if not boxes: return 0
    if i == len(voc): return 1
    star = [b[1:] for b in boxes if b[0] == "*"]
    by = defaultdict(list)
    for b in boxes:
        if b[0] != "*": by[b[0]].append(b[1:])
    total = 0
    for v, rest in by.items():
        total += _volume(_uniq(rest + star), voc, i + 1)
    others = len(voc[i]) - len(by)
    if star and others > 0:
        total += others * _volume(_uniq(star), voc, i + 1)
    return total


def _uniq(bs):
    return list(dict.fromkeys(bs))


def canonical_volume(atoms, voc):
    """|down(atoms) within U|, summed over subjects. Equivalent representations give equal values."""
    by = defaultdict(list)
    for a in atoms: by[a[0]].append(a[1:])
    return sum(_volume(_uniq(v), voc, 0) for v in by.values())


def canonical_coverage(target, recovered, voc):
    """Share of the concrete requests implied by `target` that `recovered` also implies.
    |down T & down R| = |down T| + |down R'| - |down T u down R'|, with R' restricted to subjects of T."""
    subs = {a[0] for a in target}
    R = [a for a in recovered if a[0] in subs]
    vt = canonical_volume(target, voc)
    if vt == 0: return 1.0
    both = vt + canonical_volume(R, voc) - canonical_volume(list(target) + R, voc)
    return both / vt


def redundant_atoms(atoms):
    """Atoms implied by a different atom of the same set (syntactic redundancy)."""
    by = defaultdict(list)
    for a in atoms: by[a[0]].append(a)
    red = set()
    for s, L in by.items():
        wild = [q for q in L if "*" in q[1:]]
        for p in L:
            for q in wild:
                if q != p and all(x == "*" or x == y for x, y in zip(q[1:], p[1:])):
                    red.add(p); break
    return red


# ------------------------------------------------------------------ recovery metrics
def bundle_requests(C, bundle):
    """Requests the service behind a bundle performs: the grants of its binding in C (through its role and
    matching members). These are the requests a functional check must see allowed."""
    b = next((k for k in bundle if k[0] in BIND), None)
    if b is None or b not in C: return set()
    rk = role_key_of(C[b]); r = C.get(rk)
    if r is None: return set()
    crs = [C[k] for k in bundle if k[0] == "ClusterRole" and k != rk]
    return grant(C[b], r, crs if r.get("agg") else ())


def recovery_metrics(B, C, surv, bad, final, bundles, AC, voc=None):
    """Complementary metrics (comment 9). need = lost or flagged keys.
    exact_version  : final version equals the pre-incident version C[k];
    availability   : key present and not left in its flagged (truncated) state, unless that state equals C[k];
    signature      : the original score (present, and a flagged key changed its signature);
    permissions    : share of A(C) implied by A(final) (canonical volume when voc is given);
    dependencies   : affected bundles whose objects are all present and whose binding resolves to its role;
    service_requests: affected bundles whose own C-requests are all allowed by A(final)."""
    need = (set(C) - set(surv)) | set(bad)
    sig = lambda X, k: X[k]["sig"] if k in X else None
    n = max(len(need), 1)
    exact = sum(sig(final, k) == C[k]["sig"] for k in need) / n if need else 1.0
    avail = sum(k in final and (k not in bad or final[k]["sig"] != surv[k]["sig"] or surv[k]["sig"] == C[k]["sig"]) for k in need) / n if need else 1.0
    sigs = sum(k in final and not (k in bad and final[k]["sig"] == surv[k]["sig"]) for k in need) / n if need else 1.0
    Af = sara.effective(final)
    if voc is None:
        perms = (1 - len(sara.Cover(Af).uncovered(AC)) / len(AC)) if AC else 1.0
    else:
        perms = canonical_coverage(AC, Af, voc) if AC else 1.0
    aff = [b for b in bundles if any(k in need for k in b)]
    cov = sara.Cover(Af)
    def deps(b):
        if not all(k in final for k in b): return False
        bk = next((k for k in b if k[0] in BIND), None)
        return bk is None or role_key_of(final[bk]) in final
    def serv(b):
        q = bundle_requests(C, b)
        return all(cov.covers(p) for p in q)
    return dict(exact_version=exact, availability=avail, signature=sigs, permissions=perms,
                dependencies=(sum(map(deps, aff)) / len(aff)) if aff else 1.0,
                service_requests=(sum(map(serv, aff)) / len(aff)) if aff else 1.0)


# ------------------------------------------------------------------ perturbed policies
def perturb_policy(AC, AB, AS, kind, frac, rng):
    """Policy variants built from the true pre-incident permissions AC.
    missing : drop a share of AC (incomplete policy);
    stale   : add a share of the stale atoms AB - AC (outdated policy);
    broad   : add verb wildcards for a share of (subject, scope, group, resource) cells (excessively permissive).
    AS (survivor grants) is used by the survivor-tolerant variant in the driver."""
    AC = set(AC)
    if kind == "missing":
        drop = set(rng.sample(sorted(AC), int(round(frac * len(AC)))))
        return AC - drop
    if kind == "stale":
        st = sorted(set(AB) - sara.Cover(AC).exact)
        st = [p for p in st if not sara.Cover(AC).covers(p)]
        return AC | set(rng.sample(st, int(round(frac * len(st)))))
    if kind == "broad":
        cells = sorted({a[:4] for a in AC})
        pick = rng.sample(cells, int(round(frac * len(cells))))
        return AC | {c + ("*", "*") for c in pick}
    raise ValueError(kind)


# ------------------------------------------------------------------ phased recovery baseline
def phased(B, C, surv, bad, P_cov, objective="objects", write_model="whole"):
    """General phased baseline with confirmed barriers (comment 7).
    Phase 0 deletes surviving bindings that are flagged and either change roleRef or take part in a conflict
    of the one-shot candidate set; deletion only removes grants, so every partial outcome is safe.
    Phase 1 restores roles (plain, aggregated, members) with SARA from the confirmed state.
    Phase 2 restores bindings and Group objects with SARA from the confirmed state.
    Each phase is universally safe relative to the confirmed state that starts it.
    Returns final state and accounting."""
    cand = planner.candidates(B, surv, True, bad)
    off = offered_versions(B, surv, cand)
    forb, edges, hyper = conflicts_offered(off, P_cov)
    involved = set(forb) | {k for e in edges for k in e} | {k for h in hyper for k in h}
    D = sorted(k for k in cand if k in surv and k[0] in BIND and (roleref_change(B, surv, k) or k in involved))
    X1 = {k: v for k, v in surv.items() if k not in set(D)}
    roles = {k for k in cand if k[0] in ("Role", "ClusterRole")}
    Br = {k: B[k] for k in B if k in roles}
    if write_model == "velero":
        S1, _ = plan_constrained(Br, X1, P_cov, True, objective, overwrite_keys=set(bad) & roles, feasibility="model", write_model="velero")
    else:
        S1, _ = planner.plan(Br, X1, P_cov, True, objective, overwrite_keys=set(bad) & roles)
    lab = (lambda o: with_labels(o)) if write_model == "velero" else (lambda o: o)
    X2 = dict(X1); X2.update({k: lab(B[k]) for k in S1})
    rest = {k for k in cand if k not in roles}
    Bb = {k: B[k] for k in B if k in rest}
    if write_model == "velero":
        S2, _ = plan_constrained(Bb, X2, P_cov, True, objective, overwrite_keys=set(bad) & rest, feasibility="model", write_model="velero")
    else:
        S2, _ = planner.plan(Bb, X2, P_cov, True, objective, overwrite_keys=set(bad) & rest)
    X3 = dict(X2); X3.update({k: lab(B[k]) for k in S2})
    return X3, dict(deletes=len(D), writes=len(S1) + len(S2), ops=len(D) + len(S1) + len(S2), barriers=3,
                    states=[X1, X2, X3], deleted=D, S1=S1, S2=S2)


# ------------------------------------------------------------------ failure models
def unsafe_clauses(offered, P_cov):
    """Unsafe tuples as (writes that must take effect, writes that must not)."""
    out = set()
    for tk, g in tuples_offered(offered):
        if any(not P_cov.covers(p) for p in g):
            y = frozenset(k for k, t in tk if t in ATTEMPT_TAGS)
            n = frozenset(k for k, t in tk if t == "S" and any(tt in ATTEMPT_TAGS for tt, _ in offered.get(k, [])))
            out.add((y, n))
    return out


def risk_poly(clauses):
    """Exact unsafe-outcome polynomial: {(successes, failures): coefficient}, summed over the decision paths
    on which some unsafe tuple is realised. Writes not decided on a path are free and contribute a factor 1."""
    @lru_cache(None)
    def poly(F):
        if not F: return ()
        if (frozenset(), frozenset()) in F: return (((0, 0), 1),)
        k = min(set().union(*(y | n for y, n in F)))
        ok = frozenset((y - {k}, n) for y, n in F if k not in n)
        ko = frozenset((y, n - {k}) for y, n in F if k not in y)
        acc = defaultdict(int)
        for (s, f), c in poly(ok): acc[(s + 1, f)] += c
        for (s, f), c in poly(ko): acc[(s, f + 1)] += c
        return tuple(sorted(acc.items()))
    return dict(poly(frozenset(clauses)))


def risk_iid(clauses, keys=None, q=0.1):
    """P(some unsafe tuple is realised) when each write fails independently with probability q."""
    return float(sum(c * (1 - q) ** s * q ** f for (s, f), c in risk_poly(clauses).items()))


def force(clauses, failed=(), succeeded=()):
    f, s = set(failed), set(succeeded); out = set()
    for y, n in clauses:
        if y & f or n & s: continue
        out.add((y - s, n - f))
    return out


def risk_kind_shock(clauses, keys, q, qk, kinds=("ClusterRole", "Role", "ClusterRoleBinding", "RoleBinding", "Group")):
    """Common-shock model: each resource kind is unavailable with probability qk (all its writes fail);
    otherwise writes fail independently with probability q."""
    keys = sorted(keys); total = 0.0
    present = [k for k in kinds if any(x[0] == k for x in keys)]
    for mask in range(1 << len(present)):
        down = {present[i] for i in range(len(present)) if mask >> i & 1}
        p = qk ** len(down) * (1 - qk) ** (len(present) - len(down))
        failed = {x for x in keys if x[0] in down}
        total += p * risk_iid(force(clauses, failed), [x for x in keys if x not in failed], q)
    return total


def risk_exchangeable(clauses, keys, q, rho):
    """Beta-binomial exchangeable failures: the per-run failure probability Q ~ Beta(a, b) with mean q and
    intra-class correlation rho; writes fail independently given Q. Exact: E[(1-Q)^s Q^f] = B(a+f, b+s)/B(a, b).
    rho=0 recovers the independent model."""
    if rho <= 0: return risk_iid(clauses, keys, q)
    from scipy.special import betaln
    a = q * (1 - rho) / rho; b = (1 - q) * (1 - rho) / rho
    return float(sum(c * math.exp(betaln(a + f, b + s) - betaln(a, b)) for (s, f), c in risk_poly(clauses).items()))


# ================================================================== revision 5 additions
# ------------------------------------------------------------------ pre-recovery cached versions (comment: E0)
def offered_with_history(B, surv, cand, history, write_model="whole"):
    """Offered versions plus versions that an authorizer or controller may still hold from before recovery
    (tag 'H', no write required). history: {key: [version, ...]}, e.g. C(k) for lost or corrupted keys."""
    off = offered_versions(B, surv, cand, write_model)
    for k, vs in history.items():
        seen = {v["sig"] for _, v in off.get(k, [])}
        for v in vs:
            if v["sig"] not in seen:
                off.setdefault(k, []).append(("H", v)); seen.add(v["sig"])
    return off


def unsafe_with_history(B, surv, S, history, P_cov, write_model="whole"):
    """(plan-dependent unsafe tuples, plan-independent unsafe tuples) of the history-extended envelope.
    A plan-independent one needs no write: the stale cache alone is unsafe before recovery starts."""
    off = offered_with_history(B, surv, sorted(S), history, write_model)
    dep, ind = [], []
    for tk, g in tuples_offered(off):
        bad = [p for p in g if not P_cov.covers(p)]
        if bad:
            (dep if any(t in ATTEMPT_TAGS for _, t in tk) else ind).append((tk, bad))
    return dep, ind


def conflicts_history(B, surv, cand, history, P_cov, write_model="whole"):
    """Conflicts of the history-extended envelope; tuples that need no write are ignored (reported separately)."""
    off = offered_with_history(B, surv, cand, history, write_model)
    forb, edges, hyper = set(), set(), set(); independent = 0
    for tk, g in tuples_offered(off):
        if any(not P_cov.covers(p) for p in g):
            need = tuple(sorted({k for k, t in tk if t in ATTEMPT_TAGS}))
            if not need: independent += 1; continue
            if len(need) == 1: forb.add(need[0])
            elif len(need) == 2: edges.add(need)
            else: hyper.add(need)
    edges = {e for e in edges if not (set(e) & forb)}
    hyper = {h for h in hyper if not (set(h) & forb) and not any(set(e) <= set(h) for e in edges)}
    return forb, sorted(edges), sorted(hyper), independent


# ------------------------------------------------------------------ phased recovery across phases
def phased_hazards(B, surv, info, P_cov):
    """Unsafe tuples over all versions that exist at some point of a phased run (survivors, including bindings
    deleted in phase 0, and the backup versions written in phases 1 and 2). Each phase is safe relative to its
    confirmed start; any unsafe tuple here combines versions from different phases, which only a stale view can
    do. Returns the requests outside P that such views could allow."""
    written = sorted(set(info["S1"]) | set(info["S2"]))
    off = offered_versions(B, surv, written)
    out = set()
    for tk, g in tuples_offered(off):
        out |= {p for p in g if not P_cov.covers(p)}
    return out


# ------------------------------------------------------------------ fixed request universe and cell partition
def fixed_universe(*atom_sets, discovery=None, extra_verbs=K8S_VERBS):
    """A request universe fixed once per comparison: every value named in any configuration, policy or
    representation being compared, the values of an API discovery snapshot, the standard verbs, and OTHER.
    Scoring one representation never changes it."""
    voc = [set() for _ in range(5)]
    for A in atom_sets:
        for a in A:
            for i, v in enumerate(a[1:]):
                if v != "*": voc[i].add(v)
    for i, vals in (discovery or {}).items(): voc[i] |= set(vals)
    voc[3] |= set(extra_verbs)
    return tuple(frozenset(v | {OTHER}) for v in voc)


REST = "\u2026rest"


def cells(target, splitters, voc):
    """Partition of down(target) within U into cells on which every atom of `splitters` is all-or-nothing.
    A cell is (subject, (v1..v5)) where vi is a named value or REST (all values of U[i] not named by an atom
    of this subject at field i); its weight is the number of concrete requests it holds. No enumeration of U."""
    by_t, by_s = {}, {}
    for a in target: by_t.setdefault(a[0], []).append(a[1:])
    for a in splitters: by_s.setdefault(a[0], []).append(a[1:])
    out = []
    for subj, tb in by_t.items():
        sb = by_s.get(subj, []) + tb
        def rec(i, tboxes, sboxes, prefix, w):
            if not tboxes: return
            if i == 5:
                out.append((subj, tuple(prefix), w)); return
            named = sorted({b[i] for b in sboxes if b[i] != "*"} & voc[i])
            for v in named:
                tt = [b for b in tboxes if b[i] in ("*", v)]
                if tt: rec(i + 1, tt, [b for b in sboxes if b[i] in ("*", v)], prefix + [v], w)
            rest = len(voc[i]) - len(named)
            if rest > 0:
                tt = [b for b in tboxes if b[i] == "*"]
                if tt: rec(i + 1, tt, [b for b in sboxes if b[i] == "*"], prefix + [REST], w * rest)
        rec(0, tb, sb, [], 1)
    return out


def covers_cell(atom, cell):
    subj, vals, _ = cell
    return atom[0] == subj and all(a == "*" or (v != REST and a == v) for a, v in zip(atom[1:], vals))


def completion_versions(B, X, free, write_model="whole"):
    """Versions that can occur at successful completion: the survivor of every key (kept if its write is not
    selected) and, for each selected candidate, its backup version (with the restore labels under the Velero
    model). Failure-only outcomes (tag 'L', the labelled survivor) are excluded: they enter the safety
    constraints, never the objective."""
    off = offered_versions(B, X, free, write_model)
    return {k: [(t, v) for t, v in o if t != "L"] for k, o in off.items()}


def plan_canonical_permissions(B, X, P_cov, AC, voc, allow_overwrite=True, overwrite_keys=None, feasibility="inplace",
                               write_model="whole"):
    """SARA's permission objective in canonical form:  max sum_c w_c z_c  subject to the universal conflict
    constraints, z_c <= sum of y_tau over tuples tau whose grant covers cell c, and y_tau <= x_k for each
    backup version in tau, y_tau <= 1 - x_k for each survivor of a candidate in tau. Cells partition
    down(A(C)) within U and have weights |c|; the universe is never enumerated.
    write_model='velero': the conflicts are formed over O^V, including the labelled survivors of attempted
    writes; the objective tuples range over completion versions only (labelled backups, unlabelled survivors)."""
    cand, bad = feasible_candidates(B, X, allow_overwrite, overwrite_keys, feasibility)
    if write_model == "whole":
        forb, edges, hyper = planner.conflicts(B, X, P_cov, cand)
    else:
        forb, edges, hyper = conflicts_offered(offered_versions(B, X, cand, write_model), P_cov)
    free = [k for k in cand if k not in forb]
    if write_model == "whole":
        tl = [(tk, g) for tk, g in planner.tuples(B, X, free)]
    else:
        tl = [(tk, g) for tk, g in tuples_offered(completion_versions(B, X, free, write_model))]
    allg = set().union(*[g for _, g in tl]) if tl else set()
    cl = cells(AC, allg, voc)
    m, x = planner._base_model(free, edges, hyper)
    if not free: return set(), dict(cells=len(cl))
    eps = 1e-6 / (len(free) + 1)
    for k in free: m.c[x[k]] = eps
    cover = [[] for _ in cl]
    idx = {}
    for j, c in enumerate(cl): idx.setdefault(c[0], []).append(j)
    for tk, g in tl:
        cov = {j for a in g for j in idx.get(a[0], ()) if covers_cell(a, cl[j])}
        if not cov: continue
        y = m.var(binary=False)
        for k, t in tk:
            if t == "B": m.le({y: 1, x[k]: -1}, 0)
            elif k in x: m.le({y: 1, x[k]: 1}, 1)
        for j in cov: cover[j].append(y)
    for j, ys in enumerate(cover):
        if not ys: continue
        z = m.var(binary=False); m.c[z] = cl[j][2]
        cf = {z: 1}
        for y in ys: cf[y] = cf.get(y, 0) - 1
        m.le(cf, 0)
    sol = m.solve()
    return {k for k in free if sol[x[k]] > 0.5}, dict(cells=len(cl))
