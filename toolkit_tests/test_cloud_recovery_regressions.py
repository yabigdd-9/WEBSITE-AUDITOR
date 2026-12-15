import asyncio
from unittest.mock import MagicMock

import httpx
import pytest

from auditor_toolkit import common
from scripts import cloud_prospect_pipeline as pipeline
from scripts import postgres_store


@pytest.mark.parametrize("use_async", [False, True])
def test_each_redirect_uses_its_dns_result_and_tls_name(monkeypatch, use_async):
    hosts = {"one.example": "192.0.2.1", "two.example": "192.0.2.2"}
    seen = []

    def validate(url, private):
        return url, hosts[httpx.URL(url).host]

    def respond(request):
        seen.append((request.url.host, request.headers["host"], request.extensions["sni_hostname"]))
        if len(seen) == 1:
            return httpx.Response(302, headers={"location": "https://two.example/"})
        return httpx.Response(200, text="ok")

    monkeypatch.setattr(common, "validate_url", validate)
    transport = httpx.MockTransport(respond)
    monkeypatch.setattr(httpx, "AsyncHTTPTransport", lambda: transport)
    with common.Fetcher(transport=transport, min_interval=0) as fetch:

        async def run():
            async with fetch:
                return await fetch.aget("https://one.example/")

        result = asyncio.run(run()) if use_async else fetch.get("https://one.example/")
    assert str(result.url) == "https://two.example/"
    assert seen == [(ip, host, host) for host, ip in hosts.items()]


def test_postgres_uses_single_transaction_without_file_checkpoint(monkeypatch, tmp_path):
    for name in ("WA_RECOVERY_RUN", "WA_OUTCOMES_ENCRYPTED", "GITHUB_STEP_SUMMARY"):
        monkeypatch.delenv(name, raising=False)
    store = MagicMock()
    state = pipeline.empty_state()
    store.transaction.return_value.__enter__.return_value = state
    monkeypatch.setattr(postgres_store, "PostgresPipelineStore", lambda: store)
    monkeypatch.setattr(pipeline, "_verify_safety", lambda root: None)
    monkeypatch.setattr(pipeline, "policy_rows", lambda root: [])
    process = MagicMock(return_value={"processed": 0})
    monkeypatch.setattr(pipeline, "process", process)
    assert pipeline.main(["--postgres"]) == 0
    store.transaction.assert_called_once_with(bootstrap=False)
    assert process.call_args.args[0] is state
    assert callable(process.call_args.kwargs["attempt_reserver"])
