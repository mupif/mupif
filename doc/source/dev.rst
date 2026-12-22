Development notes
====================

MuPIF is developed on GitHub (`github.com/mupif/mupif <https://github.com/mupif/mupif>`__);
bugs and proposals are reported as `issues <https://github.com/mupif/mupif/issues>`__, changes are
contributed as pull requests against the ``master`` branch.

Development installation
-------------------------

Clone the repository and install it in editable mode with the pinned dependencies::

   git clone https://github.com/mupif/mupif.git
   cd mupif
   pip install -r requirements.txt
   pip install -e .

Dependencies are declared in ``pyproject.toml``: ``dependencies`` lists the packages mupif imports,
the extras ``vtk``, ``numexpr``, ``test`` and ``docs`` the optional ones. ``requirements.txt`` pins
the versions CI, the Dockerfile and readthedocs install, of exactly the packages of
``dependencies`` and the ``test`` and ``docs`` extras: ``mupif/tests/test_packaging.py`` fails when
the two files differ, so a new import means a line in both. The version is ``__version__`` in
``mupif/__init__.py``; this manual reads it from there.

Tests
------

* Unit tests: ``python -m pytest`` from the top-level directory (``pytest.ini`` sets the test
  directory ``mupif/tests`` and a timeout per test). Tests which start servers run them in child
  processes; the nameserver they need is started by the tests themselves.
* Examples: ``python examples/runex.py`` runs all examples, ``python examples/runex.py 15 16`` the
  examples skipped by default (they need pixi or Apptainer).

The continuous integration (GitHub Actions, ``.github/workflows/mupif.yml``) runs flake8 (syntax
errors, undefined names, unused variables, bare ``except``), the unit tests and the examples on
Linux with Python 3.11, 3.12 and 3.13 and on Windows with Python 3.11; it builds the wheel and
installs it into a clean environment (job ``package``), and runs a distributed example in Docker
containers joined by a WireGuard VPN (``tools/vpn/wireguard``, see its README; the keys are
generated for each run).

Documentation
--------------

This manual is written in reStructuredText (and one Jupyter notebook) in ``doc/source`` and built
with Sphinx; the reference chapter is generated from the docstrings. With the dependencies of
``requirements.txt`` installed, build the HTML version with::

   make -C doc html          # output in doc/build/html

The online version at `mupif.readthedocs.io <https://mupif.readthedocs.io>`__ is built by Read the
Docs (``.readthedocs.yaml``). Diagrams are written in `mermaid <https://mermaid.js.org>`__.

Testing under Wine
-------------------

The `wenv <https://pypi.org/project/wenv/>`__ package can be used for testing MuPIF on the Windows
platform under Linux. Several dependencies are compiled for amd64 only, thus the Wine platform must
be set to ``win64`` in wenv's config file (e.g. ``~/.wenv.json``)::

    {"arch":"win64"}

The installation is then:

.. code-block:: bash

   pip install wenv
   wenv init
   wenv pip install --only-binary=pyrsistent -r requirements.txt

The last line prevents compilation of complex packages from the source (binaries are available).
``examples/runex.py --wenv all`` runs the examples (or only their main scripts or servers:
``--wenv main``, ``--wenv servers``) under Wine.
