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

import logging
import os
import re
import Pyro5.api
import tempfile
import warnings
from typing import List,Optional
from . import pyroutil
from .baredata import BareData
log = logging.getLogger()

# error codes
JOBMAN_OK = 1
JOBMAN_NO_RESOURCES = 2
JOBMAN_ERR = 99

#
# TODO:
#  - locking for thread safe operation lock.acquire()
#    try:
#       ... access shared resource
#    finally:
#       lock.release() # release lock, no matter what
#
#  - how to kill the locked threads > this is an issue


@Pyro5.api.expose
class ModelServerException(Exception):
    """
    This class serves as a base class for exceptions thrown by the job manager.
    """
    pass


@Pyro5.api.expose
class ModelServerNoResourcesException(ModelServerException):
    """
    This class is thrown when there are no more available resources.
    """
    pass


@Pyro5.api.expose
class ModelServerCannotRunException(ModelServerException):
    """
    The server cannot run the requested model at all (unlike :class:`ModelServerNoResourcesException`,
    trying again later does not help).

    Raised by execution servers (:mod:`mupif.executionserver`) when the model is not in their
    registry, needs a runtime or host capability the server does not have, or its package cannot be
    prepared there. Clients try another server (see :mod:`mupif.modelplacement`).
    """
    pass




def _registerExceptionWithPyro(c):
    """
    Let Pyro transfer exception class *c* from a model server to its client.

    Pyro only recreates its own and builtin exceptions on the client; other classes need a
    converter each way. The converter to a dict used to be given as a dict (not a function), so
    serializing the exception failed on the server ("Error serializing exception: 'dict' object is
    not callable") and the client got a generic PyroError which only named the class in its message.
    Clients of older mupif versions, whose converter from the dict is the class itself, get an
    instance of the right class too (with unusual arguments).
    """
    name = c.__module__+'.'+c.__name__

    def toDict(e):
        # _pyroTraceback (the remote traceback) is among the attributes, as in Pyro's own conversion
        return {'__class__': name, '__exception__': True, 'args': list(e.args), 'attributes': dict(vars(e))}

    def fromDict(classname, d):
        e = c(*d.get('args', ()))
        for k, v in (d.get('attributes') or {}).items():
            setattr(e, k, v)
        return e
    Pyro5.api.register_class_to_dict(c, toDict)
    Pyro5.api.register_dict_to_class(name, fromDict)


_registerExceptionWithPyro(ModelServerNoResourcesException)
# (it was not registered: it arrived as "unsupported serialized class", without the reason the server gave)
_registerExceptionWithPyro(ModelServerCannotRunException)





class ModelServerStatus(BareData):
    class JobStatus(BareData):
        key: str
        running: float
        user: str
        uri: str
        remoteLogUri: str|None
        tail: List[str]=[]
    currJobs: List[JobStatus]
    totalJobs: int
    maxJobs: int


