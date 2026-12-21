.. _sect-distributed-model:

Distributed computing
======================

A common feature of distributed environments is distributed data and concurrent processing on
distributed nodes, which adds a level of complexity. To make the development and execution of
distributed workflows easy, the platform provides a transparent communication mechanism which
takes care of the network communication between objects. Transparency is the important feature:
it hides the details of remote communication and allows to work with local and remote objects in
the same way. A workflow developed and tested locally runs distributed without changes, except
for where its models come from.

A distributed MuPIF platform consists of:

* a **nameserver**, where all services and models are registered and found;
* **model servers** and **execution servers** on the computers of the partners, which start model
  instances on request;
* workflows, run by the users or by the **scheduler** of MuPIF DB (:numref:`sect-mupifdb`);
* a **VPN** joining all computers (:numref:`VPN`).

The demo infrastructure (:numref:`sect-demo-infrastructure`) runs all central services in one
container.


Communication layer
--------------------

The communication layer is built on `Pyro5 <https://pyro5.readthedocs.io>`__, which provides a
transparent distributed object system fully integrated into Python. It takes care of the network
communication between objects when they are distributed over different machines. One just calls a
method on a remote object as if it were a local object. This is achieved by so-called proxies: a
proxy is a special kind of object which acts as if it were the actual object; it forwards the
calls to the remote object and passes the results back to the calling code. There is thus no
difference between a workflow for the local and the distributed case, except for the
initialization, where instead of creating a local object, one connects to a remote one.

.. _fig-local-remote-comm:
.. figure:: img/local-remote-comm.*

   Comparison of local vs. remote object communication scenarios

To make an object remotely accessible, it is registered with a daemon, a server-side object which
dispatches incoming remote method calls to the appropriate objects. The process of object
registration and of communication with remote objects (compared to local objects) is illustrated
in :numref:`fig-local-remote-comm`.


.. _sect-nameserver:

Nameserver
-----------

To find remote objects at run time, the platform uses a **nameserver**, a phone book of Pyro
objects: it maps logical names (such as ``CVUT.Thermal_demo``) to the exact network location of
the object (its URI), and stores *metadata tags* with each entry, by which objects can be
searched (e.g. all model servers of a model). Model servers, execution servers, schedulers and
the models of running workflows are registered there.

Every MuPIF installation finds the nameserver of its platform as described in
:numref:`sect-connect-infrastructure` (``MUPIF_NS``). A nameserver is started with
``mupif-cli ns serve --host <address> --port <port> [--storage sql:<file>]``, which uses the TLS
configuration of MuPIF (:numref:`sect-pyro-tls`), or with the ``pyro5-ns`` command of Pyro5 (without
TLS); ``<address>`` is the host's VPN address, not ``0.0.0.0`` (which would also expose it outside the
VPN). The examples start one of their own (``examples/runex.py``, ``examples/runns.py``, or
:obj:`mupif.pyroutil.runNameserverBg` in Python).
In code, :obj:`mupif.pyroutil.connectNameserver` returns a proxy of the nameserver:

.. code-block:: python

   import mupif as mp
   ns = mp.pyroutil.connectNameserver()   # uses MUPIF_NS


Passing data between computers
-------------------------------

An important aspect of distributed workflows is how data are exchanged between models running at
different locations. Through the ``get`` and ``set`` methods, the receiving side gets either a
local copy of the remote data, or a proxy of the remote data:

-  Exchanging copies is the default for MuPIF data types (they are serialized and sent by value).
   It is efficient for objects with a small memory footprint. The receiving side gets its own
   copy, so modifying it does not affect the source, and repeated method calls on a local object
   are much cheaper than calls to a remote one.

-  Exchanging proxies (references to remote data) avoids copying, which can be prohibitively
   expensive for large data structures. However, every method call is then a network call to the
   computer owning the object, and that computer must be reachable by the receiver.

The relative efficiency depends on the problem: the size of the data, the frequency of operations
on them, etc. To pass a field as a proxy, the model can register it with its daemon and return its
URI, as done by :obj:`mupif.Model.getFieldURI`:

