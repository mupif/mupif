"""
Tests of the life cycle of servers run by :func:`mupif.pyroutil.runServer`: removal from the nameserver on SIGTERM
(all servers of a process), cleanup when the registration fails, servers started outside the main thread, and the
background nameserver (:func:`mupif.pyroutil.runNameserverBg`).
"""
import os
import signal
import subprocess
import sys
import threading
import time

import pytest
import Pyro5.api
import Pyro5.errors

import mupif as mp
from mupif.tests.test_modelserver import availablePort


@pytest.fixture(scope='module')
def nameserver():
    'A nameserver in a thread of this process (runNameserverBg); return (host, port).'
    nsBg = mp.pyroutil.runNameserverBg(nshost='127.0.0.1', nsport=availablePort(9400, 9499))
    yield nsBg
    nsBg.daemon.shutdown()


@Pyro5.api.expose
class Server:
    'A minimal server object.'
    def getApplicationSignature(self): return 'lifecycle'
    def registerPyro(self, **kw): self.registered = kw


def test_runNameserverBg(nameserver):
    'The background nameserver gives its thread (it gave None) and an int port, and does not rename the calling thread.'
    assert isinstance(nameserver.port, int)
    assert nameserver.thread.is_alive() and nameserver.thread is not threading.current_thread()
    assert threading.current_thread().name != 'mupif-nameserver'
    with Pyro5.api.Proxy(f'PYRO:Pyro.NameServer@{nameserver.host}:{nameserver.port}') as ns:
        assert 'Pyro.NameServer' in ns.list()


SCRIPT = r'''
import sys, time, Pyro5.api, mupif as mp
@Pyro5.api.expose
class S:
    def getApplicationSignature(self): return 'x'
    def registerPyro(self, **kw): pass
ns = mp.pyroutil.connectNameserver(nshost=sys.argv[1], nsport=int(sys.argv[2]))
for name in sys.argv[3:]:
    mp.pyroutil.runServer(appName=name, app=S(), ns=ns)
print('ready', flush=True)
time.sleep(60)
'''


@pytest.mark.skipif(sys.platform.startswith('win'), reason='SIGTERM')
def test_allServersRemovedOnSigterm(nameserver):
    'SIGTERM removes every server of the process from the nameserver (each server replaced the handler of the previous one, so only the last was removed).'
    names = ['lifecycle-a', 'lifecycle-b', 'lifecycle-c']
    p = subprocess.Popen([sys.executable, '-c', SCRIPT, nameserver.host, str(nameserver.port), *names], stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline().strip() == 'ready'
        with Pyro5.api.Proxy(f'PYRO:Pyro.NameServer@{nameserver.host}:{nameserver.port}') as ns:
            assert set(names) <= set(ns.list())
            p.send_signal(signal.SIGTERM)
            assert p.wait(20) == -signal.SIGTERM
            assert not set(names) & set(ns.list())
    finally:
        if p.poll() is None:
            p.kill()


class FailingNameserver:
    'Stands for a nameserver proxy whose register fails.'
    def __init__(self, ns): self.ns = ns
    def __getattr__(self, name): return getattr(self.ns, name)
    def register(self, *args, **kw): raise Pyro5.errors.NamingError('registration refused')


def exclusiveDaemonThreads():
    return {t for t in threading.enumerate() if t.name.startswith('pyro-daemon-exclusive:')}


def test_failedRegistrationShutsDaemonDown(nameserver):
    'A server whose registration fails does not leave its daemon running (its thread kept the process alive).'
    before = exclusiveDaemonThreads()
    ns = mp.pyroutil.connectNameserver(nshost=nameserver.host, nsport=nameserver.port)
    with pytest.raises(Pyro5.errors.NamingError):
        mp.pyroutil.runServer(appName='lifecycle-fail', app=Server(), ns=FailingNameserver(ns))
    for t in exclusiveDaemonThreads() - before:
        t.join(5)
    assert exclusiveDaemonThreads() - before == set()


def test_serverOutsideMainThread(nameserver, monkeypatch):
    'A server can be started from another thread (signal.signal raised ValueError there); it is removed at exit.'
    monkeypatch.setattr(mp.pyroutil, '_sigtermInstalled', False)
    ns = mp.pyroutil.connectNameserver(nshost=nameserver.host, nsport=nameserver.port)
    srv, errors = Server(), []

    def start():
        try:
            threadNs = Pyro5.api.Proxy(ns._pyroUri)  # a proxy is used by one thread
            mp.pyroutil.runServer(appName='lifecycle-thread', app=srv, ns=threadNs, daemon=mp.pyroutil.getDaemon(proxy=threadNs))
        except Exception as e:
            errors.append(e)
    th = threading.Thread(target=start)
    th.start()
    th.join(20)
    assert errors == [] and 'lifecycle-thread' in ns.list()
    assert not mp.pyroutil._sigtermInstalled
    # what runs at exit removes it, once
    mp.pyroutil._runServerCleanups()
    assert 'lifecycle-thread' not in ns.list()
    assert srv._nsWatchStop.is_set()
