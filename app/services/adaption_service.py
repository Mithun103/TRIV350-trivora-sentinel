"""Adaption Labs Integration — Single-Record Adaptive Data Ingestion."""

from __future__ import annotations

import csv
import logging
import tempfile
from pathlib import Path

import app.config as cfg
from app.ai.runbook_loader import get_runbook_file
from app.services.incident_memory import list_incidents

logger = logging.getLogger(__name__)


def _get_client():
    api_key = getattr(cfg, "ADAPTION_API_KEY", None)
    if not api_key:
        raise ValueError("ADAPTION_API_KEY is not configured in .env")
    from adaption import Adaption

    return Adaption(api_key=api_key)


def _find_source_incident(incident_id: str) -> dict | None:
    if not incident_id:
        return None
    _, items = list_incidents(limit=200)
    return next((it for it in items if it.get("incident_id") == incident_id), None)


def _upload_single_row_csv(*, dataset_name: str, fieldnames: list[str], row: dict[str, str]) -> dict:
    """Write a single-record CSV and upload it to Adaption Adaptive Data."""
    client = _get_client()
    with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8", newline="") as tmp:
        writer = csv.DictWriter(tmp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerow(row)
        tmp_path = Path(tmp.name)

    try:
        upload = client.datasets.upload_file(str(tmp_path), name=dataset_name)
        dataset_id = str(getattr(upload, "dataset_id", "") or getattr(upload, "id", ""))
        return {
            "provider": "adaption",
            "dataset_id": dataset_id,
            "rows": 1,
            "status": str(getattr(upload, "status", "uploaded")),
        }
    finally:
        tmp_path.unlink(missing_ok=True)


def _format_incident_as_markdown(inc: dict) -> str:
    """Convert one incident record into structured Markdown trajectory data."""
    inc_id = str(inc.get("incident_id") or "incident")
    ns = str(inc.get("namespace") or "default")
    target = str(inc.get("deployment") or inc.get("pod") or "unknown")
    branch = str(inc.get("predicted_branch") or "incident")
    rules = ", ".join(inc.get("rules") or []) or "none"
    root_cause = str(inc.get("root_cause") or "Pending root-cause investigation")
    diagnosis = str(inc.get("diagnosis") or root_cause)
    runbook = str(inc.get("runbook_used") or "none")
    outcome = str(inc.get("outcome") or "escalated")
    resolved_by = str(inc.get("resolved_by") or "escalated")

    actions_lines: list[str] = []
    for idx, act in enumerate(inc.get("recommended_actions") or [], start=1):
        if isinstance(act, dict):
            cmd = str(act.get("kubectl_command") or act.get("action") or "action")
            status = str(act.get("execution_status") or ("executed" if act.get("executed") else "planned"))
            actions_lines.append(f"{idx}. `{cmd}` ({status})")
    if not actions_lines and inc.get("action_taken"):
        actions_lines.append(f"1. `{inc['action_taken']}`")
    if not actions_lines:
        actions_lines.append("1. Escalated for manual operator remediation.")

    actions_md = "\n".join(actions_lines)
    return (
        f"# Incident {inc_id}: {target}\n\n"
        f"- **Namespace**: `{ns}`\n"
        f"- **Branch**: `{branch}`\n"
        f"- **Triggers**: `{rules}`\n"
        f"- **Runbook**: `{runbook}`\n"
        f"- **Outcome**: `{outcome}` (`resolved_by={resolved_by}`)\n\n"
        f"## Root Cause & Symptoms\n{root_cause}\n\n"
        f"## Diagnosis\n{diagnosis}\n\n"
        f"## Remediation Trajectory\n{actions_md}\n"
    )


def ingest_incident_to_adaption(incident_id: str, converted_data: str = "") -> dict:
    """Convert and ingest a single clicked incident into Adaption Adaptive Data (1 record only)."""
    clean_id = str(incident_id or "").strip()
    if not clean_id:
        raise ValueError("incident_id is required")
    inc = _find_source_incident(clean_id)
    if not inc:
        raise FileNotFoundError(f"Incident {clean_id!r} not found")

    ns = str(inc.get("namespace") or "default")
    workload = str(inc.get("deployment") or inc.get("pod") or "unknown")
    branch = str(inc.get("predicted_branch") or "")
    rules = ",".join(inc.get("rules") or [])
    prompt = (
        f"Incident={clean_id} "
        f"Namespace={ns} "
        f"Workload={workload} "
        f"Branch={branch} "
        f"Rules={rules} "
        f"RootCause={inc.get('root_cause', '')} "
        f"Diagnosis={inc.get('diagnosis', '')}"
    )
    ideal_response = str(converted_data or "").strip() or _format_incident_as_markdown(inc)
    res = _upload_single_row_csv(
        dataset_name=clean_id,
        fieldnames=["incident_id", "outcome", "resolved_by", "prompt", "ideal_response"],
        row={
            "incident_id": clean_id,
            "outcome": str(inc.get("outcome") or "escalated"),
            "resolved_by": str(inc.get("resolved_by") or "escalated"),
            "prompt": prompt,
            "ideal_response": ideal_response,
        },
    )
    return {
        **res,
        "incident_id": clean_id,
        "outcome": str(inc.get("outcome") or "escalated"),
    }


def ingest_runbook_to_adaption(filename: str) -> dict:
    """Ingest a single incident-converted .md runbook into Adaption Adaptive Data (1 record only)."""
    rb = get_runbook_file(filename)
    source_inc_id = str(rb.get("source_incident") or "").strip()
    if not source_inc_id:
        raise ValueError("Only incident-converted .md runbooks can be ingested to Adaptive Data")

    inc = _find_source_incident(source_inc_id) or {}
    target = f"{inc.get('namespace', 'default')}/{inc.get('deployment') or inc.get('pod', 'unknown')}" if inc else ""
    diagnosis = str(inc.get("diagnosis") or inc.get("root_cause") or "") if inc else ""
    prompt = (
        f"SourceIncident={source_inc_id} "
        f"RunbookID={rb['id']} "
        f"Title={rb['title']} "
        + (f"Target={target} " if target else "")
        + (f"Diagnosis={diagnosis} " if diagnosis else "")
        + f"Branches={','.join(rb.get('branches') or [])} "
        + f"Triggers={','.join(rb.get('triggers') or [])} "
        + f"Keywords={','.join(rb.get('keywords') or [])}"
    )
    res = _upload_single_row_csv(
        dataset_name=Path(rb["filename"]).stem,
        fieldnames=["incident_id", "runbook_id", "filename", "title", "prompt", "ideal_response"],
        row={
            "incident_id": source_inc_id,
            "runbook_id": str(rb["id"]),
            "filename": str(rb["filename"]),
            "title": str(rb["title"]),
            "prompt": prompt,
            "ideal_response": str(rb["raw_markdown"]),
        },
    )
    return {
        **res,
        "source_incident": source_inc_id,
        "filename": rb["filename"],
        "runbook_id": rb["id"],
    }
