'''
Security tests of deserialization: data received from another process (Pyro calls, their results, files) must
never run code chosen by the sender. Each attack payload would create a marker file if it were executed; the tests
check that it is refused and that the marker does not exist.
'''
import os
import pickle
import threading

import numpy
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


@pytest.fixture
def evilModule(tmp_path, monkeypatch):
    '''
    A module (on ``sys.path`` for this test) which creates a marker file when imported.

    :return: (module name, marker path)
    :rtype: tuple[str, pathlib.Path]
    '''
    import sys
    name = f'mupif_test_evil_{tmp_path.name.replace("-", "_")}'
    marker = tmp_path / 'imported'
    (tmp_path / (name+'.py')).write_text(f'open({str(marker)!r}, "w").close()\nclass Thing:\n    pass\n')
    monkeypatch.syspath_prepend(str(tmp_path))
    yield name, marker
    sys.modules.pop(name, None)


@pytest.mark.parametrize('spelling', [':', '.'])
def test_classNotImported(evilModule, spelling):
    '''A class name naming any module but mupif is refused without importing the module (both name spellings).'''
    import sys
    name, marker = evilModule
    with pytest.raises(ValueError, match='Refusing'):
        BareData.from_dict({'__class__': name+spelling+'Thing'})
    assert not marker.exists() and name not in sys.modules


def test_classNotImportedNestedOverPyro(evilModule, echoProxy):
    '''The same for an object nested in another one, sent in a Pyro call.'''
    import sys
    name, marker = evilModule
    outer = mp.ConstantProperty(quantity=1.*mp.U.K, propID=mp.DataID.PID_Temperature, valueType=mp.ValueType.Scalar).to_dict()
    outer['time'] = {'__class__': name+':Thing'}
    with echoProxy() as proxy:
        with pytest.raises(Exception, match='Refusing'):
            proxy.echo(outer)
    assert not marker.exists() and name not in sys.modules


@pytest.mark.parametrize('mod,name', [('os', 'system'), ('builtins', 'eval'), ('mupif.modelserver', 'subprocess')])
def test_objectsOtherThanClassesRefused(mod, name):
    '''Names reaching objects which are not accepted classes (functions, modules) are refused.'''
    with pytest.raises(ValueError, match='Refusing'):
        BareData.from_dict({'__class__': mod+'.'+name})
    with pytest.raises(ValueError, match='Refusing'):
        mp.baredata.resolveType(mod, name)


def test_typeNotImportedOverPyro(evilModule, echoProxy):
    '''A ``type`` value naming any module but mupif is refused without importing it.'''
    import sys
    name, marker = evilModule
    with echoProxy() as proxy:
        with pytest.raises(Exception, match='Refusing'):
            proxy.echo({'__class__': 'type', '__module__': name, '__name__': 'Thing'})
    assert not marker.exists() and name not in sys.modules


@pytest.mark.parametrize('klass', [mp.ConstantProperty, mp.DataID, int, numpy.ndarray, mp.Model])
def test_typesStillCrossTheWire(klass, echoProxy):
    '''Classes of mupif (data, enumerations, models), built-in classes and numpy arrays are accepted as values.'''
    with echoProxy() as proxy:
        assert klass.__name__ in proxy.echo(klass)


def test_oldStyleNameStillAccepted():
    '''Objects serialized with the older ``module.name`` spelling are still reconstructed.'''
    d = mp.ConstantProperty(quantity=1.*mp.U.K, propID=mp.DataID.PID_Temperature, valueType=mp.ValueType.Scalar).to_dict()
    d['__class__'] = 'mupif.property.ConstantProperty'
    assert isinstance(BareData.from_dict(d), mp.ConstantProperty)


@Pyro5.api.expose
class HeavyDataUser:
    '''Remote object which opens the heavy data it receives, as models do (in the mode they came with).'''
    def use(self, hd):
        try:
            hd.openStorage()
            hd.closeData()
        except Exception as e:
            return f'{type(e).__name__}: {e}'
        return 'opened'


