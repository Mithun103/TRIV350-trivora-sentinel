"""Metric parsers, trend math, compact digest builder, and scope/fingerprint helpers."""

from __future__ import annotations

import hashlib
import re
import statistics
from collections import deque
from collections.abc import Sequence

import app.config as cfg
from app.watcher.models import (
    BAD_CONTAINER_STATES,
    BRANCH_PRIORITY,
    CRASH_PHASES,
    ERROR_LOG_RE,
    FATAL_LOG_RE,
    POD_RESOURCE_PREFIXES,
    SEVERITY_RANK,
    WARN_LOG_RE,
    TriggerSignal,
)

_TS_PREFIX_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})\s+")
_IP_PORT_RE = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b")
_UUID_HEX_RE = re.compile(r"\b[0-9a-f]{8,}\b", re.IGNORECASE)
_NUM_UNIT_RE = re.compile(r"\b\d+(?:\.\d+)?(?:ms|s|m|Mi|Gi)?\b")


def summarize_distinct_log_patterns(logs: Sequence[dict] | None, *, max_patterns: int = 6) -> list[dict]:
    """Deduplicate live error/warning log lines into distinct failure signatures per pod."""
    buckets: dict[tuple[str, str, str], dict] = {}
    for entry in (logs or []):
        pod = str(entry.get("pod") or "unknown")
        for raw in entry.get("lines", []):
            line = str(raw or "").strip()
            if not line:
                continue
            is_fatal = bool(FATAL_LOG_RE.search(line))
            is_err = bool(ERROR_LOG_RE.search(line))
            is_warn = bool(WARN_LOG_RE.search(line))
            if not (is_fatal or is_err or is_warn):
                continue
            level = "fatal" if is_fatal else ("error" if is_err else "warn")
            body = _TS_PREFIX_RE.sub("", line).strip()
            sig = _UUID_HEX_RE.sub("<id>", _IP_PORT_RE.sub("<addr>", _NUM_UNIT_RE.sub("<n>", body)))
            sig = re.sub(r"\s+", " ", sig)[:90].lower()
            key = (pod, level, sig)
            bucket = buckets.get(key)
            if bucket is None:
                buckets[key] = {
                    "pod": pod,
                    "level": level,
                    "signature": body[:140],
                    "count": 1,
                    "latest": line[:180],
                }
            else:
                bucket["count"] += 1
                bucket["latest"] = line[:180]

    rank = {"fatal": 3, "error": 2, "warn": 1}
    ordered = sorted(buckets.values(), key=lambda b: (rank.get(b["level"], 0), b["count"]), reverse=True)
    return ordered[:max_patterns]


def parse_cpu_millicores(raw: str | None) -> float | None:
    if not raw or not isinstance(raw, str):
        return None
    val = raw.strip()
    try:
        if val.endswith("n"):
            return float(val[:-1]) / 1_000_000.0
        if val.endswith("u"):
            return float(val[:-1]) / 1_000.0
        if val.endswith("m"):
            return float(val[:-1])
        return float(val) * 1000.0
    except ValueError:
        return None


def parse_memory_mib(raw: str | None) -> float | None:
    if not raw or not isinstance(raw, str):
        return None
    val = raw.strip()
    factors = {
        "Ki": 1.0 / 1024.0,
        "Mi": 1.0,
        "Gi": 1024.0,
        "Ti": 1024.0 * 1024.0,
        "K": 1000.0 / (1024.0 * 1024.0),
        "M": 1_000_000.0 / (1024.0 * 1024.0),
        "G": 1_000_000_000.0 / (1024.0 * 1024.0),
    }
    try:
        for suffix, mult in factors.items():
            if val.endswith(suffix):
                return float(val[: -len(suffix)]) * mult
        return float(val) / (1024.0 * 1024.0)
    except ValueError:
        return None


