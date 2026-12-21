.. _sect-reference:

Reference documentation
========================

This chapter is generated from the docstrings of the source code. The first section documents the
classes available directly in the ``mupif`` namespace, the second one the modules of the
infrastructure, whose functions are used through the module (e.g. ``mupif.pyroutil``).


The mupif namespace
--------------------

MuPIF classes are organized in a hierarchy, which is briefly described here:

.. mermaid::

   graph TD;
      ObjectBase-->BareData
      ObjectBase-->WithMetadata
      ObjectBase-->Utility
      BareData-->Data
      WithMetadata-->Data
      BareData-->Process
      WithMetadata-->Process
      Process-->Model
      Model-->Workflow

:obj:`~mupif.ObjectBase`
   Defines attribute handling and validation (e.g. keywords passed to constructor are assigned to attributes)
:obj:`~mupif.WithMetadata`
   Adds metadata to each instance
:obj:`~mupif.BareData`
   Adds RPC capabilities (Pyro) and serialization (Pyro, JSON, ...)
:obj:`~mupif.Data`
   Data with metadata
:obj:`~mupif.Process`
   Objects standing for processes: :obj:`~mupif.Model` and :obj:`~mupif.Workflow`
:obj:`~mupif.Utility`
   Other objects which don't fit anywhere else; typically proxy classes such as :obj:`mupif.PyroFile` or :obj:`mupif.RefQuantity`


.. automodule:: mupif
   :members:
   :undoc-members:
   :inherited-members:
   :show-inheritance:
   :exclude-members: __init__,Config,construct,__str__,copy,dict,from_orm,json,parse_file,parse_obj,parse_raw,schema,schema_json,update_forward_refs,validate,preDumpHook,metadata,isInstance,hasMetadata,getMetadata,getAllMetadata,deepcopy,printMetadata,setMetadata,updateMetadata,validateMetadata,toJSON,toJSONFile,dumpToLocalFile,from_dict,from_dict_with_name,copyRemote,to_dict,loadFromLocalFile


Infrastructure modules
-----------------------

mupif.pyroutil
~~~~~~~~~~~~~~~

.. automodule:: mupif.pyroutil
   :members:

mupif.tlscerts
~~~~~~~~~~~~~~~

.. automodule:: mupif.tlscerts
   :members:

mupif.modelplacement
~~~~~~~~~~~~~~~~~~~~~

.. automodule:: mupif.modelplacement
   :members:

mupif.meta
~~~~~~~~~~~

.. automodule:: mupif.meta
   :members:
   :exclude-members: model_config,model_fields,model_computed_fields

mupif.modelpackage
~~~~~~~~~~~~~~~~~~~

.. automodule:: mupif.modelpackage
   :members:

mupif.packagecache
~~~~~~~~~~~~~~~~~~~

.. automodule:: mupif.packagecache
   :members:

mupif.launcher
~~~~~~~~~~~~~~~

.. automodule:: mupif.launcher
   :members:

mupif.mupifdbclient
~~~~~~~~~~~~~~~~~~~~

.. automodule:: mupif.mupifdbclient
   :members:

mupif.monitor
~~~~~~~~~~~~~~

.. automodule:: mupif.monitor
   :members:

mupif.pyrolog
~~~~~~~~~~~~~~

.. automodule:: mupif.pyrolog
   :members:

mupif.uniformmesh
~~~~~~~~~~~~~~~~~~

.. automodule:: mupif.uniformmesh
   :members:

mupif.hpc_tool
~~~~~~~~~~~~~~~

.. automodule:: mupif.hpc_tool
   :members:
   :undoc-members:
