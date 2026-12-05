export const parseCpuM = (raw) => {
  if (!raw) return 0;
  const s = String(raw).trim();
  if (s.endsWith("n")) return parseFloat(s) / 1e6;
  if (s.endsWith("u")) return parseFloat(s) / 1e3;
  if (s.endsWith("m")) return parseFloat(s);
  const n = parseFloat(s);
  return Number.isFinite(n) ? n * 1000 : 0;
};

export const parseMemMi = (raw) => {
  if (!raw) return 0;
  const s = String(raw).trim();
  if (s.endsWith("Ki")) return parseFloat(s) / 1024;
  if (s.endsWith("Mi")) return parseFloat(s);
  if (s.endsWith("Gi")) return parseFloat(s) * 1024;
  const n = parseFloat(s);
  return Number.isFinite(n) ? n / (1024 * 1024) : 0;
};

export const barColor = (p, base = "bg-status-ok") =>
  p >= 85 ? "bg-status-crit" : p >= 65 ? "bg-status-warn" : base;

export const tone = {
  ok: "text-status-ok bg-status-ok-soft border-status-ok/40",
  warn: "text-status-warn bg-status-warn-soft border-status-warn/40",
  crit: "text-status-crit bg-status-crit-soft border-status-crit/40",
  active: "text-accent bg-accent-soft border-accent/50",
  info: "text-ink-2 bg-paper-2 border-rule-2",
  muted: "text-muted bg-paper-3 border-rule",
};

export const ledTone = {
  ok: "bg-status-ok",
  warn: "bg-status-warn",
  crit: "bg-status-crit",
  active: "bg-accent",
  info: "bg-ink-2",
  muted: "bg-muted",
};

export function tagTone(st) {
  const s = String(st || "").toLowerCase();
  if (["healthy", "resolved", "escalated_resolved", "ok", "analyzed", "supported", "recovered", "executed", "fix"].includes(s)) return "ok";
  if (["precaution", "pending", "warning", "cooldown", "assigned", "mitigated", "open", "paused", "mitigation", "buys_time"].includes(s)) return "warn";
  if (["firing", "critical", "high", "failed", "error", "refuted", "unresolved", "unrecoverable", "escalated", "unready", "recurred", "blocked_by_policy", "blocked_repeat"].includes(s)) return "crit";
  if (["starting", "observe", "think", "act", "verify"].includes(s)) return "active";
  return "muted";
}

export function formatTimeAgo(isoOrMs) {
  if (!isoOrMs) return "—";
  const ts = typeof isoOrMs === "number" ? isoOrMs : Date.parse(isoOrMs);
  if (!ts) return "—";
  const sec = Math.max(0, Math.floor((Date.now() - ts) / 1000));
  if (sec < 60) return `${sec}s ago`;
  const min = Math.floor(sec / 60);
  if (min < 60) return `${min}m ago`;
  const hr = Math.floor(min / 60);
  if (hr < 24) return `${hr}h ago`;
  return `${Math.floor(hr / 24)}d ago`;
}

export const ERR_RE = /\b(ERROR|FATAL|CRITICAL|EXCEPTION|TRACEBACK)\b|pool exhausted|503 Service/i;

export function extractLogTs(line) {
  const m = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2}))\s+(.*)$/.exec(line);
  if (m) return { ts: Date.parse(m[1]) || 0, body: m[1].slice(11, 19) + " " + m[2] };
  return { ts: 0, body: line };
}

export function podMetrics(tel) {
  const metrics = tel?.metrics || [];
  const missing = metrics.length === 0 || Boolean(metrics[0]?.error);
  const mMap = {};
  let totalCpu = 0;
  let totalMem = 0;
  if (!missing) {
    for (const m of metrics) {
      if (m.error) continue;
      let c = 0;
      let mem = 0;
      for (const ct of m.containers || []) {
        c += parseCpuM(ct.cpu);
        mem += parseMemMi(ct.memory);
      }
      mMap[m.pod] = { cpu: c, mem };
      totalCpu += c;
      totalMem += mem;
    }
  }
  return { mMap, totalCpu, totalMem, missing, error: missing && metrics[0]?.error };
}
