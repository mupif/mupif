"""
Tests of the Pyro message size limit (:func:`mupif.pyroutil.setMessageLimit`, ``MUPIF_MAX_MESSAGE``), which also
holds for compressed messages once decompressed.
"""
import os
import subprocess
import sys
import threading

import pytest
import Pyro5
import Pyro5.api
import Pyro5.errors

import mupif as mp


@Pyro5.api.expose
class Sink:
    'Receives data; reports how much.'
    def size(self, data): return len(data)


@pytest.fixture
def limited():
    'A Sink served in this process, with the message limit at 1 MiB (restored afterwards); return a function making proxies.'
    old = Pyro5.config.MAX_MESSAGE_SIZE, Pyro5.config.COMPRESSION
    mp.pyroutil.setMessageLimit(2**20)
    daemon = Pyro5.api.Daemon(host='127.0.0.1')
    uri = daemon.register(Sink())
    threading.Thread(target=daemon.requestLoop, daemon=True).start()
    yield lambda: Pyro5.api.Proxy(uri)
    daemon.shutdown()
    Pyro5.config.MAX_MESSAGE_SIZE, Pyro5.config.COMPRESSION = old


def test_limitFromEnvironment():
    'The limit is set from MUPIF_MAX_MESSAGE when mupif is imported (default 1 GiB).'
    code = 'import mupif, Pyro5; print(Pyro5.config.MAX_MESSAGE_SIZE)'
    for value, expected in ((None, 2**30), ('12345', 12345)):
        env = {k: v for k, v in os.environ.items() if k != 'MUPIF_MAX_MESSAGE'}
        if value:
            env['MUPIF_MAX_MESSAGE'] = value
        out = subprocess.run([sys.executable, '-c', code], env=env, capture_output=True, text=True, check=True).stdout
        assert int(out.split()[-1]) == expected


def test_oversizedMessageRefused(limited):
    'A message above the limit is not sent; one below it is.'
    with limited() as p:
        assert p.size('x' * 1000) == 1000
        with pytest.raises(Pyro5.errors.ProtocolError, match='too large'):
            p.size('x' * 2**21)


def test_compressedMessageLimitedOnceDecompressed(limited):
    'A small compressed message which would expand above the limit is refused by the receiver, which stays up.'
    Pyro5.config.COMPRESSION = True
    with limited() as p:
        assert p.size('x' * 100000) == 100000
        # 8 MiB of 'x' compress to a few kB: Pyro's own check (of the compressed size) lets it through
        with pytest.raises(Pyro5.errors.CommunicationError):
            p.size('x' * 2**23)
    Pyro5.config.COMPRESSION = False
    with limited() as p:
        assert p.size('abc') == 3
