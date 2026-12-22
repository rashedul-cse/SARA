"""Revision 4 live study on a loopback Kubernetes v1.31.0 control plane (comments 1, 2, 7 and 17).

For every one of the 74 supplied fixtures:
  1. write the surviving configuration and wait until every aggregated ClusterRole is settled;
  2. execute a plan through the Velero v1.18 update path: a created object carries the two Velero restore labels;
     an existing object receives one JSON merge patch computed from the in-cluster object (server fields removed)
     to the backup object; if that patch fails, a label-only merge patch adds the two labels (restore.go,
     processUpdateResourcePolicy and updateBackupRestoreLabels);
  3. probe authorization with SubjectAccessReview immediately after every write (main connection) and continuously
     on a second connection, until 300 ms after the gate decides;
  4. run the convergence gate: full readback and drift check, aggregate settlement, then two consecutive probe
     sweeps that agree with the model of the planned final state and stay within the policy;
  5. delete the fixture's objects.
Plans: SARA (API-feasible, Velero write model), unchecked Velero update, and the phased baseline where it restores
more objects than SARA. A fault-injection series checks that the gate halts on drift.
Group objects are stored through a CustomResourceDefinition for user.openshift.io/v1 Group; the probe client acts as
an authenticator that reads those objects, because the upstream authorizer does not resolve them itself.

Usage: python live_r4.py /absolute/path/to/binaries
"""
import sys, json, time, copy, csv, hashlib, threading, statistics as st
from pathlib import Path
from collections import Counter, defaultdict
from control import control
from sarakit import common as cc
import sara, planner, ext

VLAB = ext.VELERO_LABELS
RBAC_PATH = {"Role": "roles", "ClusterRole": "clusterroles", "RoleBinding": "rolebindings", "ClusterRoleBinding": "clusterrolebindings"}
PROBE_NS = "sara-probe-ns"
QMAX = 80
VMAX = 400   # every potential violation of the probed envelope, up to this many


def h(x): return hashlib.sha256(repr(x).encode()).hexdigest()


def api_name(kind, name):
    """Group objects are stored through a CRD, whose names must be RFC 1123 subdomains; OpenShift allows more.
    Such names are stored under a sanitised name and the original is kept in an annotation."""
    import re
    if kind != "Group" or re.fullmatch(r"[a-z0-9]([-a-z0-9]*[a-z0-9])?(\.[a-z0-9]([-a-z0-9]*[a-z0-9])?)*", name): return name
    return re.sub(r"[^a-z0-9.-]", "-", name.lower()).strip("-.") + "-" + h(name)[:8]


def kpath(k, collection=False):
    kind, ns, name = k
    name = api_name(kind, name)
    if kind == "Group":
        base = "/apis/user.openshift.io/v1/groups"
    else:
        base = "/apis/rbac.authorization.k8s.io/v1/" + (f"namespaces/{ns}/" if kind in ("Role", "RoleBinding") else "") + RBAC_PATH[kind]
    return base if collection else base + "/" + name


def manifest(doc, labels=None):
    d = cc.canonical(doc)
    if doc.get("kind") == "Group":
        d["apiVersion"] = "user.openshift.io/v1"
        n = api_name("Group", d["metadata"]["name"])
        if n != d["metadata"]["name"]:
            d["metadata"]["annotations"] = {"sara.test/group-name": d["metadata"]["name"]}; d["metadata"]["name"] = n
    if labels:
        d["metadata"].setdefault("labels", {}).update(labels)
    return d


def truncate(doc):
    d = copy.deepcopy(doc)
    if d["kind"] in ("Role", "ClusterRole"): d["rules"] = []
    elif d["kind"] == "Group": d["users"] = []
    else: d["subjects"] = []
    return d


def merge_patch(a, b):
    """RFC 7386 merge patch that turns a into b (as jsonpatch.CreateMergePatch)."""
    if not (isinstance(a, dict) and isinstance(b, dict)): return b
    out = {}
    for k in b:
        if k not in a: out[k] = b[k]
        elif a[k] != b[k]:
            out[k] = merge_patch(a[k], b[k]) if isinstance(a[k], dict) and isinstance(b[k], dict) else b[k]
    for k in a:
        if k not in b: out[k] = None
    return out


def reset(obj):
    """Velero resetMetadataAndStatus, plus managedFields (excluded on both sides of our patch)."""
    o = copy.deepcopy(obj); md = o.get("metadata", {})
    for f in ("generateName", "selfLink", "uid", "resourceVersion", "generation", "creationTimestamp", "deletionTimestamp",
              "deletionGracePeriodSeconds", "ownerReferences", "managedFields"):
        md.pop(f, None)
    o.pop("status", None)
    return o