def detect_trend_or_spike(
    history: deque[float],
    current: float,
    *,
    min_floor: float,
    min_abs_climb: float,
    min_rel_climb: float,
    spike_ratio: float,
) -> tuple[str, str] | None:
    """Detect either a 3-poll monotonic rise or a sudden spike over rolling baseline."""
    if len(history) >= 2:
        prev2, prev1 = history[-2], history[-1]
        if prev2 < prev1 < current and current >= min_floor:
            abs_gain = current - prev2
            rel_gain = (abs_gain / prev2) if prev2 > 0 else 0.0
            if abs_gain >= min_abs_climb and rel_gain >= min_rel_climb:
                return (
                    "monotonic_rise",
                    f"climbing steadily over 3 polls ({prev2:.0f} -> {prev1:.0f} -> {current:.0f}, +{rel_gain * 100:.0f}%)",
                )

    if len(history) >= 3 and current >= min_floor:
        baseline = statistics.median(history)
        if baseline > 0 and current >= baseline * spike_ratio and (current - baseline) >= min_abs_climb:
            return (
                "baseline_spike",
                f"spiked {current / baseline:.1f}x above rolling baseline ({baseline:.0f} -> {current:.0f})",
            )

    return None


def normalize_pod_target(pod_name: str) -> str:
    name = str(pod_name or "").strip()
    return name if name and name != "unknown" else "cluster"


def _sig_attr(sig: TriggerSignal | dict, name: str, default: str = "") -> str:
    if isinstance(sig, dict):
        return str(sig.get(name, default) or default)
    return str(getattr(sig, name, default) or default)


def _is_pod_unhealthy(pod: dict) -> bool:
    phase = pod.get("phase", "Unknown")
    ready = bool(pod.get("ready", False))
    if phase in CRASH_PHASES or phase != "Running" or not ready:
        return True
    return any(
        c.get("state", "unknown") in BAD_CONTAINER_STATES or int(c.get("restarts", 0) or 0) > 0
        for c in pod.get("containers", [])
    )


def extract_primary_target(snapshot: dict, triggers: Sequence[TriggerSignal | dict] = ()) -> str:
    """Derive the pod or resource target without blind healthy-pods[0] bias."""
    ordered = sorted(
        triggers,
        key=lambda s: (
            SEVERITY_RANK.get(_sig_attr(s, "severity", "none"), 0),
            BRANCH_PRIORITY.get(_sig_attr(s, "branch", ""), 0),
        ),
        reverse=True,
    )

    for sig in ordered:
        res = _sig_attr(sig, "resource")
        if res.startswith(POD_RESOURCE_PREFIXES):
            parts = res.split("/")
            if len(parts) >= 2 and parts[1] and parts[1] != "unknown":
                return normalize_pod_target(parts[1])

    if any(_sig_attr(sig, "resource").startswith("logs/") for sig in ordered):
        has_err = any(_sig_attr(sig, "rule") == "log_error_burst" for sig in ordered)
        has_warn = any(_sig_attr(sig, "resource") == "logs/warnings" for sig in ordered)
        for active, regex in ((has_err, ERROR_LOG_RE), (has_warn, WARN_LOG_RE)):
            if not active:
                continue
            for log in snapshot.get("logs", []):
                pod_name = str(log.get("pod", "") or "")
                if pod_name and pod_name != "unknown" and any(regex.search(line) for line in log.get("lines", [])):
                    return normalize_pod_target(pod_name)

    pods = snapshot.get("pods", [])
    for pod in pods:
        if pod.get("name") and _is_pod_unhealthy(pod):
            return normalize_pod_target(str(pod["name"]))

    if pods and pods[0].get("name"):
        return normalize_pod_target(str(pods[0]["name"]))

    return _sig_attr(ordered[0], "resource", "cluster") if ordered else "cluster"


def derive_scope(snapshot: dict, triggers: Sequence[TriggerSignal | dict] = ()) -> str:
    """Return canonical '<namespace>/<pod_or_resource>' scope for cooldown and queueing."""
    ns = snapshot.get("namespace") or getattr(cfg, "K8S_NAMESPACE", "default")
    return f"{ns}/{extract_primary_target(snapshot, triggers)}"


def compute_fingerprint(snapshot: dict, signals: list[TriggerSignal], branch: str) -> str:
    """Hash (namespace, pod_or_target, branch) so symptom drift shares one fingerprint."""
    if not signals:
        return ""
    return hashlib.sha1(f"{derive_scope(snapshot, signals)}:{branch}".encode()).hexdigest()[:12]


