#
#           MuPIF: Multi-Physics Integration Framework
#               Copyright (C) 2010-2026 Borek Patzak
#
#    Czech Technical University, Faculty of Civil Engineering,
#  Department of Structural Mechanics, 166 29 Prague, Czech Republic
#
# This library is free software; you can redistribute it and/or
# modify it under the terms of the GNU Lesser General Public
# License as published by the Free Software Foundation; either
# version 2.1 of the License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
# Lesser General Public License for more details.
#
# You should have received a copy of the GNU Lesser General Public
# License along with this library; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor,
# Boston, MA  02110-1301  USA
#
"""
Cache of model packages on an execution server: downloaded, verified, extracted and prepared once.

An execution server (:mod:`mupif.executionserver`) gets a model package on the first request for it
(*on demand*): the archive is downloaded from the registry, verified against the digest the registry
recorded, extracted, and its environment is prepared (e.g. ``pixi install``). All that may take
minutes; later requests find the package ready in the cache and start at once.

Layout of the cache directory::

    <cache>/<sha256 hex>/package/   the extracted package; its environment is installed inside
                                    (pixi: package/.pixi/), which is why a package is never moved
                                    once prepared (environments contain absolute paths)
    <cache>/<sha256 hex>/ready      written when the package is prepared; its mtime is the last use
    <cache>/<sha256 hex>/size       size of the entry in bytes, computed once (an entry does not change once ready)
    <cache>/<sha256 hex>.lock       lock file (several server processes may share the cache)
    <cache>/<sha256 hex>.use        held (shared flock) while jobs run the package: not pruned
    <cache>/.tmp-*                  an entry being extracted
    <cache>/.trash-*                an entry being removed (renamed first: never half deleted and ready)

A package is identified by its **digest**: published content never changes, so a ready entry never
becomes stale, and two versions with the same content share one entry.

**Concurrency**: a lock per digest (a thread lock and, where available, an ``flock`` on the lock
file) makes concurrent requests for the same package download and prepare it once; requests for
other packages are not blocked.

**Failures** to download, verify or prepare a package are remembered for
:attr:`PackageCache.failureTimeout` seconds: requests meanwhile fail at once, with the original
error, instead of every request repeating a long failing build (the client then tries another
server). An incomplete entry left by a failure or a crash is removed and built again.

**Pruning**: :meth:`PackageCache.prune` removes the least recently used ready entries while the
cache is larger than its limit, never the packages given as in use (those of running jobs).
"""

from __future__ import annotations

import contextlib
import logging
import os
import shutil
import stat
import threading
import time
import uuid
from pathlib import Path
from typing import Callable, Iterable, Optional, Union

from .modelpackage import MANIFEST_NAME, ModelPackageError, ModelPackageManifest, PackageRef, digest as archiveDigest, safeExtract

try:
    import fcntl
except ImportError:  # Windows: no inter-process lock (one server process per cache directory)
    fcntl = None  # type: ignore[assignment]

log = logging.getLogger(__name__)


class PackageBuildError(ModelPackageError):
    """A package could not be downloaded, verified or prepared (possibly remembered from an earlier attempt)."""


def _hex(digest: str) -> str:
    """Return the hex part of ``sha256:<hex>``, the name of the cache entry; refuse anything else."""
    algo, sep, hexpart = digest.partition(':')
    if algo != 'sha256' or not sep or len(hexpart) != 64 or any(c not in '0123456789abcdef' for c in hexpart):
        raise ModelPackageError(f'Invalid package digest {digest!r} (expected sha256:<64 hex digits>)')
    return hexpart


def manifestDifference(record: ModelPackageManifest, verified: ModelPackageManifest) -> str:
    """Describe how a registry record differs from the verified manifest: ``field: record != archive``, ..."""
    a, b = record.model_dump(), verified.model_dump()
    return ', '.join(f'{k}: {a.get(k)!r} != {b.get(k)!r}' for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)) or 'none'


#: directories of a package written by its environment or launcher, which stay writable (see :func:`_makeReadOnly`)
WRITABLE_DIRS = frozenset({'.pixi', '.apptainer'})


def _makeReadOnly(packageDir: Path) -> None:
    """
    Remove the write permission of the files and directories of a prepared package, except :data:`WRITABLE_DIRS`:
    a job writing into a cached package (its own or another one) fails, instead of changing what later jobs run
    under the same digest. Jobs run as the server's user, who may restore the permission: this guards against
    mistakes, it is no isolation (that needs separate users).
    """
    noWrite = ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)
    for root, dirs, files in os.walk(packageDir):
        dirs[:] = [d for d in dirs if not (Path(root) == packageDir and d in WRITABLE_DIRS)]
        for f in files:
            p = os.path.join(root, f)
            if not os.path.islink(p):
                os.chmod(p, os.lstat(p).st_mode & noWrite)
    # directories last (bottom-up), so that their files could still be changed above
    for root, dirs, files in os.walk(packageDir, topdown=False):
        if any(part in WRITABLE_DIRS for part in Path(root).relative_to(packageDir).parts[:1]):
            continue
        os.chmod(root, os.lstat(root).st_mode & noWrite)


def _makeWritable(path: Path) -> None:
    """Give the owner write permission on the directories below *path* again (to delete them)."""
    for root, dirs, files in os.walk(path):
        os.chmod(root, os.lstat(root).st_mode | stat.S_IWUSR)


def _dirSize(path: Path) -> int:
    """Return the total size of the files below *path* (links not followed)."""
    total = 0
    for root, dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return total


class PackageUse:
    """
    A package held in use (see :meth:`PackageCache.acquire`): no prune removes it until it is released.

    In use means a shared ``flock`` on ``<cache>/<hex>.use`` (other processes sharing the cache see it) and a count in
    the cache object (platforms without ``flock``). The descriptor (:meth:`fileno`) may be passed to the job process:
    the lock then lasts as long as the job, also if the server process ends first. :meth:`close` releases this
    holder's part; idempotent. Usable as a context manager.
    """

    def __init__(self, cache: 'PackageCache', hexd: str, fd: Optional[int]):
        self._cache, self._hex, self._fd = cache, hexd, fd
        self._closed = False

    def fileno(self) -> int:
        """The descriptor holding the lock (-1 without ``flock``)."""
        return -1 if self._fd is None else self._fd

    def close(self) -> None:
        """Release this holder's part of the lock."""
        if self._closed:
            return
        self._closed = True
        self._cache._release(self._hex)
        if self._fd is not None:
            os.close(self._fd)

    def __enter__(self): return self

    def __exit__(self, *exc): self.close()


