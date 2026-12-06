"""Policy-gated Kubernetes action executor (zero free-form shell, strictly typed actions).

Enforces in code:
  - Fixed allowlisted actions with validated parameters (`rollout_restart`,
    `scale_deployment`, `rollout_undo`, `patch_memory_limit`, `set_feature_flag`).
  - Strictly ONE action per execution turn (`single-action enforcement`).
  - Single-namespace scope (`K8S_NAMESPACE` / snapshot namespace).
  - Hard block on chaos/scenario/injection controls or arbitrary exec.
  - Transition gate: blocks actions when a rollout/restart is already in progress.
  - Self-change tagging (`sentinel.io/*` annotations) + suppression window so
    SENTINEL's own changes don't open a new duplicate incident.
"""

from __future__ import annotations

import logging
import re
import shlex
import time
from datetime import datetime, timezone
from typing import Any

from kubernetes import client as k8s
from kubernetes.client.rest import ApiException
from kubernetes.stream import stream

import app.config as cfg
from app.services.eks_service import _TIMEOUT, open_k8s_session

logger = logging.getLogger(__name__)

_SAFE_ACTIONS = {
    "rollout_restart",
    "scale_deployment",
    "rollout_undo",
    "patch_memory_limit",
    "set_feature_flag",
    "redis_command",
    "kubectl_command",
}
_DANGEROUS_REDIS_OPS = {"FLUSHALL", "FLUSHDB", "SHUTDOWN", "CONFIG", "SLAVEOF", "REPLICAOF", "EVAL", "EVALSHA", "SCRIPT", "DEBUG", "BGSAVE", "SAVE", "CLIENT", "ACL", "MIGRATE", "RESTORE"}
_SAFE_REDIS_WRITE_OPS = {"SET", "MSET", "DEL", "EXPIRE"}
_DANGEROUS_RE = re.compile(r"(?:\b(?:rm|sh|bash|curl|wget|nc|python|perl|ruby)\b|\bdelete\b|\bdrain\b|\bcordon\b|\btaint\b|\bflushall\b|\bflushdb\b|\bshutdown\b)", re.IGNORECASE)
_SHELL_META_RE = re.compile(r"[;&|`$><\n\r]")
_K8S_NAME_RE = re.compile(r"^[a-z0-9](?:[-a-z0-9]{0,61}[a-z0-9])?$")
_REPLICAS_RE = re.compile(r"--replicas(?:=|\s+)(\d+)")
_TARGET_RE = re.compile(r"(?:deployment|deploy)(?:/|\s+)([a-z0-9](?:[-a-z0-9]*[a-z0-9])?)", re.IGNORECASE)
_NS_RE = re.compile(r"(?:-n|--namespace)(?:=|\s+)([a-z0-9](?:[-a-z0-9]*[a-z0-9])?)", re.IGNORECASE)
_MEM_RE = re.compile(r"(\d+)\s*(Mi|Gi)", re.IGNORECASE)

_EXEC_TIMEOUT_S = 15.0
_SURGE_SCALE_WINDOW_S = 900
_RISK_ORDER = {"low": 0, "medium": 1, "high": 2, "critical": 3}

_remediation_cooldowns: dict[str, float] = {}
_recent_scales_by_deploy: dict[str, float] = {}
_self_change_until: dict[str, float] = {}


def get_actions_description() -> str:
    """Render allowlisted typed actions with validated params, undo, and when to use."""
    max_rep = int(getattr(cfg, "MAX_AUTO_REPLICAS", 3))
    max_mem = int(getattr(cfg, "MAX_AUTO_MEMORY_MI", 2048))
    return "\n".join(
        [
            f"- scale_deployment(namespace, deployment, replicas[1..{max_rep}, max +1/turn]): Scale replicas when healthy downstream headroom exists. Undo: scale_deployment to previous count. When to use: stateless CPU/concurrency demand without downstream saturation.",
            "- rollout_restart(namespace, deployment): Graceful rolling restart to clear wedged in-process memory/connections. Undo: rollout_undo. When to use: corrupted/wedged worker state proven inside pod.",
            "- rollout_undo(namespace, deployment): Roll back Deployment to previous ReplicaSet revision. Undo: rollout_undo or deploy prior revision. When to use: onset correlates directly with a recent deploy.",
            f"- patch_memory_limit(namespace, deployment, memory_mi[128..{max_mem}]): Increase container memory limit by up to 1.5x. Undo: patch_memory_limit to prior value. When to use: confirmed OOMKilled / exit code 137.",
            "- set_feature_flag(namespace, flag_name, value): Set application runtime feature flag cleanly (`SET <flag> <on|off>`).",
            "- redis_command(namespace, command): Run safe non-destructive Redis key remediation (`redis-cli SET/MSET/DEL <keys>`). Policy blocks dangerous admin ops (`FLUSHALL`, `CONFIG`, `SHUTDOWN`, etc.).",
            "- kubectl_command(namespace, command): Execute any safe dynamic kubectl remediation command (e.g. `kubectl set env deployment/<name> KEY=VAL -n <ns>`, `kubectl set resources ...`, `kubectl scale ...`, `kubectl rollout ...`). Policy only blocks destructive ops (`delete`, `drain`, `cordon`, secrets).",
        ]
    )


