.. _Platform-APIs:

Concepts and data API
======================

The key idea of MuPIF is to compose simulation workflows from components with standardized
interfaces. The interfaces, sets of methods, are defined by abstract top-level classes
representing the core component types: models and data types. Derived classes inherit the
interfaces, so all of them, and their instances, can be handled through the same interface.

One of the distinct features of MuPIF is that this abstraction is used not only for models, but
also for the simulation data. The focus is on the services provided by objects and not on the
underlying data. The object representation of data encapsulates the data themselves, related
metadata and related algorithms. Individual models then do not have to interpret complex data
themselves; they receive data and algorithms in one consistent package. This also makes the
platform independent of particular data formats: a new format needs no change on the model side.

This chapter presents the core classes and their purpose, with links to their documentation in
the reference chapter (:numref:`sect-reference`), generated from the source code.


Class hierarchy
----------------

.. _fig-class-hierarchy:
.. mermaid::
   :caption: The base classes of MuPIF and some of the derived classes.

   graph BT
      BareData --> ObjectBase
      WithMetadata --> ObjectBase
      Utility --> ObjectBase
      Data --> BareData
      Data --> WithMetadata
      Process --> BareData
      Process --> WithMetadata
      Model --> Process
      Workflow --> Model
      Property --> Data
      Field --> Data
      String --> Data
      HeavyStruct --> Data
      ParticleSet --> Data
      TimeStep --> BareData
      Mesh --> BareData
      PyroFile --> Utility

:obj:`~mupif.ObjectBase`
   The root class: attribute handling and validation (keyword arguments of the constructor are
   validated and assigned to attributes; all MuPIF classes are `pydantic <https://pydantic.dev>`__
   models).
:obj:`~mupif.BareData`
   Objects which can be sent over the network by value (serialization for Pyro) and stored.
:obj:`~mupif.WithMetadata`
   Adds metadata to each instance.
:obj:`~mupif.Data`
   Data with metadata: the base of all data types exchanged between models.
:obj:`~mupif.Process`
   Objects standing for processes: :obj:`~mupif.Model` and :obj:`~mupif.Workflow`.
:obj:`~mupif.Utility`
   Other objects, typically proxies such as :obj:`~mupif.PyroFile` or :obj:`~mupif.RefQuantity`.

.. note::

   The base classes were renamed in MuPIF 2.4: ``MupifObject`` is now :obj:`~mupif.Data`,
   ``MupifObjectBase`` is :obj:`~mupif.WithMetadata`, ``Dumpable`` is :obj:`~mupif.BareData`,
   ``MupifBaseModel`` is :obj:`~mupif.ObjectBase`, ``JobManager`` / ``SimpleJobManager`` is
   :obj:`~mupif.ModelServer` (:numref:`sect-distributed-model`), and ``HeavyDataHandle`` is
   :obj:`~mupif.HeavyStruct`.


Metadata
---------

Models, workflows and data carry metadata: a nested (hierarchical) structure describing the
object, e.g. for a model its name, ID, the physics it solves, the solver, its inputs and outputs
with their types and units. The structure is defined by a schema, so that metadata can be
validated. In MuPIF, the schemas are `pydantic <https://pydantic.dev>`__ models defined in
:mod:`mupif.meta` (such as :obj:`~mupif.meta.ModelMeta` and :obj:`~mupif.meta.WorkflowMeta`) and
exported as `JSON Schema <https://json-schema.org>`__; see :numref:`sect-schemas-doc` for their
documentation. The metadata themselves are usually written as Python dictionaries (or JSON) and
validated against the schema:

.. code-block:: python

   # part of the metadata of a model
   MD = {
       'Name': 'Stationary thermal problem',
       'ID': 'Thermo-1',
       'Description': 'Stationary heat conduction using finite elements on a rectangular domain',
       'Physics': {
           'Type': 'Continuum',
           'Entity': 'Finite volume',
           'Equation': ['Heat balance'],
           'Equation_quantities': ['Heat flow'],
           'Relation_description': ["Fick's first law"],
           'Relation_formulation': ['Flow induced by thermal gradient on isotropic material'],
           'Representation': 'Finite volumes'
       },
       # ... Solver, Inputs, Outputs
   }

Individual entries are accessed with convenience methods of :obj:`~mupif.WithMetadata`, using
"dot" notation for nested entries:

.. code-block:: python

   model.getMetadata('Name')                 # 'Stationary thermal problem'
   model.getMetadata('Physics.Type')         # 'Continuum'
   model.setMetadata('Physics.Representation', 'Finite elements')  # change an entry
   model.updateMetadata({'Execution': {'ID': '1'}})                # merge (recursively)
   model.printMetadata()

The metadata required for models and workflows are described in :numref:`sect-api-dev` and
:numref:`sect-workflow-dev`.


Model and Workflow
-------------------

The abstract :obj:`~mupif.Model` class represents a model. A model in general performs some
operation on data and has input and output parameters. In terms of the MODA nomenclature
introduced by the EMMC, instances of *Model* correspond to MODA models and post-processing
tools, but a model in MuPIF can also represent an interface to an external database, for
example. The model interface consists of data exchange services (``set`` and ``get`` of data
components identified by :obj:`~mupif.DataID` and an optional object ID) and steering services
(``initialize``, ``solveStep`` for a time step, ``finishStep``, ``terminate``, ...). Developing a
model is described in :numref:`sect-api-dev`.

The :obj:`~mupif.Workflow` class represents a simulation workflow, combining several models into
a complex simulation task. The workflow definition combines (1) an execution model determining how
the individual models are executed and (2) a data model determining the data exchange between
models and the workflow inputs and outputs. *Workflow* is derived from *Model*, so it has the same
interface; this allows to treat any workflow as a model and to build hierarchies of nested
workflows (:numref:`sect-workflow-dev`).


