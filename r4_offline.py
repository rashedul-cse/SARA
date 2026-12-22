"""Revision 4 offline experiments. Usage: python r4_offline.py <experiment> [workers]
experiments: tables | factorial | canonical | policy | phased | failures | scale | all
Outputs go to results_r4/. Every experiment is seeded; see the README for the seeds."""
import sys, os, csv, time, json, copy, random, zlib, math, itertools, hashlib
from collections import defaultdict, Counter
from multiprocessing import Pool
import numpy as np
from sarakit import common as cc
import sara, planner, synthetic, experiments2 as exp, ext

OUT = "results_r4"
os.makedirs(OUT, exist_ok=True)


def write(name, rows):
    with open(os.path.join(OUT, name + ".csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)


def boot(units, B=2000, seed=2327):
    """Percentile bootstrap of the mean over units (organisations)."""
    a = np.asarray(units, float)
    if len(a) == 0: return (np.nan, np.nan, np.nan)
    d = np.random.default_rng(seed).choice(a, size=(B, len(a))).mean(1)
    return (a.mean(), *np.quantile(d, [.025, .975]))


def org(horizon, seed, epd=0.5, mix="base", n_ns=6):
    """The organisations of experiments2.run_org (same seeds), so the original tables are reproducible."""
    rng = random.Random(zlib.crc32(f"{horizon}-{seed}-{epd}-{mix}-{n_ns}".encode()))
    B, users, team = synthetic.init_org(rng, n_ns=n_ns, n_users=max(40, 7 * n_ns))
    C = copy.deepcopy(B)
    for _ in range(int(epd * horizon * n_ns / 6)): synthetic.churn_step(C, rng, users, team, mix)
    return rng, B, C


def order_keys(S):
    return [k for kind in sara.VELERO_ORDER for k in sorted(S) if k[0] == kind]


# =========================================================== E1: Tables 5/6 with API feasibility and new metrics
STRATS = ["velero_none", "velero_update", "rollback", "redeploy_oracle", "prefix_create", "prefix_overwrite",
          "sara_create", "sara_update", "sara_perms", "sara_services", "phased"]
FEAS_DEPENDENT = {"velero_update", "prefix_overwrite", "sara_update", "sara_perms", "sara_services"}


def run_strategy(B, C, surv, bad, P, AC, AB, bundles, strategy, feas):
    need = (set(C) - set(surv)) | set(bad)
    t = time.perf_counter(); start = surv; succeeded = None; final = None; info = {}
    infeasible = {k for k in B if ext.roleref_change(B, surv, k)}
    if strategy == "velero_none":
        succeeded = [k for k, _ in sara.restore_sequence(B, surv, "none")]
    elif strategy == "velero_update":
        att = [k for k, _ in sara.restore_sequence(B, surv, "update")]
        succeeded = [k for k in att if not (feas == "inplace" and k in infeasible)]
        info["failed"] = len(att) - len(succeeded)
    elif strategy == "rollback":
        start = {}; succeeded = order_keys(B)
    elif strategy == "redeploy_oracle":
        final = dict(surv); final.update({k: C[k] for k in need})
    elif strategy == "prefix_create":
        succeeded = order_keys(planner.final_only(B, surv, P, False))
    elif strategy == "prefix_overwrite":
        ok = set(bad) - (infeasible if feas == "inplace" else set())
        succeeded = order_keys(planner.final_only(B, surv, P, True, ok))
    elif strategy == "sara_create":
        S, info = planner.plan(B, surv, P, False, "objects"); succeeded = order_keys(S)
    elif strategy in ("sara_update", "sara_perms", "sara_services"):
        obj = {"sara_update": "objects", "sara_perms": "permissions", "sara_services": "services"}[strategy]
        req = [(tuple(k for k in keys if k in need), 1.0) for keys in bundles if any(k in need for k in keys)]
        S, info = ext.plan_constrained(B, surv, P, True, obj, AC=AC, bundles=req, overwrite_keys=bad,
                                       feasibility=feas)
        succeeded = order_keys(S)
    elif strategy == "phased":
        final, pinfo = ext.phased(B, C, surv, bad, P)
        info = dict(deletes=pinfo["deletes"], ops=pinfo["ops"])
    plan_ms = (time.perf_counter() - t) * 1e3
    if final is None:
        final = dict(start); final.update({k: B[k] for k in succeeded})
    Af = sara.effective(final)
    if strategy in ("redeploy_oracle", "phased"): univ = False
    elif strategy == "rollback": univ = bool(P.uncovered(sara.effective(B)))
    else: univ = (not planner.universally_safe(B, start, P, succeeded)) if succeeded else False
    m = ext.recovery_metrics(B, C, surv, bad, final, bundles, AC)
    aff = [b for b in bundles if any(k in need for k in b)]
    okf = lambda k: k in final and not (k in bad and final[k]["sig"] == surv[k]["sig"])
    bundle_sig = (sum(all(okf(k) if k in need else k in final for k in b) for b in aff) / len(aff)) if aff else 1.0
    return dict(strategy=strategy, feasibility=feas, universal_unsafe=int(univ),
                final_violation=int(bool(P.uncovered(Af))), emergent_final=int(bool(sara.Cover(AB | AC).uncovered(Af))),
                stale_final=int(bool(P.uncovered(Af) - sara.Cover(AB | AC).uncovered(Af))),
                bundle_signature=bundle_sig, plan_ms=plan_ms, writes=len(succeeded or []),
                failed=info.get("failed", 0), infeasible=info.get("infeasible", 0), deletes=info.get("deletes", 0), **m)


def tables_org(args):
    sara.OPTIONS.update(groups=False, builtin=False)
    horizon, seed, epd, mix = args
    rng, B, C = org(horizon, seed, epd, mix)
    AB, AC = sara.effective(B), sara.effective(C); P = sara.Cover(AC); bundles = exp.bundles_of(C)
    rows = []
    for i, (scen, surv, bad) in enumerate(exp.scenarios(C, rng)):
        for s in STRATS:
            for feas in (("model", "inplace") if s in FEAS_DEPENDENT else ("inplace",)):
                r = run_strategy(B, C, surv, bad, P, AC, AB, bundles, s, feas)
                r.update(horizon=horizon, seed=seed, epd=epd, mix=mix, scenario=scen, draw=i,
                         roleref_flags=sum(ext.roleref_change(B, surv, k) for k in bad))
                rows.append(r)
    return rows


def tables(workers):
    settings = [(h, s, 0.5, "base") for h in (7, 30, 90) for s in range(60)]
    settings += [(30, s, e, m) for e, m in [(0.25, "base"), (1.0, "base"), (0.5, "low_subject"), (0.5, "high_subject")] for s in range(30)]
    with Pool(workers) as p:
        rows = [r for rs in p.imap(tables_org, settings, chunksize=2) for r in rs]
    write("tables_runs", rows)
    summarise_tables(rows)


METRICS = ["universal_unsafe", "emergent_final", "stale_final", "signature", "exact_version", "availability", "permissions",
           "dependencies", "service_requests", "bundle_signature"]


def summarise_tables(rows=None):
    import pandas as pd
    x = pd.DataFrame(rows) if rows is not None else pd.read_csv(os.path.join(OUT, "tables_runs.csv"))
    out = []
    for (h, epd, mix, s, feas), g in x.groupby(["horizon", "epd", "mix", "strategy", "feasibility"]):
        per = g.groupby("seed")
        rec = dict(horizon=h, epd=epd, mix=mix, strategy=s, feasibility=feas, runs=len(g), orgs=g.seed.nunique(),
                   median_plan_ms=g.plan_ms.median(), writes=g.writes.mean(), failed=g.failed.mean(), infeasible=g.infeasible.mean())
        for m in METRICS:
            mean, lo, hi = boot(per[m].mean().to_numpy() * 100)
            rec[m] = round(mean, 2); rec[m + "_lo"] = round(lo, 2); rec[m + "_hi"] = round(hi, 2)
        out.append(rec)
    write("tables_summary", out)
    # paired effect of the feasibility rule
    pair = []
    for (h, epd, mix, s), g in x[x.strategy.isin(FEAS_DEPENDENT)].groupby(["horizon", "epd", "mix", "strategy"]):
        a = g[g.feasibility == "model"].set_index(["seed", "draw"]); b = g[g.feasibility == "inplace"].set_index(["seed", "draw"])
        for m in ["signature", "exact_version", "availability", "permissions", "service_requests", "universal_unsafe"]:
            d = (b[m] - a[m]).groupby(level=0).mean().to_numpy() * 100
            mean, lo, hi = boot(d)
            pair.append(dict(horizon=h, epd=epd, mix=mix, strategy=s, metric=m, diff=round(mean, 2), lo=round(lo, 2), hi=round(hi, 2),
                             runs_changed=int(((b[m] - a[m]).abs() > 1e-12).sum())))
    write("tables_feasibility_effect", pair)
    flags = x[(x.strategy == "sara_update") & (x.feasibility == "inplace")]
    with open(os.path.join(OUT, "tables_notes.txt"), "w") as f:
        for (h, epd, mix), g in flags.groupby(["horizon", "epd", "mix"]):
            f.write(f"{h} {epd} {mix}: runs {len(g)}, runs with a flagged roleRef change {int((g.roleref_flags > 0).sum())}, flagged roleRef changes {int(g.roleref_flags.sum())}\n")
        v = x[(x.strategy == "velero_update") & (x.feasibility == "inplace")]
        for (h, epd, mix), g in v.groupby(["horizon", "epd", "mix"]):
            f.write(f"velero update {h} {epd} {mix}: failed in-place writes total {int(g.failed.sum())} in {int((g.failed > 0).sum())} runs\n")


# =========================================================== E2: when does exact selection help?
SENSITIVE = {"secrets", "invoices"}


def gen_variant(seed, epd=0.5, shared=False, n_agg=1, horizon=30, n_ns=6):
    """Synthetic organisation with optional shared roles and extra aggregated ClusterRoles."""
    rng = random.Random(zlib.crc32(f"fact-{seed}-{epd}-{shared}-{n_agg}-{horizon}".encode()))
    B, users, team = synthetic.init_org(rng, n_ns=n_ns, n_users=7 * n_ns)
    if shared:
        for t in range(n_ns):
            ns = f"team{t}"; members = [u for u in users if team[u] == ns] or users
            for r in range(4):
                nm = f"{ns}-extra{r}"; target = f"{ns}-role{rng.randrange(4)}"
                B[("RoleBinding", ns, nm)] = synthetic.binding("RoleBinding", ns, nm, ("Role", target), rng.sample(members, min(len(members), rng.randint(1, 3))))
    labels = ["aggregate-to-platform-view"] + [f"aggregate-to-agg{j}" for j in range(1, n_agg)]
    for j in range(1, n_agg):
        nm = f"agg{j}"
        B[("ClusterRole", "", nm)] = synthetic.role("ClusterRole", "", nm, [], agg=[{"matchLabels": {labels[j]: "true"}}])
        B[("ClusterRoleBinding", "", nm)] = synthetic.binding("ClusterRoleBinding", "", nm, ("ClusterRole", nm), rng.sample(users, 5))
    if n_agg > 1:
        for m in range(3):
            o = B[("ClusterRole", "", f"view-ext{m}")]
            lab = dict(o["labels"])
            for j in range(1, n_agg):
                if rng.random() < 0.5: lab[labels[j]] = "true"
            B[("ClusterRole", "", f"view-ext{m}")] = synthetic.role("ClusterRole", "", f"view-ext{m}", o["rules"], labels=lab)
    C = copy.deepcopy(B)
    for _ in range(int(epd * horizon * n_ns / 6)):
        ev = rng.random()
        if n_agg > 1 and ev < 0.08:
            m = f"view-ext{rng.randrange(3)}"; o = C[("ClusterRole", "", m)]; lab = dict(o["labels"]); L = rng.choice(labels)
            if L in lab: lab.pop(L)
            else: lab[L] = "true"
            C[("ClusterRole", "", m)] = synthetic.role("ClusterRole", "", m, o["rules"] if rng.random() < 0.5 else synthetic.rand_rules(rng), labels=lab)
        else:
            synthetic.churn_step(C, rng, users, team)
    return rng, B, C


def services_of(C, rng, overlap):
    base = exp.bundles_of(C)
    if not overlap: return [set(b) for b in base]
    binds = [b for b in base]
    out = []
    for _ in range(len(binds)):
        k = rng.choice([2, 3]); pick = rng.sample(binds, k)
        out.append(set().union(*map(set, pick)))
    return out


def weights_for(keys, hetero, salt):
    if not hetero: return {k: 1.0 for k in keys}
    out = {}
    for k in keys:
        u = int(hashlib.sha256((salt + repr(k)).encode()).hexdigest()[:12], 16) / 16 ** 12
        out[k] = float(np.exp(1.0 * math.sqrt(2) * _erfinv(2 * u - 1)))   # lognormal(0, 1)
    return out


def _erfinv(y):
    from scipy.special import erfinv
    return erfinv(max(min(y, 1 - 1e-12), -1 + 1e-12))


def perm_weight(p, hetero):
    if not hetero: return 1.0
    return 10.0 if (p[3] in SENSITIVE or p[4] in ("create", "update", "delete", "*")) else 1.0


def exact_weighted(B, X, P, free, E, obj, wobj=None, AC=None, wperm=None, req=None):
    edges = [tuple(sorted(e)) for e in E if len(e) == 2]; hyper = [tuple(sorted(e)) for e in E if len(e) > 2]
    m, x = planner._base_model(free, edges, hyper)
    eps = 1e-6 / (len(free) + 1)
    for k in free: m.c[x[k]] = eps
    if obj == "objects":
        for k in free: m.c[x[k]] = wobj[k]
    elif obj == "services":
        for keys, wt in req:
            if not keys or any(k not in x for k in keys): continue
            sv = m.var(); m.c[sv] = wt
            for k in keys: m.le({sv: 1, x[k]: -1}, 0)
    else:
        legit = sorted(AC); bysub = defaultdict(list)
        for i, q in enumerate(legit): bysub[q[0]].append(i)
        cover = [[] for _ in legit]
        for tk, g in planner.tuples(B, X, free):
            cov = set()
            for a in g:
                for i in bysub.get(a[0], ()):
                    if all(aa == "*" or aa == qq for aa, qq in zip(a[1:], legit[i][1:])): cov.add(i)
            if not cov: continue
            y = m.var(binary=False)
            for k, t in tk:
                if t == "B": m.le({y: 1, x[k]: -1}, 0)
                elif k in x: m.le({y: 1, x[k]: 1}, 1)
            for i in cov: cover[i].append(y)
        for i, ys in enumerate(cover):
            if not ys: continue
            z = m.var(binary=False); m.c[z] = wperm[legit[i]]
            cf = {z: 1}
            for y in ys: cf[y] = cf.get(y, 0) - 1
            m.le(cf, 0)
    if not free: return set()
    sol = m.solve()
    return {k for k in free if sol[x[k]] > 0.5}


def perm_rules(B, X, free, AC):
    ids = {p: i for i, p in enumerate(sorted(AC))}; bysub = defaultdict(list)
    for p in AC: bysub[p[0]].append(p)
    rules = []
    for t, G in planner.tuples(B, X, free):
        pos = frozenset(k for k, tag in t if tag == "B"); neg = frozenset(k for k, tag in t if tag == "S" and k in set(free))
        mask = 0
        for atom in G:
            for p in bysub[atom[0]]:
                if all(x == y or x == "*" for x, y in zip(atom[1:], p[1:])): mask |= 1 << ids[p]
        if mask: rules.append((pos, neg, mask))
    return rules, ids


def value_perm(S, rules, wmask):
    mask = 0
    for y, n, z in rules:
        if y <= S and not n & S: mask |= z
    return sum(w * (mask & mm).bit_count() for w, mm in wmask)


def factorial_case(args):
    sara.OPTIONS.update(groups=False, builtin=False)
    setting, seed = args
    cfg = FACT[setting]
    rng, B, C = gen_variant(seed, cfg["epd"], cfg["shared"], cfg["n_agg"])
    AC = sara.effective(C); P = sara.Cover(AC)
    services = services_of(C, random.Random(seed * 7 + 1), cfg["overlap"])
    rows = []
    for i, (scen, X, bad) in enumerate(exp.scenarios(C, rng)):
        K = planner.candidates(B, X, True, bad)
        f, e, hh = planner.conflicts(B, X, P, K)
        free = sorted(set(K) - f, key=lambda k: (sara.VELERO_ORDER.index(k[0]), k))
        E = [frozenset(t) for t in e + hh]
        adj = defaultdict(list)
        for c in E:
            for k in c: adj[k].append(c)
        feasible = lambda S, k: not any(c <= S | {k} for c in adj[k])
        need = (set(C) - set(X)) | set(bad)
        wobj = weights_for(free, cfg["hetero"], f"o{seed}")
        req = []
        for j, s in enumerate(services):
            d = frozenset(s & need)
            if d: req.append((d, weights_for([("svc", j)], cfg["hetero"], f"s{seed}")[("svc", j)]))
        wperm = {p: perm_weight(p, cfg["hetero"]) for p in AC}
        dens = len(E) / max(len(free), 1)
        for obj in ("objects", "permissions", "services"):
            # fixed-order greedy
            G = set()
            for k in free:
                if feasible(G, k): G.add(k)
            # objective-aware greedy
            if obj == "objects":
                A = set()
                for k in sorted(free, key=lambda k: (-wobj[k], sara.VELERO_ORDER.index(k[0]), k)):
                    if feasible(A, k): A.add(k)
                val = lambda S: sum(wobj[k] for k in S)
            elif obj == "services":
                A = set()
                for d, w in sorted(req, key=lambda dw: (-dw[1], sorted(dw[0]))):
                    if d <= set(free) and not any(c <= A | d for c in E): A |= d
                val = lambda S: sum(w for d, w in req if d <= S)
            else:
                rules, ids = perm_rules(B, X, free, AC)
                inv = sorted(ids, key=ids.get)
                m10 = sum(1 << ids[p] for p in inv if wperm[p] > 1); m1 = sum(1 << ids[p] for p in inv if wperm[p] == 1)
                wmask = [(1.0, m1), (10.0, m10)]
                val = lambda S: value_perm(S, rules, wmask)
                A = set(); cur = 0
                while True:
                    rem = [k for k in free if k not in A and feasible(A, k)]
                    if not rem: break
                    best = max(rem, key=lambda k: (val(A | {k}), -free.index(k)))
                    nv = val(A | {best})
                    if nv < cur: break
                    A.add(best); cur = nv
            O = exact_weighted(B, X, P, free, E, obj, wobj, AC, wperm, [(sorted(d), w) for d, w in req])
            for S in (G, A, O): assert not any(c <= S for c in E)
            g, a, o = val(G), val(A), val(O)
            assert o >= max(g, a) - 1e-6, (setting, seed, obj, g, a, o)
            rows.append(dict(setting=setting, seed=seed, draw=i, scenario=scen, objective=obj, candidates=len(K), free=len(free),
                             edges=sum(len(c) == 2 for c in E), hyperedges=sum(len(c) > 2 for c in E), density=dens,
                             fixed=g, aware=a, exact=o, win=int(o > a + 1e-6), rel_gain=(o - a) / a if a > 0 else 0.0))
    return rows


FACT = {
    "base": dict(epd=0.5, shared=False, n_agg=1, overlap=False, hetero=False),
    "churn1.0": dict(epd=1.0, shared=False, n_agg=1, overlap=False, hetero=False),
    "churn2.0": dict(epd=2.0, shared=False, n_agg=1, overlap=False, hetero=False),
    "shared_roles": dict(epd=0.5, shared=True, n_agg=1, overlap=False, hetero=False),
    "four_aggregates": dict(epd=0.5, shared=False, n_agg=4, overlap=False, hetero=False),
    "overlapping_services": dict(epd=0.5, shared=False, n_agg=1, overlap=True, hetero=False),
    "heterogeneous_weights": dict(epd=0.5, shared=False, n_agg=1, overlap=False, hetero=True),
    "combined": dict(epd=2.0, shared=True, n_agg=4, overlap=True, hetero=True),
}


def factorial(workers, n=30):
    tasks = [(s, i) for s in FACT for i in range(n)]
    with Pool(workers) as p:
        rows = [r for rs in p.imap_unordered(factorial_case, tasks) for r in rs]
    rows.sort(key=lambda r: (list(FACT).index(r["setting"]), r["seed"], r["draw"], r["objective"]))
    write("factorial_runs", rows)
    import pandas as pd
    x = pd.DataFrame(rows); out = []
    for (s, obj), g in x.groupby(["setting", "objective"], sort=False):
        wins = g.groupby("seed").win.mean().to_numpy() * 100
        mean, lo, hi = boot(wins)
        tot_a, tot_o = g.aware.sum(), g.exact.sum()
        out.append(dict(setting=s, objective=obj, cases=len(g), wins=int(g.win.sum()), win_rate=round(mean, 2), lo=round(lo, 2), hi=round(hi, 2),
                        total_gain_pct=round(100 * (tot_o - tot_a) / tot_a, 3) if tot_a else 0, max_rel_gain_pct=round(100 * g.rel_gain.max(), 2),
                        median_density=round(g.density.median(), 3), hyper_cases=int((g.hyperedges > 0).sum())))
    write("factorial_summary", out)
    # win rate by conflict-density quartile, pooled over settings
    q = []
    for obj, g in x.groupby("objective"):
        g = g[g.edges + g.hyperedges > 0].copy()
        g["bin"] = pd.qcut(g.density.rank(method="first"), 4, labels=["Q1", "Q2", "Q3", "Q4"])
        for b, gg in g.groupby("bin", observed=True):
            q.append(dict(objective=obj, quartile=b, cases=len(gg), density_lo=round(gg.density.min(), 3), density_hi=round(gg.density.max(), 3),
                          win_rate=round(100 * gg.win.mean(), 2), mean_rel_gain_pct=round(100 * gg.rel_gain.mean(), 3)))
    write("factorial_density", q)


# =========================================================== E3: representation invariance of permission utility
def wildcard_org(seed, redundant):
    """30-day organisation in which a quarter of the roles use verb '*' rules. With redundant=True the same rules also
    list get and list explicitly: an equivalent RBAC representation with more syntactic atoms."""
    rng, B, C = org(30, seed)
    pick = random.Random(seed + 99)
    chosen = {k for k in sorted(set(B) | set(C)) if k[0] == "Role" and pick.random() < 0.25}
    def tweak(X):
        Y = {}
        for k, o in X.items():
            if k in chosen:
                rules = []
                for r in o["rules"]:
                    rules.append(dict(r, verbs=["*"]))
                    if redundant: rules.append(dict(r, verbs=["get", "list"]))
                o = synthetic.role(o["kind"], o["ns"], o["name"], rules, labels=o["labels"], agg=o["agg"])
            Y[k] = o
        return Y
    return rng, tweak(B), tweak(C)


def canonical_case(seed):
    sara.OPTIONS.update(groups=False, builtin=False)
    rows = []
    reps = {}
    for red in (False, True):
        rng, B, C = wildcard_org(seed, red)
        reps[red] = (rng, B, C)
    voc = ext.vocabulary(sara.effective(reps[True][2]), sara.effective(reps[True][1]))
    scen = {red: list(exp.scenarios(reps[red][2], reps[red][0])) for red in reps}
    for i in range(len(scen[False])):
        res = {}
        for red in (False, True):
            rng, B, C = reps[red]; name, X, bad = scen[red][i]
            AC = sara.effective(C); P = sara.Cover(AC)
            concrete = set()
            for a in AC:
                vs = sorted(voc[3]) if a[4] == "*" else [a[4]]
                concrete |= {a[:4] + (v,) + a[5:] for v in vs}
            S_raw, _ = planner.plan(B, X, P, True, "permissions", AC=AC, overwrite_keys=bad)
            S_can, _ = planner.plan(B, X, P, True, "permissions", AC=concrete, overwrite_keys=bad)
            for label, S in (("raw_objective", S_raw), ("canonical_objective", S_can)):
                F = dict(X); F.update({k: B[k] for k in S}); Af = sara.effective(F)
                raw = 1 - len(sara.Cover(Af).uncovered(AC)) / len(AC)
                can = ext.canonical_coverage(AC, Af, voc)
                res[(red, label)] = (raw, can, len(AC), len(ext.redundant_atoms(AC)), frozenset(k for k in S))
        for label in ("raw_objective", "canonical_objective"):
            a, b = res[(False, label)], res[(True, label)]
            rows.append(dict(seed=seed, draw=i, scenario=scen[False][i][0], objective=label,
                             atoms_plain=a[2], atoms_redundant=b[2], redundant_atoms=b[3],
                             raw_plain=a[0], raw_redundant=b[0], canonical_plain=a[1], canonical_redundant=b[1],
                             same_plan=int(a[4] == b[4])))
    return rows


def canonical(workers, n=60):
    with Pool(workers) as p:
        rows = [r for rs in p.imap(canonical_case, range(n)) for r in rs]
    write("canonical_runs", rows)
    import pandas as pd
    x = pd.DataFrame(rows); out = []
    for obj, g in x.groupby("objective"):
        out.append(dict(objective=obj, cases=len(g),
                        raw_score_differs=int(((g.raw_plain - g.raw_redundant).abs() > 1e-9).sum()),
                        max_raw_diff_pts=round(100 * (g.raw_plain - g.raw_redundant).abs().max(), 2),
                        mean_raw_diff_pts=round(100 * (g.raw_plain - g.raw_redundant).abs().mean(), 3),
                        canonical_differs=int(((g.canonical_plain - g.canonical_redundant).abs() > 1e-9).sum()),
                        same_plan=int(g.same_plan.sum()), mean_redundant_share=round(100 * (g.redundant_atoms / g.atoms_redundant).mean(), 2),
                        mean_canonical=round(100 * g.canonical_plain.mean(), 2)))
    write("canonical_summary", out)


# =========================================================== E4: policy errors
POLICY = [("exact", 0.0)] + [(k, f) for k in ("missing", "stale", "broad") for f in (0.05, 0.10, 0.25)] + [("outdated", 7), ("outdated", 15)]


def policy_org(seed):
    sara.OPTIONS.update(groups=False, builtin=False)
    # same organisation as org(30, seed), keeping the configuration after every churn event
    rng = random.Random(zlib.crc32(f"30-{seed}-0.5-base-6".encode()))
    B, users, team = synthetic.init_org(rng, n_ns=6, n_users=42)
    C = copy.deepcopy(B); hist = [copy.deepcopy(C)]
    for _ in range(15):
        synthetic.churn_step(C, rng, users, team, "base"); hist.append(copy.deepcopy(C))
    AB, AC = sara.effective(B), sara.effective(C); Ptrue = sara.Cover(AC); bundles = exp.bundles_of(C)
    rows = []
    for i, (scen, X, bad) in enumerate(exp.scenarios(C, rng)):
        AS = sara.effective(X)
        for kind, frac in POLICY:
            prng = random.Random(f"policy/{seed}/{i}/{kind}/{frac}")
            if kind == "exact": Pset = set(AC)
            elif kind == "outdated": Pset = sara.effective(hist[len(hist) - 1 - int(round(0.5 * frac))])
            else: Pset = ext.perturb_policy(AC, AB, AS, kind, frac, prng)
            for mode in (("strict", "tolerant") if kind in ("missing", "outdated") else ("strict",)):
                Pp = set(Pset) | (AS if mode == "tolerant" else set())
                Pc = sara.Cover(Pp)
                infeasible = bool(Pc.uncovered(AS))
                if infeasible: S = set()
                else: S, _ = ext.plan_constrained(B, X, Pc, True, "objects", overwrite_keys=bad)
                F = dict(X); F.update({k: B[k] for k in S})
                m = ext.recovery_metrics(B, C, X, bad, F, bundles, AC)
                Af = sara.effective(F)
                stale = Ptrue.uncovered(Af)
                rows.append(dict(seed=seed, draw=i, scenario=scen, kind=kind, frac=frac, mode=mode, infeasible=int(infeasible),
                                 writes=len(S), true_universal_unsafe=int(bool(S) and not planner.universally_safe(B, X, Ptrue, S)),
                                 true_final_violation=int(bool(stale)), stale_atoms=len(stale), **m))
    return rows


def policy(workers, n=60):
    with Pool(workers) as p:
        rows = [r for rs in p.imap(policy_org, range(n)) for r in rs]
    write("policy_runs", rows)
    import pandas as pd
    x = pd.DataFrame(rows); out = []
    for (kind, frac, mode), g in x.groupby(["kind", "frac", "mode"], sort=False):
        rec = dict(kind=kind, frac=frac, mode=mode, runs=len(g))
        for m in ["infeasible", "true_universal_unsafe", "true_final_violation", "availability", "exact_version", "permissions", "service_requests"]:
            mean, lo, hi = boot(g.groupby("seed")[m].mean().to_numpy() * 100)
            rec[m] = round(mean, 2); rec[m + "_lo"] = round(lo, 2); rec[m + "_hi"] = round(hi, 2)
        rec["mean_stale_atoms"] = round(g.stale_atoms.mean(), 2)
        out.append(rec)
    write("policy_summary", out)


# =========================================================== E5: phased baseline
def phased_org(args):
    sara.OPTIONS.update(groups=False, builtin=False)
    horizon, seed = args
    rng, B, C = org(horizon, seed)
    AB, AC = sara.effective(B), sara.effective(C); P = sara.Cover(AC); bundles = exp.bundles_of(C)
    rows = []
    for i, (scen, X, bad) in enumerate(exp.scenarios(C, rng)):
        legit0 = sara.effective(X) & AC
        for method in ("sara_update", "sara_update_model", "phased"):
            t = time.perf_counter()
            if method == "phased":
                F, info = ext.phased(B, C, X, bad, P)
                both = legit0 & sara.effective(F)
                interrupted = len(both - (sara.effective(info["states"][0]) & sara.effective(info["states"][1])))
                lost_at_end = len(legit0 - sara.effective(F))
                ops, deletes, barriers = info["ops"], info["deletes"], 3
            else:
                S, _ = ext.plan_constrained(B, X, P, True, "objects", overwrite_keys=bad,
                                            feasibility="inplace" if method == "sara_update" else "model")
                F = dict(X); F.update({k: B[k] for k in S})
                interrupted = 0; lost_at_end = len(legit0 - sara.effective(F))
                ops, deletes, barriers = len(S), 0, 1
            ms = (time.perf_counter() - t) * 1e3
            m = ext.recovery_metrics(B, C, X, bad, F, bundles, AC)
            rows.append(dict(horizon=horizon, seed=seed, draw=i, scenario=scen, method=method, ops=ops, deletes=deletes, barriers=barriers,
                             interrupted_atoms=interrupted, legit_survivor_atoms=len(legit0), lost_at_end=lost_at_end, plan_ms=ms,
                             final_violation=int(bool(P.uncovered(sara.effective(F)))), **m))
    return rows


def phased_rollback(args):
    """Planned rollback of active objects (the 180 cases of Section 8.6): survivors are intact and grant access."""
    h, i = args
    rng = random.Random(10000 * h + i)
    B, u, t = synthetic.init_org(rng, n_users=42); C = copy.deepcopy(B)
    for j in range(h // 2): synthetic.churn_step(C, rng, u, t)
    sara.OPTIONS.update(groups=False, builtin=False)
    AB, AC = sara.effective(B), sara.effective(C); P = sara.Cover(AB | AC)
    changed = sorted(k for k in B if B[k]["sig"] != C[k]["sig"])
    K = rng.sample(changed, (len(changed) + 1) // 2); Bk = {k: B[k] for k in K}
    rows = []
    for method in ("sara_update", "sara_update_model", "prefix_greedy", "phased"):
        t0 = time.perf_counter(); interrupted = 0; deletes = 0
        if method == "phased":
            F, info = ext.phased(Bk, C, C, set(K), P)
            both = AC & sara.effective(F)
            gap = both - (sara.effective(info["states"][0]) & sara.effective(info["states"][1]))
            interrupted = len(gap); deletes = info["deletes"]; ops = info["ops"]; restored_after = len(gap)
        else:
            if method == "prefix_greedy":
                S = planner.final_only(Bk, C, P, True)
                S = {k for k in S if not ext.roleref_change(Bk, C, k)}
            else:
                S, _ = ext.plan_constrained(Bk, C, P, True, "objects", feasibility="inplace" if method == "sara_update" else "model")
            F = dict(C); F.update({k: B[k] for k in S}); ops = len(S); restored_after = 0
        ms = (time.perf_counter() - t0) * 1e3
        rows.append(dict(horizon=h, case=i, method=method, requested=len(K), reverted=sum(F.get(k, {}).get("sig") == B[k]["sig"] for k in K),
                         ops=ops, deletes=deletes, interrupted_atoms=interrupted, restored_after_interruption=restored_after,
                         unsafe=int(not planner.universally_safe(Bk, C, P, [k for k in K if F.get(k, {}).get("sig") == B[k]["sig"]])) if method == "prefix_greedy" else 0,
                         plan_ms=ms))
    return rows


def phased_exp(workers):
    with Pool(workers) as p:
        rb = [r for rs in p.imap(phased_rollback, [(h, i) for h in (7, 30, 90) for i in range(60)]) for r in rs]
    write("phased_rollback", rb)
    import pandas as pd
    y = pd.DataFrame(rb); out = []
    for (h, m), g in y.groupby(["horizon", "method"]):
        out.append(dict(horizon=h, method=m, cases=len(g), requested=int(g.requested.sum()), reverted=int(g.reverted.sum()),
                        reverted_pct=round(100 * g.reverted.sum() / g.requested.sum(), 2), ops=int(g.ops.sum()), deletes=int(g.deletes.sum()),
                        cases_with_deletes=int((g.deletes > 0).sum()), interrupted_atoms=int(g.interrupted_atoms.sum()),
                        cases_interrupted=int((g.interrupted_atoms > 0).sum()), restored_after=int(g.restored_after_interruption.sum()),
                        unsafe=int(g.unsafe.sum()), median_plan_ms=round(g.plan_ms.median(), 3)))
    write("phased_rollback_summary", out)
    tasks = [(h, s) for h in (7, 30, 90) for s in range(60)]
    with Pool(workers) as p:
        rows = [r for rs in p.imap(phased_org, tasks, chunksize=2) for r in rs]
    write("phased_runs", rows)
    import pandas as pd
    x = pd.DataFrame(rows); out = []
    for (h, m), g in x.groupby(["horizon", "method"]):
        rec = dict(horizon=h, method=m, runs=len(g))
        for c in ["signature", "exact_version", "availability", "permissions", "service_requests"]:
            mean, lo, hi = boot(g.groupby("seed")[c].mean().to_numpy() * 100)
            rec[c] = round(mean, 2); rec[c + "_lo"] = round(lo, 2); rec[c + "_hi"] = round(hi, 2)
        rec.update(ops=round(g.ops.mean(), 2), deletes=round(g.deletes.mean(), 2), runs_with_deletes=int((g.deletes > 0).sum()),
                   interrupted_atoms=round(g.interrupted_atoms.mean(), 2), runs_interrupted=int((g.interrupted_atoms > 0).sum()),
                   lost_at_end=round(g.lost_at_end.mean(), 2), violations=int(g.final_violation.sum()), median_plan_ms=round(g.plan_ms.median(), 3))
        out.append(rec)
    write("phased_summary", out)


# =========================================================== E6: correlated failures
def failure_case(args):
    h, i = args
    rng = random.Random(10000 * h + i)
    B, u, t = synthetic.init_org(rng, n_users=42); C = copy.deepcopy(B)
    for j in range(h // 2): synthetic.churn_step(C, rng, u, t)
    cc.configure_model(B, C); P = sara.Cover(sara.effective(B) | sara.effective(C))
    changed = sorted(k for k in B if B[k]["sig"] != C[k]["sig"])
    K = rng.sample(changed, (len(changed) + 1) // 2)
    Bk = {k: B[k] for k in K}
    S = planner.final_only(Bk, C, P, True)
    S2 = sorted(k for k in S if not ext.roleref_change(Bk, C, k))
    off = ext.offered_versions(Bk, C, S2)
    cl = ext.unsafe_clauses(off, P)
    rows = []
    for q in (0.01, 0.05, 0.1, 0.2):
        base = dict(horizon=h, case=i, q=q, writes=len(S2), clauses=len(cl))
        rows.append(dict(base, model="independent", param=0, risk=ext.risk_iid(cl, S2, q)))
        for rho in (0.05, 0.2, 0.5):
            rows.append(dict(base, model="exchangeable", param=rho, risk=ext.risk_exchangeable(cl, S2, q, rho)))
        for qk in (0.01, 0.05):
            rows.append(dict(base, model="kind_outage", param=qk, risk=ext.risk_kind_shock(cl, S2, q, qk)))
    # SARA: no unsafe clause at all
    So, _ = planner.plan(Bk, C, P, True)
    assert not ext.unsafe_clauses(ext.offered_versions(Bk, C, sorted(So)), P)
    return rows


def failures(workers):
    tasks = [(h, i) for h in (7, 30, 90) for i in range(60)]
    with Pool(workers) as p:
        rows = [r for rs in p.imap(failure_case, tasks) for r in rs]
    write("failures_runs", rows)
    import pandas as pd
    x = pd.DataFrame(rows)
    out = x.groupby(["model", "param", "q", "horizon"]).risk.mean().mul(100).round(3).unstack("horizon").reset_index()
    out.columns = [str(c) for c in out.columns]
    write("failures_summary", out.to_dict("records"))


# =========================================================== E7: scaling with all comparators
def scale_case(args):
    sara.OPTIONS.update(groups=False, builtin=False)
    n_ns, seed = args
    rng, B, C = synthetic_size(n_ns, seed)
    AC = sara.effective(C); P = sara.Cover(AC); bundles = exp.bundles_of(C)
    rows = []
    from compare import greedy, conflicts as uconf
    from scale import incremental
    for j, (kind, X, bad) in enumerate(exp.scenarios(C, rng, draws=1, corrupt_draws=1)):
        if kind not in ("random_25", "total_loss", "corrupt_25"): continue
        need = (set(C) - set(X)) | set(bad)
        methods = ["prefix_create_incremental", "prefix_incremental", "universal_greedy", "sara_objects", "sara_services"] + \
                  (["sara_permissions"] if n_ns <= 96 else []) + (["prefix_full"] if n_ns <= 48 else [])
        rot = (seed + j) % len(methods); methods = methods[rot:] + methods[:rot]
        for m in methods:
            t = time.perf_counter()
            if m == "prefix_full": S = planner.final_only(B, X, P, True, bad)
            elif m == "prefix_create_incremental": S = sara.plan_final_only_fast(B, X, P)
            elif m == "prefix_incremental": S = incremental(B, X, P, planner.candidates(B, X, True, bad))
            elif m == "universal_greedy": S = greedy(*uconf(B, X, P, planner.candidates(B, X, True, bad)))
            elif m == "sara_objects": S, _ = planner.plan(B, X, P, True, "objects", overwrite_keys=bad)
            elif m == "sara_services":
                req = [(tuple(k for k in keys if k in need), 1.0) for keys in bundles if any(k in need for k in keys)]
                S, _ = planner.plan(B, X, P, True, "services", bundles=req, overwrite_keys=bad)
            else: S, _ = planner.plan(B, X, P, True, "permissions", AC=AC, overwrite_keys=bad)
            rows.append(dict(n_ns=n_ns, objects=len(C), atoms=len(AC), seed=seed, scenario=kind, method=m, ms=(time.perf_counter() - t) * 1e3, writes=len(S)))
    return rows


def synthetic_size(n, seed):
    rng = random.Random(zlib.crc32(f"30-{seed}-0.5-base-{n}".encode()))
    B, u, t = synthetic.init_org(rng, n_ns=n, n_users=7 * n); C = copy.deepcopy(B)
    for _ in range(int(15 * n / 6)): synthetic.churn_step(C, rng, u, t)
    return rng, B, C


def scale(workers):
    tasks = [(n, s) for n in (6, 12, 24, 48, 96, 192, 384, 768) for s in range(10)]
    with Pool(1) as p:   # timings: one process
        rows = [r for rs in p.imap(scale_case, tasks) for r in rs]
    write("scale_runs", rows)
    import pandas as pd
    x = pd.DataFrame(rows)
    out = x.groupby(["n_ns", "method"]).agg(objects=("objects", "median"), median_ms=("ms", "median"), p95_ms=("ms", lambda v: np.percentile(v, 95)),
                                             p99_ms=("ms", lambda v: np.percentile(v, 99)), n=("ms", "size")).reset_index()
    write("scale_summary", out.round(3).to_dict("records"))




# =========================================================== R5-1: stale caches from before recovery (E0)
def history_org(args):
    horizon, seed = args
    sara.OPTIONS.update(groups=False, builtin=False)
    rng, B, C = org(horizon, seed)
    AC = sara.effective(C); P = sara.Cover(AC); bundles = exp.bundles_of(C)
    rows = []
    for i, (scen, X, bad) in enumerate(exp.scenarios(C, rng)):
        H = {k: [C[k]] for k in C if k not in X or k in bad}
        S, _ = ext.plan_constrained(B, X, P, True, "objects", overwrite_keys=bad)
        dep, ind = ext.unsafe_with_history(B, X, S, H, P)
        cand, _ = ext.feasible_candidates(B, X, True, bad, "inplace")
        f, e, hh, indep = ext.conflicts_history(B, X, cand, H, P)
        free = [k for k in cand if k not in f]
        SH = ext.exact_select(free, e, hh, {k: 1.0 for k in free})
        F1 = dict(X); F1.update({k: B[k] for k in S}); F2 = dict(X); F2.update({k: B[k] for k in SH})
        m1 = ext.recovery_metrics(B, C, X, bad, F1, bundles, AC); m2 = ext.recovery_metrics(B, C, X, bad, F2, bundles, AC)
        atoms = set().union(*[set(b) for _, b in dep]) if dep else set()
        rows.append(dict(horizon=horizon, seed=seed, draw=i, scenario=scen, writes=len(S), history_unsafe=int(bool(dep)),
                         unsafe_requests=len(atoms), independent=int(bool(ind) or indep > 0), writes_history_aware=len(SH),
                         availability=m1["availability"], availability_history_aware=m2["availability"],
                         permissions=m1["permissions"], permissions_history_aware=m2["permissions"]))
    return rows


def history_exp(workers):
    tasks = [(h, s) for h in (7, 30, 90) for s in range(60)]
    with Pool(workers) as p:
        rows = [r for rs in p.imap(history_org, tasks, chunksize=2) for r in rs]
    write("history_runs", rows)
    import pandas as pd
    x = pd.DataFrame(rows); out = []
    for h, g in x.groupby("horizon"):
        per = g.groupby("seed")
        rec = dict(horizon=h, runs=len(g), unsafe_runs=int(g.history_unsafe.sum()), independent_runs=int(g.independent.sum()),
                   median_requests=float(g[g.history_unsafe == 1].unsafe_requests.median()) if g.history_unsafe.any() else 0.0)
        for m in ["history_unsafe", "availability", "availability_history_aware", "permissions", "permissions_history_aware"]:
            mean, lo, hi = boot(per[m].mean().to_numpy() * 100)
            rec[m] = round(mean, 2); rec[m + "_lo"] = round(lo, 2); rec[m + "_hi"] = round(hi, 2)
        out.append(rec)
    write("history_summary", out)


# =========================================================== R5-2: hazards across the phases of a phased run
def hazards_case(args):
    h, i = args
    rng = random.Random(10000 * h + i)
    B, u, t = synthetic.init_org(rng, n_users=42); C = copy.deepcopy(B)
    for j in range(h // 2): synthetic.churn_step(C, rng, u, t)
    sara.OPTIONS.update(groups=False, builtin=False)
    P = sara.Cover(sara.effective(B) | sara.effective(C))
    changed = sorted(k for k in B if B[k]["sig"] != C[k]["sig"])
    K = rng.sample(changed, (len(changed) + 1) // 2); Bk = {k: B[k] for k in K}
    F, info = ext.phased(Bk, C, C, set(K), P)
    hz = ext.phased_hazards(Bk, C, info, P)
    return [dict(series="rollback", horizon=h, case=i, deletes=info["deletes"], hazard=int(bool(hz)), hazard_requests=len(hz))]


def hazards_loss(args):
    horizon, seed = args
    sara.OPTIONS.update(groups=False, builtin=False)
    rng, B, C = org(horizon, seed)
    P = sara.Cover(sara.effective(C)); rows = []
    for i, (scen, X, bad) in enumerate(exp.scenarios(C, rng)):
        F, info = ext.phased(B, C, X, bad, P)
        hz = ext.phased_hazards(B, X, info, P)
        rows.append(dict(series="loss", horizon=horizon, case=f"{seed}-{i}", deletes=info["deletes"], hazard=int(bool(hz)), hazard_requests=len(hz)))
    return rows


def hazards_exp(workers):
    with Pool(workers) as p:
        rows = [r for rs in p.imap(hazards_case, [(h, i) for h in (7, 30, 90) for i in range(60)]) for r in rs]
        rows += [r for rs in p.imap(hazards_loss, [(h, s) for h in (7, 30, 90) for s in range(60)]) for r in rs]
    write("hazards_runs", rows)
    import pandas as pd
    x = pd.DataFrame(rows)
    out = x.groupby(["series", "horizon"]).agg(runs=("hazard", "size"), runs_with_deletes=("deletes", lambda d: int((d > 0).sum())),
                                               hazard_runs=("hazard", "sum"), mean_requests=("hazard_requests", "mean")).reset_index()
    write("hazards_summary", out.round(2).to_dict("records"))


# =========================================================== R5-3: fixed universe, three kinds of redundancy
def transform(X, chosen, family, redundant):
    Y = {}
    for k, o in X.items():
        if k in chosen:
            rules = []
            for r in o["rules"]:
                if family == "verb":
                    rules.append(dict(r, verbs=["*"]))
                    if redundant: rules.append(dict(r, verbs=["get", "list"]))
                elif family == "resource":
                    rules.append(dict(r, resources=["*"]))
                    if redundant: rules.append(dict(r, resources=["cronjobs"]))
                else:
                    rules.append(dict(r, apiGroups=["*"]))
                    if redundant: rules.append(dict(r, apiGroups=["apps"]))
            o = synthetic.role(o["kind"], o["ns"], o["name"], rules, labels=o["labels"], agg=o["agg"])
        Y[k] = o
    return Y


def canonical2_case(seed):
    sara.OPTIONS.update(groups=False, builtin=False)
    rows = []
    for family in ("verb", "resource", "group"):
        rng0, B0, C0 = org(30, seed)
        pick = random.Random(seed + 99)
        chosen = {k for k in sorted(set(B0) | set(C0)) if k[0] == "Role" and pick.random() < 0.25}
        reps = {}
        for red in (False, True):
            rng, B, C = org(30, seed)
            reps[red] = (rng, transform(B, chosen, family, red), transform(C, chosen, family, red))
        scen = {red: list(exp.scenarios(reps[red][2], reps[red][0])) for red in reps}
        allatoms = [sara.effective(reps[r][1]) | sara.effective(reps[r][2]) for r in reps]
        U = ext.fixed_universe(*allatoms)
        for i in range(len(scen[False])):
            res = {}
            for red in (False, True):
                rng, B, C = reps[red]; name, X, bad = scen[red][i]
                AC = sara.effective(C); AB = sara.effective(B); P = sara.Cover(AC)
                Uown = ext.vocabulary(AC, AB)          # per-representation universe (flawed)
                S, inf = ext.plan_canonical_permissions(B, X, P, AC, U, True, bad)
                Sraw, _ = planner.plan(B, X, P, True, "permissions", AC=AC, overwrite_keys=bad)
                vals = {}
                for lab, SS in (("cell", S), ("raw", Sraw)):
                    F = dict(X); F.update({k: B[k] for k in SS}); Af = sara.effective(F)
                    vals[lab] = (1 - len(sara.Cover(Af).uncovered(AC)) / len(AC), ext.canonical_coverage(AC, Af, Uown),
                                 ext.canonical_coverage(AC, Af, U), frozenset(SS))
                res[red] = (vals, len(AC), len(ext.redundant_atoms(AC)), inf["cells"])
            for lab in ("cell", "raw"):
                a, b = res[False][0][lab], res[True][0][lab]
                rows.append(dict(family=family, seed=seed, draw=i, objective=lab, atoms_plain=res[False][1], atoms_redundant=res[True][1],
                                 redundant_atoms=res[True][2], cells=res[True][3],
                                 atom_plain=a[0], atom_redundant=b[0], own_plain=a[1], own_redundant=b[1],
                                 fixed_plain=a[2], fixed_redundant=b[2], same_plan=int(a[3] == b[3])))
    return rows


def canonical2(workers, n=60):
    with Pool(workers) as p:
        rows = [r for rs in p.imap(canonical2_case, range(n)) for r in rs]
    write("canonical2_runs", rows)
    import pandas as pd
    x = pd.DataFrame(rows); out = []
    d = lambda a, b: (x.loc[g.index, a] - x.loc[g.index, b]).abs()
    for (fam, obj), g in x.groupby(["family", "objective"], sort=False):
        out.append(dict(family=fam, objective=obj, cases=len(g),
                        atom_differs=int((d("atom_plain", "atom_redundant") > 1e-9).sum()), atom_max=round(100 * d("atom_plain", "atom_redundant").max(), 2),
                        own_differs=int((d("own_plain", "own_redundant") > 1e-9).sum()), own_max=round(100 * d("own_plain", "own_redundant").max(), 2),
                        fixed_differs=int((d("fixed_plain", "fixed_redundant") > 1e-9).sum()), same_plan=int(g.same_plan.sum()),
                        redundant_share=round(100 * (g.redundant_atoms / g.atoms_redundant).mean(), 2), median_cells=float(g.cells.median())))
    write("canonical2_summary", out)



# =========================================================== R6: can probes before the first write reveal a cache?
def silent_org(args):
    """For SARA plans that are unsafe without (E0): is every dangerous cached version visible to some probe made
    before the first write? A cached version H_k is visible if some tuple over survivors and cached versions
    alone, using H_k, grants a request that the surviving configuration does not. A dangerous tuple whose cached
    versions are all invisible ('silent') cannot be ruled out by any sampled authorization check."""
    horizon, seed = args
    sara.OPTIONS.update(groups=False, builtin=False)
    rng, B, C = org(horizon, seed)
    AC = sara.effective(C); P = sara.Cover(AC)
    rows = []
    for i, (scen, X, bad) in enumerate(exp.scenarios(C, rng)):
        H = {k: [C[k]] for k in C if k not in X or k in bad}
        S, _ = ext.plan_constrained(B, X, P, True, "objects", overwrite_keys=bad)
        dep, _ = ext.unsafe_with_history(B, X, S, H, P)
        if not dep:
            rows.append(dict(horizon=horizon, seed=seed, draw=i, history_unsafe=0, silent=0, dangerous=0, silent_tuples=0)); continue
        AX = sara.Cover(sara.effective(X))
        visible = set()
        for tk, g in ext.tuples_offered(ext.offered_with_history(B, X, [], H)):
            hk = {k for k, t in tk if t == "H"}
            if hk and any(not AX.covers(p) for p in g): visible |= hk
        st = sum(1 for tk, _ in dep if not ({k for k, t in tk if t == "H"} & visible))
        rows.append(dict(horizon=horizon, seed=seed, draw=i, history_unsafe=1, silent=int(st > 0), dangerous=len(dep), silent_tuples=st))
    return rows


def silent_exp(workers):
    tasks = [(h, s) for h in (7, 30, 90) for s in range(60)]
    with Pool(workers) as p:
        rows = [r for rs in p.imap(silent_org, tasks, chunksize=2) for r in rs]
    write("silent_runs", rows)
    import pandas as pd
    x = pd.DataFrame(rows); out = []
    for h, g in x.groupby("horizon"):
        u = g[g.history_unsafe == 1]
        out.append(dict(horizon=h, runs=len(g), history_unsafe=len(u), silent=int(u.silent.sum()),
                        silent_share=round(100 * u.silent.mean(), 1) if len(u) else 0.0,
                        silent_tuple_share=round(100 * u.silent_tuples.sum() / max(1, u.dangerous.sum()), 1)))
    write("silent_summary", out)

if __name__ == "__main__":
    what = sys.argv[1]; workers = int(sys.argv[2]) if len(sys.argv) > 2 else 2
    fns = dict(history=history_exp, silent=silent_exp, hazards=hazards_exp, canonical2=canonical2, tables=tables, factorial=factorial, canonical=canonical, policy=policy, phased=phased_exp, failures=failures, scale=scale)
    for name in (fns if what == "all" else what.split(",")):
        t = time.time(); fns[name](workers); print(name, "done in", round(time.time() - t, 1), "s", flush=True)
