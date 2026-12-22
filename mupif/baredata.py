import enum
import pickle
import serpent
import dataclasses
import importlib
import typing
import numpy
import numpy as np
import Pyro5.api
import sys
import builtins

import pydantic
import pydantic_core

try:
    import astropy.units
except Exception:
    astropy = None

from typing import Generic, TypeVar

pyd_v0,pyd_v1=pydantic.__version__.split('.')[0:2]
if pyd_v0!='2' and int(pyd_v1)<0:
    raise RuntimeError(f'Pydantic version 2.0.0 or later is required for mupif (upgrade via "pip3 install \'pydantic>=2.0.0\'" or similar); current pydantic version is {pydantic.__version__}')


def _isTrustedModule(mod):
    '''
    :param str mod: module name
    :return: whether *mod* is part of mupif (and so may be imported on behalf of received data)
    :rtype: bool
    '''
    return mod == 'mupif' or mod.startswith('mupif.')


def _allSubclasses(klass):
    '''
    :param type klass: class
    :return: all subclasses of *klass* defined so far, recursively, each once
    :rtype: list[type]
    '''
    ret, todo = [], [klass]
    while todo:
        for sub in todo.pop().__subclasses__():
            if sub not in ret:
                ret.append(sub)
                todo.append(sub)
    return ret


#: names (as written in ``__class__``) of the classes :func:`resolveClass` resolves; rebuilt by
#: :func:`_indexClasses` when a name is not found, as classes may be defined after it was built
_classIndex = {}


def _indexClasses():
    '''
    Rebuild :data:`_classIndex` from the subclasses of :class:`BareData` and :class:`enum.Enum` which exist now,
    under both spellings of their names: ``module:qualname`` (current) and ``module.name`` (older).
    '''
    index = {}
    for k in _allSubclasses(BareData) + _allSubclasses(enum.Enum):
        index[k.__module__+':'+k.__qualname__] = k
        index.setdefault(k.__module__+'.'+k.__name__, k)
    index['numpy.ndarray'] = numpy.ndarray
    if astropy:
        index['astropy.units.Unit'] = astropy.units.Unit
        index['astropy.units.Quantity'] = astropy.units.Quantity
    _classIndex.clear()
    _classIndex.update(index)


def resolveClass(name):
    '''
    Find the class of a serialized object, by the name in its ``__class__`` key.

    Serialized objects come from other processes, which need not be trusted, so the name is never used to import an
    arbitrary module (its import code would run) or to reach an arbitrary object (such as ``os.system``). It must
    name one of:

    * a subclass of :class:`BareData` or of :class:`enum.Enum` already defined in this process; a module of mupif
      itself (``mupif.*``) is imported if needed (e.g. for a class in a module not imported by ``import mupif``);
    * ``numpy.ndarray``, ``astropy.units.Unit`` or ``astropy.units.Quantity``, which :meth:`BareData.to_dict`
      writes for attributes of these types.

    :param str name: ``module:qualname`` or ``module.name``
    :return: the class
    :rtype: type
    :raises ValueError: *name* is none of these classes
    '''
    if not isinstance(name, str):
        raise ValueError(f'Refusing to deserialize: class name {name!r} is not a string.')
    if name not in _classIndex:
        _indexClasses()
        mod = name.split(':', 1)[0] if ':' in name else name.rsplit('.', 1)[0]
        if name not in _classIndex and _isTrustedModule(mod) and mod not in sys.modules:
            try:
                importlib.import_module(mod)
            except ImportError:
                pass
            _indexClasses()
    if (k := _classIndex.get(name)) is None:
        raise ValueError(f'Refusing to deserialize class {name!r}: only mupif data (BareData), enumerations, numpy arrays and astropy units and quantities are accepted.')
    return k


