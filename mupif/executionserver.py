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
Execution servers: generic compute nodes running any published model on demand.

A :class:`mupif.ModelServer` serves one model, which must be installed on its host beforehand. An
:class:`ExecutionServer` serves **any model package of a registry** (see :mod:`mupif.modelpackage`):
a client asks for a job of a model given by its ID (and optionally version), and the server

1. resolves the package in its registry (e.g. mupifDB, :class:`mupif.mupifdbclient.MupifDBRegistry`);
2. checks it can run it: the package's runtime (``pixi``, ``python``) is supported here and every
   *host capability* it requires is configured -- otherwise it refuses at once
   (:class:`~mupif.modelserverbase.ModelServerCannotRunException`), and the client tries another
   server;
3. gets the package from its cache, or -- on the first request (*on demand*) -- downloads it,
   verifies it against the digest recorded by the registry, extracts it and installs its
   environment (:mod:`mupif.packagecache`); this may take minutes and is not counted in the job
   start timeout;
4. starts the job like a model server does, but with the model's entry point imported by the job
   in the package's environment (:mod:`mupif.launcher`).

The client receives the usual ``(JOBMAN_OK, jobID, port)`` and talks to the job as to any remote
model.

**Ready models are advertised**: once a package is ready (also packages prepared by earlier runs of
the server, found in the cache), the server adds ``ModelID:<id>`` and ``ModelID:<id>@<version>`` to
its nameserver tags; clients prefer servers on which the model starts at once. Packages can be
prepared ahead of the first request by the *prefetch* list of the server, e.g. popular models
(``prefetch=['oofem-thermal', 'other-model@2.1']``), in the background when the server starts. :meth:`ExecutionServer.getJobPackage` tells which package (ID, version, digest) a job runs,
which workflows record for provenance.

**Host capabilities** are what a host offers beyond packages: e.g. a licensed solver installed on it
which cannot be redistributed in a package. They are configured per server::

    hostCapabilities={'abaqus': {'Version': '2024', 'Path': ['/opt/abaqus/bin'],
                                 'Env': {'LM_LICENSE_FILE': '27000@licsrv'}}}

A package lists the names it needs (``RequiresHost``); its jobs get the ``Env`` and ``Path`` of
exactly those capabilities. Jobs in containers (runtime ``apptainer``) also get the capability's
directories bound into the container (``Bind``, default: the ``Path`` entries), e.g. the whole
installation directory of the solver; the tool must then be able to run in the container's userland.

A package of runtime ``apptainer`` with ``Gpu = true`` needs the host capability ``gpu`` (configure
``hostCapabilities={'gpu': {}}`` on hosts with NVIDIA GPUs and their driver).

**Registration**: execution servers are registered in the nameserver with ``type:executionserver``
(see :func:`mupif.pyroutil.executionServerTags`), not ``type:jobmanager``, so that clients which do
not know them never ask them for a job without a model ID.

