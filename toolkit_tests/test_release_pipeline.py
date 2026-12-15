import asyncio
from contextlib import nullcontext
from unittest.mock import Mock

import httpx
import pytest

from auditor_toolkit import common
from scripts import cloud_prospect_pipeline as pipeline
from scripts import postgres_store


@pytest.mark.parametrize("use_async", [False, True])
def test_redirect_keeps_hostname_and_uses_each_validated_address(monkeypatch, use_async):
    urls = ["https://first.example/", "https://second.example/page"]
    pins = dict(zip(urls, ["192.0.2.1", "192.0.2.2"]))
    monkeypatch.setattr(common, "validate_url", lambda url, private: (url, pins[url]))
    seen = []

    def handler(request):
        seen.append((request.url.host, request.headers["host"], request.extensions["sni_hostname"]))
        if len(seen) == 1:
            return httpx.Response(302, headers={"location": urls[1]})
        return httpx.Response(200, text="ok")

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(httpx, "AsyncHTTPTransport", lambda **kw: transport)

    async def retrieve(fetch):
        async with fetch:
            return await fetch.aget(urls[0])

    with common.Fetcher(transport=transport) as fetch:
        response = asyncio.run(retrieve(fetch)) if use_async else fetch.get(urls[0])
    assert str(response.url) == urls[1]
    assert seen == [(pins[url], httpx.URL(url).host, httpx.URL(url).host) for url in urls]


def test_postgres_uses_one_transaction_without_file_fallback(monkeypatch):
    state = pipeline.empty_state()
    store = Mock()
    store.transaction.return_value = nullcontext(state)
    monkeypatch.setattr(postgres_store, "PostgresPipelineStore", lambda: store)
    monkeypatch.setattr(pipeline, "_verify_safety", Mock())
    monkeypatch.setattr(pipeline, "policy_rows", Mock(return_value=[]))
    monkeypatch.setattr(pipeline, "unseal", Mock(side_effect=AssertionError("file fallback")))
    monkeypatch.delenv("WA_RECOVERY_RUN", raising=False)
    monkeypatch.delenv("WA_OUTCOMES_ENCRYPTED", raising=False)
    process = Mock(return_value={})
    monkeypatch.setattr(pipeline, "process", process)
    assert pipeline.main(["--postgres"]) == 0
    store.transaction.assert_called_once_with(bootstrap=False)
    assert process.call_args.args[0] is state
    process.call_args.kwargs["attempt_reserver"]("site", "audit", now=0, daily_limit=3)
    store.reserve_attempt.assert_called_once()
    pipeline.unseal.assert_not_called()
