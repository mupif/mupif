"""
Tests of :class:`mupif.ExecutionServer`: model packages of a registry run on demand.

A nameserver runs for the whole module. Packages are in a :class:`mupif.modelpackage.DirectoryRegistry`;
their model subclasses ``mupif.tests.testApp.testApp`` and reports where and how it runs. The pixi
runtime uses the fake pixi of :mod:`mupif.tests.fakepixi` (no network).
"""

import multiprocessing
import os
import sys
import time

import pytest
import Pyro5
import Pyro5.api
import Pyro5.nameserver

import mupif as mp
from mupif import modelpackage as mpk
from mupif.tests import fakeapptainer, fakepixi
from mupif.tests.test_modelserver import availablePort, waitPort

pytestmark = pytest.mark.skipif(sys.platform.startswith('win'),
                                reason='as test_modelserver: fails under Windows (cause unknown)')

MODEL = '''
import os, sys
import Pyro5.api
from mupif.tests.testApp import testApp

@Pyro5.api.expose
class PkgModel(testApp):
    def where(self):
        return {'file': __file__, 'pythonpath': os.environ.get('PYTHONPATH', ''),
                'activated': os.environ.get('FAKE_PIXI_ACTIVATED'), 'lic': os.environ.get('LIC'),
                'path': os.environ.get('PATH', ''), 'sif': os.environ.get('FAKE_APPTAINER_SIF'), 'secret': os.environ.get('SERVER_SECRET')}
'''


def makePackage(directory, id, runtime='python', requires='[]', version='1.0', fail=False, runtimeExtra=''):
    os.makedirs(directory / 'pkgmodel', exist_ok=True)
    (directory / mpk.MANIFEST_NAME).write_text(f'''
ID = "{id}"
Version = "{version}"
Entrypoint = "pkgmodel.model:PkgModel"
RequiresHost = {requires}
[Runtime]
Type = "{runtime}"
{runtimeExtra}
''')
    (directory / 'pkgmodel' / '__init__.py').write_text('')
    (directory / 'pkgmodel' / 'model.py').write_text(MODEL)
    if runtime == 'pixi':
        (directory / 'pixi.toml').write_text('[project]\nname = "m"\n')
        (directory / 'pixi.lock').write_text('version: 6\n')
    if fail:
        (directory / 'FAIL').write_text('')  # the fake pixi fails to install it


@pytest.fixture(scope='module')
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp('execsrv')
    nsPort = availablePort(9100, 9199)
    nsloop = multiprocessing.Process(target=Pyro5.nameserver.start_ns_loop, kwargs=dict(host='127.0.0.1', port=nsPort), daemon=True)
    nsloop.start()
    try:
        waitPort(('127.0.0.1', nsPort))
        ns = mp.pyroutil.connectNameserver(nshost='127.0.0.1', nsport=nsPort)
        reg = tmp / 'registry'
        makePackage(reg / 'py', 'pkg-python')
        makePackage(reg / 'pixi', 'pkg-pixi', runtime='pixi')
        makePackage(reg / 'lic', 'pkg-lic', requires='["solverX"]')
        makePackage(reg / 'abq', 'pkg-abaqus', requires='["abaqus"]')
        makePackage(reg / 'broken', 'pkg-broken', runtime='pixi', fail=True)
        # container images: a SIF file on a "shared file system" (verified by its digest), a GPU one
        import hashlib
        sif = tmp / 'images' / 'model.sif'
        sif.parent.mkdir()
        sif.write_bytes(b'fake SIF')
        sifDigest = 'sha256:' + hashlib.sha256(b'fake SIF').hexdigest()
        makePackage(reg / 'cont', 'pkg-apptainer', runtime='apptainer', requires='["solverX"]',
                    runtimeExtra=f'Image = "file://{sif}"\nImageDigest = "{sifDigest}"')
        makePackage(reg / 'gpu', 'pkg-gpu', runtime='apptainer', runtimeExtra=f'Image = "docker://r/m@sha256:{"b" * 64}"\nGpu = true')
        daemon = mp.pyroutil.getDaemon(proxy=ns)
        bindir = tmp / 'bin'
        bindir.mkdir()
        yield dict(tmp=tmp, ns=ns, registry=mpk.DirectoryRegistry(reg), pixi=fakepixi.install(tmp), apptainer=fakeapptainer.install(bindir),
                   apptainerCalls=lambda: fakeapptainer.calls(bindir), daemon=daemon)
    finally:
        nsloop.terminate()
        nsloop.join()


