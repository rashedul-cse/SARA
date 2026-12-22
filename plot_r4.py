"""Figures 3, 4 and 5 of the revised manuscript. Run after r4_offline.py (tables, scale) and r4_history.py bootstrap.
Percentages in Figure 4 are computed from integer counts with round-half-up to one decimal."""
from fractions import Fraction
from decimal import Decimal, ROUND_HALF_UP
import pandas as pd, numpy as np, matplotlib as mpl
mpl.use("Agg")
import matplotlib.pyplot as plt
mpl.rcParams.update({"font.size": 8, "pdf.fonttype": 42, "axes.spines.top": False, "axes.spines.right": False})
COL = {"Velero default": "#424953", "Velero update": "#9aa0a6", "Prefix greedy": "#bb6518", "SARA": "#1b5e9c",
       "Universal greedy": "#5a8f29", "Incremental prefix greedy": "#e0a458"}


def pct(k, n):
    return float((Decimal(100 * k) / Decimal(n)).quantize(Decimal("0.1"), ROUND_HALF_UP)) if n else 0.0


def fig_synthetic():
    x = pd.read_csv("results_r4/tables_runs.csv")
    x = x[(x.epd == 0.5) & (x["mix"] == "base")]
    rows = [("Velero default", "velero_none", "inplace"), ("Velero update", "velero_update", "inplace"),
            ("Prefix greedy", "prefix_overwrite", "inplace"), ("SARA", "sara_update", "inplace")]
    fig, axs = plt.subplots(2, 1, figsize=(3.55, 3.9), layout="constrained")
    hs = [7, 30, 90]
    for i, (lab, s, f) in enumerate(rows):
        for panel, metric in ((0, "universal_unsafe"), (1, "availability")):
            vals, lo, hi, em = [], [], [], []
            for h in hs:
                g = x[(x.horizon == h) & (x.strategy == s) & (x.feasibility == f)]
                per = g.groupby("seed")[metric].mean().to_numpy() * 100
                d = np.random.default_rng(2327).choice(per, size=(2000, len(per))).mean(1)
                vals.append(per.mean()); lo.append(per.mean() - np.quantile(d, .025)); hi.append(np.quantile(d, .975) - per.mean())
                em.append(g.groupby("seed").emergent_final.mean().mean() * 100)
            pos = np.arange(3) + 0.2 * (i - 1.5)
            ax = axs[panel]
            ax.bar(pos, vals, 0.19, yerr=[lo, hi], color=COL[lab], label=lab if panel == 0 else None, error_kw=dict(lw=0.6, capsize=1.5))
            if panel == 0 and s in ("velero_none", "velero_update"):
                ax.bar(pos, em, 0.19, color="none", edgecolor="white", hatch="////", lw=0, label="of which emergent" if s == "velero_none" else None)
            if panel == 0:
                for p, v in zip(pos, vals):
                    if v == 0: ax.text(p, 2, "0", ha="center", fontsize=6.5, color=COL[lab])
    axs[1].axhline(100, color="k", lw=0.8, ls="--")
    axs[1].text(2.5, 103, "Redeploy oracle", ha="right", va="bottom", fontsize=6.5)
    axs[0].set_title("a", loc="left", fontweight="bold"); axs[0].set_ylabel("Runs unsafe (%)")
    axs[0].legend(ncol=2, fontsize=6.5, frameon=False, loc="upper left", bbox_to_anchor=(0, 1.32))
    axs[1].set_title("b", loc="left", fontweight="bold"); axs[1].set_ylabel("Objects available (%)")
    for ax in axs:
        ax.set_xticks(range(3), ["7 days", "30 days", "90 days"]); ax.set_ylim(0, 112); ax.set_axisbelow(True); ax.grid(axis="y", lw=.35, color="0.83")
    axs[1].set_xlabel("Drift between backup and incident")
    fig.savefig("fig_synthetic.pdf")


