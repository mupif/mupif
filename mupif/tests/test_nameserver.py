'''
Tests of :func:`mupif.pyroutil.connectNameserver`: connecting to a nameserver given by a host name.
'''
import multiprocessing
import socket
import sys

import pytest
import Pyro5.nameserver

import mupif as mp
from mupif.tests.test_modelserver import availablePort, waitPort

pytestmark = pytest.mark.skipif(sys.platform.startswith('win'),
                                reason='as test_modelserver: fails under Windows (cause unknown)')

#: host name resolved by :func:`dualStackHost` to ::1 first and 127.0.0.1 second, like "localhost" on many systems
DUAL_STACK_HOST = 'mupif-test-dualstack'


@pytest.fixture(scope='module')
def nsPort():
    '''
    Run a nameserver listening on 127.0.0.1 only (not on ::1) for the tests of this module.

    :return: port of the nameserver
    :rtype: int
    '''
    port = availablePort(9200, 9299)
    nsloop = multiprocessing.Process(target=Pyro5.nameserver.start_ns_loop, kwargs=dict(host='127.0.0.1', port=port), daemon=True)
    nsloop.start()
    try:
        waitPort(('127.0.0.1', port))
        yield port
    finally:
        nsloop.terminate()
        nsloop.join(5)
        if nsloop.is_alive(): nsloop.kill()


@pytest.fixture
def dualStackHost(monkeypatch):
    '''
    Make :data:`DUAL_STACK_HOST` resolve to ::1 first and 127.0.0.1 second, independently of the system's
    resolver configuration (other names resolve as usual).

    :return: the host name
    :rtype: str
    '''
    getaddrinfo = socket.getaddrinfo

    def fakeGetaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
        if host != DUAL_STACK_HOST: return getaddrinfo(host, port, family, type, proto, flags)
        ret = []
        if family in (0, socket.AF_INET6): ret.append((socket.AF_INET6, socket.SOCK_STREAM, socket.IPPROTO_TCP, '', ('::1', port, 0, 0)))
        if family in (0, socket.AF_INET): ret.append((socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, '', ('127.0.0.1', port)))
        return ret
    monkeypatch.setattr(socket, 'getaddrinfo', fakeGetaddrinfo)
    return DUAL_STACK_HOST


def test_hostNameWithSeveralAddresses(nsPort, dualStackHost):
    '''A host name whose first address does not answer (::1) reaches the nameserver at the next one (127.0.0.1).'''
    ns = mp.pyroutil.connectNameserver(nshost=dualStackHost, nsport=nsPort)
    ns.ping()
    assert ns._pyroUri.host == '127.0.0.1'


def test_localhost(nsPort):
    '''"localhost" reaches a nameserver listening on 127.0.0.1, whatever address the system resolves it to first.'''
    if '127.0.0.1' not in {ai[4][0] for ai in socket.getaddrinfo('localhost', nsPort)}:
        pytest.skip('localhost does not resolve to 127.0.0.1 here')
    ns = mp.pyroutil.connectNameserver(nshost='localhost', nsport=nsPort)
    ns.ping()


def test_numericAddress(nsPort):
    '''A numeric address is used as given.'''
    ns = mp.pyroutil.connectNameserver(nshost='127.0.0.1', nsport=nsPort)
    ns.ping()
    assert ns._pyroUri.host == '127.0.0.1'


def test_nothingListening():
    '''No nameserver at the address: the pre-check fails at once.'''
    port = availablePort(9300, 9399)
    with pytest.raises(OSError):
        mp.pyroutil.connectNameserver(nshost='127.0.0.1', nsport=port, timeOut=1)
