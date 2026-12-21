import Pyro5.api
from .property import Property, ConstantProperty
from .units import Quantity
from . import units
from . import dataid
from . import mupifquantity
from .dbrec import DbDictable
import numpy as np


@Pyro5.api.expose
class TemporalProperty(Property, DbDictable):
    """
    Property with values at several times (the first dimension of :attr:`quantity` runs over :attr:`times`),
    interpolated linearly by :meth:`evaluate`.
    """
    #: strictly increasing times, at least 2
    times: Quantity

    def __init__(self, *, metadata={}, **kw):
        super().__init__(metadata=metadata, **kw)
        # Property sets its own Type
        if 'Type' not in metadata:
            self.updateMetadata({'Type': 'mupif.TemporalProperty'})
        self._check_times(self.times)
        self._check_consistency()

    def _check_times(self, times):
        if not (times.ndim == 1 and times.size > 1 and np.all(np.diff(times) > 0)):
            raise ValueError('times array must be 1D, with at least 2 elements and be strictly increasing.')
        try:
            self.times.to('s')  # raise exception if not time dimension
        except Exception as e:
            raise ValueError(f'times does not have time units? ({e})') from e

    def _check_consistency(self):
        if np.any(self.times.shape[0] != self.quantity.shape[0]):
            raise ValueError(f'*times* and *quantity* must have the same first dimension (times: {self.times.shape[0]}, quantity: {self.quantity.shape[0]})')

    def evaluate(self, time: Quantity):
        """
        The property at *time*, interpolated linearly between the two nearest times.

        :param time: a time within :attr:`times`
        :return: the value at *time*, of the shape of one time's value
        :rtype: ConstantProperty
        :raises ValueError: *time* is outside :attr:`times`
        """
        if self.times.shape[-1] < 1:
            raise ValueError('No time points defined.')
        if time < self.times[0] or time > self.times[-1]:
            raise ValueError(f'time={time} not in range {self.times[0]}..{self.times[-1]}')
        time2 = time.to(self.times.unit).value
        # each component (of a value of any shape) separately
        values = self.quantity.value.reshape(self.quantity.shape[0], -1)
        q = [np.interp(time2, self.times.value, values[:, i]) for i in range(values.shape[1])]
        q = Quantity(value=np.array(q).reshape(self.quantity.shape[1:]), unit=self.quantity.unit)
        return ConstantProperty(quantity=q, propID=self.propID, valueType=self.valueType)

    def getTimes(self):
        return self.times

    def to_db_dict_impl(self):
        return {
            'ClassName': 'TemporalProperty',
            'ValueType': self.valueType.name,
            'DataID': self.propID.name,
            'Unit': str(self.quantity.unit),
            'Value': self.quantity.value.tolist(),
            'Times': self.times.inUnitsOf('s').value.tolist()
        }

    @staticmethod
    def from_db_dict(d):
        DbDictable._checkClassName(d, TemporalProperty)
        return TemporalProperty(
            times=units.Quantity(value=np.array(d['Times']), unit='s'),
            quantity=units.Quantity(value=np.array(d['Value']), unit=d['Unit']),
            propID=dataid.DataID[d['DataID']],
            valueType=mupifquantity.ValueType[d['ValueType']]
        )
