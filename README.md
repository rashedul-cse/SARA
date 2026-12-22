# SARA | Revision 3, 4 and 5 evidence

This archive accompanies the paper and the response to R1–R5. All commands below run from this folder in a disposable working copy. Some scripts overwrite result files. Retain the original ZIP for comparison. Measured times and the first responses during controller convergence are expected to vary.

## Environment and quick verification

The revision used Linux x86-64, Python 3.12, an AMD EPYC 9V74 host and the pinned packages in requirements.txt. The earlier risk experiment used a different host, as specified in the manuscript. Use a fresh virtual environment.

    python -m pip install -r requirements.txt
    export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
    python summarise_v3.py
    python audit.py
    python regression.py

summarise_v3.py reads the supplied rows and recomputes the paired statistics. audit.py checks the original build manifest, mixture counts, leave-one-cluster-out ranges and unique integer counts supported by the rounded historical proportions. regression.py checks empty selectors, expression operators, conflict detection and equality of all three selected key sets under individual filtering, universal greedy and exact selection in 180 synthetic rollback cases. The selector fix is in model/sara.py. model/planner.py uses a zero relative MILP gap.

## R1 | Selection and timing

    python compare.py
    python scale.py
    python summarise_v3.py

compare.py regenerates the 30-day, 42-user cases using synthetic.py and experiments2.py. loss_plans.csv includes all 2,880 case-objective combinations, actual selected keys, objective values and conflict statistics. Fixed greedy visits candidates in model restore order. Permission greedy accepts feasible nonnegative marginal gains, including zero-gain ties, with canonical order as the tie-breaker. Bundle greedy accepts entire feasible outstanding requirement sets. The table uses selected writes and completed write requirements, whereas the original score also tests content change. The paired bootstrap uses 5,000 resamples of the 60 organisations with seed 2327. compare_results.txt and summary_v3.txt contain the reference outputs.

scale.py regenerates ten organisations with 768 namespaces. It tests each of three methods on random 25% loss, total loss and corruption with rotating order. Candidate generation and extraction are timed. Safety assertions run outside the timed region. scale.csv contains 90 measurements. These are separate from the original Figure 5 series.

## R3–R5 | Historical reconstruction and replay

To regenerate the historical series, use curl and the Linux amd64 release of Kustomize v4.5.7. Its release archive is kustomize_v4.5.7_linux_amd64.tar.gz from https://github.com/kubernetes-sigs/kustomize/releases/tag/kustomize%2Fv4.5.7. Verify the checksum against the publisher. Only the first step requires network access.

    python render.py /absolute/path/to/kustomize
    python history.py
    python create_series.py
    python project_cases.py

render.py downloads commit-specific public source archives from GitHub, removes generators, builds the listed overlays and keeps RBAC and Group objects for analysis. It creates ../trees and ../rendered next to the working folder. Use an empty parent folder. Rebuild_log data are in rebuild_log.csv. Its 189 rows include counts and hashes of the filtered JSON, not hashes of the raw tarballs. The omitted generators matched the recorded counts. Avoid redistributing raw manifests that contain public user identities.

eligibility.csv gives all 436 pairs. The new rule requires a signature difference on a shared key. history.py sets the Python random seed to the string SARA3/cluster/backup/current/draw where draw ranges from 0 to 4. Each sample takes the ceiling of half the sorted changed shared keys without replacement. history_traces.jsonl records the 1,835 draws, requests, prefix-greedy, universal greedy and exact selections, failed writes, successful subsets and affected grants. An empty witness list means no prefix-greedy violation under the model. All other prefix-greedy writes succeed except those in the specified failure set. The grant field order is subject kind, pseudonymous subject, scope, API group, resource, verb and object name. The first 16 hexadecimal characters of a SHA-256 digest give stable labels for joining records, with object kinds retained. These labels do not guarantee anonymity against someone with the source history. history_results.txt reports the lag totals.

create_series.py uses a separate create/cluster/backup/current seed per pair and records the ten create-only draws in create_series.csv. Stale and emergent columns count atoms at the final state. create_results.txt tabulates the four combinations of their presence. The replay is independent of the original Table 7 random draws. project_cases.py projects affected keys into six local pairs and substitutes test service-account identities. These minimal fixtures are already included, so the live study does not require rebuilding the public repository.

The original tables per_cluster_restore_summary.csv and per_cluster_rollback_summary.csv contain aggregate results. The nine original unsafe plans cannot be individually matched to the ten new plans. The eligibility rule matches all original counts, but the original pair IDs and seeds were unavailable. The supplied vendor data are aggregate results, so we could not re-audit every original vendor selector.

## R2 | Local Kubernetes validation

The two live experiments use actual control-plane binaries with no existing kubeconfig, external cluster, application pods or deployed Velero. Use a disposable Linux environment with OpenSSL and the following executable files in one directory. Check the publishers' release digests. Distribution binaries and credentials are excluded from this archive.

