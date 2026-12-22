# End-to-end check with an installed Velero (protocol; not executed in this revision)

The revision validated Velero's *update path* by sending, through a real Kubernetes v1.31 API server, the requests
that Velero v1.18.0 sends (`live_r4.py`; one JSON merge patch per existing object, a label-only patch on failure,
restore labels on creates; see `pkg/restore/restore.go`). It did not run a Velero server, backup storage or plugins.
This protocol closes that gap. It needs a disposable cluster (for example kind), Velero v1.18 with an object store
(for example MinIO and velero-plugin-for-aws), and kubectl.

1. `python velero_e2e/prepare.py scenarios/t4-roleref out/t4` (any fixture). It writes `backup.yaml` with a
   `sara.test/key` label on every backup object, `survivors.yaml`, `plan.json` and `predicted.json`.
2. `kubectl apply -f out/t4/backup.yaml`, wait, then
   `velero backup create sara-t4 --selector sara.test/scenario=t4-roleref --wait`.
3. Delete the fixture objects (`kubectl delete clusterroles,clusterrolebindings,roles,rolebindings -A -l sara.test/scenario=t4-roleref`),
   wait until none is listed for at least 0.5 s (the aggregation controller can recreate a deleted aggregate), then
   `kubectl apply -f out/t4/survivors.yaml`.
4. Restore only the planned keys, by label:
   `velero restore create --from-backup sara-t4 --existing-resource-policy=update --or-selector "sara.test/key=<l1> or sara.test/key=<l2> ..." --wait`
   using the labels listed under `plan.json` → `sara` (repeat in a fresh cluster with `velero_update` to compare).
5. Read back with `kubectl get clusterroles,clusterrolebindings,roles,rolebindings -A -l sara.test/scenario=t4-roleref -o json`
   and compare each object, ignoring `velero.io/*` labels and controller-written aggregate rules, with `predicted.json`.
   Check the restore's warnings: a `roleRef` change must appear as a failed patch, and the object must keep its surviving
   version with the two Velero labels.
6. Run the gate decisions with `kubectl create -f` SubjectAccessReview objects for the requests listed by
   `live_r4.probe_atoms` before reopening access.

Expected differences from the emulated path: none for RBAC objects, unless a restore item action or resource modifier
changes them, or Velero's restore order is customised.