.. code-block:: python

   import Pyro5.api
   uri = model.getFieldURI(mp.DataID.FID_Temperature, 0.*mp.U.s)
   field = Pyro5.api.Proxy(uri)       # calls on field go to the computer of the model

Files are transferred by :obj:`~mupif.PyroFile`, in chunks.

.. _sect-received-data:

Data received from other processes
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Without TLS (:numref:`sect-pyro-tls`), any process which can reach a daemon can call it, and with
TLS any holder of a certificate of the platform; the arguments of a call are deserialized before the
method is even looked up. Deserializing data from
another process therefore never runs code chosen by the sender:

-  Objects travel as dictionaries of their attributes, with the name of their class in
   ``__class__``. Only these classes are rebuilt (:func:`mupif.baredata.resolveClass`): subclasses
   of :obj:`~mupif.BareData` and enumerations defined in the receiving process, ``numpy.ndarray``,
   and astropy units and quantities. A module of mupif is imported if needed; no other module is
   imported because a sender named it. **A data class defined outside mupif** (e.g. in the module
   of a model) is therefore rebuilt only if its module is already imported where it is received.
   Classes sent as values (a ``type`` argument) are accepted if they are such classes, built-in
   classes or classes of mupif (:func:`mupif.baredata.resolveType`).
-  Nothing is unpickled. Log records of remote models travel as dictionaries of plain values
   (:func:`mupif.pyrolog.recordToDict`), also when the monitor or MuPIF DB read the tail of a log.
   Objects carrying a pickle (``__pickle__``), and pickled log records, as sent by mupif before
   2.4, are refused: remote log lines between such versions and newer ones are lost (the
   computation is not affected).
-  HDF5 files store the unit and the time of fields as plain values, and the class of a mesh only
   among the subclasses of :obj:`~mupif.UnstructuredMesh`. Files written by mupif before 2.4 store
   unit and time pickled; they are refused unless loaded with ``allowPickle=True``
   (:obj:`mupif.Field.makeFromHdf5`, ``SingleFileTemporalField.openData``), which should only be
   done for trusted files; saving the data again writes the new format.

The network itself must still be protected (:numref:`VPN`): these rules stop a peer from
running code through the data it sends, not from calling the methods a daemon exposes.


Model servers
--------------

The resources of a computer are offered to the platform by a **model server**
(:obj:`mupif.ModelServer`). Each computer offering a model runs a model server, registered in the
nameserver; it starts instances of its model on request of workflows, each in a separate process
(to allow true concurrency and to isolate the models), limits the number of instances running at
once, and cleans up after them. The model is reached by the workflow through a proxy, as any remote
object; see :numref:`fig-jobmanager-control-flow`.

.. _fig-jobmanager-control-flow:
.. figure:: img/jobmanager-control-flow.*

   Typical control flow with resource allocation using ModelServer.

A model server is a few lines of Python (*examples/04-jobMan-distrib/server.py*):

.. code-block:: python

   import mupif as mp
   import application2

   ns = mp.pyroutil.connectNameserver()
   mp.ModelServer(
       ns=ns,
       appClass=application2.Application2,   # the model class
       appName='mupif/example04/jobMan',     # name in the nameserver
       maxJobs=4,                            # at most 4 instances at once
   ).runServer()

The model is then instantiated and executed upon request; :obj:`~mupif.ModelServer.runServer`
registers the server in the nameserver and serves requests until the process is stopped. The
server becomes available at an arbitrary port, which must be reachable from all clients in the VPN.
Other options (see :obj:`mupif.ModelServer`): ``workDir`` (where the jobs' working directories
are created), ``includeFiles`` (files copied to each job directory), ``instance`` (see below),
``launcher`` (how job processes are started). Log messages of each job are kept in its working
directory and forwarded to the workflow (:numref:`sect-remote-logging`).

The model server registers itself with tags: ``type:jobmanager``, its name, ``ModelID:<ID>`` of its
model, and the ``Accuracy_*``, ``Robustness_*``, ``Runtime_*`` derived from the model's ``Solver``
metadata. Workflows find model servers by these tags (:numref:`sect-model-placement`).

Several instances
~~~~~~~~~~~~~~~~~~

