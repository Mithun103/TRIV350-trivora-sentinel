import { Panel, Tag } from "./ui";
import { tagTone } from "../lib/utils";

export default function Incidents({ data }) {
  const headers = ["Incident", "Workload", "Branch", "Root cause", "Outcome", "Updated"];
  const hasOpen = data.items.some((it) => ["crit", "warn"].includes(tagTone(it.outcome)));
  const panelStatus = data.items.some((it) => tagTone(it.outcome) === "crit")
    ? "crit"
    : hasOpen
      ? "warn"
      : "idle";

  return (
    <Panel
      index="06"
      title="Incident ledger"
      status={panelStatus}
      right={
        <span className="measured text-[11px] text-muted">
          {data.backend ? `${data.backend} / ` : ""}
          {data.items.length} recorded
        </span>
      }
    >
      {!data.items.length ? (
        <div className="py-10 text-center text-xs text-muted">
          No recorded incidents yet.
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-xs">
            <thead>
              <tr className="border-b border-dotted border-rule-2 text-[11px] uppercase tracking-[0.03em] text-muted">
                {headers.map((h) => (
                  <th key={h} className="whitespace-nowrap px-3 py-2.5 font-body font-medium first:pl-0">
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-rule">
              {data.items.map((it, i) => (
                <tr key={i} className="transition-colors duration-[var(--dur-micro)] hover:bg-paper-3/60">
                  <td className="measured whitespace-nowrap px-3 py-2.5 text-ink first:pl-0">
                    {it.incident_id || "—"}
                  </td>
                  <td className="measured whitespace-nowrap px-3 py-2.5 text-accent">
                    {it.pod || it.namespace || "—"}
                  </td>
                  <td className="px-3 py-2.5">
                    <Tag>{it.predicted_branch || "—"}</Tag>
                  </td>
                  <td className="px-3 py-2.5 text-ink-2">
                    {String(it.root_cause || "—").slice(0, 90)}
                  </td>
                  <td className="px-3 py-2.5">
                    <Tag t={tagTone(it.outcome)}>{it.outcome || "pending"}</Tag>
                  </td>
                  <td className="measured whitespace-nowrap px-3 py-2.5 text-muted">
                    {it.updated_at ? new Date(it.updated_at).toLocaleTimeString() : "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}