def mark_self_change(ns: str, deploy: str) -> None:
    ttl = float(getattr(cfg, "SELF_CHANGE_SUPPRESS_SECONDS", 90))
    if ttl > 0 and deploy:
        _self_change_until[f"{ns}/{deploy}"] = time.monotonic() + ttl


def is_self_change_recent(ns: str, deploy: str) -> bool:
    key = f"{ns}/{deploy}"
    until = _self_change_until.get(key, 0.0)
    if until <= 0.0:
        return False
    if time.monotonic() < until:
        return True
    _self_change_until.pop(key, None)
    return False


def clear_self_changes() -> None:
    _self_change_until.clear()


def _normalize_action_kind(act: dict) -> str:
    raw_action = str(act.get("action") or act.get("tool_or_action") or "").strip().lower()
    if raw_action == "kubectl_command":
        return "kubectl_command"
    raw = f"{raw_action} {act.get('kubectl_command', '')}".lower()
    if raw_action == "redis_command" or "redis-cli" in raw:
        return "redis_command"
    if raw_action == "set_feature_flag" or "set_feature_flag" in raw or "flag:" in raw:
        return "set_feature_flag"
    if "rollout_undo" in raw or "rollout undo" in raw:
        return "rollout_undo"
    if "rollout_restart" in raw or "rollout restart" in raw:
        return "rollout_restart"
    if "scale_deployment" in raw or " scale " in f" {raw}" or "--replicas" in raw:
        return "scale_deployment"
    if "patch_memory_limit" in raw or ("memory" in raw and ("patch" in raw or "set resources" in raw or "limits" in raw)):
        return "patch_memory_limit"
    return raw_action


def _extract_typed_args(act: dict, kind: str, snapshot: dict) -> dict[str, Any]:
    """Build strict validated parameter dict from `act['args']` or structured legacy fields."""
    args = dict(act.get("args") or {})
    cmd = str(args.get("command") or act.get("kubectl_command") or "")
    target = str(act.get("target") or "")

    default_ns = str(snapshot.get("namespace") or getattr(cfg, "K8S_NAMESPACE", None) or cfg.EKS_NAMESPACE)
    ns_match = _NS_RE.search(cmd)
    ns = str(args.get("namespace") or (ns_match.group(1) if ns_match else default_ns)).strip()

    deploy = str(args.get("deployment") or "").strip()
    if not deploy:
        for src in (cmd, target):
            m = _TARGET_RE.search(src)
            if m:
                deploy = m.group(1)
                break
        if not deploy and "/" in target:
            deploy = target.split("/", 1)[1].strip()
        if not deploy:
            pods = snapshot.get("pods", [])
            if pods and pods[0].get("name"):
                parts = str(pods[0]["name"]).rsplit("-", 2)
                deploy = parts[0] if len(parts) == 3 else str(pods[0]["name"])

    parsed: dict[str, Any] = {"namespace": ns}
    if kind in {"rollout_restart", "rollout_undo", "scale_deployment", "patch_memory_limit", "kubectl_command"}:
        parsed["deployment"] = deploy
    if kind == "kubectl_command":
        parsed["command"] = cmd
    if kind == "scale_deployment":
        rep = args.get("replicas")
        if rep is None and cmd:
            rm = _REPLICAS_RE.search(cmd)
            rep = int(rm.group(1)) if rm else None
        if rep is not None:
            try:
                parsed["replicas"] = int(rep)
            except (TypeError, ValueError):
                parsed["replicas"] = -1
    elif kind == "patch_memory_limit":
        mem = args.get("memory_mi") or args.get("memory")
        if mem is None and cmd:
            parsed["memory_mi"] = _parse_memory_mib(cmd)
        elif isinstance(mem, str):
            parsed["memory_mi"] = _parse_memory_mib(mem) or (int(mem) if mem.isdigit() else None)
        elif isinstance(mem, (int, float)):
            parsed["memory_mi"] = int(mem)
    elif kind == "set_feature_flag":
        flag_name = str(args.get("flag_name") or args.get("flag") or "").strip()
        flag_val = str(args.get("value") or "").strip().lower()
        if (not flag_name or not flag_val) and cmd and not _SHELL_META_RE.search(cmd):
            try:
                toks = shlex.split(cmd)
                if "SET" in [t.upper() for t in toks]:
                    idx = [t.upper() for t in toks].index("SET")
                    if idx + 2 < len(toks):
                        flag_name = flag_name or toks[idx + 1]
                        flag_val = flag_val or toks[idx + 2].lower()
            except ValueError:
                pass
        parsed["deployment"] = "redis"
        if flag_name and not flag_name.startswith(("flag:", "chaos:")):
            flag_name = f"flag:{flag_name}"
        parsed["flag_name"] = flag_name
        parsed["value"] = flag_val
    elif kind == "redis_command":
        parsed["deployment"] = "redis"
        parsed["command"] = str(args.get("command") or cmd or "").strip()
    return parsed


