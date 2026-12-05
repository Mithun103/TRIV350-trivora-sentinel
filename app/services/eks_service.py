"""Kubernetes telemetry service — supports AWS EKS, EC2 K3s, kubeconfig, and Mock Mode.

collect() is synchronous. Call it from async code via asyncio.to_thread().
Metrics require the Kubernetes Metrics Server addon in the cluster (bundled in K3s).

If MOCK_MODE is enabled in config, returns mock data instead of real cluster data.
"""

from __future__ import annotations

import base64
import contextlib
import logging
import os
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

import boto3
import requests
from botocore.config import Config as BotoConfig
from botocore.exceptions import BotoCoreError, ClientError
from kubernetes import client as k8s
from kubernetes import config as k8s_config
from kubernetes.client.rest import ApiException

import app.config as cfg
from app.services.mock_data import generate_mock_snapshot
from app.services.pod_telemetry import collect_pod_live_telemetry

logger = logging.getLogger(__name__)

_BOTO    = BotoConfig(retries={"max_attempts": 1}, connect_timeout=5, read_timeout=20)
_TIMEOUT = (5, 30)   # (connect_s, read_s) for every k8s call

# Cluster-endpoint cache — avoids a DescribeCluster call on every poll cycle.
_cache_lock: threading.Lock = threading.Lock()
_endpoint_cache: dict[str, tuple[float, "_Endpoint"]] = {}
_ENDPOINT_TTL = 600.0  # seconds


# ---------------------------------------------------------------------------
# Internal types
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _Endpoint:
    url:    str
    ca_b64: str


@dataclass
class Snapshot:
    collected_at: str
    cluster:      str
    namespace:    str
    pods:         list[dict]
    logs:         list[dict]
    metrics:      list[dict]
    events:       list[dict]
    probe:        dict = field(default_factory=dict)
    nodes:        list[dict] = field(default_factory=list)
    app_metrics:  dict = field(default_factory=dict)
    warnings:     list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# AWS — session + EKS bearer token
# ---------------------------------------------------------------------------

def _build_session() -> boto3.Session:
    return boto3.Session(
        aws_access_key_id=cfg.AWS_ACCESS_KEY_ID,
        aws_secret_access_key=cfg.AWS_SECRET_ACCESS_KEY,
        aws_session_token=cfg.AWS_SESSION_TOKEN,
        region_name=cfg.AWS_REGION,
    )


def _build_eks_token(session: boto3.Session) -> str:
    """Presign a STS GetCallerIdentity URL — same flow as `aws eks get-token`."""
    sts = session.client("sts", region_name=cfg.AWS_REGION, config=_BOTO)

    def _grab(params, context, **_):
        if "x-k8s-aws-id" in params:
            context["x-k8s-aws-id"] = params.pop("x-k8s-aws-id")

    def _inject(request, **_):
        if "x-k8s-aws-id" in request.context:
            request.headers["x-k8s-aws-id"] = request.context["x-k8s-aws-id"]

    sts.meta.events.register("provide-client-params.sts.GetCallerIdentity", _grab)
    sts.meta.events.register("before-sign.sts.GetCallerIdentity", _inject)
    try:
        presigned = sts.generate_presigned_url(
            "get_caller_identity",
            Params={"x-k8s-aws-id": cfg.EKS_CLUSTER_NAME},
            ExpiresIn=60,
            HttpMethod="GET",
        )
    finally:
        sts.meta.events.unregister("provide-client-params.sts.GetCallerIdentity", _grab)
        sts.meta.events.unregister("before-sign.sts.GetCallerIdentity", _inject)

    encoded = base64.urlsafe_b64encode(presigned.encode()).decode().rstrip("=")
    return "k8s-aws-v1." + encoded


