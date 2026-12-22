.. _sect-platform-installation:

Installation
=============

There are two ways to start with MuPIF:

* **Install the mupif package** on your computer (this chapter). This is all you need to develop
  models and workflows and to run them locally; the examples start their own nameserver.
* **Run the demo infrastructure** (:numref:`sect-demo-infrastructure`), a Docker container with
  all central services (nameserver, MuPIF DB with its scheduler and web interface, monitor, demo
  model servers), to see the whole platform working, including the Digital Twin and the web
  interface.

Joining an existing distributed platform (a project infrastructure) needs, in addition, the VPN
configuration and the nameserver address from its administrators, see
:numref:`sect-connect-infrastructure`.


Prerequisites
--------------

* **Python 3.11 or newer** (tested with 3.11 to 3.13 on Linux and with 3.11 on Windows). On
  Linux, the system Python is usually fine; otherwise use the installers from
  `python.org <https://www.python.org/downloads/>`__, or a Conda / `pixi <https://pixi.sh>`__
  environment. A virtual environment (``python -m venv``) is recommended.
* **git**, as MuPIF is installed from its git repository (Linux: package ``git``; Windows:
  `Git for Windows <https://git-scm.com/download/win>`__).

Optional, depending on what you do:

* `WireGuard <https://www.wireguard.com/install>`__: to join a distributed MuPIF platform over
  its VPN (:numref:`VPN`).
* `pixi <https://pixi.sh>`__ and/or `Apptainer <https://apptainer.org>`__: on hosts running
  execution servers (:numref:`sect-execution-servers`).
* The extras of the mupif package (see below): ``vtk`` (reading and writing VTK files),
  ``numexpr`` (:obj:`~mupif.AnalyticalField`).
* `ParaView <https://www.paraview.org/>`__: viewing fields exported to VTK / XDMF files.
* `Docker <https://docs.docker.com/get-docker/>`__ with the compose plugin: running the demo
  infrastructure.


Installing mupif
-----------------

Package only
~~~~~~~~~~~~~

Install the latest version from the ``master`` branch on GitHub (re-run the command to update)::

   pip install --upgrade git+https://github.com/mupif/mupif.git@master

Optional features need extras, given in brackets (several separated by commas)::

   pip install --upgrade "mupif[vtk,numexpr] @ git+https://github.com/mupif/mupif.git@master"

The extras are ``vtk`` (VTK files: ``vtk``, ``pyvtk``), ``numexpr`` (:obj:`~mupif.AnalyticalField`),
``test`` (what the unit tests need) and ``docs`` (building this manual); the dependencies and
extras are declared in ``pyproject.toml``.

Full source (recommended for developers)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Clone the repository and install it in *editable* mode, so that the installation follows your
working copy; you also get the examples, tests and this documentation::

   git clone https://github.com/mupif/mupif.git
   cd mupif
   pip install -e ".[test]"

Update with ``git pull`` in the repository. The exact versions of the dependencies used for
testing (those of ``pyproject.toml`` with the ``test`` and ``docs`` extras) are pinned in
``requirements.txt`` (``pip install -r requirements.txt``).

Checking the installation
~~~~~~~~~~~~~~~~~~~~~~~~~~

The ``mupif`` command line interface (``python -m mupif``, also installed as ``mupif-cli``) prints
the installed version (the repository, branch and commit it was installed from)::

   python -m mupif version

In a git checkout (editable install), this command reads the repository and needs the
``gitpython`` package (``pip install gitpython``).

``python -m mupif --help`` lists the other commands, which inspect a running platform
(:numref:`sect-cli`).


Tests and examples
-------------------

Unit tests
~~~~~~~~~~~

MuPIF comes with unit tests (in ``mupif/tests``) run by `pytest <https://pytest.org>`__. From the
top-level directory of the repository run::

   pip install -e ".[test]"
   python -m pytest

The settings are in ``pytest.ini``. The whole suite takes a few minutes. Tools such as pixi and
Apptainer are replaced by fakes in the tests; the test with a real container image runs only when
``MUPIF_TEST_APPTAINER_IMAGE`` names a SIF image containing mupif.

Running examples
~~~~~~~~~~~~~~~~~

The examples in the ``examples`` directory (also
`on GitHub <https://github.com/mupif/mupif/tree/master/examples>`__) illustrate the use of the
platform and serve as a check of the installation. The script ``runex.py`` runs them: it starts a
nameserver in the background, starts the servers an example needs, runs it, and cleans up::

   cd examples
   python runex.py         # all examples (except those marked as skipped)
   python runex.py 1 6 14  # selected examples