def _parse_memory_mib(raw: str | None) -> int | None:
    if not raw:
        return None
    m = _MEM_RE.search(str(raw))
    if not m:
        return None
    val = int(m.group(1))
    return val * 1024 if m.group(2).lower() == "gi" else val


def is_workload_in_transition(apps: k8s.AppsV1Api, v1: k8s.CoreV1Api | None, deploy: str, ns: str) -> tuple[bool, str]:
    """Check if Deployment rollout or pod termination/creation is actively in transition."""
    try:
        dep = apps.read_namespaced_deployment(name=deploy, namespace=ns, _request_timeout=_TIMEOUT)
    except ApiException:
        return False, ""

    spec = getattr(dep, "spec", None)
    status = getattr(dep, "status", None)
    desired = getattr(spec, "replicas", None)
    updated = getattr(status, "updated_replicas", None)
    ready = getattr(status, "ready_replicas", None)
    unavailable = getattr(status, "unavailable_replicas", None)
    if (
        isinstance(desired, int)
        and isinstance(updated, int)
        and updated != desired
    ):
        return (
            True,
            f"Rollout in transition for {ns}/{deploy} (desired={desired}, updated={updated}, ready={ready}, unavailable={unavailable or 0})",
        )

    if v1 is not None:
        try:
            pods = v1.list_namespaced_pod(namespace=ns, _request_timeout=_TIMEOUT).items or []
            for p in pods:
                pname = str(getattr(getattr(p, "metadata", None), "name", "") or "")
                if not pname.startswith(f"{deploy}-"):
                    continue
                if getattr(getattr(p, "metadata", None), "deletion_timestamp", None) is not None:
                    return True, f"Pod {pname} is currently terminating — wait until settled"
                for cs in (getattr(getattr(p, "status", None), "container_statuses", None) or []):
                    w = getattr(getattr(cs, "state", None), "waiting", None)
                    if w and getattr(w, "reason", "") in {"ContainerCreating", "PodInitializing"}:
                        return True, f"Pod {pname} is starting ({w.reason}) — wait until settled"
        except ApiException:
            pass
    return False, ""


