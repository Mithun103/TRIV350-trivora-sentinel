import { Panel, ChartCard, Bar, Tag } from "./ui";
import { parseCpuM, parseMemMi, podMetrics, barColor } from "../lib/utils";

export default function InfraPanel({ tel, history }) {
  const { missing, error } = podMetrics(tel);
  const nodes = tel.nodes || [];
  const probe = tel.probe && Object.keys(tel.probe).length;
  const src = String(tel.app_metrics?.metrics_source || (missing ? "unavailable" : "metrics-server"));
  const msg = missing ? (error ? String(error).slice(0, 38) : "Metrics Server N/A") : "";

  const nodeCrit = nodes.some((n) => !n.ready || n.disk_pressure || n.memory_pressure);
  const panelStatus = tel.probe?.ok === false || nodeCrit ? "crit" : missing ? "warn" : "idle";

  return (
    <Panel
      index="02"
      title="Cluster infrastructure"
      status={panelStatus}
      right={
        <div className="flex items-center gap-2">
          <Tag t={src === "unavailable" ? "warn" : src === "metrics-server" ? "ok" : "info"}>
            {src}
          </Tag>
          <span className="measured text-[11px] text-muted">
            {nodes.length ? `${nodes.length} node(s)` : "nodes N/A"}
          </span>
        </div>
      }
    >
      <div className="grid divide-y divide-rule border-b border-rule md:grid-cols-3 md:divide-x md:divide-y-0">
        <div className="md:pr-4">
          <ChartCard
            label="CPU total"
            data={history.cpu}
            color="var(--color-accent)"
            unit="m"
            na={msg}
            foot="30-poll window"
          />
        </div>
        <div className="md:px-4">
          <ChartCard
            label="Memory total"
            data={history.mem}
            color="var(--color-ink-2)"
            unit="Mi"
            na={msg}
            foot="30-poll window"
          />
        </div>
        <div className="md:pl-4">
          <ChartCard
            label="Probe latency"
            data={history.lat}
            color={tel.probe?.ok === false ? "var(--color-status-crit)" : "var(--color-accent)"}
            unit="ms"
            na={probe ? "" : "Probe not configured"}
            foot="30-poll window"
          />
        </div>
      </div>

      {nodes.length > 0 && (
        <div className="divide-y divide-rule">
          {nodes.map((n) => {
            const cu = parseCpuM(n.cpu_usage);
            const cc = parseCpuM(n.cpu_allocatable) || 1;
            const mu = parseMemMi(n.memory_usage);
            const mc = parseMemMi(n.memory_allocatable) || 1;
            const cp = n.cpu_usage ? Math.min(100, (cu / cc) * 100) : 0;
            const mp = n.memory_usage ? Math.min(100, (mu / mc) * 100) : 0;
            return (
              <div key={n.name} className="grid items-center gap-4 py-3 sm:grid-cols-12">
                <div className="flex min-w-0 items-center justify-between gap-2 sm:col-span-4">
                  <span className="measured truncate text-xs text-ink">{n.name}</span>
                  <Tag t={n.ready ? "ok" : "crit"}>{n.ready ? "Ready" : "NotReady"}</Tag>
                </div>
                <div className="sm:col-span-4">
                  <div className="flex justify-between text-[11px]">
                    <span className="uppercase tracking-[0.03em] text-muted">CPU</span>
                    <span className="measured text-ink-2">
                      {cu.toFixed(0)}m / {cc.toFixed(0)}m
                    </span>
                  </div>
                  <Bar pct={cp} color={barColor(cp)} />
                </div>
                <div className="sm:col-span-4">
                  <div className="flex justify-between text-[11px]">
                    <span className="uppercase tracking-[0.03em] text-muted">Memory</span>
                    <span className="measured text-ink-2">
                      {mu.toFixed(0)} / {mc.toFixed(0)} Mi
                    </span>
                  </div>
                  <Bar pct={mp} color={barColor(mp, "bg-accent")} />
                </div>
              </div>
            );
          })}
        </div>
      )}
    </Panel>
  );
}
