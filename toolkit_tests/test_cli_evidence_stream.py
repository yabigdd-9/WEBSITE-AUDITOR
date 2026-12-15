import json
import logging
from unittest.mock import patch

import pytest

from auditor_toolkit import cli
from scripts.cloud_real_opportunity_trial import _verified_report


@pytest.mark.parametrize("flags", [[], ["--json-log"]])
def test_review_can_parse_logged_audit(tmp_path, capsys, flags):
    url = "https://example.org/"
    path = tmp_path / "report.json"
    report = {
        "url": url,
        "run_id": "example",
        "health_score": 90,
        "status": "complete",
        "artifacts": {"json": str(path)},
        "defects": [],
        "checks": {"fetch": {"required": True, "status": "ok"}},
    }
    path.write_text(json.dumps(report))

    def audit(target, options):
        logging.getLogger("audit").info("processing report")
        return report

    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    try:
        with patch("auditor_toolkit.commands.audit.run_audit", audit):
            assert cli.main([*flags, "audit", url]) == 0
        captured = capsys.readouterr()
        assert "processing report" in captured.err
        assert _verified_report(captured.out, tmp_path, url) == report
    finally:
        root.handlers[:] = handlers
        root.setLevel(level)
