#           MuPIF: Multi-Physics Integration Framework
#               Copyright (C) 2010-2014 Borek Patzak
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
import os
import re
import Pyro5
import Pyro5.api
import Pyro5.errors
import Pyro5.nameserver
import Pyro5.protocol
import Pyro5.socketutil
import ipaddress
import zlib
import ssl
import typing
from dataclasses import dataclass
from typing import Optional
import socket
import getpass
import subprocess
import threading
import logging
import time
import json
import atexit
import signal
import collections
import random
import urllib.parse
import os.path
import deprecated
from . import model
from . import modelserverbase
from . import util
from . import apierror
from .pyrofile import PyroFile
import pydantic
log = logging.getLogger()

Pyro5.config.SERIALIZER = "serpent"
# Pyro4.config.THREADPOOL_SIZE=100
Pyro5.config.SERVERTYPE = "multiplex"

Pyro5.config.COMMTIMEOUT = 60

#: default of the largest Pyro message accepted or sent (``MUPIF_MAX_MESSAGE``): 1 GiB
DEFAULT_MAX_MESSAGE = 2**30


class _BoundedZlib:
    """
    Stands for :mod:`zlib` in :mod:`Pyro5.protocol`: decompresses a received message only up to
    ``Pyro5.config.MAX_MESSAGE_SIZE`` bytes.

    Pyro checks the size of a message before decompressing it, so a small compressed message (any peer
    may set the compression flag) could expand to any size in the receiver's memory. Everything else is
    the real :mod:`zlib`.
    """
    def __getattr__(self, name):
        return getattr(zlib, name)

    @staticmethod
    def decompress(data):
        limit = Pyro5.config.MAX_MESSAGE_SIZE
        d = zlib.decompressobj()
        out = d.decompress(data, limit + 1)
        if len(out) > limit or d.unconsumed_tail:
            raise Pyro5.errors.ProtocolError(f'decompressed message too large (more than {limit} bytes, MUPIF_MAX_MESSAGE)')
        out += d.flush()
        if len(out) > limit:
            raise Pyro5.errors.ProtocolError(f'decompressed message too large (more than {limit} bytes, MUPIF_MAX_MESSAGE)')
        return out


def setMessageLimit(limit=None):
    """
    Set the largest Pyro message this process accepts and sends, also after decompression.

    Called when mupif is imported, with the limit from ``MUPIF_MAX_MESSAGE`` (bytes, default
    :data:`DEFAULT_MAX_MESSAGE`). Larger data go as files (:class:`mupif.PyroFile`, heavy data), in chunks.

    :param int limit: bytes; None: from the environment
    """
    if limit is None:
        limit = int(os.environ.get('MUPIF_MAX_MESSAGE', DEFAULT_MAX_MESSAGE))
    Pyro5.config.MAX_MESSAGE_SIZE = limit
    if not isinstance(Pyro5.protocol.zlib, _BoundedZlib):
        Pyro5.protocol.zlib = _BoundedZlib()


setMessageLimit()


#: environment variables configuring Pyro TLS (see :func:`configureTLS`)
TLS_ENV = ('MUPIF_SSL_CERT', 'MUPIF_SSL_KEY', 'MUPIF_SSL_CA', 'MUPIF_SSL_CHECK_HOSTNAME')


@dataclass(frozen=True)
class TLSConfig:
    """The TLS configuration of this process (see :func:`configureTLS`)."""
    #: certificate of the process (PEM; may contain the key too)
    cert: str
    #: its private key (PEM), or None if in *cert*
    key: Optional[str]
    #: certificate of the deployment's CA (PEM): the only one trusted
    ca: str
    #: clients check that the server's certificate names the address they connect to
    checkHostname: bool = True

    def environment(self) -> dict[str, str]:
        """The ``MUPIF_SSL_*`` variables giving this configuration (for processes started by this one)."""
        env = {'MUPIF_SSL_CERT': self.cert, 'MUPIF_SSL_CA': self.ca, 'MUPIF_SSL_CHECK_HOSTNAME': '1' if self.checkHostname else '0'}
        if self.key:
            env['MUPIF_SSL_KEY'] = self.key
        return env

    def files(self) -> list[str]:
        """The files of this configuration."""
        return [f for f in (self.cert, self.key, self.ca) if f]


#: what :func:`configureTLS` set up: (config, server context, client context), or None
_tls: Optional[tuple] = None
#: Pyro's own :func:`Pyro5.socketutil.get_ssl_context`, used while MuPIF does not configure TLS
_pyroGetSslContext = Pyro5.socketutil.get_ssl_context


class _DeferredHandshakeContext(ssl.SSLContext):
    """
    A server context whose sockets do the TLS handshake at their first read or write, not in ``accept()``.

    Pyro wraps its listening socket, and the sockets it accepts inherit ``do_handshake_on_connect``: with the
    default (True), ``accept()`` waits for the client's handshake. Pyro accepts in one thread (or in the
    single loop of a multiplex server), so a client which connects and sends nothing -- no certificate is
    needed for that -- stopped every other connection until it went away. Deferred, the handshake of a thread
    server runs in the thread serving the connection: as without TLS, a silent connection holds that thread only.

    A multiplex server (jobs, :func:`runNameserverBg`) reads Pyro's handshake message right after accepting, in
    its single loop: a silent connection holds it up until it closes or ``COMMTIMEOUT`` passes, with or without
    TLS. This is not changed here.
    """
    def wrap_socket(self, sock, server_side=False, do_handshake_on_connect=True, *args, **kw):
        return super().wrap_socket(sock, server_side, False if server_side else do_handshake_on_connect, *args, **kw)


def tlsContexts(cfg: TLSConfig) -> tuple[ssl.SSLContext, ssl.SSLContext]:
    """
    Return the server and client TLS contexts of *cfg*.

    Both trust the deployment's CA only (Pyro's own contexts also trust the system's public CAs, so a
    peer with any publicly issued certificate would be accepted), require TLS 1.2 at least, and require
    the peer's certificate: the server requires a client certificate, and the client checks the server's
    certificate, and its host name or address unless :attr:`TLSConfig.checkHostname` is False.

    :raises FileNotFoundError: a file does not exist
    :raises ValueError: a file is not a certificate or key, or the key does not match the certificate (OpenSSL's
                        own message does not say which file)
    """
    for f, what in ((cfg.cert, 'certificate'), (cfg.key, 'key'), (cfg.ca, 'CA certificate')):
        if f and not os.path.isfile(f):
            raise FileNotFoundError(f'{what} {f} not found')
    server = _DeferredHandshakeContext(ssl.PROTOCOL_TLS_SERVER)
    client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    for ctx in server, client:
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        try:
            ctx.load_cert_chain(cfg.cert, cfg.key or None)
        except ssl.SSLError as e:
            raise ValueError(f'certificate {cfg.cert} with key {cfg.key or "(in the certificate file)"} not usable ({e}): '
                             'not PEM, or the key does not belong to the certificate') from e
        try:
            ctx.load_verify_locations(cafile=cfg.ca)
        except ssl.SSLError as e:
            raise ValueError(f'CA certificate {cfg.ca} not usable ({e})') from e
    server.verify_mode = ssl.CERT_REQUIRED
    client.check_hostname = cfg.checkHostname
    client.verify_mode = ssl.CERT_REQUIRED
    return server, client


