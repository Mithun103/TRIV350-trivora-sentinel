<p align="center">
  <img src="docs/hero-banner.svg" alt="SENTINEL Autonomous Cloud SRE Control Plane" width="100%" />
</p>

<p align="center">
  <code>Python 3.11+</code> · <code>FastAPI</code> · <code>LangGraph + Amazon Bedrock</code> · <code>React 19 + Vite</code> · <code>MongoDB</code> · <code>Slack</code> · <code>Adaption Labs</code>
</p>

**SENTINEL** is an autonomous **Cloud SRE control plane**. It separates sub-millisecond deterministic telemetry gating from bounded AI incident investigation, enforcing hard mutation policy guardrails, automatic Slack escalation, human-only resolution approval, and single-incident dataset feedback.

Today's active compute adapter targets **Kubernetes (`AWS EKS`, `EC2 K3s`, and `kubeconfig`), HTTP service probes, and Redis runtime flags**, behind a decoupled `Snapshot -> Gate -> Orchestrator -> Grounded Agent -> Policy Executor -> Human/Learning` architecture designed for multi-provider cloud reliability.

---

## Cloud SRE Control Plane Architecture

<p align="center">
  <img src="docs/cloud-sre-architecture.svg" alt="SENTINEL Vertical Cloud SRE Architecture" width="880" />
</p>

<details>
<summary>Mermaid Architecture Spec (vertical flowchart TD)</summary>

```mermaid
flowchart TD
    CLOUD["01. Cloud Runtime Targets (AWS EKS / EC2 K3s / HTTP Probes / Redis)"] --> COL["02. Telemetry Collector (eks_service.collect -> Snapshot)"]
    COL --> GATE["03. Deterministic Signal Gate (watcher.should_wake, sub-ms)"]
    GATE -->|"healthy: zero LLM cost"| UI["07. FastAPI Control Plane + React 19 Observatory (SSE)"]
    GATE -->|"wake=True"| ORCH["04. Serialized Orchestrator (PriorityQueue + Single-Incident Lock)"]
    ORCH --> AGENT["05. Agentic SRE Loop (LangGraph + Amazon Bedrock Converse)"]
    RB["Markdown Runbooks (data/runbooks/RB-*.md)"] -->|"Top-K metadata + grep"| AGENT
    GUARD["Policy Guardrails (remediator.py)"] -->|"allowlist + caps + NS lock"| AGENT
    AGENT -->|"outcome: resolved (ai)"| MEM["06a. Incident Memory (MongoDB / JSON fallback)"]
    AGENT -->|"unresolved / mitigated / error"| SLACK["06b. Auto Escalation + Slack Alert (manual resolve required)"]
    MEM --> UI
    SLACK --> UI
    UI -->|"1 clicked incident"| ADAPT["06c. Adaption Labs (1-row Adaptive Data CSV ingest)"]
```

</details>

### Architectural Planes & Active v1 Adapters

| Cloud SRE Plane | Responsibility | Current Adapter (`v1`) |
|---|---|---|
| **Telemetry Collector** | Normalize cluster/service signals into a provider-agnostic `Snapshot` | `AWS EKS`, `EC2 K3s`, `kubeconfig`, HTTP probe, `/metrics` (`eks_service.py`) |
| **Deterministic Signal Gate** | Filter steady-state noise via thresholds, 3-poll trends, hysteresis & deduplication | `watcher.should_wake()` (`app/watcher/engine.py`) |
| **Workload Orchestrator** | Rank wakes by severity, coalesce sibling alerts, hold single-incident lock | `monitor_worker.py` (`asyncio.PriorityQueue`, single-process) |
| **Grounded Agent Engine** | Diagnose root cause and run bounded remediations + quiet-window verification | `LangGraph` + `Amazon Bedrock Converse` (`app/ai/engine.py`) |
| **Runbook Corpus** | Score incident context against versioned Markdown playbooks dynamically per wake | `data/runbooks/RB-*.md` (`runbook_loader.py`, YAML frontmatter + grep) |
| **Policy Guardrails** | Block destructive ops, enforce namespace boundary, cap scale/memory, tag self-changes | `inspect_tools.py` & `remediator.py` (`K8s API` + `Redis exec`) |
| **Memory & Human Ops** | Persist incident provenance, auto-page Slack on escalation, enforce human click resolve | `MongoDB` / JSON + `Slack Bot/Webhook` (`incident_memory.py`, `slack_notifier.py`) |
| **Continuous Learning** | Convert any selected incident into a curated single-row training record | `Adaption Labs` Adaptive Data (`adaption_service.py`) |

---

## Bounded Agent Loop & Human Resolution Contract

<p align="center">
  <img src="docs/sre-lifecycle.svg" alt="SENTINEL Vertical Agent Loop and Escalation Lifecycle" width="880" />
</p>

<details>
<summary>Mermaid Lifecycle Spec (vertical flowchart TD)</summary>

```mermaid
flowchart TD
    S1["1. observe_think: inspect live telemetry + RB-*.md + avoid/proven memory"] --> S2["2. policy_act: validate allowlist, caps & NS scope -> mutate"]
    S2 --> S3["3. verify_observe: wait settle window -> re-check logs, probe & readiness"]
    S3 -->|"still degraded & iter budget left"| S1
    S3 -->|"recovered or budget exhausted"| S4["4. finalize()"]
    S4 -->|"verified healthy"| AI["outcome: resolved (resolved_by: ai)"]
    S4 -->|"unresolved / mitigated / error"| ESC["outcome: escalated (resolved_by: escalated) -> send_slack_escalation()"]
    ESC -->|"human clicks Mark resolved"| HUM["outcome: escalated_resolved (resolved_by: human)"]
    AI --> LEARN["Author RB-XXX.md / Ingest 1 incident row to Adaption"]
    ESC --> LEARN
```

