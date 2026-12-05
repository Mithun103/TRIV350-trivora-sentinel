"""Direct per-pod live telemetry collector (Kubernetes metrics + cgroup + HTTP /metrics).

Zero external Prometheus server required:
- Collects real-time per-pod CPU (millicores) & Memory (MiB) from Linux cgroups
  when Kubernetes Metrics Server returns 403/404 or reports zero.
- Scrapes each HTTP pod's own `/metrics` exposition endpoint directly inside the
  container (RPS, 2xx/4xx/5xx error rate, latency, in-flight, DB pool, FDs, orders).
"""

from __future__ import annotations

import logging
import math
import re
import threading
import time
from typing import Any

from kubernetes import client as k8s
from kubernetes.stream import stream

logger = logging.getLogger(__name__)

_METRIC_LINE_RE = re.compile(
    r"^([a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{([^}]*)\})?\s+([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?|NaN|[+-]?Inf)"
)
_LABEL_RE = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)="((?:\\.|[^"])*)"')
_MARKER = "___SENTINEL_APP_METRICS___"

_NEGATIVE_APP_TTL_S = 60.0
_BOILERPLATE_PREFIXES = (
    "python_gc_",
    "python_info",
    "process_virtual_memory",
    "process_start_time",
    "process_cpu_seconds",
    "process_resident_memory",
    "process_open_fds",
    "process_max_fds",
)

_state_lock = threading.Lock()
_prev_cgroup: dict[str, tuple[float, int]] = {}
_prev_app: dict[str, dict[str, Any]] = {}
_skip_app_until: dict[str, float] = {}


def reset_collector_state() -> None:
    """Clear delta history and negative cache (useful in tests)."""
    with _state_lock:
        _prev_cgroup.clear()
        _prev_app.clear()
        _skip_app_until.clear()


def parse_exposition_text(raw_text: str) -> list[tuple[str, dict[str, str], float]]:
    """Parse `/metrics` text lines into `(name, labels, value)`."""
    samples: list[tuple[str, dict[str, str], float]] = []
    for line in (raw_text or "").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        m = _METRIC_LINE_RE.match(s)
        if not m:
            continue
        name, raw_labels, raw_val = m.group(1), m.group(2) or "", m.group(3)
        try:
            val = float(raw_val)
        except ValueError:
            continue
        if not math.isfinite(val):
            continue
        labels = {lm.group(1): lm.group(2) for lm in _LABEL_RE.finditer(raw_labels)} if raw_labels else {}
        samples.append((name, labels, val))
    return samples


def _parse_cgroup_block(raw_cg: str) -> tuple[float | None, int | None]:
    """Return `(memory_mib, cpu_usec)` from cgroup v2 or v1 files."""
    mem_bytes: float | None = None
    cpu_usec: int | None = None
    for line in (raw_cg or "").splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("MEM_B="):
            try:
                mem_bytes = float(s.split("=", 1)[1])
            except ValueError:
                pass
        elif s.startswith("usage_usec "):
            try:
                cpu_usec = int(float(s.split(None, 1)[1]))
            except ValueError:
                pass
        elif s.startswith("CPU_NS="):
            try:
                cpu_usec = int(float(s.split("=", 1)[1]) / 1000.0)
            except ValueError:
                pass
    mem_mi = round(mem_bytes / (1024.0 * 1024.0), 1) if mem_bytes is not None else None
    return mem_mi, cpu_usec


