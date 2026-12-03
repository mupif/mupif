.. _sect-mupifdb:

MuPIF DB and the scheduler
===========================

MuPIF DB (`github.com/mupif/mupifDB <https://github.com/mupif/mupifDB>`__) is the data management
system of the platform. It keeps the workflows available on the platform and records of their
executions, runs the executions on the distributed resources, stores the Digital Twins of the use
cases, and the model packages of execution servers. It consists of

* a **database** (MongoDB, with files in GridFS);
* a **REST API** (FastAPI) giving access to everything below, with user accounts; a restricted
  **safe API** exposes the public status information (used by the monitor);
* a **web interface** for browsing workflows, creating and running executions and viewing their
  results;
* one or more **schedulers**, background services which run the submitted executions.

This chapter describes MuPIF DB from the user's perspective. Its deployment, the configuration of
the scheduler and the REST API are documented in the
`MuPIF DB documentation <https://github.com/mupif/mupifDB/tree/master/doc/source>`__; the
demo infrastructure (:numref:`sect-demo-infrastructure`) runs all of it in one container.


Use cases and workflows
------------------------

Workflows are grouped into **use cases**. A workflow is registered (by a user with administrator
rights, in the web interface or through the REST API) by uploading its Python file, which
contains a :obj:`~mupif.Workflow` class, possibly with additional files it needs. MuPIF DB reads the
workflow metadata (:numref:`sect-workflow-dev`): its inputs and outputs, its models, execution
profiles and the mapping to the Digital Twin. Workflows are versioned: registering a workflow with
an existing ID creates a new version, and the older versions are kept, so that every execution
refers to the exact version it ran.


Executions
-----------

An **execution** is one run of a workflow (version) with given inputs. Its life:

#. The user creates an execution of a workflow (status ``Created``), chooses an execution profile
   if the workflow has several, and sets its inputs: values typed in directly, or the root
   entities of the Digital Twin from which the inputs are taken (:numref:`sect-digital-twin`).
#. The user schedules it (``Pending``).
#. A scheduler takes it (``Scheduled``) once the servers of its models have free slots, starts the
   workflow in a separate process (``Running``): the models are allocated on model servers or
   execution servers (:numref:`sect-model-placement`), the inputs are set, the workflow is solved
   and its outputs are stored in the execution record and, for outputs mapped to the twin, into new
   twin states.
#. The execution ends ``Finished`` or ``Failed``; its log (including the logs of the remote models)
   is stored with it. The owner can be notified by e-mail.

The execution record keeps the workflow version, the inputs and outputs, the execution profile, the
model servers on which the models ran and, for execution servers, the model packages (ID, version,
digest) — everything needed to trace and reproduce the result. Executions that cannot start
(servers unreachable, busy) wait and are retried; executions interrupted by a failure of the
scheduler are taken over and restarted by another one.


The scheduler
--------------

The scheduler is a background service of the central node; users never talk to it directly.
Several schedulers may run at once, on several hosts, for redundancy and capacity: each execution
is run by exactly one of them (under a lease). The schedulers are registered in the nameserver
(``type:scheduler``); their state and statistics are shown by ``python -m mupif schedulers``,
``python -m mupif schedmon`` (:numref:`sect-cli`) and the web monitor (:numref:`sect-monitor`).

Before starting an execution, the scheduler checks that every model of the workflow can find a
free slot on a compatible server (using the same ranking as the workflow itself,
:numref:`sect-model-placement`), so that no more executions are started than the servers can
serve. It also removes nameserver entries of model servers which have been unreachable for a while.


Model registry
---------------

MuPIF DB is also the registry of **model packages** run by execution servers
(:numref:`sect-execution-servers`): records of the published packages (ID, version, entry point,
runtime, required host capabilities, digest) with their archives. Packages are published by
administrators (``python -m mupif.modelpackage publish``); versions are immutable. Execution servers
read packages with an ordinary account.


Accessing MuPIF DB
-------------------

Web interface
   Browsing use cases, workflows (with their metadata and versions) and executions; creating,
   setting up and scheduling executions; downloading results and logs.
REST API
   Everything programmatically; the interactive documentation is at ``/api/docs`` of the server.
   The Python client functions are in the ``mupifDB.api.client`` module of MuPIF DB; mupif itself
   contains a small client for model packages (:mod:`mupif.mupifdbclient`), configured by the
   environment variables ``MUPIFDB_REST_SERVER`` (address of the API) and ``API_CREDENTIALS_FILE``
   (a JSON file with the account).
Digital Twin
   The EDM part of the REST API (``/api/EDM/...``) and the EDM Visualizer
   (:numref:`sect-digital-twin`).
