.. _sect-digital-twin:

Digital twins and simulations
==============================

MuPIF integrates a semantic Digital Twin with the simulation platform: simulation workflows read
their inputs from the twin and write their results back into it as new states, with full
traceability. This chapter describes the concept, the Entity Data Model (EDM) which defines a
twin, the notation for addressing data in it, and how workflow inputs and outputs are mapped to
it. The design is described in detail in Patzák, Šulc, Šmilauer (2024), see
:numref:`sect-references`.

The twin is managed by MuPIF DB (:numref:`sect-mupifdb`); the workflows using it are ordinary
MuPIF workflows (:numref:`sect-workflow-dev`) with a few extra metadata.


Why a Digital Twin
-------------------

A simulation database alone keeps track of workflows and their executions: which workflow ran,
with which input values, producing which outputs. The inputs and outputs, however, are just named
values of one execution (e.g. "maximum displacement"), not related to the objects of the use case
(the maximum displacement of *this* beam, with *this* geometry and material, under *this* load).

A Digital Twin is a structured, semantic description of the system of interest: its entities
(e.g. a bridge, its segments, their cross sections and materials), their attributes (with units)
and the relations between them. In MuPIF, the twin is defined by the user for the use case, and
simulations operate directly on it:

* workflow inputs are taken from attributes of twin entities;
* workflow outputs are written into the twin, never overwriting existing data: the outputs create
  new states of the entities, cloned from the input ones;
* every state is linked to the execution which created it (workflow and its version, inputs,
  models, log).

The result is one consistent, shared data model with full provenance, instead of a simulation
database and a separate twin database with mappings and duplicated data between them.


States and processes
---------------------

MuPIF follows the view of the Elementary Multiperspective Material Ontology (EMMO) of physical
objects (existents) evolving in time through a series of **states**. Each entity of the twin has
an associated state entity which keeps track of its time-dependent variables; a state is the
digital representation of the object with a specific history.

Any **process**, represented by a simulation workflow, takes one or more states as its input
(its initial conditions; the boundary conditions are given by process parameters) and produces
new, updated states. The states thus form a directed graph, a hyper-graph of the history of the
entity: the nodes are states and the edges are processes (workflow executions), linked to their
execution records. The graph can be traversed forwards (what was derived from this state) and
backwards (how was this state obtained), and it can branch: several processes may start from the
same state, representing alternative scenarios.

.. mermaid::
   :caption: States (nodes) and processes (edges); a process state gives the process parameters.

   graph LR
      S1["EntityState #1"] --> WE["process (workflow execution)"] --> S2["EntityState #2"]
      P["ProcessState"] --> WE
      S1 -.- E["Entity"]
      S2 -.- E


Entity Data Model
------------------

The structure of a twin is defined by its **Entity Data Model** (EDM): a JSON schema listing the
entity types, each with named attributes. An attribute is either a value or a link to another
entity:

``dtype``
   Type of a value: ``f`` (floating point, the default), ``i`` (integer), ``?`` (boolean),
   ``str``, ``bytes`` (binary data given as text, e.g. base64) or ``object`` (any JSON data).
``unit``
   Physical unit of a numeric value (an `astropy <https://docs.astropy.org/en/stable/units/>`__
   unit string such as ``"m"``, ``"kN*m"``, ``"kg/m3"``).
``shape``
   Dimensions of an array value (at most 5), e.g. ``[3]`` for a vector, ``[-1, 3]`` for any
   number of 3-vectors; ``[]`` (the default) is a scalar.
``link``
   The attribute is a link to an entity of the given type, instead of a value; with
   ``shape: [-1]`` a list of links. Links have no unit.
``implicit``
   Constant keys added to the value whenever it is read (not stored), e.g.
   ``{"DataID": "PID_Length"}``.

Every entity also has the attribute ``meta``, added automatically: a dictionary of metadata such
as the ID and type of the entity, the execution which created it, or user tags.

