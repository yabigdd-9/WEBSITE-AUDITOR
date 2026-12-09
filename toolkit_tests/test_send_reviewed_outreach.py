import hashlib
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from scripts import approval_controls as controls
from scripts import send_reviewed_outreach as pilot
from scripts.cloud_opportunities import digest

NOW = 1_800_000_000
ADDRESS = "fixture@example.com"
BODY = "Fictional offer.\n\n" + pilot.FOOTER


def base_prospect():
    proposal = {"kind": "INTERNAL_PROPOSAL_DRAFT"}
    version = digest(proposal)
    return dict(
        status="complete",
        proposal_version=version,
        proposal_versions=[{**proposal, "version_sha256": version}],
    )


@pytest.fixture
def approved():
    prospect = base_prospect()
    recipient = hashlib.sha256(ADDRESS.encode()).hexdigest()
    version = controls.prepare_outreach(prospect, recipient_hash=recipient, body=BODY, now=NOW)
    controls.review_outreach(prospect, version, actor="owner", reason="fixture", now=NOW)
    controls.approve_outreach(prospect, version, actor="owner", reason="fixture", now=NOW)
    prospect["contact_permission"] = dict(
        recipient_hash=recipient,
        recipient_verified=True,
        consent_verified=True,
        consent_evidence_sha256="a" * 64,
        sender_identified=True,
        unsubscribe_functional=True,
        opted_out=False,
        checked_at=NOW,
    )
    return prospect, version


def resolve(approved, address=ADDRESS, subject="Fixture subject", now=NOW):
    return pilot.reviewed_envelope(*approved, address, subject, now=now)


@pytest.mark.parametrize(
    "address", ["other@example.com", "a@b.com,c@d.com", "foo@example.com\nBcc: abc"]
)
def test_wrong_or_multiple_recipient_blocked(approved, address):
    with pytest.raises(ValueError):
        resolve(approved, address=address)


def test_subject_bound_and_injection_blocked(approved):
    assert resolve(approved).confirmation != resolve(approved, subject="Changed").confirmation
    with pytest.raises(ValueError):
        resolve(approved, subject="Hi\r\nBcc: other@example.com")


@pytest.mark.parametrize(
    "field,value", [("consent_verified", False), ("opted_out", True), ("checked_at", NOW - 691200)]
)
def test_permission_rechecked(approved, field, value):
    approved[0]["contact_permission"][field] = value
    with pytest.raises(ValueError, match="contact permission"):
        resolve(approved)


def test_revocation_and_body_change_blocked(approved):
    prospect, version = approved
    controls.revoke_outreach(prospect, version, actor="owner", reason="fixture", now=NOW)
    with pytest.raises(ValueError, match="approval"):
        resolve(approved)
    prospect["outreach_drafts"][0]["body"] = "edited"
    with pytest.raises(ValueError, match="integrity"):
        resolve(approved)


def test_approval_is_local_and_preview_never_sends(tmp_path, capsys):
    def private(name, content):
        path = tmp_path / name
        path.write_text(content, encoding="utf-8")
        path.chmod(0o600)
        return path

    args = SimpleNamespace(
        prospect=private("prospect", json.dumps(base_prospect())),
        to=ADDRESS,
        subject="Fixture",
        body_file=private("body", "Fixture message"),
        consent_evidence=private("permission", "fixture evidence"),
    )
    with (
        patch(
            "builtins.input",
            side_effect=lambda prompt: prompt.split("Type ")[1].split(" to attest")[0],
        ),
        patch.object(pilot, "gmail_submit", side_effect=AssertionError("network must not run")),
    ):
        pilot.approve_locally(args)
        state = pilot.read_prospect(args.prospect)
        base = [
            "--ledger",
            str(tmp_path / "ledger"),
            "--prospect",
            str(args.prospect),
            "--to",
            ADDRESS,
            "--version",
            state["outreach_version"],
        ]
        assert pilot.main([*base, "--subject", "Fixture"]) == 0
        assert pilot.main([*base, "--subject", "Changed"]) == 2
    assert "Nothing sent" in capsys.readouterr().out
    assert not (tmp_path / "ledger").exists()


def test_daily_cap_and_recipient_duplicate_block_before_provider(tmp_path, approved):
    env = resolve(approved)
    path = tmp_path / "ledger"
    submit = Mock()
    pilot.init_ledger(path)
    pilot.submit_once(env, path, now=NOW, submit=submit)
    with pytest.raises(ValueError, match="reserved"):
        pilot.submit_once(env, path, now=NOW + 86400, submit=submit)
    other = env._replace(recipient_hash="b" * 64, confirmation="c" * 64)
    with pytest.raises(ValueError, match="cap"):
        pilot.submit_once(other, path, now=NOW, submit=submit)
    submit.assert_called_once_with(env)