def _get_endpoint(session: boto3.Session) -> _Endpoint:
    key = f"{cfg.AWS_REGION}/{cfg.EKS_CLUSTER_NAME}"
    now = time.monotonic()
    with _cache_lock:
        hit = _endpoint_cache.get(key)
        if hit and now - hit[0] < _ENDPOINT_TTL:
            return hit[1]
    try:
        resp = session.client("eks", region_name=cfg.AWS_REGION, config=_BOTO).describe_cluster(
            name=cfg.EKS_CLUSTER_NAME
        )
    except (BotoCoreError, ClientError) as exc:
        raise RuntimeError(f"EKS DescribeCluster failed: {exc}") from exc

    c  = resp.get("cluster") or {}
    ep = _Endpoint(url=c["endpoint"], ca_b64=c["certificateAuthority"]["data"])
    with _cache_lock:
        _endpoint_cache[key] = (now, ep)
    return ep


# ---------------------------------------------------------------------------
# Kubernetes — build client (auto | k3s | kubeconfig | eks)
# ---------------------------------------------------------------------------

def _resolve_provider() -> str:
    mode = (getattr(cfg, "K8S_PROVIDER", "auto") or "auto").strip().lower()
    if mode != "auto":
        return mode
    if getattr(cfg, "K3S_API_SERVER", None) or getattr(cfg, "K3S_BEARER_TOKEN", None):
        return "k3s"
    if getattr(cfg, "KUBECONFIG_PATH", None):
        return "kubeconfig"
    return "eks"


def _write_temp_ca(ca_b64: str) -> str:
    pem = base64.b64decode(ca_b64)
    fd, ca_path = tempfile.mkstemp(suffix=".crt")
    try:
        os.write(fd, pem)
    finally:
        os.close(fd)
    return ca_path


def _k8s_clients_eks(session: boto3.Session) -> tuple[k8s.CoreV1Api, k8s.ApiClient, str]:
    """Return (CoreV1Api, ApiClient, ca_path) for managed AWS EKS."""
    ep = _get_endpoint(session)
    token = _build_eks_token(session)
    ca_path = _write_temp_ca(ep.ca_b64)

    conf = k8s.Configuration()
    conf.host = ep.url
    conf.ssl_ca_cert = ca_path
    conf.verify_ssl = True
    conf.api_key = {"authorization": token}
    conf.api_key_prefix = {"authorization": "Bearer"}
    conf.retries = 0

    api_client = k8s.ApiClient(conf)
    return k8s.CoreV1Api(api_client), api_client, ca_path


def _k8s_clients_k3s() -> tuple[k8s.CoreV1Api, k8s.ApiClient, str | None]:
    """Return (CoreV1Api, ApiClient, ca_path) for EC2 K3s via API URL + Bearer token."""
    if not cfg.K3S_API_SERVER or not cfg.K3S_BEARER_TOKEN:
        raise RuntimeError("K3S_API_SERVER and K3S_BEARER_TOKEN must both be set for K3s mode.")

    ca_path = _write_temp_ca(cfg.K3S_CA_CERT_B64) if cfg.K3S_CA_CERT_B64 else None
    conf = k8s.Configuration()
    conf.host = cfg.K3S_API_SERVER.rstrip("/")
    if ca_path:
        conf.ssl_ca_cert = ca_path
        conf.verify_ssl = True
    else:
        conf.verify_ssl = bool(cfg.K3S_VERIFY_SSL)
    conf.api_key = {"authorization": cfg.K3S_BEARER_TOKEN}
    conf.api_key_prefix = {"authorization": "Bearer"}
    conf.retries = 0

    api_client = k8s.ApiClient(conf)
    return k8s.CoreV1Api(api_client), api_client, ca_path


def _k8s_clients_kubeconfig() -> tuple[k8s.CoreV1Api, k8s.ApiClient, None]:
    """Return (CoreV1Api, ApiClient, None) using a kubeconfig file (e.g. k3s.yaml)."""
    if not cfg.KUBECONFIG_PATH:
        raise RuntimeError("KUBECONFIG_PATH must be set for kubeconfig mode.")
    api_client = k8s_config.new_client_from_config(config_file=cfg.KUBECONFIG_PATH)
    return k8s.CoreV1Api(api_client), api_client, None


