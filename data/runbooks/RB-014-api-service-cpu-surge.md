---
id: RB-014
title: API Service CPU Throttling & Traffic Surge (cpu + loadgen)
alert_types:
  - incident
  - precaution
branches:
  - resource_pressure
  - app_degraded
triggers:
  - probe_high_latency
  - cpu_precaution
  - probe_failed
keywords:
  - api-service
  - loadgen
  - cpu
  - throttled
  - 200m
  - avg_latency_ms
  - rps
  - traffic surge
inspect_commands:
  - kubectl_get_deployment
  - kubectl_inspect(command="kubectl get deployment api-service loadgen -n chaos-lab -o yaml")
  - check_service_health
auto_actions:
  - kubectl_command
  - scale_deployment
escalate_when:
  - Latency remains > 500ms after clearing FAULT, scaling, and resetting loadgen RPS=4
---

# RB-014: Scenario 3 — CPU + Traffic Surge (`api-service` + `loadgen`)

## Root Cause & Symptoms
- `avg_latency_ms > 1500`, inbound `rps` elevated toward `12`, and container CPU is throttled at the `200m` limit.
- Both `api-service` (`FAULT=cpu`) and upstream `loadgen` (`RPS=12`) contribute to saturation.

## Guaranteed Fix (All Steps Required)
1. Scale `api-service` out to relieve immediate pressure:
   - `kubectl scale deployment/api-service --replicas=3 -n chaos-lab`
2. Clear the CPU fault env var:
   - `kubectl set env deployment/api-service FAULT=none -n chaos-lab`
3. Restore baseline traffic on `loadgen`:
   - `kubectl set env deployment/loadgen RPS=4 -n chaos-lab`
4. After rollout settles and latency normalizes, scale `api-service` back to baseline:
   - `kubectl scale deployment/api-service --replicas=1 -n chaos-lab`

## Verify
- Confirm `avg_latency_ms < 500ms`, `rps ~ 4`, pods `Ready=True`, and CPU below throttling threshold.