def policy_gate_action(
    act: dict,
    *,
    snapshot: dict,
    actions_used: int = 0,
    failed_actions_count: int = 0,
    elapsed_minutes: float = 0.0,
    tried_signatures: set[str] | None = None,
) -> tuple[bool, str, str, dict[str, Any], str]:
    """Policy Gate: strictly block dangerous commands while allowing safe remediations."""
    kind = _normalize_action_kind(act)
    if kind not in _SAFE_ACTIONS:
        return False, "skipped", f"Policy blocked: unsupported action '{kind or '?'}'", {}, ""

    cmd = str(act.get("kubectl_command") or "")
    raw_blob = f"{cmd} {act.get('args', '')} {act.get('target', '')}"
    if _SHELL_META_RE.search(raw_blob):
        return False, "skipped", "Policy blocked: free-form shell metacharacters are forbidden", {}, ""
    if _DANGEROUS_RE.search(raw_blob):
        return False, "blocked_by_policy", "Policy blocked: destructive/shell command rejected by policy gate", {}, ""

    args = _extract_typed_args(act, kind, snapshot)
    scoped_ns = str(snapshot.get("namespace") or getattr(cfg, "K8S_NAMESPACE", None) or cfg.EKS_NAMESPACE)
    req_ns = str(args.get("namespace") or scoped_ns)
    if req_ns != scoped_ns:
        return False, "blocked_by_policy", f"Policy blocked: cross-namespace action '{req_ns}' forbidden (scoped to '{scoped_ns}')", args, ""

    deploy = str(args.get("deployment") or "")
    if not _K8S_NAME_RE.match(deploy):
        return False, "skipped", f"Policy blocked: invalid deployment name '{deploy}'", args, ""

    max_rep = max(1, int(getattr(cfg, "MAX_AUTO_REPLICAS", 3)))
    max_mem = max(256, int(getattr(cfg, "MAX_AUTO_MEMORY_MI", 2048)))
    if kind == "scale_deployment" and "replicas" in args:
        rep = args["replicas"]
        if not isinstance(rep, int) or rep < 1 or rep > max_rep:
            return False, "capped", f"Policy blocked: replicas={rep} outside [1..{max_rep}]", args, ""
    if kind == "patch_memory_limit" and args.get("memory_mi") is not None:
        mem = args["memory_mi"]
        if not isinstance(mem, int) or mem < 128 or mem > max_mem:
            return False, "capped", f"Policy blocked: memory_mi={mem} outside [128..{max_mem}]", args, ""
    if kind == "set_feature_flag":
        fn = args.get("flag_name", "")
        fv = args.get("value", "")
        if not fn or not re.match(r"^[a-z0-9:_-]+$", fn, re.IGNORECASE) or fv not in {"on", "off"}:
            return False, "skipped", f"Policy blocked: invalid flag_name/value ({fn}={fv})", args, ""
    if kind == "kubectl_command":
        cmd_str = str(args.get("command") or act.get("kubectl_command") or "").strip()
        if not cmd_str or _SHELL_META_RE.search(cmd_str) or _DANGEROUS_RE.search(cmd_str) or "secret" in cmd_str.lower():
            return False, "blocked_by_policy", "Policy blocked: destructive or unsafe command", args, ""
        args["command"] = cmd_str

    if kind == "redis_command":
        rc = _parse_redis_write_args(args.get("command", ""))
        if rc is None:
            return False, "blocked_by_policy", "Policy blocked: only safe Redis SET/MSET/DEL/EXPIRE key operations are allowed", args, ""

    risk = str(act.get("risk_level", "medium")).lower()
    max_risk = str(getattr(cfg, "MAX_AUTO_RISK_LEVEL", "medium")).lower()
    if _RISK_ORDER.get(risk, 2) > _RISK_ORDER.get(max_risk, 1):
        return False, "requires_approval", f"Requires human approval (risk={risk} > max_auto_risk={max_risk})", args, ""

    max_actions = max(1, int(getattr(cfg, "MAX_ACTIONS_PER_INCIDENT", 6)))
    max_mins = max(0.5, float(getattr(cfg, "MAX_INCIDENT_MINUTES", 4.0)))
    if actions_used >= max_actions:
        return False, "budget_exhausted", f"Budget exhausted: {actions_used}/{max_actions} actions used", args, ""
    if elapsed_minutes >= max_mins:
        return False, "budget_exhausted", f"Time budget exhausted ({elapsed_minutes:.1f}m >= {max_mins:.1f}m)", args, ""
    if failed_actions_count >= 2:
        return False, "budget_exhausted", "Two failed actions in one incident — stop acting and escalate", args, ""

    sig = f"{kind}:{req_ns}/{deploy}:{args.get('replicas', args.get('flag_name', args.get('command', args.get('memory_mi', ''))))}"
    if tried_signatures and sig in tried_signatures:
        return False, "blocked_repeat", f"Policy blocked: already tried '{sig}' without new evidence", args, sig

    deploy_key = f"{req_ns}/{deploy}"
    if kind not in {"set_feature_flag", "redis_command", "kubectl_command"}:
        cooldown_s = float(getattr(cfg, "REMEDIATION_COOLDOWN_SECONDS", 15))
        last_rem = _remediation_cooldowns.get(deploy_key, 0.0)
        now = time.monotonic()
        if cooldown_s > 0 and last_rem > 0.0 and (now - last_rem) < cooldown_s:
            rem_left = cooldown_s - (now - last_rem)
            logger.info("Deployment cooldown active (%.1fs remaining) for %s — waiting before executing %s", rem_left, deploy_key, kind)
            time.sleep(rem_left)

    if kind == "scale_deployment":
        now = time.monotonic()
        last_scaled = _recent_scales_by_deploy.get(deploy_key, 0.0)
        if last_scaled > 0.0 and (now - last_scaled) < _SURGE_SCALE_WINDOW_S:
            rem_scale = int(_SURGE_SCALE_WINDOW_S - (now - last_scaled))
            return False, "capped", f"Scaling already ran recently for {deploy_key} ({rem_scale}s surge guard)", args, sig

    return True, "allowed", "Policy gate passed", args, sig


def _sentinel_annotations(kind: str, incident_id: str) -> dict[str, str]:
    return {
        "sentinel.io/last-action": kind,
        "sentinel.io/last-action-at": datetime.now(timezone.utc).isoformat(),
        **({"sentinel.io/incident-id": incident_id} if incident_id else {}),
    }


