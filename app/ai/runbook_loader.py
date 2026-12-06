"""Metadata + Grep runbook retriever reading from data/runbooks/*.md."""

from __future__ import annotations

import logging
import re
import shutil
from pathlib import Path

import yaml

import app.config as cfg
from app.ai.schemas import Runbook

logger = logging.getLogger(__name__)

_DEFAULT_RUNBOOKS_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "runbooks"
RUNBOOKS_DIR = (
    Path(cfg.RUNBOOKS_DIR).expanduser().resolve()
    if getattr(cfg, "RUNBOOKS_DIR", None)
    else _DEFAULT_RUNBOOKS_DIR
)
if RUNBOOKS_DIR != _DEFAULT_RUNBOOKS_DIR and _DEFAULT_RUNBOOKS_DIR.exists():
    RUNBOOKS_DIR.mkdir(parents=True, exist_ok=True)
    for _rb in _DEFAULT_RUNBOOKS_DIR.glob("*.md"):
        _dst = RUNBOOKS_DIR / _rb.name
        if not _dst.exists():
            shutil.copy2(_rb, _dst)
_RUNBOOKS_DIR = RUNBOOKS_DIR
_FRONTMATTER_RE = re.compile(r"^---\s*\r?\n(.*?)\r?\n---\s*\r?\n(.*)$", re.DOTALL)


def _split_frontmatter(raw_text: str) -> tuple[dict, str] | None:
    """Extract YAML frontmatter dict and markdown body if present."""
    match = _FRONTMATTER_RE.match(raw_text.lstrip())
    if not match:
        return None
    meta = yaml.safe_load(match.group(1)) or {}
    return (meta if isinstance(meta, dict) else {}), match.group(2).strip()


def _parse_runbook(path: Path) -> Runbook | None:
    raw = path.read_text(encoding="utf-8-sig")
    parsed_fm = _split_frontmatter(raw)
    if parsed_fm is None:
        logger.warning("Skipping runbook without YAML frontmatter: %s", path.name)
        return None

    meta, body = parsed_fm
    return Runbook(
        id=str(meta.get("id", path.stem)),
        title=str(meta.get("title", path.stem)),
        alert_types=[str(x) for x in meta.get("alert_types", [])],
        branches=[str(x) for x in meta.get("branches", [])],
        triggers=[str(x) for x in meta.get("triggers", [])],
        keywords=[str(x).lower() for x in meta.get("keywords", [])],
        inspect_commands=[str(x) for x in meta.get("inspect_commands", [])],
        auto_actions=[
            str(x.get("name") or x.get("action") or x) if isinstance(x, dict) else str(x)
            for x in meta.get("auto_actions", [])
        ],
        escalate_when=[str(x) for x in meta.get("escalate_when", [])],
        content=body,
    )


def load_runbooks(runbooks_dir: Path | None = None) -> list[Runbook]:
    """Load all markdown runbooks from data/runbooks/."""
    directory = runbooks_dir or _RUNBOOKS_DIR
    if not directory.exists():
        logger.warning("Runbooks directory does not exist: %s", directory)
        return []

    books: list[Runbook] = []
    for path in sorted(directory.glob("*.md")):
        parsed = _parse_runbook(path)
        if parsed is not None:
            books.append(parsed)
    return books


def _resolve_runbook_path(filename: str, runbooks_dir: Path | None = None) -> Path:
    """Resolve and validate a single .md runbook path inside the runbooks directory."""
    clean = Path(str(filename or "").strip()).name
    if not clean or not clean.lower().endswith(".md"):
        raise ValueError("A valid .md runbook filename is required")
    directory = (runbooks_dir or _RUNBOOKS_DIR).resolve()
    candidate = (directory / clean).resolve()
    if candidate.parent != directory:
        raise ValueError("Invalid runbook filename")
    if not candidate.is_file():
        raise FileNotFoundError(f"Runbook file not found: {clean}")
    return candidate


def _serialize_runbook_file(path: Path) -> dict:
    """Read raw markdown and frontmatter metadata for one .md runbook."""
    raw_markdown = path.read_text(encoding="utf-8-sig")
    parsed_fm = _split_frontmatter(raw_markdown)
    meta = parsed_fm[0] if parsed_fm else {}
    parsed = _parse_runbook(path)
    return {
        "filename": path.name,
        "id": parsed.id if parsed else path.stem,
        "title": parsed.title if parsed else path.stem,
        "source_incident": str(meta.get("source_incident") or "").strip(),
        "created_at": str(meta.get("created_at") or "").strip(),
        "branches": parsed.branches if parsed else [],
        "triggers": parsed.triggers if parsed else [],
        "keywords": parsed.keywords if parsed else [],
        "content": parsed.content if parsed else raw_markdown.strip(),
        "raw_markdown": raw_markdown,
        "bytes": path.stat().st_size,
    }


