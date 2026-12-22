"""Shared helpers: canonical manifests, conversion between Kubernetes manifests and the SARA model, keys."""
import os, sys, json, tempfile, copy
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "model"))
import yaml
import sara, planner  # noqa: E402

RBAC = {"Role": "roles", "ClusterRole": "clusterroles", "RoleBinding": "rolebindings", "ClusterRoleBinding": "clusterrolebindings"}
GROUP_KIND = "Group"
EXP_LABEL = "sara.test/exp"
SCN_LABEL = "sara.test/scenario"
RESOURCES = ["clusterroles.rbac.authorization.k8s.io", "roles.rbac.authorization.k8s.io",
             "clusterrolebindings.rbac.authorization.k8s.io", "rolebindings.rbac.authorization.k8s.io",
             "groups.user.openshift.io"]
RBAC_API = "rbac.authorization.k8s.io"


def key_of(doc):
    md = doc.get("metadata") or {}
    k = doc["kind"]
    ns = "" if k.startswith("Cluster") or k == GROUP_KIND else (md.get("namespace") or "")
    return (k, ns, md.get("name"))


def _norm_rule(r):
    out = {}
    for f in ("apiGroups", "resources", "verbs", "resourceNames", "nonResourceURLs"):
        v = r.get(f)
        if v:
            out[f] = sorted(str(x) for x in v)
    return out


def _norm_subject(s):
    o = {"kind": s.get("kind"), "name": s.get("name")}
    if s.get("kind") == "ServiceAccount":
        o["namespace"] = s.get("namespace")
    else:
        o["apiGroup"] = RBAC_API
    return o


def canonical(doc, keep_velero=False):
    """Strip server-populated and Velero-added fields; sort lists. Two canonical manifests are equal exactly when
    they mean the same thing to the RBAC authorizer (and, for Groups, list the same users)."""
    k = doc["kind"]
    md = doc.get("metadata") or {}
    labels = {a: b for a, b in (md.get("labels") or {}).items() if keep_velero or not a.startswith("velero.io/")}
    meta = {"name": md.get("name")}
    if labels:
        meta["labels"] = dict(sorted(labels.items()))
    if k in ("Role", "RoleBinding"):
        meta["namespace"] = md.get("namespace")
    out = {"apiVersion": doc.get("apiVersion"), "kind": k, "metadata": meta}
    if k in ("Role", "ClusterRole"):
        out["rules"] = [_norm_rule(r) for r in (doc.get("rules") or [])]
        if k == "ClusterRole" and doc.get("aggregationRule"):
            out["aggregationRule"] = doc["aggregationRule"]
    elif k in ("RoleBinding", "ClusterRoleBinding"):
        rr = doc.get("roleRef") or {}
        out["roleRef"] = {"apiGroup": RBAC_API, "kind": rr.get("kind"), "name": rr.get("name")}
        out["subjects"] = sorted((_norm_subject(s) for s in (doc.get("subjects") or [])),
                                 key=lambda s: (s["kind"], s.get("namespace") or "", s["name"]))
    elif k == GROUP_KIND:
        out["users"] = sorted(str(u) for u in (doc.get("users") or []))
    return out


def to_model(docs, keep_velero=False):
    """Canonical manifests -> SARA model configuration (dict key -> object), Groups included.
    keep_velero=True keeps velero.io labels, which only matter to a selector that names them."""
    docs = [canonical(d, keep_velero) for d in docs if d and d.get("kind") in list(RBAC) + [GROUP_KIND]]
    with tempfile.TemporaryDirectory() as td:
        with open(os.path.join(td, "all.yaml"), "w") as fh:
            yaml.safe_dump_all([d for d in docs if d["kind"] in RBAC], fh, sort_keys=True)
        X = sara.load_config(td)
    for d in docs:
        if d["kind"] == GROUP_KIND:
            X[(GROUP_KIND, "", d["metadata"]["name"])] = sara.make_group(d["metadata"]["name"], d.get("users") or [])
    return X


def from_model(o, labels_extra=None):
    """SARA model object -> manifest (used when exporting scenarios built from model objects)."""
    k = o["kind"]
    labels = dict(o.get("labels") or {})
    labels.update(labels_extra or {})
    meta = {"name": o["name"], "labels": labels}
    if k in ("Role", "RoleBinding"):
        meta["namespace"] = o["ns"]
    if k == GROUP_KIND:
        return {"apiVersion": "user.openshift.io/v1", "kind": k, "metadata": meta, "users": list(o.get("users") or [])}
    d = {"apiVersion": "rbac.authorization.k8s.io/v1", "kind": k, "metadata": meta}
    if k in ("Role", "ClusterRole"):
        d["rules"] = copy.deepcopy(o.get("rules") or [])
        if k == "ClusterRole" and o.get("agg"):
            d["aggregationRule"] = {"clusterRoleSelectors": copy.deepcopy(o["agg"])}
    else:
        rk, rn = o["roleRef"]
        d["roleRef"] = {"apiGroup": RBAC_API, "kind": rk, "name": rn}
        d["subjects"] = copy.deepcopy(o.get("subjects") or [])
    return d


def kstr(k):
    return "/".join(x or "-" for x in k)


def kparse(s):
    a, b, c = s.split("/", 2)
    return (a, "" if b == "-" else b, c)


def configure_model(B, C, groups=True):
    """Turn on Group expansion and built-in roles; built-ins are ClusterRoles referenced but managed by neither config."""
    sara.OPTIONS.update(groups=groups, builtin=True)
    sara.MANAGED.clear()
    sara.MANAGED.update(k for X in (B, C) for k in X if k[0] in ("Role", "ClusterRole"))
    sara.VELERO_ORDER[:] = ["ClusterRole", "Role", "ClusterRoleBinding", "RoleBinding", GROUP_KIND]


def dump_yaml(path, docs):
    with open(path, "w") as fh:
        yaml.safe_dump_all(docs, fh, sort_keys=False)


def load_yaml(path):
    with open(path) as fh:
        return [d for d in yaml.safe_load_all(fh) if d]


def write_json(path, obj):
    with open(path, "w") as fh:
        json.dump(obj, fh, indent=1, default=list)
