---
id: RB-010
title: Persistent Post-Fix Errors, Retry Storms & Stale In-Process State
alert_types:
  - precaution
  - incident
branches:
  - app_degraded
  - resource_pressure
triggers:
  - queue_lag_precaution
  - log_error_burst
  - container_restart_spike
keywords:
  - persists
  - retry storm
  - retry amplification
  - backlog
  - queue depth
  - draining
  - stale state
  - partial recovery
  - still degraded
  - still unhealthy
inspect_commands:
  - kubectl_inspect(command="kubectl -n <namespace> get pods -o wide")
  - kubectl_inspect(command="kubectl -n <namespace> logs <pod> -c <container> --since=30m --timestamps")
  - kubectl_get_deployment
  - get_runtime_flags
  - check_service_health
auto_actions:
  - set_feature_flag
  - rollout_restart
  - scale_deployment
escalate_when:
  - All workload replicas remain degraded after second verification loop
  - External retry traffic source continues driving overload despite load shedding
---

# RB-010: Persistent Post-Fix Errors, Retry Storms & Stale State

## Why Errors Persist After an Apparent Fix
When an alert continues firing after a remediation already ran (or when one replica looks healthy while another keeps failing), check these four distinct hypotheses before retrying blindly:
1. **Fix not loaded everywhere**: Live configuration/flag was updated, or one replica kept stale in-memory config/connection pools.
2. **In-flight queue still draining**: Requests already queued before the fix are timing out during drain; check timestamps in current logs (`--since=30m --timestamps`) rather than pre-fix lines.
3. **Mixed replica state (partial failure)**: One pod is healthy while another pod (`5dg7h` vs `hc4p5`) still holds broken connections, leaked workers, or uneven load.
4. **Retry amplification or active external source**: Callers keep retrying failed requests, sustaining queue lag even after capacity increases.

## Cause-Specific Recovery Rules
1. **Active retry/queue amplification**:
   - Enable shedding or fallback mitigation (`set_feature_flag`) first so excess queued work fails fast instead of re-saturating connections.
   - Only consider `scale_deployment` if downstream dependencies and cluster node headroom are verified healthy.
2. **Authoritative cause fixed, stale in-process backlog remains**:
   - Confirm new bad traffic/config is stopped **first**.
   - Then perform **one** controlled `rollout_restart` on the affected deployment to flush stale process-local pools/state, wait for the rollout transition to complete (`desired == updated == ready`), and verify **all** pods cleanly over the soak window.
3. **Verification gate**:
   - Never repeat the exact same failed action without new discriminating evidence; after two failed fixes, escalate with the timeline and refuted hypotheses.
