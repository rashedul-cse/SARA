"""Writes the LaTeX bodies of the revised tables from the result files (no hand transcription).
Usage: python gen_tex.py OUTDIR"""
import sys, os, csv
import pandas as pd
OUT = sys.argv[1] if len(sys.argv) > 1 else "tex"
os.makedirs(OUT, exist_ok=True)
R = "results_r4"


def ci(row, m, d=1):
    v, lo, hi = row[m], row[m + "_lo"], row[m + "_hi"]
    f = lambda x: f"{x:.{d}f}"
    if abs(lo - hi) < 1e-9 and abs(v - lo) < 1e-9: return f(v) if v not in (0, 100) else f"{v:g}"
    return f"{f(v)} [{f(lo)}, {f(hi)}]"


def put(name, text):
    open(os.path.join(OUT, name + ".tex"), "w").write(text)


s = pd.read_csv(f"{R}/tables_summary.csv")
NAMES = {"velero_none": "Velero default", "velero_update": "Velero update", "rollback": "Full rollback", "redeploy_oracle": "Redeploy oracle",
         "prefix_create": "Prefix greedy, create", "prefix_overwrite": "Prefix greedy, overwrite", "sara_create": "SARA (create)",
         "sara_update": "SARA (update)", "sara_perms": "SARA (permissions)", "sara_services": "SARA (services)", "phased": "Phased"}

# ---------------- Table 5
b = s[(s.horizon == 30) & (s.epd == 0.5) & (s["mix"] == "base") & (s.feasibility == "inplace")].set_index("strategy")
lines = []
for k, lab in NAMES.items():
    r = b.loc[k]
    plan = "--" if k in ("velero_none", "velero_update", "rollback", "redeploy_oracle") else f"{r.median_plan_ms:.2f}"
    lines.append(f"{lab} & {ci(r,'universal_unsafe')} & {r.emergent_final:.1f} & {r.exact_version:.1f} & {ci(r,'availability')} & "
                 f"{ci(r,'permissions')} & {ci(r,'service_requests')} & {r.signature:.1f} & {plan}\\\\")
put("tab5", "\n".join(lines))

# ---------------- Table 6
rows = [((30, 0.25, "base"), "0.25 events/day", "17 of 30"), ((30, 0.5, "base"), "0.5 events/day (base)", "54 of 60"),
        ((30, 1.0, "base"), "1.0 events/day", "30 of 30"), ((30, 0.5, "low_subject"), "Low subject churn", "28 of 30"),
        ((30, 0.5, "high_subject"), "High subject churn", "25 of 30")]
lines = []
for (h, e, m), lab, orgs in rows:
    g = s[(s.horizon == h) & (s.epd == e) & (s["mix"] == m) & (s.feasibility == "inplace")].set_index("strategy")
    vd, vu, sa = g.loc["velero_none"], g.loc["velero_update"], g.loc["sara_update"]
    lines.append(f"{lab} & {ci(vd,'universal_unsafe')} & {ci(vd,'emergent_final')} & {vu.emergent_final:.1f} & {ci(sa,'availability')} & {sa.exact_version:.1f} & {orgs}\\\\")
put("tab6", "\n".join(lines))

# ---------------- feasibility effect table
f = pd.read_csv(f"{R}/tables_feasibility_effect.csv")
notes = open(f"{R}/tables_notes.txt").read().splitlines()
runs = pd.read_csv(f"{R}/tables_runs.csv")
lines = []
for (h, e, m), lab in [((7, 0.5, "base"), "7 days"), ((30, 0.5, "base"), "30 days"), ((90, 0.5, "base"), "90 days"),
                       ((30, 1.0, "base"), "30 days, 1.0 ev./day"), ((30, 0.5, "low_subject"), "30 days, low subject")]:
    g = runs[(runs.horizon == h) & (runs.epd == e) & (runs["mix"] == m)]
    su = g[(g.strategy == "sara_update") & (g.feasibility == "inplace")]
    removed = int(su.roleref_flags.sum())
    vu = g[(g.strategy == "velero_update") & (g.feasibility == "inplace")]
    failed = int(vu.failed.sum())
    em_model = 100 * g[(g.strategy == "velero_update") & (g.feasibility == "model")].groupby("seed").emergent_final.mean().mean()
    em_feas = 100 * vu.groupby("seed").emergent_final.mean().mean()
    ff = f[(f.horizon == h) & (f.epd == e) & (f["mix"] == m)]
    def d(strategy, metric):
        r = ff[(ff.strategy == strategy) & (ff.metric == metric)].iloc[0]
        return f"{r['diff']:+.2f}" if abs(r['diff']) >= 0.005 else "0.00"
    lines.append(f"{lab} & {removed} & {d('sara_update','availability')} & {d('sara_services','service_requests')} & {failed} & {em_model:.1f} $\\to$ {em_feas:.1f} & {d('velero_update','permissions')}\\\\")
