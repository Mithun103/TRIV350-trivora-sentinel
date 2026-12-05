"""Metadata + Grep runbook retriever reading from data/runbooks/*.md."""

from __future__ import annotations

import logging
import re
from pathlib import Path

import yaml

from app.ai.schemas import Runbook

logger = logging.getLogger(__name__)

_RUNBOOKS_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "runbooks"
_FRONTMATTER_RE = re.compile(r"^---\s*\r?\n(.*?)\r?\n---\s*\r?\n(.*)$", re.DOTALL)


def _parse_runbook(path: Path) -> Runbook | None:
    raw = path.read_text(encoding="utf-8-sig").lstrip()
    match = _FRONTMATTER_RE.match(raw)
    if not match:
        logger.warning("Skipping runbook without YAML frontmatter: %s", path.name)
        return None

    meta = yaml.safe_load(match.group(1)) or {}
    body = match.group(2).strip()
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
