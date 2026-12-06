import { useCallback, useEffect, useRef, useState } from "react";
import { podMetrics } from "../lib/utils";

const MAX = 30;
const push = (a, v, n = MAX) => [...a, v].slice(-n);
const emptyHist = { cpu: [], mem: [], lat: [], rps: [], err: [], appLat: [], pods: {} };

export function useTelemetry() {
    const [base, setBase] = useState(() => localStorage.getItem("sentinel_api_base") || "");
    const [conn, setConn] = useState("connecting"); // connecting | live | reconnecting
    const [lastEventAt, setLastEventAt] = useState(0);
    const [payload, setPayload] = useState(null);
    const [status, setStatus] = useState(null);
    const [ai, setAi] = useState({});
    const [aiResponse, setAiResponse] = useState(null);
    const [incidents, setIncidents] = useState({ items: [], backend: "" });
    const [history, setHistory] = useState(emptyHist);
    const [scanning, setScanning] = useState(false);
    const [notice, setNotice] = useState(null);
    const [monitoredPods, setMonitoredPodsState] = useState(null);
    const esRef = useRef(null);
    const noticeTimer = useRef(null);
    const lastCompleted = useRef(-1);

    const pushNotice = useCallback((tone, text) => {
        if (noticeTimer.current) clearTimeout(noticeTimer.current);
        setNotice({ tone, text });
        noticeTimer.current = setTimeout(() => setNotice(null), 4000);
    }, []);

    const url = useCallback((p) => base.replace(/\/+$/, "") + p, [base]);

    const setAiFrom = (p) =>
        setAi({
            steps: p.ai_live_stream || [],
            thinking: p.ai_live_thinking,
            busy: p.ai_busy,
            activeScope: p.ai_active_scope,
            queue: p.ai_queue_items || [],
            paused: p.monitor_paused,
            lockedScope: p.locked_scope,
            lockedId: p.locked_incident_id,
        });

    const ingest = useCallback((p) => {
        const tel = p.telemetry || {};
        const { mMap, totalCpu, totalMem, missing } = podMetrics(tel);
        const http = tel.app_metrics?.http;
        setHistory((h) => {
            const n = { ...h, pods: { ...h.pods } };
            if (!missing) {
                n.cpu = push(h.cpu, totalCpu);
                n.mem = push(h.mem, totalMem);
                for (const [name, m] of Object.entries(mMap)) {
                    const o = h.pods[name] || { cpu: [], mem: [] };
                    n.pods[name] = { cpu: push(o.cpu, m.cpu, 20), mem: push(o.mem, m.mem, 20) };
                }
            }
            if (tel.probe && Object.keys(tel.probe).length) n.lat = push(h.lat, Number(tel.probe.latency_ms || 0));
            if (http) {
                n.rps = push(h.rps, Number(http.rps || 0));
                n.err = push(h.err, Number(http.error_rate_pct || 0));
                n.appLat = push(h.appLat, Number(http.avg_latency_ms || 0));
            }
            return n;
        });
        setPayload(p);
        setAiFrom(p);
        if (p.monitored_pods !== undefined) setMonitoredPodsState(p.monitored_pods);
        if (p.ai_response) setAiResponse(p.ai_response);
    }, []);

    const fetchIncidents = useCallback(async (limit = 100) => {
        try {
            const r = await fetch(url(`/api/v1/telemetry/incidents?limit=${limit}`));
            if (!r.ok) return [];
            const d = await r.json();
            const items = d.incidents || [];
            setIncidents({ items, backend: d.backend || "memory" });
            return items;
        } catch { return []; }
    }, [url]);

    const refresh = useCallback(async () => {
        try {
            const r = await fetch(url("/api/v1/telemetry/status"));
            if (!r.ok) return;
            const st = await r.json();
            setStatus(st);
            setAiFrom(st);
            if (st.monitored_pods !== undefined) setMonitoredPodsState(st.monitored_pods);
            if (st.last_ai_response) setAiResponse(st.last_ai_response);
            const c = st.ai_completed_count ?? 0;
            if (c !== lastCompleted.current) { lastCompleted.current = c; fetchIncidents(); }
        } catch (e) {
            setStatus((s) => ({ ...(s || {}), last_error: e.message }));
        }
    }, [url, fetchIncidents]);

    const connect = useCallback(() => {
        esRef.current?.close();
        localStorage.setItem("sentinel_api_base", base.trim());
        setHistory(emptyHist);
        setConn("connecting");
        const es = new EventSource(url("/api/v1/telemetry/stream"));
        esRef.current = es;
        es.onopen = () => { setConn("live"); setLastEventAt(Date.now()); refresh(); };
        es.onmessage = (ev) => {
            setLastEventAt(Date.now());
            try {
                const p = JSON.parse(ev.data);
                if (p.ai_live_tick) { setAiFrom(p); if (p.ai_response) setAiResponse(p.ai_response); return; }
                ingest(p);
            } catch (e) { console.warn(e); }
        };
        es.onerror = () => setConn("reconnecting");
    }, [base, url, ingest, refresh]);

    useEffect(() => { connect(); fetchIncidents(); return () => esRef.current?.close(); }, []); // eslint-disable-line
    useEffect(() => { const id = setInterval(refresh, 6000); return () => clearInterval(id); }, [refresh]);

    const resume = async () => {
        try {
            const r = await fetch(url("/api/v1/telemetry/resume"), { method: "POST" });
            if (!r.ok) throw new Error(`HTTP ${r.status}`);
            pushNotice("ok", "Monitor lock released — watching all pods");
            await refresh();
        } catch (e) {
            pushNotice("crit", `Failed to unlock monitor: ${e.message}`);
        }
    };

    const assignIncident = async (incidentId, assignedTo, notes = "") => {
        const r = await fetch(url(`/api/v1/telemetry/incidents/${encodeURIComponent(incidentId)}/assign`), {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ assigned_to: assignedTo, notes }),
        });
        if (!r.ok) {
            const err = await r.json().catch(() => ({}));
            throw new Error(err.detail || `HTTP ${r.status}`);
        }
        pushNotice("ok", `Assigned ${incidentId} to ${assignedTo}`);
        await Promise.all([fetchIncidents(), refresh()]);
    };

    const updateIncidentOutcome = async (incidentId, outcome, notes = "", actionTaken = "") => {
        const r = await fetch(url(`/api/v1/telemetry/incidents/${encodeURIComponent(incidentId)}/outcome`), {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ outcome, action_taken: actionTaken, notes }),
        });
        if (!r.ok) {
            const err = await r.json().catch(() => ({}));
            throw new Error(err.detail || `HTTP ${r.status}`);
        }
        pushNotice("ok", `Updated ${incidentId} -> ${outcome}`);
        await Promise.all([fetchIncidents(), refresh()]);
    };

    const resolveAndResume = async (incidentId) => {
        try {
            if (incidentId) {
                await updateIncidentOutcome(incidentId, "escalated_resolved", "Resolved and unlocked from dashboard");
            }
            await resume();
        } catch (e) {
            pushNotice("crit", `Resolve & resume failed: ${e.message}`);
        }
    };

    const escalateIncident = async (incidentId, channel = "", notes = "") => {
        const r = await fetch(url(`/api/v1/telemetry/incidents/${encodeURIComponent(incidentId)}/escalate`), {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ channel, notes }),
        });
        if (!r.ok) {
            const err = await r.json().catch(() => ({}));
            throw new Error(err.detail || `HTTP ${r.status}`);
        }
        const d = await r.json();
        const detail = d.slack?.detail || "Escalated";
        pushNotice(d.slack?.sent ? "ok" : "warn", `${incidentId}: ${detail}`);
        await Promise.all([fetchIncidents(), refresh()]);
    };

    const deleteIncident = async (incidentId) => {
        const r = await fetch(url(`/api/v1/telemetry/incidents/${encodeURIComponent(incidentId)}`), {
            method: "DELETE",
        });
        if (!r.ok) {
            const err = await r.json().catch(() => ({}));
            throw new Error(err.detail || `HTTP ${r.status}`);
        }
        pushNotice("ok", `Removed ${incidentId}`);
        await Promise.all([fetchIncidents(), refresh()]);
    };

    const saveRunbook = async (rbPayload) => {
        const r = await fetch(url("/api/v1/telemetry/runbooks"), {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(rbPayload),
        });
        if (!r.ok) {
            const err = await r.json().catch(() => ({}));
            throw new Error(err.detail || `HTTP ${r.status}`);
        }
        const d = await r.json();
        const dest = d.storage === "mongodb" ? "MongoDB" : "data/runbooks/";
        pushNotice("ok", `Saved ${d.filename} (${d.runbook_id}) to ${dest}`);
        await Promise.all([fetchIncidents(), refresh()]);
        return d;
    };

    const inventAdaptionDataset = async ({
        incidentId = "",
        datasetPrompt = "",
        name = "",
        rows = 10,
        subdomain = "technology.cloud_computing",
    } = {}) => {
        const r = await fetch(url("/api/v1/telemetry/adaption/invent"), {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                incident_id: incidentId,
                dataset_prompt: datasetPrompt,
                name,
                rows,
                subdomain,
            }),
        });
        if (!r.ok) {
            const err = await r.json().catch(() => ({}));
            throw new Error(err.detail || `HTTP ${r.status}`);
        }
        const d = await r.json();
        pushNotice("ok", `Invented ${d.name} (${d.rows} rows · ${d.subdomains?.[0] || subdomain})`);
        return d;
    };

    const ingestIncidentToAdaption = async (incidentId, convertedData = "", rows = 10) => {
        return inventAdaptionDataset({ incidentId, datasetPrompt: convertedData, rows });
    };

    const fetchAdaptionDatasets = useCallback(async (limit = 100) => {
        const r = await fetch(url(`/api/v1/telemetry/adaption/datasets?limit=${limit}`));
        if (!r.ok) {
            const err = await r.json().catch(() => ({}));
            throw new Error(err.detail || `HTTP ${r.status}`);
        }
        const d = await r.json();
        return d.datasets || [];
    }, [url]);

    const fetchAdaptionDatasetDetail = useCallback(async (datasetId) => {
        const r = await fetch(url(`/api/v1/telemetry/adaption/datasets/${encodeURIComponent(datasetId)}`));
        if (!r.ok) {
            const err = await r.json().catch(() => ({}));
            throw new Error(err.detail || `HTTP ${r.status}`);
        }
        return await r.json();
    }, [url]);

    const startAdaptionDatasetRun = async (datasetId) => {
        const r = await fetch(url(`/api/v1/telemetry/adaption/datasets/${encodeURIComponent(datasetId)}/adapt`), {
            method: "POST",
        });
        if (!r.ok) {
            const err = await r.json().catch(() => ({}));
            throw new Error(err.detail || `HTTP ${r.status}`);
        }
        const d = await r.json();
        pushNotice("ok", `Started Adaption run (${d.status || "running"}) on dataset ${datasetId.slice(0, 8)}`);
        return d;
    };

    const saveAdaptionToRunbook = async (datasetId, { rowIndex = null, title = "" } = {}) => {
        const r = await fetch(url(`/api/v1/telemetry/adaption/datasets/${encodeURIComponent(datasetId)}/to-runbook`), {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ row_index: rowIndex, title }),
        });
        if (!r.ok) {
            const err = await r.json().catch(() => ({}));
            throw new Error(err.detail || `HTTP ${r.status}`);
        }
        const d = await r.json();
        const dest = d.storage === "mongodb" ? "MongoDB" : "data/runbooks/";
        pushNotice("ok", `Saved ${d.filename} (${d.runbook_id}) to ${dest}`);
        return d;
    };

    const setMonitoredPods = async (podsOrNull) => {
        setMonitoredPodsState(podsOrNull);
        try {
            const r = await fetch(url("/api/v1/telemetry/monitored-pods"), {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ pods: podsOrNull }),
            });
            if (!r.ok) throw new Error(`HTTP ${r.status}`);
            const d = await r.json();
            setMonitoredPodsState(d.monitored_pods);
            pushNotice("ok", d.monitored_pods === null ? "Monitoring all pods in background" : `Monitoring ${d.monitored_pods.length} selected pod(s)`);
            await refresh();
        } catch (e) {
            pushNotice("crit", `Monitor filter failed: ${e.message}`);
        }
    };

    const scanNow = async () => {
        setScanning(true);
        try {
            const r = await fetch(url("/api/v1/telemetry/monitor?stateless=true"), { method: "POST" });
            if (!r.ok) throw new Error(`HTTP ${r.status}`);
            const d = await r.json();
            if (d.telemetry) ingest(d);
            if (d.ai_response) setAiResponse(d.ai_response);
            await refresh();
            pushNotice("ok", "Live scan complete");
        } catch (e) {
            pushNotice("crit", `Scan failed: ${e.message}`);
        } finally {
            setScanning(false);
        }
    };

    return {
        base, setBase, conn, lastEventAt, payload, tel: payload?.telemetry || {}, podWatchers: payload?.pod_watchers || [],
        status, ai, aiResponse, incidents, history, scanning, notice, setNotice, monitoredPods,
        connect, refresh, fetchIncidents, resume, resolveAndResume, assignIncident, updateIncidentOutcome,
        escalateIncident, deleteIncident, saveRunbook, inventAdaptionDataset, ingestIncidentToAdaption, fetchAdaptionDatasets, fetchAdaptionDatasetDetail, startAdaptionDatasetRun, saveAdaptionToRunbook, setMonitoredPods, scanNow
    };
}