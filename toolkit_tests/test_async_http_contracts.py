import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from auditor_toolkit import common, network

ROOT = "https://example.org/"


@pytest.fixture
def fetch(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "validate_url", lambda url, private: (url, None))
    with common.Fetcher(cache_dir=tmp_path, min_interval=0) as fetcher:
        yield fetcher


def test_revalidation_expiry_and_manual_invalidation(fetch, monkeypatch):
    requests = []

    def handler(req):
        requests.append(req)
        if req.url.path == "/redirect":
            return httpx.Response(301, headers={"location": "/"})
        if "if-none-match" in req.headers:
            return httpx.Response(304)
        return httpx.Response(200, content=b"page", headers={"etag": '"v1"'})

    async def scenario():
        fetch._async_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        async with fetch:
            initial = await fetch.aget(ROOT + "redirect")
            assert initial.extensions["redirect_chain"] == [
                {"url": ROOT + "redirect", "status": 301}
            ]
            fetch.cache_ttl_seconds = 3600
            fetch.min_interval = 100
            sleep = AsyncMock()
            monkeypatch.setattr(common.asyncio, "sleep", sleep)
            cached = await fetch.aget(ROOT)
            sleep.assert_awaited()
            assert cached.content == b"page"
            assert cached.extensions["observed_at"] == initial.extensions["observed_at"]
            assert "revalidated_at" in cached.extensions
            fetch.cache_ttl_seconds = -1
            await fetch.aget(ROOT)
            assert "if-none-match" not in requests[-1].headers
            assert fetch.invalidate_cache(ROOT) == 1
            assert fetch.invalidate_cache(ROOT) == 0
            await fetch.aget(ROOT + "new")
            assert fetch.invalidate_cache() == 1
        assert fetch.async_client.is_closed

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "status,headers,reason",
    [
        (302, {}, "missing location"),
        (307, {"location": "/loop"}, "Too many redirects"),
        (200, {}, "byte/time limit"),
    ],
)
def test_async_limits(fetch, status, headers, reason):
    def handler(req):
        return httpx.Response(status, headers=headers, content=b"large" if status == 200 else b"")

    async def scenario():
        fetch.max_bytes = 2
        fetch._async_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        async with fetch:
            await fetch.aget(ROOT)

    with pytest.raises(ValueError, match=reason):
        asyncio.run(scenario())
    assert not list(fetch.cache_dir.glob("*.json"))


def test_async_client_lifecycle():
    async def scenario():
        with common.Fetcher() as fetcher:
            async with fetcher:
                assert not fetcher.async_client.is_closed
            assert fetcher.async_client.is_closed
            assert fetcher.invalidate_cache() == 0

    asyncio.run(scenario())


@pytest.mark.parametrize("robots_status", [200, 404, 503])
def test_async_crawl_uses_robots_sitemap_and_page_limits(robots_status, monkeypatch):
    async def get(url):
        path = url.removeprefix(ROOT)
        status, body = {
            "robots.txt": (robots_status, "User-agent: *\nDisallow: /private"),
            "sitemap.xml": (
                200,
                "<urlset><url><loc>https://example.org/missing</loc></url></urlset>"
                if robots_status == 200
                else "<broken>",
            ),
            "": (
                200,
                '<a href="/private">x</a><a href="/private#fragment">y</a><a href="/">home</a>',
            ),
            "missing": (404, "missing"),
            "private": (200, "ok"),
        }[path]
        return httpx.Response(
            status,
            headers={"content-type": "text/html"},
            text=body,
            request=httpx.Request("GET", url),
        )

    monkeypatch.setattr(network, "analyse_html", lambda text, url: ([], {}))
    options = SimpleNamespace(max_pages=5, max_depth=1, max_links=5, respect_robots=True)
    job = network.acrawl(ROOT, SimpleNamespace(aget=get), options)
    if robots_status == 503:
        with pytest.raises(RuntimeError, match="503"):
            asyncio.run(job)
        return
    findings, report = asyncio.run(job)
    assert len(report["edges"]) == 2
    if robots_status == 200:
        assert report["robots_blocked"] == [ROOT + "private"]
        assert report["pages"][1]["status_code"] == 404
        assert findings
    else:
        assert report["sitemaps"][0]["parse_error"]
        assert not report["robots_blocked"]
