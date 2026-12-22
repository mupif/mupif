![MuPIF logo](logo/mupif-logo-blue.png)

MuPIF platform is an open-source, modular, and object-oriented simulation platform designed to create complex, distributed, multiphysics simulation workflows. It integrates existing simulation tools to handle various scales and processing chains.

Key features of MuPIF include:

* Distributed Design: Allows execution of simulation scenarios involving remote applications and data.
* Data Management System (DMS): Builds digital twin representations of physical systems, enhancing predictive simulations.
* Interoperability: Standardizes application and data component interfaces, enabling seamless integration of different simulation models and data types.
* Graphical Workflow Editor: Facilitates low-code workflow development and makes implementation more accessible.
* Security: Supports SSL or VPN-based secure communication and data exchange.

MuPIF is written in Python and can be used on various operating systems, making it a versatile tool for researchers and engineers.

[![Build](https://github.com/mupif/mupif/actions/workflows/mupif.yml/badge.svg)](https://github.com/mupif/mupif/actions/workflows/mupif.yml)
[![codecov](https://codecov.io/gh/mupif/mupif/branch/master/graph/badge.svg)](https://codecov.io/gh/mupif/mupif)
[![PyPI version](https://badge.fury.io/py/mupif.svg)](https://badge.fury.io/py/mupif)
[![Downloads](https://pepy.tech/badge/mupif)](https://pepy.tech/project/mupif)
[![Downloads](https://pepy.tech/badge/mupif/month)](https://pepy.tech/project/mupif)

## Documentation
* [User manual and reference](https://mupif.readthedocs.io/en/latest)
* [MuPIF homepage](http://www.mupif.org)

## Prerequisites
MuPIF requires Python 3.11 or newer. It is tested on Linux (Python 3.11 to 3.13) and Windows (Python 3.11). Network communication relies on the Pyro5 module.

## Installation

Install the current version from GitHub (in a virtual environment, `python -m venv`, is recommended):

    pip install --upgrade git+https://github.com/mupif/mupif.git@master

Optional features are extras: `vtk` (VTK files), `numexpr` (`AnalyticalField`), `test` (the unit tests), `docs`
(the manual), for example `pip install "mupif[vtk] @ git+https://github.com/mupif/mupif.git@master"`.

For development, clone the repository and install it in editable mode, with the test dependencies:

    git clone https://github.com/mupif/mupif.git
    cd mupif
    pip install -e ".[test]"
    python -m pytest

See the [installation chapter](https://mupif.readthedocs.io/en/latest) of the manual for details.

## License
MuPIF has been developed at Czech Technical University by Borek Patzak and coworkers and is available under GNU Library or Lesser General Public License version 3.0 (LGPLv3).

## Further information
Please consult MuPIF home page (http://www.mupif.org) for additional information.
