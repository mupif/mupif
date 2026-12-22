"""
Messages of logs and exceptions with ``{...}`` placeholders must be f-strings (or be formatted): otherwise the
placeholders are printed as they are, and the values are lost (e.g. "Job {jobID} has non-zero exit status {code}").
"""
import ast
import pathlib
import re

import mupif

#: a placeholder: "{name}", "{obj.attr}", "{len(x)}", "{x!r}", "{x:.2f}" ...
PLACEHOLDER = re.compile(r'\{[A-Za-z_][\w.]*(\([^()]*\))?(![rsa])?(:[^{}]*)?\}')
LOGGERS = {'debug', 'info', 'warning', 'warn', 'error', 'exception', 'critical'}


def _messageCalls(tree):
    'Calls whose first argument is a message: log.<level>(...), warnings.warn(...), and exceptions being raised.'
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in LOGGERS | {'warn'}:
            yield node
        elif isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call):
            yield node.exc


def test_noPlaceholdersInPlainStrings():
    bad = []
    for path in sorted(pathlib.Path(mupif.__file__).parent.glob('*.py')):
        tree = ast.parse(path.read_text(encoding='utf-8'), str(path))
        for call in _messageCalls(tree):
            if call.args and isinstance(a := call.args[0], ast.Constant) and isinstance(a.value, str) and PLACEHOLDER.search(a.value):
                bad.append(f'{path.name}:{call.lineno}: {a.value!r}')
    assert bad == []


def test_formattedMessages():
    'Two of the messages fixed, as they read now.'
    import pytest
    import numpy as np
    from mupif import meta, temporalproperty
    import astropy.units as u
    with pytest.raises(ValueError, match=r'times does not have time units\? \(.+\)'):
        temporalproperty.TemporalProperty._check_times(type('T', (), {'times': np.array([1., 2.]) * u.m})(), np.array([1., 2.]))
    md = meta.ModelMeta.model_construct(ID='x')
    with pytest.raises(Exception, match=r"\.ID: must be None \(it is 'x'\)"):
        meta._setOptionalField(md, 'ID', None)
