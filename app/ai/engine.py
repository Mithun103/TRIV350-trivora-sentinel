"""Central AI SRE Engine — Fast 1-2 iteration LangGraph Observe -> Act -> Verify loop.

Architecture:
  START -> observe_think (AI runs as many read-only kubectl_inspect / specialized tools as needed)
        -> policy_act (Policy Gate blocks ONLY dangerous cmds; executes safe actions continuously)
        -> verify_observe (Code waits for rollout/settle, checks ALL workload pods + logs + probe)
        -> recovered? END ("resolved"/"mitigated") : loop once to Iter 2 -> else END ("unresolved")
"""

from __future__ import annotations

import json
import logging
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from typing import Any, TypedDict

import requests
from kubernetes import client as k8s
from langgraph.graph import END, START, StateGraph

import app.config as cfg
from app.ai.bedrock_client import BedrockConfigError, build_bedrock_client, converse, converse_stream
from app.ai.inspect_tools import BEDROCK_TOOL_CONFIG, execute_inspect_tool, sanitize_untrusted_text
from app.ai.prompts import build_system_prompt, build_turn_user_prompt
from app.ai.remediator import execute_recommended_actions, is_workload_in_transition
from app.ai.runbook_loader import fetch_runbooks
from app.ai.schemas import AIAnalysisResult, Runbook
from app.services.eks_service import open_k8s_session
from app.watcher import should_wake, split_snapshot_by_pod
from app.watcher.parsers import summarize_distinct_log_patterns

logger = logging.getLogger(__name__)

_DEFAULT_CONVERSE = converse
_MAX_TOOL_TURNS = 3
_ROLLOUT_ACTIONS = {"scale_deployment", "rollout_restart", "rollout_undo", "patch_memory_limit"}
_HISTORICAL_ONLY_RULES = {"container_high_restarts", "container_restart_precaution"}
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)
_THINKING_RE = re.compile(r"<thinking>(.*?)</thinking>", re.DOTALL | re.IGNORECASE)
_LOG_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2}))\s+(.*)$")


class SRELoopState(TypedDict, total=False):
    snapshot: dict
    watcher_result: dict
    runbooks: list[Runbook]
    runbooks_summary: list[dict]
    memory: dict
    memory_summary: dict
    iteration: int
    max_iterations: int
    extended_once: bool
    start_monotonic: float
    ledger: dict
    inspect_records: list[dict]
    actions_history: list[dict]
    last_actions: list[dict]
    last_action_finished_iso: str
    observe_started_iso: str
    close_verify_requested: bool
    verify_summary: str
    proposal: dict
    route_target: str
    recovery_status: str
    close_status: str
    thought_trace: list[dict]


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso_utc(raw: Any) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
    except ValueError:
        return None


def _extract_text(message: dict) -> str:
    return "\n".join(b["text"] for b in message.get("content", []) if "text" in b).strip()


def _messages_have_tool_blocks(messages: list[dict]) -> bool:
    return any(
        isinstance(b, dict) and ("toolUse" in b or "toolResult" in b)
        for m in messages
        for b in (m.get("content") or [])
    )


def _append_user_text(messages: list[dict], text: str) -> None:
    if messages and messages[-1].get("role") == "user":
        content = list(messages[-1].get("content") or [])
        content.append({"text": text})
        messages[-1]["content"] = content
    else:
        messages.append({"role": "user", "content": [{"text": text}]})


def _extract_tool_uses(message: dict) -> list[dict]:
    return [b["toolUse"] for b in message.get("content", []) if "toolUse" in b]


def _extract_thinking(raw_text: str) -> str:
    m = _THINKING_RE.search(raw_text or "")
    if m:
        return m.group(1).strip()
    return _THINKING_RE.sub("", (raw_text or "").split("{", 1)[0]).strip()[:400]


def _parse_json_response(raw_text: str) -> dict:
    cleaned = _THINKING_RE.sub("", raw_text or "").strip()
    decoder = json.JSONDecoder()
    for fence in _JSON_FENCE_RE.finditer(cleaned):
        try:
            obj, _ = decoder.raw_decode(fence.group(1).strip())
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    for idx, ch in enumerate(cleaned):
        if ch == "{":
            try:
                obj, _ = decoder.raw_decode(cleaned, idx)
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError:
                continue
    raise json.JSONDecodeError("No valid JSON object found in model output", cleaned, 0)


def _normalize_actions(raw_actions: list | None) -> list[dict]:
    normalized: list[dict] = []
    for a in (raw_actions or []):
        if isinstance(a, dict):
            normalized.append(
                {
                    "action": a.get("action") or a.get("tool_or_action") or "",
                    "args": a.get("args") or {},
                    "kubectl_command": a.get("kubectl_command", ""),
                    "target": a.get("target", ""),
                    "risk_level": a.get("risk_level", "medium"),
                    "action_class": a.get("action_class", "mitigation"),
                    "undo": a.get("undo", ""),
                    "reason": a.get("reason", a.get("why", "")),
                    "executed": bool(a.get("executed", False)),
                }
            )
        elif isinstance(a, str) and a.strip():
            normalized.append(
                {
                    "action": a.strip(),
                    "args": {},
                    "kubectl_command": "",
                    "target": "",
                    "risk_level": "medium",
                    "action_class": "mitigation",
                    "undo": "",
                    "reason": a.strip(),
                    "executed": False,
                }
            )
    return normalized


def _normalize_escalation(raw_esc) -> dict:
    if isinstance(raw_esc, dict):
        steps = raw_esc.get("suggested_steps")
        return {
            "needed": bool(raw_esc.get("needed", False)),
            "priority": str(raw_esc.get("priority") or "none"),
            "summary": str(raw_esc.get("summary") or ""),
            "reason": str(raw_esc.get("reason") or ""),
            "suggested_steps": list(steps) if isinstance(steps, list) else [],
        }
    if isinstance(raw_esc, str):
        text = raw_esc.strip()
        if text.lower() in {"", "none", "false", "no", "null", "n/a"}:
            return {"needed": False, "priority": "none", "summary": "", "reason": "", "suggested_steps": []}
        return {"needed": True, "priority": "P2", "summary": text[:120], "reason": text, "suggested_steps": []}
    return {"needed": False, "priority": "none", "summary": "", "reason": "", "suggested_steps": []}


