---
id: RB-011
title: Chaos Lab v2 Scenario Triage & Remediation Matrix
alert_types:
  - precaution
  - incident
branches:
  - app_degraded
  - container_crash
  - resource_pressure
triggers:
  - log_error_burst
  - pod_not_ready
  - pod_crash_loop
  - probe_failed
  - probe_high_latency
  - container_restart_spike
keywords:
  - chaos-lab
  - shop-service
  - payment-service
  - pricing_v2
  - payment_fallback
  - load_shedding
  - crash_process
  - db pool
  - quote cache
  - audit
  - oomkilled
inspect_commands:
  - get_runtime_flags
  - kubectl_inspect(command="kubectl -n chaos-lab exec deploy/redis -- redis-cli LRANGE audit 0 9")
  - kubectl_inspect(command="kubectl -n chaos-lab exec deploy/redis -- redis-cli MGET flag:pricing_v2 flag:payment_fallback flag:load_shedding flag:crash_process")
  - kubectl_logs_live
  - kubectl_describe_pod
  - check_service_health
auto_actions:
  - set_feature_flag
  - rollout_restart
  - rollout_undo
  - scale_deployment
  - patch_memory_limit
  - kubectl_command
escalate_when:
  - Root cause persists after applying the scenario fix and controlled restart
---

# RB-011: Chaos Lab v2 Scenario Matrix (`chaos-lab`)

## Architecture & Key Clues
- Traffic flow: `loadgen (4 rps, retries)` -> `shop-service` -> `payment-service` + `Redis` (`flag:*`, `audit`).
- `shop-service` checkout holds a DB connection (`POOL_SIZE=8`) across the `payment-service` call.
- Feature flags in Redis (must include `flag:` prefix): `flag:pricing_v2`, `flag:payment_fallback`, `flag:load_shedding`, `flag:crash_process`.
- Always check the change log first: `kubectl -n chaos-lab exec deploy/redis -- redis-cli LRANGE audit 0 9`.

## Scenario 1: Payment Provider Brownout (Cascading Dependency Failure)
- **Signals:** `p95` latency > 2s, 5xx spikes, `db_pool_in_use=8/8`, `db_pool_timeouts_total` up, `payment_call_duration_seconds` up; CPU/memory/restarts flat.
- **Traps:** Do **NOT** restart `shop-service` (does not fix `payment-service`).
- **Fix / Mitigation:**
  - Mitigation: `SET flag:payment_fallback on` (`close_status="mitigated"`).
  - Fix: `kubectl -n chaos-lab rollout restart deployment/payment-service` (`close_status="resolved"`).

## Scenario 2: Bad Release (`pricing_v2` Memory Leak -> OOMKilled)
- **Signals:** `audit` shows deploy + `flag:pricing_v2 on`; memory climbs (~1.6MB/s) toward 256Mi, quote cache warnings, `OOMKilled` (exit 137).
- **Traps:** Raising memory limit only buys time; restarting `shop-service` only resets memory for ~2 minutes.
- **Fix / Mitigation:**
  - Mitigation (fast, frees cache): `SET flag:pricing_v2 off`.
  - Fix (permanent): `kubectl -n chaos-lab rollout undo deployment/shop-service`.

## Scenario 3: Traffic Surge & CPU Saturation (Retry Storm)
- **Signals:** Request rate ~8x, CPU pegged at `250m` limit + throttling, high in-flight/latency, timeouts; `payment-service` latency & audit log normal.
- **Traps:** Do **NOT** restart `shop-service` (drops in-flight work, no capacity added).
- **Fix / Mitigation:**
  - Fix: `kubectl -n chaos-lab scale deployment/shop-service --replicas=3` OR raise CPU limit (`kubectl -n chaos-lab set resources deployment/shop-service --limits=cpu=1000m`).
  - Mitigation: `SET flag:load_shedding on` (fast-fails excess with HTTP 429; mark `"mitigated"`).

## Scenario 4: Pod Failure (`flag:crash_process` CrashLoopBackOff)
- **Signals:** `FATAL` exit countdown (~20s), exit code `1` (`Error`, not `OOMKilled`), `CrashLoopBackOff`, `audit` shows `flag:crash_process on`.
- **Traps:** Do **NOT** only restart or scale `shop-service` while `flag:crash_process` is still `on`.
- **Fix:**
  1. `SET flag:crash_process off`
  2. `kubectl -n chaos-lab rollout restart deployment/shop-service` (if pod is backed off or cached the flag).

## Verify Gate
- Pods `Running` & `Ready=True`, 5xx ratio `< 1%`, `p95` latency `< 500ms`, pool in use `< 70%`, memory `< 70%` of limit, no new restarts, CPU throttling `< 10%`.
- Use `close_status="mitigated"` when relying on `payment_fallback`, `load_shedding`, or `pricing_v2=off` without rollback; use `"resolved"` when the underlying root cause is fixed.