.. list-table:: Examples
   :header-rows: 1
   :widths: 25 75

   * - Directory
     - What it shows
   * - ``01-local``
     - Two models coupled locally in a time loop, exchanging a property.
   * - ``02-distrib``
     - The same with one model running in a remote process, registered in the nameserver.
   * - ``03-field-local``
     - Mesh and field: evaluation in a point, export to VTK.
   * - ``04-jobMan-distrib``
     - A model server starting instances of the model of example 02 on request.
   * - ``05-units-local``
     - Physical units and their conversions.
   * - ``06-stacTM-local``
     - Stationary thermo-mechanical workflow (a workflow class) with the demo thermal and
       mechanical models, field transfer between different meshes.
   * - ``07-stacTM-JobMan-distrib``
     - Example 06 with both models on model servers.
   * - ``08-transiTM-JobMan-distrib``
     - Transient thermo-mechanical workflow with models on model servers.
   * - ``09-operatorEmail``
     - A model asking a human operator by e-mail (skipped by default).
   * - ``10-jobMan-distrib-PBS``
     - A model submitting its computation to a PBS / Slurm batch system (not run by
       ``runex.py``).
   * - ``11``
     - Workflow exchanging structured data (grain states) as ``HeavyStruct`` (the distributed
       variant ``11d`` is skipped by default).
   * - ``12``
     - Lookup tables (not run by ``runex.py``).
   * - ``13``
     - A workflow whose model with input/output metadata runs on a model server.
   * - ``14-multipleModelServers``
     - Several instances of a model server, models given by ``ModelID``, load spreading,
       execution profiles.
   * - ``15-executionServer``
     - An execution server running a model package with its own pixi environment (needs pixi and
       network; run explicitly: ``python runex.py 15``).
   * - ``16-apptainer``
     - The same with a container image (needs Apptainer; run explicitly).


.. _sect-connect-infrastructure:

Connecting to a MuPIF infrastructure
-------------------------------------

MuPIF runs on a single computer without any infrastructure: the examples start a nameserver of
their own. To use a distributed platform (models on servers of other partners, the MuPIF DB
scheduler, the Digital Twin), your computer has to reach its services:

#. **VPN**: computers of a MuPIF platform communicate over a WireGuard VPN. Request a
   configuration file from the platform administrators and install it, see :numref:`sect-vpn-setup`.
#. **Nameserver**: MuPIF finds models and servers through the nameserver of the platform
   (:numref:`sect-nameserver`). You need its address and port, e.g. ``172.22.2.1:10000`` (for IPv6,
   enclose the address in brackets: ``[fd4e:6fb7:b3af:0000::1]:10000``).

The nameserver address (the ``host:port`` string) is looked up in this order:

#. arguments passed explicitly in the code (``mupif.pyroutil.connectNameserver(nshost, nsport)``);
#. the environment variable ``MUPIF_NS``;
#. a file ``MUPIF_NS`` in the current directory;
#. a file ``MUPIF_NS`` in the directory of the installed ``mupif`` package;
#. a file ``MUPIF_NS`` in the user configuration directory (``~/.config/MUPIF_NS`` on Linux; on
   Windows the directory given by ``appdirs.user_config_dir()``, typically
   ``C:\Users\<User>\AppData\Local\MUPIF_NS``).

The file contains just the ``host:port`` string on its first line. For example::

   export MUPIF_NS=172.22.2.1:10000
   python -m mupif servers          # lists the model servers of the platform

If the platform uses Pyro TLS (:numref:`sect-pyro-tls`), its administrators issue a certificate for
your computer; set ``MUPIF_SSL_CERT``, ``MUPIF_SSL_KEY`` and ``MUPIF_SSL_CA`` as described there.

Logging
~~~~~~~~

MuPIF uses the standard Python ``logging`` module; it is configured when ``mupif`` is imported,
through environment variables:

* ``MUPIF_LOG_LEVEL``: the log level of the root logger (``DEBUG``, ``INFO``, ``WARNING``,
  ``ERROR``, ``CRITICAL``);
* ``MUPIF_LOG_FILE``: also write log messages to this file (overwritten if it exists).

Models running on remote servers send their log messages back to the workflow which started them
(:numref:`sect-remote-logging`).