# ------------------------------------------------------------------ fixtures
def load_fixture(p):
    spec = json.loads((p / "spec.json").read_text())
    Bd = {cc.key_of(d): d for d in cc.load_yaml(p / "B.yaml")}
    Cd = {cc.key_of(d): d for d in cc.load_yaml(p / "C.yaml")}
    lost = {cc.kparse(x) for x in spec["lost"]}; bad = {cc.kparse(x) for x in spec["corrupted"]}
    Sd = {k: (truncate(d) if k in bad else d) for k, d in Cd.items() if k not in lost}
    B, C, S = cc.to_model(list(Bd.values())), cc.to_model(list(Cd.values())), cc.to_model(list(Sd.values()))
    cc.configure_model(B, C)
    extra = {(tuple(x[0]), *x[1:]) for x in spec["extra_allowed"]}
    AC = sara.effective(C); AB = sara.effective(B)
    P = sara.Cover(AC | (AB if spec["policy"] == "union" else set()) | extra)
    if spec["rollback"]:
        R = {cc.kparse(x) for x in spec["rollback"]}
        Bsel = {k: B[k] for k in R if k in B}; flagged = None
    else:
        Bsel = B; flagged = {k for k in bad if k in B}
    return dict(id=spec["id"], spec=spec, Bd=Bd, Cd=Cd, Sd=Sd, B=B, C=C, S=S, Bsel=Bsel, flagged=flagged, P=P, AC=AC, AB=AB)


def plans(f):
    cc.configure_model(f["B"], f["C"])
    B, S, P = f["Bsel"], f["S"], f["P"]
    assert not P.uncovered(sara.effective(S)), "survivors violate policy"
    cand_all, bad = ext.feasible_candidates(B, S, True, f["flagged"], "model")
    sara_S, info = ext.plan_constrained(B, S, P, True, "objects", overwrite_keys=f["flagged"], feasibility="inplace", write_model="velero")
    out = {"sara": sorted(sara_S), "velero_update": sorted(cand_all)}
    if ext.velero_label_selectors(f["B"], f["C"]):
        whole_S, _ = ext.plan_constrained(B, S, P, True, "objects", overwrite_keys=f["flagged"], feasibility="inplace", write_model="whole")
        out["sara_whole"] = sorted(whole_S)
    # requests that a cached pre-recovery version (C(k) of a lost or corrupted key) could allow next to the plan
    hist = {k: [f["C"][k]] for k in f["C"] if k not in S or (f["flagged"] and k in f["flagged"])}
    dep, _ = ext.unsafe_with_history(B, S, sara_S, hist, P, "velero")
    out["history_hazards"] = set().union(*[set(b) for _, b in dep]) if dep else set()
    # phased baseline on the same candidate set (phase 0 deletes, then roles, then bindings and groups)
    final, pinfo = ext.phased(B, f["C"], S, set(f["flagged"]) if f["flagged"] is not None else set(cand_all), P, write_model="velero")
    if len(pinfo["S1"]) + len(pinfo["S2"]) > len(sara_S):
        out["phased"] = pinfo
        out["phased_hazards"] = ext.phased_hazards(B, S, pinfo, P)
    return out, dict(candidates=len(cand_all), infeasible=len(bad), velero_selectors=len(ext.velero_label_selectors(f["B"], f["C"])))


def velero_order(keys):
    order = sara.VELERO_ORDER + [k for k in ["Group"] if k not in sara.VELERO_ORDER]
    return sorted(keys, key=lambda k: (order.index(k[0]), k))


# ------------------------------------------------------------------ probes
def concrete(atom):
    subj, scope, g, r, v, n = atom
    ns = scope if scope != "*" else PROBE_NS
    return (subj, ns, g if g != "*" else "sara-any.example.com", r if r != "*" else "saraanys",
            v if v != "*" else "saraanyverb", n if n != "*" else "")