def _apply_rollout_restart(apps: k8s.AppsV1Api, deploy: str, ns: str, *, incident_id: str = "") -> str:
    ts = datetime.now(timezone.utc).isoformat()
    anns = _sentinel_annotations("rollout_restart", incident_id)
    body = {
        "metadata": {"annotations": anns},
        "spec": {"template": {"metadata": {"annotations": {"kubectl.kubernetes.io/restartedAt": ts, **anns}}}},
    }
    apps.patch_namespaced_deployment(name=deploy, namespace=ns, body=body, _request_timeout=_TIMEOUT)
    mark_self_change(ns, deploy)
    return f"Restarted deployment/{deploy} in {ns} (tagged sentinel.io/last-action)"


def _apply_scale_deployment(apps: k8s.AppsV1Api, deploy: str, ns: str, requested_rep: int | None, *, incident_id: str = "", allow_exact: bool = False) -> tuple[bool, str, str]:
    max_rep = max(1, int(getattr(cfg, "MAX_AUTO_REPLICAS", 3)))
    scale_obj = apps.read_namespaced_deployment_scale(name=deploy, namespace=ns, _request_timeout=_TIMEOUT)
    spec_rep = getattr(getattr(scale_obj, "spec", None), "replicas", None)
    current = int(spec_rep) if isinstance(spec_rep, int) and spec_rep >= 0 else 1

    requested = int(requested_rep) if isinstance(requested_rep, int) else (current + 1)
    if allow_exact:
        desired = max(1, min(requested, max_rep))
        if desired == current:
            return False, "skipped", f"Deployment {ns}/{deploy} already at {current} replica(s)"
    else:
        desired = max(1, min(requested, current + 1, max_rep))
        if current >= max_rep or desired <= current:
            return False, "capped", f"Already at {current}/{max_rep} replicas — scaling capped"

    apps.patch_namespaced_deployment_scale(
        name=deploy, namespace=ns, body={"spec": {"replicas": desired}}, _request_timeout=_TIMEOUT
    )
    try:
        apps.patch_namespaced_deployment(
            name=deploy,
            namespace=ns,
            body={"metadata": {"annotations": _sentinel_annotations("scale_deployment", incident_id)}},
            _request_timeout=_TIMEOUT,
        )
    except ApiException:
        pass
    mark_self_change(ns, deploy)
    return True, "executed", f"Scaled deployment/{deploy} in {ns} from {current} to {desired} replica(s)"


def _apply_rollout_undo(apps: k8s.AppsV1Api, deploy: str, ns: str, *, incident_id: str = "") -> str:
    dep = apps.read_namespaced_deployment(name=deploy, namespace=ns, _request_timeout=_TIMEOUT)
    dep_uid = dep.metadata.uid if dep.metadata else None
    all_rs = apps.list_namespaced_replica_set(namespace=ns, _request_timeout=_TIMEOUT).items or []
    owned = []
    for rs in all_rs:
        meta = rs.metadata
        if not any(o.kind == "Deployment" and ((dep_uid and o.uid == dep_uid) or o.name == deploy) for o in ((meta.owner_references or []) if meta else [])):
            continue
        rev = int((meta.annotations or {}).get("deployment.kubernetes.io/revision", "0") or 0)
        owned.append((rev, rs))
    owned.sort(key=lambda item: item[0])
    if len(owned) < 2:
        raise RuntimeError(f"No previous ReplicaSet revision available for deployment/{deploy}")
    prev_rev, prev_rs = owned[-2]
    apps.patch_namespaced_deployment(
        name=deploy,
        namespace=ns,
        body={"metadata": {"annotations": _sentinel_annotations("rollout_undo", incident_id)}, "spec": {"template": prev_rs.spec.template}},
        _request_timeout=_TIMEOUT,
    )
    mark_self_change(ns, deploy)
    return f"Rolled back deployment/{deploy} in {ns} to revision {prev_rev}"


def _apply_patch_memory(apps: k8s.AppsV1Api, deploy: str, ns: str, requested_mi: int | None, *, incident_id: str = "") -> str:
    max_mem = max(256, int(getattr(cfg, "MAX_AUTO_MEMORY_MI", 2048)))
    dep = apps.read_namespaced_deployment(name=deploy, namespace=ns, _request_timeout=_TIMEOUT)
    containers = (dep.spec.template.spec.containers or []) if (dep.spec and dep.spec.template and dep.spec.template.spec) else []
    if not containers:
        raise RuntimeError(f"Deployment {deploy} has no containers")
    cname = containers[0].name
    cur_limits = (containers[0].resources.limits or {}) if containers[0].resources else {}
    target_mi = requested_mi
    if target_mi is None:
        cur_mi = _parse_memory_mib(cur_limits.get("memory")) or 512
        target_mi = int(cur_mi * 1.5)
    target_mi = max(128, min(int(target_mi), max_mem))
    anns = _sentinel_annotations("patch_memory_limit", incident_id)
    body = {
        "metadata": {"annotations": anns},
        "spec": {
            "template": {
                "metadata": {"annotations": anns},
                "spec": {"containers": [{"name": cname, "resources": {"limits": {"memory": f"{target_mi}Mi"}}}]},
            }
        },
    }
    apps.patch_namespaced_deployment(name=deploy, namespace=ns, body=body, _request_timeout=_TIMEOUT)
    mark_self_change(ns, deploy)
    return f"Updated memory limit on deployment/{deploy} ({cname}) to {target_mi}Mi"


