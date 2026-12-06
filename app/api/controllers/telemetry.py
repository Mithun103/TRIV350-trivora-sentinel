"""Telemetry controller — central live monitor & watcher endpoints."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from dataclasses import asdict

from fastapi import APIRouter, Body, HTTPException, Query
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

import app.config as cfg
from app.ai import analyze_with_ai
from app.ai.runbook_loader import RUNBOOKS_DIR, list_runbook_files
from app.services.adaption_service import (
    get_adaption_dataset_detail,
    ingest_incident_to_adaption,
    ingest_runbook_to_adaption,
    list_adaption_datasets,
    start_adaption_dataset_run,
)
from app.services.eks_service import collect
from app.services.incident_memory import assign_incident, delete_incident, escalate_incident, list_incidents, update_incident_outcome
from app.services.monitor_worker import (
    get_latest_payload,
    get_monitor_status,
    get_monitored_pods,
    is_running as is_monitor_running,
    is_shutting_down as is_monitor_shutting_down,
    resume_monitoring,
    set_monitored_pods,
    sync_incident_state,
    wait_for_next_cycle,
)
from app.services.slack_notifier import send_slack_escalation
from app.watcher import should_wake

logger = logging.getLogger(__name__)

router = APIRouter()


async def _run_monitor_cycle(
    *,
    scenario: str | None = None,
    custom_snapshot: dict | None = None,
    stateless: bool = False,
    run_ai: bool = True,
) -> dict:
    """Collect telemetry (or use provided snapshot) -> watcher -> AI Engine if wake=True."""
    if custom_snapshot is not None:
        snapshot_dict = custom_snapshot
    else:
        snapshot = await asyncio.to_thread(collect, scenario)
        snapshot_dict = asdict(snapshot)
    watcher_result = await asyncio.to_thread(should_wake, snapshot_dict, stateless=stateless)
    watcher_dict = asdict(watcher_result)

    ai_dict = None
    if run_ai and watcher_result.wake:
        ai_result = await asyncio.to_thread(analyze_with_ai, snapshot_dict, watcher_dict)
        ai_dict = asdict(ai_result)

    return {
        "telemetry": snapshot_dict,
        "watcher": watcher_dict,
        "ai_response": ai_dict,
    }


@router.get("/live", summary="Central live monitor: telemetry + watcher + AI SRE diagnosis")
async def live_once(
    scenario: str | None = Query(default=None, description="Optional mock scenario name (MOCK_MODE only)"),
) -> JSONResponse:
    """Collect live (or mock) telemetry, check watcher wake, and invoke AI if woken."""
    payload = await _run_monitor_cycle(scenario=scenario, stateless=True, run_ai=True)
    return JSONResponse(payload)


@router.post("/monitor", summary="Central monitor trigger: watcher -> runbooks -> inspect -> AI recommendations")
async def monitor_once(
    scenario: str | None = Query(default=None, description="Optional mock scenario name (MOCK_MODE only)"),
    stateless: bool = Query(default=True, description="Set false to track rolling trends/cooldown across requests"),
    snapshot: dict | None = Body(default=None, description="Optional custom telemetry snapshot JSON"),
) -> JSONResponse:
    """Run one complete SRE monitor cycle and print/return AI diagnosis & recommended actions."""
    payload = await _run_monitor_cycle(
        scenario=scenario,
        custom_snapshot=snapshot,
        stateless=stateless,
        run_ai=True,
    )
    snap = payload["telemetry"]
    return JSONResponse({
        "telemetry_summary": {
            "pods": len(snap["pods"]),
            "logs": len(snap["logs"]),
            "metrics": len(snap["metrics"]),
            "events": len(snap["events"]),
            "probe": snap.get("probe", {}),
        },
        "watcher": payload["watcher"],
        "ai_response": payload["ai_response"],
    })


@router.get("/status", summary="24/7 background monitor status & latest finding")
async def monitor_status() -> JSONResponse:
    """Return live status, poll count, wake count, and latest AI diagnosis from the background job."""
    return JSONResponse(get_monitor_status())


@router.post("/resume", summary="Unlock active single-incident pause and resume monitoring all pods")
async def resume_cluster_monitoring() -> JSONResponse:
    """Release any active single-incident lock and resume pod-by-pod monitoring."""
    return JSONResponse(resume_monitoring("Unlocked via API"))


@router.get("/stream", summary="Continuous SSE stream with SRE watcher and AI SRE diagnosis")
async def live_stream() -> StreamingResponse:
    """Stream telemetry snapshots, watcher decisions, and AI diagnosis on wake."""
    return StreamingResponse(
        _sse(),
        media_type="text/event-stream",
    )


async def _sse() -> AsyncIterator[str]:
    """SSE generator: reads from the 24/7 background monitor if active, else polls directly."""
    try:
        yield ": connected\n\n"
        if is_monitor_running():
            latest = get_latest_payload()
            if latest is not None:
                yield f"data: {json.dumps(latest)}\n\n"
            while is_monitor_running() and not is_monitor_shutting_down():
                try:
                    data = await wait_for_next_cycle(timeout=float(cfg.MONITOR_INTERVAL) + 5.0)
                    if is_monitor_shutting_down():
                        break
                    if data is not None:
                        yield f"data: {json.dumps(data)}\n\n"
                except asyncio.CancelledError:
                    return
                except Exception as exc:
                    logger.exception("SSE stream error: %s", exc)
                    yield f"event: error\ndata: {json.dumps({'error': str(exc)})}\n\n"
            return

        while not is_monitor_shutting_down():
            try:
                data = await _run_monitor_cycle(stateless=False, run_ai=True)
                yield f"data: {json.dumps(data)}\n\n"
            except asyncio.CancelledError:
                return
            except Exception as exc:
                logger.exception("SSE error: %s", exc)
                yield f"event: error\ndata: {json.dumps({'error': str(exc)})}\n\n"
            await asyncio.sleep(cfg.STREAM_INTERVAL)
    except asyncio.CancelledError:
        return


@router.post("/test/watcher", summary="Test SRE trigger watcher only (no AI call)")
async def test_watcher(
    scenario: str | None = Query(default=None, description="Optional mock scenario name (MOCK_MODE only)"),
) -> JSONResponse:
    """Test deterministic SRE trigger watcher without calling Bedrock AI."""
    payload = await _run_monitor_cycle(scenario=scenario, stateless=True, run_ai=False)
    snap = payload["telemetry"]
    return JSONResponse({
        "watcher_result": payload["watcher"],
        "telemetry_summary": {
            "pods": len(snap["pods"]),
            "logs": len(snap["logs"]),
            "metrics": len(snap["metrics"]),
            "events": len(snap["events"]),
        },
    })


class OutcomeRequest(BaseModel):
    outcome: str  # pending | assigned | resolved | recurred | failed | escalated_resolved
    action_taken: str = ""
    notes: str = ""


class AssignRequest(BaseModel):
    assigned_to: str
    notes: str = ""


@router.get("/incidents", summary="List stored incident memory & outcomes")
async def get_incidents(
    limit: int = Query(default=50, ge=1, le=200),
) -> JSONResponse:
    """Return recent stored incidents from MongoDB (or local JSON fallback)."""
    backend, items = await asyncio.to_thread(list_incidents, limit)
    return JSONResponse({
        "backend": backend,
        "count": len(items),
        "incidents": items,
    })


async def _mutate_incident(incident_id: str, fn, **kwargs) -> JSONResponse:
    """Run an incident memory mutation safely, convert errors to HTTP, and sync worker state."""
    try:
        updated = await asyncio.to_thread(fn, incident_id, **kwargs)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if updated is None:
        raise HTTPException(status_code=404, detail=f"Incident {incident_id!r} not found")
    sync_incident_state(updated)
    return JSONResponse({"incident": updated})


@router.post("/incidents/{incident_id}/assign", summary="Assign an incident to an engineer or team")
async def assign_incident_to_person(
    incident_id: str,
    body: AssignRequest,
) -> JSONResponse:
    """Assign an open incident to a person/team and pause duplicate AI calls while in progress."""
    return await _mutate_incident(incident_id, assign_incident, assigned_to=body.assigned_to, notes=body.notes)


@router.post("/incidents/{incident_id}/outcome", summary="Record real outcome for an incident")
async def set_incident_outcome(
    incident_id: str,
    body: OutcomeRequest,
) -> JSONResponse:
    """Update incident outcome (resolved, recurred, failed) so AI learns what worked or failed."""
    return await _mutate_incident(
        incident_id,
        update_incident_outcome,
        outcome=body.outcome,
        action_taken=body.action_taken,
        notes=body.notes,
    )


@router.delete("/incidents/{incident_id}", summary="Remove an incident record from incident memory")
async def remove_incident(incident_id: str) -> JSONResponse:
    """Delete an incident record without altering monitor human-resolution state."""
    deleted = await asyncio.to_thread(delete_incident, incident_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Incident {incident_id!r} not found")
    sync_incident_state({"incident_id": incident_id, "outcome": "failed"})
    return JSONResponse({"deleted": True, "incident_id": incident_id})


class EscalateRequest(BaseModel):
    channel: str = ""
    notes: str = ""


@router.post("/incidents/{incident_id}/escalate", summary="Escalate an incident to a Slack channel")
async def escalate_incident_to_slack(
    incident_id: str,
    body: EscalateRequest,
) -> JSONResponse:
    """Mark incident as escalated and deliver alert to Slack channel/webhook."""
    updated = await asyncio.to_thread(
        escalate_incident,
        incident_id,
        channel=body.channel,
        notes=body.notes,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Incident {incident_id!r} not found")
    sync_incident_state(updated)
    slack_res = await asyncio.to_thread(
        send_slack_escalation,
        updated,
        channel=body.channel or None,
        notes=body.notes,
    )
    return JSONResponse({"incident": updated, "slack": slack_res})


class MonitoredPodsRequest(BaseModel):
    pods: list[str] | None = None


@router.get("/monitored-pods", summary="Get selected pods monitored in background")
async def read_monitored_pods() -> JSONResponse:
    return JSONResponse({"monitored_pods": get_monitored_pods()})


@router.post("/monitored-pods", summary="Set pods monitored in background (null = all)")
async def update_monitored_pods(body: MonitoredPodsRequest) -> JSONResponse:
    updated = set_monitored_pods(body.pods)
    return JSONResponse({"monitored_pods": updated})


class RunbookCreateRequest(BaseModel):
    incident_id: str = ""
    title: str
    triggers: list[str] = []
    keywords: list[str] = []
    auto_actions: list[str] = []
    content: str
    mark_resolved: bool = False


@router.get("/runbooks", summary="List incident-converted Markdown runbooks in data/runbooks")
async def get_runbooks_list(incident_only: bool = Query(default=True)) -> JSONResponse:
    items = await asyncio.to_thread(list_runbook_files, incident_only=incident_only)
    return JSONResponse({"runbooks": items})


@router.post("/runbooks", summary="Save a new Markdown runbook from an escalated incident")
async def create_runbook_md(body: RunbookCreateRequest) -> JSONResponse:
    import re
    from datetime import datetime, timezone
    import yaml

    title = body.title.strip()
    content = body.content.strip()
    if not title or not content:
        raise HTTPException(status_code=400, detail="title and content are required")

    rb_dir = RUNBOOKS_DIR
    rb_dir.mkdir(parents=True, exist_ok=True)
    max_num = 11
    for p in rb_dir.glob("RB-*.md"):
        m = re.match(r"^RB-(\d+)", p.name, re.IGNORECASE)
        if m:
            max_num = max(max_num, int(m.group(1)))
    rb_id = f"RB-{max_num + 1:03d}"
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:48] or "custom-runbook"
    filename = f"{rb_id}-{slug}.md"

    frontmatter: dict[str, object] = {
        "id": rb_id,
        "title": title,
    }
    if body.incident_id.strip():
        frontmatter["source_incident"] = body.incident_id.strip()
    frontmatter["created_at"] = datetime.now(timezone.utc).isoformat()
    frontmatter.update(
        {
            "alert_types": ["incident", "precaution"],
            "branches": ["app_degraded", "container_crash", "resource_pressure"],
            "triggers": [t.strip() for t in body.triggers if t.strip()] or ["log_error_burst"],
            "keywords": [k.strip().lower() for k in body.keywords if k.strip()],
            "auto_actions": [a.strip() for a in body.auto_actions if a.strip()] or ["kubectl_command"],
            "escalate_when": ["Cause persists after applying documented remediation"],
        }
    )
    md_text = f"---\n{yaml.safe_dump(frontmatter, sort_keys=False).strip()}\n---\n\n# {rb_id}: {title}\n\n{content}\n"
    (rb_dir / filename).write_text(md_text, encoding="utf-8")

    # Authoring a runbook never auto-resolves an incident as 'human'; human must click Mark resolved explicitly.
    return JSONResponse({"runbook_id": rb_id, "filename": filename, "incident": None})


async def _run_adaption_call(fn, *args) -> JSONResponse:
    """Execute blocking Adaption SDK call with consistent HTTP error mapping."""
    try:
        res = await asyncio.to_thread(fn, *args)
        return JSONResponse(res)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Adaption Adaptive Data error: {exc}") from exc


@router.get("/adaption/datasets", summary="List datasets uploaded to Adaption Adaptive Data")
async def adaption_list_datasets(limit: int = Query(default=50, ge=1, le=100)) -> JSONResponse:
    try:
        items = await asyncio.to_thread(list_adaption_datasets, limit)
        return JSONResponse({"datasets": items, "count": len(items)})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Adaption Adaptive Data error: {exc}") from exc


@router.get("/adaption/datasets/{dataset_id}", summary="Inspect metadata and preview rows for one Adaption dataset")
async def adaption_get_dataset(dataset_id: str) -> JSONResponse:
    return await _run_adaption_call(get_adaption_dataset_detail, dataset_id)


@router.post("/adaption/datasets/{dataset_id}/adapt", summary="Start adaptation run on an uploaded Adaption dataset")
async def adaption_run_dataset(dataset_id: str) -> JSONResponse:
    return await _run_adaption_call(start_adaption_dataset_run, dataset_id)


class AdaptionIngestIncidentRequest(BaseModel):
    incident_id: str
    converted_data: str = ""


@router.post("/adaption/ingest-incident", summary="Convert and ingest one clicked incident into Adaption Adaptive Data")
async def adaption_ingest_incident(body: AdaptionIngestIncidentRequest) -> JSONResponse:
    return await _run_adaption_call(ingest_incident_to_adaption, body.incident_id, body.converted_data)


class AdaptionIngestRequest(BaseModel):
    filename: str


@router.post("/adaption/ingest-runbook", summary="Ingest one selected .md runbook into Adaption Adaptive Data")
async def adaption_ingest_runbook(body: AdaptionIngestRequest) -> JSONResponse:
    return await _run_adaption_call(ingest_runbook_to_adaption, body.filename)
