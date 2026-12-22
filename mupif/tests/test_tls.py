"""
Tests of Pyro TLS (:func:`mupif.pyroutil.configureTLS`, ``MUPIF_SSL_*``): a nameserver and servers which accept only
peers with a certificate of the deployment's CA, the host name check, and the configuration from the environment.

The configuration is global to a process, so the nameserver, servers and clients run in processes of their own.
"""
import os
import subprocess
import sys
import time

import pytest
import Pyro5.api

import mupif as mp
from mupif import tlscerts
from mupif.tests import testApp
from mupif.tests.test_modelserver import availablePort


@Pyro5.api.expose
class TlsApp(testApp.testApp):
    'A model reporting the TLS configuration of its job.'
    def getTlsEnvironment(self): return mp.pyroutil.tlsEnvironment()


@pytest.fixture(scope='module')
def pki(tmp_path_factory):
    'A CA with certificates: server, other (both 127.0.0.1), elsewhere (10.9.9.9), client (no host); foreign: of another CA.'
    d = tmp_path_factory.mktemp('pki')
    tlscerts.makeCA(d)
    certs = {name: tlscerts.issue(d, name, hosts) for name, hosts in
             (('server', ['127.0.0.1']), ('other', ['127.0.0.1']), ('elsewhere', ['10.9.9.9']), ('client', []))}
    o = tmp_path_factory.mktemp('otherca')
    tlscerts.makeCA(o)
    certs['foreign'] = tlscerts.issue(o, 'foreign', ['127.0.0.1'])
    certs['ca'] = d/'ca.crt'
    return certs


def tlsEnv(pki, name, **extra):
    'The environment of a process with the certificate *name* (None: TLS off).'
    env = {k: v for k, v in os.environ.items() if not k.startswith(('MUPIF_SSL_', 'PYRO_SSL'))}
    if name is not None:
        cert, key = pki[name]
        env.update(MUPIF_SSL_CERT=str(cert), MUPIF_SSL_KEY=str(key), MUPIF_SSL_CA=str(pki['ca']))
    env.update(extra)
    return env


NAMESERVER = r'''
import sys, time, Pyro5, mupif as mp
if len(sys.argv) > 2:
    Pyro5.config.SERVERTYPE = sys.argv[2]
ns = mp.pyroutil.runNameserverBg(nshost='127.0.0.1', nsport=int(sys.argv[1]))
print('ready', flush=True)
time.sleep(120)
'''

ECHO_SERVER = r'''
import sys, time, Pyro5.api, mupif as mp
@Pyro5.api.expose
class Echo:
    def getApplicationSignature(self): return 'echo'
    def registerPyro(self, **kw): pass
    def echo(self, x): return x
ns = mp.pyroutil.connectNameserver(nshost='127.0.0.1', nsport=int(sys.argv[1]))
mp.pyroutil.runServer(appName='tls-echo', app=Echo(), ns=ns)
print('ready', flush=True)
time.sleep(120)
'''

CLIENT = r'''
import sys, Pyro5.api, Pyro5.errors, mupif as mp
try:
    with Pyro5.api.Proxy(f'PYRO:Pyro.NameServer@127.0.0.1:{sys.argv[1]}') as ns:
        names = ns.list()
        if len(sys.argv) > 2:
            with Pyro5.api.Proxy(names[sys.argv[2]]) as p:
                print('result', p.echo('hello'))
        else:
            print('result', sorted(names))
except Exception as e:
    print('error', f'ssl={Pyro5.config.SSL}', type(e).__name__, e)
'''


class Running:
    'Background processes of a test, killed at its end.'
    def __init__(self): self.procs = []

    def start(self, code, env, *args):
        p = subprocess.Popen([sys.executable, '-c', code, *map(str, args)], env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, encoding='utf-8')
        self.procs.append(p)
        line = p.stdout.readline()
        if line.strip() != 'ready':
            p.kill()
            raise AssertionError(f'process did not start: {line}{p.stdout.read()}')
        return p

    def stop(self):
        for p in self.procs:
            p.kill()
            p.wait(10)
            p.stdout.close()


@pytest.fixture
def running():
    r = Running()
    yield r
    r.stop()