**Security**: a client can only name a model ID; the code run is always a package of the registry,
verified by its digest. Who may publish to the registry is therefore who may run code on execution
servers (in mupifDB: administrators). Pyro has no authentication: the VPN is the boundary.
Jobs of packages (runtimes ``pixi`` and ``python``) do not inherit the server's environment, only the
variables of :data:`mupif.launcher.JOB_ENV_ALLOW`, those listed in ``MUPIF_JOB_ENV_PASS``, and those of
the host capabilities they require (``apptainer`` jobs run with ``--cleanenv``).
"""

from __future__ import annotations

import collections
import logging
import os
import re
import threading
from pathlib import Path
from typing import Iterable, Mapping, Optional

import pydantic
import Pyro5.api
import Pyro5.errors

from . import modelserverbase
from . import pyroutil
from .launcher import ApptainerLauncher, Launcher, LocalPythonLauncher, PixiLauncher
from .modelpackage import _ID_PATTERN, _VERSION_PATTERN, ModelPackageError, ModelPackageManifest, ModelPackageNotFound, ModelRegistry, PackageRef
from .modelserver import ModelServer
from .packagecache import PackageBuildError, PackageCache, PackageUse, manifestDifference

log = logging.getLogger(__name__)


class HostCapability(pydantic.BaseModel):
    """Something the host offers to models which need it (see the module documentation)."""
    model_config = pydantic.ConfigDict(extra='forbid')
    #: version of the tool, for information (logs, :meth:`ExecutionServer.getCapabilities`)
    Version: str = ''
    #: environment variables set for jobs of models requiring the capability
    Env: dict[str, str] = {}
    #: directories prepended to ``PATH`` of those jobs
    Path: list[str] = []
    #: directories bound (read-only, at the same path) into the containers of those jobs (runtime
    #: ``apptainer``); default: the ``Path`` entries
    Bind: list[str] = []

    def binds(self) -> list[str]:
        """Return the directories to bind into containers: :attr:`Bind`, else :attr:`Path`."""
        return list(self.Bind or self.Path)


class ExecutionServer(ModelServer):
    """
    A model server running any model package of a registry on demand (see the module documentation).

    :param ns: nameserver proxy
    :param appName: base name of the server in the nameserver
    :param registry: where model packages are found
    :param cacheDir: directory of the package cache (packages and their environments; may be large)
    :param hostCapabilities: name -> :class:`HostCapability` (or a dict of its fields)
    :param runtimes: package runtimes run here; default: ``pixi`` if pixi is found, ``apptainer`` if
                     apptainer is found, plus ``python`` if *allowPythonRuntime*
    :param allowPythonRuntime: run packages of runtime ``python`` (in the server's own environment;
                               their dependencies are not isolated from the server's)
    :param pixi: pixi executable (default: see :meth:`mupif.launcher.PixiLauncher.findPixi`)
    :param apptainer: apptainer executable (default: see :meth:`mupif.launcher.ApptainerLauncher.findApptainer`)
    :param imageDirs: directories ``file://`` images of packages may be read from (default:
                      ``$MUPIF_APPTAINER_IMAGE_DIRS``; see :class:`mupif.launcher.ApptainerLauncher`)
    :param maxCacheBytes: size of the cache above which least recently used packages are removed (after allocations, in a
                          background thread; packages held by running jobs, also of other server processes sharing
                          the cache, are kept)
    :param failureTimeout: seconds a package which could not be prepared is not tried again
    :param prefetch: models to prepare in the background when the server starts (:meth:`runServer`
                     or :meth:`startPrefetch`): ``<id>`` (latest version) or ``<id>@<version>``
    :param workDir: see :class:`mupif.ModelServer`
    :param maxJobs: see :class:`mupif.ModelServer`
    :param instance: see :class:`mupif.ModelServer`
    """

    #: how many finished jobs :meth:`getJobPackage` remembers (the packages of active jobs are always kept)
    maxJobPackages = 1000

    def __init__(
            self,
            *,
            ns,
            appName: str,
            registry: ModelRegistry,
            cacheDir,
            hostCapabilities: Optional[Mapping[str, object]] = None,
            runtimes: Optional[Iterable[str]] = None,
            allowPythonRuntime: bool = False,
            pixi: Optional[str] = None,
            apptainer: Optional[str] = None,
            imageDirs: Optional[Iterable[str]] = None,
            maxCacheBytes: Optional[int] = None,
            failureTimeout: float = 600.,
            prefetch: Iterable[str] = (),
            workDir=None,
            maxJobs: int = 1,
            instance=None,
            server=None,
            daemon=None,
    ):
        super().__init__(ns=ns, appName=appName, appClass=None, server=server, workDir=workDir, maxJobs=maxJobs, daemon=daemon, instance=instance)
        self.registry = registry
        self.cache = PackageCache(cacheDir, maxBytes=maxCacheBytes, failureTimeout=failureTimeout)
        self.hostCapabilities: dict[str, HostCapability] = {name: HostCapability.model_validate(c) for name, c in (hostCapabilities or {}).items()}
        self.pixi = pixi if pixi is not None else PixiLauncher.findPixi()
        if self.pixi is not None and not (os.path.isfile(self.pixi) and os.access(self.pixi, os.X_OK)):
            log.warning(f'{self.pixi} is not an executable file: runtime pixi not available')
            self.pixi = None
        self.imageDirs = None if imageDirs is None else [str(d) for d in imageDirs]
        self.apptainer = apptainer if apptainer is not None else ApptainerLauncher.findApptainer()
        if self.apptainer is not None and not (os.path.isfile(self.apptainer) and os.access(self.apptainer, os.X_OK)):
            log.warning(f'{self.apptainer} is not an executable file: runtime apptainer not available')
            self.apptainer = None
        if runtimes is None:
            runtimes = (['pixi'] if self.pixi else []) + (['apptainer'] if self.apptainer else []) + (['python'] if allowPythonRuntime else [])
        self.runtimes: frozenset[str] = frozenset(runtimes)
        if 'pixi' in self.runtimes and not self.pixi:
            raise ValueError('Runtime pixi requested, but pixi was not found (pass pixi=..., set PIXI_EXE or put it into PATH)')
        if 'apptainer' in self.runtimes and not self.apptainer:
            raise ValueError('Runtime apptainer requested, but apptainer was not found (pass apptainer=..., set APPTAINER_EXE or put it into PATH)')
        # prepared launchers, by package digest: preparing a launcher (e.g. reading the pixi
        # activation) is done once per server process
        self._launchers: dict[str, Launcher] = {}
        self._launchersLock = threading.Lock()
        #: job ID -> package the job runs (kept for finished jobs, too: the last :attr:`maxJobPackages` of them)
        self._jobPackages: collections.OrderedDict[str, PackageRef] = collections.OrderedDict()
        #: job ID -> its package held in use (not pruned; also held by the job process itself), until the job ended
        self._jobUses: dict[str, PackageUse] = {}
        # prunes run in a background thread (see _requestPrune): requested and done counters, under _pruneCond
        self._pruneCond = threading.Condition()
        self._pruneRequested = self._pruneDone = 0
        self._pruneThread: Optional[threading.Thread] = None
        self.prefetch = list(prefetch)
        #: ready packages: digest -> ``<ID>@<Version>``; advertised as nameserver tags. Packages
        #: prepared by earlier runs of the server are ready at once.
        self._ready: dict[str, str] = self.cache.readyPackages()
        self._readyLock = threading.Lock()
        log.info(f'Execution server {appName}: registry {registry.describe()}, cache {cacheDir}, runtimes {sorted(self.runtimes) or "none"}, host capabilities {sorted(self.hostCapabilities) or "none"}')
        if not self.runtimes:
            log.warning(f'Execution server {appName} supports no package runtime: it will refuse every model (is pixi installed?)')

    def runServer(self):
        """Register the server in the nameserver (see :func:`mupif.pyroutil.runExecutionServer`) and start the prefetch."""
        uri = pyroutil.runExecutionServer(ns=self.ns, server=self)
        self.startPrefetch()
        return uri

    @Pyro5.api.expose
    def readyModels(self) -> list[str]:
        """Return the ready packages, ``<ID>@<Version>``, sorted (advertised as nameserver tags)."""
        with self._readyLock:
            return sorted(set(self._ready.values()))

    def _setReady(self, ready: dict[str, str]) -> None:
        """
        Replace the set of ready packages; update the nameserver tags if it changed.

        The registration is updated in place (``set_metadata``), through a nameserver proxy of the
        calling thread. Not registered yet (no URI): the tags are registered with the server.
        Never raises: a failed update is logged and repaired at the next change (the registration
        watch re-registers with the current tags if the entry disappears).
        """
        with self._readyLock:
            if ready == self._ready:
                return
            self._ready = dict(ready)
        if getattr(self, 'pyroURI', None) is None:
            return
        try:
            ns = Pyro5.api.Proxy(self.ns._pyroUri)
            ns._pyroTimeout = 10
            name = self.getNSName()
            try:
                current = ns.lookup(name)
            except Pyro5.errors.NamingError:
                log.debug(f'{name} is not in the nameserver (yet): tags not updated')
                return
            # only if the entry is still ours (not taken over by another instance meanwhile)
            if str(current) == str(self.pyroURI):
                ns.set_metadata(name, pyroutil.executionServerTags(self))
        except Exception:
            log.exception(f'Updating the nameserver tags of {self.getNSName()} failed')

    def _markReady(self, ref: PackageRef) -> None:
        """Advertise a package as ready (see :meth:`_setReady`)."""
        with self._readyLock:
            ready = dict(self._ready)
        ready[ref.digest] = ref.manifest.key()
        self._setReady(ready)

    def startPrefetch(self) -> Optional[threading.Thread]:
        """
        Prepare the packages of the prefetch list in a background thread; return the thread.

        Failures (unknown model, not runnable here, preparation failed) are logged; the server works
        on. Nothing is done (None returned) for an empty list.
        """
        if not self.prefetch:
            return None

        def run():
            for item in self.prefetch:
                modelID, _, version = item.partition('@')
                try:
                    ref = self.registry.resolve(modelID, version or None)
                    self._checkRunnable(ref.manifest)
                    self._getPackage(ref)  # refuses a record differing from the archive
                    log.info(f'Prefetched model package {ref.manifest.key()}')
                except Exception as e:
                    log.error(f'Prefetching model package {item} failed: {e}')
        th = threading.Thread(target=run, daemon=True, name=f'prefetch:{self.getName()}')
        th.start()
        return th

    @Pyro5.api.expose
    def getApplicationSignature(self):
        return 'Mupif.ExecutionServer'

    @Pyro5.api.expose
    def getCapabilities(self) -> dict:
        """
        Return what the server offers: runtimes and host capabilities (name -> version).

        For monitoring and diagnostics; clients find servers by their nameserver tags.
        """
        return {'runtimes': sorted(self.runtimes), 'hostCapabilities': {n: c.Version for n, c in self.hostCapabilities.items()}}

    def _checkRunnable(self, manifest: ModelPackageManifest) -> None:
        """Raise :class:`ModelServerCannotRunException` if the package cannot run on this server."""
        if manifest.Runtime.Type not in self.runtimes:
            raise modelserverbase.ModelServerCannotRunException(f'{self.getNSName()}: cannot run {manifest.key()}: runtime {manifest.Runtime.Type!r} not supported here (supported: {sorted(self.runtimes)})')
        missing = [c for c in manifest.RequiresHost if c not in self.hostCapabilities]
        # GPUs in containers (--nv) need hosts which have them, declared as a capability
        if manifest.Runtime.Gpu and 'gpu' not in self.hostCapabilities and 'gpu' not in missing:
            missing.append('gpu')
        if missing:
            raise modelserverbase.ModelServerCannotRunException(f'{self.getNSName()}: cannot run {manifest.key()}: host capabilities {missing} not available here (available: {sorted(self.hostCapabilities)})')

    def _launcherFor(self, ref: PackageRef, packageDir: Path) -> Launcher:
        """Return the launcher of a package (created once per digest), with the env of the capabilities it requires."""
        with self._launchersLock:
            launcher = self._launchers.get(ref.digest)
            if launcher is not None:
                return launcher
            manifest = ref.manifest
            extraEnv: dict[str, str] = {}
            extraPath: list[str] = []
            binds: list[str] = []
            # only the capabilities the model asks for (least privilege: e.g. a licence of one
            # solver is not handed to every model)
            for name in manifest.RequiresHost:
                cap = self.hostCapabilities[name]
                extraEnv.update(cap.Env)
                extraPath.extend(cap.Path)
                binds.extend(cap.binds())
            if manifest.Runtime.Type == 'pixi':
                launcher = PixiLauncher(packageDir, environment=manifest.Runtime.Environment, pixi=self.pixi, extraEnv=extraEnv, extraPath=extraPath)
            elif manifest.Runtime.Type == 'apptainer':
                rt = manifest.Runtime
                launcher = ApptainerLauncher(packageDir, image=rt.Image, imageDigest=rt.ImageDigest, gpu=rt.Gpu, python=rt.Python,
                                             binds=binds, apptainer=self.apptainer, extraEnv=extraEnv, extraPath=extraPath,
                                             imageDirs=self.imageDirs)
            elif manifest.Runtime.Type == 'python':
                # the job needs the server's interpreter, not its secrets (see Launcher, isolateEnv)
                launcher = LocalPythonLauncher(pythonPath=[str(packageDir)], extraEnv=extraEnv, extraPath=extraPath, isolateEnv=True)
            else:  # excluded by _checkRunnable
                raise modelserverbase.ModelServerCannotRunException(f'Unsupported runtime {manifest.Runtime.Type!r}')
            self._launchers[ref.digest] = launcher
            return launcher

    def _getPackage(self, ref: PackageRef, hold: bool = False) -> tuple[Path, PackageRef, Optional[PackageUse]]:
        """
        Return the directory of the prepared package (getting it first, on demand) and the reference to launch it by:
        with the manifest of the verified archive.

        The registry's record must equal the archive's manifest in full, also for a package ready in the cache (the
        record may change later): the launcher used to be built from the record, of which only ID and version were
        compared with the archive, so a changed record (``Runtime.Image``, ``Entrypoint``, ``RequiresHost``) ran
        something else under the archive's digest.

        :param hold: hold the package in use (:meth:`mupif.packagecache.PackageCache.acquire`): not pruned until the
                     returned use is released
        :return: the package directory, the reference with the verified manifest, the use (None without *hold*)
        :raises ModelServerCannotRunException: the package cannot be prepared, or its record differs from the archive
        """
        def prepare(packageDir: Path, manifest: ModelPackageManifest):
            # (the cache has checked manifest == ref.manifest); a new entry: a launcher of an earlier one (pruned) is
            # not reused
            with self._launchersLock:
                self._launchers.pop(ref.digest, None)
            self._launcherFor(PackageRef(manifest=manifest, digest=ref.digest, location=ref.location), packageDir).prepare()
        use = None
        try:
            try:
                if hold:
                    packageDir, use = self.cache.acquire(ref, self.registry.download, prepare)
                else:
                    packageDir = self.cache.get(ref, self.registry.download, prepare)
                verified = self.cache.verifiedManifest(ref)
            except (PackageBuildError, ModelPackageError) as e:
                raise modelserverbase.ModelServerCannotRunException(f'{self.getNSName()}: {e}') from e
            if verified != ref.manifest:
                raise modelserverbase.ModelServerCannotRunException(
                    f'{self.getNSName()}: the registry record of {ref.manifest.key()} ({ref.digest}) differs from the manifest of its '
                    f'archive ({manifestDifference(ref.manifest, verified)}); refusing it')
        except BaseException:
            if use is not None:
                use.close()
            raise
        verifiedRef = PackageRef(manifest=verified, digest=ref.digest, location=ref.location)
        self._markReady(verifiedRef)
        return packageDir, verifiedRef, use

    @Pyro5.api.expose
    def allocateJob(self, user, *, remoteLogUri=None, ticket=None, modelID: Optional[str] = None, modelVersion: Optional[str] = None):
        """
        Allocate a job running the model *modelID* (see the module documentation).

        :param user: who asks (a label)
        :param remoteLogUri: see :meth:`mupif.ModelServer.allocateJob`
        :param ticket: see :meth:`mupif.ModelServer.allocateJob`
        :param modelID: ID of the model package
        :param modelVersion: its version; None: the latest one
        :return: ``(JOBMAN_OK, jobID, port)``
        :raises ModelServerNoResourcesException: no free job slot and no valid ticket (checked first,
                before the package is got: a full server does not prepare packages for jobs it cannot run)
        :raises ModelServerCannotRunException: no model ID given, an ID or version which is not one
                (see :class:`~mupif.modelpackage.ModelPackageManifest`), the model is not in the
                registry, or cannot run here (runtime, host capability, package cannot be prepared)
        """
        if not modelID:
            raise modelserverbase.ModelServerCannotRunException(f'{self.getNSName()} is an execution server: the model ID must be given (allocateJob(..., modelID=...))')
        # the ID and version go into registry URLs and paths: only what a manifest may contain
        if not isinstance(modelID, str) or not re.fullmatch(_ID_PATTERN, modelID):
            raise modelserverbase.ModelServerCannotRunException(f'{self.getNSName()}: invalid model ID {modelID!r}')
        if modelVersion is not None and (not isinstance(modelVersion, str) or not re.fullmatch(_VERSION_PATTERN, modelVersion)):
            raise modelserverbase.ModelServerCannotRunException(f'{self.getNSName()}: invalid model version {modelVersion!r}')
        # a ticket counts only if it was issued here and is still valid: any ticket used to skip this
        # check, so a peer could make a full server download and install packages again and again
        if not self._ticketValid(ticket) and self.getNumberOfFreeJobs() <= 0:
            raise modelserverbase.ModelServerNoResourcesException(f'{self.getNSName()}: no free job slot')
        try:
            ref = self.registry.resolve(modelID, modelVersion)
        except ModelPackageNotFound as e:
            raise modelserverbase.ModelServerCannotRunException(f'{self.getNSName()}: {e}') from e
        self._checkRunnable(ref.manifest)
        # held in use from now on, so that no prune removes it before or while the job runs (prune used to know only
        # the jobs already registered, and nothing of other server processes sharing the cache)
        packageDir, ref, use = self._getPackage(ref, hold=True)
        try:
            # launched by the verified manifest (equal to the record, checked by _getPackage)
            self._checkRunnable(ref.manifest)
            # the job process inherits the lock: the package stays held while it runs, also if this server ends first
            spec = ModelServer.JobSpec(entrypoint=ref.manifest.Entrypoint, launcher=self._launcherFor(ref, packageDir),
                                       passFds=(use.fileno(),) if use.fileno() >= 0 else ())
            ret = self._allocateJob(user, remoteLogUri=remoteLogUri, ticket=ticket, spec=spec)
        except BaseException:
            use.close()
            raise
        jobID = ret[1]
        with self.lock:
            self._jobUses[jobID] = use
        self._rememberJobPackage(jobID, ref)
        log.info(f'Job {jobID} runs model package {ref.manifest.key()} ({ref.digest})')
        self._requestPrune()
        return ret

    @Pyro5.api.expose
    def getJobPackage(self, jobID: str) -> Optional[dict]:
        """
        Return the package a job runs: ``{ID, Version, Digest}``; None for an unknown job.

        Workflows record it for every model allocated on an execution server.
        """
        ref = self._jobPackages.get(jobID)
        return ref.describe() if ref is not None else None

    def _rememberJobPackage(self, jobID: str, ref: PackageRef) -> None:
        """
        Record that the job *jobID* runs *ref* (see :meth:`getJobPackage`).

        Finished jobs are forgotten, oldest first, above :attr:`maxJobPackages` of them (the record used to grow
        for ever).
        """
        with self.lock:
            self._jobPackages[jobID] = ref
            excess = len(self._jobPackages) - self.maxJobPackages
            for old in [j for j in self._jobPackages if j not in self.activeJobs][:max(excess, 0)]:
                del self._jobPackages[old]

    def _requestPrune(self) -> None:
        """
        Have the cache pruned (:meth:`_prune`) by the background thread, started when first needed; requests made
        while a prune runs are served by one more prune. :meth:`allocateJob` used to prune before returning, walking
        the whole cache.
        """
        with self._pruneCond:
            self._pruneRequested += 1
            if self._pruneThread is None or not self._pruneThread.is_alive():
                self._pruneThread = threading.Thread(target=self._pruneLoop, daemon=True, name=f'prune:{self.getName()}')
                self._pruneThread.start()
            self._pruneCond.notify_all()

    def _pruneLoop(self) -> None:
        """The background thread of :meth:`_requestPrune`; ends when the server is terminated."""
        while not self._monitorStop.is_set():
            with self._pruneCond:
                if self._pruneDone >= self._pruneRequested:
                    self._pruneCond.wait(1)
                    continue
                target = self._pruneRequested
            self._prune()
            with self._pruneCond:
                self._pruneDone = target
                self._pruneCond.notify_all()

    def waitPruned(self, timeout: Optional[float] = None) -> bool:
        """
        Wait until the prunes requested so far are done (for tests and orderly shutdowns).

        :return: False if *timeout* passed first
        """
        with self._pruneCond:
            return self._pruneCond.wait_for(lambda: self._pruneDone >= self._pruneRequested, timeout)

    def _releaseFinishedJobs(self) -> None:
        """Release the packages held by jobs which are no longer active (see :meth:`allocateJob`)."""
        with self.lock:
            done = [j for j in self._jobUses if j not in self.activeJobs and j not in self._startingJobs]
            uses = [self._jobUses.pop(j) for j in done]
        for use in uses:
            use.close()

    def terminate(self, force=False):
        """Terminate the server (see :meth:`mupif.ModelServer.terminate`) and release the packages its jobs held."""
        try:
            super().terminate(force=force)
        finally:
            self._releaseFinishedJobs()

    def _prune(self) -> None:
        """Shrink the cache, keeping the packages of running jobs; never raises."""
        try:
            self._updateActiveJobs()
            self._releaseFinishedJobs()
            with self.lock:
                active = {self._jobPackages[j].digest for j in self.activeJobs if j in self._jobPackages}
            removed = self.cache.prune(keep=active)
            with self._launchersLock:
                for d in removed:
                    self._launchers.pop(d, None)
            if removed:
                with self._readyLock:
                    ready = {d: k for d, k in self._ready.items() if d not in removed}
                self._setReady(ready)
        except Exception:
            log.exception('Pruning the package cache failed')
