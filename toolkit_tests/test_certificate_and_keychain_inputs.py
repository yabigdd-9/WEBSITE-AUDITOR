from unittest.mock import patch

import pytest

from auditor_toolkit.secret_rotation import SecretRotationManager
from auditor_toolkit.tls_renewal import ACMEClient


@pytest.mark.parametrize("name", ["", "-bad", "../other", "a/b", "a\n", ".", ".."])
def test_invalid_secret_never_reaches_keychain(tmp_path, name):
    manager = SecretRotationManager(metadata_dir=tmp_path)
    with patch("subprocess.run") as run:
        for operation in (manager.get_secret, manager.delete_secret, manager.rotate_secret):
            with pytest.raises(ValueError):
                operation(name)
        with pytest.raises(ValueError):
            manager.set_secret(name, "value")
        run.assert_not_called()


def test_keychain_metadata_lifecycle(tmp_path):
    manager = SecretRotationManager(metadata_dir=tmp_path)
    with patch("subprocess.run") as run:
        manager.set_secret("service.token-1", "value")
        run.return_value.stdout = "value\n"
        assert manager.get_secret("service.token-1") == "value"
        assert [item.name for item in manager.list_secrets()] == ["service.token-1"]
        assert manager.delete_secret("service.token-1")
        assert manager.list_secrets() == []


@pytest.mark.parametrize("domains", [
    [], ["-name"], ["a..b"], ["a" * 64 + ".org"], ["name/OU=test"],
    ["valid.org", "bad,other.org"], ["a.org\n"], ["*.*.org"],
])
def test_invalid_domains_rejected_before_registration(tmp_path, domains):
    client = ACMEClient("admin@example.org", tmp_path / "account")
    with patch.object(client, "register_account") as register, patch("subprocess.run") as run:
        with pytest.raises(ValueError):
            client.request_certificate(domains, tmp_path / "key")
        register.assert_not_called()
        run.assert_not_called()


def test_wildcard_and_hyphenated_names_accepted(tmp_path):
    client = ACMEClient("admin@example.org", tmp_path / "account")
    with patch.object(client, "register_account", side_effect=OSError("offline")):
        with pytest.raises(OSError, match="offline"):
            client.request_certificate(["*.example.org", "my-site.org"], tmp_path / "key")
