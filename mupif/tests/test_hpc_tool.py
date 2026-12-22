"""
Tests of :mod:`mupif.hpc_tool` and :mod:`mupif.pbs_tool`, with fake ``ssh``, ``qsub``, ``qstat``, ``sbatch`` and
``scontrol`` put first in ``PATH``. The fake ``ssh`` runs the remote command with ``sh -c`` here, as the remote shell
would. Job states are files in the state directory (``state_<jobid>``; ``gone``: no job of that ID; ``down``: the
batch system does not answer).
"""
import os
import subprocess
import sys

import pytest

from mupif import hpc_tool, pbs_tool
from mupif.hpc_tool import HPCJobError, HPCTool, SchedulingType

pytestmark = pytest.mark.skipif(sys.platform.startswith('win'), reason='the fake commands are POSIX scripts')

FAKE = r'''#!{python}
import os, sys
state = os.environ['FAKE_HPC_DIR']
name = os.path.basename(sys.argv[0])
with open(os.path.join(state, 'calls'), 'a') as f:
    f.write(repr([name, os.getcwd()] + sys.argv[1:]) + '\n')
def has(n): return os.path.exists(os.path.join(state, n))
def jobState(jobid):
    if has('down'): sys.stderr.write('cannot connect to server\n'); sys.exit(1)
    p = os.path.join(state, 'state_' + jobid)
    return open(p).read().strip() if os.path.exists(p) else None
if name == 'ssh':
    if has('ssh_fail'): sys.exit(255)
    assert sys.argv[1] == '--'
    os.execvp('sh', ['sh', '-c', sys.argv[3]])
elif name == 'qsub':
    if has('qsub_fail'): sys.stderr.write('qsub: script not found\n'); sys.exit(1)
    print('123.server')
elif name == 'sbatch':
    print('Submitted batch job 456')
elif name == 'qstat':
    s = jobState(sys.argv[1])
    if s is None: sys.stderr.write('qstat: Unknown Job Id ' + sys.argv[1] + '.server\n'); sys.exit(153)
    print('Job id              Name             Username        Time Use S Queue')
    print('------------------- ---------------- --------------- -------- - ---------------')
    print(sys.argv[1] + '.server        TestTask         user            00:00:00 ' + s + ' debug')
elif name == 'scontrol':
    s = jobState(sys.argv[3])
    if s is None: sys.stderr.write('slurm_load_jobs error: Invalid job id specified\n'); sys.exit(1)
    print('JobId=' + sys.argv[3] + ' JobName=MuPIF_test\n   UserId=u(1) GroupId=g(1)\n   JobState=' + s + ' Reason=None Dependency=(null)')
'''


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """Install the fake commands; return the state directory, with helpers."""
    bindir, state, work = tmp_path / 'bin', tmp_path / 'state', tmp_path / 'work'
    for d in (bindir, state, work):
        d.mkdir()
    for name in ('ssh', 'qsub', 'qstat', 'sbatch', 'scontrol'):
        p = bindir / name
        p.write_text(FAKE.format(python=sys.executable))
        p.chmod(0o755)
    monkeypatch.setenv('PATH', f'{bindir}{os.pathsep}{os.environ["PATH"]}')
    monkeypatch.setenv('FAKE_HPC_DIR', str(state))
    monkeypatch.chdir(work)

    class Fake:
        dir = state
        cwd = work

        def calls(self):
            p = state / 'calls'
            return [eval(l) for l in p.read_text().splitlines()] if p.exists() else []

        def set(self, jobid, s):
            (state / f'state_{jobid}').write_text(s)

        def flag(self, name, on=True):
            (state / name).write_text('') if on else (state / name).unlink()
    return Fake()


def pwned(root):
    """Files named pwn* anywhere below *root*."""
    return [os.path.join(d, f) for d, _, files in os.walk(root) for f in files if f.startswith('pwn')]


INJECT = '-N x "$(touch pwn2)" `touch pwn3` job.sh; touch pwn4'


@pytest.mark.parametrize('ssh', [None, 'user@cluster'])
def test_no_shell_injection(fake, tmp_path, ssh):
    """A directory or an argument with ;, $(...) or backquotes is passed as such, locally and over ssh: nothing is run."""
    d = fake.cwd / 'a;touch pwn'
    d.mkdir()
    jobid = HPCTool(SchedulingType.TORQUE, ssh_login=ssh).submit_job(INJECT, directory=str(d))
    assert jobid == '123.server'
    assert pwned(tmp_path) == []
    qsub = [c for c in fake.calls() if c[0] == 'qsub'][0]
    assert qsub[1] == str(d)
    assert qsub[2:] == ['-N', 'x', '$(touch pwn2)', '`touch', 'pwn3`', 'job.sh;', 'touch', 'pwn4']
    if ssh:
        assert fake.calls()[0][:3] == ['ssh', str(fake.cwd), '--']


