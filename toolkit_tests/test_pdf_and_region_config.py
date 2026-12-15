import asyncio
from argparse import Namespace
from unittest.mock import AsyncMock, Mock

import httpx

from auditor_toolkit import browser, config
from auditor_toolkit.commands.region import RegionCommand


def test_pdf_uses_async_conversion(tmp_path, monkeypatch):
    source = tmp_path / "input.html"
    source.write_text("<p>test</p>")
    output = tmp_path / "result.pdf"
    monkeypatch.setattr(browser, "workspace_path", lambda path, **kw: path)
    monkeypatch.setattr(config, "get_settings", lambda: Namespace(gotenberg_url="https://example.org"))
    post = AsyncMock(return_value=Mock(content=b"%PDF-test"))
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    asyncio.run(browser.export_pdf_async(source, output, Namespace(use_gotenberg=True)))
    post.assert_awaited_once()
    assert post.await_args.args == ("https://example.org/forms/html",)
    assert post.await_args.kwargs["files"]["index.html"][1] == source.read_text()
    assert output.read_bytes() == b"%PDF-test"


def test_region_default_display_and_update(tmp_path, capsys):
    args = Namespace(region="west", output_root=tmp_path, set=None, show=False)
    command = RegionCommand()
    assert command._cmd_config(args) == 1
    (tmp_path / "regions" / "west").mkdir(parents=True)
    assert command._cmd_config(args) == 0
    assert "No configuration" in capsys.readouterr().out
    args.set = tmp_path / "settings.json"
    args.set.write_text('{"location": "Auckland"}')
    assert command._cmd_config(args) == 0
    args.set = None
    assert command._cmd_config(args) == 0
    assert "Auckland" in capsys.readouterr().out