def _getSslContext(servercert: str = "", serverkey: str = "", clientcert: str = "", clientkey: str = "",
                   cacerts: str = "", keypassword: str = "") -> ssl.SSLContext:
    """Stands for :func:`Pyro5.socketutil.get_ssl_context`: the contexts of :func:`configureTLS` if it is in effect."""
    if _tls is None:
        return _pyroGetSslContext(servercert=servercert, serverkey=serverkey, clientcert=clientcert,
                                  clientkey=clientkey, cacerts=cacerts, keypassword=keypassword)
    return _tls[1] if servercert else _tls[2]


def _flag(value: str, name: str) -> bool:
    v = value.strip().lower()
    if v in ('1', 'true', 'yes', 'on'):
        return True
    if v in ('0', 'false', 'no', 'off'):
        return False
    raise ValueError(f'{name} must be 0 or 1 (not {value!r})')


def configureTLS(cert: Optional[str] = None, key: Optional[str] = None, ca: Optional[str] = None,
                 checkHostname: bool = True) -> Optional[TLSConfig]:
    """
    Make all Pyro connections of this process use TLS with certificates on both sides, or stop doing so.

    With TLS, the nameserver, the daemons (servers, models, files) and the proxies of this process accept
    only peers holding a certificate issued by the CA *ca*, and present *cert* to them; data are
    encrypted. All processes of a deployment must use TLS or none: a process without it cannot talk to
    one with it. Certificates are made by :mod:`mupif.tlscerts` (``mupif-cli tls``).

    Called when mupif is imported, from the environment (:data:`TLS_ENV`): ``MUPIF_SSL_CERT``,
    ``MUPIF_SSL_KEY`` (unless the key is in the certificate file), ``MUPIF_SSL_CA``, and
    ``MUPIF_SSL_CHECK_HOSTNAME=0`` to accept a server certificate of the CA whatever address it names
    (for nodes whose address is not known when the certificate is issued). Nothing set: TLS is off (the
    default; e.g. a deployment inside a VPN), and Pyro's own ``PYRO_SSL*`` settings, if any, apply.

    Jobs started by a model or execution server get the configuration of the server
    (:func:`tlsEnvironment`). Call this before the first Pyro connection or daemon of the process: Pyro
    caches nothing then, but daemons started before keep listening without TLS.

    :param cert: certificate of this process (PEM); None (and *ca* None): TLS off
    :param key: its private key (PEM), None if it is in *cert*
    :param ca: certificate of the deployment's CA (PEM)
    :param checkHostname: clients check the server's address against its certificate
    :return: the configuration in effect, or None (off)
    :raises ValueError: only one of *cert* and *ca* given, or a file not usable (see :func:`tlsContexts`)
    :raises FileNotFoundError: a file is missing
    """
    global _tls
    if cert is None and ca is None:
        # only what configureTLS turned on is turned off: Pyro's own PYRO_SSL* settings, if any, stay in effect
        # (they used to be switched off by the call made when mupif is imported)
        if _tls is not None:
            log.info('Pyro TLS off')
            _tls = None
            Pyro5.socketutil.get_ssl_context = _pyroGetSslContext
            Pyro5.config.SSL = False
            Pyro5.config.SSL_REQUIRECLIENTCERT = False
            Pyro5.config.SSL_SERVERCERT = Pyro5.config.SSL_CLIENTCERT = ''
            Pyro5.config.SSL_SERVERKEY = Pyro5.config.SSL_CLIENTKEY = ''
            Pyro5.config.SSL_CACERTS = ''
        return None
    if not cert or not ca:
        raise ValueError('Pyro TLS needs both a certificate (MUPIF_SSL_CERT) and the CA certificate (MUPIF_SSL_CA)')
    cfg = TLSConfig(cert=os.path.abspath(cert), key=os.path.abspath(key) if key else None, ca=os.path.abspath(ca), checkHostname=checkHostname)
    server, client = tlsContexts(cfg)
    _tls = (cfg, server, client)
    Pyro5.socketutil.get_ssl_context = _getSslContext
    # Pyro uses TLS when SSL is set, and passes SSL_SERVERCERT to tell a server context from a client one
    Pyro5.config.SSL = True
    Pyro5.config.SSL_REQUIRECLIENTCERT = True
    Pyro5.config.SSL_SERVERCERT = Pyro5.config.SSL_CLIENTCERT = cfg.cert
    Pyro5.config.SSL_SERVERKEY = Pyro5.config.SSL_CLIENTKEY = cfg.key or ''
    Pyro5.config.SSL_CACERTS = cfg.ca
    log.info(f'Pyro TLS on: certificate {cfg.cert}, CA {cfg.ca}, host names {"checked" if checkHostname else "not checked"}')
    return cfg


def configureTLSFromEnvironment(env: Optional[typing.Mapping[str, str]] = None) -> Optional[TLSConfig]:
    """
    Call :func:`configureTLS` with the ``MUPIF_SSL_*`` variables of *env* (default: ``os.environ``).

    :raises RuntimeError: the variables are incomplete or name unusable files (the message names them)
    """
    env = os.environ if env is None else env
    cert, key, ca = (env.get(n) or None for n in TLS_ENV[:3])
    try:
        check = _flag(env.get('MUPIF_SSL_CHECK_HOSTNAME', '1'), 'MUPIF_SSL_CHECK_HOSTNAME')
        if cert is None and ca is None and key is not None:
            raise ValueError('MUPIF_SSL_KEY is set, but not MUPIF_SSL_CERT and MUPIF_SSL_CA')
        return configureTLS(cert, key, ca, checkHostname=check)
    except (ValueError, OSError, ssl.SSLError) as e:
        raise RuntimeError(f'Pyro TLS (MUPIF_SSL_CERT={cert}, MUPIF_SSL_KEY={key}, MUPIF_SSL_CA={ca}): {e}') from e


def tlsConfig() -> Optional[TLSConfig]:
    """The TLS configuration in effect (:func:`configureTLS`), or None."""
    return None if _tls is None else _tls[0]


def tlsEnvironment() -> dict[str, str]:
    """The ``MUPIF_SSL_*`` variables of the configuration in effect (empty if TLS is off), for processes started by this one."""
    return {} if _tls is None else _tls[0].environment()


configureTLSFromEnvironment()

import importlib.resources


from dataclasses import dataclass
from typing import Optional


# pyro5 nameserver metadata
class _NS_METADATA:
    jobmanager = "type:jobmanager"
    #: execution servers (mupif.executionserver): run any model of a registry, given by its ID; not
    #: tagged as jobmanager, so that clients unaware of them never ask them for a job without a model ID
    executionserver = "type:executionserver"
    appserver = "type:appserver"
    #: the model server's preAllocate tickets work remotely (they expire, and are recognised when sent
    #: back over Pyro); clients must not call preAllocate remotely on servers without this tag
    tickets = "mupif:tickets-v2"
    #: prefix of the tag carrying the ID of the model a model server serves (its model metadata ``ID``):
    #: model servers registered under different names but serving the same model share this tag
    modelID = "ModelID:"
    network = "network:"  # plus JSON


