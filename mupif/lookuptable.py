from . import data
import Pyro5.api
import typing
import pydantic

from .units import Quantity
from .units import Unit


@Pyro5.api.expose
class LookupTable(data.Data):
    """

    .. automethod:: __init__
    """

    def __init__(self, *, metadata={}, **kw):
        super().__init__(metadata=metadata, **kw)
        defaults = dict([
            ('Type', 'mupif.LookUpTable'),
        ])
        for k, v in defaults.items():
            if k not in metadata:
                self.updateMetadata({k: v})

    def evaluate(self, params):
        """
        Returns the value for given parameters.

        :rtype: Quantity
        """


@Pyro5.api.expose
class MemoryLookupTable(LookupTable):
    """
    Lookup table held in memory: each record is a value followed by the parameters it is the value for::

        lut = MemoryLookupTable(data=[[0., 1., 2.], [1., 2., 3.]], units=[U.s, U.m, U.kg])
        lut.evaluate([2.*U.m, 3.*U.kg])  # 1. s

    .. automethod:: __init__
    """

    data: typing.List[typing.List[float]] = []  # first column stores the values, the rest of the columns is used to store the parameters
    units: typing.List[Unit] = []  # first element stores unit of the value, the rest of the elements stores units of the particular parameters
    #: returned by :meth:`evaluate` when no record matches
    default_value: typing.Optional[float] = None
    tolerance: float = 0.0001

    def __init__(self, *, metadata={}, **kw):
        super().__init__(metadata=metadata, **kw)
        self._setData(self.data)

    @property
    def n_records(self):
        """Number of records."""
        return len(self.data)

    @property
    def n_params(self):
        """Number of parameters of a record (0 for an empty table)."""
        return len(self.data[0])-1 if self.data else 0

    def _setData(self, data):
        """
        :raises ValueError: the records do not all have the same length
        """
        if len(data):
            len_check = len(data[0])
            for record in data:
                if len(record) != len_check:
                    raise ValueError("All data must have the same length!")
            self.data = data

    def evaluate(self, params):
        """
        Returns the value for given parameters.
        :param: Quantity[] params:
        :rtype: Quantity
        """
        if len(params) != self.n_params:
            raise ValueError("Unexpected number of given parameters.")
        for record in self.data:
            match = True
            for j in range(0, self.n_params):
                if params[j].inUnitsOf(self.units[j+1]).value < record[j+1]-self.tolerance or params[j].inUnitsOf(self.units[j+1]).value > record[j+1]+self.tolerance:
                    match = False
                    break
            if match is True:
                return Quantity(record[0], self.units[0])
        return self.default_value
