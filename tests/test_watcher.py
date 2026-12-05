#!/usr/bin/env python
"""Test script for STEP 2: Dynamic SRE Trigger Watcher (Trends + Precautions + Incidents).

Tests:
1. Healthy telemetry -> wake=False, alert_type=none, status=healthy
2. All 5 coherent mock scenarios (2 precautionary + 3 active incidents)
3. Dynamic rolling trends below static thresholds:
   - Memory climbing 220Mi -> 340Mi -> 470Mi (< 650Mi) -> memory_rising_trend
   - CPU climbing 150m -> 280m -> 430m (< 650m) -> cpu_rising_trend
   - Probe latency climbing 140ms -> 290ms -> 520ms (< 900ms) -> probe_latency_rising_trend
4. High-signal single warning line (TLS expiry) -> immediate wake
5. Structured app_metrics (disk %, FD %, queue lag) with zero warning logs
6. Isolated generic warning hysteresis (pending -> precaution on 2nd poll)
7. Restart delta spike detection across polls
8. Cooldown deduplication, critical escalation, and incident resolution
"""

from __future__ import annotations

import sys

sys.path.insert(0, ".")

from app.services.mock_data import MOCK_SCENARIOS, generate_mock_snapshot
from app.watcher import derive_scope, evaluate_all_pods, initialize_watcher, reset_state, should_wake


def _healthy_snapshot(cpu: str = "120m", mem: str = "180Mi", latency_ms: int = 120) -> dict:
    return {
        "collected_at": "2026-12-04T06:00:00+00:00",
        "cluster": "test-cluster",
        "namespace": "default",
        "pods": [
            {
                "name": "sentinel-app-7d9f8b6c4-x2k9p",
                "phase": "Running",
                "ready": True,
                "node": "node-1",
                "containers": [
                    {"name": "sentinel-app", "ready": True, "restarts": 0, "state": "running"}
                ],
            }
        ],
        "logs": [
            {
                "pod": "sentinel-app-7d9f8b6c4-x2k9p",
                "container": "sentinel-app",
                "lines": ["2026-12-04T06:00:00+00:00 [INFO] Request processed successfully"],
            }
        ],
        "metrics": [
            {
                "pod": "sentinel-app-7d9f8b6c4-x2k9p",
                "containers": [{"name": "sentinel-app", "cpu": cpu, "memory": mem}],
            }
        ],
        "events": [],
        "probe": {"ok": True, "status_code": 200, "latency_ms": latency_ms},
    }


