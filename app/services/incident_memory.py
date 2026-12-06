"""Incident Memory & Outcome Lookup — MongoDB with local JSON fallback.

Stores analyzed incidents, human assignment ("assigned_to"), and real-world
outcomes so the AI SRE Engine can avoid failed actions, reuse proven fixes,
and pause redundant AI wakes while people investigate.
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from pymongo import DESCENDING

from app.ai.schemas import IncidentRecord
from app.core.db import get_incidents_collection

logger = logging.getLogger(__name__)

_FALLBACK_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "incident_memory.json"
_RECURRENCE_WINDOW_SECONDS = 1800  # 30 minutes
_MAX_LOCAL_RECORDS = 200
OPEN_OUTCOMES = {"pending", "assigned", "mitigated", "escalated"}
VALID_OUTCOMES = {"pending", "assigned", "resolved", "mitigated", "recurred", "failed", "escalated", "escalated_resolved"}

_mem_lock = threading.Lock()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts)
    except ValueError:
        return None


def _get_mongo_collection():
    """Indirection point (also easy to patch cleanly in isolated unit tests)."""
    return get_incidents_collection()


def _read_local_records() -> list[dict]:
    if not _FALLBACK_PATH.exists():
        return []
    try:
        data = json.loads(_FALLBACK_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception as exc:
        logger.warning("Failed to read local incident memory: %s", exc)
        return []


def _write_local_records(records: list[dict]) -> None:
    _FALLBACK_PATH.parent.mkdir(parents=True, exist_ok=True)
    _FALLBACK_PATH.write_text(json.dumps(records[-_MAX_LOCAL_RECORDS:], indent=2), encoding="utf-8")


def list_incidents(limit: int = 20) -> tuple[str, list[dict]]:
    """Return (backend, recent_incidents_newest_first)."""
    with _mem_lock:
        col = _get_mongo_collection()
        if col is not None:
            docs = list(col.find({}, {"_id": 0}).sort("created_at", DESCENDING).limit(limit))
            return "mongodb", docs

        records = _read_local_records()
        return "local_json", list(reversed(records[-limit:]))


def _infer_deployment(pod_name: str) -> str:
    parts = str(pod_name or "").rsplit("-", 2)
    return parts[0] if len(parts) == 3 else str(pod_name or "")


def record_incident(
    *,
    snapshot: dict,
    watcher_result: dict,
    ai_result: dict,
) -> str:
    """Persist an analyzed incident and return its incident_id."""
    incident_id = f"inc-{uuid.uuid4().hex[:10]}"
    pods = snapshot.get("pods", [])
    pod_name = pods[0].get("name", "") if pods else ""
    deployment = _infer_deployment(pod_name) if pod_name else ""
    if not deployment:
        for act in (ai_result.get("recommended_actions") or []):
            if isinstance(act, dict):
                dep = str((act.get("typed_args") or {}).get("deployment") or (act.get("args") or {}).get("deployment") or "").strip()
                if dep:
                    deployment = dep
                    break
    if not pod_name:
        avail = snapshot.get("available_pods") or []
        pod_name = str(avail[0]) if avail else (deployment or "cluster")
    if not deployment:
        deployment = _infer_deployment(pod_name)
    rules = [str(t.get("rule", "")) for t in watcher_result.get("triggers", []) if t.get("rule")]

    outcome = (
        str(ai_result.get("outcome"))
        if ai_result.get("outcome") in VALID_OUTCOMES
        else "pending"
    )
    now = _now_iso()
    doc = IncidentRecord(
        incident_id=incident_id,
        created_at=now,
        updated_at=now,
        cluster=snapshot.get("cluster", ""),
        namespace=snapshot.get("namespace", "default"),
        pod=pod_name,
        deployment=deployment,
        fingerprint=watcher_result.get("fingerprint", ""),
        alert_type=watcher_result.get("alert_type", "incident"),
        severity=watcher_result.get("severity", "warning"),
        predicted_branch=watcher_result.get("predicted_branch", ""),
        rules=rules,
        runbook_used=ai_result.get("runbook_used", ""),
        root_cause=ai_result.get("root_cause", ""),
        diagnosis=ai_result.get("diagnosis", ""),
        decision=ai_result.get("decision", "assign_to_human"),
        recommended_actions=ai_result.get("recommended_actions", []),
        recovery_status=str(ai_result.get("recovery_status") or ""),
        iterations_used=int(ai_result.get("iterations_used") or 1),
        outcome=outcome,
        action_taken=str(ai_result.get("action_taken") or ""),
        assigned_to=str(ai_result.get("assigned_to") or ""),
        resolved_at=now if outcome in {"resolved", "escalated_resolved"} else "",
        resolved_by=(
            "ai"
            if outcome == "resolved"
            else (
                "human"
                if outcome == "escalated_resolved"
                else (
                    "escalated"
                    if outcome == "escalated" or ai_result.get("decision") == "assign_to_human"
                    else ""
                )
            )
        ),
    ).model_dump()

    with _mem_lock:
        col = _get_mongo_collection()
        if col is not None:
            col.insert_one(dict(doc))
            return incident_id

        records = _read_local_records()
        records.append(doc)
        _write_local_records(records)
        return incident_id


def _apply_local_update(incident_id: str, updater) -> dict | None:
    records = _read_local_records()
    for rec in records:
        if rec.get("incident_id") == incident_id:
            updater(rec)
            _write_local_records(records)
            return rec
    return None


def update_incident_outcome(
    incident_id: str,
    *,
    outcome: str,
    action_taken: str = "",
    notes: str = "",
    resolved_by: str = "",
) -> dict | None:
    """Record the real-world outcome of a past incident."""
    if outcome not in VALID_OUTCOMES:
        raise ValueError(f"outcome must be one of {sorted(VALID_OUTCOMES)}, got {outcome!r}")

    now = _now_iso()
    updates: dict = {"outcome": outcome, "updated_at": now}
    if action_taken:
        updates["action_taken"] = action_taken
    if notes:
        updates["outcome_notes"] = notes
    if outcome in {"resolved", "escalated_resolved"}:
        updates["resolved_at"] = now
        updates["resolved_by"] = resolved_by or ("ai" if outcome == "resolved" else "human")
    elif resolved_by == "escalated":
        updates["resolved_by"] = "escalated"

    with _mem_lock:
        col = _get_mongo_collection()
        if col is not None:
            col.update_one({"incident_id": incident_id}, {"$set": updates})
            return col.find_one({"incident_id": incident_id}, {"_id": 0})
        return _apply_local_update(incident_id, lambda rec: rec.update(updates))


def delete_incident(incident_id: str) -> bool:
    """Delete a single incident record by incident_id."""
    with _mem_lock:
        col = _get_mongo_collection()
        if col is not None:
            res = col.delete_one({"incident_id": incident_id})
            return bool(res.deleted_count)

        records = _read_local_records()
        kept = [rec for rec in records if rec.get("incident_id") != incident_id]
        if len(kept) == len(records):
            return False
        _write_local_records(kept)
        return True


def escalate_incident(
    incident_id: str,
    *,
    channel: str = "",
    notes: str = "",
) -> dict | None:
    """Mark an incident as escalated to a Slack channel."""
    now = _now_iso()
    target = str(channel or "").strip() or "#incidents"
    updates: dict = {
        "outcome": "escalated",
        "resolved_by": "escalated",
        "assigned_to": target,
        "assigned_at": now,
        "updated_at": now,
    }
    if notes:
        updates["outcome_notes"] = notes

    with _mem_lock:
        col = _get_mongo_collection()
        if col is not None:
            col.update_one({"incident_id": incident_id}, {"$set": updates})
            return col.find_one({"incident_id": incident_id}, {"_id": 0})
        return _apply_local_update(incident_id, lambda rec: rec.update(updates))


def delete_incident(incident_id: str) -> bool:
    """Delete a single incident record by incident_id."""
    with _mem_lock:
        col = _get_mongo_collection()
        if col is not None:
            res = col.delete_one({"incident_id": incident_id})
            return bool(res.deleted_count)

        records = _read_local_records()
        kept = [rec for rec in records if rec.get("incident_id") != incident_id]
        if len(kept) == len(records):
            return False
        _write_local_records(kept)
        return True


def assign_incident(
    incident_id: str,
    *,
    assigned_to: str,
    notes: str = "",
) -> dict | None:
    """Assign an open incident to a person/team and mark it 'assigned'."""
    assignee = str(assigned_to or "").strip()
    if not assignee:
        raise ValueError("assigned_to must be non-empty")

    now = _now_iso()
    reopenable = {"pending", "assigned", "recurred", "failed"}

    with _mem_lock:
        col = _get_mongo_collection()
        if col is not None:
            existing = col.find_one({"incident_id": incident_id}, {"_id": 0})
            if not existing:
                return None
            updates: dict = {"assigned_to": assignee, "assigned_at": now, "updated_at": now}
            if notes:
                updates["assignment_notes"] = notes
            if existing.get("outcome", "pending") in reopenable:
                updates["outcome"] = "assigned"
            col.update_one({"incident_id": incident_id}, {"$set": updates})
            return col.find_one({"incident_id": incident_id}, {"_id": 0})

        def _assign(rec: dict) -> None:
            rec.update({"assigned_to": assignee, "assigned_at": now, "updated_at": now})
            if notes:
                rec["assignment_notes"] = notes
            if rec.get("outcome", "pending") in reopenable:
                rec["outcome"] = "assigned"

        return _apply_local_update(incident_id, _assign)


def get_active_incident_for_fingerprint(
    fingerprint: str,
    *,
    namespace: str = "",
    deployment: str = "",
    branch: str = "",
    pending_ttl_seconds: int = 300,
) -> dict | None:
    """Return active open incident: always while 'assigned', or 'pending' within pending_ttl_seconds."""
    fp = str(fingerprint or "").strip()
    if not (fp or (deployment and branch)):
        return None

    now_dt = datetime.now(timezone.utc)

    def _is_still_fresh(doc: dict | None) -> bool:
        if not doc:
            return False
        if doc.get("outcome") == "assigned":
            return True
        if pending_ttl_seconds <= 0:
            return True
        ts = _parse_iso(doc.get("updated_at") or doc.get("created_at"))
        if ts is None:
            return True
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return (now_dt - ts).total_seconds() <= pending_ttl_seconds

    with _mem_lock:
        col = _get_mongo_collection()
        if col is not None:
            if fp:
                hit = col.find_one(
                    {"fingerprint": fp, "outcome": {"$in": sorted(OPEN_OUTCOMES)}},
                    {"_id": 0},
                    sort=[("created_at", DESCENDING)],
                )
                if _is_still_fresh(hit):
                    return hit
            if deployment and branch:
                query: dict = {
                    "predicted_branch": branch,
                    "outcome": {"$in": sorted(OPEN_OUTCOMES)},
                    "$or": [
                        {"deployment": deployment},
                        {"pod": {"$regex": f"^{deployment}-"}},
                    ],
                }
                if namespace:
                    query["namespace"] = namespace
                hit = col.find_one(query, {"_id": 0}, sort=[("created_at", DESCENDING)])
                if _is_still_fresh(hit):
                    return hit
            return None

        records = _read_local_records()
        for rec in reversed(records):
            if rec.get("outcome", "pending") not in OPEN_OUTCOMES:
                continue
            if fp and rec.get("fingerprint") == fp and _is_still_fresh(rec):
                return rec
            if deployment and branch and rec.get("predicted_branch") == branch:
                if namespace and rec.get("namespace") != namespace:
                    continue
                rec_dep = rec.get("deployment") or _infer_deployment(rec.get("pod", ""))
                if rec_dep == deployment and _is_still_fresh(rec):
                    return rec
        return None


def resolve_open_incidents(
    *,
    fingerprint: str = "",
    namespace: str = "",
    pod: str = "",
    deployment: str = "",
    note: str = "Auto-resolved: pod triggers cleared in cluster",
) -> int:
    """Mark matching open ('pending' or 'assigned') incidents as 'resolved'."""
    if not (fingerprint or pod or deployment):
        return 0

    now = _now_iso()
    with _mem_lock:
        col = _get_mongo_collection()
        if col is not None:
            query: dict = {"outcome": {"$in": sorted(OPEN_OUTCOMES)}}
            if fingerprint:
                query["fingerprint"] = fingerprint
            elif deployment:
                query["$or"] = [{"deployment": deployment}, {"pod": {"$regex": f"^{deployment}-"}}]
                if namespace:
                    query["namespace"] = namespace
            else:
                query["pod"] = pod
                if namespace:
                    query["namespace"] = namespace
            res = col.update_many(
                query,
                {"$set": {"outcome": "resolved", "outcome_notes": note, "updated_at": now}},
            )
            return int(res.modified_count)

        records = _read_local_records()
        changed = 0
        for rec in records:
            if rec.get("outcome", "pending") not in OPEN_OUTCOMES:
                continue
            if namespace and rec.get("namespace") != namespace and not fingerprint:
                continue
            if fingerprint:
                match = rec.get("fingerprint") == fingerprint
            elif deployment:
                rec_dep = rec.get("deployment") or _infer_deployment(rec.get("pod", ""))
                match = rec_dep == deployment
            else:
                match = rec.get("pod") == pod
            if match:
                rec.update({"outcome": "resolved", "outcome_notes": note, "updated_at": now})
                changed += 1
        if changed:
            _write_local_records(records)
        return changed


def _summarize_record(rec: dict, *, score: int = 0, match_reasons: list[str] | None = None) -> dict:
    actions = [a.get("action") or a.get("kubectl_command") for a in rec.get("recommended_actions", [])]
    return {
        "incident_id": rec.get("incident_id"),
        "created_at": rec.get("created_at"),
        "pod": rec.get("pod"),
        "fingerprint": rec.get("fingerprint"),
        "alert_type": rec.get("alert_type"),
        "predicted_branch": rec.get("predicted_branch"),
        "rules": rec.get("rules", []),
        "root_cause": rec.get("root_cause", ""),
        "decision": rec.get("decision", ""),
        "recommended_actions": actions,
        "action_taken": rec.get("action_taken", ""),
        "outcome": rec.get("outcome", "pending"),
        "assigned_to": rec.get("assigned_to", ""),
        "assigned_at": rec.get("assigned_at", ""),
        "outcome_notes": rec.get("outcome_notes", ""),
        "score": score,
        "match_reasons": match_reasons or [],
    }


def query_incident_memory(
    snapshot: dict,
    watcher_result: dict,
    *,
    similar_limit: int = 5,
    recent_limit: int = 6,
) -> dict:
    """Retrieve similar past incidents, failed/avoid actions, proven solutions, and recent timeline."""
    backend, all_recent = list_incidents(limit=50)
    curr_cluster = str(snapshot.get("cluster") or "")
    if curr_cluster and curr_cluster not in {"REPLACE_ME", "test-cluster", "c"}:
        all_recent = [
            rec for rec in all_recent
            if str(rec.get("cluster") or "") not in {"", "REPLACE_ME", "test-cluster", "c"}
        ]
    now_dt = datetime.now(timezone.utc)
    all_recent = [
        rec for rec in all_recent
        if rec.get("outcome") == "resolved"
        and (rec_dt := _parse_iso(rec.get("created_at"))) is not None
        and (now_dt - rec_dt).total_seconds() >= _RECURRENCE_WINDOW_SECONDS
    ]
    if not all_recent:
        return {
            "backend": backend,
            "total_stored": 0,
            "similar_incidents": [],
            "recent_timeline": [],
            "avoid_actions": [],
            "proven_solutions": [],
            "rapid_recurrence_detected": False,
        }

    fp = str(watcher_result.get("fingerprint", ""))
    branch = str(watcher_result.get("predicted_branch", ""))
    rules = {str(t.get("rule", "")) for t in watcher_result.get("triggers", []) if t.get("rule")}
    pods = snapshot.get("pods", [])
    pod_name = pods[0].get("name", "") if pods else ""
    now_dt = datetime.now(timezone.utc)

    similar: list[tuple[int, dict]] = []
    avoid_actions: list[dict] = []
    proven_solutions: list[dict] = []
    rapid_recurrence = False

    for rec in all_recent:
        score = 0
        reasons: list[str] = []

        if fp and rec.get("fingerprint") == fp:
            score += 12
            reasons.append("exact_fingerprint")

        overlap_rules = sorted(rules & set(rec.get("rules", [])))
        if overlap_rules:
            score += 4 * len(overlap_rules)
            reasons.append(f"rules:{','.join(overlap_rules)}")

        if branch and rec.get("predicted_branch") == branch:
            score += 3
            reasons.append(f"branch:{branch}")

        dep_cur = _infer_deployment(pod_name)
        dep_rec = rec.get("deployment") or _infer_deployment(rec.get("pod", ""))
        if dep_cur and dep_rec == dep_cur:
            score += 2
            reasons.append(f"deploy:{dep_cur}")

        if pod_name and rec.get("pod") == pod_name:
            score += 1
            reasons.append("same_pod")

        rec_dt = _parse_iso(rec.get("created_at"))
        age_seconds = (now_dt - rec_dt).total_seconds() if rec_dt else None
        same_deploy_branch = bool(dep_cur and dep_rec == dep_cur and branch and rec.get("predicted_branch") == branch)
        is_recent_repeat = (
            age_seconds is not None
            and age_seconds <= _RECURRENCE_WINDOW_SECONDS
            and ((fp and rec.get("fingerprint") == fp) or same_deploy_branch or len(overlap_rules) >= 2)
        )

        outcome = rec.get("outcome", "pending")
        executed_acts = [a for a in (rec.get("recommended_actions") or []) if isinstance(a, dict) and a.get("executed")]
        action_name = rec.get("action_taken") or (
            executed_acts[0].get("action", "") if executed_acts else ""
        )
        # Runtime feature flags (e.g. set_feature_flag) are mitigations, not rollout storms
        is_flag_mitigation = "set_feature_flag" in action_name.lower()

        if is_recent_repeat and action_name and not is_flag_mitigation and outcome in {"pending", "assigned", "mitigated", "resolved", "recurred"}:
            rapid_recurrence = True

        if score >= 4:
            similar.append((score, _summarize_record(rec, score=score, match_reasons=reasons)))

            # If a previous mitigation failed/recurred OR recurred rapidly even after auto-resolving
            # (classic HEALTHY -> DEGRADED surge cycle), block repeating stateful rollouts/scales!
            if (not is_flag_mitigation) and (
                outcome in {"recurred", "failed"}
                or (is_recent_repeat and action_name and outcome in {"pending", "assigned", "mitigated", "resolved"})
            ):
                why = rec.get("outcome_notes") or (
                    f"Same issue recurred within {int(age_seconds // 60)}m after '{action_name}' ({outcome}) — likely ongoing surge or upstream bottleneck"
                    if is_recent_repeat and age_seconds is not None
                    else f"Previous outcome was {outcome}"
                )
                if action_name:
                    avoid_actions.append(
                        {
                            "action": action_name,
                            "incident_id": rec.get("incident_id"),
                            "outcome": "recurred" if is_recent_repeat else outcome,
                            "reason": why,
                        }
                    )
            elif outcome in {"resolved", "escalated_resolved"}:
                note = rec.get("outcome_notes") or "Resolved previous matching incident"
                proven_solutions.append(
                    {
                        "action": action_name or rec.get("decision"),
                        "incident_id": rec.get("incident_id"),
                        "root_cause": rec.get("root_cause", ""),
                        "notes": note,
                    }
                )

    similar.sort(key=lambda item: item[0], reverse=True)
    return {
        "backend": backend,
        "total_stored": len(all_recent),
        "similar_incidents": [item[1] for item in similar[:similar_limit]],
        "recent_timeline": [_summarize_record(rec) for rec in all_recent[:recent_limit]],
        "avoid_actions": avoid_actions,
        "proven_solutions": proven_solutions,
        "rapid_recurrence_detected": rapid_recurrence,
    }
