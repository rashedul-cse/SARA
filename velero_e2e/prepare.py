"""Prepare one fixture for an end-to-end test with an installed Velero (protocol in README.md).
Not executed in this revision: it writes manifests and the plan; the cluster steps are run by the operator.

Usage: python velero_e2e/prepare.py scenarios/<fixture> OUTDIR
Writes OUTDIR/backup.yaml (B, each object labelled sara.test/key=<digest>), OUTDIR/survivors.yaml (C') ,
OUTDIR/plan.json (selected keys, their label digests, predicted outcome per key) and OUTDIR/predicted.json
(the predicted final versions, canonical form, with roleRef changes predicted to fail)."""
import sys, os, json, hashlib
from pathlib import Path
HERE = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(HERE), str(HERE / "model")]
from sarakit import common as cc
import sara, ext
import live_r4 as L


def digest(k): return hashlib.sha256(cc.kstr(k).encode()).hexdigest()[:16]


def main(fx, out):
    os.makedirs(out, exist_ok=True)
    f = L.load_fixture(Path(fx))
    pl, info = L.plans(f)
    keylab = lambda k, d: {**L.manifest(d), "metadata": {**L.manifest(d)["metadata"], "labels": {**(L.manifest(d)["metadata"].get("labels") or {}), "sara.test/key": digest(k)}}}
    cc.dump_yaml(os.path.join(out, "backup.yaml"), [keylab(k, d) for k, d in sorted(f["Bd"].items())])
    cc.dump_yaml(os.path.join(out, "survivors.yaml"), [L.manifest(d) for k, d in sorted(f["Sd"].items())])
    plan = {}
    for method in ("sara", "velero_update"):
        keys = pl[method]
        plan[method] = [dict(key=cc.kstr(k), label=digest(k), predicted="L" if ext.roleref_change(f["Bsel"], f["S"], k) else "B") for k in L.velero_order(keys)]
    json.dump(dict(fixture=f["id"], info=info, plan=plan), open(os.path.join(out, "plan.json"), "w"), indent=1)
    pred = {}
    for method in ("sara", "velero_update"):
        X = {k: L.comparable(d) for k, d in f["Sd"].items()}
        for k in pl[method]:
            if not ext.roleref_change(f["Bsel"], f["S"], k): X[k] = L.comparable(f["Bd"][k])
        pred[method] = {cc.kstr(k): v for k, v in X.items()}
    json.dump(pred, open(os.path.join(out, "predicted.json"), "w"), indent=1, default=str)
    print("selected", {m: len(v) for m, v in plan.items()})


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