class ModelServerBase(object):
    """
    An abstract (base) class representing a job manager. The purpose of the job manager is the following:

    * To allocate and register the new instance of application (called job)
    * To query the status of job
    * To cancel the given job
    * To register its interface to pyro name server

    Only the methods marked with ``@Pyro5.api.expose`` can be called over Pyro, where anyone who
    reaches the server can call them (Pyro has no authentication). Methods for the process that runs
    the server (:meth:`registerPyro`, :meth:`terminate`, :meth:`getJobWorkDir`, ...) are not exposed.
    Pyro looks for the mark on the method that is actually called: a subclass that overrides an
    exposed method has to mark its own method again.

    .. automethod:: __init__
    """
    def __init__(self, *, appName, workDir=None, maxJobs=1, instance=None):
        """
        Constructor. Initializes the receiver.

        :param str appName: Name of receiver (used also by NS); the base name, shared by all instances of this model server
        :param str workDir: Absolute path for storing data, if necessary (if None, temporary directory will be created)
        :param int maxJobs: Maximum number of jobs to run simultaneously
        :param str instance: Optional id of this instance, when several instances of the model server run at once
            (default: the environment variable ``MUPIF_MODELSERVER_INSTANCE``); the server then registers as
            ``<appName>~<instance>``, see :func:`mupif.pyroutil.modelServerNSName`. Letters, digits, ``.``, ``_`` and ``-`` only.
        """
        self.applicationName = appName
        #: id of this instance (None: not given; see modelServerNSName)
        self.instance = instance or os.environ.get('MUPIF_MODELSERVER_INSTANCE') or None
        if self.instance is not None and not re.fullmatch(r'[A-Za-z0-9._-]+', self.instance):
            # the id becomes part of the nameserver name, job IDs ("N@name") and job directory names
            raise ValueError(f'Invalid model server instance id {self.instance!r}: use letters, digits, ".", "_" and "-" only.')
        self.maxJobs = maxJobs
        self.activeJobs = {}  # dictionary of active jobs
        self.doneJobs = {}  # dictionary of done jobs (for retrieving log files, for example)
        if workDir is None:
            self.workDirTemp = tempfile.TemporaryDirectory(prefix='mupif-')
            self.workDir = self.workDirTemp.name
        else:
            self.workDir = workDir

        # XXX: this is the same as in Model.registerPyro
        # there should be a common base for things exposed over Pyro
        self.pyroDaemon = None
        self.pyroNS = None
        self.pyroURI = None
        self.appName = None
        self.exclusiveDaemon = None

    @Pyro5.api.expose
    def getNumberOfFreeJobs(self):
        """
        Returns number of free jobs to be allocated.
        """

    @Pyro5.api.expose
    def preAllocate(self, requirements=None):
        """
            Allows to pre-allocate(reserve) the resource. 
            Returns ticket id (as promise) to finally allocate resource. 
            The requirements is an optional job-man specific dictionary with 
            additional parameters (such as number of cpus, etc). 
            The returned ticket is valid only for fixed time period), then should expire.
        """
        return False

    @Pyro5.api.expose
    def allocateJob(self, user, ticket=None):
        """
        Allocates a new job.

        :param str user: user name
        :param ticket: ticket for preallocated resource, defaults to None

        :return: tuple (error code, None). errCode = (JOBMAN_OK, JOBMAN_ERR, JOBMAN_NO_RESOURCES). JOBMAN_OK indicates sucessfull allocation and JobID contains the PYRO name, under which the new instance is registered (composed of application name and a job number (allocated by jobmanager), ie, Miccress23). JOBMAN_ERR indicates an internal error, JOBMAN_NO_RESOURCES means that job manager is not able to allocate new instance of application (no more recources available)
        :rtype: tuple
        :except: JobManException when allocation of new job failed
        """
        log.debug('JobManager:allocateJob is abstract')
        return JOBMAN_ERR, None

    @Pyro5.api.expose
    def terminateJob(self, jobID, user=None):
        """
        Terminates the given job, frees the associated recources.

        :param str jobID: jobID
        :param str user: who asks (``user@host``), for the log of the server
        :return: JOBMAN_OK indicates sucessfull termination, JOBMAN_ERR means internal error
        :rtype: int
        """
    def terminate(self):
        """
        Terminates job manager itself.
        """

    def getJobStatus(self, jobID):
        """
        Returns the status of the job.

        :param str jobID: jobID
        """
    @Pyro5.api.expose
    def getStatus(self) -> List[ModelServerStatus.JobStatus]: return []

    @Pyro5.api.expose
    def getNSName(self):
        """
        Return the name under which this model server is registered in the nameserver.

        It is the base name (:meth:`getName`) unless the server was registered under another name:
        several instances of the same model server may run at once, and each needs its own
        nameserver entry (see :func:`mupif.pyroutil.runModelServer`, which chooses the name and
        passes it to :meth:`registerPyro`). The name is unique among the registered servers, so it
        also identifies this instance in job IDs and when the server removes itself from the
        nameserver. Before registration, the base name is returned.
        """
        # self.appName is set by registerPyro to the name actually registered in the nameserver
        return self.appName or self.getName()

    @Pyro5.api.expose
    def getName(self):
        """
        Return the base name of the model server: the name given at construction (``appName``).

        All instances of one model server share the base name; workflows refer to it in the
        ``Jobmanager`` field of their model metadata. See :meth:`getNSName` for the registered name.
        """
        return self.applicationName

    # implemented in SimpleJobManager
    @Pyro5.api.expose
    def getModelMetadata(self): pass

    @Pyro5.api.expose
    def uploadFile(self, jobID, filename, pyroFile):
        """
        Uploads the given file to application server, files are uploaded to dedicated jobID directory

        :param str jobID: jobID
        :param str filename: target file name: a plain name, without a directory (the file is always in the
            job's work directory)
        :param PyroFile pyroFile: source pyroFile, opened for reading by the caller (and served by the caller's daemon)
        """

    @Pyro5.api.expose
    def getPyroFile(self, jobID, filename, mode='rb', buffSize=2**20):
        """
        Returns the (remote) PyroFile representation of given file.
        To create local copy of file represented by PyroFile, use :meth:`PyroFile.copy`.

        :param str jobID: job identifier (jobID)
        :param str filename: source file name (on remote server). Only a plain file name, not a path: the
            directory is the job's work directory. Other names are refused.
        :param str mode: ``'rb'`` (read) or ``'wb'`` (write)
        :param int buffSize:
        :return: PyroFile representation of given file
        :rtype: PyroFile
        """

    def registerPyro(self, *, daemon, ns, uri, appName, exclusiveDaemon=False, externalDaemon=None):
        """
        Possibility to register the Pyro daemon and nameserver.

        :param Pyro5.api.Daemon daemon: Optional pyro daemon
        :param Pyro4.naming.Nameserver ns: Optional nameserver
        :param string uri: Optional URI of receiver
        :param string appName:
        :param bool exclusiveDaemon: Optional parameter when damon was allocated externally.
        """
        if externalDaemon is not None:
            import warnings
            warnings.warn('externalDaemon is deprecated, use exclusiveDaemon (with opposite meaning) instead', DeprecationWarning)
            exclusiveDaemon = not externalDaemon
        # XXX: this is the same as in Model.registerPyro
        # there should be a common base for things exposed over Pyro
        self.pyroDaemon = daemon
        self.pyroNS = ns
        self.pyroURI = uri
        self.appName = appName
        self.exclusiveDaemon = exclusiveDaemon

    def getJobWorkDir(self, jobID):
        """
        Returns working directory of a job with given ID.

        :param str jobID:
        :return: job working directory
        :rtype: str
        """
        return self.workDir + os.path.sep + jobID


