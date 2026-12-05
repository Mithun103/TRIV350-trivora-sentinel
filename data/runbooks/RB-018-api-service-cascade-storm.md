---
id: RB-018
title: API Service Multi-Fault Cascade Storm Recovery (cascade)
alert_types:
  - incident
  - precaution
branches:
  - container_crash
  - resource_pressure
  - app_degraded
triggers:
  - pod_crash_loop
  - db_pool_precaution
  - log_error_burst
  - probe_high_latency
  - mem_precaution
  - cpu_precaution
keywords:
  - api-service
  - loadgen
  - cascade
  - v2-canary
  - 100m
  - rps=12
  - oomkilled
  - 503
  - crashloopbackoff
inspect_commands:
  - kubectl_inspect(command="kubectl get deployment api-service loadgen -n chaos-lab -o yaml")
  - kubectl_describe_pod
  - kubectl_logs_live
  - kubectl_logs_previous
auto_actions:
  - kubectl_command
  - scale_deployment
escalate_when:
  - Any symptom remains after clearing FAULT/APP_VERSION, restoring 200m CPU, scaling, and resetting loadgen RPS=4
---

# RB-018: Scenario 7 — Cascade Storm (`cascade`)

## Root Cause & Symptoms
- Compound fault state: `api-service` has `FAULT=cascade`, `APP_VERSION=v2-canary`, CPU limit reduced to `100m`, and `loadgen` is driving `RPS=12`.
- Progression:
  - `0–20s`: CPU throttled at `100m`, `avg_latency_ms > 1500`.
  - `20–40s`: `db_pool_pct = 100`, `503 Service Unavailable`.
  - `40s+`: `OOMKilled (137)` -> `CrashLoopBackOff`.
- **Why single commands fail:** Restarting keeps `FAULT=cascade`, `cpu=100m`, and `RPS=12`; clearing `FAULT=none` alone still leaves `12 rps` overwhelming the `100m` CPU cap.

## Guaranteed Fix (Run in Order)
1. Clear fault mode and canary version:
   - `kubectl set env deployment/api-service FAULT=none APP_VERSION=v1 -n chaos-lab`
2. Restore CPU/memory limits and scale out to drain backlog:
   - `kubectl set resources deployment/api-service -c=api-service --limits=cpu=200m,memory=128Mi -n chaos-lab`
   - `kubectl scale deployment/api-service --replicas=3 -n chaos-lab`
3. Stop the upstream traffic surge:
   - `kubectl set env deployment/loadgen RPS=4 -n chaos-lab`
4. After rollout settles and metrics recover, scale back to baseline:
   - `kubectl scale deployment/api-service --replicas=1 -n chaos-lab`

## Verify
- Confirm `api-service` (`APP_VERSION=v1`, `cpu=200m`) and `loadgen` (`RPS=4`) are `Ready=True`, `db_pool_pct < 70%`, `avg_latency_ms < 500ms`, and zero `503` or `OOMKilled` events remain.
