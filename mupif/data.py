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

import Pyro5.api
import json
import pprint
import copy
import typing
from .baredata import BareData, ObjectBase
from typing import Optional
from . import dataid
from . import meta

import pydantic


@Pyro5.api.expose
class WithMetadata(ObjectBase):
    """
    Class representing a base Mupif object, with metadata.
    """

    metadata: meta.BaseMeta=meta.BaseMeta() # dict = pydantic.Field(default_factory=dict)



    # def _ensureMetadata(self,**kw):

    _MISSING = object()

    def _metadataPath(self, key):
        """
        Follow the dotted *key* through the metadata: fields and keys not declared of metadata models (see
        :class:`mupif.meta.BaseMeta`), keys of dictionaries.

        :return: the value, or :attr:`_MISSING` if a key on the way is missing, or a value on the way is None or
                 neither a model nor a dictionary (e.g. a model without ``Solver`` for ``Solver.Version_date``)
        """
        d = self.metadata
        for k in key.split('.'):
            if isinstance(d, meta.BaseMeta) and k in d: d = d[k]
            elif isinstance(d, dict) and k in d: d = d[k]
            else: return WithMetadata._MISSING
        return d

    def getMetadata(self, key, default=None):
        """
        Returns metadata associated to given key (a copy: changing it does not change the metadata).

        :param str key: the key, nested keys separated by dots (``Execution.Status``)
        :param default: value returned when the key is missing (also below a missing key or below None); if None,
                        KeyError is raised instead
        :return: the value
        :raises KeyError: the key is missing and *default* is None
        """
        d = self._metadataPath(key)
        if d is WithMetadata._MISSING:
            if default is not None:
                return default
            raise KeyError(key)
        # copy just the value (the whole metadata used to be deep-copied at every call)
        return copy.deepcopy(d)

    def getAllMetadata(self):
        """
        :rtype: dict
        """
        # return copy.deepcopy(self.metadata)
        if self.metadata is None: return None
        return self.metadata.model_dump(mode='json')

    def hasMetadata(self, key):
        """
        Returns true if key defined (all keys on its path exist and none of the values on the way is None).

        It used to raise TypeError for a key below None, and to give True for a key below a missing key if the last
        key existed at a higher level (``Missing.Name`` with ``Name`` defined).

        :param str key: the key, nested keys separated by dots
        :return: true if key defined, false otherwise
        :rtype: bool
        """
        return self._metadataPath(key) is not WithMetadata._MISSING

    def printMetadata(self, nonEmpty=False):
        """ 
        Print all metadata
        :param bool nonEmpty: Optionally print only non-empty values
        :return: None
        :rtype: None
        """
        pprint.pprint(self.getAllMetadata())

    def setMetadata(self, key, val):
        """
        Sets metadata associated to given key; the value is validated (``validate_assignment`` of
        :class:`mupif.meta.BaseMeta`).

        Missing keys on the path are created (a declared nested model from an empty dictionary: one with required
        fields, e.g. ``Solver``, cannot be created so, set it whole with :meth:`updateMetadata`); other keys at the
        same level are kept. (``setMetadata('Foo.a', 1); setMetadata('Foo.b', 2)`` used to leave
        ``Foo == {'b': 2}`` for a key ``Foo`` not declared.)

        :param str key: the key, nested keys separated by dots
        :param val: any type
        :raises pydantic.ValidationError: *val* is not valid for the field
        :raises KeyError: a value on the path is neither a metadata model nor a dictionary
        """
        keys = key.split('.')
        elem = self.metadata
        for i, k in enumerate(keys[:-1]):
            child = elem[k] if k in elem else None
            if child is None:
                elem[k] = {}
                # read back: a declared nested model is created from the dictionary by validation
                child = elem[k]
            if not isinstance(child, (meta.BaseMeta, dict)):
                raise KeyError(f'{".".join(keys[:i+1])} is a {type(child).__name__}, not metadata: cannot set {key}')
            elem = child
        elem[keys[-1]] = val

    @pydantic.validate_call
    def updateMetadata(self, md: meta.BaseMeta|dict|None):
        """ 
        Updates metadata's dictionary with a given dictionary
        """
        if md is None: return
        # merge metadata
        if self.metadata: self.metadata=self.metadata.__class__.model_validate(meta._mergedDicts(self.metadata,md))
        # no metadata yet: create the correct instance type, assign
        else: meta._setOptionalField(self,'metadata',md)

    def validateMetadata(self, template=None):
        """
        Validates metadata's dictionary with a given dictionary
        :param dict template: Schema for json template
        """
        ## XXX: this can be entirely skipped, it will always pass
        self.metadata.__class__.model_validate(self.metadata.model_dump())
        
    def __str__(self):
        """
        Returns printable string representation of an object.
        :return: string
        """
        return str(self.__dict__)

    def toJSON(self, indent=4):
        """
        By default, the JSON encoder only understands native Python data types (str, int, float, bool, list, tuple, and dict). Other classes need 
        JSON serialization method
        :return: string
        """
        return json.dumps(self.metadata, default=lambda o: o.__dict__, sort_keys=True, indent=indent)
    
    def toJSONFile(self, filename, indent=4):
        with open(filename, "w") as f:
            json.dump(self.metadata, f, default=lambda o: o.__dict__, sort_keys=True, indent=indent)


@Pyro5.api.expose
class Data(WithMetadata, BareData):
    """Base class for objects which have metadata and are baredata (serializable)."""
    pass

class Process(BareData,WithMetadata):
    """Base class for objects which have moetadata but are not baredata (non-serializable)."""
    pass


@Pyro5.api.expose
class DataList(Data):
    objs: typing.List[Data]
    dataID: typing.Optional[dataid.DataID] = dataid.DataID.ID_None
    @staticmethod
    def _seqTypes(seq): return [f'{t.__module__}.{t.__class__.__name__}' for t in seq]

    def __init__(self,*args,**kw):
        if len(args)>1: raise ValueError('Only one non-keyword argument is accepted')
        if len(args)==1:
            if not isinstance(args[0],(list,tuple)): raise ValueError(f'Argument must be a list or tuple (not a {type(args[0])}).')
            if 'objs' in kw: raise ValueError('Both non-keyword sequence and *objs* were specified.')
            kw['objs'] = args[0]
        super().__init__(**kw)
        tset = set(DataList._seqTypes(kw['objs']))
        assert len(tset) <= 1
        # self.dataID = tset.pop()
        self.objs = kw['objs']

    @pydantic.field_validator('objs')
    def objs_validator(cls, v):
        # if ft:=[e for e in v if not isinstance(e,Data)]: raise ValueError(f'Some objects in the sequence are not a Data (foreign types: {", ".join([t.__module__+t.__class__.__name__ for t in ft])})')
        if len(tset := set(DataList._seqTypes(v))) > 1:
            raise ValueError(f'Multiple Data subclasses in sequence, must be only one ({", ".join([t for t in tset])}).')

    def getItems(self):
        return self.objs

    def getItem(self, i):
        return self.objs[i]

    def getDataID(self):
        return self.dataID



