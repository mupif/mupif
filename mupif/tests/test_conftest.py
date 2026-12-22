'''
Tests of the check for processes left running by the tests (:mod:`mupif.tests.conftest`): pytest is run on small
test files, in a subprocess, with that conftest.
'''
import os
import pathlib
import subprocess
import sys
import time

import pytest

pytestmark = pytest.mark.skipif(not os.path.isdir('/proc'), reason='finds the processes left behind through /proc (Linux)')

CONFTEST = pathlib.Path(__file__).with_name('conftest.py')


def runPytest(tmp_path, testSource):
    '''
    Run pytest on one test file in *tmp_path*, with the conftest of the mupif tests.

    :param pathlib.Path tmp_path: empty directory for the test file and the conftest
    :param str testSource: source of the test file
    :return: the finished pytest process (output in ``stdout``)
    :rtype: subprocess.CompletedProcess
    '''
    (tmp_path / 'conftest.py').write_text(CONFTEST.read_text())
    (tmp_path / 'test_x.py').write_text(testSource)
    return subprocess.run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', str(tmp_path)],
                          cwd=tmp_path, capture_output=True, text=True, timeout=60)


def alive(pid):
    '''
    :param int pid: process ID
    :return: whether the process exists and is not a zombie
    :rtype: bool
    '''
    try:
        return pathlib.Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[0] != 'Z'
    except OSError:
        return False


def test_leftProcessFailsTheRun(tmp_path):
    '''A test that leaves a process running passes, but the run fails, names the process and kills it.'''
    ret = runPytest(tmp_path, f'''
import subprocess, sys
def test_leak():
    p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
    open({str(tmp_path / 'pid')!r}, 'w').write(str(p.pid))
''')
    assert ret.returncode == pytest.ExitCode.TESTS_FAILED, ret.stdout
    assert '1 passed' in ret.stdout
    assert 'left 1 process(es) running' in ret.stdout
    assert 'time.sleep(60)' in ret.stdout
    pid = int((tmp_path / 'pid').read_text())
    t0 = time.monotonic()
    while alive(pid) and time.monotonic()-t0 < 5: time.sleep(.1)
    assert not alive(pid)


def test_cleanRun(tmp_path):
    '''A test that waits for the processes it started: the run passes.'''
    ret = runPytest(tmp_path, '''
import subprocess, sys
def test_noLeak():
    subprocess.run([sys.executable, '-c', 'pass'], check=True)
''')
    assert ret.returncode == pytest.ExitCode.OK, ret.stdout
    assert 'process(es) running' not in ret.stdout
