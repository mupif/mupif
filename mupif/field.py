#
#           MuPIF: Multi-Physics Integration Framework
#               Copyright (C) 2010-2015 Borek Patzak
#
#    Czech Technical University, Faculty of Civil Engineering,
#  Department of Structural Mechanics, 166 29 Prague, Czech Republic
#
# This library is free software; you can redistribute it and/or
# modify it under the terms of the GNU Lesser General Public
# License as published by the Free Software Foundation; either
# version 2.1 of the License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
# Lesser General Public License for more details.
#
# You should have received a copy of the GNU Lesser General Public
# License along with this library; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor,
# Boston, MA  02110-1301  USA
#
from __future__ import annotations

from . import cell
from . import bbox
from . import apierror
from . import data
from .dataid import DataID
from . import cellgeometrytype
from . import mesh
from . import uniformmesh
from . import mupifquantity
from . import meta
from .units import Quantity, Unit
from .heavydata import HeavyConvertible

import meshio
import sys

import pydantic
import typing

from numpy import array, arange, random, zeros
import numpy
import numpy as np
import copy
import Pyro5
from enum import IntEnum
import pydantic
import pickle
import logging
import itertools
import os.path
from .units import Unit
from typing_extensions import Annotated
from typing import Optional,Literal

import pydantic
from .ndtypes import *


log = logging.getLogger()

# debug flag
debug = 0


class FieldType(IntEnum):
    """
    Represent the supported values of FieldType, i.e. FT_vertexBased or FT_cellBased.
    """
    FT_vertexBased = 1
    FT_cellBased = 2

# XXX: this should really derive from Property metadata
class FieldMeta(meta.BaseMeta):
    Units: Optional[str]=None
    Type: Literal['mupif.field.Field']='mupif.field.Field'
    Type_ID: Optional[str]=None
    FieldType: Optional[str]=None
    ValueType: Optional[str]=None

@Pyro5.api.expose
def hdf5WriteUnitTime(grp, unit, time):
    '''
    Store the unit and the time of a field as attributes of its HDF5 group: ``unit`` (string; empty for None),
    ``time`` (number or array) and ``timeUnit`` (string); no ``time``/``timeUnit`` for no time.

    Plain values are stored, never pickles (which :func:`hdf5ReadUnitTime` would have to unpickle, running code
    chosen by whoever wrote the file).

    :param h5py.Group grp: the group
    :param unit: unit of the field's values, or None
    :param astropy.units.Quantity time: time of the field, or None
    '''
    grp.attrs['unit'] = '' if unit is None else Unit(unit).to_string()
    for k in ('time', 'timeUnit'):
        if k in grp.attrs: del grp.attrs[k]
    if time is not None:
        time = Quantity(time)
        grp.attrs['time'] = numpy.asarray(time.value, dtype=numpy.float64)
        grp.attrs['timeUnit'] = time.unit.to_string()


def hdf5ReadUnitTime(grp, allowPickle=False):
    '''
    Read the unit and the time of a field from its HDF5 group (see :func:`hdf5WriteUnitTime`).

    Files written by mupif before 2.4 store them pickled (opaque data). Unpickling runs code chosen by whoever wrote
    the file, so such files are refused unless *allowPickle* is set (only for trusted files; re-saving such a field
    writes the new format).

    :param h5py.Group grp: the group
    :param bool allowPickle: accept the pickled format
    :return: (unit or None, time as Quantity or None)
    :rtype: tuple
    :raises ValueError: the unit or time is stored pickled, and *allowPickle* is not set
    '''
    a = grp.attrs
    pickled = [k for k in ('unit', 'time') if isinstance(a.get(k), numpy.void)]
    if pickled and not allowPickle:
        raise ValueError(f'HDF5 group {grp.name} of {grp.file.filename}: {" and ".join(pickled)} stored pickled (written by mupif before 2.4); unpickling runs code from the file, so it is refused: load it with allowPickle=True only if the file is trusted, and save it again to convert it.')

    def _unpickle(k):
        b = a[k].tobytes()
        return None if b == b'' else pickle.loads(b)

    if 'unit' in pickled: unit = _unpickle('unit')
    else: unit = None if (u := a.get('unit', '')) == '' else Unit(u)
    if 'time' in pickled: time = _unpickle('time')
    elif 'time' in a: time = Quantity(a['time'], Unit(a.get('timeUnit', '')))
    else: time = None
    return unit, time


class FieldBase(mupifquantity.MupifQuantity):
    fieldID: DataID
    time: Quantity = 0*Unit('s')

    metadata: FieldMeta=FieldMeta()

    def __init__(self, **kw):
        super().__init__(**kw)

    def getDataID(self):
        """
        Returns DataID, e.g. FID_Displacement, FID_Temperature.

        :return: Returns field DataID
        :rtype: DataID
        """
        return self.fieldID

    def getFieldID(self):
        """
        Returns DataID, e.g. FID_Displacement, FID_Temperature.

        :return: Returns field DataID
        :rtype: DataID
        """
        return self.fieldID

    def getFieldIDName(self):
        """
        Returns name of the field.

        :return: Returns DataID name
        :rtype: string
        """
        return self.fieldID.name

    def getTime(self):
        """
        Get time of the field.

        :return: Time of field data
        :rtype: units.Quantity
        """
        return self.time

    @pydantic.validate_call
    def evaluate(self, positions, eps: float = 0.0):
        """
        Evaluates the receiver at given spatial position(s).

        :param positions: 1D/2D/3D position vectors
        :type positions: tuple, a list of tuples
        :param float eps: Optional tolerance for probing whether the point belongs to a cell (should really not be used)
        :return: field value(s)
        :rtype: units.Quantity with given value or tuple of values
        """
        raise RuntimeError('FieldBase.evaluate is abstract.')


