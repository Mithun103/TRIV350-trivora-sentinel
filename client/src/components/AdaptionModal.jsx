import { useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { Sparkles, X, ArrowUpRight } from "lucide-react";
import { AdaptionLogo } from "./Brand";
import { Button, Field, SelectField, Tag } from "./ui";

const EASE = [0.16, 1, 0.3, 1];

export default function AdaptionModal({
  open,
  onClose,
  incidents = [],
  initialIncidentId = "",
  onDraftAdaption,
  onSaveRunbook,
  onSyncAdaption,
}) {
  const [incId, setIncId] = useState(initialIncidentId || "");
  const [title, setTitle] = useState("");
  const [keywords, setKeywords] = useState("");
  const [content, setContent] = useState(
    "## Root Cause & Symptoms\n- \n\n## Guaranteed Fix\n- `kubectl ...`\n\n## Verify\n- Confirm pod Ready=True and error rate < 1%."
  );
  const [markResolved, setMarkResolved] = useState(true);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [statusMsg, setStatusMsg] = useState("");

  const selectIncident = (id) => {
    setIncId(id);
    setError("");
    setStatusMsg("");
    const found = incidents.find((it) => it.incident_id === id);
    if (!found) return;
    setTitle(
      found.root_cause
        ? String(found.root_cause).slice(0, 72)
        : `${found.deployment || found.pod || "Service"} recovery`
    );
    setKeywords(
      [found.deployment, found.predicted_branch, ...(found.rules || [])].filter(Boolean).join(", ")
    );
    setContent(
      `## Root Cause & Symptoms\n- ${found.diagnosis || found.root_cause || "Escalated incident"}\n\n## Guaranteed Fix\n1. Inspect container env & live logs.\n2. Apply verified remediation command.\n\n## Verify\n- Confirm pod Ready=True and error rate < 1%.`
    );
  };

  const handleSynthesize = async () => {
    if (!onDraftAdaption || !incId) return;
    setBusy("draft");
    setError("");
    setStatusMsg("");
    try {
      const d = await onDraftAdaption(incId);
      if (d.title) setTitle(d.title);
      if (Array.isArray(d.keywords)) setKeywords(d.keywords.join(", "));
      if (d.content) setContent(d.content);
      setStatusMsg(`Synthesized SOP trajectory via Adaption Responses API (${d.model})`);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy("");
    }
  };

  const handleSaveAndSync = async () => {
    if (!onSaveRunbook) return;
    if (!title.trim() || !content.trim()) {
      setError("Runbook title and Markdown content are required.");
      return;
    }
    const found = incidents.find((it) => it.incident_id === incId);
    setBusy("sync");
    setError("");
    setStatusMsg("");
    try {
      const rbRes = await onSaveRunbook({
        incident_id: incId || "",
        title: title.trim(),
        triggers: found?.rules || [],
        keywords: keywords
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean),
        content: content.trim(),
        mark_resolved: Boolean(incId && markResolved),
      });

      let syncNote = "";
      if (onSyncAdaption && incidents.length > 0) {
        try {
          const ds = await onSyncAdaption();
          syncNote = ` · Synced ${ds.rows} trajectories to Adaptive Data (${ds.dataset_id.slice(0, 8)})`;
        } catch (syncErr) {
          syncNote = ` · Corpus sync deferred (${syncErr.message})`;
        }
      }
      setStatusMsg(`Committed ${rbRes.filename} (${rbRes.runbook_id})${syncNote}`);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy("");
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
            aria-label="Adaption Adaptive Learning & Runbook Sync"
            onClick={(e) => e.stopPropagation()}
            className="relative w-full max-w-3xl overflow-hidden rounded-xl border border-rule-2 bg-gradient-to-b from-[#14141a] to-paper-3 shadow-[0_28px_70px_-15px_rgba(0,0,0,0.95),inset_0_1px_0_rgba(255,255,255,0.06)]"
          >
            {/* Header */}
            <div className="flex items-center justify-between gap-3 border-b border-rule px-6 py-4">
              <div className="flex items-center gap-3">
                <div className="grid h-9 w-9 shrink-0 place-items-center rounded-lg border border-rule-2 bg-paper-2">
                  <AdaptionLogo className="h-5 w-5 text-cool" />
                </div>
                <div>
                  <div className="flex items-center gap-2">
                    <h2 className="display-wide text-sm font-medium text-ink">
                      Adaption Labs · Adaptive Loop
                    </h2>
                    <Tag t="info">{incidents.length} trajectories</Tag>
                  </div>
                  <p className="mt-0.5 text-[11px] text-muted">
                    AutoScientist SFT/DPO Corpus · Responses Synthesis · Live .md Runbook Index
                  </p>
                </div>
              </div>
              <button
                type="button"
                aria-label="Close modal"
                onClick={onClose}
                className="rounded-lg p-1.5 text-muted transition-colors hover:bg-paper-2 hover:text-ink"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>

            <div className="max-h-[80dvh] space-y-4 overflow-y-auto p-6 text-xs">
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

              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-[11px] uppercase tracking-[0.04em] text-ink-2">
                  Runbook Synthesis & Adaptive Corpus Sync
                </span>
                {onDraftAdaption && incId && (
                  <Button
                    variant="secondary"
                    size="sm"
                    loading={busy === "draft"}
                    onClick={handleSynthesize}
                  >
                    <Sparkles className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
                    <span>Synthesize SOP</span>
                  </Button>
                )}
              </div>

              <div className="grid gap-3 sm:grid-cols-3">
                <div>
                  <label htmlFor="adaption-inc" className="mb-1 block text-[11px] text-muted">
                    Incident trajectory
                  </label>
                  <SelectField
                    id="adaption-inc"
                    className="w-full"
                    value={incId}
                    onChange={(e) => selectIncident(e.target.value)}
                  >
                    <option value="">Custom runbook</option>
                    {incidents.map((it) => (
                      <option key={it.incident_id} value={it.incident_id}>
                        {it.incident_id} · {it.deployment || it.pod || "service"} ({it.outcome})
                      </option>
                    ))}
                  </SelectField>
                </div>
                <div>
                  <label htmlFor="adaption-title" className="mb-1 block text-[11px] text-muted">
                    Runbook title
                  </label>
                  <Field
                    id="adaption-title"
                    className="w-full"
                    placeholder="e.g. API Service OOM Recovery"
                    value={title}
                    onChange={(e) => setTitle(e.target.value)}
                  />
                </div>
                <div>
                  <label htmlFor="adaption-kw" className="mb-1 block text-[11px] text-muted">
                    Trigger keywords
                  </label>
                  <Field
                    id="adaption-kw"
                    className="w-full"
                    placeholder="api-service, oom, fault"
                    value={keywords}
                    onChange={(e) => setKeywords(e.target.value)}
                  />
                </div>
              </div>

              <div>
                <label htmlFor="adaption-body" className="mb-1 block text-[11px] text-muted">
                  Remediation specification (.md)
                </label>
                <textarea
                  id="adaption-body"
                  rows={8}
                  value={content}
                  onChange={(e) => setContent(e.target.value)}
                  className="w-full rounded-[var(--radius-field)] border border-rule-2 bg-paper-3 p-3 font-body text-xs leading-relaxed text-ink placeholder:text-muted focus:border-accent"
                />
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-rule pt-4">
                {incId ? (
                  <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-ink-2">
                    <input
                      type="checkbox"
                      checked={markResolved}
                      onChange={(e) => setMarkResolved(e.target.checked)}
                      className="h-3.5 w-3.5 accent-[var(--color-accent)]"
                    />
                    <span>Resolve {incId} & commit trajectory</span>
                  </label>
                ) : (
                  <span className="measured text-[11px] text-muted">
                    Writes data/runbooks/RB-XXX.md + pushes Adaptive Data batch
                  </span>
                )}
                <Button
                  variant="primary"
                  size="sm"
                  loading={busy === "sync"}
                  onClick={handleSaveAndSync}
                >
                  <AdaptionLogo className="h-3.5 w-3.5 text-accent-ink" />
                  <span>Commit & Sync Adaption</span>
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
