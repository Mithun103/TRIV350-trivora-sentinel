"""Adaption Labs Integration — Single-Record Adaptive Data Ingestion."""

from __future__ import annotations

import csv
import io
import itertools
import logging
import re
import tempfile
from datetime import datetime
from pathlib import Path

import app.config as cfg
from app.ai.runbook_loader import get_runbook_file, save_runbook_markdown
from app.services.incident_memory import list_incidents

logger = logging.getLogger(__name__)

DEFAULT_INVENT_SUBDOMAINS: list[str] = ["technology.cloud_computing"]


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
    """Write a single-record CSV and materialize it as prompt/completion in Adaption Adaptive Data."""
    client = _get_client()
    with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8", newline="") as tmp:
        writer = csv.DictWriter(tmp, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerow(row)
        tmp_path = Path(tmp.name)

    try:
        upload = client.datasets.upload_file(
            str(tmp_path),
            name=dataset_name,
            processing_mode="raw",
            column_mapping={"prompt": "prompt", "completion": "ideal_response"},
        )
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


_RUNBOOK_INVENT_SPEC = (
    "Output format for each synthetic training example:\n"
    "- Prompt: Realistic Cloud Computing / Kubernetes production alert telemetry snapshot "
    "(namespace, workload/pod, HTTP 5xx/latency/resource metrics, log error bursts, and K8s warning events).\n"
    "- Completion: Complete, ready-to-save SENTINEL SRE Markdown Runbook (.md) with these exact sections:\n"
    "  # <Concise Runbook Title>\n"
    "  ## Root Cause & Symptoms\n"
    "  ## Inspection Steps (read-only kubectl describe/logs/rollout history/get deployment checks)\n"
    "  ## Guaranteed Remediation Steps (numbered, single-step reversible fixes: rollout restart/undo, scale, resource limits, set env, or Redis SET/DEL; NO delete/drain/cordon/arbitrary bash)\n"
    "  ## Verify (objective healthy targets: Ready=True, 0 5xx bursts, latency < threshold, 0 OOMKills)\n"
    "  ## Escalate When (human-only boundaries such as managed DB outage, expired secrets/credentials, or cloud quota exhaustion)"
)


def _build_invent_prompt(*, inc: dict | None = None, user_prompt: str = "") -> str:
    """Build a Cloud Computing SRE synthesis prompt so Adaption Invent generates drop-in .md runbooks."""
    custom = str(user_prompt or "").strip()
    if inc:
        inc_id = str(inc.get("incident_id") or "")
        ns = str(inc.get("namespace") or "default")
        workload = str(inc.get("deployment") or inc.get("pod") or "unknown")
        branch = str(inc.get("predicted_branch") or "incident")
        rules = ", ".join(inc.get("rules") or []) or "none"
        root_cause = str(inc.get("root_cause") or "")
        diagnosis = str(inc.get("diagnosis") or "")

        parts: list[str] = []
        if custom:
            parts.append(custom)
        if not custom or (inc_id and inc_id not in custom):
            parts.append(
                f"Seed Cloud SRE incident ({inc_id}): namespace={ns}, workload={workload}, "
                f"branch={branch}, triggers={rules}. RootCause={root_cause}. Diagnosis={diagnosis}."
            )
        if "## Guaranteed Remediation Steps" not in custom:
            parts.append(_RUNBOOK_INVENT_SPEC)
        return "\n\n".join(parts)

    if not custom:
        raise ValueError("dataset_prompt or incident_id is required")
    if "## Guaranteed Remediation Steps" in custom:
        return custom
    return f"Domain focus: {custom}\n\n{_RUNBOOK_INVENT_SPEC}"


def _derive_invent_name(*, name: str = "", incident_id: str = "", dataset_prompt: str = "") -> str:
    explicit = str(name or "").strip()
    if explicit:
        return explicit[:64]
    if incident_id:
        return incident_id[:64]
    slug = re.sub(r"[^a-z0-9]+", "-", str(dataset_prompt or "").lower()).strip("-")[:36]
    return f"sre-{slug or 'cloud-runbook'}"


def invent_dataset_to_adaption(
    *,
    dataset_prompt: str = "",
    incident_id: str = "",
    name: str = "",
    rows: int = 10,
    subdomains: list[str] | None = None,
    estimate: bool = False,
) -> dict:
    """Use Adaption AI Invent (technology.cloud_computing) to generate a synthetic Cloud SRE dataset."""
    clean_inc_id = str(incident_id or "").strip()
    inc = _find_source_incident(clean_inc_id) if clean_inc_id else None
    if clean_inc_id and not inc:
        raise FileNotFoundError(f"Incident {clean_inc_id!r} not found")

    full_prompt = _build_invent_prompt(inc=inc, user_prompt=dataset_prompt)
    clean_rows = max(1, min(int(rows or 10), 100))
    clean_subdomains = [str(s).strip() for s in (subdomains or []) if str(s).strip()] or list(DEFAULT_INVENT_SUBDOMAINS)
    clean_name = _derive_invent_name(name=name, incident_id=clean_inc_id, dataset_prompt=dataset_prompt)

    client = _get_client()
    resp = client.datasets.invent(
        name=clean_name,
        subdomains=clean_subdomains,
        rows=clean_rows,
        dataset_prompt=full_prompt,
        estimate=bool(estimate),
    )
    return {
        "provider": "adaption",
        "mode": "invent",
        "dataset_id": str(getattr(resp, "id", "") or ""),
        "name": str(getattr(resp, "name", clean_name) or clean_name),
        "incident_id": clean_inc_id,
        "status": str(getattr(resp, "status", "running") or "running"),
        "rows": int(getattr(resp, "rows", None) or clean_rows),
        "domains": list(getattr(resp, "domains", None) or ["technology"]),
        "subdomains": list(getattr(resp, "subdomains", None) or clean_subdomains),
        "estimated_credits": float(getattr(resp, "estimated_credits", 0.0) or 0.0),
        "available_credits": float(getattr(resp, "available_credits", 0.0) or 0.0),
        "estimate": bool(getattr(resp, "estimate", estimate)),
    }


def ingest_incident_to_adaption(
    incident_id: str,
    converted_data: str = "",
    *,
    rows: int = 10,
    subdomain: str = "technology.cloud_computing",
) -> dict:
    """Generate an AI-invented Cloud SRE dataset (technology.cloud_computing) seeded from one clicked incident."""
    clean_id = str(incident_id or "").strip()
    if not clean_id:
        raise ValueError("incident_id is required")
    inc = _find_source_incident(clean_id)
    if not inc:
        raise FileNotFoundError(f"Incident {clean_id!r} not found")

    sub = str(subdomain or "").strip() or DEFAULT_INVENT_SUBDOMAINS[0]
    res = invent_dataset_to_adaption(
        dataset_prompt=converted_data,
        incident_id=clean_id,
        name=clean_id,
        rows=rows,
        subdomains=[sub],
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
            "ideal_response": str(rb.get("content") or rb.get("raw_markdown") or ""),
        },
    )
    return {
        **res,
        "source_incident": source_inc_id,
        "filename": rb["filename"],
        "runbook_id": rb["id"],
    }


