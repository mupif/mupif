# 
#           MuPIF: Multi-Physics Integration Framework 
#               Copyright (C) 2010-2014 Borek Patzak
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
import math
import itertools
from . import bbox
from . import localizer
import Pyro5
import pydantic
import deprecated
import sys
import numpy
import logging
import collections

debug = 0
refineLimit = 400  # refine cell if number of items exceeds this treshold value
#: Octants of this level are not divided any more: they keep any number of items (for example coincident vertices,
#: which no subdivision can separate).
maxSubdivLevel=10

log=logging.getLogger(__name__)

ItemBbox=collections.namedtuple('ItemBBox','item bbox')


def _itemArray(items):
    """
    The items as a 1D array: integer if they are integers (such as cell or vertex numbers), else of objects.

    :param items: sequence of the items
    :rtype: numpy.ndarray
    """
    if isinstance(items, range):
        return numpy.arange(items.start, items.stop, items.step, dtype=numpy.int64)
    if not isinstance(items, numpy.ndarray): items = list(items)
    try:
        arr = numpy.array(items)
        if arr.ndim == 1 and arr.dtype.kind in 'iuO':
            return arr
    except (ValueError, TypeError): pass  # ragged (such as tuples of different lengths)
    ret = numpy.empty(len(items), dtype=object)
    for i, it in enumerate(items): ret[i] = it  # tuples stay objects, not rows
    return ret


Octant=None # set in mp.utils.accel(), called from mupif.__init__

