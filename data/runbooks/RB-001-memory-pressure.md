---
id: RB-001
title: Memory Pressure & Leak Precaution
alert_types:
  - precaution
  - incident
branches:
  - resource_pressure
triggers:
  - memory_pressure_precaution
  - memory_saturation
keywords:
  - memory
  - heap
  - gc pause
  - oom
  - memory pressure
inspect_commands:
  - kubectl describe pod <pod> -n <namespace>
  - kubectl get deployment <deployment> -n <namespace> -o yaml
  - kubectl top node <node>
auto_actions:
  - rollout_restart
  - patch_memory_limit
escalate_when:
  - Memory limit is already at or above node ceiling (>= 2048Mi)
  - Node itself shows MemoryPressure condition
  - Memory immediately spikes again within minutes after restart (active code leak)
---

# RB-001: Memory Pressure & Leak Precaution

## Purpose
Prevent an `OOMKilled` outage when container memory climbs toward its cgroup limit while the pod is still running and serving traffic.

## Inspection Steps (Before Recommending Action)
1. Inspect pod conditions and container resource limits (`kubectl describe pod`).
2. Inspect the deployment's current `resources.limits.memory` and replica count (`kubectl get deployment`).
3. Verify the host node has free memory headroom (`kubectl top node`).

## Diagnosis & Decision Rules
- **Gradual heap growth / GC pause warnings with limit headroom**: Recommend a graceful `kubectl rollout restart deployment/<deployment> -n <namespace>` to drain leaked memory before OOM hits.
- **Configured memory limit is too tight (e.g., <= 850Mi) and node has capacity**: Recommend patching memory limit (`kubectl set resources deployment/<deployment> --limits=memory=1280Mi`) or increasing replicas.
- **Node under MemoryPressure or leak returns immediately after restart**: **Assign to human** with heap/GC evidence for code profiling.
