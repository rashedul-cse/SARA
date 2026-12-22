"""Revision 4 analyses of the Operate First history (comments 8 and 11).

part 1 (no rendering needed): cluster-level and hierarchical bootstrap intervals for the seeded create-only replay
        (create_series.csv), the mixture closure (per_cluster_closure.csv) and the seeded rollback replay
        (history_traces.jsonl).
part 2 (after render.py): structural analysis of why the rollback mechanism appeared only in moc/smaug, per cluster.

Usage: python r4_history.py bootstrap      (from the archive folder)
       python r4_history.py structure      (from the folder that render.py used; reads ../rendered)
"""
import sys, csv, json, os, random
from collections import defaultdict, Counter
from functools import lru_cache
from pathlib import Path
import numpy as np

OUT = "results_r4"


def write(name, rows):
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, name + ".csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)


def intervals(units, B=5000, seed=2327):
    """units: list of (cluster, value) per pair. Returns pair, cluster and two-stage (hierarchical) 95% intervals
    of the mean over pairs."""
    rng = np.random.default_rng(seed)
    vals = np.array([v for _, v in units], float)
    by = defaultdict(list)
    for c, v in units: by[c].append(v)
    cl = sorted(by); arrs = [np.array(by[c], float) for c in cl]
    pair = rng.choice(vals, size=(B, len(vals))).mean(1)
    clus = np.empty(B); hier = np.empty(B)
    for b in range(B):
        pick = rng.integers(0, len(cl), len(cl))
        tot = sum(len(arrs[i]) for i in pick)
        clus[b] = sum(arrs[i].sum() for i in pick) / tot
        hier[b] = sum(rng.choice(arrs[i], len(arrs[i])).sum() for i in pick) / tot
    q = lambda a: tuple(np.round(100 * np.quantile(a, [.025, .975]), 2))
    return dict(mean=round(100 * vals.mean(), 2), pairs=len(vals), clusters=len(cl), pair_ci=q(pair), cluster_ci=q(clus), hier_ci=q(hier))


def bootstrap():
    rows = []
    # mixture closure: share of same-cluster pairs with an emergent grant
    for r in csv.DictReader(open("per_cluster_closure.csv")): pass
    clo = list(csv.DictReader(open("per_cluster_closure.csv")))
    for gap in ("1", "3", "6"):
        u = [(r["cluster"], float(int(r["emergent_atoms"]) > 0)) for r in clo if r["gap_months"] == gap]
        rows.append(dict(series="mixtures with an emergent grant", gap=gap, **intervals(u)))
    # seeded create-only replay: share of runs unsafe (stale or emergent at the endpoint) per pair
    cs = list(csv.DictReader(open("create_series.csv")))
    for gap in ("1", "3", "6"):
        per = defaultdict(list)
        for r in cs:
            if r["gap"] == gap: per[r["pair"]].append(float(int(r["stale"]) > 0 or int(r["emergent"]) > 0))
        u = [(p.split("/")[0], np.mean(v)) for p, v in per.items()]
        rows.append(dict(series="create-only replay unsafe", gap=gap, **intervals(u)))
    # seeded rollback replay: share of prefix-greedy plans with an unsafe subset
    tr = [json.loads(s) for s in open("history_traces.jsonl")]
    for gap in (1, 3, 6):
        per = defaultdict(list)
        for t in tr:
            if t["gap"] == gap: per[t["pair"]].append(float(bool(t["witnesses"])))
        u = [(p.split("/")[0], np.mean(v)) for p, v in per.items()]
        rows.append(dict(series="rollback replay, prefix greedy unsafe", gap=gap, **intervals(u)))
        per = defaultdict(list)
        for t in tr:
            if t["gap"] == gap: per[t["pair"]].append(float(t["unchecked_unsafe"]))
        u = [(p.split("/")[0], np.mean(v)) for p, v in per.items()]
        rows.append(dict(series="rollback replay, all writes unsafe", gap=gap, **intervals(u)))
    for r in rows:
        for k in ("pair_ci", "cluster_ci", "hier_ci"): r[k] = f"[{r[k][0]}, {r[k][1]}]"
    write("opf_bootstrap", rows)
    # counts behind Figure 4(b): replay and original series
    out = []
    for gap, runs in ((1, 640), (3, 660), (6, 535)):
        a = [t for t in tr if t["gap"] == gap]
        out.append(dict(series="seeded replay", gap=gap, plans=len(a), all_writes_unsafe=sum(t["unchecked_unsafe"] for t in a),
                        prefix_greedy_unsafe=sum(bool(t["witnesses"]) for t in a), sara_unsafe=0))
    for r in csv.DictReader(open("per_cluster_rollback_summary.csv")):
        pass
    orig = defaultdict(dict)
    for r in csv.DictReader(open("per_cluster_rollback_summary.csv")):
        orig[int(r["gap_months"])][r["strategy"]] = (int(r["runs"]), float(r["univ_unsafe"]))
    for gap in (1, 3, 6):
        runs = orig[gap]["naive_update"][0]
        cnt = {s: [k for k in range(runs + 1) if round(k / runs, 4) == v] for s, (n, v) in orig[gap].items()}
        out.append(dict(series="original (implied by 4-decimal rates)", gap=gap, plans=runs,
                        all_writes_unsafe="|".join(map(str, cnt["naive_update"])), prefix_greedy_unsafe="|".join(map(str, cnt["final_only_update"])),
                        sara_unsafe="|".join(map(str, cnt["sara_update"]))))
    write("opf_rollback_counts", out)
    for r in rows + out: print(r)


