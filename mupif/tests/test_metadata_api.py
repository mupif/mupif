"""The dictionary-like metadata API of mupif.Data (getMetadata, hasMetadata, setMetadata) and how metadata travel."""
import pydantic
import pytest

import mupif as mp


class M(mp.Model):
    'A model with minimal metadata (no Solver, no Physics).'
    def getApplicationSignature(self): return 'M'


def test_missingOrNoneOnTheWay():
    '''
    A key below a missing key or below None (a model without Solver) is missing: getMetadata gives the default or raises
    KeyError, hasMetadata gives False. They used to raise TypeError ("argument of type 'NoneType' is not iterable"), and
    hasMetadata('Missing.Name') was True (the top-level Name was found).
    '''
    m = M()
    assert m.getMetadata('Solver') is None
    assert not m.hasMetadata('Solver.Version_date')
    assert m.getMetadata('Solver.Version_date', 'n/a') == 'n/a'
    with pytest.raises(KeyError):
        m.getMetadata('Solver.Version_date')
    m.setMetadata('Name', 'm')
    assert m.hasMetadata('Name') and not m.hasMetadata('Missing.Name') and not m.hasMetadata('Name.x')
    with pytest.raises(KeyError):
        m.getMetadata('Missing.Name')
    assert m.hasMetadata('Execution.Status') and m.getMetadata('Execution.Status') == 'Instantiated'


def test_setNestedKeepsSiblings():
    "setMetadata('Foo.a', 1) then setMetadata('Foo.b', 2) keeps both (Foo, a key not declared, used to become {'b': 2})."
    m = M()
    m.setMetadata('Foo.a', 1)
    m.setMetadata('Foo.b', 2)
    assert m.getMetadata('Foo') == {'a': 1, 'b': 2}
    assert m.hasMetadata('Foo.a') and m.getMetadata('Foo.b') == 2
    # the dictionary interface sees keys not declared too
    assert 'Foo' in m.metadata and m.metadata.get('Foo', None) == {'a': 1, 'b': 2}
    # a declared nested model is created when missing, and validated: Solver has required fields
    with pytest.raises(pydantic.ValidationError, match='Solver'):
        m.setMetadata('Solver.Software', 'x')
    assert m.getMetadata('Solver') is None


def test_assignmentValidated():
    'Values set are validated (they used to be stored as given, and failed only when the metadata were validated later, or never).'
    m = M()
    with pytest.raises(pydantic.ValidationError):
        m.setMetadata('Execution.Status', 'Bogus')
    with pytest.raises(pydantic.ValidationError):
        m.setMetadata('Execution.Progress', 'fast')
    m.setMetadata('Execution.Status', 'Running')
    assert m.getMetadata('Execution.Status') == 'Running'


def test_getMetadataReturnsCopy():
    'getMetadata gives a copy: changing it does not change the metadata.'
    m = M()
    m.setMetadata('Foo.a', [1])
    m.getMetadata('Foo')['a'].append(2)
    assert m.getMetadata('Foo.a') == [1]


def test_extrasSurviveToDict():
    'Keys not declared are kept by BareData.to_dict/from_dict, i.e. over Pyro (they used to be dropped).'
    md = mp.meta.ModelMeta(Name='m', Custom={'a': 1}, Tags=['x'])
    d = md.to_dict()
    assert d['Custom'] == {'a': 1} and d['Tags'] == ['x']
    back = mp.baredata.BareData.from_dict(d)
    assert back.model_extra == {'Custom': {'a': 1}, 'Tags': ['x']} and back.Name == 'm'
    # through Pyro's serializer, as metadata travel between a workflow and its models
    import Pyro5.serializers
    ser = Pyro5.serializers.serializers['serpent']
    back = ser.loads(ser.dumps(md))
    assert isinstance(back, mp.meta.ModelMeta) and back.model_extra == {'Custom': {'a': 1}, 'Tags': ['x']}


def test_generateModelDependencies():
    '''
    A workflow lists its models, also a model without Solver (hasMetadata('Solver.Version_date') used to raise), and
    a model's Version_date is taken from Solver.Version_date; the check meant to skip workflows tested the module
    "model" instead of the model, so it never skipped them.
    '''
    class W(mp.Workflow):
        def __init__(self):
            super().__init__(metadata={'Name': 'w', 'ID': 'w', 'Description': 'd', 'Models': [], 'Inputs': [], 'Outputs': []})
        def getApplicationSignature(self): return 'W'
    class Inner(W):
        pass
    solver = {'Software': 's', 'Language': 'Python', 'License': 'L', 'Creator': 'c', 'Version_date': '2026-12', 'Type': 't',
              'Documentation': 'd', 'Estim_time_step_s': 1, 'Estim_comp_time_s': 1, 'Estim_execution_cost_EUR': 0,
              'Estim_personnel_cost_EUR': 0, 'Required_expertise': 'None', 'Accuracy': 'Low', 'Sensitivity': 'Low',
              'Complexity': 'Low', 'Robustness': 'Low'}
    w = W()
    plain = M()
    solved = M(metadata={'Solver': solver})
    inner = Inner()
    inner.updateMetadata({'Solver': solver})
    w.getDictOfModels = lambda: {'plain': plain, 'solved': solved, 'inner': inner}
    deps = {d['Label']: d for d in w.generateModelDependencies()}
    assert (deps['plain']['Version_date'], deps['solved']['Version_date']) == ('', '2026-12')
    assert (deps['inner']['Type'], deps['inner']['Version_date']) == ('Workflow', '')
    assert deps['inner']['Dependencies'] == [] and w.getMetadata('Dependencies')[0]['Label'] == 'plain'
