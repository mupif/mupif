#
#           MuPIF: Multi-Physics Integration Framework
#               Copyright (C) 2010-2015 Borek Patzak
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
from __future__ import annotations

import threading
import signal
import subprocess
import multiprocessing
import time as timeTime
import Pyro5
import Pyro5.api
import Pyro5.errors
import logging
import sys
import time
import collections
import uuid
import warnings
from . import modelserverbase
from .modelserverbase import ModelServerBase, ModelServerStatus
from . import pyroutil
from .launcher import Launcher, LocalPythonLauncher
from .pyrofile import PyroFile
from .baredata import BareData
import os
import typing
import pydantic
import shutil
from typing import List

sys.excepthook = Pyro5.errors.excepthook
Pyro5.config.DETAILED_TRACEBACK = False

log = logging.getLogger(__name__)


def resolveEntrypoint(entrypoint: str) -> type:
    """
    Import and return the class named by an entry point ``"package.module:Class"``.

    The part after the colon may be a dotted path (``"module:Outer.Inner"``). This is how a job
    finds its model class when the model server cannot hand it over as a class object: the server
    of a model package (see :mod:`mupif.executionserver`) never imports the model itself, the model
    and its dependencies exist only in the environment of the job.

    :param entrypoint: ``"<module>:<class>"``
    :return: the class
    :raises ValueError: if *entrypoint* is not of the form ``<module>:<class>``
    :raises ImportError, AttributeError: if the module or the class does not exist
    """
    import importlib
    moduleName, sep, qualName = entrypoint.partition(':')
    if not sep or not moduleName or not qualName:
        raise ValueError(f'Entry point must be "<module>:<class>", not {entrypoint!r}')
    obj = importlib.import_module(moduleName)
    for attr in qualName.split('.'):
        obj = getattr(obj, attr)
    return obj


def classEntrypoint(klass: type) -> str:
    """
    Return the entry point ``"module:QualName"`` of a class, the inverse of :func:`resolveEntrypoint`.

    :param klass: the class; the job must be able to import it by this name
    :return: ``"<module>:<qualified name>"``
    :raises ValueError: a class defined in a function (it cannot be imported by name)
    """
    if '<locals>' in klass.__qualname__:
        raise ValueError(f'{klass.__qualname__} is defined in a function: a job cannot import it.')
    return f'{klass.__module__}:{klass.__qualname__}'


