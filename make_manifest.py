"""Write RESULTS.csv: every table and figure of the manuscript, the command that produces it, its status
(regenerable or retained) and its result files with SHA-256 checksums. check_results.py verifies the file."""
import csv, hashlib, os

R = "results_r4/"
ITEMS = [
    # item, manuscript label, status, command, files
    ("Table 3: exposure to cached versions; silent cached versions (Section 5.3)", "tab:history", "regenerable",
     "python r4_offline.py history,silent", [R + "history_runs.csv", R + "history_summary.csv", R + "silent_runs.csv", R + "silent_summary.csv"]),
    ("Table 5: Operate First mixtures", "tab:opfirst-closure", "regenerable", "python history.py && python create_series.py",
     ["per_cluster_closure.csv", "eligibility.csv", "history_traces.jsonl", "create_series.csv"]),
    ("Tables 7-9, Figure 2: synthetic loss, feasibility, sensitivity", "tab:synthetic", "regenerable", "python r4_offline.py tables",
     [R + "tables_runs.csv", R + "tables_summary.csv", R + "tables_feasibility_effect.csv", "fig_synthetic.pdf"]),
    ("Table 10: Operate First restores (seeded)", "tab:opfirst", "regenerable", "python r4_opf_restore.py",
     [R + "opf_restore_runs.csv", R + "opf_restore_summary.csv"]),
    ("Figure 3(b) solid bars, Supplementary Tables S6-S7: Operate First replay, bootstrap, structure", "tab:opfboot", "regenerable",
     "python r4_history.py bootstrap && python r4_history.py structure",
     [R + "opf_bootstrap.csv", R + "opf_rollback_counts.csv", R + "opf_structure_clusters.csv", R + "opf_structure_pairs.csv", R + "rebuild_log_r4.csv"]),
    ("Table 11: failure models", "tab:risk", "regenerable", "python r4_offline.py failures", [R + "failures_runs.csv", R + "failures_summary.csv"]),
    ("Table 12, Corollary 2 hazards: phased recovery", "tab:phased", "regenerable", "python r4_offline.py phased,hazards",
     [R + "phased_runs.csv", R + "phased_summary.csv", R + "phased_rollback.csv", R + "phased_rollback_summary.csv",
      R + "hazards_runs.csv", R + "hazards_summary.csv"]),
    ("Figure 4: planning cost", "fig:scaling", "regenerable", "python r4_offline.py scale", [R + "scale_runs.csv", R + "scale_summary.csv", "fig_scaling.pdf"]),
    ("Table 13: exact versus greedy under API feasibility", "tab:universal", "regenerable", "python r5_universal.py",
     [R + "universal_feasible/loss_plans.csv", R + "universal_feasible/summary.txt"]),
    ("Table 14: when exact selection helps", "tab:factorial", "regenerable", "python r4_offline.py factorial",
     [R + "factorial_runs.csv", R + "factorial_summary.csv", R + "factorial_density.csv"]),
    ("Table 15: representation of permissions", "tab:canon", "regenerable", "python r4_offline.py canonical2",
     [R + "canonical2_runs.csv", R + "canonical2_summary.csv"]),
    ("Table 16: policy errors", "tab:policyerr", "regenerable", "python r4_offline.py policy", [R + "policy_runs.csv", R + "policy_summary.csv"]),
    ("Supplementary Table S3: preliminary direct-API checks", "tab:live", "regenerable (timing varies)", "python live.py /path/to/binaries",
     ["live_decisions.csv", "live_writes.csv", "live_settling.csv", "live_results.txt"]),
    ("Table 17, Supplementary Table S8: Velero-compatible API harness", "tab:live4", "regenerable (timing varies)",
     "python live_r4.py /path/to/binaries && python summarise_r4_live.py",
     ["live4_runs.csv", "live4_writes.csv", "live4_fixtures.csv", "live4_faults.csv", "live4_resurrected.csv",
      R + "live_numbers.json", "release_checksums.txt"]),
    ("Table bodies of all regenerable tables", "-", "regenerable", "python gen_tex.py tex", ["tex/" + f for f in sorted(os.listdir("tex"))]),
    ("Figure 3(a), Figure 3(b) hatched bars, Supplementary Table S2: original rollback and restore series", "fig:overwrite", "retained",
     "python plot_r4.py (plots the stored aggregates)", ["supplementary_summary_ci.csv", "fig_overwrite.pdf"]),
    ("Supplementary Figure S1, Table S1: vendor series (exploratory)", "tab:corpus", "retained", "python plot.py (plots the stored aggregates)",
     ["supplementary_summary_ci.csv"]),
]


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return h.hexdigest()


if __name__ == "__main__":
    with open("RESULTS.csv", "w", newline="") as f:
        w = csv.writer(f); w.writerow(["item", "label", "status", "command", "file", "sha256"])
        for item, label, status, cmd, files in ITEMS:
            for p in files:
                w.writerow([item, label, status, cmd, p, sha(p)])
    print("RESULTS.csv written")