@pytest.fixture
def heavyUser():
    '''A :class:`HeavyDataUser` served in this process; return a function making its proxy.'''
    daemon = Pyro5.api.Daemon(host='127.0.0.1')
    uri = daemon.register(HeavyDataUser())
    threading.Thread(target=daemon.requestLoop, daemon=True).start()
    yield lambda: Pyro5.api.Proxy(uri)
    daemon.shutdown()


@pytest.mark.parametrize('mode', ['overwrite', 'create', 'readwrite'])
def test_heavyDataPathNotChosenBySender(tmp_path, heavyUser, mode):
    '''A received HeavyData object neither keeps the sender's h5path nor its mode: a sender cannot make the receiver truncate or write its files.'''
    import h5py
    victim = tmp_path / 'victim.h5'
    with h5py.File(victim, 'w') as f:
        f['data'] = [1, 2, 3]
    before = victim.read_bytes()
    hd = mp.Hdf5OwningRefQuantity(mode='create-memory').to_dict()
    hd.update(h5path=str(victim), mode=mode)
    (tmp_path / 'new.h5').unlink(missing_ok=True)
    with heavyUser() as proxy:
        proxy.use(hd)
        hd.update(h5path=str(tmp_path / 'new.h5'))
        proxy.use(hd)
    assert victim.read_bytes() == before
    assert not (tmp_path / 'new.h5').exists()
    # locally (deepcopy, not received), the path and the mode are kept
    local = BareData.from_dict(dict(hd))
    assert local.h5path == str(tmp_path / 'new.h5') and local.mode == mode


def test_heavyDataDownloadLimited(tmp_path, monkeypatch):
    '''The HDF5 file of received HeavyData is downloaded up to MUPIF_MAX_TRANSFER bytes; a larger one is refused and nothing is left behind.'''
    import glob, tempfile
    daemon = Pyro5.api.Daemon(host='127.0.0.1')
    threading.Thread(target=daemon.requestLoop, daemon=True).start()
    try:
        hq = mp.Hdf5OwningRefQuantity.makeFromQuantity(numpy.arange(100000.)*mp.U.m, h5path=str(tmp_path / 'q.h5'))
        hq.closeData()
        daemon.register(hq)
        hq.exposeData()
        size = (tmp_path / 'q.h5').stat().st_size
        # the receiver: as Pyro does it with a received object
        temps = set(glob.glob(tempfile.gettempdir() + '/mupif-tmp-*.h5'))
        monkeypatch.setenv('MUPIF_MAX_TRANSFER', str(size - 1))
        with pytest.raises(ValueError, match='transfer aborted'):
            BareData.from_dict_with_name((d := hq.to_dict())['__class__'], d)
        assert set(glob.glob(tempfile.gettempdir() + '/mupif-tmp-*.h5')) == temps
        monkeypatch.setenv('MUPIF_MAX_TRANSFER', str(size))
        copy = BareData.from_dict_with_name((d := hq.to_dict())['__class__'], d)
        assert copy.h5path != hq.h5path and os.path.getsize(copy.h5path) == size
        copy.openData()
        assert copy.toQuantity()[-1] == 99999.*mp.U.m
        copy.closeData()
    finally:
        daemon.shutdown()


def test_decompressionBounded(tmp_path):
    '''A small compressed chunk expanding to a huge file is stopped at the limit, without decompressing it whole.'''
    import zlib
    comp = zlib.compressobj()
    bomb = comp.compress(b'\0' * 2**27) + comp.flush()
    assert len(bomb) < 2**18
    dst = mp.PyroFile(filename=str(tmp_path / 'out'), mode='wb')
    dst.setCompressionFlag(True)
    dst._maxBytes = 2**20
    with pytest.raises(ValueError, match='transfer aborted'):
        dst.setChunk(bomb)
    dst.close()
    assert (tmp_path / 'out').stat().st_size <= 2**20
