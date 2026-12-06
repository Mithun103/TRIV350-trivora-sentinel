import { useEffect, useMemo, useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { AlertTriangle, ArrowUpRight, Database, ExternalLink, Play, RefreshCw, X } from "lucide-react";
import { AdaptionLogo } from "./Brand";
import { Button, Field, Tab, Tag } from "./ui";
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
  onFetchDatasets,
  onFetchDatasetDetail,
  onStartDatasetRun,
}) {
  const [tab, setTab] = useState("ingest"); // ingest | datasets
  const [items, setItems] = useState(incidents);
  const firstItem = incidents[0] || null;
  const [selectedId, setSelectedId] = useState(firstItem?.incident_id || "");
  const [convertedData, setConvertedData] = useState(formatIncidentData(firstItem));
  const [query, setQuery] = useState("");
  const [loadingList, setLoadingList] = useState(Boolean(open && onFetchAllIncidents));
  const [busy, setBusy] = useState(false);

  const [datasets, setDatasets] = useState([]);
  const [dsQuery, setDsQuery] = useState("");
  const [showAllWorkspace, setShowAllWorkspace] = useState(false);
  const [selectedDsId, setSelectedDsId] = useState("");
  const [dsDetail, setDsDetail] = useState(null);
  const [loadingDsList, setLoadingDsList] = useState(Boolean(open && onFetchDatasets));
  const [loadingDsDetail, setLoadingDsDetail] = useState(false);
  const [adapting, setAdapting] = useState(false);

  const [error, setError] = useState("");
  const [statusMsg, setStatusMsg] = useState("");

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    if (onFetchAllIncidents) {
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
    }
    if (onFetchDatasets) {
      onFetchDatasets(100)
        .then((dsItems) => {
          if (cancelled) return;
          setDatasets(dsItems);
          const first = dsItems.find((d) => d.name !== "Invented dataset") || dsItems[0];
          if (first) {
            setSelectedDsId(first.dataset_id);
            if (onFetchDatasetDetail) {
              setLoadingDsDetail(true);
              onFetchDatasetDetail(first.dataset_id)
                .then((det) => {
                  if (!cancelled) setDsDetail(det);
                })
                .catch(() => {})
                .finally(() => {
                  if (!cancelled) setLoadingDsDetail(false);
                });
            }
          }
        })
        .catch((e) => {
          if (!cancelled && tab === "datasets") setError(e.message);
        })
        .finally(() => {
          if (!cancelled) setLoadingDsList(false);
        });
    }
    return () => {
      cancelled = true;
    };
  }, [open]); // eslint-disable-line react-hooks/exhaustive-deps

  const reloadCurrentTab = async () => {
    setError("");
    if (tab === "ingest" && onFetchAllIncidents) {
      setLoadingList(true);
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
      return;
    }
    if (tab === "datasets" && onFetchDatasets) {
      setLoadingDsList(true);
      try {
        const dsItems = await onFetchDatasets(100);
        setDatasets(dsItems);
        const targetId =
          dsItems.find((d) => d.dataset_id === selectedDsId)?.dataset_id || dsItems[0]?.dataset_id || "";
        setSelectedDsId(targetId);
        if (targetId && onFetchDatasetDetail) {
          setLoadingDsDetail(true);
          try {
            setDsDetail(await onFetchDatasetDetail(targetId));
          } finally {
            setLoadingDsDetail(false);
          }
        }
      } catch (e) {
        setError(e.message);
      } finally {
        setLoadingDsList(false);
      }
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

  const sentinelDatasets = useMemo(
    () => datasets.filter((d) => d.name !== "Invented dataset"),
    [datasets]
  );

  const filteredDatasets = useMemo(() => {
    const base = showAllWorkspace ? datasets : sentinelDatasets;
    const q = dsQuery.trim().toLowerCase();
    if (!q) return base;
    return base.filter((d) =>
      `${d.dataset_id} ${d.name} ${d.status} ${d.description || ""}`.toLowerCase().includes(q)
    );
  }, [datasets, sentinelDatasets, showAllWorkspace, dsQuery]);

  const selectedDataset = useMemo(
    () => filteredDatasets.find((d) => d.dataset_id === selectedDsId) || filteredDatasets[0] || null,
    [filteredDatasets, selectedDsId]
  );

  const selectIncident = (inc) => {
    setSelectedId(inc.incident_id);
    setConvertedData(formatIncidentData(inc));
    setStatusMsg("");
    setError("");
  };

  const selectDataset = async (ds) => {
    setSelectedDsId(ds.dataset_id);
    setDsDetail(null);
    setError("");
    if (!onFetchDatasetDetail) return;
    setLoadingDsDetail(true);
    try {
      const det = await onFetchDatasetDetail(ds.dataset_id);
      setDsDetail(det);
    } catch (e) {
      setError(e.message);
    } finally {
      setLoadingDsDetail(false);
    }
  };

  const handleStartAdaptRun = async () => {
    if (!onStartDatasetRun || !selectedDataset?.dataset_id) return;
    setAdapting(true);
    setError("");
    setStatusMsg("");
    try {
      const res = await onStartDatasetRun(selectedDataset.dataset_id);
      setStatusMsg(`Started Adaption run (${res.status || "running"}) on ${selectedDataset.name}`);
      await reloadCurrentTab();
    } catch (e) {
      setError(e.message);
    } finally {
      setAdapting(false);
    }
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
      if (onFetchDatasets) {
        onFetchDatasets(100)
          .then((dsItems) => {
            setDatasets(dsItems);
            if (res.dataset_id) setSelectedDsId(res.dataset_id);
          })
          .catch(() => {});
      }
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
            aria-label="Adaption Adaptive Data Studio"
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
                      Adaption Labs · Adaptive Data
                    </h2>
                    <Tag t="info">{sentinelDatasets.length} synced</Tag>
                  </div>
                  <p className="mt-0.5 text-xs text-muted">
                    Convert incidents one-by-one and inspect ingested datasets in your Adaption workspace
                  </p>
                </div>
              </div>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  aria-label="Reload data"
                  onClick={reloadCurrentTab}
                  className="rounded-lg p-1.5 text-muted transition-colors hover:bg-paper-2 hover:text-ink"
                >
                  <RefreshCw
                    className={`h-4 w-4 ${loadingList || loadingDsList ? "animate-spin" : ""}`}
                    aria-hidden="true"
                  />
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

            <div className="flex items-center gap-6 border-b border-rule px-6">
              <Tab active={tab === "ingest"} count={items.length} onClick={() => setTab("ingest")}>
                Convert & Ingest
              </Tab>
              <Tab active={tab === "datasets"} count={sentinelDatasets.length} onClick={() => setTab("datasets")}>
                Ingested Datasets
              </Tab>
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

              {tab === "ingest" ? (
                <>
                  <div className="grid gap-4 md:grid-cols-[330px_minmax(0,1fr)]">
                    <div className="flex flex-col gap-2.5">
                      <Field
                        aria-label="Filter incidents"
                        placeholder="Filter inc-xxx, pod, outcome…"
                        value={query}
                        onChange={(e) => setQuery(e.target.value)}
                        className="w-full"
                      />

                      <div className="seam-well max-h-[370px] space-y-1.5 overflow-y-auto rounded-lg p-2">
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
                            rows={10}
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
                </>
              ) : (
                <>
                  <div className="grid gap-4 md:grid-cols-[330px_minmax(0,1fr)]">
                    <div className="flex flex-col gap-2.5">
                      <div className="flex items-center gap-1.5">
                        <Button
                          variant={!showAllWorkspace ? "primary" : "secondary"}
                          size="sm"
                          onClick={() => setShowAllWorkspace(false)}
                        >
                          SENTINEL ({sentinelDatasets.length})
                        </Button>
                        <Button
                          variant={showAllWorkspace ? "primary" : "secondary"}
                          size="sm"
                          onClick={() => setShowAllWorkspace(true)}
                        >
                          All ({datasets.length})
                        </Button>
                      </div>
                      <Field
                        aria-label="Filter ingested Adaption datasets"
                        placeholder="Filter dataset name, id, status…"
                        value={dsQuery}
                        onChange={(e) => setDsQuery(e.target.value)}
                        className="w-full"
                      />

                      <div className="seam-well max-h-[370px] space-y-1.5 overflow-y-auto rounded-lg p-2">
                        {loadingDsList && datasets.length === 0 ? (
                          <div className="px-3 py-8 text-center text-xs text-muted">
                            Fetching ingested datasets from Adaption…
                          </div>
                        ) : filteredDatasets.length === 0 ? (
                          <div className="px-3 py-8 text-center text-xs text-muted">
                            {datasets.length === 0 ? "No datasets uploaded to Adaption yet" : "No matching datasets"}
                          </div>
                        ) : (
                          filteredDatasets.map((ds) => {
                            const isSelected = selectedDataset?.dataset_id === ds.dataset_id;
                            return (
                              <button
                                key={ds.dataset_id}
                                type="button"
                                onClick={() => selectDataset(ds)}
                                className={`flex w-full items-start gap-2.5 rounded-lg border px-3 py-2.5 text-left transition-colors ${
                                  isSelected
                                    ? "border-accent/60 bg-paper-2 text-ink"
                                    : "border-transparent bg-transparent text-ink-2 hover:border-rule-2 hover:bg-paper-2/60 hover:text-ink"
                                }`}
                              >
                                <Database
                                  className={`mt-0.5 h-3.5 w-3.5 shrink-0 ${
                                    isSelected ? "text-cool" : "text-muted"
                                  }`}
                                  aria-hidden="true"
                                />
                                <div className="min-w-0 flex-1">
                                  <div className="flex items-center justify-between gap-2">
                                    <span className="measured truncate text-xs font-medium text-ink">
                                      {ds.name || ds.dataset_id.slice(0, 8)}
                                    </span>
                                    <Tag t={tagTone(ds.status)}>{ds.status}</Tag>
                                  </div>
                                  <div className="mt-0.5 flex items-center justify-between gap-2 text-[11px] text-muted">
                                    <span className="measured truncate">
                                      {ds.dataset_id.slice(0, 12)}
                                      {ds.row_count != null ? ` · ${ds.row_count} row(s)` : ""}
                                    </span>
                                    <span className="measured shrink-0">
                                      {formatTimeAgo(ds.updated_at || ds.created_at)}
                                    </span>
                                  </div>
                                  {ds.description && (
                                    <div className="mt-0.5 truncate text-xs text-ink-2">
                                      {ds.description}
                                    </div>
                                  )}
                                </div>
                              </button>
                            );
                          })
                        )}
                      </div>
                    </div>

                    <div className="seam-well flex min-w-0 flex-col rounded-lg p-4">
                      {loadingDsDetail ? (
                        <div className="flex h-full min-h-[280px] items-center justify-center text-xs text-muted">
                          Loading dataset details & rows…
                        </div>
                      ) : selectedDataset ? (
                        <>
                          <div className="flex flex-wrap items-start justify-between gap-2 border-b border-rule pb-3">
                            <div className="min-w-0">
                              <div className="flex flex-wrap items-center gap-2">
                                <Tag t={tagTone(dsDetail?.status || selectedDataset.status)}>
                                  {dsDetail?.status || selectedDataset.status}
                                </Tag>
                                {dsDetail?.kind && <Tag t="info">{dsDetail.kind}</Tag>}
                                {(dsDetail?.row_count ?? selectedDataset.row_count) != null && (
                                  <Tag>{dsDetail?.row_count ?? selectedDataset.row_count} row(s)</Tag>
                                )}
                              </div>
                              <h3 className="mt-1.5 text-[14px] font-semibold text-ink">
                                {dsDetail?.name || selectedDataset.name || "Untitled dataset"}
                              </h3>
                              <div className="measured mt-0.5 text-[11px] text-muted">
                                ID: {selectedDataset.dataset_id}
                              </div>
                            </div>
                          </div>

                          {dsDetail?.error_message && (
                            <div className="mt-3 rounded-lg border border-status-crit/40 bg-paper-3 px-3 py-2 text-xs text-status-crit">
                              {dsDetail.error_message}
                            </div>
                          )}

                          {dsDetail?.rows && dsDetail.rows.length > 0 ? (
                            <div className="mt-3 max-h-[260px] flex-1 space-y-2.5 overflow-auto">
                              {dsDetail.rows.map((row, idx) => (
                                <div
                                  key={idx}
                                  className="rounded-lg border border-rule bg-paper-3 p-3 text-xs"
                                >
                                  <div className="measured mb-1.5 text-[11px] text-cool">
                                    Row #{idx + 1}
                                  </div>
                                  <div className="space-y-1.5">
                                    {Object.entries(row).map(([k, v]) => (
                                      <div key={k}>
                                        <span className="measured text-[10px] uppercase tracking-[0.04em] text-muted">
                                          {k}:
                                        </span>
                                        <pre className="measured mt-0.5 whitespace-pre-wrap break-words text-xs leading-relaxed text-ink-2">
                                          {String(v || "—")}
                                        </pre>
                                      </div>
                                    ))}
                                  </div>
                                </div>
                              ))}
                            </div>
                          ) : dsDetail?.local_preview ? (
                            <div className="mt-3 flex flex-1 flex-col gap-2">
                              <div className="text-[11px] text-muted">
                                {dsDetail.preview_note || "Awaiting Adaption processing"} · Local snapshot for{" "}
                                <span className="measured text-cool">{dsDetail.name}</span>:
                              </div>
                              <pre className="measured max-h-[230px] flex-1 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-rule bg-paper-3 p-3.5 text-xs leading-relaxed text-ink-2">
                                {dsDetail.local_preview}
                              </pre>
                            </div>
                          ) : (
                            <div className="mt-3 flex flex-1 flex-col justify-center rounded-lg border border-rule bg-paper-3 p-4 text-xs text-muted">
                              <p className="text-ink-2">
                                {dsDetail?.preview_note ||
                                  selectedDataset.description ||
                                  "Dataset is stored in Adaption Labs. Row preview becomes downloadable after Adaption processing completes."}
                              </p>
                            </div>
                          )}
                        </>
                      ) : (
                        <div className="flex h-full min-h-[280px] items-center justify-center text-xs text-muted">
                          Select a dataset on the left to inspect its status and rows.
                        </div>
                      )}
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-3 border-t border-rule pt-4">
                    <span className="measured text-xs text-muted">
                      {showAllWorkspace
                        ? "Showing all workspace datasets via ADAPTION_API_KEY"
                        : `Showing ${sentinelDatasets.length} SENTINEL uploads (hid ${Math.max(0, datasets.length - sentinelDatasets.length)} workspace drafts)`}
                    </span>
                    <div className="flex flex-wrap items-center gap-2">
                      {onStartDatasetRun &&
                        (dsDetail?.status || selectedDataset?.status) === "awaiting_input" && (
                          <Button
                            variant="primary"
                            size="sm"
                            loading={adapting}
                            onClick={handleStartAdaptRun}
                          >
                            <Play className="h-3.5 w-3.5" aria-hidden="true" />
                            <span>Start Adapt Run</span>
                          </Button>
                        )}
                      <a
                        href="https://adaptionlabs.ai/app"
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1.5 rounded-[var(--radius-field)] border border-rule-2 bg-paper-2 px-3 py-1.5 text-xs font-medium text-ink transition-colors hover:border-cool/60 hover:text-cool"
                      >
                        <span>Open Adaption Console</span>
                        <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                      </a>
                    </div>
                  </div>
                </>
              )}
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
