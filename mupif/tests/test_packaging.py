'''
Packaging: pyproject.toml declares the dependencies, requirements.txt pins the tested versions of the same packages.
'''
import os
import re
import tomllib

import pytest

import mupif

top = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
pyproject = os.path.join(top, 'pyproject.toml')
requirements = os.path.join(top, 'requirements.txt')
pytestmark = pytest.mark.skipif(not os.path.exists(pyproject), reason='not run from the source tree')


def name(req):
    'Normalized name of a requirement (PEP 503), without its version, extras and markers.'
    return re.sub(r'[-_.]+', '-', re.match(r'\s*([A-Za-z0-9][A-Za-z0-9._-]*)', req).group(1)).lower()


def project():
    with open(pyproject, 'rb') as f:
        return tomllib.load(f)['project']


def requirementLines():
    with open(requirements, encoding='utf-8') as f:
        return [l.strip() for l in f if l.strip() and not l.lstrip().startswith('#')]


def test_requirements_match_pyproject():
    'requirements.txt pins exactly the dependencies and the test and docs extras of pyproject.toml.'
    proj = project()
    declared = {name(r) for r in proj['dependencies']+proj['optional-dependencies']['test']+proj['optional-dependencies']['docs']}
    # the pseudo-dependency that fails early on old Python (it has a marker) is not a package
    pinned = {name(l) for l in requirementLines() if ';' not in l}
    assert pinned == declared, f'only in requirements.txt: {sorted(pinned-declared)}, only in pyproject.toml: {sorted(declared-pinned)}'
    unpinned = [l for l in requirementLines() if ';' not in l and '==' not in l and '<' not in l]
    assert not unpinned, f'requirements.txt should pin the tested versions: {unpinned}'


def test_no_test_tools_at_runtime():
    'pytest and friends, and packages mupif does not import, are not runtime dependencies.'
    runtime = {name(r) for r in project()['dependencies']}
    assert not runtime & {'pytest', 'pytest-cov', 'pytest-timeout', 'scipy', 'asyncssh', 'config', 'jsonpickle', 'setproctitle'}


def test_metadata():
    'The version comes from mupif.__version__, the CLI entry point exists, the package data is there.'
    from mupif import cli
    assert project()['dynamic'] == ['version'] and mupif.__version__
    assert project()['scripts']['mupif-cli'] == 'mupif.cli:main' and callable(cli.main)
    assert os.path.exists(os.path.join(top, 'mupif', 'tests', 'data', 'test_field_hdf5.structured_points.vtk'))