def client(env, *args, timeout=60):
    'Run CLIENT; return its last output line.'
    out = subprocess.run([sys.executable, '-c', CLIENT, *map(str, args)], env=env, capture_output=True, text=True,
                         encoding='utf-8', timeout=timeout).stdout
    return out.strip().splitlines()[-1]


def test_tls_nameserver_and_server(pki, running):
    'A nameserver and a server with TLS: a client with a certificate of the CA lists the nameserver and calls the server.'
    port = availablePort(9500, 9599)
    running.start(NAMESERVER, tlsEnv(pki, 'server'), port)
    running.start(ECHO_SERVER, tlsEnv(pki, 'other'), port)
    assert client(tlsEnv(pki, 'client'), port, 'tls-echo') == 'result hello'


@pytest.mark.parametrize('who', ['plain', 'no client certificate', 'foreign'])
def test_tls_peers_refused(pki, running, who):
    'A client without TLS, with TLS but without a client certificate, or with a certificate of another CA is refused.'
    port = availablePort(9500, 9599)
    running.start(NAMESERVER, tlsEnv(pki, 'server'), port)
    env = {'plain': tlsEnv(pki, None),
           'no client certificate': tlsEnv(pki, None, PYRO_SSL='1', PYRO_SSL_CACERTS=str(pki['ca'])),
           'foreign': tlsEnv(pki, 'foreign')}[who]
    out = client(env, port)
    assert out.startswith('error'), out
    # the client without a certificate really tried TLS (Pyro's own PYRO_SSL settings, which importing mupif used to
    # switch off: it then connected without TLS)
    assert ('ssl=True' in out) == (who != 'plain'), out
    # the nameserver keeps serving
    assert client(tlsEnv(pki, 'client'), port).startswith('result')


def test_tls_server_of_another_ca_refused(pki, running):
    'A client does not talk to a nameserver whose certificate comes from another CA.'
    port = availablePort(9500, 9599)
    running.start(NAMESERVER, tlsEnv(pki, 'foreign'), port)
    assert client(tlsEnv(pki, 'client'), port).startswith('error')


def test_tls_hostname(pki, running):
    'The server certificate must name the address connected to, unless MUPIF_SSL_CHECK_HOSTNAME=0.'
    port = availablePort(9500, 9599)
    running.start(NAMESERVER, tlsEnv(pki, 'elsewhere'), port)
    out = client(tlsEnv(pki, 'client'), port)
    assert out.startswith('error') and 'CERTIFICATE_VERIFY_FAILED' in out, out
    assert client(tlsEnv(pki, 'client', MUPIF_SSL_CHECK_HOSTNAME='0'), port).startswith('result')


def test_tls_silent_connection_blocks_nobody(pki, running):
    '''
    A connection which sends nothing (no certificate needed) does not hold up other clients of a thread server (the
    TLS handshake was done in accept(), in the one accepting thread).

    A multiplex server is held up by it with or without TLS: it reads Pyro's handshake message right after accepting.
    '''
    import socket
    port = availablePort(9500, 9599)
    running.start(NAMESERVER, tlsEnv(pki, 'server'), port, 'thread')
    with socket.create_connection(('127.0.0.1', port)):
        t0 = time.time()
        assert client(tlsEnv(pki, 'client'), port, timeout=30).startswith('result')
        # the client process itself takes a few seconds (importing mupif); blocked, it took as long as the silent connection
        assert time.time() - t0 < 15


CONNECT_BY_NAME = r'''
import sys, mupif as mp
try:
    ns = mp.pyroutil.connectNameserver(nshost='localhost', nsport=int(sys.argv[1]))
    print('result', sorted(ns.list()))
except Exception as e:
    print('error', type(e).__name__, e)
'''


