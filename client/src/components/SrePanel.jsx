import { useEffect, useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { ChevronDown, ChevronRight, Copy, Check } from "lucide-react";
import { Panel, Tag, Bar, Button } from "./ui";
import { tagTone } from "../lib/utils";

const EASE = [0.16, 1, 0.3, 1];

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

function TypedStream({ text, active }) {
  const target = String(text || "");
  const [state, setState] = useState({ target: "", shown: 0 });

  useEffect(() => {
    const isExt = target.startsWith(state.target);
    const curShown = isExt ? state.shown : 0;
    if (state.target === target && curShown >= target.length) return;
    const step = Math.max(2, Math.ceil((target.length - curShown) / 14));
    const delay = state.target !== target && !isExt ? 0 : 20;
    const id = setTimeout(() => {
      setState({ target, shown: Math.min(target.length, curShown + step) });
    }, delay);
    return () => clearTimeout(id);
  }, [target, state]);

  const shown = target.startsWith(state.target) ? state.shown : 0;
  const typing = shown < target.length;
  return (
    <span className="break-words">
      {target.slice(0, shown)}
      {(typing || active) && <span className="term-cursor ml-1" aria-hidden="true" />}
    </span>
  );
}

export default function SrePanel({ ai, aiResponse: r }) {
  const [sel, setSel] = useState(-1);
  const [tab, setTab] = useState("summary"); // summary | inspections | actions
  const [stepsPref, setStepsPref] = useState(null);
  const [copiedCmd, setCopiedCmd] = useState("");
  const showSteps = stepsPref !== null ? stepsPref : Boolean(ai.busy);

  const copyText = (text) => {
    if (!text || !navigator?.clipboard) return;
    navigator.clipboard.writeText(text).then(() => {
      setCopiedCmd(text);
      setTimeout(() => setCopiedCmd(""), 1500);
    }).catch(() => {});
  };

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

  const phasePct =
    activeIdx >= 0 ? Math.max(0.15, (activeIdx + 1) / PHASES.length) : ai.busy ? 0.2 : 0;

  return (
    <Panel
      title="Autonomous Cloud SRE"
      status={panelStatus}
      framed
      accentTicks
      right={
        <div className="flex items-center gap-2">
          <Tag t={badge.t} live={badge.live}>
            {badge.txt}
          </Tag>
          {r && <Tag t={closeTone}>{r.close_status || r.decision || "analyzed"}</Tag>}
        </div>
      }
    >
      {/* Top phase progress hairline */}
      <div className="relative -mx-5 -mt-5 mb-4 border-b border-rule bg-paper-3 px-5 py-2.5">
        {phasePct > 0 && (
          <div
            className="pointer-events-none absolute inset-x-0 top-0 h-[2px] origin-left bg-accent transition-transform duration-300 ease-[var(--ease-out)]"
            style={{ transform: `scaleX(${phasePct})` }}
            aria-hidden="true"
          />
        )}
        <div className="grid grid-cols-5 text-center text-[10px] uppercase tracking-[0.04em]">
          {PHASES.map(([k, label], i) => {
            let cls = "text-muted";
            if (last) {
              if (phase === "done") {
                cls = last.status === "ok" ? "text-status-ok" : "text-status-crit";
              } else if (i < activeIdx) {
                cls = "text-status-ok";
              } else if (i === activeIdx) {
                cls = ai.busy ? "text-accent" : "text-status-ok";
              }
            }
            return (
              <div key={k} className={`font-medium ${cls}`}>
                {label}
              </div>
            );
          })}
        </div>
      </div>

      {!hasActivity ? (
        <div className="seam-well -mx-5 -mb-5 p-5">
          <div className="measured text-xs text-ink">
            <span className="text-accent">sentinel$ </span>
            <TypedStream text="watching cloud telemetry every 5s" active />
          </div>
          <p className="mt-2.5 text-xs leading-relaxed text-muted">
            Live reasoning, read-only diagnostics, and policy-gated actions stream here when an anomaly triggers.
          </p>
        </div>
      ) : (
        <div className="space-y-4 overflow-hidden">
          {(ai.activeScope || (ai.queue || []).length > 0) && (
            <div className="border-b border-rule pb-3 text-xs">
              <div className="mb-1 flex items-center justify-between text-[11px] uppercase tracking-[0.03em] text-muted">
                <span>Active scope</span>
                <span className="measured">{ai.queue?.length || 0} queued</span>
              </div>
              {ai.activeScope && (
                <div className="flex items-center justify-between gap-2 py-0.5">
                  <span className="measured min-w-0 truncate text-ink">{ai.activeScope}</span>
                  <Tag t="active" live>Analyzing</Tag>
                </div>
              )}
              {(ai.queue || []).map((q, i) => (
                <div key={i} className="flex items-center justify-between gap-2 py-0.5 text-ink-2">
                  <span className="measured min-w-0 truncate">{q.scope}</span>
                  <Tag t={tagTone(q.severity)}>{q.severity}</Tag>
                </div>
              ))}
            </div>
          )}

          {(thinking || steps.length > 0) && (
            <div className="space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] uppercase tracking-[0.03em] text-muted">
                <span>Live terminal</span>
                {ls && (
                  <span className="measured normal-case tracking-normal">
                    turn {ls.turn} · facts {ls.facts_count} · fails {ls.failed_actions}
                  </span>
                )}
              </div>

              {((delta.cleared || []).length > 0 ||
                (delta.persisting || []).length > 0 ||
                (delta.newly_emerged || []).length > 0) && (
                <div className="flex flex-wrap gap-1.5">
                  {(delta.cleared || []).slice(0, 2).map((x, i) => (
                    <Tag key={`c${i}`} t="ok">Cleared</Tag>
                  ))}
                  {(delta.persisting || []).slice(0, 2).map((x, i) => (
                    <Tag key={`p${i}`} t="warn">Persisting</Tag>
                  ))}
                  {(delta.newly_emerged || []).slice(0, 2).map((x, i) => (
                    <Tag key={`n${i}`} t="crit">New error</Tag>
                  ))}
                </div>
              )}

              {thinking && (
                <div className="seam-well measured max-h-36 overflow-y-auto whitespace-pre-wrap break-words rounded-lg border border-rule/80 p-3.5 text-[13px] leading-relaxed text-ink-2 shadow-[inset_0_1px_0_rgba(255,255,255,0.03)]">
                  <span className="text-accent">sentinel$ </span>
                  <TypedStream text={thinking} active={Boolean(ai.busy)} />
                </div>
              )}

              {steps.length > 0 && (
                <div>
                  <Button
                    variant="ghost"
                    size="sm"
                    aria-expanded={showSteps}
                    onClick={() => setStepsPref(!showSteps)}
                  >
                    {showSteps ? (
                      <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                    ) : (
                      <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                    )}
                    <span>{steps.length} trace step(s)</span>
                  </Button>
                  <AnimatePresence>
                    {showSteps && (
                      <motion.div
                        initial={{ opacity: 0, y: 4 }}
                        animate={{ opacity: 1, y: 0 }}
                        exit={{ opacity: 0, y: -4 }}
                        transition={{ duration: 0.16, ease: EASE }}
                        className="mt-2 max-h-44 divide-y divide-rule overflow-y-auto rounded-lg border border-rule bg-paper-3 px-3"
                      >
                        {steps.map((ev, i) => (
                          <div
                            key={`${ev.iter || 1}-${ev.phase || "step"}-${i}`}
                            className="flex items-start justify-between gap-2 py-2 text-[11px]"
                          >
                            <div className="min-w-0 flex-1">
                              <div className="break-words">
                                <span className="measured text-accent">
                                  [{ev.phase || "step"} #{ev.iter || 1}]
                                </span>{" "}
                                <span className="text-ink">{ev.title}</span>
                              </div>
                              {ev.detail && (
                                <div className="measured mt-0.5 break-words text-cool/90">
                                  {String(ev.detail).slice(0, 220)}
                                </div>
                              )}
                            </div>
                            <span className="measured shrink-0 text-[10px] text-muted">
                              {ev.ts ? new Date(ev.ts).toLocaleTimeString() : ""}
                            </span>
                          </div>
                        ))}
                      </motion.div>
                    )}
                  </AnimatePresence>
                </div>
              )}
            </div>
          )}

          {r && (
            <div className="border-t border-rule pt-4">
              {/* Sub-navigation inside SRE result to prevent vertical bloat */}
              <div className="mb-3 flex flex-wrap items-center gap-1.5 border-b border-rule pb-2.5">
                <Button
                  variant={tab === "summary" ? "primary" : "secondary"}
                  size="sm"
                  onClick={() => setTab("summary")}
                >
                  Summary
                </Button>
                <Button
                  variant={tab === "inspections" ? "primary" : "secondary"}
                  size="sm"
                  onClick={() => setTab("inspections")}
                >
                  Inspections ({inspects.length})
                </Button>
                <Button
                  variant={tab === "actions" ? "primary" : "secondary"}
                  size="sm"
                  onClick={() => setTab("actions")}
                >
                  Actions ({actions.length})
                </Button>
              </div>

              {tab === "summary" && (
                <div className="space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
                    <span className="measured font-medium text-ink">{r.incident_id || "—"}</span>
                    <span className="measured">
                      {Math.round(Number(r.confidence || 0) * 100)}% conf ·{" "}
                      {Number(r.ai_latency_ms || 0).toFixed(0)} ms
                    </span>
                  </div>
                  <div className="break-words text-[13px] font-medium leading-snug text-ink">
                    {r.root_cause || "—"}
                  </div>
                  {r.diagnosis && r.diagnosis !== r.root_cause && (
                    <div className="break-words text-[13px] leading-relaxed text-ink-2">
                      {r.diagnosis}
                    </div>
                  )}

                  {(r.runbooks_consulted || []).length > 0 && (
                    <div className="flex flex-wrap gap-1.5 pt-1">
                      {r.runbooks_consulted.map((rb) => (
                        <Tag key={rb.id} t="info" title={rb.title}>
                          {rb.id}: {String(rb.title || "").slice(0, 24)}
                        </Tag>
                      ))}
                    </div>
                  )}

                  {(ledger.hypotheses || []).length > 0 && (
                    <div className="border-t border-rule pt-3">
                      <div className="mb-2 text-[10px] uppercase tracking-[0.04em] text-muted">
                        Hypotheses
                      </div>
                      <div className="divide-y divide-rule">
                        {ledger.hypotheses.map((h) => {
                          const pct = Math.max(0, Math.min(100, Math.round((h.confidence || 0) * 100)));
                          return (
                            <div key={h.id} className="flex items-center gap-2.5 py-2 text-[11px]">
                              <span className="measured w-8 shrink-0 text-muted">{pct}%</span>
                              <div className="w-10 shrink-0">
                                <Bar pct={pct} color={hypColor[tagTone(h.status)]} />
                              </div>
                              <span className="min-w-0 flex-1 break-words text-ink-2">{h.claim}</span>
                              <Tag t={tagTone(h.status)}>{h.status}</Tag>
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  )}

                  {esc.needed && (
                    <div className="border-l-2 border-l-status-warn bg-paper-3 px-3 py-2 text-xs">
                      <div className="text-[10px] uppercase tracking-[0.04em] text-status-warn">
                        Follow-up ({esc.priority || "P2"})
                      </div>
                      <div className="mt-1 break-words text-ink-2">{esc.summary || esc.reason}</div>
                    </div>
                  )}
                </div>
              )}

              {tab === "inspections" && (
                <div className="space-y-2.5">
                  {!inspects.length ? (
                    <div className="py-4 text-center text-xs text-muted">No inspections recorded.</div>
                  ) : (
                    <>
                      <div className="flex flex-col gap-1.5">
                        {inspects.map((c, i) => (
                          <button
                            key={i}
                            type="button"
                            onClick={() => setSel(sel === i ? -1 : i)}
                            className={`flex w-full items-center justify-between gap-2 rounded-lg border px-3 py-2 text-left text-[11px] transition-colors ${
                              sel === i
                                ? "border-accent bg-paper-3 text-ink"
                                : "border-rule bg-paper-3/60 text-ink-2 hover:border-rule-2"
                            }`}
                          >
                            <span className="measured min-w-0 flex-1 truncate">
                              {c.command || c.tool_name}
                            </span>
                            <span className="shrink-0 text-[10px] text-muted">
                              {sel === i ? "Hide" : "Output"}
                            </span>
                          </button>
                        ))}
                      </div>
                      {sel >= 0 && inspects[sel] && (
                        <div className="seam-well measured max-h-48 overflow-y-auto whitespace-pre-wrap break-words rounded-lg border border-rule p-3 text-[11px] text-ink-2">
                          <div className="mb-1.5 flex items-center justify-between gap-2">
                            <span className="font-medium text-accent">
                              {inspects[sel].reason || "Output"}
                            </span>
                            <button
                              type="button"
                              className="inline-flex shrink-0 items-center gap-1 text-[10px] uppercase tracking-[0.04em] text-muted hover:text-ink"
                              onClick={() => copyText(inspects[sel].command || inspects[sel].tool_name)}
                            >
                              {copiedCmd === (inspects[sel].command || inspects[sel].tool_name) ? (
                                <><Check className="h-3 w-3 text-status-ok" aria-hidden="true" /> Copied</>
                              ) : (
                                <><Copy className="h-3 w-3" aria-hidden="true" /> Copy</>
                              )}
                            </button>
                          </div>
                          {inspects[sel].output_preview}
                        </div>
                      )}
                    </>
                  )}
                </div>
              )}

              {tab === "actions" && (
                <div className="divide-y divide-rule">
                  {!actions.length ? (
                    <div className="py-4 text-center text-xs text-muted">No remediation actions proposed.</div>
                  ) : (
                    actions.map((a, i) => {
                      const t = a.executed
                        ? "ok"
                        : a.execution_status === "failed" || a.execution_status === "blocked_by_policy"
                          ? "crit"
                          : "warn";
                      return (
                        <div key={i} className="py-2.5 first:pt-0 last:pb-0">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <span className="measured min-w-0 break-all text-[11px] text-ink">
                              {a.kubectl_command || a.action}
                            </span>
                            <div className="flex shrink-0 items-center gap-1.5">
                              {a.action_class && <Tag t={tagTone(a.action_class)}>{a.action_class}</Tag>}
                              <Tag t={t}>
                                {a.executed ? "Executed" : String(a.execution_status || "Pending")}
                              </Tag>
                            </div>
                          </div>
                          {(a.execution_message || a.reason) && (
                            <div className="mt-1 break-words text-[11px] text-ink-2">
                              {a.execution_message || a.reason}
                            </div>
                          )}
                          {a.undo && (
                            <div className="measured mt-1 break-all text-[11px] text-muted">
                              undo: {a.undo}
                            </div>
                          )}
                        </div>
                      );
                    })
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </Panel>
  );
}