def test_provider_timeout_keeps_reservation_after_restart(tmp_path, approved):
    path = tmp_path / "ledger"
    pilot.init_ledger(path)
    env = resolve(approved)
    first = Mock(side_effect=TimeoutError("ambiguous"))
    with pytest.raises(RuntimeError, match="do not resend"):
        pilot.submit_once(env, path, now=NOW, submit=first)
    second = Mock()
    with pytest.raises(ValueError, match="reserved"):
        pilot.submit_once(env, path, now=NOW + 86400, submit=second)
    second.assert_not_called()


def test_missing_or_nonprivate_ledger_cannot_send(tmp_path, approved):
    path = tmp_path / "ledger"
    submit = Mock()
    with pytest.raises(FileNotFoundError):
        pilot.submit_once(resolve(approved), path, now=NOW, submit=submit)
    pilot.init_ledger(path)
    path.chmod(0o644)
    with pytest.raises(ValueError, match="owner-only"):
        pilot.submit_once(resolve(approved), path, now=NOW, submit=submit)
    submit.assert_not_called()


def test_gmail_adapter_uses_tls_and_one_explicit_recipient(approved):
    with patch.object(pilot.smtplib, "SMTP_SSL") as smtp:
        client = smtp.return_value.__enter__.return_value
        client.send_message.return_value = {}
        pilot.gmail_submit(resolve(approved), "fixture-only")
        assert smtp.call_args.args == ("smtp.gmail.com", 465)
        assert smtp.call_args.kwargs["context"].check_hostname
        client.login.assert_called_once_with(pilot.SENDER, "fixture-only")
        args, kwargs = client.send_message.call_args
        assert args[0]["To"] == ADDRESS
        assert args[0]["Bcc"] is None
        assert kwargs == {"from_addr": pilot.SENDER, "to_addrs": [ADDRESS]}


def test_send_command_rechecks_optout_after_prompt(tmp_path, approved):
    prospect, version = approved
    env = resolve(approved)
    prospect["pilot_approved_envelope"] = env.confirmation
    path = tmp_path / "prospect.json"
    path.write_text(json.dumps(prospect))
    path.chmod(0o600)
    ledger = tmp_path / "ledger.sqlite"
    pilot.init_ledger(ledger)

    def opt_out_during_prompt(_prompt):
        prospect["contact_permission"]["opted_out"] = True
        path.write_text(json.dumps(prospect))
        return "fixture-only"

    with (
        patch.object(pilot.time, "time", return_value=NOW),
        patch.object(pilot.sys.stdin, "isatty", return_value=True),
        patch.object(pilot.sys.stdout, "isatty", return_value=True),
        patch("builtins.input", return_value=f"SEND {env.confirmation}"),
        patch.object(pilot, "getpass", side_effect=opt_out_during_prompt),
        patch.object(pilot, "gmail_submit") as submit,
    ):
        assert (
            pilot.main(
                [
                    "--ledger",
                    str(ledger),
                    "--prospect",
                    str(path),
                    "--version",
                    version,
                    "--to",
                    env.address,
                    "--subject",
                    env.subject,
                    "--send",
                ]
            )
            == 2
        )
        submit.assert_not_called()


def test_self_test_only_sends_to_sender(tmp_path):
    path = tmp_path / "self-test-ledger"
    pilot.init_ledger(path)
    envelope = pilot.self_test_envelope()
    with (
        patch.object(pilot.sys.stdin, "isatty", return_value=True),
        patch.object(pilot.sys.stdout, "isatty", return_value=True),
        patch("builtins.input", return_value=f"SEND {envelope.confirmation}"),
        patch.object(pilot, "getpass", return_value="fixture-only"),
        patch.object(pilot, "gmail_submit") as submit,
    ):
        args = ["--ledger", str(path), "--self-test"]
        with pytest.raises(SystemExit, match="2"):
            pilot.main([*args, "--to", "other@example.com"])
        submit.assert_not_called()
        assert pilot.main(args) == 0
        submit.assert_called_once_with(envelope, "fixture-only")
        assert envelope.address == pilot.SENDER
        assert pilot.main(args) == 2
        assert submit.call_count == 1


def test_explicit_keychain_option_uses_only_the_catalyx_item():
    result = SimpleNamespace(returncode=0, stdout="fixture-only\n")
    with (
        patch.object(pilot.sys, "platform", "darwin"),
        patch.object(pilot.subprocess, "run", return_value=result) as run,
    ):
        assert pilot.keychain_password().strip() == "fixture-only"
    assert run.call_args.args == (
        [
            "/usr/bin/security",
            "find-generic-password",
            "-a",
            pilot.SENDER,
            "-s",
            "catalyx_gmail_app_pw",
            "-w",
        ],
    )
    assert run.call_args.kwargs["capture_output"] is True


def test_keychain_access_cannot_happen_before_exact_confirmation(tmp_path):
    with (
        patch("builtins.input", return_value="wrong confirmation"),
        patch.object(pilot, "keychain_password") as keychain,
    ):
        with pytest.raises(ValueError, match="Exact confirmation"):
            pilot.release(
                pilot.self_test_envelope(),
                tmp_path / "ledger",
                pilot.self_test_envelope,
                use_keychain=True,
            )
        keychain.assert_not_called()