def runNameserverBg(nshost=None, nsport=None):
    """
    Start a Pyro nameserver in a background thread of this process.

    :param nshost: address to listen on (default: see :func:`locateNameserver`)
    :param nsport: port (default: see :func:`locateNameserver`)
    :return: ``(host, port, thread, daemon)``: where it listens (*port* an int), the thread running it, its daemon
             (``daemon.shutdown()`` stops it)

    (It used to rename the calling thread, return None as the thread and the port as a string, and to set
    ``Pyro5.configure.*`` attributes which Pyro does not read.)
    """
    log.debug(Pyro5.config.dump())
    nshost, nsport, nssrc = locateNameserver(nshost, nsport, server=True)
    log.info(f"Starting nameserver on {nshost}:{nsport} (via {nssrc})")
    nsUri, nsDaemon, nsBroadcast = Pyro5.nameserver.start_ns(nshost, nsport)

    def _nsBg():
        try:
            nsDaemon.requestLoop()
        finally:
            nsDaemon.close()
            if nsBroadcast is not None:
                nsBroadcast.close()
    thread = threading.Thread(target=_nsBg, daemon=True, name='mupif-nameserver')
    thread.start()
    h, p = nsDaemon.locationStr.rsplit(':', 1)  # handles both ipv4 and ipv6
    log.info(f'Nameserver up at {h}:{p}')
    NameserverBg = collections.namedtuple('NameserverBg', ['host', 'port', 'thread', 'daemon'])
    return NameserverBg(host=h, port=int(p), thread=thread, daemon=nsDaemon)


def locateNameserver(nshost=None, nsport=0, server=False, return_src=False):
    def fromFile(f):
        s = urllib.parse.urlsplit('//'+open(f, 'r').readlines()[0].strip())
        log.info(f'Using {f} → nameserver {s.hostname}:{s.port}')
        return s.hostname, s.port, f'file://{os.path.abspath(f)}'
    # 1. set from arguments passed

    # for the server, 0.0.0.0 binds all local interfaces
    # for the client, 0.0.0.0 is meaningless
    # if nshost=='0.0.0.0' or nshost=='::':
    #    if server: return nshost,nsport
    #    else: return None,nsport
    if nshost is not None:
        log.info(f'Using nameserver arguments {nshost}:{nsport}')
        return nshost, nsport, 'explicit'

    # 2. set from MUPIF_NS env var
    if nshp := os.environ.get('MUPIF_NS', None):
        s = urllib.parse.urlsplit('//'+nshp)
        log.info(f'Using MUPIF_NS environment variable → nameserver {s.hostname}:{s.port}')
        return s.hostname, s.port, 'env:MUPIF_NS'
    # 3. from MUPIF_NS in cwd
    if os.path.exists(nshp := os.getcwd()+'/MUPIF_NS'):
        return fromFile(nshp)
    # 4. set from MUPIF_NS *file* in mupif module directory
    import mupif
    if os.path.exists(nshp := os.path.dirname(mupif.__file__)+'/MUPIF_NS'):
        return fromFile(nshp)
    # 4. set from XDG user-config file (~/.config/MUPIF_NS on linux)
    try:
        import appdirs
        if os.path.exists(nshp := (appdirs.user_config_dir()+'/MUPIF_NS')):
            return fromFile(nshp)
    except ImportError:
        log.warning('Module appdirs not installed, not using user-level MUPIF_NS config file.')
    if server:
        log.warning('Falling back to 127.0.0.1:9090 for nameserver (server).')
        return '127.0.0.1', 9090, 'fallback-server'
    else:
        log.warning('Falling back to 0.0.0.0:0 for nameserver (client).')
        return None, 0, 'fallback-client'


def _keepNameForTLS(host: str, peer: str) -> bool:
    """
    Whether :func:`connectNameserver` keeps the host *name* of the nameserver rather than the address *peer* it answered at.

    It replaces a name by the address that answered, as Pyro tries only the first address of a name. With TLS and
    host name checks (:func:`configureTLS`), the client checks the nameserver's certificate against what it connects
    to: a certificate naming the host by its DNS name failed against the address. The name is therefore kept when
    Pyro would connect to *peer* anyway (its first address).
    """
    cfg = tlsConfig()
    if cfg is None or not cfg.checkHostname:
        return False
    try:
        ipaddress.ip_address(host)
        return False
    except ValueError:
        pass
    try:
        return Pyro5.socketutil.get_ip_address(host) == ipaddress.ip_address(peer.split('%')[0])
    except (OSError, ValueError):
        return False


@deprecated.deprecated('renamed to connectNameserver')
def connectNameServer(*args, **kw): return connectNameserver(*args, **kw)


@pydantic.validate_call
def connectNameserver(nshost: Optional[str] = None, nsport: int = 0, timeOut: float = 3.0) -> Pyro5.client.Proxy:
    """
    Connects to a NameServer.

    A host name may resolve to several addresses (``localhost`` typically to ``::1`` and ``127.0.0.1``), while the
    nameserver listens on one of them only. Pyro itself tries the first address only, so the connection is
    pre-checked with :func:`socket.create_connection`, which tries them all, and Pyro is given the address that
    answered.

    :param str nshost: host name or IP address of the nameserver
    :param int nsport: Nameserver port.
    :param float timeOut: Waiting time for response in seconds
    :return: NameServer
    :rtype: Pyro5.naming.Nameserver
    :raises Exception: When can not connect to a LISTENING port of nameserver
    """

    if nshost == '0.0.0.0' or nshost == '::':
        nshost = None

    nshost, nsport, nssrc = locateNameserver(nshost, nsport)

    if nshost is not None and nsport != 0:
        try:
            conn = socket.create_connection((nshost, nsport), timeout=timeOut)
            log.debug(f'Connection to {nshost}:{nsport} is possible.')
            peer = conn.getpeername()[0]
            conn.close()
            if peer != nshost:
                if _keepNameForTLS(nshost, peer):
                    log.debug(f'Nameserver host {nshost} answered at {peer}, where Pyro connects: keeping the name (TLS host name check).')
                else:
                    log.debug(f'Nameserver host {nshost} answered at {peer}; using that address.')
                    nshost = peer
        except Exception:
            log.exception(f'Socket pre-check failed: can not connect to a LISTENING port of nameserver on {nshost}:{nsport}. Does a firewall block INPUT or OUTPUT on the port?')
            raise

    # locate nameserver
    try:
        ns = Pyro5.api.locate_ns(host=nshost, port=int(nsport))
        log.debug(f"Connected to NameServer on {nshost}:{nsport}. Pyro5 version on your localhost is {Pyro5.__version__}.")
    except Exception:
        log.exception(f"Unable to locate nameserver at {nshost}:{nsport}. Is the NameServer running? Runs the NameServer on the same Pyro version as this version {Pyro5.__version__}? Exiting.")
        raise
    return ns


#: shared daemons (see :func:`getDaemon`), keyed by host name (local IP address): (daemon, thread
#: running its request loop). Exclusive daemons are never stored here.
_daemons: dict[str, tuple[Pyro5.api.Daemon, threading.Thread]] = {}
#: guards :data:`_daemons`: threads asking for the shared daemon at the same moment get the same one
_daemonsLock = threading.Lock()


def _daemonRunning(daemon: Pyro5.api.Daemon, thread: threading.Thread) -> bool:
    """
    Tell whether a daemon still serves requests: its request loop runs and it is not closed.

    ``Daemon.shutdown()`` waits for the request loop to end and then closes the daemon, which sets
    its ``transportServer`` to None.
    """
    return thread.is_alive() and daemon.transportServer is not None


#: Pyro server types (``Pyro5.config.SERVERTYPE``)
SERVER_TYPES = ('thread', 'multiplex')
#: guards the temporary change of ``Pyro5.config.SERVERTYPE`` in :func:`_newDaemon`
_serverTypeLock = threading.Lock()


