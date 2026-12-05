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
    const esRef = useRef(null);
    const lastCompleted = useRef(-1);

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
        if (p.ai_response) setAiResponse(p.ai_response);
    }, []);

    const fetchIncidents = useCallback(async () => {
        try {
            const r = await fetch(url("/api/v1/telemetry/incidents?limit=12"));
            if (!r.ok) return;
            const d = await r.json();
            setIncidents({ items: d.incidents || [], backend: d.backend || "memory" });
        } catch { return; }
    }, [url]);

    const refresh = useCallback(async () => {
        try {
            const r = await fetch(url("/api/v1/telemetry/status"));
            if (!r.ok) return;
            const st = await r.json();
            setStatus(st);
            setAiFrom(st);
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

    useEffect(() => { connect(); return () => esRef.current?.close(); }, []); // eslint-disable-line
    useEffect(() => { const id = setInterval(refresh, 6000); return () => clearInterval(id); }, [refresh]);

    const resume = async () => { await fetch(url("/api/v1/telemetry/resume"), { method: "POST" }); refresh(); };
    const scanNow = async () => {
        setScanning(true);
        try {
            const r = await fetch(url("/api/v1/telemetry/monitor?stateless=true"), { method: "POST" });
            if (r.ok) { const d = await r.json(); if (d.telemetry) ingest(d); if (d.ai_response) setAiResponse(d.ai_response); }
            await refresh();
        } finally { setScanning(false); }
    };

    return {
        base, setBase, conn, lastEventAt, payload, tel: payload?.telemetry || {}, podWatchers: payload?.pod_watchers || [],
        status, ai, aiResponse, incidents, history, scanning, connect, refresh, fetchIncidents, resume, scanNow
    };
}