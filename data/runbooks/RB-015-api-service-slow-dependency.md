---
id: RB-015
title: API Service Slow Dependency & Retry Storm (slow_dep + loadgen)
alert_types:
  - incident
  - precaution
branches:
  - app_degraded
triggers:
  - db_pool_precaution
  - log_error_burst
  - probe_high_latency
keywords:
  - api-service
  - loadgen
  - slow_dep
  - retry storm
  - avg_latency_ms
  - db_pool_pct
  - 503
  - /health
inspect_commands:
  - kubectl_logs_live
  - kubectl_inspect(command="kubectl get deployment api-service loadgen -n chaos-lab -o yaml")
  - check_service_health
auto_actions:
  - kubectl_command
escalate_when:
  - 503 errors or DB pool exhaustion persist after FAULT=none and loadgen RPS=4
---

# RB-015: Scenario 4 — Slow Dependency + Retry Storm (`slow_dep`)

## Root Cause & Symptoms
- `avg_latency_ms ~ 2500`, `db_pool_pct = 100`, `503` errors, and `rps` elevated from client retries.
- **Red Herring:** `/health` still returns `200 OK`, and `rollout restart` alone does **NOT** fix the fault (`FAULT=slow_dep` + `loadgen RPS=12`).

## Guaranteed Fix (Run Both)
1. Clear the slow-dependency fault on `api-service`:
   - `kubectl set env deployment/api-service FAULT=none -n chaos-lab`
2. Stop the upstream retry/load storm on `loadgen`:
   - `kubectl set env deployment/loadgen RPS=4 -n chaos-lab`

## Verify
- Wait for both deployments to roll out, then confirm `db_pool_pct < 70%`, `avg_latency_ms < 500ms`, and zero `503` errors.
