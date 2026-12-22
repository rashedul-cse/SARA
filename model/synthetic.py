
import random, copy, sara
RES=["pods","configmaps","deployments","services","secrets","invoices","reports","jobs","ingresses","pvcs"]
VERBS_R=["get","list","watch"]; VERBS_W=["create","update","delete"]
def seal(o): o=dict(o); o.pop("sig",None); o["sig"]=sara._t(o); return o
def role(kind, ns, name, rules, labels=None, agg=None):
    return seal({"kind":kind,"ns":ns,"name":name,"labels":labels or {},"rules":rules,"agg":agg})
def binding(kind, ns, name, rref, subjects):
    return seal({"kind":kind,"ns":ns,"name":name,"labels":{},"roleRef":rref,"subjects":[{"kind":"User","name":u} for u in sorted(subjects)]})
def rand_rules(rng):
    res=rng.sample(RES, rng.randint(1,3)); verbs=VERBS_R+(VERBS_W if rng.random()<0.4 else [])
    return [{"apiGroups":[""],"resources":res,"verbs":verbs}]
def init_org(rng, n_ns=6, roles_per_ns=4, n_users=40):
    X={}; users=[f"u{i:02d}" for i in range(n_users)]
    team={u:f"team{rng.randrange(n_ns)}" for u in users}
    for t in range(n_ns):
        ns=f"team{t}"; members=[u for u in users if team[u]==ns]
        for r in range(roles_per_ns):
            nm=f"{ns}-role{r}"
            X[("Role",ns,nm)]=role("Role",ns,nm,rand_rules(rng))
            X[("RoleBinding",ns,nm)]=binding("RoleBinding",ns,nm,("Role",nm),rng.sample(members,min(len(members),rng.randint(1,4))) if members else [])
    X[("ClusterRole","","platform-view")]=role("ClusterRole","","platform-view",[],agg=[{"matchLabels":{"aggregate-to-platform-view":"true"}}])
    for m in range(3):
        X[("ClusterRole","",f"view-ext{m}")]=role("ClusterRole","",f"view-ext{m}",rand_rules(rng),labels={"aggregate-to-platform-view":"true"} if rng.random()<0.6 else {})
    X[("ClusterRoleBinding","","platform-view")]=binding("ClusterRoleBinding","","platform-view",("ClusterRole","platform-view"),rng.sample(users,5))
    return X, users, team
MIXES={'base':(0.30,0.55,0.75,0.85,0.92),'low_subject':(0.05,0.10,0.70,0.80,0.90),'high_subject':(0.45,0.80,0.88,0.94,0.97)}
def churn_step(X, rng, users, team, mix='base'):
    c1,c2,c3,c4,c5=MIXES[mix]
    ev=rng.random(); bkeys=[k for k in X if k[0].endswith("Binding")]; rkeys=[k for k in X if k[0]=="Role"]
    if ev<c1:
        k=rng.choice(bkeys); o=X[k]; subs={s["name"] for s in o["subjects"]}; subs.add(rng.choice(users)); X[k]=binding(o["kind"],o["ns"],o["name"],o["roleRef"],subs)
    elif ev<c2:
        k=rng.choice(bkeys); o=X[k]; subs={s["name"] for s in o["subjects"]}
        if subs: subs.discard(rng.choice(sorted(subs))); X[k]=binding(o["kind"],o["ns"],o["name"],o["roleRef"],subs)
    elif ev<c3:
        k=rng.choice(rkeys); o=X[k]; X[k]=role(o["kind"],o["ns"],o["name"],rand_rules(rng))
    elif ev<c4:
        k=rng.choice(rkeys); o=X[k]; X[k]=role(o["kind"],o["ns"],o["name"],rand_rules(rng))
        bk=("RoleBinding",o["ns"],o["name"])
        if bk in X: X[bk]=binding("RoleBinding",o["ns"],o["name"],("Role",o["name"]),rng.sample(users,rng.randint(1,3)))
    elif ev<c5:
        k=rng.choice([b for b in bkeys if b[0]=="RoleBinding"]); o=X[k]
        others=[r for r in rkeys if r[1]==o["ns"]]; nr=rng.choice(others)[2]
        X[k]=binding("RoleBinding",o["ns"],o["name"],("Role",nr),[s["name"] for s in o["subjects"]])
    else:
        m=f"view-ext{rng.randrange(3)}"; o=X[("ClusterRole","",m)]
        lab={} if o["labels"] else {"aggregate-to-platform-view":"true"}
        X[("ClusterRole","",m)]=role("ClusterRole","",m,o["rules"] if rng.random()<0.5 else rand_rules(rng),labels=lab)
