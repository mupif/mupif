.. _sect-demo-infrastructure:

Demo infrastructure (Docker)
=============================

A full MuPIF platform consists of several services: the nameserver, MuPIF DB (database, REST API,
scheduler, web interface), the monitor and model servers, usually on different computers joined
by a VPN (:numref:`sect-distributed-model`). For trying the platform out and for training, all of
them are packed into a single Docker container, the **demo infrastructure**
(`github.com/mupif/demo_infrastructure <https://github.com/mupif/demo_infrastructure>`__).

.. note::

   The demo infrastructure is intended solely for demonstration and training. For production,
   use a distributed setup secured within a private VPN (:numref:`VPN`); the deployment of the
   central services is described in the
   `MuPIF DB documentation <https://github.com/mupif/mupifDB/tree/master/doc/source>`__.


What runs in the container
---------------------------

The image is built from the current ``master`` branches of mupif, MuPIF DB and the monitor, and
runs the services under ``supervisord``:

.. list-table::
   :header-rows: 1
   :widths: 30 15 55

   * - Service
     - Port (inside)
     - Purpose
   * - Pyro5 nameserver
     - 10000
     - registry of models, servers and schedulers (:numref:`sect-nameserver`)
   * - MongoDB
     - 27017
     - database of MuPIF DB
   * - MuPIF DB REST API
     - 8005
     - workflows, executions, Digital Twin (EDM), model packages
   * - safe REST API
     - 8006
     - restricted public subset of the API (used by the monitor)
   * - MuPIF DB web interface
     - 5555
     - browsing workflows, creating and running executions, results
   * - workflow scheduler
     -
     - runs the executions scheduled in MuPIF DB
   * - scheduler monitor
     - 8001
     - ``python -m mupif schedmon`` in the browser
   * - platform monitor
     -
     - web page showing the nameserver, model servers, schedulers
   * - demo model servers
     -
     - ``CVUT.demo01`` (example 13), ``CVUT.Thermal_demo`` and ``CVUT.Mechanical_demo``
       (the thermal and mechanical demo models)
   * - Apache web server
     - 80
     - landing page and reverse proxy to the services above

The WireGuard VPN of the production setup is disabled in the demo.


Starting and stopping
----------------------

You need `Docker <https://docs.docker.com/get-docker/>`__ with the compose plugin, and network
access while the image is built (it clones the git repositories and installs packages). Then::

   git clone https://github.com/mupif/demo_infrastructure.git
   cd demo_infrastructure
   make            # = docker compose -f container.yml up --build --remove-orphans

The first build takes several minutes. The container runs in the foreground with its log on the
terminal; stop it with :kbd:`Ctrl-C`, or from another terminal with
``docker compose -f container.yml down``.

``make refresh`` rebuilds the image from scratch (``--no-cache``), pulling the latest versions of
all components.


Using the demo
---------------

Open ``http://localhost/`` in a web browser. The landing page links to:

* ``/web/`` -- the MuPIF DB web interface: workflows, executions, their inputs, outputs and logs;
* ``/mon/`` -- the platform monitor;
* ``/api/docs`` and ``/safe-api/docs`` -- the interactive documentation of the REST APIs;
* ``/sched/`` -- the scheduler monitor;
* the online workflow editor and Model API generator on mupif.org, and this manual.

To work with mupif inside the container, open a shell in it::

   make join       # = docker exec -it demo_infrastructure-central-1 /bin/bash

The variable ``MUPIF_NS`` is set there to the nameserver of the container and mupif is installed
from ``/var/lib/mupif/mupif-git`` (a clone of the repository with all examples), so for example::

   python3 -m mupif servers          # the demo model servers
   cd /var/lib/mupif/mupif-git/examples/13 && python3 main.py

The video `Installing the demo infrastructure
<https://www.mupif.org/media/videos/mupif_installing_demo_infrastructure.mp4>`__ on mupif.org
walks through these steps; further videos there show the web interface and running a workflow.


Limitations
------------

* Only port 80 is published to the host. A mupif installation on the host therefore cannot use
  the nameserver of the container directly (the services register addresses inside the
  container); run workflows and model servers inside the container, or deploy the services as
  described in :numref:`sect-distributed-model`.
* The data (MongoDB, nameserver) are not persistent: they are lost when the container is removed
  or rebuilt.
* There is no VPN and no authentication suitable for production use.
