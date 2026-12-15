from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from auditor_toolkit import tls_renewal as tls


def test_renewal_rejects_unsafe_directories(tmp_path):
    missing = tmp_path / "absent"
    with pytest.raises(FileNotFoundError):
        tls.CertRenewalManager(Mock(), missing)
    assert not missing.exists()
    link = tmp_path / "alias"
    link.symlink_to(tmp_path, target_is_directory=True)
    regular = tmp_path / "file"
    regular.touch()
    for path in (link, regular, tmp_path / "..", tmp_path.parent.anchor):
        with pytest.raises(ValueError):
            tls.CertRenewalManager(Mock(), path)


def test_renewal_isolates_failures_and_skips_links(tmp_path, monkeypatch):
    client = Mock()
    client.request_certificate.return_value.status = "valid"
    manager = tls.CertRenewalManager(client, tmp_path)
    for name in ("due", "later", "broken", "linked"):
        (tmp_path / f"{name}.org.pem").touch()
    (tmp_path / "alias.org.pem").symlink_to(tmp_path / "due.org.pem")
    (tmp_path / "linked.org.key").symlink_to(tmp_path / "other")

    def expiry(url):
        if url == "https://broken.org":
            raise OSError("offline")
        return SimpleNamespace(days_remaining=31 if url == "https://later.org" else 30)

    check = Mock(side_effect=expiry)
    monkeypatch.setattr(tls, "check_certificate_expiry", check)
    assert manager.check_and_renew() == ["due.org"]
    assert check.call_count == 3
    client.request_certificate.assert_called_once_with(["due.org"], tmp_path.resolve() / "due.org.key")
