"""The live trial installs the base CLI without portal extras."""
import subprocess
import sys


def test_audit_help_without_portal_packages():
    result = subprocess.run(
        [sys.executable, "-c", """
import sys
for module in ("argon2", "fastapi", "uvicorn", "multipart"):
    sys.modules[module] = None
from auditor_toolkit.cli import main
main(["audit", "--help"])
"""],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    assert "--max-bytes" in result.stdout
    assert "--output-root" in result.stdout
