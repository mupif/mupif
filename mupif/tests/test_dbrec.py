"""Records of the database (DbDictable.to_db_dict/from_db_dict): the class stored is the class read."""
import numpy as np
import pytest

import mupif as mp
from mupif.units import U


def records():
    c = mp.ConstantProperty(quantity=2.5*U.m, propID=mp.DataID.PID_Length, valueType=mp.ValueType.Scalar, time=1.*U.s)
    t = mp.TemporalProperty(times=np.array([0., 1.])*U.s, quantity=np.array([1., 2.])*U.m, propID=mp.DataID.PID_Length, valueType=mp.ValueType.Scalar)
    s = mp.String(value='abc', dataID=mp.DataID.ID_None, valueType=mp.ValueType.Scalar)
    return c, t, s


def test_expectedClassChecked():
    '''
    A record of one class read as another is refused, naming both: ConstantProperty.from_db_dict used to read a stored
    TemporalProperty as a constant property (dropping its times), and TemporalProperty.from_db_dict failed on a
    constant property with KeyError('Times').
    '''
    c, t, s = records()
    with pytest.raises(TypeError, match='TemporalProperty.*not a ConstantProperty'):
        mp.ConstantProperty.from_db_dict(t.to_db_dict())
    with pytest.raises(TypeError, match='ConstantProperty.*not a TemporalProperty'):
        mp.TemporalProperty.from_db_dict(c.to_db_dict())
    with pytest.raises(TypeError, match='String.*not a ConstantProperty'):
        mp.ConstantProperty.from_db_dict(s.to_db_dict())
    with pytest.raises(TypeError, match='ConstantProperty.*not a TemporalProperty'):
        mp.DbDictable.from_db_dict(c.to_db_dict(), expected=mp.TemporalProperty)
    # the right class, and a dictionary without ClassName (as MuPIF DB builds one from the twin), are read
    assert mp.DbDictable.from_db_dict(t.to_db_dict(), expected=mp.TemporalProperty).times.shape == (2,)
    assert mp.ConstantProperty.from_db_dict({'Value': 1., 'Unit': 'm', 'DataID': 'PID_Length', 'ValueType': 'Scalar'}).getValue() == 1.


def test_unknownClassName():
    'An unknown ClassName is named in the error (it used to say "ClassName None"); a mupif class which is no record is refused too.'
    with pytest.raises(ValueError, match='"Nope"'):
        mp.DbDictable.from_db_dict({'ClassName': 'Nope'})
    with pytest.raises(ValueError, match='"Workflow".*not a database record'):
        mp.DbDictable.from_db_dict({'ClassName': 'Workflow'})


@pytest.mark.parametrize('dialect', [None, 'edm'])
def test_roundTrip(dialect):
    'ConstantProperty, String and TemporalProperty survive to_db_dict/from_db_dict, also in the "edm" dialect.'
    c, t, s = records()
    c2 = mp.DbDictable.from_db_dict(c.to_db_dict(dialect=dialect), dialect=dialect)
    assert isinstance(c2, mp.ConstantProperty) and (c2.getValue(), c2.getUnit(), c2.time) == (2.5, U.m, 1.*U.s)
    t2 = mp.DbDictable.from_db_dict(t.to_db_dict(dialect=dialect), dialect=dialect)
    assert isinstance(t2, mp.TemporalProperty) and t2.times.value.tolist() == t.times.value.tolist() and t2.quantity.value.tolist() == t.quantity.value.tolist()
    s2 = mp.DbDictable.from_db_dict(s.to_db_dict(dialect=dialect), dialect=dialect)
    assert isinstance(s2, mp.String) and s2.getValue() == 'abc'
    if dialect == 'edm':
        assert {'value', 'unit'} <= set(c.to_db_dict(dialect='edm')) and 'Value' not in c.to_db_dict(dialect='edm')