def resolveType(mod, name):
    '''
    Find a class sent as a value (Pyro sends a ``type`` as its module and name, e.g. the *classinfo* argument of
    :meth:`ObjectBase.isInstance`).

    As in :func:`resolveClass`, the names are never used to import arbitrary modules or to reach arbitrary objects.
    Accepted are: classes accepted by :func:`resolveClass`, built-in classes (``int``, ``str``, ...) and classes
    defined in mupif itself.

    :param str mod: module of the class
    :param str name: name of the class
    :return: the class
    :rtype: type
    :raises ValueError: the names are none of these classes
    '''
    if not isinstance(mod, str) or not isinstance(name, str):
        raise ValueError(f'Refusing to deserialize type: {mod!r}.{name!r} are not strings.')
    if mod == 'builtins' and isinstance(t := getattr(builtins, name, None), type):
        return t
    try:
        return resolveClass(mod+'.'+name)
    except ValueError:
        pass
    if _isTrustedModule(mod):
        try:
            t = getattr(importlib.import_module(mod), name, None)
        except ImportError:
            t = None
        if isinstance(t, type) and _isTrustedModule(t.__module__):
            return t
    raise ValueError(f'Refusing to deserialize type {mod}.{name}: only built-in classes and classes of mupif are accepted.')


def addPydanticInstanceValidator(klass, makeKlass=None):
    def klass_validate(v):
        if isinstance(v, klass): return v
        if makeKlass: return makeKlass(v)
        else: raise ValueError(f'Instance of {klass.__name__} required (not a {type(v).__name__}).')
    @classmethod
    def klass_get_pydantic_core_schema(cls, source, handler: pydantic.GetCoreSchemaHandler) -> pydantic.GetCoreSchemaHandler:
        return pydantic_core.core_schema.no_info_plain_validator_function(klass_validate)
    klass.__get_pydantic_core_schema__ = klass_get_pydantic_core_schema

class ObjectBase(pydantic.BaseModel,extra='forbid'):
    """Basic configuration of pydantic.BaseModel, common to BareData and also WithMetadata"""

    @Pyro5.api.expose
    @pydantic.validate_call
    def isInstance(self, classinfo: typing.Union[type, typing.Tuple[type, ...]]):
        return isinstance(self, classinfo)

class Utility(ObjectBase):
    '''
    Base class existing for hieararchy structure only. Derived classes provide some
    functionality which does not fit into Process or BareData/Data.
    '''

