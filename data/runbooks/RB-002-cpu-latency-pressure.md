---
id: RB-002
title: CPU Saturation & Probe Latency Precaution
alert_types:
  - precaution
  - incident
branches:
  - resource_pressure
  - app_degraded
triggers:
  - cpu_pressure_precaution
  - cpu_saturation
  - probe_latency_precaution
  - probe_high_latency
  - log_warn_burst
keywords:
  - cpu
  - latency
  - thread pool
  - queue depth
  - slow
  - timeout budget
inspect_commands:
  - kubectl describe pod <pod> -n <namespace>
  - kubectl get deployment <deployment> -n <namespace> -o yaml
  - kubectl top node <node>
auto_actions:
  - scale_deployment
  - rollout_restart
escalate_when:
  - Latency comes from a downstream database or external third-party API
  - Cluster node CPU is saturated (> 90%) and cannot schedule additional replicas
---

# RB-002: CPU Saturation & Probe Latency Precaution

## Purpose
Mitigate rising CPU usage and HTTP latency degradation before health probes time out and cause 503/504 errors.

## Inspection Steps (Before Recommending Action)
1. Check deployment replica count and CPU requests/limits (`kubectl get deployment`).
2. Check pod events and probe configuration (`kubectl describe pod`).
3. Check node CPU headroom (`kubectl top node`).

## Diagnosis & Decision Rules
- **Single pod CPU >= 650m with node headroom and elevated thread-pool queue depth**: Recommend scaling replicas (`kubectl scale deployment/<deployment> --replicas=2 -n <namespace>`) to distribute load.
- **CPU normal but worker threads appear wedged**: Recommend `kubectl rollout restart deployment/<deployment> -n <namespace>`.
- **Downstream DB/API is the bottleneck or node CPU is exhausted**: **Assign to human** so scaling doesn't overload the downstream database.
