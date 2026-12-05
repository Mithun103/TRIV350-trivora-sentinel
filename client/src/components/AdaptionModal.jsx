import { useEffect, useMemo, useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { ArrowUpRight, BookPlus, FileText, RefreshCw, X } from "lucide-react";
import { AdaptionLogo } from "./Brand";
import { Button, Field, Tag } from "./ui";

const EASE = [0.16, 1, 0.3, 1];

export default function AdaptionModal({
  open,
  onClose,
  onFetchRunbooks,
  onIngestRunbook,
  onGoToIncidents,
}) {
  const [runbooks, setRunbooks] = useState([]);
  const [selectedFile, setSelectedFile] = useState("");
  const [query, setQuery] = useState("");
  const [loadingList, setLoadingList] = useState(Boolean(open));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [statusMsg, setStatusMsg] = useState("");

  useEffect(() => {
    if (!open || !onFetchRunbooks) return;
    let cancelled = false;
    onFetchRunbooks()
      .then((items) => {
        if (cancelled) return;
        setRunbooks(items);
        setSelectedFile((prev) =>
          prev && items.some((r) => r.filename === prev) ? prev : items[0]?.filename || ""
        );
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
  }, [open, onFetchRunbooks]);

  const reloadRunbooks = async () => {
    if (!onFetchRunbooks) return;
    setLoadingList(true);
    setError("");
    try {
      const items = await onFetchRunbooks();
      setRunbooks(items);
      if (!items.some((r) => r.filename === selectedFile)) {
        setSelectedFile(items[0]?.filename || "");
      }
    } catch (e) {
      setError(e.message);
    } finally {
      setLoadingList(false);
    }
  };

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return runbooks;
    return runbooks.filter((rb) =>
      `${rb.id} ${rb.filename} ${rb.title} ${(rb.keywords || []).join(" ")}`.toLowerCase().includes(q)
    );
  }, [runbooks, query]);

  const selected = useMemo(
    () => runbooks.find((r) => r.filename === selectedFile) || filtered[0] || null,
    [runbooks, filtered, selectedFile]
  );

  const handleIngest = async (filename) => {
    const target = filename || selected?.filename;
    if (!onIngestRunbook || !target) return;
    setBusy(true);
    setError("");
    setStatusMsg("");
    try {
      const res = await onIngestRunbook(target);
      const ds = res.dataset_id ? String(res.dataset_id).slice(0, 8) : "uploaded";
      setStatusMsg(`Ingested ${res.filename} (${res.rows} record) into Adaptive Data (${ds})`);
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
            aria-label="Adaption Adaptive Data Runbook Ingest"
            onClick={(e) => e.stopPropagation()}
            className="relative w-full max-w-4xl overflow-hidden rounded-xl border border-rule-2 bg-gradient-to-b from-[#14141a] to-paper-3 shadow-[0_28px_70px_-15px_rgba(0,0,0,0.95),inset_0_1px_0_rgba(255,255,255,0.06)]"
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
                    <Tag t="info">{runbooks.length} converted .md</Tag>
                  </div>
                  <p className="mt-0.5 text-xs text-muted">
                    Select one incident-converted .md runbook to ingest alone into Adaptive Data
                  </p>
                </div>
              </div>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  aria-label="Reload runbook files"
                  onClick={reloadRunbooks}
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

              {!loadingList && runbooks.length === 0 ? (
                <div className="seam-well flex flex-col items-center justify-center rounded-lg px-6 py-12 text-center">
                  <div className="grid h-11 w-11 place-items-center rounded-lg border border-rule-2 bg-paper-2">
                    <BookPlus className="h-5 w-5 text-accent" aria-hidden="true" />
                  </div>
                  <h3 className="mt-4 text-[14px] font-semibold text-ink">
                    No incident-converted .md runbooks yet
                  </h3>
                  <p className="mt-1.5 max-w-md text-xs leading-relaxed text-muted">
                    Expand any incident in Incidents and click{" "}
                    <span className="text-ink-2">Author Runbook</span> to save an incident-linked
                    .md runbook. Built-in system runbooks (RB-001–RB-018) are excluded.
                  </p>
                  {onGoToIncidents && (
                    <Button
                      variant="secondary"
                      size="sm"
                      className="mt-4"
                      onClick={() => {
                        onClose();
                        onGoToIncidents();
                      }}
                    >
                      <BookPlus className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
                      <span>Go to Incidents</span>
                    </Button>
                  )}
                </div>
              ) : (
                <div className="grid gap-4 md:grid-cols-[310px_minmax(0,1fr)]">
                  {/* Left column: clickable incident-converted .md selector */}
                  <div className="flex flex-col gap-2.5">
                    <Field
                      aria-label="Filter incident-converted .md runbooks"
                      placeholder="Filter RB-XXX, inc-xxx, or title…"
                      value={query}
                      onChange={(e) => setQuery(e.target.value)}
                      className="w-full"
                    />

                    <div className="seam-well max-h-[360px] space-y-1.5 overflow-y-auto rounded-lg p-2">
                      {loadingList ? (
                        <div className="px-3 py-8 text-center text-xs text-muted">
                          Loading incident-converted .md runbooks…
                        </div>
                      ) : filtered.length === 0 ? (
                        <div className="px-3 py-8 text-center text-xs text-muted">
                          No matching incident runbooks found
                        </div>
                      ) : (
                        filtered.map((rb) => {
                          const isSelected = selected?.filename === rb.filename;
                          return (
                            <button
                              key={rb.filename}
                              type="button"
                              onClick={() => {
                                setSelectedFile(rb.filename);
                                setStatusMsg("");
                                setError("");
                              }}
                              className={`flex w-full items-start gap-2.5 rounded-lg border px-3 py-2.5 text-left transition-colors ${
                                isSelected
                                  ? "border-accent/60 bg-paper-2 text-ink"
                                  : "border-transparent bg-transparent text-ink-2 hover:border-rule-2 hover:bg-paper-2/60 hover:text-ink"
                              }`}
                            >
                              <FileText
                                className={`mt-0.5 h-4 w-4 shrink-0 ${isSelected ? "text-accent" : "text-muted"}`}
                                aria-hidden="true"
                              />
                              <div className="min-w-0 flex-1">
                                <div className="flex items-center justify-between gap-2">
                                  <span className="measured truncate text-xs font-medium text-ink">
                                    {rb.id}
                                  </span>
                                  {rb.source_incident && (
                                    <span className="measured shrink-0 text-[11px] text-cool">
                                      {rb.source_incident}
                                    </span>
                                  )}
                                </div>
                                <div className="measured mt-0.5 truncate text-[11px] text-muted">
                                  {rb.filename}
                                </div>
                                <div className="mt-0.5 truncate text-xs text-ink-2">{rb.title}</div>
                              </div>
                            </button>
                          );
                        })
                      )}
                    </div>
                  </div>

                  {/* Right column: single selected .md preview */}
                  <div className="seam-well flex min-w-0 flex-col rounded-lg p-4">
                    {selected ? (
                      <>
                        <div className="flex flex-wrap items-start justify-between gap-2 border-b border-rule pb-3">
                          <div className="min-w-0">
                            <div className="flex flex-wrap items-center gap-2">
                              <Tag t="info">{selected.id}</Tag>
                              {selected.source_incident && (
                                <Tag t="ok">{selected.source_incident}</Tag>
                              )}
                              <span className="measured truncate text-xs text-muted">
                                {selected.filename}
                              </span>
                            </div>
                            <h3 className="mt-1.5 text-[14px] font-semibold text-ink">
                              {selected.title}
                            </h3>
                          </div>
                          <span className="measured text-xs text-muted">{selected.bytes} B</span>
                        </div>

                        {(selected.triggers?.length > 0 || selected.keywords?.length > 0) && (
                          <div className="mt-3 flex flex-wrap gap-1.5">
                            {(selected.triggers || []).slice(0, 4).map((tr) => (
                              <Tag key={`tr-${tr}`} t="warn">
                                {tr}
                              </Tag>
                            ))}
                            {(selected.keywords || []).slice(0, 6).map((kw) => (
                              <Tag key={`kw-${kw}`}>{kw}</Tag>
                            ))}
                          </div>
                        )}

                        <pre className="measured mt-3 max-h-[260px] flex-1 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-rule bg-paper-3 p-3.5 text-xs leading-relaxed text-ink-2">
                          {selected.raw_markdown || selected.content}
                        </pre>
                      </>
                    ) : (
                      <div className="flex h-full min-h-[260px] items-center justify-center text-xs text-muted">
                        Select an incident-converted .md runbook on the left to inspect and ingest it.
                      </div>
                    )}
                  </div>
                </div>
              )}

              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-rule pt-4">
                <span className="measured truncate text-xs text-muted">
                  {selected
                    ? `Selected: ${selected.filename} (${selected.source_incident || "incident"} · 1 record only)`
                    : "No incident-converted .md selected"}
                </span>
                <Button
                  variant="primary"
                  size="sm"
                  disabled={!selected}
                  loading={busy}
                  onClick={() => handleIngest(selected?.filename)}
                >
                  <AdaptionLogo className="h-3.5 w-3.5 text-accent-ink" />
                  <span>Ingest Selected .md</span>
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
