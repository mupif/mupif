"""Workflow.solve (the time loop), and how a workflow passes calls and errors to its models."""
import logging

import pytest

import mupif as mp
from mupif.units import U


class Steps(mp.Workflow):
    'A workflow with time step *dt* (seconds), recording the steps it solves.'
    def __init__(self, dt):
        super().__init__(metadata={'Name': 'w', 'ID': 'w', 'Description': 'steps', 'Models': [], 'Inputs': [], 'Outputs': []})
        self.dt = dt
        self.steps = []

    def getCriticalTimeStep(self): return self.dt*U.s

    def solveStep(self, istep, stageID=0, runInBackground=False):
        self.steps.append((istep.getTime().inUnitsOf(U.s).getValue(), istep.getTimeIncrement().inUnitsOf(U.s).getValue()))

    def getApplicationSignature(self): return 'Steps'


def setTarget(w, target):
    'Set the target time of *w* (seconds), as its input "targetTime".'
    w.set(mp.ConstantProperty(quantity=target*U.s, propID=mp.DataID.PID_Time, valueType=mp.ValueType.Scalar), objectID='targetTime')


def solve(dt, target):
    w = Steps(dt)
    w.initialize()
    setTarget(w, target)
    try:
        w.solve()
    finally:
        w.terminate()
    return w.steps


def test_smallTargetTime():
    'A target time below 1e-6 s is reached in its steps (the absolute tolerance of 1e-6 s used to run no step at all).'
    steps = solve(0.5e-9, 1e-9)
    assert len(steps) == 2 and steps[-1][0] == pytest.approx(1e-9)


def test_stepsReachTarget():
    'The steps end exactly at the target time; rounding does not add a tiny extra step.'
    steps = solve(0.1, 1.)
    assert len(steps) == 10 and steps[-1][0] == 1.
    steps = solve(0.3, 1.)
    assert [round(t, 12) for t, dt in steps] == [0.3, 0.6, 0.9, 1.] and steps[-1][1] == pytest.approx(0.1)
    steps = solve(1e6, 1e7)
    assert len(steps) == 10 and steps[-1][0] == 1e7


@pytest.mark.timeout(10)
def test_nonPositiveTimeStepRefused():
    'A time step of 0 or less raises ValueError (the loop used to run for ever).'
    for dt in (0., -1.):
        with pytest.raises(ValueError, match='time step'):
            solve(dt, 1.)


class Child(mp.Model):
    'A model failing in finishStep or terminate when told so, recording the calls.'
    def __init__(self, failFinish=False, failTerminate=False):
        super().__init__()
        self.failFinish, self.failTerminate, self.calls = failFinish, failTerminate, []

    def getApplicationSignature(self): return 'Child'

    def finishStep(self, tstep):
        self.calls.append('finishStep')
        if self.failFinish: raise RuntimeError('finishStep failed')

    def terminate(self):
        self.calls.append('terminate')
        if self.failTerminate: raise RuntimeError('terminate failed')


def withChildren(*children):
    w = Steps(0.5)
    w._models = {f'm{i}': c for i, c in enumerate(children)}
    return w


def test_finishStepErrorFailsSolve(caplog):
    'A model failing in finishStep fails solve() (the error used to be swallowed by "except: pass").'
    w = withChildren(Child(failFinish=True))
    w.initialize()
    setTarget(w, 1.)
    with caplog.at_level(logging.ERROR), pytest.raises(RuntimeError, match='finishStep failed'):
        w.solve()
    assert 'finishStep' in caplog.text and 'm0' in caplog.text
    w._models = {}
    w.terminate()


def test_terminateTerminatesAllAndLogs(caplog):
    'terminate() terminates every model even if one fails, and logs the failure (it used to be swallowed silently).'
    a, b = Child(failTerminate=True), Child()
    w = withChildren(a, b)
    with caplog.at_level(logging.ERROR):
        w.terminate()
    assert a.calls == ['terminate'] and b.calls == ['terminate']
    assert 'terminate failed' in caplog.text and 'm0' in caplog.text


def test_updateAndPassMetadata():
    'Workflow.updateAndPassMetadata updates the workflow and passes the update to its models (it always raised TypeError).'
    c = Child()
    w = withChildren(c)
    w.updateAndPassMetadata({'Execution': {'Task_ID': 't1'}})
    assert w.getMetadata('Execution.Task_ID') == 't1' and c.getMetadata('Execution.Task_ID') == 't1'
    w._models = {}
    w.terminate()