def test_tls_nameserver_certificate_by_name(pki, running, tmp_path):
    'A nameserver whose certificate names it by DNS name only is reached by that name (connectNameserver used the address).'
    import Pyro5.socketutil
    # where Pyro connects for "localhost" (::1 or 127.0.0.1, depending on the system)
    addr = str(Pyro5.socketutil.get_ip_address('localhost'))
    cert, key = tlscerts.issue(pki['ca'].parent, f'byname-{tmp_path.name}', ['localhost'])
    import socket
    with socket.socket(socket.AF_INET6 if ':' in addr else socket.AF_INET) as s:
        s.bind((addr, 0))
        port = s.getsockname()[1]
    env = tlsEnv(pki, None, MUPIF_SSL_CERT=str(cert), MUPIF_SSL_KEY=str(key), MUPIF_SSL_CA=str(pki['ca']))
    running.start(NAMESERVER.replace("nshost='127.0.0.1'", f"nshost={addr!r}"), env, port)
    out = subprocess.run([sys.executable, '-c', CONNECT_BY_NAME, str(port)], env=tlsEnv(pki, 'client'), capture_output=True,
                         text=True, encoding='utf-8', timeout=60).stdout.strip().splitlines()[-1]
    assert out.startswith('result'), out


def test_tls_contexts_trust_the_ca_only(pki):
    'The contexts trust the deployment CA only (Pyro\'s own also load the system CAs) and require the peer certificate.'
    import ssl
    cert, key = pki['server']
    server, client = mp.pyroutil.tlsContexts(mp.pyroutil.TLSConfig(cert=str(cert), key=str(key), ca=str(pki['ca'])))
    for ctx in server, client:
        assert [dict(x[0] for x in c['subject'])['commonName'] for c in ctx.get_ca_certs()] == ['MuPIF deployment CA']
        assert ctx.verify_mode == ssl.CERT_REQUIRED
        assert ctx.minimum_version >= ssl.TLSVersion.TLSv1_2
    assert client.check_hostname


CONFIG = 'import Pyro5, mupif as mp; print(Pyro5.config.SSL, mp.pyroutil.tlsEnvironment())'


def test_tls_off_leaves_pyro_settings(pki):
    'Without MUPIF_SSL_*, importing mupif leaves Pyro\'s own PYRO_SSL* settings in effect (it switched them off).'
    env = tlsEnv(pki, None, PYRO_SSL='1', PYRO_SSL_CACERTS=str(pki['ca']))
    res = subprocess.run([sys.executable, '-c', CONFIG], env=env, capture_output=True, text=True, encoding='utf-8', timeout=60)
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip().splitlines()[-1] == 'True {}'


def test_tls_from_environment(pki):
    'When mupif is imported, MUPIF_SSL_* turn TLS on; nothing set leaves it off.'
    def run(env):
        return subprocess.run([sys.executable, '-c', CONFIG], env=env, capture_output=True, text=True, encoding='utf-8', timeout=60)
    res = run(tlsEnv(pki, None))
    assert res.returncode == 0 and res.stdout.strip().splitlines()[-1] == 'False {}'
    res = run(tlsEnv(pki, 'server', MUPIF_SSL_CHECK_HOSTNAME='no'))
    assert res.returncode == 0, res.stderr
    line = res.stdout.strip().splitlines()[-1]
    assert line.startswith('True') and "'MUPIF_SSL_CHECK_HOSTNAME': '0'" in line and 'server.key' in line


@pytest.mark.parametrize('env,message', [
    (dict(MUPIF_SSL_CERT='server'), 'needs both'),
    (dict(MUPIF_SSL_CA='ca'), 'needs both'),
    (dict(MUPIF_SSL_KEY='server.key'), 'MUPIF_SSL_KEY is set'),
    (dict(MUPIF_SSL_CERT='server', MUPIF_SSL_KEY='server.key', MUPIF_SSL_CA='missing.crt'), '.missing not found'),
    (dict(MUPIF_SSL_CERT='server', MUPIF_SSL_CA='ca'), 'key (in the certificate file) not usable'),
    (dict(MUPIF_SSL_CERT='server', MUPIF_SSL_KEY='other.key', MUPIF_SSL_CA='ca'), 'does not belong'),
    (dict(MUPIF_SSL_CERT='server', MUPIF_SSL_KEY='server.key', MUPIF_SSL_CA='server.key'), 'CA certificate'),
    (dict(MUPIF_SSL_CERT='server', MUPIF_SSL_CA='ca', MUPIF_SSL_CHECK_HOSTNAME='maybe'), 'must be 0 or 1'),
])
def test_tls_configuration_errors(pki, env, message):
    'An incomplete or unusable configuration is an error naming the variables (TLS is not silently left off).'
    files = {'server': str(pki['server'][0]), 'ca': str(pki['ca']), 'server.key': str(pki['server'][1]),
             'other.key': str(pki['other'][1]), 'missing.crt': str(pki['ca']) + '.missing'}
    env = {k: files.get(v, v) for k, v in env.items()}
    before = mp.pyroutil.tlsConfig()
    with pytest.raises(RuntimeError, match='MUPIF_SSL_CERT') as e:
        mp.pyroutil.configureTLSFromEnvironment(env)
    assert message in str(e.value) or message in str(e.value.__cause__)
    assert mp.pyroutil.tlsConfig() is before


