import logging
import Pyro5
import Pyro5.api
import sys
import time
import threading
import queue
import itertools
import collections


#: attributes of a :class:`logging.LogRecord` sent over the wire (see :func:`recordToDict`), with their types
RECORD_FIELDS = {
    'name': str, 'msg': str, 'levelname': str, 'levelno': int, 'pathname': str, 'filename': str, 'module': str,
    'lineno': int, 'funcName': str, 'created': float, 'msecs': float, 'relativeCreated': float, 'thread': int,
    'threadName': str, 'process': int, 'processName': str, 'exc_text': str, 'stack_info': str,
}


def recordToDict(record):
    '''
    Convert a log record to a dictionary of plain values, to be sent to another process.

    The message is formatted with its arguments here, and the exception (if any) is formatted to text: the receiver
    gets strings and numbers only, never objects (log records used to be pickled, which let the sender run code in
    the receiver).

    :param logging.LogRecord record: the record
    :return: the attributes listed in :data:`RECORD_FIELDS` (those which are not None)
    :rtype: dict
    '''
    d = {}
    for k, t in RECORD_FIELDS.items():
        if k == 'msg': v = record.getMessage()
        elif k == 'exc_text':
            v = record.exc_text
            if v is None and record.exc_info: v = logging.Formatter().formatException(record.exc_info)
        else: v = getattr(record, k, None)
        if v is not None: d[k] = v if isinstance(v, t) else t(v)
    return d


def recordFromDict(d):
    '''
    Rebuild a log record from a dictionary made by :func:`recordToDict` in another process (which need not be
    trusted): only the keys of :data:`RECORD_FIELDS` are taken, converted to their types.

    :param dict d: the dictionary
    :return: the record
    :rtype: logging.LogRecord
    :raises ValueError: *d* is not such a dictionary; this includes the pickled records sent by mupif before 2.4
        (bytes, which arrive as a dictionary with ``data`` and ``encoding``), which are refused
    '''
    if not isinstance(d, dict) or 'msg' not in d:
        if isinstance(d, (bytes, dict)):
            raise ValueError('Refusing a log record which is not a dictionary of its attributes (pickled records, sent by mupif before 2.4, are not accepted).')
        raise ValueError(f'Refusing a log record of type {type(d).__name__}: a dictionary of its attributes is expected.')
    clean = {}
    for k, t in RECORD_FIELDS.items():
        if (v := d.get(k)) is None: continue
        try: clean[k] = v if isinstance(v, t) else t(v)
        except (TypeError, ValueError): raise ValueError(f'Log record attribute {k}={v!r} is not a {t.__name__}.')
    return logging.makeLogRecord(clean)


