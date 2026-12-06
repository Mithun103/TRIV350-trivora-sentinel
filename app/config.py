# ── Configuration (loaded from .env with safe defaults) ─────────────────────

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

# Load .env from project root if present
_ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(_ROOT_DIR / ".env")


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return float(raw)


def _env_opt(name: str) -> str | None:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return None
    return raw.strip()


# ── Kubernetes (EKS / EC2 K3s / Kubeconfig) ──────────────────────────────────

AWS_ACCESS_KEY_ID     = os.getenv("AWS_ACCESS_KEY_ID", "REPLACE_ME")
AWS_SECRET_ACCESS_KEY = os.getenv("AWS_SECRET_ACCESS_KEY", "REPLACE_ME")
AWS_SESSION_TOKEN     = _env_opt("AWS_SESSION_TOKEN")
AWS_REGION            = os.getenv("AWS_REGION", "us-east-1")

EKS_CLUSTER_NAME      = os.getenv("EKS_CLUSTER_NAME", "REPLACE_ME")
EKS_NAMESPACE         = os.getenv("EKS_NAMESPACE", "default")

K8S_PROVIDER          = os.getenv("K8S_PROVIDER", "auto").strip().lower()
K8S_NAMESPACE         = _env_opt("K8S_NAMESPACE") or EKS_NAMESPACE
EXCLUDE_POD_PREFIXES  = os.getenv("EXCLUDE_POD_PREFIXES", "chaos-control")
PROBE_URL             = _env_opt("PROBE_URL")

K3S_API_SERVER        = _env_opt("K3S_API_SERVER")
K3S_BEARER_TOKEN      = _env_opt("K3S_BEARER_TOKEN")
K3S_CA_CERT_B64       = _env_opt("K3S_CA_CERT_B64")
K3S_VERIFY_SSL        = _env_bool("K3S_VERIFY_SSL", True)
KUBECONFIG_PATH       = _env_opt("KUBECONFIG_PATH")

# ── Amazon Bedrock AI Engine ─────────────────────────────────────────────────

AWS_BEARER_TOKEN_BEDROCK = _env_opt("AWS_BEARER_TOKEN_BEDROCK") or _env_opt("BEDROCK_API_KEY")
BEDROCK_REGION           = os.getenv("BEDROCK_REGION") or AWS_REGION
BEDROCK_MODEL_ID         = os.getenv("BEDROCK_MODEL_ID", "us.anthropic.claude-3-5-sonnet-20241022-v2:0")
BEDROCK_MAX_TOKENS       = _env_int("BEDROCK_MAX_TOKENS", 2048)
BEDROCK_TEMPERATURE      = _env_float("BEDROCK_TEMPERATURE", 0.1)

# ── MongoDB ──────────────────────────────────────────────────────────────────

MONGO_URI             = os.getenv("MONGO_URI", "mongodb://localhost:27017")
MONGO_DATABASE        = os.getenv("MONGO_DATABASE", "sentinel")

# ── Slack Escalation ─────────────────────────────────────────────────────────

SLACK_WEBHOOK_URL     = _env_opt("SLACK_WEBHOOK_URL")
SLACK_BOT_TOKEN       = _env_opt("SLACK_BOT_TOKEN")
SLACK_CHANNEL         = _env_opt("SLACK_CHANNEL") or "#incidents"

# ── Adaption Labs (Continuous Learning & Runbook Synthesis) ──────────────────

ADAPTION_API_KEY      = _env_opt("ADAPTION_API_KEY")
ADAPTION_MODEL        = os.getenv("ADAPTION_MODEL", "qwen3.5-397b").strip()

# ── Mock Mode (single-pod simulation without real AWS/K8s credentials) ───────

MOCK_MODE             = _env_bool("MOCK_MODE", True)
MOCK_POD_NAME         = os.getenv("MOCK_POD_NAME", "sentinel-app-7d9f8b6c4-x2k9p")
MOCK_CONTAINER_NAME   = os.getenv("MOCK_CONTAINER_NAME", "sentinel-app")

# ── Server & Storage ─────────────────────────────────────────────────────────

PORT                  = _env_int("PORT", 8000)
HOST                  = os.getenv("HOST", "0.0.0.0").strip()
RUNBOOKS_DIR          = _env_opt("RUNBOOKS_DIR")

