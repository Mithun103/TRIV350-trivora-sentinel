import { useSearchParams } from "react-router-dom";
import { useTelemetry } from "../hooks/useTelemetry";
import Topbar from "../components/Topbar";
import InfraPanel from "../components/InfraPanel";
import AppPanel from "../components/AppPanel";
import PodsPanel from "../components/PodsPanel";
import LogsPanel from "../components/LogsPanel";
import SrePanel from "../components/SrePanel";
import Incidents from "../components/Incidents";
import { Tab } from "../components/ui";

const VIEWS = [
  { id: "workloads", label: "Workloads" },
  { id: "metrics", label: "Metrics" },
  { id: "logs", label: "Logs and events" },
  { id: "incidents", label: "Incidents" },
];

export default function Dashboard() {
  const t = useTelemetry();
  const [searchParams, setSearchParams] = useSearchParams();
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

  const podsCount = (t.tel.pods || []).length;
  const incidentsCount = t.incidents.items.length;

  return (
    <div className="min-h-dvh bg-paper text-ink">
      <a href="#dashboard-main" className="skip-link">
        Skip to telemetry
      </a>

      <div className="mx-auto max-w-[1520px] px-4 py-4 sm:px-6 lg:px-8">
        <Topbar t={t} />

        <main
          id="dashboard-main"
          className="grid items-start gap-6 xl:grid-cols-[minmax(0,1.45fr)_minmax(360px,1fr)]"
        >
          <div className="min-w-0">
            <div
              role="tablist"
              aria-label="Telemetry views"
              className="mb-5 flex items-center gap-5 overflow-x-auto border-b border-rule"
            >
              {VIEWS.map((v) => {
                const count =
                  v.id === "workloads" && podsCount > 0
                    ? podsCount
                    : v.id === "incidents" && incidentsCount > 0
                      ? incidentsCount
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

            {view === "workloads" && (
              <PodsPanel
                tel={t.tel}
                podWatchers={t.podWatchers}
                history={t.history}
                selected={podFilter}
                onSelect={setPodFilter}
                onOpenLogs={(podName) => updateParams({ view: "logs", pod: podName })}
              />
            )}

            {view === "metrics" && (
              <div className="space-y-6">
                <InfraPanel tel={t.tel} history={t.history} />
                <AppPanel tel={t.tel} history={t.history} />
              </div>
            )}

            {view === "logs" && (
              <LogsPanel tel={t.tel} podFilter={podFilter} setPodFilter={setPodFilter} />
            )}

            {view === "incidents" && <Incidents data={t.incidents} />}
          </div>

          <div className="min-w-0 xl:sticky xl:top-4">
            <SrePanel ai={t.ai} aiResponse={t.aiResponse} />
          </div>
        </main>
      </div>
    </div>
  );
}
