import { useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { BookPlus, Check, X } from "lucide-react";
import { Button, Field, SelectField, Tag } from "./ui";

const EASE = [0.16, 1, 0.3, 1];
const DEFAULT_BODY =
  "## Root Cause & Symptoms\n- \n\n## Guaranteed Fix\n1. Inspect container env & live logs.\n2. `kubectl ...`\n\n## Verify\n- Confirm pod Ready=True and error rate < 1%.";

function initialDraftFor(incidents, id) {
  const found = incidents.find((it) => it.incident_id === id);
  if (!found) {
    return { title: "", keywords: "", content: DEFAULT_BODY };
  }
  return {
    title: found.root_cause
      ? String(found.root_cause).slice(0, 72)
      : `${found.deployment || found.pod || "Service"} recovery`,
    keywords: [found.deployment, found.predicted_branch, ...(found.rules || [])]
      .filter(Boolean)
      .join(", "),
    content: `## Root Cause & Symptoms\n- ${found.diagnosis || found.root_cause || "Escalated incident"}\n\n## Guaranteed Fix\n1. Inspect container env & live logs.\n2. Apply verified remediation command.\n\n## Verify\n- Confirm pod Ready=True and error rate < 1%.`,
  };
}

export default function RunbookModal({
  open,
  onClose,
  incidents = [],
  initialIncidentId = "",
  onSaveRunbook,
}) {
  const seed = initialDraftFor(incidents, initialIncidentId);
  const [incId, setIncId] = useState(initialIncidentId || "");
  const [title, setTitle] = useState(seed.title);
  const [keywords, setKeywords] = useState(seed.keywords);
  const [content, setContent] = useState(seed.content);
  const [markResolved, setMarkResolved] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [statusMsg, setStatusMsg] = useState("");

  const selectIncident = (id) => {
    setIncId(id);
    setError("");
    setStatusMsg("");
    const next = initialDraftFor(incidents, id);
    setTitle(next.title);
    setKeywords(next.keywords);
    setContent(next.content);
  };

  const handleSave = async () => {
    if (!onSaveRunbook) return;
    if (!title.trim() || !content.trim()) {
      setError("Runbook title and Markdown content are required.");
      return;
    }
    const found = incidents.find((it) => it.incident_id === incId);
    setBusy(true);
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
      setStatusMsg(`Saved ${rbRes.filename} (${rbRes.runbook_id}) to data/runbooks/`);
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
            aria-label="Author Markdown Runbook"
            onClick={(e) => e.stopPropagation()}
            className="relative w-full max-w-3xl overflow-hidden rounded-xl border border-rule-2 bg-gradient-to-b from-[#14141a] to-paper-3 shadow-[0_28px_70px_-15px_rgba(0,0,0,0.95),inset_0_1px_0_rgba(255,255,255,0.06)]"
          >
            <div className="flex items-center justify-between gap-3 border-b border-rule px-6 py-4">
              <div className="flex items-center gap-3">
                <div className="grid h-9 w-9 shrink-0 place-items-center rounded-lg border border-rule-2 bg-paper-2">
                  <BookPlus className="h-4.5 w-4.5 text-accent" aria-hidden="true" />
                </div>
                <div>
                  <div className="flex items-center gap-2">
                    <h2 className="text-[15px] font-semibold tracking-tight text-ink">
                      Author Runbook (.md)
                    </h2>
                    {incId && <Tag t="info">{incId}</Tag>}
                  </div>
                  <p className="mt-0.5 text-xs text-muted">
                    Convert an incident into data/runbooks/RB-XXX.md (then ingestible in Adaption Sync)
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

            <div className="max-h-[80dvh] space-y-4 overflow-y-auto p-6 text-[13px]">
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

              <div className="grid gap-3.5 sm:grid-cols-3">
                <div>
                  <label htmlFor="rb-inc" className="mb-1.5 block text-xs text-muted">
                    Source incident
                  </label>
                  <SelectField
                    id="rb-inc"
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
                  <label htmlFor="rb-title" className="mb-1.5 block text-xs text-muted">
                    Runbook title
                  </label>
                  <Field
                    id="rb-title"
                    className="w-full"
                    placeholder="e.g. API Service OOM Recovery"
                    value={title}
                    onChange={(e) => setTitle(e.target.value)}
                  />
                </div>
                <div>
                  <label htmlFor="rb-kw" className="mb-1.5 block text-xs text-muted">
                    Trigger keywords
                  </label>
                  <Field
                    id="rb-kw"
                    className="w-full"
                    placeholder="api-service, oom, fault"
                    value={keywords}
                    onChange={(e) => setKeywords(e.target.value)}
                  />
                </div>
              </div>

              <div>
                <label htmlFor="rb-body" className="mb-1.5 block text-xs text-muted">
                  Remediation specification (.md)
                </label>
                <textarea
                  id="rb-body"
                  rows={9}
                  value={content}
                  onChange={(e) => setContent(e.target.value)}
                  className="measured w-full rounded-[var(--radius-field)] border border-rule-2 bg-paper-3 p-3.5 text-[13px] leading-relaxed text-ink placeholder:text-muted focus:border-accent"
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
                    <span>Mark {incId} resolved after saving</span>
                  </label>
                ) : (
                  <span className="measured text-xs text-muted">
                    Writes locally to data/runbooks/RB-XXX.md
                  </span>
                )}
                <Button variant="primary" size="sm" loading={busy} onClick={handleSave}>
                  <Check className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Save Runbook .md</span>
                </Button>
              </div>
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
