---
id: RB-004
title: Application Degraded (HTTP 5xx While Pod Running)
alert_types:
  - incident
branches:
  - app_degraded
triggers:
  - probe_failed
  - log_error_burst
keywords:
  - "500"
  - "502"
  - "503"
  - "504"
  - connection pool
  - database
  - timed out
inspect_commands:
  - kubectl describe pod <pod> -n <namespace>
  - kubectl rollout history deployment/<deployment> -n <namespace>
  - kubectl get deployment <deployment> -n <namespace> -o yaml
auto_actions:
  - rollout_restart
  - rollout_undo
  - scale_deployment
escalate_when:
  - External database (RDS/Postgres) is unreachable or out of connections cluster-wide
  - Authentication failure / expired DB or API credentials in logs
---

# RB-004: Application Degraded (HTTP 5xx While Pod Running)

## Purpose
Resolve HTTP 5xx probe failures when Kubernetes still reports the pod as `Running` and `Ready`.

## Inspection Steps (Before Recommending Action)
1. Check pod readiness probes and recent events (`kubectl describe pod`).
2. Check if a recent deployment changed code or config (`kubectl rollout history`).
3. Check deployment replicas and resource limits (`kubectl get deployment`).

## Diagnosis & Decision Rules
- **Connection pool exhausted / wedged in-process state without a recent deploy**: Recommend `kubectl rollout restart deployment/<deployment> -n <namespace>` to reset connections cleanly.
- **Errors began immediately after the latest rollout revision**: Recommend `kubectl rollout undo deployment/<deployment> -n <namespace>`.
- **Upstream RDS/database outage, DNS failure, or expired credentials**: **Assign to human** (restarting app pods will not fix an external DB outage).