Values are written and read as JSON: a number with its unit as ``{"value": 2500, "unit": "mm"}``
(arrays as nested lists), a string as ``{"value": "C30/37"}``. Values are checked against the
schema (type, shape, unit) and quantities are converted to the unit of the schema when written,
so they are always read in that unit (``{"value": 2.5, "unit": "m"}``). Files are stored separately
and referenced by their ID from an ``object`` attribute.

The schema can be written by hand or generated from an ontology of the use case. MuPIF DB
creates the database from it (MongoDB is used at present; the design does not depend on it) and
gives access to it through its REST API. A simplified EDM of a segmental concrete bridge:

.. code-block:: json

   {
     "Bridge": {
       "name":     { "dtype": "str" },
       "segments": { "link": "Segment", "shape": [-1] }
     },
     "Segment": {
       "position":     { "unit": "m" },
       "length":       { "unit": "m" },
       "crossSection": { "link": "CrossSection" },
       "material":     { "link": "Material" }
     },
     "CrossSection": {
       "width": { "unit": "m" },
       "area": { "unit": "m2" },
       "Iy":   { "unit": "m4" },
       "Iz":   { "unit": "m4" }
     },
     "Material": {
       "youngModulus":     { "unit": "GPa" },
       "poissonRatio":     { },
       "volumetricWeight": { "unit": "kg/m3" }
     },
     "BridgeState": {
       "bridge":        { "link": "Bridge" },
       "segmentStates": { "link": "SegmentState", "shape": [-1] },
       "age":           { "unit": "day" },
       "displacement":  { "dtype": "object" }
     },
     "SegmentState": {
       "segment":           { "link": "Segment" },
       "midspanDeflection": { "unit": "m" }
     }
   }

A complete example schema (beam, cross section, concrete RVE, CT scan, and their states) is
``mupifDB/api/edm/dms-schema.json`` in the MuPIF DB repository. The format of the schema and of
the values, the REST API and the Python client are described in detail in the chapter *Entity
Data Model* of the `MuPIF DB documentation
<https://github.com/mupif/mupifDB/blob/master/doc/source/edm.md>`__.


Addressing data: dot notation
------------------------------

Data in the twin are addressed by paths in *dot notation*, starting from an entity given by its
type and ID. The notation is used in the REST API for queries and updates, and in workflow
metadata to map inputs and outputs to the twin. It is independent of the database used.

* ``.`` accesses an attribute, following links: ``bridge.name``,
  ``segments[0].crossSection.area``;
* ``[...]`` indexes a list of links, with Python syntax: an index ``[0]`` or ``[-1]``, several
  indices ``[1,0]`` (one index as a list: ``[1,]``), slices ``[2:-2]``, ``[::-1]``, all items
  ``[:]``; several indices in one path combine the selections
  (``segments[:].material.youngModulus`` gives the moduli of all segments);
* an index may be followed by a filter, a Python expression over the attributes of the item,
  selecting the items for which it is true: ``segments[:|length["value"]>10]``. In filters, a
  value with units is a dictionary with ``value`` and ``unit``, the value in the unit of the
  schema; links are followed with ``.`` (``crossSection.area["value"]``), and the metadata are in
  ``meta`` (``"damaged" in meta.tags``).

A list of links must always be indexed (``segments[:].length``, not ``segments.length``), while a
link to one entity is not; values (also arrays) are addressed as a whole and cannot be indexed. A
path ends either at an entity or at a value. A path with single indices only addresses one
item; a path with several indices, a slice or a filter addresses a list of items (possibly
empty). A filter is evaluated on each item selected by the index it is written on, so filters may
be used at any level of a path.

For example, ``BridgeState`` → ``bridge.segments[0].length`` is the length of the first segment
of the bridge of a given bridge state, ``bridge.segments[:|length["value"]>10]`` are the segments
longer than 10 m, and ``bridge.segments[:|length["value"]>10].material.youngModulus`` the moduli of
their materials.


