import { useEffect, useMemo, useRef, useState } from "react";
import { Panel, Button, Field, SelectField } from "./ui";
import { ERR_RE, extractLogTs } from "../lib/utils";

export default function LogsPanel({ tel, podFilter, setPodFilter }) {
  const [tab, setTab] = useState("logs");
  const [errOnly, setErrOnly] = useState(false);
  const [auto, setAuto] = useState(true);
  const [q, setQ] = useState("");
  const box = useRef(null);
  const pods = tel.pods || [];

  const logs = useMemo(() => {
    const out = [];
    for (const l of tel.logs || []) {
      if (podFilter && l.pod !== podFilter) continue;
      for (const raw of l.lines || []) {
        const line = String(raw || "");
        const err = ERR_RE.test(line);
        const warn = !err && /\bWARN/i.test(line);
        if (errOnly && !err && !warn) continue;
        if (
          q &&
          !line.toLowerCase().includes(q.toLowerCase()) &&
          !String(l.pod).toLowerCase().includes(q.toLowerCase())
        ) {
          continue;
        }
        const p = extractLogTs(line);
        out.push({
          pod: l.pod || "?",
          ts: p.ts,
          text: p.body,
          cls: err
            ? "border-status-crit/60 bg-paper-2/80 text-status-crit"
            : warn
              ? "border-status-warn/60 bg-paper-2/60 text-status-warn"
              : "border-transparent text-ink-2",
        });
      }
    }
    return out.sort((a, b) => a.ts - b.ts).slice(-160);
  }, [tel, podFilter, errOnly, q]);

  const events = (tel.events || []).filter(
    (e) =>
      (!podFilter || e.pod === podFilter) &&
      (!q || `${e.pod} ${e.reason} ${e.message}`.toLowerCase().includes(q.toLowerCase()))
  );

  const logCount = (tel.logs || []).reduce((a, l) => a + (l.lines || []).length, 0);

  useEffect(() => {
    if (auto && box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [logs, events, auto, tab]);

  const panelStatus = logs.some((l) => l.cls.includes("crit")) ? "crit" : events.length ? "warn" : "idle";

  return (
    <Panel
      title="Stream console"
      status={panelStatus}
      framed
      accentTicks
      right={
        <div className="flex flex-wrap items-center gap-2">
          <SelectField
            aria-label="Filter logs by pod"
            className="min-h-[32px]"
            value={podFilter}
            onChange={(e) => setPodFilter(e.target.value)}
          >
            <option value="">All pods</option>
            {pods.map((p) => (
              <option key={p.name} value={p.name}>
                {p.name}
              </option>
            ))}
          </SelectField>
          <Field
            aria-label="Filter log text"
            className="min-h-[32px] w-32 sm:w-36"
            placeholder="Filter..."
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
          <Button
            variant={errOnly ? "primary" : "secondary"}
            size="sm"
            onClick={() => setErrOnly(!errOnly)}
          >
            Errors only
          </Button>
          <Button
            variant="ghost"
            onClick={() => setAuto(!auto)}
          >
            Scroll: {auto ? "on" : "paused"}
          </Button>
          <Button
            variant={tab === "logs" ? "primary" : "secondary"}
            size="sm"
            onClick={() => setTab("logs")}
          >
            Logs ({logCount})
          </Button>
          <Button
            variant={tab === "events" ? "primary" : "secondary"}
            size="sm"
            onClick={() => setTab("events")}
          >
            Events ({(tel.events || []).length})
          </Button>
        </div>
      }
    >
      <div
        ref={box}
        className="seam-well measured h-80 overflow-y-auto rounded-lg border border-rule p-3.5 text-xs leading-relaxed shadow-[inset_0_1px_0_rgba(255,255,255,0.03)]"
      >
        {tab === "logs" ? (
          logs.length ? (
            logs.map((e, i) => (
              <div key={i} className={`flex gap-2 border-l-2 px-2 py-0.5 ${e.cls}`}>
                <span className="shrink-0 font-medium text-accent">[{e.pod}]</span>
                <span className="break-all">{e.text}</span>
              </div>
            ))
          ) : (
            <div className="py-10 text-center text-muted">
              No matching log lines in current window.
            </div>
          )
        ) : events.length ? (
          events.map((e, i) => (
            <div
              key={i}
              className="flex gap-2 border-l-2 border-status-warn/60 bg-paper-2/60 px-2 py-0.5 text-status-warn"
            >
              <span className="shrink-0 font-medium text-accent">[{e.pod || "cluster"}]</span>
              <span>
                {e.reason} ({e.count || 1}x): {e.message}
              </span>
            </div>
          ))
        ) : (
          <div className="py-10 text-center text-muted">
            No matching Kubernetes warning events.
          </div>
        )}
      </div>
    </Panel>
  );
}
