"""Fetch GitHub archives at the published commits and render only the listed overlays.
Run from this folder. Supply the path of kustomize v4.5.7 as the first argument. If a second argument names a
local clone of https://github.com/operate-first/apps, the commit archives are made with git archive instead of
being downloaded (same tree contents)."""
import csv, sys, subprocess, tarfile, tempfile, yaml, hashlib, collections
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
trees=Path('../trees'); trees.mkdir(exist_ok=True)
out=Path('../rendered'); out.mkdir(exist_ok=True)
grouped=collections.defaultdict(list)
for r in csv.DictReader(open('build_manifest.csv')):
    grouped[r['commit']].append(r)
def fetch(commit):
    p=trees/(commit+'.tar.gz')
    if not p.exists() and len(sys.argv)>2:
        with open(str(p)+'.partial','wb') as fh:
            subprocess.run(['git','-C',sys.argv[2],'archive','--format=tar.gz','--prefix=apps-'+commit+'/',commit],check=True,stdout=fh)
        Path(str(p)+'.partial').rename(p)
    if not p.exists():
        subprocess.run(['curl','--retry','2','--max-time','125','-fsSL','https://codeload.github.com/operate-first/apps/tar.gz/'+commit,'-o',str(p)+'.partial'],check=True)
        Path(str(p)+'.partial').rename(p)
    return p
def render(c):
    p=fetch(c)
    with tempfile.TemporaryDirectory() as tmp:
        with tarfile.open(p) as ar: ar.extractall(tmp,filter='data')
        root=Path(tmp)/('apps-'+c)
        drop=0
        for f in root.rglob('kustomization.y*ml'):
            if not f.is_file():continue
            try:d=yaml.load(f.read_text(),Loader=yaml.CSafeLoader)
            except (yaml.YAMLError,UnicodeError):continue
            if isinstance(d,dict) and 'generators' in d:
                del d['generators'];drop+=1;f.write_text(yaml.safe_dump(d,sort_keys=False))
        rows=[]
        for r in grouped[c]:
            dest=out/r['month'];dest.mkdir(exist_ok=True)
            overlay=root/r['overlay']
            a=subprocess.run([sys.argv[1],'build',str(overlay)],capture_output=True,timeout=180)
            assert a.returncode==0,a.stderr[-700:]
            docs=[d for d in yaml.load_all(a.stdout,Loader=yaml.CSafeLoader) if d and d.get('kind') in ['Role','RoleBinding','ClusterRole','ClusterRoleBinding','Group']]
            import json
            raw=json.dumps(docs,sort_keys=True).encode()
            (dest/(r['cluster']+'.json')).write_bytes(raw)
            rows.append([r['month'],r['cluster'],c,drop,r['generators_dropped'],len(docs),hashlib.sha256(raw).hexdigest()])
        print(c[:9],len(rows),'ok',flush=True)
        return rows
with ThreadPoolExecutor(max_workers=4) as ex:
    fs=[ex.submit(render,c) for c in grouped]
    with open('rebuild_log.csv','w') as f:
        w=csv.writer(f);w.writerow('month cluster commit dropped expected_dropped objects sha256'.split())
        for fut in fs:
            try:w.writerows(fut.result())
            except Exception as e:print('ERROR',e,flush=True)
