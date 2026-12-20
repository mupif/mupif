'''
Tests of remote logging (:mod:`mupif.pyrolog`): records travel as dictionaries of plain values, and pickled records
(which let the sender run code in the receiver) are refused, by the receiver and by the readers of its tail.
'''
import logging
import pickle
import time
import threading

import pytest
import Pyro5.api

from mupif import pyrolog, monitor
from mupif.tests.test_deserialization import _CreatesMarker


@Pyro5.api.expose
class PickleTail:
    '''A malicious logger: its tail is a pickle which creates the marker file *path* when unpickled.'''
    def __init__(self, path): self.path = path
    def tail(self, num=-1, raw=False): return pickle.dumps(_CreatesMarker(self.path))


@pytest.fixture
def daemon():
    '''
    A Pyro daemon on 127.0.0.1, running in a thread of this process (where payloads would run).

    :return: the daemon
    :rtype: Pyro5.api.Daemon
    '''
    d = Pyro5.api.Daemon(host='127.0.0.1')
    threading.Thread(target=d.requestLoop, daemon=True).start()
    yield d
    d.shutdown()


@pytest.fixture
def receiver(daemon):
    '''
    A :class:`pyrolog.PyroLogReceiver` served by *daemon*, with a tail handler on its logger.

    :return: (URI of the receiver, the tail handler)
    '''
    tail = pyrolog.TailLogHandler(capacity=10)
    rxLog = logging.getLogger('PyroLogReceiver')
    rxLog.addHandler(tail)
    yield str(daemon.register(pyrolog.PyroLogReceiver(tailHandler=tail))), tail
    rxLog.removeHandler(tail)


def test_roundTrip(receiver):
    '''A record logged with arguments and an exception arrives with its message, level, place and traceback.'''
    uri, tail = receiver
    sender = logging.getLogger('test-pyrolog-sender')
    sender.propagate = False
    handler = pyrolog.PyroLogHandler(uri=uri)
    sender.addHandler(handler)
    try:
        try: 1/0
        except ZeroDivisionError: sender.exception('failed %s of %d', 'step', 3)
    finally:
        sender.removeHandler(handler)
        handler.close()  # sends what is queued
    [rec] = tail.buf
    assert rec.getMessage() == 'failed step of 3'
    assert rec.levelname == 'ERROR' and rec.name == 'test-pyrolog-sender'
    assert rec.funcName == 'test_roundTrip' and rec.filename == 'test_pyrolog.py'
    assert 'ZeroDivisionError' in rec.exc_text
    assert rec.processName.startswith('127.0.0.1:')


def test_tailRawIsPlainData(receiver):
    '''The raw tail is a list of dictionaries of strings and numbers, which rebuild into records.'''
    uri, tail = receiver
    tail.emit(logging.makeLogRecord({'msg': 'hello %s', 'args': ('world',), 'levelname': 'INFO', 'levelno': 20}))
    with Pyro5.api.Proxy(uri) as proxy:
        [d] = proxy.tail(1, raw=True)
    assert all(isinstance(v, (str, int, float)) for v in d.values())
    assert pyrolog.recordFromDict(d).getMessage() == 'hello world'


def test_receiverRefusesPickle(receiver, tmp_path):
    '''A pickled record sent to the receiver is refused, and not run.'''
    uri, tail = receiver
    with Pyro5.api.Proxy(uri) as proxy:
        with pytest.raises(Exception, match='Refusing'):
            proxy.handleRecord(pickle.dumps(_CreatesMarker(tmp_path / 'marker')))
    assert not (tmp_path / 'marker').exists() and not tail.buf


@pytest.mark.parametrize('bad', [{'msg': 'x', 'lineno': 'not a number'}, {'name': 'no message'}, ['msg'], 'msg'])
def test_recordFromDictRefusesMalformed(bad):
    '''Dictionaries without a message, values of wrong types and non-dictionaries are refused.'''
    with pytest.raises(ValueError):
        pyrolog.recordFromDict(bad)


