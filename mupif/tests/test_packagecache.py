"""Tests of :mod:`mupif.packagecache`: on-demand download, verification, preparation, failures, pruning."""

import os
import threading
import time

import pytest

from mupif import modelpackage as mpk
from mupif.packagecache import PackageBuildError, PackageCache

from .test_modelpackage import makePackage


@pytest.fixture
def registry(tmp_path):
    makePackage(tmp_path / 'reg' / 'a', version='1')
    makePackage(tmp_path / 'reg' / 'b', id='other', version='1', code='VALUE = 2\n')
    return mpk.DirectoryRegistry(tmp_path / 'reg')


class Counting:
    """download/prepare callables counting their calls; prepare may fail or be slow."""
    def __init__(self, registry, fail=False, delay=0.):
        self.registry, self.fail, self.delay = registry, fail, delay
        self.downloads = self.prepares = 0

    def download(self, ref):
        self.downloads += 1
        return self.registry.download(ref)

    def prepare(self, path, manifest):
        self.prepares += 1
        time.sleep(self.delay)
        assert (path / 'mymodel' / 'model.py').exists() and manifest.ID in ('my-model', 'other')
        (path / '.pixi').mkdir()  # an "environment" installed inside the package
        if self.fail:
            raise RuntimeError('pixi install failed')


def test_get_once_then_ready(tmp_path, registry):
    cache = PackageCache(tmp_path / 'cache')
    ref = registry.resolve('my-model')
    c = Counting(registry)
    assert not cache.isReady(ref)
    p1 = cache.get(ref, c.download, c.prepare)
    p2 = cache.get(ref, c.download, c.prepare)
    assert p1 == p2 == cache.packageDir(ref) and (p1 / '.pixi').is_dir()
    assert (c.downloads, c.prepares) == (1, 1)
    assert cache.isReady(ref)
    # a new cache object on the same directory (server restarted) finds it ready
    assert PackageCache(tmp_path / 'cache').get(ref, c.download, c.prepare) == p1 and c.downloads == 1


def test_concurrent_requests_build_once(tmp_path, registry):
    cache = PackageCache(tmp_path / 'cache')
    ref = registry.resolve('my-model')
    c = Counting(registry, delay=0.3)
    results = []
    threads = [threading.Thread(target=lambda: results.append(cache.get(ref, c.download, c.prepare))) for _ in range(4)]
    for t in threads: t.start()
    for t in threads: t.join()
    assert len(set(results)) == 1 and (c.downloads, c.prepares) == (1, 1)


def test_digest_mismatch_refused(tmp_path, registry):
    cache = PackageCache(tmp_path / 'cache')
    ref = registry.resolve('my-model')
    tampered = lambda ref: registry.download(registry.resolve('other'))
    with pytest.raises(PackageBuildError, match='digest'):
        cache.get(ref, tampered, Counting(registry).prepare)
    assert not cache.isReady(ref) and not cache.packageDir(ref).exists()


def test_failure_remembered_then_retried(tmp_path, registry):
    cache = PackageCache(tmp_path / 'cache', failureTimeout=0.3)
    ref = registry.resolve('my-model')
    bad = Counting(registry, fail=True)
    with pytest.raises(PackageBuildError, match='pixi install failed'):
        cache.get(ref, bad.download, bad.prepare)
    # the incomplete entry is gone
    assert not cache.packageDir(ref).exists()
    # within the timeout: refused at once, nothing attempted
    with pytest.raises(PackageBuildError, match='failed recently'):
        cache.get(ref, bad.download, bad.prepare)
    assert bad.prepares == 1
    # other packages are not affected
    good = Counting(registry)
    cache.get(registry.resolve('other'), good.download, good.prepare)
    time.sleep(0.35)
    assert cache.get(ref, good.download, good.prepare).is_dir()