def _fetch_pod_probe_blob(v1: k8s.CoreV1Api | None, ns: str, pod: dict) -> str | None:
    """Run one read-only pod exec to fetch cgroup CPU/mem and optional local HTTP `/metrics`."""
    if v1 is None:
        return None
    pname = str(pod.get("name") or "")
    if not pname:
        return None

    ports = [int(p) for p in (pod.get("ports") or []) if p and int(p) != 6379]
    port = int(pod.get("scrape_port") or (ports[0] if ports else 8000))
    path = "/" + str(pod.get("scrape_path") or "metrics").lstrip("/")
    now = time.monotonic()
    with _state_lock:
        try_http = bool(ports or pname.startswith(("shop", "payment", "api", "app"))) and (_skip_app_until.get(pname, 0.0) <= now)

    cg_cmd = (
        "M=$(cat /sys/fs/cgroup/memory.current 2>/dev/null || cat /sys/fs/cgroup/memory/memory.usage_in_bytes 2>/dev/null); "
        "[ -n \"$M\" ] && echo \"MEM_B=$M\"; "
        "grep '^usage_usec ' /sys/fs/cgroup/cpu.stat 2>/dev/null || "
        "{ C=$(cat /sys/fs/cgroup/cpuacct/cpuacct.usage 2>/dev/null); [ -n \"$C\" ] && echo \"CPU_NS=$C\"; }"
    )
    if try_http:
        py = (
            "import urllib.request; "
            f"print(urllib.request.urlopen('http://127.0.0.1:{port}{path}', timeout=1.5).read().decode())"
        )
        shell_cmd = f"{cg_cmd}; echo '{_MARKER}'; python3 -c \"{py}\" 2>/dev/null || true"
    else:
        shell_cmd = cg_cmd

    try:
        out = stream(
            v1.connect_get_namespaced_pod_exec,
            pname,
            ns,
            command=["sh", "-c", shell_cmd],
            stderr=False,
            stdin=False,
            stdout=True,
            tty=False,
            _request_timeout=3,
        )
        text = str(out or "")
        if try_http and _MARKER in text:
            app_part = text.split(_MARKER, 1)[1].strip()
            if not app_part:
                with _state_lock:
                    _skip_app_until[pname] = now + _NEGATIVE_APP_TTL_S
        return text
    except Exception:
        with _state_lock:
            _skip_app_until[pname] = now + _NEGATIVE_APP_TTL_S
        return None