def structure():
    sys.path[:0] = [os.path.dirname(os.path.abspath(__file__)), os.path.join(os.path.dirname(os.path.abspath(__file__)), "model")]
    from sarakit import common as cc
    import sara, planner

    @lru_cache(None)
    def load(date, cluster):
        docs = json.loads((Path("../rendered") / date / (cluster + ".json")).read_text())
        return cc.to_model(docs)

    rows = []
    for r in csv.DictReader(open("per_cluster_closure.csv")):
        b, c, cl = r["backup"], r["current"], r["cluster"]
        B, C = load(b, cl), load(c, cl)
        cc.configure_model(B, C)
        P = sara.Cover(sara.effective(B) | sara.effective(C))
        common = B.keys() & C.keys()
        changed = sorted(k for k in common if B[k]["sig"] != C[k]["sig"])
        ch = set(changed)
        kinds = Counter(k[0] for k in changed)
        subj_changed = [k for k in changed if k[0] in ("RoleBinding", "ClusterRoleBinding") and B[k]["roleRef"] == C[k]["roleRef"] and B[k]["subjects"] != C[k]["subjects"]]
        roleref_changed = [k for k in changed if k[0] in ("RoleBinding", "ClusterRoleBinding") and B[k]["roleRef"] != C[k]["roleRef"]]
        rules_changed = {k for k in changed if k[0] in ("Role", "ClusterRole")}
        chains = [k for k in subj_changed if sara.role_key_of(C[k]) in rules_changed]
        group_changed = {k for k in changed if k[0] == "Group"}
        group_chains = [k for k in changed if k[0] in ("RoleBinding", "ClusterRoleBinding")
                        and any(("Group", "", s.get("name")) in group_changed for s in (B[k]["subjects"] or []) + (C[k]["subjects"] or []) if s.get("kind") == "Group")]
        f, e, h = planner.conflicts(B, C, P, changed) if changed else (set(), [], [])
        rows.append(dict(cluster=cl, gap=r["gap_months"], backup=b, current=c, objects=len(C), changed=len(changed),
                         changed_roles=kinds["Role"] + kinds["ClusterRole"], changed_bindings=kinds["RoleBinding"] + kinds["ClusterRoleBinding"],
                         changed_groups=kinds["Group"], subject_changes=len(subj_changed), roleref_changes=len(roleref_changed),
                         binding_role_chains=len(chains), group_binding_chains=len(group_chains),
                         forbidden=len(f), conflict_edges=len(e), hyperedges=len(h),
                         emergent_atoms=int(r["emergent_atoms"]), stale_atoms=int(r["stale_atoms"])))
    write("opf_structure_pairs", rows)
    by = defaultdict(list)
    for x in rows: by[x["cluster"]].append(x)
    tr = [json.loads(s) for s in open("history_traces.jsonl")]
    unsafe = Counter(t["pair"].split("/")[0] for t in tr if t["witnesses"])
    plans = Counter(t["pair"].split("/")[0] for t in tr)
    out = []
    for cl, xs in sorted(by.items()):
        out.append(dict(cluster=cl, pairs=len(xs), pairs_with_changes=sum(x["changed"] > 0 for x in xs),
                        changed_roles=sum(x["changed_roles"] for x in xs), changed_bindings=sum(x["changed_bindings"] for x in xs),
                        changed_groups=sum(x["changed_groups"] for x in xs), subject_changes=sum(x["subject_changes"] for x in xs),
                        pairs_with_binding_role_chain=sum(x["binding_role_chains"] > 0 for x in xs),
                        pairs_with_group_chain=sum(x["group_binding_chains"] > 0 for x in xs),
                        pairs_with_conflict=sum(x["conflict_edges"] + x["hyperedges"] > 0 for x in xs),
                        pairs_with_forbidden=sum(x["forbidden"] > 0 for x in xs),
                        pairs_with_emergent_mixture=sum(x["emergent_atoms"] > 0 for x in xs),
                        rollback_plans=plans[cl], prefix_greedy_unsafe=unsafe[cl]))
    write("opf_structure_clusters", out)
    for o in out: print(o)


if __name__ == "__main__":
    {"bootstrap": bootstrap, "structure": structure}[sys.argv[1]]()
