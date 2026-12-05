"""Scenario-based single-pod mock data generators for SENTINEL.

Simulates a single real-time Kubernetes pod (matching app/services/eks_service.py
shape and behavior) across 5 coherent SRE scenarios (2 precautionary + 3 incidents):

Precautionary (early warning before outage):
1. memory_leak_precaution  - 1 pod Running, probe 200 OK, memory climbing + GC warnings
2. cpu_latency_precaution  - 1 pod Running, probe 200 OK slow latency, CPU high + warn logs

Active Incidents (failures):
3. pod_crashloop_incident  - 1 pod CrashLoopBackOff (OOMKilled), BackOff/OOM events
4. app_degraded_incident   - 1 pod Running, HTTP 503/504 probe failure + DB error logs
5. image_pull_incident     - 1 pod Pending / ImagePullBackOff + FailedScheduling/Pull events
"""

from __future__ import annotations

import logging
import random
from datetime import datetime, timedelta, timezone

import app.config as cfg

logger = logging.getLogger(__name__)

MOCK_SCENARIOS = (
    "memory_leak_precaution",
    "cpu_latency_precaution",
    "pod_crashloop_incident",
    "app_degraded_incident",
    "image_pull_incident",
)


def _pod_name() -> str:
    return getattr(cfg, "MOCK_POD_NAME", "sentinel-app-7d9f8b6c4-x2k9p")


def _container_name() -> str:
    return getattr(cfg, "MOCK_CONTAINER_NAME", "sentinel-app")


def _ts(minutes_ago: int = 0) -> str:
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat()


def _single_running_pod(restarts: int = 0) -> list[dict]:
    return [
        {
            "name": _pod_name(),
            "phase": "Running",
            "ready": True,
            "node": "ip-10-0-1-42.ec2.internal",
            "containers": [
                {
                    "name": _container_name(),
                    "ready": True,
                    "restarts": restarts,
                    "state": "running",
                }
            ],
        }
    ]


def _scenario_memory_leak_precaution() -> dict:
    """Precaution: 1 pod Running & probe 200, memory climbing toward limit + GC warnings."""
    pod = _pod_name()
    cname = _container_name()
    mem_mi = random.randint(700, 820)
    return {
        "pods": _single_running_pod(),
        "logs": [
            {
                "pod": pod,
                "container": cname,
                "lines": [
                    f"{_ts(4)} [INFO] GET /healthz 200 OK",
                    f"{_ts(2)} [WARN] High memory usage detected (heap {mem_mi}Mi / 850Mi limit)",
                    f"{_ts(1)} [WARN] GC pause time increasing (420ms) — OOM risk if trend continues",
                ],
            }
        ],
        "metrics": [
            {
                "pod": pod,
                "containers": [
                    {"name": cname, "cpu": f"{random.randint(210, 340)}m", "memory": f"{mem_mi}Mi"}
                ],
            }
        ],
        "events": [],
        "probe": {"ok": True, "status_code": 200, "latency_ms": random.randint(180, 360)},
    }


def _scenario_cpu_latency_precaution() -> dict:
    """Precaution: 1 pod Running & probe 200, CPU high + probe latency creeping up."""
    pod = _pod_name()
    cname = _container_name()
    cpu_m = random.randint(690, 820)
    return {
        "pods": _single_running_pod(),
        "logs": [
            {
                "pod": pod,
                "container": cname,
                "lines": [
                    f"{_ts(3)} [WARN] Worker thread pool queue depth elevated (80% full)",
                    f"{_ts(2)} [WARN] Upstream response latency degraded (>900ms)",
                    f"{_ts(1)} [WARN] Retrying slow downstream query (attempt 1/3)",
                ],
            }
        ],
        "metrics": [
            {
                "pod": pod,
                "containers": [
                    {"name": cname, "cpu": f"{cpu_m}m", "memory": f"{random.randint(320, 440)}Mi"}
                ],
            }
        ],
        "events": [],
        "probe": {"ok": True, "status_code": 200, "latency_ms": random.randint(980, 1480)},
    }