@Pyro5.api.expose
class AnalyticalField(FieldBase):
    """
    Field given by an expression of the coordinates, evaluated by `numexpr <https://github.com/pydata/numexpr>`_
    (an optional dependency, ``numexpr>=2.8.5``)::

        f = AnalyticalField(expr='x+2*y', unit='K', dim=2, positionUnit='m', fieldID=..., valueType=...)
        f.evaluate((1., 2.))              # 5 K
        f.evaluate((100., 200.)*U.cm)     # 5 K

    The expression uses ``x``, ``y`` (and ``z`` if :attr:`dim` is 3), each a coordinate of the positions, and
    ``xy`` (or ``xyz``), the positions themselves.
    """
    #: numexpr expression of the coordinates
    expr: str
    #: number of coordinates (2 or 3)
    dim: Annotated[int, pydantic.Field(ge=2, le=3)] = 3
    #: unit of the coordinates in :attr:`expr`: positions given as quantities are converted to it; None if they
    #: have no unit (positions with a unit are refused then)
    positionUnit: typing.Optional[typing.Union[str, Unit]] = None

    def __init__(self, *, unit=None, **kw):
        """
        :param unit: unit of the field's values; not given when rebuilt from :meth:`to_dict`, which gives the
            quantity instead
        """
        if unit is not None:
            # quantity with null array; only the unit is relevant
            kw['quantity'] = np.array([])*Unit(unit)
        super().__init__(**kw)

    @pydantic.validate_call
    def evaluate(
            self,
            positions: typing.Union[
                NDArr3,NDArr2,NDArr3xX,NDArr2xX,
                Quantity
            ],
            eps: float = 0.0):
        """
        Evaluate the expression at one position or several (one per row).

        :param positions: position(s), as numbers or as a quantity (see :attr:`positionUnit`)
        :param float eps: not used (as in :meth:`Field.evaluate`)
        :return: value(s), in the field's unit
        :rtype: astropy.units.Quantity
        :raises RuntimeError: *positions* have a unit and :attr:`positionUnit` is None
        :raises ImportError: numexpr is not installed
        """
        if isinstance(positions, Quantity):
            if self.positionUnit is not None:
                positions = positions.to(Unit(self.positionUnit)).value
            else:
                raise RuntimeError(f'position has unit "{positions.unit}", but the field has no positionUnit.')
        try:
            import numexpr as ne
        except ImportError as e:
            raise ImportError('AnalyticalField needs numexpr (pip install "numexpr>=2.8.5").') from e
        loc = dict(x=positions[..., 0], y=positions[..., 1])
        if self.dim == 2:
            loc['xy'] = positions
        if self.dim == 3:
            loc.update({'z': positions[..., 2], 'xyz': positions})
        return self.quantity.unit*ne.evaluate(self.expr, loc)


