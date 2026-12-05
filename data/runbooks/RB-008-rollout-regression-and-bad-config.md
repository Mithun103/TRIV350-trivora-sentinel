---
id: RB-008
title: Rollout Regression & Configuration / Feature Flag Errors
alert_types:
  - precaution
  - incident
branches:
  - app_degraded
  - container_crash
triggers:
  - pod_not_ready
  - k8s_warning_event
  - container_restart_spike
keywords:
  - rollout
  - revision
  - regression
  - configmap
  - feature flag
  - invalid setting
  - incompatible
  - incomplete rollout
  - change-cause
  - flag:
inspect_commands:
  - kubectl_rollout_history
  - kubectl_get_deployment
  - kubectl_describe_pod
  - get_runtime_flags
  - kubectl_inspect(command="kubectl -n <namespace> logs <pod> -c <container> --since=30m --timestamps")
auto_actions:
  - rollout_undo
  - set_feature_flag
  - rollout_restart
escalate_when:
  - Missing Kubernetes Secret / external credential preventing startup
  - Known-good prior revision does not exist and code fix is required
---

# RB-008: Rollout Regression & Configuration / Feature Flag Errors

## Scope & Discriminating Checks
Use this runbook when failure onset correlates with a recent deployment revision, ConfigMap update, probe setting mismatch, or runtime feature flag change:
1. Compare timestamp of the earliest error or Warning event against `kubectl_rollout_history` (`revision`, `change_cause`, `created_at`).
2. Inspect Deployment spec (`image`, `env_from`, `liveness_probe`, `readiness_probe`) via `kubectl_get_deployment`.
3. Inspect live runtime feature flags (`get_runtime_flags`) to verify whether a bad runtime toggle (`flag:pricing_v2`, `flag:payment_fallback`, `flag:load_shedding`) correlates with errors.

## Cause-Specific Recovery Rules
1. **Bad release / rollout regression**:
   - Confirm a healthy prior revision exists in `kubectl_rollout_history`.
   - Roll back cleanly with `rollout_undo` (`action_class="fix"`), wait for the rollout transition to finish, and verify current logs + endpoints across all new pods.
2. **Bad runtime feature flag or configuration**:
   - Correct the authoritative configuration source first (`set_feature_flag` for runtime feature flags).
   - Confirm via read-only inspection (`get_runtime_flags`) and fresh logs that every replica has picked up the corrected setting.
   - Issue a single controlled `rollout_restart` **only** if the application caches config at boot and does not reload dynamically.
3. **Startup crash loop caused by missing Secret or invalid immutable config**:
   - Do **not** spam `rollout_restart` when `exit_code == 1` stems from a missing Secret or broken environment variable; report the exact missing key/ref name (never secret values) and escalate to human.