put("tabfeas", "\n".join(lines))

# ---------------- policy errors
p = pd.read_csv(f"{R}/policy_summary.csv")
lab = {"exact": "Exact $P=\\A(C)$", "missing": "Missing atoms", "stale": "Stale atoms added", "broad": "Verb wildcards added", "outdated": "Outdated snapshot"}
lines = []
for _, r in p.iterrows():
    amount = "--" if r.kind == "exact" else (f"{int(r.frac)} days" if r.kind == "outdated" else f"{100*r.frac:.0f}\\%")
    lines.append(f"{lab[r.kind]} & {amount} & {r['mode']} & {r.infeasible:.1f} & {ci(r,'true_universal_unsafe')} & {ci(r,'availability')} & {r.permissions:.1f}\\\\")
put("tabpolicy", "\n".join(lines))

# ---------------- canonical
c = pd.read_csv(f"{R}/canonical_summary.csv").set_index("objective")
put("tabcanon", "\n".join(
    f"{'Atom-count objective' if o=='raw_objective' else 'Canonical objective'} & {int(r.cases)} & {int(r.raw_score_differs)} & {r.mean_raw_diff_pts:.2f} & {r.max_raw_diff_pts:.2f} & {int(r.canonical_differs)} & {int(r.same_plan)}\\\\"
    for o, r in c.loc[["raw_objective", "canonical_objective"]].iterrows()))

# ---------------- factorial
fa = pd.read_csv(f"{R}/factorial_summary.csv")
SET = {"base": "Base", "churn1.0": "Churn 1.0/day", "churn2.0": "Churn 2.0/day", "shared_roles": "Shared roles",
       "four_aggregates": "Four aggregates", "overlapping_services": "Overlapping services", "heterogeneous_weights": "Heterogeneous weights",
       "combined": "Combined"}
lines = []
for st, g in fa.groupby("setting", sort=False):
    g = g.set_index("objective")
    cells = []
    for o in ["objects", "permissions", "services"]:
        r = g.loc[o]
        cells.append(f"{int(r.wins)} & {r.total_gain_pct:.2f} & {r.max_rel_gain_pct:.1f}")
    lines.append(f"{SET[st]} & {g.loc['objects'].median_density:.3f} & " + " & ".join(cells) + "\\\\")
put("tabfactorial", "\n".join(lines))

# ---------------- phased rollback
ph = pd.read_csv(f"{R}/phased_rollback_summary.csv")
MN = {"prefix_greedy": "Prefix greedy (unsafe plans)", "sara_update_model": "SARA, roleRef changes allowed", "sara_update": "SARA, API-feasible", "phased": "Phased"}
lines = []
for m in ["prefix_greedy", "sara_update_model", "sara_update", "phased"]:
    g = ph[ph.method == m].set_index("horizon")
    cells = " & ".join(f"{g.loc[h].reverted_pct:.1f}" for h in (7, 30, 90))
    extra = f"{int(g.unsafe.sum())}" if m == "prefix_greedy" else "0"
    lines.append(f"{MN[m]} & {cells} & {int(g.deletes.sum())} & {int(g.interrupted_atoms.sum())} & {extra}\\\\")
put("tabphased", "\n".join(lines))

