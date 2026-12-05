"""Shared types, rule constants, and thread-safe state for the SRE Watcher."""

from __future__ import annotations

import re
import threading
from collections import deque
from dataclasses import dataclass, field

SEVERITY_RANK = {"none": 0, "warning": 1, "high": 2, "critical": 3}
BRANCH_PRIORITY = {"container_crash": 3, "resource_pressure": 2, "app_degraded": 1}

CRASH_PHASES = {"CrashLoopBackOff", "Failed", "Error", "ImagePullBackOff", "ErrImagePull"}
BAD_CONTAINER_STATES = {"terminated", "waiting"}
HARD_CONTAINER_REASONS = {
    "CrashLoopBackOff",
    "ImagePullBackOff",
    "ErrImagePull",
    "CreateContainerConfigError",
    "InvalidImageName",
    "RunContainerError",
    "OOMKilled",
    "ContainerCannotRun",
}
CRITICAL_EVENT_REASONS = {
    "CrashLoopBackOff",
    "OOMKilling",
    "OOMKilled",
    "Failed",
    "Evicted",
    "BackOff",
    "ImagePullBackOff",
    "ErrImagePull",
    "FailedMount",
    "FailedScheduling",
    "Unhealthy",
}

ERROR_LOG_RE = re.compile(
    r"(\b(ERROR|CRITICAL|FATAL|EXCEPTION|OOMKILLED|PANIC|TRACEBACK|No space left on device|Too Many Requests)\b"
    r"|[A-Za-z]+Error:|connection refused|timed out|pool exhausted|OutOfMemoryError)",
    re.IGNORECASE,
)
FATAL_LOG_RE = re.compile(
    r"(\b(FATAL|CRITICAL|PANIC|OOMKILLED|TRACEBACK)\b|RuntimeError:|Out of memory|pod failure injected)",
    re.IGNORECASE,
)
WARN_LOG_RE = re.compile(r"\b(WARN|WARNING)\b", re.IGNORECASE)
HIGH_SIGNAL_WARN_RE = re.compile(
    r"(expires?\s+in|cert(ificate)?.*expir|disk\s*(usage|space)|ephemeral|no space|"
    r"file descriptors?|ulimit|inode|connection pool|pool.*(capacity|exhaust|wait)|"
    r"backlog|consumer lag|queue depth|gc pause|heap|memory pressure|jwks|token refresh)",
    re.IGNORECASE,
)

HISTORY_WINDOW = 12
SCOPE_STATE_TTL_SECONDS = 600.0
POD_RESOURCE_PREFIXES = ("pod/", "container/", "event/", "metric/")
IMMEDIATE_WARNING_RULES = {
    "log_high_signal_warning",
    "memory_rising_trend",
    "cpu_rising_trend",
    "probe_latency_rising_trend",
}


@dataclass(frozen=True)
class TriggerSignal:
    """Single deterministic SRE rule that fired on a snapshot."""

    rule: str
    severity: str       # "warning" | "high" | "critical"
    branch: str         # "container_crash" | "app_degraded" | "resource_pressure"
    resource: str       # e.g. "pod/sentinel-app", "probe/http"
    message: str


@dataclass
class WatcherResult:
    """Result of the SRE wake-up evaluation, ready for the downstream AI agent."""

    wake: bool
    alert_type: str              # "none" | "precaution" | "incident"
    status: str                  # "healthy" | "precaution" | "pending" | "firing" | "cooldown" | "resolved"
    severity: str                # "none" | "warning" | "high" | "critical"
    predicted_branch: str        # "healthy" | "container_crash" | "app_degraded" | "resource_pressure"
    wake_reason: str
    triggers: list[dict] = field(default_factory=list)
    fingerprint: str = ""
    digest: str = ""
    digest_tokens: int = 0
    eval_latency_ms: float = 0.0


@dataclass
class ScopeAlertState:
    last_wake_time: float = 0.0
    active_fingerprint: str = ""
    active_severity: str = "none"
    warning_streak: int = 0
    is_pod_scope: bool = True


class WatcherState:
    """Thread-safe container for per-scope alert state and rolling metric histories."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.scope_states: dict[str, ScopeAlertState] = {}
        self.prev_restarts: dict[tuple[str, str], int] = {}
        self.cpu_history: dict[tuple[str, str], deque[float]] = {}
        self.mem_history: dict[tuple[str, str], deque[float]] = {}
        self.latency_history: deque[float] = deque(maxlen=HISTORY_WINDOW)

    def clear(self) -> None:
        with self.lock:
            self.scope_states.clear()
            self.prev_restarts.clear()
            self.cpu_history.clear()
            self.mem_history.clear()
            self.latency_history.clear()
