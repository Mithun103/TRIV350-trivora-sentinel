import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { motion, AnimatePresence, MotionConfig } from "framer-motion";
import { useTelemetry } from "../hooks/useTelemetry";
import Topbar from "../components/Topbar";
import InfraPanel from "../components/InfraPanel";
import AppPanel from "../components/AppPanel";
import PodsPanel from "../components/PodsPanel";
import LogsPanel from "../components/LogsPanel";
import SrePanel from "../components/SrePanel";
import Incidents from "../components/Incidents";
import AdaptionModal from "../components/AdaptionModal";
import RunbookModal from "../components/RunbookModal";
import { Tab } from "../components/ui";

const EASE = [0.16, 1, 0.3, 1];

const VIEWS = [
  { id: "workloads", label: "Workloads" },
  { id: "metrics", label: "Metrics" },
  { id: "logs", label: "Logs & Events" },
  { id: "incidents", label: "Incidents" },
];

export default function Dashboard() {
  const t = useTelemetry();
  const [searchParams, setSearchParams] = useSearchParams();
  const [adaptionOpen, setAdaptionOpen] = useState(false);
  const [runbookOpen, setRunbookOpen] = useState(false);
  const [runbookIncId, setRunbookIncId] = useState("");
  const podFilter = searchParams.get("pod") || "";
  const rawView = searchParams.get("view") || "workloads";
  const view = VIEWS.some((v) => v.id === rawView) ? rawView : "workloads";

  const updateParams = (patch) => {
    const updated = new URLSearchParams(searchParams);
    for (const [k, v] of Object.entries(patch)) {
      if (v) updated.set(k, v);
      else updated.delete(k);
    }
    setSearchParams(updated, { replace: true });
  };

  const setPodFilter = (next) => updateParams({ pod: next });
  const setView = (next) => updateParams({ view: next === "workloads" ? "" : next });

  const openAdaption = () => setAdaptionOpen(true);

  const openRunbook = (incId = "") => {
    setRunbookIncId(incId);
    setRunbookOpen(true);
  };

  const podsCount = (t.tel.pods || []).length;
  const openIncidentsCount = (t.incidents.items || []).filter((it) =>
    ["pending", "assigned", "mitigated", "escalated"].includes(String(it.outcome || "pending").toLowerCase())
  ).length;
  const incidentsCount = t.incidents.items.length;
  const eventsCount = (t.tel.events || []).length;

  return (
    <MotionConfig reducedMotion="user">
      <div className="min-h-dvh bg-paper text-ink">
        <a href="#dashboard-main" className="skip-link">
          Skip to telemetry
        </a>

        <div className="mx-auto max-w-[1440px] px-4 py-5 sm:px-6 lg:px-10">
          <Topbar t={t} onOpenAdaption={openAdaption} />

          <main
            id="dashboard-main"
            className="grid items-start gap-8 xl:grid-cols-[minmax(0,1.4fr)_minmax(380px,1fr)]"
          >
            <div className="min-w-0">
              <div
                role="tablist"
                aria-label="Telemetry views"
                className="mb-5 flex items-center gap-6 overflow-x-auto border-b border-rule"
              >
                {VIEWS.map((v) => {
                  const count =
                    v.id === "workloads" && podsCount > 0
                      ? podsCount
                      : v.id === "logs" && eventsCount > 0
                        ? eventsCount
                        : v.id === "incidents" && incidentsCount > 0
                          ? (openIncidentsCount > 0 ? `${openIncidentsCount}/${incidentsCount}` : incidentsCount)
                          : null;
                  return (
                    <Tab
                      key={v.id}
                      active={view === v.id}
                      count={count}
                      onClick={() => setView(v.id)}
                    >
                      {v.label}
                    </Tab>
                  );
                })}
              </div>

              <AnimatePresence mode="wait">
                <motion.div
                  key={view}
                  initial={{ opacity: 0, y: 6 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -4 }}
                  transition={{ duration: 0.16, ease: EASE }}
                >
                  {view === "workloads" && (
                    <PodsPanel
                      tel={t.tel}
                      podWatchers={t.podWatchers}
                      history={t.history}
                      selected={podFilter}
                      onSelect={setPodFilter}
                      onOpenLogs={(podName) => updateParams({ view: "logs", pod: podName })}
                      monitoredPods={t.monitoredPods}
                      onSetMonitoredPods={t.setMonitoredPods}
                    />
                  )}

                  {view === "metrics" && (
                    <div className="space-y-8">
                      <InfraPanel tel={t.tel} history={t.history} />
                      <AppPanel tel={t.tel} history={t.history} />
                    </div>
                  )}

                  {view === "logs" && (
                    <LogsPanel tel={t.tel} podFilter={podFilter} setPodFilter={setPodFilter} />
                  )}

                  {view === "incidents" && (
                    <Incidents
                      data={t.incidents}
                      onEscalate={t.escalateIncident}
                      onAuthorRunbook={openRunbook}
                      onUpdateOutcome={t.updateIncidentOutcome}
                      onDelete={t.deleteIncident}
                    />
                  )}
                </motion.div>
              </AnimatePresence>
            </div>

            <div className="min-w-0 xl:sticky xl:top-5">
              <SrePanel ai={t.ai} aiResponse={t.aiResponse} />
            </div>
          </main>
        </div>

        <AdaptionModal
          key={adaptionOpen ? "adaption-open" : "adaption-closed"}
          open={adaptionOpen}
          onClose={() => setAdaptionOpen(false)}
          incidents={t.incidents.items}
          onFetchAllIncidents={t.fetchIncidents}
          onIngestIncident={t.ingestIncidentToAdaption}
          onInventDataset={t.inventAdaptionDataset}
          onFetchDatasets={t.fetchAdaptionDatasets}
          onFetchDatasetDetail={t.fetchAdaptionDatasetDetail}
          onStartDatasetRun={t.startAdaptionDatasetRun}
          onSaveDatasetRunbook={t.saveAdaptionToRunbook}
        />

        <RunbookModal
          key={`${runbookOpen}-${runbookIncId}`}
          open={runbookOpen}
          onClose={() => setRunbookOpen(false)}
          incidents={t.incidents.items}
          initialIncidentId={runbookIncId}
          onSaveRunbook={t.saveRunbook}
        />
      </div>
    </MotionConfig>
  );
}