def test_recordFromDictIgnoresOtherKeys():
    '''Keys other than the record's plain attributes (e.g. objects for ``args`` or ``exc_info``) are dropped.'''
    rec = pyrolog.recordFromDict({'msg': 'm %s', 'args': ('x',), 'exc_info': ('a', 'b', 'c'), 'other': 1})
    assert not rec.args and rec.exc_info is None and not hasattr(rec, 'other')


def test_monitorRefusesPickledTail(daemon, tmp_path):
    '''The monitor reading the tail of a logger which sends a pickle reports an error and does not run it.'''
    uri = str(daemon.register(PickleTail(tmp_path / 'marker')))
    lines = monitor._query_job_log(uri, 10, 5)
    assert len(lines) == 1 and lines[0].startswith('<ERROR')
    assert not (tmp_path / 'marker').exists()


def test_monitorReadsTail(receiver):
    '''The monitor reads and formats the tail of a receiver.'''
    uri, tail = receiver
    tail.emit(logging.makeLogRecord({'msg': 'model started', 'levelname': 'INFO', 'levelno': 20, 'filename': 'm.py', 'lineno': 7}))
    [line] = monitor._query_job_log(uri, 10, 5)
    assert line.endswith('INFO m.py:7 model started')


def test_unreachableReceiverDoesNotSlowLogging():
    '''With the receiver gone, logging does not wait: 1000 calls take under 1 s (each waited for the Pyro timeout).'''
    from mupif.tests.test_modelserver import availablePort
    sender = logging.getLogger('test-pyrolog-gone')
    sender.propagate = False
    handler = pyrolog.PyroLogHandler(uri=f'PYRO:gone@127.0.0.1:{availablePort(9600, 9699)}')
    handler.flushTimeout = 0.5
    sender.addHandler(handler)
    try:
        t0 = time.time()
        for i in range(1000):
            sender.warning('record %d', i)
        assert time.time() - t0 < 1
        # the records are dropped once the first send has failed: at once on Linux, after about 2 s on Windows
        # (which tries a refused local connection again before giving up)
        deadline = time.time() + 15
        while handler.dropped == 0 and time.time() < deadline:
            time.sleep(0.05)
        assert handler.dropped > 0
    finally:
        sender.removeHandler(handler)
        handler.close()


def test_droppedRecordsReported(receiver):
    '''Records dropped (queue full) are counted, and reported to the receiver with the next record sent.'''
    uri, tail = receiver
    handler = pyrolog.PyroLogHandler(uri=uri)
    handler._drop(7)
    sender = logging.getLogger('test-pyrolog-dropped')
    sender.propagate = False
    sender.addHandler(handler)
    try:
        sender.warning('after the gap')
    finally:
        sender.removeHandler(handler)
        handler.close()
    msgs = [r.getMessage() for r in tail.buf]
    assert msgs == ['7 log records were not sent (the receiver did not answer, or too many records)', 'after the gap']


@Pyro5.api.expose
class SlowReceiver:
    'A receiver taking 50 ms per record (a busy workflow, a slow network).'
    def __init__(self): self.n = 0
    def handleRecord(self, d):
        time.sleep(0.05)
        self.n += 1


def test_slowReceiverDoesNotSlowLogging():
    '''Logging does not wait for a slow receiver: 100 calls take well under the 5 s the receiver needs (they took that long).'''
    import threading
    daemon = Pyro5.api.Daemon(host='127.0.0.1')
    rx = SlowReceiver()
    uri = daemon.register(rx)
    threading.Thread(target=daemon.requestLoop, daemon=True).start()
    sender = logging.getLogger('test-pyrolog-slow')
    sender.propagate = False
    handler = pyrolog.PyroLogHandler(uri=str(uri))
    handler.flushTimeout = 0.2
    sender.addHandler(handler)
    try:
        t0 = time.time()
        for i in range(100):
            sender.warning('record %d', i)
        assert time.time() - t0 < 0.5
    finally:
        sender.removeHandler(handler)
        handler.close()
        daemon.shutdown()
    assert 0 < rx.n < 100  # it got some, the rest is still queued
