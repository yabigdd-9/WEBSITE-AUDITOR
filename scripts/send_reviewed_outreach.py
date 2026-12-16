"""Send one owner-reviewed email from a local terminal; never from the cloud worker."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import smtplib
import sqlite3
import ssl
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from email.message import EmailMessage
from getpass import getpass
from pathlib import Path
from typing import NamedTuple

from scripts import approval_controls as controls
from scripts.cloud_opportunities import digest

SENDER = "team.catalyxlabs@gmail.com"
MAILBOX = re.compile(
    r"[A-Za-z0-9_+%-]+(?:\.[A-Za-z0-9_+%-]+)*@"
    r"[A-Za-z0-9]+(?:[A-Za-z0-9-]*[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9]+(?:[A-Za-z0-9-]*[A-Za-z0-9])?)+"
)
FOOTER = "To stop receiving emails from Catalyx Labs, reply unsubscribe."
RELEASE_STAGES = {"APPROVED", "SEND_ELIGIBLE"}


class Envelope(NamedTuple):
    address: str
    subject: str
    body: str
    recipient_hash: str
    confirmation: str


def normalize_address(address):
    if len(address) > 254 or not MAILBOX.fullmatch(address):
        raise ValueError("Use exactly one plain recipient address")
    return address.lower()


def reviewed_envelope(prospect, version, address, subject, *, now):
    """Verify current outreach approval, recipient identity and contact permission."""
    address = normalize_address(address)
    if not subject.strip() or len(subject) > 160 or not subject.isprintable():
        raise ValueError("A single-line printable subject is required")
    if prospect.get("contact_prohibited") is True:
        raise ValueError("Outbound contact is prohibited")
    draft = controls.current_draft(prospect, version)
    recipient_hash = hashlib.sha256(address.encode("ascii")).hexdigest()
    if not hmac.compare_digest(recipient_hash, draft["recipient_hash"]):
        raise ValueError("Recipient does not match the approved outreach")
    if controls.stage(prospect, version) not in RELEASE_STAGES or not controls.eligibility(
        prospect, version, now=now
    ):
        raise ValueError("Current outreach approval and contact permission required")
    body = draft["body"]
    if FOOTER not in body.splitlines():
        raise ValueError("The approved body must contain the monitored opt-out footer")
    if any(not (ch.isprintable() or ch in "\n\t") for ch in body):
        raise ValueError("The approved body contains unsupported control characters")
    confirmation = digest({"version": version, "from": SENDER, "to": address, "subject": subject})
    return Envelope(address, subject, body, recipient_hash, confirmation)


def init_ledger(path):
    """Create the pilot ledger once, exclusively and with owner-only permissions."""
    path = path.expanduser().absolute()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE sends (
            recipient_hash TEXT PRIMARY KEY,
            confirmation TEXT UNIQUE NOT NULL,
            utc_day INTEGER UNIQUE NOT NULL,
            state TEXT NOT NULL CHECK (state IN ('reserved', 'submitted'))
        )""")


def ledger(path):
    path = path.expanduser().absolute()
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
        raise ValueError("Ledger must be a regular, owner-only file")
    return sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)


def gmail_submit(envelope, app_password):
    """Submit this one recipient to Gmail over certificate-verified TLS."""
    message = EmailMessage()
    message["From"] = f"Catalyx Labs <{SENDER}>"
    message["To"] = envelope.address
    message["Subject"] = envelope.subject
    message.set_content(envelope.body)
    with smtplib.SMTP_SSL(
        "smtp.gmail.com", 465, timeout=20, context=ssl.create_default_context()
    ) as smtp:
        smtp.login(SENDER, app_password)
        if smtp.send_message(message, from_addr=SENDER, to_addrs=[envelope.address]):
            raise RuntimeError("Provider refused the recipient")