def _normalize_proposal(raw: dict) -> dict:
    """Normalize both new compact JSON and legacy single-action/turn schemas."""
    # Support legacy `recommended_actions` or turn `next`
    raw_acts = raw.get("actions")
    if raw_acts is None:
        raw_acts = raw.get("recommended_actions")
    if raw_acts is None and isinstance(raw.get("next"), dict) and raw["next"].get("type") == "act":
        n = raw["next"]
        raw_acts = [
            {
                "action": n.get("tool_or_action") or "",
                "args": n.get("args") or {},
                "kubectl_command": n.get("kubectl_command") or "",
                "target": n.get("target") or "",
                "risk_level": n.get("risk_level") or "medium",
                "action_class": n.get("action_class") or "mitigation",
                "undo": n.get("undo") or "",
                "reason": n.get("why") or "",
            }
        ]
    dec = str(raw.get("decision") or "").strip().lower()
    if not dec and isinstance(raw.get("next"), dict):
        nt = str(raw["next"].get("type") or "").strip().lower()
        dec = "act" if nt == "act" else ("close" if nt == "close" else "escalate")
    if raw_acts and dec != "close":
        # Treat any concrete action list (act, recommend_action, mitigate, fix, etc.) as an executable ACT turn
        dec = "act"
    elif dec not in {"act", "close", "escalate"}:
        dec = "escalate"

    return {
        "facts": list(raw.get("facts") or []),
        "hypotheses": list(raw.get("hypotheses") or []),
        "root_cause": str(raw.get("root_cause") or raw.get("summary_for_human") or ""),
        "diagnosis": str(raw.get("diagnosis") or raw.get("summary_for_human") or ""),
        "confidence": float(raw.get("confidence", 0.0) or 0.0),
        "decision": dec,
        "close_status": str(raw.get("close_status") or (raw.get("next") or {}).get("close_status") or "resolved").lower(),
        "actions": _normalize_actions(raw_acts),
        "summary_for_human": str(raw.get("summary_for_human") or raw.get("diagnosis") or ""),
    }


def _call_llm(
    client: Any,
    messages: list[dict],
    system_prompt: str,
    *,
    tool_config: dict | None = None,
    on_delta: Callable[[str], None] | None = None,
) -> dict:
    if on_delta is not None and hasattr(client, "converse_stream") and converse is _DEFAULT_CONVERSE:
        return converse_stream(client, messages, system_prompt, tool_config=tool_config, on_text_delta=on_delta)
    return converse(client, messages, system_prompt, tool_config=tool_config)


def _workload_root(pod_name: str) -> str:
    parts = str(pod_name or "").rsplit("-", 2)
    return parts[0] if len(parts) == 3 else str(pod_name or "")


def _filter_logs_since(logs: list[dict], cutoff_dt: datetime) -> list[dict]:
    filtered: list[dict] = []
    for entry in logs:
        kept: list[str] = []
        for line in entry.get("lines", []):
            m = _LOG_TS_RE.match(str(line))
            if not m:
                kept.append(line)
                continue
            ts = _parse_iso_utc(m.group(1))
            if ts is None or ts >= cutoff_dt:
                kept.append(line)
        filtered.append({**entry, "lines": kept})
    return filtered


def _refresh_live_logs_for_workload(fresh_snap: dict, target_wl: str, ns: str) -> None:
    """Pull a deeper live-container log tail (previous=False) for running workload pods during verify."""
    pods = [
        p for p in (fresh_snap.get("pods") or [])
        if p.get("name") and not p.get("terminating") and (not target_wl or _workload_root(str(p["name"])) == target_wl)
    ]
    if not pods:
        return
    tail = max(int(getattr(cfg, "LOG_TAIL_LINES", 50) or 50), 120)
    since_s = max(10, int(getattr(cfg, "LOG_SINCE_SECONDS", 120) or 120))
    refreshed: list[dict] = []
    try:
        with open_k8s_session() as (v1, _api_c, _lbl):
            for pod in pods:
                pname = str(pod.get("name") or "")
                for c in pod.get("containers", []):
                    if c.get("state") != "running":
                        continue
                    cname = str(c.get("name") or "")
                    try:
                        raw = v1.read_namespaced_pod_log(
                            name=pname,
                            namespace=ns,
                            container=cname or None,
                            tail_lines=tail,
                            since_seconds=since_s,
                            previous=False,
                            timestamps=True,
                            _request_timeout=10,
                        )
                        if isinstance(raw, bytes):
                            raw = raw.decode("utf-8", errors="replace")
                        refreshed.append({"pod": pname, "container": cname, "lines": (raw or "").splitlines()})
                    except Exception:
                        continue
    except Exception:
        return
    if not refreshed:
        return
    by_key = {(r["pod"], r["container"]): r for r in refreshed}
    merged = [
        by_key.pop((str(entry.get("pod") or ""), str(entry.get("container") or "")), entry)
        for entry in (fresh_snap.get("logs") or [])
    ]
    merged.extend(by_key.values())
    fresh_snap["logs"] = merged


def _diff_error_patterns(prev_patterns: list[str], curr_snap: dict) -> tuple[dict, list[str]]:
    """Compute cleared, persisting, and newly emerged distinct error patterns."""
    curr_objs = summarize_distinct_log_patterns(curr_snap.get("logs", []), max_patterns=8)
    curr_list = [f"{p['level']}:{p['signature'][:70]}" for p in curr_objs if p["level"] in {"fatal", "error"}]
    prev_set, curr_set = set(prev_patterns), set(curr_list)
    delta = {
        "cleared": sorted(prev_set - curr_set),
        "persisting": sorted(prev_set & curr_set),
        "newly_emerged": sorted(curr_set - prev_set),
    }
    return delta, curr_list


def _merge_runbooks(existing: list[Runbook], fresh: list[Runbook], *, top_k: int = 3) -> list[Runbook]:
    """Combine newly matched post-action runbooks with prior runbooks without duplicates."""
    merged: list[Runbook] = []
    seen: set[str] = set()
    for rb in list(fresh) + list(existing):
        if rb.id not in seen:
            seen.add(rb.id)
            merged.append(rb)
    return merged[:top_k]


