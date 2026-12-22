"""
The runtime state of models and workflows is in the metadata under ``Execution`` (as mupif.meta.ExecutionMeta declares);
``Timeout`` is a top-level declaration, ``Execution.Timeout`` its deprecated alias.
"""
import pytest

import mupif as mp
from mupif.units import U


class TwoSteps(mp.Workflow):
    'A workflow of two time steps (0.5 s each), doing nothing.'
    def __init__(self, metadata=None):
        super().__init__(metadata=mp.meta._mergedDicts({'Name': 'w', 'ID': 'w', 'Description': 'two steps', 'Models': [], 'Inputs': [], 'Outputs': []}, metadata or {}))
        self.progress = []

    def getCriticalTimeStep(self): return 0.5*U.s

    def solveStep(self, istep, stageID=0, runInBackground=False):
        self.progress.append(self.getMetadata('Execution.Progress'))

    def getApplicationSignature(self): return 'TwoSteps'


def test_workflowStateUnderExecution():
    '''
    Status, progress, dates, user and host are written under Execution; Progress is a fraction (0...1). They used to be
    written at the top level, so Execution.Status stayed "Initialized" for ever, and Progress was in percent.
    '''
    w = TwoSteps()
    w.initialize()  # the default target time: 1 s
    ex = w.getAllMetadata()['Execution']
    assert ex['Status'] == 'Initialized' and ex['Username'] and ex['Hostname'] and ex['Date_time_start']
    w.solve()
    ex = w.getAllMetadata()['Execution']
    assert (ex['Status'], ex['Progress']) == ('Finished', 1.0) and ex['Date_time_end']
    assert w.progress == [0.5, 1.0]
    for key in ('Status', 'Progress', 'Username', 'Hostname', 'Date_time_start', 'Date_time_end'):
        assert key not in w.getAllMetadata(), key
    assert w.getMetadata('Timeout') == 0
    w.terminate()


def test_modelStateUnderExecution():
    'A model: Running while solving a step, Finished when terminated.'
    class M(mp.Model):
        def getApplicationSignature(self): return 'M'
    m = M()
    m.solveStep(None)
    assert (m.getMetadata('Execution.Status'), m.getMetadata('Execution.Progress')) == ('Running', 0.)
    m.terminate()
    assert m.getMetadata('Execution.Status') == 'Finished' and m.getMetadata('Execution.Date_time_end')
    assert 'Status' not in m.getAllMetadata()


def test_effectiveTimeout():
    'Timeout (top level) wins; Execution.Timeout is read when Timeout is not set (with a DeprecationWarning).'
    assert mp.meta.effectiveTimeout({'Timeout': 5, 'Execution': {'Timeout': 7}}) == 5
    assert mp.meta.effectiveTimeout({}) == 0
    assert mp.meta.effectiveTimeout({'Timeout': None, 'Execution': None}) == 0
    with pytest.warns(DeprecationWarning, match='Execution.Timeout'):
        assert mp.meta.effectiveTimeout({'Timeout': 0, 'Execution': {'Timeout': 7}}) == 7
    w = TwoSteps(metadata={'Execution': {'Timeout': 9}})
    with pytest.warns(DeprecationWarning):
        assert mp.meta.effectiveTimeout(w.getAllMetadata()) == 9