def serverDaemonType() -> str:
    """
    Return the Pyro server type of the daemons of model and execution servers: ``MUPIF_PYRO_SERVERTYPE``, default
    ``thread``.

    A *thread* server handles each connection in its own thread, so one slow request (``allocateJob`` waiting for
    a job to start, or for a model package to be installed) does not hold up the others; a *multiplex* server
    handles one request at a time. Models (jobs) keep the type of ``Pyro5.config.SERVERTYPE`` (``multiplex``):
    model code need not be thread-safe.

    :rtype: str
    :raises ValueError: an unknown type in ``MUPIF_PYRO_SERVERTYPE``
    """
    t = os.environ.get('MUPIF_PYRO_SERVERTYPE', 'thread')
    if t not in SERVER_TYPES:
        raise ValueError(f'MUPIF_PYRO_SERVERTYPE must be one of {SERVER_TYPES} (not {t!r})')
    return t


def _newDaemon(host, serverType=None) -> Pyro5.api.Daemon:
    """
    Return a new daemon listening on *host*, of the Pyro server type *serverType*.

    Pyro takes the type from ``Pyro5.config.SERVERTYPE`` when the daemon is created: it is set for that moment
    only (under a lock), the global setting is kept.

    :param str host: local address
    :param str serverType: ``thread`` or ``multiplex``; None: ``Pyro5.config.SERVERTYPE``
    """
    if serverType is None or serverType == Pyro5.config.SERVERTYPE:
        return Pyro5.api.Daemon(host=host)
    if serverType not in SERVER_TYPES:
        raise ValueError(f'Pyro server type must be one of {SERVER_TYPES} (not {serverType!r})')
    with _serverTypeLock:
        previous, Pyro5.config.SERVERTYPE = Pyro5.config.SERVERTYPE, serverType
        try:
            return Pyro5.api.Daemon(host=host)
        finally:
            Pyro5.config.SERVERTYPE = previous


def getDaemon(proxy: Pyro5.api.Proxy = None, exclusive=False, serverType=None) -> Pyro5.api.Daemon:
    """
    Return a daemon running its request loop in a thread, listening on the local address from which
    *proxy* (normally the nameserver) is reached.

    The *proxy* object is used to find out the local network address the daemon will listen on; the
    remote object must be connectible when this function is called. Passing *proxy=None* gives a
    daemon listening on the IPv4 loopback interface.

    * **Shared** (default): one daemon per local address and process, created by the first call and
      returned by the following ones (its thread is a daemon thread: it ends with the process). Do
      *not* call ``shutdown`` on it: other code of the process uses it too. Should it be shut down
      nevertheless, the next call starts a new one instead of returning the dead daemon.
    * **Exclusive**: a new daemon owned by the caller, who may shut it down (servers do, when they
      terminate: :func:`runServer`); its thread keeps the process alive. It is never returned to
      other callers.

      Exclusive daemons used to be stored as the shared daemon of their address: every later call
      of the process then got the daemon of a server, and once that server terminated (shutting its
      daemon down), a dead daemon -- objects registered on it were unreachable.

    :param proxy: a proxy of a remote object reachable from this process (or None: loopback)
    :param exclusive: return a new daemon owned by the caller
    :param serverType: Pyro server type of an exclusive daemon (``thread``, ``multiplex``; None:
                       ``Pyro5.config.SERVERTYPE``); the shared daemon is always of ``Pyro5.config.SERVERTYPE``
    """
    if proxy is not None:
        proxy._pyroBind()
        host = proxy._pyroConnection.sock.getsockname()[0]
    else:
        host = '127.0.0.1'
    if exclusive:
        d = _newDaemon(host, serverType)
        threading.Thread(target=d.requestLoop, daemon=False, name=f'pyro-daemon-exclusive:{d.locationStr}').start()
        log.debug(f'started new exclusive daemon for {host}: {d.locationStr} [pid={os.getpid()}]')
        return d
    with _daemonsLock:
        cached = _daemons.get(host)
        if cached is not None:
            if _daemonRunning(*cached):
                log.debug(f're-using existing daemon for {host}: {cached[0].locationStr} [pid={os.getpid()}]')
                return cached[0]
            log.warning(f'The shared daemon for {host} ({cached[0].locationStr}) was shut down: starting a new one [pid={os.getpid()}]')
        d = Pyro5.api.Daemon(host=host)
        th = threading.Thread(target=d.requestLoop, daemon=True, name=f'pyro-daemon:{d.locationStr}')
        th.start()
        _daemons[host] = (d, th)
        log.debug(f'started new shared daemon for {host}: {d.locationStr} [pid={os.getpid()}]')
        return d


def getNSmetadata(ns, name):
    """
    Returns name server metadata for given entry identified by name
    :return entry metadata 
    :rtype: list of strings
    """
    (uri, mdata) = ns.lookup(name, return_metadata=True)
    return mdata


def getNSConnectionInfo(ns, name):
    """
    Returns component connection information stored in name server 
    :return (host, port, nathost, natport) tuple
    :rtype: tuple
    """
    mdata = getNSmetadata(ns, name)
    for md in mdata:
        if not md.startswith(_NS_METADATA.network):
            continue
        d = json.loads(md[len(_NS_METADATA.network):])
        return d.get('host', None), d.get('port', None)
    return None, None


def _connectApp(ns, name, connectionTestTimeOut=10.):
    """
    Connects to a remote application.

    :param Pyro5.naming.Nameserver ns: Instance of a nameServer
    :param str name: Name of the application to be connected to
    :param connectionTestTimeOut timeout for connection test
    :return: Application
    :rtype: Instance of an application
    :raises Exception: When cannot find registered server or Cannot connect to application or Timeout passes
    """
    try:
        uri = ns.lookup(name)
        log.debug(f"Application {name}, found URI {uri} on {getNSConnectionInfo(ns,name)} from a nameServer {ns._pyroUri}")
        app2 = Pyro5.api.Proxy(uri)
    except Exception as e:
        log.error(f"Cannot find registered server {name} on {ns}")
        raise

    try:
        log.info(f"Connecting to application {name} with {app2._pyroUri}")
        # By default, Pyro waits an indefinite amount of time for the call to return. 
        # When testing connection to an remote object via _connectApp, the object getSignature method is called.
        # The connection timeout is set for this call. after this, the timeout is reset to default.
        # When timeout is passed, Pyro4.errors.CommunicationError is thrown.
        # This is essential to detect the case when, for example, object has been registered at namesever, 
        # but is not operational at the moment.
        app2._pyroTimeout = connectionTestTimeOut
        sig = app2.getApplicationSignature()
        app2._pyroTimeout = None
        log.debug("Connected to " + sig + " with the application " + name)
    except Pyro5.core.errors.CommunicationError as e:
        log.exception("Communication error (network config?).")
        print("|".join(Pyro5.errors.get_pyro_traceback()))
        raise
    except Exception as e:
        log.exception(f"Cannot connect to application {name}. Is the server running?")
        raise

    return app2


def connectApp(ns, name, connectionTestTimeOut=10.):
    return _connectApp(ns, name, connectionTestTimeOut)


