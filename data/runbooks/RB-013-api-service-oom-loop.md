---
id: RB-013
title: API Service OOMKill Crash Loop (oom)
alert_types:
  - incident
  - precaution
branches:
  - container_crash
  - resource_pressure
triggers:
  - pod_crash_loop
  - container_restart_spike
  - mem_precaution
  - k8s_warning_event
keywords:
  - api-service
  - oom
  - oomkilled
  - exit code 137
  - crashloopbackoff
  - fault
inspect_commands:
  - kubectl_describe_pod
  - kubectl_logs_previous
  - kubectl_get_deployment
auto_actions:
  - kubectl_command
escalate_when:
  - OOMKilled persists after clearing FAULT=none on deployment/api-service
---

# RB-013: Scenario 2 — OOMKill Loop (`api-service`)

## Root Cause & Symptoms
- Pod restarts climb, `Last State: Terminated (Reason: OOMKilled, Exit Code: 137)`, transitioning to `CrashLoopBackOff`.
- `deployment/api-service` has `FAULT=oom` in container env vars.
- **Trap:** `rollout restart` alone does **NOT** fix this because the new pod inherits `FAULT=oom` and OOMKills again.

## Guaranteed Fix
- Clear the fault env var on `api-service`:
  - `kubectl set env deployment/api-service FAULT=none -n chaos-lab`

## Verify
- Wait for the updated pod to roll out (`Ready=True`), confirm memory stabilizes well below its limit, and verify zero new restarts.
