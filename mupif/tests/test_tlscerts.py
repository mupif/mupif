"""
Tests of :mod:`mupif.tlscerts` (the CA and certificates of a deployment, ``mupif-cli tls``): what is written,
that issued certificates verify against the CA in a TLS handshake for both roles, and that nothing is overwritten.
"""
import os
import socket
import ssl
import sys
import threading

import pytest
from typer.testing import CliRunner

from mupif import tlscerts


@pytest.fixture
def ca(tmp_path):
    'A CA in a temporary directory; return the directory.'
    tlscerts.makeCA(tmp_path)
    return tmp_path


def handshake(serverCert, serverKey, clientCert, clientKey, caFile, host='127.0.0.1', checkHostname=True):
    'A TLS handshake over loopback, client certificate required; return (server peer cert, client error, server error), errors None on success.'
    sctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    sctx.load_cert_chain(serverCert, serverKey)
    sctx.load_verify_locations(cafile=caFile)
    sctx.verify_mode = ssl.CERT_REQUIRED
    cctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    cctx.check_hostname = checkHostname
    cctx.load_verify_locations(cafile=caFile)
    if clientCert:
        cctx.load_cert_chain(clientCert, clientKey)
    lsock = socket.create_server(('127.0.0.1', 0))
    result = {}

    def serve():
        conn, _ = lsock.accept()
        try:
            with sctx.wrap_socket(conn, server_side=True) as s:
                result['peer'] = s.getpeercert()
                s.sendall(b'ok')
        except (ssl.SSLError, OSError) as e:
            result['serverError'] = e
    t = threading.Thread(target=serve, daemon=True)
    t.start()
    try:
        # suppress_ragged_eofs=False: a refused client may see the connection close before the server's alert
        # arrives (Windows); that must raise SSLEOFError, not read as an empty message
        with socket.create_connection(lsock.getsockname()) as raw, \
                cctx.wrap_socket(raw, server_hostname=host, suppress_ragged_eofs=False) as c:
            assert c.recv(2) == b'ok'
        error = None
    except (ssl.SSLError, OSError) as e:
        error = e
    t.join(10)
    lsock.close()
    return result.get('peer'), error, result.get('serverError')


def test_ca_files(ca):
    'makeCA writes the certificate and a key readable by its owner only.'
    assert (ca/'ca.crt').read_bytes().startswith(b'-----BEGIN CERTIFICATE-----')
    assert b'PRIVATE KEY' in (ca/'ca.key').read_bytes()
    if os.name == 'posix':
        assert (ca/'ca.key').stat().st_mode & 0o777 == 0o600


def test_issued_certificate(ca):
    'An issued certificate names its hosts, is not a CA, and serves both as server and client certificate.'
    cert, key = tlscerts.issue(ca, 'node1', ['127.0.0.1', '10.0.0.5', 'node1.example.org'])
    assert (cert.name, key.name) == ('node1.crt', 'node1.key')
    if os.name == 'posix':
        assert key.stat().st_mode & 0o777 == 0o600
    info = tlscerts.describe(cert)
    assert info['subject'] == 'CN=node1' and info['issuer'] == 'CN=MuPIF deployment CA'
    assert info['hosts'] == ['127.0.0.1', '10.0.0.5', 'node1.example.org']
    from cryptography import x509
    from cryptography.x509.oid import ExtendedKeyUsageOID
    c = x509.load_pem_x509_certificate(cert.read_bytes())
    assert c.extensions.get_extension_for_class(x509.BasicConstraints).value.ca is False
    eku = c.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    assert set(eku) == {ExtendedKeyUsageOID.SERVER_AUTH, ExtendedKeyUsageOID.CLIENT_AUTH}


def test_handshake_with_issued_certificates(ca):
    'Two nodes of one CA complete a mutual TLS handshake; the server sees the client as CN=<name>.'
    s = tlscerts.issue(ca, 'server', ['127.0.0.1'])
    c = tlscerts.issue(ca, 'client', [])
    peer, error, _ = handshake(*s, *c, ca/'ca.crt')
    assert error is None
    assert dict(x[0] for x in peer['subject'])['commonName'] == 'client'


def test_handshake_refused(ca, tmp_path_factory):
    'A server certificate for another address, a client without a certificate, or of another CA, is refused.'
    other = tmp_path_factory.mktemp('otherca')
    tlscerts.makeCA(other)
    s = tlscerts.issue(ca, 'server', ['127.0.0.1'])
    c = tlscerts.issue(ca, 'client', [])
    elsewhere = tlscerts.issue(ca, 'elsewhere', ['10.9.9.9'])
    foreign = tlscerts.issue(other, 'foreign', ['127.0.0.1'])
    # the client checks the address it connects to
    _, error, _ = handshake(*elsewhere, *c, ca/'ca.crt')
    assert isinstance(error, ssl.SSLCertVerificationError)
    # ... unless told not to (the certificate must still come from the CA)
    _, error, _ = handshake(*elsewhere, *c, ca/'ca.crt', checkHostname=False)
    assert error is None
    # the server requires a client certificate of its CA (TLS 1.3: the client learns it at its first read)
    for clientCert, clientKey in ((None, None), foreign):
        peer, error, serverError = handshake(*s, clientCert, clientKey, ca/'ca.crt')
        assert peer is None and error is not None
        # the refusal is the server's
        assert isinstance(serverError, ssl.SSLError)


def test_nothing_overwritten(ca):
    'Neither the CA nor an issued certificate is overwritten.'
    before = (ca/'ca.key').read_bytes()
    with pytest.raises(FileExistsError):
        tlscerts.makeCA(ca)
    assert (ca/'ca.key').read_bytes() == before
    tlscerts.issue(ca, 'node1', ['127.0.0.1'])
    with pytest.raises(FileExistsError):
        tlscerts.issue(ca, 'node1', ['127.0.0.1'])


@pytest.mark.parametrize('name', ['', '../x', 'a/b', 'a b', '.hidden', 'x' * 65])
def test_invalid_name(ca, name):
    'A name is also a file name: no paths, no spaces.'
    with pytest.raises(ValueError):
        tlscerts.issue(ca, name, [])


def test_invalid_host(ca):
    with pytest.raises(ValueError):
        tlscerts.issue(ca, 'node1', ['bad host'])


def test_validity_within_ca(ca):
    'A certificate does not outlive its CA.'
    cert, _ = tlscerts.issue(ca, 'node1', [], days=100000)
    assert tlscerts.describe(cert)['notAfter'] <= tlscerts.describe(ca/'ca.crt')['notAfter']


def test_cli(tmp_path):
    'mupif-cli tls ca / issue / show.'
    from mupif.cli import app
    runner = CliRunner()
    res = runner.invoke(app, ['tls', 'ca', str(tmp_path)])
    assert res.exit_code == 0, res.output
    res = runner.invoke(app, ['tls', 'issue', str(tmp_path), 'node1', '--host', '127.0.0.1', '--host', 'node1.local'])
    assert res.exit_code == 0, res.output
    assert 'MUPIF_SSL_CERT=' in res.output
    res = runner.invoke(app, ['tls', 'show', str(tmp_path/'node1.crt')])
    assert res.exit_code == 0, res.output
    assert '"127.0.0.1"' in res.output and 'node1.local' in res.output