class PyroLogHandler(logging.Handler):
    """
    Handler which sends records over Pyro; there is no formatting happening on this side of the logger,
    it only sends the record's attributes (see :func:`recordToDict`) over to the PyroLogReceiver side, which
    forwards the record to the logger on the remote side. That is where formatting happens.

    The handler should be set up automatically when MUPIF_LOG_PYRO is set.

    Records are sent by a thread of the handler: logging never waits for the network. (Each record used to be sent
    in the logging call itself, so a slow or vanished receiver -- the workflow ended, its machine unreachable --
    slowed every log call of the model down, by the Pyro timeout.) Records wait in a queue of :attr:`queueSize`; when
    it is full, or while the receiver does not answer, records are dropped. After a failed send the receiver is
    tried again after a pause, doubled after each failure up to :attr:`maxBackoff` seconds; the number of dropped
    records is then reported in a warning. :meth:`flush` (called by :func:`logging.shutdown` at exit) waits a while
    for the queue to be sent.

    The *tag* is currently unused, but something similar should be used (and added to the formatter on
    the remote side) so that records are identified with their originating machine and model.

    :param str uri: URI of the :class:`PyroLogReceiver`
    """
    #: records waiting to be sent, at most
    queueSize = 10000
    #: seconds a send may take
    sendTimeout = 5.
    #: longest pause between tries of a receiver which does not answer (seconds)
    maxBackoff = 60.
    #: seconds :meth:`flush` waits for the queue to be sent
    flushTimeout = 5.

    def __init__(self, *, uri):
        super().__init__()
        self.uri = uri
        self._queue = queue.Queue(maxsize=self.queueSize)
        #: records dropped since the last report
        self.dropped = 0
        self._droppedLock = threading.Lock()
        self._closed = threading.Event()
        self._sender = threading.Thread(target=self._send, daemon=True, name=f'pyrolog-sender:{uri}')
        self._sender.start()

    def _drop(self, n=1):
        with self._droppedLock:
            self.dropped += n

    def emit(self, record):
        '''
        Queue the record for sending, as a dictionary of its attributes (see :func:`recordToDict`); never waits.

        Records logged by the sending thread itself (e.g. by Pyro) are not sent.

        :param logging.LogRecord record: the record
        '''
        if record.thread == self._sender.ident:
            return
        try:
            self._queue.put_nowait(recordToDict(record))
        except queue.Full:
            self._drop()
        except Exception:
            self.handleError(record)

    def _send(self):
        """The sending thread: sends queued records, pausing after failures (see the class documentation)."""
        proxy = None
        backoff, retryAt = 0., 0.
        while True:
            d = self._queue.get()
            try:
                if d is None:
                    return
                if time.monotonic() < retryAt:
                    self._drop()
                    continue
                dropped = 0
                try:
                    if proxy is None:
                        proxy = Pyro5.api.Proxy(self.uri)
                        proxy._pyroTimeout = self.sendTimeout
                    with self._droppedLock:
                        dropped, self.dropped = self.dropped, 0
                    if dropped:
                        proxy.handleRecord(recordToDict(logging.makeLogRecord({
                            'name': __name__, 'levelno': logging.WARNING, 'levelname': 'WARNING',
                            'msg': f'{dropped} log records were not sent (the receiver did not answer, or too many records)'})))
                    proxy.handleRecord(d)
                    backoff = 0.
                except Exception as e:
                    self._drop(1 + dropped)
                    if backoff == 0.:
                        sys.stderr.write(f'Remote log receiver {self.uri} unreachable ({e}); records are dropped meanwhile\n')
                    backoff = min(max(2 * backoff, 1.), self.maxBackoff)
                    retryAt = time.monotonic() + backoff
                    if proxy is not None:
                        proxy._pyroRelease()
                    proxy = None
            finally:
                self._queue.task_done()

    def flush(self):
        """Wait (at most :attr:`flushTimeout` seconds) until the queued records are sent or dropped."""
        t0 = time.monotonic()
        while self._queue.unfinished_tasks and time.monotonic() - t0 < self.flushTimeout and self._sender.is_alive():
            time.sleep(0.01)

    def close(self):
        """Send what is queued (see :meth:`flush`), then stop the sending thread."""
        if not self._closed.is_set():
            self._closed.set()
            self.flush()
            try:
                self._queue.put_nowait(None)
            except queue.Full:
                pass
        super().close()


@Pyro5.api.expose
class PyroLogReceiver(object):
    """
    Receives LogRecords from remote PyroLogHandler and dispatches them to the local logging system.
    Formatting happens as configured locally.

    Optionally takes *tailHandler* (an instance of TailLogHandler) to which it will dispatch the *tail* call.
    The tailHandler must be installed as handler in the logging system separately, e.g. as::

    tailHandler=TailLogHandler(capacity=1000)
    root=logging.getLogger()
    root.addHandler(tailHandler) # receive all log messages
    rx=PyroLogReceiver(tailHandler=tailHandler)
    """
    def __init__(self, tailHandler=None):
        self.log = logging.getLogger('PyroLogReceiver')
        if tailHandler is None: tailHandler=TailLogHandler()
        self.tailHandler = tailHandler

    def handleRecord(self, recDict):
        '''
        Dispatch a record received from a :class:`PyroLogHandler` to the local logging system; the address of the
        sender is prepended to its process name.

        :param dict recDict: the record's attributes (see :func:`recordToDict`)
        :raises ValueError: *recDict* is not such a dictionary (see :func:`recordFromDict`)
        '''
        rec = recordFromDict(recDict)
        if Pyro5.callcontext.current_context.client:
            rec.processName=Pyro5.callcontext.current_context.client_sock_addr[0]+':'+rec.processName
        self.log.handle(rec)

    def tail(self, num=-1, raw=False):
        '''
        See :meth:`TailLogHandler.tail`.
        '''
        return self.tailHandler.tail(num=num, raw=raw)


