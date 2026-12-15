import sys
from unittest.mock import Mock

import pytest

from auditor_toolkit import secret_rotation as secrets
from auditor_toolkit import tls_renewal as tls


def test_rotation_entrypoint(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    keychain = Mock()
    monkeypatch.setattr(secrets, "_keychain", lambda: keychain)

    def run(args, code=0):
        monkeypatch.setattr(sys, "argv", ["rotation", *args.split()])
        assert secrets.create_rotation_cli() == code
        return capsys.readouterr().out

    assert "up to date" in run("check")
    assert "added" in run("add-policy short --max-age 2")
    assert "set" in run("set sample initial --policy short")
    assert "sample" in run("check")
    assert "NEEDS ROTATION" in run("list")
    assert "Failed" in run("rotate sample", 1)
    assert "version 2" in run("rotate sample --value replacement")
    keychain.set_password.assert_called_with("website-auditor", "sample", "replacement")
    assert "Rotated 0" in run("rotate-all")
    assert "deleted" in run("delete sample")
    keychain.get_password.return_value = None
    assert "Failed" in run("delete absent", 1)


def test_rotation_preserves_policy(tmp_path, monkeypatch):
    keychain = Mock()
    monkeypatch.setattr(secrets, "_keychain", lambda: keychain)
    manager = secrets.SecretRotationManager(metadata_dir=tmp_path)
    policy = secrets.RotationPolicy("frequent", max_age_days=1, generator="test-generator")
    manager.set_secret("sample", "original", policy)
    generate = Mock(return_value=Mock(stdout="replacement\n"))
    monkeypatch.setattr(secrets.subprocess, "run", generate)
    result = manager.rotate_all_needed()
    assert result["sample"].version == 2
    assert manager.list_secrets()[0].policy == policy
    keychain.set_password.assert_called_with("website-auditor", "sample", "replacement")


@pytest.mark.parametrize("action", ["register", "order", "failed", "renew", "daemon"])
def test_certificate_commands(action, tmp_path, monkeypatch, capsys):
    client = Mock()
    manager = Mock()
    monkeypatch.setattr(tls, "ACMEClient", client)
    monkeypatch.setattr(tls, "CertRenewalManager", manager)
    args = ["acme", "order" if action == "failed" else action]
    if action in ("renew", "daemon"):
        args += ["--cert-dir", str(tmp_path)]
    else:
        args += ["--key", "account", "--email", "admin@example.org", "--staging"]
    if args[1] == "order":
        args += ["--output", "out.key", "--domains", "example.org"]
        client.return_value.request_certificate.return_value.status = (
            "failed" if action == "failed" else "valid"
        )
    monkeypatch.setattr(sys, "argv", args)
    assert tls.create_acme_cli() == int(action == "failed")
    if action == "daemon":
        manager.return_value.run_daemon.assert_called_once_with(24)
    else:
        message = {
            "register": "registered",
            "order": "issued",
            "failed": "failed",
            "renew": "Renewed",
        }[action]
        assert message in capsys.readouterr().out