def _format_live_correlation_detail(snapshot: dict, watcher_result: dict) -> str:
    """Summarize active triggers, distinct live log patterns, and metrics for the trace UI."""
    patterns = summarize_distinct_log_patterns(snapshot.get("logs", []), max_patterns=3)
    pat_str = "; ".join(f"[{p['count']}x] {p['signature'][:55]}" for p in patterns) or "no error lines"
    trig_str = ", ".join(dict.fromkeys(str(t.get("rule") or "") for t in (watcher_result.get("triggers") or [])[:4])) or "none"
    app_m = snapshot.get("app_metrics") or {}
    m_parts = [f"{k}={v}" for k, v in list(app_m.items())[:3]]
    for m in (snapshot.get("metrics") or [])[:1]:
        if isinstance(m, dict) and "error" not in m:
            for c in (m.get("containers") or [])[:1]:
                m_parts.append(f"cpu={c.get('cpu', '?')},mem={c.get('memory', '?')}")
    probe = snapshot.get("probe") or {}
    if probe:
        m_parts.append(f"probe={probe.get('status_code', 0)}/{probe.get('latency_ms', 0)}ms")
    metric_str = " | ".join(m_parts) if m_parts else "metrics=n/a"
    return f"Correlating live logs ({pat_str}) + metrics ({metric_str}) + triggers ({trig_str})"


def _filter_events_since(events: list[dict], cutoff_dt: datetime) -> list[dict]:
    kept: list[dict] = []
    for ev in events:
        ts = _parse_iso_utc(ev.get("last_seen"))
        if ts is None or ts >= cutoff_dt:
            kept.append(ev)
    return kept


def _verify_workload_recovery(
    fresh_snapshot: dict,
    *,
    target_pod: str,
    action_finished_at: datetime,
    log_cutoff_at: datetime | None = None,
) -> tuple[bool, dict, dict, str]:
    """Check ALL pods of target workload for clean recovery (zero firing pods, clean post-action logs/events)."""
    target_wl = _workload_root(target_pod)
    log_cut = log_cutoff_at or action_finished_at
    slices = split_snapshot_by_pod(fresh_snapshot)

    matching_evals: list[tuple[dict, dict]] = []
    for sub in slices:
        pods = sub.get("pods", [])
        if not pods:
            if not (sub.get("app_metrics") or sub.get("probe")):
                continue
            w_res = asdict(should_wake(sub, stateless=True))
            active_triggers = [
                t for t in (w_res.get("triggers") or [])
                if str(t.get("rule", "")) not in _HISTORICAL_ONLY_RULES
            ]
            w_res["triggers"] = active_triggers
            w_res["wake"] = bool(active_triggers)
            matching_evals.append((sub, w_res))
            continue
        pname = str(pods[0].get("name", ""))
        if target_wl and _workload_root(pname) != target_wl:
            continue
        if pods[0].get("terminating"):
            continue
        filtered_sub = {
            **sub,
            "logs": _filter_logs_since(sub.get("logs", []), log_cut),
            "events": _filter_events_since(sub.get("events", []), action_finished_at),
        }
        w_res = asdict(should_wake(filtered_sub, stateless=True))
        active_triggers = [
            t for t in (w_res.get("triggers") or [])
            if str(t.get("rule", "")) not in _HISTORICAL_ONLY_RULES
        ]
        pod_ready = pods[0].get("phase") == "Running" and bool(pods[0].get("ready", False))
        w_res["triggers"] = active_triggers
        w_res["wake"] = bool(active_triggers) or (not pod_ready)
        matching_evals.append((filtered_sub, w_res))

    if not matching_evals:
        return (
            False,
            fresh_snapshot,
            {"wake": True, "severity": "high", "status": "firing", "predicted_branch": "container_crash", "triggers": []},
            f"Target workload '{target_wl}' has no Ready pods yet",
        )

    waking = [(sub, w) for sub, w in matching_evals if w.get("wake")]
    if not waking:
        pod_names = [sub["pods"][0].get("name", "") for sub, _ in matching_evals if sub.get("pods")]
        return (
            True,
            matching_evals[0][0],
            matching_evals[0][1],
            f"Verified ALL pods healthy & quiet: {', '.join(pod_names)}",
        )

    # Report EVERY firing pod + distinct post-action live error patterns so multi-error workloads never mask issues
    bad_parts = []
    for sub, w in waking:
        pn = sub["pods"][0].get("name", "?") if sub.get("pods") else "cluster/metrics"
        rs = [t.get("rule") or t.get("detail") for t in w.get("triggers", [])]
        pats = summarize_distinct_log_patterns(sub.get("logs", []), max_patterns=3)
        pat_txt = ", ".join(f"[{p['count']}x] {p['signature'][:45]}" for p in pats)
        info = ", ".join(rs) or "not ready"
        if pat_txt:
            info = f"{info}; logs: {pat_txt}"
        bad_parts.append(f"{pn} ({info})")
    first_sub, first_w = waking[0]
    if len(waking) > 1:
        merged_sub = {
            **first_sub,
            "pods": [p for sub, _ in waking for p in sub.get("pods", [])],
            "logs": [l for sub, _ in waking for l in sub.get("logs", [])],
            "events": [e for sub, _ in waking for e in sub.get("events", [])],
        }
        all_trigs = [t for _, w in waking for t in (w.get("triggers") or [])]
        first_w = {**first_w, "triggers": all_trigs[:12]}
        first_sub = merged_sub
    return (
        False,
        first_sub,
        first_w,
        f"Still degraded across {len(waking)}/{len(matching_evals)} pod(s): {'; '.join(bad_parts[:3])}",
    )


def _print_console_report(result: AIAnalysisResult) -> None:
    if result.status != "analyzed":
        logger.warning("AI [%s] error: %s", result.incident_id or "-", result.error)
        return
    acts = [
        f"{'EXECUTED' if a.get('executed') else str(a.get('execution_status') or 'PENDING').upper()}: {a.get('action', '')}"
        for a in (result.actions_history or result.recommended_actions or [])
        if isinstance(a, dict)
    ]
    act_line = "\n  Actions:  " + " | ".join(acts) if acts else ""
    logger.info(
        "\n--- %s (%s, close=%s, iter=%d, %.0f%%, %.1fs) ---\n  Cause:    %s\n  Decision: %s%s",
        result.incident_id or "-",
        result.status,
        result.close_status,
        result.iterations_used,
        result.confidence * 100.0,
        result.ai_latency_ms / 1000.0,
        result.root_cause,
        result.decision,
        act_line,
    )