def _scenario_pod_crashloop_incident() -> dict:
    """Incident: 1 pod CrashLoopBackOff (OOMKilled) with BackOff/OOMKilling K8s events."""
    pod = _pod_name()
    cname = _container_name()
    restarts = random.randint(4, 8)
    return {
        "pods": [
            {
                "name": pod,
                "phase": "Running",  # Real K8s reports Pod phase=Running while container is waiting/CrashLoopBackOff
                "ready": False,
                "node": "ip-10-0-1-42.ec2.internal",
                "containers": [
                    {
                        "name": cname,
                        "ready": False,
                        "restarts": restarts,
                        "state": "waiting",
                    }
                ],
            }
        ],
        "logs": [
            {
                "pod": pod,
                "container": cname,
                "lines": [
                    f"{_ts(3)} [ERROR] Out of memory: Killed process (exit code 137)",
                    f"{_ts(1)} [FATAL] Container {cname} crashed; CrashLoopBackOff active",
                ],
            }
        ],
        "metrics": [],  # Metrics Server returns no live usage while container is waiting
        "events": [
            {
                "pod": pod,
                "reason": "BackOff",
                "message": f"Back-off restarting failed container {cname} in pod {pod}",
                "count": restarts,
                "last_seen": _ts(1),
            },
            {
                "pod": pod,
                "reason": "OOMKilling",
                "message": f"Memory cgroup out of memory: Killed process in container {cname}",
                "count": 2,
                "last_seen": _ts(2),
            },
        ],
        "probe": {"ok": False, "status_code": 503, "latency_ms": random.randint(1500, 3200)},
    }


def _scenario_app_degraded_incident() -> dict:
    """Incident: 1 pod Running & Ready, but HTTP probe fails (500-504) + DB error logs."""
    pod = _pod_name()
    cname = _container_name()
    status_code = random.choice([500, 502, 503, 504])
    return {
        "pods": _single_running_pod(),
        "logs": [
            {
                "pod": pod,
                "container": cname,
                "lines": [
                    f"{_ts(2)} [ERROR] Failed to connect to database: connection pool exhausted",
                    f"{_ts(1)} [ERROR] Health check /healthz returning HTTP {status_code}",
                    f"{_ts(0)} [ERROR] Request timed out waiting for DB connection",
                ],
            }
        ],
        "metrics": [
            {
                "pod": pod,
                "containers": [
                    {"name": cname, "cpu": f"{random.randint(240, 380)}m", "memory": f"{random.randint(310, 420)}Mi"}
                ],
            }
        ],
        "events": [],
        "probe": {"ok": False, "status_code": status_code, "latency_ms": random.randint(2200, 4200)},
    }


def _scenario_image_pull_incident() -> dict:
    """Incident: 1 pod Pending / ImagePullBackOff with K8s pull/scheduling events."""
    pod = _pod_name()
    cname = _container_name()
    return {
        "pods": [
            {
                "name": pod,
                "phase": "Pending",
                "ready": False,
                "node": "ip-10-0-1-42.ec2.internal",
                "containers": [
                    {
                        "name": cname,
                        "ready": False,
                        "restarts": 0,
                        "state": "waiting",
                    }
                ],
            }
        ],
        "logs": [],  # Real K8s has no container logs before image pull succeeds
        "metrics": [],
        "events": [
            {
                "pod": pod,
                "reason": "ImagePullBackOff",
                "message": "Back-off pulling image 'registry.internal/sentinel-app:v2.4.1': unauthorized / not found",
                "count": 4,
                "last_seen": _ts(1),
            },
            {
                "pod": pod,
                "reason": "Failed",
                "message": "Error: ImagePullBackOff (401 Unauthorized from ECR registry)",
                "count": 4,
                "last_seen": _ts(1),
            },
        ],
        "probe": {"ok": False, "status_code": 502, "latency_ms": random.randint(800, 1400)},
    }


_SCENARIO_BUILDERS = {
    "memory_leak_precaution": _scenario_memory_leak_precaution,
    "cpu_latency_precaution": _scenario_cpu_latency_precaution,
    "pod_crashloop_incident": _scenario_pod_crashloop_incident,
    "app_degraded_incident": _scenario_app_degraded_incident,
    "image_pull_incident": _scenario_image_pull_incident,
}


def generate_mock_snapshot(
    cluster: str,
    namespace: str,
    scenario: str | None = None,
) -> dict:
    """Generate a coherent single-pod mock snapshot from one of the 5 scenarios."""
    chosen = scenario or random.choice(MOCK_SCENARIOS)
    builder = _SCENARIO_BUILDERS.get(chosen)
    if builder is None:
        raise ValueError(f"Unknown mock scenario {chosen!r}; choose from {MOCK_SCENARIOS}")

    logger.info("MOCK MODE: Generating single-pod '%s' scenario snapshot", chosen)
    payload = builder()
    return {
        "collected_at": datetime.now(timezone.utc).isoformat(),
        "cluster": cluster,
        "namespace": namespace,
        "pods": payload["pods"],
        "logs": payload["logs"],
        "metrics": payload["metrics"],
        "events": payload["events"],
        "probe": payload["probe"],
        "warnings": [],
    }
