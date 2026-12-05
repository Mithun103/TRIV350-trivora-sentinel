"""Adaption Labs Integration — Runbook Synthesis (Responses API) & Dataset Sync (Adaptive Data)."""

from __future__ import annotations

import csv
import json
import logging
import tempfile
from pathlib import Path

import app.config as cfg
from app.services.incident_memory import list_incidents

logger = logging.getLogger(__name__)


def _get_client():
    api_key = getattr(cfg, "ADAPTION_API_KEY", None)
    if not api_key:
        raise ValueError("ADAPTION_API_KEY is not configured in .env")
    from adaption import Adaption

    return Adaption(api_key=api_key)


def draft_runbook_with_adaption(incident: dict) -> dict:
    """Use Adaption Responses API to synthesize a structured Markdown SRE runbook from an incident."""
    client = _get_client()
    model = getattr(cfg, "ADAPTION_MODEL", "qwen3.5-397b") or "qwen3.5-397b"

    prompt = (
        "Draft a concise, actionable Kubernetes SRE runbook in JSON with keys: "
        '`title` (string), `keywords` (array of 4-7 lowercase strings), and `content` (markdown string with '
        "`## Root Cause & Symptoms`, `## Guaranteed Fix` with exact `kubectl` commands, and `## Verify`).\n\n"
        f"Incident ID: {incident.get('incident_id', '')}\n"
        f"Target: {incident.get('namespace', 'default')}/{incident.get('deployment') or incident.get('pod', 'unknown')}\n"
        f"Rules/Triggers: {', '.join(incident.get('rules') or [])}\n"
        f"Branch: {incident.get('predicted_branch', '')}\n"
        f"Root Cause: {incident.get('root_cause', '')}\n"
        f"Diagnosis: {incident.get('diagnosis', '')}\n"
        f"Actions Tried: {json.dumps(incident.get('recommended_actions') or [])}\n"
    )

    resp = client.responses.create(
        model=model,
        instructions="You are a senior SRE. Output ONLY valid JSON matching {title, keywords, content}.",
        input=prompt,
    )
    raw = str(getattr(resp, "output_text", "") or "").strip()

    # Extract JSON cleanly even if wrapped in code fences
    parsed: dict = {}
    if "{" in raw and "}" in raw:
        start = raw.find("{")
        end = raw.rfind("}") + 1
        try:
            parsed = json.loads(raw[start:end])
        except json.JSONDecodeError:
            parsed = {}

    title = str(parsed.get("title") or incident.get("root_cause") or "Custom Incident Runbook")[:80].strip()
    kws = parsed.get("keywords")
    if not isinstance(kws, list) or not kws:
        kws = [x for x in [incident.get("deployment"), incident.get("predicted_branch"), *(incident.get("rules") or [])] if x]
    content = str(parsed.get("content") or raw or f"## Symptom\n- {incident.get('diagnosis') or incident.get('root_cause')}").strip()

    return {
        "provider": "adaption",
        "model": model,
        "title": title,
        "keywords": [str(k).strip().lower() for k in kws if str(k).strip()],
        "content": content,
    }


def sync_incidents_dataset_to_adaption(limit: int = 50) -> dict:
    """Export incident history to CSV and upload to Adaption Adaptive Data for AutoScientist."""
    client = _get_client()
    backend, items = list_incidents(limit=limit)
    if not items:
        raise ValueError("No recorded incidents available to sync yet")

    rows: list[dict[str, str]] = []
    for rec in items:
        prompt = (
            f"Namespace={rec.get('namespace', 'default')} "
            f"Workload={rec.get('deployment') or rec.get('pod', 'unknown')} "
            f"Branch={rec.get('predicted_branch', '')} "
            f"Rules={','.join(rec.get('rules') or [])} "
            f"Diagnosis={rec.get('diagnosis', '')}"
        )
        ideal = json.dumps(
            {
                "root_cause": rec.get("root_cause", ""),
                "action_taken": rec.get("action_taken", ""),
                "outcome": rec.get("outcome", "pending"),
                "resolved_by": rec.get("resolved_by", ""),
            }
        )
        rows.append(
            {
                "incident_id": str(rec.get("incident_id", "")),
                "outcome": str(rec.get("outcome", "pending")),
                "prompt": prompt,
                "ideal_response": ideal,
            }
        )

    with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8", newline="") as tmp:
        writer = csv.DictWriter(tmp, fieldnames=["incident_id", "outcome", "prompt", "ideal_response"])
        writer.writeheader()
        writer.writerows(rows)
        tmp_path = Path(tmp.name)

    try:
        upload = client.datasets.upload_file(str(tmp_path))
        dataset_id = str(getattr(upload, "dataset_id", "") or getattr(upload, "id", ""))
        return {
            "provider": "adaption",
            "backend": backend,
            "dataset_id": dataset_id,
            "rows": len(rows),
            "status": str(getattr(upload, "status", "uploaded")),
        }
    finally:
        tmp_path.unlink(missing_ok=True)
