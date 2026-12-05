---
id: RB-009
title: Dependency Outage, Stale Endpoints & Readiness Mismatches
alert_types:
  - precaution
  - incident
branches:
  - app_degraded
triggers:
  - probe_failed
  - pod_not_ready
  - log_high_signal_warning
keywords:
  - dependency
  - upstream
  - downstream
  - dns
  - endpoints
  - endpointslice
  - dial tcp
  - connection refused
  - context deadline
  - name resolution
  - unavailable
inspect_commands:
  - kubectl_inspect(command="kubectl -n <namespace> get pods,svc,endpoints -o wide")
  - kubectl_inspect(command="kubectl -n <namespace> get endpointslices")
  - kubectl_describe_pod
  - get_runtime_flags
  - check_service_health
auto_actions:
  - set_feature_flag
  - rollout_restart
escalate_when:
  - Downstream dependency is externally hosted and remains unreachable
  - DNS resolution fails cluster-wide
---

# RB-009: Dependency Outage, Stale Endpoints & Readiness Mismatches

## Core Principle
**Do not restart a healthy caller when the broken state lives in a downstream or upstream dependency.**
Restarting or scaling a caller against an unavailable or slow dependency destroys warm connection pools or multiplies load on the failing dependency.

## Discriminating Checks
1. Inspect service routing & endpoint health in the namespace (`kubectl_inspect` on `pods,svc,endpoints` and `endpointslices`) to check whether backing pods exist and have `ready_addresses > 0`.
2. Check dependency pods and their current/previous logs (`kubectl_inspect` on `logs <dependency-pod>`) — confirm whether the dependency itself is unhealthy or slow before blaming the caller.
3. Check readiness probe events (`dial tcp ... connection refused` or `context deadline exceeded`) vs active application logs (`check_service_health`) to tell probe timeout/path mismatches apart from dependency stalls.

## Cause-Specific Recovery Rules
1. **Downstream dependency unhealthy (not the caller)**:
   - Follow the dependency's recovery path first if the failing dependency is a workload in the same namespace (e.g., inspect dependency pod/rollout/flags).
   - If the app exposes a safe fallback or shedding flag (`flag:payment_fallback` or `flag:load_shedding` via `set_feature_flag`), apply it as a **`mitigation`** to protect caller availability, verify caller recovery, and close as **`mitigated`** (never `"resolved"` while the underlying dependency issue stays open).
2. **Stale endpoints or transient probe blip on caller**:
   - Verify whether new endpoints are already serving `200 OK` cleanly. If pods are `Ready=True` and current logs show zero errors, close cleanly instead of restarting healthy pods.