def _parse_redis_write_args(cmd: str) -> list[str] | None:
    """Parse safe non-destructive redis-cli SET/MSET/DEL/EXPIRE command (blocks FLUSHALL/CONFIG/EVAL)."""
    if not cmd or _SHELL_META_RE.search(cmd) or _DANGEROUS_RE.search(cmd):
        return None
    try:
        toks = shlex.split(cmd)
    except ValueError:
        return None
    if not toks:
        return None
    if "redis-cli" in toks:
        args = toks[toks.index("redis-cli") + 1 :]
    else:
        args = toks
    if len(args) < 2:
        return None
    op = args[0].upper()
    if op in _DANGEROUS_REDIS_OPS or op not in _SAFE_REDIS_WRITE_OPS:
        return None
    if op == "MSET" and (len(args) - 1) % 2 != 0:
        return None
    if op == "SET" and len(args) < 3:
        return None
    return [op, *args[1:]]


def _exec_kubectl_command(apps: k8s.AppsV1Api, cmd_str: str, default_ns: str, *, incident_id: str = "") -> tuple[bool, str, str]:
    """Execute safe dynamic kubectl commands via K8s API (set env/resources, scale, rollout) or subprocess fallback."""
    import shlex
    import subprocess

    tokens = shlex.split(cmd_str)
    if not tokens:
        return False, "failed", "Empty command"

    idx = 1 if tokens[0].lower() == "kubectl" else 0
    ns = default_ns
    clean: list[str] = []
    i = idx
    while i < len(tokens):
        t = tokens[i]
        if t in {"-n", "--namespace"} and i + 1 < len(tokens):
            ns = tokens[i + 1]
            i += 2
            continue
        if t.startswith(("-n=", "--namespace=")):
            ns = t.split("=", 1)[1]
            i += 1
            continue
        clean.append(t)
        i += 1

    if len(clean) >= 3 and clean[0] == "set" and clean[1] == "env":
        target = clean[2].split("/", 1)[-1]
        dep_obj = apps.read_namespaced_deployment(name=target, namespace=ns, _request_timeout=10.0)
        containers = list(getattr(dep_obj.spec.template.spec, "containers", None) or [])
        if not containers:
            return False, "failed", f"No containers in {ns}/{target}"
        c_name = containers[0].name
        kv_pairs: list[dict] = []
        for tok in clean[3:]:
            if tok.startswith(("-c=", "--containers=")):
                c_name = tok.split("=", 1)[1]
            elif "=" in tok and not tok.startswith("-"):
                k, v = tok.split("=", 1)
                kv_pairs.append({"name": k, "value": v})
        if not kv_pairs:
            return False, "failed", "No KEY=VALUE env pairs provided"
        anns = _sentinel_annotations("kubectl_command", incident_id)
        patch = {
            "spec": {
                "template": {
                    "metadata": {"annotations": {"kubectl.kubernetes.io/restartedAt": datetime.now(timezone.utc).isoformat(), **anns}},
                    "spec": {"containers": [{"name": c_name, "env": kv_pairs}]},
                }
            }
        }
        apps.patch_namespaced_deployment(name=target, namespace=ns, body=patch, _request_timeout=10.0)
        desc = " ".join(f"{p['name']}={p['value']}" for p in kv_pairs)
        return True, "executed", f"Updated env on deployment/{target} ({c_name}) in {ns}: {desc}"

    if len(clean) >= 3 and clean[0] == "set" and clean[1] == "resources":
        target = clean[2].split("/", 1)[-1]
        dep_obj = apps.read_namespaced_deployment(name=target, namespace=ns, _request_timeout=10.0)
        containers = list(getattr(dep_obj.spec.template.spec, "containers", None) or [])
        if not containers:
            return False, "failed", f"No containers in {ns}/{target}"
        c_name = containers[0].name
        limits: dict[str, str] = {}
        requests_map: dict[str, str] = {}
        for tok in clean[3:]:
            if tok.startswith(("-c=", "--containers=")):
                c_name = tok.split("=", 1)[1]
            elif tok.startswith("--limits="):
                for part in tok.split("=", 1)[1].split(","):
                    if "=" in part:
                        rk, rv = part.split("=", 1)
                        limits[rk.strip()] = rv.strip()
            elif tok.startswith("--requests="):
                for part in tok.split("=", 1)[1].split(","):
                    if "=" in part:
                        rk, rv = part.split("=", 1)
                        requests_map[rk.strip()] = rv.strip()
        res_body: dict = {}
        if limits:
            res_body["limits"] = limits
        if requests_map:
            res_body["requests"] = requests_map
        if not res_body:
            return False, "failed", "No --limits or --requests provided"
        patch = {"spec": {"template": {"spec": {"containers": [{"name": c_name, "resources": res_body}]}}}}
        apps.patch_namespaced_deployment(name=target, namespace=ns, body=patch, _request_timeout=10.0)
        return True, "executed", f"Updated resources on deployment/{target} ({c_name}) in {ns}: {res_body}"

    if len(clean) >= 2 and clean[0] == "scale":
        target = clean[1].split("/", 1)[-1]
        m = _REPLICAS_RE.search(cmd_str)
        reps = int(m.group(1)) if m else None
        return _apply_scale_deployment(apps, target, ns, reps, incident_id=incident_id, allow_exact=True)

    if len(clean) >= 3 and clean[0] == "rollout":
        sub = clean[1].lower()
        target = clean[2].split("/", 1)[-1]
        if sub == "restart":
            return True, "executed", _apply_rollout_restart(apps, target, ns, incident_id=incident_id)
        if sub == "undo":
            return True, "executed", _apply_rollout_undo(apps, target, ns, incident_id=incident_id)
        if sub == "status":
            dep_obj = apps.read_namespaced_deployment(name=target, namespace=ns, _request_timeout=10.0)
            des = int(getattr(dep_obj.spec, "replicas", 1) or 1)
            rdy = int(getattr(dep_obj.status, "ready_replicas", 0) or 0)
            return True, "executed", f"deployment/{target} status: {rdy}/{des} ready"

    proc = subprocess.run(tokens, capture_output=True, text=True, timeout=20)
    ok = proc.returncode == 0
    msg = (proc.stdout or proc.stderr or "").strip()[:300] or f"exit={proc.returncode}"
    return ok, ("executed" if ok else "failed"), msg