class Octant_py(object):
    """
    Defines Octree Octant (Octant_py): a cell containing either terminal data or its child octants.
    Octree is used to partition space by recursively subdividing the root cell 
    (square or cube) into octants. Octants can be terminal (containing the data) 
    or can be further subdivided into children octants.
    Each terminal octant contains the objects with bounding box within the octant.

    .. automethod:: __init__
    """

    def __init__(self, *, octree, parent, origin, size, level):
        """
        The contructor. Octant_py class contains:

        * data: the indexed objects (cells, vertices, etc) of a terminal octant, with their bounding boxes (see
          :attr:`data`); they are kept as numpy arrays (see :meth:`_arrays`)
        * children: Container storing the children octants (if not terminal). 
        * octree: Link to octree object 
        * parent: Link to parent Octant_py
        * origin: Coordinates of Octant_py lower left corner
        * size: Dimension of Octant_py

        :param Octree octree: Link to octree object 
        :param Octree parent: Link to parent Octant_py
        :param tuple origin: coordinates of octant lower left corner
        :param float size: Size (dimension) of receiver
        """
        self.children = []
        self.octree = octree
        self.parent = parent
        self.origin = origin
        self.size = size
        self.bbox = None
        self.level = level
        # the receiver's box as arrays, for the vectorised tests (see _hits)
        self._ll = numpy.array(origin, dtype=float)
        self._ur = self._ll+size*numpy.array(octree.mask, dtype=bool)
        self._flatChildren = None
        self._clearData()
        if debug: print(f'Octree {level=} init: {origin=}, {size=}')

    def _clearData(self):
        """
        Empties the receiver's items. A terminal octant keeps them in three ways, merged by :meth:`_arrays`
        when they are needed: the merged arrays, blocks of arrays added by :meth:`insertArrays`, and lists
        of the items added one by one by :meth:`insert` (so that a single insertion does not copy arrays).
        """
        self._items, self._itemsLL, self._itemsUR = None, None, None
        self._blocks = []
        self._single = ([], [], [])
        self._count = 0

    def _arrays(self):
        """
        The receiver's items and their boxes, merged into arrays (and kept so).

        :return: items (1D array, numeric or of objects), lower and upper corners of their boxes (``(n,3)``
            arrays); ``None`` for an octant without items
        :rtype: (numpy.ndarray, numpy.ndarray, numpy.ndarray) or None
        """
        parts = [] if self._items is None else [(self._items, self._itemsLL, self._itemsUR)]
        if not self._blocks and not self._single[0]:
            return parts[0] if parts else None
        parts.extend(self._blocks)
        items, lls, urs = self._single
        if items:
            parts.append((_itemArray(items), numpy.array(lls, dtype=float), numpy.array(urs, dtype=float)))
        self._items, self._itemsLL, self._itemsUR = (numpy.concatenate([p[i] for p in parts]) for i in range(3))
        self._blocks = []
        self._single = ([], [], [])
        return self._items, self._itemsLL, self._itemsUR

    @property
    def data(self):
        """
        The items of a terminal octant, with their boxes (built on each access: for inspection).

        :rtype: list(ItemBbox)
        """
        arrs = self._arrays()
        if arrs is None: return []
        return [ItemBbox(it, bbox.BBox(tuple(l), tuple(u))) for it, l, u in zip(*(a.tolist() for a in arrs))]

    def _hits(self, ll, ur):
        """
        Which of the boxes intersect the receiver, as :meth:`containsBBox` tells it for one box.

        :param numpy.ndarray ll: lower corners, ``(n,3)``
        :param numpy.ndarray ur: upper corners, ``(n,3)``
        :rtype: numpy.ndarray of bool
        """
        return numpy.all(ll <= self._ur, axis=1) & numpy.all(self._ll <= ur, axis=1)

    def childrenIJK(self):
        """
        Returns iterator over receiver children

        :return: iterator over 3-tuples with child indices; functionally equivalent to 3 nested loops, a bit faster and more readable.
        """
        return itertools.product(range(self.octree.mask[0]+1), range(self.octree.mask[1]+1), range(self.octree.mask[2]+1))

    def isTerminal(self):
        """
        :return: True if octree is the terminal cell
        """
        return len(self.children) == 0

    def divide(self):
        """
        Divides the receiver locally, creating child octants.
        """
        # if debug: print("Dividing locally: self ", self.getBBox(), " mask:", self.octree.mask)
        if not self.isTerminal(): raise RuntimeError("Could not divide non-terminal octant (programming error)")
        if self.level>maxSubdivLevel: raise RuntimeError(f'Subdivision {maxSubdivLevel=} reached. ?!')
        self.children = []
        self._flatChildren = None
        for i in range(self.octree.mask[0]+1):
            self.children.append([])
            for j in range(self.octree.mask[1]+1):
                self.children[i].append([])
                for k in range(self.octree.mask[2]+1):
                    origin = (self.origin[0]+i*self.size/2., self.origin[1]+j*self.size/2., self.origin[2]+k*self.size/2.)
                    self.children[i][j].append(Octant_py(octree=self.octree, parent=self, origin=origin, size=self.size/2., level=self.level+1))
                    if debug:
                        print("  Children: ", self.children[i][j][k].getBBox())

    def getBBox(self):
        """ 
        :return: Receiver's BBox
        :rtype: bbox.BBox
        """
        if self.bbox: return self.bbox
        # create self bbox
        cc = [0, 0, 0]
        for i in range(3):
            if self.octree.mask[i]:
                cc[i] = self.origin[i]+self.size
            else:
                cc[i] = self.origin[i]
        self.bbox=bbox.BBox(tuple(self.origin), tuple(cc))  # create self bbox
        return self.bbox

    def containsBBox(self, _bbox):
        """ 
        :return: True if BBox contains or intersects the receiver.
        """
        return self.getBBox().intersects(_bbox)

    def insert(self, item, bbox):
        """
        Insert given object into receiver container. 
        Object is inserted only when its bounding box intersects the bounding box of the receiver.
        If the number of stored objects exceeds the limit, the receiver is adaptively refined and 
        objects distributed to children octants.

        :param object item: object to insert
        :param bbox.BBox bbox: bounding box of the object (3D)
        """
        if self.containsBBox(bbox):
            if self.isTerminal():
                for lst, val in zip(self._single, (item, bbox.coords_ll, bbox.coords_ur)): lst.append(val)
                self._count += 1
                self._divideIfFull()
            else:
                for child in self._childList():
                    child.insert(item, bbox)

    def insertArrays(self, items, ll, ur):
        """
        Inserts many objects at once: the vectorised :meth:`insert`. The arrays are kept by the octants
        (indexed, not copied, when all boxes intersect the receiver): the caller must not modify them.

        :param numpy.ndarray items: the objects, 1D array (numeric or of objects)
        :param numpy.ndarray ll: lower corners of their boxes, ``(n,3)``
        :param numpy.ndarray ur: upper corners of their boxes, ``(n,3)``
        """
        hit = self._hits(ll, ur)
        if not hit.all():
            items, ll, ur = items[hit], ll[hit], ur[hit]
        if len(items) == 0: return
        if self.isTerminal():
            self._blocks.append((items, ll, ur))
            self._count += len(items)
            self._divideIfFull()
        else:
            for child in self._childList():
                child.insertArrays(items, ll, ur)

    def _divideIfFull(self):
        """
        Divides the receiver, a terminal octant, when it has more than :data:`refineLimit` items and is above
        :data:`maxSubdivLevel`, and moves its items to the children.
        """
        if self._count <= refineLimit or self.level >= maxSubdivLevel: return
        if debug: print(f'Octant_py insert: {refineLimit=} reached ({self._count=}), subdividing...')
        items, ll, ur = self._arrays()
        self._clearData()
        self.divide()
        for child in self._childList():
            child.insertArrays(items, ll, ur)

    def _childList(self):
        """
        :return: the children octants, as :meth:`childrenIJK` orders them (cached after :meth:`divide`)
        :rtype: list(Octant_py)
        """
        if self._flatChildren is None:
            self._flatChildren = [self.children[i][j][k] for i, j, k in self.childrenIJK()]
        return self._flatChildren

    #def delete(self, item, itemBBox=None):
    #    """
    #    Deletes/removes the given object from receiver
    #
    #    :param object item: object to remove
    #    :param bbox.BBox itemBBox: Optional parameter to specify bounding box of the object to be removed
    #    """
    #    if itemBBox is None:
    #        itemBBox = item.getBBox()
    #    if self.containsBBox(itemBBox):
    #        if self.isTerminal():
    #            self.data.remove(item)
    #        else:
    #            for i, j, k in self.childrenIJK():
    #                self.children[i][j][k].remove(item, itemBBox)

    def getItemsInBBox(self, itemSet: set, bbox: bbox.BBox):
        """ 
        Adds the objects whose boxes intersect the given bounding box to *itemSet*.

        :param set itemSet: set receiving the objects matching the criteria
        :param bbox.BBox bbox: target bounding box (3D)
        """ 
        if self.containsBBox(bbox):
            if self.isTerminal():
                arrs = self._arrays()
                if arrs is None: return
                items, ll, ur = arrs
                hit = numpy.all(ll <= bbox.coords_ur, axis=1) & numpy.all(numpy.array(bbox.coords_ll) <= ur, axis=1)
                # tolist: python objects (int rather than numpy.int64)
                itemSet.update(items[hit].tolist())
            else:
                for child in self._childList():
                    child.getItemsInBBox(itemSet, bbox)

    def insertCellArrayChunk(self,vertices,cellData,cellOffset,mesh):
        from . import cellgeometrytype
        icd=0
        cellNo=cellOffset
        while True:
            cell=mesh.getCell(cellNo)
            self.insert(cellNo,cell.getBBox())
            icd+=cell.getNumberOfVertices()+1
            cellNo+=1
            if icd>=cellData.shape[0]: break


