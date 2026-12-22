# converted from examples/Example09

import unittest
import sys
import pytest
sys.path.append('../..')

import mupif
from mupif import *
from mupif.tests import demo


class TestUnits(unittest.TestCase):

    def setUp(self):
        self.app1 = demo.AppCurrTime()

    def tearDown(self):
        self.app1.terminate()

    def testUnits(self):
        app1 = self.app1
        time, targetTime, timestepnumber = 0, 10, 0
        while True:
            # determine critical time step
            dt = app1.getCriticalTimeStep().inUnitsOf(mupif.U.s).getValue()
            # update time
            time = time+dt
            if time > targetTime:
                # make sure we reach targetTime at the end
                time = targetTime
            timestepnumber = timestepnumber+1
            # print ("Step: ", timestepnumber, time, dt)
            # create a time step
            istep = timestep.TimeStep(time=time, dt=dt, targetTime=targetTime, unit=mupif.U.s, number=timestepnumber)
          
            # solve problem 1
            app1.solveStep(istep)
            # request Concentration property from app1
            v = app1.get(DataID.PID_Velocity, istep.getTime())
          
            # Create a PhysicalQuantity object
            V = mupif.units.makeQuantity(v.getValue(istep.getTime()), v.getUnit())

            self.assertEqual(str(V.inBaseUnits().unit), 'm / s')
            print(istep.getTime())
            print(time)
            self.assertTrue(v.getValue(istep.getTime()) == time)

            # can be converted in km/s?
            self.assertTrue(V.isCompatible('km/s'))

            # can be converted in km?
            self.assertFalse(V.isCompatible('km'))
          
            # convert in km/h
            V = V.inUnitsOf('km/h')
            # sys.stderr.write(str(V))

            # give only the value
            value = float(V.value)  # str(V).split()[0])
            self.assertAlmostEqual(value, 3.6*v.getValue(istep.getTime()))

            if time == targetTime:
                break


def test_degC_and_dimensionless():
    '''
    "degC" and "dimensionless" (used in examples and models) are unit names: they parse, convert and round-trip
    through a string. degC used to be defined but not enabled, so it did not parse (U['degC'] failed), and as a unit
    of its own it did not convert to K.
    '''
    import astropy.units as au
    assert mupif.U['degC'] == au.deg_C == mupif.units.degC
    assert au.Unit(au.Unit('degC').to_string()) == au.deg_C
    assert abs(mupif.units.makeQuantity(20, 'degC').to('K').value - 293.15) < 1e-12
    assert mupif.units.makeQuantity(1, mupif.units.degC).to('K').unit == au.K
    assert au.Unit('W/(m.degC)') == au.W/(au.m*au.deg_C)
    assert au.Unit('dimensionless') == au.dimensionless_unscaled


def test_inBaseUnits():
    'Quantity.inBaseUnits gives the quantity in SI base units (it used to return the property object Quantity.si).'
    q = mupif.units.makeQuantity(3, 'km').inBaseUnits()
    assert (q.value, q.unit) == (3000, mupif.U.m)


def test_ioUnitsValidated():
    '''
    Units of inputs and outputs with physical values (properties, fields, functions; also in DataLists) must parse:
    a misspelt unit ("meterz") used to be accepted, and failed when the value was converted. Other types (strings,
    files, grain states, ...) have no unit: their Units are not checked.
    '''
    import pydantic
    io = dict(Type_ID='PID_Length', Name='x', ValueType='Scalar')
    for t in ['mupif.Property', 'mupif.TemporalProperty', 'mupif.Field', 'mupif.Function', 'mupif.DataList[mupif.Property]']:
        for good in ['m', 'degC', 'deg_C', 'kg/m**3', 'kg/m3', '', 'none', 'dimensionless', 'W/(m.K)', None]:
            mupif.meta.IOMeta(Type=t, Units=good, **io)
        for bad in ['meterz', 'None', 'm/', 'kg**']:
            with pytest.raises(pydantic.ValidationError, match='Units'):
                mupif.meta.IOMeta(Type=t, Units=bad, **io)
    for t in ['mupif.GrainState', 'mupif.String', 'mupif.PyroFile']:
        mupif.meta.IOMeta(Type=t, Units='None', Type_ID='ID_GrainState', Name='g', ValueType='')
