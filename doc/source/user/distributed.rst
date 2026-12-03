.. _sect-distributed-model:

Distributed Model
====================

Common feature of parallel and distributed environments is a distributed
data structure and concurrent processing on distributed processing
nodes. This brings in an additional level of complexity that needs to be
addressed. To facilitate execution and development of the simulation
workflows, the platform provides the transparent communication mechanism
that will take care of the network communication between the objects. An
important feature is the transparency, which hides the details of remote
communication to the user and allows to work with local and remote
objects in the same way.

The communication layer is built on `Pyro
library <https://pythonhosted.org/Pyro5/>`__ [4], which provides a
transparent distributed object system fully integrated into Python. It
takes care of the network communication between the objects when they
are distributed over different machines on the network. One just calls a
method on a remote object as if it were a local object – the use of
remote objects is (almost) transparent. This is achieved by the
introduction of so-called proxies. A proxy is a special kind of object
that acts as if it were the actual object. Proxies forward the calls to
the remote objects, and pass the results back to the calling code. In
this way, there is no difference between simulation script for local or
distributed case, except for the initialization, where, instead of
creating local object, one has to connect to the remote object.

.. _fig-local-remote-comm:
.. figure:: img/local-remote-comm.*

   Comparison of local vs. remote object communication scenarios


To make an object remotely accessible, it has to be registered with the
daemon, a special object containing server side logic which dispatches
incoming remote method calls to the appropriate objects. To enable
runtime discovery of the registered objects, the name server is
provided, offering a phone book for Pyro objects, allowing to search for
objects based on logical name. The name server provides a mapping
between logical name and exact location of the object in the network, so
called uniform resource identifier (URI). The process of object
registration and of communication with remote objects (compared to local
objects) is illustrated in :numref:`fig-local-remote-comm`.

Distributed aspects of the API
-----------------------------------

One of the important aspect in distributed model is how the data are
exchanged between applications running at different locations. The Pyro5
communication layer allows to exchange data in terms of get and set API
methods in two ways. The communication layer automatically takes care of
any object that is passed around through remote method calls. The
receiving side of a call can receive either a local copy of the remote
data or the representation of the remote data (Proxy).

-  The communication in terms of exchanging local object copies can be
   less efficient than communication with remote objects directly, and
   should be used for objects with low memory footprint. One potential
   advantage is that the receiving side receives the copy of the data,
   so any modification of the local copy will not affect the source,
   remote data. Also multiple method invocation on local objects is much
   more efficient, compared to costly communication with a remote
   object.

-  On the other hand, the data exchange using proxies (references to
   remote data) does not involves the overhead of creating the object
   copies, which could be prohibitively large for complex data
   structures. Also, when references to the remote objects are passed
   around, the communication channel must be established between
   receiving side and remote computer owning the actual object, while
   passing local objects requires only communication between caller and
   receiver.

Both approaches have their pros and cons and their relative efficiency
depends on actual problem, the size of underlying data structures,
frequency of operations on remote data, etc.

Pyro5 will automatically take care of any Pyro5 objects that you pass
around through remote method calls. If the autoproxying is set to on
(AUTOPROXY = True by default), Pyro5 will replace objects by a proxy
automatically, so the receiving side can call methods on it and be sure
to talk to the remote object instead of to a local copy. There is no
need to create a proxy object manually, a user just has to register the
new object with the appropriate daemon. This is a very flexible
mechanism, however, it does not allow explicit control on the type of
passed objects (local versus remote).

Typically, one wants to have explicit control whether objects are passed
as proxies or local copies. The get methods (such as *getProperty*,
*getField*) should not register the returned object at the Pyro5 daemon.
When used, the remote receiving side obtains the local copy of the
object. To obtain the remote proxy, one should use *getFieldURI* API
method, which calls getField method, registers the object at the server
daemon and returns its URI. The receiving side then can obtain a proxy
object from URI. This is illustrated in the following code snippet:

.. code-block:: python

   field_uri = Solver.getFieldURI(DataID.FID_Temperature, 0.0)
   field_proxy = Pyro5.Proxy(uri)

Requirements for distributed computing
-------------------------------------------

To enable the discovery of remote objects a nameserver service is
required, allowing to keep track of individual objects in network. It is
also allows to use readable uniform resource identifiers (URI) instead
of the need to always know the exact object id and its location.

The platform is designed to work on virtually any distributed platform,
including grid and cloud infrastructure. For the purpose of performing
simulations within a project, it is assumed that individual simulations
and therefore the individual simulation packages will be distributed
over the network, running on dedicated servers provided by individual
partners, forming grid-like infrastructure.

The MuPIF also supports integration of HPC recources, providing a support for simple integration of models running on HPC hardware.


Internal platform solution - ModelServer resource allocation
----------------------------------------------------------------

