"""
Tests of :class:`mupif.OperatorEMailInteraction` with fake SMTP and IMAP servers (:mod:`smtplib` and :mod:`imaplib`
replaced): certificates are verified, the password is never logged, the IMAP search is quoted.
"""
import logging
import ssl

import pytest

from mupif import operatorutil


class FakeServer:
    """Records how it was created and called."""
    instances = []
    failLogin = False

    def __init__(self, *args, **kw):
        self.args, self.kw, self.calls = args, kw, []
        FakeServer.instances.append(self)

    def __getattr__(self, name):
        def call(*args, **kw):
            self.calls.append((name, args, kw))
            if name == 'login' and self.failLogin:
                raise RuntimeError('authentication failed')
            if name == 'search':
                return 'OK', [b'']
        return call


class FailingLogin(FakeServer):
    failLogin = True


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    FakeServer.instances = []
    for mod, name in ((operatorutil.smtplib, 'SMTP_SSL'), (operatorutil.smtplib, 'SMTP'), (operatorutil.imaplib, 'IMAP4_SSL'), (operatorutil.imaplib, 'IMAP4')):
        monkeypatch.setattr(mod, name, FakeServer)


def verifying(ctx):
    return isinstance(ctx, ssl.SSLContext) and ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname


def interaction(**kw):
    return operatorutil.OperatorEMailInteraction(From='wf@example.org', To='op@example.org', smtpHost='smtp.example.org', smtpUser='u',
                                                 smtpPsswd='smtp-secret', imapHost='imap.example.org', imapUser='u', imapPsswd='imap-secret', **kw)


def test_smtp_ssl_verifies_certificate():
    interaction(smtpSSL=True, smtpPort=465).contactOperator('wf', '1', 'body')
    assert verifying(FakeServer.instances[0].kw['context'])


def test_smtp_starttls_verifies_certificate():
    interaction(smtpTLS=True, smtpPort=587).contactOperator('wf', '1', 'body')
    starttls = [c for c in FakeServer.instances[0].calls if c[0] == 'starttls'][0]
    assert verifying(starttls[2]['context'])


def test_imap_ssl_verifies_certificate_and_quotes_search():
    interaction().checkOperatorResponse('wf "x" OR ALL', '1')
    srv = FakeServer.instances[0]
    assert verifying(srv.kw['ssl_context'])
    search = [c for c in srv.calls if c[0] == 'search'][0]
    assert search[1] == (None, 'SUBJECT', '"wf \\"x\\" OR ALL1"')


def test_password_not_logged(monkeypatch, caplog):
    monkeypatch.setattr(operatorutil.imaplib, 'IMAP4_SSL', FailingLogin)
    with caplog.at_level(logging.DEBUG):
        assert interaction().checkOperatorResponse('wf', '1') == (False, '')
        interaction(smtpSSL=True).contactOperator('wf', '1', 'body')
    assert 'imap-secret' not in caplog.text and 'smtp-secret' not in caplog.text
    assert 'login failed' in caplog.text
