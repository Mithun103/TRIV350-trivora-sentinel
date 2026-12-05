---
id: RB-012
title: API Service DB Pool Exhaustion & 503 Spike (pool)
alert_types:
  - incident
  - precaution
branches:
  - app_degraded
triggers:
  - db_pool_precaution
  - log_error_burst
  - probe_failed
keywords:
  - api-service
  - pool
  - db_pool_pct
  - pool exhausted
  - 503
  - service unavailable
  - error_rate_pct
inspect_commands:
  - kubectl_logs_live
  - kubectl_get_deployment
  - check_service_health
auto_actions:
  - rollout_restart
  - kubectl_command
escalate_when:
  - Pool exhaustion and 503 errors persist after clearing FAULT and restarting deployment/api-service
---

# RB-012: Scenario 1 — Pool / 5xx Spike (`api-service`)

## Root Cause & Symptoms
- `db_pool_pct = 100`, `error_rate_pct = 100%`, and live logs report `ERROR pool exhausted: 503 Service Unavailable`.
- Inspect `deployment/api-service` env vars to check whether `FAULT=pool` is set or if an in-process pool wedged.

## Guaranteed Fix
1. Restart the deployment to clear wedged connections:
   - `kubectl rollout restart deployment/api-service -n chaos-lab`
2. If `FAULT=pool` is set in deployment env vars, clear it first:
   - `kubectl set env deployment/api-service FAULT=none -n chaos-lab`

## Verify
- Confirm `deployment/api-service` is rolled out (`Ready=True`), `db_pool_pct < 70%`, and `error_rate_pct < 1%`.