def _k8s_clients() -> tuple[k8s.CoreV1Api, k8s.ApiClient, str | None, str]:
    """Build Kubernetes clients for the active provider. Returns (v1, api_client, ca_path, cluster_label)."""
    provider = _resolve_provider()
    if provider == "k3s":
        v1, api_client, ca = _k8s_clients_k3s()
        return v1, api_client, ca, cfg.K3S_API_SERVER or "k3s-ec2"
    if provider == "kubeconfig":
        v1, api_client, ca = _k8s_clients_kubeconfig()
        label = cfg.EKS_CLUSTER_NAME if cfg.EKS_CLUSTER_NAME != "REPLACE_ME" else "k3s-kubeconfig"
        return v1, api_client, ca, label
    if provider == "eks":
        session = _build_session()
        v1, api_client, ca = _k8s_clients_eks(session)
        return v1, api_client, ca, cfg.EKS_CLUSTER_NAME
    raise RuntimeError(f"Unsupported K8S_PROVIDER={provider!r}; use auto, k3s, kubeconfig, or eks.")


@contextlib.contextmanager
def open_k8s_session():
    """Yield (CoreV1Api, ApiClient, cluster_label) and clean up sockets/CA cert on exit."""
    v1, api_client, ca, cluster_label = _k8s_clients()
    try:
        yield v1, api_client, cluster_label
    finally:
        api_client.rest_client.pool_manager.clear()
        if ca:
            try:
                os.unlink(ca)
            except OSError:
                pass


# ---------------------------------------------------------------------------
# Collectors
# ---------------------------------------------------------------------------

def _namespace() -> str:
    return getattr(cfg, "K8S_NAMESPACE", None) or cfg.EKS_NAMESPACE


def is_excluded_pod(pod_name: str | None) -> bool:
    name = str(pod_name or "").strip()
    if not name:
        return False
    raw = getattr(cfg, "EXCLUDE_POD_PREFIXES", "chaos-control") or ""
    prefixes = tuple(p.strip() for p in str(raw).split(",") if p.strip())
    return bool(prefixes and name.startswith(prefixes))


def _collect_pods(v1: k8s.CoreV1Api) -> list[dict]:
    items = v1.list_namespaced_pod(_namespace(), _request_timeout=_TIMEOUT).items or []
    pods  = []
    now = datetime.now(timezone.utc)
    for pod in items:
        m, s       = pod.metadata, pod.status
        pod_name   = m.name if m else "unknown"
        if is_excluded_pod(pod_name):
            continue
        conditions = (s.conditions or []) if s else []
        ready      = any(c.type == "Ready" and c.status == "True" for c in conditions)
        created_at = getattr(m, "creation_timestamp", None) if m else None
        age_seconds = max(0.0, (now - created_at).total_seconds()) if created_at else None
        terminating = bool(getattr(m, "deletion_timestamp", None)) if m else False
        containers = []
        for cs in (s.container_statuses or []) if s else []:
            st    = cs.state
            state = ("running"    if st and st.running    else
                     "waiting"    if st and st.waiting    else
                     "terminated" if st and st.terminated else "unknown")
            reason = (
                st.waiting.reason if st and st.waiting and st.waiting.reason
                else st.terminated.reason if st and st.terminated and st.terminated.reason
                else ""
            )
            ls = getattr(cs, "last_state", None)
            last_reason = (
                ls.terminated.reason if ls and ls.terminated and ls.terminated.reason
                else ls.waiting.reason if ls and ls.waiting and ls.waiting.reason
                else ""
            )
            last_exit = ls.terminated.exit_code if ls and ls.terminated else None
            containers.append({
                "name":           cs.name,
                "ready":          bool(cs.ready),
                "restarts":       int(cs.restart_count or 0),
                "state":          state,
                "reason":         reason,
                "last_reason":    last_reason,
                "last_exit_code": last_exit,
            })
        anns = dict((m.annotations or {}) if m else {})
        ports = [
            int(pt.container_port)
            for cspec in ((pod.spec.containers or []) if pod.spec else [])
            for pt in (getattr(cspec, "ports", None) or [])
            if getattr(pt, "container_port", None)
        ]
        pods.append({
            "name":        pod_name,
            "phase":       (s.phase if s and s.phase else "Unknown"),
            "ready":       ready,
            "node":        (pod.spec.node_name if pod.spec else None),
            "age_seconds": round(age_seconds, 1) if age_seconds is not None else None,
            "terminating": terminating,
            "ports":       ports,
            "scrape_port": anns.get("prometheus.io/port"),
            "scrape_path": anns.get("prometheus.io/path"),
            "containers":  containers,
        })
    return pods


