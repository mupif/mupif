.. _sect-intro:

Introduction
=============

MuPIF combines a **semantic Digital Twin** with a **distributed simulation platform**. A user
describes the system of interest once, as a twin made of entities, their attributes and the
relations between them, and then runs simulation workflows directly on that twin: the workflow
inputs are read from the twin and its outputs become new states of the twin, each one traceable to
the execution which produced it.

MuPIF is a modular, object-oriented integration platform for distributed, multi-physics and
multi-scale simulation workflows, built by combining existing simulation tools (commercial, open
source or in-house). It is written in Python, developed at the Czech Technical University in Prague
since 2010, and distributed under the GNU Lesser General Public License (LGPLv3).


Digital Twin and simulation platform
---------------------------------------

The key idea of MuPIF is the seamless integration of two layers which are usually built and run
separately:

The Digital Twin
   A structured, semantic description of a physical (or virtual) system: its **entities**, their
   **attributes** (with units and types) and the **links** between them. The structure is defined
   by the user as an *Entity Data Model* (EDM), a JSON schema which can be written by hand or
   derived from an ontology. MuPIF DB, the data management system of MuPIF, generates the database
   from the schema and gives access to it through a REST API. The twin is not a single model or a
   dashboard; it is the shared data model of the whole use case.

The simulation platform
   Models (wrappers of simulation codes) and workflows (combinations of models) with standardized
   interfaces, data components (properties, fields, meshes, large structured data) which carry
   both values and the operations on them, and an infrastructure which runs models on remote
   computers and HPC clusters as if they were local.

The platform operates on top of the twin. A workflow declares in its metadata where each input is
read from and where each output is written to, using paths into the twin (such as
``bridge.segments[0].length``). When a user runs a workflow on a chosen twin state, the scheduler
of MuPIF DB resolves the inputs from the twin, runs the workflow on the distributed resources,
and stores the outputs into a **new** state of the twin, cloned from the input one. Existing
states are never overwritten:

* every state of every entity is kept, together with the execution (workflow, version, inputs,
  models, log) which created it, giving full traceability and reproducibility of results;
* the states form a graph (states are nodes, workflow executions are edges) which can be
  traversed forwards and backwards and may branch, so that alternative "what-if" scenarios
  (design variants, maintenance options, as-designed versus as-built) live side by side;
* there is one consistent data model: simulation inputs and outputs are not copied between a
  simulation database and a separate twin database;
* the twin is open to other tools through its semantic REST API (queries, updates, cloning of
  states, running workflows).

The twin is optional: the simulation platform can be used on its own, for coupled simulations
steered by a Python script, locally or distributed. :numref:`sect-digital-twin` describes the
Digital Twin in detail.

.. _fig-intro-architecture:
.. mermaid::
   :caption: MuPIF architecture: the simulation platform operating on top of the Digital Twin.

   graph LR
      subgraph DT["Digital Twin (MuPIF DB)"]
         EDM["Entity Data Model<br/>(JSON schema)"]
         S1["entity state #1"] -- "workflow execution" --> S2["entity state #2"]
      end
      subgraph SP["Simulation platform"]
         SCH["Scheduler"]
         WF["Workflow Execution"]
         M1["Model A<br/>(model server)"]
         M2["Model B<br/>(execution server / HPC)"]
      end
      S1 -- "inputs (EDMPath)" --> WF
      SCH --> WF
      WF <--> M1
      WF <--> M2
      WF -- "outputs → new state" --> S2
      NS[("Nameserver")] -.- M1
      NS -.- M2


Design principles
------------------

Standardize operations, not data formats
   Abstract classes define interfaces for models and for data types. A model is operated through
   the generic :obj:`~mupif.Model` interface (``initialize``, ``set``, ``get``, ``solveStep``,
   ``terminate``, ...), whatever code is behind it. Simulation data are components too: a field
   is exchanged as an object which can be evaluated, interpolated to another mesh, converted or
   exported, not as a file in a particular format. The platform standardizes the core operations
   on the data, not their structure, so any code and any data representation can be plugged in
   once the interface is implemented.

Workflows are models
   :obj:`~mupif.Workflow` is derived from :obj:`~mupif.Model`, so a workflow can be used wherever a
   model can, and workflows can be nested and reused.

Distributed by design
   Built on `Pyro5 <https://pyro5.readthedocs.io>`__, MuPIF treats local and remote objects
   alike: a remote model is used exactly as a local one. Workflows are developed and tested
   locally and then run on distributed resources without changes. Partners keep their codes,
   licenses and data at their own sites; the communication is secured by a VPN.

Metadata and units everywhere
   Models, workflows and data carry metadata validated against schemas (inputs and outputs, their
   types and units, solver, licenses, accuracy, ...). All quantities carry physical units.


Components
-----------

The MuPIF platform consists of the following parts:

* **mupif** (this package): the model, workflow and data APIs, the communication layer, model
  servers and execution servers which start models on demand, model packages, monitoring tools.
* **MuPIF DB**: the data management system: workflow registry, executions with their inputs,
  outputs and logs, the scheduler which runs them, the Digital Twin database (EDM), the registry
  of model packages, a REST API and a web interface.
* **Infrastructure services**: the nameserver (where models, servers and schedulers are
  registered and found), a WireGuard VPN joining the computers of the partners, and a web
  monitor showing the state of the platform.
* **Tools**: the low-code graphical workflow editor and the Model API generator, the EDM
  Visualizer for browsing the twin.

For trying MuPIF out, all central services are packed in a single Docker container, the demo
infrastructure (:numref:`sect-demo-infrastructure`). Links to all repositories are in
:numref:`sect-resources`.

MuPIF has been used in European and national research projects for more than a decade, in
materials design, organic electronics, composites and civil engineering infrastructure (see
:ref:`sect-acknowledgement`).


.. _sect-citation:

How to cite
------------

If you use MuPIF in your work, please cite:

* B. Patzák, S. Šulc, V. Šmilauer: Towards digital twins: Design of an entity data model in the
  MuPIF simulation platform. *Advances in Engineering Software* 197 (2024) 103733,
  `doi:10.1016/j.advengsoft.2024.103733 <https://doi.org/10.1016/j.advengsoft.2024.103733>`__
  (open access);
* B. Patzák, D. Rypl, J. Kruis: MuPIF -- A distributed multi-physics integration tool.
  *Advances in Engineering Software* 60--61 (2013) 89--97,
  `doi:10.1016/j.advengsoft.2012.09.005 <https://doi.org/10.1016/j.advengsoft.2012.09.005>`__.
