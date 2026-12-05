---
id: RB-017
title: API Service Fatal Config CrashLoop Exit 1 (crash_loop)
alert_types:
  - incident
branches:
  - container_crash
triggers:
  - pod_crash_loop
  - pod_not_ready
  - container_restart_spike
  - log_error_burst
  - k8s_warning_event
keywords:
  - api-service
  - crash_loop
  - invalid config flag
  - exit code 1
  - fatal
  - error
  - crashloopbackoff
inspect_commands:
  - kubectl_describe_pod
  - kubectl_logs_live
  - kubectl_logs_previous
  - kubectl_get_deployment
auto_actions:
  - kubectl_command
escalate_when:
  - Container continues exiting with code 1 after setting FAULT=none
---

# RB-017: Scenario 6 — CrashLoop (`crash_loop` Fatal Exit 1)

## Root Cause & Symptoms
- Pod exits roughly every 20s with `Last State: Terminated (Reason: Error, Exit Code: 1)` (**not** `OOMKilled`).
- Logs show: `CRITICAL FATAL: invalid config flag active, exiting with code 1`.
- **Trap:** `rollout restart` alone does **NOT** fix this because `FAULT=crash_loop` remains in `deployment/api-service` env vars.

## Guaranteed Fix
- Clear the fault env var on `api-service`:
  - `kubectl set env deployment/api-service FAULT=none -n chaos-lab`

## Verify
- Confirm the new pod rolls out to `Running` + `Ready=True`, stays up past 30s with zero restarts, and logs show no fatal errors.