def _connectAppWithMetadata(ns, requiredMData, optionalMData=[], connectionTestTimeOut=10.):
    """
    Connects to a remote service with required (and optional) metadata.

    All services registered with all the required tags are candidates; those carrying more of the
    optional tags are tried first (random order among equal ones), and the first one answering
    ``getApplicationSignature()`` is returned. For model servers, prefer
    :func:`connectModelServerWithMetadata`, which also considers their load.

    :param Pyro5.naming.Nameserver ns: Instance of a nameServer
    :param set[str] requiredMData: list of compulsory, required metadata the service should match
    :param set[str] optionalMData: list of optional metadata of the service
    :param connectionTestTimeOut timeout for connection test
    :return: Application
    :rtype: Instance of an application
    :raises Exception: When cannot find registered server or Cannot connect to application or Timeout passes
    """
    optional = frozenset(optionalMData or ())
    candidates = ns.yplookup(meta_all=set(requiredMData), return_metadata=True)
    if not candidates:
        raise Exception(f'_connectAppWithMetadata: no service registered with metadata {sorted(requiredMData)}')
    # more optional tags first; random among equal scores (spreads clients over equal services)
    ordered = sorted(candidates.items(), key=lambda item: (-len(optional & frozenset(item[1][1] or ())), random.random()))
    for name, (uri, _) in ordered:
        app = Pyro5.api.Proxy(uri)
        log.info(f"Trying to Connect to application {name} with {uri}")
        try:
            app._pyroTimeout = connectionTestTimeOut
            sig = app.getApplicationSignature()
            app._pyroTimeout = None
            log.info("Connected to " + sig + " with the application " + name)
            return app
        except Exception:
            log.exception(f"Cannot connect to application {name}. Is the server running?")
    raise Exception("PyroUtil::Cannot connect to any suitable candidate")

def connectAppWithMetadata(ns, requiredMData, optionalMData=[], connectionTestTimeOut=10.):
    return _connectAppWithMetadata(ns, requiredMData, optionalMData, connectionTestTimeOut)


def getNSAppName(jobname, appname):
    """
    Get application name.

    :param str jobname: Arbitrary string concatenated in the outut
    :param str appname: Arbitrary string concatenated in the outut
    :return: String of concatenated arguments
    :rtype: str
    """
    return 'Mupif'+'.'+jobname+'.'+appname


def removeOwnRegistration(ns, name: str, uri) -> bool:
    """
    Remove a nameserver entry, but only if it still points to the given object.

    A server removes its registration when it exits. If, meanwhile, another server registered
    under the same name (an old server overwrites a name it finds registered, see :func:`runServer`),
    removing the name unconditionally would make that other server unreachable although it is still
    running. Checking the URI first avoids this. The check and the removal are two nameserver calls,
    so a registration made exactly between them could still be removed; this is unlikely enough.

    :param ns: nameserver proxy
    :param name: registered name
    :param uri: URI of the object registered by the caller; if None (not known, e.g. the object was
                registered by other means), the name is removed unconditionally, as before
    :return: whether the entry was removed
    """
    if uri is not None:
        try:
            current = ns.lookup(name)
        except Pyro5.errors.NamingError:
            return False
        if str(current) != str(uri):
            log.warning(f'Not removing {name} from the nameserver: it is registered by another object now ({current}, ours was {uri})')
            return False
    try:
        ns.remove(name)
    except Pyro5.errors.NamingError:
        return False
    return True


def watchRegistration(nsUri, name: str, uri, metadata, stop: threading.Event, interval: float = 30.) -> None:
    """
    Keep a nameserver registration in place until *stop* is set (run in a thread of the server).

    Every *interval* seconds the entry *name* is looked up. If it is missing (the nameserver was
    restarted, or a client removed the entry of a server it could not reach -- the mupifDB
    scheduler removes model servers unreachable for a while), the server registers again with the
    same URI and metadata. If the name points to another object which answers, it is left alone
    (logged once); if that object does not answer, the entry is taken back. A nameserver which
    cannot be reached is tried again at the next check. Never raises.

    :param nsUri: URI of the nameserver (a proxy of its own is used: proxies belong to one thread)
    :param name: registered name
    :param uri: URI of the server
    :param metadata: tags to register with, or a function returning them (called at every
                     registration, so that a server whose tags change is registered with the current
                     ones; see :mod:`mupif.executionserver`)
    :param stop: set when the server leaves the nameserver itself, so that it is not registered again
    :param interval: seconds between two checks
    """
    ns = Pyro5.api.Proxy(nsUri)
    ns._pyroTimeout = 10
    takenBy = None
    while not stop.wait(interval):
        try:
            try:
                current = ns.lookup(name)
            except Pyro5.errors.NamingError:
                current = None
            if current is not None and str(current) == str(uri):
                takenBy = None
                continue
            if current is not None and _isAlive(current, 5.):
                if str(current) != takenBy:
                    log.warning(f'{name} in the nameserver points to another running server ({current}); not registering {uri} again')
                    takenBy = str(current)
                continue
            if stop.is_set():
                break
            ns.register(name, uri, metadata=metadata() if callable(metadata) else metadata)
            log.warning(f'{name} was missing in the nameserver (or registered by a server which does not answer): registered again')
        except Exception as e:
            log.debug(f'Checking the registration of {name} failed (nameserver unreachable?): {e}')


#: what removes each server run by this process (:func:`runServer`) from the nameserver; run at exit and on SIGTERM
_serverCleanups: list = []
_serverCleanupsLock = threading.Lock()
_atexitInstalled = False
_sigtermInstalled = False


def _runServerCleanups():
    """Remove every server of this process from the nameserver (each once); never raises."""
    with _serverCleanupsLock:
        cleanups = list(_serverCleanups)
        _serverCleanups.clear()
    for cleanup in cleanups:
        try:
            cleanup()
        except Exception as e:
            # at exit the nameserver may be gone already: nothing to clean up then
            log.debug(f'Removing a server from the nameserver failed: {e}')


def _onSigterm(sig, frame):
    """SIGTERM: remove all servers of the process from the nameserver, then terminate as the signal would."""
    log.warning(f'Signal {sig}: removing the servers of this process from the nameserver')
    _runServerCleanups()
    signal.signal(sig, signal.SIG_DFL)
    os.kill(os.getpid(), sig)


def _addServerCleanup(cleanup):
    """
    Run *cleanup* (removing a server from the nameserver) at exit and on SIGTERM.

    One handler serves all servers of the process: each server used to install its own SIGTERM handler, replacing
    the previous one, so only the last server was removed. The handler can be installed by the main thread only
    (:func:`signal.signal`); a server started in another thread before the main thread starts one is removed at exit
    only.
    """
    global _atexitInstalled, _sigtermInstalled
    with _serverCleanupsLock:
        _serverCleanups.append(cleanup)
        if not _atexitInstalled:
            atexit.register(_runServerCleanups)
            _atexitInstalled = True
        if not _sigtermInstalled:
            if threading.current_thread() is threading.main_thread():
                signal.signal(signal.SIGTERM, _onSigterm)
                _sigtermInstalled = True
            else:
                log.warning('Server started outside the main thread: no SIGTERM handler (the nameserver entry is removed at a normal exit only)')