def submit_once(envelope, path, *, now, submit):
    """Persist the reservation before contacting Gmail. Never retry an uncertain send."""
    with closing(ledger(path)) as db:
        with db:
            try:
                db.execute(
                    "INSERT INTO sends VALUES (?, ?, ?, 'reserved')",
                    (envelope.recipient_hash, envelope.confirmation, int(now) // 86400),
                )
            except sqlite3.IntegrityError:
                raise ValueError(
                    "Recipient already reserved, or today's one-email cap was reached"
                ) from None
        try:
            submit(envelope)
            with db:
                db.execute(
                    "UPDATE sends SET state='submitted' WHERE recipient_hash=?",
                    (envelope.recipient_hash,),
                )
        except Exception:
            raise RuntimeError(
                "Send outcome unconfirmed. Check Gmail Sent; do not resend."
            ) from None


def read_private(path, limit):
    path = path.expanduser()
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
            raise ValueError("Input must be a regular, owner-only file")
        data = source.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Private input is too large")
    return data


def read_prospect(path):
    data = json.loads(read_private(path, 2_000_000))
    if not isinstance(data, dict):
        raise ValueError("A single private prospect object is required")
    return data


def approve_locally(args):
    """Use the existing approval state machine; the operator attests to the evidence."""
    prospect = read_prospect(args.prospect)
    if prospect.get("contact_prohibited") is True or prospect.get("contact_permission", {}).get(
        "opted_out"
    ):
        raise ValueError("Prospect is opted out or contact is prohibited")
    body = read_private(args.body_file, 36_000).decode("utf-8").strip()
    evidence = read_private(args.consent_evidence, 200_000)
    if not body:
        raise ValueError("An outreach message body is required")
    if not evidence.strip():
        raise ValueError("Documented permission is required")
    body = f"{body}\n\n{FOOTER}"
    now = time.time()
    recipient = hashlib.sha256(normalize_address(args.to).encode("ascii")).hexdigest()
    version = controls.prepare_outreach(prospect, recipient_hash=recipient, body=body, now=now)
    controls.review_outreach(
        prospect, version, actor="local-owner", reason="Reviewed pilot message", now=now
    )
    controls.approve_outreach(
        prospect, version, actor="local-owner", reason="Owner pilot approval", now=now
    )
    prospect["contact_permission"] = dict(
        recipient_hash=recipient,
        recipient_verified=True,
        consent_verified=True,
        consent_evidence_sha256=hashlib.sha256(evidence).hexdigest(),
        sender_identified=True,
        unsubscribe_functional=True,
        opted_out=False,
        checked_at=now,
    )
    envelope = reviewed_envelope(prospect, version, args.to, args.subject, now=now)
    prospect["pilot_approved_envelope"] = envelope.confirmation
    show(envelope)
    print(
        "Only approve if you verified this recipient, documented permission and checked for opt-outs."
    )
    typed = input(f"Type APPROVE {envelope.confirmation} to attest and save: ")
    if not hmac.compare_digest(typed.encode(), f"APPROVE {envelope.confirmation}".encode()):
        raise ValueError("Exact approval did not match")
    path = args.prospect.expanduser()
    fd, tmp = tempfile.mkstemp(prefix=".reviewed-outreach-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as dest:
            json.dump(prospect, dest)
            dest.flush()
            os.fsync(dest.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)
    print(f"Approved version: {version}. No email sent.")


def show(envelope):
    print(f"From: {SENDER}\nTo: {envelope.address}\nSubject: {envelope.subject}\n\n{envelope.body}")


def self_test_envelope():
    """Provide a fixed, noncommercial message to the configured sender only."""
    body = "This is a Website Auditor Gmail delivery test. No action needed."
    subject = "Website Auditor inbox self-test"
    return Envelope(
        SENDER,
        subject,
        body,
        hashlib.sha256(SENDER.encode("ascii")).hexdigest(),
        digest(
            {
                "purpose": "inbox-self-test",
                "from": SENDER,
                "to": SENDER,
                "subject": subject,
                "body": body,
            }
        ),
    )


def keychain_password():
    """Read only the existing Catalyx item, with macOS enforcing Keychain access."""
    if sys.platform != "darwin":
        raise ValueError("Keychain is only available on macOS; omit --use-keychain")
    result = subprocess.run(
        [
            "/usr/bin/security",
            "find-generic-password",
            "-a",
            SENDER,
            "-s",
            "catalyx_gmail_app_pw",
            "-w",
        ],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if result.returncode != 0 or not result.stdout.strip():
        raise ValueError(
            "Catalyx Keychain item not available; omit --use-keychain for a hidden prompt"
        )
    return result.stdout


def release(envelope, path, recheck, *, use_keychain=False):
    typed = input(f"Type SEND {envelope.confirmation} to release this exact message: ")
    if not hmac.compare_digest(typed.encode(), f"SEND {envelope.confirmation}".encode()):
        raise ValueError("Exact confirmation did not match")
    raw_password = keychain_password() if use_keychain else getpass("Gmail app password (hidden): ")
    password = "".join(raw_password.split())
    if not password:
        raise ValueError("A Gmail app password is required")
    if recheck() != envelope:
        raise ValueError("Approved message changed after preview")
    submit_once(envelope, path, now=time.time(), submit=lambda item: gmail_submit(item, password))
    print("Gmail accepted one message.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--init-ledger", action="store_true")
    mode.add_argument("--approve", action="store_true")
    mode.add_argument(
        "--self-test", action="store_true", help="Send a fixed test to the Catalyx inbox"
    )
    mode.add_argument("--send", action="store_true")
    parser.add_argument("--prospect", type=Path, help="Private approved prospect JSON")
    parser.add_argument("--version", help="Exact approved outreach version")
    parser.add_argument("--to", help="Single approved recipient address")
    parser.add_argument("--subject")
    parser.add_argument("--body-file", type=Path)
    parser.add_argument("--consent-evidence", type=Path)
    parser.add_argument(
        "--use-keychain", action="store_true", help="Use the existing Catalyx macOS Keychain item"
    )
    args = parser.parse_args(argv)
    if args.use_keychain and not (args.send or args.self_test):
        parser.error("--use-keychain requires --send or --self-test")
    try:
        if args.init_ledger:
            init_ledger(args.ledger)
            print("Initialized owner-only pilot ledger.")
            return 0
        if (args.send or args.approve or args.self_test) and not (
            sys.stdin.isatty() and sys.stdout.isatty()
        ):
            raise ValueError("Approval and live send require an interactive owner terminal")
        if args.self_test:
            if any(
                (
                    args.prospect,
                    args.version,
                    args.to,
                    args.subject,
                    args.body_file,
                    args.consent_evidence,
                )
            ):
                parser.error("--self-test takes only --ledger and cannot target any other inbox")
            envelope = self_test_envelope()
            show(envelope)
            release(envelope, args.ledger, self_test_envelope, use_keychain=args.use_keychain)
            return 0
        if args.approve:
            if not all(
                (args.prospect, args.to, args.subject, args.body_file, args.consent_evidence)
            ):
                parser.error(
                    "--approve requires --prospect, --to, --subject, --body-file and --consent-evidence"
                )
            approve_locally(args)
            return 0
        if not all((args.prospect, args.version, args.to, args.subject)):
            parser.error("--prospect, --version, --to and --subject are required")

        def check():
            prospect = read_prospect(args.prospect)
            envelope = reviewed_envelope(
                prospect, args.version, args.to, args.subject, now=time.time()
            )
            if prospect.get("pilot_approved_envelope") != envelope.confirmation:
                raise ValueError("The recipient, subject and body need exact pilot approval")
            return envelope

        envelope = check()
        show(envelope)
        if not args.send:
            print("\nPreview only. Nothing sent.")
            return 0
        release(envelope, args.ledger, check, use_keychain=args.use_keychain)
        return 0
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        sqlite3.Error,
        RuntimeError,
        EOFError,
        subprocess.TimeoutExpired,
    ) as exc:
        message = (
            str(exc)
            if type(exc) in (ValueError, RuntimeError)
            else "Could not read or update private send state"
        )
        print(message, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
