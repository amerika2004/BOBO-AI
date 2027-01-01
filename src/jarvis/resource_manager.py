"""Shared resource admission and telemetry for local model workloads."""

from __future__ import annotations

import subprocess
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from itertools import count

import psutil


@dataclass(frozen=True, slots=True)
class ResourceSnapshot:
    cpu_percent: float
    memory_total_bytes: int
    memory_available_bytes: int
    memory_percent: float
    gpu_memory_total_mb: int | None
    gpu_memory_used_mb: int | None
    gpu_utilization_percent: int | None
    inference_active: bool
    inference_waiting: int
    sampled_at: str


class ResourceManager:
    """Coordinate local inference and expose best-effort machine telemetry.

    The initial policy intentionally admits one generative inference at a time.
    This prevents the 8B and CPU-offloaded 30B routes from competing for the
    same GPU/host memory on small machines. Deterministic tools remain parallel.
    """

    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._waiters: list[tuple[int, int, object]] = []
        self._sequence = count()
        self._active = False
        self._active_since: float | None = None
        self._active_priority: int | None = None

    @contextmanager
    def inference_slot(
        self, priority: int = 10, timeout: float | None = None
    ) -> Iterator[None]:
        """Acquire the shared inference slot by priority, FIFO within each priority."""
        if not isinstance(priority, int) or isinstance(priority, bool) or priority < 0:
            raise ValueError("Inference priority must be a non-negative integer")
        ticket = (priority, next(self._sequence), object())
        deadline = None if timeout is None else time.monotonic() + max(0.0, timeout)
        with self._condition:
            self._waiters.append(ticket)
            while (
                self._active
                or not self._waiters
                or min(self._waiters, key=lambda item: (item[0], item[1])) is not ticket
            ):
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    self._waiters.remove(ticket)
                    self._condition.notify_all()
                    raise TimeoutError("Timed out waiting for the local inference slot")
                self._condition.wait(remaining)
            self._waiters.remove(ticket)
            self._active = True
            self._active_priority = priority
            self._active_since = time.monotonic()
        try:
            yield
        finally:
            with self._condition:
                self._active = False
                self._active_priority = None
                self._active_since = None
                self._condition.notify_all()

    def status(self) -> dict[str, object]:
        with self._condition:
            return {
                "inference_active": self._active,
                "inference_waiting": len(self._waiters),
                "inference_priority": self._active_priority,
                "inference_active_seconds": (
                    round(time.monotonic() - self._active_since, 3)
                    if self._active_since is not None else 0.0
                ),
                "max_concurrent_inference": 1,
            }

    @staticmethod
    def _gpu_snapshot() -> tuple[int | None, int | None, int | None]:
        try:
            result = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=memory.total,memory.used,utilization.gpu",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=2,
                check=False,
                shell=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if result.returncode != 0 or not result.stdout.strip():
                return None, None, None
            fields = [part.strip() for part in result.stdout.splitlines()[0].split(",")]
            if len(fields) != 3:
                return None, None, None
            return tuple(int(value) for value in fields)  # type: ignore[return-value]
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return None, None, None

    def snapshot(self) -> dict[str, object]:
        """Return a best-effort CPU/RAM/GPU snapshot without blocking inference."""
        memory = psutil.virtual_memory()
        gpu_total, gpu_used, gpu_util = self._gpu_snapshot()
        return {
            **asdict(ResourceSnapshot(
                cpu_percent=psutil.cpu_percent(interval=None),
                memory_total_bytes=int(memory.total),
                memory_available_bytes=int(memory.available),
                memory_percent=float(memory.percent),
                gpu_memory_total_mb=gpu_total,
                gpu_memory_used_mb=gpu_used,
                gpu_utilization_percent=gpu_util,
                inference_active=False,
                inference_waiting=0,
                sampled_at=datetime.now(UTC).isoformat(timespec="seconds"),
            )),
            **self.status(),
        }
