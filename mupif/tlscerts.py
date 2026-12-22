"""
Certificates for Pyro TLS between the parts of a MuPIF deployment.

A deployment has a certificate authority (CA) of its own. Each nameserver, model server, execution server and
workflow gets a certificate issued by it, together with the CA's certificate: with
:func:`mupif.pyroutil.configureTLS` (``MUPIF_SSL_*``), a process then talks only to peers holding a certificate
of that CA, and each side checks the other's certificate.

A certificate of this module serves both roles of a MuPIF process: every process is a client (of the nameserver,
of the models) and most are servers too (a daemon). It therefore carries both extended key usages (server and
client authentication) and names the addresses its daemons listen on (``--host``): a client checks that the
address it connects to is in the certificate (unless ``MUPIF_SSL_CHECK_HOSTNAME=0``). Pyro URIs carry the IP
address of the daemon (the one from which the nameserver is reached), so a host's certificate names its
(VPN) IP address, and its DNS names if they are used.

Command line (see :mod:`mupif.cli`)::

    mupif-cli tls ca  /etc/mupif/tls                          # once: ca.crt, ca.key
    mupif-cli tls issue /etc/mupif/tls node1 --host 10.0.0.5  # node1.crt, node1.key

The CA's key (``ca.key``) issues certificates: keep it off the nodes. A node needs ``ca.crt``, its own
certificate and its own key. Keys are written readable by their owner only, and nothing is overwritten.

There is no revocation list: issue certificates for a limited time (``--days``) and replace the CA if a key
is lost.
"""
import datetime
import ipaddress
import os
import re
from pathlib import Path
from typing import Optional, Sequence, Union

#: file names of the CA in its directory
CA_CERT, CA_KEY = 'ca.crt', 'ca.key'
#: default validity of the CA (days)
CA_DAYS = 3650
#: default validity of an issued certificate (days)
CERT_DAYS = 825
#: what a certificate name may consist of (it is also the file name)
NAME_PATTERN = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')

PathLike = Union[str, os.PathLike]


def _checkName(name: str) -> str:
    if not NAME_PATTERN.match(name):
        raise ValueError(f'Invalid certificate name {name!r} (letters, digits, ".", "_", "-"; at most 64 characters)')
    return name