def _iso_str(val) -> str:
    if isinstance(val, datetime):
        return val.isoformat()
    return str(val or "")


def list_adaption_datasets(limit: int = 100) -> list[dict]:
    """List ingested and invented datasets from the configured Adaption Labs workspace (Sentinel items first)."""
    client = _get_client()
    capped = max(1, min(int(limit), 100))
    rows: list[dict] = []
    for ds in itertools.islice(client.datasets.list(limit=capped), capped):
        rows.append(
            {
                "dataset_id": str(getattr(ds, "dataset_id", "") or ""),
                "name": str(getattr(ds, "name", "") or "untitled"),
                "kind": str(getattr(ds, "kind", "") or ""),
                "status": str(getattr(ds, "status", "unknown")),
                "row_count": getattr(ds, "row_count", None),
                "description": str(getattr(ds, "description", "") or ""),
                "created_at": _iso_str(getattr(ds, "created_at", "")),
                "updated_at": _iso_str(getattr(ds, "updated_at", "")),
            }
        )
    rows.sort(
        key=lambda r: (
            0 if r["name"] != "Invented dataset" else 1,
            -(datetime.fromisoformat(r["updated_at"]).timestamp() if r["updated_at"] else 0.0),
        )
    )
    return rows


def get_adaption_dataset_detail(dataset_id: str) -> dict:
    """Fetch metadata and downloadable rows (or local incident preview) for one Adaption dataset."""
    clean_id = str(dataset_id or "").strip()
    if not clean_id:
        raise ValueError("dataset_id is required")
    client = _get_client()
    ds = client.datasets.get(clean_id)
    eval_sum = getattr(ds, "evaluation_summary", None)
    err_data = getattr(ds, "error_data", None)
    ds_name = str(getattr(ds, "name", "") or "untitled")
    ds_kind = str(getattr(ds, "kind", "") or "")
    ds_status = str(getattr(ds, "status", "unknown"))

    rows: list[dict[str, str]] = []
    preview_note = ""
    try:
        resp = client.datasets.download(clean_id, file_format="csv")
        raw_bytes = resp.read() if hasattr(resp, "read") else bytes(resp)
        csv_text = raw_bytes.decode("utf-8", errors="replace")
        reader = csv.DictReader(io.StringIO(csv_text))
        rows = [dict(r) for r in itertools.islice(reader, 25)]
    except Exception as dl_exc:
        msg = str(dl_exc)
        if ds_name == "Invented dataset":
            preview_note = "Adaption workspace draft (created outside SENTINEL). Switch filter to SENTINEL to hide workspace drafts."
        elif ds_kind == "invented":
            if ds_status in ("pending", "running"):
                preview_note = "Adaption Invent AI (technology.cloud_computing) is running on Adaption servers — batch jobs usually take several minutes."
            else:
                preview_note = f"Adaption Invent dataset status is '{ds_status}'."
        elif "422" in msg or "No run has started" in msg:
            preview_note = "Uploaded to Adaption Labs (awaiting adaptation run). Click Start Adapt Run to process rows."
        else:
            preview_note = f"Row download unavailable ({msg[:110]})"

    local_preview = ""
    if not rows:
        if ds_name.startswith("inc-"):
            matched_inc = _find_source_incident(ds_name)
            if matched_inc:
                local_preview = _format_incident_as_markdown(matched_inc)
        elif ds_name.startswith("RB-"):
            try:
                rb_doc = get_runbook_file(f"{ds_name}.md")
                local_preview = str(rb_doc.get("content") or rb_doc.get("raw_markdown") or "")
            except Exception:
                pass

    return {
        "dataset_id": str(getattr(ds, "dataset_id", clean_id)),
        "name": ds_name,
        "kind": str(getattr(ds, "kind", "") or ""),
        "status": str(getattr(ds, "status", "unknown")),
        "row_count": getattr(ds, "row_count", None),
        "created_at": _iso_str(getattr(ds, "created_at", "")),
        "updated_at": _iso_str(getattr(ds, "updated_at", "")),
        "evaluation_summary": eval_sum.model_dump() if hasattr(eval_sum, "model_dump") else None,
        "error_message": getattr(err_data, "message", "") if err_data else "",
        "rows": rows,
        "local_preview": local_preview,
        "preview_note": preview_note,
    }


