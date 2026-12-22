#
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
#

from __future__ import annotations

import zlib
import Pyro5.api
import serpent
import pathlib
import typing
import shutil
import logging
import deprecated
import pydantic
import requests
import uuid
import os.path
from .baredata import Utility
from typing import Optional
from .dataid import DataID
from typing import Any

log = logging.getLogger(__name__)

#: default of :func:`maxTransferBytes` (10 GiB)
DEFAULT_MAX_TRANSFER = 10*2**30


def maxTransferBytes():
    """
    Return the largest number of bytes mupif downloads into one file from a URL or another process.

    Taken from the environment variable ``MUPIF_MAX_TRANSFER`` (bytes), default
    :data:`DEFAULT_MAX_TRANSFER`. Without a limit, a peer (or a server behind a URL) could fill the disk.

    :rtype: int
    """
    return int(os.environ.get('MUPIF_MAX_TRANSFER', DEFAULT_MAX_TRANSFER))


class PyroFile(Utility):
    """
    Helper class wrapping file functionality, allowing copying files (both remote and local).

    A PyroFile is handed to other processes as a Pyro proxy (it is registered with a daemon), never by
    value. Once :meth:`close` d, it is unregistered from its daemon.
    """
    #: largest :attr:`bufSize` (bytes read and sent at once): 64 MiB
    maxBufSize: typing.ClassVar[int] = 2**26

    filename: str
    mode: str
    bufSize: int = pydantic.Field(2**20, ge=1, le=2**26)
    compressFlag: bool = False
    dataID: Optional[DataID] = DataID.ID_None

    _fileobj: Any=None
    _compressor: Any=None
    _decompressor: Any=None
    #: largest number of bytes :meth:`setChunk` writes into the file (None: no limit; see :meth:`copy`)
    _maxBytes: Any=None
    #: bytes written by :meth:`setChunk` so far
    _written: int=0

    def __init__(self, **kw):
        super().__init__(**kw)
        if self.mode not in ('rb', 'wb'):
            raise ValueError(f"mode must be 'rb' or 'wb' (not '{self.mode}').")
        self._fileobj = open(self.filename, self.mode)
        self._compressor = None
        self._decompressor = None

    @Pyro5.api.expose
    def getDataID(self):
        return self.dataID

    @Pyro5.api.expose
    def rewind(self):
        self._fileobj.seek(0)

    @Pyro5.api.expose
    def getChunk(self):
        """
        Reads and returns next bufSize bytes from open (should be opened in read mode).
        The returned chunk may contain less bytes if not enouch data can be read, or can be empty if end-of-file is reached.
        :return: Returns next chunk of data read from the file
        :rtype: str
        """
        comp = zlib.compressobj() if self.compressFlag else None
        while True:
            data = self._fileobj.read(self.bufSize)
            # log.error(f'ø {len(data)} b')
            if not data:
                self.rewind()  # we still rewind in copy as well, but it can't hurt
                return  # EOF, no more data
            finish = (len(data) < self.bufSize)  # EOF, some data still read
            if comp:
                data = comp.compress(data)+comp.flush(zlib.Z_SYNC_FLUSH)+(comp.flush(zlib.Z_FINISH) if finish else b'')
            # log.error(f'→ {len(data)} b')
            yield data
            # this saves one more call to read returning nothing
            if finish:
                self.rewind()
                return

    @Pyro5.api.expose
    def getBasename(self):
        return os.path.basename(self.filename)

    @Pyro5.api.expose
    def setChunk(self, buffer):
        """
        Writes the given chunk of data into the file, which should be opened in write mode.

        :param str buffer: data chunk to append
        """
        # https://pyro5.readthedocs.io/en/stable/tipstricks.html#binary-data-transfer-file-transfer
        if type(buffer) == dict:
            buffer = serpent.tobytes(buffer)
        if self.compressFlag:
            if not self._decompressor:
                self._decompressor = zlib.decompressobj()
            # decompressed in bounded pieces: a small compressed chunk may expand enormously
            while buffer:
                self._write(self._decompressor.decompress(buffer, 2**24))
                buffer = self._decompressor.unconsumed_tail
        else:
            self._write(buffer)

    def _write(self, data):
        """Write *data* into the file, unless the file would exceed :attr:`_maxBytes` (then ValueError)."""
        self._written += len(data)
        if self._maxBytes is not None and self._written > self._maxBytes:
            raise ValueError(f'{self.filename}: more than {self._maxBytes} bytes received, transfer aborted.')
        self._fileobj.write(data)

    @Pyro5.api.expose
    @deprecated.deprecated('PyroFile.setBuffSize is deprecated, use setBufSize instead')
    def setBuffSize(self, bs): self.setBufSize(bs)

    @Pyro5.api.expose
    def setBufSize(self, bufSize):
        """
        Allows to set the receiver buffer size.

        :param int bufSize: new buffer size, 1 to :attr:`maxBufSize` bytes (a remote caller could otherwise
            make the owner read a whole large file into memory at once)
        :raises ValueError: a size out of that range
        """
        if not isinstance(bufSize, int) or not 1 <= bufSize <= self.maxBufSize:
            raise ValueError(f'bufSize must be an integer from 1 to {self.maxBufSize} (not {bufSize!r}).')
        self.bufSize = bufSize

    @Pyro5.api.expose
    def setCompressionFlag(self, value=True):
        """
        Sets the compressionFlag to True
        """
        self.compressFlag = value

    @Pyro5.api.expose
    def close(self):
        """
        Closes the associated file handle, and unregisters the file from its Pyro daemon (if registered):
        a closed file is of no use, and registered ones used to stay in the daemon for ever.
        """
        self._fileobj.close()
        daemon = getattr(self, '_pyroDaemon', None)
        if daemon is not None:
            try:
                daemon.unregister(self)
            except Exception:
                log.exception(f'Unregistering {self.filename} from its daemon failed')

    # MUST be called as mp.PyroFile.copy(src,dst)
    @staticmethod
    # @pydantic.validate_call # does not work yet, see https://stackoverflow.com/q/70965979
    def copy(src: typing.Union[PyroFile, Pyro5.api.Proxy, str, pathlib.Path],
             dst: typing.Union[PyroFile, Pyro5.api.Proxy, str, pathlib.Path],
             compress=True, maxBytes=None):
        """
        Copy the content of *src* to *dst*; any of them might be local instance of PyroFile,
        Pyro5.api.Proxy to remote PyroFile, or *str* or *pathlib.Path*. If both are local
        paths, fast-copy is done (without compression), otherwise the tranfer is done by
        chunks.

        *dst* is closed when done. A *src* given as a path is closed too; a *src* given as a PyroFile
        (or its proxy) is rewound and stays open, so that it can be copied again: close it when it is no
        longer needed (a file served by a daemon stays registered until closed).

        *maxBytes* limits the size of a local *dst* (a path or a PyroFile of this process): above it, the
        copy is aborted with ValueError (the partial file is left to the caller). It is ignored for a remote
        *dst*, which is limited by its owner.
        """
        # fast-path if both are local files
        if isinstance(src, (str, pathlib.Path)) and isinstance(dst, (str, pathlib.Path)):
            shutil.copy(src, dst)
            return
        # a source opened here is closed here (it used to be left open)
        srcOpened = isinstance(src, (str, pathlib.Path))
        if srcOpened:
            src = PyroFile(filename=str(src), mode='rb')
        else:
            src.rewind()  # necessary if the file was used already
        dstOpened = False
        try:
            if isinstance(dst, (str, pathlib.Path)):
                dst = PyroFile(filename=str(dst), mode='wb')
                dstOpened = True
            if maxBytes is not None and isinstance(dst, PyroFile):
                dst._maxBytes = maxBytes
            # both ends must have the same compression options
            src.setCompressionFlag(compress)
            dst.setCompressionFlag(compress)
            for data in src.getChunk():
                # log.error(f'← {len(data)} b')
                dst.setChunk(data)
            dst.close()
        except BaseException:
            if dstOpened:
                dst.close()
            raise
        finally:
            if srcOpened:
                src.close()

    @staticmethod
    def makeFromUrl(url, *, timeout=60., maxBytes=None, directory=None):
        """
        Download *url* into a new file and return it opened for reading.

        :param str url: what to download
        :param float timeout: seconds to wait for the connection and for each part of the response
        :param int maxBytes: the download is aborted (and the file removed) above this size; default
            :func:`maxTransferBytes`
        :param str directory: where the file is created (named ``pf_<uuid>``); default: the current
            directory. (The file used to be created *next to* it, named ``<cwd>:pf_<uuid>``.)
        :return: the downloaded file
        :rtype: PyroFile
        :raises ValueError: the response is larger than *maxBytes*
        :raises requests.HTTPError: the server answered with an error status
        """
        if maxBytes is None:
            maxBytes = maxTransferBytes()
        fn = os.path.join(directory or os.getcwd(), 'pf_' + str(uuid.uuid4()))
        with requests.get(url, allow_redirects=True, stream=True, timeout=timeout) as r:
            r.raise_for_status()
            size = 0
            try:
                with open(fn, 'wb') as f:
                    for chunk in r.iter_content(chunk_size=2**20):
                        size += len(chunk)
                        if size > maxBytes:
                            raise ValueError(f'{url}: larger than {maxBytes} bytes (MUPIF_MAX_TRANSFER), download aborted.')
                        f.write(chunk)
            except BaseException:
                if os.path.exists(fn):
                    os.remove(fn)
                raise
        return PyroFile(filename=fn, mode='rb')
