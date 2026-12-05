import { tone, ledTone } from "../lib/utils";

export function Button({
  variant = "secondary",
  size = "md",
  hotkey,
  loading = false,
  disabled = false,
  type = "button",
  className = "",
  children,
  ...rest
}) {
  const isDisabled = disabled || loading;

  if (variant === "ghost") {
    return (
      <button
        type={type}
        disabled={isDisabled}
        aria-busy={loading || undefined}
        className={`hw-btn-ghost ${className}`}
        {...rest}
      >
        {loading && (
          <span className="hw-seg-loader" aria-hidden="true">
            <span />
            <span />
            <span />
          </span>
        )}
        <span className="inline-flex items-center gap-1.5">{children}</span>
        {hotkey && !loading && (
          <kbd className="border border-rule-2 bg-paper-3 px-1 py-0.5 text-[10px] leading-none text-muted">
            {hotkey}
          </kbd>
        )}
      </button>
    );
  }

  const tierClass = variant === "primary" ? "hw-btn--primary" : "hw-btn--secondary";
  const facePad = size === "sm" ? "!min-h-[32px] !px-3" : "";

  return (
    <button
      type={type}
      disabled={isDisabled}
      aria-busy={loading || undefined}
      className={`hw-btn ${tierClass} ${className}`}
      {...rest}
    >
      <span className="hw-btn__edge" aria-hidden="true" />
      <span className={`hw-btn__face ${facePad}`}>
        <span className="hw-btn__sweep" aria-hidden="true" />
        <span className="relative z-10 inline-flex items-center gap-2">
          {loading && (
            <span className="hw-seg-loader" aria-hidden="true">
              <span />
              <span />
              <span />
            </span>
          )}
          <span>{children}</span>
          {hotkey && !loading && (
            <kbd
              className={`border px-1 py-0.5 text-[10px] leading-none ${
                variant === "primary"
                  ? "border-accent-ink/40 bg-accent-ink/15 text-accent-ink"
                  : "border-rule-2 bg-paper-3 text-muted"
              }`}
            >
              {hotkey}
            </kbd>
          )}
        </span>
      </span>
    </button>
  );
}

export function IconButton({
  variant = "secondary",
  hotkey,
  disabled = false,
  type = "button",
  className = "",
  children,
  ...rest
}) {
  const tierClass = variant === "primary" ? "hw-btn--primary" : "hw-btn--secondary";
  return (
    <button
      type={type}
      disabled={disabled}
      className={`hw-btn ${tierClass} ${className}`}
      {...rest}
    >
      <span className="hw-btn__edge" aria-hidden="true" />
      <span className="hw-btn__face !min-h-[32px] !px-2.5">
        <span className="hw-btn__sweep" aria-hidden="true" />
        <span className="relative z-10 inline-flex items-center gap-1.5">
          {children}
          {hotkey && (
            <kbd className="border border-rule-2 bg-paper-3 px-1 py-0.5 text-[10px] leading-none text-muted">
              {hotkey}
            </kbd>
          )}
        </span>
      </span>
    </button>
  );
}

export function Tab({ active = false, count = null, children, className = "", ...rest }) {
  return (
    <button
      type="button"
      role="tab"
      aria-selected={active}
      className={`relative inline-flex items-center gap-1.5 whitespace-nowrap border-b-2 px-1 py-2.5 text-xs font-medium uppercase tracking-[0.04em] transition-colors duration-[var(--dur-short)] ${
        active
          ? "border-accent text-ink"
          : "border-transparent text-muted hover:text-ink-2"
      } ${className}`}
      {...rest}
    >
      <span className={active ? "text-accent" : "text-rule-2"} aria-hidden="true">
        [
      </span>
      <span>{children}</span>
      {count !== null && (
        <span className="measured text-[11px] text-muted">{count}</span>
      )}
      <span className={active ? "text-accent" : "text-rule-2"} aria-hidden="true">
        ]
      </span>
    </button>
  );
}

const BRACKET_TONES = {
  idle: "border-rule-2",
  ok: "border-status-ok",
  warn: "border-accent",
  crit: "border-status-crit",
};

export function Panel({
  index,
  title,
  right,
  status = "idle",
  children,
  className = "",
}) {
  const bColor = BRACKET_TONES[status] || BRACKET_TONES.idle;
  const heading = index ? `${index} // ${title}` : title;

  return (
    <section
      className={`relative min-w-0 border border-rule bg-paper-2 p-4 ${className}`}
    >
      {/* Four corner brackets */}
      <span
        aria-hidden="true"
        className={`pointer-events-none absolute -top-px -left-px h-2.5 w-2.5 border-t border-l ${bColor}`}
      />
      <span
        aria-hidden="true"
        className={`pointer-events-none absolute -top-px -right-px h-2.5 w-2.5 border-t border-r ${bColor}`}
      />
      <span
        aria-hidden="true"
        className={`pointer-events-none absolute -bottom-px -left-px h-2.5 w-2.5 border-b border-l ${bColor}`}
      />
      <span
        aria-hidden="true"
        className={`pointer-events-none absolute -right-px -bottom-px h-2.5 w-2.5 border-r border-b ${bColor}`}
      />

      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-dotted border-rule-2 pb-2.5">
        <h2 className="display-wide text-[11px] font-medium uppercase tracking-[0.04em] text-ink-2">
          {heading}
        </h2>
        <div className="flex flex-wrap items-center gap-2">{right}</div>
      </header>
      <div className="pt-3">{children}</div>
    </section>
  );
}

