"""Metadata + Grep runbook retriever & store (MongoDB + data/runbooks/*.md)."""

from __future__ import annotations

import logging
import re
import threading
from pathlib import Path

import yaml

from app.ai.schemas import Runbook
from app.core.db import get_runbooks_collection

logger = logging.getLogger(__name__)

RUNBOOKS_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "runbooks"
_RUNBOOKS_DIR = RUNBOOKS_DIR
_FRONTMATTER_RE = re.compile(r"^---\s*\r?\n(.*?)\r?\n---\s*\r?\n(.*)$", re.DOTALL)
_rb_lock = threading.Lock()


def _get_mongo_collection():
    """Indirection point (easy to patch cleanly in isolated unit tests)."""
    return get_runbooks_collection()


def _active_mongo_collection(runbooks_dir: Path | None = None):
    if runbooks_dir is not None:
        return None
    return _get_mongo_collection()


def _split_frontmatter(raw_text: str) -> tuple[dict, str] | None:
    """Extract YAML frontmatter dict and markdown body if present."""
    match = _FRONTMATTER_RE.match(raw_text.lstrip())
    if not match:
        return None
    meta = yaml.safe_load(match.group(1)) or {}
    return (meta if isinstance(meta, dict) else {}), match.group(2).strip()


def _parse_runbook_text(raw: str, *, fallback_id: str, doc_meta: dict | None = None) -> Runbook | None:
    parsed_fm = _split_frontmatter(raw)
    if parsed_fm is None:
        if not doc_meta:
            return None
        meta, body = doc_meta, str(raw or "").strip()
    else:
        meta, body = parsed_fm

    return Runbook(
        id=str(meta.get("id") or meta.get("runbook_id") or fallback_id),
        title=str(meta.get("title") or fallback_id),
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


def _parse_runbook(path: Path) -> Runbook | None:
    raw = path.read_text(encoding="utf-8-sig")
    parsed = _parse_runbook_text(raw, fallback_id=path.stem)
    if parsed is None:
        logger.warning("Skipping runbook without YAML frontmatter: %s", path.name)
    return parsed


def load_runbooks(runbooks_dir: Path | None = None) -> list[Runbook]:
    """Load all markdown runbooks from data/runbooks/ merged with persistent MongoDB runbooks."""
    by_id: dict[str, Runbook] = {}
    directory = runbooks_dir or _RUNBOOKS_DIR
    if directory.exists():
        for path in sorted(directory.glob("*.md")):
            parsed = _parse_runbook(path)
            if parsed is not None:
                by_id[parsed.id] = parsed
    else:
        logger.warning("Runbooks directory does not exist: %s", directory)

    col = _active_mongo_collection(runbooks_dir)
    if col is not None:
        try:
            for doc in col.find({}, {"_id": 0}):
                parsed = _runbook_from_doc(doc)
                if parsed is not None:
                    by_id[parsed.id] = parsed
        except Exception as exc:
            logger.warning("MongoDB runbooks read failed (using disk only): %s", exc)

    return sorted(by_id.values(), key=lambda rb: rb.id)


def _runbook_from_doc(doc: dict) -> Runbook | None:
    """Build a Runbook from a structured MongoDB document (content + metadata)."""
    rb_id = str(doc.get("runbook_id") or doc.get("id") or "").strip()
    content = str(doc.get("content") or "").strip()
    if content and rb_id:
        return Runbook(
            id=rb_id,
            title=str(doc.get("title") or rb_id),
            alert_types=[str(x) for x in doc.get("alert_types", [])],
            branches=[str(x) for x in doc.get("branches", [])],
            triggers=[str(x) for x in doc.get("triggers", [])],
            keywords=[str(x).lower() for x in doc.get("keywords", [])],
            inspect_commands=[str(x) for x in doc.get("inspect_commands", [])],
            auto_actions=[str(x) for x in doc.get("auto_actions", [])],
            escalate_when=[str(x) for x in doc.get("escalate_when", [])],
            content=content,
        )
    raw_md = str(doc.get("raw_markdown") or "")
    fallback_id = rb_id or Path(str(doc.get("filename") or "RB-custom")).stem
    return _parse_runbook_text(raw_md, fallback_id=fallback_id, doc_meta=doc)


def _render_markdown(
    *,
    rb_id: str,
    title: str,
    source_incident: str = "",
    source_dataset_id: str = "",
    created_at: str = "",
    alert_types: list[str] | None = None,
    branches: list[str] | None = None,
    triggers: list[str] | None = None,
    keywords: list[str] | None = None,
    inspect_commands: list[str] | None = None,
    auto_actions: list[str] | None = None,
    escalate_when: list[str] | None = None,
    content: str = "",
) -> str:
    fm: dict[str, object] = {"id": rb_id, "title": title}
    if source_incident:
        fm["source_incident"] = source_incident
    if source_dataset_id:
        fm["source_dataset_id"] = source_dataset_id
    if created_at:
        fm["created_at"] = created_at
    fm.update(
        {
            "alert_types": alert_types or ["incident", "precaution"],
            "branches": branches or [],
            "triggers": triggers or [],
            "keywords": keywords or [],
            **({"inspect_commands": inspect_commands} if inspect_commands else {}),
            "auto_actions": auto_actions or ["kubectl_command"],
            "escalate_when": escalate_when or [],
        }
    )
    return f"---\n{yaml.safe_dump(fm, sort_keys=False).strip()}\n---\n\n# {rb_id}: {title}\n\n{content.strip()}\n"


def _serialize_mongo_doc(doc: dict, *, storage: str = "mongodb") -> dict:
    rb_id = str(doc.get("runbook_id") or doc.get("id") or "").strip()
    filename = str(doc.get("filename") or f"{rb_id or 'RB-custom'}.md").strip()
    title = str(doc.get("title") or rb_id or Path(filename).stem)
    content = str(doc.get("content") or "").strip()
    if not content and doc.get("raw_markdown"):
        return _serialize_runbook_text(str(doc["raw_markdown"]), filename=filename, doc_meta=doc, storage=storage)
    rendered = _render_markdown(
        rb_id=rb_id,
        title=title,
        source_incident=str(doc.get("source_incident") or "").strip(),
        source_dataset_id=str(doc.get("source_dataset_id") or "").strip(),
        created_at=str(doc.get("created_at") or "").strip(),
        alert_types=[str(x) for x in doc.get("alert_types", [])],
        branches=[str(x) for x in doc.get("branches", [])],
        triggers=[str(x) for x in doc.get("triggers", [])],
        keywords=[str(x).lower() for x in doc.get("keywords", [])],
        inspect_commands=[str(x) for x in doc.get("inspect_commands", [])],
        auto_actions=[str(x) for x in doc.get("auto_actions", [])],
        escalate_when=[str(x) for x in doc.get("escalate_when", [])],
        content=content,
    )
    return {
        "filename": filename,
        "id": rb_id,
        "title": title,
        "source_incident": str(doc.get("source_incident") or "").strip(),
        "source_dataset_id": str(doc.get("source_dataset_id") or "").strip(),
        "created_at": str(doc.get("created_at") or "").strip(),
        "branches": [str(x) for x in doc.get("branches", [])],
        "triggers": [str(x) for x in doc.get("triggers", [])],
        "keywords": [str(x).lower() for x in doc.get("keywords", [])],
        "content": content,
        "raw_markdown": rendered,
        "bytes": len(rendered.encode("utf-8")),
        "storage": storage,
    }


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


def _serialize_runbook_text(
    raw_markdown: str,
    *,
    filename: str,
    byte_size: int | None = None,
    doc_meta: dict | None = None,
    storage: str = "disk",
) -> dict:
    parsed_fm = _split_frontmatter(raw_markdown)
    meta = parsed_fm[0] if parsed_fm else (doc_meta or {})
    stem = Path(filename).stem
    parsed = _parse_runbook_text(raw_markdown, fallback_id=stem, doc_meta=meta)
    return {
        "filename": filename,
        "id": parsed.id if parsed else stem,
        "title": parsed.title if parsed else stem,
        "source_incident": str(meta.get("source_incident") or (doc_meta or {}).get("source_incident") or "").strip(),
        "source_dataset_id": str(meta.get("source_dataset_id") or (doc_meta or {}).get("source_dataset_id") or "").strip(),
        "created_at": str(meta.get("created_at") or (doc_meta or {}).get("created_at") or "").strip(),
        "branches": parsed.branches if parsed else [],
        "triggers": parsed.triggers if parsed else [],
        "keywords": parsed.keywords if parsed else [],
        "content": parsed.content if parsed else raw_markdown.strip(),
        "raw_markdown": raw_markdown,
        "bytes": int(byte_size if byte_size is not None else len(raw_markdown.encode("utf-8"))),
        "storage": storage,
    }


def _serialize_runbook_file(path: Path) -> dict:
    """Read raw markdown and frontmatter metadata for one .md runbook."""
    raw_markdown = path.read_text(encoding="utf-8-sig")
    return _serialize_runbook_text(raw_markdown, filename=path.name, byte_size=path.stat().st_size, storage="disk")


def list_runbook_files(runbooks_dir: Path | None = None, *, incident_only: bool = True) -> list[dict]:
    """List .md runbooks across data/runbooks/ and persistent MongoDB storage."""
    by_filename: dict[str, dict] = {}
    directory = runbooks_dir or _RUNBOOKS_DIR
    if directory.exists():
        for path in sorted(directory.glob("*.md")):
            if path.is_file():
                item = _serialize_runbook_file(path)
                by_filename[item["filename"]] = item

    col = _active_mongo_collection(runbooks_dir)
    if col is not None:
        try:
            for doc in col.find({}, {"_id": 0}):
                item = _serialize_mongo_doc(doc, storage="mongodb")
                if item["filename"]:
                    by_filename[item["filename"]] = item
        except Exception as exc:
            logger.warning("MongoDB runbook listing failed: %s", exc)

    items = list(by_filename.values())
    if incident_only:
        items = [it for it in items if it.get("source_incident") or it.get("source_dataset_id")]
    items.sort(key=lambda it: (it.get("created_at") or "", it.get("filename") or ""), reverse=True)
    return items


def get_runbook_file(filename: str, runbooks_dir: Path | None = None) -> dict:
    """Read one validated .md runbook from MongoDB or disk fallback."""
    clean = Path(str(filename or "").strip()).name
    if not clean or not clean.lower().endswith(".md"):
        raise ValueError("A valid .md runbook filename is required")
    col = _active_mongo_collection(runbooks_dir)
    if col is not None:
        doc = col.find_one({"filename": clean}, {"_id": 0})
        if doc:
            return _serialize_mongo_doc(doc, storage="mongodb")
    return _serialize_runbook_file(_resolve_runbook_path(clean, runbooks_dir))


def _mongo_doc_from_parts(
    *,
    rb_id: str,
    filename: str,
    title: str,
    source_incident: str,
    source_dataset_id: str,
    created_at: str,
    alert_types: list[str],
    branches: list[str],
    triggers: list[str],
    keywords: list[str],
    inspect_commands: list[str],
    auto_actions: list[str],
    escalate_when: list[str],
    content: str,
) -> dict:
    return {
        "runbook_id": rb_id,
        "id": rb_id,
        "filename": filename,
        "title": title,
        "source_incident": source_incident,
        "source_dataset_id": source_dataset_id,
        "created_at": created_at,
        "alert_types": alert_types,
        "branches": branches,
        "triggers": triggers,
        "keywords": keywords,
        "inspect_commands": inspect_commands,
        "auto_actions": auto_actions,
        "escalate_when": escalate_when,
        "content": content,
    }


def migrate_runbooks_to_mongodb(runbooks_dir: Path | None = None) -> dict:
    """Upsert all local data/runbooks/*.md files into persistent MongoDB storage."""
    col = get_runbooks_collection(force_retry=True)
    if col is None:
        raise RuntimeError("MongoDB is unreachable; cannot migrate runbooks.")

    directory = runbooks_dir or _RUNBOOKS_DIR
    if not directory.exists():
        return {"migrated": 0, "runbook_ids": []}

    migrated_ids: list[str] = []
    for path in sorted(directory.glob("*.md")):
        if not path.is_file():
            continue
        raw_md = path.read_text(encoding="utf-8-sig")
        parsed_fm = _split_frontmatter(raw_md)
        if parsed_fm is None:
            continue
        meta, body = parsed_fm
        parsed = _parse_runbook_text(raw_md, fallback_id=path.stem)
        if parsed is None:
            continue
        doc = _mongo_doc_from_parts(
            rb_id=parsed.id,
            filename=path.name,
            title=parsed.title,
            source_incident=str(meta.get("source_incident") or "").strip(),
            source_dataset_id=str(meta.get("source_dataset_id") or "").strip(),
            created_at=str(meta.get("created_at") or "").strip(),
            alert_types=parsed.alert_types,
            branches=parsed.branches,
            triggers=parsed.triggers,
            keywords=parsed.keywords,
            inspect_commands=parsed.inspect_commands,
            auto_actions=parsed.auto_actions,
            escalate_when=parsed.escalate_when,
            content=body,
        )
        col.replace_one({"runbook_id": parsed.id}, doc, upsert=True)
        migrated_ids.append(parsed.id)
    return {"migrated": len(migrated_ids), "runbook_ids": migrated_ids}


def save_runbook_markdown(
    *,
    title: str,
    content: str,
    source_incident: str = "",
    source_dataset_id: str = "",
    triggers: list[str] | None = None,
    branches: list[str] | None = None,
    keywords: list[str] | None = None,
    inspect_commands: list[str] | None = None,
    auto_actions: list[str] | None = None,
    escalate_when: list[str] | None = None,
    runbooks_dir: Path | None = None,
) -> dict:
    """Persist a structured Markdown runbook to MongoDB (primary) or data/runbooks/ (offline fallback)."""
    from datetime import datetime, timezone

    clean_title = str(title or "").strip()
    raw_content = str(content or "").strip()
    if not clean_title or not raw_content:
        raise ValueError("title and content are required")

    embedded = _split_frontmatter(raw_content)
    embedded_meta = embedded[0] if embedded else {}
    clean_content = embedded[1] if embedded else raw_content
    if embedded_meta.get("title") and not str(title or "").strip():
        clean_title = str(embedded_meta["title"]).strip()

    # Avoid duplicate H1 when AI-generated Markdown already starts with `# Title`.
    lines = clean_content.splitlines()
    if lines and lines[0].startswith("# "):
        clean_content = "\n".join(lines[1:]).lstrip()

    clean_src_inc = str(source_incident or "").strip()
    clean_src_ds = str(source_dataset_id or "").strip()
    created_iso = datetime.now(timezone.utc).isoformat()
    clean_triggers = [str(t).strip() for t in (triggers or embedded_meta.get("triggers") or []) if str(t).strip()] or ["log_error_burst"]
    clean_branches = [str(b).strip() for b in (branches or embedded_meta.get("branches") or []) if str(b).strip()] or [
        "app_degraded",
        "container_crash",
        "resource_pressure",
    ]
    clean_keywords = list(dict.fromkeys(str(k).strip().lower() for k in (keywords or embedded_meta.get("keywords") or []) if str(k).strip()))
    clean_inspect = [str(c).strip() for c in (inspect_commands or embedded_meta.get("inspect_commands") or []) if str(c).strip()]
    clean_actions = [str(a).strip() for a in (auto_actions or embedded_meta.get("auto_actions") or []) if str(a).strip()] or ["kubectl_command"]
    clean_escalate = [str(e).strip() for e in (escalate_when or embedded_meta.get("escalate_when") or []) if str(e).strip()] or [
        "Cause persists after applying documented remediation"
    ]

    rb_dir = runbooks_dir or _RUNBOOKS_DIR
    slug = re.sub(r"[^a-z0-9]+", "-", clean_title.lower()).strip("-")[:48] or "custom-runbook"

    with _rb_lock:
        max_num = 11
        if rb_dir.exists():
            for p in rb_dir.glob("RB-*.md"):
                m = re.match(r"^RB-(\d+)", p.name, re.IGNORECASE)
                if m:
                    max_num = max(max_num, int(m.group(1)))

        col = _active_mongo_collection(runbooks_dir)
        if col is not None:
            try:
                for doc in col.find({}, {"_id": 0, "runbook_id": 1}):
                    m = re.match(r"^RB-(\d+)", str(doc.get("runbook_id") or ""), re.IGNORECASE)
                    if m:
                        max_num = max(max_num, int(m.group(1)))
            except Exception as exc:
                logger.warning("MongoDB runbook id lookup failed: %s", exc)

        rb_id = f"RB-{max_num + 1:03d}"
        filename = f"{rb_id}-{slug}.md"

        md_text = _render_markdown(
            rb_id=rb_id,
            title=clean_title,
            source_incident=clean_src_inc,
            source_dataset_id=clean_src_ds,
            created_at=created_iso,
            alert_types=["incident", "precaution"],
            branches=clean_branches,
            triggers=clean_triggers,
            keywords=clean_keywords,
            inspect_commands=clean_inspect,
            auto_actions=clean_actions,
            escalate_when=clean_escalate,
            content=clean_content,
        )

        out_path_str = ""
        storage = ""
        if col is not None:
            try:
                mongo_doc = _mongo_doc_from_parts(
                    rb_id=rb_id,
                    filename=filename,
                    title=clean_title,
                    source_incident=clean_src_inc,
                    source_dataset_id=clean_src_ds,
                    created_at=created_iso,
                    alert_types=["incident", "precaution"],
                    branches=clean_branches,
                    triggers=clean_triggers,
                    keywords=clean_keywords,
                    inspect_commands=clean_inspect,
                    auto_actions=clean_actions,
                    escalate_when=clean_escalate,
                    content=clean_content,
                )
                col.replace_one({"runbook_id": rb_id}, mongo_doc, upsert=True)
                storage = "mongodb"
            except Exception as exc:
                logger.warning("MongoDB runbook save failed (falling back to disk for %s): %s", filename, exc)

        if not storage:
            rb_dir.mkdir(parents=True, exist_ok=True)
            out_path = rb_dir / filename
            out_path.write_text(md_text, encoding="utf-8")
            out_path_str = str(out_path)
            storage = "disk"

    return {
        "runbook_id": rb_id,
        "filename": filename,
        "path": out_path_str,
        "title": clean_title,
        "keywords": clean_keywords,
        "triggers": clean_triggers,
        "storage": storage,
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
        if not rb.keywords:
            hay = f"{rb.title}\n{rb.content}".lower()
            corpus_terms = {
                tok
                for tok in re.findall(r"[a-z0-9][a-z0-9._-]{2,}", corpus)
                if tok not in {"error", "warning", "failed", "status", "default", "namespace", "kubectl"}
            }
            content_hits = 0
            for term in sorted(corpus_terms):
                if term in hay:
                    score += 2
                    content_hits += 1
                    matched_on.append(f"content:{term}")
                    if content_hits >= 5:
                        break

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