</details>

- **Manual-only human resolution:** Saving a custom runbook (`POST /api/v1/telemetry/runbooks`) records `source_incident` lineage without altering incident status; `resolved_by="human"` (`escalated_resolved`) is written only when an operator clicks **Mark resolved** or **Resolve and resume**.
- **Zero silent drops on escalation:** Any AI run that ends without verified recovery (`unresolved`, `mitigated`, or agent error) records `outcome="escalated"` and triggers `send_slack_escalation()`.
- **Single-incident dataset curation:** **Adaption Sync** lists recorded incidents and uploads one selected incident at a time (`1` Markdown-formatted trajectory row).

---

## Quickstart

### Prerequisites

- Python `>=3.11` with [`uv`](https://docs.astral.sh/uv/)
- Node.js `>=20` + npm (to compile `client/dist/`, which is gitignored)
- Optional: MongoDB (`MONGO_URI`), Amazon Bedrock key/IAM, live Kubernetes (`K3S_*`, `KUBECONFIG_PATH`, or `EKS`), Slack credentials, Adaption API key

### Local Setup

```bash
# 1. Install backend dependencies
uv sync

# 2. Configure environment (defaults to MOCK_MODE=true for local simulation)
cp .env.example .env

# 3. Build frontend static bundle into client/dist/
cd client && npm ci && npm run build && cd ..

# 4. Launch FastAPI + Observatory UI (http://localhost:8000)
uv run sentinel
```

### Server / EC2 Run

Run with a single Uvicorn worker (`--workers 1`) so the in-memory `SINGLE_INCIDENT_LOCK` and background monitor remain serialized:

```bash
uv run uvicorn app.app:app --host 0.0.0.0 --port 8000 --workers 1
```

---

## Configuration (`.env`)

| Variable | Purpose | Default |
|---|---|---|
| `MOCK_MODE` | Simulate cluster telemetry (`true`) or connect to live infrastructure (`false`) | `true` |
| `K8S_PROVIDER` | Compute adapter selector: `auto`, `k3s`, `kubeconfig`, or `eks` | `auto` |
| `K8S_NAMESPACE` | Single namespace boundary enforced for reads and remediations | `default` |
| `K3S_API_SERVER`, `K3S_BEARER_TOKEN` | EC2 K3s API URL and bearer token (`K3S_CA_CERT_B64` optional) | unset |
| `KUBECONFIG_PATH` | Path to kubeconfig when using `kubeconfig` mode | unset |
| `PROBE_URL` | HTTP endpoint probed for latency and status telemetry | unset |
| `AWS_BEARER_TOKEN_BEDROCK` | Bedrock API bearer token (alternative to IAM keys) | unset |
| `BEDROCK_MODEL_ID` | Amazon Bedrock Converse model identifier | `us.anthropic.claude-3-5-sonnet-20241022-v2:0` |
| `MONGO_URI`, `MONGO_DATABASE` | MongoDB incident store (graceful `data/incident_memory.json` fallback) | `mongodb://localhost:27017`, `sentinel` |
| `SLACK_WEBHOOK_URL` / `SLACK_BOT_TOKEN` | Slack destination for automatic and manual escalations | unset |
| `ADAPTION_API_KEY` | Adaption Labs SDK key for single-incident Adaptive Data ingest | unset |

---

## Control Plane API (`/api/v1/telemetry`)

| Endpoint | Purpose |
|---|---|
| `GET /stream` | Continuous SSE stream of cluster snapshots, pod states, and live AI trace steps |
| `GET /status`, `POST /monitor`, `POST /resume` | Background worker telemetry, on-demand stateless scan, and lock release |
| `GET /incidents`, `DELETE /incidents/{id}` | Query incident ledger or remove an incident record |
| `POST /incidents/{id}/outcome`, `/assign`, `/escalate` | Manual resolution (`escalated_resolved`), assignee tracking, or Slack escalation |
| `GET /monitored-pods`, `POST /monitored-pods` | Restrict background monitoring to checked workloads (`null` watches all) |
| `GET /runbooks`, `POST /runbooks` | List incident-converted `.md` playbooks or save `data/runbooks/RB-XXX.md` |
| `POST /adaption/ingest-incident` | Convert one clicked incident into Markdown and upload a 1-row CSV dataset |

---

## Repository Layout

```text
app/
  ai/           LangGraph SRE loop, Bedrock client, prompts, inspect tools, policy remediator, runbook loader
  api/          FastAPI router & /api/v1/telemetry REST/SSE controller
  core/         MongoDB client & lifecycle
  services/     EKS/K3s telemetry collector, pod metrics, monitor worker, incident memory, Slack, Adaption
  watcher/      Sub-millisecond rule & trend wake gate
client/         React 19 + Vite + Tailwind v4 + Framer Motion UI
data/runbooks/  Markdown SRE playbooks (YAML frontmatter + remediation steps)
docs/           Animated SVG architecture & lifecycle diagrams
tests/          Watcher and AI pipeline test suites
```

---

## Verification

```bash
# Frontend lint & production bundle
cd client && npm run lint && npm run build

# Watcher rules & trend tests
uv run python tests/test_watcher.py
```