* kube-apiserver and kube-controller-manager v1.31.0 from https://dl.k8s.io/release/v1.31.0/bin/linux/amd64/ followed by the executable name. Each publisher checksum uses the same URL with .sha256 appended.
* etcd from https://storage.googleapis.com/etcd/v3.5.17/etcd-v3.5.17-linux-amd64.tar.gz. The publisher lists SHA256SUMS at https://github.com/etcd-io/etcd/releases/tag/v3.5.17.
* See release_checksums.txt for the exact binary and release archive digests used.

    python live.py /absolute/path/to/binaries
    python latency.py /absolute/path/to/binaries
    python summarise_v3.py

control.py starts a private loopback control plane with temporary client certificates, new etcd storage and only the ClusterRole aggregation controller. It cleans up its own child processes. live.py uses the supplied t1, t3 and t4 scenarios with documented adaptations and the six projected pairs. live_decisions.csv contains one row per query with first and follow-up decisions, plus sweep completion times measured from the start of each probe block. The first group probe follows the corresponding nonmember probe. live_settling.csv records time from acknowledgement to observing the target aggregate rules, including the initial sweep. live_writes.csv records API methods, response codes and request times. No requests to read or change application data are made.

latency.py uses a separate control plane. latency.csv records 120 trials, with five repetitions per pair, method and role-omission condition. Inputs and policy are already in memory. Timings are cumulative from planning. Final probes are selected requests about the known affected grants, without the 250 ms delay of live.py. Counts of repeated queries cannot estimate production exposure or failure probability. Direct API operations omit the broader restore workflow. The control plane uses an intentionally pinned historical version for reproducibility. Do not deploy these fixtures to a shared cluster.

## Earlier experiments retained

The supplied synthetic and vendor summaries are in supplementary_summary_ci.csv. Superseded directory-level Operate First rows are excluded. Run python oracle_check.py to verify the object-score explanation, python checks.py to regenerate offline_risk.csv, and python plot.py to regenerate Figure 4 using the original rollback summaries. Only the h7_, h30_ and h90_ cases enter Table 9. The other 20 rollback fixtures contribute 60 diagnostic rows. No legacy timing results were pooled with the new series. The scenarios directory holds all 74 supplied fixtures, including cases that were not executed live. The analysis code uses only sarakit/common.py and the model modules from the original kit.


## Revision 4 | Internal review

The revision adds code and results without changing the earlier modules (`model/sara.py`, `model/planner.py`,
`model/experiments2.py`), so every earlier table still reproduces. It was run on Linux x86-64, Python 3.13 with the pinned
packages in requirements.txt, on a two-core Intel Xeon virtual machine at 2.1 GHz. Set
`OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1`.

    python test_ext.py                      # regression tests of the new modules (about 8 min; the exhaustive cell-ILP check takes 7)
    python r4_offline.py tables             # Tables 5, 6 and the feasibility table; Figure 3 data (about 11 min on one core)
    python r4_offline.py factorial          # when exact selection helps (Table "factorial")
    python r4_offline.py canonical          # representation-invariant permission utility
    python r4_offline.py policy             # errors in the allowed-permission set, including outdated policies
    python r4_offline.py phased             # general phased baseline (loss and planned rollback)
    python r4_offline.py failures           # independent, exchangeable and kind-outage failure models
    python r4_offline.py scale              # Figure 5, all comparators on the same inputs (one process)
    python r4_history.py bootstrap          # pair, cluster and two-stage bootstrap; Figure 4(b) integer counts
    python plot_r4.py                       # Figures 3, 4 and 5
    python gen_tex.py tex                   # LaTeX bodies of the revised tables, generated from the result files

All outputs are written to results_r4/. Seeds: the synthetic series reuse the CRC32 seeds of experiments2.run_org;
the factorial uses CRC32 of "fact-seed-rate-shared-aggregates-30"; policy perturbations use the string
"policy/seed/draw/kind/amount"; bootstraps use numpy seed 2327.

`model/ext.py` contains: the API feasibility rule (`feasible_candidates`, `plan_constrained`); the Velero v1.18
write model (`offered_versions(..., "velero")`, `velero_label_selectors`); a conflict extractor over any table of
offered versions (`tuples_offered`, `conflicts_offered`); converged semantics (`settle`, `effective_converged`);
the canonical permission measure (`vocabulary`, `canonical_volume`, `canonical_coverage`); the recovery metrics
(`recovery_metrics`: exact version, availability, signature score, permissions, dependency completion, service
requests); policy perturbations; the phased baseline (`phased`); and exact risk polynomials for independent,
exchangeable and kind-outage failures.

### Operate First rebuild and structure

    python render.py /path/to/kustomize-v4.5.7 /path/to/clone/of/operate-first/apps
    python history.py && python create_series.py
    python r4_history.py structure

render.py now accepts a local clone and makes the commit archives with git archive. All 189 rebuilt overlays matched
the SHA-256 digests in rebuild_log.csv (results_r4/rebuild_log_r4.csv), and history.py and create_series.py
reproduced eligibility.csv, history_traces.jsonl and create_series.csv byte for byte.