JOB = r'''
import os, sys, tempfile, Pyro5.api, mupif as mp
from mupif.tests.test_tls import TlsApp
port, cert, key, ca = sys.argv[1:5]
# configured in code: the job gets the configuration from the server, not from the server's environment
assert not any(k.startswith('MUPIF_SSL_') for k in os.environ)
mp.pyroutil.configureTLS(cert, key, ca)
nsBg = mp.pyroutil.runNameserverBg(nshost='127.0.0.1', nsport=int(port))
ns = mp.pyroutil.connectNameserver(nshost='127.0.0.1', nsport=nsBg.port)
with tempfile.TemporaryDirectory() as tmp:
    srv = mp.ModelServer(ns=ns, appName='tls-app', workDir=tmp, appClass=TlsApp, maxJobs=1)
    try:
        ret, jobID, _ = srv.allocateJob(user='user')
        (st,) = srv.getStatus()
        with Pyro5.api.Proxy(st.uri) as model:
            # the job's TLS configuration, seen by the job itself
            print('result', model.getApplicationSignature(), sorted(model.getTlsEnvironment()))
            model.terminate()
        srv.terminateJob(jobID)
    finally:
        srv.terminate()
'''


@pytest.mark.skipif(sys.platform.startswith('win'), reason='as test_modelserver: jobs fail under Windows (cause unknown)')
def test_tls_job_inherits_configuration(pki):
    'A model server with TLS (configured in code) starts a job which registers in the nameserver and is called over TLS.'
    cert, key = pki['server']
    env = tlsEnv(pki, None)
    res = subprocess.run([sys.executable, '-c', JOB, str(availablePort(9500, 9599)), str(cert), str(key), str(pki['ca'])],
                         env=env, capture_output=True, text=True, encoding='utf-8', timeout=120)
    assert res.returncode == 0, res.stdout + res.stderr
    out = res.stdout.strip().splitlines()[-1]
    assert out.startswith('result') and "['MUPIF_SSL_CA', 'MUPIF_SSL_CERT', 'MUPIF_SSL_CHECK_HOSTNAME', 'MUPIF_SSL_KEY']" in out, out


@pytest.fixture
def tlsOn(pki):
    'TLS configured in this process with the "server" certificate; the previous configuration restored afterwards.'
    prev = mp.pyroutil.tlsConfig()
    cert, key = pki['server']
    cfg = mp.pyroutil.configureTLS(str(cert), str(key), str(pki['ca']))
    yield cfg
    if prev is None:
        mp.pyroutil.configureTLS(None)
    else:
        mp.pyroutil.configureTLS(prev.cert, prev.key, prev.ca, prev.checkHostname)


@pytest.mark.skipif(sys.platform.startswith('win'), reason='Apptainer runs on Linux only (and "C:" cannot be bound)')
def test_tls_files_bound_into_container(tmp_path, tlsOn):
    'An Apptainer job gets the certificate files its MUPIF_SSL_* variables name, read-only at the same paths.'
    from mupif.launcher import ApptainerLauncher
    la = ApptainerLauncher(tmp_path, image='docker://r/m@sha256:' + 'a' * 64, apptainer='/usr/bin/apptainer')
    cmd = la.command(['-c', 'pass'], workDir=str(tmp_path))
    binds = [cmd[i + 1] for i, a in enumerate(cmd) if a == '--bind']
    for f in (tlsOn.cert, tlsOn.key, tlsOn.ca):
        assert f'{f}:{f}:ro' in binds
    inside = {k[len('APPTAINERENV_'):]: v for k, v in la.env(tlsOn.environment()).items() if k.startswith('APPTAINERENV_')}
    assert {k: v for k, v in inside.items() if k.startswith('MUPIF_SSL_')} == tlsOn.environment()
    mp.pyroutil.configureTLS(None)
    assert not any(a.endswith('.crt:ro') for a in la.command(['-c', 'pass'], workDir=str(tmp_path)))