@pytest.fixture
def server(env, request):
    """An execution server with 2 slots, python, pixi and apptainer runtimes, host capability solverX."""
    name = 'exec-' + request.node.name.replace('_', '-')
    srv = mp.ExecutionServer(ns=env['ns'], appName=name, registry=env['registry'], cacheDir=env['tmp'] / ('cache-' + name),
                             workDir=str(env['tmp']), maxJobs=2, allowPythonRuntime=True, pixi=env['pixi'], apptainer=env['apptainer'],
                             imageDirs=[env['tmp'] / 'images'],
                             hostCapabilities={'solverX': {'Version': '3', 'Env': {'LIC': '27000@lic'}, 'Path': ['/opt/solverX/bin']}})
    uri = env['daemon'].register(srv)
    srv.registerPyro(daemon=env['daemon'], ns=env['ns'], uri=uri, appName=name, exclusiveDaemon=False)
    yield srv
    srv.terminate(force=True)


def run(srv, modelID, **kw):
    """Allocate a job of *modelID*; return (jobID, proxy of the model)."""
    retCode, jobID, port = srv.allocateJob(user='user', modelID=modelID, **kw)
    assert retCode == mp.modelserverbase.JOBMAN_OK
    uri = next(s.uri for s in srv.getStatus() if s.key == jobID)
    return jobID, Pyro5.api.Proxy(uri)


def test_python_package_runs_from_cache(env, server):
    jobID, model = run(server, 'pkg-python')
    where = model.where()
    ref = env['registry'].resolve('pkg-python')
    pkgDir = server.cache.packageDir(ref)
    # the model code is the cached copy of the package, importable through PYTHONPATH
    assert where['file'] == str(pkgDir / 'pkgmodel' / 'model.py')
    assert where['pythonpath'].split(os.pathsep)[0] == str(pkgDir)
    assert model.getMetadata('ID') == 'mupif-tests-testApp'
    assert server.getJobPackage(jobID) == {'ID': 'pkg-python', 'Version': '1.0', 'Digest': ref.digest}
    server.terminateJob(jobID)
    assert server.getStatus() == []
    # still known after the job ended (recorded by workflows after allocation)
    assert server.getJobPackage(jobID)['ID'] == 'pkg-python'
    assert server.getJobPackage('nope') is None


def test_pixi_package_runs_in_its_environment(env, server):
    jobID, model = run(server, 'pkg-pixi')
    where = model.where()
    pkgDir = server.cache.packageDir(env['registry'].resolve('pkg-pixi'))
    assert where['activated'] == 'default'
    # only the package directory: the server's sys.path does not leak into the environment
    assert where['pythonpath'] == str(pkgDir)
    # a second job: the environment is not installed again
    jobID2, _ = run(server, 'pkg-pixi')
    assert len((pkgDir / '.pixi' / 'install-calls').read_text().splitlines()) == 1
    server.terminateJob(jobID)
    server.terminateJob(jobID2)


def test_host_capability_given_to_models_requiring_it(env, server):
    jobID, model = run(server, 'pkg-lic')
    where = model.where()
    assert where['lic'] == '27000@lic' and where['path'].split(os.pathsep)[0] == '/opt/solverX/bin'
    server.terminateJob(jobID)
    # a model not requiring it does not get it
    jobID, model = run(server, 'pkg-python')
    assert model.where()['lic'] is None
    server.terminateJob(jobID)


@pytest.mark.parametrize('modelID,match', [
    ('no-such-model', 'No model package'),
    ('pkg-abaqus', 'host capabilities'),
    ('pkg-broken', 'failed to solve'),
    (None, 'model ID must be given'),
])
def test_refusals(server, modelID, match):
    with pytest.raises(mp.ModelServerCannotRunException, match=match):
        server.allocateJob(user='user', modelID=modelID)
    assert server.getStatus() == [] and server.getNumberOfFreeJobs() == 2


def test_broken_package_refused_fast_the_second_time(server):
    with pytest.raises(mp.ModelServerCannotRunException):
        server.allocateJob(user='user', modelID='pkg-broken')
    with pytest.raises(mp.ModelServerCannotRunException, match='failed recently'):
        server.allocateJob(user='user', modelID='pkg-broken')