.. _sect-digital-twin-mapping:

Mapping workflow inputs and outputs to the twin
------------------------------------------------

A workflow is connected to the twin by its metadata (:numref:`sect-workflow-dev`):

``EDMMapping``
   The *root entities* the workflow works with, each with a symbolic ``Name``, its type
   (``EDMEntity``) and the database (``DBName``) in which it is stored. Input roots are chosen by
   the user for each execution (in the web interface of MuPIF DB, or through its REST API); output
   roots are created by the execution: ``createFrom: <name>`` clones the input root of that name,
   ``createNew: {...}`` creates a new entity with the given attributes (``{}``: an empty one). With
   ``EDMList: true`` a root is a list of entities instead of one; the inputs and outputs mapped to
   it are ``mupif.DataList`` objects with one item for each entity (an output root gets one entity
   for each item of its ``DataList`` output). These keys are validated with the rest of the
   workflow metadata and described in its schema (:numref:`sect-schemas-doc`).
``EDMPath`` (in each input and output)
   The path of the value, starting with the name of a root entity, in dot notation. It addresses
   one value: each attribute has at most one integer index (``segments[0]``); several indices,
   slices and filters are not supported here, and are refused when the metadata are validated. To
   map an input or output to many entities, use an ``EDMList`` root.

When the workflow metadata are validated (when the workflow object is created, so also when the
workflow is registered in MuPIF DB), the mapping is checked, and every broken rule is reported:

* the root of each ``EDMPath`` is in ``EDMMapping``;
* inputs and outputs on an ``EDMList`` root are ``mupif.DataList`` objects, and a mapped
  ``mupif.DataList`` is on an ``EDMList`` root;
* inputs are not mapped to output roots, which do not exist before the workflow has run;
* ``createFrom`` names an input root;
* fields and heavy structures (``mupif.Field``, ``mupif.TemporalField``, ``mupif.HeavyStruct``) are
  not mapped (see below).

Adapted from the bridge example of the 2024 paper (shortened): the workflow reads its inputs from
the state ``BS_in`` and writes its results into ``BS_out``, a clone of ``BS_in``:

.. code-block:: json

   {
     "Name": "EDM Thermo Hygro Mechanical Workflow",
     "ID": "EDM_THM_workflow",
     "Inputs": [
       {"Name": "cs_width", "Type": "mupif.Property", "ValueType": "Scalar", "Required": true,
        "Type_ID": "mupif.DataID.PID_Width", "Units": "m", "Set_at": "initialization",
        "EDMPath": "BS_in.bridge.segments[0].crossSection.width"},
       {"Name": "mat_volumetric_weight", "Type": "mupif.Property", "ValueType": "Scalar",
        "Required": true, "Type_ID": "mupif.DataID.PID_Density", "Units": "kg/m3",
        "Set_at": "initialization", "EDMPath": "BS_in.bridge.segments[0].material.volumetricWeight"}
     ],
     "Outputs": [
       {"Name": "midspan_deflection", "Type": "mupif.Property", "ValueType": "Scalar",
        "Type_ID": "mupif.DataID.PID_Deflection", "Units": "m",
        "EDMPath": "BS_out.segmentStates[0].midspanDeflection"}
     ],
     "EDMMapping": [
       {"Name": "BS_in",  "EDMEntity": "BridgeState", "DBName": "dms1"},
       {"Name": "BS_out", "EDMEntity": "BridgeState", "DBName": "dms1", "createFrom": "BS_in"}
     ]
   }

When such an execution runs, MuPIF DB:

#. checks that every compulsory input (``Required``) has a value in the twin, otherwise the
   execution fails without starting;
