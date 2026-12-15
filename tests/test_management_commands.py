import json
from unittest.mock import MagicMock

import pytest

from auditor_toolkit import secret_rotation
from auditor_toolkit.cli import create_parser
from auditor_toolkit.commands import registry, tracing


@pytest.fixture
def invoke(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    parser = create_parser()

    def run(command, expected=0):
        args = parser.parse_args(command.split())
        assert registry.get(args.command).execute(args) == expected
        return capsys.readouterr().out

    return run


def test_plugin_management(invoke):
    plugins = json.loads(invoke("plugin list --enabled-only --json"))
    name = plugins[0]["id"]
    assert name in invoke("plugin info " + name)
    try:
        assert name in invoke("plugin disable " + name)
        assert name not in {
            item["id"] for item in json.loads(invoke("plugin list --enabled-only --json"))
        }
    finally:
        invoke("plugin enable " + name)
    assert name in invoke("plugin list")
    for action in ("enable", "disable", "info"):
        assert "missing" in invoke("plugin " + action + " missing", 1)
    assert "missing" in invoke("plugin load-directory missing", 1)
    assert "0 plugin modules" in invoke("plugin load-directory .")
    assert "0 plugins" in invoke("plugin load-entry-points --group missing.example")


def test_rotation_lifecycle(invoke, monkeypatch):
    backend = MagicMock()
    monkeypatch.setattr(secret_rotation, "_keychain", lambda: backend)
    assert "added" in invoke("secret-rotation add-policy short --max-age 2")
    assert "token" in invoke("secret-rotation set token first --policy short")
    assert "token" in invoke("secret-rotation check")
    assert "version 2" in invoke("secret-rotation rotate token --value second")
    backend.set_password.assert_called_with("website-auditor", "token", "second")
    assert "token" in invoke("secret-rotation list")
    assert "token" in invoke("secret-rotation delete token")
    assert "up to date" in invoke("secret-rotation check")
    assert "Failed" in invoke("secret-rotation rotate missing", 1)


def test_tracing_configuration(invoke, monkeypatch):
    monkeypatch.setattr(tracing, "get_tracer", lambda: None)
    monkeypatch.setenv("WA_TRACING_SERVICE_NAME", "original")
    monkeypatch.setattr(tracing, "init_tracing", lambda **kw: True)
    monkeypatch.setattr(tracing, "init_tracing_from_env", lambda: False)
    assert "Enabled:" in invoke("tracing status")
    assert "example" in invoke("tracing init --service-name example --console")
    assert "not enabled" in invoke("tracing env", 1)


def test_schema_validation_diagnostics(tmp_path):
    from auditor_toolkit import schema_validation as schema

    plan = tmp_path / "MASTER_PLAN.yaml"
    agency = tmp_path / "agency_config.json"
    missing = schema.validate_all_configs(tmp_path)
    assert missing[agency.name]["optional"]
    assert not missing[plan.name]["valid"]
    for path, validate in [
        (plan, schema.validate_master_plan),
        (agency, schema.validate_agency_config),
    ]:
        assert not validate(path)[0]
        path.write_text("[")
        assert "parse error" in validate(path)[1][0]
        path.write_text("{}")
        assert validate(path)[1]
    plan.write_text('plan: {name: example, version: "1"}')
    agency.write_text(
        json.dumps(
            {"agency_name": "Example", "clients": [{"name": "Site", "domain": "example.org"}]}
        )
    )
    result = schema.validate_all_configs(tmp_path)
    assert result[plan.name]["valid"], result
    assert result[agency.name]["client_count"] == 1


def test_audit_metrics_lifecycle():
    from auditor_toolkit import metrics

    findings = [{"severity": "warning", "check": "fixture"}]
    count = metrics.audit_defects_total.labels(severity="warning", category="fixture")
    before = count._value.get()
    with metrics.audit_metrics_context("fixture", "https://example.org", "test") as ctx:
        assert metrics.get_current_context() is ctx
        ctx.record_check_start("fixture")
        ctx.record_check_complete("fixture", "ok", findings)
        assert not ctx.check_timers
        ctx.record_http_request("GET", "example.org", 200, 0.1, 120)
        ctx.record_cache_hit("fixture")
        ctx.record_cache_miss("fixture")
        ctx.record_rate_limit_delay("example.org", 0.2)
        ctx.record_external_api("fixture", "ok", 0.1)
        ctx.record_error("timeout", "fixture")
        ctx.record_audit_complete("ok", 90, 1)
    assert metrics.get_current_context() is None
    metrics.record_audit_metrics(
        "fixture",
        "https://example.org",
        "test",
        "ok",
        90,
        findings,
        {"fixture": {"status": "ok", "elapsed_ms": 10}},
        150,
    )
    assert count._value.get() == before + 2
