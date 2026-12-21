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

import mupif as mp
from mupif import tlscerts
from mupif.tests.test_modelserver import availablePort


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
import sys, time, mupif as mp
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
    print('error', type(e).__name__, e)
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


def client(env, *args, timeout=30):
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