The same model server can run several times, e.g. on several computers, to offer more capacity.
The first instance registers under its name (``appName``); further instances under
``<appName>~<instance>``, where the instance ID is given by the ``instance`` argument or the
environment variable ``MUPIF_MODELSERVER_INSTANCE`` (letters, digits, ``.``, ``_``, ``-``), or
generated from the host name and process ID. Workflows asking for the model server by name use any
of its instances. Entries of instances which crashed are removed from the nameserver when another
instance starts (and by the MuPIF DB scheduler), and a running server restores its registration
if it disappears. *examples/14-multipleModelServers* runs three model servers of one model.

The model servers of a platform are listed by::

   python -m mupif servers

which prints, for each server, its nameserver entry, the number of jobs (maximum, running,
total), the running jobs and the status.


.. _sect-model-placement:

Placement of models
--------------------

When a workflow is initialized, each of its remote models (given by ``Jobmanager`` and/or
``ModelID``, see :numref:`sect-workflow-dev`) is allocated on a suitable server
(:mod:`mupif.modelplacement`):

#. **compatible servers** are found in the nameserver: model servers carrying the ``Jobmanager``
   name (any instance) or the tag ``ModelID:<id>``, and, for models with ``ModelID``, execution
   servers;
#. servers not carrying all tags *required* by the selected execution profile are excluded;
#. the rest are ranked: servers with a free slot first; model servers before execution servers
   where the model package is ready, before other execution servers (which must prepare it first);
   then more *optional* tags of the profile matched; then lower load; ties are broken randomly, so
   that workflows started at once spread over the servers;
#. the model is allocated on the first server; if that fails (busy meanwhile, cannot run the
   model), the next one is tried. If none has a free slot, the allocation fails with
   :obj:`~mupif.modelserverbase.ModelServerNoResourcesException`.

The same ranking is used by the MuPIF DB scheduler to decide whether the models of an execution can
be allocated before starting it.


.. _sect-execution-servers:

Execution servers and model packages
-------------------------------------

A model server (above) serves one model, which must be installed on its host beforehand, by hand.
An **execution server** (:obj:`mupif.ExecutionServer`) is a generic compute node: it runs **any
model package published to a registry**, on demand, and each package brings its own environment.
Nothing has to be installed or copied to the host for a new model: it is published once, and every
execution server can run it.

The registry is mupifDB (collection ``Models``, archives in GridFS); a local directory can be used
instead (:obj:`mupif.modelpackage.DirectoryRegistry`), e.g. for tests.

Model packages
~~~~~~~~~~~~~~~~~~~~

A model package is a directory with the model code, its environment and a manifest
``mupif-model.toml`` (:obj:`mupif.modelpackage`)::

   oofem-thermal/
       mupif-model.toml
       pixi.toml            # the environment: Python, mupif, the solver (conda-forge, PyPI)
       pixi.lock            # ... exactly as locked (reproducible)
       oofemthermal/
           __init__.py
           model.py         # class ThermalModel(mupif.Model)

.. code-block:: toml

   ID = "oofem-thermal"                  # the model ID workflows ask for (ModelID)
   Version = "1.2"                       # immutable once published
   Entrypoint = "oofemthermal.model:ThermalModel"
   Description = "Stationary heat transfer, OOFEM"
   RequiresHost = []                     # host capabilities, see below

   [Runtime]
   Type = "pixi"                         # or "apptainer" (a container image, see below), or
                                         # "python": the execution server's own environment
   Environment = "default"

The environment is a `pixi <https://pixi.sh>`_ project: ``pixi.toml`` lists the dependencies
(conda-forge packages including compiled solvers and their libraries, PyPI packages including
mupif), ``pixi.lock`` pins them exactly. Execution servers install it with ``pixi install --locked``:
the environment is never re-solved, so every server runs exactly what was published. Create the
lock file with ``pixi lock`` (or ``pixi install``) in the package directory before publishing.

A package is identified by the **digest** (``sha256``) of its archive, packed deterministically (the
same files always give the same digest). Pack and check a package, and publish it (an administrator
account of mupifDB; the API address is ``$MUPIFDB_REST_SERVER``, the account is in the JSON file
``$API_CREDENTIALS_FILE``)::

   $ python -m mupif.modelpackage build oofem-thermal/
   oofem-thermal@1.2 sha256:3f9a... (5321 bytes)
   $ python -m mupif.modelpackage publish oofem-thermal/
   Published oofem-thermal@1.2 sha256:3f9a...
   $ python -m mupif.modelpackage show oofem-thermal