def analyze_with_ai(
    snapshot: dict,
    watcher_result: dict,
    *,
    on_event: Callable[[dict], None] | None = None,
    collect_fn: Callable[[], Any] | None = None,
    verify_wait_seconds: float | None = None,
    max_iterations: int | None = None,
) -> AIAnalysisResult:
    """Run fast 1-2 iteration LangGraph Observe -> Policy Act -> Verify loop."""
    start = time.perf_counter()
    start_mono = time.monotonic()
    region = cfg.BEDROCK_REGION or cfg.AWS_REGION
    model_id = cfg.BEDROCK_MODEL_ID
    max_iters = max(1, int(max_iterations if max_iterations is not None else getattr(cfg, "MAX_AGENT_ITERATIONS", 4)))
    max_minutes = max(1.0, float(getattr(cfg, "MAX_INCIDENT_MINUTES", 5.0)))
    wait_s = max(0.0, float(verify_wait_seconds if verify_wait_seconds is not None else getattr(cfg, "VERIFY_WAIT_SECONDS", 10.0)))
    system_prompt = build_system_prompt()

    def emit(
        phase: str,
        title: str,
        detail: str = "",
        *,
        iteration: int = 1,
        status: str = "running",
        thinking_stream: str = "",
        ledger: dict | None = None,
    ) -> dict:
        eff_max = int((ledger or {}).get("max_iterations") or max_iters)
        ev = {
            "ts": _utc_iso(),
            "iter": iteration,
            "max_iter": eff_max,
            "phase": phase,
            "title": title,
            "detail": sanitize_untrusted_text(detail, max_len=400),
            "status": status,
            "thinking_stream": thinking_stream,
        }
        if not thinking_stream:
            logger.info("[AI Iter %d/%d] [%s] %s — %s", iteration, eff_max, phase.upper(), title, ev["detail"][:200])
        if ledger is not None:
            max_insp = int(getattr(cfg, "MAX_INSPECTIONS_PER_INCIDENT", 12))
            max_act = int(getattr(cfg, "MAX_ACTIONS_PER_INCIDENT", 6))
            ev["ledger_summary"] = {
                "turn": ledger.get("iteration", iteration),
                "facts_count": len(ledger.get("facts", [])),
                "hypotheses": ledger.get("hypotheses", []),
                "inspections_remaining": max(0, max_insp - int(ledger.get("inspections_used", 0))),
                "actions_remaining": max(0, max_act - int(ledger.get("actions_used", 0))),
                "failed_actions": ledger.get("failed_actions_count", 0),
            }
        if on_event is not None:
            try:
                on_event(ev)
            except Exception:
                pass
        return ev

    runbooks = fetch_runbooks(watcher_result, snapshot, top_k=2)
    runbooks_summary = [{"id": rb.id, "title": rb.title, "score": rb.score, "matched_on": rb.matched_on} for rb in runbooks]
    memory = {"backend": "stateless", "total_stored": 0, "rapid_recurrence_detected": False, "avoid_actions": [], "proven_solutions": []}
    memory_summary = dict(memory)

    try:
        client = build_bedrock_client()
    except BedrockConfigError as exc:
        result = AIAnalysisResult(
            status="not_configured",
            model_id=model_id,
            region=region,
            runbooks_consulted=runbooks_summary,
            memory_used=memory_summary,
            decision="assign_to_human",
            human_escalation={"needed": True, "priority": "P2", "summary": "Bedrock AI credentials missing", "reason": str(exc), "suggested_steps": []},
            recovery_status="unrecoverable",
            close_status="unresolved",
            ai_latency_ms=round((time.perf_counter() - start) * 1000.0, 2),
            error=str(exc),
        )
        _print_console_report(result)
        return result

    # ── LangGraph Nodes ──────────────────────────────────────────────────────
    def node_observe_think(state: SRELoopState) -> dict:
        it = int(state.get("iteration") or 1)
        eff_max = int(state.get("max_iterations") or max_iters)
        obs_started_iso = _utc_iso()
        ledger = dict(state["ledger"])
        ledger["iteration"] = it
        ledger["max_iterations"] = eff_max
        trace = list(state.get("thought_trace") or [])
        inspect_records = list(state.get("inspect_records") or [])
        actions_hist = list(state.get("actions_history") or [])
        ledger["actions_tried"] = actions_hist

        corr_detail = _format_live_correlation_detail(state["snapshot"], state["watcher_result"])
        emit("observe", f"Observing Cluster (Iter {it}/{eff_max})", corr_detail, iteration=it, ledger=ledger)

        user_prompt = build_turn_user_prompt(
            state["snapshot"],
            state["watcher_result"],
            state["runbooks"],
            state["memory"],
            ledger,
            verify_summary=str(state.get("verify_summary") or ""),
            start_monotonic=start_mono,
        )
        messages: list[dict] = [{"role": "user", "content": [{"text": user_prompt}]}]

        think_buf = ""
        last_emit = 0.0

        def _on_delta(chunk: str) -> None:
            nonlocal think_buf, last_emit
            think_buf += chunk
            now_m = time.monotonic()
            preview = _THINKING_RE.sub("", think_buf.split("{", 1)[0]).strip()
            if preview and (now_m - last_emit >= 0.15 or "\n" in chunk):
                last_emit = now_m
                emit("think", f"AI Thinking (Iter {it}/{max_iters})", preview, iteration=it, thinking_stream=preview, ledger=ledger)

        final_text = ""
        max_insp = int(getattr(cfg, "MAX_INSPECTIONS_PER_INCIDENT", 12))
        for _ in range(_MAX_TOOL_TURNS):
            resp = _call_llm(
                client,
                messages=messages,
                system_prompt=system_prompt,
                tool_config=BEDROCK_TOOL_CONFIG,
                on_delta=_on_delta,
            )
            assistant_msg = resp["output"]["message"]
            messages.append(assistant_msg)
            stop_reason = resp.get("stopReason")
            tool_uses = _extract_tool_uses(assistant_msg)

            if stop_reason == "tool_use" and tool_uses:
                tool_results_content = []
                for tu in tool_uses:
                    if int(ledger.get("inspections_used", 0)) >= max_insp:
                        out_txt = json.dumps({"data_available": False, "error": f"Inspection budget reached ({max_insp})"})
                    else:
                        record, out_txt = execute_inspect_tool(tu["name"], tu.get("input", {}), state["snapshot"])
                        ledger["inspections_used"] = int(ledger.get("inspections_used", 0)) + 1
                        rec_dict = asdict(record)
                        if not any(r.get("command") == rec_dict["command"] for r in inspect_records):
                            inspect_records.append(rec_dict)
                        trace.append(
                            emit(
                                "observe",
                                f"Inspect: {record.tool_name}",
                                f"{record.command} — {record.reason}",
                                iteration=it,
                                status="ok" if record.executed or "BLOCKED" not in record.command else "warn",
                                ledger=ledger,
                            )
                        )
                    tool_results_content.append(
                        {"toolResult": {"toolUseId": tu["toolUseId"], "content": [{"text": out_txt}], "status": "success"}}
                    )
                messages.append({"role": "user", "content": tool_results_content})
                continue

            final_text = _extract_text(assistant_msg)
            break

        if not final_text:
            _append_user_text(
                messages,
                "Stop inspecting now. Do NOT call any tools. Output <thinking>...</thinking> followed IMMEDIATELY by ONLY the valid JSON object.",
            )
            follow_tc = BEDROCK_TOOL_CONFIG if _messages_have_tool_blocks(messages) else None
            resp = _call_llm(client, messages=messages, system_prompt=system_prompt, tool_config=follow_tc, on_delta=_on_delta)
            final_text = _extract_text(resp["output"]["message"])

        try:
            parsed_raw = _parse_json_response(final_text)
        except json.JSONDecodeError:
            if final_text.strip():
                messages.append({"role": "assistant", "content": [{"text": final_text}]})
            _append_user_text(messages, "Return ONLY a valid JSON object matching the exact schema. Do NOT call any tools.")
            follow_tc = BEDROCK_TOOL_CONFIG if _messages_have_tool_blocks(messages) else None
            parsed_raw = _parse_json_response(_extract_text(_call_llm(client, messages=messages, system_prompt=system_prompt, tool_config=follow_tc)["output"]["message"]))

        proposal = _normalize_proposal(parsed_raw)
        if (
            it == 1
            and not actions_hist
            and watcher_result.get("wake")
            and proposal["decision"] == "escalate"
            and not proposal["actions"]
        ):
            logger.info("AI returned escalate with 0 actions on Iter 1 — nudging for actionable runbook remediation")
            messages.append({"role": "assistant", "content": [{"text": json.dumps(parsed_raw)}]})
            _append_user_text(
                messages,
                "You chose 'escalate' with zero actions on Iteration 1 while active alerts and matching runbooks are present. "
                "Only escalate at the extreme when NO safe action can help. Return valid JSON with `decision: \"act\"` and safe policy-gated "
                "`actions` (e.g. `set_feature_flag`, `redis_command`, `scale_deployment`, `rollout_restart`, `rollout_undo`, `patch_memory_limit`), "
                "or confirm `escalate` only if genuinely unfixable.",
            )
            follow_tc = BEDROCK_TOOL_CONFIG if _messages_have_tool_blocks(messages) else None
            nudge_txt = _extract_text(_call_llm(client, messages=messages, system_prompt=system_prompt, tool_config=follow_tc)["output"]["message"])
            try:
                proposal = _normalize_proposal(_parse_json_response(nudge_txt))
            except json.JSONDecodeError:
                pass

        thinking_summary = _extract_thinking(final_text) or proposal["diagnosis"] or str(watcher_result.get("wake_reason") or "")
        if not proposal["diagnosis"]:
            proposal["diagnosis"] = thinking_summary
        if not proposal["root_cause"]:
            proposal["root_cause"] = (proposal["diagnosis"] or str(watcher_result.get("wake_reason") or "") or thinking_summary)[:400]
        if proposal["facts"]:
            ledger["facts"] = (list(ledger.get("facts") or []) + proposal["facts"])[-25:]
        if proposal["hypotheses"]:
            ledger["hypotheses"] = proposal["hypotheses"][:6]

        trace.append(emit("think", f"Hypothesis & Plan (Iter {it}/{eff_max})", thinking_summary, iteration=it, status="ok", thinking_stream=thinking_summary, ledger=ledger))

        dec = proposal["decision"]
        logger.info("Iter %d/%d proposal: decision=%s actions=%d close_status=%s", it, eff_max, dec, len(proposal["actions"]), proposal["close_status"])
        can_verify_close = (collect_fn is not None) or (not getattr(cfg, "MOCK_MODE", False))
        if dec == "act" and proposal["actions"]:
            route = "policy_act"
            close_verify_req = False
        elif dec == "close" and actions_hist and can_verify_close:
            route = "verify_observe"
            close_verify_req = True
        else:
            route = "finalize"
            close_verify_req = False
        return {
            "ledger": ledger,
            "inspect_records": inspect_records,
            "proposal": proposal,
            "observe_started_iso": obs_started_iso,
            "close_verify_requested": close_verify_req,
            "route_target": route,
            "thought_trace": trace,
        }

    def node_policy_act(state: SRELoopState) -> dict:
        it = int(state.get("iteration") or 1)
        eff_max = int(state.get("max_iterations") or max_iters)
        ledger = dict(state["ledger"])
        proposal = state["proposal"]
        actions = list(proposal.get("actions") or [])
        trace = list(state.get("thought_trace") or [])
        hist = list(state.get("actions_history") or [])
        tried_sigs = set(ledger.get("tried_signatures") or [])
        elapsed_min = (time.monotonic() - start_mono) / 60.0

        emit("act", f"Policy Gate & Act (Iter {it}/{eff_max})", f"Running {len(actions)} safe action(s) continuously...", iteration=it, ledger=ledger)

        executed = execute_recommended_actions(
            actions,
            decision="recommend_action",
            snapshot=state["snapshot"],
            actions_used=int(ledger.get("actions_used", 0)),
            failed_actions_count=int(ledger.get("failed_actions_count", 0)),
            elapsed_minutes=elapsed_min,
            tried_signatures=tried_sigs,
        )
        finished_iso = _utc_iso()

        for a in executed:
            if a.get("action_signature") and a.get("execution_status") not in {"cooldown", "blocked_in_transition"}:
                tried_sigs.add(a["action_signature"])
            if a.get("executed") or a.get("execution_status") == "dry_run":
                ledger["actions_used"] = int(ledger.get("actions_used", 0)) + 1
            elif a.get("execution_status") in {"failed", "blocked_by_policy", "blocked_repeat"}:
                ledger["failed_actions_count"] = int(ledger.get("failed_actions_count", 0)) + 1
            tag = "EXECUTED" if a.get("executed") else str(a.get("execution_status") or "BLOCKED").upper()
            st = "ok" if a.get("executed") else ("fail" if a.get("execution_status") in {"failed", "blocked_by_policy"} else "warn")
            trace.append(emit("act", f"{tag}: {a.get('action') or a.get('kubectl_command')}", str(a.get("execution_message") or ""), iteration=it, status=st, ledger=ledger))
            hist.append({**a, "iteration": it})

        ledger["tried_signatures"] = sorted(tried_sigs)
        ledger["actions_tried"] = hist
        any_exec = any(a.get("executed") for a in executed)
        all_dry = bool(executed) and all(a.get("execution_status") == "dry_run" for a in executed)

        if all_dry and collect_fn is None:
            route = "finalize"
        elif any_exec or collect_fn is not None:
            route = "verify_observe"
        elif int(ledger.get("failed_actions_count", 0)) >= 2:
            route = "finalize"
        elif it < eff_max:
            route = "observe_think"
        else:
            route = "finalize"

        return {
            "ledger": ledger,
            "last_actions": executed,
            "actions_history": hist,
            "last_action_finished_iso": finished_iso,
            "close_verify_requested": False,
            "iteration": (it + 1) if route == "observe_think" else it,
            "verify_summary": "Action(s) blocked/failed before execution" if route == "observe_think" else "",
            "route_target": route,
            "thought_trace": trace,
        }

    def node_verify_observe(state: SRELoopState) -> dict:
        it = int(state.get("iteration") or 1)
        eff_max = int(state.get("max_iterations") or max_iters)
        close_req = bool(state.get("close_verify_requested"))
        ledger = dict(state["ledger"])
        trace = list(state.get("thought_trace") or [])
        fetcher = collect_fn
        if fetcher is None:
            from app.services.eks_service import collect as live_collect

            fetcher = live_collect

        pods = state["snapshot"].get("pods", [])
        target_pod = str(pods[0].get("name", "")) if pods else ""
        target_wl = _workload_root(target_pod)
        last_actions = state.get("last_actions") or []
        if not target_wl:
            for act_item in last_actions:
                dep = str((act_item.get("args") or {}).get("deployment") or "").strip()
                if dep:
                    target_wl = dep
                    break
        ns = str(state["snapshot"].get("namespace") or getattr(cfg, "K8S_NAMESPACE", None) or cfg.EKS_NAMESPACE)
        did_rollout = any(a.get("executed") and str(a.get("action", "")).lower() in _ROLLOUT_ACTIONS for a in last_actions)

        if wait_s > 0 and not close_req and not getattr(cfg, "MOCK_MODE", False):
            max_trans_s = min(21.0, max(9.0, wait_s * 1.5)) if did_rollout else min(12.0, wait_s)
            emit("verify", f"Waiting for Rollout/Restart to Settle (Iter {it}/{eff_max})", f"Checking {target_wl} transition status...", iteration=it, ledger=ledger)
            deadline = time.monotonic() + max_trans_s
            while time.monotonic() < deadline:
                try:
                    with open_k8s_session() as (v1_c, api_c, _lbl):
                        in_trans, _ = is_workload_in_transition(k8s.AppsV1Api(api_c), v1_c, target_wl, ns)
                except Exception:
                    in_trans = False
                if not in_trans:
                    break
                time.sleep(3.0)

        step_wait = (min(wait_s, 3.0) if close_req else wait_s) if wait_s > 0 else 0.0
        if step_wait > 0:
            lbl = "Confirming Clean Quiet Window" if close_req else f"Observing Cluster After Actions ({step_wait:.0f}s)"
            emit("verify", lbl, "Checking fresh live logs, pod readiness, and metrics...", iteration=it, ledger=ledger)
            time.sleep(step_wait)

        raw_fresh = fetcher()
        fresh_snap = asdict(raw_fresh) if not isinstance(raw_fresh, dict) else raw_fresh
        if collect_fn is None and not getattr(cfg, "MOCK_MODE", False):
            _refresh_live_logs_for_workload(fresh_snap, target_wl, ns)
        finished_dt = _parse_iso_utc(state.get("last_action_finished_iso")) or datetime.now(timezone.utc)
        settle_s = min(4.0, wait_s / 3.0) if wait_s >= 6.0 else 0.0
        log_cutoff = finished_dt + timedelta(seconds=settle_s)
        if close_req:
            obs_dt = _parse_iso_utc(state.get("observe_started_iso")) or datetime.now(timezone.utc)
            log_cutoff = max(log_cutoff, obs_dt - timedelta(seconds=5.0))

        recovered, sub_snap, sub_w, summary = _verify_workload_recovery(
            fresh_snap,
            target_pod=target_pod,
            action_finished_at=finished_dt,
            log_cutoff_at=log_cutoff,
        )

        probe_url = getattr(cfg, "PROBE_URL", None)
        if probe_url and not getattr(cfg, "MOCK_MODE", False):
            try:
                resp = requests.get(probe_url, timeout=4.0)
                if resp.status_code >= 500:
                    recovered = False
                    summary = f"HTTP probe returned {resp.status_code} ({summary})"
            except requests.RequestException:
                pass

        prev_patterns = list(ledger.get("baseline_patterns") or [])
        delta, curr_patterns = _diff_error_patterns(prev_patterns, sub_snap)
        ledger["error_delta"] = delta
        if curr_patterns:
            ledger["baseline_patterns"] = curr_patterns

        if not recovered and close_req:
            rem_trigs = sub_w.get("triggers") or []
            all_ready = all(p.get("ready") for p in (sub_snap.get("pods") or []))
            only_warnings = bool(rem_trigs) and all(str(t.get("severity", "")).lower() == "warning" for t in rem_trigs)
            if all_ready and only_warnings:
                recovered = True
                summary = f"Verified pods Ready=True with only warning-level signals ({summary})"

        if recovered:
            if close_req and str(state.get("proposal", {}).get("summary_for_human") or "").strip():
                summary = f"{summary} — {str(state['proposal']['summary_for_human'])[:180]}"
            trace.append(emit("verify", f"Verified Healthy (Iter {it}/{eff_max})", summary, iteration=it, status="ok", ledger=ledger))
            return {
                "snapshot": sub_snap,
                "watcher_result": sub_w,
                "ledger": ledger,
                "close_verify_requested": False,
                "verify_summary": summary,
                "recovery_status": "recovered",
                "route_target": "finalize",
                "thought_trace": trace,
            }

        re_matched = fetch_runbooks(sub_w, sub_snap, top_k=3)
        elapsed_min = (time.monotonic() - start_mono) / 60.0
        can_extend = (
            it == eff_max
            and not state.get("extended_once")
            and elapsed_min < (max_minutes - 0.5)
            and (bool(delta.get("cleared")) or any(a.get("executed") and a.get("iteration") == it for a in last_actions) or bool(re_matched))
        )
        if it < eff_max or can_extend:
            next_it = it + 1
            new_max = (eff_max + 1) if can_extend else eff_max
            ledger["max_iterations"] = new_max
            merged_rbs = _merge_runbooks(list(state.get("runbooks") or []), re_matched, top_k=3)
            merged_rbs_summary = [{"id": rb.id, "title": rb.title, "score": rb.score, "matched_on": rb.matched_on} for rb in merged_rbs]
            ext_note = " (extended +1 iter)" if can_extend else ""
            trace.append(emit("verify", f"Still Degraded -> Iter {next_it}/{new_max}{ext_note}", summary, iteration=it, status="warn", ledger=ledger))
            return {
                "snapshot": sub_snap,
                "watcher_result": sub_w,
                "runbooks": merged_rbs,
                "runbooks_summary": merged_rbs_summary,
                "ledger": ledger,
                "iteration": next_it,
                "max_iterations": new_max,
                "extended_once": bool(state.get("extended_once") or can_extend),
                "close_verify_requested": False,
                "verify_summary": summary,
                "route_target": "observe_think",
                "thought_trace": trace,
            }

        trace.append(emit("verify", f"Unresolved after {it} Iter(s)", summary, iteration=it, status="fail", ledger=ledger))
        return {
            "snapshot": sub_snap,
            "watcher_result": sub_w,
            "ledger": ledger,
            "close_verify_requested": False,
            "verify_summary": summary,
            "recovery_status": "unrecoverable",
            "route_target": "finalize",
            "thought_trace": trace,
        }

    def node_finalize(state: SRELoopState) -> dict:
        trace = list(state.get("thought_trace") or [])
        hist = state.get("actions_history") or []
        rec_status = str(state.get("recovery_status") or "")
        proposal = state.get("proposal") or {}
        used_mitigation = any(str(a.get("action_class", "")).lower() in {"mitigation", "buys_time"} for a in hist if a.get("executed") or a.get("execution_status") == "dry_run")
        has_fix = any(str(a.get("action_class", "")).lower() == "fix" for a in hist if a.get("executed") or a.get("execution_status") == "dry_run")

        if rec_status == "recovered":
            close_status = "mitigated" if (proposal.get("close_status") == "mitigated" or (used_mitigation and not has_fix)) else "resolved"
            final_rec = "mitigated" if close_status == "mitigated" else "resolved"
        elif proposal.get("decision") == "close" and rec_status != "unrecoverable":
            # AI verified cluster recovery directly (healthy initial state or mock/dry-run close)
            close_status = "mitigated" if (proposal.get("close_status") == "mitigated" or (used_mitigation and not has_fix)) else "resolved"
            final_rec = close_status
        elif hist and all(a.get("execution_status") == "dry_run" for a in hist):
            close_status = "mitigated" if used_mitigation else "resolved"
            final_rec = "single_pass"
        elif rec_status == "unrecoverable" or int((state.get("ledger") or {}).get("failed_actions_count", 0)) >= 2:
            close_status = "unresolved"
            final_rec = "unrecoverable"
        else:
            close_status = "unresolved"
            final_rec = "escalated"

        trace.append(
            emit(
                "done",
                f"Done ({close_status.upper()})",
                state.get("verify_summary") or proposal.get("summary_for_human") or "",
                iteration=int(state.get("iteration") or 1),
                status="ok" if close_status in {"resolved", "mitigated"} else "fail",
                ledger=state.get("ledger"),
            )
        )
        return {"recovery_status": final_rec, "close_status": close_status, "thought_trace": trace}

    def _route(state: SRELoopState) -> str:
        return state.get("route_target") or "finalize"

    graph = StateGraph(SRELoopState)
    graph.add_node("observe_think", node_observe_think)
    graph.add_node("policy_act", node_policy_act)
    graph.add_node("verify_observe", node_verify_observe)
    graph.add_node("finalize", node_finalize)

    graph.add_edge(START, "observe_think")
    graph.add_conditional_edges("observe_think", _route, {"policy_act": "policy_act", "verify_observe": "verify_observe", "finalize": "finalize"})
    graph.add_conditional_edges("policy_act", _route, {"verify_observe": "verify_observe", "observe_think": "observe_think", "finalize": "finalize"})
    graph.add_conditional_edges("verify_observe", _route, {"observe_think": "observe_think", "finalize": "finalize"})
    graph.add_edge("finalize", END)
    compiled = graph.compile()

    initial_state: SRELoopState = {
        "snapshot": snapshot,
        "watcher_result": watcher_result,
        "runbooks": runbooks,
        "runbooks_summary": runbooks_summary,
        "memory": memory,
        "memory_summary": memory_summary,
        "iteration": 1,
        "max_iterations": max_iters,
        "extended_once": False,
        "start_monotonic": start_mono,
        "ledger": {
            "iteration": 1,
            "max_iterations": max_iters,
            "facts": [{"id": "F0", "text": sanitize_untrusted_text(watcher_result.get("wake_reason") or "Triggered", max_len=200), "source": "watcher"}],
            "hypotheses": [],
            "actions_tried": [],
            "tried_signatures": [],
            "baseline_patterns": [f"{p['level']}:{p['signature'][:70]}" for p in summarize_distinct_log_patterns(snapshot.get("logs", []), max_patterns=8) if p["level"] in {"fatal", "error"}],
            "error_delta": {},
            "failed_actions_count": 0,
            "inspections_used": 0,
            "actions_used": 0,
        },
        "inspect_records": [],
        "actions_history": [],
        "last_actions": [],
        "observe_started_iso": _utc_iso(),
        "close_verify_requested": False,
        "verify_summary": "",
        "proposal": {},
        "thought_trace": [],
    }

    def _persist_and_notify(analysis: AIAnalysisResult, outcome: str, action_taken: str = "") -> None:
        try:
            from app.services.incident_memory import record_incident

            target_channel = str(getattr(cfg, "SLACK_CHANNEL", None) or "#incidents").strip()
            inc_payload = {
                "runbook_used": analysis.runbook_used,
                "root_cause": analysis.root_cause,
                "diagnosis": analysis.diagnosis,
                "decision": analysis.decision,
                "recommended_actions": analysis.recommended_actions,
                "recovery_status": analysis.recovery_status,
                "iterations_used": analysis.iterations_used,
                "outcome": outcome,
                "action_taken": action_taken,
                "assigned_to": target_channel if outcome == "escalated" else "",
            }
            persisted_id = record_incident(
                snapshot=snapshot,
                watcher_result=watcher_result,
                ai_result=inc_payload,
            )
            analysis.incident_id = persisted_id
            if outcome == "escalated":
                try:
                    from app.services.slack_notifier import send_slack_escalation

                    pods = snapshot.get("pods", [])
                    trigs = watcher_result.get("triggers") or []
                    trig_res = str(trigs[0].get("resource") or "") if trigs else ""
                    pod_lbl = (pods[0].get("name") if pods else "") or trig_res or str(watcher_result.get("scope") or "cluster")
                    send_slack_escalation({
                        **inc_payload,
                        "incident_id": persisted_id,
                        "namespace": snapshot.get("namespace", "default"),
                        "pod": pod_lbl,
                        "severity": watcher_result.get("severity", "high"),
                    })
                except Exception as slack_exc:
                    logger.warning("Slack escalation notify skipped: %s", slack_exc)
        except Exception as rec_exc:
            logger.warning("Failed to persist incident to incident_memory: %s", rec_exc)

    try:
        final_state = compiled.invoke(initial_state, config={"recursion_limit": 40})
        proposal = final_state.get("proposal") or {}
        hist = final_state.get("actions_history") or []
        close_status = str(final_state.get("close_status") or "unresolved")
        rec_status = str(final_state.get("recovery_status") or "single_pass")
        decision = "recommend_action" if (hist and (any(a.get("executed") for a in hist) or rec_status == "single_pass")) or close_status == "resolved" else "assign_to_human"
        executed_names = [a.get("action") or a.get("kubectl_command", "") for a in hist if a.get("executed")]
        need_esc = close_status in {"unresolved", "mitigated"}

        final_rb_summary = final_state.get("runbooks_summary") or runbooks_summary
        result = AIAnalysisResult(
            status="analyzed",
            model_id=model_id,
            region=region,
            incident_id=f"inc-{uuid.uuid4().hex[:10]}",
            runbooks_consulted=final_rb_summary,
            memory_used=memory_summary,
            inspect_commands_chosen=final_state.get("inspect_records") or [],
            diagnosis=str(proposal.get("diagnosis") or ""),
            root_cause=str(proposal.get("root_cause") or ""),
            runbook_used=final_rb_summary[0]["id"] if final_rb_summary else "none",
            confidence=float(proposal.get("confidence", 0.0) or 0.0),
            decision=decision,
            recommended_actions=hist,
            human_escalation={
                "needed": need_esc,
                "priority": "P2" if close_status == "unresolved" else ("P3" if close_status == "mitigated" else "none"),
                "summary": f"{close_status.upper()}: {str(proposal.get('root_cause') or '')[:90]}" if need_esc else "",
                "reason": str(final_state.get("verify_summary") or proposal.get("summary_for_human") or ""),
                "suggested_steps": [str(a.get("undo") or a.get("action")) for a in hist if a.get("undo")],
            },
            recovery_status=rec_status,
            close_status=close_status,
            iterations_used=int(final_state.get("iteration") or 1),
            ledger=final_state.get("ledger") or {},
            thought_trace=final_state.get("thought_trace") or [],
            actions_history=hist,
            ai_latency_ms=round((time.perf_counter() - start) * 1000.0, 2),
        )
        # If not verified resolved by AI (and no human clicked resolve yet), it is only escalation -> Slack.
        persisted_outcome = "resolved" if close_status == "resolved" else "escalated"
        _persist_and_notify(result, persisted_outcome, executed_names[0] if executed_names else "")
    except Exception as exc:
        logger.exception("Bedrock AI analysis failed: %s", exc)
        emit("done", "AI Loop Error", str(exc), status="fail")
        result = AIAnalysisResult(
            status="error",
            model_id=model_id,
            region=region,
            incident_id=f"inc-{uuid.uuid4().hex[:10]}",
            runbooks_consulted=runbooks_summary,
            memory_used=memory_summary,
            root_cause=f"AI SRE analysis failed: {str(exc)[:180]}",
            diagnosis=str(exc),
            runbook_used=runbooks_summary[0]["id"] if runbooks_summary else "none",
            decision="assign_to_human",
            human_escalation={"needed": True, "priority": "P2", "summary": "AI SRE loop failed", "reason": str(exc), "suggested_steps": []},
            recovery_status="unrecoverable",
            close_status="unresolved",
            ai_latency_ms=round((time.perf_counter() - start) * 1000.0, 2),
            error=str(exc),
        )
        _persist_and_notify(result, "escalated")

    _print_console_report(result)
    return result