Data types
-----------

All data types are derived from :obj:`~mupif.Data`. They are identified by their physical meaning,
a member of the :obj:`~mupif.DataID` enumeration (e.g. ``DataID.PID_Temperature``,
``DataID.FID_Displacement``). Quantities carry physical units (see Units below); the value type
(:obj:`~mupif.ValueType`: ``Scalar``, ``Vector``, ``Tensor``) tells their rank.

Properties
~~~~~~~~~~~

:obj:`~mupif.Property` is a quantity with no spatial variation, of scalar, vector or tensor type.
It keeps its value with units, its type, the associated time and an optional object ID
identifying the related component or subdomain.

* :obj:`~mupif.ConstantProperty`: a property with a value constant in time;
* :obj:`~mupif.TemporalProperty`: a property given at a sequence of times;
* :obj:`~mupif.String`: a string value (or N-dimensional array of strings) with its ``DataID``.

.. code-block:: python

   import mupif as mp
   T = mp.ConstantProperty(value=(50.,), propID=mp.DataID.PID_Temperature,
                           valueType=mp.ValueType.Scalar, unit=mp.U.deg_C)

Fields
~~~~~~~

:obj:`~mupif.Field` represents a scalar, vector or tensor quantity defined on a spatial domain,
typically discretized by a mesh. A field can be evaluated at any point of its domain
(interpolation is provided by the cells of the underlying mesh), so models with different
discretizations can exchange fields: the receiving model simply evaluates the field where it
needs it. Fields can be plotted (``plot2D``), exported to and created from VTK, `meshio
<https://github.com/nschloe/meshio>`__ meshes and HDF5 files.

* :obj:`~mupif.ConstantField`: a field with a constant value;
* :obj:`~mupif.TemporalField` (:obj:`~mupif.DirTemporalField`,
  :obj:`~mupif.SingleFileTemporalField`): a sequence of fields at different times, stored in files,
  with XDMF output for visualization.

Meshes
~~~~~~~

:obj:`~mupif.Mesh` is an abstract representation of a computational domain and its spatial
discretization, made of computational cells (finite elements, finite difference stencils, ...)
and vertices defining their geometry. The mesh provides localizers to find cells and vertices in
space efficiently.

* :obj:`~mupif.UnstructuredMesh`: a general mesh of :obj:`~mupif.Cell` objects (triangles,
  quadrilaterals, tetrahedra, bricks, linear or quadratic) and :obj:`~mupif.Vertex` objects;
* :obj:`mupif.uniformmesh.UniformRectilinearMesh`: a regular 2D / 3D grid (with XDMF output);
* :obj:`~mupif.HeavyUnstructuredMesh`: an unstructured mesh stored in HDF5, for large meshes.

:obj:`~mupif.BBox` (axis-aligned bounding box) supports the fast localization.

Large and structured data
~~~~~~~~~~~~~~~~~~~~~~~~~~~

:obj:`~mupif.HeavyStruct` is a self-describing container for complex, hierarchical data with a
user-defined structure and with remote or local access. The structure is described by a JSON
schema stored next to the data, the storage format is HDF5 (hidden behind the API). An example is
a set of grains, each made of molecules made of atoms (example 11). Provisions are made for
ontological metadata, so that each item can have an ontological meaning. Fields and meshes can be
copied into HDF5 storage as well (``copyToHeavy``).

Other data types
~~~~~~~~~~~~~~~~~

* :obj:`~mupif.ParticleSet`: a set of particles with positions and attributes;
* :obj:`~mupif.PiecewiseLinFunction`: a piecewise-linear function (e.g. a load history);
* :obj:`~mupif.LookupTable`, :obj:`~mupif.MemoryLookupTable`: lookup tables;
* :obj:`~mupif.DataList`: a list of data of the same type (e.g. one property per subdomain).

:obj:`~mupif.Function` represents a relation defined by a mathematical expression of position,
time and other variables. Using it for data transfer between models is deprecated.


Units
------

All quantities in MuPIF carry physical units, based on
`astropy.units <https://docs.astropy.org/en/stable/units/>`__. Units are available as ``mp.U``
(e.g. ``mp.U.m``, ``mp.U.s``, ``mp.U['kg/m3']``, ``mp.U.deg_C``) and a quantity is a number (or
array) multiplied by a unit:

.. code-block:: python

   t = 10.*mp.U.s
   t.inUnitsOf(mp.U.min)       # convert (same as astropy's t.to(...))
   t.getValue()                # 10.0

Quantities with compatible units are converted (``inUnitsOf``) and combined with automatic
conversion; incompatible units raise an error. See *examples/05-units-local*.


Time steps
-----------

:obj:`~mupif.TimeStep` represents a solution time step: its number, the time at its end, the time
increment and the target time of the whole simulation. Models synchronize their time stepping
through it: a workflow asks the models for their critical (stable) time step increments, chooses
the time step and passes it to ``solveStep``.

.. code-block:: python

   istep = mp.TimeStep(time=1., dt=1., targetTime=10., unit=mp.U.s, number=1)

.. _fig-timestep:
.. figure:: img/timestep.png

   Concept of time step in MuPIF


Files
------

:obj:`~mupif.PyroFile` represents a file (local or on a remote computer) which can be
transferred between models and computers in chunks, e.g. an input file of a model. It is
identified by a ``DataID`` as other data.


Errors
-------

:obj:`~mupif.APIError` is the base class of exceptions raised by MuPIF components, for example
when a model is asked for data it does not provide, or an input is invalid.