@Pyro5.api.expose
class Field(FieldBase,HeavyConvertible):
    """
    Representation of field. Field is a scalar, vector, or tensorial
    quantity defined on a spatial domain. The field, however is assumed
    to be fixed at certain time. The field can be evaluated in any spatial point
    belonging to underlying domain.

    Derived classes will implement fields defined on common discretizations,
    like fields defined on structured/unstructured FE meshes, FD grids, etc.

    .. automethod:: __init__
    .. automethod:: _evaluate
    """
    #: Instance of a Mesh class representing the underlying discretization.
    mesh: mesh.Mesh
    #: whether the field is vertex-based or cell-based
    fieldType: FieldType = FieldType.FT_vertexBased


    def __repr__(self): return str(self)

    def __str__(self):
        return f'<{self.__class__.__module__}.{self.__class__.__name__} at {hex(id(self))}, {self.getFieldIDName()}, time={self.getTime()}, unit={str(self.quantity.unit)}, dim={"×".join([str(s) for s in self.quantity.shape]) if self.quantity.ndim>0 else "scalar"}, mesh={str(self.mesh)} >'

    def __init__(self, **kw):
        super().__init__(**kw)  # this calls the real ctor
        # fix zero values
        if 1:
            if len(self.quantity) == 0:
                if self.fieldType == FieldType.FT_vertexBased:
                    ncomp = self.mesh.getNumberOfVertices()
                else:
                    ncomp = self.mesh.getNumberOfCells()
                self.quantity = Quantity(value=np.zeros((ncomp, self.valueType.getNumberOfComponents())), unit=self.quantity.unit)
        # add some extra metadata
        self.updateMetadata({
            'Units': self.getUnit().to_string(),
            'Type': 'mupif.field.Field',
            'Type_ID': str(self.fieldID),
            'FieldType': str(self.fieldType),
            'ValueType': str(self.valueType)
        })

    def getUnit(self) -> Unit:
        """
        Returns representation of property units.
        """
        return self.quantity.unit

    def setRecord(self, componentID, value):
        """
        Sets the value associated with a given component (vertex or cell).

        :param int componentID: An identifier of a component: vertexID or cellID
        :param tuple value: Value to be set for a given component, should have the same units as receiver
        """
        self.quantity.value[componentID] = value

    def getRecord(self, componentID):
        """Return value in one point (cell, vertex or similar)"""
        return self.quantity.value[componentID]

    def getRecordQuantity(self, componentID):
        """Return value in one point (cell, vertex or similar)"""
        return self.quantity[componentID]

    def getRecordSize(self):
        """
        Return the number of scalars per value, depending on :obj:`valueType` passed when constructing the instance.

        :return: number of scalars (1,3,9 respectively for scalar, vector, tensor)
        :rtype: int
        """
        return self.valueType.getNumberOfComponents()

    def getMesh(self):
        """
        Obtain mesh.

        :return: Returns a mesh of underlying discretization
        :rtype: mesh.Mesh
        """
        return self.mesh

    def getFieldID(self):
        """
        Returns DataID, e.g. FID_Displacement, FID_Temperature.

        :return: Returns field ID
        :rtype: DataID
        """
        return self.fieldID

    def getFieldIDName(self):
        """
        Returns name of the field.

        :return: Returns fieldID name
        :rtype: string
        """
        return self.fieldID.name

    def getFieldType(self):
        """
        Returns receiver field type (values specified as vertex or cell values)

        :return: Returns fieldType id
        :rtype: FieldType
        """
        return self.fieldType

    def getTime(self):
        """
        Get time of the field.

        :return: Time of field data
        :rtype: units.Quantity
        """
        return self.time

    @pydantic.validate_call
    def evaluate(
            self,
            positions: typing.Union[
                NDArr3,NDArr2,NDArr3xX,NDArr2xX,
                Quantity,
            ],
            eps: float = 0.0):
        """
        Evaluates the receiver at given spatial position(s).

        :param positions: 1D/2D/3D position vectors
        :type positions: tuple, a list of tuples
        :param float eps: Optional tolerance for probing whether the point belongs to a cell (should really not be used)
        :return: field value(s)
        :rtype: units.Quantity with given value or tuple of values
        """
        # test if positions is a list of positions
        if isinstance(positions, list) or (isinstance(positions,np.ndarray) and positions.ndim>1):
            ans = []
            for pos in positions:
                ans.append(self._evaluate(pos, eps))
            return Quantity(value=ans, unit=self.getUnit())
        else:
            # single position passed
            # print(f'{positions.shape=} {positions.ndim=}')
            return Quantity(value=self._evaluate(positions, eps), unit=self.getUnit())

    @pydantic.validate_call
    def _evaluate(self, position: NDArr123|Quantity, eps):
        """
        Evaluates the receiver at a single spatial position.

        :param tuple position: 1D/2D/3D position vector
        :param float eps: Optional tolerance
        :return: field value
        :rtype: tuple  of doubles 

        .. note:: This method has some issues related to https://sourceforge.net/p/mupif/tickets/22/ .
        """
        if isinstance(position, Quantity):
            if self.mesh.unit is None:
                raise RuntimeError(f'position has unit "{position.unit}" but mesh has no unit defined.')
            position = position.to(self.mesh.unit).value

        cells = self.mesh.getCellLocalizer().getItemsInBBox(bbox.BBox([c-eps for c in position], [c+eps for c in position]))
        # answer=None
        if len(cells):
            # the localizer returns cell indices (positions in the mesh, as the values of a cell-based field are
            # ordered), not Cell.number, which need not start at 0
            if isinstance(next(iter(cells)), int):
                indexed = [(ic, self.mesh.getCell(ic)) for ic in cells]
            else:
                indexed = [(c.number, c) for c in cells]
            cells = [c for ic, c in indexed]

            def contains(icell):
                # a degenerate cell, whose test divides by zero or solves a singular system, does not contain the
                # point; the next cell is tried (other errors, such as a point of the wrong dimension, propagate)
                try:
                    return icell.containsPoint(position)
                except (ArithmeticError, np.linalg.LinAlgError) as e:
                    log.debug(f'Field.evaluate: cell {icell.number} skipped for {position}: {e!r}')
                    return False

            if self.fieldType == FieldType.FT_vertexBased:
                for icell in cells:
                    if contains(icell):
                        if debug:
                            log.debug(icell.getVertices())
                        try:
                            answer = icell.interpolate(position, np.vstack([self.value[i.number] for i in icell.getVertices()]))
                        except IndexError:
                            raise RuntimeError('Field::evaluate failed, inconsistent data at cell %d' % icell.label)
                        return answer
                raise ValueError(f'Field.evaluate: no source cell found for position {position}')

            else:
                # in case of cell based fields do compute average of cell values containing point
                # this typically happens when point is on the shared edge or vertex
                answer = []
                for ic, icell in indexed:
                    if contains(icell):
                        if debug:
                            log.debug(icell.getVertices())
                        try:
                            answer.append(self.value[ic])
                        except IndexError:
                            log.error('Field::evaluate failed, inconsistent data at cell %d' % icell.label)
                            log.error(icell.getVertices())
                            raise
                if not answer: 
                    raise ValueError(f'Field::evaluate - no source cell found for {position=}')
                else:
                    return np.mean(answer, axis=0)
        else:
            # no source cell found
            # log.error('Field::evaluate - no source cell found for position ' + str(position))
            raise ValueError(f'No source cell found for {position=}')  # + str(position))

    def getVertexValue(self, vertexID):
        """
        Returns the value associated with a given vertex.

        :param int vertexID: Vertex identifier
        :return: The value
        :rtype: units.Quantity
        """
        if self.fieldType == FieldType.FT_vertexBased:
            return Quantity(value=self.getRecord(vertexID), unit=self.getUnit())
        else:
            raise TypeError('Attempt to acces vertex value of cell based field, use evaluate instead')
        
    def getCellValue(self, cellID):
        """
        Returns the value associated with a given cell.

        :param int cellID: Cell identifier
        :return: The value
        :rtype: units.Quantity
        """
        if self.fieldType == FieldType.FT_cellBased:
            return Quantity(value=self.getRecord(cellID), unit=self.getUnit())
        else:
            raise TypeError('Attempt to acces cell value of vertex based field, use evaluate instead')

    def merge(self, field):
        """
        Merges the receiver with given field together. Both fields should be on different parts of the domain (can also overlap), but should refer to same underlying discretization, otherwise unpredictable results can occur.

        The meshes are merged by :meth:`mupif.mesh.UnstructuredMesh.merge` (by labels, or concatenated if they have
        none); where both fields have a value for the same vertex or cell, the value of *field* is kept.

        :param Field field: given field to merge with.
        """
        # some type checking first
        if self.fieldType != field.fieldType:
            raise TypeError("Field::merge: fieldType of receiver and parameter is different")
        if self.unit != field.unit:
            raise ValueError('fields have different units (merge is currently not unit-aware; this limitation will be remove with astropy.units)')
        # first merge meshes
        mesh = copy.deepcopy(self.mesh)
        vertexMap, cellMap = mesh.merge(field.mesh)
        log.debug(mesh)
        # merge the field values: the receiver's vertices and cells keep their indices
        if self.fieldType == FieldType.FT_vertexBased:
            n, otherMap = mesh.getNumberOfVertices(), vertexMap
        else:
            n, otherMap = mesh.getNumberOfCells(), cellMap
        vv = np.zeros_like(self.value, shape=(n, self.getRecordSize()))
        for i in range(len(self.value)):
            vv[i] = self.getRecord(i)
        for i, j in enumerate(otherMap):
            vv[j] = field.getRecord(i)

        self.mesh = mesh
        self.quantity = Quantity(value=vv, unit=self.quantity.unit)

    def getMartixForTensor(self, values):
        """
        Reshape values to a list with 3x3 arrays. Usable for VTK export.

        :param list values: List containing tuples of 9 values, e.g. [(1,2,3,4,5,6,7,8,9), (1,2,3,4,5,6,7,8,9), ...]
        
        :return: List containing 3x3 matrices for each tensor
        :rtype: list
        """ 
        tensor = []
        for i in values:
            tensor.append(numpy.reshape(i, (3, 3)))
        return tensor

    def plot2D(self, plane="xy", title=None, fieldComponent=0, warpField=None, warpScale=0., fileName=None, show=False, colorbar='horizontal'):
        """ 
        Plots and/or saves 2D image using a matplotlib library. Works for structured and unstructured 2D/3D fields. 2D/3D fields need to define plane. This method gives only basic viewing options, for aesthetic and more elaborated output use e.g. VTK field export with 
        postprocessors such as ParaView or Mayavi. Idea from https://docs.scipy.org/doc/scipy/reference/tutorial/interpolate.html#id1

        :param str plane: what plane to extract from field, valid values are 'xy', 'xz', 'yz'
        :param int fieldComponent: component of the field
        :param str colorbar: color bar details. Valid values '' for no colorbar, 'vertical' or 'horizontal'
        :param str title: title
        :param str fileName: if nonempty, a filename is written to the disk, usually png, pdf, ps, eps and svg are supported
        :param bool show: if the plot should be showed
        :param Field warpField: vector field to wrap geometry
        :param float warpScale: warping scale
        :return: handle to matplotlib figure
        """
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        if 0:
            try:
                matplotlib.use('TkAgg')  # Qt4Agg gives an empty, black window
            except ImportError as e:
                log.error('Skipping field2Image2D due to missing modules: %s' % e)
                return None
                # raise
        
        if self.fieldType != FieldType.FT_vertexBased:
            raise apierror.APIError('Only FieldType.FT_vertexBased is now supported')
        
        mesh = self.getMesh()
        numVertices = mesh.getNumberOfVertices()

        indX = 0
        indY = 0
        elev = 0
        if plane == 'xy':
            indX = 0
            indY = 1
            elev = 2
        elif plane == 'xz':
            indX = 0
            indY = 2
            elev = 1
        elif plane == 'yz':
            indX = 1
            indY = 2
            elev = 0
        
        # find eligible vertex points and values
        vx = []
        vy = []
        vertexValue = []
        for i in range(0, numVertices):
            coords = mesh.getVertex(i).getCoordinates()
            if warpField:
                # coords+=warpField.evaluate(coords).getValue()*warpScale
                warpVec = (warpScale * s for s in warpField.evaluate(coords).getValue())
                coords = tuple(map(lambda x, y: x + y, coords, warpVec))
            # print(coords)
            value = self.getRecord(i)[fieldComponent]
            vx.append(coords[indX])
            vy.append(coords[indY])
            vertexValue.append(value)

        if len(vx) == 0:
            log.info('No valid vertex points found, putting zeros on domain 1 x 1')
            for i in range(5):
                vx.append(i % 2)
                vy.append(i/4.)
                vertexValue.append(0)

        # for i in range (0, len(vertexPoints)):
        #     print (vertexPoints[i], vertexValue[i])

        # v = np.array(vertexPoints)
        # vertexValueArr = np.array(vertexValue)
        
        xMin = min(vx)
        xMax = max(vx)
        yMin = min(vy)
        yMax = max(vy)
        
        # print(xMin, xMax, yMin, yMax)
        
        # Create the Triangulation; no triangles so Delaunay triangulation created.
        triang = matplotlib.tri.Triangulation(vx, vy)
        mask = matplotlib.tri.TriAnalyzer(triang).get_flat_tri_mask()
        triang.set_mask(mask)
        # pcolor plot.
        plt.figure()
        plt.gca().set_aspect('equal')
        plt.tricontourf(triang, vertexValue)
        if colorbar:
            plt.colorbar(orientation=colorbar)
        plt.tricontour(triang, vertexValue, colors='k')
        plt.scatter(vx, vy, marker='o', c='k', s=1, zorder=10)
        if title:
            plt.title(title)    
        if fileName:
            plt.savefig(fileName, bbox_inches='tight')
        # if show:
        #     matPlotFig.canvas.draw()
        # return plt

    def field2Image2DBlock(self):
        """
        Block an open window from matPlotLib. Waits until closed.
        """
        import matplotlib.pyplot as plt
        plt.ioff()
        plt.show(block=True)

    def dataDigest(self):
        return mupifquantity.MupifQuantity.dataDigest(self, np.array([self.time.value]), np.frombuffer(bytes(self.time.unit), dtype=np.uint8))

    def toHdf5_split_files(self, fieldPrefix: str, meshPrefix: str, flat=True, heavy=False):
        import h5py
        import shutil
        fDigest = self.dataDigest()
        mDigest = self.getMesh().dataDigest()
        for p in (fieldPrefix, meshPrefix):
            os.makedirs(os.path.dirname(p), exist_ok=True)
        fOut, mOut = fieldPrefix+fDigest, meshPrefix+mDigest
        fg5, mg5 = None, None
        if not os.path.exists(fOut):
            fg5 = h5py.File(fOut, 'w', libver='latest')
            if not flat:
                fg5 = fg5.create_group(f'fields/{fDigest}')
        if not os.path.exists(mOut):
            if not heavy:
                mg5 = h5py.File(mOut, 'w', libver='latest')
                if not flat:
                    mg5.create_group(f'meshes/{mDigest}')
            else:
                mOutTmp = mOut+'~heavy~'
                from . import heavymesh
                with heavymesh.HeavyUnstructuredMesh(h5path=mOutTmp, mode='overwrite') as hMesh:
                    hMesh.fromMeshioMesh(self.getMesh().toMeshioMesh())
                    mDigest = hMesh.dataDigest()
                mOut = meshPrefix+mDigest
                shutil.move(mOutTmp, mOut)
        self._to_hdf5_groups(fg5, mg5, heavy=heavy)
        return {'field': fDigest, 'mesh': mDigest}

    def _to_hdf5_groups(self, fg, mg, heavy, meshLink=None):
        if mg is not None:
            self.getMesh().toHdf5Group(mg)
        if fg is not None:
            self.toHdf5Group(fg, meshLink=None)

    def toHdf5(self, *, fileName: str = None, groupName='component1/part1', h5group=None, heavyMesh=False):
        r"""
        Dump field to HDF5, in a simple format suitable for interoperability (TODO: document).

        :param str fileName: HDF5 file
        :param str groupName:
        :param str h5group: HDF5 group the data will be saved under.

        The HDF hierarchy is like this::

            group
              |
              +--- meshes
              |   +----25aa0aa04457
              |   |   +--- [vertex_coords]
              |   |   +--- [cell_types]
              |   |   \--- [cell_vertices]
              |   +--- 17809e2b86ea
              |      +--- [vertex_coords]
              |      +--- [cell_types]
              |      \--- [cell_vertices]
              +--- fields
                 +--- 1
                 |   +--- -> meshes/25aa0aa04457
                 |   \--- [vertex_values]
                 +--- 2
                 |   +--- -> meshes/17809e2b86ea
                 |   \--- [vertex_values]
                 +--- 3
                     +--- -> meshes/17809e2b86ea
                     \--- [cell_values]


        where ``plain`` names are HDF (sub)groups, ``[bracketed]`` names are datasets, ``{name=value}`` are HDF attributes, ``->`` prefix indicated HDF5 hardlink (transparent to the user); numerical suffixes (``_01``, ...) are auto-allocated. Mesh objects are hardlinked using HDF5 hardlinks if an identical mesh is already stored in the group, based on hexdigest of its full data.

        .. note:: This method has not been tested yet. The format is subject to future changes.
        """
        import h5py
        if fileName is not None:
            if h5group is not None:
                raise ValueError('Only one of *fileName* and *h5group* may be given (not both).')
            hdf = h5py.File(fileName, 'a', libver='latest')
            if groupName not in hdf:
                gg = hdf.create_group(groupName)
            else:
                gg = hdf[groupName]
        elif h5group is not None:
            gg = h5group
        else:
            raise ValueError('One of *fileName* or *h5group* must be given.')
        # raise IOError('Path "%s" is already used in "%s".'%(path,fileName))

        def _lowest(grp, dir, start=1):
            for i in itertools.count(start=start):
                if f'{dir}/{i}' not in grp:
                    return i
        # save mesh (not saved if there already)
        # groupIndex=_lowest(gg,'meshes')
        # newgrp=f'meshes/{_lowest(gg,"meshes")}'
        if 'meshes' not in gg:
            gg.create_group('meshes')
        mh5 = self.getMesh().asHdf5Object(parentgroup=gg['meshes'],heavyMesh=heavyMesh)

        if len(self.value) > 0:
            fieldIndex = _lowest(gg, 'fields')
            fieldGrp = gg.create_group(f'fields/{fieldIndex}')
            self.toHdf5Group(fieldGrp, meshLink=h5py.SoftLink(mh5.name))
        if fileName is not None:
            hdf.close()  # necessary for windows
        return fieldIndex

    def toHdf5Group(self, fieldGrp, meshLink=None):
        if meshLink is not None:
            fieldGrp['mesh'] = meshLink
        fieldGrp.attrs['fieldID'] = self.fieldID.name
        fieldGrp.attrs['valueType'] = self.valueType
        hdf5WriteUnitTime(fieldGrp, self.getUnit(), self.time)
        if self.fieldType == FieldType.FT_vertexBased:
            val = numpy.empty(shape=(self.getMesh().getNumberOfVertices(), self.getRecordSize()), dtype=numpy.float64)
            for vert in range(self.getMesh().getNumberOfVertices()):
                val[vert] = self.getVertexValue(vert).getValue()
            subGrp = 'vertex_values'
            fieldGrp[subGrp] = val
        elif self.fieldType == FieldType.FT_cellBased:
            # raise NotImplementedError("Saving cell-based fields to HDF5 is not yet implemented.")
            val = numpy.empty(shape=(self.getMesh().getNumberOfCells(), self.getRecordSize()), dtype=numpy.float64)
            for cell in range(self.getMesh().getNumberOfCells()):
                val[cell] = self.getCellValue(cell)
            subGrp = 'cell_values'
            fieldGrp[subGrp] = val
        else:
            raise RuntimeError("Unknown fieldType %d." % self.fieldType)
        if isinstance(self.mesh,uniformmesh.UniformRectilinearMesh):
            import h5py
            src=fieldGrp[subGrp]
            # extra dimension for the record, if not scalar
            shape=list(self.mesh.dims)
            if self.getRecordSize()>1: shape=[self.getRecordSize()]+shape
            vl=h5py.VirtualLayout(shape=tuple(reversed(shape)),dtype=numpy.float64)
            vl[:]=h5py.VirtualSource(src)
            fieldGrp.create_virtual_dataset(subGrp+'_3d_view',vl)
            if not self.mesh.is3d():
                assert len(self.mesh.dims)==2
                shape=list(self.mesh.dims)+[1]
                if self.getRecordSize()>1: shape=[self.getRecordSize()]+shape
                vl=h5py.VirtualLayout(shape=tuple(reversed(shape)),dtype=numpy.float64)
                vl[:]=h5py.VirtualSource(src)
                fieldGrp.create_virtual_dataset(subGrp+'_2d_view',vl)

            # if not self.mesh.is3d(): fieldGrp.create_virtual_dataset(subGrp+'_2d_view',vl)
            #else:
            #    vl=h5py.VirtualLayout(shape=tuple(reversed([self.getRecordSize()]+list(self.mesh.dims))),dtype=numpy.float64)
            #    vl[:]=h5py.VirtualSource(src)
            #    fieldGrp.create_virtual_dataset(subGrp+'_3d_view',vl)
        # for compatibility with Hdf5RefQuantity
        fieldGrp[subGrp].attrs['unit'] = str(self.getUnit())

    @staticmethod
    def makeFromHdf5_groups(*, fieldGrp, meshGrp=None, meshCache=None, heavy=False, h5own=False, allowPickle=False):
        '''
        Restore a field from HDF5 groups written by :meth:`toHdf5Group`.

        :param h5py.Group fieldGrp: group of the field
        :param h5py.Group meshGrp: group of its mesh; None to follow the field's ``mesh`` link
        :param dict meshCache: meshes already restored, by their HDF5 path (filled by this call)
        :param bool heavy: refer to the values in the file instead of reading them
        :param bool h5own: the values refer to the file by its path (the field opens it), see :class:`Hdf5OwningRefQuantity`
        :param bool allowPickle: accept unit and time stored pickled, as written by mupif before 2.4 (see
            :func:`hdf5ReadUnitTime`); only for trusted files
        :return: the field
        :rtype: Field
        '''
        import h5py
        f=fieldGrp
        if 'vertex_values' in f:
            fieldType, valDs = FieldType.FT_vertexBased, f['vertex_values']
        elif 'cell_values' in f:
            fieldType, valDs = FieldType.FT_cellBased, f['cell_values']
        else:
            raise ValueError("HDF5/mupif format error: unable to determine field type.")
        fieldID, valueType = DataID(f.attrs['fieldID']), f.attrs['valueType']
        unit, time = hdf5ReadUnitTime(f, allowPickle=allowPickle)
        if meshGrp is not None:
            # creates HeavyUnstructuredMesh if that is the meshGrp storage format
            m = mesh.Mesh.makeFromHdf5group(meshGrp)
        else:
            if 'mesh' not in f:
                raise ValueError('HDF5/mesh: missing attribute')
            link = f.get('mesh', getlink=True)
            if isinstance(link, h5py.SoftLink):
                # assert isinstance(link, (h5py.SoftLink,h5py.HardLink))
                mPath = link.path
                if mPath not in meshCache:
                    meshCache[mPath] = mesh.Mesh.makeFromHdf5group(f['mesh'])
                m = meshCache[mPath]
            elif isinstance(link, h5py.HardLink):
                m = mesh.Mesh.makeFromHdf5group(f['mesh'])
        if not heavy:
            quantity = Quantity(value=np.array(valDs).tolist(), unit=unit)
        else:
            from .heavydata import Hdf5RefQuantity, Hdf5OwningRefQuantity
            # hack
            if fieldGrp.name == '/' or h5own:
                quantity = Hdf5OwningRefQuantity(
                    h5path=valDs.file.filename,
                    h5loc=valDs.name,
                    mode='readonly'
                )
                quantity.openData()
            else:
                quantity = Hdf5RefQuantity(dataset=valDs)
        # no time stored: the field's default time
        return Field(mesh=m, fieldID=fieldID, quantity=quantity, valueType=valueType, fieldType=fieldType, **({} if time is None else dict(time=time)))

    @staticmethod
    def makeFromHdf5(*, fileName: str = None, group: str = 'component1/part1', h5group=None, indices: typing.Optional[typing.List[int]] = None, heavy=False,h5own=False,allowPickle=False):
        """
        Restore Fields from HDF5 file.

        :param str fileName: HDF5 file
        :param str group: HDF5 group the data will be read from (IOError is raised if the group does not exist).
        :return: list of new :obj:`Field` instances
        :param h5group: an open HDF5 group to read from, instead of *fileName*
        :param indices: indices of the fields to read (all fields if None)
        :param bool heavy: the values stay in the file instead of being read (see :meth:`makeFromHdf5_groups`).
            With *fileName*, each field opens the file itself (as with *h5own*), since the file opened here is
            closed before returning; close the fields' data (``field.quantity.closeData()``) when done.
        :param bool h5own: see :meth:`makeFromHdf5_groups`
        :param bool allowPickle: accept unit and time stored pickled, as in files written by mupif before 2.4;
            unpickling runs code chosen by whoever wrote the file, so only use it for trusted files (see
            :func:`hdf5ReadUnitTime`)
        :rtype: [Field,Field,...]
        """
        import h5py
        if fileName is not None:
            if h5group is not None:
                raise ValueError('Only one of *fileName* and *h5group* may be given (not both).')
            hdf = h5py.File(fileName, 'r', libver='latest')
            grp = hdf[group]
            # the fields must not refer to datasets of *hdf*, which is closed below
            if heavy:
                h5own = True
        elif h5group is not None:
            grp = h5group
        else:
            raise ValueError('One of *fileName*, *h5group* must be given.')
        # load mesh and field data from HDF5
        # if indices is None:
        if indices is None:
            if 'fields' in grp: fieldObjs = [obj for obj in grp['fields'].values()]
            else:
                fieldObjs = [grp[f] for f in grp if f.startswith('field_')]
        else:
            fieldObjs = [grp[f'fields/{ix}'] for ix in indices]
        # construct all meshes as mupif objects
        meshes = {}  # maps HDF5 paths to meshes
        # construct all fields as mupif objects
        ret = []
        for f in fieldObjs:
            ret.append(Field.makeFromHdf5_groups(fieldGrp=f, meshGrp=None, meshCache=meshes, heavy=heavy, h5own=h5own, allowPickle=allowPickle))
        if fileName is not None:
            hdf.close()  # necessary for windows
        return ret

    def toMeshioMesh(self):
        return Field.manyToMeshioMesh([self])

    @staticmethod
    # @pydantic.validate_call(config=dict(arbitrary_types_allowed=True))
    def manyToMeshioMesh(
        fields: typing.Sequence[Field]
    ) -> typing.List[Field]:
        import meshio
        if len(fields) == 0:
            raise ValueError('fields must not be enpty.')
        if len(set([f.getMesh() for f in fields])) != 1:
            raise RuntimeError('All fields must share the same mupif.Mesh.')
        msh = fields[0].getMesh()
        points = msh.getVertices()
        cell_data, point_data = {}, {}
        # defined here: https://github.com/nschloe/meshio/blob/6a1b8c4c3db24ea788a8cac00e46c7f9d562e4d0/meshio/_common.py#L189
        points, cells_list = msh.toMeshioPointsCells()
        for f in fields:
            assert f.getFieldType() in (FieldType.FT_vertexBased, FieldType.FT_cellBased)
            ptData = (f.getFieldType() == FieldType.FT_vertexBased)
            rows = (msh.getNumberOfVertices() if ptData else msh.getNumberOfCells())
            cols = f.getRecordSize()
            # sys.stderr.write(f'each record has {cols} components\n')
            # dta=np.ndarray((rows,cols),dtype='float32')
            dta = np.array([f.getRecord(row) for row in range(rows)])
            (point_data if ptData else cell_data)[f.getFieldIDName()] = (dta if ptData else dta.T)
            # print(f.getFieldIDName())
            # print('Is point data?',ptData)
            # print(f.getFieldIDName(),dta.shape)
        return meshio.Mesh(points, cells_list, point_data, cell_data)

    @staticmethod
    def makeFromMeshioMesh(
        input: typing.Union[str, meshio.Mesh],  # could also be buffer, is that useful?
        unit: dict[str, Unit],  # maps field name to Unit
        time: Quantity = Quantity(value=0, unit='s')
    ) -> typing.List[Field]:
        if isinstance(input, str):
            input = meshio.read(input)
        msh = mesh.Mesh.makeFromMeshioPointsCells(input.points, input.cells)
        ret = []
        for data, fieldType in (input.point_data, FieldType.FT_vertexBased), (input.cell_data, FieldType.FT_cellBased):
            for fname, values in data.items():
                # reshape scalar array saved as 1D
                if len(values.shape) == 1:
                    values = np.reshape(values, (-1, 1))
                data_id = None
                try:
                    data_id = DataID[fname]
                except:
                    pass
                if data_id is None:
                    try:
                        data_id = DataID['FID_'+fname]
                    except:
                        pass

                ret.append(Field(
                    mesh=msh,
                    fieldID=data_id,
                    unit=unit.get(fname, None),
                    time=time,
                    valueType=mupifquantity.ValueType.fromNumberOfComponents(values.shape[1]),
                    value=values.tolist(),
                    fieldType=fieldType
                ))
        return ret

    @staticmethod
    def makeFromVtkFile(
        filename: str,
        units: dict[str,Unit]={}, # map field name to unit
        fieldIDs: dict[str,DataID]={}, # map field name to DataID
        time: Quantity=Quantity(value=0,unit='s'),
    ):
        """
        Read the fields of a VTK file: legacy (``.vtk``) or XML (``.vti``, ``.vtr``, ``.vts``, ``.vtp``, ``.vtu``).
        Only image data (structured points, ``.vti``) are converted, to fields on a
        :class:`~mupif.uniformmesh.UniformRectilinearMesh`; other data raise ValueError (for unstructured grids, use
        meshio and :meth:`makeFromMeshioMesh`).

        :param str filename: the file
        :param dict units: unit of each array, by name (dimensionless if not given)
        :param dict fieldIDs: :class:`DataID` of each array, by name; ``DataID['FID_'+name]`` if not given
        :param time: time of the fields
        :return: one field per point or cell array
        :rtype: list of Field
        """
        if not os.path.exists(filename): raise RuntimeError(f'File "{filename}" does not exist.')
        import vtk
        ext=os.path.splitext(filename)[1]
        if ext=='.vtk':
            r0=vtk.vtkDataReader()
            r0.SetFileName(filename)
            if r0.IsFileStructuredPoints(): reader=vtk.vtkStructuredPointsReader()
            elif r0.IsFileUnstructuredGrid(): reader=vtk.vtkUnstructuredGridReader()
            elif r0.IsFileStructuredGrid(): reader=vtk.vtkStructuredGridReader()
            elif r0.IsFilePolyData(): reader=vtk.vtkPolyDataReader()
            elif r0.IsFileRectilinearGrid(): reader=vtk.vtkRectilinearGridReader()
            else: raise RuntimeError(f'Unable to determine VTK data contained in legacy-format file {filename}.')
            reader.ReadAllScalarsOn()
            reader.ReadAllVectorsOn()
            reader.ReadAllTensorsOn()
            reader.ReadAllFieldsOn()
        # XML formats (the legacy readers do not read them)
        elif ext=='.vti': reader=vtk.vtkXMLImageDataReader()
        elif ext=='.vtp': reader=vtk.vtkXMLPolyDataReader()
        elif ext=='.vtr': reader=vtk.vtkXMLRectilinearGridReader()
        elif ext=='.vts': reader=vtk.vtkXMLStructuredGridReader()
        elif ext=='.vtu': reader=vtk.vtkXMLUnstructuredGridReader()
        else: raise ValueError(f'Unhandled VTK extension "{ext}".')
        reader.SetFileName(filename)
        reader.Update()
        dta=reader.GetOutput()
        def _getFieldID(name):
            if name in fieldIDs: return fieldIDs[name]
            try: return DataID['FID_'+name]
            except KeyError: pass
            raise RuntimeError(f'Unknown FieldID for field name "{name}" (must be passed through *fieldIDs* or found as DataID["FID_{name}"].)')
        # structured points (legacy) are image data, which the XML reader gives
        if isinstance(dta,vtk.vtkImageData):
            lastIx=(2 if dta.GetDimensions()[2]==1 else 3)
            msh=uniformmesh.UniformRectilinearMesh(dims=dta.GetDimensions()[:lastIx],origin=dta.GetOrigin()[:lastIx],spacing=dta.GetSpacing()[:lastIx])
            ret=[]
            for aarr,fieldType in [(dta.GetCellData(),FieldType.FT_cellBased),(dta.GetPointData(),FieldType.FT_vertexBased)]:
                for ia in range(aarr.GetNumberOfArrays()):
                    name=aarr.GetArrayName(ia)
                    arr=np.array(aarr.GetArray(ia))
                    if arr.ndim==1:
                        valueType=mupifquantity.ValueType.Scalar
                        arr=arr[:,np.newaxis]
                    else:
                        arr=arr.ravel('F').reshape(arr.shape[0],-1)
                        valueType=mupifquantity.ValueType.fromNumberOfComponents(arr.shape[-1])
                    ret.append(Field(mesh=msh,fieldID=_getFieldID(name),value=arr,unit=units.get(name,''),time=time,valueType=valueType,fieldType=fieldType))
            return ret
        elif isinstance(dta,vtk.vtkUnstructuredGrid):
            raise ValueError('Reading UnstructuredMesh via VTK is not supported; use makeFromMeshioMesh instead.')
        else: raise ValueError(f'Unhandled VTK type "{dta.__class__}".')

    def _sum(self, other, sign1, sign2):
        """
        Should return a new instance. As deep copy is expensive,
        this operation should be avoided. Better to modify the field values.
        """
        raise TypeError('Not supported')
 
    def inUnitsOf(self, *units):
        """
        Should return a new instance. As deep copy is expensive,
        this operation should be avoided. Better to use convertToUnits method
        performing in place conversion.
        """
        raise TypeError('Not supported')

    def copyToHeavy(self,h5grp):
        return self.toHdf5(h5group=h5grp,heavyMesh=False)

