"""Adaption Labs Integration — Single-Runbook Adaptive Data Ingestion."""

from __future__ import annotations

import csv
import logging
import tempfile
from pathlib import Path

import app.config as cfg
from app.ai.runbook_loader import get_runbook_file

logger = logging.getLogger(__name__)


def _get_client():
    api_key = getattr(cfg, "ADAPTION_API_KEY", None)
    if not api_key:
        raise ValueError("ADAPTION_API_KEY is not configured in .env")
    from adaption import Adaption

    return Adaption(api_key=api_key)


def ingest_runbook_to_adaption(filename: str) -> dict:
    """Ingest a single .md runbook into Adaption Adaptive Data (1 record only)."""
    client = _get_client()
    rb = get_runbook_file(filename)

    prompt = (
        f"RunbookID={rb['id']} "
        f"Title={rb['title']} "
        f"Branches={','.join(rb.get('branches') or [])} "
        f"Triggers={','.join(rb.get('triggers') or [])} "
        f"Keywords={','.join(rb.get('keywords') or [])}"
    )
    row = {
        "runbook_id": str(rb["id"]),
        "filename": str(rb["filename"]),
        "title": str(rb["title"]),
        "prompt": prompt,
        "ideal_response": str(rb["raw_markdown"]),
    }

    with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8", newline="") as tmp:
        writer = csv.DictWriter(
            tmp,
            fieldnames=["runbook_id", "filename", "title", "prompt", "ideal_response"],
        )
        writer.writeheader()
        writer.writerow(row)
        tmp_path = Path(tmp.name)

    try:
        upload = client.datasets.upload_file(str(tmp_path), name=Path(rb["filename"]).stem)
        dataset_id = str(getattr(upload, "dataset_id", "") or getattr(upload, "id", ""))
        return {
            "provider": "adaption",
            "filename": rb["filename"],
            "runbook_id": rb["id"],
            "dataset_id": dataset_id,
            "rows": 1,
            "status": str(getattr(upload, "status", "uploaded")),
        }
    finally:
        tmp_path.unlink(missing_ok=True)
