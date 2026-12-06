"""Deterministic SRE rule & dynamic trend evaluators split by telemetry domain."""

from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import re

import app.config as cfg
from app.watcher.models import (
    BAD_CONTAINER_STATES,
    CRASH_PHASES,
    CRITICAL_EVENT_REASONS,
    ERROR_LOG_RE,
    FATAL_LOG_RE,
    HARD_CONTAINER_REASONS,
    HIGH_SIGNAL_WARN_RE,
    HISTORY_WINDOW,
    WARN_LOG_RE,
    TriggerSignal,
    WatcherState,
)
from app.watcher.parsers import detect_trend_or_spike, parse_cpu_millicores, parse_memory_mib, summarize_distinct_log_patterns


def _eval_pods_and_restarts(snapshot: dict, state: WatcherState, *, track_history: bool) -> list[TriggerSignal]:
    restart_precaution = int(getattr(cfg, "POD_RESTART_PRECAUTION", 2))
    restart_threshold = int(getattr(cfg, "POD_RESTART_THRESHOLD", 3))
    startup_grace_s = float(getattr(cfg, "POD_STARTUP_GRACE_SECONDS", 25))
    signals: list[TriggerSignal] = []

    for pod in snapshot.get("pods", []):
        if pod.get("terminating"):
            continue

        pod_name = pod.get("name", "unknown")
        phase = pod.get("phase", "Unknown")
        ready = bool(pod.get("ready", False))
        containers = pod.get("containers", [])
        total_restarts = sum(int(c.get("restarts", 0) or 0) for c in containers)
        age_s = pod.get("age_seconds")
        in_startup_grace = isinstance(age_s, (int, float)) and age_s < startup_grace_s and total_restarts == 0
        bad_containers = [c for c in containers if c.get("state", "unknown") in BAD_CONTAINER_STATES]
        hard_fail = any(
            c.get("reason") in HARD_CONTAINER_REASONS
            or (c.get("last_reason") == "OOMKilled" and not (phase == "Running" and ready and c.get("ready", ready)))
            for c in containers
        )

        if phase in CRASH_PHASES or hard_fail or (bad_containers and not in_startup_grace):
            states = ", ".join(
                f"{c.get('name', '?')}={c.get('reason') or c.get('state', '?')}" for c in bad_containers
            ) or (containers[0].get("reason") if containers else "")
            detail = f"phase={phase}, ready={ready}" + (f" ({states})" if states else "")
            signals.append(
                TriggerSignal("pod_crash_loop", "critical", "container_crash", f"pod/{pod_name}", f"{pod_name} is failing: {detail}")
            )
        elif (phase != "Running" or not ready) and not in_startup_grace:
            signals.append(
                TriggerSignal("pod_not_ready", "high", "container_crash", f"pod/{pod_name}", f"{pod_name} is not healthy: phase={phase}, ready={ready}")
            )

        for c in containers:
            cname = c.get("name", "unknown")
            restarts = int(c.get("restarts", 0) or 0)
            key = (pod_name, cname)

            delta = 0
            if track_history:
                prev = state.prev_restarts.get(key)
                state.prev_restarts[key] = restarts
                delta = (restarts - prev) if prev is not None and restarts >= prev else 0

            res = f"container/{pod_name}/{cname}"
            if delta > 0:
                signals.append(
                    TriggerSignal("container_restart_spike", "high", "container_crash", res, f"{cname} restarted +{delta} time(s) (total={restarts})")
                )
            elif phase not in CRASH_PHASES and not bad_containers and (not ready or (isinstance(age_s, (int, float)) and age_s < 180)):
                if restarts >= restart_threshold:
                    signals.append(
                        TriggerSignal("container_high_restarts", "warning", "container_crash", res, f"{cname} has high restart count ({restarts} >= {restart_threshold})")
                    )
                elif restarts >= restart_precaution:
                    signals.append(
                        TriggerSignal("container_restart_precaution", "warning", "container_crash", res, f"{cname} showing early restarts ({restarts} >= {restart_precaution}) while running")
                    )

    return signals


