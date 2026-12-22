ChangeLog
=============

Newest changes first. The changes of the platform are summarized together with the changes of
this manual.

Version 2.4.0 (2023 -- 2026)
------------------------------

Everything since 2.3.0 (2020). The entries below are newest first.

Upgrading from 2.3
   * **Update all machines together**: workflows, model and execution servers and the environments
     of their jobs. Pickled objects and log records are refused (they let any process reaching a
     Pyro daemon run code in it), so remote log lines between 2.3 and 2.4 are lost, and a job's
     environment must have this mupif version (its arguments are in a file it reads).
   * HDF5 files written by 2.3 store unit and time as pickles: they are read only with
     ``allowPickle=True``, for files you trust.
   * Metadata: runtime state is under ``Execution`` (``Status``, ``Progress``, dates, user,
     host); ``Timeout`` stays a top-level declaration and ``Execution.Timeout`` is a deprecated
     alias. Misspelt EDMMapping keys and unit names that do not parse are refused.
   * Execution servers read ``file://`` images only from configured directories
     (``imageDirs``, ``MUPIF_APPTAINER_IMAGE_DIRS``).
   * Python 3.11 or newer. ``scipy``, ``asyncssh``, ``jsonpickle``, ``setproctitle``, ``config``
     and ``pytest`` are no longer installed with mupif; the optional ones are extras:
     ``pip install mupif[vtk]`` (VTK files), ``mupif[numexpr]`` (``AnalyticalField``). pydantic
     must be older than 2.11 and numpydantic older than 2 (newer ones are not supported yet).
   * Heavy data are stored in double precision by default (were float32): files of the same
     data are larger.
   * ``UnstructuredMesh.merge`` returns where the other mesh's vertices and cells went, and
     refuses meshes labelling only some of them or with duplicate labels.
   * Pyro TLS is available but off by default (:ref:`sect-pyro-tls`).
   * The WireGuard keys once committed in ``tools/vpn/wireguard`` are public: never use them.

Packaging, CI and the VPN test (12/2026)
   ``pyproject.toml`` replaces ``setup.py``: the runtime dependencies are those mupif imports,
   with the extras ``vtk``, ``numexpr``, ``test`` and ``docs``; ``requirements.txt`` pins the
   tested versions of the same packages (checked by a test); the repository's ``tools`` directory
   is no longer installed as a package. CI checks unused variables and bare ``except`` (flake8),
   pins its third-party action by commit, and installs the wheel into a clean environment. The
   VPN test generates its WireGuard keys for each run (none are committed any more) and mounts them
   into its containers; the Docker image is marked as a test image.

Numerics and data (12/2026)
   Fields and meshes: cell-based fields evaluate to the value of the cell containing the point;
   points on the boundary of a uniform grid are found; the localizers work for 2D meshes,
   coincident vertices and mixed cell types read from HDF5, are rebuilt when a mesh is set up again
   or heavy data are appended, and are built much faster (vectorised: a heavy mesh of 117649 cells
   in 0.3 s instead of 6 s, its 125000 vertices in 0.2 s instead of 27 s); merging meshes without
   labels concatenates them. Heavy data keep double precision; temporary HDF5 files are removed
   with their objects (no leaked files or descriptors). ``TemporalField`` honours ``epsTime`` and
   travels over Pyro; VTK XML files are read; quadrilateral integration rules are exact to the
   order asked; ``Timer``, ``MemoryLookupTable``, ``AnalyticalField``, the ``ConstantField``
   localizer and tensor-valued ``TemporalProperty`` work again; ``getIPfromUri`` handles IPv6.

Pyro TLS (12/2026)
   Optional TLS for all Pyro connections, with certificates on both sides issued by the platform's
   own CA (:ref:`sect-pyro-tls`): ``MUPIF_SSL_CERT``, ``MUPIF_SSL_KEY``, ``MUPIF_SSL_CA``
   (``MUPIF_SSL_CHECK_HOSTNAME=0`` for nodes of unknown address); off by default. Only the
   platform's CA is trusted (Pyro's own ``PYRO_SSL*`` settings also trust the public CAs). Jobs use
   the configuration of their server. ``mupif-cli tls ca|issue|show`` makes the CA and the
   certificates (:mod:`mupif.tlscerts`); ``mupif-cli ns serve`` runs a nameserver with the MuPIF
   configuration (``pyro5-ns`` knows only ``PYRO_SSL*``). ``mupif-cli ns <subcommand>`` no longer
   lists the nameserver first.