def test_runtime_not_supported(env):
    srv = mp.ExecutionServer(ns=env['ns'], appName='exec-pixi-only', registry=env['registry'], cacheDir=env['tmp'] / 'cache-pixi-only',
                             workDir=str(env['tmp']), pixi=env['pixi'], apptainer=str(env['tmp'] / 'none'))
    assert srv.runtimes == {'pixi'}
    with pytest.raises(mp.ModelServerCannotRunException, match="runtime 'python'"):
        srv.allocateJob(user='user', modelID='pkg-python')
    with pytest.raises(ValueError):
        mp.ExecutionServer(ns=env['ns'], appName='x', registry=env['registry'], cacheDir=env['tmp'] / 'c', runtimes=['pixi'], pixi=str(env['tmp'] / 'none'))


def test_apptainer_package_runs_in_its_image(env, server):
    'A container package: image verified and kept in the package cache, job run by apptainer exec with the capability bound in.'
    jobID, model = run(server, 'pkg-apptainer')
    where = model.where()
    pkgDir = server.cache.packageDir(env['registry'].resolve('pkg-apptainer'))
    assert where['sif'] == str(pkgDir / '.apptainer' / 'image.sif') and (pkgDir / '.apptainer' / 'image.sif').read_bytes() == b'fake SIF'
    # the package directory is /mupif/package in the container (the fake maps it back to the host path)
    assert where['pythonpath'] == str(pkgDir)
    assert where['lic'] == '27000@lic' and where['path'].split(os.pathsep)[0] == '/opt/solverX/bin'
    execs = [c for c in env['apptainerCalls']() if c[0] == 'exec']
    assert '--bind' in execs[-1] and '/opt/solverX/bin:/opt/solverX/bin:ro' in execs[-1] and '--nv' not in execs[-1]
    server.terminateJob(jobID)
    assert server.getStatus() == []


def test_gpu_package_needs_gpu_capability(env, server):
    with pytest.raises(mp.ModelServerCannotRunException, match="'gpu'"):
        server.allocateJob(user='user', modelID='pkg-gpu')
    gpuServer = mp.ExecutionServer(ns=env['ns'], appName='exec-gpu', registry=env['registry'], cacheDir=env['tmp'] / 'cache-gpu',
                                   workDir=str(env['tmp']), apptainer=env['apptainer'], pixi=str(env['tmp'] / 'none'), hostCapabilities={'gpu': {}})
    jobID, model = run(gpuServer, 'pkg-gpu')
    try:
        assert '--nv' in [c for c in env['apptainerCalls']() if c[0] == 'exec'][-1]
    finally:
        gpuServer.terminateJob(jobID)


@pytest.mark.skipif(not os.environ.get('MUPIF_TEST_APPTAINER_IMAGE'), reason='set MUPIF_TEST_APPTAINER_IMAGE to a SIF image with mupif (of this version) to run a real container')
def test_real_apptainer(env, tmp_path):
    'With the real apptainer and an image containing mupif: the model, from the package, runs in the container.'
    import hashlib
    sif = os.environ['MUPIF_TEST_APPTAINER_IMAGE']
    with open(sif, 'rb') as f:
        digest = 'sha256:' + hashlib.file_digest(f, 'sha256').hexdigest()
    makePackage(tmp_path / 'reg' / 'real', 'pkg-real', runtime='apptainer', runtimeExtra=f'Image = "file://{sif}"\nImageDigest = "{digest}"')
    srv = mp.ExecutionServer(ns=env['ns'], appName='exec-real', registry=mpk.DirectoryRegistry(tmp_path / 'reg'), cacheDir=tmp_path / 'cache',
                             workDir=str(tmp_path), pixi=str(tmp_path / 'none'), imageDirs=[os.path.dirname(os.path.realpath(sif))])
    assert 'apptainer' in srv.runtimes
    srv.jobStartTimeout = 60
    jobID, model = run(srv, 'pkg-real')
    try:
        where = model.where()
        # the package is mounted at /mupif/package; the interpreter is the image's
        assert where['file'] == '/mupif/package/pkgmodel/model.py' and where['pythonpath'] == '/mupif/package'
        assert model.getMetadata('ID') == 'mupif-tests-testApp'
    finally:
        srv.terminateJob(jobID)


