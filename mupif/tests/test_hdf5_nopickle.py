'''
Security tests of HDF5 files written by fields: unit and time are stored as plain values, and files storing them
pickled (written by mupif before 2.4; unpickling runs code chosen by whoever wrote the file) are loaded only on
explicit request (``allowPickle=True``); mesh classes named in a file are never imported.
'''
import pickle

import h5py
import numpy
import pytest
import astropy.units as au

import mupif as mp
from mupif.tests.test_deserialization import _CreatesMarker, evilModule  # noqa: F401 (evilModule is a fixture)


def makeField(time=1.5*au.s, unit=au.K):
    '''
    :param time: time of the field (or None)
    :param unit: unit of its values
    :return: a vertex-based scalar field on a mesh of one triangle
    :rtype: mupif.Field
    '''
    m = mp.UnstructuredMesh()
    m.setup([mp.Vertex(number=i, label=i, coords=c) for i, c in enumerate([(0., 0., 0.), (1., 0., 0.), (0., 1., 0.)])],
            [mp.Triangle_2d_lin(mesh=m, number=0, label=0, vertices=(0, 1, 2))])
    return mp.Field(mesh=m, fieldID=mp.DataID.FID_Temperature, valueType=mp.ValueType.Scalar, time=time,
                    quantity=[(1.,), (2.,), (3.,)]*unit, fieldType=mp.FieldType.FT_vertexBased)


def fieldGroup(h5, path):
    '''
    :param h5py.File h5: file written by :meth:`mupif.Field.toHdf5`
    :param str path: group passed to toHdf5
    :return: the group of the (only) field
    :rtype: h5py.Group
    '''
    return next(iter(h5[path]['fields'].values()))


def test_roundTrip(tmp_path):
    '''Unit and time are stored as a string and a number (no opaque data), and read back.'''
    f = tmp_path / 'f.h5'
    makeField(time=0.1*au.ms, unit=au.Unit('kJ/(kg K)')).toHdf5(fileName=str(f), groupName='g')
    with h5py.File(f, 'r') as h5:
        a = fieldGroup(h5, 'g').attrs
        assert isinstance(a['unit'], str) and isinstance(a['timeUnit'], str)
        assert numpy.issubdtype(numpy.asarray(a['time']).dtype, numpy.floating)
    [g] = mp.Field.makeFromHdf5(fileName=str(f), group='g')
    assert g.getUnit() == au.Unit('kJ/(kg K)')
    assert g.getTime() == 0.1*au.ms and g.getTime().unit == au.ms


def test_roundTripDimensionless(tmp_path):
    '''A dimensionless field (unit stored as an empty string) is read back dimensionless.'''
    f = tmp_path / 'f.h5'
    makeField(unit=au.dimensionless_unscaled).toHdf5(fileName=str(f), groupName='g')
    [g] = mp.Field.makeFromHdf5(fileName=str(f), group='g')
    assert g.getUnit() == au.dimensionless_unscaled and g.getTime() == 1.5*au.s


def test_legacyPickleRefused(tmp_path):
    '''A file storing the unit pickled is refused (naming allowPickle) and the pickle is not run.'''
    f, marker = tmp_path / 'f.h5', tmp_path / 'marker'
    makeField().toHdf5(fileName=str(f), groupName='g')
    with h5py.File(f, 'r+') as h5:
        fieldGroup(h5, 'g').attrs['unit'] = numpy.void(pickle.dumps(_CreatesMarker(marker), protocol=0))
    with pytest.raises(ValueError, match='allowPickle'):
        mp.Field.makeFromHdf5(fileName=str(f), group='g')
    assert not marker.exists()


def test_legacyFileWithAllowPickle(tmp_path):
    '''A file as written by mupif before 2.4 (unit and time pickled) is read when allowPickle=True.'''
    f = tmp_path / 'f.h5'
    makeField().toHdf5(fileName=str(f), groupName='g')
    with h5py.File(f, 'r+') as h5:
        a = fieldGroup(h5, 'g').attrs
        a['unit'] = numpy.void(pickle.dumps(au.K, protocol=0))
        a['time'] = numpy.void(pickle.dumps(1.5*au.s, protocol=0))
        del a['timeUnit']
    with pytest.raises(ValueError, match='allowPickle'):
        mp.Field.makeFromHdf5(fileName=str(f), group='g')
    [g] = mp.Field.makeFromHdf5(fileName=str(f), group='g', allowPickle=True)
    assert g.getUnit() == au.K and g.getTime() == 1.5*au.s


def test_temporalFieldLegacyPickleRefused(tmp_path):
    '''Opening a SingleFileTemporalField whose field stores its time pickled is refused, and the pickle is not run.'''
    f, marker = tmp_path / 'tf.h5', tmp_path / 'marker'
    with mp.SingleFileTemporalField(mode='overwrite', h5path=str(f)) as tf:
        tf.addField(makeField(), userMetadata={})
    with h5py.File(f, 'r+') as h5:
        next(iter(h5['fields'].values())).attrs['time'] = numpy.void(pickle.dumps(_CreatesMarker(marker), protocol=0))
    with pytest.raises(ValueError, match='allowPickle'):
        with mp.SingleFileTemporalField(mode='readonly', h5path=str(f)):
            pass
    assert not marker.exists()


def test_meshClassNotImported(tmp_path, evilModule):
    '''A mesh group naming a class of another module is refused without importing that module.'''
    import sys
    name, marker = evilModule
    f = tmp_path / 'm.h5'
    with h5py.File(f, 'w') as h5:
        makeField().getMesh().toHdf5Group(h5.create_group('mesh'))
        h5['mesh'].attrs['__module__'], h5['mesh'].attrs['__class__'] = name, 'Thing'
    with h5py.File(f, 'r') as h5:
        with pytest.raises(ValueError, match='refused'):
            mp.Mesh.makeFromHdf5group(h5['mesh'])
    assert not marker.exists() and name not in sys.modules


def test_meshRoundTrip(tmp_path):
    '''An UnstructuredMesh is read back as such.'''
    f = tmp_path / 'm.h5'
    with h5py.File(f, 'w') as h5:
        makeField().getMesh().toHdf5Group(h5.create_group('mesh'))
    with h5py.File(f, 'r') as h5:
        m = mp.Mesh.makeFromHdf5group(h5['mesh'])
    assert type(m) is mp.UnstructuredMesh and m.getNumberOfVertices() == 3 and m.getNumberOfCells() == 1
