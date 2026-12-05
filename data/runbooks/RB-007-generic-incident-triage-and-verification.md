---
id: RB-007
title: Generic Service Error Triage & Post-Fix Verification
alert_types:
  - precaution
  - incident
branches:
  - app_degraded
  - container_crash
triggers:
  - log_error_burst
  - log_warn_burst
  - log_high_signal_warning
  - container_restart_spike
  - pod_not_ready
keywords:
  - runtimeerror
  - traceback
  - unhandled
  - exception
  - exit code 1
  - panic
  - startup failure
  - readiness probe
  - error rate
  - failing
  - triage
inspect_commands:
  - kubectl_inspect(command="kubectl -n <namespace> get deployments,pods,services,endpoints")
  - kubectl_inspect(command="kubectl -n <namespace> get events --sort-by=.metadata.creationTimestamp")
  - kubectl_describe_pod
  - kubectl_logs_previous
  - kubectl_inspect(command="kubectl -n <namespace> logs <pod> -c <container> --since=30m --timestamps")
  - kubectl_rollout_history
  - check_service_health
auto_actions:
  - rollout_undo
  - set_feature_flag
  - rollout_restart
  - scale_deployment
escalate_when:
  - Two remediation attempts fail or cause persists after authoritative fix
  - Missing Secret value, broken application code panic requiring patch, or external unrecoverable outage
---

# RB-007: Generic Service Error Triage & Post-Fix Verification

## 1. Establish Scope & Impact
Before modifying any workload, establish and record:
- **Target & symptom**: Affected namespace, deployment/workload, pod(s), endpoints, and user-visible error.
- **Onset & pattern**: When degradation began and whether errors are continuous, periodic, or tied to a deploy/traffic shift.
- **Last healthy baseline**: Compare error rate, latency, saturation, restarts, and resource usage against normal SLOs.
- **Guardrail**: Do not delete pods, restart workloads, or alter configuration before reading live evidence unless outage recovery requires immediate mitigation.

## 2. Read-Only Evidence Collection (Separate Current from Historical)
Run read-only checks to gather direct facts before hypothesizing:
1. Scope cluster objects & timeline: `kubectl -n <namespace> get deployments,pods,services,endpoints` and `kubectl -n <namespace> get events --sort-by=.metadata.creationTimestamp`.
2. Inspect affected deployment & pod state: `kubectl_describe_pod`, `kubectl_get_deployment`, `kubectl_rollout_history`.
3. **Distinguish current vs historical logs**: `--previous` logs show *past* crashes and do NOT by themselves prove the running container is currently failing. Always fetch current container logs (`--since=30m --timestamps`) alongside `--previous`.
4. Check node/pod resource metrics (`kubectl_top_node`) and functional impact (`check_service_health`).
5. **Credential hygiene**: Never read, print, or expose Secret values, bearer tokens, or credentials.

## 3. Cause-First Classification Matrix (Treat as Hypotheses Until Verified)
Keep 2–3 competing hypotheses and pick the cheapest discriminating check:
- **Process crash / CrashLoop (Exit code != 0)**: Check termination reason + `--previous` logs -> distinguish OOM (137), app panic/exception, bad config, or probe kill (`RB-003` / `RB-008`).
- **Running but not Ready**: Check readiness probe events, service endpoints, and startup/dependency logs -> distinguish app init failure, unavailable dependency (`RB-009`), probe mismatch, or capacity shortage.
- **Rising latency or request error bursts**: Check downstream dependencies, pool/queue saturation (`RB-006`), or recent release/flag change (`RB-008`).
- **Sudden onset after rollout or config change**: Correlate timestamp with `kubectl_rollout_history` revisions or flag changes (`RB-008`).
- **Errors persist after an apparent fix**: Verify whether all replicas updated, old work is still draining, or retries are amplifying errors (`RB-010`).

## 4. Strict Verification Requirements
Never declare an incident resolved from one `200 OK` `/health` check or a `Running` pod phase:
1. The authoritative source/cause of the fault is corrected across **all** replicas.
2. Any rollout completed cleanly (`desired == updated == ready`, zero terminating pods).
3. **Current** container logs show zero new error recurrences after remediation (distinct from historical `--previous` logs).
4. Functional health check, probe latency, error rate, and dependent endpoints remain healthy over the soak observation window.
5. Label mitigations (such as load shedding or temporary scaling) as `"mitigated"`, reserving `"resolved"` strictly for verified cause removal.