class TailLogHandler(logging.Handler):
    """
    When installed as handler, keeps last *capacity* messages, which can be obtained via *tail*.
    """
    def __init__(self, capacity=1000):
        super().__init__()
        self.buf = collections.deque([], maxlen=capacity)

    def emit(self, record):
        self.buf.append(record)

    def tail(self, num=-1, raw=False):
        '''
        Return the last records.

        :param int num: number of records; all kept records if not positive
        :param bool raw: return the records as dictionaries of their attributes (see :func:`recordToDict`;
            rebuild them with :func:`recordFromDict`) rather than as formatted strings
        :return: the records, oldest first
        :rtype: list[str] or list[dict]
        '''
        # everything
        if num <= 0:
            b = self.buf
        # slice only
        else:
            b = itertools.islice(self.buf, max(0, len(self.buf)-num), None)
        if raw:
            return [recordToDict(rec) for rec in b]
        else:
            return [self.format(rec) for rec in b]


if __name__ == '__main__':
    #
    # 1. run the receiver with "python pyrolog.py --server"; it will display its URI, leave it running
    #
    # 2. run the client with "python pyrolog PYRO:obj_a9592911d4af4e99b5c73ecf9c5e7a87@127.0.0.1:46119";
    #    It will log 3 messages to the remote end.
    #

    Pyro5.configure.PYRO_SERVERTYPE = 'multiplex'
    Pyro5.configure.SERIALIZER = 'serpent'
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('--server',action='store_true',help='Run as server',default=False)
    parser.add_argument('URI_PATH',nargs='?',default='/tmp/mupif-pyro-uri.txt')
    args=parser.parse_args()
    from contextlib import contextmanager
    import os

    @contextmanager
    def uriFile(path,uri):
        import os
        f=open(path,'w')
        f.write(uri)
        f.close()
        try: yield
        finally: os.remove(path)
    if args.server:
        os.environ['MUPIF_LOG_PROCESSNAME']='log-server'
        import mupif as mp
        daemon = mp.pyroutil.getDaemon()
        recvr = PyroLogReceiver()
        uri = daemon.register(recvr)
        log=logging.getLogger()
        log.warning(f'Writing URI {str(uri)} to {args.URI_PATH}')
        with uriFile(args.URI_PATH,str(uri)):
            while True: time.sleep(1)
    else:
        # importing mupif with those env vars will set process name nad logging level
        # but we could do that witout mupif as well by hand
        # via logging.basicConfig(level=logging.DEBUG) and multiprocessing.current_process().name='remote-logger'
        os.environ['MUPIF_LOG_PROCESSNAME']='remote-logger'
        os.environ['MUPIF_LOG_LEVEL']='DEBUG'
        import mupif as mp
        log = logging.getLogger()
        log.info(f'Reading remote log URI from {args.URI_PATH}')
        uri=open(args.URI_PATH,'r').read()
        log.info(f'URI is {uri}')
        pyroHandler = PyroLogHandler(uri=uri)
        log.addHandler(pyroHandler)
        log.info('This is being logged over Pyro as info')
        time.sleep(.5)
        log.warning('This is being logged over Pyro as warning')
        time.sleep(.5)
        log.error('This is being logged over Pyro as error')
        time.sleep(.5)