mupifDB checks the archive as execution servers will unpack it, records its digest and refuses a
version published before.

Container images (Apptainer)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

A package may instead bring a whole container image, run by `Apptainer <https://apptainer.org>`_
(Singularity), which needs no root and is available on most HPC systems:

.. code-block:: toml

   [Runtime]
   Type = "apptainer"
   Image = "oras://ghcr.io/cvut/oofem@sha256:3f9a..."   # pinned by digest
   # or a SIF file, verified against its digest by the server:
   # Image = "https://data.example.org/oofem-1.2.sif"   (or "file:///shared/images/oofem-1.2.sif")
   # ImageDigest = "sha256:..."
   Gpu = false                                          # true: NVIDIA GPUs (--nv)
   Python = "python3"                                   # the interpreter in the image

The image must contain Python and mupif (with execution servers); the model code may come with the
package or be installed in the image. A ``file://`` image is read only from the directories the
execution server is configured with (``imageDirs``, or ``MUPIF_APPTAINER_IMAGE_DIRS``, separated
by ``:``): a package cannot make the server read other files. Images are limited to
``MUPIF_MAX_IMAGE_BYTES`` (default 64 GiB); package archives to ``MUPIF_MAX_PACKAGE_BYTES``
(default 256 MiB, as MuPIF DB accepts), and their unpacked size and number of files to
``MUPIF_MAX_PACKAGE_UNPACKED`` (4 GiB) and ``MUPIF_MAX_PACKAGE_MEMBERS`` (100000). Images are immutable: registry images (``docker://``,
``oras://``) must be pinned by digest (a tag can be moved), SIF files by ``ImageDigest``. The
execution server obtains the image once into its package cache (``apptainer pull``, or download and
verification) and runs each job with ``apptainer exec --contain --cleanenv``:

* the package directory is mounted read-only at ``/mupif/package``, which is ``PYTHONPATH``;
* the job's work directory is mounted at its own path;
* only the job's ``MUPIF_*`` variables and the variables, ``PATH`` entries and directories
  (``Bind``, default: ``Path``) of the host capabilities the model requires are passed in;
* the network is the host's, so the model is reachable over Pyro as any job.

A package with ``Gpu = true`` runs only on servers declaring the host capability ``gpu``.

Build an image from a definition file without root (``apptainer build --fakeroot image.sif
image.def``) and publish it to an OCI registry (``apptainer push image.sif oras://...``), or put it
on a file system shared by the execution servers. See *examples/16-apptainer*.

Running an execution server
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The host needs mupif, pixi and/or Apptainer for the runtimes it offers (not mupifDB), and an account
of the mupifDB API (an ordinary one: reading packages). Use an ``https://`` URL of the API, unless
the connection runs inside the VPN: over plain ``http://`` to another host, the server warns that
the password and token travel unencrypted (``MUPIFDB_REQUIRE_HTTPS=1`` refuses it)::

   import mupif as mp
   from mupif.mupifdbclient import MupifDBRegistry

   ns = mp.pyroutil.connectNameserver()
   mp.ExecutionServer(
       ns=ns, appName='CVUT.exec01', maxJobs=4,
       registry=MupifDBRegistry(),            # $MUPIFDB_REST_SERVER, $API_CREDENTIALS_FILE
       cacheDir='/var/cache/mupif-packages',  # packages and their environments (may be large)
       maxCacheBytes=50*2**30,                # least recently used packages removed above this
       hostCapabilities={'abaqus': {'Version': '2024', 'Path': ['/opt/abaqus/bin'],
                                    'Env': {'LM_LICENSE_FILE': '27000@licsrv'},
                                    'Bind': ['/opt/abaqus']},   # into containers
                         'gpu': {}},                            # NVIDIA GPUs for containers
       prefetch=['oofem-thermal'],            # prepared ahead of the first request
   ).runServer()

When a workflow asks for a model, the server

1. refuses at once (:obj:`~mupif.modelserverbase.ModelServerCannotRunException`) if the model is
   not in the registry, its runtime is not supported, or a host capability it requires is not
   configured; the workflow tries another server;
2. on the first request for the package (*on demand*): downloads it, verifies it against the
   recorded digest, extracts it into its cache and installs its environment -- this may take
   minutes and does not count into the job start timeout; later requests start at once. A package
   which cannot be prepared is refused quickly for a while (no repeated long builds);
3. starts the job: the model class is imported from the package by the environment's own
   interpreter.

**Host capabilities** describe what a host offers beyond packages, typically a licensed solver
which cannot be redistributed: the package contains only the MuPIF wrapper and lists the capability
in ``RequiresHost``; its jobs get the ``Path`` and ``Env`` of that capability (and only of those
they require). Jobs in containers also get its ``Bind`` directories mounted (the tool must be able to
run in the container's userland).

Execution servers are registered with the tags ``type:executionserver``, ``runtime:<type>``,
``host:<capability>``, and ``ModelID:<id>``, ``ModelID:<id>@<version>`` of the packages *ready* on
them (prepared, so that a job starts at once).

Workflows
~~~~~~~~~~~~~

A workflow model given by ``ModelID`` may run on any execution server; ``ModelVersion`` pins the
package version (default: the latest one)::

   'Models': [{'Name': 'thermal', 'ModelID': 'oofem-thermal', 'ModelVersion': '1.2'}]

The model is placed (see :obj:`mupif.modelplacement`) on a model server of that model if one has a
free slot, else on an execution server where the model is ready, else on another execution server
(which prepares it first). :obj:`mupif.Workflow.getModelPackages` returns the package each model
ran (ID, version, digest); mupifDB stores it with the execution (``ModelPackages``).

Execution servers do not carry the model tags of execution profiles (``Accuracy_*`` etc. describe
one model, an execution server runs many): a profile *requiring* such tags excludes them.

Security
~~~~~~~~~~~~

A client can only name a model ID: the code run is always a published package, verified by its
digest. Publishing is therefore what gives the right to run code on execution servers: in mupifDB,
only administrators may publish. Pyro itself has no authentication: as for model servers, the VPN
is the boundary. Jobs of ``pixi`` and ``python`` packages are not sandboxed beyond the account the
execution server runs as; run it under a dedicated account. Container jobs (``apptainer``) see their
own userland, a private ``/tmp`` and home, and only the directories mounted for them; they still run
as that account and share the host's network.

See *examples/15-executionServer* (pixi) and *examples/16-apptainer* (container) for complete
examples.


.. _sect-remote-logging:

Logging of remote models
-------------------------

Log messages of models running on servers are forwarded to the workflow which uses them, so that
the user sees the log of the whole distributed computation in one place. A workflow passes the URI
of a log receiver (:obj:`mupif.pyrolog.PyroLogReceiver`) to the servers; the job processes get it
in the environment variable ``MUPIF_LOG_PYRO`` and send their log records there, in addition to the
log file ``_mupif_job.log`` in the job's working directory (jobs log at the ``DEBUG`` level).
Workflows run by the MuPIF DB scheduler log into the execution record (``Execution.Log_URI``);
workflows run locally forward the remote logs to their own logger.


.. _sect-cli:

Command line tools
-------------------

``python -m mupif`` (also installed as ``mupif-cli``) inspects a running platform (the nameserver
is found through ``MUPIF_NS``); the output is JSON:

.. list-table::
   :header-rows: 1
   :widths: 25 75

   * - Command
     - Output
   * - ``version``
     - The installed mupif version (repository, branch, commit).
   * - ``ns``
     - The entries of the nameserver with their metadata tags.
   * - ``servers``
     - The model servers: jobs (maximum, running, total), running jobs, status.
   * - ``schedulers``
     - The MuPIF DB schedulers: their status and statistics of executions.
   * - ``schedmon``
     - A live view of the scheduler in the terminal: executions by status, the latest ones, and
       the tails of the logs of the running ones.
   * - ``vpn``
     - The peers of the WireGuard VPN (run on the VPN hub; reads ``wg-json`` through
       ``sudo``).

Model packages for execution servers are built, published and inspected with
``python -m mupif.modelpackage build|publish|show`` (:numref:`sect-execution-servers`).

The web monitor of the platform (:numref:`sect-monitor`) shows the same information in a browser.


Security of the platform
-------------------------

Pyro has no authentication of its own: anybody who can reach the nameserver and the servers can use
them. The security of a MuPIF platform therefore relies on the **VPN** (:numref:`VPN`): all
services should listen only on the VPN, whose peers are authenticated by their keys, and the traffic
between them is encrypted. Model servers and execution servers run models under the account they
run as; run them under dedicated accounts. The REST API of MuPIF DB has accounts of its own
(:numref:`sect-mupifdb`). The ssh tunnels used by older versions of MuPIF are no longer supported.

The VPN admits computers, not people or processes: every user and every process of a computer in
the VPN (a shared login node of a cluster, a workstation of a partner) can reach the nameserver, and
could register a model of its own under the name of a real one -- workflows would then send their
inputs to it and take its results -- or remove the entries of others. **Pyro TLS** closes this for
peers without a certificate of the platform, and is recommended for production platforms.

.. _sect-pyro-tls:

Pyro TLS
~~~~~~~~~

With TLS, every Pyro connection of the platform (to the nameserver, model and execution servers,
models, files, log servers) is encrypted, and both sides present a certificate issued by the
platform's own certificate authority (CA): a process without such a certificate cannot connect at
all, and a workflow does not talk to a server whose certificate is not of the CA. It is off by
default; all processes of a platform must use it, or none (a process without TLS cannot talk to one
with it).

#. **The CA**, once, on a computer of the administrator (not on a node)::

      mupif-cli tls ca /secure/mupif-ca            # ca.crt, ca.key

   ``ca.key`` issues certificates: keep it there.

#. **A certificate per node** (a computer running MuPIF processes), naming the addresses its
   daemons are reached at: Pyro URIs carry the IP address from which the node reaches the
   nameserver, i.e. its VPN address::

      mupif-cli tls issue /secure/mupif-ca node1 --host 10.0.0.5       # node1.crt, node1.key
      mupif-cli tls show /secure/mupif-ca/node1.crt

   Copy ``ca.crt``, ``node1.crt`` and ``node1.key`` to the node (the key readable by the account
   running MuPIF only). Certificates are valid for 825 days by default (``--days``); there is no
   revocation list: a certificate stays valid until it expires, so issue short-lived ones to people
   or computers which may leave, and replace the CA (all certificates) if a key is lost.

#. **On every node**, for every MuPIF process (nameserver, servers, workflows, the scheduler and
   the API of MuPIF DB, the monitor)::

      export MUPIF_SSL_CERT=/etc/mupif/node1.crt
      export MUPIF_SSL_KEY=/etc/mupif/node1.key
      export MUPIF_SSL_CA=/etc/mupif/ca.crt

   and the nameserver is run by ``mupif-cli ns serve``. The settings are read when ``mupif`` is
   imported (:func:`mupif.pyroutil.configureTLS` does the same in code, before the first
   connection); a missing or unusable file is an error, never a silent fallback to plain
   connections. Jobs of model and execution servers get the configuration of their server
   (containers: the files are bound read-only).

``MUPIF_SSL_CHECK_HOSTNAME=0`` makes clients accept a server certificate of the CA whatever address
it names, for nodes whose address is not known when the certificate is issued (compute nodes of a
cluster); any certificate of the CA can then serve any address.

What TLS does not do: a holder of a certificate of the platform is trusted as before, and may still
register any name in the nameserver. A process without a certificate cannot call anything, but it can
still open connections: one which connects to a model (a job, served by a single loop) and sends
nothing holds the model up until it closes or 60 s pass (``COMMTIMEOUT``), with or without TLS. Give
certificates only to partners who run services of the platform, keep the VPN (TLS does not hide which
ports are open), and let the nameserver listen on the VPN address only. Pyro's own settings (``PYRO_SSL*``, used by ``pyro5-ns``) are not recommended:
they also trust the public CAs of the system, so a peer with any publicly issued certificate is
accepted.
