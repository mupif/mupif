from __future__ import annotations
from .baredata import BareData
from typing import Union, Literal, Optional, Any
import pydantic

class DbDictable(BareData):
    def to_db_dict_impl(self): raise NotImplementedError(f'Classes derived from DbDictable must implement to_db_dict_impl. (class {self.__class__.__name__})')

    @pydantic.validate_call
    def to_db_dict(self, dialect: Optional[Literal['edm']] = None) -> dict[str, Any]:
        ret = self.to_db_dict_impl()
        edm_repl = {'Unit': 'unit', 'Value': 'value'}
        if dialect == 'edm':
            return {edm_repl.get(k, k): v for k, v in ret.items()}  # type: ignore
        return ret
    
    # def to_db_dict(self,dialect:Optional[Literal['edm']]=None):
    #     ret=self.to_db_dict_impl()
    #     edmRepl={'Unit':'unit','Value':'value'}
    #     if dialect=='edm': return dict([(edmRepl.get(k,k),v) for k,v in ret.items()])
    #     else: return ret

    @staticmethod
    @pydantic.validate_call(config=dict(arbitrary_types_allowed=True))
    def from_db_dict(d,dialect:Optional[Literal['edm']]=None,expected:Optional[type]=None):
        """
        Read a record written by :meth:`to_db_dict`, as the class it names (``ClassName``).

        :param dict d: the record
        :param dialect: ``'edm'`` for records with ``value``/``unit`` (as stored in the twin)
        :param type expected: the class (or a base class) the record must be; None: any record
        :raises ValueError: ``ClassName`` is not a class of database records in :mod:`mupif`
        :raises TypeError: the record is not an *expected*
        """
        import mupif as mp
        edmRepl={'unit':'Unit','value':'Value'}
        if dialect=='edm': d=dict([(edmRepl.get(k,k),v) for k,v in d.items()])
        k=d['ClassName']
        klass=getattr(mp,k,None)
        # (the message used to print None instead of the name; any mupif class used to be accepted)
        if not isinstance(klass,type) or not issubclass(klass,DbDictable) or klass is DbDictable:
            raise ValueError(f'ClassName "{k}" is not a database record class of mupif.')
        if expected is not None and not issubclass(klass,expected):
            raise TypeError(f'The record is a {k}, not a {expected.__name__}.')
        return klass.from_db_dict(d)

    @staticmethod
    def _checkClassName(d, klass):
        """
        Refuse a record *d* of another class than *klass* (by its ``ClassName``; a record without it is accepted):
        the ``from_db_dict`` of the classes used to read any record, e.g. a TemporalProperty as a ConstantProperty.

        :raises TypeError: naming both classes
        """
        k=d.get('ClassName')
        if k is not None and k!=klass.__name__:
            raise TypeError(f'The record is a {k}, not a {klass.__name__}.')