def _extract_app_signals(pod_name: str, samples: list[tuple[str, dict[str, str], float]]) -> dict[str, Any]:
    now = time.monotonic()
    total_req = 0.0
    req_2xx = 0.0
    req_4xx = 0.0
    req_5xx = 0.0
    dur_sum = 0.0
    dur_cnt = 0.0
    in_flight: float | None = None
    proc_cpu_s: float | None = None
    proc_rss_bytes: float | None = None
    open_fds: float | None = None
    max_fds: float | None = None
    pool_in_use: float | None = None
    pool_size: float | None = None
    pool_pct_direct: float | None = None
    pool_timeouts: float | None = None
    pool_wait_sum = 0.0
    pool_wait_cnt = 0.0
    orders_total: float | None = None
    load_shed_total: float | None = None
    payment_outcomes: dict[str, int] = {}
    app_version = ""
    queue_lag: float | None = None
    ephemeral_pct: float | None = None
    custom: dict[str, float] = {}

    for name, labels, val in samples:
        nl = name.lower()
        ep = str(labels.get("endpoint") or labels.get("path") or "")
        if nl == "process_cpu_seconds_total":
            proc_cpu_s = val
        elif nl == "process_resident_memory_bytes":
            proc_rss_bytes = val
        elif nl == "process_open_fds":
            open_fds = val
        elif nl == "process_max_fds":
            max_fds = val
        elif nl in {"http_requests_in_flight", "in_flight_requests"}:
            in_flight = val
        elif nl.endswith(("requests_total", "http_requests_total", "starlette_requests_total")) and not nl.endswith("_created"):
            code = str(labels.get("status") or labels.get("status_code") or labels.get("code") or "")
            total_req += val
            if code.startswith("5"):
                req_5xx += val
            elif code.startswith("4"):
                req_4xx += val
            elif code.startswith(("2", "3")):
                req_2xx += val
        elif nl.endswith(("request_duration_seconds_sum", "latency_seconds_sum")):
            if ep not in {"/health", "/metrics"}:
                dur_sum += val
        elif nl.endswith(("request_duration_seconds_count", "latency_seconds_count")):
            if ep not in {"/health", "/metrics"}:
                dur_cnt += val
        elif nl in {"db_pool_timeouts_total"}:
            pool_timeouts = val
        elif nl == "db_pool_wait_seconds_sum":
            pool_wait_sum = val
        elif nl == "db_pool_wait_seconds_count":
            pool_wait_cnt = val
        elif "pool" in nl and any(k in nl for k in ("in_use", "active", "used", "checked_out")):
            pool_in_use = (pool_in_use or 0.0) + val
        elif "pool" in nl and any(k in nl for k in ("size", "capacity", "max")):
            pool_size = (pool_size or 0.0) + val
        elif "pool" in nl and any(k in nl for k in ("pct", "percent", "utilization", "ratio")):
            pool_pct_direct = val * 100.0 if ("ratio" in nl and val <= 1.0) else val
        elif nl == "orders_written_total":
            orders_total = val
        elif nl == "load_shed_total":
            load_shed_total = val
        elif nl == "payment_calls_total":
            oc = str(labels.get("outcome") or "total")
            payment_outcomes[oc] = payment_outcomes.get(oc, 0) + int(val)
        elif nl == "app_build_info" and labels.get("version"):
            app_version = str(labels["version"])
        elif any(k in nl for k in ("queue_lag", "consumer_lag")):
            queue_lag = max(queue_lag or 0.0, val)
        elif "ephemeral" in nl and ("pct" in nl or "percent" in nl):
            ephemeral_pct = val

        if (
            len(custom) < 10
            and not nl.startswith(_BOILERPLATE_PREFIXES)
            and not nl.endswith(("_bucket", "_created", "_sum", "_count"))
            and nl not in {"app_build_info"}
            and not labels
        ):
            custom[name] = round(val, 3)

    with _state_lock:
        prev = _prev_app.get(pod_name)
        _prev_app[pod_name] = {
            "ts": now,
            "cpu_s": proc_cpu_s,
            "req": total_req,
            "req_5xx": req_5xx,
            "dur_sum": dur_sum,
            "dur_cnt": dur_cnt,
            "pw_sum": pool_wait_sum,
            "pw_cnt": pool_wait_cnt,
            "orders": orders_total,
        }

    dt = max(0.5, now - prev["ts"]) if prev else 0.0
    proc_cpu_m: float | None = None
    rps = 0.0
    orders_rps = 0.0
    err_5xx_delta = 0
    avg_lat_ms = 0.0
    db_wait_ms = 0.0
    if prev and dt > 0.5:
        if proc_cpu_s is not None and prev.get("cpu_s") is not None and proc_cpu_s >= prev["cpu_s"]:
            proc_cpu_m = round(((proc_cpu_s - prev["cpu_s"]) / dt) * 1000.0, 1)
        if total_req >= prev.get("req", 0.0):
            rps = round((total_req - prev.get("req", 0.0)) / dt, 2)
        if req_5xx >= prev.get("req_5xx", 0.0):
            err_5xx_delta = int(round(req_5xx - prev.get("req_5xx", 0.0)))
        if orders_total is not None and prev.get("orders") is not None and orders_total >= prev["orders"]:
            orders_rps = round((orders_total - prev["orders"]) / dt, 2)
        d_cnt = dur_cnt - prev.get("dur_cnt", 0.0)
        d_sum = dur_sum - prev.get("dur_sum", 0.0)
        if d_cnt > 0 and d_sum >= 0:
            avg_lat_ms = round((d_sum / d_cnt) * 1000.0, 2)
        pw_c = pool_wait_cnt - prev.get("pw_cnt", 0.0)
        pw_s = pool_wait_sum - prev.get("pw_sum", 0.0)
        if pw_c > 0 and pw_s >= 0:
            db_wait_ms = round((pw_s / pw_c) * 1000.0, 2)
    else:
        if dur_cnt > 0 and dur_sum >= 0:
            avg_lat_ms = round((dur_sum / dur_cnt) * 1000.0, 2)
        if pool_wait_cnt > 0 and pool_wait_sum > 0:
            db_wait_ms = round((pool_wait_sum / pool_wait_cnt) * 1000.0, 2)

    rss_mi = round(proc_rss_bytes / (1024.0 * 1024.0), 1) if proc_rss_bytes is not None else None
    fd_pct = round((open_fds / max_fds) * 100.0, 1) if (open_fds is not None and max_fds and max_fds > 0) else None
    db_pct: float | None = None
    if pool_pct_direct is not None:
        db_pct = round(pool_pct_direct, 1)
    elif pool_in_use is not None and pool_size and pool_size > 0:
        db_pct = round((pool_in_use / pool_size) * 100.0, 1)

    err_rate_pct = round((req_5xx / total_req) * 100.0, 2) if total_req > 0 else 0.0
    return {
        "pod": pod_name,
        "version": app_version,
        "cpu_m": proc_cpu_m,
        "mem_mi": rss_mi,
        "rps": rps,
        "in_flight": int(in_flight) if in_flight is not None else 0,
        "total_requests": int(total_req),
        "requests_2xx": int(req_2xx),
        "requests_4xx": int(req_4xx),
        "requests_5xx": int(req_5xx),
        "err_5xx_delta": err_5xx_delta,
        "error_rate_pct": err_rate_pct,
        "latency_ms": avg_lat_ms,
        "open_fds": int(open_fds) if open_fds is not None else None,
        "max_fds": int(max_fds) if max_fds is not None else None,
        "fd_pct": fd_pct,
        "db_pool_in_use": round(pool_in_use, 1) if pool_in_use is not None else None,
        "db_pool_size": round(pool_size, 1) if pool_size is not None else None,
        "db_pool_pct": db_pct,
        "db_pool_timeouts": int(pool_timeouts) if pool_timeouts is not None else 0,
        "db_wait_ms": db_wait_ms,
        "orders_total": int(orders_total) if orders_total is not None else None,
        "orders_rps": orders_rps,
        "load_shed_total": int(load_shed_total) if load_shed_total is not None else None,
        "payment_outcomes": payment_outcomes,
        "queue_lag_s": round(queue_lag, 1) if queue_lag is not None else None,
        "ephemeral_storage_pct": round(ephemeral_pct, 1) if ephemeral_pct is not None else None,
        "gauges": custom,
    }