def test_invalid_login_or_jobid(fake, tmp_path):
    with pytest.raises(ValueError):
        HPCTool(SchedulingType.SLURM, ssh_login='-oProxyCommand=touch pwn').submit_job(['job.sh'])
    for bad in ('1; touch pwn', '-x', '$(touch pwn)', ''):
        with pytest.raises(ValueError):
            HPCTool(SchedulingType.SLURM).get_job_status(bad)
    assert pwned(tmp_path) == [] and fake.calls() == []


def test_submit_failure_raises(fake):
    """A failed submission raises (it used to return 'Unknown', and waiting for that job ended at once)."""
    fake.flag('qsub_fail')
    with pytest.raises(HPCJobError, match='script not found'):
        pbs_tool.submit_job('job.sh')
    fake.flag('ssh_fail')
    with pytest.raises(HPCJobError):
        HPCTool(SchedulingType.SLURM, ssh_login='u@h').submit_job(['job.sh'])


@pytest.mark.parametrize('state', ['CANCELLED', 'TIMEOUT', 'FAILED', 'OUT_OF_MEMORY'])
def test_slurm_job_not_completed_is_an_error(fake, state):
    """A Slurm job which ended without completing ends the wait with an error (CANCELLED, TIMEOUT used to be waited for for ever)."""
    tool = HPCTool(SchedulingType.SLURM)
    assert tool.submit_job('job.sh') == '456'
    fake.set('456', state)
    with pytest.raises(HPCJobError, match=state):
        tool.wait_until_job_is_done('456', checking_frequency=0.01, timeout=5)
    with pytest.raises(HPCJobError):
        tool.check_if_job_is_done('456')


def test_slurm_states(fake):
    tool = HPCTool(SchedulingType.SLURM)
    fake.set('456', 'RUNNING')
    assert tool.get_job_status('456') == 'RUNNING' and not tool.check_if_job_is_done('456')
    fake.set('456', 'COMPLETED')
    assert tool.wait_until_job_is_done('456', checking_frequency=0.01) == 'COMPLETED'
    # forgotten by Slurm: done
    assert tool.get_job_status('789') == hpc_tool.NOT_FOUND and tool.check_if_job_is_done('789')


def test_torque_states(fake):
    fake.set('123', 'R')
    assert pbs_tool.get_job_status('123') == 'Running' and not pbs_tool.check_if_job_is_done('123')
    fake.set('123', 'C')
    assert pbs_tool.wait_until_job_is_done('123', checking_frequency=0.01) == 'Completed'
    assert pbs_tool.get_job_status('999') == hpc_tool.NOT_FOUND and pbs_tool.check_if_job_is_done('999')


def test_unreadable_status_retried_then_error(fake):
    """A status which cannot be read is asked again (with growing intervals), not taken as done; after unknownTimeout it is an error."""
    fake.set('456', 'RUNNING')
    fake.flag('down')
    tool = HPCTool(SchedulingType.SLURM)
    assert tool.get_job_status('456') == hpc_tool.UNKNOWN and not tool.check_if_job_is_done('456')
    with pytest.raises(HPCJobError, match='could not be read'):
        tool.wait_until_job_is_done('456', checking_frequency=0.01, unknownTimeout=0.3)
    queries = [c for c in fake.calls() if c[0] == 'scontrol']
    assert 3 <= len(queries) < 15  # 0.02, 0.04, 0.08, 0.16 ... s apart
    # the same over ssh, when the login node does not answer
    fake.flag('down', False)
    fake.flag('ssh_fail')
    with pytest.raises(HPCJobError, match='could not be read'):
        HPCTool(SchedulingType.TORQUE, ssh_login='u@h').wait_until_job_is_done('123', checking_frequency=0.01, unknownTimeout=0.1)


def test_wait_timeout(fake):
    fake.set('456', 'PENDING')
    with pytest.raises(TimeoutError):
        HPCTool(SchedulingType.SLURM).wait_until_job_is_done('456', checking_frequency=0.01, timeout=0.1)
