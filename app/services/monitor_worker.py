"""24/7 Background SRE Monitor Worker — Non-Blocking Watcher + Coalesced AI Queue.

Architecture (prevents monitor blindness, duplicate runs, and symptom-drift races):
  1. Fast Watcher Loop (every MONITOR_INTERVAL seconds):
     - Polls collect() + stateful should_wake() without blocking on Bedrock.
     - Coalesces/deduplicates wakes by workload scope (namespace/target) + fingerprint.
  2. Single Serialized AI Worker (1 active analysis per cluster scope):
     - Processes critical incidents ahead of warning precautions.
     - If a queued scope receives a newer snapshot before AI starts, updates it in-place
       instead of queuing a second AI call.
     - If the same workload is currently in-flight with the same or lower severity,
       skips duplicate analysis; only queues a follow-up if a warning escalates to critical.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import itertools
import logging
import time
from dataclasses import asdict
from datetime import datetime, timezone

import app.config as cfg
from app.ai import analyze_with_ai
from app.ai.remediator import is_self_change_recent
from app.services.eks_service import collect
from app.watcher import derive_scope, evaluate_all_pods, should_wake, split_snapshot_by_pod

logger = logging.getLogger(__name__)

_PRIORITY_RANK = {"critical": 0, "high": 1, "warning": 2, "none": 3}
_MAX_QUEUE_SIZE = 16

_poll_task: asyncio.Task | None = None
_ai_task: asyncio.Task | None = None
_state_event: asyncio.Event | None = None
_ai_queue: asyncio.PriorityQueue | None = None
_seq_counter = itertools.count()
_shutting_down: bool = False

# Scope, fingerprint, workload, and open-incident lifecycle tracking
_queued_by_scope: dict[str, dict] = {}
_open_incidents: dict[str, dict] = {}
_open_workload_incidents: dict[str, dict] = {}
_healthy_streaks: dict[str, int] = {}
_monitored_pods: set[str] | None = None  # None = monitor all pods; set[str] = selected pods only
_locked_incident: dict | None = None
_in_flight_scope: str | None = None
_in_flight_workload_key: str | None = None
_in_flight_severity_rank: int = 3
_in_flight_fingerprint: str | None = None

_status: dict = {
    "enabled": False,
    "running": False,
    "interval_seconds": 5,
    "poll_count": 0,
    "wake_count": 0,
    "ai_completed_count": 0,
    "ai_dedup_skipped": 0,
    "ai_coalesced_count": 0,
    "ai_open_incident_skipped": 0,
    "ai_queue_dropped": 0,
    "last_checked_at": None,
    "last_ai_completed_at": None,
    "last_error": None,
    "last_telemetry_summary": None,
    "last_watcher": None,
    "last_pod_watchers": [],
    "last_ai_response": None,
    "ai_live_stream": [],
    "ai_live_thinking": "",
}
_latest_payload: dict | None = None


def is_running() -> bool:
    return _poll_task is not None and not _poll_task.done()


def is_shutting_down() -> bool:
    return _shutting_down


def _apply_ai_stream_event(ev: dict) -> None:
    """Append or update live AI LangGraph thinking/step event on the event loop."""
    stream_list = list(_status.get("ai_live_stream") or [])
    if (
        ev.get("thinking_stream")
        and ev.get("phase") == "think"
        and ev.get("status") == "running"
        and stream_list
        and stream_list[-1].get("phase") == "think"
        and stream_list[-1].get("status") == "running"
        and stream_list[-1].get("iter") == ev.get("iter")
    ):
        stream_list[-1] = {**stream_list[-1], **ev}
    else:
        stream_list.append(ev)
        if len(stream_list) > 50:
            stream_list = stream_list[-50:]

    _status["ai_live_stream"] = stream_list
    _status["ai_live_thinking"] = str(ev.get("thinking_stream") or ev.get("detail") or ev.get("title") or "")
    if _latest_payload is not None:
        _latest_payload["ai_live_stream"] = stream_list
        _latest_payload["ai_live_thinking"] = _status["ai_live_thinking"]
        _latest_payload["ai_live_tick"] = True
        _notify_sse()


def _notify_sse() -> None:
    if _state_event is not None:
        _state_event.set()
        _state_event.clear()


def _queue_snapshot() -> list[dict]:
    return [
        {
            "scope": e.get("scope", ""),
            "severity": str((e.get("watcher") or {}).get("severity", "warning")),
            "branch": e.get("branch", ""),
            "fingerprint": e.get("fingerprint", ""),
            "wake_reason": str((e.get("watcher") or {}).get("wake_reason", "")),
        }
        for e in _queued_by_scope.values()
    ]


def get_monitor_status() -> dict:
    """Return a snapshot of the background watcher & AI queue health."""
    lock_enabled = bool(getattr(cfg, "SINGLE_INCIDENT_LOCK", True))
    lock = _locked_incident if lock_enabled else None
    return {
        **_status,
        "enabled": bool(getattr(cfg, "BACKGROUND_MONITOR", True)),
        "running": is_running(),
        "single_incident_lock": lock_enabled,
        "monitor_paused": lock is not None,
        "locked_scope": lock.get("scope") if lock else None,
        "locked_incident_id": lock.get("incident_id") if lock else None,
        "ai_worker_running": _ai_task is not None and not _ai_task.done(),
        "ai_busy": _in_flight_scope is not None,
        "ai_active_scope": _in_flight_scope,
        "ai_active_fingerprint": _in_flight_fingerprint,
        "ai_live_stream": _status.get("ai_live_stream", []),
        "ai_live_thinking": _status.get("ai_live_thinking", ""),
        "ai_queue_depth": len(_queued_by_scope),
        "ai_queue_items": _queue_snapshot(),
        "open_incidents": list(_open_incidents.values()),
        "monitored_pods": sorted(_monitored_pods) if _monitored_pods is not None else None,
        "interval_seconds": int(getattr(cfg, "MONITOR_INTERVAL", 5)),
    }


def get_monitored_pods() -> list[str] | None:
    """Return list of selected pod names, or None when monitoring all pods."""
    return sorted(_monitored_pods) if _monitored_pods is not None else None


def set_monitored_pods(pods: list[str] | None) -> list[str] | None:
    """Update the set of pods actively monitored in background (None = all)."""
    global _monitored_pods
    _monitored_pods = {str(p).strip() for p in pods if str(p).strip()} if pods is not None else None
    if _latest_payload is not None:
        _latest_payload["monitored_pods"] = get_monitored_pods()
        _notify_sse()
    logger.info("Updated monitored pods filter: %s", "ALL" if _monitored_pods is None else sorted(_monitored_pods))
    return get_monitored_pods()


def resume_monitoring(reason: str = "Manual resume") -> dict:
    """Release any active single-incident lock and resume cluster-wide capture."""
    global _locked_incident
    prev = _locked_incident
    _locked_incident = None
    _queued_by_scope.clear()
    _open_incidents.clear()
    _open_workload_incidents.clear()
    _healthy_streaks.clear()
    if prev:
        logger.info("Monitoring resumed (%s; released %s)", reason, prev.get("scope"))
    if _latest_payload is not None:
        _latest_payload["monitor_paused"] = False
        _latest_payload["locked_scope"] = None
        _latest_payload["locked_incident_id"] = None
        _notify_sse()
    return get_monitor_status()


def get_latest_payload() -> dict | None:
    """Return the most recent {telemetry, watcher, ai_response} payload."""
    return _latest_payload


async def wait_for_next_cycle(timeout: float = 10.0) -> dict | None:
    """Wait for the next background watcher cycle and return its payload."""
    if _state_event is not None:
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(_state_event.wait(), timeout=timeout)
    return _latest_payload


def _workload_parts(scope: str, branch: str = "") -> tuple[str, str, str, str]:
    """Return (namespace, deployment_root, workload_scope, workload_branch_key)."""
    if "/" in scope:
        ns, target = scope.split("/", 1)
    else:
        ns, target = "default", scope
    parts = target.rsplit("-", 2)
    deploy = parts[0] if len(parts) == 3 else target
    wl_scope = f"{ns}/{deploy}"
    wl_branch_key = f"{wl_scope}:{branch}" if branch else wl_scope
    return ns, deploy, wl_scope, wl_branch_key


def sync_incident_state(incident_doc: dict | None) -> None:
    """Keep in-memory open/assigned/locked incident cache aligned with REST updates."""
    global _locked_incident
    if not incident_doc:
        return
    inc_id = str(incident_doc.get("incident_id") or "")
    fp = str(incident_doc.get("fingerprint") or "")
    outcome = str(incident_doc.get("outcome") or "pending")
    assigned_to = str(incident_doc.get("assigned_to") or "")

    if outcome in {"resolved", "escalated_resolved", "recurred", "failed"}:
        for cache in (_open_incidents, _open_workload_incidents):
            for k in [
                key for key, v in cache.items()
                if (inc_id and v.get("incident_id") == inc_id) or (fp and v.get("fingerprint") == fp)
            ]:
                cache.pop(k, None)
        if _locked_incident is not None:
            lock_id = _locked_incident.get("incident_id")
            lock_fp = _locked_incident.get("fingerprint")
            if (inc_id and lock_id == inc_id) or (fp and lock_fp == fp) or not lock_id:
                logger.info("Incident %s (%s) closed — resuming cluster monitoring", inc_id or fp, outcome)
                _locked_incident = None
                _healthy_streaks.clear()
                if _latest_payload is not None:
                    _latest_payload["monitor_paused"] = False
                    _latest_payload["locked_scope"] = None
                    _latest_payload["locked_incident_id"] = None
                    _notify_sse()
    elif outcome in {"pending", "assigned", "escalated"}:
        updated = False
        for cache in (_open_incidents, _open_workload_incidents):
            for v in cache.values():
                if (inc_id and v.get("incident_id") == inc_id) or (fp and v.get("fingerprint") == fp):
                    v["outcome"] = outcome
                    v["assigned_to"] = assigned_to
                    updated = True
        if not updated and incident_doc.get("pod"):
            ns = str(incident_doc.get("namespace") or getattr(cfg, "K8S_NAMESPACE", "default"))
            sc = f"{ns}/{incident_doc['pod']}"
            sev = str(incident_doc.get("severity") or "warning")
            branch = str(incident_doc.get("predicted_branch") or "")
            entry = {
                "incident_id": inc_id,
                "scope": sc,
                "fingerprint": fp,
                "rank": _PRIORITY_RANK.get(sev, 2),
                "severity": sev,
                "branch": branch,
                "outcome": outcome,
                "assigned_to": assigned_to,
            }
            _open_incidents[sc] = entry
            if branch:
                _, _, _, wl_key = _workload_parts(sc, branch)
                _open_workload_incidents[wl_key] = entry


def _derive_scope(snapshot_dict: dict, watcher_dict: dict) -> str:
    return derive_scope(snapshot_dict, watcher_dict.get("triggers", []))


def _enqueue_for_ai(snapshot_dict: dict, watcher_dict: dict) -> bool:
    """Enqueue or coalesce a woken incident (respecting SINGLE_INCIDENT_LOCK if enabled)."""
    global _locked_incident
    if _ai_queue is None:
        return False

    fp = str(watcher_dict.get("fingerprint") or "default")
    scope = _derive_scope(snapshot_dict, watcher_dict)
    sev = str(watcher_dict.get("severity", "warning"))
    branch = str(watcher_dict.get("predicted_branch") or "")
    rank = _PRIORITY_RANK.get(sev, 3)
    _, _, wl_scope, wl_key = _workload_parts(scope, branch)

    if getattr(cfg, "SINGLE_INCIDENT_LOCK", True) and _locked_incident is not None:
        _status["ai_open_incident_skipped"] += 1
        logger.debug("Skipped %s — single-incident lock active on %s", scope, _locked_incident.get("scope"))
        return False

    # 1. Already queued for this pod or same workload+branch? Coalesce newer snapshot in-place.
    queued_match = _queued_by_scope.get(scope) or next(
        (v for v in _queued_by_scope.values() if branch and v.get("workload_key") == wl_key),
        None,
    )
    if queued_match is not None:
        queued_match["snapshot"] = snapshot_dict
        queued_match["watcher"] = watcher_dict
        queued_match["fingerprint"] = fp
        if rank < queued_match["rank"]:
            queued_match["rank"] = rank
        _status["ai_coalesced_count"] += 1
        logger.debug("Coalesced wake for queued scope %s (fp=%s, sev=%s)", scope, fp, sev)
        return False

    # 2. Same pod or same workload+branch currently in-flight? Skip unless escalated to critical.
    same_in_flight = _in_flight_scope == scope or (bool(branch) and _in_flight_workload_key == wl_key)
    if same_in_flight:
        escalated_to_critical = (
            rank == _PRIORITY_RANK["critical"] and _in_flight_severity_rank > _PRIORITY_RANK["critical"]
        )
        if not escalated_to_critical:
            _status["ai_dedup_skipped"] += 1
            logger.debug("Skipping AI enqueue — %s already in-flight (fp=%s, sev=%s)", scope, _in_flight_fingerprint, sev)
            return False

    # 3. Already analyzed & waiting on people (assigned: indefinitely; pending: up to PENDING_INCIDENT_COOLDOWN_S)
    #    Matches exact pod, deployment+branch, OR same deployment across equal/lower severity.
    open_inc = (
        _open_incidents.get(scope)
        or (_open_workload_incidents.get(wl_key) if branch else None)
        or _open_workload_incidents.get(wl_scope)
    )
    if open_inc is not None:
        open_outcome = str(open_inc.get("outcome", "pending"))
        open_fp = str(open_inc.get("fingerprint", ""))
        open_branch = str(open_inc.get("branch", ""))
        open_rank = int(open_inc.get("rank", 3))
        opened_at = float(open_inc.get("opened_at", 0.0) or 0.0)
        pending_ttl = float(getattr(cfg, "PENDING_INCIDENT_COOLDOWN_S", 600))
        pending_fresh = open_outcome == "assigned" or (opened_at == 0.0) or ((time.time() - opened_at) < pending_ttl)
        same_issue = (fp == open_fp) or (bool(branch) and branch == open_branch) or (rank >= open_rank)
        if open_outcome in {"pending", "assigned", "escalated"} and pending_fresh and same_issue and rank >= open_rank:
            _status["ai_open_incident_skipped"] += 1
            logger.debug(
                "Skipping AI enqueue — open incident %s (outcome=%s, assigned_to=%s) active for %s",
                open_inc.get("incident_id"),
                open_outcome,
                open_inc.get("assigned_to") or "unassigned",
                scope,
            )
            return False

    if len(_queued_by_scope) >= _MAX_QUEUE_SIZE or _ai_queue.full():
        _status["ai_queue_dropped"] += 1
        logger.warning("AI queue full (%d) — dropping wake for %s", _MAX_QUEUE_SIZE, scope)
        return False

    entry = {
        "rank": rank,
        "scope": scope,
        "workload_key": wl_key,
        "branch": branch,
        "fingerprint": fp,
        "snapshot": snapshot_dict,
        "watcher": watcher_dict,
    }
    _queued_by_scope[scope] = entry
    _ai_queue.put_nowait((rank, next(_seq_counter), scope))
    if getattr(cfg, "SINGLE_INCIDENT_LOCK", True) and _locked_incident is None:
        _locked_incident = {
            "scope": scope,
            "workload_scope": wl_scope,
            "fingerprint": fp,
            "incident_id": "",
        }
    return True


async def run_single_cycle() -> dict:
    """Collect all pods -> if locked, only check locked pod recovery; else evaluate pod-by-pod."""
    global _latest_payload, _locked_incident

    snapshot = await asyncio.to_thread(collect)
    snapshot_dict = asdict(snapshot)
    lock_enabled = bool(getattr(cfg, "SINGLE_INCIDENT_LOCK", True))
    auto_resolve_polls = max(1, int(getattr(cfg, "AUTO_RESOLVE_HEALTHY_POLLS", 6)))

    # When locked on 1 active incident: keep collecting live metrics for charts,
    # pause capture on all OTHER pods, and check only if the locked workload has recovered.
    if lock_enabled and _locked_incident is not None:
        lock_wl = str(_locked_incident.get("workload_scope") or "")
        lock_scope = str(_locked_incident.get("scope") or "")
        lock_id = str(_locked_incident.get("incident_id") or "")
        lock_fp = str(_locked_incident.get("fingerprint") or "")

        all_evals = await asyncio.to_thread(evaluate_all_pods, snapshot_dict, stateless=True)
        locked_healthy = True
        locked_saw_pod = False
        paused_pod_watchers: list[dict] = []

        for sub_snap, w_res in all_evals:
            sc = _derive_scope(sub_snap, asdict(w_res))
            _, _, wl_s, _ = _workload_parts(sc)
            is_locked_target = (sc == lock_scope) or (wl_s == lock_wl)
            if is_locked_target and sub_snap.get("pods"):
                locked_saw_pod = True
                if w_res.wake:
                    locked_healthy = False
                    _healthy_streaks[lock_wl] = 0
            paused_pod_watchers.append(
                {
                    "scope": sc,
                    "status": (w_res.status if is_locked_target else "paused"),
                    "severity": (w_res.severity if is_locked_target else "none"),
                    "branch": (w_res.predicted_branch if is_locked_target else "paused"),
                    "fingerprint": lock_fp if is_locked_target else "",
                    "wake": False,
                    "queued": False,
                    "incident_id": lock_id if is_locked_target else "",
                    "incident_outcome": "active" if is_locked_target else "",
                    "assigned_to": (_open_incidents.get(lock_scope) or {}).get("assigned_to", "") if is_locked_target else "",
                }
            )

        # If not currently running AI, count consecutive healthy polls on the locked pod -> unlock on recovery
        if _in_flight_scope is None and (locked_healthy or not locked_saw_pod):
            _healthy_streaks[lock_wl] = _healthy_streaks.get(lock_wl, 0) + 1
            if _healthy_streaks[lock_wl] >= auto_resolve_polls:
                logger.info("Locked incident %s (%s) recovered cleanly — resuming monitoring", lock_id or lock_fp, lock_scope)
                _locked_incident = None
                _open_incidents.clear()
                _open_workload_incidents.clear()
                _healthy_streaks.clear()

        _status["poll_count"] += 1
        _status["last_checked_at"] = datetime.now(timezone.utc).isoformat()
        _status["last_error"] = None
        _status["last_telemetry_summary"] = {
            "cluster": snapshot_dict.get("cluster"),
            "namespace": snapshot_dict.get("namespace"),
            "pods": len(snapshot_dict.get("pods", [])),
            "logs": len(snapshot_dict.get("logs", [])),
            "metrics": len(snapshot_dict.get("metrics", [])),
            "events": len(snapshot_dict.get("events", [])),
            "probe": snapshot_dict.get("probe", {}),
        }
        _status["last_pod_watchers"] = paused_pod_watchers
        active_lock = _locked_incident
        _latest_payload = {
            "telemetry": snapshot_dict,
            "watcher": _status.get("last_watcher") or {},
            "pod_watchers": paused_pod_watchers,
            "monitor_paused": active_lock is not None,
            "locked_scope": active_lock.get("scope") if active_lock else None,
            "locked_incident_id": active_lock.get("incident_id") if active_lock else None,
            "ai_queued": False,
            "ai_busy": _in_flight_scope is not None,
            "ai_active_scope": _in_flight_scope,
            "ai_live_stream": _status.get("ai_live_stream", []),
            "ai_live_thinking": _status.get("ai_live_thinking", ""),
            "ai_queue_items": _queue_snapshot(),
            "ai_response": _status["last_ai_response"],
            "monitored_pods": get_monitored_pods(),
            "ai_live_tick": False,
        }
        _notify_sse()
        return _latest_payload

    slices = split_snapshot_by_pod(snapshot_dict)

    rank_order = {"critical": 3, "high": 2, "warning": 1, "none": 0}
    pod_watcher_dicts: list[dict] = []
    any_queued = False

    auto_resolve_polls = max(1, int(getattr(cfg, "AUTO_RESOLVE_HEALTHY_POLLS", 12)))
    unhealthy_workloads: set[str] = set()
    healthy_candidates: dict[str, tuple[str, str, str]] = {}

    for sub_snap in slices:
        if _monitored_pods is not None and sub_snap.get("pods"):
            pname = str(sub_snap["pods"][0].get("name", ""))
            if pname not in _monitored_pods:
                sc = _derive_scope(sub_snap, {})
                pod_watcher_dicts.append(
                    {
                        "scope": sc,
                        "queued": False,
                        "incident_id": "",
                        "incident_outcome": "",
                        "assigned_to": "",
                        "wake": False,
                        "alert_type": "none",
                        "status": "paused",
                        "severity": "none",
                        "predicted_branch": "unselected",
                        "wake_reason": "",
                        "triggers": [],
                        "fingerprint": "",
                    }
                )
                continue
        if _monitored_pods is not None and not sub_snap.get("pods") and not _monitored_pods:
            continue
        if lock_enabled and _locked_incident is not None:
            sc = _derive_scope(sub_snap, {})
            pod_watcher_dicts.append(
                {
                    "scope": sc,
                    "queued": False,
                    "incident_id": "",
                    "incident_outcome": "",
                    "assigned_to": "",
                    "wake": False,
                    "alert_type": "none",
                    "status": "paused",
                    "severity": "none",
                    "predicted_branch": "paused",
                    "wake_reason": "",
                    "triggers": [],
                    "fingerprint": "",
                }
            )
            continue
        watcher_result = await asyncio.to_thread(should_wake, sub_snap, stateless=False)
        watcher_dict = asdict(watcher_result)
        scope = _derive_scope(sub_snap, watcher_dict)
        ns, deploy, wl_scope, wl_key = _workload_parts(scope, watcher_result.predicted_branch)
        queued = False

        if watcher_result.status in {"healthy", "resolved"} and sub_snap.get("pods"):
            pod_name = sub_snap["pods"][0].get("name", "")
            healthy_candidates[wl_scope] = (scope, ns, pod_name)
        elif sub_snap.get("pods"):
            unhealthy_workloads.add(wl_scope)
            _healthy_streaks[wl_scope] = 0

        if watcher_result.wake:
            if is_self_change_recent(ns, deploy):
                _status["ai_dedup_skipped"] += 1
                logger.debug("Ignoring wake on %s/%s — recent SENTINEL self-change cooldown active", ns, deploy)
            else:
                _status["wake_count"] += 1
                queued = _enqueue_for_ai(sub_snap, watcher_dict)
                if queued:
                    any_queued = True
                    logger.info(
                        "Queued [%s/%s] %s — %s",
                        watcher_result.alert_type,
                        watcher_result.severity,
                        scope,
                        watcher_result.wake_reason,
                    )
                else:
                    logger.debug(
                        "Suppressed wake [%s/%s] %s: %s",
                        watcher_result.alert_type,
                        watcher_result.severity,
                        scope,
                        watcher_result.wake_reason,
                    )
        else:
            logger.debug(
                "Background Monitor poll #%d [%s]: status=%s branch=%s",
                _status["poll_count"] + 1,
                scope,
                watcher_result.status,
                watcher_result.predicted_branch,
            )
        open_inc = _open_incidents.get(scope) or _open_workload_incidents.get(wl_key)
        pod_watcher_dicts.append(
            {
                "scope": scope,
                "queued": queued,
                "incident_id": open_inc.get("incident_id", "") if open_inc else "",
                "incident_outcome": open_inc.get("outcome", "") if open_inc else "",
                "assigned_to": open_inc.get("assigned_to", "") if open_inc else "",
                **watcher_dict,
            }
        )

    # Auto-resolve open incidents only after ALL pods of a workload stay healthy continuously
    for wl_scope, (sc, ns, pod_name) in healthy_candidates.items():
        if wl_scope in unhealthy_workloads:
            continue
        _healthy_streaks[wl_scope] = _healthy_streaks.get(wl_scope, 0) + 1
        if _healthy_streaks[wl_scope] >= auto_resolve_polls:
            for k in [k for k in _open_incidents if k == sc or _workload_parts(k)[2] == wl_scope]:
                _open_incidents.pop(k, None)
            for k in [k for k in _open_workload_incidents if k == wl_scope or k.startswith(f"{wl_scope}:")]:
                _open_workload_incidents.pop(k, None)

    primary_watcher = max(
        pod_watcher_dicts,
        key=lambda w: (1 if w.get("wake") else 0, rank_order.get(w.get("severity", "none"), 0)),
    ) if pod_watcher_dicts else {}

    _status["poll_count"] += 1
    _status["last_checked_at"] = datetime.now(timezone.utc).isoformat()
    _status["last_error"] = None
    _status["last_telemetry_summary"] = {
        "cluster": snapshot_dict.get("cluster"),
        "namespace": snapshot_dict.get("namespace"),
        "pods": len(snapshot_dict.get("pods", [])),
        "logs": len(snapshot_dict.get("logs", [])),
        "metrics": len(snapshot_dict.get("metrics", [])),
        "events": len(snapshot_dict.get("events", [])),
        "probe": snapshot_dict.get("probe", {}),
    }
    _status["last_watcher"] = primary_watcher
    _status["last_pod_watchers"] = [
        {
            "scope": w["scope"],
            "status": w["status"],
            "severity": w["severity"],
            "branch": w["predicted_branch"],
            "fingerprint": w["fingerprint"],
            "wake": w["wake"],
            "queued": w["queued"],
            "incident_id": w.get("incident_id", ""),
            "incident_outcome": w.get("incident_outcome", ""),
            "assigned_to": w.get("assigned_to", ""),
        }
        for w in pod_watcher_dicts
    ]

    active_lock = _locked_incident if lock_enabled else None
    _latest_payload = {
        "telemetry": snapshot_dict,
        "watcher": primary_watcher,
        "pod_watchers": _status["last_pod_watchers"],
        "monitor_paused": active_lock is not None,
        "locked_scope": active_lock.get("scope") if active_lock else None,
        "locked_incident_id": active_lock.get("incident_id") if active_lock else None,
        "ai_queued": any_queued,
        "ai_busy": _in_flight_scope is not None,
        "ai_active_scope": _in_flight_scope,
        "ai_live_stream": _status.get("ai_live_stream", []),
        "ai_live_thinking": _status.get("ai_live_thinking", ""),
        "ai_queue_items": _queue_snapshot(),
        "ai_response": _status["last_ai_response"],
        "monitored_pods": get_monitored_pods(),
        "ai_live_tick": False,
    }
    _notify_sse()
    return _latest_payload


async def _monitor_loop() -> None:
    interval = max(1, int(getattr(cfg, "MONITOR_INTERVAL", 5)))
    logger.info("Background SRE Monitor started (interval=%ss)", interval)
    try:
        while True:
            try:
                await run_single_cycle()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                _status["poll_count"] += 1
                _status["last_checked_at"] = datetime.now(timezone.utc).isoformat()
                _status["last_error"] = str(exc)
                logger.warning("Background Monitor poll error: %s", exc)
            await asyncio.sleep(interval)
    except asyncio.CancelledError:
        logger.info("Background SRE Monitor stopped")
        raise


async def _ai_worker_loop() -> None:
    """Single serialized AI worker processing woken scopes in priority order."""
    global _in_flight_scope, _in_flight_workload_key, _in_flight_severity_rank, _in_flight_fingerprint, _locked_incident
    assert _ai_queue is not None
    logger.info("Background AI SRE Worker started (serialized + scope-coalesced)")
    try:
        while True:
            _rank, _seq, scope = await _ai_queue.get()
            entry = _queued_by_scope.pop(scope, None)
            if entry is None:
                _ai_queue.task_done()
                continue

            fp = entry["fingerprint"]
            wl_key = entry.get("workload_key") or ""
            _in_flight_scope = scope
            _in_flight_workload_key = wl_key
            _in_flight_severity_rank = entry["rank"]
            _in_flight_fingerprint = fp
            _status["ai_live_stream"] = []
            _status["ai_live_thinking"] = f"Initializing LangGraph SRE loop for {scope}..."
            if _latest_payload is not None:
                _latest_payload["ai_busy"] = True
                _latest_payload["ai_active_scope"] = scope
                _latest_payload["ai_live_stream"] = []
                _latest_payload["ai_live_thinking"] = _status["ai_live_thinking"]
                _latest_payload["ai_live_tick"] = True
                _latest_payload["ai_queue_items"] = _queue_snapshot()
                _notify_sse()
            loop = asyncio.get_running_loop()

            def _on_ai_event(ev: dict) -> None:
                with contextlib.suppress(RuntimeError):
                    loop.call_soon_threadsafe(_apply_ai_stream_event, ev)

            try:
                sig_params = inspect.signature(analyze_with_ai).parameters
                if "on_event" in sig_params:
                    ai_result = await asyncio.to_thread(
                        analyze_with_ai, entry["snapshot"], entry["watcher"], on_event=_on_ai_event
                    )
                else:
                    ai_result = await asyncio.to_thread(analyze_with_ai, entry["snapshot"], entry["watcher"])
                ai_dict = asdict(ai_result)
                _status["ai_completed_count"] += 1
                _status["last_ai_completed_at"] = datetime.now(timezone.utc).isoformat()
                _status["last_ai_response"] = ai_dict
                if ai_dict.get("thought_trace"):
                    _status["ai_live_stream"] = ai_dict["thought_trace"]
                if ai_dict.get("status") == "analyzed":
                    if ai_dict.get("recovery_status") in {"resolved", "recovered"} or ai_dict.get("close_status") == "resolved":
                        for cache in (_open_incidents, _open_workload_incidents):
                            cache.pop(scope, None)
                        _healthy_streaks.clear()
                        _locked_incident = None
                    else:
                        sev = str(entry["watcher"].get("severity", "warning"))
                        branch = entry.get("branch") or str(entry["watcher"].get("predicted_branch", ""))
                        close_st = str(ai_dict.get("close_status") or "unresolved")
                        inc_entry = {
                            "incident_id": str(ai_dict.get("incident_id") or ""),
                            "scope": scope,
                            "fingerprint": fp,
                            "rank": entry["rank"],
                            "severity": sev,
                            "branch": branch,
                            "outcome": "escalated" if close_st != "resolved" else "pending",
                            "assigned_to": "",
                            "opened_at": time.time(),
                        }
                        _open_incidents[scope] = inc_entry
                        wl_s = _workload_parts(scope, branch)[2]
                        _open_workload_incidents[wl_s] = inc_entry
                        if branch:
                            _open_workload_incidents[wl_key or _workload_parts(scope, branch)[3]] = inc_entry
                        if _locked_incident is not None and _locked_incident.get("scope") == scope:
                            _locked_incident["incident_id"] = inc_entry["incident_id"]
                elif _locked_incident is not None and _locked_incident.get("scope") == scope:
                    # Unlock cleanly if AI failed / was unconfigured instead of deadlocking
                    _locked_incident = None
                if _latest_payload is not None:
                    _latest_payload["ai_response"] = ai_dict
                    _latest_payload["ai_live_stream"] = _status.get("ai_live_stream", [])
                    _latest_payload["monitor_paused"] = _locked_incident is not None
                    if _locked_incident is None:
                        _latest_payload["locked_scope"] = None
                        _latest_payload["locked_incident_id"] = None
                    _latest_payload["ai_live_tick"] = False
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Background AI Worker failed for %s (%s): %s", scope, fp, exc)
                _status["last_error"] = f"AI worker error: {exc}"
                if _locked_incident is not None and _locked_incident.get("scope") == scope:
                    _locked_incident = None
            finally:
                _in_flight_scope = None
                _in_flight_workload_key = None
                _in_flight_severity_rank = 3
                _in_flight_fingerprint = None
                if _latest_payload is not None:
                    _latest_payload["ai_busy"] = False
                    _latest_payload["ai_active_scope"] = None
                    _latest_payload["ai_live_tick"] = False
                    _latest_payload["ai_queue_items"] = _queue_snapshot()
                    _notify_sse()
                _ai_queue.task_done()
    except asyncio.CancelledError:
        logger.info("Background AI SRE Worker stopped")
        raise


async def start_background_monitor() -> bool:
    """Start the 24/7 watcher loop and serialized AI worker if BACKGROUND_MONITOR=true."""
    global _poll_task, _ai_task, _state_event, _ai_queue, _locked_incident, _shutting_down
    global _in_flight_scope, _in_flight_workload_key, _in_flight_severity_rank, _in_flight_fingerprint
    _shutting_down = False
    if not getattr(cfg, "BACKGROUND_MONITOR", True):
        logger.info("Background SRE Monitor disabled (BACKGROUND_MONITOR=false)")
        return False

    if is_running():
        return True

    _queued_by_scope.clear()
    _open_incidents.clear()
    _open_workload_incidents.clear()
    _healthy_streaks.clear()
    _locked_incident = None
    _in_flight_scope = None
    _in_flight_workload_key = None
    _in_flight_severity_rank = 3
    _in_flight_fingerprint = None
    _state_event = asyncio.Event()
    _ai_queue = asyncio.PriorityQueue(maxsize=_MAX_QUEUE_SIZE)
    _ai_task = asyncio.create_task(_ai_worker_loop(), name="sentinel-ai-worker")
    _poll_task = asyncio.create_task(_monitor_loop(), name="sentinel-bg-monitor")
    return True


async def stop_background_monitor() -> None:
    """Cancel and await both background tasks cleanly on shutdown."""
    global _poll_task, _ai_task, _locked_incident, _shutting_down
    global _in_flight_scope, _in_flight_workload_key, _in_flight_severity_rank, _in_flight_fingerprint
    _shutting_down = True
    _notify_sse()
    for task in (_poll_task, _ai_task):
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
    _poll_task = None
    _ai_task = None
    _queued_by_scope.clear()
    _open_incidents.clear()
    _open_workload_incidents.clear()
    _healthy_streaks.clear()
    _locked_incident = None
    _in_flight_scope = None
    _in_flight_workload_key = None
    _in_flight_severity_rank = 3
    _in_flight_fingerprint = None
