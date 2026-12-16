"""The live trial installs the base CLI without portal extras."""

import subprocess
import sys


def test_audit_help_without_portal_packages():
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
for module in ("argon2", "fastapi", "uvicorn", "multipart"):
    sys.modules[module] = None
from auditor_toolkit.cli import main
main(["audit", "--help"])
""",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    assert "--max-bytes" in result.stdout
    assert "--output-root" in result.stdout


def test_portal_commands(tmp_path, monkeypatch, capsys):
    from unittest.mock import Mock

    import pytest

    pytest.importorskip("argon2")
    pytest.importorskip("fastapi")
    from auditor_toolkit.cli import create_parser
    from auditor_toolkit.commands import registry

    parser = create_parser()

    def invoke(*argv):
        args = parser.parse_args([*argv, "--output-root", str(tmp_path)])
        return registry.get(args.command).execute(args)

    setup = Mock()
    monkeypatch.setattr("auditor_toolkit.portal.setup_password", setup)
    monkeypatch.setattr("getpass.getpass", lambda prompt: "fixture-only")
    assert invoke("dashboard", "--port", "70000") == 1
    assert invoke("dashboard", "--set-password") == 0
    setup.assert_called_once_with(str(tmp_path), "fixture-only")
    assert invoke("region", "list") == 0
    assert invoke("region", "create", "--region", "west") == 0
    assert invoke("region", "list") == 0
    assert "west [" in capsys.readouterr().out
    assert invoke("region", "config", "--region", "west") == 0


def test_region_list_rejects_file(tmp_path):
    from argparse import Namespace

    from auditor_toolkit.commands.region import RegionCommand

    (tmp_path / "regions").touch()
    assert RegionCommand()._cmd_list(Namespace(output_root=tmp_path)) == 1
