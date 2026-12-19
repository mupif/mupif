'''
Security tests of deserialization: data received from another process (Pyro calls, their results, files) must
never run code chosen by the sender. Each attack payload would create a marker file if it were executed; the tests
check that it is refused and that the marker does not exist.
'''
import pickle
import threading

import pytest
import Pyro5.api
import Pyro5.errors

import mupif as mp
from mupif.baredata import BareData


class _CreatesMarker:
    '''Pickled, this object creates the file *path* when unpickled (``open(path, 'w')``).'''
    def __init__(self, path): self.path = str(path)
    def __reduce__(self): return (open, (self.path, 'w'))


@Pyro5.api.expose
class EchoServer:
    '''Remote object whose method receives (and so deserializes) whatever the client sends.'''
    def echo(self, arg): return repr(arg)


@pytest.fixture(scope='module')
def echoProxy():
    '''
    Serve an :class:`EchoServer` object in a Pyro daemon on 127.0.0.1, in a thread of this process (where the payloads
    would run).

    :return: function returning a new proxy of the object (a proxy can be used by one thread only)
    '''
    daemon = Pyro5.api.Daemon(host='127.0.0.1')
    uri = daemon.register(EchoServer())
    thread = threading.Thread(target=daemon.requestLoop, daemon=True)
    thread.start()
    yield lambda: Pyro5.api.Proxy(uri)
    daemon.shutdown()


def pickleDict(path):
    '''
    :param pathlib.Path path: marker file the payload creates
    :return: serialized ConstantProperty carrying a pickle (``__pickle__``), as older mupif versions accepted
    :rtype: dict
    '''
    return {'__class__': 'mupif.property:ConstantProperty', '__pickle__': pickle.dumps(_CreatesMarker(path))}


def test_pickleRefusedLocally(tmp_path):
    '''BareData.from_dict refuses a dictionary carrying a pickle.'''
    with pytest.raises(ValueError, match='pickle'):
        BareData.from_dict(pickleDict(tmp_path / 'marker'))
    assert not (tmp_path / 'marker').exists()


def test_pickleRefusedOverPyro(tmp_path, echoProxy):
    '''A Pyro call whose argument carries a pickle fails, and the pickle is not run in the server.'''
    with echoProxy() as proxy:
        with pytest.raises(Exception, match='pickle'):
            proxy.echo(pickleDict(tmp_path / 'marker'))
    assert not (tmp_path / 'marker').exists()


def test_pickleRefusedNested(tmp_path, echoProxy):
    '''The same, with the pickle in an object nested in another serialized object.'''
    outer = mp.ConstantProperty(quantity=1.*mp.U.K, propID=mp.DataID.PID_Temperature, valueType=mp.ValueType.Scalar).to_dict()
    outer['quantity'] = pickleDict(tmp_path / 'marker')
    with echoProxy() as proxy:
        with pytest.raises(Exception):
            proxy.echo(outer)
    assert not (tmp_path / 'marker').exists()


def test_roundTripStillWorks(echoProxy):
    '''Ordinary BareData objects still cross the wire.'''
    p = mp.ConstantProperty(quantity=1.*mp.U.K, propID=mp.DataID.PID_Temperature, valueType=mp.ValueType.Scalar)
    with echoProxy() as proxy:
        assert 'ConstantProperty' in proxy.echo(p)
