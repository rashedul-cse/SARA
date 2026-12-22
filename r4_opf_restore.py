"""Seeded Operate First restore series with API feasibility and the recovery metrics of Section 8.1.
Uses exactly the loss scenarios of create_series.py (random seed 'create/'+pair), so the Velero default rows
reproduce the create-only replay. Run from the folder that render.py used (reads ../rendered and
per_cluster_closure.csv). Output: results_r4/opf_restore_runs.csv and opf_restore_summary.csv.
Usage: python r4_opf_restore.py [workers]"""
import sys, os, csv, random, time
from multiprocessing import Pool
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "model")]
from sarakit import common as cc
import sara, synthetic, experiments2 as exp
from history import load, code
import r4_offline as R4

STRATS = ["velero_none", "velero_update", "redeploy_oracle", "prefix_create", "prefix_overwrite",
          "sara_create", "sara_update", "sara_services", "phased"]


def trunc(o):
    t = dict(o); t.pop("sig", None)
    if o["kind"] == "Group": t["users"] = []
    elif o["kind"] in ("Role", "ClusterRole"): t["rules"] = []
    else: t["subjects"] = []
    return synthetic.seal(t)


def bundles(C):
    """A service: a binding, its role, matching members, and the Group objects it names."""
    out = []
    for b in exp.bundles_of(C):
        keys = set(b)
        for k in b:
            if k[0] in ("RoleBinding", "ClusterRoleBinding"):
                for s in C[k].get("subjects") or []:
                    if s.get("kind") == "Group" and ("Group", "", s.get("name")) in C: keys.add(("Group", "", s["name"]))
        out.append(tuple(sorted(keys)))
    return out


def pair_runs(r):
    b, c, cl = r["backup"], r["current"], r["cluster"]
    B, C = load(b, cl), load(c, cl)
    cc.configure_model(B, C)
    AB, AC = sara.effective(B), sara.effective(C)
    P = sara.Cover(AC); bun = bundles(C)
    pair = "/".join([cl, b, c])
    rng = random.Random("create/" + pair)
    allkeys = sorted(C); lostsets = []
    for frac in [.25, .5]:
        for _ in range(2): lostsets.append(("random" + str(frac), set(rng.sample(allkeys, max(1, round(frac * len(C))))), set()))
    for kind, ks in [("roles", {"ClusterRole", "Role"}), ("bindings", {"RoleBinding", "ClusterRoleBinding"}),
                     ("total", set(k[0] for k in allkeys)), ("groups", {"Group"})]:
        lostsets.append((kind, {k for k in allkeys if k[0] in ks}, set()))
    for _ in range(2):
        lost = set(rng.sample(allkeys, max(1, round(.25 * len(C)))))
        pool = sorted(C.keys() - lost)
        bad = set(rng.sample(pool, min(len(pool), max(1, round(.25 * len(pool))))))
        lostsets.append(("corrupt", lost, bad))
    rows = []
    for i, (kind, lost, bad) in enumerate(lostsets):
        X = {k: v for k, v in C.items() if k not in lost}
        for k in bad: X[k] = trunc(X[k])
        for s in STRATS:
            out = R4.run_strategy(B, C, X, bad, P, AC, AB, bun, s, "inplace")
            out.update(pair=pair, cluster=cl, gap=int(r["gap_months"]), scenario=kind, draw=i)
            rows.append(out)
    return rows


def main(workers=2):
    pairs = list(csv.DictReader(open("per_cluster_closure.csv")))
    with Pool(workers) as p:
        rows = [x for rs in p.imap(pair_runs, pairs, chunksize=1) for x in rs]
    os.makedirs("results_r4", exist_ok=True)
    R4.OUT = "results_r4"; R4.write("opf_restore_runs", rows)
    import pandas as pd, numpy as np
    x = pd.DataFrame(rows); out = []
    for (g, s), d in x.groupby(["gap", "strategy"]):
        rec = dict(gap=g, strategy=s, runs=len(d), pairs=d.pair.nunique(), median_plan_ms=round(d.plan_ms.median(), 2))
        for m in ["universal_unsafe", "emergent_final", "exact_version", "availability", "permissions", "service_requests", "signature"]:
            per = d.groupby("pair")[m].mean().to_numpy() * 100
            mean, lo, hi = R4.boot(per)
            rec[m] = round(mean, 1); rec[m + "_lo"] = round(lo, 1); rec[m + "_hi"] = round(hi, 1)
        out.append(rec)
    R4.write("opf_restore_summary", out)


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 2)
