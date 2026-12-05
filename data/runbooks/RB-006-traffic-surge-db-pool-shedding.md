---
id: RB-006
title: Sustained Traffic Surge & DB Connection Pool Exhaustion
alert_types:
  - precaution
  - incident
branches:
  - app_degraded
  - resource_pressure
triggers:
  - log_error_burst
  - probe_failed
  - probe_high_latency
  - db_pool_precaution
  - queue_lag_precaution
keywords:
  - db pool
  - pool exhausted
  - in_use=8/8
  - waited
  - checkout
  - charge
  - payment provider
  - load_shedding
  - 503
  - 429
inspect_commands:
  - kubectl_get_deployment
  - kubectl_describe_pod
  - kubectl_logs_previous
  - get_runtime_flags
  - check_service_health
auto_actions:
  - set_feature_flag
  - scale_deployment
escalate_when:
  - Upstream traffic exceeds safe shed/capacity bounds after load shedding is active
  - Downstream database or payment-service remains degraded after mitigation
---

# RB-006: Sustained Traffic Surge & DB Pool Exhaustion

## Root Pattern (Where the Problem Lives)
- Each application pod holds a fixed per-pod database connection pool (`POOL_SIZE=8`) across slow downstream HTTP calls (`charge()` -> `payment-service`).
- Under sustained demand spikes, scaling replicas spins up clean pools briefly, then sends more concurrent requests into the shared downstream dependency and re-saturates every pod's DB pool (`db pool exhausted: waited ... in_use=8/8` / HTTP `503`).
- More copies of a component hammering a saturated dependency do NOT remove the bottleneck.

## Diagnostic & Remediation Rules
1. **Check where the bottleneck lives**:
   - Inspect deployment replicas/limits (`kubectl_get_deployment`), pod events/termination reasons (`kubectl_describe_pod`), previous/current logs (`kubectl_logs_previous`), runtime feature flags (`get_runtime_flags`), and user-facing health (`check_service_health`).
   - Do **NOT** trust `/health == 200` alone when `/checkout` requests are timing out on the DB pool.
2. **Choose the right class of action (one action at a time)**:
   - If `flag:load_shedding` is `off` and checkout traffic is exhausting the DB pool (`in_use=8/8`), enable fail-fast load shedding via `set_feature_flag(flag_name="flag:load_shedding", value="on")` — classify this as **`mitigation`** (reduces blast radius & preserves healthy requests, but root capacity/surge cause remains open).
   - If `flag:payment_fallback` is relevant to failing downstream payment calls after verifying logs, evaluate carefully with a discriminating inspect check first.
   - Only use bounded `scale_deployment` (+1 replica) when node headroom is healthy, DB/downstream latency is NOT saturating, and no recent scale was refuted.
3. **Close Discipline**:
   - Load shedding (`flag:load_shedding = on`) is a **mitigation**, NEVER close it as `"resolved"` — close as `"mitigated"` and document what upstream/capacity investigation remains for humans.
