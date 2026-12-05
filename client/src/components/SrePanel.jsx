import { useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import { Panel, Tag, Bar, Button } from "./ui";
import { tagTone } from "../lib/utils";

const PHASES = [
  ["observe", "Observe"],
  ["think", "Think"],
  ["act", "Act"],
  ["verify", "Verify"],
  ["done", "Close"],
];

const hypColor = {
  ok: "bg-status-ok",
  crit: "bg-status-crit",
  warn: "bg-status-warn",
  active: "bg-accent",
  info: "bg-ink-2",
  muted: "bg-muted",
};

export default function SrePanel({ ai, aiResponse: r }) {
  const [sel, setSel] = useState(-1);
  const [showSteps, setShowSteps] = useState(false);

  const steps = ai.steps || [];
  const last = steps[steps.length - 1];
  const maxIter = last?.max_iter || 4;
  const ls = last?.ledger_summary;
  const phase = String(last?.phase || "").toLowerCase();
  const activeIdx = PHASES.findIndex(([k]) => k === phase);
  const thinking =
    ai.thinking ||
    last?.thinking_stream ||
    last?.detail ||
    (ai.busy ? "Observing cluster and correlating telemetry..." : "");

  const badge = ai.busy
    ? {
        t: "active",
        live: true,
        txt: last ? `${last.phase || "think"} ${last.iter || 1}/${maxIter}` : "Starting",
      }
    : last
      ? {
          t: last.status === "ok" ? "ok" : last.status === "fail" ? "crit" : "warn",
          txt: `${last.phase || "done"} ${last.iter || 1}/${maxIter}`,
        }
      : { t: "muted", txt: "Idle" };

  const ledger = r?.ledger || {};
  const delta = ledger.error_delta || {};
  const inspects = r?.inspect_commands_chosen || [];
  const actions = r?.recommended_actions || [];
  const esc =
    typeof r?.human_escalation === "object" && r?.human_escalation ? r.human_escalation : {};
  const hasActivity = Boolean(ai.busy || ai.activeScope || (ai.queue || []).length || steps.length || r);

  const closeTone = tagTone(r?.close_status || r?.recovery_status || r?.decision);
  const panelStatus =
    closeTone === "crit" || last?.status === "fail"
      ? "crit"
      : ai.busy || ai.paused || closeTone === "warn" || esc.needed
        ? "warn"
        : closeTone === "ok"
          ? "ok"
          : "idle";

  return (
    <Panel
      index="05"
      title="Autonomous SRE"
      status={panelStatus}
      right={
        <div className="flex items-center gap-2">
          <Tag t={badge.t} live={badge.live}>
            {badge.txt}
          </Tag>
          {r && (
            <Tag t={closeTone}>
              {r.decision || r.status || "analyzed"}
            </Tag>
          )}
        </div>
      }
    >
      {/* Slim Phase Rail */}
      <div className="grid grid-cols-5 border-b border-dotted border-rule-2 pb-2.5 text-center text-[10px] uppercase tracking-[0.04em]">
        {PHASES.map(([k, label], i) => {
          let cls = "text-muted border-b border-transparent";
          if (last) {
            if (phase === "done") {
              cls =
                last.status === "ok"
                  ? "text-status-ok border-b-2 border-status-ok"
                  : "text-status-crit border-b-2 border-status-crit";
            } else if (i < activeIdx) {
              cls = "text-status-ok border-b border-status-ok/50";
            } else if (i === activeIdx) {
              cls = ai.busy
                ? "text-accent border-b-2 border-accent"
                : "text-status-ok border-b-2 border-status-ok";
            }
          }
          return (
            <div key={k} className={`pb-1 font-medium ${cls}`}>
              {label}
            </div>
          );
        })}
      </div>

      {!hasActivity ? (
        <div className="mt-3 border border-rule bg-paper-3 px-4 py-6">
          <div className="text-xs font-medium text-ink">Cluster nominal</div>
          <p className="mt-1.5 text-[11px] leading-relaxed text-muted">
            Polling every 5s. Live reasoning, kubectl inspections, and policy-gated actions appear here when an anomaly triggers.
          </p>
        </div>
      ) : (
        <div className="divide-y divide-rule">
          {(ai.activeScope || (ai.queue || []).length > 0) && (
            <div className="py-3 text-xs">
              <div className="mb-1.5 flex items-center justify-between text-[11px] uppercase tracking-[0.03em] text-muted">
                <span>Active scope</span>
                <span className="measured">{ai.queue?.length || 0} queued</span>
              </div>
              {ai.activeScope && (
                <div className="flex items-center justify-between py-1">
                  <span className="measured text-ink">{ai.activeScope}</span>
                  <Tag t="active" live>
                    Analyzing
                  </Tag>
                </div>
              )}
              {(ai.queue || []).map((q, i) => (
                <div key={i} className="flex items-center justify-between py-1 text-ink-2">
                  <span className="measured">
                    {q.scope} {q.branch ? `(${q.branch})` : ""}
                  </span>
                  <Tag t={tagTone(q.severity)}>{q.severity}</Tag>
                </div>
              ))}
            </div>
          )}

          {(thinking || steps.length > 0) && (
            <div className="py-3">
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-[11px] uppercase tracking-[0.03em] text-muted">
                <span>Reasoning stream</span>
                {ls && (
                  <span className="measured normal-case tracking-normal">
                    turn {ls.turn}, facts {ls.facts_count}, fails {ls.failed_actions}
                  </span>
                )}
              </div>

              {((delta.cleared || []).length > 0 ||
                (delta.persisting || []).length > 0 ||
                (delta.newly_emerged || []).length > 0) && (
                <div className="mb-2 flex flex-wrap gap-1.5">
                  {(delta.cleared || []).map((x, i) => (
                    <Tag key={`c${i}`} t="ok">
                      Cleared: {x.slice(0, 34)}
                    </Tag>
                  ))}
                  {(delta.persisting || []).map((x, i) => (
                    <Tag key={`p${i}`} t="warn">
                      Active: {x.slice(0, 34)}
                    </Tag>
                  ))}
                  {(delta.newly_emerged || []).map((x, i) => (
                    <Tag key={`n${i}`} t="crit">
                      New: {x.slice(0, 34)}
                    </Tag>
                  ))}
                </div>
              )}

              {thinking && (
                <div className="seam-well measured max-h-24 overflow-y-auto whitespace-pre-wrap border border-rule p-3 text-[11px] leading-relaxed text-ink-2">
                  {thinking}
                </div>
              )}

              {steps.length > 0 && (
                <div className="mt-2.5">
                  <Button
                    variant="ghost"
                    aria-expanded={showSteps}
                    onClick={() => setShowSteps((v) => !v)}
                  >
                    {showSteps ? (
                      <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                    ) : (
                      <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                    )}
                    <span>{steps.length} trace step(s)</span>
                  </Button>
                  {showSteps && (
                    <div className="mt-2 max-h-48 divide-y divide-rule overflow-y-auto border-t border-rule">
                      {steps.map((ev, i) => (
                        <div key={i} className="flex items-start justify-between gap-2 py-2 text-[11px]">
                          <div className="min-w-0">
                            <span className="measured text-accent">
                              [{ev.phase || "step"} #{ev.iter || 1}]
                            </span>{" "}
                            <span className="text-ink">{ev.title}</span>
                            {ev.detail && (
                              <div className="measured mt-0.5 break-words text-muted">
                                {String(ev.detail)}
                              </div>
                            )}
                          </div>
                          <span className="measured shrink-0 text-muted">
                            {ev.ts ? new Date(ev.ts).toLocaleTimeString() : ""}
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          )}

          {r && (
            <>
              <div
                className={`border-l-2 py-3 pl-3 ${
                  closeTone === "ok"
                    ? "border-l-status-ok"
                    : closeTone === "crit"
                      ? "border-l-status-crit"
                      : "border-l-accent"
                }`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-muted">
                  <span className="measured text-ink">Incident {r.incident_id || "—"}</span>
                  <span className="measured">
                    {Math.round(Number(r.confidence || 0) * 100)}% conf,{" "}
                    {Number(r.ai_latency_ms || 0).toFixed(0)} ms
                  </span>
                </div>
                <div className="mt-1 text-xs font-medium text-ink">{r.root_cause || "—"}</div>
                {r.diagnosis && (
                  <div className="mt-1 text-[11px] leading-relaxed text-ink-2">{r.diagnosis}</div>
                )}
                {(r.runbooks_consulted || []).length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {r.runbooks_consulted.map((rb) => (
                      <Tag key={rb.id} t="info" title={(rb.matched_on || []).join(", ")}>
                        {rb.id}: {String(rb.title || "").slice(0, 26)}
                      </Tag>
                    ))}
                  </div>
                )}
              </div>

              {(ledger.hypotheses || []).length > 0 && (
                <div className="py-3">
                  <div className="mb-2 text-[11px] uppercase tracking-[0.03em] text-muted">
                    Hypotheses
                  </div>
                  <div className="divide-y divide-rule">
                    {ledger.hypotheses.map((h) => {
                      const pct = Math.max(0, Math.min(100, Math.round((h.confidence || 0) * 100)));
                      return (
                        <div key={h.id} className="flex items-center gap-2.5 py-2 text-[11px]">
                          <span className="measured w-8 shrink-0 text-muted">{pct}%</span>
                          <div className="w-12 shrink-0">
                            <Bar pct={pct} color={hypColor[tagTone(h.status)]} />
                          </div>
                          <span className="min-w-0 flex-1 text-ink-2">{h.claim}</span>
                          <Tag t={tagTone(h.status)}>{h.status}</Tag>
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}

              {inspects.length > 0 && (
                <div className="py-3">
                  <div className="mb-2 flex items-center justify-between text-[11px] uppercase tracking-[0.03em] text-muted">
                    <span>Read-only inspections ({inspects.length})</span>
                    <span>Select command</span>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {inspects.map((c, i) => (
                      <Button
                        key={i}
                        variant={sel === i ? "primary" : "secondary"}
                        size="sm"
                        title={c.reason}
                        onClick={() => setSel(sel === i ? -1 : i)}
                      >
                        <span className="measured">{c.command || c.tool_name}</span>
                      </Button>
                    ))}
                  </div>
                  {sel >= 0 && inspects[sel] && (
                    <div className="seam-well measured mt-2.5 max-h-32 overflow-y-auto whitespace-pre-wrap border border-rule p-3 text-[11px] text-ink-2">
                      <div className="mb-1 font-medium text-accent">
                        {inspects[sel].reason || "Output"}
                      </div>
                      {inspects[sel].output_preview}
                    </div>
                  )}
                </div>
              )}

              {actions.length > 0 && (
                <div className="py-3">
                  <div className="mb-2 text-[11px] uppercase tracking-[0.03em] text-muted">
                    Policy-gated actions
                  </div>
                  <div className="divide-y divide-rule">
                    {actions.map((a, i) => {
                      const t = a.executed
                        ? "ok"
                        : a.execution_status === "failed" ||
                            a.execution_status === "blocked_by_policy"
                          ? "crit"
                          : "warn";
                      return (
                        <div key={i} className="py-2 first:pt-0 last:pb-0">
                          <div className="flex items-center justify-between gap-2">
                            <span className="measured text-[11px] text-ink">
                              {a.action || a.kubectl_command}
                            </span>
                            <Tag t={t}>
                              {a.executed ? "Executed" : String(a.execution_status || "Pending")}
                            </Tag>
                          </div>
                          <div className="mt-1 text-[11px] text-ink-2">
                            {a.execution_message || a.reason}
                          </div>
                          {a.undo && (
                            <div className="measured mt-1 text-[11px] text-muted">undo: {a.undo}</div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}

              {esc.needed && (
                <div className="border-l-2 border-l-status-warn bg-status-warn-soft/50 py-3 pl-3 pr-2">
                  <div className="text-[11px] font-medium uppercase tracking-[0.03em] text-status-warn">
                    Human follow-up ({esc.priority || "P2"})
                  </div>
                  <div className="mt-1 text-xs text-ink">{esc.summary || esc.reason}</div>
                </div>
              )}
            </>
          )}
        </div>
      )}
    </Panel>
  );
}
