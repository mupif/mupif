'''
pytest configuration of the mupif tests.

Tests start nameservers, model servers and model processes. A test that leaves one of them running can keep pytest
from exiting (a non-daemon child is waited for at exit) or disturb later runs (ports, nameserver entries). At the end
of the session, :func:`pytest_sessionfinish` therefore looks for processes the tests left behind: it reports and kills
them, and fails the run.
'''
import multiprocessing
import os
import signal
import time

import pytest

#: seconds the processes being stopped by the last cleanups get to end before they count as left behind
GRACE = 3.0


def _liveDescendants(pid):
    '''
    Find the live descendants of a process.

    On Linux, the process tree is read from ``/proc`` (zombies, which have ended but were not yet reaped, are not
    counted). Elsewhere, only the processes started with :mod:`multiprocessing` are found.

    :param int pid: process whose descendants are looked for
    :return: PIDs of the live children, grandchildren, ... of *pid*
    :rtype: list[int]
    '''
    multiprocessing.active_children()  # reaps the multiprocessing children which have ended
    if not os.path.isdir('/proc'):
        return [p.pid for p in multiprocessing.active_children()]
    parentOf = {}
    for d in os.listdir('/proc'):
        if not d.isdigit(): continue
        try:
            with open(f'/proc/{d}/stat') as f: stat = f.read()
        except OSError: continue  # ended meanwhile
        # the 2nd field (command name, in parentheses) may contain spaces: state and ppid follow the last ')'
        state, ppid = stat[stat.rfind(')')+2:].split()[:2]
        if state == 'Z': continue
        parentOf[int(d)] = int(ppid)
    ret, todo = [], [pid]
    while todo:
        parent = todo.pop()
        kids = [c for c, p in parentOf.items() if p == parent]
        ret += kids
        todo += kids
    return ret


def _describe(pid):
    '''
    :param int pid: process ID
    :return: the PID and the command line of the process, for the report
    :rtype: str
    '''
    try:
        with open(f'/proc/{pid}/cmdline', 'rb') as f:
            return f'{pid}: ' + f.read().replace(b'\0', b' ').decode(errors='replace').strip()
    except OSError:
        return str(pid)


def _kill(pids):
    '''
    Stop processes: SIGTERM, and SIGKILL to those still alive after :data:`GRACE` seconds.

    :param list[int] pids: processes to stop
    '''
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for pid in pids:
            try: os.kill(pid, sig)
            except OSError: pass  # already gone
        t0 = time.monotonic()
        while (pids := [p for p in pids if p in _liveDescendants(os.getpid())]) and time.monotonic()-t0 < GRACE:
            time.sleep(.1)
        if not pids: return


def pytest_sessionfinish(session, exitstatus):
    '''
    Fail the run if the tests left processes running; report and kill them, so that pytest can exit.

    :param pytest.Session session: the test session
    :param int exitstatus: exit status of the run so far
    '''
    t0 = time.monotonic()
    while (leaked := _liveDescendants(os.getpid())) and time.monotonic()-t0 < GRACE:
        time.sleep(.1)
    if not leaked: return
    reporter = session.config.pluginmanager.get_plugin('terminalreporter')
    lines = [f'Tests left {len(leaked)} process(es) running; killing them:'] + ['    '+_describe(p) for p in leaked]
    if reporter: reporter.write_line('\n'.join(lines), red=True, bold=True)
    else: print('\n'.join(lines))
    _kill(leaked)
    if session.exitstatus == pytest.ExitCode.OK:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