@Pyro5.api.expose
class BareData(ObjectBase):
    """
    Base class for all serializable (baredata) objects; all objects which are sent over the wire via python must be recursively baredata, basic structures thereof (tuple, list, dict) or primitive types. There are some types handled in a special way, such as enum.IntEnum. Instance is reconstructed by classing the ``__new__`` method of the class (bypassing constructor) and processing ``dumpAttrs``:

    """
    model_config = pydantic.ConfigDict(extra='forbid')

    # don't pickle attributes starting with underscore
    def __getstate__(self):
        s = super().__getstate__()
        sd = s['__dict__']
        for k in list(sd.keys()):
            if k.startswith('_'):
                sd[k] = None  # del sd[k]
        return s

    def preDumpHook(self):
        'No-op in BareData. Reimplement in derived classes which need special care before being serialized.'
        pass

    def to_dict(self, clss=None):
        def _handle_attr(attr, val, clssName):
            if isinstance(val, list): return [_handle_attr('%s[%d]' % (attr, i), v, clssName) for i, v in enumerate(val)]
            elif isinstance(val, tuple): return tuple([_handle_attr('%s[%d]' % (attr, i), v, clssName) for i, v in enumerate(val)])
            elif isinstance(val, dict): return dict([(k, _handle_attr('%s[%s]' % (attr, k), v, clssName)) for k, v in val.items()])
            elif isinstance(val, BareData): return val.to_dict()
            elif isinstance(val, enum.Enum): return enum_to_dict(val)
            # explicitly don't handle subtypes
            elif type(val) == numpy.ndarray: return {'__class__': 'numpy.ndarray', 'arr': val.tolist(), 'dtype': str(val.dtype)}
            elif astropy and isinstance(val, astropy.units.UnitBase): return {'__class__': 'astropy.units.Unit', 'unit': val.to_string()}
            elif astropy and isinstance(val, astropy.units.Quantity):
                return {
                    '__class__': 'astropy.units.Quantity',
                    'value': _handle_attr('value', np.array(val.value), val.__class__.__name__),
                    'unit': val.unit.to_string()
                }
            elif val.__class__.__module__.startswith('mupif.'):
                raise RuntimeError('%s.%s: type %s does not derive from BareData.' % (clssName, attr, val.__class__.__name__))
            else:
                return val
        import enum
        if not isinstance(self, BareData): raise RuntimeError("Not a BareData.");
        self.preDumpHook()
        ret = {}
        if clss is None:
            # old-style: no support for nested classes, but backwards-compatible decoding (can be removed in non-mixed envs, and just use module:qualname always)
            if (k:=self.__class__).__name__ != k.__qualname__: ret['__class__'] = k.__module__+':'+k.__qualname__
            else: ret['__class__'] = k.__module__+'.'+k.__name__
            clss = self.__class__
        if issubclass(clss, pydantic.BaseModel):
            # only dump fields which are registered properly
            for attr,modelField in clss.model_fields.items():
                if modelField.exclude: continue # skip excluded fields
                ret[attr] = _handle_attr(attr, getattr(self, attr), clss.__name__)
            # keys not declared (models with extra='allow', e.g. metadata): they used to be dropped
            if clss is self.__class__:
                for attr, val in (self.model_extra or {}).items():
                    ret[attr] = _handle_attr(attr, val, clss.__name__)
        else:
            raise RuntimeError('Class %s.%s is not a pydantic.BaseModel' % (clss.__module__, clss.__name__))
        if clss != BareData:
            for base in clss.__bases__:
                if issubclass(base, BareData):
                    ret.update(base.to_dict(self, clss=base))
                else:
                    pass
        return ret

    def copyRemote(self):
        """
        Create local copy from Pyro's Proxy of this object.

        This abuses the in-band transfer of types in Pyro serializers, thus returning the dictionary with appropriate keys (`__class__` in particular) will automatically deserialize it into an object on the other (local) side of the wire.

        This method does some check whether the object is exposed via Pyro (thus presumable accessed via a Proxy). This cannot be detected reliably, however, thus calling `copyRemote()` on local (unproxied) object will return dictionary rather than a copy of the object.
        """
        # daemon = getattr(self, '_pyroDaemon', None)
        # if not daemon:
        #    raise RuntimeError(f'_pyroDaemon not defined on {str(self)} (not a remote object?)')
        if Pyro5.callcontext.current_context.client is None: raise RuntimeError('This does not seem to be a remote object (context client is None)')
        return self.to_dict()

    def deepcopy(self):
        if Pyro5.callcontext.current_context.client is None: return BareData.from_dict(self.to_dict())
        else: return self.to_dict()
        # return BareData.from_dict(self.to_dict())

    @classmethod
    def _fromPeer(cls, dic):
        '''
        Adjust the dictionary of an object of this class received from another process, before the object is built
        from it (see :meth:`from_dict`, *received*). Returns *dic* unchanged; classes whose attributes must not be
        chosen by a peer reimplement it (see :meth:`mupif.heavydata.HeavyDataBase._fromPeer`).

        :param dict dic: the received attributes (without ``__class__``)
        :return: the attributes to build the object from
        :rtype: dict
        '''
        return dic

    @staticmethod
    def from_dict(dic, clss=None, obj=None, *, received=False):
        '''
        Reconstruct an object from its dictionary (see :meth:`to_dict`); nested dictionaries with ``__class__`` are
        reconstructed recursively.

        The dictionary usually comes from another process (a Pyro call, its result), which need not be trusted:
        objects are only ever built from their attributes, never unpickled (a dictionary with ``__pickle__``, which
        older versions accepted, is refused).

        :param dict dic: the dictionary; its ``__class__`` key is removed
        :param type clss: class to reconstruct (used when recursing into base classes); None to take it from
            ``dic['__class__']``
        :param obj: object being reconstructed (when recursing into base classes)
        :param bool received: *dic* comes from another process (Pyro, see :meth:`from_dict_with_name`): each object,
            nested ones too, is built from what :meth:`_fromPeer` of its class leaves of its attributes
        :return: the reconstructed object
        :raises ValueError: *dic* carries a pickle (``__pickle__``), or names a class not accepted by
            :func:`resolveClass`
        '''
        def _create(d):
            if isinstance(d, dict) and '__class__' in d: return BareData.from_dict(d, received=received)
            elif isinstance(d, list): return [_create(d_) for d_ in d]
            elif isinstance(d, tuple): return tuple([_create(d_) for d_ in d])
            elif isinstance(d, dict): return dict([(k, _create(v)) for k, v in d.items()])
            else: return d
        # unpickling data from a peer runs code chosen by the peer: refused (no version of mupif sends this any more)
        if '__pickle__' in dic:
            raise ValueError(f'Refusing to unpickle serialized {dic.get("__class__", "object")} (__pickle__): pickled data are not accepted.')
        if clss is None:
            # never import what the sender names: see resolveClass
            clss = resolveClass(k := dic.pop('__class__'))
            # some special cases here
            if issubclass(clss, enum.Enum): return enum_from_dict(clss, dic)
            if astropy and clss == astropy.units.Unit: return astropy.units.Unit(dic['unit'])
            if astropy and clss == astropy.units.Quantity:
                return astropy.units.Quantity(BareData.from_dict(dic['value']), astropy.units.Unit(dic['unit']))
            if issubclass(clss, numpy.ndarray):
                if clss != numpy.ndarray: raise RuntimeError(f'Subclass of numpy.ndarray {k} not handled.')
                return numpy.array(dic['arr'], dtype=dic['dtype'])
            if received and issubclass(clss, BareData): dic = clss._fromPeer(dic)
            # print('here D')
            obj = clss.__new__(clss)
        if issubclass(clss, pydantic.BaseModel):
            # print(f'# constructing: {clss.__name__}')
            # print(f'# kw are: {", ".join(dic.keys())}')
            # import pprint
            # pprint.pprint(dic)
            return clss(**dict([(k, _create(v)) for k, v in dic.items()]))
        # this will go
        # if dataclasses.is_dataclass(clss):
        #    for f in dataclasses.fields(clss):
        #        # handles frozen dataclasses as well, hopefully
        #        if f.name in dic: object.__setattr__(obj,f.name,_create(dic.pop(f.name)))
        # recurse into base classes
        if clss != BareData:
            for base in clss.__bases__:
                obj.from_dict(dic, clss=base, obj=obj)
        else:
            if len(dic) > 0:
                raise RuntimeError('%d attributes left after deserialization: %s' % (len(dic), ', '.join(dic.keys())))
        return obj

    @staticmethod
    def from_dict_with_name(classname, dic):
        '''
        Reconstruct an object received over Pyro (the converter registered with Pyro for every BareData class).

        :param str classname: the class name Pyro found in ``dic['__class__']``
        :param dict dic: the received dictionary
        :return: the object, built as by :meth:`from_dict` with *received* set
        '''
        assert classname == dic['__class__']
        return BareData.from_dict(dic, received=True)

    def dumpToLocalFile(self, filename):
        pickle.dump(self, open(filename, 'wb'))

    @staticmethod
    def loadFromLocalFile(filename):
        return pickle.load(open(filename, 'rb'))


def enum_to_dict(e): return {'__class__': e.__class__.__module__+'.'+e.__class__.__name__, 'name': e.name}


def enum_from_dict(clss, dic): return clss(getattr(clss, dic.pop('name')))


def enum_from_dict_with_name(modClassName, dic):
    mod, className = modClassName.rsplit('.', 1)
    clss = getattr(importlib.import_module(mod), className)
    return clss(getattr(clss, dic.pop('name')))


if __name__ == '__main__':
    import typing

    class TestDumpable(BareData):
        num: int = 0
        dic: dict
        recurse: typing.Optional['TestDumpable'] = None

        def __init__(self, **kw):
            print('This is my custom constructor')
            super().__init__(**kw)
            self._myextra = 1
    TestDumpable.model_rebuild()
    td0 = TestDumpable(num=0, dic=dict(a=1, b=2, c=[1, 2, 3]))
    td1 = TestDumpable(num=1, dic=dict(), recurse=td0)
    import pprint
    d1 = td1.model_dump()
    pprint.pprint(d1)
    td1a = TestDumpable.construct(**d1)
    pprint.pprint(td1a.model_dump())
