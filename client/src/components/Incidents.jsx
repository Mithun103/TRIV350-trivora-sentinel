import { useMemo, useState } from "react";
import { ChevronDown, ChevronRight, Send, BookPlus, CheckCircle2, RotateCcw, Trash2 } from "lucide-react";
import { Panel, Tag, Button, Field } from "./ui";
import { tagTone, formatTimeAgo } from "../lib/utils";

const FILTERS = [
  { id: "all", label: "All" },
  { id: "escalated", label: "Escalated" },
  { id: "open", label: "Open" },
  { id: "resolved", label: "Resolved" },
];

const OPEN_SET = new Set(["pending", "assigned", "mitigated", "escalated"]);
const RESOLVED_SET = new Set(["resolved", "escalated_resolved"]);

export default function Incidents({ data, onEscalate, onAuthorRunbook, onUpdateOutcome, onDelete }) {
  const [filter, setFilter] = useState("all");
  const [query, setQuery] = useState("");
  const [expandedId, setExpandedId] = useState("");
  const [busyId, setBusyId] = useState("");
  const [rowErr, setRowErr] = useState("");

  const items = useMemo(() => data.items || [], [data.items]);

  const counts = useMemo(() => {
    let escalated = 0;
    let aiResolved = 0;
    let humanResolved = 0;
    for (const it of items) {
      const oc = String(it.outcome || "pending").toLowerCase();
      if (oc === "escalated" || it.resolved_by === "escalated") escalated++;
      if (oc === "resolved" || it.resolved_by === "ai") aiResolved++;
      if (oc === "escalated_resolved" || it.resolved_by === "human") humanResolved++;
    }
    return { total: items.length, escalated, aiResolved, humanResolved };
  }, [items]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return items.filter((it) => {
      const oc = String(it.outcome || "pending").toLowerCase();
      if (filter === "escalated" && oc !== "escalated" && it.resolved_by !== "escalated") return false;
      if (filter === "open" && !OPEN_SET.has(oc)) return false;
      if (filter === "resolved" && !RESOLVED_SET.has(oc)) return false;
      if (!q) return true;
      const hay = `${it.incident_id || ""} ${it.pod || ""} ${it.deployment || ""} ${it.root_cause || ""} ${it.predicted_branch || ""}`.toLowerCase();
      return hay.includes(q);
    });
  }, [items, filter, query]);

  const hasCrit = items.some((it) => tagTone(it.outcome) === "crit");
  const hasWarn = items.some((it) => tagTone(it.outcome) === "warn");
  const panelStatus = hasCrit ? "crit" : hasWarn ? "warn" : "idle";

  const handleEscalate = async (incId) => {
    if (!onEscalate) return;
    setBusyId(incId);
    setRowErr("");
    try {
      await onEscalate(incId, "", "Escalated to Slack from Sentinel dashboard");
    } catch (e) {
      setRowErr(e.message);
    } finally {
      setBusyId("");
    }
  };

  const handleOutcome = async (incId, outcome) => {
    if (!onUpdateOutcome) return;
    setBusyId(incId);
    setRowErr("");
    try {
      await onUpdateOutcome(incId, outcome, `Marked ${outcome} from dashboard`);
    } catch (e) {
      setRowErr(e.message);
    } finally {
      setBusyId("");
    }
  };

  const handleDelete = async (incId) => {
    if (!onDelete) return;
    setBusyId(incId);
    setRowErr("");
    try {
      await onDelete(incId);
    } catch (e) {
      setRowErr(e.message);
    } finally {
      setBusyId("");
    }
  };

  return (
    <Panel
      title="Incident ledger"
      status={panelStatus}
      right={
        <div className="flex flex-wrap items-center gap-3 text-[11px]">
          <span className="measured text-muted">
            {counts.escalated} escalated · {counts.aiResolved} AI · {counts.humanResolved} human
          </span>
          <Tag t={data.backend === "mongodb" ? "ok" : "info"}>
            {data.backend || "memory"}
          </Tag>
        </div>
      }
    >
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Filter incidents by outcome">
          {FILTERS.map((f) => (
            <Button
              key={f.id}
              variant={filter === f.id ? "primary" : "secondary"}
              size="sm"
              onClick={() => setFilter(f.id)}
            >
              {f.label}
            </Button>
          ))}
        </div>
        <Field
          aria-label="Search incidents"
          className="min-h-[32px] w-full sm:w-56"
          placeholder="Search id, workload, cause..."
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
      </div>

      {rowErr && (
        <div className="mb-3 border border-status-crit/40 bg-paper-2 px-3 py-2 text-xs text-status-crit">
          {rowErr}
        </div>
      )}

      {!filtered.length ? (
        <div className="border-t border-rule py-12 text-center text-xs text-muted">
          {items.length ? "No incidents match this filter." : "No recorded incidents yet."}
        </div>
      ) : (
        <div className="border-t border-rule">
          {/* Aligned column header */}
          <div className="hidden grid-cols-12 items-center gap-3 border-b border-rule px-2 py-2.5 text-[11px] font-medium uppercase tracking-[0.04em] text-muted sm:grid">
            <div className="col-span-3">Incident</div>
            <div className="col-span-2">Workload</div>
            <div className="col-span-4">Root cause</div>
            <div className="col-span-2">Outcome</div>
            <div className="col-span-1 text-right">Age</div>
          </div>

          <div className="divide-y divide-rule">
            {filtered.map((it, idx) => {
              const id = it.incident_id || `row-${idx}`;
              const isOpen = expandedId === id;
              const oc = String(it.outcome || "pending").toLowerCase();
              const isHumanResolved = oc === "escalated_resolved" || it.resolved_by === "human";
              const canManualResolve = oc !== "resolved" && !isHumanResolved;
              const isActive = OPEN_SET.has(oc) || oc === "recurred" || oc === "failed";
              const actions = it.recommended_actions || [];

              return (
                <div key={id} className="transition-colors duration-[var(--dur-micro)]">
                  <button
                    type="button"
                    aria-expanded={isOpen}
                    onClick={() => setExpandedId(isOpen ? "" : id)}
                    className="grid w-full items-center gap-3 px-2 py-3.5 text-left hover:bg-paper-2/70 sm:grid-cols-12"
                  >
                    <div className="flex min-w-0 items-center gap-2 sm:col-span-3">
                      {isOpen ? (
                        <ChevronDown className="h-3.5 w-3.5 shrink-0 text-accent" aria-hidden="true" />
                      ) : (
                        <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted" aria-hidden="true" />
                      )}
                      <span className="measured truncate text-[13px] font-medium text-ink">
                        {it.incident_id || "—"}
                      </span>
                    </div>

                    <div className="min-w-0 sm:col-span-2">
                      <div className="measured truncate text-[13px] text-cool">
                        {it.deployment || it.pod || it.namespace || "—"}
                      </div>
                    </div>

                    <div className="min-w-0 text-[13px] text-ink-2 sm:col-span-4">
                      <div className="truncate">{it.root_cause || "Pending diagnosis"}</div>
                    </div>

                    <div className="sm:col-span-2">
                      <Tag t={tagTone(oc)}>{oc}</Tag>
                    </div>

                    <div className="measured text-xs text-muted sm:col-span-1 sm:text-right">
                      {formatTimeAgo(it.updated_at || it.created_at)}
                    </div>
                  </button>

                  {isOpen && (
                    <div className="seam-well rounded-b-lg border-t border-rule px-5 py-4 text-[13px]">
                      <div className="grid gap-4 border-b border-rule pb-3.5 sm:grid-cols-4">
                        <div className="min-w-0">
                          <div className="text-[10px] uppercase tracking-[0.04em] text-muted">Target pod</div>
                          <div className="measured mt-1 truncate text-ink">{it.pod || "—"}</div>
                        </div>
                        <div className="min-w-0">
                          <div className="text-[10px] uppercase tracking-[0.04em] text-muted">Runbook & loops</div>
                          <div className="measured mt-1 truncate text-ink-2">
                            {it.runbook_used || "none"} · {it.iterations_used || 1} iter(s)
                          </div>
                        </div>
                        <div className="min-w-0">
                          <div className="text-[10px] uppercase tracking-[0.04em] text-muted">Resolved by</div>
                          <div className="measured mt-1 truncate text-ink-2">
                            {it.resolved_by || "open"}
                          </div>
                        </div>
                        <div className="min-w-0">
                          <div className="text-[10px] uppercase tracking-[0.04em] text-muted">Branch</div>
                          <div className="measured mt-1 truncate text-cool">
                            {it.predicted_branch || "incident"}
                          </div>
                        </div>
                      </div>

                      <div className="mt-3.5 max-w-[72ch] space-y-2.5 leading-relaxed">
                        <div>
                          <div className="text-[10px] uppercase tracking-[0.04em] text-muted">Root cause</div>
                          <div className="mt-0.5 break-words text-ink">{it.root_cause || "—"}</div>
                        </div>
                        {it.diagnosis && it.diagnosis !== it.root_cause && (
                          <div>
                            <div className="text-[10px] uppercase tracking-[0.04em] text-muted">Diagnosis</div>
                            <div className="mt-0.5 break-words text-ink-2">{it.diagnosis}</div>
                          </div>
                        )}
                        {actions.length > 0 && (
                          <div className="pt-1">
                            <div className="mb-1.5 text-[10px] uppercase tracking-[0.04em] text-muted">
                              Actions executed
                            </div>
                            <div className="flex flex-wrap gap-1.5">
                              {actions.map((a, ai) => (
                                <Tag key={ai} t={a.executed ? "ok" : "warn"}>
                                  {a.kubectl_command || a.action} ({a.execution_status || "planned"})
                                </Tag>
                              ))}
                            </div>
                          </div>
                        )}
                      </div>

                      {it.incident_id && (
                        <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-rule pt-3.5">
                          <div className="flex flex-wrap items-center gap-2">
                            {onEscalate && (
                              <Button
                                variant="secondary"
                                size="sm"
                                loading={busyId === id}
                                onClick={() => handleEscalate(id)}
                              >
                                <Send className="h-3.5 w-3.5" aria-hidden="true" />
                                <span>Escalate to Slack</span>
                              </Button>
                            )}
                            {onAuthorRunbook && (
                              <Button
                                variant="secondary"
                                size="sm"
                                onClick={() => onAuthorRunbook(id)}
                              >
                                <BookPlus className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
                                <span>Author Runbook</span>
                              </Button>
                            )}
                            {onDelete && (
                              <Button
                                variant="ghost"
                                size="sm"
                                loading={busyId === id}
                                onClick={() => handleDelete(id)}
                              >
                                <Trash2 className="h-3.5 w-3.5 text-status-crit" aria-hidden="true" />
                                <span>Remove</span>
                              </Button>
                            )}
                          </div>

                          {onUpdateOutcome && (canManualResolve || isActive) && (
                            <div className="flex flex-wrap items-center gap-2">
                              {canManualResolve && (
                                <Button
                                  variant="primary"
                                  size="sm"
                                  loading={busyId === id}
                                  onClick={() => handleOutcome(id, "escalated_resolved")}
                                >
                                  <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                                  <span>Mark resolved</span>
                                </Button>
                              )}
                              {isActive && (
                                <Button
                                  variant="secondary"
                                  size="sm"
                                  loading={busyId === id}
                                  onClick={() => handleOutcome(id, "recurred")}
                                >
                                  <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                                  <span>Recurred</span>
                                </Button>
                              )}
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}
    </Panel>
  );
}
