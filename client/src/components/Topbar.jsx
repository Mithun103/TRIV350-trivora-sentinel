import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { SlidersHorizontal, RefreshCw, Activity, Sparkles } from "lucide-react";
import { SentinelBrand } from "./Brand";
import { Button, IconButton, Tag, StatCell, Field } from "./ui";

export default function Topbar({ t, onOpenAdaption }) {
  const [now, setNow] = useState(() => Date.now());
  const [showEndpoint, setShowEndpoint] = useState(false);

  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);

  useEffect(() => {
    const onKeyDown = (e) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      const tag = e.target?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || e.target?.isContentEditable) {
        return;
      }
      const key = e.key.toLowerCase();
      if (key === "s" && !t.scanning) {
        e.preventDefault();
        t.scanNow();
      } else if (key === "r") {
        e.preventDefault();
        t.refresh();
        t.fetchIncidents();
      } else if (key === "e") {
        e.preventDefault();
        setShowEndpoint((v) => !v);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [t]);

  const age = t.lastEventAt ? Math.max(0, Math.floor((now - t.lastEventAt) / 1000)) : null;
  const { tel, status: st, ai, podWatchers } = t;
  const pods = tel.pods || [];
  const ready = pods.filter((p) => p.ready).length;
  const paused = podWatchers.filter((p) => p.status === "paused").length;
  const probe = tel.probe && Object.keys(tel.probe).length ? tel.probe : null;
  const http = tel.app_metrics?.http;
  const open = (st?.open_incidents || []).length;
  const completed = st?.ai_completed_count ?? 0;
  const connTone = t.conn === "live" ? "ok" : t.conn === "reconnecting" ? "crit" : "warn";

  const latencyVal = http?.avg_latency_ms != null
    ? `${Number(http.avg_latency_ms).toFixed(0)} ms`
    : probe
      ? `${Number(probe.latency_ms || 0).toFixed(0)} ms`
      : "—";

  const latencySub = http?.avg_latency_ms != null
    ? probe
      ? `Probe ${probe.ok ? "UP" : "DOWN"}`
      : "Handler avg"
    : probe
      ? `HTTP ${probe.status_code ?? 0}`
      : "No probe";

  const sreState = ai.paused
    ? "Paused"
    : ai.busy || ai.activeScope
      ? "Analyzing"
      : "Nominal";

  const sreStatus = ai.paused ? "warn" : ai.busy || ai.activeScope ? "active" : "ok";
  const sreValueClass = ai.paused
    ? "text-status-warn"
    : ai.busy || ai.activeScope
      ? "text-accent"
      : "text-status-ok";

  const workloadStatus = !pods.length ? "muted" : ready < pods.length ? "crit" : "ok";
  const httpStatus = !http
    ? "muted"
    : http.error_rate_pct >= 5
      ? "crit"
      : http.error_rate_pct >= 1
        ? "warn"
        : "ok";
  const latencyStatus = probe && !probe.ok ? "crit" : latencyVal === "—" ? "muted" : "ok";

  const endpointOpen = showEndpoint || t.conn !== "live";

  return (
    <>
      <header className="flex flex-wrap items-center justify-between gap-4 border-b border-rule pb-4">
        <div className="flex flex-wrap items-center gap-3 sm:gap-4">
          <Link to="/" className="border-r border-rule pr-3 sm:pr-4 no-underline" aria-label="Sentinel home">
            <SentinelBrand size="sm" />
          </Link>
          <div className="text-xs text-muted">
            <span className="measured font-medium text-cool">{tel.cluster || "local"}</span>
            <span className="px-1.5 text-rule-2">/</span>
            <span className="measured font-medium text-accent">{tel.namespace || "default"}</span>
          </div>
          <Tag t={connTone} live={t.conn === "live"}>
            {t.conn === "live" ? "Live SSE" : t.conn}
          </Tag>
          {age !== null && (
            <span className="measured text-[11px] text-muted">
              {age === 0 ? "0s" : `${age}s ago`}
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Link
            to="/"
            className="inline-flex min-h-[30px] items-center px-2.5 text-xs font-medium text-ink-2 no-underline transition-colors hover:text-accent"
          >
            Home
          </Link>
          <Button
            variant="ghost"
            size="sm"
            hotkey="E"
            aria-expanded={endpointOpen}
            onClick={() => setShowEndpoint((v) => !v)}
          >
            <SlidersHorizontal className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>Endpoint</span>
          </Button>
          <IconButton
            variant="secondary"
            hotkey="R"
            aria-label="Refresh telemetry and incidents"
            onClick={() => {
              t.refresh();
              t.fetchIncidents();
            }}
          >
            <RefreshCw className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span className="hidden sm:inline">Refresh</span>
          </IconButton>
          {onOpenAdaption && (
            <Button
              variant="secondary"
              size="sm"
              onClick={() => onOpenAdaption("")}
            >
              <Sparkles className="h-3.5 w-3.5 shrink-0 text-accent" aria-hidden="true" />
              <span>Sync Adaption</span>
            </Button>
          )}
          <Button
            variant="primary"
            size="sm"
            hotkey="S"
            loading={t.scanning}
            onClick={t.scanNow}
          >
            <Activity className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>{t.scanning ? "Scanning…" : "Scan now"}</span>
          </Button>
        </div>
      </header>

      {endpointOpen && (
        <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border border-rule bg-paper-2 px-4 py-2.5">
          <div className="flex flex-1 flex-wrap items-center gap-2">
            <label htmlFor="backend-url" className="text-[11px] uppercase tracking-[0.04em] text-muted">
              Backend
            </label>
            <Field
              id="backend-url"
              className="min-w-[200px] flex-1 sm:max-w-sm"
              value={t.base}
              placeholder="Blank uses dev proxy (/api)"
              onChange={(e) => t.setBase(e.target.value)}
            />
            <Button variant="secondary" size="sm" onClick={t.connect}>
              Connect
            </Button>
          </div>
          <span className="measured text-[11px] text-muted">
            polls {st?.poll_count ?? 0}
          </span>
        </div>
      )}

      {ai.paused && (
        <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-accent/40 bg-gradient-to-r from-[#171311] to-paper-2 px-4 py-2.5 shadow-[0_8px_24px_-12px_rgba(0,0,0,0.7)]">
          <div className="flex flex-wrap items-center gap-2.5">
            <Tag t="warn">Monitor paused</Tag>
            <span className="text-xs text-ink">
              Locked on{" "}
              <span className="measured text-accent">
                {ai.lockedScope || "incident"}
                {ai.lockedId ? ` (${ai.lockedId})` : ""}
              </span>
            </span>
          </div>
          <div className="flex items-center gap-2">
            {ai.lockedId && (
              <Button variant="secondary" size="sm" onClick={() => t.resolveAndResume(ai.lockedId)}>
                Resolve and resume
              </Button>
            )}
            <Button variant="primary" size="sm" onClick={t.resume}>
              Unlock now
            </Button>
          </div>
        </div>
      )}

      {t.notice && (
        <div
          role="status"
          className={`mt-3 flex items-center justify-between gap-3 rounded-lg border bg-paper-2 px-3.5 py-2 text-xs shadow-[0_8px_20px_-10px_rgba(0,0,0,0.7)] ${
            t.notice.tone === "crit" ? "border-status-crit/40 text-status-crit" : "border-status-ok/40 text-ink-2"
          }`}
        >
          <span className="inline-flex items-center gap-2">
            <span
              className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                t.notice.tone === "crit" ? "bg-status-crit" : "bg-status-ok"
              }`}
              aria-hidden="true"
            />
            <span>{t.notice.text}</span>
          </span>
          <button
            type="button"
            className="text-[11px] uppercase tracking-[0.04em] text-muted hover:text-ink"
            onClick={() => t.setNotice(null)}
          >
            Dismiss
          </button>
        </div>
      )}

      <section
        aria-label="Essential cluster metrics"
        className="my-5 overflow-hidden rounded-xl border border-rule-2/60 bg-gradient-to-b from-[#121217] to-[#0a0a0d] shadow-[0_16px_38px_-20px_rgba(0,0,0,0.85),inset_0_1px_0_rgba(255,255,255,0.04)]"
      >
        <div className="grid grid-cols-2 divide-y divide-rule md:grid-cols-4 md:divide-x md:divide-y-0">
          <StatCell
            label="Workloads ready"
            status={workloadStatus}
            value={pods.length ? `${ready}/${pods.length}` : "—"}
            valueClass={pods.length && ready < pods.length ? "text-status-crit" : ""}
            sub={paused ? `${paused} locked` : pods.length ? `${pods.length} active` : "Awaiting pods"}
          />
          <StatCell
            label="HTTP 5xx rate"
            status={httpStatus}
            value={http ? `${Number(http.error_rate_pct || 0).toFixed(1)}%` : "—"}
            valueClass={
              http?.error_rate_pct >= 5
                ? "text-status-crit"
                : http?.error_rate_pct >= 1
                  ? "text-status-warn"
                  : ""
            }
            sub={http ? `${Number(http.rps || 0).toFixed(1)} req/s` : "No /metrics"}
          />
          <StatCell
            label="Latency"
            status={latencyStatus}
            value={latencyVal}
            valueClass={probe && !probe.ok ? "text-status-crit" : ""}
            sub={latencySub}
          />
          <StatCell
            label="Cloud SRE"
            status={sreStatus}
            value={sreState}
            valueClass={sreValueClass}
            sub={
              st?.last_error
                ? String(st.last_error).slice(0, 32)
                : `${open} open, ${completed} resolved`
            }
          />
        </div>
      </section>
    </>
  );
}