def runServer(*, appName, app, ns: Optional[Pyro5.api.Proxy]=None, daemon=None, metadata=None, watchInterval: float = 0, fallbackName: Optional[str] = None, serverType: Optional[str] = None):
    """
    Runs a simple application server

    :param ns: nameserver Proxy
    :param str appName: Name of registered application
    :param instance app: Application instance
    :param daemon: Reference to already running daemon, if available. Optional parameter.
    :param metadata: set of strings that will be the metadata tags associated with the object registration. See pyroutil.py for valid tags. The metadata string "network:[JSON dictionary with host, port, nathost, natport]" will be automatically generated. May be a function returning the tags: called at every (re-)registration, for servers whose tags change while they run.
    :param watchInterval: if positive, check the registration every so many seconds and register again when it is missing (see :func:`watchRegistration`); the check stops when the server leaves the nameserver (process exit, SIGTERM, or ``app._nsWatchStop`` set by the server)
    :param fallbackName: if given, *appName* is registered only if nobody holds it (atomically, in the
        nameserver: ``register(..., safe=True)``); if it is taken, the server is registered as
        *fallbackName* instead (unconditionally). Used by :func:`runModelServer` so that two instances
        of a model server started at the same moment, which both found the base name free, do not
        both register under it (the second would silently replace the first).
    :param serverType: Pyro server type of the daemon created when *daemon* is not given (see
        :func:`serverDaemonType`); None: ``Pyro5.config.SERVERTYPE``

    :raises Exception: if can not run Pyro5 daemon
    :returns: URI
    """
    if ns is None: ns = connectNameserver()
    # a function: the watch (below) calls it at every re-registration, to register the current tags
    watchMetadata = metadata
    if callable(metadata):
        metadata = metadata()

    exclusiveDaemon = False
    if not daemon:
        # in server, daemon thread should keep the process alive
        daemon = getDaemon(proxy=ns, exclusive=True, serverType=serverType)
        # (the calling thread used to be renamed to appName here: e.g. the main thread of a process running
        # several servers)
        exclusiveDaemon = True
    # Check if application name already exists on a nameServer
    try:
        (uri, mdata) = ns.lookup(appName, return_metadata=True)
    except Pyro5.core.errors.NamingError:
        pass
    else:
        log.warning(f'Application name {appName} is already registered on name server, overwriting.')
    
    uri = daemon.register(app)

    try:
        appName = _registerServer(app=app, appName=appName, ns=ns, daemon=daemon, uri=uri, metadata=metadata,
                                  exclusiveDaemon=exclusiveDaemon, fallbackName=fallbackName)
    except BaseException:
        # nothing would ever use the daemon (an exclusive one keeps the process alive)
        log.exception(f'Registering {appName} failed')
        try:
            daemon.unregister(app)
            if exclusiveDaemon:
                daemon.shutdown()
        except Exception:
            log.exception('Cleaning up after the failed registration failed')
        raise

    log.debug(f'Running {appName} at {uri} (nameserver: {ns._pyroUri})')

    # set when the server leaves the nameserver (terminated, or at exit), so that the watch does not register it
    # again, and the removal is done once
    watchStop = threading.Event()
    try:
        app._nsWatchStop = watchStop
    except Exception:
        pass  # objects which take no new attributes: removed at exit regardless
    if watchInterval > 0:
        threading.Thread(target=watchRegistration, args=(ns._pyroUri, appName, uri, watchMetadata, watchStop, watchInterval),
                         daemon=True, name=f'ns-watch:{appName}').start()

    def _remove_from_ns():
        if watchStop.is_set():
            return  # the server removed itself already (terminate)
        watchStop.set()
        log.warning(f'removing {appName} from {ns._pyroUri}')
        ns._pyroClaimOwnership()
        removeOwnRegistration(ns, appName, uri)
    _addServerCleanup(_remove_from_ns)
    return uri


def _registerServer(*, app, appName, ns, daemon, uri, metadata, exclusiveDaemon, fallbackName):
    """Tell *app* its name (``registerPyro``) and register it in the nameserver (see :func:`runServer`); return the name."""
    def _registerPyro(name):
        try:
            # the same interface shared by both Model and JobManager

            # TODO: exclusiveDaemon semantics is unclear now; getDaemon can be cached
            # TODO: thus the server should never delete its own daemon?
            # TODO: we should have a way for daemon to stop when the last object deregisters...
            app.registerPyro(daemon=daemon, ns=ns, uri=uri, appName=name, exclusiveDaemon=exclusiveDaemon)
        except Exception:
            log.exception(f'Can not register app with daemon {daemon.locationStr} on nameServer')
            raise

    # the app learns its name (registerPyro) before it is registered in the nameserver, so that it is
    # complete when the first client finds it
    _registerPyro(appName)
    if fallbackName is None:
        ns.register(appName, uri, metadata=metadata)
    else:
        try:
            # safe=True: the check whether the name is free and the registration are done together
            # under the nameserver's lock, so of several servers registering the same name at once
            # exactly one gets it
            ns.register(appName, uri, safe=True, metadata=metadata)
        except Pyro5.errors.NamingError:
            log.warning(f'{appName} was registered by another server meanwhile: registering this one as {fallbackName}')
            appName = fallbackName
            _registerPyro(appName)
            ns.register(appName, uri, metadata=metadata)
    return appName


def runAppServer(*, appName, app, ns):
    """
    Runs a simple application server

    :param Pyro5.api.Proxy ns: nameserver proxy
    :param str appName: Name of registered application
    :param instance app: Application instance
    :param int port: [deprecated] Port number on the server where daemon will listen (internal port number)
    :param str server: [deprecated] Host name of the server (internal host name)
    :param str nshost: [deprecated] Hostname of the computer running nameserver
    :param int nsport: [deprecated] Nameserver port

    :raises Exception: if can not run Pyro5 daemon
    """

    return runServer(
        ns=ns,
        appName=appName,
        app=app,
        metadata={_NS_METADATA.appserver}
    )




@deprecated.deprecated(reason='Use runModelServer instead')
def runJobManagerServer(*args,**kw):
    return runModelServer(*args,**kw)

#: separates the base name of a model server from its instance id in the registered name (``CVUT.demo01~node2``);
#: chosen because it needs no escaping in job IDs (``N@<name>``), file names of job work directories and URLs
INSTANCE_SEPARATOR = '~'


#: a registered server is taken for dead (its name taken over, its entry removed) only after this many probes in a
#: row got no answer (see :func:`_isAlive`)
TAKEOVER_ATTEMPTS = 3


def _isAlive(uri, timeout: float, attempts: int = TAKEOVER_ATTEMPTS, pause: float = 1.) -> bool:
    """
    Tell whether the object at *uri* answers ``getApplicationSignature()`` within *timeout* seconds, in one of
    *attempts* probes made *pause* seconds apart.

    A single probe used to decide: a server busy for a moment, or one lost packet, and another server took its name
    or its entry was removed.
    """
    for i in range(attempts):
        if i:
            time.sleep(pause)
        if _probe(uri, timeout):
            return True
    return False


def _probe(uri, timeout: float) -> bool:
    """One probe of :func:`_isAlive`."""
    try:
        proxy = Pyro5.api.Proxy(uri)
        proxy._pyroTimeout = timeout
        proxy._pyroMaxRetries = 1
        proxy.getApplicationSignature()
        return True
    except Exception:
        return False


