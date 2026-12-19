"""
Tests of the file APIs of a model server (:meth:`mupif.ModelServer.uploadFile`, :meth:`~mupif.ModelServer.getPyroFile`,
:meth:`~mupif.ModelServer.getLogFile`) and of :class:`mupif.PyroFile`.

The file APIs are called remotely, by anyone who reaches the server, so every path must stay in the work
directory of a job. The server is reached over Pyro, as clients do; its jobs are recorded by hand (the file APIs
only look at the job records and the job directories), so no job process and no nameserver are needed.
"""

import gc
import os
import sys
import time
import warnings

import pytest
import Pyro5
import Pyro5.api

import mupif as mp
from mupif.tests import testApp


class _RunningProcess:
    'Stands for the process of an active job.'
    returncode = None
    def poll(self): return None
    def terminate(self): pass
    def kill(self): pass
    def wait(self, timeout=None): return 0


def _job(srv, jobID, active):
    'Record a job of *srv* (active or done) with its work directory and log file; return the directory.'
    d = srv.getJobWorkDir(jobID)
    os.makedirs(d)
    logName = os.path.join(d, '_mupif_job.log')
    with open(logName, 'w') as f:
        f.write(f'log of {jobID}\n')
    job = mp.ModelServer.ActiveJob(proc=_RunningProcess(), uri='PYRO:x@127.0.0.1:1', starttime=time.time(), timeout=0,
                                   user='user@host', port=1, jobLogName=logName, remoteLogUri=None)
    (srv.activeJobs if active else srv.doneJobs)[jobID] = job
    return d


@pytest.fixture(scope='module')
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp('jobfiles')
    # a threaded daemon: uploadFile calls back the caller's PyroFile, served here as well
    serverType, Pyro5.config.SERVERTYPE = Pyro5.config.SERVERTYPE, 'thread'
    try:
        daemon = Pyro5.api.Daemon(host='127.0.0.1')
    finally:
        Pyro5.config.SERVERTYPE = serverType
    import threading
    threading.Thread(target=daemon.requestLoop, daemon=True).start()
    srv = mp.ModelServer(ns=None, appName='appFiles', workDir=str(tmp / 'work'), appClass=testApp.testApp, maxJobs=2)
    uri = daemon.register(srv)
    srv.registerPyro(daemon=daemon, ns=None, uri=uri, appName='appFiles', exclusiveDaemon=False)
    outside = tmp / 'outside.txt'
    outside.write_text('outside')
    done = _job(srv, '1@appFiles', active=False)
    active = _job(srv, '2@appFiles', active=True)
    os.symlink(outside, os.path.join(active, 'link'))
    yield dict(tmp=tmp, daemon=daemon, srv=srv, remote=Pyro5.api.Proxy(uri), outside=outside, done=done, active=active)
    srv.activeJobs.clear()
    srv._childMonitorFlag = False
    daemon.shutdown()


def _registered(daemon):
    'IDs of the objects registered with *daemon* (besides the daemon itself).'
    return {i for i in daemon.objectsById if i != Pyro5.core.DAEMON_NAME}


BAD_NAMES = ['../outside.txt', '../../x', str('/tmp/mupif-test-absolute'), 'a/b', '..', '.', '', 'x\0y', 'link']


@pytest.mark.parametrize('name', BAD_NAMES)
def test_pathOutsideJobRefused(env, name):
    'A file name with a directory part, or leading out of the job directory (also by a symbolic link), is refused.'
    for mode in ('rb', 'wb'):
        with pytest.raises(ValueError):
            env['remote'].getPyroFile('2@appFiles', name, mode)
    src = mp.PyroFile(filename=str(env['tmp'] / 'outside.txt'), mode='rb')
    env['daemon'].register(src)
    try:
        with pytest.raises(ValueError):
            env['remote'].uploadFile('2@appFiles', name, src)
    finally:
        src.close()
    assert env['outside'].read_text() == 'outside'
    assert not os.path.exists('/tmp/mupif-test-absolute')


@pytest.mark.parametrize('jobID', ['3@appFiles', '..', '', '../work'])
def test_unknownJobRefused(env, jobID):
    'Only jobs of the server have files: other job IDs are refused (the job ID used to be a part of the path).'
    with pytest.raises(ValueError):
        env['remote'].getPyroFile(jobID, 'outside.txt')
    with pytest.raises(ValueError):
        env['remote'].getLogFile(jobID)


