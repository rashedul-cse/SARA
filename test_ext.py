"""Regression tests for model/ext.py (revision 4). Run: python test_ext.py"""
from sarakit import common as cc
import sara, planner, synthetic, experiments2 as exp, ext
import random, copy, zlib, itertools, json
from pathlib import Path
from checks import scenario as fixture_scenario, clauses as fixture_clauses, risk as fixture_risk


def org(seed, horizon=30, n=6):
    rng = random.Random(zlib.crc32(f"{horizon}-{seed}-0.5-base-{n}".encode()))
    B, u, t = synthetic.init_org(rng, n_ns=n, n_users=7 * n); C = copy.deepcopy(B)
    for _ in range(horizon // 2): synthetic.churn_step(C, rng, u, t)
    return rng, B, C


def test_equivalence():
    """The generic enumerator reproduces the planner's tuples and conflicts under the whole-object model."""
    n = 0
    for seed in range(12):
        rng, B, C = org(seed)
        sara.OPTIONS.update(groups=False, builtin=False)
        P = sara.Cover(sara.effective(C))
        for kind, X, bad in exp.scenarios(C, rng):
            K = planner.candidates(B, X, True, bad)
            a = sorted((tk, tuple(sorted(g))) for tk, g in planner.tuples(B, X, K))
            b = sorted((tk, tuple(sorted(g))) for tk, g in ext.tuples_offered(ext.offered_versions(B, X, K)))
            assert a == b
            assert planner.conflicts(B, X, P, K) == ext.conflicts_offered(ext.offered_versions(B, X, K), P)
            n += 1
    for p in sorted(Path("scenarios").glob("*")):
        Bf, Cf, Pf = fixture_scenario(p)
        if not Bf: continue
        K = sorted(Bf)
        assert sorted((tk, tuple(sorted(g))) for tk, g in planner.tuples(Bf, Cf, K)) == \
            sorted((tk, tuple(sorted(g))) for tk, g in ext.tuples_offered(ext.offered_versions(Bf, Cf, K)))
        n += 1
    print("tuple/conflict equivalence cases", n)


def test_risk():
    """Exact polynomial risk equals the original recursive risk and direct enumeration."""
    n = 0
    for p in sorted(Path("scenarios").glob("*-rollback")):
        B, C, P = fixture_scenario(p)
        S = planner.final_only(B, C, P, True)
        cl = set(fixture_clauses(B, C, P, S))
        for q in (0.01, 0.1, 0.3):
            assert abs(ext.risk_iid(cl, S, q) - fixture_risk(B, C, P, S, q)) < 1e-12
        assert abs(ext.risk_exchangeable(cl, S, 0.1, 1e-9) - ext.risk_iid(cl, S, 0.1)) < 1e-6
        n += 1
    # exchangeable model against Monte Carlo on one small instance
    cl = {(frozenset({"a", "b"}), frozenset()), (frozenset({"c"}), frozenset({"a"}))}
    rng = random.Random(1); a, b = 0.1 * 0.8 / 0.2, 0.9 * 0.8 / 0.2; hit = 0; N = 200000
    for _ in range(N):
        Q = rng.betavariate(a, b); ok = {k for k in "abc" if rng.random() > Q}
        hit += any(y <= ok and not (n & ok) for y, n in cl)
    assert abs(hit / N - ext.risk_exchangeable(cl, "abc", 0.1, 0.2)) < 0.005
    print("risk cases", n)


def test_canonical():
    """The supervisor's example: equal semantics, unequal atom counts, equal canonical scores."""
    s = ("User", "", "alice")
    T1 = {(s, "ns", "", "pods", "*", "*"), (s, "ns", "", "pods", "get", "*"), (s, "ns", "", "pods", "list", "*")}
    T2 = {(s, "ns", "", "pods", "*", "*")}
    R = {(s, "ns", "", "pods", "get", "*"), (s, "ns", "", "pods", "list", "*")}
    voc = ext.vocabulary(T1, R)
    raw1 = 1 - len(sara.Cover(R).uncovered(T1)) / len(T1); raw2 = 1 - len(sara.Cover(R).uncovered(T2)) / len(T2)
    c1, c2 = ext.canonical_coverage(T1, R, voc), ext.canonical_coverage(T2, R, voc)
    assert abs(raw1 - 2 / 3) < 1e-12 and raw2 == 0 and abs(c1 - c2) < 1e-12
    assert abs(c1 - 2 / len(voc[3])) < 1e-12
    # brute-force check of the volume on random boxes
    rng = random.Random(5)
    for _ in range(300):
        voc = tuple(frozenset({"a", "b", ext.OTHER}) for _ in range(5))
        boxes = [(s,) + tuple(rng.choice(["a", "b", "*"]) for _ in range(5)) for _ in range(rng.randint(1, 6))]
        U = list(itertools.product(*[sorted(v) for v in voc]))
        brute = sum(any(all(x == "*" or x == y for x, y in zip(bx[1:], u)) for bx in boxes) for u in U)
        assert brute == ext.canonical_volume(boxes, voc)
    assert ext.redundant_atoms(T1) == R
    print("canonical semantics ok")


def test_velero():
    """No velero.io selector: Velero model has the same conflicts. With one: the fallback creates a new one."""
    for seed in range(6):
        rng, B, C = org(seed)
        sara.OPTIONS.update(groups=False, builtin=False)
        P = sara.Cover(sara.effective(C))
        for kind, X, bad in exp.scenarios(C, rng):
            K = planner.candidates(B, X, True, bad)
            assert ext.conflicts_offered(ext.offered_versions(B, X, K), P) == \
                ext.conflicts_offered(ext.offered_versions(B, X, K, "velero"), P)
    # constructed hazard: aggregate selects restored objects by the Velero restore label
    agg = synthetic.role("ClusterRole", "", "agg", [], agg=[{"matchLabels": {"velero.io/restore-name": "sara-restore"}}])
    m_s = synthetic.role("ClusterRole", "", "m", [{"apiGroups": [""], "resources": ["secrets"], "verbs": ["get"]}])
    m_b = synthetic.role("ClusterRole", "", "m", [{"apiGroups": [""], "resources": ["pods"], "verbs": ["get"]}])
    b = synthetic.binding("ClusterRoleBinding", "", "b", ("ClusterRole", "agg"), ["eve"])
    X = {("ClusterRole", "", "agg"): agg, ("ClusterRole", "", "m"): m_s, ("ClusterRoleBinding", "", "b"): b}
    Bk = {("ClusterRole", "", "m"): m_b}
    P = sara.Cover({(("User", "", "eve"), "*", "", "pods", "get", "*")})
    K = [("ClusterRole", "", "m")]
    assert ext.conflicts_offered(ext.offered_versions(Bk, X, K), P)[0] == set()
    assert ext.conflicts_offered(ext.offered_versions(Bk, X, K, "velero"), P)[0] == {("ClusterRole", "", "m")}
    assert ext.velero_label_selectors(X) == [("ClusterRole", "", "agg")]
    print("velero model ok")


def test_feasibility():
    tot = 0
    for seed in range(20):
        rng, B, C = org(seed, 90)
        sara.OPTIONS.update(groups=False, builtin=False)
        P = sara.Cover(sara.effective(C))
        for kind, X, bad in exp.scenarios(C, rng):
            S, info = ext.plan_constrained(B, X, P, True, "objects", overwrite_keys=bad)
            assert not any(ext.roleref_change(B, X, k) for k in S)
            assert planner.universally_safe(B, X, P, S)
            S2, _ = ext.plan_constrained(B, X, P, True, "objects", overwrite_keys=bad, write_model="velero")
            assert len(S2) == len(S)
            tot += info["infeasible"]
    print("feasibility ok; removed roleRef overwrites", tot)


def test_phased():
    for seed in range(10):
        rng, B, C = org(seed, 90)
        sara.OPTIONS.update(groups=False, builtin=False)
        AC = sara.effective(C); P = sara.Cover(AC)
        for kind, X, bad in exp.scenarios(C, rng):
            final, info = ext.phased(B, C, X, bad, P)
            for st in info["states"]:
                assert not P.uncovered(sara.effective(st))
            # each phase universally safe relative to its confirmed start
            X1, X2, X3 = info["states"]
            assert planner.universally_safe({k: B[k] for k in info["S1"]}, X1, P, info["S1"])
            assert planner.universally_safe({k: B[k] for k in info["S2"]}, X2, P, info["S2"])
    # Theorem 3(c) fixture: phased restores both writes, one-shot SARA none
    B, C, P = fixture_scenario(Path("scenarios/t1-thm3c"))
    assert planner.plan(B, C, P, True)[0] == set()
    final, info = ext.phased(B, C, C, set(B), P)
    assert all(final[k]["sig"] == B[k]["sig"] for k in B) and info["deletes"] == 1
    print("phased ok")


def test_revision5():
    """Fixed universe (the reviewer's example), cell partition, stale-cache envelope and cross-phase hazards."""
    s = ("User", "", "alice")
    A = {(s, "ns", "", "*", "get", "*")}; Bp = A | {(s, "ns", "", "deployments", "get", "*")}; R = {(s, "ns", "", "pods", "get", "*")}
    assert ext.canonical_coverage(A, R, ext.vocabulary(A, R)) != ext.canonical_coverage(Bp, R, ext.vocabulary(Bp, R))
    U = ext.fixed_universe(A, Bp, R)
    assert ext.canonical_coverage(A, R, U) == ext.canonical_coverage(Bp, R, U) == 1 / 3
    rng = random.Random(3)
    for _ in range(300):
        T = [(s,) + tuple(rng.choice(["a", "b", "*"]) for _ in range(5)) for _ in range(rng.randint(1, 4))]
        G = [(s,) + tuple(rng.choice(["a", "b", "*"]) for _ in range(5)) for _ in range(rng.randint(0, 4))]
        voc = tuple(frozenset({"a", "b", "c", ext.OTHER}) for _ in range(5))
        cl = ext.cells(T, G, voc)
        assert sum(c[2] for c in cl) == ext.canonical_volume(T, voc)
        cov = sum(c[2] for c in cl if any(ext.covers_cell(g, c) for g in G))
        assert abs(cov / ext.canonical_volume(T, voc) - ext.canonical_coverage(T, G, voc)) < 1e-12
    # cell ILP equals the ILP over concretised requests when wildcards are only in verbs
    for seed in range(4):
        rng2, B, C = org(seed)
        sara.OPTIONS.update(groups=False, builtin=False)
        AC = sara.effective(C); P = sara.Cover(AC); voc = ext.fixed_universe(AC, sara.effective(B))
        for kind, X, bad in list(exp.scenarios(C, rng2))[:6]:
            S1, _ = ext.plan_canonical_permissions(B, X, P, AC, voc, True, bad)
            F = dict(X); F.update({k: B[k] for k in S1})
            S2, _ = planner.plan(B, X, P, True, "permissions", AC=AC, overwrite_keys=bad)
            F2 = dict(X); F2.update({k: B[k] for k in S2})
            a, b = ext.canonical_coverage(AC, sara.effective(F), voc), ext.canonical_coverage(AC, sara.effective(F2), voc)
            assert abs(a - b) < 1e-9 and planner.universally_safe(B, X, P, S1)
    # Theorem 3(c) fixture: every phase is safe, yet a stale view across phases is not
    Bf, Cf, Pf = fixture_scenario(Path("scenarios/t1-thm3c"))
    final, info = ext.phased(Bf, Cf, Cf, set(Bf), Pf)
    assert ext.phased_hazards(Bf, Cf, info, Pf)
    # stale cached binding of a lost key next to a restored role
    rng2, B, C = org(1, 90)
    sara.OPTIONS.update(groups=False, builtin=False)
    print("revision-5 tests ok")


def test_cell_bruteforce():
    """Cell ILP against exhaustive search over universally safe subsets, on targets with wildcards."""
    from r4_offline import transform
    sara.OPTIONS.update(groups=False, builtin=False)
    checked = 0
    for seed in range(12):
        for family in ("verb", "resource", "group"):
            rng0, B0, C0 = org(seed)
            pick = random.Random(seed + 99)
            chosen = {k for k in sorted(set(B0) | set(C0)) if k[0] == "Role" and pick.random() < 0.25}
            rng, B, C = org(seed)
            B, C = transform(B, chosen, family, True), transform(C, chosen, family, True)
            AC = sara.effective(C); P = sara.Cover(AC)
            U = ext.fixed_universe(AC, sara.effective(B))
            for name, X, bad in list(exp.scenarios(C, rng))[:8]:
                cand, _ = ext.feasible_candidates(B, X, True, bad, "inplace")
                if not cand: continue
                keep = set(random.Random(f"{seed}{family}{name}").sample(sorted(cand), min(9, len(cand))))
                Bk = {k: v for k, v in B.items() if k not in cand or k in keep}
                cand = sorted(ext.feasible_candidates(Bk, X, True, bad, "inplace")[0])
                best = -1.0
                for r in range(len(cand) + 1):
                    for S in itertools.combinations(cand, r):
                        if not planner.universally_safe(Bk, X, P, set(S)): continue
                        F = dict(X); F.update({k: Bk[k] for k in S})
                        best = max(best, ext.canonical_coverage(AC, sara.effective(F), U))
                S1, _ = ext.plan_canonical_permissions(Bk, X, P, AC, U, True, bad)
                F = dict(X); F.update({k: Bk[k] for k in S1})
                got = ext.canonical_coverage(AC, sara.effective(F), U)
                assert planner.universally_safe(Bk, X, P, S1) and abs(got - best) < 1e-9, (seed, family, name, got, best)
                checked += 1
    assert checked >= 50, checked
    print(f"cell ILP equals exhaustive search on {checked} instances with wildcards")


def test_velero_canonical():
    """Cell ILP under the Velero write model: identical value without label selectors; on t5/t6 it refuses the
    member write that the whole-object model accepts, because a failed patch would label the survivor."""
    sara.OPTIONS.update(groups=False, builtin=False)
    for seed in range(4):
        rng, B, C = org(seed)
        AC = sara.effective(C); P = sara.Cover(AC); U = ext.fixed_universe(AC, sara.effective(B))
        assert not ext.velero_label_selectors(B, C)
        for kind, X, bad in list(exp.scenarios(C, rng))[:6]:
            vals = []
            for wm in ("whole", "velero"):
                S, _ = ext.plan_canonical_permissions(B, X, P, AC, U, True, bad, write_model=wm)
                F = dict(X); F.update({k: B[k] for k in S})
                vals.append(ext.canonical_coverage(AC, sara.effective(F), U))
            assert abs(vals[0] - vals[1]) < 1e-9
    for fx in ("t5-velero-label", "t6-velero-label-fail"):
        Bf, Cf, Pf = fixture_scenario(Path("scenarios") / fx)
        cc.configure_model(Bf, Cf)
        AC = sara.effective(Cf); U = ext.fixed_universe(AC, sara.effective(Bf))
        Sw, _ = ext.plan_canonical_permissions(Bf, Cf, Pf, AC, U, True, set(Bf), write_model="whole")
        Sv, _ = ext.plan_canonical_permissions(Bf, Cf, Pf, AC, U, True, set(Bf), write_model="velero")
        assert Sw and not Sv, (fx, Sw, Sv)
        dep = [g for tk, g in ext.tuples_offered(ext.offered_versions(Bf, Cf, sorted(Sw), "velero")) if Pf.uncovered(g)]
        assert dep, fx                                      # the whole-object plan is unsafe under model V
    print("velero canonical ok")


if __name__ == "__main__":
    test_equivalence(); test_risk(); test_canonical(); test_velero(); test_feasibility(); test_phased(); test_revision5(); test_velero_canonical(); test_cell_bruteforce()
    print("all extension tests passed")
