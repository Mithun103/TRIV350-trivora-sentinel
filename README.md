<p align="center">
  <img src="docs/hero-banner.svg" alt="SENTINEL Autonomous Cloud SRE Control Plane" width="100%" />
</p>

<p align="center">
  <code>Python 3.11+</code> · <code>FastAPI</code> · <code>LangGraph + Amazon Bedrock</code> · <code>React 19 + Vite</code> · <code>MongoDB</code> · <code>Slack</code> · <code>Adaption Labs</code>
</p>

**SENTINEL** is an autonomous **Cloud SRE control plane**. It separates sub-millisecond deterministic telemetry gating from bounded AI incident investigation, enforcing hard mutation policy guardrails, automatic Slack escalation, human-only resolution approval, and single-incident dataset feedback.

Today's active compute adapter targets **Kubernetes (`AWS EKS`, `EC2 K3s`, and `kubeconfig`), HTTP service probes, and Redis runtime flags**, behind a decoupled `Snapshot -> Gate -> Orchestrator -> Grounded Agent -> Policy Executor -> Human/Learning` architecture designed for multi-provider cloud reliability.

---

## Live Demo & Fault Injection

- **SENTINEL live dashboard:** [http://32.202.217.16:8000/](http://32.202.217.16:8000/)
- **Fault Injection System:** [http://34.239.240.82:30080/](http://34.239.240.82:30080/)

The Fault Injection System triggers controlled failures in the demo environment so you can observe how SENTINEL detects and responds to incidents.

### Try a scenario

1. Open the Fault Injection System and choose a fault scenario.
2. Start the injection using the controls on that page.
3. Open SENTINEL and wait a few seconds. Watch it detect the issue, investigate, and attempt an automatic fix.
4. Once SENTINEL has responded, stop or reset the scenario in the Fault Injection System.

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
    RB["SRE Runbooks (MongoDB sentinel.runbooks + Git defaults)"] -->|"Top-K triggers, branches & content"| AGENT
    GUARD["Policy Guardrails (remediator.py)"] -->|"allowlist + caps + NS lock"| AGENT
    AGENT -->|"outcome: resolved (ai)"| MEM["06a. Incident Memory (MongoDB / JSON fallback)"]
    AGENT -->|"unresolved / mitigated / error"| SLACK["06b. Auto Escalation + Slack Alert (manual resolve required)"]
    MEM --> UI
    SLACK --> UI
    UI -->|"Incident or custom prompt"| ADAPT["06c. Adaption Labs Invent (technology.cloud_computing)"]
    ADAPT -->|"AI rows -> RB-XXX"| RB
```

</details>

### Architectural Planes & Active v1 Adapters

| Cloud SRE Plane | Responsibility | Current Adapter (`v1`) |
|---|---|---|
| **Telemetry Collector** | Normalize cluster/service signals into a provider-agnostic `Snapshot` | `AWS EKS`, `EC2 K3s`, `kubeconfig`, HTTP probe, `/metrics` (`eks_service.py`) |
| **Deterministic Signal Gate** | Filter steady-state noise via thresholds, 3-poll trends, hysteresis & deduplication | `watcher.should_wake()` (`app/watcher/engine.py`) |
| **Workload Orchestrator** | Rank wakes by severity, coalesce sibling alerts, hold single-incident lock | `monitor_worker.py` (`asyncio.PriorityQueue`, single-process) |
| **Grounded Agent Engine** | Diagnose root cause and run bounded remediations + quiet-window verification | `LangGraph` + `Amazon Bedrock Converse` (`app/ai/engine.py`) |
| **Runbook Corpus** | Score incident telemetry against persistent & baseline playbooks dynamically per wake | `MongoDB sentinel.runbooks` + `data/runbooks/RB-001..018` (`runbook_loader.py`) |
| **Policy Guardrails** | Block destructive ops, enforce namespace boundary, cap scale/memory, tag self-changes | `inspect_tools.py` & `remediator.py` (`K8s API` + `Redis exec`) |
| **Memory & Human Ops** | Persist incident provenance, auto-page Slack on escalation, enforce human click resolve | `MongoDB` / JSON + `Slack Bot/Webhook` (`incident_memory.py`, `slack_notifier.py`) |
| **Continuous Learning** | Invent synthetic Cloud SRE datasets (`technology.cloud_computing`) and save AI rows straight to MongoDB runbooks | `Adaption Labs` `datasets.invent` + `adapt` (`adaption_service.py`) |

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
    AI --> LEARN["Adaption Invent (technology.cloud_computing) -> MongoDB Runbooks"]
    ESC --> LEARN
```

</details>

- **Manual-only human resolution:** Saving a custom or AI-generated runbook (`POST /api/v1/telemetry/runbooks` or `to-runbook`) records `source_incident` lineage without altering incident status; `resolved_by="human"` (`escalated_resolved`) is written only when an operator clicks **Mark resolved** or **Resolve and resume**.
- **Zero silent drops on escalation:** Any AI run that ends without verified recovery (`unresolved`, `mitigated`, or agent error) records `outcome="escalated"` and triggers `send_slack_escalation()`.
- **Cloud SRE dataset synthesis (`Adaption Sync`):** Generates synthetic training pairs (`5` / `10` / `25` rows) using `client.datasets.invent(..., subdomains=["technology.cloud_computing"])` from any clicked incident or custom topic, then lets you save generated playbooks directly to MongoDB runbooks.

---

## Adaption Labs & Persistent Runbooks

SENTINEL closes the loop between live incidents, synthetic dataset generation, and persistent runbook retrieval — without cluttering Git on runtime saves or losing runbooks on ephemeral hosts like Render.

```mermaid
flowchart TD
    SRC["1. Seed Prompt (Selected Incident or Custom Cloud SRE Topic)"] --> INV["2. Adaption AI Invent (subdomains: technology.cloud_computing)"]
    INV --> POLL["3. Workspace Datasets View (SENTINEL filter + 12s auto-poll)"]
    POLL -->|"status: succeeded (enhanced_prompt + enhanced_completion)"| SAVE["4. Save Row or All Rows -> Runbook"]
    SAVE -->|"MONGO_URI connected (primary)"| MDB["5a. MongoDB sentinel.runbooks (content + metadata only, zero Git diff)"]
    SAVE -->|"MongoDB offline (fallback)"| DISK["5b. Local fallback file (data/runbooks/RB-XXX.md)"]
    GITRB["5c. Built-in defaults (data/runbooks/RB-001..018)"] --> LOAD["6. Runtime Retrieval (fetch_runbooks + lookup_runbook)"]
    MDB --> LOAD
    DISK --> LOAD
```

### How Adaption Sync Works

| Feature | How It Works |
|---|---|
| **AI Invent (`datasets.invent`)** | Seeds `dataset_prompt` from an incident (`From Incident`) or a Cloud Computing template (`Custom Prompt`), locked to `subdomains=["technology.cloud_computing"]` (`5`, `10`, or `25` rows). Outputs `enhanced_prompt` (alert snapshot) + `enhanced_completion` (ready-to-use Markdown SRE playbook). |
| **Workspace Datasets Browser** | **SENTINEL** filter hides external `"Invented dataset"` drafts by default (`All` shows the full workspace). Polls active `running`/`pending` jobs every `12s` and lets you trigger **Start Adapt Run** on any `awaiting_input` uploads. |
| **Direct Runbook Export** | Click **Save to Runbook (.md)** on any generated row or **Save All Rows -> Runbook (.md)** to store the playbook in MongoDB (`sentinel.runbooks`) with clean `RB-XXX` numbering and zero duplicate H1/frontmatter bloat. |
| **Persistent Storage Design** | Runtime runbooks save **only structured `content` + metadata in MongoDB** (`storage: "mongodb"`), surviving Render redeploys while keeping Git clean. Built-in `RB-001`–`RB-018` in `data/runbooks/` serve as baseline defaults; `fetch_runbooks()` matches both explicit triggers/branches and dynamic Markdown content automatically. |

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
| `MONGO_URI`, `MONGO_DATABASE` | Primary persistent store for `incidents` (`JSON` fallback) and runtime `runbooks` (disk fallback) | `mongodb://localhost:27017`, `sentinel` |
| `SLACK_WEBHOOK_URL` / `SLACK_BOT_TOKEN` | Slack destination for automatic and manual escalations | unset |
| `ADAPTION_API_KEY` | Adaption Labs SDK key for `datasets.invent`, workspace dataset inspection, and `adapt` runs | unset |

---

## Control Plane API (`/api/v1/telemetry`)

| Endpoint | Purpose |
|---|---|
| `GET /stream` | Continuous SSE stream of cluster snapshots, pod states, and live AI trace steps |
| `GET /status`, `POST /monitor`, `POST /resume` | Background worker telemetry, on-demand stateless scan, and lock release |
| `GET /incidents`, `DELETE /incidents/{id}` | Query incident ledger or remove an incident record |
| `POST /incidents/{id}/outcome`, `/assign`, `/escalate` | Manual resolution (`escalated_resolved`), assignee tracking, or Slack escalation |
| `GET /monitored-pods`, `POST /monitored-pods` | Restrict background monitoring to checked workloads (`null` watches all) |
| `GET /runbooks`, `POST /runbooks` | List incident/Adaption runbooks or save a new runbook to MongoDB (`disk` fallback) |
| `POST /adaption/invent` | Generate a synthetic Cloud SRE dataset via Adaption AI (`technology.cloud_computing`) |
| `POST /adaption/ingest-incident` | Invent an Adaption AI dataset (`technology.cloud_computing`) seeded from one clicked incident |
| `GET /adaption/datasets`, `/adaption/datasets/{id}` | List workspace datasets and inspect row payloads (`enhanced_prompt` / `enhanced_completion`) |
| `POST /adaption/datasets/{id}/adapt` | Start an Adaption AI adaptation run on an `awaiting_input` dataset |
| `POST /adaption/datasets/{id}/to-runbook` | Export one row or compiled dataset rows straight into MongoDB `sentinel.runbooks` |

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
data/runbooks/  Baseline Markdown SRE playbooks (runtime runbooks persist cleanly to MongoDB)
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