# ---------------- risk under correlated failures
fr = pd.read_csv(f"{R}/failures_summary.csv")
lines = []
for q in (0.01, 0.05, 0.1, 0.2):
    ind = fr[(fr.model == "independent") & (fr.q == q)].iloc[0]
    ex2 = fr[(fr.model == "exchangeable") & (fr.param == 0.2) & (fr.q == q)].iloc[0]
    ex5 = fr[(fr.model == "exchangeable") & (fr.param == 0.5) & (fr.q == q)].iloc[0]
    k1 = fr[(fr.model == "kind_outage") & (fr.param == 0.01) & (fr.q == q)].iloc[0]
    k5 = fr[(fr.model == "kind_outage") & (fr.param == 0.05) & (fr.q == q)].iloc[0]
    lines.append(f"{100*q:g}\\% & {ind['7']:.3f} & {ind['30']:.3f} & {ind['90']:.3f} & {ex2['90']:.3f} & {ex5['90']:.3f} & {k1['90']:.3f} & {k5['90']:.3f}\\\\")
put("tabrisk", "\n".join(lines))

# ---------------- Operate First bootstrap
ob = pd.read_csv(f"{R}/opf_bootstrap.csv")
SER = {"mixtures with an emergent grant": "Pairs with an emergent mixture", "create-only replay unsafe": "Velero default unsafe (replay)",
       "rollback replay, all writes unsafe": "Rollback, all writes unsafe", "rollback replay, prefix greedy unsafe": "Rollback, prefix greedy unsafe"}
lines = []
for key, lab_ in SER.items():
    g = ob[ob.series == key]
    for _, r in g.iterrows():
        fmt = lambda t: "[" + ", ".join(f"{float(v):.1f}" for v in t.strip("[]").split(",")) + "]"
        lines.append(f"{lab_ if str(r.gap) in ('1',) else ''} & {r.gap} & {r.pairs} & {r['mean']:.1f} & {fmt(r.pair_ci)} & {fmt(r.cluster_ci)} & {fmt(r.hier_ci)}\\\\")
put("tabopfboot", "\n".join(lines))

# ---------------- Operate First structure
st_ = pd.read_csv(f"{R}/opf_structure_clusters.csv")
lines = []
for _, r in st_.iterrows():
    lines.append(f"\\texttt{{{r.cluster.replace('__','/')}}} & {r.pairs} & {r.changed_roles} & {r.subject_changes} & {r.changed_groups} & {r.pairs_with_binding_role_chain} & {r.pairs_with_group_chain} & {r.pairs_with_forbidden} & {r.rollback_plans} & {r.prefix_greedy_unsafe}\\\\")
put("tabopfstruct", "\n".join(lines))

# ---------------- scaling numbers for the text
if os.path.exists(f"{R}/scale_summary.csv"):
    sc = pd.read_csv(f"{R}/scale_summary.csv")
    open(os.path.join(OUT, "scale_numbers.txt"), "w").write(sc.to_string())

# ---------------- live
if os.path.exists("live4_runs.csv"):
    r = pd.read_csv("live4_runs.csv"); w = pd.read_csv("live4_writes.csv")
    lines = []
    for m, lab_ in [("sara", "SARA"), ("velero_update", "Velero update"), ("phased", "Phased"), ("sara_whole", "Whole-object plan (t5, t6)")]:
        g = r[r.method == m]
        if g.empty: continue
        lines.append(f"{lab_} & {len(g)} & {int(g.writes.sum())} & {int(g.failed_patches.sum())} & {int(g.exec_probes.sum()+g.gate_probes.sum()+g.after_probes.sum()):,} & "
                     f"{int(g.exec_policy_violation.sum()+g.gate_policy_violation.sum()+g.after_policy_violation.sum()):,} & {int(g.outside_envelope.sum())} & {int(g.lag_allow.sum())}/{int(g.lag_deny.sum())} & {int(g.ambiguous.sum()):,} ({int(g.ambiguous_allowed.sum()):,}) & "
                     f"{int((g.final_policy_ok==0).sum())} & {int((g.gate=='REOPEN').sum())} & {int(g.after_mismatch.sum())} & {g.total_ms.median():.0f}\\\\")
    put("tablive4", "\n".join(lines))

