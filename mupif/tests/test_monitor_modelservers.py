"""
Tests of the model-server part of :mod:`mupif.monitor` and of ``mupif servers``: no server registered, servers that do
not answer or answer too late.
"""
import json
import threading
import time

import pytest
import Pyro5.api

import mupif as mp
from mupif.tests import testApp
from mupif.tests.test_modelserver import availablePort


@Pyro5.api.expose
class SlowServer:
    'Registered as a model server, but answers after 5 s.'
    def getApplicationSignature(self):
        time.sleep(5)
        return 'slow'


@pytest.fixture
def env(tmp_path, monkeypatch):
    'A nameserver, and a threaded daemon for servers; MUPIF_NS points to the nameserver.'
    nsBg = mp.pyroutil.runNameserverBg(nshost='127.0.0.1', nsport=availablePort(9700, 9799))
    monkeypatch.setenv('MUPIF_NS', f'{nsBg.host}:{nsBg.port}')
    daemon = mp.pyroutil.getDaemon(exclusive=True, serverType='thread')
    ns = mp.pyroutil.connectNameserver(nshost=nsBg.host, nsport=nsBg.port)
    yield dict(ns=ns, daemon=daemon, tmp=tmp_path)
    daemon.shutdown()
    nsBg.daemon.shutdown()


def test_noServers(env):
    'With no model server registered, the query gives an empty list (it raised: a thread pool of 0 workers).'
    assert mp.monitor.jobmanInfo(env['ns']) == []


def test_unavailableServersReported(env):
    'Servers which do not answer, or not in time, are reported as unavailable, with the reason; the others normally.'
    ns, daemon = env['ns'], env['daemon']
    live = mp.ModelServer(ns=ns, appName='monLive', workDir=str(env['tmp']), appClass=testApp.testApp, maxJobs=2)
    ns.register('monLive', daemon.register(live), metadata={'type:jobmanager'})
    ns.register('monGone', 'PYRO:gone@127.0.0.1:1', metadata={'type:jobmanager'})
    ns.register('monSlow', daemon.register(SlowServer()), metadata={'type:jobmanager'})
    try:
        t0 = time.time()
        info = {i.ns.name: i for i in mp.monitor.jobmanInfo(ns, timeout=1)}
        assert time.time() - t0 < 4
        assert set(info) == {'monLive', 'monGone', 'monSlow'}
        assert info['monLive'].available and info['monLive'].numJobs.max == 2
        for name in ('monGone', 'monSlow'):
            assert not info[name].available and not info[name].status and info[name].error.startswith('unreachable')
            assert info[name].numJobs.max == -1 and info[name].jobs == []
        # what the API serves (mupifDB jobmans-status2) is plain JSON
        json.dumps([i.model_dump(mode='json') for i in info.values()])
    finally:
        live.terminate(force=True)


def test_cliServers(env):
    '"mupif servers" works with no server and with one which does not answer (it crashed on None).'
    from typer.testing import CliRunner
    from mupif.cli import app
    res = CliRunner().invoke(app, ['servers'])
    assert res.exit_code == 0, res.output
    assert json.loads(res.output) == []
    env['ns'].register('monGone', 'PYRO:gone@127.0.0.1:1', metadata={'type:jobmanager'})
    res = CliRunner().invoke(app, ['servers'])
    assert res.exit_code == 0, res.output
    [gone] = json.loads(res.output)
    assert gone['ns']['name'] == 'monGone' and gone['available'] is False
