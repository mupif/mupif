"""The JSON schemas tracked in doc/source/_static/schema are those of the code."""
import pathlib

import pytest

import mupif


def test_trackedSchemasCurrent():
    '''
    doc/source/_static/schema/*.json equal mupif.meta.publishedSchemas() (which the documentation build writes). They
    used to be stale: the tracked WorkflowMeta.json had no EDMMapping and no EDMPath. If this fails after a change of
    the metadata, regenerate them: python -c "import mupif; [open('doc/source/_static/schema/'+n,'w').write(c) for n,c
    in mupif.meta.publishedSchemas().items()]".
    '''
    d = pathlib.Path(mupif.__file__).parent.parent/'doc/source/_static/schema'
    if not d.exists(): pytest.skip(f'{d} not found (mupif not run from its repository)')
    for name, content in mupif.meta.publishedSchemas().items():
        assert (d/name).read_text(encoding='utf-8') == content, f'{name} is stale; see the docstring of this test'
