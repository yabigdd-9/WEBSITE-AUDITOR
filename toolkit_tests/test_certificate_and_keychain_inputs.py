from unittest.mock import patch

import pytest

from auditor_toolkit.secret_rotation import SecretRotationManager
from auditor_toolkit.tls_renewal import ACMEClient


@pytest.mark.parametrize("name", ["", "-bad", "../other", "a/b", "a\n", ".", ".."])
def test_invalid_secret_never_reaches_keychain(tmp_path, name):
    manager = SecretRotationManager(metadata_dir=tmp_path)
    with patch("auditor_toolkit.secret_rotation._keychain") as run:
        for operation in (manager.get_secret, manager.delete_secret, manager.rotate_secret):
            with pytest.raises(ValueError):
                operation(name)
        with pytest.raises(ValueError):
            manager.set_secret(name, "value")
        run.assert_not_called()


def test_keychain_metadata_lifecycle(tmp_path):
    manager = SecretRotationManager(metadata_dir=tmp_path)
    with patch("auditor_toolkit.secret_rotation._keychain") as run:
        manager.set_secret("service.token-1", "value")
        run.return_value.get_password.return_value = "value"
        run.return_value.set_password.assert_called_once_with("website-auditor", "service.token-1", "value")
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


def test_certificate_request_uses_matching_key_and_dns_names(tmp_path):
    import base64

    from cryptography import x509
    from cryptography.hazmat.primitives import serialization

    client = ACMEClient("admin@example.org", tmp_path / "account")
    client.account = object()
    client._directory = {"newOrder": "https://example.org/order"}
    names = ["example.org", "*.example.org"]
    key = tmp_path / "test.key"
    with patch.object(client, "_post", side_effect=[
        ({"location": "order"}, ""), ({}, ""), ({"certificate": "test"}, ""),
    ]) as post, patch.object(client, "_get_finalize_url", return_value="cert"):
        result = client.request_certificate(names, key)
    assert result.status == "valid"
    assert key.stat().st_mode & 0o077 == 0
    private = serialization.load_pem_private_key(key.read_bytes(), password=None)
    csr = x509.load_pem_x509_csr(key.with_suffix(".csr").read_bytes())
    assert csr.is_signature_valid
    assert csr.public_key().public_numbers() == private.public_key().public_numbers()
    assert csr.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.DNSName) == names
    encoded = post.call_args_list[1].args[1]["csr"]
    assert base64.urlsafe_b64decode(encoded + "===") == csr.public_bytes(serialization.Encoding.DER)


def test_signed_requests_before_and_after_registration(tmp_path):
    import base64
    import json

    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa

    from auditor_toolkit.tls_renewal import ACMEAccount

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    path = tmp_path / "account.key"
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    client = ACMEClient("admin@example.org", path, staging=True)
    for field in ("jwk", "kid"):
        token = json.loads(client._sign_jws({"id": 3}, "https://example.org", "nonce"))
        header = json.loads(base64.urlsafe_b64decode(token["protected"] + "==="))
        assert field in header
        assert header["nonce"] == "nonce"
        key.public_key().verify(
            base64.urlsafe_b64decode(token["signature"] + "==="),
            (token["protected"] + "." + token["payload"]).encode(),
            padding.PKCS1v15(), hashes.SHA256(),
        )
        client.account = ACMEAccount(client.email, path, "https://example.org/account")
    assert len(client._get_key_authorization()) == 43


def test_only_due_certificates_are_renewed(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from auditor_toolkit.tls_renewal import CertRenewalManager

    client = Mock()
    client.request_certificate.return_value.status = "valid"
    for name in ("due", "fresh"):
        (tmp_path / f"{name}.org.pem").touch()
    manager = CertRenewalManager(client, tmp_path)
    with patch("auditor_toolkit.tls_renewal.check_certificate_expiry",
               side_effect=lambda url: SimpleNamespace(days_remaining=1 if "due" in url else 100)):
        assert manager.check_and_renew() == ["due.org"]
    client.request_certificate.assert_called_once_with(["due.org"], tmp_path / "due.org.key")