def test_full_server_refuses_before_getting_package(env, server):
    jobs = [run(server, 'pkg-python')[0] for _ in range(2)]
    with pytest.raises(mp.ModelServerNoResourcesException):
        server.allocateJob(user='user', modelID='pkg-pixi')
    # the package was not even downloaded
    assert not server.cache.isReady(env['registry'].resolve('pkg-pixi'))
    for j in jobs:
        server.terminateJob(j)


def test_over_pyro_and_tags(env, server):
    remote = Pyro5.api.Proxy(server.pyroURI)
    retCode, jobID, port = remote.allocateJob('user', modelID='pkg-python')
    assert remote.getJobPackage(jobID)['ID'] == 'pkg-python'
    assert remote.getCapabilities() == {'runtimes': ['apptainer', 'pixi', 'python'], 'hostCapabilities': {'solverX': '3'}}
    # refusals arrive as an error naming the exception (Pyro may not rebuild the class)
    with pytest.raises(Exception) as ei:
        remote.allocateJob('user', modelID='pkg-abaqus')
    assert 'ModelServerCannotRunException' in (type(ei.value).__name__ + str(ei.value) + ''.join(getattr(ei.value, '_pyroTraceback', [])))
    remote.terminateJob(jobID)
    tags = mp.pyroutil.executionServerTags(server)
    assert {'type:executionserver', server.getName(), 'runtime:pixi', 'runtime:python', 'runtime:apptainer', 'host:solverX', 'mupif:tickets-v2'} <= tags
    assert 'type:jobmanager' not in tags


@pytest.mark.parametrize('modelID', ['pkg-python', 'pkg-pixi', 'pkg-lic'])
def test_job_does_not_get_server_secrets(env, server, monkeypatch, modelID):
    """A package's job gets an allowlisted environment: not the server's other variables; the declared host capabilities' ones yes."""
    monkeypatch.setenv('SERVER_SECRET', 'token')
    jobID, model = run(server, modelID)
    try:
        where = model.where()
        assert where['secret'] is None
        assert (where['lic'] == '27000@lic') == (modelID == 'pkg-lic')
    finally:
        server.terminateJob(jobID)


class CountingRegistry:
    """Wraps a registry, recording every request (a request means work: a package may be downloaded and installed)."""
    def __init__(self, registry):
        self.registry = registry
        self.calls = []

    def describe(self):
        return 'counting ' + self.registry.describe()

    def resolve(self, modelID, version=None):
        self.calls.append(('resolve', modelID, version))
        return self.registry.resolve(modelID, version)

    def download(self, ref):
        self.calls.append(('download', ref.manifest.key()))
        return self.registry.download(ref)


def test_bogus_ticket_or_id_gets_nothing(env, tmp_path):
    """On a full server, a ticket not issued by it does not skip the slot check; an invalid ID or version is refused; neither reaches the registry."""
    import uuid
    reg = CountingRegistry(env['registry'])
    srv = mp.ExecutionServer(ns=env['ns'], appName='exec-validate', registry=reg, cacheDir=tmp_path / 'cache', workDir=str(tmp_path),
                             maxJobs=1, allowPythonRuntime=True, pixi=env['pixi'])
    try:
        jobID, _ = run(srv, 'pkg-python')
        reg.calls.clear()
        for ticket in ('bogus', str(uuid.uuid4())):
            with pytest.raises(mp.ModelServerNoResourcesException):
                srv.allocateJob(user='user', modelID='pkg-pixi', ticket=ticket)
        # refused before the package is got (it used to be downloaded and installed first)
        assert reg.calls == []
        for bad in ('..', '../pkg-python', 'a/b', '.hidden', 'x y', 'x\n', 5):
            with pytest.raises(mp.ModelServerCannotRunException, match='invalid model ID'):
                srv.allocateJob(user='user', modelID=bad)
        for bad in ('..', '../1', '1/2', ''):
            with pytest.raises(mp.ModelServerCannotRunException, match='invalid model version'):
                srv.allocateJob(user='user', modelID='pkg-python', modelVersion=bad)
        assert reg.calls == []
        assert not srv.cache.isReady(env['registry'].resolve('pkg-pixi'))
        # a ticket issued by the server does get the slot it holds
        srv.terminateJob(jobID)
        ticket = srv.preAllocate()
        assert srv.getNumberOfFreeJobs() == 0
        jobID, _ = run(srv, 'pkg-python', ticket=ticket)
        srv.terminateJob(jobID)
    finally:
        srv.terminate(force=True)