def modelServerNSName(ns, jobman, aliveTimeout: float = 5.) -> str:
    """
    Choose the name under which a model server is registered in the nameserver.

    Several instances of one model server (same base name, :meth:`ModelServerBase.getName`) may
    run at once, e.g. on different hosts, to share the load. Each needs its own nameserver entry;
    clients find all of them by the base name, which every instance carries as a metadata tag
    (see :func:`runModelServer` and :mod:`mupif.modelplacement`). To stay compatible with clients
    that look a model server up by its exact base name (older mupif, other platforms), the name is:

    * ``<base>~<instance>`` if the server was given an instance id (``instance`` argument of the
      model server, or the environment variable ``MUPIF_MODELSERVER_INSTANCE``);
    * else ``<base>`` if that name is free, or registered by a server which does not answer any
      more (a stale entry left by a crashed server: it is overwritten, as before);
    * else ``<base>~<host>-<pid>``: another live instance holds the base name. Before, the second
      server silently replaced the first in the nameserver, and the first became unreachable.

    So a single model server keeps its old name, and the first of several instances stays reachable
    by clients that use exact names.

    A stale entry under the base name is removed here (only if it still points to the dead server),
    so that the base name is free for :func:`runModelServer`, which registers it only if it is free:
    the lookup here and the registration are separate nameserver calls, and another instance may
    register the base name in between (see the *fallbackName* argument of :func:`runServer`).

    :param ns: nameserver proxy
    :param jobman: the model server
    :param aliveTimeout: seconds to wait for the holder of the base name to answer
    :return: the name to register
    """
    base = jobman.getName()
    instance = getattr(jobman, 'instance', None)
    if instance:
        return f'{base}{INSTANCE_SEPARATOR}{instance}'
    try:
        uri = ns.lookup(base)
    except Pyro5.errors.NamingError:
        return base
    if not _isAlive(uri, aliveTimeout):
        log.warning(f'Model server name {base} is registered by an object which does not answer ({uri}): taking the name over')
        removeOwnRegistration(ns, base, uri)
        return base
    name = _hostPidInstanceName(base)
    log.warning(f'Model server name {base} is held by another running instance ({uri}): registering this one as {name}')
    return name


def _hostPidInstanceName(base: str) -> str:
    'Instance name of a model server of base name *base* given no instance id: ``<base>~<host>-<pid>``, unique to this process.'
    return f'{base}{INSTANCE_SEPARATOR}{socket.gethostname()}-{os.getpid()}'


def runModelServer(*, ns, jobman):
    """
    Registers and runs given jobManager server

    The server is registered under the name chosen by :func:`modelServerNSName` (its base name, or
    an instance name if another instance holds the base name), tagged with ``type:jobmanager``, its
    base name and characteristics of its model (accuracy, robustness, run time), so that clients
    can find every instance offering a model by these tags.

    :param str server: Host name of the server (internal host name)
    :param int port: Port number on the server where daemon will listen (internal port number)
    :param str nshost: Hostname of the computer running nameserver
    :param int nsport: Nameserver port
    :param jobman: Jobmanager
    """
    # entries of instances of this model server which crashed (no answer) would stay forever and be
    # tried by every client; remove them (only if they still point to the dead server)
    removeStaleModelServers(ns, jobman.getName())
    # register under a name unique among the running instances (see modelServerNSName); runServer
    # passes it to jobman.registerPyro, after which jobman.getNSName() returns it. The registration
    # is watched and restored if it disappears (see watchRegistration).
    name = modelServerNSName(ns, jobman)
    # the base name was free when modelServerNSName looked, but another instance started at the same
    # moment may have registered it since (e.g. several servers launched together by a script; seen
    # on Windows CI): take the base name only if it is still free, else fall back to an instance name
    fallbackName = _hostPidInstanceName(name) if name == jobman.getName() else None
    # threaded (see serverDaemonType): allocateJob waits for the job to start, other requests are served meanwhile
    return runServer(ns=ns, appName=name, app=jobman, metadata=modelServerTags(jobman),
                     watchInterval=getattr(jobman, 'registrationCheckInterval', 30.), fallbackName=fallbackName,
                     serverType=serverDaemonType())


def removeStaleModelServers(ns, baseName: str, aliveTimeout: float = 5., typeTag: str = _NS_METADATA.jobmanager) -> list[str]:
    """
    Remove nameserver entries of model servers of base name *baseName* which do not answer.

    A model server killed (SIGKILL, crash, host down) leaves its entry behind. Under the base name
    the next server of that name takes it over (:func:`modelServerNSName`), but an entry under an
    instance name (``<base>~<host>-<pid>``) stayed for ever. Called by a model server when it
    starts; the mupifDB scheduler removes servers unreachable for a while, too. An entry is removed
    only if it still points to the server which did not answer (:func:`removeOwnRegistration`).

    :param ns: nameserver proxy
    :param baseName: base name of the model server (its tag in the nameserver)
    :param aliveTimeout: seconds to wait for each server to answer
    :param typeTag: type tag of the servers (``type:jobmanager``; ``type:executionserver`` for
                    execution servers)
    :return: names of the removed entries
    """
    removed = []
    try:
        entries = ns.yplookup(meta_all={typeTag, baseName}, return_metadata=True)
    except Exception:
        log.exception(f'Cannot list the model servers {baseName} in the nameserver')
        return removed
    for name, (uri, _) in entries.items():
        if _isAlive(uri, aliveTimeout):
            continue
        if removeOwnRegistration(ns, name, uri):
            log.warning(f'Removed {name} from the nameserver: the model server registered there ({uri}) does not answer')
            removed.append(name)
    return removed


def runExecutionServer(*, ns, server):
    """
    Register and run an execution server (see :mod:`mupif.executionserver`).

    Like :func:`runModelServer` (instance names, removal of stale entries, the registration
    watched and restored), but registered with the tags of :func:`executionServerTags`.

    :param ns: nameserver proxy
    :param server: the execution server
    :return: URI of the server
    """
    removeStaleModelServers(ns, server.getName(), typeTag=_NS_METADATA.executionserver)
    name = modelServerNSName(ns, server)
    fallbackName = _hostPidInstanceName(name) if name == server.getName() else None
    # tags change while the server runs (models becoming ready): the registration watch re-registers
    # with the current ones
    return runServer(ns=ns, appName=name, app=server, metadata=lambda: executionServerTags(server),
                     watchInterval=getattr(server, 'registrationCheckInterval', 30.), fallbackName=fallbackName,
                     serverType=serverDaemonType())


def executionServerTags(server) -> set[str]:
    """
    Return the nameserver tags of an execution server registration.

    * ``type:executionserver`` (not ``type:jobmanager``: an execution server needs the model ID
      with every job request, which clients unaware of execution servers do not send);
    * the base name of the server;
    * ``runtime:<type>`` for every package runtime it supports (``pixi``, ``python``);
    * ``host:<name>`` for every host capability it offers (e.g. a licensed solver);
    * ``mupif:tickets-v2``;
    * ``ModelID:<id>`` and ``ModelID:<id>@<version>`` for every model package *ready* on the server
      (in its cache, environment installed): a job of it starts at once, so clients prefer such
      servers (see :mod:`mupif.modelplacement`). These tags change while the server runs.

    :param server: the execution server (:class:`mupif.executionserver.ExecutionServer`)
    """
    tags = {_NS_METADATA.executionserver, server.getName(), _NS_METADATA.tickets}
    tags |= {f'runtime:{r}' for r in server.runtimes}
    tags |= {f'host:{c}' for c in server.hostCapabilities}
    for key in server.readyModels():
        tags.add(_NS_METADATA.modelID + key.split('@', 1)[0])
        tags.add(_NS_METADATA.modelID + key)
    return tags