# ---------------- fixture coverage
if os.path.exists("live4_fixtures.csv"):
    m = pd.read_csv("live4_fixtures.csv"); r = pd.read_csv("live4_runs.csv"); fl = pd.read_csv("live4_faults.csv")
    kinds = m.kind.value_counts()
    rows = [
        ("Loss of objects", int(kinds.get("loss", 0)), "creates; Velero order"),
        ("Corrupted survivors", int(kinds.get("corrupt", 0)), "merge patches over truncated objects"),
        ("Planned rollback", int(kinds.get("rollback", 0)), "overwrites of active objects"),
        ("Targeted cases (Theorem 3(c), odd cycle, four-object tuple, roleRef, Velero-label selector)", int(m.fixture.str.startswith("t").sum()), "t1--t6; also counted above"),
        ("Aggregate selecting a Velero restore label", int((m.velero_selectors > 0).sum()), "t5 patch succeeds; t6 patch rejected by admission, label-only fallback"),
        ("Pre-recovery convergence check (E0)", int(r.fixture.nunique()), f"{len(r)} runs; all passed, {int(r.pre_forbidden.sum())} forbidden allows"),
        ("Aggregated ClusterRoles", int(m.has_agg.sum()), "real controller; settlement waited for"),
        ("Group objects", int(m.has_groups.sum()), "stored via CRD; membership read by the probe client"),
        ("References to built-in roles", int(m.builtins.sum()), "symbolic in the model; decisions not probed"),
        ("roleRef changes (HTTP 422, label-only fallback)", int((m.infeasible > 0).sum()), f"{int(m.infeasible.sum())} writes"),
        ("Phased recovery with deletions", int(m.phased.sum()), f"authorizer barriers; {int(r[r.method=='phased'].hazard_probes.sum())} hazard probes"),
        ("Injected faults (dropped write, concurrent binding, mutation)", int(fl.injected.sum()), "gate must halt"),
    ]
    put("tabcoverage", "\n".join(f"{a} & {b} & {c}\\\\" for a, b, c in rows))

# ================= revision 5 tables
if os.path.exists(f"{R}/history_summary.csv"):
    hs = pd.read_csv(f"{R}/history_summary.csv")
    put("tabhistory", "\n".join(
        f"{int(r.horizon)} days & {int(r.unsafe_runs)} ({ci(r,'history_unsafe')}) & {r.median_requests:.0f} & {r.availability:.1f} & {r.availability_history_aware:.1f}\\\\"
        for _, r in hs.iterrows()))
if os.path.exists(f"{R}/opf_restore_summary.csv"):
    o = pd.read_csv(f"{R}/opf_restore_summary.csv")
    NM = {"velero_none": "Velero default", "velero_update": "Velero update", "redeploy_oracle": "Redeploy oracle",
          "prefix_create": "Prefix greedy, create", "prefix_overwrite": "Prefix greedy, overwrite", "sara_create": "SARA (create)",
          "sara_update": "SARA (update)", "sara_services": "SARA (services)", "phased": "Phased"}
    lines = []
    for k, lab in NM.items():
        g = o[o.strategy == k].set_index("gap")
        f3 = lambda m: " / ".join(f"{g.loc[x][m]:.1f}" for x in (1, 3, 6))
        plan = "--" if k in ("velero_none", "velero_update", "redeploy_oracle") else " / ".join(f"{g.loc[x].median_plan_ms:.1f}" for x in (1, 3, 6))
        lines.append(f"{lab} & {f3('universal_unsafe')} & {f3('emergent_final')} & {f3('exact_version')} & {f3('availability')} & {f3('permissions')} & {f3('service_requests')} & {plan}\\\\")
    put("tabopfrestore", "\n".join(lines))
if os.path.exists(f"{R}/canonical2_summary.csv"):
    c2 = pd.read_csv(f"{R}/canonical2_summary.csv")
    FAM = {"verb": "Verb ($\\ast$ + get, list)", "resource": "Resource ($\\ast$ + cronjobs)", "group": "API group ($\\ast$ + apps)"}
    lines = []
    for fam, g in c2.groupby("family", sort=False):
        a = g[g.objective == "raw"].iloc[0]; c = g[g.objective == "cell"].iloc[0]
        lines.append(f"{FAM[fam]} & {int(c.cases)} & {c.redundant_share:.1f} & {int(c.atom_differs)} ({c.atom_max:.1f}) & {int(c.own_differs)} ({c.own_max:.1f}) & {int(c.fixed_differs)} & {int(a.same_plan)} & {int(c.same_plan)}\\\\")
    put("tabcanon2", "\n".join(lines))
