import logging
import Pyro5
import Pyro5.api
import sys
import time
import threading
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


class PyroLogHandler(logging.StreamHandler):
    """
    Handler which sends records over Pyro; there is no formatting happening on this side of the logger,
    it only sends the record's attributes (see :func:`recordToDict`) over to the PyroLogReceiver side, which
    forwards the record to the logger on the remote side. That is where formatting happens.

    The handler should be set up automatically when MUPIF_LOG_PYRO is set.

    The *tag* is currently unused, but something similar should be used (and added to the formatter on
    the remote side) so that records are identified with their originating machine and model.
    """
    def __init__(self, *, uri):
        self.uri = uri
        self.remoteLog = Pyro5.api.Proxy(uri)
        self.lock = threading.Lock()
        super().__init__()

    def emit(self, record):
        '''
        Send the record to the receiver, as a dictionary of its attributes (see :func:`recordToDict`).

        :param logging.LogRecord record: the record
        '''
        try:
            d = recordToDict(record)
            with self.lock:
                self.remoteLog._pyroClaimOwnership()
                self.remoteLog.handleRecord(d)
        except Exception:
            self.handleError(record)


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