def test_ns_serve(pki):
    'mupif-cli ns serve: a nameserver with the MUPIF_SSL_* configuration (pyro5-ns knows PYRO_SSL* only), served by threads.'
    from mupif.tests.test_modelserver import waitPort
    port = availablePort(9500, 9599)
    p = subprocess.Popen([sys.executable, '-m', 'mupif.cli', 'ns', 'serve', '--host', '127.0.0.1', '--port', str(port)],
                         env=tlsEnv(pki, 'server'), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8')
    try:
        assert 'TLS on' in p.stdout.readline()
        waitPort(('127.0.0.1', port), timeout=30)
        assert client(tlsEnv(pki, 'client'), port).startswith('result')
        assert client(tlsEnv(pki, None), port).startswith('error')
    finally:
        p.kill()
        p.wait(10)
        p.stdout.close()


MANY_CLIENTS = r'''
import sys, Pyro5.api, mupif
proxies = []
try:
    for i in range(int(sys.argv[2])):
        p = Pyro5.api.Proxy(f'PYRO:Pyro.NameServer@127.0.0.1:{sys.argv[1]}')
        p.ping()
        proxies.append(p)
    print('result', len(proxies))
except Exception as e:
    print('error', len(proxies), type(e).__name__, e)
'''


@pytest.mark.parametrize('threads,ok', [(None, True), ('20', False)])
def test_ns_serve_many_connections(threads, ok):
    'mupif-cli ns serve keeps 100 connections open at once (Pyro\'s default pool of 80 threads refused the 81st); --threads limits it.'
    from mupif.tests.test_modelserver import waitPort
    port = availablePort(9500, 9599)
    env = {k: v for k, v in os.environ.items() if not k.startswith(('MUPIF_SSL_', 'PYRO_'))}
    p = subprocess.Popen([sys.executable, '-m', 'mupif.cli', 'ns', 'serve', '--host', '127.0.0.1', '--port', str(port)]
                         + (['--threads', threads] if threads else []),
                         env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        waitPort(('127.0.0.1', port), timeout=30)
        out = subprocess.run([sys.executable, '-c', MANY_CLIENTS, str(port), '100'], env=env, capture_output=True,
                             text=True, encoding='utf-8', timeout=120).stdout.strip().splitlines()[-1]
        if ok:
            assert out == 'result 100', out
        else:
            assert out.startswith('error 20 ') and 'free worker' in out, out
    finally:
        p.kill()
        p.wait(10)


def test_ns_subcommands_do_not_list(monkeypatch):
    '"mupif-cli ns" lists the nameserver; "ns serve" does not (the group callback was the list command, run before any subcommand).'
    from typer.testing import CliRunner
    import mupif.monitor
    from mupif.cli import app
    calls = []
    monkeypatch.setattr(mupif.monitor, 'nsInfo', lambda: calls.append(1) or {})
    assert CliRunner().invoke(app, ['ns']).exit_code == 0 and calls == [1]
    assert CliRunner().invoke(app, ['ns', 'serve', '--help']).exit_code == 0 and calls == [1]


def test_deprecated_alias_only(pki):
    'connectNameServer (the old name) warns; _keepNameForTLS, added before it, does not (it took its decorator).'
    import warnings
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter('always')
        mp.pyroutil._keepNameForTLS('localhost', '127.0.0.1')
        assert not [x for x in w if issubclass(x.category, DeprecationWarning)]
        with pytest.raises(Exception):
            mp.pyroutil.connectNameServer(nshost='127.0.0.1', nsport=availablePort(9500, 9599), timeOut=0.5)
        assert [x for x in w if 'renamed to connectNameserver' in str(x.message)]
