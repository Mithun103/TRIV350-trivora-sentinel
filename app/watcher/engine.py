"""Stateful per-pod watcher gate and multi-pod snapshot partitioning."""

from __future__ import annotations

import logging
import time

import app.config as cfg
from app.watcher.models import (
    IMMEDIATE_WARNING_RULES,
    SCOPE_STATE_TTL_SECONDS,
    SEVERITY_RANK,
    ScopeAlertState,
    TriggerSignal,
    WatcherResult,
    WatcherState,
)
from app.watcher.parsers import (
    build_digest,
    compute_fingerprint,
    derive_scope,
    normalize_pod_target,
    pick_primary_branch,
)
from app.watcher.rules import evaluate_rules

logger = logging.getLogger(__name__)

_state = WatcherState()


def initialize_watcher() -> bool:
    """Initialize SRE watcher state on startup."""
    reset_state()
    logger.info("SRE Trigger Watcher initialized (dynamic trends + rules, <1ms eval)")
    return True


def reset_state() -> None:
    """Reset stateful alert and rolling baseline tracking."""
    _state.clear()


def _prune_stale_scope_states(now: float, cooldown_seconds: float) -> None:
    max_age = max(SCOPE_STATE_TTL_SECONDS, cooldown_seconds * 6.0)
    stale = [
        k for k, st in _state.scope_states.items()
        if st.last_wake_time > 0.0 and (now - st.last_wake_time) > max_age
    ]
    for k in stale:
        del _state.scope_states[k]


def _clear_resolved_scopes(snapshot: dict, *, stateless: bool) -> bool:
    if stateless:
        return False
    ns = snapshot.get("namespace") or getattr(cfg, "K8S_NAMESPACE", "default")
    pods = snapshot.get("pods", [])
    if len(pods) == 1 and pods[0].get("name"):
        popped = _state.scope_states.pop(f"{ns}/{normalize_pod_target(str(pods[0]['name']))}", None)
        return bool(popped and popped.active_fingerprint)
    if len(pods) == 0:
        to_clear = [k for k, v in _state.scope_states.items() if not v.is_pod_scope and k.startswith(f"{ns}/")]
        return any(bool(_state.scope_states.pop(k).active_fingerprint) for k in to_clear)

    was_active = any(v.active_fingerprint for v in _state.scope_states.values())
    _state.scope_states.clear()
    return was_active


def _check_escalation(st: ScopeAlertState, fingerprint: str, top_severity: str) -> bool:
    if not st.active_fingerprint:
        return False
    prev_rank = SEVERITY_RANK.get(st.active_severity, 0)
    curr_rank = SEVERITY_RANK[top_severity]
    is_new_branch = fingerprint != st.active_fingerprint
    severity_escalated = (
        (top_severity == "critical" and curr_rank > prev_rank)
        or (prev_rank == SEVERITY_RANK["warning"] and curr_rank >= SEVERITY_RANK["high"])
    )
    return (is_new_branch and top_severity == "critical") or severity_escalated


def should_wake(snapshot: dict, *, stateless: bool = False) -> WatcherResult:
    """Evaluate dynamic trends + SRE rules and decide whether to wake the AI agent."""
    start = time.perf_counter()
    cooldown_seconds = float(getattr(cfg, "WAKE_COOLDOWN_SECONDS", 20.0))
    warning_polls_to_wake = int(getattr(cfg, "WARNING_POLLS_TO_WAKE", 2))

    with _state.lock:
        signals = evaluate_rules(snapshot, _state, track_history=not stateless)
        now = time.time()

        if not signals:
            was_active = _clear_resolved_scopes(snapshot, stateless=stateless)
            digest = build_digest(snapshot)
            return WatcherResult(
                wake=False,
                alert_type="none",
                status="resolved" if was_active else "healthy",
                severity="none",
                predicted_branch="healthy",
                wake_reason="Incident resolved — all triggers cleared" if was_active else "No triggers fired",
                digest=digest,
                digest_tokens=len(digest.split()),
                eval_latency_ms=round((time.perf_counter() - start) * 1000.0, 3),
            )

        top_severity = max(signals, key=lambda s: SEVERITY_RANK[s.severity]).severity
        alert_type = "incident" if SEVERITY_RANK[top_severity] >= SEVERITY_RANK["high"] else "precaution"
        branch = pick_primary_branch(signals)
        scope = derive_scope(snapshot, signals)
        fingerprint = compute_fingerprint(snapshot, signals, branch)
        digest = build_digest(snapshot, signals)

        if not stateless:
            _prune_stale_scope_states(now, cooldown_seconds)

        immediate_warning = any(s.rule in IMMEDIATE_WARNING_RULES for s in signals)
        corroborated = alert_type == "precaution" and (len(signals) >= 2 or immediate_warning)
        st = None if stateless else _state.scope_states.get(scope)

        if alert_type == "incident" or corroborated or stateless:
            if st is not None:
                st.warning_streak = 0
            streak_val = 0
            should_fire = True
        else:
            if st is None:
                st = ScopeAlertState(is_pod_scope=bool(snapshot.get("pods")))
                _state.scope_states[scope] = st
            st.warning_streak += 1
            streak_val = st.warning_streak
            should_fire = streak_val >= warning_polls_to_wake

        if stateless or st is None or st.last_wake_time <= 0.0:
            in_cooldown = False
            escalated = False
        else:
            in_cooldown = (now - st.last_wake_time) < cooldown_seconds
            escalated = _check_escalation(st, fingerprint, top_severity)

        top_rules = ", ".join(dict.fromkeys(s.rule for s in signals[:4]))
        if not should_fire:
            wake, status = False, "pending"
            reason = f"Pending confirmation ({streak_val}/{warning_polls_to_wake}): {signals[0].message}"
        elif in_cooldown and not escalated:
            wake, status = False, "cooldown"
            remaining = max(0.0, cooldown_seconds - (now - st.last_wake_time))
            reason = f"Cooldown active ({remaining:.1f}s remaining) for {fingerprint}: {signals[0].rule}"
        else:
            wake = True
            status = "precaution" if alert_type == "precaution" else "firing"
            if not stateless:
                if st is None:
                    st = ScopeAlertState(is_pod_scope=bool(snapshot.get("pods")))
                    _state.scope_states[scope] = st
                st.last_wake_time = now
                st.active_fingerprint = fingerprint
                st.active_severity = top_severity
            prefix = (
                "Escalated/new incident" if escalated
                else "PRECAUTION (proactive)" if alert_type == "precaution"
                else f"INCIDENT ({top_severity.upper()})"
            )
            reason = f"{prefix}: {top_rules} ({len(signals)} signal(s))"

        return WatcherResult(
            wake=wake,
            alert_type=alert_type,
            status=status,
            severity=top_severity,
            predicted_branch=branch,
            wake_reason=reason,
            triggers=[
                {"rule": s.rule, "severity": s.severity, "branch": s.branch, "resource": s.resource, "message": s.message}
                for s in signals
            ],
            fingerprint=fingerprint,
            digest=digest,
            digest_tokens=len(digest.split()),
            eval_latency_ms=round((time.perf_counter() - start) * 1000.0, 3),
        )