def test_incomplete_entry_rebuilt(tmp_path, registry):
    cache = PackageCache(tmp_path / 'cache')
    ref = registry.resolve('my-model')
    # a crash after extraction, before "ready"
    cache.packageDir(ref).mkdir(parents=True)
    (cache.packageDir(ref) / 'junk').write_text('x')
    c = Counting(registry)
    p = cache.get(ref, c.download, c.prepare)
    assert c.prepares == 1 and not (p / 'junk').exists()


def test_invalid_digest_refused(tmp_path, registry):
    ref = registry.resolve('my-model')
    import dataclasses
    for bad in ('md5:abc', 'sha256:../../etc', 'sha256:' + 'g' * 64):
        with pytest.raises(mpk.ModelPackageError):
            PackageCache(tmp_path / 'cache').packageDir(dataclasses.replace(ref, digest=bad))


def test_prune_lru_keeps_in_use(tmp_path, registry):
    cache = PackageCache(tmp_path / 'cache', maxBytes=0)
    c = Counting(registry)
    a, b = registry.resolve('my-model'), registry.resolve('other')
    cache.get(a, c.download, c.prepare)
    cache.get(b, c.download, c.prepare)
    # both in use (packages of running jobs): nothing removed, although over the limit
    assert cache.prune(keep=[a.digest, b.digest]) == []
    os.utime(cache.directory / a.digest[7:] / 'ready', (1, 1))  # a least recently used
    assert cache.prune(keep=[b.digest]) == [a.digest]
    assert not cache.isReady(a) and cache.isReady(b)
    assert PackageCache(tmp_path / 'cache2').prune() == []  # no limit: never prunes


def test_interrupted_prune_leaves_no_broken_ready_entry(tmp_path, registry, monkeypatch):
    '''
    A prune interrupted while deleting (a crash, a full disk) never leaves an entry marked ready with part of its files
    gone: the entry is renamed away first, and the next request builds it again. The old prune deleted in place, so
    an interrupted prune left "ready" with the package half deleted, and every later job failed. Leftovers are removed
    when the cache is opened again.
    '''
    import shutil
    from mupif import packagecache
    cache = PackageCache(tmp_path / 'cache', maxBytes=0)
    c = Counting(registry)
    ref = registry.resolve('my-model')
    cache.get(ref, c.download, c.prepare)
    realRmtree = shutil.rmtree

    def interrupted(path, *a, **kw):
        # deletes the package files, then "crashes" before the rest
        realRmtree(os.path.join(path, 'package'))
        raise KeyboardInterrupt('crash while pruning')
    monkeypatch.setattr(packagecache.shutil, 'rmtree', interrupted)
    with pytest.raises(KeyboardInterrupt):
        cache.prune()
    monkeypatch.setattr(packagecache.shutil, 'rmtree', realRmtree)
    assert not cache.isReady(ref) and ref.digest not in cache.readyPackages()
    p = cache.get(ref, c.download, c.prepare)
    assert (p / 'mymodel' / 'model.py').exists() and c.downloads == 2
    # the half-deleted rest is removed when the cache is opened again; so is the lock file of a pruned entry
    assert any(e.name.startswith('.trash-') for e in cache.directory.iterdir())
    PackageCache(tmp_path / 'cache')
    assert not any(e.name.startswith('.trash-') for e in cache.directory.iterdir())
    cache.prune()
    assert sorted(e.name for e in cache.directory.iterdir()) == []


def test_ready_written_atomically(tmp_path, registry, monkeypatch):
    'The ready file is written under another name and renamed: a crash while writing it leaves the entry not ready.'
    from mupif import packagecache
    cache = PackageCache(tmp_path / 'cache')
    c = Counting(registry)
    ref = registry.resolve('my-model')
    realReplace = os.replace
    monkeypatch.setattr(packagecache.os, 'replace', lambda *a: (_ for _ in ()).throw(KeyboardInterrupt('crash')))
    with pytest.raises(KeyboardInterrupt):
        cache.get(ref, c.download, c.prepare)
    monkeypatch.setattr(packagecache.os, 'replace', realReplace)
    assert not cache.isReady(ref)
    assert cache.get(ref, c.download, c.prepare) and cache.isReady(ref) and cache.readyPackages() == {ref.digest: 'my-model@1'}


