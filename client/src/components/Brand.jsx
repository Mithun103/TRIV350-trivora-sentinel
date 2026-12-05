export function AdaptionLogo({ className = "h-4 w-4" }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      className={`shrink-0 ${className}`}
      aria-hidden="true"
    >
      <path
        d="M12 3L20.5 19H15.5L12 12L8.5 19H3.5L12 3Z"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinejoin="round"
      />
      <circle cx="12" cy="16.5" r="1.6" fill="var(--color-accent)" />
    </svg>
  );
}

export function SentinelLogo({ className = "h-8 w-8" }) {
  return (
    <svg
      viewBox="0 0 32 32"
      fill="none"
      className={`shrink-0 ${className}`}
      aria-hidden="true"
    >
      <polygon
        points="16,2.5 27.5,9.25 27.5,22.75 16,29.5 4.5,22.75 4.5,9.25"
        stroke="var(--color-accent)"
        strokeWidth="1.6"
      />
      <path
        d="M9.5 16h13M16 9.5v13"
        stroke="var(--color-rule-2)"
        strokeWidth="1.2"
      />
      <polygon
        points="16,10.2 21.8,16 16,21.8 10.2,16"
        stroke="var(--color-ink)"
        strokeWidth="1.5"
      />
      <rect x="14.5" y="14.5" width="3" height="3" fill="var(--color-accent)" />
    </svg>
  );
}

export function SentinelBrand({ size = "md" }) {
  const iconCls = size === "lg" ? "h-10 w-10" : size === "sm" ? "h-6 w-6" : "h-8 w-8";
  const titleCls =
    size === "lg"
      ? "text-xl leading-none"
      : size === "sm"
        ? "text-sm leading-none"
        : "text-base leading-none";
  const subCls = size === "lg" ? "text-[11px] mt-1" : "text-[10px] mt-0.5";

  return (
    <span className="inline-flex items-center gap-3">
      <SentinelLogo className={iconCls} />
      <span className="flex flex-col">
        <span className={`display-wide font-semibold tracking-[-0.02em] text-ink ${titleCls}`}>
          Sentinel
        </span>
        <span className={`measured text-muted ${subCls}`}>
          BY ZeroState - TRIV350
        </span>
      </span>
    </span>
  );
}
