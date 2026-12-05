import { Panel, ChartCard, Bar, Tag } from "./ui";
import { barColor } from "../lib/utils";

const CapRow = ({ label, value, pct, sub }) => {
  const has = typeof pct === "number" && Number.isFinite(pct);
  return (
    <div className="grid items-center gap-3 py-2.5 sm:grid-cols-12">
      <div className="text-[11px] uppercase tracking-[0.03em] text-muted sm:col-span-4">{label}</div>
      <div className="measured text-xs text-ink sm:col-span-3">{value}</div>
      <div className="sm:col-span-3">
        {has ? <Bar pct={pct} color={barColor(pct)} /> : <span className="text-[11px] text-muted">—</span>}
      </div>
      <div className="measured text-right text-[11px] text-muted sm:col-span-2">
        {has ? `${pct.toFixed(0)}%` : sub || ""}
      </div>
    </div>
  );
};

export default function AppPanel({ tel, history }) {
  const am = tel.app_metrics || {};
  const http = am.http && typeof am.http === "object" ? am.http : null;
  const perPod = am.per_pod || {};
  const custom = am.custom_gauges || {};
  const podKeys = Object.keys(perPod);
  const inactive =
    !http &&
    !podKeys.length &&
    am.db_pool_pct == null &&
    am.fd_usage_pct == null &&
    am.queue_lag_s == null;
  const na = inactive ? "No pod /metrics active" : http ? "" : "HTTP counters unavailable";
  const rt = am.runtime;
  const db = am.db_pool;

  const caps = [];
  if (db?.pct != null) {
    caps.push(
      <CapRow
        key="db"
        label="DB connection pool"
        value={`${db.in_use ?? "?"} / ${db.size ?? "?"}`}
        pct={Number(db.pct)}
        sub={`${Number(db.wait_ms || 0).toFixed(1)} ms`}
      />
    );
  } else if (typeof am.db_pool_pct === "number") {
    caps.push(
      <CapRow key="db" label="DB connection pool" value={`${am.db_pool_pct.toFixed(0)}%`} pct={am.db_pool_pct} />
    );
  }
  if (rt?.fd_pct != null) {
    caps.push(
      <CapRow
        key="fd"
        label="File descriptors"
        value={`${rt.open_fds ?? "?"} / ${rt.max_fds ?? "?"}`}
        pct={Number(rt.fd_pct)}
      />
    );
  } else if (typeof am.fd_usage_pct === "number") {
    caps.push(
      <CapRow key="fd" label="File descriptors" value={`${am.fd_usage_pct.toFixed(0)}%`} pct={am.fd_usage_pct} />
    );
  }
  if (rt && (rt.memory_rss_mi != null || rt.cpu_millicores != null)) {
    caps.push(
      <CapRow
        key="rt"
        label="Process runtime"
        value={`${Number(rt.cpu_millicores || 0).toFixed(1)}m / ${Number(rt.memory_rss_mi || 0).toFixed(0)} Mi`}
        sub={http ? `in-flight ${http.in_flight ?? 0}` : "scraped"}
      />
    );
  }
  if (typeof am.queue_lag_s === "number") {
    caps.push(
      <CapRow
        key="q"
        label="Queue consumer lag"
        value={`${am.queue_lag_s.toFixed(0)} s`}
        pct={Math.min(100, (am.queue_lag_s / 120) * 100)}
      />
    );
  }
  if (typeof am.ephemeral_storage_pct === "number") {
    caps.push(
      <CapRow
        key="eph"
        label="Ephemeral disk"
        value={`${am.ephemeral_storage_pct.toFixed(0)}%`}
        pct={am.ephemeral_storage_pct}
      />
    );
  }

  const errPct = Number(http?.error_rate_pct || 0);
  const panelStatus = errPct >= 5 ? "crit" : errPct >= 1 ? "warn" : "idle";

  return (
    <Panel
      index="03"
      title="Application runtime"
      status={panelStatus}
      right={
        <Tag t={inactive ? "muted" : "ok"}>
          {inactive ? "Inactive" : podKeys.length ? `${podKeys.length} pod(s) live` : "Active"}
        </Tag>
      }
    >
      <div className="grid divide-y divide-rule border-b border-rule md:grid-cols-3 md:divide-x md:divide-y-0">
        <div className="md:pr-4">
          <ChartCard
            label="App throughput"
            data={history.rps}
            color="var(--color-ink-2)"
            unit="req/s"
            na={na}
            foot="Requests per second"
          />
        </div>
        <div className="md:px-4">
          <ChartCard
            label="HTTP 5xx error %"
            data={history.err}
            color={errPct >= 1 ? "var(--color-status-crit)" : "var(--color-status-warn)"}
            unit="%"
            na={na}
            foot={
              http
                ? `2xx ${http.requests_2xx ?? 0}, 4xx ${http.requests_4xx ?? 0}, 5xx ${http.requests_5xx ?? 0}`
                : "2xx —, 5xx —"
            }
          />
        </div>
        <div className="md:pl-4">
          <ChartCard
            label="App avg latency"
            data={history.appLat}
            color="var(--color-accent)"
            unit="ms"
            na={na}
            foot="Handler duration"
          />
        </div>
      </div>

      {caps.length > 0 && (
        <div className="divide-y divide-rule border-b border-rule">
          {caps}
        </div>
      )}

      {Object.keys(custom).length > 0 && (
        <div className="flex flex-wrap gap-4 pt-3 text-xs">
          {Object.entries(custom).map(([k, v]) => (
            <span key={k} className="inline-flex items-baseline gap-2">
              <span className="text-muted">{k}</span>
              <span className="measured text-ink">{String(v)}</span>
            </span>
          ))}
        </div>
      )}
    </Panel>
  );
}
