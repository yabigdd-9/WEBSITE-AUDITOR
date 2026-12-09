"""Transport integration with real TLS/SMTP over loopback; no production network."""

import queue
import shutil
import smtplib
import socketserver
import ssl
import subprocess
import threading
from email import policy
from email.parser import BytesParser

import pytest

from scripts import send_reviewed_outreach as pilot


class MailSink(socketserver.StreamRequestHandler):
    def handle(self):
        self.wfile.write(b"220 loopback.test ESMTP\r\n")
        while line := self.rfile.readline():
            verb = line.split(maxsplit=1)[0].upper()
            if verb == b"EHLO":
                self.wfile.write(b"250-loopback.test\r\n250 AUTH PLAIN\r\n")
            elif verb == b"AUTH":
                self.wfile.write(b"235 Accepted\r\n")
            elif verb in {b"MAIL", b"RCPT"}:
                self.server.received.put(line.strip())
                self.wfile.write(b"250 Accepted\r\n")
            elif verb == b"DATA":
                self.wfile.write(b"354 Enter mail\r\n")
                lines = []
                while (line := self.rfile.readline()) and line != b".\r\n":
                    lines.append(line)
                self.server.received.put(b"".join(lines))
                self.wfile.write(b"250 Queued\r\n")
            elif verb == b"QUIT":
                self.wfile.write(b"221 Bye\r\n")
                return
            else:
                self.wfile.write(b"502 Unsupported\r\n")


@pytest.fixture
def loopback(tmp_path):
    openssl = shutil.which("openssl")
    if not openssl:
        pytest.skip("openssl is required for an isolated test certificate")
    cert = tmp_path / "cert.pem"
    key = tmp_path / "key.pem"
    config = tmp_path / "openssl.cnf"
    config.write_text(
        "[req]\nprompt=no\ndistinguished_name=dn\nx509_extensions=ext\n"
        "[dn]\nCN=localhost\n[ext]\nsubjectAltName=DNS:localhost\n"
    )
    subprocess.run(
        [
            openssl,
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-keyout",
            str(key),
            "-out",
            str(cert),
            "-config",
            str(config),
        ],
        check=True,
        capture_output=True,
        timeout=20,
    )
    server_tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_tls.load_cert_chain(cert, key)
    try:
        server = socketserver.TCPServer(("127.0.0.1", 0), MailSink)
    except PermissionError:
        pytest.skip("This runner does not permit loopback sockets")
    with server:
        server.received = queue.SimpleQueue()
        server.socket = server_tls.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )
        thread.start()
        try:
            yield server.server_address[1], cert, server.received
        finally:
            server.shutdown()
            thread.join(timeout=3)


def test_real_smtp_over_tls_and_untrusted_certificate_rejected(monkeypatch, loopback, tmp_path):
    port, cert, received = loopback
    real_smtp = smtplib.SMTP_SSL
    trust_fixture = False

    def redirect(host, endpoint, *, timeout, context):
        assert (host, endpoint) == ("smtp.gmail.com", 465)
        assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
        if trust_fixture:
            context.load_verify_locations(cafile=str(cert))
        return real_smtp("localhost", port, timeout=timeout, context=context)

    monkeypatch.setattr(pilot.smtplib, "SMTP_SSL", redirect)
    envelope = pilot.self_test_envelope()
    with pytest.raises(ssl.SSLCertVerificationError):
        pilot.gmail_submit(envelope, "fixture-only")
    assert received.empty()
    trust_fixture = True
    ledger = tmp_path / "send.sqlite"
    pilot.init_ledger(ledger)
    pilot.submit_once(
        envelope,
        ledger,
        now=1_800_000_000,
        submit=lambda message: pilot.gmail_submit(message, "fixture-only"),
    )
    assert received.get_nowait().lower().startswith(f"mail from:<{pilot.SENDER}>".encode())
    assert received.get_nowait().lower() == f"rcpt to:<{pilot.SENDER}>".encode()
    message = BytesParser(policy=policy.default).parsebytes(received.get_nowait())
    assert message["Subject"] == envelope.subject
    assert message["To"].addresses[0].addr_spec == pilot.SENDER
    assert message.get_content().strip() == envelope.body
    assert received.empty()