def list_runbook_files(runbooks_dir: Path | None = None, *, incident_only: bool = True) -> list[dict]:
    """List .md runbooks (defaulting to incident-converted runbooks only)."""
    directory = runbooks_dir or _RUNBOOKS_DIR
    if not directory.exists():
        return []
    items = [_serialize_runbook_file(path) for path in sorted(directory.glob("*.md")) if path.is_file()]
    if incident_only:
        items = [it for it in items if it.get("source_incident")]
    items.sort(key=lambda it: (it.get("created_at") or "", it.get("filename") or ""), reverse=True)
    return items


def get_runbook_file(filename: str, runbooks_dir: Path | None = None) -> dict:
    """Read one validated .md runbook file by filename."""
    return _serialize_runbook_file(_resolve_runbook_path(filename, runbooks_dir))


def _build_search_corpus(watcher_result: dict, snapshot: dict) -> str:
    parts: list[str] = [
        str(watcher_result.get("digest", "")),
        str(watcher_result.get("wake_reason", "")),
    ]
    for p in snapshot.get("pods", []):
        parts.append(str(p.get("name", "")))
        for c in p.get("containers", []):
            parts.append(f"{c.get('name', '')} {c.get('reason', '')} {c.get('last_reason', '')}")
    if snapshot.get("app_metrics"):
        parts.append(str(snapshot.get("app_metrics")))
    if snapshot.get("probe"):
        parts.append(str(snapshot.get("probe")))
    for ev in snapshot.get("events", []):
        parts.append(f"{ev.get('reason', '')} {ev.get('message', '')}")
    for log in snapshot.get("logs", []):
        parts.extend(log.get("lines", []))
    return "\n".join(parts).lower()


def fetch_runbooks(
    watcher_result: dict,
    snapshot: dict,
    top_k: int = 2,
    runbooks_dir: Path | None = None,
) -> list[Runbook]:
    """Fetch top-k relevant runbooks using Metadata + Grep/Keyword matching."""
    books = load_runbooks(runbooks_dir)
    if not books:
        return []

    fired_rules = {str(t.get("rule", "")) for t in watcher_result.get("triggers", [])}
    fired_branches = {str(t.get("branch", "")) for t in watcher_result.get("triggers", [])}
    primary_branch = str(watcher_result.get("predicted_branch", ""))
    alert_type = str(watcher_result.get("alert_type", ""))
    corpus = _build_search_corpus(watcher_result, snapshot)

    scored: list[Runbook] = []
    for rb in books:
        score = 0
        matched_on: list[str] = []

        # 1. Exact metadata match on fired watcher rules
        for rule in sorted(fired_rules & set(rb.triggers)):
            score += 10
            matched_on.append(f"trigger:{rule}")

        # 2. Metadata match on branch
        if primary_branch and primary_branch in rb.branches:
            score += 5
            matched_on.append(f"branch:{primary_branch}")
        elif fired_branches & set(rb.branches):
            score += 3
            matched_on.append(f"branch:{next(iter(fired_branches & set(rb.branches)))}")

        # 3. Metadata match on alert_type (precaution vs incident)
        if alert_type and alert_type in rb.alert_types:
            score += 2
            matched_on.append(f"alert_type:{alert_type}")

        # 4. Grep / keyword match against logs, events, pods, and digest
        for kw in rb.keywords:
            if re.search(r"\b" + re.escape(kw) + r"\b", corpus) or kw in corpus:
                score += 6
                matched_on.append(f"grep:{kw}")

        # 5. Penalize runbooks written specifically for a different workload (e.g. shop-service vs api-service)
        pod_names_str = " ".join(str(p.get("name", "")).lower() for p in snapshot.get("pods", []))
        if "api-service" in pod_names_str and ("shop-service" in rb.keywords or "chaos-lab v2" in rb.title.lower()) and "api-service" not in rb.keywords:
            score -= 10
        elif "shop-service" in pod_names_str and "api-service" in rb.keywords and "shop-service" not in rb.keywords:
            score -= 10

        if score > 0:
            scored.append(
                Runbook(
                    id=rb.id,
                    title=rb.title,
                    alert_types=rb.alert_types,
                    branches=rb.branches,
                    triggers=rb.triggers,
                    keywords=rb.keywords,
                    inspect_commands=rb.inspect_commands,
                    auto_actions=rb.auto_actions,
                    escalate_when=rb.escalate_when,
                    content=rb.content,
                    score=score,
                    matched_on=matched_on,
                )
            )

    scored.sort(key=lambda r: r.score, reverse=True)
    return scored[:top_k]