export const Card = Panel;

export function Tag({ t = "muted", live = false, title, children, className = "" }) {
  const boxTone = tone[t] || tone.muted;
  const led = ledTone[t] || ledTone.muted;
  return (
    <span
      title={title}
      className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-[var(--radius-chip)] border px-2 py-1 font-body text-[10px] font-medium uppercase leading-none tracking-[0.04em] ${boxTone} ${className}`}
    >
      <span
        className={`h-1.5 w-1.5 shrink-0 ${live ? "bg-accent" : led}`}
        aria-hidden="true"
      />
      <span>{children}</span>
    </span>
  );
}

export function StatCell({ label, value, sub, status, valueClass = "", className = "" }) {
  const led = status ? ledTone[status] || ledTone.muted : null;
  return (
    <div className={`min-w-0 px-4 py-3 ${className}`}>
      <div className="flex items-center gap-1.5">
        {led && <span className={`h-1.5 w-1.5 shrink-0 ${led}`} aria-hidden="true" />}
        <span className="text-[11px] uppercase tracking-[0.03em] text-muted">{label}</span>
      </div>
      <div
        className={`display-wide mt-1 truncate text-xl font-medium tracking-[-0.03em] text-ink sm:text-2xl ${valueClass}`}
      >
        {value}
      </div>
      {sub && <div className="measured mt-0.5 truncate text-[11px] text-muted">{sub}</div>}
    </div>
  );
}

export function Field({ className = "", ...rest }) {
  return (
    <input
      className={`min-h-[36px] rounded-[var(--radius-field)] border border-rule-2 bg-paper-3 px-3 font-body text-xs text-ink placeholder:text-muted ${className}`}
      {...rest}
    />
  );
}

export function SelectField({ className = "", children, ...rest }) {
  return (
    <select
      className={`min-h-[36px] rounded-[var(--radius-field)] border border-rule-2 bg-paper-3 px-2.5 font-body text-xs text-ink ${className}`}
      {...rest}
    >
      {children}
    </select>
  );
}

export const Bar = ({ pct = 0, color = "bg-status-ok" }) => {
  const ratio = Math.max(0, Math.min(100, pct)) / 100;
  return (
    <div className="mt-1.5 h-[3px] overflow-hidden bg-rule">
      <div
        className={`h-full w-full origin-left transition-transform duration-[var(--dur-short)] ease-[var(--ease-out)] motion-reduce:transition-none ${color}`}
        style={{ transform: `scaleX(${ratio})` }}
      />
    </div>
  );
};

export function Spark({ data, color, w = 320, h = 68, max = 30 }) {
  if (!data?.length) return null;
  const pad = 5;
  const m = Math.max(...data, 1);
  const step = w / (max - 1);
  const off = (max - data.length) * step;
  const pts = data.map((v, i) => [off + i * step, h - pad - (v / m) * (h - pad * 2)]);
  const line = pts.map((p) => p.map((n) => n.toFixed(1)).join(",")).join(" ");
  const last = pts[pts.length - 1];
  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="h-full w-full" preserveAspectRatio="none" aria-hidden="true">
      <line x1="0" y1={h - 1} x2={w} y2={h - 1} stroke="var(--color-rule)" strokeWidth="1" />
      <polygon points={`${pts[0][0]},${h} ${line} ${last[0]},${h}`} fill={color} fillOpacity="0.1" />
      <polyline
        points={line}
        fill="none"
        stroke={color}
        strokeWidth="1.5"
        vectorEffect="non-scaling-stroke"
        strokeLinejoin="round"
      />
      <circle cx={last[0]} cy={last[1]} r="2.2" fill={color} />
    </svg>
  );
}

export function ChartCard({ label, data, color, unit, na, foot }) {
  const has = data?.length && !na;
  const latest = has ? data[data.length - 1] : null;
  const peak = has ? Math.max(...data) : null;
  return (
    <div className="min-w-0 py-3">
      <div className="flex items-baseline justify-between gap-2">
        <span className="text-[11px] uppercase tracking-[0.03em] text-muted">{label}</span>
        <span className="display-wide text-base font-medium text-ink">
          {na ? "N/A" : has ? `${latest.toFixed(latest >= 10 || latest === 0 ? 0 : 1)} ${unit}` : "—"}
        </span>
      </div>
      <div className="mt-2 grid h-[68px] place-items-center bg-paper-3">
        {na ? (
          <span className="px-2 text-center text-[11px] text-muted">{na}</span>
        ) : (
          <Spark data={data} color={color} />
        )}
      </div>
      <div className="mt-1.5 flex items-center justify-between gap-2 text-[11px] text-muted">
        <span className="truncate">{foot}</span>
        <span className="measured shrink-0">peak {has ? `${peak.toFixed(0)} ${unit}` : "—"}</span>
      </div>
    </div>
  );
}