# @deprecated.deprecated
class RemoteModelServer (object):
    """
    Remote jobManager instances are normally represented by auto generated pyro proxy.
    However, when ssh tunneled connection is established to connect to remote job manager, 
    its instance must be properly terminated.
    This class is a decorator around pyro proxy object represeting jobManager storing the
    reference to the ssh tunnel established.
    Note in case of VPN or direct (plain) connection, the plain Pyro proxy should be used.

    The attribute could not be injected into remote instance (using proxy) as the termination 
    has to be done from local computer, where the ssh tunnel has been created. 
    Also different connections (proxies) to the same jobManager can exist.
    """
    def __init__(self, decoratee):
        self._decoratee = decoratee
        
    def __del__(self):
        self.terminate()
    
    @Pyro5.api.oneway  # in case call returns much later than daemon.shutdown
    def terminate(self):
        """
        Terminates the application. Terminates the allocated job at jobManager
        """
        if self._decoratee is not None:
            # self._decoratee.terminate() #so far, leave the jobManager registered on nameserver
            self._decoratee = None

    def __getattr__(self, name):
        """ 
        Catch all attribute access and pass it to self._decoratee, see python data model, __getattar__ method
        """
        return getattr(self._decoratee, name)


class JobManager(ModelServerBase):
    def __init__(self, *args, **kwargs):
        warnings.warn("JobManager class was renamed to ModelServerBase — update your code.",DeprecationWarning)
        super().__init__(*args, **kwargs)
class RemoteJobManager(RemoteModelServer):
    def __init__(self, *args, **kwargs):
        warnings.warn("RemoteJobManager class was renamed to RemoteModelServer — update your code.",DeprecationWarning)
        super().__init__(*args, **kwargs)

class JobManException(ModelServerException):
    def __init__(self, *args, **kwargs):
        warnings.warn("JobManException class was renamed to ModelServerException — update your code.",DeprecationWarning)
        super().__init__(*args, **kwargs)
class JobManNoResourcesException(ModelServerNoResourcesException):
    def __init__(self, *args, **kwargs):
        warnings.warn("JobManNoResourcesException class was renamed to ModelServerNoResourcesException — update your code.",DeprecationWarning)
        super().__init__(*args, **kwargs)
