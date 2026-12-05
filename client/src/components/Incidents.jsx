import { useMemo, useState } from "react";
import { ChevronDown, ChevronRight, Send, BookPlus, CheckCircle2, RotateCcw, X, Sparkles, UploadCloud } from "lucide-react";
import { Panel, Tag, Button, Field, SelectField } from "./ui";
import { tagTone, formatTimeAgo } from "../lib/utils";

const FILTERS = [
  { id: "all", label: "All" },
  { id: "escalated", label: "Escalated" },
  { id: "open", label: "Open" },
  { id: "resolved", label: "Resolved" },
  { id: "mitigated", label: "Mitigated" },
];

const OPEN_SET = new Set(["pending", "assigned", "mitigated", "escalated"]);
const RESOLVED_SET = new Set(["resolved", "escalated_resolved"]);

export default function Incidents({
  data,
  onEscalate,
  onSaveRunbook,
  onDraftAdaption,
  onSyncAdaption,
  onUpdateOutcome,
}) {
  const [filter, setFilter] = useState("all");
  const [query, setQuery] = useState("");
  const [expandedId, setExpandedId] = useState("");
  const [channelById, setChannelById] = useState({});
  const [rbFormById, setRbFormById] = useState({});
  const [busyId, setBusyId] = useState("");
  const [rowErr, setRowErr] = useState("");
  const [savedNotice, setSavedNotice] = useState("");
  const [showNewRb, setShowNewRb] = useState(false);
  const [newRbIncId, setNewRbIncId] = useState("");
  const [newRbForm, setNewRbForm] = useState({
    title: "",
    keywords: "",
    content: "## Symptom\n- \n\n## Remediation Steps\n1. \n\n## Verify\n- ",
    markResolved: true,
  });

  const items = useMemo(() => data.items || [], [data.items]);

  const selectIncidentForRunbook = (incId) => {
    setNewRbIncId(incId);
    const found = items.find((it) => it.incident_id === incId);
    if (!found) return;
    setNewRbForm({
      title: found.root_cause
        ? String(found.root_cause).slice(0, 72)
        : `${found.deployment || found.pod || "Service"} recovery`,
      keywords: [found.deployment, found.predicted_branch, ...(found.rules || [])].filter(Boolean).join(", "),
      content: `## Symptom\n- ${found.diagnosis || found.root_cause || "Escalated incident"}\n\n## Remediation Steps\n1. Inspect live logs and runtime config.\n2. Apply the verified fix command.\n\n## Verify\n- Confirm pod Ready=True and error rate returns below 1%.`,
      markResolved: true,
    });
  };

  const handleCreateStandaloneRunbook = async () => {
    if (!onSaveRunbook) return;
    if (!newRbForm.title.trim() || !newRbForm.content.trim()) {
      setRowErr("Runbook title and steps are required.");
      return;
    }
    const found = items.find((it) => it.incident_id === newRbIncId);
    setBusyId("__new_rb__");
    setRowErr("");
    setSavedNotice("");
    try {
      const res = await onSaveRunbook({
        incident_id: newRbIncId || "",
        title: newRbForm.title.trim(),
        triggers: found?.rules || [],
        keywords: newRbForm.keywords.split(",").map((s) => s.trim()).filter(Boolean),
        content: newRbForm.content.trim(),
        mark_resolved: Boolean(newRbIncId && newRbForm.markResolved),
      });
      setSavedNotice(`Saved ${res.filename} (${res.runbook_id}) into data/runbooks/`);
      setShowNewRb(false);
      setNewRbIncId("");
    } catch (e) {
      setRowErr(e.message);
    } finally {
      setBusyId("");
    }
  };

  const handleDraftAdaption = async () => {
    if (!onDraftAdaption || !newRbIncId) return;
    setBusyId("__adaption_draft__");
    setRowErr("");
    setSavedNotice("");
    try {
      const d = await onDraftAdaption(newRbIncId);
      setNewRbForm((p) => ({
        ...p,
        title: d.title || p.title,
        keywords: Array.isArray(d.keywords) ? d.keywords.join(", ") : p.keywords,
        content: d.content || p.content,
      }));
      setSavedNotice(`Drafted runbook via Adaption (${d.model})`);
    } catch (e) {
      setRowErr(e.message);
    } finally {
      setBusyId("");
    }
  };

  const handleSyncAdaption = async () => {
    if (!onSyncAdaption) return;
    setBusyId("__adaption_sync__");
    setRowErr("");
    setSavedNotice("");
    try {
      const d = await onSyncAdaption();
      setSavedNotice(`Synced ${d.rows} incidents to Adaption Adaptive Data (dataset ${d.dataset_id})`);
    } catch (e) {
      setRowErr(e.message);
    } finally {
      setBusyId("");
    }
  };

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
      if (filter === "mitigated" && oc !== "mitigated") return false;
      if (!q) return true;
      const hay = `${it.incident_id || ""} ${it.pod || ""} ${it.deployment || ""} ${it.root_cause || ""} ${it.predicted_branch || ""} ${it.assigned_to || ""}`.toLowerCase();
      return hay.includes(q);
    });
  }, [items, filter, query]);

  const hasCrit = items.some((it) => tagTone(it.outcome) === "crit");
  const hasWarn = items.some((it) => tagTone(it.outcome) === "warn");
  const panelStatus = hasCrit ? "crit" : hasWarn ? "warn" : "idle";

  const handleEscalate = async (incId) => {
    if (!onEscalate) return;
    const ch = String(channelById[incId] || "").trim();
    setBusyId(incId);
    setRowErr("");
    setSavedNotice("");
    try {
      await onEscalate(incId, ch, "Escalated to Slack from Sentinel dashboard");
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
    setSavedNotice("");
    try {
      await onUpdateOutcome(incId, outcome, `Marked ${outcome} from dashboard`);
    } catch (e) {
      setRowErr(e.message);
    } finally {
      setBusyId("");
    }
  };

  const getRbDraft = (it, id) =>
    rbFormById[id] || {
      title: it.root_cause ? String(it.root_cause).slice(0, 72) : `${it.deployment || it.pod || "Service"} recovery`,
      keywords: [it.deployment, it.predicted_branch, ...(it.rules || [])].filter(Boolean).join(", "),
      content: `## Symptom\n- ${it.diagnosis || it.root_cause || "Escalated incident"}\n\n## Remediation Steps\n1. Inspect live logs and runtime config.\n2. Apply the verified fix command.\n\n## Verify\n- Confirm pod Ready=True and error rate returns below 1%.`,
      markResolved: true,
    };

  const handleSaveRunbook = async (it, id) => {
    if (!onSaveRunbook) return;
    const draft = getRbDraft(it, id);
    if (!draft.title.trim() || !draft.content.trim()) {
      setRowErr("Runbook title and steps are required.");
      return;
    }
    setBusyId(id);
    setRowErr("");
    setSavedNotice("");
    try {
      const res = await onSaveRunbook({
        incident_id: it.incident_id || "",
        title: draft.title.trim(),
        triggers: it.rules || [],
        keywords: draft.keywords.split(",").map((s) => s.trim()).filter(Boolean),
        content: draft.content.trim(),
        mark_resolved: Boolean(draft.markResolved),
      });
      setSavedNotice(`Saved ${res.filename} (${res.runbook_id}) into data/runbooks/`);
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
          {onSyncAdaption && items.length > 0 && (
            <Button
              variant="secondary"
              size="sm"
              loading={busyId === "__adaption_sync__"}
              onClick={handleSyncAdaption}
              title="Export incident history to Adaption Adaptive Data"
            >
              <UploadCloud className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Sync Adaption</span>
            </Button>
          )}
          {onSaveRunbook && (
            <Button
              variant={showNewRb ? "primary" : "secondary"}
              size="sm"
              onClick={() => setShowNewRb((v) => !v)}
            >
              <BookPlus className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Add Runbook</span>
            </Button>
          )}
        </div>
      }
    >
      {showNewRb && onSaveRunbook && (
        <div className="seam-well mb-5 border border-accent/40 p-4 text-xs">
          <div className="mb-3 flex items-center justify-between gap-2 border-b border-rule pb-2.5">
            <div className="flex items-center gap-2 font-medium text-accent">
              <BookPlus className="h-3.5 w-3.5" aria-hidden="true" />
              <span>New Runbook (.md)</span>
            </div>
            <button
              type="button"
              aria-label="Close add runbook form"
              onClick={() => setShowNewRb(false)}
              className="text-muted hover:text-ink"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>

          <div className="grid gap-2.5 sm:grid-cols-3">
            <SelectField
              aria-label="Link incident"
              value={newRbIncId}
              onChange={(e) => selectIncidentForRunbook(e.target.value)}
            >
              <option value="">Custom (no linked incident)</option>
              {items.map((it) => (
                <option key={it.incident_id} value={it.incident_id}>
                  {it.incident_id} · {it.deployment || it.pod || "service"} ({it.outcome})
                </option>
              ))}
            </SelectField>
            <Field
              aria-label="Runbook title"
              placeholder="Runbook title"
              value={newRbForm.title}
              onChange={(e) => setNewRbForm((p) => ({ ...p, title: e.target.value }))}
            />
            <Field
              aria-label="Keywords comma-separated"
              placeholder="Keywords (comma-separated)"
              value={newRbForm.keywords}
              onChange={(e) => setNewRbForm((p) => ({ ...p, keywords: e.target.value }))}
            />
          </div>

          <textarea
            aria-label="Runbook markdown content"
            rows={5}
            value={newRbForm.content}
            onChange={(e) => setNewRbForm((p) => ({ ...p, content: e.target.value }))}
            className="mt-2.5 w-full rounded-[var(--radius-field)] border border-rule-2 bg-paper-2 p-2.5 font-body text-xs text-ink placeholder:text-muted focus:border-accent"
          />

          <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
            {newRbIncId ? (
              <label className="inline-flex cursor-pointer items-center gap-2 text-[11px] text-ink-2">
                <input
                  type="checkbox"
                  checked={Boolean(newRbForm.markResolved)}
                  onChange={(e) => setNewRbForm((p) => ({ ...p, markResolved: e.target.checked }))}
                  className="h-3.5 w-3.5 accent-[var(--color-accent)]"
                />
                <span>Mark {newRbIncId} resolved after saving</span>
              </label>
            ) : (
              <span className="text-[11px] text-muted">Saved to data/runbooks/ as RB-XXX.md</span>
            )}
            <div className="flex flex-wrap items-center gap-2">
              {onDraftAdaption && newRbIncId && (
                <Button
                  variant="secondary"
                  size="sm"
                  loading={busyId === "__adaption_draft__"}
                  onClick={handleDraftAdaption}
                  title="Generate structured Markdown steps via Adaption Responses API"
                >
                  <Sparkles className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
                  <span>Draft with Adaption</span>
                </Button>
              )}
              <Button
                variant="primary"
                size="sm"
                loading={busyId === "__new_rb__"}
                onClick={handleCreateStandaloneRunbook}
              >
                <BookPlus className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Save Runbook .md</span>
              </Button>
            </div>
          </div>
        </div>
      )}
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3 border-b border-rule pb-3">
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
          placeholder="Search id, pod, cause..."
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
      </div>

      {rowErr && (
        <div className="mb-3 border border-status-crit/40 bg-status-crit-soft px-3 py-2 text-xs text-status-crit">
          {rowErr}
        </div>
      )}

      {savedNotice && (
        <div className="mb-3 border border-status-ok/40 bg-status-ok-soft px-3 py-2 text-xs text-status-ok">
          {savedNotice}
        </div>
      )}

      {!filtered.length ? (
        <div className="py-10 text-center text-xs text-muted">
          {items.length ? "No incidents match this filter." : "No recorded incidents yet."}
        </div>
      ) : (
        <div className="divide-y divide-rule">
          {filtered.map((it, idx) => {
            const id = it.incident_id || `row-${idx}`;
            const isOpen = expandedId === id;
            const oc = String(it.outcome || "pending").toLowerCase();
            const isActive = OPEN_SET.has(oc) || oc === "recurred" || oc === "failed";
            const isEscalated = oc === "escalated" || it.resolved_by === "escalated" || oc === "failed" || oc === "pending";
            const actions = it.recommended_actions || [];
            const draft = getRbDraft(it, id);

            return (
              <div key={id} className="transition-colors duration-[var(--dur-micro)]">
                <button
                  type="button"
                  aria-expanded={isOpen}
                  onClick={() => setExpandedId(isOpen ? "" : id)}
                  className="grid w-full items-center gap-3 py-3 px-2 text-left hover:bg-paper-3/70 sm:grid-cols-12"
                >
                  <div className="flex min-w-0 items-center gap-2 sm:col-span-3">
                    {isOpen ? (
                      <ChevronDown className="h-3.5 w-3.5 shrink-0 text-accent" aria-hidden="true" />
                    ) : (
                      <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted" aria-hidden="true" />
                    )}
                    <span className="measured truncate text-xs font-medium text-ink">
                      {it.incident_id || "—"}
                    </span>
                  </div>

                  <div className="min-w-0 sm:col-span-3">
                    <div className="measured truncate text-xs text-cool">
                      {it.deployment || it.pod || it.namespace || "—"}
                    </div>
                    <div className="truncate text-[11px] text-muted">
                      {it.predicted_branch || "incident"}
                      {it.assigned_to ? ` · ${it.assigned_to}` : ""}
                    </div>
                  </div>

                  <div className="min-w-0 text-xs text-ink-2 sm:col-span-4">
                    <div className="truncate">{it.root_cause || "Pending diagnosis"}</div>
                  </div>

                  <div className="flex items-center justify-between gap-2 sm:col-span-2 sm:justify-end">
                    <Tag t={tagTone(oc)}>{oc}</Tag>
                    <span className="measured text-[11px] text-muted">
                      {formatTimeAgo(it.updated_at || it.created_at)}
                    </span>
                  </div>
                </button>

                {isOpen && (
                  <div className="seam-well border-t border-rule px-4 py-4 text-xs">
                    <div className="grid gap-3 border-b border-rule pb-3 sm:grid-cols-4">
                      <div>
                        <div className="text-[10px] uppercase tracking-[0.04em] text-muted">Target pod</div>
                        <div className="measured mt-0.5 text-ink">{it.pod || "—"}</div>
                      </div>
                      <div>
                        <div className="text-[10px] uppercase tracking-[0.04em] text-muted">Runbook & iters</div>
                        <div className="measured mt-0.5 text-ink-2">
                          {it.runbook_used || "none"} · {it.iterations_used || 1} iter(s)
                        </div>
                      </div>
                      <div>
                        <div className="text-[10px] uppercase tracking-[0.04em] text-muted">Resolution</div>
                        <div className="measured mt-0.5 text-ink-2">
                          {it.resolved_by ? `${it.resolved_by} (${formatTimeAgo(it.resolved_at || it.updated_at)})` : "Open"}
                        </div>
                      </div>
                      <div>
                        <div className="text-[10px] uppercase tracking-[0.04em] text-muted">Slack channel</div>
                        <div className="measured mt-0.5 text-cool">{it.assigned_to || "#incidents"}</div>
                      </div>
                    </div>

                    <div className="mt-3 space-y-2">
                      <div>
                        <span className="text-[10px] uppercase tracking-[0.04em] text-muted">Root cause: </span>
                        <span className="text-ink">{it.root_cause || "—"}</span>
                      </div>
                      {it.diagnosis && (
                        <div>
                          <span className="text-[10px] uppercase tracking-[0.04em] text-muted">Diagnosis: </span>
                          <span className="text-ink-2">{it.diagnosis}</span>
                        </div>
                      )}
                      {actions.length > 0 && (
                        <div className="flex flex-wrap gap-1.5 pt-1">
                          {actions.map((a, ai) => (
                            <Tag key={ai} t={a.executed ? "ok" : "warn"}>
                              {a.action || a.kubectl_command} ({a.execution_status || "planned"})
                            </Tag>
                          ))}
                        </div>
                      )}
                    </div>

                    {it.incident_id && (onEscalate || onUpdateOutcome) && (
                      <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-rule pt-3">
                        {onEscalate && (
                          <div className="flex flex-wrap items-center gap-2">
                              <Field
                              aria-label="Slack channel"
                              className="min-h-[32px] w-44"
                              placeholder="Webhook channel (opt)"
                              value={channelById[id] ?? it.assigned_to ?? ""}
                              onChange={(e) => setChannelById((prev) => ({ ...prev, [id]: e.target.value }))}
                            />
                            <Button
                              variant="secondary"
                              size="sm"
                              loading={busyId === id}
                              onClick={() => handleEscalate(id)}
                            >
                              <Send className="h-3.5 w-3.5" aria-hidden="true" />
                              <span>Escalate to Slack</span>
                            </Button>
                          </div>
                        )}

                        {onUpdateOutcome && isActive && (
                          <div className="flex flex-wrap items-center gap-2">
                            <Button
                              variant="primary"
                              size="sm"
                              loading={busyId === id}
                              onClick={() => handleOutcome(id, "escalated_resolved")}
                            >
                              <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                              <span>Mark resolved</span>
                            </Button>
                            <Button
                              variant="secondary"
                              size="sm"
                              loading={busyId === id}
                              onClick={() => handleOutcome(id, "recurred")}
                            >
                              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                              <span>Recurred</span>
                            </Button>
                          </div>
                        )}
                      </div>
                    )}

                    {isEscalated && onSaveRunbook && (
                      <div className="mt-4 border-t border-rule pt-4">
                        <div className="mb-2.5 flex items-center gap-2 text-xs font-medium text-accent">
                          <BookPlus className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>Capture Runbook (.md) for Future Incidents</span>
                        </div>
                        <div className="grid gap-2.5 sm:grid-cols-2">
                          <Field
                            aria-label="Runbook title"
                            placeholder="Runbook title"
                            value={draft.title}
                            onChange={(e) =>
                              setRbFormById((prev) => ({ ...prev, [id]: { ...draft, title: e.target.value } }))
                            }
                          />
                          <Field
                            aria-label="Keywords comma-separated"
                            placeholder="Keywords (comma-separated)"
                            value={draft.keywords}
                            onChange={(e) =>
                              setRbFormById((prev) => ({ ...prev, [id]: { ...draft, keywords: e.target.value } }))
                            }
                          />
                        </div>
                        <textarea
                          aria-label="Runbook markdown steps"
                          rows={4}
                          value={draft.content}
                          onChange={(e) =>
                            setRbFormById((prev) => ({ ...prev, [id]: { ...draft, content: e.target.value } }))
                          }
                          className="mt-2.5 w-full rounded-[var(--radius-field)] border border-rule-2 bg-paper-2 p-2.5 font-body text-xs text-ink placeholder:text-muted focus:border-accent"
                        />
                        <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2">
                          <label className="inline-flex cursor-pointer items-center gap-2 text-[11px] text-ink-2">
                            <input
                              type="checkbox"
                              checked={Boolean(draft.markResolved)}
                              onChange={(e) =>
                                setRbFormById((prev) => ({
                                  ...prev,
                                  [id]: { ...draft, markResolved: e.target.checked },
                                }))
                              }
                              className="h-3.5 w-3.5 accent-[var(--color-accent)]"
                            />
                            <span>Mark incident resolved after saving runbook</span>
                          </label>
                          <Button
                            variant="primary"
                            size="sm"
                            loading={busyId === id}
                            onClick={() => handleSaveRunbook(it, id)}
                          >
                            <BookPlus className="h-3.5 w-3.5" aria-hidden="true" />
                            <span>Save Runbook .md</span>
                          </Button>
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </Panel>
  );
}