def _compute_cgroup_cpu_m(pod_name: str, cpu_usec: int | None) -> float | None:
    if cpu_usec is None:
        return None
    now = time.monotonic()
    with _state_lock:
        prev = _prev_cgroup.get(pod_name)
        _prev_cgroup[pod_name] = (now, cpu_usec)
    if not prev:
        return None
    dt = now - prev[0]
    du = cpu_usec - prev[1]
    if dt <= 0.4 or du < 0:
        return None
    # usage_usec in microseconds -> millicores = (du / 1e6 / dt) * 1000 = du / (dt * 1000)
    return round(du / (dt * 1000.0), 1)


def collect_pod_live_telemetry(
    v1: k8s.CoreV1Api | None,
    pods: list[dict],
    namespace: str,
    existing_metrics: list[dict],
) -> tuple[dict[str, Any], list[dict]]:
    """Collect per-pod live CPU, Memory (cgroups), and local HTTP `/metrics` telemetry."""
    ms_broken = bool(existing_metrics and isinstance(existing_metrics[0], dict) and "error" in existing_metrics[0])
    by_pod: dict[str, dict] = {} if ms_broken else {
        str(m.get("pod")): m for m in existing_metrics if isinstance(m, dict) and m.get("pod") and "error" not in m
    }

    per_pod: dict[str, dict[str, Any]] = {}
    used_live_cgroup = False

    for pod in pods:
        if pod.get("phase") != "Running" or pod.get("terminating"):
            continue
        pname = str(pod.get("name") or "")
        if not pname:
            continue

        blob = _fetch_pod_probe_blob(v1, namespace, pod)
        if not blob:
            continue

        cg_part, _, app_part = blob.partition(_MARKER)
        cg_mem_mi, cg_cpu_usec = _parse_cgroup_block(cg_part)
        cg_cpu_m = _compute_cgroup_cpu_m(pname, cg_cpu_usec)

        sig: dict[str, Any] = {"pod": pname}
        if app_part.strip():
            samples = parse_exposition_text(app_part)
            if samples:
                sig = _extract_app_signals(pname, samples)

        cpu_m = cg_cpu_m if cg_cpu_m is not None else sig.get("cpu_m")
        mem_mi = cg_mem_mi if cg_mem_mi is not None else sig.get("mem_mi")
        if cpu_m is not None:
            sig["cpu_m"] = cpu_m
        if mem_mi is not None:
            sig["mem_mi"] = mem_mi

        if sig.get("rps") is not None or sig.get("total_requests") is not None or cpu_m is not None or mem_mi is not None:
            per_pod[pname] = sig

        cur = by_pod.get(pname)
        needs_fill = ms_broken or cur is None or all(
            str(c.get("cpu", "0m")) in {"0", "0m", "0n", ""} and str(c.get("memory", "0Mi")) in {"0", "0Mi", "0Ki", ""}
            for c in (cur.get("containers") or [])
        )
        if needs_fill and (cpu_m is not None or mem_mi is not None):
            used_live_cgroup = True
            c_name = (pod.get("containers") or [{}])[0].get("name") or pname.rsplit("-", 2)[0]
            by_pod[pname] = {
                "pod": pname,
                "source": "live-pod-cgroup",
                "containers": [
                    {
                        "name": c_name,
                        "cpu": f"{cpu_m:.1f}m" if cpu_m is not None else "0m",
                        "memory": f"{mem_mi:.0f}Mi" if mem_mi is not None else "0Mi",
                    }
                ],
            }

    merged_metrics = list(by_pod.values()) if by_pod else existing_metrics
    if not per_pod:
        return {}, merged_metrics

    app_pods = [p for p in per_pod.values() if p.get("total_requests") is not None]
    pool_vals = [p for p in app_pods if p.get("db_pool_pct") is not None]
    fd_vals = [p for p in app_pods if p.get("fd_pct") is not None]
    lag_vals = [p["queue_lag_s"] for p in app_pods if p.get("queue_lag_s") is not None]
    disk_vals = [p["ephemeral_storage_pct"] for p in app_pods if p.get("ephemeral_storage_pct") is not None]

    app_metrics: dict[str, Any] = {
        "metrics_source": "live-pod-telemetry" if used_live_cgroup else "metrics-server",
        "per_pod": per_pod,
    }
    if app_pods:
        total_req = sum(int(p.get("total_requests") or 0) for p in app_pods)
        req_5xx = sum(int(p.get("requests_5xx") or 0) for p in app_pods)
        lats = [float(p["latency_ms"]) for p in app_pods if p.get("latency_ms")]
        app_metrics["http"] = {
            "rps": round(sum(float(p.get("rps") or 0.0) for p in app_pods), 2),
            "in_flight": sum(int(p.get("in_flight") or 0) for p in app_pods),
            "total_requests": total_req,
            "requests_2xx": sum(int(p.get("requests_2xx") or 0) for p in app_pods),
            "requests_4xx": sum(int(p.get("requests_4xx") or 0) for p in app_pods),
            "requests_5xx": req_5xx,
            "error_rate_pct": round((req_5xx / total_req) * 100.0, 2) if total_req > 0 else 0.0,
            "avg_latency_ms": round(sum(lats) / len(lats), 2) if lats else 0.0,
        }
    if pool_vals:
        top_pool = max(pool_vals, key=lambda x: x["db_pool_pct"] or 0.0)
        app_metrics["db_pool_pct"] = top_pool["db_pool_pct"]
        app_metrics["db_pool"] = {
            "in_use": top_pool["db_pool_in_use"],
            "size": top_pool["db_pool_size"],
            "pct": top_pool["db_pool_pct"],
            "timeouts": sum(int(p.get("db_pool_timeouts") or 0) for p in pool_vals),
            "wait_ms": max(float(p.get("db_wait_ms") or 0.0) for p in pool_vals),
        }
    if fd_vals:
        app_metrics["fd_usage_pct"] = max(float(p["fd_pct"]) for p in fd_vals if p.get("fd_pct") is not None)
    if lag_vals:
        app_metrics["queue_lag_s"] = max(lag_vals)
    if disk_vals:
        app_metrics["ephemeral_storage_pct"] = max(disk_vals)

    return app_metrics, merged_metrics