def main() -> None:
    print("=" * 80)
    print("STEP 2: DYNAMIC SRE TRIGGER WATCHER TEST")
    print("=" * 80)

    assert initialize_watcher()
    assert len(MOCK_SCENARIOS) == 5

    # 1. Healthy scenario
    reset_state()
    r = should_wake(_healthy_snapshot())
    print("1. Healthy:", r.alert_type, r.status, r.severity, r.predicted_branch, f"{r.eval_latency_ms}ms")
    assert not r.wake and r.alert_type == "none" and r.status == "healthy"

    # 2. All 5 coherent mock scenarios
    expected = {
        "memory_leak_precaution": ("precaution", "precaution", "warning", "resource_pressure"),
        "cpu_latency_precaution": ("precaution", "precaution", "warning", "resource_pressure"),
        "pod_crashloop_incident": ("incident", "firing", "critical", "container_crash"),
        "app_degraded_incident": ("incident", "firing", "critical", "app_degraded"),
        "image_pull_incident": ("incident", "firing", "critical", "container_crash"),
    }
    for idx, scenario in enumerate(MOCK_SCENARIOS, start=2):
        snap = generate_mock_snapshot("test-cluster", "default", scenario=scenario)
        res = should_wake(snap, stateless=True)
        exp_type, exp_status, exp_sev, exp_branch = expected[scenario]
        print(
            f"{idx}. {scenario}: wake={res.wake} type={res.alert_type} status={res.status} "
            f"sev={res.severity} branch={res.predicted_branch} ({len(res.triggers)} triggers, {res.eval_latency_ms}ms)"
        )
        assert res.wake
        assert res.alert_type == exp_type
        assert res.status == exp_status
        assert res.severity == exp_sev
        assert res.predicted_branch == exp_branch

    # 3. Dynamic rolling trends BELOW static thresholds
    reset_state()
    assert not should_wake(_healthy_snapshot(cpu="150m", mem="220Mi", latency_ms=140)).wake
    assert not should_wake(_healthy_snapshot(cpu="280m", mem="340Mi", latency_ms=290)).wake
    r_trend = should_wake(_healthy_snapshot(cpu="430m", mem="470Mi", latency_ms=520))
    trend_rules = {t["rule"] for t in r_trend.triggers}
    print("7. Dynamic 3-poll trend (<static limits):", r_trend.status, r_trend.wake, sorted(trend_rules))
    assert r_trend.wake and r_trend.status == "precaution"
    assert {"memory_rising_trend", "cpu_rising_trend", "probe_latency_rising_trend"} <= trend_rules

    # 4. Single high-signal warning line
    reset_state()
    single_warn = _healthy_snapshot()
    single_warn["logs"][0]["lines"] = ["2026-12-04T06:00:00Z [WARN] TLS certificate expires in 24 hours"]
    r_tls = should_wake(single_warn)
    print("8. Single high-signal warn:", r_tls.status, r_tls.wake, r_tls.triggers[0]["rule"])
    assert r_tls.wake and r_tls.status == "precaution"
    assert r_tls.triggers[0]["rule"] == "log_high_signal_warning"

    # 5. Structured app_metrics without warning logs
    reset_state()
    cap = _healthy_snapshot()
    cap["app_metrics"] = {"ephemeral_storage_pct": 82, "fd_usage_pct": 80, "queue_lag_s": 45}
    r_cap = should_wake(cap, stateless=True)
    cap_rules = {t["rule"] for t in r_cap.triggers}
    print("9. Structured app_metrics:", r_cap.status, r_cap.wake, sorted(cap_rules))
    assert r_cap.wake and r_cap.status == "precaution"
    assert {"disk_pressure_precaution", "fd_exhaustion_precaution", "queue_lag_precaution"} <= cap_rules

    # 6. Isolated generic warning hysteresis (pending -> precaution on 2nd poll)
    reset_state()
    slow = _healthy_snapshot(latency_ms=1100)
    r1 = should_wake(slow)
    print("10a. Isolated warning poll 1:", r1.status, r1.wake)
    assert not r1.wake and r1.status == "pending" and r1.alert_type == "precaution"
    r2 = should_wake(slow)
    print("10b. Isolated warning poll 2:", r2.status, r2.wake)
    assert r2.wake and r2.status == "precaution" and r2.alert_type == "precaution"

    # 7. Restart delta spike across polls
    reset_state()
    assert not should_wake(_healthy_snapshot()).wake
    restarted = _healthy_snapshot()
    restarted["pods"][0]["containers"][0]["restarts"] = 1
    r_spike = should_wake(restarted)
    print("11. Restart spike:", r_spike.status, r_spike.wake)
    assert r_spike.wake and r_spike.alert_type == "incident"
    assert any(t["rule"] == "container_restart_spike" for t in r_spike.triggers)

    # 8. Cooldown deduplication, critical escalation, and resolution
    reset_state()
    degraded = generate_mock_snapshot("test-cluster", "default", scenario="app_degraded_incident")
    crash = generate_mock_snapshot("test-cluster", "default", scenario="pod_crashloop_incident")
    assert should_wake(degraded).wake
    r_dup = should_wake(degraded)
    print("12a. Duplicate during cooldown:", r_dup.status, r_dup.wake)
    assert not r_dup.wake and r_dup.status == "cooldown"

    r_esc = should_wake(crash)
    print("12b. Critical escalation:", r_esc.status, r_esc.wake)
    assert r_esc.wake and r_esc.status == "firing"

    r_res = should_wake(_healthy_snapshot())
    print("12c. Resolution:", r_res.status, r_res.wake)
    assert not r_res.wake and r_res.status == "resolved"

    # 9. Symptom drift on the same crash shares one stable fingerprint
    reset_state()
    crash_p1 = generate_mock_snapshot("test-cluster", "default", scenario="pod_crashloop_incident")
    crash_p1["events"] = []
    crash_p2 = generate_mock_snapshot("test-cluster", "default", scenario="pod_crashloop_incident")
    w1 = should_wake(crash_p1)
    w2 = should_wake(crash_p2)
    print("13. Symptom drift stability:", w1.fingerprint, "==", w2.fingerprint, "w2.status=", w2.status)
    assert w1.wake and w1.fingerprint == w2.fingerprint
    assert not w2.wake and w2.status == "cooldown"

    # 10. Multi-pod snapshot avoids healthy pods[0] bias
    reset_state()
    multi = _healthy_snapshot()
    multi["pods"][0]["name"] = "ingress-proxy-6d9f8b6c4-aaaaa"
    multi["pods"].append(
        {
            "name": "payments-api-7b8c9d1e2-bbbbb",
            "phase": "CrashLoopBackOff",
            "ready": False,
            "node": "node-1",
            "containers": [{"name": "payments-api", "ready": False, "restarts": 4, "state": "waiting"}],
        }
    )
    w_multi = should_wake(multi, stateless=True)
    scope_multi = derive_scope(multi, w_multi.triggers)
    assert w_multi.wake and scope_multi == "default/payments-api-7b8c9d1e2-bbbbb", f"Expected payments-api pod, got {scope_multi}"

    multi_log = _healthy_snapshot()
    multi_log["pods"][0]["name"] = "ingress-proxy-6d9f8b6c4-aaaaa"
    multi_log["pods"].append(
        {
            "name": "payments-api-7b8c9d1e2-bbbbb",
            "phase": "Running",
            "ready": True,
            "node": "node-1",
            "containers": [{"name": "payments-api", "ready": True, "restarts": 0, "state": "running"}],
        }
    )
    multi_log["logs"].append(
        {
            "pod": "payments-api-7b8c9d1e2-bbbbb",
            "container": "payments-api",
            "lines": [
                "2026-12-05T10:00:00Z [ERROR] TimeoutException: upstream ledger timeout",
                "2026-12-05T10:00:01Z [ERROR] Database connection refused",
            ],
        }
    )
    w_multi_log = should_wake(multi_log, stateless=True)
    assert derive_scope(multi_log, w_multi_log.triggers) == "default/payments-api-7b8c9d1e2-bbbbb"
    print("14. Multi-pod target attribution verified (ignored healthy pods[0])")

    # 11. Same-branch severity escalation (warning -> critical) breaks cooldown
    reset_state()
    same_warn = _healthy_snapshot(latency_ms=1100)
    same_warn["logs"][0]["lines"] = ["2026-12-05T10:00:00Z [WARN] TLS certificate expires in 24 hours"]
    w_sb1 = should_wake(same_warn)
    assert w_sb1.wake and w_sb1.severity == "warning" and w_sb1.predicted_branch == "app_degraded"

    same_crit = _healthy_snapshot(latency_ms=50)
    same_crit["probe"] = {"ok": False, "status_code": 503, "latency_ms": 2500}
    w_sb2 = should_wake(same_crit)
    assert w_sb2.fingerprint == w_sb1.fingerprint, "Same target+branch must keep same fingerprint"
    assert w_sb2.wake and w_sb2.severity == "critical" and w_sb2.status == "firing"

    w_sb3 = should_wake(same_crit)
    assert not w_sb3.wake and w_sb3.status == "cooldown"
    print("15. Same-branch escalation (warning -> critical) verified:", w_sb1.fingerprint)

    # 12. Independent per-scope cooldown & warning streak
    reset_state()
    svc_a = _healthy_snapshot(latency_ms=1100)
    svc_a["pods"][0]["name"] = "orders-api-7d9f8b6c4-aaaaa"
    svc_a["logs"][0]["pod"] = "orders-api-7d9f8b6c4-aaaaa"
    svc_a["logs"][0]["lines"] = ["2026-12-05T10:00:00Z [WARN] Connection pool exhausted"]

    svc_b = _healthy_snapshot(latency_ms=1100)
    svc_b["pods"][0]["name"] = "billing-worker-6f8d9c7b5-bbbbb"
    svc_b["logs"][0]["pod"] = "billing-worker-6f8d9c7b5-bbbbb"
    svc_b["logs"][0]["lines"] = ["2026-12-05T10:00:00Z [WARN] Queue backlog rising"]

    w_a1 = should_wake(svc_a)
    w_b1 = should_wake(svc_b)
    w_a2 = should_wake(svc_a)
    assert w_a1.wake and w_a1.status == "precaution"
    assert w_b1.wake and w_b1.status == "precaution", "Workload B warning must not be blocked by Workload A cooldown"
    assert not w_a2.wake and w_a2.status == "cooldown"

    svc_c = _healthy_snapshot(latency_ms=1100)
    svc_c["pods"][0]["name"] = "svc-c-7d9f8b6c4-ccccc"
    svc_d = _healthy_snapshot(latency_ms=1100)
    svc_d["pods"][0]["name"] = "svc-d-7d9f8b6c4-ddddd"
    assert should_wake(svc_c).status == "pending"
    assert should_wake(svc_d).status == "pending", "Warning streak must be tracked per scope"
    print("16. Per-scope cooldown & warning streak isolation verified")

    # 13. Pod-by-pod evaluation across multi-pod snapshot (every failing pod wakes independently)
    reset_state()
    cluster_snap = {
        "collected_at": "2026-12-05T10:00:00+00:00",
        "cluster": "test-cluster",
        "namespace": "default",
        "pods": [
            {
                "name": "ingress-proxy-aaa-111",
                "phase": "Running",
                "ready": True,
                "node": "node-1",
                "containers": [{"name": "proxy", "ready": True, "restarts": 0, "state": "running"}],
            },
            {
                "name": "billing-worker-bbb-222",
                "phase": "CrashLoopBackOff",
                "ready": False,
                "node": "node-1",
                "containers": [{"name": "worker", "ready": False, "restarts": 4, "state": "waiting"}],
            },
            {
                "name": "billing-worker-bbb-333",
                "phase": "Running",
                "ready": True,
                "node": "node-1",
                "containers": [{"name": "worker", "ready": True, "restarts": 0, "state": "running"}],
            },
        ],
        "logs": [
            {
                "pod": "billing-worker-bbb-333",
                "container": "worker",
                "lines": [
                    "2026-12-05T10:00:00Z [ERROR] Unhandled Exception A",
                    "2026-12-05T10:00:01Z [ERROR] Unhandled Exception B",
                ],
            }
        ],
        "metrics": [
            {"pod": "ingress-proxy-aaa-111", "containers": [{"name": "proxy", "cpu": "50m", "memory": "80Mi"}]},
            {"pod": "billing-worker-bbb-333", "containers": [{"name": "worker", "cpu": "910m", "memory": "200Mi"}]},
        ],
        "events": [],
        "probe": {"ok": True, "status_code": 200, "latency_ms": 100},
    }
    evals1 = evaluate_all_pods(cluster_snap, stateless=False)
    by_pod1 = {s["pods"][0]["name"]: r for s, r in evals1 if s.get("pods")}
    assert by_pod1["ingress-proxy-aaa-111"].status == "healthy" and not by_pod1["ingress-proxy-aaa-111"].wake
    assert by_pod1["billing-worker-bbb-222"].wake and by_pod1["billing-worker-bbb-222"].status == "firing"
    assert by_pod1["billing-worker-bbb-333"].wake and by_pod1["billing-worker-bbb-333"].status == "firing"

    # Healthy pod first on poll 2 must NOT wipe cooldown for the 2 failing pods
    evals2 = evaluate_all_pods(cluster_snap, stateless=False)
    by_pod2 = {s["pods"][0]["name"]: r for s, r in evals2 if s.get("pods")}
    assert by_pod2["ingress-proxy-aaa-111"].status == "healthy"
    assert by_pod2["billing-worker-bbb-222"].status == "cooldown"
    assert by_pod2["billing-worker-bbb-333"].status == "cooldown"

    # When pod 222 recovers, only 222 becomes resolved while 333 remains in cooldown
    cluster_snap["pods"][1] = {
        "name": "billing-worker-bbb-222",
        "phase": "Running",
        "ready": True,
        "node": "node-1",
        "containers": [{"name": "worker", "ready": True, "restarts": 0, "state": "running"}],
    }
    evals3 = evaluate_all_pods(cluster_snap, stateless=False)
    by_pod3 = {s["pods"][0]["name"]: r for s, r in evals3 if s.get("pods")}
    assert by_pod3["billing-worker-bbb-222"].status == "resolved"
    assert by_pod3["billing-worker-bbb-333"].status == "cooldown"
    print("17. Pod-by-pod multi-pod evaluation & independent resolution verified")

    # 14. Stale K8s Warning events (>300s old) must NOT trigger false incidents on healthy pods
    from datetime import datetime, timedelta, timezone
    reset_state()
    stale_snap = _healthy_snapshot()
    old_ts = (datetime.now(timezone.utc) - timedelta(minutes=25)).isoformat()
    stale_snap["events"] = [
        {"pod": stale_snap["pods"][0]["name"], "reason": "Unhealthy", "message": "Readiness probe failed", "count": 3, "last_seen": old_ts}
    ]
    assert not should_wake(stale_snap, stateless=True).wake

    fresh_snap = _healthy_snapshot()
    fresh_snap["pods"][0]["ready"] = False
    fresh_ts = (datetime.now(timezone.utc) - timedelta(seconds=20)).isoformat()
    fresh_snap["events"] = [
        {"pod": fresh_snap["pods"][0]["name"], "reason": "Unhealthy", "message": "Readiness probe failed", "count": 3, "last_seen": fresh_ts}
    ]
    assert should_wake(fresh_snap, stateless=True).wake
    print("18. Stale vs fresh Kubernetes event filtering verified")

    # 15. Calibrated log error thresholds (1 ignored, 2 pending -> precaution, 5+ high incident)
    reset_state()
    log1 = _healthy_snapshot()
    log1["logs"][0]["lines"] = ["2026-12-05T10:00:00Z [ERROR] Single transient upstream 502"]
    assert not should_wake(log1).wake

    log2 = _healthy_snapshot()
    log2["logs"][0]["lines"] = [
        "2026-12-05T10:00:00Z [ERROR] Gateway upstream error A",
        "2026-12-05T10:00:01Z [ERROR] Gateway upstream error B",
    ]
    assert should_wake(log2).status == "pending"
    w_log2 = should_wake(log2)
    assert w_log2.wake and w_log2.severity == "warning"

    reset_state()
    log5 = _healthy_snapshot()
    log5["logs"][0]["lines"] = [f"2026-12-05T10:00:0{i}Z [ERROR] Hard failure {i}" for i in range(5)]
    w_log5 = should_wake(log5)
    assert w_log5.wake and w_log5.severity == "high"
    print("19. Calibrated log error burst thresholds verified")

    # 16. Rollout startup grace, terminating pod filtering, and recovered Unhealthy events
    reset_state()
    booting = _healthy_snapshot()
    booting["pods"][0]["ready"] = False
    booting["pods"][0]["age_seconds"] = 12.0
    booting["pods"][0]["containers"][0]["ready"] = False
    booting["pods"][0]["containers"][0]["state"] = "waiting"
    booting["events"] = [
        {"pod": booting["pods"][0]["name"], "reason": "Unhealthy", "message": "Connection refused", "count": 2, "last_seen": fresh_ts}
    ]
    assert not should_wake(booting, stateless=True).wake, "Rolling pod within 60s startup grace must not false-wake"

    terminating_snap = _healthy_snapshot()
    terminating_snap["pods"][0]["ready"] = False
    terminating_snap["pods"][0]["terminating"] = True
    terminating_snap["events"] = [
        {"pod": terminating_snap["pods"][0]["name"], "reason": "Unhealthy", "message": "Killing", "count": 2, "last_seen": fresh_ts}
    ]
    assert not should_wake(terminating_snap, stateless=True).wake, "Terminating pod during rollout must not wake"

    recovered_snap = _healthy_snapshot()
    recovered_snap["events"] = [
        {"pod": recovered_snap["pods"][0]["name"], "reason": "Unhealthy", "message": "Connection refused", "count": 2, "last_seen": fresh_ts}
    ]
    assert not should_wake(recovered_snap, stateless=True).wake, "Recovered Ready=True pod with 0 restarts ignores Unhealthy startup event"
    print("20. Rollout startup grace, terminating skip & recovered Unhealthy filter verified")

    # 17. Hard container failure reasons & fatal single log line wake immediately
    reset_state()
    img_err = _healthy_snapshot()
    img_err["pods"][0]["phase"] = "Pending"
    img_err["pods"][0]["ready"] = False
    img_err["pods"][0]["age_seconds"] = 4.0
    img_err["pods"][0]["containers"][0]["ready"] = False
    img_err["pods"][0]["containers"][0]["state"] = "waiting"
    img_err["pods"][0]["containers"][0]["reason"] = "ImagePullBackOff"
    w_img = should_wake(img_err, stateless=True)
    assert w_img.wake and w_img.severity == "critical"

    fatal_log = _healthy_snapshot()
    fatal_log["logs"][0]["lines"] = ["2026-12-05T10:00:00Z [FATAL] RuntimeError: checkout worker aborted (pod failure injected)"]
    w_fatal = should_wake(fatal_log, stateless=True)
    assert w_fatal.wake and w_fatal.severity == "high"
    print("21. Hard container reasons & single FATAL log line wake verified")

    # 18. Exclude chaos-control pods while keeping all other pods monitored
    reset_state()
    mix_snap = _healthy_snapshot()
    mix_snap["pods"].insert(0, {
        "name": "chaos-control-568654d8c6-rm5bq",
        "phase": "CrashLoopBackOff",
        "ready": False,
        "node": "node-1",
        "containers": [{"name": "chaos", "ready": False, "restarts": 9, "state": "waiting", "reason": "CrashLoopBackOff"}],
    })
    mix_snap["logs"].append({"pod": "chaos-control-568654d8c6-rm5bq", "lines": ["FATAL injected error"]})
    mix_evals = evaluate_all_pods(mix_snap, stateless=True)
    assert all(not (s.get("pods") and s["pods"][0]["name"].startswith("chaos-control")) for s, _ in mix_evals)
    assert len(mix_evals) == 1 and not mix_evals[0][1].wake
    print("22. Excluded chaos-control prefix filtering verified")

    # 19. Healthy Running+Ready pod with historical restarts & last_reason=Error does NOT false-wake
    reset_state()
    hist_ok = _healthy_snapshot()
    hist_ok["pods"][0]["age_seconds"] = 1268.0
    hist_ok["pods"][0]["containers"][0]["restarts"] = 6
    hist_ok["pods"][0]["containers"][0]["last_reason"] = "Error"
    w_hist = should_wake(hist_ok)
    w_hist2 = should_wake(hist_ok)
    assert not w_hist.wake and not w_hist2.wake and w_hist2.status == "healthy", f"False wake on healthy pod: {w_hist2}"
    print("23. Historical restarts on healthy pod do not false-wake verified")

    # 20. Multiple distinct error patterns in the same pod are all preserved (not drowned by noisy duplicates)
    multi_err = _healthy_snapshot()
    multi_err["logs"][0]["lines"] = [
        "2026-12-05T10:00:01Z ERROR PaymentGatewayTimeout: upstream /charge timed out",
        "2026-12-05T10:00:02Z ERROR PaymentGatewayTimeout: upstream /charge timed out",
    ] + [
        f"2026-12-05T10:00:0{i}Z ERROR db pool exhausted: waited 2.0s (in_use=8/8)"
        for i in range(3, 9)
    ]
    w_multi = should_wake(multi_err, stateless=True)
    assert w_multi.wake
    log_trig = next(t for t in w_multi.triggers if t["rule"] == "log_error_burst")
    assert "2 patterns" in log_trig["message"], log_trig["message"]
    assert "PaymentGatewayTimeout" in w_multi.digest and "db pool exhausted" in w_multi.digest, w_multi.digest
    print("24. Multiple concurrent distinct error patterns preserved in watcher trigger & digest verified")

    print("=" * 80)
    print("ALL DYNAMIC WATCHER TESTS PASSED!")
    print("=" * 80)


if __name__ == "__main__":
    main()