This solution has been developed from a scratch targeting fulfilment of
minimal requirements only while providing simple setup. The resource
allocation is controlled by *ModelServer*. Each computational server
within a platform should run an instance of ModelServer, which provides
services for allocation of application instances based on user request
and monitoring services.

The *ModelServer* is implemented as python object like any other platform
components and is part of platform source code. It is necessary to
create an instance of *ModelServer* on each application server and
register it on the platform nameserver to make it accessible for clients
running simulation scenarios. This allows to access *ModelServer*
services using the same Pyro technology, which makes the resource
allocation to be part of the the simulation scenario. Typically, the
simulation scenario script first establishes connection to the platform
nameserver, which is used to query and create proxies of individual
*ModelServers*. The individual *ModelServers* are subsequently requested
to create the individual application instances (using *allocateJob*
service) and locally represented by corresponding proxy objects.
Finally, the communication with remote application instances can be
established using proxies created in the previous step, see :numref:`fig-jobmanager-control-flow`
illustrating typical work flow in the distributed case.

The model server has only limited capability to control allocated
resources. In the present implementation, the server administrator can
impose the limit on number of allocated applications. The configuration
of the jobmanager requires only simple editing of configuration file.
The individual applications are spawned under new process to enable true
concurrency of running processes and avoid limitations of Python related
to concurrent thread processing.

.. _fig-jobmanager-control-flow:
.. figure:: img/jobmanager-control-flow.*

   Typical control flow with resource allocation using ModelServer.

The status of individual model servers can be monitored with the
jobManStatus.py script, located in tools subdirectory of the platform
distribution. This script displays the status of individual jobs
currently running, including their run time and user information. The
information displayed is continuously refreshed, see :numref:`fig-jobman-monitor`.

.. _fig-jobman-monitor:
.. figure:: img/jobman-monitor.png

   Screenshot of model server monitoring tool

The internal jobManager does not provide any user authentication service
at the moment. The user access is assumed to be controlled externally,
using ssh authorization. For example, to establish the authorized
connection to a remote server and platform services (jobManager) using a
ssh tunnel, a valid user credentials for the server are required. The
secured, authenticated connection is realized using setting up ssh
tunnel establishing a secure and trusted connection to a server. The ssh
connections can be authorized by traditional user/passwords or by
accepting public ssh keys generated by individual clients and send to
server administrators. More details are given in a Section on SSH
tunneling.

The status of individual computational servers can be monitored online
using the provided monitoring tool. A simple ping test can be executed,
verifying the connection to the particular server and/or allocated
application instance.

Setting up a Model Server
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The skeleton for application server is distributed with the platform and
is located in *examples/Example04-JobMan-distrib*.

The ``sever.py`` script runs the model server itself; it will become available for incoming connection (at an arbitrary port number, which is reachable from all clients in the VPN; see :numref:`sect-platform-installation` for details) and registers itself in the name server. Model will be then instantiated and executed upon request. (the :obj:`~mupif.ModelServer.runServer` is responsible for executing these steps).

Model server configuration options are :obj:`documented in the reference manual <mupif.ModelServer>`; of particular importance are the following parameters:

- ``ns``: name server is found via :obj:`mupif.pyroutil.connectNameserver` (the logic of using ``MUPIF_NS`` environemnt variable or configuration file is described in :numref:`sect-nameserver`);
- ``appClass``: model class;
- ``appName``: name under which the model will be registered in the name server;
- :obj:`~mupif.ModelServerBase.maxJobs` limiting the number of concurrent instances running;

:numref:`fig-thermo-mech-vpn` shows the distributed model running atop the VPN.

.. _fig-thermo-mech-vpn:
.. figure:: img/thermo-mech-vpn.*

   *Example16* thermo-mechanical analysis displaying ports in a distributed setup using VPN.


To start an application server run (*Example04-JobMan-distrib*)::

   $ python3 server.py

The command logs on screen and also in the ``server.log`` logfile the individual requests (as configured within ``setup.py``).

The status of the all model servers can be shown on-line from any computer by running (provided ``MUPIF_NS`` is set correctly)::

   $ python3 -m mupif.cli servers


.. code-block:: json

   [
       {
           "ns": {"name": "CVUT.demo01", "uri": "PYRO:obj_aca860f9d7834f2e8f8c81097f4981e2@172.24.1.1:38605", "metadata": {"type:jobmanager"}},
           "numJobs": {"max": 4, "curr": 0, "total": 4303},
           "jobs": [],
           "status": true,
           "signature": "Mupif.JobManager.ModelServer"
       }
   ]





.. _sect-execution-servers:

Execution servers and model packages
----------------------------------------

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
package or be installed in the image. Images are immutable: registry images (``docker://``,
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
of the mupifDB API (an ordinary one: reading packages)::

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