Model packages: launch integrity and the cache (12/2026)
   Execution servers launch a package by the manifest of its verified archive: a registry record
   differing from it (image, entry point, required host capabilities) is refused. Archives with
   ``.pixi``/``.apptainer``/cache directories are refused (a published image used to be run
   instead of the verified one); archives, unpacked packages and images are size-limited
   (``MUPIF_MAX_PACKAGE_BYTES``, ``MUPIF_MAX_PACKAGE_UNPACKED``, ``MUPIF_MAX_PACKAGE_MEMBERS``,
   ``MUPIF_MAX_IMAGE_BYTES``). Upgrade note: ``file://`` images are read only from configured
   directories (``imageDirs`` of :class:`~mupif.ExecutionServer`, ``MUPIF_APPTAINER_IMAGE_DIRS``),
   so servers using them must configure these. The cache keeps packages of running jobs, also of other
   server processes sharing it (``<hex>.use`` locks held by the jobs), never leaves a half-removed
   package marked ready, re-installs environments of pruned packages, makes prepared packages
   read-only and prunes in the background. The mupifDB client warns when its account is used
   over plain ``http://`` with another host (``MUPIFDB_REQUIRE_HTTPS=1`` refuses it).

Digital Twin mapping and metadata (12/2026)
   The mapping of a workflow to the twin is checked when its metadata are validated
   (:ref:`sect-digital-twin-mapping`): EDMPath roots exist, EDMList roots
   take DataLists, inputs are not on output roots, ``createFrom`` names an input root, fields are
   not mapped, an EDMPath addresses one value; a misspelt EDMMapping key is refused. ``Units`` of
   physical values must parse (``degC`` and ``dimensionless`` are unit names now), and MuPIF DB
   converts inputs from the twin to them. Runtime state is written under ``Execution``
   (``Status``, ``Progress`` as a fraction, dates, user, host); ``Timeout`` is a top-level
   declaration, ``Execution.Timeout`` a deprecated alias (:func:`mupif.meta.effectiveTimeout`).
   Metadata assignments are validated; ``getMetadata``/``hasMetadata``/``setMetadata`` handle
   missing and nested keys, and keys not declared travel over Pyro. ``Workflow.solve`` uses a
   relative tolerance (short target times run their steps, a time step must be positive);
   ``finishStep`` errors fail the workflow. Database records are read as the class they are
   (``DbDictable.from_db_dict(..., expected=)``). The published JSON schemas are current.

Server robustness (12/2026)
   Model and execution servers answer while a job starts or a package is installed (threaded
   daemons, ``MUPIF_PYRO_SERVERTYPE``; jobs are started outside the server's lock, a job that does
   not answer is given up after ``jobStartTimeout``). Job IDs are ``<n>-<random>@<server>``, unique
   also across restarts, and every job gets a new work directory with the include files. A job is
   terminated with the processes it started (process group). One SIGTERM handler removes all
   servers of a process from the nameserver; a name is taken over only after three unanswered
   probes. Remote logging no longer slows models down (records are sent by a thread, dropped while
   the receiver does not answer); jobs log at ``INFO`` unless ``MUPIF_LOG_LEVEL`` says otherwise.
   ``mupif servers`` and the monitor report servers that do not answer instead of failing.

Smaller remote surface (12/2026)
   Model and execution servers expose a list of methods only (:class:`~mupif.ModelServerBase`):
   ``terminate``, ``registerPyro``, ``getJobWorkDir`` ... are no longer callable remotely.
   ``terminateJob`` acts only on the server's active jobs; job files (``uploadFile``,
   ``getPyroFile``, ``getLogFile``, which now work) stay in the job directory. Execution servers
   validate model IDs, versions and tickets before getting a package, and jobs of packages get an
   allowlisted environment (``MUPIF_JOB_ENV_PASS`` adds names). Received heavy data keep neither
   the sender's path nor its mode. Limits: ``MUPIF_MAX_MESSAGE`` for Pyro messages, also once
   decompressed (default 1 GiB), ``MUPIF_MAX_TRANSFER`` for files (default 10 GiB). Job arguments
   go in a private file, not on the command line; a job's environment needs this mupif version.
   ``hpc_tool``/``pbs_tool`` run no shell strings and raise ``HPCJobError`` for jobs that end
   without completing; ``OperatorEMailInteraction`` verifies certificates.

Received data never run code (12/2026)
   Nothing received from another process or read from a file is unpickled any more, and no module
   is imported because data name it (:ref:`sect-received-data`): objects are rebuilt only for
   known classes (:func:`mupif.baredata.resolveClass`), log records travel as dictionaries
   (:func:`mupif.pyrolog.recordToDict`), HDF5 files store unit and time as plain values. Before,
   any process reaching a Pyro daemon could run code in it. Incompatible with mupif before 2.4:
   pickled objects and log records are refused, and HDF5 files with pickled unit or time are read
   only with ``allowPickle=True``. Data classes defined outside mupif must be imported where they
   are received. Also: ``connectNameserver`` uses the address of the nameserver which answered
   (``localhost`` resolving to ``::1`` first), and the test suite runs the model-server tests again
   and fails when tests leave processes running.