def _collect_logs(v1: k8s.CoreV1Api, pods: list[dict]) -> list[dict]:
    """Collect logs across active pods, prioritizing unhealthy/restarting pods first."""
    active_pods = [p for p in pods if not p.get("terminating")]
    ordered = sorted(
        active_pods,
        key=lambda p: (
            p.get("phase") == "Running" and bool(p.get("ready", False)),
            -sum(int(c.get("restarts", 0) or 0) for c in p.get("containers", [])),
        ),
    )
    targets = ordered[:cfg.LOG_MAX_PODS]
    logs    = []
    for pod in targets:
        for c in pod.get("containers", []):
            is_running = c.get("state") == "running"
            restarts = int(c.get("restarts", 0) or 0)
            if not is_running and restarts == 0:
                continue
            try:
                use_previous = not is_running and restarts > 0
                log_kwargs = {
                    "name": pod["name"],
                    "namespace": _namespace(),
                    "container": c["name"],
                    "tail_lines": cfg.LOG_TAIL_LINES,
                    "previous": use_previous,
                    "timestamps": True,
                    "_request_timeout": _TIMEOUT,
                }
                if not use_previous:
                    log_kwargs["since_seconds"] = max(10, int(getattr(cfg, "LOG_SINCE_SECONDS", 120)))
                raw = v1.read_namespaced_pod_log(**log_kwargs)
                if isinstance(raw, bytes):
                    raw = raw.decode("utf-8", errors="replace")
                lines = (raw or "").splitlines()
            except ApiException as exc:
                if not is_running:
                    continue
                lines = [f"ERROR {exc.status}: {exc.reason}"]
            logs.append({"pod": pod["name"], "container": c["name"], "lines": lines})
    return logs


def _collect_metrics(api_client: k8s.ApiClient) -> list[dict]:
    try:
        resp = k8s.CustomObjectsApi(api_client).list_namespaced_custom_object(
            group="metrics.k8s.io", version="v1beta1",
            namespace=_namespace(), plural="pods",
            _request_timeout=_TIMEOUT,
        )
    except ApiException as exc:
        msg = ("Metrics Server not installed." if exc.status == 404
               else f"Metrics API {exc.status}: {exc.reason}")
        return [{"error": msg}]

    return [
        {
            "pod": (item.get("metadata") or {}).get("name", "?"),
            "containers": [
                {
                    "name":   c.get("name"),
                    "cpu":    c.get("usage", {}).get("cpu"),
                    "memory": c.get("usage", {}).get("memory"),
                }
                for c in item.get("containers") or []
            ],
        }
        for item in resp.get("items") or []
        if not is_excluded_pod((item.get("metadata") or {}).get("name"))
    ]


def _collect_nodes(v1: k8s.CoreV1Api, api_client: k8s.ApiClient) -> list[dict]:
    """Collect live server/node capacity, pressure conditions, and current CPU/memory usage."""
    try:
        items = v1.list_node(_request_timeout=_TIMEOUT).items or []
    except ApiException:
        return []

    usage_by_node: dict[str, dict] = {}
    try:
        m_resp = k8s.CustomObjectsApi(api_client).list_cluster_custom_object(
            group="metrics.k8s.io", version="v1beta1", plural="nodes", _request_timeout=_TIMEOUT,
        )
        for item in m_resp.get("items") or []:
            nname = (item.get("metadata") or {}).get("name")
            if nname:
                usage_by_node[nname] = item.get("usage") or {}
    except ApiException:
        pass

    nodes_out = []
    for node in items:
        name = node.metadata.name if node.metadata else "unknown"
        st = node.status
        conds = {c.type: (c.status == "True") for c in ((st.conditions or []) if st else [])}
        alloc = dict((st.allocatable or {}) if st else {})
        usage = usage_by_node.get(name, {})
        nodes_out.append({
            "name": name,
            "ready": bool(conds.get("Ready", False)),
            "disk_pressure": bool(conds.get("DiskPressure", False)),
            "memory_pressure": bool(conds.get("MemoryPressure", False)),
            "cpu_usage": usage.get("cpu"),
            "memory_usage": usage.get("memory"),
            "cpu_allocatable": alloc.get("cpu"),
            "memory_allocatable": alloc.get("memory"),
        })
    return nodes_out


