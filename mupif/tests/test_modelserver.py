import sys, os.path
#sys.path.append('../..')
thisDir=os.path.dirname(os.path.abspath(__file__))
sys.path+=[thisDir+'/..',thisDir+'../..']


from mupif.tests import testApp

import unittest
import time
import signal
import mupif
import mupif as mp
import mupif.tests.testApp as testApp
import multiprocessing
import subprocess
import importlib

import Pyro5

import pytest

Pyro5.config.SERIALIZER = "serpent"
# Pyro5.config.PICKLE_PROTOCOL_VERSION = 2  # to work with python 2.x and 3.x
# Pyro5.config.SERIALIZERS_ACCEPTED = {'serpent'}
Pyro5.config.SERVERTYPE = "multiplex"

import logging
log=logging.getLogger()

@Pyro5.api.expose
class StdOutErrModel(mp.Model):
    def __init__(self,metadata=None):
        super().__init__()
        self.updateMetadata(metadata)
    def solveStep(self,*args,**kw):
        import sys
        sys.stdout.write('THIS-IS-STDOUT\n')
        sys.stdout.flush()
        sys.stderr.write('THIS-IS-STDERR\n')
        sys.stderr.flush()

@Pyro5.api.expose
class TimeoutModel(mp.Model):
    def __init__(self,metadata=None):
        super().__init__()
        self.updateMetadata({'Timeout':1})
    def solveStep(self,*args,**kw):
        import time
        time.sleep(10)

@Pyro5.api.expose
class ExecutionTimeoutModel(mp.Model):
    'A model declaring its timeout (1 s) only as the deprecated Execution.Timeout.'
    def __init__(self,metadata=None):
        super().__init__()
        self.updateMetadata({'Execution':{'Timeout':1}})

@Pyro5.api.expose
class StubbornTimeoutModel(mp.Model):
    'A model with a 1 s timeout whose job ignores SIGTERM (it blocks the signal); normal in the model server itself.'
    def __init__(self,metadata=None):
        super().__init__()
        self.updateMetadata({'Timeout':1})
        import os, signal
        # blocked in the main thread before any other thread starts: all threads of the job inherit the mask, and a
        # SIGTERM handler installed later does not unblock it
        if os.environ.get('MUPIF_LOG_PROCESSNAME','').endswith('@appStubborn'): signal.pthread_sigmask(signal.SIG_BLOCK,{signal.SIGTERM})

@Pyro5.api.expose
class SlowStartModel(mp.Model):
    'A model whose job takes longer to start than the model server waits for it.'
    def __init__(self,metadata=None):
        super().__init__()
        import time, os
        # quick in the model server's own process (it instantiates the class for its metadata);
        # slow in the job process, which the server tells by the environment of the spawned job
        if os.environ.get('MUPIF_LOG_PROCESSNAME','').endswith('@appSlow'): time.sleep(5)

@Pyro5.api.expose
class SlowJobModel(mp.Model):
    'A model whose job takes 3 s to start (allocateJob waits that long); quick in the model server itself.'
    def __init__(self,metadata=None):
        super().__init__()
        import time, os
        if os.environ.get('MUPIF_LOG_PROCESSNAME','').endswith('@appThreaded'): time.sleep(3)

@Pyro5.api.expose
class HangingMetadataModel(mp.Model):
    'A model whose job does not answer getMetadata("Timeout") for 30 s (the model server asks for it when the job starts).'
    def getMetadata(self,key,*args,**kw):
        import time, os
        if key=='Timeout' and os.environ.get('MUPIF_LOG_PROCESSNAME','').endswith('@appHang'): time.sleep(30)
        return super().getMetadata(key,*args,**kw)

@Pyro5.api.expose
class SpawningModel(mp.Model):
    'A model whose job starts "sleep 1000" (as a solver run by a model), writing its pid to child.pid in the job directory.'
    def __init__(self,metadata=None):
        super().__init__()
        import os, subprocess
        if os.environ.get('MUPIF_LOG_PROCESSNAME','').endswith('@appSpawn'):
            child=subprocess.Popen(['sleep','1000'])
            open('child.pid','w').write(str(child.pid))

def jobProcesses(server):
    'Running job processes of the model server registered as *server* (told by MUPIF_LOG_PROCESSNAME, the job ID "...@<server>", in their environment: the command line has no job ID).'
    import psutil
    ret=[]
    for p in psutil.process_iter():
        try:
            if p.environ().get('MUPIF_LOG_PROCESSNAME','').endswith('@'+server) and p.status()!=psutil.STATUS_ZOMBIE: ret.append(p)
        except (psutil.AccessDenied,psutil.NoSuchProcess,psutil.ZombieProcess): pass
    return ret

# find free port so that previously hung test does not block us
def availablePort(p0,p1,host='127.0.0.1'):
    import socket
    s=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
    for p in range(p0,p1+1):
        try:
            s.bind((host,p))
            s.close()
            return p
        except OSError: pass
    raise RuntimeError(f'No free port at {host}:{p0}…{p1}')

def waitPort(hostPort,timeout=10,dt=.1):
    '''
    Wait until something accepts connections at *hostPort*, trying every *dt* seconds for *timeout* seconds.

    Each attempt uses a new socket: on Windows, a socket whose connect timed out is still connecting, and connecting
    it again fails ("already connected", WinError 10056) even once the port accepts connections.

    :raises RuntimeError: on timeout
    '''
    import socket,time
    t0=time.time()
    while True:
        try:
            with socket.create_connection(hostPort,timeout=max(dt,1.)):
                return
        except OSError:
            if time.time()-t0>timeout: raise RuntimeError(f'Timeout {timeout} s connecting to {hostPort[0]}:{hostPort[1]}')
            time.sleep(dt)

