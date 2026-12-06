"""Metadata + Grep runbook retriever reading from data/runbooks/*.md."""

from __future__ import annotations

import logging
import re
from pathlib import Path

import yaml

from app.ai.schemas import Runbook

logger = logging.getLogger(__name__)

RUNBOOKS_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "runbooks"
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
        "source_dataset_id": str(meta.get("source_dataset_id") or "").strip(),
        "created_at": str(meta.get("created_at") or "").strip(),
        "branches": parsed.branches if parsed else [],
        "triggers": parsed.triggers if parsed else [],
        "keywords": parsed.keywords if parsed else [],
        "content": parsed.content if parsed else raw_markdown.strip(),
        "raw_markdown": raw_markdown,
        "bytes": path.stat().st_size,
    }


def list_runbook_files(runbooks_dir: Path | None = None, *, incident_only: bool = True) -> list[dict]:
    """List .md runbooks (defaulting to incident/Adaption-generated runbooks)."""
    directory = runbooks_dir or _RUNBOOKS_DIR
    if not directory.exists():
        return []
    items = [_serialize_runbook_file(path) for path in sorted(directory.glob("*.md")) if path.is_file()]
    if incident_only:
        items = [it for it in items if it.get("source_incident") or it.get("source_dataset_id")]
    items.sort(key=lambda it: (it.get("created_at") or "", it.get("filename") or ""), reverse=True)
    return items


def get_runbook_file(filename: str, runbooks_dir: Path | None = None) -> dict:
    """Read one validated .md runbook file by filename."""
    return _serialize_runbook_file(_resolve_runbook_path(filename, runbooks_dir))


_SRE_KEYWORD_PATTERNS: tuple[tuple[str, str], ...] = (
    ("503", r"\b503\b"),
    ("502", r"\b502\b"),
    ("500", r"\b500\b"),
    ("504", r"\b504\b"),
    ("429", r"\b429\b"),
    ("connection refused", r"connection\s+refused"),
    ("timeout", r"timed?\s*out|timeout"),
    ("oomkilled", r"oom\s*killed|exit\s+code\s+137"),
    ("crashloopbackoff", r"crashloopbackoff"),
    ("backoff", r"back-?off"),
    ("api-service", r"api-service"),
    ("loadgen", r"loadgen"),
    ("db_pool", r"db[_ ]?pool|connection\s+pool"),
    ("cpu", r"\bcpu\b|throttl"),
    ("memory", r"\bmemory\b|\brss\b"),
    ("latency", r"latency|slow"),
    ("probe", r"liveness|readiness|probe"),
    ("rollout", r"rollout|deployment|replica"),
    ("autoscaling", r"autoscal|\bhpa\b"),
    ("dns", r"\bdns\b|coredns"),
)


def extract_sre_keywords(text: str, extra: list[str] | None = None, *, limit: int = 12) -> list[str]:
    """Extract lowercase Kubernetes/Cloud SRE matching keywords from runbook text."""
    seen: list[str] = []
    for raw in extra or []:
        tok = str(raw or "").strip().lower()
        if tok and tok not in seen:
            seen.append(tok)
    lowered = str(text or "").lower()
    for label, pattern in _SRE_KEYWORD_PATTERNS:
        if len(seen) >= limit:
            break
        if label not in seen and re.search(pattern, lowered):
            seen.append(label)
    return seen[:limit]


def save_runbook_markdown(
    *,
    title: str,
    content: str,
    source_incident: str = "",
    source_dataset_id: str = "",
    triggers: list[str] | None = None,
    branches: list[str] | None = None,
    keywords: list[str] | None = None,
    auto_actions: list[str] | None = None,
    escalate_when: list[str] | None = None,
    runbooks_dir: Path | None = None,
) -> dict:
    """Persist a structured Markdown runbook with YAML frontmatter into data/runbooks/."""
    from datetime import datetime, timezone

    clean_title = str(title or "").strip()
    clean_content = str(content or "").strip()
    if not clean_title or not clean_content:
        raise ValueError("title and content are required")

    rb_dir = runbooks_dir or _RUNBOOKS_DIR
    rb_dir.mkdir(parents=True, exist_ok=True)
    max_num = 11
    for p in rb_dir.glob("RB-*.md"):
        m = re.match(r"^RB-(\d+)", p.name, re.IGNORECASE)
        if m:
            max_num = max(max_num, int(m.group(1)))
    rb_id = f"RB-{max_num + 1:03d}"
    slug = re.sub(r"[^a-z0-9]+", "-", clean_title.lower()).strip("-")[:48] or "custom-runbook"
    filename = f"{rb_id}-{slug}.md"

    frontmatter: dict[str, object] = {
        "id": rb_id,
        "title": clean_title,
    }
    if str(source_incident or "").strip():
        frontmatter["source_incident"] = str(source_incident).strip()
    if str(source_dataset_id or "").strip():
        frontmatter["source_dataset_id"] = str(source_dataset_id).strip()
    frontmatter["created_at"] = datetime.now(timezone.utc).isoformat()

    clean_triggers = [str(t).strip() for t in (triggers or []) if str(t).strip()] or ["log_error_burst"]
    clean_branches = [str(b).strip() for b in (branches or []) if str(b).strip()] or [
        "app_degraded",
        "container_crash",
        "resource_pressure",
    ]
    clean_keywords = extract_sre_keywords(f"{clean_title}\n{clean_content}", keywords)
    clean_actions = [str(a).strip() for a in (auto_actions or []) if str(a).strip()] or ["kubectl_command"]
    clean_escalate = [str(e).strip() for e in (escalate_when or []) if str(e).strip()] or [
        "Cause persists after applying documented remediation"
    ]

    frontmatter.update(
        {
            "alert_types": ["incident", "precaution"],
            "branches": clean_branches,
            "triggers": clean_triggers,
            "keywords": clean_keywords,
            "auto_actions": clean_actions,
            "escalate_when": clean_escalate,
        }
    )
    md_text = f"---\n{yaml.safe_dump(frontmatter, sort_keys=False).strip()}\n---\n\n# {rb_id}: {clean_title}\n\n{clean_content}\n"
    out_path = rb_dir / filename
    out_path.write_text(md_text, encoding="utf-8")
    return {
        "runbook_id": rb_id,
        "filename": filename,
        "path": str(out_path),
        "title": clean_title,
        "keywords": clean_keywords,
        "triggers": clean_triggers,
    }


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
