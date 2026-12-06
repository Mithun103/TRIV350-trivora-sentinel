# SENTINEL

Kubernetes SRE monitoring and bounded remediation service: deterministic telemetry gating, a LangGraph + Amazon Bedrock reasoning loop grounded in Markdown runbooks, automatic Slack escalation, and single-incident dataset ingestion to Adaption Labs.

---

## Architecture

```mermaid
flowchart LR
    K8S["Kubernetes Cluster (EKS / EC2 K3s / Mock)"] -->|pods, logs, metrics, events, probe| COL["eks_service.collect()"]
    COL --> WG["watcher.should_wake() (sub-ms rule & trend gate)"]
    WG -->|healthy| MW["monitor_worker (background loop)"]
    WG -->|wake=True| Q["PriorityQueue + Single-Incident Lock"]
    Q --> AI["ai.engine (LangGraph + Bedrock)"]
    RB["data/runbooks/RB-*.md"] -->|top_k=2 metadata + grep| AI
    IM[("MongoDB / JSON incident_memory")] <-->|history & outcomes| AI
    AI -->|policy-gated actions| REM["remediator (K8s API / Redis exec)"]
    REM --> K8S
    AI -->|outcome=escalated| SLK["slack_notifier (Bot API / Webhook)"]
    MW -->|SSE /api/v1/telemetry/stream| UI["React + Vite Dashboard (client/)"]
    UI -->|Mark resolved / Author .md / Remove| API["FastAPI (/api/v1/telemetry)"]
    UI -->|1 clicked incident| AD["adaption_service (Adaptive Data)"]
    API --> IM
    API --> RB
```

---

## Remediation & Escalation Lifecycle

```mermaid
flowchart TD
    O["1. observe_think: inspect live pods, logs, probe & runbooks"] --> P{"2. policy_act: action approved?"}
    P -->|yes| X["Execute typed action via K8s API or Redis stream"]
    P -->|no / close| V["3. verify_observe: re-collect telemetry after settle window"]
    X --> V
    V -->|degraded & budget left| O
    V -->|recovered or budget exhausted| F["4. finalize"]

    F -->|"verified resolved"| AR["outcome: resolved (resolved_by: ai)"]
    F -->|"unresolved / mitigated / error"| ES["outcome: escalated (resolved_by: escalated)"]
    ES --> SLACK["Auto-send send_slack_escalation()"]
    ES -->|"Human clicks Mark resolved"| HR["outcome: escalated_resolved (resolved_by: human)"]
```

- **Human-only manual resolution:** Authoring a `.md` runbook (`POST /api/v1/telemetry/runbooks`) writes `data/runbooks/RB-XXX-*.md` with `source_incident` lineage and leaves the incident untouched. `resolved_by="human"` (`escalated_resolved`) is set only when an operator clicks **Mark resolved** or **Resolve and resume**.
- **Escalation guarantee:** Any AI run that does not reach `close_status == "resolved"` (including partial mitigations and loop errors) records `outcome="escalated"` and posts to Slack.
- **Adaption Labs ingestion:** **Adaption Sync** lists recorded incidents and converts one selected incident at a time into a single-row dataset entry (`POST /api/v1/telemetry/adaption/ingest-incident`).

---

## Policy Guardrails

- **Inspect (`app/ai/inspect_tools.py`):** Single-namespace enforcement, blocked shell metacharacters, blocked write verbs, secret value redaction (metadata names only), and read-only Redis inspection.
- **Remediate (`app/ai/remediator.py`):** Allowlisted actions (`rollout_restart`, `scale_deployment`, `rollout_undo`, `patch_memory_limit`, `set_feature_flag`, `redis_command`, `kubectl_command`), destructive-verb/flag blocklist (`delete`, `drain`, `cordon`, `FLUSHALL`), max replica/memory caps, per-incident action budget, and self-change cooldown annotations (`sentinel.io/*`).

---

## Quickstart

### Prerequisites