def _is_stale_event(last_seen: str | None, max_age_s: int) -> bool:
    if not last_seen or max_age_s <= 0:
        return False
    try:
        raw = str(last_seen).strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - dt).total_seconds() > max_age_s
    except ValueError:
        return False


def _eval_events(snapshot: dict) -> list[TriggerSignal]:
    max_age_s = int(getattr(cfg, "EVENT_MAX_AGE_SECONDS", 300))
    startup_grace_s = float(getattr(cfg, "POD_STARTUP_GRACE_SECONDS", 60))
    pod_map = {p.get("name"): p for p in snapshot.get("pods", []) if p.get("name")}
    signals: list[TriggerSignal] = []
    for event in snapshot.get("events", []):
        if _is_stale_event(event.get("last_seen"), max_age_s):
            continue
        pod_name = event.get("pod", "unknown")
        reason = event.get("reason", "Warning")
        count = int(event.get("count", 1) or 1)
        pod_info = pod_map.get(pod_name)
        if pod_info:
            if pod_info.get("terminating"):
                continue
            restarts = sum(int(c.get("restarts", 0) or 0) for c in pod_info.get("containers", []))
            age_s = pod_info.get("age_seconds")
            if reason in {"Unhealthy", "BackOff"}:
                # Pod recovered (Running + Ready=True) or is still in startup warmup -> skip stale/warmup probe noise
                if pod_info.get("phase") == "Running" and pod_info.get("ready"):
                    continue
                if isinstance(age_s, (int, float)) and age_s < startup_grace_s and restarts == 0:
                    continue
        if reason in CRITICAL_EVENT_REASONS or count >= 2:
            sev = "critical" if reason in {"OOMKilling", "OOMKilled", "CrashLoopBackOff", "Evicted"} else "high"
            signals.append(
                TriggerSignal(
                    "k8s_warning_event",
                    sev,
                    "container_crash",
                    f"event/{pod_name}/{reason}",
                    f"{reason} ({count}x) on {pod_name}: {event.get('message', '')[:100]}",
                )
            )
    return signals


def _eval_probe(snapshot: dict, state: WatcherState, *, track_history: bool) -> list[TriggerSignal]:
    probe = snapshot.get("probe") or {}
    if not probe:
        return []

    warn_ms = int(getattr(cfg, "PROBE_LATENCY_WARN_MS", 900))
    high_ms = int(getattr(cfg, "PROBE_LATENCY_HIGH_MS", 2000))
    probe_ok = bool(probe.get("ok", True))
    status_code = int(probe.get("status_code", 200) or 0)
    latency_ms = float(probe.get("latency_ms", 0) or 0)
    signals: list[TriggerSignal] = []

    if not probe_ok or status_code >= 500 or status_code == 0:
        signals.append(
            TriggerSignal("probe_failed", "critical", "app_degraded", "probe/http", f"HTTP probe failed (ok={probe_ok}, status={status_code}, latency={latency_ms:.0f}ms)")
        )
    elif latency_ms >= high_ms:
        signals.append(
            TriggerSignal("probe_high_latency", "high", "app_degraded", "probe/http", f"HTTP probe latency critical ({latency_ms:.0f}ms >= {high_ms}ms)")
        )
    else:
        trend = (
            detect_trend_or_spike(
                state.latency_history,
                latency_ms,
                min_floor=400.0,
                min_abs_climb=200.0,
                min_rel_climb=0.40,
                spike_ratio=2.0,
            )
            if track_history
            else None
        )
        if latency_ms >= warn_ms:
            signals.append(
                TriggerSignal("probe_latency_precaution", "warning", "app_degraded", "probe/http", f"HTTP probe latency elevated ({latency_ms:.0f}ms >= {warn_ms}ms)")
            )
        elif trend is not None:
            signals.append(
                TriggerSignal("probe_latency_rising_trend", "warning", "app_degraded", "probe/http", f"HTTP probe latency {trend[1]}")
            )

    if track_history:
        state.latency_history.append(latency_ms)
    return signals


_EXPLICIT_ERR_RE = re.compile(r"\bERROR\b", re.IGNORECASE)


