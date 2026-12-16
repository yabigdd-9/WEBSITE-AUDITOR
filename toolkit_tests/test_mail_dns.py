from types import SimpleNamespace
from unittest.mock import Mock

import dns.resolver
import pytest

from auditor_toolkit.verify import _mx_ok


@pytest.mark.parametrize(
    "answers, expected",
    [
        ([[SimpleNamespace(exchange="mail.example.")]], True),
        ([[SimpleNamespace(exchange=".")]], False),
        ([dns.resolver.NXDOMAIN()], False),
        ([dns.exception.Timeout()], False),
        ([dns.resolver.NoAnswer(), ["address"]], True),
        ([dns.resolver.NoAnswer(), dns.resolver.NoAnswer(), ["address"]], True),
        ([dns.resolver.NoAnswer()] * 3, False),
    ],
)
def test_mail_route_lookup(monkeypatch, answers, expected):
    resolve = Mock(side_effect=answers)
    monkeypatch.setattr(dns.resolver, "resolve", resolve)
    assert _mx_ok("example.org") is expected
    assert [call.args[1] for call in resolve.call_args_list] == ["MX", "A", "AAAA"][: len(answers)]
    assert all(call.kwargs["lifetime"] == 5 for call in resolve.call_args_list)