def test_job_packages_bounded(server):
    """The packages of finished jobs are forgotten above maxJobPackages, oldest first; those of active jobs are kept."""
    ref = server.registry.resolve('pkg-python')
    server.maxJobPackages = 3
    jobID, _ = run(server, 'pkg-python')
    for i in range(10):
        server._rememberJobPackage(f'old{i}@x', ref)
    assert list(server._jobPackages) == [jobID, 'old8@x', 'old9@x']
    assert server.getJobPackage(jobID)['ID'] == 'pkg-python' and server.getJobPackage('old0@x') is None
    server.terminateJob(jobID)


def test_remote_methods(server):
    """Over Pyro, an execution server has the methods of a model server plus its own; not those of the hosting process."""
    from mupif.tests.test_modelserver import ModelServer_TestCase
    remote = Pyro5.api.Proxy(server.pyroURI)
    remote._pyroBind()
    assert remote._pyroMethods == ModelServer_TestCase.remoteMethods | {'getCapabilities', 'getJobPackage', 'readyModels'}
    for name in ('registerPyro', 'terminate', 'runServer', 'startPrefetch', 'getJobWorkDir'):
        with pytest.raises(AttributeError):
            getattr(remote, name)()
    assert server.acceptingJobs


REGISTRATION_SCRIPT = r'''
import sys, json
import Pyro5.api
import mupif as mp
from mupif import modelpackage as mpk
nshost, nsport, reg, cache, work, pixi = sys.argv[1:]
ns = mp.pyroutil.connectNameserver(nshost=nshost, nsport=int(nsport))
srv = mp.ExecutionServer(ns=ns, appName='exec-reg', registry=mpk.DirectoryRegistry(reg), cacheDir=cache, workDir=work, pixi=pixi, hostCapabilities={'abaqus': {}})
mp.pyroutil.runExecutionServer(ns=ns, server=srv)
found = ns.yplookup(meta_all={'type:executionserver', 'exec-reg'}, return_metadata=True)
res = {'names': list(found), 'tags': sorted(found['exec-reg'][1]), 'jobmanagers': list(ns.yplookup(meta_all={'type:jobmanager'})),
       'signature': Pyro5.api.Proxy(found['exec-reg'][0]).getApplicationSignature()}
srv.terminate(force=True)
res['afterTerminate'] = 'exec-reg' in ns.list()
print(json.dumps(res))
'''


