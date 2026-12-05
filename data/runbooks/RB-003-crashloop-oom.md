---
id: RB-003
title: Pod CrashLoopBackOff & OOMKilled Recovery
alert_types:
  - incident
branches:
  - container_crash
triggers:
  - pod_crash_loop
  - container_restart_spike
  - k8s_warning_event
keywords:
  - crashloopbackoff
  - oomkilled
  - oomkilling
  - exit code 137
  - backoff
  - terminated
inspect_commands:
  - kubectl describe pod <pod> -n <namespace>
  - kubectl logs <pod> -c <container> -n <namespace> --previous --tail=50
  - kubectl rollout history deployment/<deployment> -n <namespace>
  - kubectl get deployment <deployment> -n <namespace> -o yaml
auto_actions:
  - patch_memory_limit
  - rollout_undo
  - rollout_restart
escalate_when:
  - Missing Secret, ConfigMap, or environment variable causing exit code 1
  - Database migration failure or external credential error
  - Crash persists after rollback
---

# RB-003: Pod CrashLoopBackOff & OOMKilled Recovery

## Purpose
Diagnose why a container is repeatedly crashing (`CrashLoopBackOff`) and choose the exact fix rather than blindly restarting.

## Inspection Steps (Before Recommending Action)
1. Inspect `Last State` exit code and termination reason (`kubectl describe pod`).
2. Fetch logs from the crashed container instance (`kubectl logs --previous`).
3. Check recent deployment rollouts (`kubectl rollout history`) and current resource limits (`kubectl get deployment`).

## Diagnosis & Decision Rules
- **Exit Code 137 / `OOMKilled` / `OOMKilling` event**: Restarting alone will OOM again. Recommend increasing memory limits (`kubectl set resources deployment/<deployment> -c=<container> --limits=memory=1280Mi -n <namespace>`).
- **Exit Code 1 with application error right after a recent rollout revision**: Recommend rolling back (`kubectl rollout undo deployment/<deployment> -n <namespace>`).
- **Transient startup race while dependencies are now healthy**: Recommend `kubectl rollout restart deployment/<deployment> -n <namespace>`.
- **Missing Secret/ConfigMap, invalid credentials, or DB migration lock**: **Assign to human** immediately.