### Live study with Velero's update requests

    python live_r4.py /absolute/path/to/binaries [fixture-glob]

The binaries directory must hold kube-apiserver and kube-controller-manager v1.31.0 and etcd v3.5.17. In this revision
kube-apiserver came from the controller-tools envtest-v1.31.0 archive and is byte-identical to the official release
(digest in release_checksums.txt); kube-controller-manager was built from the v1.31.0 source tag with
`GOFLAGS=-mod=vendor CGO_ENABLED=0 go build ./cmd/kube-controller-manager` because dl.k8s.io was unreachable.
control.py now adds X.509 key-usage extensions so that Python 3.13 accepts the temporary CA.

live_r4.py runs all 74 fixtures with SARA, unchecked Velero update and (where it restores more) the phased baseline,
then injects faults (dropped write, foreign binding, concurrent mutation). Outputs: live4_runs.csv (one row per run,
with probe classifications and gate decisions), live4_writes.csv (one row per API write with the predicted and
observed outcome), live4_fixtures.csv, live4_faults.csv and live4_resurrected.csv (aggregated ClusterRoles that the
aggregation controller recreated after deletion). Timings depend on the host.

velero_e2e/ contains a protocol and a helper for repeating the check with an installed Velero server; it was not run in
this revision.


## Revision 5 | Second internal review

New code is again additive: `model/ext.py` gains functions, and `sarakit/common.py` gains an optional
`keep_velero` argument whose default keeps the earlier behaviour. `python test_ext.py` now also runs
`test_revision5` (fixed universe, cell partition against brute force on 300 random instances, cell ILP against
the canonical value of the atom ILP, phased hazards) and `test_cell_bruteforce` (the cell ILP against exhaustive
search over every universally safe subset on 288 synthetic instances with wildcard targets).

    python r4_offline.py history            # Table "history": plans exposed to cached pre-recovery versions (no E0)
    python r4_offline.py hazards            # cross-phase hazards of the phased baseline (G_union minus P)
    python r4_offline.py canonical2         # Table "canon": verb, resource and API-group redundancy, fixed U, cell ILP
    python r4_opf_restore.py                # seeded Operate First restore series under API feasibility (run in the
                                            # Operate First working directory; writes opf_restore_runs.csv, *_summary.csv)
    python r5_universal.py                  # Table "universal" with roleRef changes removed (results_r4/universal_feasible/)
    python gen_tex.py tex                   # also writes tabhistory, tabopfrestore and tabcanon2

New functions in `model/ext.py`: `offered_with_history`, `unsafe_with_history`, `conflicts_history` (envelope
G_H with cached versions, tag "H"); `phased_hazards`; `fixed_universe`, `cells`, `covers_cell` and
`plan_canonical_permissions` (the cell-partition ILP: one variable per cell of the fixed request universe,
weighted by the number of requests it contains, so U is never enumerated); `phased(..., write_model="velero")`.

Live study: `live_r4.py` now
* checks (E0) before the first write: two consecutive sweeps on which every surviving decision matches the
  converged model and every request of G_H(S) outside P is denied (columns pre_ok, pre_ms, pre_sweeps, pre_forbidden);
* places an authorizer barrier between phases of the phased baseline that probes every cross-phase hazard
  (hazard_probes, barrier_fail);
* runs fixtures t5-velero-label and t6-velero-label-fail, whose aggregate selects a Velero restore label; t6 installs
  a ValidatingAdmissionPolicy so that the merge patch is rejected and Velero's label-only fallback runs. For these
  fixtures it also runs `sara_whole`, a plan computed under the whole-object model, to show the failure of
  Theorem 4(b) under the Velero write model;
* reports `ambiguous_allowed`: allowed probes that overlapped a write. They are included in the probe totals and in
  the forbidden and envelope counts; only the per-state lag classification excludes them.

The live setup is a Velero-compatible API harness: it sends Velero v1.18's requests to a real kube-apiserver; it
does not run a Velero server.

## Revision 6 | Final corrections

* `RESULTS.csv` maps every table and figure of the manuscript to the command that produces it, its status
  (regenerable or retained) and its result files with SHA-256 checksums. `python check_results.py` verifies them;
  `python make_manifest.py` rewrites the manifest after a deliberate rerun. The directory `results_r4/` keeps the
  name of the release that introduced the extension module; it holds the results of every later analysis as well.
* `python r4_offline.py silent` (about 3 s): among the synthetic loss plans that are unsafe without (E0), how many
  contain a dangerous cached version that no authorization request before the first write can reveal
  (`silent_runs.csv`, `silent_summary.csv`). This is why sampled probes cannot establish (E0).
* `model/ext.py`: `plan_canonical_permissions(..., write_model="velero")` forms the conflicts over the Velero write
  model (including labelled survivors of attempted writes) and evaluates the objective over completion versions only
  (`completion_versions`). `test_ext.py` adds `test_velero_canonical`.
* `summarise_r4_live.py` was rerun on the current live results (`results_r4/live_numbers.json`).