def _collect_events(v1: k8s.CoreV1Api) -> list[dict]:
    try:
        items = v1.list_namespaced_event(
            _namespace(), field_selector="type=Warning",
            _request_timeout=_TIMEOUT,
        ).items or []
    except ApiException:
        return []

    events = []
    for ev in items:
        last = (
            ev.last_timestamp
            or ev.event_time
            or (ev.series.last_observed_time if getattr(ev, "series", None) else None)
            or (ev.metadata.creation_timestamp if getattr(ev, "metadata", None) else None)
        )
        obj  = ev.involved_object
        ev_pod = obj.name if (obj and obj.kind == "Pod") else None
        if is_excluded_pod(ev_pod):
            continue
        events.append({
            "pod":       ev_pod,
            "reason":    ev.reason or "",
            "message":   (ev.message or "")[:300],
            "count":     int(ev.count or 1),
            "last_seen": last.astimezone(timezone.utc).isoformat() if last else "",
        })
    return events


def _collect_probe() -> dict:
    url = getattr(cfg, "PROBE_URL", None)
    if not url:
        return {}
    start = time.perf_counter()
    try:
        resp = requests.get(url, timeout=5)
        latency_ms = round((time.perf_counter() - start) * 1000.0, 1)
        return {
            "ok": resp.status_code < 400,
            "status_code": resp.status_code,
            "latency_ms": latency_ms,
        }
    except requests.RequestException:
        latency_ms = round((time.perf_counter() - start) * 1000.0, 1)
        return {"ok": False, "status_code": 0, "latency_ms": latency_ms}


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def collect(scenario: str | None = None) -> Snapshot:
    """Collect pods, logs, metrics, events, and optional probe in one K8s session.
    
    If MOCK_MODE is enabled in config, returns realistic mock data instead.
    """
    # Mock mode: return generated mock data
    if cfg.MOCK_MODE:
        logger.info("MOCK MODE: Returning generated mock data")
        mock_data = generate_mock_snapshot(cfg.EKS_CLUSTER_NAME, _namespace(), scenario=scenario)
        return Snapshot(
            collected_at=mock_data["collected_at"],
            cluster=mock_data["cluster"],
            namespace=mock_data["namespace"],
            pods=mock_data["pods"],
            logs=mock_data["logs"],
            metrics=mock_data["metrics"],
            events=mock_data["events"],
            probe=mock_data.get("probe", {}),
            app_metrics=mock_data.get("app_metrics", {}),
            warnings=mock_data["warnings"],
        )
    
    # Real mode: supports EC2 K3s, kubeconfig, and AWS EKS
    with open_k8s_session() as (v1, api_client, cluster_label):
        pods    = _collect_pods(v1)
        logs    = _collect_logs(v1, pods)
        metrics = _collect_metrics(api_client)
        nodes   = _collect_nodes(v1, api_client)
        events  = _collect_events(v1)
        probe   = _collect_probe()
        app_metrics, metrics = collect_pod_live_telemetry(v1, pods, _namespace(), metrics)

    warnings = []
    if metrics and "error" in metrics[0]:
        warnings.append(metrics[0]["error"])

    return Snapshot(
        collected_at=datetime.now(timezone.utc).isoformat(),
        cluster=cluster_label,
        namespace=_namespace(),
        pods=pods,
        logs=logs,
        metrics=metrics,
        events=events,
        probe=probe,
        nodes=nodes,
        app_metrics=app_metrics,
        warnings=warnings,
    )