class Octree(localizer.Localizer):
    """
    An octree is used to partition space by recursively subdividing the root cell (square or cube) into octants. Octants can be terminal (containing the data) or can be further subdivided into children octants partitioning the parent. Each terminal octant contains the objects with bounding box within the octant. Octree contains at least one octant, called root octant, with geometry large enough to contain all potential objects. Such a partitiong can significantly speed up spatial serches on objects.
    
    Each object that can be inserted is assumed to provide getBBox() returning its bounding box.

    Octree implementation supports 1D, 2D and 3D setting. This is controlled by Octree mask. Octree mask is a tuple containing 0 or 1 values. If corresponding mask value is nonzero, receiver is subdivided in corresponding coordinate direction. 
    
    .. automethod:: __init__
    """
    def __init__(self, origin, size, mask):
        """
        The constructor.

        The octants are always three-dimensional. A 1D or 2D octree (*origin* with 1 or 2 coordinates) is padded
        to 3D: the missing coordinates are 0 and not subdivided, and the bounding boxes inserted or queried are
        padded by :meth:`_bbox3d`.

        :param tuple origin: coordinates of lower left corner of the root octant.
        :param float size: dimension (size) of the root octant
        :param tuple mask: boolean tuple, where true values determine the coordinate indices in which octree octants are subdivided
        """
        #: number of coordinates of the indexed space (1, 2 or 3)
        self.dim = len(origin)
        if not 1 <= self.dim <= 3 or len(mask) != self.dim:
            raise ValueError(f'Octree: origin {tuple(origin)} and mask {tuple(mask)} must have the same length, 1 to 3.')
        self.mask = tuple(mask)+(False,)*(3-self.dim)
        origin = tuple(float(c) for c in origin)+(0.,)*(3-self.dim)
        if self.dim<3:
            log.info(f'{origin=}, using py-based octant')
            self.root=Octant_py(octree=self, parent=None, origin=origin, size=size, level=0)
        else:
            log.info(f'{origin=}, FAST')
            self.root=Octant(octree=self, parent=None, origin=numpy.array(origin), size=size, level=0)

    def _bbox3d(self, box):
        """
        The 3D box used in the octants for *box*. The coordinates of the indexed space (:attr:`dim`) are taken
        from *box*; the others, and those *box* does not have, are unbounded: a 2D box matches any coordinate
        the space does not have, and a 3D query of a 2D space ignores its third coordinate.

        :param bbox.BBox box: box of an item or of a query
        :return: *box* itself if the space and the box are 3D, else a 3D box
        :rtype: bbox.BBox
        """
        n = len(box.coords_ll)
        if n == 3 and self.dim == 3:
            return box
        inf = float('inf')
        ll = [box.coords_ll[i] if i < min(n, self.dim) else -inf for i in range(3)]
        ur = [box.coords_ur[i] if i < min(n, self.dim) else inf for i in range(3)]
        return bbox.BBox(tuple(ll), tuple(ur))

    def insert(self, item, bbox):
        """
        Inserts given object into octree.
        See :func:`Octant.insert`
        """
        self.root.insert(item, self._bbox3d(bbox))

    def insertArrays(self, items, ll, ur):
        """
        Inserts many objects at once, with their boxes given as arrays: much faster than calling :meth:`insert`
        for each of them. The boxes are padded to 3D as :meth:`_bbox3d` pads them.

        :param items: the objects: a 1D array or a sequence (such as ``range``), one per box
        :param ll: lower corners of the boxes, one row per object (with 1 to 3 coordinates)
        :param ur: upper corners of the boxes, like *ll*
        :raises ValueError: if the shapes do not match
        """
        ll, ur = numpy.array(ll, dtype=float, ndmin=2), numpy.array(ur, dtype=float, ndmin=2)
        items = _itemArray(items)
        if ll.ndim != 2 or ll.shape != ur.shape or not 1 <= ll.shape[1] <= 3 or items.shape != (ll.shape[0],):
            raise ValueError(f'Octree.insertArrays: {items.shape=}, {ll.shape=} and {ur.shape=} do not match.')
        n, d = ll.shape
        if n == 0: return
        if d != 3 or self.dim != 3:
            m = min(d, self.dim)
            ll3, ur3 = numpy.full((n, 3), -numpy.inf), numpy.full((n, 3), numpy.inf)
            ll3[:, :m], ur3[:, :m] = ll[:, :m], ur[:, :m]
            ll, ur = ll3, ur3
        if hasattr(self.root, 'insertArrays'):
            self.root.insertArrays(items, ll, ur)
        else:  # an octant without the vectorised insertion (mupif-accel)
            for it, l, u in zip(items.tolist(), ll.tolist(), ur.tolist()):
                self.root.insert(it, bbox.BBox(tuple(l), tuple(u)))

    def insertCellArrayChunk(self,vertices,cellData,cellOffset,mesh):
        if self.dim==3:
            self.root.insertCellArrayChunk(vertices,cellData,cellOffset,mesh)
            return
        # the octant would insert the cells' 1D or 2D boxes unpadded
        icd=0
        cellNo=cellOffset
        while icd<cellData.shape[0]:
            cell=mesh.getCell(cellNo)
            self.insert(cellNo,cell.getBBox())
            icd+=cell.getNumberOfVertices()+1
            cellNo+=1

    #def delete(self, item):
    #    """
    #    Removes the given object from octree.
    #    See :func:`Octant.delete`
    #    """
    #    self.root.delete(item)

    @pydantic.validate_call(config=dict(allow_arbitrary_types=True))
    def getItemsInBBox(self, bbox: bbox.BBox):
        """
        Returns the set of objects inside the given bounding box. 
        See :func:`Octant.getItemsInBBox`
        """
        answer = set()
        # answer = []
        if debug:
            print("Octree: Looking for items containing bbox:", bbox)
        self.root.getItemsInBBox(answer, self._bbox3d(bbox))
        if debug:
            print("Octree: Items found:", answer)
        return answer