Manual (12/2026)
   Reorganized and updated to the current code: new introduction on the integration of the
   Digital Twin and the simulation platform, new chapters on the demo infrastructure, Digital
   Twins and simulations, MuPIF DB and the scheduler; installation, concepts and data API, model
   and workflow development, distributed computing, VPN and monitoring, HPC and reference
   chapters updated; the chapter on ssh tunnels and the PDF manuals of version 2.3 removed.

Execution servers (11/2026)
   :obj:`~mupif.ExecutionServer` runs any model package published to a registry (MuPIF DB) on
   demand, in the package's own pixi environment or Apptainer container image; model packages
   (``mupif-model.toml``, ``python -m mupif.modelpackage``), package cache, host capabilities;
   workflow models given by ``ModelID`` / ``ModelVersion``; examples 15 and 16.

Several model servers and execution profiles (11/2026)
   Instances of a model server (``<name>~<instance>``), servers found by ``ModelID``, placement
   of models by execution profiles and load (:mod:`mupif.modelplacement`), removal of stale
   nameserver entries, expiring allocation tickets, templates of models (``Instantiate``),
   recursive merging of metadata; example 14.

Logging and monitoring (2024)
   Logs of remote models forwarded to the workflow also when it runs locally, typed status of
   model servers and schedulers for the monitor, colored console logs.

Dependencies (2024 -- 2026)
   pydantic 2 (2024; all metadata are pydantic models), numpy 2 and numpydantic (2024), Python 3.11
   or newer (2026).

Data types (2023)
   ``TemporalProperty``, ``String``, ``TemporalField``, ``UniformRectilinearMesh``,
   ``PiecewiseLinFunction``, XDMF / VTK / HDF5 input and output of fields, ``copyToHeavy``,
   ``PyroFile.makeFromUrl``; metadata schemas in :mod:`mupif.meta`, documented as JSON schemas.

Renamed classes (2023)
   ``MupifObject`` → ``Data``, ``MupifObjectBase`` → ``WithMetadata``, ``Dumpable`` →
   ``BareData``, ``SimpleJobManager`` / ``JobManager`` → ``ModelServer`` /
   ``ModelServerBase``, ``HeavyDataHandle`` → ``HeavyStruct``; base classes ``Process`` and
   ``Utility``. The old names of job managers are deprecated aliases. OpenVPN support was removed;
   WireGuard is the supported VPN (ssh tunnels had been removed in 2021).

MuPIF 2 and older
-------------------

Version 1.1 (05/2017)
~~~~~~~~~~~~~~~~~~~~~~~~~~~

-  Expanded section on workflow implementation, added subsections on
   workflow templates and workflow as a class. Already describes some
   concept to be introduced in ver. 2.0 (transparent ssh tunnel handling
   using decorator classes).

-  Added acknowledgement to EU Composelector project.

Version 2.0.0 (12/2017)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

-  Updated API doc to MuPIF ver. 2.0

-  Metadata support by introducing abstract, top-level *MuPIFObject*
   class, which is a parent class to all MuPIF components and provides
   methods to attach and retrieve metadata

-  Workflows can be represented as a class derived from *Workflow*
   class. Workflows share the same API as models (*Model* class). This
   allows to combine models and workflows and create a complex,
   hierarchical workflows. Several examples converted to demonstrate
   workflow-as-a-class concept.

-  TimeStep now requires unit information on all attributes, introduced
   new attribute allowing to set target simulation time.

-  Base *Property* class generalized to allow for properties depending
   on parameters (time, other variables), Properties now strictly unit
   aware.

-  *Field* class now strictly unit aware.

-  Added section on VPN online monitoring tool

Version 2.2.0 (04/2019)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

-  Updated to MuPIF ver 2.2

-  Updated to Python ≥ 3.2

-  Section 5.1 extended to cover metadata and metadata schemata

-  Updated example numbering

-  Updated Pyro4 to version 4.75

Version 2.3.0 (02/2020)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

-  Updated to MuPIF ver 2.3

-  Updated to Python ≥ 3.5

-  Added Particle and ParticleSet classes and corresponding unit tests

-  Fixing metadata schemas for Model and Workflow classes

-  Email notification of failed JobManager

-  Fixing Mesh class for vertex support

-  Pilot tests for EMMO (European Materials & Modelling Ontology) under
   examples/Example06-stacTM-local/emmo*.py