def test_uploadAndDownload(env, tmp_path):
    'uploadFile copies the caller\'s file to the job directory; getPyroFile reads it back, or writes a file there.'
    daemon, remote = env['daemon'], env['remote']
    before = _registered(daemon)
    local = tmp_path / 'input.txt'
    local.write_bytes(b'input data ' * 1000)
    src = mp.PyroFile(filename=str(local), mode='rb')
    daemon.register(src)
    remote.uploadFile('2@appFiles', 'input.txt', src)
    src.close()
    assert open(os.path.join(env['active'], 'input.txt'), 'rb').read() == local.read_bytes()
    # download, from a finished job too
    for jobID, d in (('2@appFiles', env['active']), ('1@appFiles', env['done'])):
        with open(os.path.join(d, 'result.txt'), 'w') as f:
            f.write(f'result of {jobID}')
        src = remote.getPyroFile(jobID, 'result.txt')
        mp.PyroFile.copy(src, tmp_path / 'result.txt')
        src.close()  # a source given to copy stays open (it can be copied again)
        assert (tmp_path / 'result.txt').read_text() == f'result of {jobID}'
    # write into the job directory ('w', as accepted before, means 'wb')
    mp.PyroFile.copy(local, remote.getPyroFile('2@appFiles', 'written.txt', 'w'))
    assert open(os.path.join(env['active'], 'written.txt'), 'rb').read() == local.read_bytes()
    # every file served by the server was unregistered when closed (by the copy, or by the caller)
    assert _registered(daemon) == before


def test_logFileOfActiveJob(env, tmp_path):
    'The log file can be read while the job runs (it used to be available for finished jobs only).'
    for jobID in ('2@appFiles', '1@appFiles'):
        src = env['remote'].getLogFile(jobID)
        mp.PyroFile.copy(src, tmp_path / 'log')
        src.close()
        assert (tmp_path / 'log').read_text() == f'log of {jobID}\n'


def test_bufSizeLimited(env, tmp_path):
    'A caller cannot make the owner of a file read more than PyroFile.maxBufSize bytes at once.'
    (tmp_path / 'f').write_text('x')
    pf = mp.PyroFile(filename=str(tmp_path / 'f'), mode='rb')
    for bad in (0, -1, mp.PyroFile.maxBufSize + 1, 2**40, 1.5):
        with pytest.raises(ValueError):
            pf.setBufSize(bad)
    pf.setBufSize(mp.PyroFile.maxBufSize)
    pf.close()
    with pytest.raises(ValueError):
        mp.PyroFile(filename=str(tmp_path / 'f'), mode='rb', bufSize=2**40)
    with pytest.raises(ValueError):
        env['srv'].getPyroFile('2@appFiles', '_mupif_job.log', 'rb', 2**40)
    with pytest.raises(ValueError):
        env['srv'].getPyroFile('2@appFiles', '_mupif_job.log', 'ab')


def test_copyClosesSource(tmp_path):
    'PyroFile.copy closes the source file it opened itself.'
    (tmp_path / 'a').write_text('data')
    dst = mp.PyroFile(filename=str(tmp_path / 'b'), mode='wb')
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always', ResourceWarning)
        mp.PyroFile.copy(tmp_path / 'a', dst)
        gc.collect()
    assert [w for w in caught if issubclass(w.category, ResourceWarning)] == []
    assert (tmp_path / 'b').read_text() == 'data'


class _Response:
    'Stands for a streamed requests response.'
    def __init__(self, chunks): self.chunks = chunks
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def raise_for_status(self): pass
    def iter_content(self, chunk_size): return iter(self.chunks)


def test_makeFromUrl(tmp_path, monkeypatch):
    'makeFromUrl downloads into the given (or current) directory, with a timeout, and aborts above the size limit.'
    import requests
    calls = []
    monkeypatch.setattr(requests, 'get', lambda url, **kw: (calls.append(kw), _Response([b'abc', b'def']))[1])
    pf = mp.PyroFile.makeFromUrl('http://example.invalid/f', directory=str(tmp_path))
    pf.close()
    assert os.path.dirname(pf.filename) == str(tmp_path) and os.path.basename(pf.filename).startswith('pf_')
    assert open(pf.filename, 'rb').read() == b'abcdef'
    assert calls[0]['timeout'] and calls[0]['stream']
    # the current directory by default (the file used to be created beside it, as "<cwd>:pf_...")
    monkeypatch.chdir(tmp_path)
    os.mkdir('cwd')
    monkeypatch.chdir('cwd')
    mp.PyroFile.makeFromUrl('http://example.invalid/f').close()
    assert len(os.listdir('.')) == 1 and len(os.listdir('..')) == 2
    # too large: aborted, nothing left behind
    monkeypatch.setenv('MUPIF_MAX_TRANSFER', '5')
    with pytest.raises(ValueError, match='MUPIF_MAX_TRANSFER'):
        mp.PyroFile.makeFromUrl('http://example.invalid/f', directory=str(tmp_path / 'cwd'))
    assert len(os.listdir('.')) == 1