def _is_excluded_pod(pod_name: str | None) -> bool:
    name = str(pod_name or "").strip()
    if not name:
        return False
    raw = getattr(cfg, "EXCLUDE_POD_PREFIXES", "chaos-control") or ""
    prefixes = tuple(p.strip() for p in str(raw).split(",") if p.strip())
    return bool(prefixes and name.startswith(prefixes))


def split_snapshot_by_pod(snapshot: dict) -> list[dict]:
    """Partition a multi-pod snapshot into one targeted snapshot per active (non-excluded) pod."""
    pods = [p for p in snapshot.get("pods", []) if not _is_excluded_pod(p.get("name"))]
    if len(pods) == 0:
        return [{**snapshot, "pods": [], "logs": [], "metrics": [], "events": []}] if snapshot.get("pods") else [snapshot]
    if len(pods) == 1:
        if len(snapshot.get("pods", [])) == 1:
            return [snapshot]
        p = pods[0]
        p_name = p.get("name", "unknown")
        return [
            {
                **snapshot,
                "pods": [p],
                "logs": [l for l in snapshot.get("logs", []) if l.get("pod") == p_name],
                "metrics": [m for m in snapshot.get("metrics", []) if "error" in m or m.get("pod") == p_name],
                "events": [e for e in snapshot.get("events", []) if not e.get("pod") or e.get("pod") == p_name],
            }
        ]

    base = {
        "collected_at": snapshot.get("collected_at", ""),
        "cluster": snapshot.get("cluster", ""),
        "namespace": snapshot.get("namespace") or getattr(cfg, "K8S_NAMESPACE", "default"),
    }
    all_logs = snapshot.get("logs", [])
    all_metrics = snapshot.get("metrics", [])
    metrics_errors = [m for m in all_metrics if "error" in m]
    all_events = snapshot.get("events", [])
    probe = snapshot.get("probe") or {}
    app_metrics = snapshot.get("app_metrics")
    podless_events = [e for e in all_events if not e.get("pod")]

    slices = [
        {
            **base,
            "pods": [pod],
            "logs": [l for l in all_logs if l.get("pod") == pod.get("name", "unknown")],
            "metrics": [m for m in all_metrics if m.get("pod") == pod.get("name", "unknown")] or metrics_errors,
            "events": [e for e in all_events if e.get("pod") == pod.get("name", "unknown")],
            "probe": {},
            "warnings": snapshot.get("warnings", []),
        }
        for pod in pods
    ]

    if probe or app_metrics or podless_events:
        cluster_slice: dict = {
            **base,
            "pods": [],
            "available_pods": [p.get("name") for p in pods if p.get("name")],
            "logs": [],
            "metrics": [],
            "events": podless_events,
            "probe": probe,
            "warnings": snapshot.get("warnings", []),
        }
        if app_metrics:
            cluster_slice["app_metrics"] = app_metrics
        slices.append(cluster_slice)

    return slices


def evaluate_all_pods(snapshot: dict, *, stateless: bool = False) -> list[tuple[dict, WatcherResult]]:
    """Evaluate every pod independently (plus optional cluster slice) pod-by-pod."""
    return [(sub_snap, should_wake(sub_snap, stateless=stateless)) for sub_snap in split_snapshot_by_pod(snapshot)]