# ── Tuning ───────────────────────────────────────────────────────────────────

STREAM_INTERVAL       = _env_int("STREAM_INTERVAL", 5)
BACKGROUND_MONITOR    = _env_bool("BACKGROUND_MONITOR", True)
MONITOR_INTERVAL      = _env_int("MONITOR_INTERVAL", STREAM_INTERVAL)
LOG_TAIL_LINES        = _env_int("LOG_TAIL_LINES", 50)
LOG_SINCE_SECONDS     = _env_int("LOG_SINCE_SECONDS", 120)
LOG_MAX_PODS          = _env_int("LOG_MAX_PODS", 20)

# ── SRE Trigger Watcher & Remediation ────────────────────────────────────────

EVENT_MAX_AGE_SECONDS        = _env_int("EVENT_MAX_AGE_SECONDS", 300)
POD_STARTUP_GRACE_SECONDS        = _env_int("POD_STARTUP_GRACE_SECONDS", 25)
WAKE_COOLDOWN_SECONDS            = _env_int("WAKE_COOLDOWN_SECONDS", 20)
WARNING_POLLS_TO_WAKE            = _env_int("WARNING_POLLS_TO_WAKE", 2)
POD_RESTART_PRECAUTION           = _env_int("POD_RESTART_PRECAUTION", 2)
POD_RESTART_THRESHOLD            = _env_int("POD_RESTART_THRESHOLD", 3)
PROBE_LATENCY_WARN_MS            = _env_int("PROBE_LATENCY_WARN_MS", 900)
PROBE_LATENCY_HIGH_MS            = _env_int("PROBE_LATENCY_HIGH_MS", 2000)
WARN_LOG_THRESHOLD               = _env_int("WARN_LOG_THRESHOLD", 2)
ERROR_LOG_THRESHOLD              = _env_int("ERROR_LOG_THRESHOLD", 2)
ERROR_LOG_HIGH_THRESHOLD         = _env_int("ERROR_LOG_HIGH_THRESHOLD", 4)
AUTO_EXECUTE_ACTIONS             = _env_bool("AUTO_EXECUTE_ACTIONS", True)
SINGLE_INCIDENT_LOCK             = _env_bool("SINGLE_INCIDENT_LOCK", True)
MAX_AGENT_ITERATIONS             = _env_int("MAX_AGENT_ITERATIONS", 4)
MAX_INSPECTIONS_PER_INCIDENT     = _env_int("MAX_INSPECTIONS_PER_INCIDENT", 24)
MAX_ACTIONS_PER_INCIDENT         = _env_int("MAX_ACTIONS_PER_INCIDENT", 6)
MAX_INCIDENT_MINUTES             = _env_float("MAX_INCIDENT_MINUTES", 8.0)
MAX_AUTO_RISK_LEVEL              = os.getenv("MAX_AUTO_RISK_LEVEL", "medium").strip().lower()
VERIFY_WAIT_SECONDS              = _env_float("VERIFY_WAIT_SECONDS", 10.0)
SELF_CHANGE_SUPPRESS_SECONDS     = _env_int("SELF_CHANGE_SUPPRESS_SECONDS", 90)
SYSTEM_DESCRIPTION               = _env_opt("SYSTEM_DESCRIPTION") or "Kubernetes microservice workloads running in a single scoped namespace"
AUTO_RESOLVE_HEALTHY_POLLS       = _env_int("AUTO_RESOLVE_HEALTHY_POLLS", 6)
PENDING_INCIDENT_COOLDOWN_S      = _env_int("PENDING_INCIDENT_COOLDOWN_S", 600)
REMEDIATION_COOLDOWN_SECONDS     = _env_int("REMEDIATION_COOLDOWN_SECONDS", 15)
MAX_AUTO_REPLICAS                = _env_int("MAX_AUTO_REPLICAS", 3)
MAX_AUTO_MEMORY_MI               = _env_int("MAX_AUTO_MEMORY_MI", 2048)
CPU_WARN_MILLICORES    = _env_int("CPU_WARN_MILLICORES", 650)
CPU_HIGH_MILLICORES    = _env_int("CPU_HIGH_MILLICORES", 850)
MEM_WARN_MIB           = _env_int("MEM_WARN_MIB", 650)
MEM_HIGH_MIB           = _env_int("MEM_HIGH_MIB", 850)
