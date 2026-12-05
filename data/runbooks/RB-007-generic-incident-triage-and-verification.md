---
id: RB-007
title: Kubernetes Service Incident Triage & Verification
alert_types:
  - precaution
  - incident
branches:
  - app_degraded
  - container_crash
  - resource_pressure
triggers:
  - log_error_burst
  - log_warn_burst
  - log_high_signal_warning
  - container_restart_spike
  - pod_not_ready
  - pod_crash_loop
keywords:
  - triage
  - crashloopbackoff
  - not ready
  - latency
  - saturation
  - rollout
  - audit
  - verify
  - error rate
inspect_commands:
  - kubectl_inspect(command="kubectl -n <namespace> get deployments,pods,services,endpoints")
  - kubectl_inspect(command="kubectl -n <namespace> get events --sort-by=.metadata.creationTimestamp")
  - kubectl_describe_pod
  - kubectl_logs_live
  - kubectl_logs_previous
  - kubectl_rollout_history
  - get_runtime_flags
  - check_service_health
auto_actions:
  - set_feature_flag
  - rollout_undo
  - rollout_restart
  - scale_deployment
  - patch_memory_limit
  - kubectl_command
escalate_when:
  - Two remediation attempts fail or cause persists after authoritative fix
  - Missing Secret value, broken application code panic requiring patch, or external unrecoverable outage
---

# RB-007: Kubernetes Service Incident Triage & Verification

## 1. Establish Scope & Collect Evidence (Read-Only First)
- Confirm target namespace, workload, replicas, and endpoints (`kubectl -n <ns> get deployments,pods,services,endpoints`).
- Check pod conditions, termination reason, exit code, and events (`kubectl_describe_pod`, `kubectl -n <ns> get events --sort-by=.metadata.creationTimestamp`).
- Read **both** live logs (`kubectl_logs_live`) and historical crash logs (`kubectl_logs_previous` only when restarted).
- Check recent deployments & change audit logs (`kubectl_rollout_history`, `get_runtime_flags`, Redis `LRANGE audit 0 9` if present).

## 2. Classify the Symptom
| Observed symptom | Check first | Common causes to confirm |
|---|---|---|
| Repeated restarts / `CrashLoopBackOff` | Previous logs, termination reason & exit code, events, audit log | Process crash (`Error` exit 1), OOM (`OOMKilled` exit 137), bad flag/config, failed probe |
| Running but `NotReady` | Readiness probe events, endpoints, startup/live logs | Init failure, saturated dependency/pool, probe timeout, insufficient capacity |
| Rising latency or 5xx errors | Request rate, dependency latency, DB pool/queue use | Slow downstream dependency, pool saturation, retry storm, recent release |
| Sudden traffic or queue growth | Request rate, retries, in-flight work, CPU throttling | Traffic surge, retry amplification, stuck work |
| Resource use near limit | Memory/CPU trends, throttling, `OOMKilled` reason | Memory leak (`pricing_v2` cache), capacity shortage, expensive code path |
| Errors persist after apparent fix | Live flags/config, current pod state, other replicas | Fix used wrong key/target, app cached startup state (needs restart), secondary fault |

## 3. Choose Cause-Specific Recovery
- **Bad release:** Roll back (`rollout_undo`) if a known-good prior revision is implicated, or turn off the regression feature flag first.
- **Bad configuration / feature flag:** Fix the authoritative source first (e.g., `SET flag:<name> off`), then confirm all replicas picked it up; restart only if the app caches startup state.
- **Dependency failure:** Confirm the downstream dependency is unhealthy before restarting it; use fallback mitigation (`payment_fallback`) or restart the broken dependency, **not** the healthy caller.
- **Traffic overload / retry storm:** Scale replicas (`scale_deployment`) or raise CPU limits if node capacity allows, or enable `load_shedding` (`mitigated`). Restarting drops in-flight work and does not add capacity.
- **Crash loop:** Fix the flag/config causing the crash **before** restarting; restarting alone loops.

## 4. Verify Gate
- Do not close on one good probe or right after submitting an action.
- Confirm: pods `Running` & `Ready=True`, zero new error bursts in live logs, HTTP probe healthy (`< 500ms`), and scenario signals (pool, memory, CPU throttling) back within healthy bounds.
- Mark `close_status="mitigated"` if only a fallback/shedding/flag workaround is in place; mark `"resolved"` when the root cause is removed.