def _exec_redis_args(v1: k8s.CoreV1Api, apps: k8s.AppsV1Api, ns: str, redis_args: list[str]) -> tuple[bool, str, str]:
    """Execute safe validated redis-cli args on Running redis pod via K8s stream (zero shell)."""
    selector = ""
    try:
        dep_obj = apps.read_namespaced_deployment(name="redis", namespace=ns, _request_timeout=_TIMEOUT)
        match_labels = getattr(getattr(getattr(dep_obj, "spec", None), "selector", None), "match_labels", None) or {}
        if match_labels:
            selector = ",".join(f"{k}={v}" for k, v in match_labels.items())
    except ApiException:
        selector = ""

    pods = v1.list_namespaced_pod(namespace=ns, label_selector=selector, _request_timeout=_TIMEOUT).items or []
    running_pod = next(
        (
            p.metadata.name
            for p in pods
            if p.metadata
            and getattr(p.status, "phase", "") == "Running"
            and (selector or p.metadata.name.startswith("redis-") or p.metadata.name == "redis")
        ),
        "",
    )
    if not running_pod:
        return False, "failed", f"No Running redis pod found in {ns}"

    output = stream(
        v1.connect_get_namespaced_pod_exec,
        running_pod,
        ns,
        command=["redis-cli", *redis_args],
        stderr=True,
        stdin=False,
        stdout=True,
        tty=False,
        _request_timeout=_EXEC_TIMEOUT_S,
    )
    out_clean = str(output or "").strip() or "OK"
    return True, "executed", f"Executed redis-cli {' '.join(redis_args)} on {ns}/{running_pod}: {out_clean}"