def pick_primary_branch(signals: list[TriggerSignal]) -> str:
    if not signals:
        return "healthy"
    return max(signals, key=lambda s: (SEVERITY_RANK[s.severity], BRANCH_PRIORITY.get(s.branch, 0))).branch


def build_digest(snapshot: dict, triggers: list[TriggerSignal] | None = None) -> str:
    """Build a compact telemetry + trigger digest for the downstream AI agent."""
    lines: list[str] = []

    if triggers:
        lines.append("=== Fired Triggers ===")
        for t in triggers[:8]:
            lines.append(f"  [{t.severity.upper()}] {t.rule} ({t.resource}): {t.message}"[:140])

    lines.append("=== Pods ===")
    pods = snapshot.get("pods", [])
    if pods:
        for pod in pods[:8]:
            crash_info = ""
            for c in pod.get("containers", []):
                restarts = int(c.get("restarts", 0) or 0)
                state = c.get("state", "unknown")
                if restarts > 0 or state != "running":
                    crash_info += f" [{c.get('name', '?')}: {state} x{restarts}]"
            lines.append(f"  {pod.get('name', '?')}: {pod.get('phase', '?')} (ready={pod.get('ready', False)}){crash_info}"[:120])
    elif snapshot.get("available_pods"):
        lines.append("  Namespace pods: " + ", ".join(str(n) for n in snapshot["available_pods"][:8])[:120])

    events = snapshot.get("events", [])
    if events:
        lines.append("=== Warning Events ===")
        for ev in events[:5]:
            lines.append(
                f"  {ev.get('pod', '?')}: {ev.get('reason', '?')} ({ev.get('count', 1)}x) - {ev.get('message', '')[:60]}"[:120]
            )

    distinct_patterns = summarize_distinct_log_patterns(snapshot.get("logs", []), max_patterns=6)
    other_lines: list[str] = []
    for log in snapshot.get("logs", []):
        pod = log.get("pod", "?")
        for raw in log.get("lines", [])[-3:]:
            if not (ERROR_LOG_RE.search(raw) or WARN_LOG_RE.search(raw)):
                text = "[" + raw.split("[", 1)[1].strip() if ("[" in raw and "]" in raw) else raw.strip()
                other_lines.append(f"{pod}: {text}")

    selected_logs = [f"{p['pod']}: [{p['count']}x] {p['signature']}" for p in distinct_patterns] + other_lines[-2:]
    if selected_logs:
        lines.append("=== Recent Logs ===")
        lines.extend(f"  {line[:150]}" for line in selected_logs[:8])

    metrics = snapshot.get("metrics", [])
    if metrics and "error" not in metrics[0]:
        lines.append("=== Resource Usage ===")
        for metric in metrics[:6]:
            for c in metric.get("containers", [])[:2]:
                lines.append(f"  {metric.get('pod', '?')}: CPU={c.get('cpu', '?')} Memory={c.get('memory', '?')}")

    app_metrics = snapshot.get("app_metrics") or {}
    if app_metrics:
        flat_parts = [f"{k}={v}" for k, v in app_metrics.items() if isinstance(v, (int, float, str)) and not isinstance(v, bool)]
        http_m = app_metrics.get("http") if isinstance(app_metrics.get("http"), dict) else {}
        if http_m:
            flat_parts.append(f"rps={http_m.get('rps', 0)}")
            flat_parts.append(f"5xx={http_m.get('requests_5xx', 0)} ({http_m.get('error_rate_pct', 0)}%)")
            flat_parts.append(f"app_lat={http_m.get('avg_latency_ms', 0)}ms")
        if flat_parts:
            lines.append("=== App & Capacity Metrics ===")
            lines.append("  " + ", ".join(flat_parts)[:240])

    probe = snapshot.get("probe") or {}
    if probe:
        lines.append("=== Probe ===")
        lines.append(
            f"  ok={probe.get('ok', True)} status={probe.get('status_code', 0)} latency={probe.get('latency_ms', 0)}ms"
        )

    return "\n".join(lines)