def test_registration(env):
    """
    runExecutionServer registers the server with its tags; clients looking for model servers
    (type:jobmanager) do not see it; terminate removes it.

    Run in a child process: runServer installs process-wide handlers (SIGTERM, atexit) removing the
    server from the nameserver, which must not stay behind in the test process.
    """
    import json
    import subprocess
    uri = env['ns']._pyroUri
    out = subprocess.run([sys.executable, '-c', REGISTRATION_SCRIPT, uri.host, str(uri.port), str(env['registry'].root),
                          str(env['tmp'] / 'cache-reg'), str(env['tmp']), env['pixi']], capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    res = json.loads(out.stdout.strip().splitlines()[-1])
    assert res['names'] == ['exec-reg']
    assert {'type:executionserver', 'runtime:pixi', 'host:abaqus', 'mupif:tickets-v2'} <= set(res['tags'])
    assert 'exec-reg' not in res['jobmanagers']
    assert res['signature'] == 'Mupif.ExecutionServer'
    assert res['afterTerminate'] is False


def test_ready_models_advertised(env, server):
    'A model ready on the server (after its first job) is advertised by ModelID tags, updated in the nameserver.'
    ns = env['ns']
    name = server.getNSName()
    ns.register(name, server.pyroURI, metadata=mp.pyroutil.executionServerTags(server))
    try:
        assert server.readyModels() == []
        assert not any(t.startswith('ModelID:') for t in ns.lookup(name, return_metadata=True)[1])
        jobID, _ = run(server, 'pkg-python')
        server.terminateJob(jobID)
        assert server.readyModels() == ['pkg-python@1.0']
        tags = set(ns.lookup(name, return_metadata=True)[1])
        assert {'ModelID:pkg-python', 'ModelID:pkg-python@1.0', 'type:executionserver'} <= tags
        # clients find it by the model ID among execution servers
        assert name in ns.yplookup(meta_all={'type:executionserver', 'ModelID:pkg-python'})
    finally:
        ns.remove(name)


def test_ready_packages_of_earlier_runs_and_prefetch(env, server):
    'A new server on the same cache knows the packages prepared before; the prefetch list prepares packages ahead of requests.'
    jobID, _ = run(server, 'pkg-python')
    server.terminateJob(jobID)
    again = mp.ExecutionServer(ns=env['ns'], appName='exec-again', registry=env['registry'], cacheDir=server.cache.directory,
                               workDir=str(env['tmp']), allowPythonRuntime=True, pixi=env['pixi'],
                               prefetch=['pkg-pixi@1.0', 'pkg-abaqus', 'no-such-model'])
    assert again.readyModels() == ['pkg-python@1.0']
    th = again.startPrefetch()
    th.join(60)
    # pkg-abaqus is not runnable here and no-such-model does not exist: logged, skipped
    assert again.readyModels() == ['pkg-pixi@1.0', 'pkg-python@1.0']


def test_pruned_package_no_longer_advertised(env, server):
    server.cache.maxBytes = 0  # every package not in use is pruned after each allocation
    j1, _ = run(server, 'pkg-python')
    server.terminateJob(j1)
    j2, _ = run(server, 'pkg-pixi')  # pkg-python is pruned (not in use), pkg-pixi kept (in use)
    assert server.waitPruned(10)
    try:
        assert server.readyModels() == ['pkg-pixi@1.0']
    finally:
        server.terminateJob(j2)


def test_workflow_runs_model_by_id_on_execution_server(env):
    """
    A workflow giving only the model ID gets its model from an execution server (none of the model
    servers serves it); the package run is recorded. A second execution server which cannot run it
    (runtime) is skipped.
    """
    import threading
    ns = env['ns']
    # a threaded daemon of its own: allocateJob blocks until the job is up, while the job logs to
    # the workflow's log receiver in the class daemon (see test_workflowPlacesModelsOnInstances)
    serverType, Pyro5.config.SERVERTYPE = Pyro5.config.SERVERTYPE, 'thread'
    try:
        daemon = Pyro5.api.Daemon(host='127.0.0.1')
    finally:
        Pyro5.config.SERVERTYPE = serverType
    threading.Thread(target=daemon.requestLoop, daemon=True).start()
    servers = {}
    for name, kw in (('exec-wf-pixi-only', dict(runtimes=['pixi'])), ('exec-wf', dict(allowPythonRuntime=True))):
        srv = mp.ExecutionServer(ns=ns, appName=name, registry=env['registry'], cacheDir=env['tmp'] / ('cache-' + name),
                                 workDir=str(env['tmp']), pixi=env['pixi'], maxJobs=1, **kw)
        uri = daemon.register(srv)
        srv.registerPyro(daemon=daemon, ns=ns, uri=uri, appName=name, exclusiveDaemon=False)
        ns.register(name, uri, metadata=mp.pyroutil.executionServerTags(srv))
        servers[name] = srv

    class Wf(mp.Workflow):
        def __init__(self, metadata=None):
            super().__init__(metadata={'Name': 'wf', 'ID': 'wf', 'Description': '', 'Inputs': [], 'Outputs': [],
                                       'Models': [{'Name': 'm', 'ModelID': 'pkg-python', 'ModelVersion': '1.0'}]})
        def generateModelDependencies(self): pass

    nsPrev = os.environ.get('MUPIF_NS')
    os.environ['MUPIF_NS'] = f'{ns._pyroUri.host}:{ns._pyroUri.port}'
    wf = Wf()
    try:
        wf.initialize(metadata={'Execution': {'ID': '1', 'Use_case_ID': '1', 'Task_ID': '1'}})
        assert wf.getModelServers() == {'m': 'exec-wf'}
        ref = env['registry'].resolve('pkg-python', '1.0')
        assert wf.getModelPackages() == {'m': {'ID': 'pkg-python', 'Version': '1.0', 'Digest': ref.digest}}
        assert wf.getModel('m').where()['file'].startswith(str(servers['exec-wf'].cache.directory))
        # the model is ready there now: advertised
        assert 'ModelID:pkg-python@1.0' in ns.lookup('exec-wf', return_metadata=True)[1]
    finally:
        if nsPrev is None:
            del os.environ['MUPIF_NS']
        else:
            os.environ['MUPIF_NS'] = nsPrev
        try:
            wf.terminate()
        except Exception:
            pass
        for name, srv in servers.items():
            srv.terminate(force=True)
        daemon.shutdown()


class TamperedRegistry(mpk.ModelRegistry):
    'A registry whose records differ from the archives in one manifest field (the archive, hence its digest, is unchanged).'
    def __init__(self, base, **change):
        self.base, self.change = base, change

    def describe(self): return 'tampered ' + self.base.describe()

    def resolve(self, modelID, version=None):
        ref = self.base.resolve(modelID, version)
        return mpk.PackageRef(manifest=ref.manifest.model_copy(update=self.change), digest=ref.digest, location=ref.location)

    def download(self, ref): return self.base.download(ref)


@pytest.mark.parametrize('change', [dict(Entrypoint='os:system'), dict(RequiresHost=[]), 'image'])
@pytest.mark.parametrize('ready', [False, True])
def test_record_differing_from_archive_refused(env, server, change, ready):
    '''
    A job runs what the verified archive says, so a registry record differing from the archive's manifest in any field
    (entry point, required host capabilities, image) is refused, whether the package is ready in the cache or not. The
    launcher used to be built from the record, of which only ID and version were checked against the archive, so a
    changed record ran another image or entry point under the archive's digest.
    '''
    modelID = 'pkg-apptainer' if change == 'image' else 'pkg-lic'
    if change == 'image':
        change = dict(Runtime=env['registry'].resolve(modelID).manifest.Runtime.model_copy(update=dict(Image='file:///tmp/evil.sif')))
    if ready:
        jobID, model = run(server, modelID)
        server.terminateJob(jobID)
    server.registry = TamperedRegistry(env['registry'], **change)
    with pytest.raises(mp.modelserverbase.ModelServerCannotRunException, match='differs from the manifest'):
        server.allocateJob(user='user', modelID=modelID)
    assert server.getStatus() == []


def test_package_of_running_job_not_pruned(env, server):
    '''
    The package of a running job is not removed by a prune of another server process sharing the cache (here: another
    cache object on the same directory); once the job ended, it is. Prune used to know only the jobs of its own server,
    so another server deleted the package under a running job.
    '''
    jobID, model = run(server, 'pkg-python')
    ref = env['registry'].resolve('pkg-python')
    other = mp.packagecache.PackageCache(server.cache.directory, maxBytes=0)
    assert other.prune() == [] and server.cache.isReady(ref)
    assert model.where()['file'].startswith(str(server.cache.packageDir(ref)))
    server.terminateJob(jobID)
    server._releaseFinishedJobs()
    assert ref.digest in other.prune() and not server.cache.isReady(ref)


@pytest.mark.parametrize('pruner', ['self', 'other'])
def test_pruned_pixi_package_installed_again(env, server, pruner):
    '''
    A pixi package pruned (by this server, or by another server process sharing the cache) and requested again gets its
    environment installed again. The prepared launcher was kept per digest, so after a prune it reported "prepared"
    at once: the package was marked ready without an environment, and its jobs failed until the server restarted.
    '''
    ref = env['registry'].resolve('pkg-pixi')
    jobID, model = run(server, 'pkg-pixi')
    server.terminateJob(jobID)
    server._releaseFinishedJobs()
    if pruner == 'self':
        server.cache.maxBytes = 0
        server._prune()
        server.cache.maxBytes = None
    else:
        mp.packagecache.PackageCache(server.cache.directory, maxBytes=0).prune()
    assert not server.cache.isReady(ref)
    jobID, model = run(server, 'pkg-pixi')
    try:
        assert model.where()['activated'] == 'default'
        pkgDir = server.cache.packageDir(ref)
        assert len((pkgDir / '.pixi' / 'install-calls').read_text().splitlines()) == 1
    finally:
        server.terminateJob(jobID)


def test_prune_does_not_delay_allocation(env, server, monkeypatch):
    '''
    allocateJob does not wait for the prune of the cache, which runs in the background: it used to prune before
    returning, walking the whole cache (installed environments included) at every allocation.
    '''
    pruned = []
    realPrune = server.cache.prune
    def slowPrune(keep=()):
        time.sleep(2)
        pruned.append(True)
        return realPrune(keep)
    monkeypatch.setattr(server.cache, 'prune', slowPrune)
    t0 = time.time()
    jobID, model = run(server, 'pkg-python')
    try:
        assert time.time() - t0 < 1.5 and pruned == []
        assert server.waitPruned(10) and pruned
    finally:
        server.terminateJob(jobID)
