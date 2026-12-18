"""Tests for runtime soak test runner."""

import json
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

from auditor_toolkit.runtime.soak import SoakMetrics, SoakRunner


def test_soak_runner_start():
    runner = SoakRunner(output_dir=Path(tempfile.mkdtemp()))
    runner.start()
    assert runner.running
    assert runner.start_time


def test_soak_runner_stop():
    runner = SoakRunner(output_dir=Path(tempfile.mkdtemp()))
    runner.start()
    runner.stop()
    assert not runner.running


def test_soak_record_metrics(tmp_path):
    runner = SoakRunner(output_dir=tmp_path, duration_hours=0.01)  # Very short for testing
    runner.start()
    metrics = SoakMetrics(
        queue_depth=10,
        jobs_completed=5,
        memory_mb=100,
    )
    path = runner.record_metrics(metrics)
    assert path.exists()
    assert runner.snapshot_count == 1


def test_old_start_time_alone_is_incomplete():
    runner = SoakRunner(output_dir=Path(tempfile.mkdtemp()), duration_hours=0)
    runner.start_time = "2020-01-01T00:00:00+00:00"  # Long ago
    assert not runner.is_complete


def test_soak_not_complete():
    runner = SoakRunner(output_dir=Path(tempfile.mkdtemp()), duration_hours=9999)
    runner.start()
    assert not runner.is_complete


def test_missing_evidence_and_invalid_lifecycle(tmp_path):
    runner = SoakRunner(tmp_path)
    with pytest.raises(RuntimeError):
        runner.record_metrics(SoakMetrics())
    with pytest.raises(ValueError):
        SoakRunner(tmp_path, duration_hours=0).start()
    runner.start()
    with pytest.raises(RuntimeError):
        runner.start()
    assert not json.loads(runner.record_metrics(SoakMetrics()).read_text())["counters_present"]
    runner.stop()
    with pytest.raises(FileExistsError):
        SoakRunner(tmp_path).start()
    with pytest.raises(RuntimeError):
        runner.record_metrics(SoakMetrics())


@pytest.mark.parametrize("offset,complete", [(60, True), (120, False), (-1, False)])
def test_window_requires_continuous_observations(tmp_path, offset, complete):
    runner = SoakRunner(tmp_path, duration_hours=1 / 60)
    sample = SoakMetrics(paid_calls=0, cost_microusd=0, duplicate_actions=0,
                         external_sends=0, jobs_completed=3, retries=2, jobs_failed=1)
    start = datetime.now(UTC)
    with patch("auditor_toolkit.runtime.soak.datetime", wraps=datetime) as clock:
        clock.now.return_value = start
        runner.start()
        runner.record_metrics(sample)
        clock.now.return_value = start + timedelta(seconds=offset)
        path = runner.record_metrics(sample)
        runner.stop()
        clock.now.return_value = start + timedelta(days=8)
        assert runner.elapsed_hours == pytest.approx(offset / 3600)
        assert runner.is_complete is complete
        assert json.loads(path.read_text())["retries"] == 2


@pytest.mark.parametrize("damage", ["delete", "edit"])
def test_completion_requires_intact_observation_files(tmp_path, damage):
    runner = SoakRunner(tmp_path, duration_hours=1 / 60)
    sample = SoakMetrics(paid_calls=0, cost_microusd=0, duplicate_actions=0,
                         external_sends=0, jobs_completed=1, retries=0, jobs_failed=0)
    start = datetime.now(UTC)
    with patch("auditor_toolkit.runtime.soak.datetime", wraps=datetime) as clock:
        clock.now.return_value = start
        runner.start()
        first = runner.record_metrics(sample)
        clock.now.return_value = start + timedelta(minutes=1)
        runner.record_metrics(sample)
        runner.stop()
    assert runner.is_complete
    if damage == "delete":
        first.unlink()
    else:
        record = json.loads(first.read_text())
        record["jobs_completed"] = 999
        first.write_text(json.dumps(record))
    assert not runner.is_complete


@pytest.mark.parametrize("setting", [{"duration_hours": float("nan")}, {"metrics_interval_seconds": float("inf")}])
def test_nonfinite_window_settings_are_rejected(tmp_path, setting):
    with pytest.raises(ValueError):
        SoakRunner(tmp_path, **setting).start()