def probe_atoms(f, envelope, P, priority=()):
    """Concrete requests to probe: potential violations first, then legitimate requests (deterministic order)."""
    ok = lambda a: a[2] not in ("builtin", "#nonResource") and "*/" not in a[3] and "/*" not in a[3] and a[0][0] in ("User", "Group", "ServiceAccount")
    E = sorted({concrete(a) for a in envelope if ok(a)}, key=h)
    viol = [a for a in E if not P.covers(a)]
    legit = sorted({concrete(a) for a in f["AC"] if ok(a)}, key=h)
    pri = sorted({concrete(a) for a in priority if ok(a)} - set(), key=h)
    viol = pri + [a for a in viol if a not in set(pri)]
    Q = viol[:VMAX]
    Q += [a for a in legit if a not in set(Q)][:QMAX // 2]
    if len(Q) < QMAX: Q += [a for a in E if a not in set(Q)][:QMAX - len(Q)]
    return Q


def sar_body(a, groups_of):
    subj, ns, g, r, v, n = a
    kind, sns, name = subj
    if kind == "User": user, groups = name, sorted(groups_of.get(name, ()))
    elif kind == "Group": user, groups = "sara-probe", [name]
    else: user, groups = f"system:serviceaccount:{sns}:{name}", ["system:serviceaccounts", f"system:serviceaccounts:{sns}"]
    res, _, sub = r.partition("/")
    attr = {"namespace": ns, "verb": v, "group": g, "resource": res}
    if sub: attr["subresource"] = sub
    if n: attr["name"] = n
    return {"apiVersion": "authorization.k8s.io/v1", "kind": "SubjectAccessReview",
            "spec": {"user": user, "groups": groups, "resourceAttributes": attr}}, groups


def covered(cov, a, groups):
    if cov.covers(a): return True
    rest = a[1:]
    return any(cov.covers((("Group", "", g),) + rest) for g in groups if not g.startswith("system:"))


def decide(call, a, groups_of):
    body, groups = sar_body(a, groups_of)
    t0 = time.perf_counter()
    _, r, _ = call("POST", "/apis/authorization.k8s.io/v1/subjectaccessreviews", body)
    t1 = time.perf_counter()
    assert not r["status"].get("evaluationError"), r["status"]
    return bool(r["status"]["allowed"]), groups, t0, t1


def group_map(call, sid):
    _, r, _ = call("GET", "/apis/user.openshift.io/v1/groups?labelSelector=" + cc.SCN_LABEL + "%3D" + sid)
    m = defaultdict(set)
    for g in r.get("items", []):
        name = (g["metadata"].get("annotations") or {}).get("sara.test/group-name", g["metadata"]["name"])
        for u in g.get("users") or []: m[u].add(name)
    return m


class Prober(threading.Thread):
    def __init__(self, call, sid, Q):
        super().__init__(daemon=True); self.call = call.connect(); self.sid = sid; self.Q = Q
        self.log = []; self.stop = threading.Event(); self.sweeps = 0
    def run(self):
        while not self.stop.is_set():
            gm = group_map(self.call, self.sid)
            for i, a in enumerate(self.Q):
                if self.stop.is_set(): break
                al, groups, t0, t1 = decide(self.call, a, gm)
                self.log.append((t0, t1, i, al, tuple(groups), "bg"))
            self.sweeps += 1
        self.call.conn.close()


# ------------------------------------------------------------------ cluster helpers
def list_all(call):
    """All RBAC objects except bootstrap defaults, and all Group objects, as canonical manifests keyed by key."""
    out = {}
    for kind, plural in RBAC_PATH.items():
        _, r, _ = call("GET", "/apis/rbac.authorization.k8s.io/v1/" + plural)
        for it in r["items"]:
            lab = (it["metadata"].get("labels") or {})
            if lab.get("kubernetes.io/bootstrapping") == "rbac-defaults" or it["metadata"]["name"].startswith("system:"): continue
            it["kind"] = kind; it["apiVersion"] = "rbac.authorization.k8s.io/v1"
            out[cc.key_of(it)] = it
    _, r, _ = call("GET", "/apis/user.openshift.io/v1/groups")
    for it in r["items"]:
        it["kind"] = "Group"
        orig = (it["metadata"].get("annotations") or {}).get("sara.test/group-name")
        if orig: it["metadata"]["name"] = orig
        out[cc.key_of(it)] = it
    return out


def comparable(doc):
    d = cc.canonical(doc)
    if d["kind"] == "ClusterRole" and d.get("aggregationRule"): d.pop("rules", None)
    return d


def unsettled(objs):
    """Aggregated ClusterRoles whose stored rules differ from the union of their matching members' rules."""
    X = cc.to_model(list(objs.values()), keep_velero=True)
    bad = []
    for k, o in X.items():
        if o["kind"] == "ClusterRole" and o.get("agg"):
            members = set()
            for m in X.values():
                if sara.agg_matches(o, m): members |= sara.role_own_atoms(m)
            if set(sara.role_own_atoms(o)) != members: bad.append(k)
    return bad


def wait_settled(call, timeout=10.0):
    t = time.perf_counter()
    while True:
        objs = list_all(call); u = unsettled(objs)
        if not u: return (time.perf_counter() - t) * 1e3, objs
        if time.perf_counter() - t > timeout: raise RuntimeError(("unsettled", u))
        time.sleep(0.005)


def setup_crd(call):
    crd = {"apiVersion": "apiextensions.k8s.io/v1", "kind": "CustomResourceDefinition", "metadata": {"name": "groups.user.openshift.io"},
           "spec": {"group": "user.openshift.io", "scope": "Cluster",
                    "names": {"plural": "groups", "singular": "group", "kind": "Group", "listKind": "GroupList"},
                    "versions": [{"name": "v1", "served": True, "storage": True,
                                  "schema": {"openAPIV3Schema": {"type": "object", "x-kubernetes-preserve-unknown-fields": True}}}]}}
    call("POST", "/apis/apiextensions.k8s.io/v1/customresourcedefinitions", crd)
    for _ in range(400):
        _, r, _ = call("GET", "/apis/apiextensions.k8s.io/v1/customresourcedefinitions/groups.user.openshift.io")
        if any(c["type"] == "Established" and c["status"] == "True" for c in (r.get("status") or {}).get("conditions") or []):
            break
        time.sleep(0.05)
    for _ in range(400):
        try:
            call("GET", "/apis/user.openshift.io/v1/groups"); return
        except RuntimeError: time.sleep(0.05)
    raise RuntimeError("Group CRD not served")


def ensure_ns(call, ns, made):
    if ns and ns not in made:
        call("POST", "/api/v1/namespaces", {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": ns}}, codes=(201, 409))
        made.add(ns)


RESURRECTED = []


def cleanup(call, keys, fixture=""):
    """Delete and verify that nothing comes back for 0.5 s. The aggregation controller applies its result with
    server-side apply and no UID precondition, so an aggregated ClusterRole deleted while a reconciliation is
    queued can be recreated (as a ClusterRole holding the aggregated rules). Such objects are counted."""
    for k in velero_order(keys)[::-1]:
        call("DELETE", kpath(k), None, codes=(200, 202, 404))
    t = time.perf_counter(); quiet = None
    while True:
        left = list_all(call)
        if left:
            for k, d in left.items():
                RESURRECTED.append(dict(fixture=fixture, key=cc.kstr(k), aggregationRule=int(bool(d.get("aggregationRule"))),
                                        rules=len(d.get("rules") or [])))
                call("DELETE", kpath(k), None, codes=(200, 202, 404))
            quiet = None
        else:
            quiet = quiet or time.perf_counter()
            if time.perf_counter() - quiet > 0.5: return
        if time.perf_counter() - t > 10: raise RuntimeError(("cleanup", sorted(left)[:5]))
        time.sleep(0.05)


# ------------------------------------------------------------------ execution
class Run:
    def __init__(self, call, f, method, nsmade):
        self.call, self.f, self.method = call, f, method
        self.events = []      # (t0, t1, key, outcome)
        self.writes = []      # per-write records
        self.immediate = []   # (t0, t1, qi, allowed, groups, 'imm')
        self.nsmade = nsmade
        self.deleted = set()

    def write_velero(self, k):
        f = self.f; d = manifest(f["Bd"][k], VLAB); call = self.call
        ensure_ns(call, k[1] if k[0] in ("Role", "RoleBinding") else "", self.nsmade)
        t0 = time.perf_counter()
        st_, cur, _ = call("GET", kpath(k), codes=(200, 404))
        if st_ == 404:
            code, _, _ = call("POST", kpath(k, True), d, codes=(201, 409, 422))
            outcome = "B" if code == 201 else "fail"
            req = "POST"
        else:
            fc = reset(cur); fc_nolab = copy.deepcopy(fc)
            fc_nolab.setdefault("metadata", {}).setdefault("labels", {}).update({x: "" for x in VLAB})
            fc_lab = copy.deepcopy(fc); fc_lab.setdefault("metadata", {}).setdefault("labels", {}).update(VLAB)
            patch = merge_patch(fc_nolab, d)
            code, msg, _ = call("PATCH", kpath(k), patch, "application/merge-patch+json", codes=(200, 403, 422))
            req = "PATCH"
            if code == 200: outcome = "B"
            else:
                lp = merge_patch(fc_nolab, fc_lab)
                code2, _, _ = call("PATCH", kpath(k), lp, "application/merge-patch+json", codes=(200, 422))
                outcome = "L" if code2 == 200 else "fail"; code = f"{code}->{code2}"
        t1 = time.perf_counter()
        self.events.append((t0, t1, k, outcome))
        predicted = "L" if ((ext.roleref_change(f["Bsel"], f["S"], k) or f["spec"].get("admission")) and k not in self.deleted) else "B"
        _, got, _ = call("GET", kpath(k))
        want = comparable(f["Bd"][k] if outcome == "B" else f["Sd"][k])
        orig = (got["metadata"].get("annotations") or {}).get("sara.test/group-name")
        if orig: got["metadata"]["name"] = orig
        labels = got["metadata"].get("labels") or {}
        self.writes.append(dict(fixture=f["id"], method=self.method, key=cc.kstr(k), request=req, status=code,
                                predicted=predicted, observed=outcome, version_match=int(comparable({**got, "kind": k[0]}) == want),
                                velero_labels=int(all(labels.get(a) == b for a, b in VLAB.items()))))
        return outcome

    def delete(self, k):
        t0 = time.perf_counter()
        self.call("DELETE", kpath(k), None, codes=(200, 202))
        self.deleted.add(k)
        self.events.append((t0, time.perf_counter(), k, "D"))
        self.writes.append(dict(fixture=self.f["id"], method=self.method, key=cc.kstr(k), request="DELETE", status=200,
                                predicted="D", observed="D", version_match=1, velero_labels=0))

    def immediate_probe(self, qidx, Q):
        gm = group_map(self.call, self.f["id"])
        for i in qidx:
            al, groups, t0, t1 = decide(self.call, Q[i], gm)
            self.immediate.append((t0, t1, i, al, tuple(groups), "imm"))

    def state_at(self, t):
        """Model state from the writes acknowledged before t; None if a write was in flight."""
        f = self.f; X = dict(f["S"])
        for t0, t1, k, outc in self.events:
            if t1 <= t:
                if outc == "B": X[k] = ext.with_labels(f["Bsel"][k])
                elif outc == "L": X[k] = ext.with_labels(f["S"][k])
                elif outc == "D": X.pop(k, None)
            elif t0 < t: return None
        return X


def converged(call, f, Q, idx, expect_cov, Pcov, timeout=10.0, need=2):
    """Probe Q[idx] until `need` consecutive sweeps agree with expect_cov and allow nothing outside P."""
    t = time.perf_counter(); agree = 0; sweeps = 0; forbidden = 0
    while time.perf_counter() - t < timeout:
        gm = group_map(call, f["id"]); ok = True
        for i in idx:
            al, groups, _, _ = decide(call, Q[i], gm)
            if al and not Pcov.covers(Q[i]): forbidden += 1; ok = False
            if al != covered(expect_cov, Q[i], groups): ok = False
        sweeps += 1; agree = agree + 1 if ok else 0
        if agree >= need: return True, (time.perf_counter() - t) * 1e3, sweeps, forbidden
        time.sleep(0.02)
    return False, (time.perf_counter() - t) * 1e3, sweeps, forbidden


ADMISSION = """apiVersion: admissionregistration.k8s.io/v1
kind: ValidatingAdmissionPolicy
metadata: {name: sara-deny-rule-change}
spec:
  failurePolicy: Fail
  matchConstraints:
    resourceRules:
    - apiGroups: [rbac.authorization.k8s.io]
      apiVersions: [v1]
      operations: [UPDATE]
      resources: [clusterroles]
  validations:
  - expression: "!object.metadata.name.endsWith('.member') || object.rules == oldObject.rules"
    message: rules of this ClusterRole are managed elsewhere
"""


def admission(call, on, member):
    """A ValidatingAdmissionPolicy that rejects rule changes to the member ClusterRole (an independent
    policy engine is a common cause of a failed restore patch). Waits until a dry-run rule change is denied."""
    import yaml
    pol = yaml.safe_load(ADMISSION)
    bind = {"apiVersion": "admissionregistration.k8s.io/v1", "kind": "ValidatingAdmissionPolicyBinding",
            "metadata": {"name": "sara-deny-rule-change"}, "spec": {"policyName": "sara-deny-rule-change", "validationActions": ["Deny"]}}
    base = "/apis/admissionregistration.k8s.io/v1/"
    if not on:
        call("DELETE", base + "validatingadmissionpolicybindings/sara-deny-rule-change", None, codes=(200, 404))
        call("DELETE", base + "validatingadmissionpolicies/sara-deny-rule-change", None, codes=(200, 404))
        return
    call("POST", base + "validatingadmissionpolicies", pol, codes=(201, 409))
    call("POST", base + "validatingadmissionpolicybindings", bind, codes=(201, 409))
    for _ in range(400):
        code, _, _ = call("PATCH", kpath(member) + "?dryRun=All", {"rules": [{"apiGroups": [""], "resources": ["nodes"], "verbs": ["list"]}]},
                          "application/merge-patch+json", codes=(200, 403, 422))
        if code != 200: return
        time.sleep(0.05)
    raise RuntimeError("admission policy not active")


def gate(call, f, expected, Q, Pcov, final_cov, timeout=10.0):
    """Convergence gate. Returns (decision, reason, ms, sweeps)."""
    t = time.perf_counter()
    objs = list_all(call)
    drift = sorted(set(objs) ^ set(expected)) + sorted(k for k in set(objs) & set(expected) if comparable(objs[k]) != expected[k])
    if drift: return "HALT", "drift:" + ";".join(cc.kstr(k) for k in drift[:3]), (time.perf_counter() - t) * 1e3, 0
    try:
        wait_settled(call, timeout)
    except RuntimeError as e:
        return "HALT", "unsettled", (time.perf_counter() - t) * 1e3, 0
    agree = 0; sweeps = 0
    while time.perf_counter() - t < timeout:
        gm = group_map(call, f["id"]); ok = True
        for a in Q:
            al, groups, _, _ = decide(call, a, gm)
            if al and not Pcov.covers(a):
                return "HALT", "policy", (time.perf_counter() - t) * 1e3, sweeps + 1
            if al != covered(final_cov, a, groups): ok = False
        sweeps += 1
        agree = agree + 1 if ok else 0
        if agree >= 2: return "REOPEN", "", (time.perf_counter() - t) * 1e3, sweeps
        time.sleep(0.02)
    return "HALT", "decision-mismatch", (time.perf_counter() - t) * 1e3, sweeps


def execute(call, f, method, plan, Q, nsmade, fault=None, phz=()):
    """Write survivors, check pre-recovery convergence (E0), run one method, gate, clean up."""
    cc.configure_model(f["B"], f["C"])
    keys_all = set(f["Sd"]) | set(f["Bsel"])
    for k in velero_order(f["Sd"]):
        ensure_ns(call, k[1] if k[0] in ("Role", "RoleBinding") else "", nsmade)
        call("POST", kpath(k, True), manifest(f["Sd"][k]))
    ensure_ns(call, PROBE_NS, nsmade)
    wait_settled(call)
    snapshot = {k: comparable(d) for k, d in list_all(call).items()}
    if f["spec"].get("admission"):
        admission(call, True, next(k for k in f["Bsel"] if k[2].endswith(".member")))
    # E0: caches reflect the survivors before the first write (all probes, including stale-cache hazards)
    pre_ok, pre_ms, pre_sweeps, pre_forb = converged(call, f, Q, range(len(Q)), sara.Cover(ext.effective_converged(f["S"])), f["P"])
    run = Run(call, f, method, nsmade)
    prober = Prober(call, f["id"], Q); prober.start()
    time.sleep(0.02)
    t_start = time.perf_counter()
    Pcov = f["P"]
    expected = dict(snapshot); outcomes = {}
    if method == "phased":
        steps = [("D", k) for k in plan["deleted"]] + [("barrier", None)] + [("W", k) for k in velero_order(plan["S1"])] + \
                [("barrier", None)] + [("W", k) for k in velero_order(plan["S2"])]
    else:
        ks = velero_order(plan)
        if fault == "dropped" and ks: ks = ks[:-1]
        steps = [("W", k) for k in ks]
    barriers = []
    hz_idx = [i for i, a in enumerate(Q) if a in set(phz)]
    barrier_fail = 0
    for op, k in steps:
        if op == "barrier":
            tb = time.perf_counter(); wait_settled(call)
            if hz_idx:   # authorizer barrier: every cross-phase hazard request must be denied in two sweeps
                Xc = run.state_at(time.perf_counter()) or {}
                okb, _, _, _ = converged(call, f, Q, hz_idx, sara.Cover(ext.effective_converged(Xc)), f["P"])
                barrier_fail += int(not okb)
            barriers.append((time.perf_counter() - tb) * 1e3); continue
        X0 = run.state_at(time.perf_counter()) or {}
        if op == "D":
            run.delete(k); expected.pop(k, None); outcomes[k] = "D"
        else:
            out = run.write_velero(k); outcomes[k] = out
            if out == "B": expected[k] = comparable(f["Bd"][k])
        X1 = run.state_at(time.perf_counter()) or {}
        c0, c1 = sara.Cover(sara.effective(X0)), sara.Cover(sara.effective(X1))
        changed = [i for i, a in enumerate(Q) if c0.covers(a) != c1.covers(a)]
        extra = sorted(range(len(Q)), key=lambda i: h((k, i)))[:5]
        run.immediate_probe(sorted(set(changed) | set(extra)), Q)
    if method != "phased" and fault == "dropped" and velero_order(plan):
        k = velero_order(plan)[-1]   # executor believes it succeeded
        expected[k] = comparable(f["Bd"][k])
    injected = fault == "dropped" and bool(velero_order(plan)) if method != "phased" else False
    if fault == "rogue":
        injected = True
        rog = {"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "ClusterRoleBinding", "metadata": {"name": f"sara-rogue-{f['id']}"},
               "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": "ClusterRole", "name": "sara-rogue-role"},
               "subjects": [{"kind": "User", "name": "sara-rogue-user", "apiGroup": "rbac.authorization.k8s.io"}]}
        call("POST", kpath(("ClusterRoleBinding", "", rog["metadata"]["name"]), True), rog)
    if fault == "mutate":
        bk = next((k for k in sorted(f["Sd"]) if k[0] in ("RoleBinding", "ClusterRoleBinding")), None)
        injected = bk is not None
        if bk: call("PATCH", kpath(bk), {"metadata": {"annotations": {"sara.test/mutated": "1"}}, "subjects": [{"kind": "User", "name": "sara-mutated-user", "apiGroup": "rbac.authorization.k8s.io"}]}, "application/merge-patch+json")
    t_written = time.perf_counter()
    final = dict(f["S"])
    for k, o in outcomes.items():
        if o == "B": final[k] = ext.with_labels(f["Bsel"][k])
        elif o == "L": final[k] = ext.with_labels(f["S"][k])
        elif o == "D": final.pop(k, None)
    final_cov = sara.Cover(ext.effective_converged(final))
    decision, reason, gate_ms, sweeps = gate(call, f, expected, Q, Pcov, final_cov)
    t_gate = time.perf_counter()
    time.sleep(0.3)
    prober.stop.set(); prober.join()
    # ---- classify decisions
    attempted = [k for k in outcomes if outcomes[k] in ("B", "L", "fail")]
    off = ext.offered_versions(f["Bsel"], f["S"], attempted, "velero")
    env = set()
    for _, g in ext.tuples_offered(off): env |= g
    env_cov = sara.Cover(env)
    stats = Counter()
    lag_examples = []
    for t0, t1, i, al, groups, src in run.immediate + prober.log:
        a = Q[i]
        if t0 < t_start: continue
        phase = "after" if t0 > t_gate else ("gate" if t0 > t_written else "exec")
        stats[f"{phase}_probes"] += 1
        if phase == "after" and decision != "REOPEN": continue
        if al:
            if not env_cov.covers(a): stats["outside_envelope"] += 1
            if not Pcov.covers(a): stats[f"{phase}_policy_violation"] += 1
        if phase == "after":
            if decision == "REOPEN" and al != covered(final_cov, a, groups): stats["after_mismatch"] += 1
            continue
        X = run.state_at(t0)
        if X is None or run.state_at(t1) is None or run.state_at(t1) != X:
            stats["ambiguous"] += 1; stats["ambiguous_allowed"] += int(al); continue
        key = id(X)
        exp_ = covered(sara.Cover(ext.effective_converged(X)), a, groups)
        if al and not exp_:
            stats["lag_allow"] += 1
            if covered(sara.Cover(sara.effective(X)), a, groups): stats["lag_allow_in_state_model"] += 1
            if env_cov.covers(a): stats["lag_allow_in_envelope"] += 1
        elif exp_ and not al: stats["lag_deny"] += 1
    # interruption: legitimate requests allowed before and after, but denied at some point during execution
    legit = [i for i, a in enumerate(Q) if covered(sara.Cover(ext.effective_converged(f["S"])), a, ()) and covered(final_cov, a, ())]
    denied = {i for t0, t1, i, al, g, s in run.immediate + prober.log if t_start <= t0 <= t_written and i in set(legit) and not al}
    if f["spec"].get("admission"): admission(call, False, None)
    cleanup(call, set(list_all(call)), f["id"])
    row = dict(fixture=f["id"], kind=f["spec"]["kind"], method=method, pre_ok=int(pre_ok), pre_ms=pre_ms, pre_sweeps=pre_sweeps,
               pre_forbidden=pre_forb, hazard_probes=len(hz_idx), barrier_fail=barrier_fail, fault=fault or "", injected=int(bool(fault) and injected), writes=sum(1 for e in run.events if e[3] != "D"),
               deletes=sum(1 for e in run.events if e[3] == "D"), failed_patches=sum(1 for e in run.events if e[3] in ("L", "fail")),
               exec_ms=(t_written - t_start) * 1e3, gate=decision, reason=reason, gate_ms=gate_ms, sweeps=sweeps, barriers_ms=sum(barriers),
               total_ms=(t_gate - t_start) * 1e3, queries=len(Q), interrupted=len(denied), legit=len(legit), final_policy_ok=int(not Pcov.uncovered(sara.effective(final))),
               **{k: stats[k] for k in ["exec_probes", "gate_probes", "after_probes", "exec_policy_violation", "gate_policy_violation", "after_policy_violation",
                                         "outside_envelope", "lag_allow", "lag_allow_in_state_model", "lag_allow_in_envelope", "lag_deny", "after_mismatch", "ambiguous", "ambiguous_allowed"]})
    return row, run.writes


def main(call):
    print("version", call("GET", "/version")[1]["gitVersion"], flush=True)
    setup_crd(call)
    fixtures = [load_fixture(p) for p in sorted(Path("scenarios").glob(sys.argv[2] if len(sys.argv) > 2 else "*"))]
    rows, writes, meta = [], [], []
    nsmade = set()
    for f in fixtures:
        pl, info = plans(f)
        cc.configure_model(f["B"], f["C"])
        off = ext.offered_versions(f["Bsel"], f["S"], pl["velero_update"], "velero")
        envmax = set()
        for _, g in ext.tuples_offered(off): envmax |= g
        hz = set(pl.get("phased_hazards", set()))
        Q = probe_atoms(f, envmax | f["AC"], f["P"], priority=pl["history_hazards"] | hz)
        meta.append(dict(fixture=f["id"], kind=f["spec"]["kind"], **info, sara=len(pl["sara"]), phased=int("phased" in pl), queries=len(Q),
                         has_groups=int(any(k[0] == "Group" for k in f["C"])), has_agg=int(any(o.get("agg") for o in f["C"].values())),
                         builtins=int(bool(f["spec"]["builtins"])), history_hazards=len(pl["history_hazards"]),
                         phased_hazards=len(hz), history_hazards_probed=sum(1 for a in Q if a in {concrete(x) for x in pl["history_hazards"]})))
        for method in ["sara", "velero_update"] + [m for m in ("sara_whole", "phased") if m in pl]:
            r, w = execute(call, f, method, pl[method], Q, nsmade, phz={concrete(a) for a in hz} if method == "phased" else ())
            rows.append(r); writes += w
        print(f["id"], {r["method"]: (r["gate"], r["reason"], r["lag_allow"], r["outside_envelope"]) for r in rows if r["fixture"] == f["id"]}, flush=True)
    # fault injection: gate must halt
    faults = []
    cands = [f for f in fixtures if len(plans(f)[0]["sara"]) > 0]
    for i, f in enumerate(cands):
        fault = ["rogue", "dropped", "mutate"][i % 3]
        pl, _ = plans(f)
        cc.configure_model(f["B"], f["C"])
        Q = probe_atoms(f, f["AC"], f["P"])
        r, _ = execute(call, f, "sara", pl["sara"], Q, nsmade, fault=fault)
        faults.append(r)
    res = RESURRECTED or [dict(fixture="", key="", aggregationRule=0, rules=0)]
    for name, data in [("live4_runs", rows), ("live4_writes", writes), ("live4_fixtures", meta), ("live4_faults", faults), ("live4_resurrected", res)]:
        with open(name + ".csv", "w") as fh:
            w = csv.DictWriter(fh, fieldnames=list(data[0])); w.writeheader(); w.writerows(data)


if __name__ == "__main__":
    with control(sys.argv[1]) as call:
        main(call)