class ModelServer (modelserverbase.ModelServerBase):
    """
    Simple job manager 2. 
    This implementation avoids the problem of GIL lock by running applicaton 
    server under new process with its own daemon.

    Only the methods marked with ``@Pyro5.api.expose`` can be called remotely (see
    :class:`~mupif.modelserverbase.ModelServerBase`). :meth:`terminate` is not among them: Pyro does
    not tell a remote call from a local one, so a remote ``terminate(force=True)`` could not be
    refused; the server is stopped by its own process (a signal, see
    :func:`mupif.pyroutil.runJobManagerServer`).
    """
    from dataclasses import dataclass

    # ModelServer
    @dataclass
    class ActiveJob(object):
        proc: typing.Union[subprocess.Popen,multiprocessing.Process]
        uri: str
        starttime: float
        timeout: int
        user: str
        port: int
        jobLogName: str
        remoteLogUri: str

    @dataclass
    class JobSpec:
        """
        What a job runs and how it is started (see :meth:`ModelServer._jobSpec`).

        Exactly one of :attr:`appClass` and :attr:`entrypoint` is given.
        """
        #: the model class, handed to the job by reference (the job must be able to import it too)
        appClass: object = None
        #: the model class as ``"module:Class"`` (see :func:`resolveEntrypoint`); for jobs whose
        #: model is importable only in the job's environment, not in the server
        entrypoint: typing.Optional[str] = None
        #: starts the job process (see :mod:`mupif.launcher`)
        launcher: typing.Optional[Launcher] = None
        #: descriptors the job process inherits (POSIX), e.g. the lock holding its model package in use
        #: (:class:`mupif.packagecache.PackageUse`)
        passFds: tuple = ()

    ticketExpireTimeout = 10
    #: seconds allocateJob waits for a spawned job to report its URI; a job not ready by then is killed
    jobStartTimeout = 10
    #: seconds between two checks that the server is still registered in the nameserver (see
    #: pyroutil.watchRegistration); 0: not checked
    registrationCheckInterval = 30.
    #: preAllocate tickets work over Pyro (advertised as the nameserver tag ``mupif:tickets-v2``)
    remoteTickets = True

    def __init__(
            self,
            *,
            ns,
            appName,
            appClass,
            server=None,
            workDir=None,
            maxJobs=1,
            daemon=None,
            includeFiles=None,
            instance=None,
            launcher: Launcher | None = None,
            # overrideNsPort=0
    ):
        """
        Constructor.

        See :func:`ModelServerBase.__init__`

        :param appClass: the model class served; None only in subclasses which give the model of
                         every job themselves (they override :meth:`_jobSpec` or call
                         :meth:`_allocateJob`, and register with their own tags since there is no
                         model metadata; see :class:`mupif.ExecutionServer`)
        :param launcher: how job processes are started (see :mod:`mupif.launcher`); default:
                         :class:`~mupif.launcher.LocalPythonLauncher`, the server's own interpreter
        """
        super().__init__(appName=appName, workDir=workDir, maxJobs=maxJobs, instance=instance)
        self.ns = ns

        # pre-allocation tickets (see preAllocate): ticket (str) -> time.monotonic() when issued.
        # Before mupif:tickets-v2 tickets were uuid1 objects whose .time (100-ns ticks since 1582)
        # was compared with time.time(), so they never expired; and a ticket sent back over Pyro
        # arrived as a string and was not recognised, so every remote preAllocate leaked a slot.
        self.tickets: dict[str, float] = {}
        self.jobCounter = 0
        #: IDs of jobs being started (see :meth:`_allocateJob`): their slots are taken
        self._startingJobs: set[str] = set()
        #: jobs being stopped (see :meth:`terminateJob`): no longer active, but their slots are taken until the
        #: process has ended
        self._stoppingJobs: dict[str, 'ModelServer.ActiveJob'] = {}
        self.lock = threading.Lock()
        self.applicationClass = appClass
        self.server = server
        self.acceptingJobs = True
        self.includeFiles = includeFiles
        #: starts the job processes (see :mod:`mupif.launcher`)
        self.launcher = launcher if launcher is not None else LocalPythonLauncher()

        if appClass is not None:
            # instantiated once only to read the metadata, which is published as nameserver tags
            app = appClass()
            self.modelMetadata = app.getAllMetadata()
        else:
            self.modelMetadata = {}

        #: set by :meth:`terminate`: the job monitor (:meth:`_childMonitorLoop`) ends
        self._monitorStop = threading.Event()
        threading.Thread(target=self._childMonitorLoop, daemon=True, name=f'job-monitor:{appName}').start()

        log.debug('ModelServer: initialization done for application name %s' % self.applicationName)

    def runServer(self):
        return pyroutil.runJobManagerServer(jobman=self, ns=self.ns)

    class SpawnedProcessArgs(pydantic.BaseModel):
        """
        What a job process needs to start: given to it in a file (see :meth:`toFile`), whose path is its last
        command-line argument.

        (They used to be pickled onto the command line, where every local user could read them, e.g. with ``ps``.)
        """
        #: name of the file in the job directory
        fileName: typing.ClassVar[str] = '_mupif_job_args.json'

        uriFileName: str
        nsUri: str
        appName: str
        jobID: str
        cwd: str
        #: the model class as ``"module:Class"``, imported by the job (see :func:`resolveEntrypoint`)
        entrypoint: str

        def toFile(self, path: str) -> None:
            """
            Write the arguments into the new file *path*, readable by the owner only (mode 0600).

            An existing file of that name (a job directory used before) is replaced.

            :param path: the file; its directory must exist
            """
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
            # UTF-8 whatever the locale: the JSON keeps non-ASCII characters (e.g. of the job directory), which
            # the default encoding on Windows (cp1252) cannot always write
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                f.write(self.model_dump_json())

        @classmethod
        def fromFile(cls, path: str) -> 'ModelServer.SpawnedProcessArgs':
            """
            Read the arguments written by :meth:`toFile` and remove the file.

            :param path: the file
            :return: the arguments
            """
            with open(path, encoding='utf-8') as f:
                ret = cls.model_validate_json(f.read())
            os.unlink(path)
            return ret

    @staticmethod
    def _spawnedProcessPopen():
        """
        Run a job: the entry point of the job process (see :mod:`mupif.launcher`).

        The last command-line argument is the file with the :class:`SpawnedProcessArgs`. The model is
        instantiated, served by a Pyro daemon, registered in the nameserver under the job ID, and its URI is
        written to :attr:`SpawnedProcessArgs.uriFileName`, where the model server waits for it.
        """
        import sys
        # the process receives MUPIF_LOG_PYRO (URI) and MUPIF_LOG_PYRONAME (jobID); used at import time in mupif.util.setupLogginAtStartup
        import mupif
        args = ModelServer.SpawnedProcessArgs.fromFile(sys.argv[-1])
        log.info(f'New subprocess: nameserver {args.nsUri}, cwd {args.cwd}')
        os.chdir(args.cwd)
        appClass = resolveEntrypoint(args.entrypoint)
        app = appClass()
        app.setJobID(args.jobID)
        uri=mupif.pyroutil.runAppServer(
            app=app,
            appName=args.jobID,
            ns=Pyro5.api.Proxy(args.nsUri)
        )
        open(args.uriFileName+'~', 'w').write(str(uri))
        os.rename(args.uriFileName+'~', args.uriFileName)

    def __checkTicket(self, ticket):
        """
        Tell whether *ticket* is a valid (issued and not expired) pre-allocation ticket.

        Called with :attr:`lock` held. The ticket is compared as a string: tickets travel over Pyro,
        whose serializer turns a :class:`uuid.UUID` into a string (see :meth:`preAllocate`).
        """
        issued = self.tickets.get(str(ticket))
        return issued is not None and time.monotonic()-issued < ModelServer.ticketExpireTimeout

    def _ticketValid(self, ticket):
        """
        Tell whether *ticket* is a valid pre-allocation ticket (see :meth:`preAllocate`), without using it up.

        For subclasses which must decide before :meth:`_allocateJob` whether a job will get a slot (see
        :meth:`mupif.ExecutionServer.allocateJob`). Takes :attr:`lock`.

        :param ticket: the ticket, or None
        :rtype: bool
        """
        if ticket is None:
            return False
        with self.lock:
            return self.__checkTicket(ticket)

    def __getNumberOfActiveTickets(self):
        """
        Drop expired pre-allocation tickets and return the number of those left.

        Called with :attr:`lock` held (it changes :attr:`tickets`).
        """
        now = time.monotonic()
        for t in [t for t, issued in self.tickets.items() if now-issued >= ModelServer.ticketExpireTimeout]:
            del self.tickets[t]
        return len(self.tickets)

    def _updateActiveJobs(self, stopExpired=False):
        """
        Move the jobs which ended to :attr:`doneJobs`; with *stopExpired*, also stop the jobs over their timeout.

        :param bool stopExpired: terminate (:meth:`terminateJob`) the jobs alive longer than their timeout; only the
            job monitor (:meth:`_childMonitorLoop`) does, the other callers only take note of ended jobs. Stopping
            a job waits for it (SIGTERM, then SIGKILL), without holding :attr:`lock`.
        """
        expired = []
        with self.lock:
            # take note of processes terminated asynchronously
            dead = []
            for jobId, job in self.activeJobs.items():
                if job.proc.poll() is None:
                    continue
                code = job.proc.returncode
                assert code is not None
                log.debug(f'Job {jobId} already finished, exit status {code}.')
                if code != 0:
                    log.error(f'Job {jobId} has non-zero exit status {code}')
                dead.append(jobId)
            for d in dead:
                self.doneJobs[d] = self.activeJobs[d]
                del self.activeJobs[d]

            if stopExpired:
                for jobId, job in self.activeJobs.items():
                    alive = time.time()-job.starttime
                    if alive > job.timeout > 0:
                        log.error(f'Job {jobId}: alive for {alive:.0f} s, more than its timeout {job.timeout} s: terminating.')
                        expired.append(jobId)
        # outside the lock: terminateJob takes it. (The job used to be sent SIGTERM here, at every check, and was
        # never killed if it ignored it; it kept its slot and its nameserver entry.)
        for jobId in expired:
            self.terminateJob(jobId)

    def _childMonitorLoop(self):
        """
        Every second, take note of jobs that ended and terminate those over their timeout (:meth:`_updateActiveJobs`),
        until :attr:`_monitorStop` is set by :meth:`terminate`.

        (It used to be stopped by ``__del__``, which was never called: the thread itself refers to the server. Every
        server ever created kept its monitor thread.)
        """
        while not self._monitorStop.wait(1):
            try:
                self._updateActiveJobs(stopExpired=True)
            except Exception:
                log.exception('Checking the jobs failed')

    @Pyro5.api.expose
    def getNumberOfFreeJobs(self):
        """Return the number of jobs which can be allocated now: free slots minus valid pre-allocation tickets."""
        with self.lock:
            return self.maxJobs - self._busySlots() - self.__getNumberOfActiveTickets()

    @Pyro5.api.expose
    def preAllocate(self, requirements=None):
        """
            Allows to pre-allocate(reserve) the resource. 
            Returns ticket id (as promise) to finally allocate resource. 
            The requirements is an optional job-man specific dictionary with 
            additional parameters (such as number of cpus, etc). 
            The returned ticket is valid only for fixed time period (suggest 10[s]), then should expire.
            Thread safe

            The ticket is a string (a UUID) valid for :attr:`ticketExpireTimeout` seconds; pass it
            to :meth:`allocateJob`. Servers whose tickets work over Pyro advertise the nameserver
            tag ``mupif:tickets-v2`` (older ones must not be sent preAllocate remotely: the ticket
            is never recognised nor expired there, and the slot is lost until restart).

            :return: the ticket, or None if there is no free slot
        """
        self._updateActiveJobs()
        with self.lock:
            prealocatedJobs = self.__getNumberOfActiveTickets()
            if (self._busySlots() + prealocatedJobs) >= self.maxJobs:
                return None
            else:
                ticket = str(uuid.uuid4())
                self.tickets[ticket] = time.monotonic()
                return ticket

    @Pyro5.api.expose
    def allocateJob(self, user, *, remoteLogUri=None, ticket=None):
        """
        Allocates a new job.

        See :func:`JobManager.allocateJob`

        Modified to accept optional ticket for preallocated resource.
        Thread safe

        :except: unable to start a thread, no more resources

        """
        return self._allocateJob(user, remoteLogUri=remoteLogUri, ticket=ticket, spec=self._jobSpec())

    def _jobSpec(self) -> 'ModelServer.JobSpec':
        """
        Return what the next job runs and how it is started: the served class with :attr:`launcher`.

        Subclasses serving more models choose the model per job and call :meth:`_allocateJob` with
        a spec of their own.
        """
        return ModelServer.JobSpec(appClass=self.applicationClass, launcher=self.launcher)

    def _allocateJob(self, user, *, remoteLogUri=None, ticket=None, spec: 'ModelServer.JobSpec'):
        """
        Allocate a job running *spec*; the implementation of :meth:`allocateJob`.

        The launcher of the spec is prepared (:meth:`~mupif.launcher.Launcher.prepare`) before a
        job slot is taken and before the server starts waiting for the job (``jobStartTimeout``).

        :param spec: model and launcher of the job
        :return: ``(JOBMAN_OK, jobID, port)``
        """
        if (spec.appClass is None) == (spec.entrypoint is None):
            raise ValueError('Exactly one of JobSpec.appClass and JobSpec.entrypoint must be given.')
        launcher = spec.launcher if spec.launcher is not None else self.launcher
        # may take long (an environment being installed): not under the lock, not timed
        launcher.prepare()
        self._updateActiveJobs()
        if not self.acceptingJobs:
            raise RuntimeError('Not accepting any new jobs (soft-terminate has been called already).')
        # the slot is reserved under the lock; the job is started and waited for without it (that takes up to
        # jobStartTimeout, and the lock used to be held all the while: getStatus, preAllocate, terminateJob ...
        # waited too)
        with self.lock:
            log.info('allocateJob...')
            # allocate job if valid ticket given or available resource exist
            ntickets = self.__getNumberOfActiveTickets()
            validTicket = ticket and self.__checkTicket(ticket)
            if not (validTicket or self._busySlots()+ntickets < self.maxJobs):
                log.error(f'ModelServer: no more resources, jobs:{self._busySlots()} + nTickets:{ntickets} >= maxJobs:{self.maxJobs}')
                raise modelserverbase.ModelServerNoResourcesException("ModelServer: no more resources")
            if validTicket:
                del self.tickets[str(ticket)]  # the ticket is used up
            # update job counter
            self.jobCounter = self.jobCounter+1
            # the job registers itself in the nameserver under its jobID, so the ID must be unique
            # among all running model servers: use the registered (instance) name, not the base
            # name shared by all instances of this model server. A random part makes it unique
            # also across restarts of the server, whose counter starts at 1 again: "N@appName" used
            # to name a job of the previous run (its nameserver entry, its work directory)
            jobID = f'{self.jobCounter}-{uuid.uuid4().hex[:8]}@{self.getNSName()}'
            self._startingJobs.add(jobID)
        try:
            job = self._startJob(jobID, user=user, remoteLogUri=remoteLogUri, spec=spec, launcher=launcher)
        except BaseException:
            with self.lock:
                self._startingJobs.discard(jobID)
            raise
        with self.lock:
            self._startingJobs.discard(jobID)
            if self.acceptingJobs:
                self.activeJobs[jobID] = job
        if jobID not in self.activeJobs:
            # terminate() was called meanwhile: the job would not be terminated by it
            self._discardJob(job.proc, jobID)
            raise RuntimeError('Not accepting any new jobs (soft-terminate has been called while the job was starting).')
        log.debug(f'ModelServer: new process {job}')
        log.info('ModelServer:allocateJob: allocated ' + jobID)
        return modelserverbase.JOBMAN_OK, jobID, job.port

    def _busySlots(self):
        """Return the number of slots taken: active jobs, jobs being started and jobs being stopped. Called with :attr:`lock` held."""
        return len(self.activeJobs) + len(self._startingJobs) + len(self._stoppingJobs)

    def _startJob(self, jobID, *, user, remoteLogUri, spec, launcher) -> 'ModelServer.ActiveJob':
        """
        Start the job *jobID*, wait until it reports its URI, and return its record; called without :attr:`lock`.

        A job which fails to start is killed and removed from the nameserver (:meth:`_discardJob`) and the error
        raised.

        :param jobID: the job ID (its slot reserved in :attr:`_startingJobs`)
        :param user: who allocates it
        :param remoteLogUri: where the job logs (or None)
        :param spec: model of the job
        :param launcher: launcher of the job (prepared)
        :rtype: ModelServer.ActiveJob
        """
        log.debug('trying to allocate '+jobID)
        try:
            # a new directory for every job: an existing one (of an earlier job) is an error, its files are not
            # mixed into this job's (an existing directory used to be reused, without the include files)
            targetWorkDir = self.getJobWorkDir(jobID)
            os.makedirs(targetWorkDir)
            log.info('created job workdir %s', targetWorkDir)
            for incF in self.includeFiles or []:
                path_source = os.path.join(os.getcwd(), str(incF))
                # the file name only: an absolute path in includeFiles used to be "copied" onto itself
                path_dest = os.path.join(targetWorkDir, os.path.basename(str(incF)))
                shutil.copy(path_source, path_dest)
        except Exception as e:
            log.exception(e)
            raise
        # the job process, once spawned: killed again if the allocation fails (see _discardJob)
        proc = None
        try:
            args = ModelServer.SpawnedProcessArgs(
                uriFileName=targetWorkDir+'/_mupif_uri',
                nsUri=str(self.ns._pyroUri),
                jobID=jobID,
                cwd=targetWorkDir,
                appName=self.applicationName,
                # the job imports the class by its name (as unpickling a class did before)
                entrypoint=spec.entrypoint if spec.entrypoint is not None else classEntrypoint(spec.appClass),
            )
            argsFileName = os.path.join(targetWorkDir, ModelServer.SpawnedProcessArgs.fileName)
            args.toFile(argsFileName)
            jobLogName = targetWorkDir+'/_mupif_job.log'
            log.info(f'Logging into {jobLogName} (+ {remoteLogUri} remotely)')
            base = dict(os.environ)
            # this will redirect logs the moment mupif is imported on the remote side
            if remoteLogUri:
                base['MUPIF_LOG_PYRO'] = remoteLogUri
            # INFO unless the server's environment says otherwise (DEBUG used to be forced: every Pyro message of
            # the model was logged, and sent to the workflow)
            base.setdefault('MUPIF_LOG_LEVEL', 'INFO')
            base['MUPIF_LOG_PROCESSNAME'] = f'{jobID}'
            # the job talks to the nameserver and to the workflow as the server does: with the server's Pyro TLS
            # configuration (also when it was set by configureTLS rather than by MUPIF_SSL_*), or without TLS
            base = {k: v for k, v in base.items() if k not in pyroutil.TLS_ENV}
            base.update(pyroutil.tlsEnvironment())
            # the launcher chooses the interpreter and its environment (the server's own one by
            # default, see mupif.launcher.LocalPythonLauncher, which also puts the server's
            # sys.path to PYTHONPATH so that the job can import what the server could). It
            # gets the MUPIF_* variables of the job set above (a container launcher passes
            # them into the container) and the job's work directory (to be made visible there)
            env = launcher.env(base)
            cmd = launcher.command(['-c', 'import mupif; mupif.ModelServer._spawnedProcessPopen()', '-', argsFileName], workDir=targetWorkDir)
            log.debug(f'Starting job {jobID} with launcher {launcher.describe()}')
            # in a session (process group) of its own, so that the processes the job starts (a solver ...) are
            # terminated with it (see _signalJob); they used to be left running
            group = os.name == 'posix'
            # the job writes into the log; the server's descriptor is closed at once (it used to stay open, one per job)
            with open(jobLogName, 'w') as jobLog:
                proc = subprocess.Popen(cmd, stdout=jobLog, stderr=subprocess.STDOUT, env=env, start_new_session=group,
                                        pass_fds=tuple(spec.passFds) if os.name == 'posix' else ())
            proc._mupifGroup = group
            t0 = time.time()
            tMax = self.jobStartTimeout
            while time.time()-t0 < tMax:
                if os.path.exists(args.uriFileName):
                    with open(args.uriFileName, 'r') as f:
                        uri = f.read()
                    os.remove(args.uriFileName)
                    break
                else:
                    time.sleep(.1)
            else:
                # the job's output, in whatever encoding: must not fail the error report
                with open(jobLogName, 'r', encoding='utf-8', errors='replace') as f:
                    jobLogText = f.read()
                log.error('This is the subprocess log file contents: \n'+jobLogText)
                raise RuntimeError(f'Timeout waiting {tMax}s for URI from spawned process'+(f' (process died meanwhile with exit status {proc.returncode})' if proc.poll() else '')+'. The process log inline follows:\n'+jobLogText)

            log.info('Received URI: %s' % uri)
            jobPort = int(uri.split(':')[-1])
            log.info(f'Job runs on port {jobPort}')

            # get model metadta remotely; a model which does not answer is not waited for for ever
            with Pyro5.api.Proxy(uri) as model:
                model._pyroTimeout = self.jobStartTimeout
                # Timeout, or the deprecated Execution.Timeout (see mupif.meta.effectiveTimeout)
                timeout = model.getMetadata('Timeout', 0) or 0
                if not timeout > 0:
                    timeout = model.getMetadata('Execution.Timeout', 0) or 0
                    if timeout > 0:
                        log.warning(f'Job {jobID}: the model declares the deprecated Execution.Timeout ({timeout} s); declare Timeout instead.')
        except Exception as e:
            log.exception(e)
            # the job is not handed out nor recorded in activeJobs: nobody would ever
            # terminate it, and it would keep running (and keep its nameserver entry)
            self._discardJob(proc, jobID)
            raise

        return ModelServer.ActiveJob(proc=proc, starttime=timeTime.time(), timeout=timeout, user=user, uri=uri, port=jobPort, jobLogName=jobLogName, remoteLogUri=remoteLogUri)

    def _discardJob(self, proc, jobID):
        """
        Kill a job whose allocation failed, and remove its nameserver entry; never raises.

        allocateJob used to leave such a job running: e.g. a job which registered itself only after
        allocateJob had stopped waiting for it (jobStartTimeout) ran on, unknown to the server,
        with its nameserver entry, until killed by hand.

        :param proc: the job process (None if it was not spawned)
        :param jobID: the job's ID (its nameserver name)
        """
        self._stopProcess(proc, jobID)
        self._removeJobFromNameserver(jobID)

    def _removeJobFromNameserver(self, jobID):
        """
        Remove the nameserver entry of the job *jobID*; never raises (a failure, e.g. the nameserver is down, is
        logged).

        Job IDs are unique to this server instance (``N-<random>@<registered name>``), so the entry is the job's.
        A proxy of its own is used: this is called from the job monitor and from Pyro worker threads, and claiming
        :attr:`ns` (shared with whoever created the server) took it away from its owner's thread.
        """
        try:
            uri = getattr(self.ns, '_pyroUri', None)
            if uri is None:
                self.ns._pyroClaimOwnership()
                self.ns.remove(jobID)
                return
            with Pyro5.api.Proxy(uri) as ns:
                ns._pyroTimeout = self.ns._pyroTimeout
                ns.remove(jobID)
        except Exception:
            log.exception(f'Could not remove {jobID} from the nameserver')

    @staticmethod
    def _signalJob(proc, sig):
        """
        Send *sig* to a job: to its whole process group if it has one of its own (POSIX, see :meth:`_startJob`),
        else to its process (if it still runs).

        :param subprocess.Popen proc: the job process
        :param sig: ``signal.SIGTERM`` or ``signal.SIGKILL``
        """
        if getattr(proc, '_mupifGroup', False):
            try:
                os.killpg(proc.pid, sig)
            except ProcessLookupError:
                pass  # nothing of the group is left
        elif proc.poll() is None:
            proc.kill() if sig == getattr(signal, 'SIGKILL', None) else proc.terminate()

    @staticmethod
    def _stopProcess(proc, jobID, grace=2.):
        """
        Stop a job process: SIGTERM, then SIGKILL if it still runs after *grace* seconds; never raises.

        A job with a process group of its own is signalled as a group (:meth:`_signalJob`), and whatever is left of
        the group when the job process has ended (processes it started) is killed.

        :param proc: the job process (:class:`subprocess.Popen` or :class:`multiprocessing.Process`);
                     None or an ended process: nothing is done
        :param str jobID: the job's ID, for the log
        :param float grace: seconds to wait after each signal
        """
        if proc is None:
            return
        try:
            if isinstance(proc, multiprocessing.Process):
                if not proc.is_alive():
                    return
                proc.terminate()
                proc.join(grace)
                if proc.is_alive():
                    log.warning(f'{jobID} still running {grace} s after SIGTERM, killing it.')
                    proc.kill()
                    proc.join(grace)
                if proc.is_alive():
                    log.error(f'{jobID} (pid {proc.pid}) did not end after SIGKILL')
                return
            group = getattr(proc, '_mupifGroup', False)
            if proc.poll() is not None and not group:
                return
            ModelServer._signalJob(proc, signal.SIGTERM)
            try:
                proc.wait(grace)
            except subprocess.TimeoutExpired:
                log.warning(f'{jobID} still running {grace} s after SIGTERM, killing it.')
                ModelServer._signalJob(proc, getattr(signal, 'SIGKILL', signal.SIGTERM))
                try:
                    proc.wait(grace)
                except subprocess.TimeoutExpired:
                    log.error(f'{jobID} (pid {proc.pid}) did not end after SIGKILL')
            if group:
                # the rest of the group: processes started by the job which outlived it
                ModelServer._signalJob(proc, signal.SIGKILL)
        except Exception:
            log.exception(f'Stopping the process of {jobID} failed')

    @Pyro5.api.expose
    def terminateJob(self, jobID, user=None):
        """
        Terminate an active job of this server and free its slot.

        Only jobs in :attr:`activeJobs` are acted on; any other job ID changes nothing. (The job ID used
        to be removed from the nameserver first, whatever it was, so any peer could delete any
        nameserver entry.) The process is stopped first and the slot freed; the job's nameserver entry is
        removed afterwards, and a failure there (e.g. the nameserver is down) is only logged.

        The job leaves :attr:`activeJobs` at once; while its process is stopped (up to twice the grace of
        :meth:`_stopProcess`) it is in :attr:`_stoppingJobs`, keeping its slot, and :attr:`lock` is not held, so
        the server keeps answering.

        :param str jobID: the job's ID, as returned by :meth:`allocateJob`
        :param str user: who asks, in the form given to :meth:`allocateJob` (``user@host``); if it is not
                         the user the job was allocated for, a warning is logged. This is not
                         authentication (Pyro has none): it leaves a trace and catches mistakes.
        :return: :data:`~mupif.modelserverbase.JOBMAN_OK` if the job was terminated,
                 :data:`~mupif.modelserverbase.JOBMAN_ERR` if there is no such active job
        :rtype: int
        """
        with self.lock:
            job = self.activeJobs.pop(jobID, None)
            if job is None:
                log.warning(f'terminateJob: {jobID!r} is not an active job of this server; nothing done.')
                return modelserverbase.JOBMAN_ERR
            if user is not None and user != job.user:
                log.warning(f'terminateJob: job {jobID} of {job.user!r} terminated by {user!r}.')
            self._stoppingJobs[jobID] = job
        try:
            self._stopProcess(job.proc, jobID)
        finally:
            with self.lock:
                del self._stoppingJobs[jobID]
                self.doneJobs[jobID] = job
        log.debug(f'ModelServer:terminateJob: job {jobID} terminated')
        self._removeJobFromNameserver(jobID)
        return modelserverbase.JOBMAN_OK

    def terminateAllJobs(self):
        """
        Terminates all registered jobs, frees the associated recources.
        """
        for key in self.activeJobs.copy():
            try:
                self.terminateJob(key)
            except Exception as e:
                log.debug("Can not terminate job %s" % key)

    def terminate(self, force=False):
        """
        Terminates job manager itself: its jobs (with *force*), its job monitor, its nameserver entry, its daemon (if
        exclusive).

        :param bool force: terminate the active jobs; without it, a server with active jobs is not terminated (it
            only stops accepting jobs) and RuntimeError is raised
        """
        self._updateActiveJobs()
        self.acceptingJobs = False
        log.info('No more jobs will be accepted.')
        if not force and self.activeJobs:
            raise RuntimeError(f'There are {len(self.activeJobs)} active jobs; call terminate(force=True) to kill them.')
        self._monitorStop.set()
        nsName = self.getNSName()
        # stop watching the registration first, or it would register the server again
        if getattr(self, '_nsWatchStop', None) is not None:
            self._nsWatchStop.set()
        try:
            self.terminateAllJobs()
            self.ns._pyroClaimOwnership()
            # remove the entry of this instance only: another instance of the same model server
            # may have taken over the name meanwhile (see pyroutil.removeOwnRegistration)
            pyroutil.removeOwnRegistration(self.ns, nsName, self.pyroURI)
            log.debug("Removing job manager %s from a nameServer %s" % (nsName, self.ns))
        except Exception as e:
            log.exception(f"Can not remove job manager {nsName} from nameserver {self.ns}")
        if self.pyroDaemon:
            try:
                self.pyroDaemon.unregister(self)
            except Exception:
                pass
            if self.exclusiveDaemon:
                log.info("ModelServer:terminate Shutting down daemon %s" % self.pyroDaemon)
                try:
                    self.pyroDaemon.shutdown()
                except Exception:
                    pass
            self.pyroDaemon = None
        else:
            log.warning('Not terminating daemon since none assigned.')

    @Pyro5.api.expose
    def getApplicationSignature(self):
        """
        See :func:`ModelServer.getApplicationSignature`
        """
        return 'Mupif.JobManager.ModelServer'


    @Pyro5.api.expose
    def getStatus(self) -> List[ModelServerStatus.JobStatus]:
        self._updateActiveJobs()
        tnow = timeTime.time()
        with self.lock:
            return [ModelServerStatus.JobStatus(key=key,running=tnow-job.starttime,user=job.user,uri=job.uri,remoteLogUri=job.remoteLogUri) for key,job in self.activeJobs.items()]

    @Pyro5.api.expose
    def getStatusExtended(self) -> ModelServerStatus:
        return ModelServerStatus(currJobs=self.getStatus(), totalJobs=self.jobCounter, maxJobs=self.maxJobs)

    @Pyro5.api.expose
    def getModelMetadata(self):
        return self.modelMetadata

    def _jobFile(self, jobID, filename):
        """
        Return the path of the file *filename* in the work directory of the job *jobID*.

        The file APIs (:meth:`uploadFile`, :meth:`getPyroFile`) are called remotely, by anyone who reaches
        the server: the path must never leave the job's directory. *filename* is a plain file name (no
        directory part, not ``.`` or ``..``), and its real path (symbolic links resolved) must be in the
        real path of the job directory.

        :param str jobID: an active or finished job of this server
        :param str filename: the file name
        :return: the real path of the file (it need not exist)
        :rtype: str
        :raises ValueError: an unknown job, or a file name which is not a plain name in the job directory
        """
        with self.lock:
            known = jobID in self.activeJobs or jobID in self.doneJobs
        if not known:
            raise ValueError(f'{jobID!r} is not a job of this server.')
        seps = {'/', os.sep} | ({os.altsep} if os.altsep else set())
        if not isinstance(filename, str) or filename in ('', '.', '..') or '\0' in filename or any(s in filename for s in seps):
            raise ValueError(f'Invalid file name {filename!r}: a plain file name in the job directory is required.')
        jobDir = os.path.realpath(self.getJobWorkDir(jobID))
        path = os.path.realpath(os.path.join(jobDir, filename))
        if os.path.commonpath([jobDir, path]) != jobDir:
            raise ValueError(f'Invalid file name {filename!r}: it leads out of the job directory.')
        return path

    def _servePyroFile(self, pf):
        """Register *pf* with the server's daemon and return it (sent to the caller as a proxy); :meth:`PyroFile.close` unregisters it."""
        self.pyroDaemon.register(pf)
        return pf

    @Pyro5.api.expose
    def uploadFile(self, jobID, filename, pyroFile):
        """
        Copy the caller's file *pyroFile* to *filename* in the work directory of the job *jobID*.

        See :meth:`~mupif.modelserverbase.ModelServerBase.uploadFile`. (This used to fail: it referred to
        an attribute which does not exist, and copied in the opposite direction.)

        :param str jobID: an active or finished job of this server
        :param str filename: plain file name (see :meth:`_jobFile`)
        :param pyroFile: proxy of a :class:`~mupif.pyrofile.PyroFile` opened for reading, served by the caller
        :raises ValueError: see :meth:`_jobFile`
        """
        path = self._jobFile(jobID, filename)
        log.info(f'ModelServer:uploadFile {path}')
        PyroFile.copy(pyroFile, path)

    @Pyro5.api.expose
    def getLogFile(self, jobID):
        """
        Return the log file of the job *jobID* (its standard output and error), opened for reading.

        :param str jobID: an active or finished job of this server (it used to work for finished jobs only)
        :return: the file, served by the server's daemon until closed
        :rtype: PyroFile
        :raises ValueError: an unknown job
        """
        with self.lock:
            job = self.activeJobs.get(jobID) or self.doneJobs.get(jobID)
        if job is None:
            raise ValueError(f'{jobID!r} is not a job of this server.')
        return self._servePyroFile(PyroFile(filename=job.jobLogName, mode='rb'))

    @Pyro5.api.expose
    def getPyroFile(self, jobID, filename, mode='rb', buffSize=2**20):
        """
        Open *filename* in the work directory of the job *jobID*, for reading or writing.

        See :meth:`~mupif.modelserverbase.ModelServerBase.getPyroFile`.

        :param str jobID: an active or finished job of this server
        :param str filename: plain file name (see :meth:`_jobFile`)
        :param str mode: ``'rb'`` or ``'wb'`` (``'r'`` and ``'w'``, accepted before, mean the same)
        :param int buffSize: bytes read per chunk (see :meth:`PyroFile.setBufSize` for the limit)
        :return: the file, served by the server's daemon until closed
        :rtype: PyroFile
        :raises ValueError: see :meth:`_jobFile`; another mode
        """
        mode = {'r': 'rb', 'w': 'wb'}.get(mode, mode)
        if mode not in ('rb', 'wb'):
            raise ValueError(f"mode must be 'rb' or 'wb' (not {mode!r}).")
        path = self._jobFile(jobID, filename)
        log.info(f'ModelServer:getPyroFile {path} ({mode})')
        return self._servePyroFile(PyroFile(filename=path, mode=mode, bufSize=buffSize))

class SimpleJobManager(ModelServer):
    def __init__(self, *args, **kwargs):
        warnings.warn("SimpleJobManager class was renamed to ModelServer — update your code.",DeprecationWarning)
        super().__init__(*args, **kwargs)