def _eval_logs(snapshot: dict) -> list[TriggerSignal]:
    warn_threshold = int(getattr(cfg, "WARN_LOG_THRESHOLD", 2))
    err_warn_threshold = int(getattr(cfg, "ERROR_LOG_THRESHOLD", 2))
    err_high_threshold = int(getattr(cfg, "ERROR_LOG_HIGH_THRESHOLD", 4))
    fatal_hits: list[str] = []
    error_hits: list[str] = []
    warn_hits: list[str] = []
    high_signal_warns: list[str] = []

    for log in snapshot.get("logs", []):
        pod_name = log.get("pod", "unknown")
        for line in log.get("lines", []):
            if FATAL_LOG_RE.search(line):
                entry = f"{pod_name}: {line.strip()[:90]}"
                fatal_hits.append(entry)
                error_hits.append(entry)
            elif WARN_LOG_RE.search(line) and not _EXPLICIT_ERR_RE.search(line):
                entry = f"{pod_name}: {line.strip()[:90]}"
                warn_hits.append(entry)
                if HIGH_SIGNAL_WARN_RE.search(line):
                    high_signal_warns.append(entry)
            elif ERROR_LOG_RE.search(line):
                error_hits.append(f"{pod_name}: {line.strip()[:90]}")

    signals: list[TriggerSignal] = []
    if fatal_hits or len(error_hits) >= err_warn_threshold:
        sev = "high" if (fatal_hits or len(error_hits) >= err_high_threshold) else "warning"
        err_patterns = [p for p in summarize_distinct_log_patterns(snapshot.get("logs", []), max_patterns=4) if p["level"] in {"fatal", "error"}]
        if len(err_patterns) > 1:
            samples = " | ".join(f"[{p['count']}x] {p['signature'][:60]}" for p in err_patterns[:3])
            msg = f"{len(error_hits)} error/fatal log line(s) across {len(err_patterns)} patterns: {samples}"
        else:
            sample = (fatal_hits or error_hits)[0]
            msg = f"{len(error_hits)} error/fatal log line(s) detected (e.g. {sample})"
        signals.append(
            TriggerSignal(
                "log_error_burst",
                sev,
                "app_degraded",
                "logs/cluster",
                msg,
            )
        )
    if high_signal_warns:
        signals.append(
            TriggerSignal("log_high_signal_warning", "warning", "app_degraded", "logs/warnings", f"High-signal warning detected: {high_signal_warns[0]}")
        )
    elif len(warn_hits) >= warn_threshold:
        signals.append(
            TriggerSignal("log_warn_burst", "warning", "app_degraded", "logs/warnings", f"{len(warn_hits)} warning log line(s) detected (e.g. {warn_hits[0]})")
        )
    return signals


def _eval_resource_dimension(
    *,
    val: float,
    hist: deque[float],
    track_history: bool,
    warn_limit: float,
    high_limit: float,
    unit: str,
    label: str,
    rule_prefix: str,
    resource: str,
    trend_params: dict[str, float],
) -> TriggerSignal | None:
    if val >= high_limit:
        rule = f"{rule_prefix}_saturation"
        msg = f"{label} saturation{' (OOM risk)' if rule_prefix == 'memory' else ''}: {val:.0f}{unit} >= {high_limit:.0f}{unit}"
        signal = TriggerSignal(rule, "high", "resource_pressure", resource, msg)
    else:
        trend = detect_trend_or_spike(hist, val, **trend_params) if track_history else None
        if val >= warn_limit:
            signal = TriggerSignal(f"{rule_prefix}_pressure_precaution", "warning", "resource_pressure", resource, f"{label} pressure rising: {val:.0f}{unit} >= {warn_limit:.0f}{unit}")
        elif trend is not None:
            signal = TriggerSignal(f"{rule_prefix}_rising_trend", "warning", "resource_pressure", resource, f"{label} {trend[1]}")
        else:
            signal = None

    if track_history:
        hist.append(val)
    return signal


