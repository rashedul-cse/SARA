"""Standalone, loopback-only Kubernetes test control plane. Uses no existing kubeconfig."""
import subprocess as sp,sys,os,tempfile,time,json,ssl,http.client,socket,contextlib
from pathlib import Path
from contextlib import contextmanager
@contextmanager
def control(binaries):
    binary=Path(binaries).resolve()
    procs=[]
    with tempfile.TemporaryDirectory(prefix="sara-") as tmp:
        base=Path(tmp)
        def command(*args):
            sp.run(args,cwd=tmp,check=True,stdout=sp.DEVNULL,stderr=sp.DEVNULL)
        def launch(name,*args):
            logfile=base/(name+'.log')
            with logfile.open('wb') as f:
                p=sp.Popen([str(binary/name),*args],stdout=f,stderr=sp.STDOUT,cwd=tmp,env={'HOME':tmp,'GOMAXPROCS':'2','PATH':os.environ['PATH']})
            procs.append((p,logfile))
        def alive():
            for p,f in procs:
                if p.poll() is not None:raise RuntimeError(f.read_text()[-1700:])
        def freeport():
            with socket.socket() as s:
                s.bind(('127.0.0.1',0));return s.getsockname()[1]
        ap,ep,peer,cp=[freeport() for i in range(4)]
        assert len({ap,ep,peer,cp})==4
        url='https://127.0.0.1:'
        etc=url+str(ep);other=url+str(peer)
        command('openssl','req','-nodes','-new','-x509','-newkey','rsa:2048','-days','1','-keyout','ca.key','-out','ca.crt','-subj','/CN=sara-local','-addext','basicConstraints=critical,CA:TRUE','-addext','keyUsage=critical,keyCertSign,cRLSign','-addext','subjectKeyIdentifier=hash')
        for name,subject in [('server','/CN=localhost'),('admin','/CN=sara-local-admin/O=system:masters')]:
            command('openssl','req','-new','-nodes','-newkey','rsa:2048','-keyout',name+'.key','-out',name+'.csr','-subj',subject)
            (base/'ext').write_text('subjectAltName=IP:127.0.0.1,DNS:localhost\nextendedKeyUsage=serverAuth,clientAuth\nkeyUsage=critical,digitalSignature,keyEncipherment\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid\n')
            command('openssl','x509','-req','-in',name+'.csr','-CA','ca.crt','-CAkey','ca.key','-CAcreateserial','-out',name+'.crt','-days','1','-extfile','ext')
        command('openssl','genrsa','-out','sa.key','2048')
        command('openssl','rsa','-in','sa.key','-pubout','-out','sa.pub')
        ctx=ssl.create_default_context(cafile=str(base/'ca.crt'))
        ctx.load_cert_chain(str(base/'admin.crt'),str(base/'admin.key'))
        def connect():
            """A client on its own connection. call.connect() opens another one (used by probe threads)."""
            conn=http.client.HTTPSConnection('127.0.0.1',ap,context=ctx,timeout=10)
            def call(verb,path,data=None,mime='application/json',codes=(200,201)):
                start=time.perf_counter()
                conn.request(verb,path,None if data is None else json.dumps(data),{'Content-Type':mime})
                r=conn.getresponse();s=r.read()
                elapsed=(time.perf_counter()-start)*1000
                if r.status not in codes:raise RuntimeError((path,r.status,s[:450]))
                return r.status,json.loads(s) if s.startswith(b'{') else s.decode(),elapsed
            call.conn=conn;call.connect=connect
            return call
        call=connect();conn=call.conn
        try:
            launch('etcd','--name=local','--data-dir=data','--listen-client-urls='+etc,'--advertise-client-urls='+etc,'--initial-cluster=local='+other,'--listen-peer-urls='+other,'--initial-advertise-peer-urls='+other,'--cert-file=server.crt','--key-file=server.key','--trusted-ca-file=ca.crt','--client-cert-auth','--peer-cert-file=server.crt','--peer-key-file=server.key','--peer-trusted-ca-file=ca.crt','--peer-client-cert-auth')
            time.sleep(1);alive()
            launch('kube-apiserver','--bind-address=127.0.0.1','--advertise-address=127.0.0.1',f'--secure-port={ap}','--tls-cert-file=server.crt','--tls-private-key-file=server.key','--client-ca-file=ca.crt','--etcd-servers='+etc,'--etcd-cafile=ca.crt','--etcd-certfile=admin.crt','--etcd-keyfile=admin.key','--service-cluster-ip-range=10.240.0.0/24','--service-account-key-file=sa.pub','--service-account-signing-key-file=sa.key','--service-account-issuer=https://kubernetes.default.svc','--authorization-mode=RBAC','--anonymous-auth=false','--cert-dir='+tmp)
            for _ in range(120):
                alive()
                try:
                    if call('GET','/readyz',codes=(200,500,503))[0]==200:break
                except (OSError,http.client.HTTPException):conn.close()
                time.sleep(.25)
            else:raise RuntimeError('API readiness timeout')
            (base/'local.json').write_text(json.dumps(dict(apiVersion='v1',kind='Config',clusters=[dict(name='local',cluster={'server':url+str(ap),'certificate-authority':tmp+'/ca.crt'})],users=[dict(name='local',user={'client-certificate':tmp+'/admin.crt','client-key':tmp+'/admin.key'})],contexts=[dict(name='local',context={'cluster':'local','user':'local'})],**{'current-context':'local'})))
            launch('kube-controller-manager','--controllers=clusterrole-aggregation-controller','--leader-elect=false','--kubeconfig=local.json','--authentication-kubeconfig=local.json','--authorization-kubeconfig=local.json','--bind-address=127.0.0.1',f'--secure-port={cp}','--cert-dir='+tmp+'/ctrl')
            time.sleep(3);alive()
            yield call
            alive()
        except Exception:
            for p,f in procs: print(f.name,f.read_text()[-640:],file=sys.stderr)
            raise
        finally:
            conn.close()
            for p,f in reversed(procs):
                if p.poll() is None:p.terminate()
                try:p.wait(timeout=4)
                except sp.TimeoutExpired:p.kill();p.wait()
if __name__=='__main__':
    with control(sys.argv[1]) as api:print(api('GET','/version'))