- Python `>=3.11` with [`uv`](https://docs.astral.sh/uv/)
- Node.js + npm (to build `client/dist/`)
- Optional: MongoDB (`MONGO_URI`), Amazon Bedrock credentials, Kubernetes access (`K3S_*` / `KUBECONFIG_PATH` / EKS IAM), Slack webhook or bot token, Adaption API key

### Setup & Run

```bash
# 1. Install Python dependencies
uv sync

# 2. Configure environment
cp .env.example .env

# 3. Build frontend assets (required — client/dist/ is not tracked in Git)
cd client && npm ci && npm run build && cd ..

# 4. Start backend + UI (http://127.0.0.1:8000)
uv run sentinel
```

For EC2 / external hosts behind a reverse proxy or Security Group (always keep `--workers 1` so the in-memory watcher lock stays single-process):

```bash
uv run uvicorn app.app:app --host 0.0.0.0 --port 8000 --workers 1
```

### Deploy on Render (via GitHub)

[`render.yaml`](render.yaml) and [`render-build.sh`](render-build.sh) configure Render's native Python runtime (`uv sync` + Vite frontend build) without Docker:

1. Push this repo to GitHub, then open Render -> **New -> Blueprint** (or **New -> Web Service**), select the repo, and fill in the prompted env vars (`K3S_*` / `AWS_BEARER_TOKEN_BEDROCK` / `MONGO_URI` / `SLACK_WEBHOOK_URL` / `ADAPTION_API_KEY`).
2. If creating a manual **Web Service** instead of a Blueprint, set:
   - **Build Command:** `bash render-build.sh`
   - **Start Command:** `uv run uvicorn app.app:app --host 0.0.0.0 --port $PORT --workers 1`
   - **Health Check Path:** `/healthz`

Note: Render's `free` plan sleeps after inactivity (pausing background polling), and custom `.md` runbooks created from the UI live on ephemeral disk unless `RUNBOOKS_DIR` points to a mounted persistent disk.

---

## Configuration (`.env`)

| Variable | Purpose | Default |
|---|---|---|
| `MOCK_MODE` | Simulate telemetry locally (`true`) or query live cluster (`false`) | `true` |
| `K8S_PROVIDER` | `auto`, `k3s`, `kubeconfig`, or `eks` | `auto` |
| `K8S_NAMESPACE` | Scoped namespace monitored and mutated by SENTINEL | `default` |
| `K3S_API_SERVER`, `K3S_BEARER_TOKEN` | Direct EC2 K3s API server and bearer token | unset |
| `KUBECONFIG_PATH` | Path to kubeconfig file when using `kubeconfig` mode | unset |
| `AWS_BEARER_TOKEN_BEDROCK` | Amazon Bedrock API key (or use standard `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`) | unset |
| `BEDROCK_MODEL_ID` | Bedrock Converse model ID | `us.anthropic.claude-3-5-sonnet-20241022-v2:0` |
| `RUNBOOKS_DIR` | Custom `.md` runbook directory (auto-seeded from `data/runbooks/`) | `data/runbooks` |
| `HOST`, `PORT` | Uvicorn bind address and port (auto-uses `$PORT` on Render) | `0.0.0.0`, `8000` |
| `MONGO_URI`, `MONGO_DATABASE` | MongoDB incident store (falls back to `data/incident_memory.json`) | `mongodb://localhost:27017`, `sentinel` |
| `SLACK_WEBHOOK_URL` / `SLACK_BOT_TOKEN` | Slack destination for automatic & manual escalations | unset |
| `ADAPTION_API_KEY` | Adaption Labs SDK key for single-incident Adaptive Data ingest | unset |

---

## API Surface (`/api/v1/telemetry`)

| Method & Path | Purpose |
|---|---|
| `GET /stream` | Live SSE telemetry, pod watcher statuses, and AI reasoning ticks |
| `GET /status`, `POST /monitor`, `POST /resume` | Background worker state, stateless scan, and lock release |
| `GET /incidents`, `DELETE /incidents/{id}` | List or delete stored incident records |
| `POST /incidents/{id}/outcome`, `/assign`, `/escalate` | Manual human resolution (`escalated_resolved`), assignment, or Slack escalation |
| `GET /runbooks`, `POST /runbooks` | List incident-converted `.md` runbooks or write `data/runbooks/RB-XXX.md` |
| `POST /adaption/ingest-incident` | Convert one clicked incident into Markdown and upload a 1-row Adaptive Data CSV |

---

## Repository Layout

```text
app/
  ai/           LangGraph engine, Bedrock client, prompts, inspect tools, remediator, runbook loader
  api/          FastAPI router and /api/v1/telemetry controller
  core/         MongoDB connection lifecycle
  services/     K8s/EKS/K3s collector, pod metrics, monitor worker, incident memory, Slack, Adaption
  watcher/      Stateful <1ms trigger & trend detector
client/         React 19 + Vite + Tailwind v4 + Framer Motion dashboard
data/runbooks/  Markdown SRE runbooks (YAML frontmatter + remediation playbooks)
tests/          Watcher and pipeline tests
```

---

## Checks

```bash
# Frontend lint & production bundle
cd client && npm run lint && npm run build

# Watcher unit suite
uv run python tests/test_watcher.py
```
