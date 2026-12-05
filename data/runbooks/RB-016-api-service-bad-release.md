---
id: RB-016
title: API Service Bad Release v2 Regression & Memory Leak (bad_release)
alert_types:
  - incident
  - precaution
branches:
  - resource_pressure
  - container_crash
  - app_degraded
triggers:
  - probe_high_latency
  - mem_precaution
  - pod_crash_loop
  - container_restart_spike
keywords:
  - api-service
  - bad_release
  - app_version
  - v2
  - v1
  - oomkilled
  - memory leak
  - 350ms
inspect_commands:
  - kubectl_get_deployment
  - kubectl_describe_pod
  - kubectl_rollout_history
  - check_service_health
auto_actions:
  - kubectl_command
  - rollout_undo
escalate_when:
  - Memory growth or latency regression continues after restoring FAULT=none and APP_VERSION=v1
---

# RB-016: Scenario 5 — Bad Release (`bad_release` + `APP_VERSION=v2`)

## Root Cause & Symptoms
- Pod looks healthy for ~20s, then `avg_latency_ms` drifts toward `~350ms` and memory leaks steadily until `OOMKilled (137)`.
- `/health` reports `"version":"v2"` and `deployment/api-service` has `FAULT=bad_release` and `APP_VERSION=v2`.

## Guaranteed Fix
- Deterministically revert both env vars back to healthy `v1`:
  - `kubectl set env deployment/api-service FAULT=none APP_VERSION=v1 -n chaos-lab`
- *(Alternative if `v2` was only the immediately preceding revision: `kubectl rollout undo deployment/api-service -n chaos-lab`)*

## Verify
- Confirm `/health` reports `"version":"v1"`, memory stays flat, `avg_latency_ms < 500ms`, and zero restarts occur.
