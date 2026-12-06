import { useState } from "react";
import { ChevronDown, ChevronRight, ArrowUpRight } from "lucide-react";
import { Panel, Tag, Button, StatCell } from "./ui";
import { podMetrics, tagTone, extractLogTs, ERR_RE } from "../lib/utils";

const Mini = ({ data = [], color }) => {
  if (!data.length) return null;
  const m = Math.max(...data, 1);
  const w = 88;
  const h = 20;
  const step = w / 19;
  const off = (20 - data.length) * step;
  const pts = data
    .map((v, i) => `${(off + i * step).toFixed(1)},${(h - 2 - (v / m) * (h - 4)).toFixed(1)}`)
    .join(" ");
  return (
    <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} aria-hidden="true">
      <polyline points={pts} fill="none" stroke={color} strokeWidth="1.5" vectorEffect="non-scaling-stroke" />
    </svg>
  );
};

const sevBorder = {
  ok: "border-l-status-ok",
  warn: "border-l-status-warn",
  crit: "border-l-status-crit",
  active: "border-l-accent",
  muted: "border-l-rule-2",
};

export default function PodsPanel({
  tel,
  podWatchers,
  history,
  selected,
  onSelect,
  onOpenLogs,
  monitoredPods = null,
  onSetMonitoredPods,
}) {
  const [expanded, setExpanded] = useState("");
  const [degradedOnly, setDegradedOnly] = useState(false);
  const pods = tel.pods || [];
  const allPodNames = pods.map((p) => p.name);
  const isAllMonitored = monitoredPods === null;
  const isPodMonitored = (name) => isAllMonitored || monitoredPods.includes(name);
  const monitoredCount = isAllMonitored
    ? pods.length
    : pods.filter((p) => monitoredPods.includes(p.name)).length;

  const togglePodMonitor = (name) => {
    if (!onSetMonitoredPods) return;
    const base = isAllMonitored ? allPodNames : monitoredPods;
    const next = base.includes(name) ? base.filter((p) => p !== name) : [...base, name];
    onSetMonitoredPods(next.length === allPodNames.length && allPodNames.length > 0 ? null : next);
  };
  const { mMap, missing } = podMetrics(tel);
  const wMap = {};
  for (const pw of podWatchers) {
    const sc = String(pw.scope || "");
    wMap[sc.includes("/") ? sc.split("/").slice(1).join("/") : sc] = pw;
  }

  const sevOrder = { crit: 0, warn: 1, active: 2, ok: 3, muted: 4 };
  const sortedPods = [...pods].sort((a, b) => {
    const wa = wMap[a.name]?.status || (a.ready ? "healthy" : "unready");
    const wb = wMap[b.name]?.status || (b.ready ? "healthy" : "unready");
    const da = sevOrder[tagTone(wa)] ?? 4;
    const db = sevOrder[tagTone(wb)] ?? 4;
    return da !== db ? da - db : String(a.name).localeCompare(String(b.name));
  });
  const visiblePods = degradedOnly
    ? sortedPods.filter((p) => !p.ready || ["crit", "warn", "active"].includes(tagTone(wMap[p.name]?.status)))
    : sortedPods;

  const hasCrit = pods.some((p) => !p.ready || tagTone(wMap[p.name]?.status) === "crit");
  const hasWarn = pods.some((p) => tagTone(wMap[p.name]?.status) === "warn");
  const panelStatus = hasCrit ? "crit" : hasWarn ? "warn" : "idle";

  return (
    <Panel
      title="Pod inventory"
      status={panelStatus}
      right={
        <div className="flex flex-wrap items-center gap-2">
          {onSetMonitoredPods && pods.length > 0 && !isAllMonitored && (
            <Button variant="secondary" size="sm" onClick={() => onSetMonitoredPods(null)}>
              Monitor all ({pods.length})
            </Button>
          )}
          {(hasCrit || hasWarn) && (
            <Button
              variant={degradedOnly ? "primary" : "secondary"}
              size="sm"
              onClick={() => setDegradedOnly((v) => !v)}
            >
              {degradedOnly ? "Showing degraded" : "Degraded only"}
            </Button>
          )}
          <span className="measured text-[11px] text-muted">
            {monitoredCount}/{pods.length} monitored{tel.collected_at ? ` · ${new Date(tel.collected_at).toLocaleTimeString()}` : ""}
          </span>
        </div>
      }
    >
      <div className="divide-y divide-rule">
        {!visiblePods.length && (
          <div className="py-10 text-center text-xs text-muted">
            {pods.length ? "No degraded pods right now." : "Waiting for live pod status..."}
          </div>
        )}
        {visiblePods.map((p) => {
          const pm = mMap[p.name] || { cpu: 0, mem: 0 };
          const hist = history.pods[p.name] || { cpu: [], mem: [] };
          const restarts = (p.containers || []).reduce((a, c) => a + Number(c.restarts || 0), 0);
          const reason = (p.containers || [])
            .filter((c) => c.state !== "running" || !p.ready)
            .map((c) => c.reason || c.last_reason)
            .filter(Boolean)[0];
          const pw = wMap[p.name] || {};
          const ws = pw.status || (p.ready ? "healthy" : "unready");
          const toneKey = tagTone(ws);
          const app = tel.app_metrics?.per_pod?.[p.name];
          const lines = ((tel.logs || []).find((l) => l.pod === p.name)?.lines || []).slice(-6);
          const isSelected = selected === p.name;
          const isOpen = expanded === p.name || isSelected;

          return (
            <div
              key={p.name}
              className={`border-l-2 transition-colors duration-[var(--dur-micro)] ${
                isSelected ? "border-l-accent" : sevBorder[toneKey]
              }`}
            >
              <div className="flex w-full items-center gap-2 pl-2 pr-1 hover:bg-paper-3/70">
                {onSetMonitoredPods && (
                  <label
                    className="flex shrink-0 cursor-pointer items-center p-1"
                    title={isPodMonitored(p.name) ? "Monitored in background (uncheck to pause)" : "Paused (check to monitor in background)"}
                    onClick={(e) => e.stopPropagation()}
                  >
                    <input
                      type="checkbox"
                      aria-label={`Monitor ${p.name} in background`}
                      checked={isPodMonitored(p.name)}
                      onChange={() => togglePodMonitor(p.name)}
                      className="h-3.5 w-3.5 accent-[var(--color-accent)] cursor-pointer"
                    />
                  </label>
                )}
                <button
                  type="button"
                  aria-expanded={isOpen}
                  onClick={() => {
                    const next = isOpen ? "" : p.name;
                    setExpanded(next);
                    onSelect(isSelected ? "" : p.name);
                  }}
                  className="flex flex-1 flex-wrap items-center justify-between gap-3 py-3 text-left"
                >
                <div className="flex min-w-0 items-center gap-2.5">
                  {isOpen ? (
                    <ChevronDown className="h-3.5 w-3.5 shrink-0 text-accent" aria-hidden="true" />
                  ) : (
                    <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted" aria-hidden="true" />
                  )}
                  <span className="measured truncate text-[13px] font-medium text-ink">{p.name}</span>
                  <Tag t={toneKey}>{ws}</Tag>
                  {pw.incident_id && <Tag t="active">{pw.incident_id}</Tag>}
                </div>

                <div className="measured flex flex-wrap items-center gap-4 text-xs text-ink-2">
                  <span>{missing ? "CPU —" : `${pm.cpu.toFixed(0)}m`}</span>
                  <span>{missing ? "MEM —" : `${pm.mem.toFixed(0)} Mi`}</span>
                  {app?.total_requests != null && (
                    <span className={(app.error_rate_pct || 0) >= 1 ? "text-status-crit" : "text-ink-2"}>
                      {Number(app.rps || 0).toFixed(1)} rps, {Number(app.error_rate_pct || 0).toFixed(1)}% 5xx
                    </span>
                  )}
                  <span className={restarts > 0 ? "text-status-warn" : "text-muted"}>
                    {restarts} rst
                  </span>
                </div>
                </button>
              </div>

              {isOpen && (
                <div className="seam-well rounded-b-lg border-t border-rule px-4 py-4">
                  <div className="grid grid-cols-2 divide-y divide-rule border-b border-rule sm:grid-cols-3 lg:grid-cols-6 lg:divide-x lg:divide-y-0">
                    <StatCell
                      className="px-2 py-2 first:pl-0"
                      label="Phase / ready"
                      value={`${p.phase} / ${p.ready ? "True" : "False"}`}
                      valueClass="text-xs"
                      sub={reason || "Container running"}
                    />
                    <StatCell
                      className="px-2 py-2"
                      label="Age"
                      value={p.age_seconds != null ? `${Math.floor(p.age_seconds)}s` : "—"}
                      valueClass="text-xs"
                    />
                    <StatCell
                      className="px-2 py-2"
                      label="Branch"
                      value={pw.predicted_branch || "—"}
                      valueClass="text-xs"
                    />
                    <StatCell
                      className="px-2 py-2"
                      label="Latency"
                      value={app?.latency_ms ? `${Number(app.latency_ms).toFixed(1)} ms` : "—"}
                      valueClass="text-xs"
                    />
                    <div className="flex items-center justify-between gap-2 px-2 py-2">
                      <div>
                        <div className="text-[11px] uppercase tracking-[0.03em] text-muted">CPU</div>
                        <div className="measured mt-0.5 text-xs text-ink-2">
                          {missing ? "N/A" : `${pm.cpu.toFixed(0)}m`}
                        </div>
                      </div>
                      {!missing && <Mini data={hist.cpu} color="var(--color-accent)" />}
                    </div>
                    <div className="flex items-center justify-between gap-2 px-2 py-2">
                      <div>
                        <div className="text-[11px] uppercase tracking-[0.03em] text-muted">Memory</div>
                        <div className="measured mt-0.5 text-xs text-ink-2">
                          {missing ? "N/A" : `${pm.mem.toFixed(0)} Mi`}
                        </div>
                      </div>
                      {!missing && <Mini data={hist.mem} color="var(--color-ink-2)" />}
                    </div>
                  </div>

                  {(pw.triggers || []).length > 0 && (
                    <div className="mt-3 flex flex-wrap gap-1.5">
                      {pw.triggers.slice(0, 4).map((tr, i) => (
                        <Tag key={i} t={tagTone(tr.severity)} title={tr.message}>
                          {tr.rule}
                        </Tag>
                      ))}
                    </div>
                  )}

                  <div className="mt-3 flex items-center justify-between gap-2 border-t border-dotted border-rule-2 pt-3">
                    <span className="text-[11px] uppercase tracking-[0.03em] text-muted">
                      Recent pod output
                    </span>
                    {onOpenLogs && (
                      <Button variant="ghost" onClick={() => onOpenLogs(p.name)}>
                        <span>Open in logs</span>
                        <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
                      </Button>
                    )}
                  </div>
                  <div className="measured mt-2 max-h-28 space-y-0.5 overflow-y-auto text-[11px] leading-relaxed">
                    {lines.length ? (
                      lines.map((raw, i) => {
                        const line = String(raw || "");
                        const cls = ERR_RE.test(line)
                          ? "text-status-crit"
                          : /\bWARN/i.test(line)
                            ? "text-status-warn"
                            : "text-muted";
                        return (
                          <div key={i} className={`truncate ${cls}`}>
                            {extractLogTs(line).body}
                          </div>
                        );
                      })
                    ) : (
                      <span className="text-muted">No recent log lines for this pod.</span>
                    )}
                  </div>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </Panel>
  );
}