#. resolves each input by its ``EDMPath``, starting from the input root entity chosen for the
   execution, and passes it to the workflow (``set``) as the MuPIF data type given by ``Type``. A
   ``mupif.Property`` is converted to the ``Units`` of the input (a value of 2500 mm in the twin
   reaches an input declared in ``m`` as 2.5 m); an input without ``Units`` gets the unit of the
   schema, and a unit of another dimension fails the execution before the workflow runs;
#. runs the workflow on the distributed resources;
#. creates the output roots: a ``createFrom`` root is cloned from its source. The clone is deep
   only where needed: entities on the paths of outputs (which will be modified) are copied, all
   others are linked, so unchanged parts are shared between states;
#. writes each output (``get``) to its ``EDMPath`` in the new state, converted to the unit of the
   schema, and links the new state to the execution record: the new root entities carry the ID of
   the execution in their metadata (``meta.execution``). If the execution is run again (e.g.
   restarted after a failure of the scheduler), fresh output roots are created and those of the
   earlier attempt are marked as orphaned (``meta.orphaned``).

The type of the attribute in the schema must fit the type of the input or output: scalar,
vector and tensor properties are numbers with a unit and shape (``dtype: f``), strings ``str``;
temporal properties, properties with array values and files (``mupif.PyroFile``) are stored as
``object`` attributes (files and array values as references to stored files). Fields and heavy
structures are not mapped to the twin; they are stored with the execution. The details are in the
MuPIF DB documentation.

An input state is thus never modified, as long as the outputs are mapped to created roots (an
output mapped to an input root is written into the entity chosen by the user), and every new state
records the execution which created it. Values can also be given to a workflow directly, without
the twin: inputs without ``EDMPath`` are set by the user in the execution record.


Example: life-cycle of a bridge
--------------------------------

The 2024 paper illustrates the concept on the maintenance planning of a concrete bridge. After 30
years of service, two options were compared: (A) an immediate minor maintenance followed by 30
years of operation, and (B) 10 more years of operation, then a major maintenance followed by 20
years of operation. A coupled thermo-hygro-mechanical (THM) workflow predicted the long-term
behavior of the concrete (creep and shrinkage, depending on moisture and temperature) in each
stage, each run starting from the state produced by the previous one; retrofitting was a process
in which an engineer updated the state of the bridge.

.. mermaid::
   :caption: Branching history of the bridge twin: states (boxes) and processes (edges).

   graph LR
      S1["Initial state"] -- "THM: construction" --> S2["State #2"]
      S2 -- "THM: service 30 years" --> S3["State #3"]
      S3 -- "retrofitting" --> S4["State #4"]
      S4 -- "THM: 30 years" --> S5["State #5 (scenario A)"]
      S3 -- "THM: 10 years" --> S6["State #6"]
      S6 -- "retrofitting" --> S7["State #7"]
      S7 -- "THM: 20 years" --> S8["State #8 (scenario B)"]

Both scenarios live in the same twin, branching from state #3; each state can be traced back to
the executions and inputs which produced it. Key performance indicators for decision making
(maximum deflection, accumulated damage, ...) can be derived from the states by further
post-processing workflows. With in-situ monitoring, measured data can be stored in states
representing the physical structure as well.


Tools on top of the twin
-------------------------

The EDM is accessible through the REST API of MuPIF DB (under ``/api/EDM/<database>/...``): get
the schema, create entities, read and update data by dot-notation paths, find entities, clone
states, get the graph of links of an entity. MuPIF DB executions refer to the twin by the IDs of
their root entities. Other tools can build on this API; examples:

* the **web interface** of MuPIF DB, where the user selects the root entities of an execution;
* `DT Explorer <https://github.com/mupif/DTExplorer>`__ (Digital Twin Explorer, formerly EDM
  Visualizer; served by MuPIF DB at ``/dt_explorer/``), browser tools for exploring the entity
  graph of a twin: how entities are composed, which entities they were derived from, which
  executions produced them and which used them as input. Its Explorer expands the graph step by
  step and shows the metadata and data of each entity and execution.
