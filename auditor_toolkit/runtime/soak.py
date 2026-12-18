"""7-day soak test — continuous operation validation."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path


@dataclass(frozen=True)
class SoakMetrics:
    timestamp: str = ""
    queue_depth: int = 0
    jobs_completed: int | None = None
    jobs_failed: int | None = None
    retries: int | None = None
    dlq_count: int = 0
    quarantine_count: int = 0
    worker_count: int = 0
    browser_crashes: int = 0
    memory_mb: int = 0
    disk_usage_pct: float = 0.0
    findings_count: int = 0
    high_confidence_findings: int = 0
    proof_success_count: int = 0
    review_package_count: int = 0
    false_positive_count: int = 0
    golden_corpus_pass: int = 0
    golden_corpus_fail: int = 0
    paid_calls: int | None = None
    cost_microusd: int | None = None
    duplicate_actions: int | None = None
    external_sends: int | None = None


@dataclass
class SoakRunner:
    output_dir: Path
    start_time: str = ""
    duration_hours: int = 168
    metrics_interval_seconds: int = 60
    running: bool = False
    snapshot_count: int = 0

    _first: datetime | None = field(default=None, init=False)
    _last: datetime | None = field(default=None, init=False)
    _digests: list[bytes] = field(default_factory=list, init=False, repr=False)
    _continuous: bool = field(default=True, init=False)

    def start(self) -> None:
        if self.start_time or self.running:
            raise RuntimeError("Use a new runner and directory for each observation window")
        if not all(math.isfinite(value) and value > 0 for value in (self.metrics_interval_seconds, self.duration_hours)):
            raise ValueError("Expected positive duration and sampling interval")
        self.output_dir.mkdir(parents=True, exist_ok=True)
        if any(self.output_dir.iterdir()):
            raise FileExistsError("Observation directory must be empty")
        self.start_time = datetime.now(UTC).isoformat()
        self.running = True

    def stop(self) -> None:
        self.running = False

    def record_metrics(self, metrics: SoakMetrics) -> Path:
        if not self.running:
            raise RuntimeError("Start observation before recording metrics")
        now = datetime.now(UTC)
        previous = self._last or datetime.fromisoformat(self.start_time)
        gap = (now - previous).total_seconds()
        # Allow scheduling jitter, but never count a missed sampling interval.
        valid = 0 <= gap < 2 * self.metrics_interval_seconds
        counters = (metrics.jobs_completed, metrics.jobs_failed, metrics.retries,
                    metrics.paid_calls, metrics.cost_microusd, metrics.duplicate_actions,
                    metrics.external_sends)
        observed = all(type(value) is int and value >= 0 for value in counters)
        snapshot = self.output_dir / f"sample-{self.snapshot_count + 1:06d}"
        snapshot.mkdir()
        path = snapshot / "metrics.json"
        record = dict(asdict(metrics), recorded_at=now.isoformat(),
                      interval_ok=valid, counters_present=observed)
        payload = json.dumps(record, indent=2, allow_nan=False).encode("utf-8")
        path.write_bytes(payload)
        self._digests.append(hashlib.sha256(payload).digest())
        self._continuous = self._continuous and valid and observed
        self._first = self._first or now
        self._last = now
        self.snapshot_count += 1
        return path

    @property
    def elapsed_hours(self) -> float:
        """Only count time through the most recent persisted observation."""
        if self._last is None or self._first is None:
            return 0.0
        return (self._last - self._first).total_seconds() / 3600

    @property
    def is_complete(self) -> bool:
        """Window coverage only. Review recorded failures and costs separately."""
        if not self._continuous or self.snapshot_count < 2 or self.elapsed_hours < self.duration_hours:
            return False
        if len(self._digests) != self.snapshot_count:
            return False
        try:
            for index, expected in enumerate(self._digests, start=1):
                path = self.output_dir / f"sample-{index:06d}" / "metrics.json"
                if hashlib.sha256(path.read_bytes()).digest() != expected:
                    return False
        except OSError:
            return False
        return True