def modelServerTags(jobman) -> set[str]:
    """
    Return the nameserver metadata tags of a model server registration.

    Clients find model servers by these tags (see :mod:`mupif.modelplacement`); all instances of a
    model server carry the same tags:

    * ``type:jobmanager``;
    * the base name (:meth:`ModelServerBase.getName`), which workflows give as ``Jobmanager``;
    * ``ModelID:<ID>``, the ID from the model metadata, if set: shared by servers registered under
      different names which serve the same model;
    * ``Accuracy_<x>``, ``Robustness_<x>`` (from the model's ``Solver`` metadata) and
      ``Runtime_seconds|minutes|hours|days`` (from ``Solver.Estim_comp_time_s``), which execution
      profiles may require;
    * ``mupif:tickets-v2`` if the server's preAllocate tickets work remotely.

    :param jobman: the model server
    """
    modelMD = jobman.getModelMetadata()
    estRunTime = modelMD['Solver']['Estim_comp_time_s']
    if estRunTime < 60:
        runtime = "Runtime_seconds"
    elif estRunTime < 60*60:
        runtime = "Runtime_minutes"
    elif estRunTime < 60*60*24:
        runtime = "Runtime_hours"
    else:
        runtime = "Runtime_days"
    tags = {_NS_METADATA.jobmanager, jobman.getName(), f"Accuracy_{modelMD['Solver']['Accuracy']}", f"Robustness_{modelMD['Solver']['Robustness']}", runtime}
    if modelMD.get('ID', '') != '':
        tags.add(_NS_METADATA.modelID+str(modelMD['ID']))
    if getattr(jobman, 'remoteTickets', False):
        tags.add(_NS_METADATA.tickets)
    return tags


def getIPfromUri(uri):
    """
    Returns IP address of the server hosting given URI, e.g. return 127.0.0.1 from string
    PYRO:obj_b178eed8e1994135adf9864725f1d50f@127.0.0.1:5555, or ::1 from ...@[::1]:5555 (IPv6).

    :param uri: URI of an object (str or :class:`Pyro5.core.URI`)
    :return: the host (an address or a name), None if *uri* is not a URI with a host and port (for example a Unix
        socket)
    :rtype: str or None
    """
    try:
        host = Pyro5.core.URI(str(uri)).host
    except Pyro5.errors.PyroError:
        host = None
    if host is None:
        log.error("getIPfromUri: uri format mismatch (%s)" % uri)
    return host


def getObjectFromURI(uri):
    """
    Returns object from given URI, e.g. returns a field
    :param str uri: URI from an object

    :return: Field, Property etc.
    :rtype: object
    """
    ret = Pyro5.api.Proxy(uri)
    return ret


def getUserInfo():
    """
    :return: tuple containing (username, hostname)
    :rtype: tuple of strings
    """
    username = getpass.getuser()
    hostname = socket.gethostname()
    return username, hostname


def jobUser():
    """
    Return who allocates jobs from this process, as model servers record it: ``user@host``.

    Given to :meth:`~mupif.ModelServer.allocateJob` and :meth:`~mupif.ModelServer.terminateJob`.

    :rtype: str
    """
    return '@'.join(getUserInfo())


@deprecated.deprecated(reason='Use connectModelServer instead')
def connectJobManager(*args,**kw):
    return connectModelServer(*args,**kw)

def connectModelServer(ns, jobManName):
    """
    Connect to jobManager described by given jobManRec and create an optional ssh tunnel

    :param jobManName name under which jobmanager is registered on NS

    :return: (JobManager proxy, jobManager Tunnel)
    :rtype: jobmanager.RemoteJobManager
    :raises Exception: if creation of a tunnel failed
    """

    # an exact lookup, so that callers asking for a particular server get it; to choose among all
    # instances of a model server, see connectModelServerWithMetadata and mupif.modelplacement
    return modelserverbase.RemoteModelServer(_connectApp(ns, jobManName))

def connectModelServerWithMetadata(ns, metadata, optionalMetadata=frozenset()):
    """
    Connect to the best model server registered with all tags in *metadata*.

    Candidates are ranked as for workflow models (:func:`mupif.modelplacement.rankCandidates`):
    servers with a free job slot first, then more of the *optionalMetadata* tags, then less loaded;
    the first one which answers is returned. To place the models of a workflow, the workflow uses
    :mod:`mupif.modelplacement` directly (with fallback when the allocation itself fails).

    :param metadata: tags the server must carry (e.g. its base name, ``ModelID:<id>``, ``Runtime_seconds``)
    :param optionalMetadata: tags preferring a server
    :rtype: modelserverbase.RemoteModelServer
    :raises RuntimeError: if no compatible server is registered or answers
    """
    from . import modelplacement as mpl
    required = frozenset(metadata) | {mpl.JOBMANAGER_TAG}
    optional = frozenset(optionalMetadata or ())
    res = ns.yplookup(meta_all=set(required), return_metadata=True)
    candidates = [mpl.Candidate(nsName=n, uri=str(u), tags=frozenset(t or ()), score=len(frozenset(t or ()) & optional)) for n, (u, t) in res.items()]
    loads = {c.nsName: mpl.serverLoad(c.uri) for c in candidates}
    for c in mpl.rankCandidates(candidates, loads):
        try:
            return modelserverbase.RemoteModelServer(_connectApp(ns, c.nsName))
        except Exception:
            log.exception(f'Cannot connect to model server {c.nsName}; trying the next one')
    raise RuntimeError(f'No model server registered with metadata {sorted(required)} is reachable.')


@deprecated.deprecated(reason='Use allocateApplicationWithModelServer instead')
def allocateApplicationWithJobManager(*args,**kw):
    return allocateApplicationWithModelServer(*args,**kw)

def allocateApplicationWithModelServer(*, ns, jobMan, remoteLogUri, modelID=None, modelVersion=None):
    """
    Request new application instance to be spawned by  given jobManager.
    
    :param Pyro5.naming.Nameserver ns: running name server
    :param jobManager jobMan: jobmanager to use
    :param remoteLogUri: remote log URI
    :param modelID: for an execution server (:mod:`mupif.executionserver`): the model to run
    :param modelVersion: for an execution server: the version of the model package (None: latest)

    :returns: Application instance
    :rtype: model.RemoteModel
    :raises Exception: if allocation of job fails
    """
    from . import modelplacement

    log.debug('Trying to connect to JobManager')
    try:
        user = jobUser()
        if modelID:
            # an execution server: may take long the first time (the model's package prepared)
            status, jobid, jobport = jobMan.allocateJob(user=user, remoteLogUri=remoteLogUri, modelID=modelID, modelVersion=modelVersion)
        else:
            # signature of allocateJob changed, support both versions
            try:
                status, jobid, jobport = jobMan.allocateJob(user=user, remoteLogUri=remoteLogUri)
            except TypeError:
                status, jobid, jobport = jobMan.allocateJob(user=user)
                log.warning('ModelServerBase.allocateJob failed with remoteLogUri, remote logging disabled.')
        log.info(f'Allocated job, returned record from modelServer: {status},{jobid},{jobport}')
    except modelserverbase.ModelServerNoResourcesException as e:
        # an expected outcome (the server is busy): the caller retries elsewhere or later, no traceback
        log.warning(f'ModelServerBase allocateJob(): no free job slot ({e})')
        raise
    except Exception as e:
        if modelplacement.isCannotRunError(e):
            # an expected outcome too (an execution server without the model's runtime or host
            # capability): the caller tries another server
            log.warning(f'allocateJob(): the server cannot run model {modelID} ({e})')
            raise
        log.exception("ModelServerBase allocateJob() failed")
        print("| ".join(Pyro5.errors.get_pyro_traceback()))
        raise
    return model.RemoteModel(_connectApp(ns, jobid), jobMan=jobMan, jobID=jobid)


def allocateNextApplication(*, ns, jobMan, remoteLogUri):
    """
    Request a new application instance to be spawned by given jobManager
    
    :param Pyro5.naming.Nameserver ns: running name server
    :param jobMan: jobmanager to use
    :param remoteLogUri: remote log URI
    
    :return: Application instance
    :rtype: model.RemoteModel
    :raises Exception: if allocation of job fails
    """
    return allocateApplicationWithModelServer(ns=ns, jobMan=jobMan, remoteLogUri=remoteLogUri)
