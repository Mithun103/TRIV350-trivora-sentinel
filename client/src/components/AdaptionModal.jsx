import { useEffect, useMemo, useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { AlertTriangle, ArrowUpRight, RefreshCw, X } from "lucide-react";
import { AdaptionLogo } from "./Brand";
import { Button, Field, Tag } from "./ui";
import { formatTimeAgo, tagTone } from "../lib/utils";

const EASE = [0.16, 1, 0.3, 1];

function formatIncidentData(inc) {
  if (!inc) return "";
  const id = inc.incident_id || "incident";
  const ns = inc.namespace || "default";
  const target = inc.deployment || inc.pod || "unknown";
  const branch = inc.predicted_branch || "incident";
  const rules = (inc.rules || []).join(", ") || "none";
  const rb = inc.runbook_used || "none";
  const oc = inc.outcome || "escalated";
  const rbBy = inc.resolved_by || "escalated";
  const rc = inc.root_cause || "Pending root-cause investigation";
  const diag = inc.diagnosis || rc;

  const actions = [];
  for (const [idx, act] of (inc.recommended_actions || []).entries()) {
    if (act && typeof act === "object") {
      const cmd = act.kubectl_command || act.action || "action";
      const st = act.execution_status || (act.executed ? "executed" : "planned");
      actions.push(`${idx + 1}. \`${cmd}\` (${st})`);
    }
  }
  if (!actions.length && inc.action_taken) {
    actions.push(`1. \`${inc.action_taken}\``);
  }
  if (!actions.length) {
    actions.push("1. Escalated for manual operator remediation.");
  }

  return (
    `# Incident ${id}: ${target}\n\n` +
    `- **Namespace**: \`${ns}\`\n` +
    `- **Branch**: \`${branch}\`\n` +
    `- **Triggers**: \`${rules}\`\n` +
    `- **Runbook**: \`${rb}\`\n` +
    `- **Outcome**: \`${oc}\` (\`resolved_by=${rbBy}\`)\n\n` +
    `## Root Cause & Symptoms\n${rc}\n\n` +
    `## Diagnosis\n${diag}\n\n` +
    `## Remediation Trajectory\n${actions.join("\n")}\n`
  );
}

export default function AdaptionModal({
  open,
  onClose,
  incidents = [],
  onFetchAllIncidents,
  onIngestIncident,
}) {
  const [items, setItems] = useState(incidents);
  const firstItem = incidents[0] || null;
  const [selectedId, setSelectedId] = useState(firstItem?.incident_id || "");
  const [convertedData, setConvertedData] = useState(formatIncidentData(firstItem));
  const [query, setQuery] = useState("");
  const [loadingList, setLoadingList] = useState(Boolean(open && onFetchAllIncidents));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [statusMsg, setStatusMsg] = useState("");

  useEffect(() => {
    if (!open || !onFetchAllIncidents) return;
    let cancelled = false;
    onFetchAllIncidents(200)
      .then((fresh) => {
        if (cancelled) return;
        setItems(fresh);
        if (fresh.length > 0 && !selectedId) {
          setSelectedId(fresh[0].incident_id);
          setConvertedData(formatIncidentData(fresh[0]));
        }
      })
      .catch((e) => {
        if (!cancelled) setError(e.message);
      })
      .finally(() => {
        if (!cancelled) setLoadingList(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, onFetchAllIncidents]); // eslint-disable-line react-hooks/exhaustive-deps

  const reloadIncidents = async () => {
    if (!onFetchAllIncidents) return;
    setLoadingList(true);
    setError("");
    try {
      const fresh = await onFetchAllIncidents(200);
      setItems(fresh);
      if (fresh.length > 0 && !fresh.some((it) => it.incident_id === selectedId)) {
        setSelectedId(fresh[0].incident_id);
        setConvertedData(formatIncidentData(fresh[0]));
      }
    } catch (e) {
      setError(e.message);
    } finally {
      setLoadingList(false);
    }
  };

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return items;
    return items.filter((it) =>
      `${it.incident_id} ${it.deployment} ${it.pod} ${it.outcome} ${it.resolved_by} ${it.root_cause}`
        .toLowerCase()
        .includes(q)
    );
  }, [items, query]);

  const selected = useMemo(
    () => items.find((it) => it.incident_id === selectedId) || filtered[0] || null,
    [items, filtered, selectedId]
  );

  const selectIncident = (inc) => {
    setSelectedId(inc.incident_id);
    setConvertedData(formatIncidentData(inc));
    setStatusMsg("");
    setError("");
  };

  const handleIngest = async () => {
    if (!onIngestIncident || !selected?.incident_id) return;
    setBusy(true);
    setError("");
    setStatusMsg("");
    try {
      const res = await onIngestIncident(selected.incident_id, convertedData);
      const ds = res.dataset_id ? String(res.dataset_id).slice(0, 8) : "uploaded";
      setStatusMsg(
        `Converted & ingested ${res.incident_id} (${res.rows} record) into Adaptive Data (${ds})`
      );
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.16, ease: EASE }}
          className="fixed inset-0 z-[var(--z-modal)] flex items-center justify-center bg-black/75 p-4 backdrop-blur-[2px]"
          onClick={onClose}
        >
          <motion.div
            initial={{ opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: 8 }}
            transition={{ duration: 0.18, ease: EASE }}
            role="dialog"
            aria-modal="true"
            aria-label="Adaption Adaptive Data Incident Ingest"
            onClick={(e) => e.stopPropagation()}
            className="relative w-full max-w-5xl overflow-hidden rounded-xl border border-rule-2 bg-gradient-to-b from-[#14141a] to-paper-3 shadow-[0_28px_70px_-15px_rgba(0,0,0,0.95),inset_0_1px_0_rgba(255,255,255,0.06)]"
          >
            <div className="flex items-center justify-between gap-3 border-b border-rule px-6 py-4">
              <div className="flex items-center gap-3">
                <div className="grid h-9 w-9 shrink-0 place-items-center rounded-lg border border-rule-2 bg-paper-2">
                  <AdaptionLogo className="h-5 w-5 text-cool" />
                </div>
                <div>
                  <div className="flex items-center gap-2">
                    <h2 className="text-[15px] font-semibold tracking-tight text-ink">
                      Adaption Labs · Adaptive Data Ingest
                    </h2>
                    <Tag t="info">{items.length} incidents</Tag>
                  </div>
                  <p className="mt-0.5 text-xs text-muted">
                    Select any incident to convert its telemetry & resolution into 1 dataset record
                  </p>
                </div>
              </div>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  aria-label="Reload incidents"
                  onClick={reloadIncidents}
                  className="rounded-lg p-1.5 text-muted transition-colors hover:bg-paper-2 hover:text-ink"
                >
                  <RefreshCw className={`h-4 w-4 ${loadingList ? "animate-spin" : ""}`} aria-hidden="true" />
                </button>
                <button
                  type="button"
                  aria-label="Close modal"
                  onClick={onClose}
                  className="rounded-lg p-1.5 text-muted transition-colors hover:bg-paper-2 hover:text-ink"
                >
                  <X className="h-4 w-4" aria-hidden="true" />
                </button>
              </div>
            </div>

            <div className="space-y-4 p-6 text-[13px]">
              {error && (
                <div className="rounded-lg border border-status-crit/40 bg-paper-2 px-3.5 py-2.5 text-status-crit">
                  {error}
                </div>
              )}
              {statusMsg && (
                <div className="rounded-lg border border-status-ok/40 bg-paper-2 px-3.5 py-2.5 text-status-ok">
                  {statusMsg}
                </div>
              )}

              <div className="grid gap-4 md:grid-cols-[330px_minmax(0,1fr)]">
                {/* Left column: clickable list of EVERY incident */}
                <div className="flex flex-col gap-2.5">
                  <Field
                    aria-label="Filter incidents"
                    placeholder="Filter inc-xxx, pod, outcome…"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    className="w-full"
                  />

                  <div className="seam-well max-h-[390px] space-y-1.5 overflow-y-auto rounded-lg p-2">
                    {loadingList && items.length === 0 ? (
                      <div className="px-3 py-8 text-center text-xs text-muted">
                        Loading incidents…
                      </div>
                    ) : filtered.length === 0 ? (
                      <div className="px-3 py-8 text-center text-xs text-muted">
                        {items.length === 0 ? "No incidents recorded yet" : "No matching incidents found"}
                      </div>
                    ) : (
                      filtered.map((it) => {
                        const isSelected = selected?.incident_id === it.incident_id;
                        const oc = String(it.outcome || "pending").toLowerCase();
                        return (
                          <button
                            key={it.incident_id}
                            type="button"
                            onClick={() => selectIncident(it)}
                            className={`flex w-full items-start gap-2.5 rounded-lg border px-3 py-2.5 text-left transition-colors ${
                              isSelected
                                ? "border-accent/60 bg-paper-2 text-ink"
                                : "border-transparent bg-transparent text-ink-2 hover:border-rule-2 hover:bg-paper-2/60 hover:text-ink"
                            }`}
                          >
                            <AlertTriangle
                              className={`mt-0.5 h-3.5 w-3.5 shrink-0 ${
                                isSelected ? "text-accent" : "text-muted"
                              }`}
                              aria-hidden="true"
                            />
                            <div className="min-w-0 flex-1">
                              <div className="flex items-center justify-between gap-2">
                                <span className="measured truncate text-xs font-medium text-ink">
                                  {it.incident_id}
                                </span>
                                <Tag t={tagTone(oc)}>{oc}</Tag>
                              </div>
                              <div className="mt-0.5 flex items-center justify-between gap-2 text-[11px] text-muted">
                                <span className="measured truncate text-cool">
                                  {it.deployment || it.pod || it.namespace || "cluster"}
                                </span>
                                <span className="measured shrink-0">
                                  {formatTimeAgo(it.updated_at || it.created_at)}
                                </span>
                              </div>
                              <div className="mt-0.5 truncate text-xs text-ink-2">
                                {it.root_cause || "Pending diagnosis"}
                              </div>
                            </div>
                          </button>
                        );
                      })
                    )}
                  </div>
                </div>

                {/* Right column: converted single-incident data editor/preview */}
                <div className="seam-well flex min-w-0 flex-col rounded-lg p-4">
                  {selected ? (
                    <>
                      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-rule pb-3">
                        <div className="min-w-0">
                          <div className="flex flex-wrap items-center gap-2">
                            <Tag t={tagTone(selected.outcome)}>{selected.outcome || "escalated"}</Tag>
                            <Tag t="info">{selected.resolved_by || "escalated"}</Tag>
                            {selected.runbook_used && selected.runbook_used !== "none" && (
                              <Tag>{selected.runbook_used}</Tag>
                            )}
                          </div>
                          <h3 className="mt-1.5 text-[14px] font-semibold text-ink">
                            {selected.incident_id} · {selected.deployment || selected.pod || "cluster"}
                          </h3>
                        </div>
                        <span className="measured text-xs text-muted">
                          {selected.predicted_branch || "incident"}
                        </span>
                      </div>

                      <label
                        htmlFor="adaption-converted-data"
                        className="mt-3 mb-1.5 block text-xs text-muted"
                      >
                        Converted dataset record (Markdown ideal_response for {selected.incident_id})
                      </label>
                      <textarea
                        id="adaption-converted-data"
                        rows={11}
                        value={convertedData}
                        onChange={(e) => setConvertedData(e.target.value)}
                        className="measured w-full flex-1 rounded-[var(--radius-field)] border border-rule-2 bg-paper-3 p-3.5 text-xs leading-relaxed text-ink focus:border-accent"
                      />
                    </>
                  ) : (
                    <div className="flex h-full min-h-[280px] items-center justify-center text-xs text-muted">
                      Select an incident on the left to convert and ingest it.
                    </div>
                  )}
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-rule pt-4">
                <span className="measured truncate text-xs text-muted">
                  {selected
                    ? `Target: ${selected.incident_id} (1 record only -> Adaptive Data)`
                    : "No incident selected"}
                </span>
                <Button
                  variant="primary"
                  size="sm"
                  disabled={!selected}
                  loading={busy}
                  onClick={handleIngest}
                >
                  <AdaptionLogo className="h-3.5 w-3.5 text-accent-ink" />
                  <span>Convert & Ingest (1 record)</span>
                  <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
                </Button>
              </div>
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