def _writeNew(path: Path, data: bytes, mode: int) -> None:
    """Write *data* to a new file *path* with permissions *mode*; refuse if it exists."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0), mode)
    with os.fdopen(fd, 'wb') as f:
        f.write(data)


def _refuseExisting(*paths: Path) -> None:
    for p in paths:
        if p.exists():
            raise FileExistsError(f'{p} exists already; not overwriting it')


def _newKey():
    from cryptography.hazmat.primitives.asymmetric import ec
    return ec.generate_private_key(ec.SECP256R1())


def _pem(key) -> bytes:
    from cryptography.hazmat.primitives import serialization
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def subjectAltNames(hosts: Sequence[str]) -> list:
    """
    Return the subject alternative names for *hosts*: IP addresses as such, anything else as a DNS name.

    :param hosts: IP addresses and host names
    :raises ValueError: a host name with characters a DNS name cannot have
    """
    from cryptography import x509
    names = []
    for h in hosts:
        try:
            names.append(x509.IPAddress(ipaddress.ip_address(h)))
        except ValueError:
            if not re.match(r'^(\*\.)?[A-Za-z0-9]([A-Za-z0-9.-]{0,252})$', h):
                raise ValueError(f'Invalid host name {h!r}') from None
            names.append(x509.DNSName(h))
    return names


def makeCA(directory: PathLike, name: str = 'MuPIF deployment CA', days: int = CA_DAYS) -> tuple[Path, Path]:
    """
    Create the CA of a deployment: ``ca.crt`` and ``ca.key`` in *directory* (created if needed).

    :param directory: where to write them; existing files are not overwritten
    :param name: common name of the CA
    :param days: validity
    :return: paths of the certificate and of the key
    :raises FileExistsError: the directory has a CA already
    """
    from cryptography import x509
    from cryptography.x509.oid import NameOID
    from cryptography.hazmat.primitives import hashes, serialization
    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    certPath, keyPath = d/CA_CERT, d/CA_KEY
    _refuseExisting(certPath, keyPath)
    key = _newKey()
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = _now()
    ski = x509.SubjectKeyIdentifier.from_public_key(key.public_key())
    cert = (x509.CertificateBuilder()
            .subject_name(subject).issuer_name(subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=days))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                                         data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                         crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
            .add_extension(ski, critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(ski), critical=False)
            .sign(key, hashes.SHA256()))
    _writeNew(keyPath, _pem(key), 0o600)
    _writeNew(certPath, cert.public_bytes(serialization.Encoding.PEM), 0o644)
    return certPath, keyPath


def issue(directory: PathLike, name: str, hosts: Sequence[str], days: int = CERT_DAYS,
          caDir: Optional[PathLike] = None) -> tuple[Path, Path]:
    """
    Issue a certificate for a MuPIF process (a node): ``<name>.crt`` and ``<name>.key`` in *directory*.

    The certificate is valid for server and client authentication (see the module documentation) and
    names *hosts* (IP addresses and DNS names) as subject alternative names.

    :param directory: where to write them; existing files are not overwritten
    :param name: common name, also the file name (see :data:`NAME_PATTERN`)
    :param hosts: addresses the node's daemons are reached at; may be empty if the clients do not check host
                  names (``MUPIF_SSL_CHECK_HOSTNAME=0``) or the process is a client only
    :param days: validity
    :param caDir: directory of the CA (``ca.crt``, ``ca.key``); default: *directory*
    :return: paths of the certificate and of the key
    """
    from cryptography import x509
    from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
    from cryptography.hazmat.primitives import hashes, serialization
    _checkName(name)
    d = Path(directory)
    ca = Path(caDir) if caDir is not None else d
    caCert = x509.load_pem_x509_certificate((ca/CA_CERT).read_bytes())
    caKey = serialization.load_pem_private_key((ca/CA_KEY).read_bytes(), password=None)
    d.mkdir(parents=True, exist_ok=True)
    certPath, keyPath = d/f'{name}.crt', d/f'{name}.key'
    _refuseExisting(certPath, keyPath)
    sans = subjectAltNames(hosts)
    key = _newKey()
    now = _now()
    notAfter = min(now + datetime.timedelta(days=days), caCert.not_valid_after_utc)
    builder = (x509.CertificateBuilder()
               .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]))
               .issuer_name(caCert.subject)
               .public_key(key.public_key())
               .serial_number(x509.random_serial_number())
               .not_valid_before(now - datetime.timedelta(minutes=5))
               .not_valid_after(notAfter)
               .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
               .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False,
                                            data_encipherment=False, key_agreement=False, key_cert_sign=False,
                                            crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
               .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH, ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
               .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
               .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(caKey.public_key()), critical=False))
    if sans:
        builder = builder.add_extension(x509.SubjectAlternativeName(sans), critical=False)
    cert = builder.sign(caKey, hashes.SHA256())
    _writeNew(keyPath, _pem(key), 0o600)
    _writeNew(certPath, cert.public_bytes(serialization.Encoding.PEM), 0o644)
    return certPath, keyPath


def describe(certFile: PathLike) -> dict:
    """
    Return what a certificate says: subject, issuer, validity, host names and addresses.

    :param certFile: PEM certificate
    """
    from cryptography import x509
    cert = x509.load_pem_x509_certificate(Path(certFile).read_bytes())
    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        hosts = [str(a) for a in san.get_values_for_type(x509.IPAddress)] + san.get_values_for_type(x509.DNSName)
    except x509.ExtensionNotFound:
        hosts = []
    return dict(subject=cert.subject.rfc4514_string(), issuer=cert.issuer.rfc4514_string(),
                notBefore=cert.not_valid_before_utc.isoformat(), notAfter=cert.not_valid_after_utc.isoformat(),
                hosts=hosts)