class ModelServer_TestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        '''
        Start a private nameserver and a model server registered in it.

        Everything started here is torn down by class cleanups, registered right after it is started: unittest
        runs them even when ``setUpClass`` fails half-way (``tearDownClass`` is not run then), so a failed setup
        never leaves the nameserver process behind (it used to keep pytest from exiting).
        '''
        # skip all tests under windows (fails, cause unknown)
        if sys.platform.startswith('win'):
            raise unittest.SkipTest('Would fail under Windows (cause unknown)')

        import tempfile
        cls.tmpdir=tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmpdir.cleanup)
        cls.tmp=cls.tmpdir.name

        nsPort=availablePort(9062,9099)
        # the nameserver listens on 127.0.0.1 only, so it is contacted at 127.0.0.1 too: "localhost" may resolve
        # to ::1 first (and Pyro tries the first address only), which used to make all these tests fail with
        # "connection refused"
        cls.nsloop=multiprocessing.Process(target=Pyro5.nameserver.start_ns_loop,kwargs=dict(host='127.0.0.1',port=nsPort),daemon=True)
        cls.nsloop.start()
        cls.addClassCleanup(cls._stopNameserver)
        waitPort(('127.0.0.1',nsPort))
        log.info("nameserver started")
        cls.ns = mupif.pyroutil.connectNameserver(nshost='127.0.0.1', nsport=nsPort)

        cls.jobMan = mupif.modelserver.ModelServer(
            ns=cls.ns,
            appName="app",
            workDir=cls.tmp,
            appClass=testApp.testApp,
            maxJobs=2
        )
        cls.addClassCleanup(cls.jobMan.terminate)
        # test jobManager
        cls.jobMan.getApplicationSignature()

        cls.daemon=mp.pyroutil.getDaemon(proxy=cls.ns)

    @classmethod
    def _stopNameserver(cls):
        '''Stop the nameserver process started by :meth:`setUpClass`, killing it if it does not end within 5 s.'''
        cls.nsloop.terminate()
        cls.nsloop.join(5)
        if cls.nsloop.is_alive():
            cls.nsloop.kill()
            cls.nsloop.join()


    def tearDown (self):
        self.jobMan.terminateAllJobs()

    def test_getApplicationSignature(self):
        self.assertEqual(self.jobMan.getApplicationSignature(),'Mupif.JobManager.ModelServer')

    def test_getModelMetadata(self):
        self.assertEqual(self.jobMan.getModelMetadata()['ID'],'mupif-tests-testApp')
    
    def test_allocateJob(self):
        self.assertListEqual(self.jobMan.getStatus(), [])
        (retCode, jobId, port) = self.jobMan.allocateJob(user="user", ticket=None)
        self.assertTrue(retCode == mupif.jobmanager.JOBMAN_OK)
    
    def test_getStatus(self):
        self.assertListEqual(self.jobMan.getStatus(), [])
        (retCode, jobId, port) = self.jobMan.allocateJob(user="user", ticket=None)
        retCode2 = self.jobMan.getStatus()
        print(retCode2)
        self.assertTrue(len(retCode2) == 1)
    
    def test_terminateJob(self):
        self.assertListEqual(self.jobMan.getStatus(), [])
        (retCode, jobId, port) = self.jobMan.allocateJob(user="user", ticket=None)
        retCode2 = self.jobMan.getStatus() 
        self.assertTrue(len(retCode2) == 1)
        self.jobMan.terminateJob(jobId)
        retCode2 = self.jobMan.getStatus() 
        self.assertTrue(len(retCode2) == 0)

    def test_terminateJobUnknownLeavesNameserver(self):
        'terminateJob of an ID which is not an active job of the server changes nothing (it used to remove that nameserver entry).'
        cls=self.__class__
        srv=mp.ModelServer(ns=cls.ns,appName='appVictim',workDir=cls.tmp,appClass=testApp.testApp,maxJobs=1)
        uri=cls.daemon.register(srv)
        srv.registerPyro(daemon=cls.daemon,ns=cls.ns,uri=uri,appName='appVictim',exclusiveDaemon=False)
        cls.ns.register('victim','PYRO:victim@127.0.0.1:1')
        try:
            for jobMan in (srv,Pyro5.api.Proxy(uri)):
                for jobID in ('victim','1@appVictim'):
                    self.assertEqual(jobMan.terminateJob(jobID),mp.modelserverbase.JOBMAN_ERR)
                self.assertEqual(str(cls.ns.lookup('victim')),'PYRO:victim@127.0.0.1:1')
        finally:
            cls.ns.remove('victim')
            cls.daemon.unregister(srv)
            srv.terminate(force=True)

    def test_terminateJobNameserverDown(self):
        'With the nameserver unreachable, terminateJob still kills the job and frees its slot.'
        cls=self.__class__
        (retCode,jobId,port)=self.jobMan.allocateJob(user='user@host')
        proc=self.jobMan.activeJobs[jobId].proc
        ns=self.jobMan.ns
        dead=Pyro5.api.Proxy(f'PYRO:Pyro.NameServer@127.0.0.1:{availablePort(9300,9399)}')
        dead._pyroTimeout=2
        self.jobMan.ns=dead
        try:
            with self.assertLogs('mupif.modelserver','ERROR') as logs:
                self.assertEqual(self.jobMan.terminateJob(jobId),mp.modelserverbase.JOBMAN_OK)
        finally:
            self.jobMan.ns=ns
            cls.ns.remove(jobId)
        self.assertIn('Could not remove',logs.output[0])
        self.assertIsNotNone(proc.poll())
        self.assertIn(jobId,self.jobMan.doneJobs)
        self.assertEqual(self.jobMan.getNumberOfFreeJobs(),2)

    def test_terminateJobOtherUser(self):
        'A job terminated by another user than it was allocated for is terminated, with a warning in the log.'
        (retCode,jobId,port)=self.jobMan.allocateJob(user='alice@host')
        with self.assertLogs('mupif.modelserver','WARNING') as logs:
            self.jobMan.terminateJob(jobId,user='bob@host')
        self.assertTrue(any("of 'alice@host' terminated by 'bob@host'" in l for l in logs.output),logs.output)
        self.assertEqual(self.jobMan.getStatus(),[])
        with self.assertNoLogs('mupif.modelserver','WARNING'):
            (retCode,jobId,port)=self.jobMan.allocateJob(user='alice@host')
            self.jobMan.terminateJob(jobId,user='alice@host')

    def test_terminateAllJobs(self):
        self.assertListEqual(self.jobMan.getStatus(), [])
        (retCode, jobId, port) = self.jobMan.allocateJob(user="user", ticket=None)
        self.assertTrue(len(self.jobMan.getStatus()) == 1)
        (retCode2, jobId2, port2) = self.jobMan.allocateJob(user="user", ticket=None)

        self.assertTrue(len(self.jobMan.getStatus()) == 2)
        self.jobMan.terminateAllJobs()
        self.assertTrue(len(self.jobMan.getStatus()) == 0)

    def test_preallocate(self):
        self.assertListEqual(self.jobMan.getStatus(), [])
        ticket = self.jobMan.preAllocate(requirements=None)
        (retCode, jobId, port) = self.jobMan.allocateJob(user="user", ticket=None)
        print ("Retcode "+str(retCode))
        with self.assertRaises(mupif.modelserverbase.ModelServerNoResourcesException):
            self.jobMan.allocateJob(user="user", ticket=None)
        (retCode2, jobId2, port2) = self.jobMan.allocateJob(user="user",ticket=ticket)
        print("Retcode2 "+str(retCode2))

    def test_jobLog(self):
        cls=self.__class__
        jobManOut=mp.ModelServer(ns=cls.ns,appName='appOut',workDir=cls.tmp,appClass=StdOutErrModel,maxJobs=1)
        uri=cls.daemon.register(jobManOut)
        jobManOut.registerPyro(daemon=cls.daemon,ns=cls.ns,uri=uri,appName=jobManOut.appName,exclusiveDaemon=False)
        self.assertEqual(jobManOut.getStatus(),[])
        (retCode,jobId,port)=jobManOut.allocateJob(user='user')
        self.assertEqual(retCode,mp.jobmanager.JOBMAN_OK)
        stat=jobManOut.getStatus()
        self.assertEqual(len(stat),1)
        state=jobManOut.getStatusExtended()
        self.assertEqual(len(state.currJobs),1)
        self.assertEqual(state.totalJobs,1)
        jobId=stat[0].key
        uri=stat[0].uri
        mod=Pyro5.api.Proxy(uri)
        mod.solveStep()
        mod.terminate()
        jobManOut.terminateJob(jobId)
        stat=jobManOut.getStatus() # this will update job statuses internally
        log=jobManOut.getLogFile(jobId)
        log2=f'{cls.tmp}/job.log'
        mp.PyroFile.copy(log,log2)
        dta=open(log2,'r').read()
        self.assertTrue('THIS-IS-STDOUT' in dta)
        self.assertTrue('THIS-IS-STDERR' in dta)

    #: the methods of a model server callable over Pyro
    remoteMethods={'getApplicationSignature','getName','getNSName','getModelMetadata','getStatus','getStatusExtended',
                   'getNumberOfFreeJobs','preAllocate','allocateJob','terminateJob','getLogFile','uploadFile','getPyroFile'}

    def test_remoteMethods(self):
        'Only the listed methods are exposed: registerPyro, terminate, getJobWorkDir, ... are not (the whole class used to be).'
        cls=self.__class__
        srv=mp.ModelServer(ns=cls.ns,appName='appExposed',workDir=cls.tmp,appClass=testApp.testApp,maxJobs=1)
        uri=cls.daemon.register(srv)
        srv.registerPyro(daemon=cls.daemon,ns=cls.ns,uri=uri,appName='appExposed',exclusiveDaemon=False)
        try:
            remote=Pyro5.api.Proxy(uri)
            remote._pyroBind()
            self.assertEqual(remote._pyroMethods,self.remoteMethods)
            for name,args in [('registerPyro',()),('terminate',(True,)),('terminateAllJobs',()),('runServer',()),('getJobWorkDir',('../x',))]:
                with self.assertRaises(AttributeError,msg=name): getattr(remote,name)(*args)
            # the server is untouched
            self.assertEqual(srv.pyroURI,uri)
            self.assertTrue(srv.acceptingJobs)
            self.assertEqual(remote.getApplicationSignature(),'Mupif.JobManager.ModelServer')
            self.assertEqual(remote.getNSName(),'appExposed')
            self.assertEqual(remote.getStatusExtended().maxJobs,1)
        finally:
            cls.daemon.unregister(srv)
            srv.terminate(force=True)

    def test_jobCommandLine(self):
        'A running job has the path of its argument file on the command line, not the arguments themselves.'
        import psutil
        (retCode,jobId,port)=self.jobMan.allocateJob(user='user')
        cmdline=' '.join(psutil.Process(self.jobMan.activeJobs[jobId].proc.pid).cmdline())
        self.assertTrue(cmdline.endswith(os.path.join(self.jobMan.getJobWorkDir(jobId),'_mupif_job_args.json')),cmdline)
        for secret in (str(self.ns._pyroUri),'mupif.tests.testApp'):
            self.assertNotIn(secret,cmdline)
        # read and removed by the job
        self.assertFalse(os.path.exists(os.path.join(self.jobMan.getJobWorkDir(jobId),'_mupif_job_args.json')))
        self.jobMan.terminateJob(jobId)

    def test_threadedServer(self):
        'A model server run by runModelServer answers other requests while allocateJob waits for a job to start.'
        import threading, unittest.mock
        cls=self.__class__
        srv=mp.ModelServer(ns=cls.ns,appName='appThreaded',workDir=cls.tmp,appClass=SlowJobModel,maxJobs=1)
        # SlowJobModel has no Solver metadata, which modelServerTags needs
        with unittest.mock.patch.object(mp.pyroutil,'modelServerTags',lambda jobman:{'type:jobmanager','appThreaded'}):
            uri=mp.pyroutil.runModelServer(ns=cls.ns,jobman=srv)
        try:
            res={}
            th=threading.Thread(target=lambda: res.setdefault('job',Pyro5.api.Proxy(uri).allocateJob('user')))
            th.start()
            time.sleep(0.5)
            t0=time.time()
            self.assertEqual(Pyro5.api.Proxy(uri).getApplicationSignature(),'Mupif.JobManager.ModelServer')
            self.assertLess(time.time()-t0,1)
            self.assertTrue(th.is_alive()) # still allocating
            th.join(20)
            srv.terminateJob(res['job'][1])
        finally:
            srv.terminate(force=True)

    def test_serverDaemonType(self):
        'Model servers get threaded daemons unless MUPIF_PYRO_SERVERTYPE says otherwise; the global Pyro setting is kept.'
        import unittest.mock
        for env,expected in (({},'thread'),({'MUPIF_PYRO_SERVERTYPE':'multiplex'},'multiplex')):
            with unittest.mock.patch.dict(os.environ,env):
                d=mp.pyroutil.getDaemon(exclusive=True,serverType=mp.pyroutil.serverDaemonType())
                try:
                    self.assertEqual(type(d.transportServer).__name__,{'thread':'SocketServer_Threadpool','multiplex':'SocketServer_Multiplex'}[expected])
                finally: d.shutdown()
        self.assertEqual(Pyro5.config.SERVERTYPE,'multiplex')
        with unittest.mock.patch.dict(os.environ,{'MUPIF_PYRO_SERVERTYPE':'forked'}):
            with self.assertRaises(ValueError): mp.pyroutil.serverDaemonType()

    def test_startingJobDoesNotBlockServer(self):
        'While a job is being started, the server answers (the lock used to be held); a job not answering is given up after jobStartTimeout, its slot freed.'
        import threading
        cls=self.__class__
        srv=mp.ModelServer(ns=cls.ns,appName='appHang',workDir=cls.tmp,appClass=HangingMetadataModel,maxJobs=2)
        srv.jobStartTimeout=3
        errors=[]
        def allocate():
            try: srv.allocateJob(user='user')
            except Exception as e: errors.append(e)
        th=threading.Thread(target=allocate)
        th.start()
        try:
            time.sleep(1)
            t0=time.time()
            self.assertEqual(srv.getStatus(),[])
            self.assertEqual(srv.getNumberOfFreeJobs(),1) # the starting job holds its slot
            self.assertLess(time.time()-t0,0.5)
            self.assertEqual(len(jobProcesses('appHang')),1) # the job runs (and is found by its environment)
            th.join(20)
            self.assertFalse(th.is_alive())
            self.assertEqual(len(errors),1) # getMetadata timed out
            self.assertEqual(srv.getNumberOfFreeJobs(),2)
            self.assertEqual(jobProcesses('appHang'),[])
        finally:
            for p in jobProcesses('appHang'): p.kill()
            srv.terminate(force=True)

    def test_restartGetsNewJobsAndDirectories(self):
        'A restarted server (its job counter at 1 again) gives new job IDs and new work directories, with the include files (the directory of the earlier job 1 used to be reused, without them).'
        cls=self.__class__
        work=os.path.join(cls.tmp,'restart')
        os.makedirs(work)
        inc=os.path.join(cls.tmp,'restart-include.txt')
        open(inc,'w').write('included')
        jobIDs=[]
        for run in range(2):
            srv=mp.ModelServer(ns=cls.ns,appName='appRestart',workDir=work,appClass=testApp.testApp,maxJobs=1,includeFiles=[inc])
            try:
                (retCode,jobId,port)=srv.allocateJob(user='user')
                jobIDs.append(jobId)
                d=srv.getJobWorkDir(jobId)
                self.assertTrue(jobId.startswith('1-'))
                self.assertEqual(open(os.path.join(d,'restart-include.txt')).read(),'included')
                self.assertFalse(os.path.exists(os.path.join(d,'stale.txt')))
                open(os.path.join(d,'stale.txt'),'w').write('from run %d'%run)
                srv.terminateJob(jobId)
            finally:
                srv.terminate(force=True)
        self.assertNotEqual(jobIDs[0],jobIDs[1])
        self.assertEqual(sorted(os.listdir(work)),sorted(jobIDs))

    @pytest.mark.skipif(os.name!='posix',reason='process groups are POSIX')
    def test_terminateJobKillsWhatItStarted(self):
        'terminateJob ends the processes the job started too (they used to run on).'
        import psutil
        cls=self.__class__
        srv=mp.ModelServer(ns=cls.ns,appName='appSpawn',workDir=cls.tmp,appClass=SpawningModel,maxJobs=1)
        pid=None
        try:
            (retCode,jobId,port)=srv.allocateJob(user='user')
            pid=int(open(os.path.join(srv.getJobWorkDir(jobId),'child.pid')).read())
            self.assertTrue(psutil.pid_exists(pid))
            srv.terminateJob(jobId)
            gone,alive=psutil.wait_procs([psutil.Process(pid)],timeout=3) if psutil.pid_exists(pid) else ([],[])
            self.assertEqual(alive,[])
        finally:
            if pid and psutil.pid_exists(pid): psutil.Process(pid).kill()
            srv.terminate(force=True)

    def test_noLeaks(self):
        'Allocating jobs does not leak file descriptors (the job log stayed open in the server); terminate ends the job monitor thread (it was never stopped).'
        import psutil, threading
        cls=self.__class__
        srv=mp.ModelServer(ns=cls.ns,appName='appLeak',workDir=cls.tmp,appClass=testApp.testApp,maxJobs=1)
        me=psutil.Process()
        def monitors(): return [t for t in threading.enumerate() if t.name=='job-monitor:appLeak']
        try:
            self.assertEqual(len(monitors()),1)
            fds=[]
            for i in range(12):
                (retCode,jobId,port)=srv.allocateJob(user='user')
                srv.terminateJob(jobId)
                fds.append(me.num_fds())
            # after warming up (Pyro connections ...), the count stays
            self.assertLessEqual(fds[-1],fds[2],fds)
        finally:
            srv.terminate(force=True)
        for t in monitors(): t.join(3)
        self.assertEqual(monitors(),[])

    def test_nameKeptAfterOneMissedProbe(self):
        'A live server which misses one probe keeps its name; one missing TAKEOVER_ATTEMPTS probes in a row loses it.'
        import unittest.mock
        cls=self.__class__
        live=mp.ModelServer(ns=cls.ns,appName='appProbe',workDir=cls.tmp,appClass=testApp.testApp,maxJobs=1)
        uri=cls.daemon.register(live)
        cls.ns.register('appProbe',uri)
        srv=mp.ModelServer(ns=cls.ns,appName='appProbe',workDir=cls.tmp,appClass=testApp.testApp,maxJobs=1)
        real=mp.pyroutil._probe
        try:
            for missed,taken in ((1,False),(mp.pyroutil.TAKEOVER_ATTEMPTS,True)):
                calls=[]
                def probe(u,t):
                    calls.append(u)
                    return len(calls)>missed and real(u,t)
                with unittest.mock.patch.object(mp.pyroutil,'_probe',probe):
                    name=mp.pyroutil.modelServerNSName(cls.ns,srv,aliveTimeout=1)
                self.assertEqual(name=='appProbe',taken,(missed,name))
                cls.ns.register('appProbe',uri) # (taken over: the entry was removed)
        finally:
            cls.ns.remove('appProbe')
            cls.daemon.unregister(live)

    def test_timeout(self):
        cls=self.__class__
        jobManTime=mp.ModelServer(ns=cls.ns,appName='appTimeout',workDir=cls.tmp,appClass=TimeoutModel,maxJobs=1)
        uri=cls.daemon.register(jobManTime)
        jobManTime.registerPyro(daemon=cls.daemon,ns=cls.ns,uri=uri,appName=jobManTime.appName,exclusiveDaemon=False)
        self.assertEqual(jobManTime.getStatus(),[])
        (retCode,jobId,port)=jobManTime.allocateJob(user='user')
        self.assertEqual(retCode,mp.jobmanager.JOBMAN_OK)
        proc=jobManTime.activeJobs[jobId].proc
        # the job is stopped within a second of its timeout (checked every second) and seen as ended at the next
        # check; waiting a fixed 2 s raced with that on slow machines
        deadline=time.time()+15
        while time.time()<deadline and (jobManTime.getStatus() or jobManTime.getNumberOfFreeJobs()!=1): time.sleep(0.1)
        self.assertEqual(jobManTime.getStatus(),[]) # not in active jobs anymore
        self.assertIsNotNone(proc.poll())
        self.assertEqual(jobManTime.getNumberOfFreeJobs(),1)
        jobManTime.terminate()

    def test_executionTimeoutHonoured(self):
        '''
        A model declaring only Execution.Timeout (as the schema used to say) is stopped after it; the model server
        read only the top-level Timeout, so such a model ran for ever.
        '''
        cls=self.__class__
        srv=mp.ModelServer(ns=cls.ns,appName='appExecTimeout',workDir=cls.tmp,appClass=ExecutionTimeoutModel,maxJobs=1)
        uri=cls.daemon.register(srv)
        srv.registerPyro(daemon=cls.daemon,ns=cls.ns,uri=uri,appName=srv.appName,exclusiveDaemon=False)
        retCode,jobId,port=srv.allocateJob(user='user')
        self.assertEqual(srv.activeJobs[jobId].timeout,1)
        proc=srv.activeJobs[jobId].proc
        deadline=time.time()+15
        while time.time()<deadline and (srv.getStatus() or srv.getNumberOfFreeJobs()!=1): time.sleep(0.1)
        self.assertEqual(srv.getStatus(),[])
        self.assertIsNotNone(proc.poll())
        srv.terminate()

    def test_timeoutStopsStubbornJob(self):
        """
        A job over its timeout which ignores SIGTERM is killed, its slot freed and its nameserver entry removed,
        without blocking the server meanwhile. (It used to be sent SIGTERM every second, forever.)
        """
        cls=self.__class__
        srv=mp.ModelServer(ns=cls.ns,appName='appStubborn',workDir=cls.tmp,appClass=StubbornTimeoutModel,maxJobs=1)
        uri=cls.daemon.register(srv)
        srv.registerPyro(daemon=cls.daemon,ns=cls.ns,uri=uri,appName=srv.appName,exclusiveDaemon=False)
        retCode,jobId,port=srv.allocateJob(user='user')
        self.assertEqual(retCode,mp.jobmanager.JOBMAN_OK)
        self.assertIn(jobId,cls.ns.list())
        proc=srv.activeJobs[jobId].proc
        slowest=0.
        deadline=time.time()+15
        while time.time()<deadline and (proc.poll() is None or srv.getNumberOfFreeJobs()!=1):
            t=time.time()
            srv.getStatus()
            slowest=max(slowest,time.time()-t)
            time.sleep(0.1)
        self.assertEqual(proc.returncode,-signal.SIGKILL)
        self.assertEqual(srv.getStatus(),[])
        self.assertEqual(srv.getNumberOfFreeJobs(),1)
        self.assertNotIn(jobId,cls.ns.list())
        # stopping waits for the job (SIGTERM, 2 s, SIGKILL) without holding the server lock
        self.assertLess(slowest,1.)
        srv.terminate()

    def test_preallocateTicketExpires(self):
        'An unused ticket stops holding its slot after ticketExpireTimeout (it used to hold it forever).'
        self.assertEqual(self.jobMan.getNumberOfFreeJobs(),2)
        ticket=self.jobMan.preAllocate()
        self.assertIsInstance(ticket,str)
        self.assertEqual(self.jobMan.getNumberOfFreeJobs(),1)
        old=mp.ModelServer.ticketExpireTimeout
        mp.ModelServer.ticketExpireTimeout=0.2
        try:
            time.sleep(0.3)
            self.assertEqual(self.jobMan.getNumberOfFreeJobs(),2)
            # an expired ticket gives no privilege: with both slots taken, it is refused
            self.jobMan.allocateJob(user='user')
            self.jobMan.allocateJob(user='user')
            with self.assertRaises(mupif.modelserverbase.ModelServerNoResourcesException):
                self.jobMan.allocateJob(user='user',ticket=ticket)
        finally:
            mp.ModelServer.ticketExpireTimeout=old

    def test_preallocateOverPyro(self):
        'A ticket obtained and used over Pyro (where it travels as a string) is recognised and used up.'
        cls=self.__class__
        srv=mp.ModelServer(ns=cls.ns,appName='appTicket',workDir=cls.tmp,appClass=testApp.testApp,maxJobs=1)
        uri=cls.daemon.register(srv)
        srv.registerPyro(daemon=cls.daemon,ns=cls.ns,uri=uri,appName='appTicket',exclusiveDaemon=False)
        try:
            remote=Pyro5.api.Proxy(uri)
            ticket=remote.preAllocate()
            self.assertEqual(remote.getNumberOfFreeJobs(),0)
            (retCode,jobId,port)=remote.allocateJob('user',ticket=ticket)
            self.assertEqual(retCode,mp.jobmanager.JOBMAN_OK)
            # the ticket is used up: the slot is taken by the job, not by the job and the ticket
            self.assertEqual(srv.tickets,{})
            remote.terminateJob(jobId)
            self.assertEqual(remote.getNumberOfFreeJobs(),1)
        finally:
            srv.terminate(force=True)

    def test_failedAllocationLeavesNoJob(self):
        'A job which does not start in time is killed (it used to run on unknown to the server, an orphan).'
        import psutil
        cls=self.__class__
        srv=mp.ModelServer(ns=cls.ns,appName='appSlow',workDir=cls.tmp,appClass=SlowStartModel,maxJobs=1)
        srv.jobStartTimeout=1
        uri=cls.daemon.register(srv)
        srv.registerPyro(daemon=cls.daemon,ns=cls.ns,uri=uri,appName='appSlow',exclusiveDaemon=False)
        def jobs(): return jobProcesses('appSlow')
        try:
            with self.assertRaises(RuntimeError): srv.allocateJob(user='user')
            self.assertEqual(jobs(),[])
            self.assertEqual([n for n in cls.ns.list() if n.endswith('@appSlow')],[])
            # the slot is free again
            self.assertEqual(srv.getNumberOfFreeJobs(),1)
        finally:
            for p in jobs(): p.kill()
            srv.terminate(force=True)

    def test_entrypointJob(self):
        'A job may get its model class as "module:Class" (imported by the job): a server without appClass runs it.'
        cls=self.__class__
        class EntrypointServer(mp.ModelServer):
            def _jobSpec(self):
                return mp.ModelServer.JobSpec(entrypoint='mupif.tests.testApp:testApp',launcher=self.launcher)
        srv=EntrypointServer(ns=cls.ns,appName='appEntry',workDir=cls.tmp,appClass=None,maxJobs=1)
        self.assertEqual(srv.getModelMetadata(),{})
        uri=cls.daemon.register(srv)
        srv.registerPyro(daemon=cls.daemon,ns=cls.ns,uri=uri,appName='appEntry',exclusiveDaemon=False)
        try:
            (retCode,jobId,port)=srv.allocateJob(user='user')
            self.assertEqual(retCode,mp.jobmanager.JOBMAN_OK)
            mod=Pyro5.api.Proxy(srv.getStatus()[0].uri)
            self.assertEqual(mod.getMetadata('ID'),'mupif-tests-testApp')
            srv.terminateJob(jobId)
        finally:
            srv.terminate(force=True)

    def test_jobSpecNeedsOneModel(self):
        'A job spec with both or neither of appClass and entrypoint is refused before anything starts.'
        spec=mp.ModelServer.JobSpec
        for bad in (spec(),spec(appClass=testApp.testApp,entrypoint='mupif.tests.testApp:testApp')):
            with self.assertRaises(ValueError): self.jobMan._allocateJob('user',spec=bad)
        self.assertEqual(self.jobMan.getStatus(),[])

    def test_jobIdUsesRegisteredName(self):
        'Jobs of a server registered under an instance name are named after that name, so that jobs of two instances do not collide.'
        cls=self.__class__
        inst=mp.ModelServer(ns=cls.ns,appName='appInst',workDir=cls.tmp,appClass=testApp.testApp,maxJobs=1)
        self.assertEqual(inst.getNSName(),'appInst') # not registered yet: the base name
        uri=cls.daemon.register(inst)
        inst.registerPyro(daemon=cls.daemon,ns=cls.ns,uri=uri,appName='appInst#2',exclusiveDaemon=False)
        cls.ns.register('appInst#2',uri)
        self.assertEqual(inst.getName(),'appInst')
        self.assertEqual(inst.getNSName(),'appInst#2')
        try:
            (retCode,jobId,port)=inst.allocateJob(user='user')
            self.assertRegex(jobId,r'^1-[0-9a-f]{8}@appInst#2$')
        finally:
            inst.terminate(force=True)
        # terminate removed its own registration
        with self.assertRaises(Pyro5.errors.NamingError): cls.ns.lookup('appInst#2')

    def test_modelServerNSName(self):
        'Registered name: base name if free or stale, an instance name if a live server holds it or an instance id is given.'
        cls=self.__class__
        nsName=mp.pyroutil.modelServerNSName
        srv=mp.ModelServer(ns=cls.ns,appName='appNaming',workDir=cls.tmp,appClass=testApp.testApp,maxJobs=1)
        # free name
        self.assertEqual(nsName(cls.ns,srv),'appNaming')
        # stale entry (nothing answers there): taken over
        cls.ns.register('appNaming','PYRO:gone@127.0.0.1:1')
        self.assertEqual(nsName(cls.ns,srv,aliveTimeout=1),'appNaming')
        # ... and removed, so that runModelServer can register the name only-if-free
        with self.assertRaises(Pyro5.errors.NamingError): cls.ns.lookup('appNaming')
        # a live server holds the base name: this one gets an instance name
        live=mp.ModelServer(ns=cls.ns,appName='appNaming',workDir=cls.tmp,appClass=testApp.testApp,maxJobs=1)
        uri=cls.daemon.register(live)
        cls.ns.register('appNaming',uri)
        try:
            import socket
            self.assertEqual(nsName(cls.ns,srv),f'appNaming~{socket.gethostname()}-{os.getpid()}')
        finally:
            cls.ns.remove('appNaming')
            cls.daemon.unregister(live)
        # explicit instance id, from the argument or from the environment
        self.assertEqual(nsName(cls.ns,mp.ModelServer(ns=cls.ns,appName='appNaming',workDir=cls.tmp,appClass=testApp.testApp,instance='node2')),'appNaming~node2')
        os.environ['MUPIF_MODELSERVER_INSTANCE']='node3'
        try:
            self.assertEqual(nsName(cls.ns,mp.ModelServer(ns=cls.ns,appName='appNaming',workDir=cls.tmp,appClass=testApp.testApp)),'appNaming~node3')
        finally:
            del os.environ['MUPIF_MODELSERVER_INSTANCE']
        with self.assertRaises(ValueError):
            mp.ModelServer(ns=cls.ns,appName='appNaming',workDir=cls.tmp,appClass=testApp.testApp,instance='node 2')

    def test_workflowPlacesModelsOnInstances(self):
        'A workflow allocates its model on the least loaded instance of the model server, and reports where.'
        cls=self.__class__
        # the servers get a daemon of their own, serving requests in threads: allocateJob blocks
        # until the spawned job is up, and the job logs to the workflow's log receiver, which is in
        # the (single-threaded) class daemon; sharing it would deadlock (as it never happens when
        # model servers run in their own processes)
        import threading
        serverType,Pyro5.config.SERVERTYPE=Pyro5.config.SERVERTYPE,'thread'
        try: daemon=Pyro5.api.Daemon(host='127.0.0.1')
        finally: Pyro5.config.SERVERTYPE=serverType
        threading.Thread(target=daemon.requestLoop,daemon=True).start()
        servers={}
        for nsName in ('appWf','appWf~2'):
            srv=mp.ModelServer(ns=cls.ns,appName='appWf',workDir=cls.tmp,appClass=testApp.testApp,maxJobs=2)
            uri=daemon.register(srv)
            srv.registerPyro(daemon=daemon,ns=cls.ns,uri=uri,appName=nsName,exclusiveDaemon=False)
            # the tags runModelServer would give (testApp has no Solver metadata for modelServerTags)
            cls.ns.register(nsName,uri,metadata={'type:jobmanager','appWf','mupif:tickets-v2'})
            servers[nsName]=srv

        class Wf(mp.Workflow):
            def __init__(self,metadata=None):
                super().__init__(metadata={'Name':'wf','ID':'wf','Description':'','Inputs':[],'Outputs':[],'Models':[{'Name':'m','Jobmanager':'appWf'}]})
            # testApp has too little metadata (no Solver) for the dependency record; not tested here
            def generateModelDependencies(self): pass

        nsPrev=os.environ.get('MUPIF_NS')
        os.environ['MUPIF_NS']=f'{cls.ns._pyroUri.host}:{cls.ns._pyroUri.port}'
        workflows=[]
        def start():
            wf=Wf()
            workflows.append(wf)
            wf.initialize(metadata={'Execution':{'ID':'1','Use_case_ID':'1','Task_ID':'1'}})
            return wf.getModelServers()['m']
        try:
            # one slot of the base-name instance is taken: the other instance is less loaded
            servers['appWf'].allocateJob(user='other')
            self.assertEqual(start(),'appWf~2')
            # both at 50 %: either; then the remaining one
            first=start()
            self.assertIn(first,servers)
            self.assertEqual(start(),'appWf~2' if first=='appWf' else 'appWf')
            # all four slots taken: no resources (the scheduler would retry later)
            with self.assertRaises(mp.modelserverbase.ModelServerNoResourcesException):
                start()
        finally:
            if nsPrev is None: del os.environ['MUPIF_NS']
            else: os.environ['MUPIF_NS']=nsPrev
            for wf in workflows:
                try: wf.terminate()
                except Exception: pass
            for srv in servers.values():
                srv.terminate(force=True)
            daemon.shutdown()

    def test_templateKeepsNoSlot(self):
        'A template model (Instantiate false) takes no job at initialization: the single slot is free for the copy the workflow asks for.'
        cls=self.__class__
        import threading
        # a threaded daemon of its own, as in test_workflowPlacesModelsOnInstances
        serverType,Pyro5.config.SERVERTYPE=Pyro5.config.SERVERTYPE,'thread'
        try: daemon=Pyro5.api.Daemon(host='127.0.0.1')
        finally: Pyro5.config.SERVERTYPE=serverType
        threading.Thread(target=daemon.requestLoop,daemon=True).start()
        srv=mp.ModelServer(ns=cls.ns,appName='appTpl',workDir=cls.tmp,appClass=testApp.testApp,maxJobs=1)
        uri=daemon.register(srv)
        srv.registerPyro(daemon=daemon,ns=cls.ns,uri=uri,appName='appTpl',exclusiveDaemon=False)
        cls.ns.register('appTpl',uri,metadata={'type:jobmanager','appTpl'})

        class Wf(mp.Workflow):
            def __init__(self,metadata=None):
                super().__init__(metadata={'Name':'wf','ID':'wf','Description':'','Inputs':[],'Outputs':[],
                                           'Models':[{'Name':'m','Jobmanager':'appTpl','Instantiate':False}]})
            def generateModelDependencies(self): pass

        nsPrev=os.environ.get('MUPIF_NS')
        os.environ['MUPIF_NS']=f'{cls.ns._pyroUri.host}:{cls.ns._pyroUri.port}'
        wf=Wf()
        try:
            wf.initialize(metadata={'Execution':{'ID':'1','Use_case_ID':'1','Task_ID':'1'}})
            # the template was allocated here too before: its idle job blocked the only slot
            self.assertEqual(srv.getStatus(),[])
            self.assertEqual(wf.getModelServers(),{})
            # the copy, as a loop of the workflow allocates it
            wf._allocateModelByName(name='m',name_new='m_1')
            self.assertEqual(len(srv.getStatus()),1)
            self.assertEqual(wf.getModelServers(),{'m_1':'appTpl'})
        finally:
            if nsPrev is None: del os.environ['MUPIF_NS']
            else: os.environ['MUPIF_NS']=nsPrev
            try: wf.terminate()
            except Exception: pass
            srv.terminate(force=True)
            daemon.shutdown()

    def test_registerFallbackName(self):
        'With fallbackName, runServer takes the name only if free; if another server registered it meanwhile, it uses the fallback.'
        cls=self.__class__
        import signal, unittest.mock
        # runServer installs exit hooks (atexit, SIGTERM) removing the registration; keep them out of the test process
        sigterm=signal.getsignal(signal.SIGTERM)
        live=mp.ModelServer(ns=cls.ns,appName='appRace',workDir=cls.tmp,appClass=testApp.testApp,maxJobs=1)
        srv=mp.ModelServer(ns=cls.ns,appName='appRace',workDir=cls.tmp,appClass=testApp.testApp,maxJobs=1)
        liveUri=cls.daemon.register(live)
        try:
            with unittest.mock.patch('mupif.pyroutil.atexit.register'):
                # free name: registered under it
                uri=mp.pyroutil.runServer(ns=cls.ns,daemon=cls.daemon,appName='appRace',app=srv,fallbackName='appRace~2')
                self.assertEqual(str(cls.ns.lookup('appRace')),str(uri))
                self.assertEqual(srv.getNSName(),'appRace')
                cls.ns.remove('appRace')
                cls.daemon.unregister(srv)
                # what happens when two instances start together: both found the base name free,
                # the other one registered it first; this one must not replace it
                cls.ns.register('appRace',liveUri)
                uri=mp.pyroutil.runServer(ns=cls.ns,daemon=cls.daemon,appName='appRace',app=srv,fallbackName='appRace~2')
                self.assertEqual(str(cls.ns.lookup('appRace')),str(liveUri))
                self.assertEqual(str(cls.ns.lookup('appRace~2')),str(uri))
                self.assertEqual(srv.getNSName(),'appRace~2')
        finally:
            signal.signal(signal.SIGTERM,sigterm)
            for n in ('appRace','appRace~2'):
                try: cls.ns.remove(n)
                except Exception: pass
            for o in (live,srv):
                try: cls.daemon.unregister(o)
                except Exception: pass

    def test_removeStaleModelServers(self):
        'Entries of crashed instances (not answering) of the base name are removed; live ones and other models stay.'
        cls=self.__class__
        live=mp.ModelServer(ns=cls.ns,appName='appStale',workDir=cls.tmp,appClass=testApp.testApp,maxJobs=1)
        uri=cls.daemon.register(live)
        cls.ns.register('appStale',uri,metadata={'type:jobmanager','appStale'})
        cls.ns.register('appStale~gone',f'PYRO:gone@127.0.0.1:1',metadata={'type:jobmanager','appStale'})
        cls.ns.register('other~gone',f'PYRO:gone@127.0.0.1:1',metadata={'type:jobmanager','other'})
        try:
            self.assertEqual(mp.pyroutil.removeStaleModelServers(cls.ns,'appStale',aliveTimeout=1),['appStale~gone'])
            self.assertEqual(str(cls.ns.lookup('appStale')),str(uri))
            with self.assertRaises(Pyro5.errors.NamingError): cls.ns.lookup('appStale~gone')
            cls.ns.lookup('other~gone')
        finally:
            for n in ('appStale','other~gone'): cls.ns.remove(n)
            cls.daemon.unregister(live)

    def test_watchRegistration(self):
        'A server registers again when its entry disappears or points to a dead server, but not over a live one, and not after it stopped.'
        import threading
        cls=self.__class__
        own='PYRO:own@127.0.0.1:2'
        def waitFor(cond,timeout=5):
            t0=time.time()
            while not cond():
                if time.time()-t0>timeout: return False
                time.sleep(0.05)
            return True
        def current():
            try: return str(cls.ns.lookup('appWatch'))
            except Pyro5.errors.NamingError: return None
        cls.ns.register('appWatch',own,metadata={'type:jobmanager','appWatch'})
        stop=threading.Event()
        t=threading.Thread(target=mp.pyroutil.watchRegistration,args=(cls.ns._pyroUri,'appWatch',own,{'type:jobmanager','appWatch'},stop,0.1),daemon=True)
        t.start()
        try:
            # removed (nameserver restart, or a client gave up on the server): registered again, with its tags
            cls.ns.remove('appWatch')
            self.assertTrue(waitFor(lambda: current()==own))
            self.assertEqual(set(cls.ns.lookup('appWatch',return_metadata=True)[1]),{'type:jobmanager','appWatch'})
            # taken over by a server which does not answer: taken back
            cls.ns.register('appWatch','PYRO:gone@127.0.0.1:1')
            self.assertTrue(waitFor(lambda: current()==own))
            # taken over by a live server: left alone
            other=mp.ModelServer(ns=cls.ns,appName='appWatch',workDir=cls.tmp,appClass=testApp.testApp,maxJobs=1)
            otherUri=str(cls.daemon.register(other))
            cls.ns.register('appWatch',otherUri)
            time.sleep(0.5)
            self.assertEqual(current(),otherUri)
            cls.daemon.unregister(other)
            # stopped (the server left the nameserver itself): not registered again
            stop.set()
            t.join(2)
            cls.ns.remove('appWatch')
            time.sleep(0.3)
            self.assertIsNone(current())
        finally:
            stop.set()
            if current() is not None: cls.ns.remove('appWatch')

    def test_watchRegistrationCurrentTags(self):
        'Given a function, the watch registers again with the tags current at that moment (execution servers: models ready meanwhile).'
        import threading
        cls=self.__class__
        own='PYRO:own@127.0.0.1:3'
        tags={'type:executionserver','appWatchTags'}
        cls.ns.register('appWatchTags',own,metadata=tags)
        stop=threading.Event()
        t=threading.Thread(target=mp.pyroutil.watchRegistration,args=(cls.ns._pyroUri,'appWatchTags',own,lambda: set(tags),stop,0.1),daemon=True)
        t.start()
        try:
            tags.add('ModelID:m')
            cls.ns.remove('appWatchTags')
            t0=time.time()
            while 'appWatchTags' not in cls.ns.list() and time.time()-t0<5: time.sleep(0.05)
            self.assertEqual(set(cls.ns.lookup('appWatchTags',return_metadata=True)[1]),{'type:executionserver','appWatchTags','ModelID:m'})
        finally:
            stop.set()
            t.join(2)
            try: cls.ns.remove('appWatchTags')
            except Exception: pass

    def test_exclusiveDaemonNotShared(self):
        'An exclusive daemon (a server owns it, and shuts it down when terminating) is never returned as the shared daemon.'
        cls=self.__class__
        shared=mp.pyroutil.getDaemon(proxy=cls.ns)
        excl=mp.pyroutil.getDaemon(proxy=cls.ns,exclusive=True)
        self.assertIsNot(excl,shared)
        # it used to replace the shared daemon of its address: later callers got it ...
        self.assertIs(mp.pyroutil.getDaemon(proxy=cls.ns),shared)
        # ... and after its owner shut it down, a dead daemon
        excl.shutdown()
        d=mp.pyroutil.getDaemon(proxy=cls.ns)
        self.assertIs(d,shared)
        uri=d.register(testApp.testApp())
        try: self.assertEqual(Pyro5.api.Proxy(uri).getMetadata('ID'),'mupif-tests-testApp')
        finally: d.unregister(uri.object)

    def test_sharedDaemonShutDownIsReplaced(self):
        'A shared daemon shut down nevertheless is not returned any more: a new one is started.'
        import threading
        cache=mp.pyroutil._daemons
        saved=cache.get('127.0.0.1')
        # the daemon cached for the address is used by the other tests of this class: put one of our
        # own in its place, shut it down, and put the original back at the end
        d=Pyro5.api.Daemon(host='127.0.0.1')
        th=threading.Thread(target=d.requestLoop,daemon=True)
        th.start()
        cache['127.0.0.1']=(d,th)
        d2=None
        try:
            d.shutdown()
            d2=mp.pyroutil.getDaemon()
            self.assertIsNot(d2,d)
            self.assertIs(mp.pyroutil.getDaemon(),d2)
            uri=d2.register(testApp.testApp())
            try: self.assertEqual(Pyro5.api.Proxy(uri).getMetadata('ID'),'mupif-tests-testApp')
            finally: d2.unregister(uri.object)
        finally:
            if d2 is not None: d2.shutdown()
            if saved is None: cache.pop('127.0.0.1',None)
            else: cache['127.0.0.1']=saved

    def test_removeOwnRegistration(self):
        'A server leaving the nameserver does not remove an entry another server registered under the same name meanwhile.'
        cls=self.__class__
        ours,theirs='PYRO:ours@127.0.0.1:1','PYRO:theirs@127.0.0.1:2'
        cls.ns.register('shared-name',theirs)
        self.assertFalse(mp.pyroutil.removeOwnRegistration(cls.ns,'shared-name',ours))
        self.assertEqual(str(cls.ns.lookup('shared-name')),theirs)
        self.assertTrue(mp.pyroutil.removeOwnRegistration(cls.ns,'shared-name',theirs))
        with self.assertRaises(Pyro5.errors.NamingError): cls.ns.lookup('shared-name')
        # nothing registered: nothing to remove
        self.assertFalse(mp.pyroutil.removeOwnRegistration(cls.ns,'shared-name',theirs))
        # unknown URI: removed unconditionally (the behaviour before the check was added)
        cls.ns.register('shared-name',theirs)
        self.assertTrue(mp.pyroutil.removeOwnRegistration(cls.ns,'shared-name',None))