class PackageCache:
    """
    Packages downloaded, verified, extracted and prepared once (see the module documentation).

    :param directory: cache directory (created if needed)
    :param maxBytes: size above which :meth:`prune` removes least recently used entries; None: no limit
    :param failureTimeout: seconds a failure is remembered
    """

    def __init__(self, directory: Union[str, os.PathLike], *, maxBytes: Optional[int] = None, failureTimeout: float = 600.):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.maxBytes = maxBytes
        self.failureTimeout = failureTimeout
        self._lock = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}
        #: digest -> (time.monotonic() of the failure, message)
        self._failures: dict[str, tuple[float, str]] = {}
        #: hex digest -> number of PackageUse of this object not released yet
        self._inUse: dict[str, int] = {}
        # entries a prune renamed away and did not finish deleting (a crash): nobody uses them
        for trash in self.directory.glob('.trash-*'):
            _makeWritable(trash)
            shutil.rmtree(trash, ignore_errors=True)

    def packageDir(self, ref: PackageRef) -> Path:
        """Return the directory the package of *ref* is (or will be) extracted to."""
        return self.directory / _hex(ref.digest) / 'package'

    def verifiedManifest(self, ref: PackageRef) -> ModelPackageManifest:
        """
        Return the manifest of the extracted package of *ref*: the one in the archive verified by the digest (not
        the registry's record of it, which may differ: see :meth:`get`).

        :raises ModelPackageError: the package is not extracted, or its manifest is not valid
        """
        try:
            return ModelPackageManifest.fromToml((self.packageDir(ref) / MANIFEST_NAME).read_bytes())
        except OSError as e:
            raise ModelPackageError(f'{ref.manifest.key()}: no manifest in the cache: {e}') from e

    def isReady(self, ref: PackageRef) -> bool:
        """Tell whether the package of *ref* is ready (a request would start without building)."""
        return (self.directory / _hex(ref.digest) / 'ready').exists()

    def readyPackages(self) -> dict[str, str]:
        """
        Return the ready packages in the cache: digest -> ``<ID>@<Version>``.

        Read from the ``ready`` files, so it includes packages prepared by earlier runs of the
        server (an execution server advertises them when it starts).
        """
        ret = {}
        for entry in self.directory.iterdir():
            ready = entry / 'ready'
            if entry.is_dir() and not entry.name.startswith('.') and ready.exists():
                try:
                    key, dig = ready.read_text().split()
                except (OSError, ValueError):
                    continue
                if dig == 'sha256:' + entry.name:
                    ret[dig] = key
        return ret

    @contextlib.contextmanager
    def _locked(self, hexd: str):
        """
        Hold the lock of one package: the thread lock, then the lock file (other processes).

        A lock file may be removed by its holder (:meth:`prune` removes those of the entries it removes): a lock
        taken on a file which is no longer the one at its path is retried on the new file.
        """
        with self._lock:
            lock = self._locks.setdefault(hexd, threading.Lock())
        with lock:
            if fcntl is None:
                yield
                return
            path = self.directory / f'{hexd}.lock'
            while True:
                with open(path, 'a') as lf:
                    fcntl.flock(lf, fcntl.LOCK_EX)
                    try:
                        current = os.stat(path).st_ino
                    except FileNotFoundError:
                        current = None
                    if current != os.fstat(lf.fileno()).st_ino:
                        fcntl.flock(lf, fcntl.LOCK_UN)
                        continue  # removed (and maybe created again) meanwhile
                    try:
                        yield
                    finally:
                        fcntl.flock(lf, fcntl.LOCK_UN)
                    return

    def acquire(self, ref: PackageRef, download: Callable[[PackageRef], bytes], prepare: Callable[[Path, ModelPackageManifest], None]) -> tuple[Path, PackageUse]:
        """
        As :meth:`get`, and hold the package in use (:class:`PackageUse`) from that moment on: taken under the
        package's lock, so that no prune can remove the package between being got and the job being started (prune
        used to know only the packages of jobs already registered, and nothing of other processes sharing the cache).

        :return: the package directory, and the use, to be released (:meth:`PackageUse.close`) when the job ends
        """
        return self.get(ref, download, prepare, _hold=True)  # type: ignore[return-value]

    def _hold(self, hexd: str) -> PackageUse:
        """Hold the package *hexd* in use (its lock held by the caller)."""
        fd = None
        if fcntl is not None:
            fd = os.open(self.directory / f'{hexd}.use', os.O_RDWR | os.O_CREAT, 0o644)
            fcntl.flock(fd, fcntl.LOCK_SH)
        with self._lock:
            self._inUse[hexd] = self._inUse.get(hexd, 0) + 1
        return PackageUse(self, hexd, fd)

    def _release(self, hexd: str) -> None:
        with self._lock:
            n = self._inUse.get(hexd, 0) - 1
            if n > 0:
                self._inUse[hexd] = n
            else:
                self._inUse.pop(hexd, None)

    def _busy(self, hexd: str) -> bool:
        """Whether the package *hexd* is held in use, here or by another process (its lock held by the caller)."""
        with self._lock:
            if self._inUse.get(hexd):
                return True
        if fcntl is None:
            return False
        try:
            fd = os.open(self.directory / f'{hexd}.use', os.O_RDWR)
        except FileNotFoundError:
            return False
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        finally:
            os.close(fd)
        return False

    def get(self, ref: PackageRef, download: Callable[[PackageRef], bytes], prepare: Callable[[Path, ModelPackageManifest], None], *, _hold: bool = False) -> Path:
        """
        Return the directory of the ready package of *ref*, getting and preparing it first if needed.

        :param ref: the package (from :meth:`mupif.modelpackage.ModelRegistry.resolve`)
        :param download: returns the archive of the package (e.g. the registry's ``download``)
        :param prepare: prepares the extracted package (installs its environment); called with the
                        package directory, which is its final location, and the manifest
        :return: the package directory
        :raises PackageBuildError: if the package cannot be downloaded, its archive does not match
                 the digest, or preparing it fails -- now or within :attr:`failureTimeout` before
        """
        hexd = _hex(ref.digest)
        with self._locked(hexd):
            failed = self._failures.get(ref.digest)
            if failed is not None:
                if time.monotonic() - failed[0] < self.failureTimeout:
                    raise PackageBuildError(f'{ref.manifest.key()} failed recently on this server, not retried before {self.failureTimeout:g} s pass: {failed[1]}')
                del self._failures[ref.digest]
            entry = self.directory / hexd
            ready = entry / 'ready'
            if ready.exists():
                os.utime(ready)  # last use, for pruning
                return (entry / 'package', self._hold(hexd)) if _hold else entry / 'package'
            try:
                path = self._build(ref, entry, download, prepare)
                return (path, self._hold(hexd)) if _hold else path
            except Exception as e:
                msg = f'{type(e).__name__}: {e}'
                self._failures[ref.digest] = (time.monotonic(), msg)
                log.error(f'Model package {ref.manifest.key()} ({ref.digest}) could not be prepared: {msg}')
                if isinstance(e, PackageBuildError):
                    raise
                raise PackageBuildError(f'{ref.manifest.key()}: {msg}') from e

    def _build(self, ref: PackageRef, entry: Path, download, prepare) -> Path:
        """Download, verify, extract and prepare a package into *entry* (lock held)."""
        if entry.exists():
            # left over by a failed or interrupted build: start afresh
            log.warning(f'Removing incomplete cache entry {entry}')
            _makeWritable(entry)
            shutil.rmtree(entry)
        t0 = time.monotonic()
        data = download(ref)
        got = archiveDigest(data)
        if got != ref.digest:
            raise PackageBuildError(f'{ref.manifest.key()}: downloaded archive has digest {got}, the registry recorded {ref.digest}; refusing it')
        # extract under a temporary name and move into place, then prepare there (never moved after
        # preparing: installed environments contain absolute paths)
        tmp = self.directory / f'.tmp-{_hex(ref.digest)}-{uuid.uuid4().hex}'
        try:
            (tmp / 'package').mkdir(parents=True)
            manifest = safeExtract(data, tmp / 'package')
            # the whole manifest: the record's runtime, entry point ... are what would be launched (only the key
            # used to be compared, so a changed record ran something else under the archive's digest)
            if manifest != ref.manifest:
                raise PackageBuildError(f'The registry record of {ref.manifest.key()} differs from the manifest of its archive '
                                        f'({manifestDifference(ref.manifest, manifest)}); refusing it')
            os.rename(tmp, entry)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        log.info(f'Model package {ref.manifest.key()} ({len(data)} bytes) downloaded and extracted to {entry} in {time.monotonic()-t0:.1f} s; preparing')
        t1 = time.monotonic()
        try:
            prepare(entry / 'package', manifest)
            if os.name == 'posix':
                _makeReadOnly(entry / 'package')
        except Exception:
            _makeWritable(entry)
            shutil.rmtree(entry, ignore_errors=True)
            raise
        # under another name, then renamed: a crash while writing leaves the entry not ready (not "ready" and empty)
        self._entrySize(entry)  # once, while the entry is new
        tmpReady = entry / f'.ready-{uuid.uuid4().hex}'
        tmpReady.write_text(f'{ref.manifest.key()} {ref.digest}\n')
        os.replace(tmpReady, entry / 'ready')
        log.info(f'Model package {ref.manifest.key()} prepared in {time.monotonic()-t1:.1f} s')
        return entry / 'package'

    def prune(self, keep: Iterable[str] = ()) -> list[str]:
        """
        Remove least recently used ready packages while the cache is larger than :attr:`maxBytes`.

        Packages held in use (:meth:`acquire`), by this process or another one sharing the cache, are not removed.

        :param keep: digests never removed (besides those held in use)
        :return: digests of the removed packages
        """
        if self.maxBytes is None:
            return []
        keepHex = {_hex(d) for d in keep}
        entries = []
        for entry in self.directory.iterdir():
            ready = entry / 'ready'
            if entry.is_dir() and not entry.name.startswith('.') and ready.exists():
                try:
                    entries.append((ready.stat().st_mtime, self._entrySize(entry), entry))
                except FileNotFoundError:
                    continue  # removed meanwhile (by another process)
        total = sum(size for _, size, _ in entries)
        removed = []
        for _, size, entry in sorted(entries, key=lambda e: e[0]):
            if total <= self.maxBytes:
                break
            if entry.name in keepHex:
                continue
            with self._locked(entry.name):
                if not (entry / 'ready').exists():
                    continue  # removed or being rebuilt meanwhile
                if self._busy(entry.name):
                    continue  # held by a job, of this process or another one
                self._remove(entry)
            total -= size
            removed.append('sha256:' + entry.name)
            log.info(f'Model package sha256:{entry.name} removed from the cache (least recently used)')
        return removed

    @staticmethod
    def _entrySize(entry: Path) -> int:
        """
        The size of a ready entry: from its ``size`` file, else computed and written there. (Every prune used to walk
        every entry, installed environments included, which took long for large caches.)
        """
        sizeFile = entry / 'size'
        try:
            return int(sizeFile.read_text())
        except (FileNotFoundError, ValueError):
            pass
        size = _dirSize(entry)
        tmp = entry / f'.size-{uuid.uuid4().hex}'
        try:
            tmp.write_text(str(size))
            os.replace(tmp, sizeFile)
        except OSError:
            pass  # e.g. removed meanwhile: computed again next time
        return size

    def _remove(self, entry: Path) -> None:
        """
        Remove a cache entry and its lock file (its lock held): first renamed away (``.trash-*``), so that a crash
        while deleting never leaves an entry marked ready with part of its files gone (the old prune deleted in place,
        and every later job of the package failed); leftovers are removed when the cache is opened.
        """
        trash = self.directory / f'.trash-{uuid.uuid4().hex}'
        os.rename(entry, trash)
        for suffix in ('.lock', '.use'):
            try:
                (self.directory / f'{entry.name}{suffix}').unlink()
            except FileNotFoundError:
                pass
        _makeWritable(trash)
        shutil.rmtree(trash)