def fig_overwrite():
    s = pd.read_csv("supplementary_summary_ci.csv")
    c = pd.read_csv("results_r4/opf_rollback_counts.csv")
    fig, axs = plt.subplots(2, 1, figsize=(3.55, 4.3), layout="constrained")
    labels = ["7 days", "30 days", "90 days"]
    for j, (k, lab) in enumerate([("naive_update", "All writes"), ("final_only_update", "Prefix greedy"), ("sara_update", "SARA")]):
        vals = [s.loc[(s.population == "planned rollback, synthetic") & (s.metric == "universal_unsafe") & (s.setting == g) & (s.strategy == k), "mean_pct"].iloc[0] for g in labels]
        x = np.arange(3) + .26 * (j - 1)
        axs[0].bar(x, vals, .24, label=lab, color=["#424953", "#bb6518", "#1b5e9c"][j])
        for a, b in zip(x, vals): axs[0].text(a, b + 1.4, f"{b:.1f}" if 0 < b < 100 else f"{b:g}", ha="center", fontsize=6.5)
    axs[0].set_xticks(range(3), labels); axs[0].set_ylim(0, 119)
    axs[0].set_title("(a)  Synthetic rollback", loc="left", fontsize=8.5, fontweight="bold")
    # (b) original and seeded replay, from integer counts
    o = c[c.series.str.startswith("original")].sort_values("gap"); r = c[c.series == "seeded replay"].sort_values("gap")
    n = [640, 660, 535]
    series = [("All writes", "all_writes_unsafe", "#424953"), ("Prefix greedy", "prefix_greedy_unsafe", "#bb6518"), ("SARA", "sara_unsafe", "#1b5e9c")]
    for j, (lab, col, colour) in enumerate(series):
        for t, (src, hatch) in enumerate([(r, None), (o, "////")]):
            k = [int(v) for v in src[col]]
            vals = [pct(a, b) for a, b in zip(k, n)]
            x = np.arange(3) + 0.27 * (j - 1) + 0.13 * (t - 0.5)
            axs[1].bar(x, vals, .125, color=colour, hatch=hatch, edgecolor="white" if hatch else None, lw=0,
                       label=(lab if t == 0 else None))
            for a, b, kk in zip(x, vals, k):
                axs[1].text(a, b + 0.2, f"{b:.1f}" if b else "0", ha="center", va="bottom", fontsize=5.6, rotation=90)
    axs[1].bar([0], [0], color="0.6", hatch="////", edgecolor="white", label="retained original")
    axs[1].set_xticks(range(3), ["1 month", "3 months", "6 months"]); axs[1].set_ylim(0, 19.5)
    axs[1].set_title("(b)  Operate First rollback", loc="left", fontsize=8.5, fontweight="bold")
    for ax in axs:
        ax.set_ylabel("Unsafe plans (%)"); ax.set_axisbelow(True); ax.grid(axis="y", lw=.35, color="0.83")
    axs[0].legend(loc="upper left", frameon=False, fontsize=6.5)
    axs[1].legend(loc="upper left", frameon=False, fontsize=5.9, ncol=4, columnspacing=0.8, handlelength=1.4)
    fig.savefig("fig_overwrite.pdf")


def fig_scaling():
    x = pd.read_csv("results_r4/scale_runs.csv")
    names = [("prefix_full", "Prefix greedy, overwrite, full recomputation", "#7a3e0c", "s"),
             ("prefix_create_incremental", "Prefix greedy, create (final-state check)", "#bb6518", "X"),
             ("prefix_incremental", "Prefix greedy, overwrite, incremental", "#e0a458", "D"),
             ("universal_greedy", "Universal greedy", "#5a8f29", "^"),
             ("sara_objects", "SARA (objects)", "#1b5e9c", "o"),
             ("sara_services", "SARA (services)", "#3aa39a", "v"),
             ("sara_permissions", "SARA (permissions)", "#7b3fa0", "P")]
    fig, ax = plt.subplots(figsize=(3.55, 3.7), layout="constrained")
    for m, lab, colr, mk in names:
        g = x[x.method == m].groupby("n_ns")
        objs = g.objects.median(); med = g.ms.median(); p95 = g.ms.quantile(.95); p99 = g.ms.quantile(.99)
        ax.plot(objs, med, marker=mk, ms=3.5, color=colr, lw=1, label=lab)
        ax.vlines(objs, med, p99, color=colr, lw=0.6)
        ax.scatter(objs, p95, marker="_", color=colr, s=18, lw=0.8)
    ax.set_xscale("log"); ax.set_yscale("log")
    ax.set_xlabel("RBAC objects in the cluster"); ax.set_ylabel("Planning time (ms)")
    fig.legend(*ax.get_legend_handles_labels(), fontsize=6.0, frameon=False, loc="outside lower center", ncol=2, columnspacing=0.8, handlelength=1.6)
    ax.grid(lw=.3, color="0.85")
    fig.savefig("fig_scaling.pdf")


if __name__ == "__main__":
    import sys
    for name in (sys.argv[1:] or ["synthetic", "overwrite", "scaling"]):
        globals()["fig_" + name]()