if __name__ == '__main__': unittest.main()


def test_resolveEntrypoint():
    'Entry points "module:Class", also nested classes; malformed ones are refused.'
    from mupif.modelserver import resolveEntrypoint
    assert resolveEntrypoint('mupif.tests.testApp:testApp') is testApp.testApp
    assert resolveEntrypoint('mupif.modelserver:ModelServer.JobSpec') is mp.ModelServer.JobSpec
    for bad in ('mupif.tests.testApp','mupif.tests.testApp:',':testApp',''):
        with pytest.raises(ValueError): resolveEntrypoint(bad)
    with pytest.raises(AttributeError): resolveEntrypoint('mupif.tests.testApp:NoSuchClass')
    with pytest.raises(ImportError): resolveEntrypoint('mupif.no_such_module:X')


class _FakeModelServer:
    'Records terminateJob calls; *old*: the signature of servers before mupif 2.4 (no user).'
    def __init__(self,old=False):
        self.calls=[]
        self.old=old
    def terminateJob(self,jobID,**kw):
        if self.old and kw: raise TypeError("terminateJob() got an unexpected keyword argument 'user'")
        self.calls.append((jobID,kw))
        return mp.modelserverbase.JOBMAN_OK

class _FakeModel:
    def terminate(self): pass

@pytest.mark.parametrize('old',[False,True])
def test_remoteModelTerminatesJobOnce(old):
    'RemoteModel.terminate terminates its job once, saying who asks (it used to call terminateJob again, with jobID None).'
    srv=_FakeModelServer(old=old)
    rm=mp.model.RemoteModel(_FakeModel(),jobMan=srv,jobID='1@app')
    rm.terminate()
    rm.terminate()
    assert srv.calls==[('1@app',{} if old else {'user':mp.pyroutil.jobUser()})]