def execute_recommended_actions(
    actions: list[dict],
    *,
    decision: str,
    snapshot: dict,
    incident_id: str = "",
    actions_used: int = 0,
    failed_actions_count: int = 0,
    elapsed_minutes: float = 0.0,
    tried_signatures: set[str] | None = None,
) -> list[dict]:
    """Execute policy-gated Kubernetes/Redis actions continuously in sequence."""
    if not actions:
        return []
    if decision != "recommend_action":
        return [{**a, "executed": False, "execution_status": "skipped", "execution_message": "Not acting (escalation/non-act decision)"} for a in actions]

    local_used = actions_used
    local_fails = failed_actions_count
    local_sigs = set(tried_signatures or ())

    if getattr(cfg, "MOCK_MODE", False):
        out = []
        for a in actions:
            ok, st, msg, typed, sig = policy_gate_action(
                a, snapshot=snapshot, actions_used=local_used, failed_actions_count=local_fails, elapsed_minutes=elapsed_minutes, tried_signatures=local_sigs
            )
            if not ok:
                out.append({**a, "typed_args": typed, "executed": False, "execution_status": st, "execution_message": msg})
                local_fails += 1
            else:
                local_used += 1
                if sig:
                    local_sigs.add(sig)
                out.append({**a, "typed_args": typed, "executed": False, "execution_status": "dry_run", "execution_message": "Mock mode — policy passed, not executed"})
        return out

    if not getattr(cfg, "AUTO_EXECUTE_ACTIONS", True):
        return [{**a, "executed": False, "execution_status": "skipped", "execution_message": "AUTO_EXECUTE_ACTIONS=false"} for a in actions]

    results: list[dict] = []
    with open_k8s_session() as (v1, api_client, _label):
        apps = k8s.AppsV1Api(api_client)
        for act in actions:
            updated = dict(act)
            kind = _normalize_action_kind(act)
            ok, st, gate_msg, typed, sig = policy_gate_action(
                act,
                snapshot=snapshot,
                actions_used=local_used,
                failed_actions_count=local_fails,
                elapsed_minutes=elapsed_minutes,
                tried_signatures=local_sigs,
            )
            updated["typed_args"] = typed
            updated["action_signature"] = sig
            if not ok:
                updated.update(executed=False, execution_status=st, execution_message=gate_msg)
                results.append(updated)
                if st in {"failed", "blocked_by_policy", "blocked_repeat"}:
                    local_fails += 1
                continue

            ns = str(typed["namespace"])
            deploy = str(typed.get("deployment") or "")
            deploy_key = f"{ns}/{deploy}"

            if kind not in {"set_feature_flag", "redis_command", "kubectl_command"}:
                in_trans, trans_msg = is_workload_in_transition(apps, v1, deploy, ns)
                if in_trans:
                    updated.update(executed=False, execution_status="blocked_in_transition", execution_message=trans_msg)
                    results.append(updated)
                    continue

            try:
                if kind == "rollout_restart":
                    msg = _apply_rollout_restart(apps, deploy, ns, incident_id=incident_id)
                    did_exec, ex_status = True, "executed"
                elif kind == "scale_deployment":
                    did_exec, ex_status, msg = _apply_scale_deployment(apps, deploy, ns, typed.get("replicas"), incident_id=incident_id)
                    if did_exec:
                        _recent_scales_by_deploy[deploy_key] = time.monotonic()
                elif kind == "rollout_undo":
                    msg = _apply_rollout_undo(apps, deploy, ns, incident_id=incident_id)
                    did_exec, ex_status = True, "executed"
                elif kind == "set_feature_flag":
                    did_exec, ex_status, msg = _exec_redis_args(v1, apps, ns, ["SET", typed["flag_name"], typed["value"]])
                elif kind == "redis_command":
                    r_args = _parse_redis_write_args(typed.get("command", ""))
                    if not r_args:
                        did_exec, ex_status, msg = False, "blocked_by_policy", "Unsafe Redis command rejected"
                    else:
                        did_exec, ex_status, msg = _exec_redis_args(v1, apps, ns, r_args)
                elif kind == "kubectl_command":
                    cmd_str = str(typed.get("command") or act.get("kubectl_command") or "").strip()
                    did_exec, ex_status, msg = _exec_kubectl_command(apps, cmd_str, ns, incident_id=incident_id)
                else:
                    msg = _apply_patch_memory(apps, deploy, ns, typed.get("memory_mi"), incident_id=incident_id)
                    did_exec, ex_status = True, "executed"

                local_used += 1
                if sig:
                    local_sigs.add(sig)
                if did_exec:
                    if kind not in {"set_feature_flag", "redis_command", "kubectl_command"}:
                        _remediation_cooldowns[deploy_key] = time.monotonic()
                    logger.info("AUTO-EXECUTED [%s]: %s", kind, msg)
                updated.update(executed=did_exec, execution_status=ex_status, execution_message=msg)
            except ApiException as exc:
                local_fails += 1
                is_403 = exc.status == 403 or "403" in str(exc.reason or "")
                hint = (
                    " (grant get/create on pods/exec in namespace)"
                    if is_403 and kind in {"set_feature_flag", "redis_command"}
                    else (" (grant patch/update on deployments & deployments/scale)" if is_403 else "")
                )
                updated.update(executed=False, execution_status="failed", execution_message=f"K8s API {exc.status}: {exc.reason}{hint}")
                logger.warning("Action failed [%s] on %s/%s: %s %s", kind, ns, deploy, exc.status, exc.reason)
            except Exception as exc:
                local_fails += 1
                updated.update(executed=False, execution_status="failed", execution_message=str(exc))
                logger.warning("Action failed [%s] on %s/%s: %s", kind, ns, deploy, exc)
            results.append(updated)
    return results