def _eval_metrics(snapshot: dict, state: WatcherState, *, track_history: bool) -> list[TriggerSignal]:
    cpu_warn = float(getattr(cfg, "CPU_WARN_MILLICORES", 650.0))
    cpu_high = float(getattr(cfg, "CPU_HIGH_MILLICORES", 850.0))
    mem_warn = float(getattr(cfg, "MEM_WARN_MIB", 650.0))
    mem_high = float(getattr(cfg, "MEM_HIGH_MIB", 850.0))
    signals: list[TriggerSignal] = []

    for metric in snapshot.get("metrics", []):
        if "error" in metric:
            continue
        pod_name = metric.get("pod", "unknown")
        for c in metric.get("containers", []):
            cname = c.get("name", "unknown")
            key = (pod_name, cname)
            resource = f"metric/{pod_name}/{cname}"

            cpu_m = parse_cpu_millicores(c.get("cpu"))
            if cpu_m is not None:
                sig = _eval_resource_dimension(
                    val=cpu_m,
                    hist=state.cpu_history.setdefault(key, deque(maxlen=HISTORY_WINDOW)),
                    track_history=track_history,
                    warn_limit=cpu_warn,
                    high_limit=cpu_high,
                    unit="m",
                    label="CPU",
                    rule_prefix="cpu",
                    resource=resource,
                    trend_params={"min_floor": 300.0, "min_abs_climb": 150.0, "min_rel_climb": 0.35, "spike_ratio": 2.0},
                )
                if sig:
                    signals.append(sig)

            mem_mi = parse_memory_mib(c.get("memory"))
            if mem_mi is not None:
                sig = _eval_resource_dimension(
                    val=mem_mi,
                    hist=state.mem_history.setdefault(key, deque(maxlen=HISTORY_WINDOW)),
                    track_history=track_history,
                    warn_limit=mem_warn,
                    high_limit=mem_high,
                    unit="Mi",
                    label="Memory",
                    rule_prefix="memory",
                    resource=resource,
                    trend_params={"min_floor": 350.0, "min_abs_climb": 120.0, "min_rel_climb": 0.30, "spike_ratio": 1.7},
                )
                if sig:
                    signals.append(sig)

    return signals


def _eval_app_metrics(snapshot: dict) -> list[TriggerSignal]:
    app_metrics = snapshot.get("app_metrics") or {}
    if not app_metrics:
        return []

    signals: list[TriggerSignal] = []
    pct_checks = (
        ("ephemeral_storage_pct", "disk_pressure_precaution", "resource_pressure", "Ephemeral disk usage"),
        ("fd_usage_pct", "fd_exhaustion_precaution", "resource_pressure", "File descriptor usage"),
        ("db_pool_pct", "db_pool_precaution", "app_degraded", "DB connection pool usage"),
    )
    for field_name, rule_name, branch_name, label in pct_checks:
        val = app_metrics.get(field_name)
        if isinstance(val, (int, float)):
            if val >= 90:
                signals.append(TriggerSignal(rule_name, "high", branch_name, f"app_metrics/{field_name}", f"{label} critical ({val:.0f}% >= 90%)"))
            elif val >= 75:
                signals.append(TriggerSignal(rule_name, "warning", branch_name, f"app_metrics/{field_name}", f"{label} elevated ({val:.0f}% >= 75%)"))

    queue_lag = app_metrics.get("queue_lag_s")
    if isinstance(queue_lag, (int, float)) and queue_lag >= 30:
        sev = "high" if queue_lag >= 120 else "warning"
        signals.append(
            TriggerSignal("queue_lag_precaution", sev, "app_degraded", "app_metrics/queue_lag_s", f"Async consumer lag elevated ({queue_lag:.0f}s)")
        )
    return signals


def evaluate_rules(snapshot: dict, state: WatcherState, *, track_history: bool = True) -> list[TriggerSignal]:
    """Run all deterministic SRE rules and dynamic trend evaluators."""
    return [
        *_eval_pods_and_restarts(snapshot, state, track_history=track_history),
        *_eval_events(snapshot),
        *_eval_probe(snapshot, state, track_history=track_history),
        *_eval_logs(snapshot),
        *_eval_metrics(snapshot, state, track_history=track_history),
        *_eval_app_metrics(snapshot),
    ]