def test_jobArgsNotOnCommandLine(tmp_path):
    'The arguments of a job are in a file readable by its owner only, removed once read; the command line has only its path (they used to be pickled onto it).'
    # non-ASCII text (as in a job directory C:\Users\Bořek\...): the file is UTF-8 whatever the locale (cp1252,
    # the default on Windows, cannot write "ř")
    args=mp.ModelServer.SpawnedProcessArgs(uriFileName=str(tmp_path/'_mupif_uri'),nsUri='PYRO:Pyro.NameServer@127.0.0.1:9',appName='Bořek',
                                           jobID='1@app',cwd=str(tmp_path),entrypoint='mupif.tests.testApp:testApp')
    path=str(tmp_path/mp.ModelServer.SpawnedProcessArgs.fileName)
    (tmp_path/mp.ModelServer.SpawnedProcessArgs.fileName).write_text('stale')
    args.toFile(path)
    if os.name=='posix': # Windows has no such permission bits (access is by ACL)
        assert os.stat(path).st_mode&0o777==0o600
    with open(path,'rb') as f:
        assert 'Bořek'.encode('utf-8') in f.read()
    assert mp.ModelServer.SpawnedProcessArgs.fromFile(path)==args
    assert not os.path.exists(path)
    # a class given to the model server reaches the job by its name
    assert mp.modelserver.classEntrypoint(testApp.testApp)=='mupif.tests.testApp:testApp'
    assert mp.modelserver.resolveEntrypoint(mp.modelserver.classEntrypoint(ModelServer_TestCase))==ModelServer_TestCase
    class Local: pass
    with pytest.raises(ValueError): mp.modelserver.classEntrypoint(Local)


def test_waitPort():
    'waitPort returns once the port accepts connections (opened after the first attempts), and times out on a closed port.'
    import socket, threading, time
    port=availablePort(9600,9699)
    srv=socket.socket()
    def listenLater():
        time.sleep(.5)
        srv.bind(('127.0.0.1',port))
        srv.listen()
    t=threading.Thread(target=listenLater)
    t.start()
    try:
        t0=time.time()
        waitPort(('127.0.0.1',port),timeout=20)
        assert time.time()-t0>=.4
    finally:
        t.join()
        srv.close()
    with pytest.raises(RuntimeError,match='Timeout'):
        waitPort(('127.0.0.1',availablePort(9600,9699)),timeout=.3)