def start_adaption_dataset_run(dataset_id: str) -> dict:
    """Start an Adaption adaptation run on an uploaded dataset using prompt/completion mapping."""
    clean_id = str(dataset_id or "").strip()
    if not clean_id:
        raise ValueError("dataset_id is required")
    client = _get_client()
    resp = client.datasets.adapt(
        clean_id,
        column_mapping={"prompt": "prompt", "completion": "ideal_response"},
    )
    return {
        "dataset_id": clean_id,
        "run_id": str(getattr(resp, "run_id", "") or getattr(resp, "id", "")),
        "status": str(getattr(resp, "status", "running")),
    }


def _row_prompt_completion(row: dict[str, str]) -> tuple[str, str]:
    prompt_txt = str(
        row.get("enhanced_prompt") or row.get("original_prompt") or row.get("prompt") or ""
    ).strip()
    comp_txt = str(
        row.get("enhanced_completion")
        or row.get("original_completion")
        or row.get("completion")
        or row.get("ideal_response")
        or ""
    ).strip()
    return prompt_txt, comp_txt


def save_adaption_dataset_to_runbook(
    dataset_id: str,
    *,
    row_index: int | None = None,
    title: str = "",
    runbooks_dir: Path | None = None,
) -> dict:
    """Export one AI-generated row (or compiled rows) from an Adaption dataset into data/runbooks/*.md."""
    clean_id = str(dataset_id or "").strip()
    if not clean_id:
        raise ValueError("dataset_id is required")

    detail = get_adaption_dataset_detail(clean_id)
    rows = detail.get("rows") or []
    if not rows:
        status = detail.get("status", "")
        if status in ("pending", "running"):
            raise ValueError("Dataset is still generating in Adaption Labs — wait for status 'succeeded' first.")
        raise ValueError("No downloadable rows found in this dataset yet.")

    ds_name = str(detail.get("name") or clean_id[:8])
    inc = _find_source_incident(ds_name) if ds_name.startswith("inc-") else None

    if row_index is not None:
        if row_index < 0 or row_index >= len(rows):
            raise ValueError(f"row_index {row_index} out of range (dataset has {len(rows)} rows loaded)")
        selected_rows = [(row_index + 1, rows[row_index])]
        p0, c0 = _row_prompt_completion(rows[row_index])
        if not (p0 or c0):
            raise ValueError("Selected row has no prompt or completion content.")
        h1_match = re.match(r"^(?:---\s*\r?\n.*?\r?\n---\s*\r?\n)?#\s+([^\r\n]+)", c0.lstrip(), re.DOTALL)
        first_line = (h1_match.group(1) if h1_match else (p0.splitlines()[0] if p0 else ds_name)).strip()
        clean_title = str(title or "").strip() or (first_line[:68] + ("..." if len(first_line) > 68 else ""))
        md_body = c0 if (c0 and ("#" in c0 or c0.lstrip().startswith("---"))) else (
            f"## Scenario Prompt\n{p0}\n\n{c0}" if (p0 and c0) else (c0 or p0)
        )
    else:
        selected_rows = []
        sections: list[str] = []
        for idx, row in enumerate(rows[:10], start=1):
            p, c = _row_prompt_completion(row)
            if not (p or c):
                continue
            selected_rows.append((idx, row))
            sections.append(f"## Scenario {idx}\n**Prompt:** {p}\n\n{c}" if p else c)
        if not selected_rows:
            raise ValueError("Dataset rows contain no usable prompt or completion text.")
        clean_title = str(title or "").strip() or f"Cloud SRE Playbook — {ds_name}"
        md_body = "\n\n---\n\n".join(sections)

    triggers = list(inc.get("rules") or []) if inc else ["log_error_burst", "probe_high_latency"]
    branches = [inc["predicted_branch"]] if inc and inc.get("predicted_branch") else [
        "app_degraded",
        "resource_pressure",
        "container_crash",
    ]
    seed_keywords = [
        str(k)
        for k in ((inc.get("deployment"), inc.get("pod"), inc.get("namespace")) if inc else ())
        if k
    ]

    saved = save_runbook_markdown(
        title=clean_title,
        content=md_body,
        source_incident=str(inc.get("incident_id") or "") if inc else "",
        source_dataset_id=clean_id,
        triggers=triggers,
        branches=branches,
        keywords=seed_keywords,
        runbooks_dir=runbooks_dir,
    )
    return {
        **saved,
        "dataset_id": clean_id,
        "dataset_name": ds_name,
        "rows_used": len(selected_rows),
    }
