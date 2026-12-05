---
id: RB-005
title: ImagePullBackOff & Pod Scheduling Failures
alert_types:
  - incident
branches:
  - container_crash
triggers:
  - pod_crash_loop
  - pod_not_ready
  - k8s_warning_event
keywords:
  - imagepullbackoff
  - errimagepull
  - failedscheduling
  - unauthorized
  - pending
  - insufficient memory
  - pull image
inspect_commands:
  - kubectl describe pod <pod> -n <namespace>
  - kubectl rollout history deployment/<deployment> -n <namespace>
  - kubectl get deployment <deployment> -n <namespace> -o yaml
  - kubectl top node <node>
auto_actions:
  - rollout_undo
escalate_when:
  - 401 Unauthorized / ECR registry authentication or IAM role permission error
  - FailedScheduling due to insufficient cluster node CPU/memory or PVC bind failure
  - Previous rollout revision is unavailable
---

# RB-005: ImagePullBackOff & Pod Scheduling Failures

## Purpose
Handle pods stuck in `Pending` or `ImagePullBackOff` where the container never starts.

## Inspection Steps (Before Recommending Action)
1. Inspect exact pull or scheduling failure message (`kubectl describe pod`).
2. Check deployment image tag and rollout history (`kubectl get deployment`, `kubectl rollout history`).
3. If `FailedScheduling`, inspect node capacity (`kubectl top node`).

## Diagnosis & Decision Rules
- **Bad image tag from a recent deployment (e.g. non-existent tag) and a healthy previous revision exists**: Recommend `kubectl rollout undo deployment/<deployment> -n <namespace>`.
- **401 Unauthorized / ECR IAM permission error**: **Assign to human** immediately (registry credentials/IAM must be fixed).
- **FailedScheduling (insufficient CPU/memory or missing PVC)**: **Assign to human** (cluster autoscaler / node group / storage intervention needed).