def test_package_in_use_not_pruned(tmp_path, registry):
    '''
    A package held in use (acquire: by a job, from the moment it is got) is not removed by a prune of this cache object
    nor of another one on the same directory (another server process); released, it is. prune used to know only the
    packages its caller listed, so another process sharing the cache, or a prune between getting a package and
    registering its job, deleted a package in use.
    '''
    cache = PackageCache(tmp_path / 'cache', maxBytes=0)
    other = PackageCache(tmp_path / 'cache', maxBytes=0)
    c = Counting(registry)
    ref = registry.resolve('my-model')
    from mupif import packagecache
    flock = packagecache.fcntl is not None  # without flock (Windows), only this cache object knows the package is held
    path, use = cache.acquire(ref, c.download, c.prepare)
    assert path == cache.packageDir(ref) and (use.fileno() >= 0) == flock
    assert cache.prune() == [] and cache.isReady(ref)
    if flock:
        assert other.prune() == [] and cache.isReady(ref)
    use.close()
    use.close()  # idempotent
    assert (other if flock else cache).prune() == [ref.digest] and not cache.isReady(ref)


@pytest.mark.skipif(os.name != 'posix', reason='inter-process locks need flock')
def test_package_held_by_another_process(tmp_path, registry):
    'A package held by another process (a job which inherited the descriptor) survives prunes until that process ends.'
    import subprocess, sys
    cache = PackageCache(tmp_path / 'cache', maxBytes=0)
    c = Counting(registry)
    ref = registry.resolve('my-model')
    path, use = cache.acquire(ref, c.download, c.prepare)
    job = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], pass_fds=[use.fileno()])
    try:
        use.close()  # the server's copy closed: the job holds the package alone
        assert cache.prune() == [] and cache.isReady(ref)
    finally:
        job.kill()
        job.wait()
    assert cache.prune() == [ref.digest]


@pytest.mark.skipif(os.name != 'posix' or os.geteuid() == 0, reason='permissions (root ignores them)')
def test_package_tree_read_only(tmp_path, registry):
    '''
    Once prepared, the package files are read-only (the installed environment, .pixi, is not): a job writing into a
    cached package (its own or another one) fails instead of changing what later jobs run under the same digest. (Jobs
    run as the server's user, who could make them writable again: a guard against mistakes, not an isolation.) Prune
    still removes the entry.
    '''
    cache = PackageCache(tmp_path / 'cache', maxBytes=0)
    c = Counting(registry)
    ref = registry.resolve('my-model')
    p = cache.get(ref, c.download, c.prepare)
    with pytest.raises(PermissionError):
        open(p / 'mymodel' / 'model.py', 'a')
    with pytest.raises(PermissionError):
        (p / 'mymodel' / 'evil.py').write_text('x')
    with pytest.raises(PermissionError):
        (p / 'new.py').write_text('x')
    (p / '.pixi' / 'state').write_text('the environment stays writable')
    assert cache.prune() == [ref.digest] and not (tmp_path / 'cache' / ref.digest[7:]).exists()


def test_entry_sizes_cached(tmp_path, registry, monkeypatch):
    'The size of an entry is computed once (an entry does not change once ready): a prune used to walk every installed environment.'
    from mupif import packagecache
    cache = PackageCache(tmp_path / 'cache', maxBytes=10**12)
    c = Counting(registry)
    cache.get(registry.resolve('my-model'), c.download, c.prepare)
    cache.get(registry.resolve('other'), c.download, c.prepare)
    walked = []
    real = packagecache._dirSize
    monkeypatch.setattr(packagecache, '_dirSize', lambda p: walked.append(p) or real(p))
    assert cache.prune() == [] and cache.prune() == []
    assert len(walked) <= 2
    walked.clear()
    assert PackageCache(tmp_path / 'cache', maxBytes=10**12).prune() == [] and walked == []  # kept with the entry
