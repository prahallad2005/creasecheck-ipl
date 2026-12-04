import { usePrefs } from "../lib/prefs";
import { useClickOutside } from "../lib/hooks";
import { useId, useMemo, useRef, useState, type ReactNode, type Ref } from "react";
import { Columns3, ArrowDownRight, ArrowUpDown, ArrowUpRight, ChevronDown, ChevronUp, Minus, RefreshCw, SearchX, ServerCrash, TriangleAlert, X } from "lucide-react";
import { ApiError } from "../lib/api";
import { fmtCount, fmtSigned, isNum } from "../lib/format";

export function cx(...parts: (string | false | null | undefined)[]): string {
  return parts.filter(Boolean).join(" ");
}

// ---------- Chart palette (shared by every Recharts view) ----------

export const C = {
  ink: "#0F172A",
  inkSoft: "#334155",
  muted: "#58676B",
  hair: "#D8DED8",
  grid: "#E7EBE5",
  turf: "#0F766E",
  turfLight: "#75A99D",
  turfStrong: "#0B5D56",
  mint: "#ABCF98",
  crimson: "#B73832",
  amber: "#946017",
  slate: "#58676B",
  baseline: "#AFC0BB",
  pace: "#1D5B79",
  spin: "#9A5B13",
  night: "#102421",
  nightSoft: "#173630",
  chalk: "#FAF9F5",
  paper: "#FFFFFF",
  up: "#0B6E4F",
  down: "#B73832",
};

export const FRANCHISE_COLORS: Record<string, string> = {
  MI: "#004BA0",
  CSK: "#D99B00",
  RCB: "#B71C1C",
  KKR: "#4A235A",
  SRH: "#D85A17",
  RR: "#C2185B",
  DC: "#1565C0",
  PBKS: "#C62828",
  GT: "#1B2A4A",
  LSG: "#00796B",
};

const FRANCHISE_ALIASES: Record<string, string> = {
  "mumbai indians": "MI",
  "chennai super kings": "CSK",
  "royal challengers bengaluru": "RCB",
  "royal challengers bangalore": "RCB",
  "kolkata knight riders": "KKR",
  "sunrisers hyderabad": "SRH",
  "rajasthan royals": "RR",
  "delhi capitals": "DC",
  "delhi daredevils": "DC",
  "punjab kings": "PBKS",
  "kings xi punjab": "PBKS",
  "gujarat titans": "GT",
  "lucknow super giants": "LSG",
};

export function franchiseColor(team?: string | null): string {
  const name = team?.trim().replace(/\s+/g, " ").toLowerCase() ?? "";
  const code = Object.hasOwn(FRANCHISE_ALIASES, name) ? FRANCHISE_ALIASES[name] : name.toUpperCase();
  return Object.hasOwn(FRANCHISE_COLORS, code) ? FRANCHISE_COLORS[code] : C.turf;
}

export const axisProps = {
  stroke: C.muted,
  tick: { fill: "#58676B", fontSize: 11, fontFamily: "JetBrains Mono, monospace" },
  tickLine: false,
  tickMargin: 6,
  minTickGap: 10,
  axisLine: { stroke: C.hair },
} as const;

export const tooltipProps = {
  contentStyle: {
    background: "#fff",
    border: `1px solid ${C.hair}`,
    borderRadius: 6,
    padding: "9px 12px",
    boxShadow: "0 5px 18px rgba(27,48,39,.12)",
    fontSize: 12,
    fontFamily: "Plus Jakarta Sans, sans-serif",
  },
  labelStyle: { color: C.ink, fontWeight: 600, marginBottom: 4 },
  itemStyle: { padding: 0, fontFamily: "JetBrains Mono, monospace", fontVariantNumeric: "tabular-nums" as const },
  cursor: { fill: "rgba(15,23,42,0.04)" },
};

// ---------- Layout ----------

export function Card({ children, className, pad = true, ref }: { children: ReactNode; className?: string; pad?: boolean; ref?: Ref<HTMLDivElement> }) {
  return <div ref={ref} className={cx("cc-card min-w-0 rounded-xl border border-hair bg-paper", pad && "p-4 sm:p-5", className)}>{children}</div>;
}

export function SectionTitle({ title, subtitle, icon, right }: { title: string; subtitle?: ReactNode; icon?: ReactNode; right?: ReactNode }) {
  return (
    <div className="mb-4 flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
      <div className="min-w-0 flex-[1_1_17rem]">
        <h3 className="flex items-center gap-2 text-[17px] font-bold leading-snug tracking-[-.035em] text-ink">
          {icon && <span className="text-turf">{icon}</span>}
          {title}
        </h3>
        {subtitle && <p className="mt-1 max-w-[92ch] text-[13px] leading-relaxed text-muted">{subtitle}</p>}
      </div>
      {right}
    </div>
  );
}

export function PageHeader({ eyebrow, title, subtitle, right, compact = false }: { eyebrow: string; title: ReactNode; subtitle?: ReactNode; right?: ReactNode; compact?: boolean }) {
  return (
    <div className={cx("flex flex-wrap items-end justify-between gap-x-4 gap-y-2 border-b border-hair", compact ? "mb-3 pb-2.5" : "mb-4 pb-3.5")}>
      <div className="max-w-3xl">
        <div className="eyebrow mb-1">{eyebrow}</div>
        <h1 className="editorial-heading text-[clamp(1.65rem,3vw,2.45rem)] leading-[1.08] text-ink">{title}</h1>
        {subtitle && <p className="mt-1.5 text-[13.5px] leading-snug text-ink-soft">{subtitle}</p>}
      </div>
      {right}
    </div>
  );
}

export interface FindingCardProps {
  eyebrow?: ReactNode;
  headline?: ReactNode;
  right?: ReactNode;
  children?: ReactNode;
  sample?: { sample_size: number; sample_unit: string } | null;
  era?: ReactNode;
  note?: ReactNode;
  action?: ReactNode;
  className?: string;
}

export function FindingCard({ eyebrow, headline, right, children, sample, era, note, action, className }: FindingCardProps) {
  const hasHeader = [eyebrow, headline, right].some(item => item != null);
  const hasFooter = [sample, era, note, action].some(item => item != null);
  return (
    <article className={cx("surface-finding min-w-0", className)}>
      {hasHeader && (
        <header className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2 px-4 pt-4 sm:px-5">
          <div className="min-w-0 flex-1">
            {eyebrow != null && <div className="eyebrow">{eyebrow}</div>}
            {headline != null && <h2 className="editorial-heading mt-1 text-[clamp(1.3rem,2.1vw,1.85rem)]">{headline}</h2>}
          </div>
          {right}
        </header>
      )}
      {children != null && <div className="px-4 py-4 sm:px-5">{children}</div>}
      {hasFooter && (
        <footer className={cx("flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-hair px-4 py-2 text-xs text-muted sm:px-5", children == null && hasHeader && "mt-4")}>
          {sample && <span className="num text-ink-soft">{fmtCount(sample.sample_size, sample.sample_unit)}</span>}
          {era != null && <span className="num">{era}</span>}
          {note != null && <span className="min-w-0 flex-1 basis-32">{note}</span>}
          {action != null && <span className="ml-auto font-semibold text-turf-strong">{action}</span>}
        </footer>
      )}
    </article>
  );
}

// ---------- Loading / empty / error ----------

export function Skeleton({ className }: { className?: string }) {
  return <div className={cx("skeleton", className)} />;
}

export function SkeletonRows({ rows = 6, className }: { rows?: number; className?: string }) {
  return (
    <div className={cx("space-y-2.5", className)}>
      {Array.from({ length: rows }, (_, i) => (
        <Skeleton key={i} className="h-9 w-full" />
      ))}
    </div>
  );
}

export function SkeletonCard({ height = "h-64" }: { height?: string }) {
  return (
    <Card>
      <Skeleton className="mb-4 h-4 w-40" />
      <Skeleton className={cx("w-full", height)} />
    </Card>
  );
}

export function EmptyState({ title, hint, icon }: { title: string; hint?: ReactNode; icon?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-hair bg-chalk/60 px-6 py-10 text-center">
      <div className="mb-3 text-muted">{icon ?? <SearchX size={22} />}</div>
      <div className="text-sm font-semibold text-ink">{title}</div>
      {hint && <div className="mt-1 max-w-sm text-[13px] text-muted">{hint}</div>}
    </div>
  );
}

export function ErrorBanner({ error, onRetry, compact }: { error: unknown; onRetry?: () => void; compact?: boolean }) {
  const apiErr = error instanceof ApiError ? error : null;
  const offline = apiErr?.kind === "offline";
  const untrained = apiErr?.kind === "model_unavailable";
  const notFound = apiErr?.kind === "not_found";
  const title = offline
    ? "The analytics engine is warming up"
    : untrained
      ? "This model hasn't been trained yet"
      : notFound
        ? "Nothing found for that selection"
        : "Something went wrong";
  const body = offline
    ? "CreaseCheck's API at 127.0.0.1:8000 isn't answering yet. If you just started it, the DuckDB directory and models take a few seconds to load."
    : untrained
      ? `${apiErr?.detail ?? "A model file is missing."} The rest of the app still works on the raw data.`
      : apiErr?.message ?? (error instanceof Error ? error.message : "Unexpected error.");
  const tone = offline || untrained ? "border-amber/30 bg-amber-soft/60 text-amber" : notFound ? "border-hair bg-chalk text-slate-600" : "border-crimson/25 bg-crimson-soft/60 text-crimson";
  return (
    <div className={cx("flex items-start gap-3 rounded-xl border", compact ? "px-3 py-2.5" : "px-4 py-3.5", tone)} role="alert">
      <div className="mt-0.5 shrink-0">{offline || untrained ? <ServerCrash size={18} /> : <TriangleAlert size={18} />}</div>
      <div className="min-w-0 flex-1">
        <div className="text-sm font-semibold text-ink">{title}</div>
        <div className="mt-0.5 text-[13px] leading-relaxed text-ink-soft">{body}</div>
      </div>
      {onRetry && (
        <button onClick={onRetry} className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-current/20 bg-white/70 px-2.5 py-1.5 text-xs font-semibold text-ink hover:bg-white">
          <RefreshCw size={13} /> Retry
        </button>
      )}
    </div>
  );
}

/** Wraps the standard loading → error → empty → content flow. */
export function AsyncBlock<T>({
  state,
  skeleton,
  isEmpty,
  empty,
  children,
}: {
  state: { data: T | null; error: unknown; loading: boolean; reload: () => void };
  skeleton: ReactNode;
  isEmpty?: (d: T) => boolean;
  empty?: ReactNode;
  children: (d: T) => ReactNode;
}) {
  if (state.error) return <ErrorBanner error={state.error} onRetry={state.reload} />;
  if (state.loading && !state.data) return <>{skeleton}</>;
  if (!state.data) return <>{skeleton}</>;
  if (isEmpty?.(state.data)) return <>{empty ?? <EmptyState title="No data for this selection" />}</>;
  return <div className={cx("transition-opacity", state.loading && "opacity-60")}>{children(state.data)}</div>;
}

// ---------- Controls ----------

export function Segmented<T extends string | number>({
  value,
  onChange,
  options,
  size = "md",
  ariaLabel,
}: {
  value: T;
  onChange: (v: T) => void;
  options: { value: T; label: ReactNode }[];
  size?: "sm" | "md";
  ariaLabel: string;
}) {
  const focusIndex = Math.max(0, options.findIndex(option => option.value === value));
  return (
    <div className="inline-flex max-w-full flex-wrap gap-0.5 rounded-lg border border-hair bg-chalk p-0.5" role="radiogroup" aria-label={ariaLabel}>
      {options.map((o, index) => (
        <button
          key={String(o.value)}
          type="button"
          role="radio"
          aria-checked={o.value === value}
          tabIndex={index === focusIndex ? 0 : -1}
          onClick={() => onChange(o.value)}
          onKeyDown={event => {
            let next: number;
            switch (event.key) {
              case "ArrowLeft":
              case "ArrowUp":
                next = (index + options.length - 1) % options.length;
                break;
              case "ArrowRight":
              case "ArrowDown":
                next = (index + 1) % options.length;
                break;
              case "Home":
                next = 0;
                break;
              case "End":
                next = options.length - 1;
                break;
              default:
                return;
            }
            event.preventDefault();
            event.currentTarget.parentElement?.querySelectorAll<HTMLButtonElement>("button[role=radio]")[next]?.focus();
            if (options[next].value !== value) onChange(options[next].value);
          }}
          className={cx(
            "rounded-md font-semibold transition-colors focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-turf",
            size === "sm" ? "px-2.5 py-1 text-xs" : "px-3 py-1.5 text-[13px]",
            o.value === value ? "bg-ink text-white shadow-sm" : "text-ink-soft hover:bg-white hover:text-ink",
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function Field({ label, children, className }: { label: string; children: ReactNode; className?: string }) {
  return (
    <label className={cx("flex min-w-0 flex-col gap-1", className)}>
      <span className="text-[11px] font-semibold uppercase tracking-wider text-muted">{label}</span>
      {children}
    </label>
  );
}

export const inputCls =
  "h-9 w-full min-w-0 rounded-md border border-hair bg-white px-2.5 hover:border-[#99aaa2] text-[13px] text-ink outline-none transition focus:border-turf focus:ring-2 focus:ring-turf/15";

export function Select({
  value,
  onChange,
  options,
  placeholder,
  className,
}: {
  value: string;
  onChange: (v: string) => void;
  options: { value: string; label: string }[] | string[];
  placeholder?: string;
  className?: string;
}) {
  const opts = options.map((o) => (typeof o === "string" ? { value: o, label: o } : o));
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)} className={cx(inputCls, "cc-select pr-8", className)}>
      {placeholder !== undefined && <option value="">{placeholder}</option>}
      {opts.map((o) => (
        <option key={o.value} value={o.value}>
          {o.label}
        </option>
      ))}
    </select>
  );
}

export function FilterChips({ filters }: { filters: { label: string; value: string; onClear: () => void }[] }) {
  return (
    <ul aria-label="Active filters" className="flex flex-wrap gap-1.5">
      {filters.map(({ label, value, onClear }) => (
        <li key={label}>
          <button type="button" onClick={onClear} aria-label={`Remove ${label}: ${value}`}
            className="inline-flex max-w-full items-center gap-1.5 rounded-full border border-turf/20 bg-turf-soft/60 px-2 py-1 text-left text-[11px] font-semibold text-turf hover:border-turf">
            <X size={11} aria-hidden="true" className="shrink-0" /> {label}: {value}
          </button>
        </li>
      ))}
    </ul>
  );
}

// ---------- Data display ----------

export function heatTone(pct: number | null | undefined): string {
  if (!isNum(pct)) return "text-muted";
  if (pct >= 85) return "heat-elite font-bold";
  if (pct >= 70) return "heat-good font-semibold";
  if (pct >= 35) return "text-ink";
  if (pct >= 20) return "heat-low";
  return "heat-poor font-medium";
}

/** Percentile among finite values, with ties sharing their midpoint. */
export function percentileRank(values: (number | null | undefined)[], value: number | null | undefined, lowerIsBetter = false): number | null {
  if (!isNum(value)) return null;
  let count = 0;
  let below = 0;
  let tied = 0;
  for (const v of values) {
    if (!isNum(v)) continue;
    count++;
    if (v < value) below++;
    if (v === value) tied++;
  }
  if (!count) return null;
  if (count === 1) return 50;
  const pct = Math.min(100, Math.max(0, 100 * (below + Math.max(0, tied - 1) / 2) / (count - 1)));
  return lowerIsBetter ? 100 - pct : pct;
}

export function HeatCell({ value, percentile, className, showPct = false, align = "right" }: {
  value: ReactNode;
  percentile: number | null | undefined;
  className?: string;
  showPct?: boolean;
  align?: "left" | "right";
}) {
  const pct = isNum(percentile) ? Math.round(percentile) : null;
  return (
    <span title={pct == null ? undefined : `${pct}/100 percentile`} className={cx("num inline-flex min-w-[4.5ch] items-center gap-1.5 rounded px-1.5 py-0.5", align === "left" ? "justify-start" : "justify-end", heatTone(percentile), className)}>
      {value}
      {showPct && pct != null && <small className="text-[10px] font-normal">{pct} pct</small>}
    </span>
  );
}

const TRAJECTORIES: Record<string, { symbol: string; color: string; tone: "turf" | "slate" | "crimson" }> = {
  Rising: { symbol: "↗", color: C.turf, tone: "turf" },
  Peak: { symbol: "●", color: "#0D9488", tone: "turf" },
  Steady: { symbol: "→", color: C.slate, tone: "slate" },
  Declining: { symbol: "↘", color: C.crimson, tone: "crimson" },
};

export interface SparklineProps {
  points: { label?: string | number; value: number | null | undefined }[];
  trend?: string;
  width?: number;
  height?: number;
  color?: string;
  metricLabel?: string;
}

export function Sparkline({ points, trend, width = 76, height = 24, color, metricLabel }: SparklineProps) {
  const values = points.map(point => point.value).filter(isNum);
  if (!values.length) return null;
  const stroke = color ?? (trend && Object.hasOwn(TRAJECTORIES, trend) ? TRAJECTORIES[trend].color : C.slate);
  const low = Math.min(0, ...values);
  const high = Math.max(0, ...values);
  const inset = 3;
  const plotWidth = Math.max(0, width - 2 * inset);
  const plotHeight = Math.max(0, height - 2 * inset);
  const y = (v: number) => high === low ? height / 2 : inset + (high - v) / (high - low) * plotHeight;
  const baseline = y(0);

  const years = points.map(point => Number(/^(\d{4})(?:\s|$)/.exec(String(point.label))?.[1]));
  const bySeason = years.every(Number.isFinite) && years.every((year, i) => i === 0 || year > years[i - 1]);
  const positions = bySeason ? years : points.map((_, i) => i);
  const span = positions[positions.length - 1] - positions[0];
  const segments: { x: number; y: number; title: string }[][] = [];
  let segment: (typeof segments)[number] = [];
  points.forEach(({ label, value }, i) => {
    if (!isNum(value)) {
      segment = [];
      return;
    }
    if (bySeason && i > 0 && years[i] - years[i - 1] > 1) segment = [];
    if (!segment.length) segments.push(segment);
    const x = span === 0 ? width / 2 : inset + (positions[i] - positions[0]) / span * plotWidth;
    const title = [label, metricLabel].filter(part => part != null && part !== "").join(" · ");
    segment.push({ x, y: y(value), title: title ? `${title}: ${value}` : String(value) });
  });

  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img" className="inline-block shrink-0 align-middle">
      <title>{segments.flatMap(part => part.map(point => point.title)).join(" / ")}</title>
      <line x1={inset} x2={width - inset} y1={baseline} y2={baseline} stroke={C.baseline} strokeDasharray="2 2" />
      {segments.map((part, index) => {
        const start = part[0];
        const end = part[part.length - 1];
        const path = part.map(point => `${point.x},${point.y}`).join(" ");
        return (
          <g key={start.x}>
            {part.length > 1 && (
              <>
                <polygon points={`${start.x},${baseline} ${path} ${end.x},${baseline}`} fill={stroke} fillOpacity={0.12} />
                <polyline points={path} fill="none" stroke={stroke} strokeWidth={1.5} strokeLinejoin="round" strokeLinecap="round" />
              </>
            )}
            {part.map((point, pointIndex) => (
              <circle key={point.x} cx={point.x} cy={point.y} r={2.5} fill={stroke} fillOpacity={part.length === 1 || (index === segments.length - 1 && pointIndex === part.length - 1) ? 1 : 0}>
                <title>{point.title}</title>
              </circle>
            ))}
          </g>
        );
      })}
    </svg>
  );
}

const ARCHETYPE_TONES: Record<string, PillTone> = {
  "powerplay enforcer": "amber",
  anchor: "slate",
  "middle-overs engine": "turf",
  finisher: "crimson",
  "new-ball pace": "paceSolid",
  "middle-overs pace": "pace",
  "death specialist": "night",
  "wicket-taking spin": "plum",
  "control spin": "spin",
  "two-way": "up",
  "limited sample": "outline",
};

export function ArchetypeBadge({ label }: { label?: string | null }) {
  if (!label) return null;
  const key = label.trim().toLowerCase();
  const tone = Object.hasOwn(ARCHETYPE_TONES, key) ? ARCHETYPE_TONES[key]
    : /2[- ]way|all[- ]round/i.test(label) ? "up"
    : /finisher/i.test(label) ? "crimson"
    : /death|strangler/i.test(label) ? "night"
    : /spin/i.test(label) ? "spin"
    : /powerplay|enforcer/i.test(label) ? "amber"
    : "slate";
  return <Pill tone={tone}>{label}</Pill>;
}

const VALUE_TIER_TONES: Record<string, PillTone> = {
  Cornerstone: "night",
  "Core Starter": "turf",
  "High-Value Bargain": "up",
  "Role Specialist": "indigo",
  Depth: "outline",
};

export function ValueTierPill({ tier }: { tier?: string | null }) {
  if (!tier) return null;
  return <Pill tone={Object.hasOwn(VALUE_TIER_TONES, tier) ? VALUE_TIER_TONES[tier] : "slate"}>{tier}</Pill>;
}

const AGE_PHASE_TONES: Record<string, PillTone> = { Rising: "pace", Prime: "up", Veteran: "indigo", "Late Career": "amber" };

export function AgePhasePill({ phase }: { phase?: string | null }) {
  if (!phase) return null;
  return <Pill tone={Object.hasOwn(AGE_PHASE_TONES, phase) ? AGE_PHASE_TONES[phase] : "outline"}>{phase}</Pill>;
}

const FORM_TONES: Record<string, PillTone> = { Hot: "up", Steady: "slate", Cold: "pace" };

export function FormPill({ form }: { form?: string | null }) {
  if (!form) return null;
  const label = /^declining$/i.test(form.trim()) ? "Cold" : form;
  return <Pill tone={Object.hasOwn(FORM_TONES, label) ? FORM_TONES[label] : "outline"}>{label}</Pill>;
}

export function TrajectoryBadge({ trajectory, delta }: { trajectory?: string | null; delta?: number | null }) {
  if (!trajectory) return null;
  const style = Object.hasOwn(TRAJECTORIES, trajectory) ? TRAJECTORIES[trajectory] : TRAJECTORIES.Steady;
  return (
    <span title={isNum(delta) ? `Change: ${fmtSigned(delta)}` : undefined}>
      <Pill tone={style.tone}><span aria-hidden="true">{style.symbol}</span>{trajectory}</Pill>
    </span>
  );
}

const PILL_TONES = {
  turf: "bg-turf-soft text-turf-strong border-turf/20",
  crimson: "bg-crimson-soft text-crimson border-crimson/20",
  amber: "bg-amber-soft text-[#75450c] border-amber/30",
  slate: "bg-grid text-ink border-hair",
  ink: "bg-ink text-paper border-ink",
  night: "bg-night text-mint border-night",
  outline: "bg-paper text-muted border-hair",
  pace: "bg-pace-soft text-pace border-pace/25",
  paceSolid: "bg-pace text-paper border-pace",
  spin: "bg-paper text-spin border-spin/35",
  up: "bg-up-soft text-up border-up/25",
  indigo: "bg-indigo-soft text-indigo border-indigo/25",
  plum: "bg-plum-soft text-plum border-plum/25",
};
type PillTone = keyof typeof PILL_TONES;

export function Pill({ children, tone = "slate", className }: { children: ReactNode; tone?: PillTone; className?: string }) {
  return <span className={cx("inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] leading-snug font-bold", PILL_TONES[tone], className)}>{children}</span>;
}

export function Stat({ label, value, sub, accent }: { label: string; value: ReactNode; sub?: ReactNode; accent?: "turf" | "crimson" | "amber" }) {
  const color = accent === "turf" ? "text-turf" : accent === "crimson" ? "text-crimson" : accent === "amber" ? "text-amber" : "text-ink";
  return (
    <div className="stat min-w-0">
      <div className="text-[10px] font-semibold uppercase tracking-wider text-muted">{label}</div>
      <div className={cx("num mt-1.5 text-[clamp(1.12rem,1.75vw,1.55rem)] font-semibold leading-tight tracking-tight", color)}>{value}</div>
      {sub && <div className="mt-1 text-xs leading-snug text-muted">{sub}</div>}
    </div>
  );
}

/** Up/down arrow + signed delta. `goodWhen` decides colour: for economy, lower is good. */
export function Delta({ delta, unit = "", digits = 1, goodWhen = "up" }: { delta: number | null | undefined; unit?: string; digits?: number; goodWhen?: "up" | "down" | "neutral" }) {
  if (!isNum(delta)) return <span className="text-muted">—</span>;
  const flat = Math.abs(delta) < 10 ** -digits / 2;
  const good = goodWhen === "neutral" ? null : goodWhen === "up" ? delta > 0 : delta < 0;
  const color = flat || good === null ? "text-slate-500" : good ? "text-turf" : "text-crimson";
  const Icon = flat ? Minus : delta > 0 ? ArrowUpRight : ArrowDownRight;
  return (
    <span className={cx("num inline-flex items-center gap-0.5 text-xs font-semibold", color)}>
      <Icon size={14} strokeWidth={2.5} />
      {fmtSigned(delta, digits, unit)}
    </span>
  );
}

export type SortDir = "asc" | "desc";

export interface Column<T> {
  key: string;
  label: string;
  render: (row: T) => ReactNode;
  sortValue?: (row: T) => number | string | null | undefined;
  align?: "left" | "right";
  className?: string;
  /** Uses the numeric sort value; "percentile" accepts a value already scaled to 0–100. */
  heat?: "high" | "low" | "percentile";
  /** A row must pass this gate to enter the heat cohort and receive a heat color. */
  minSample?: (row: T) => boolean;
}

export function sortRows<T>(rows: T[], col: Column<T> | undefined, dir: SortDir): T[] {
  if (!col?.sortValue) return rows;
  const f = col.sortValue;
  return [...rows].sort((a, b) => {
    const va = f(a);
    const vb = f(b);
    const na = va === null || va === undefined || (typeof va === "number" && !Number.isFinite(va));
    const nb = vb === null || vb === undefined || (typeof vb === "number" && !Number.isFinite(vb));
    if (na && nb) return 0;
    if (na) return 1;
    if (nb) return -1;
    const cmp = typeof va === "number" && typeof vb === "number" ? va - vb : String(va).localeCompare(String(vb));
    return dir === "asc" ? cmp : -cmp;
  });
}

export function DataTable<T>({
  rows,
  columns,
  rowKey,
  onRowClick,
  initialSort,
  initialDir = "desc",
  maxHeight,
  dense: densityOverride,
  columnPickerId,
  toolbar,
  cohortLabel,
  primaryColumn = columns[0]?.key,
  highlightRow,
  rowLimit,
}: {
  rows: T[];
  columns: Column<T>[];
  rowKey: (row: T, i: number) => string;
  onRowClick?: (row: T) => void;
  initialSort?: string;
  initialDir?: SortDir;
  maxHeight?: string;
  dense?: boolean;
  columnPickerId?: string;
  toolbar?: ReactNode;
  cohortLabel?: string;
  primaryColumn?: string;
  highlightRow?: (row: T) => boolean;
  rowLimit?: number;
}) {
  const { tableDensity, hiddenColumns, setPrefs } = usePrefs();
  const dense = densityOverride ?? tableDensity === "compact";
  const [pickerOpen, setPickerOpen] = useState(false);
  const picker = useRef<HTMLDivElement>(null);
  const menuId = useId();
  useClickOutside(picker, () => { if (pickerOpen) setPickerOpen(false); });
  const hidden = columnPickerId ? hiddenColumns[columnPickerId] ?? [] : [];
  const visible = columns.filter(c => c.key === primaryColumn || !hidden.includes(c.key));
  const updateColumns = (key?: string) => {
    if (!columnPickerId) return;
    setPrefs(p => {
      const current = p.hiddenColumns[columnPickerId] ?? [];
      const next = key === undefined ? [] : current.includes(key) ? current.filter(k => k !== key) : [...current, key];
      return { ...p, hiddenColumns: { ...p.hiddenColumns, [columnPickerId]: next } };
    });
  };
  const [sortKey, setSortKey] = useState<string | undefined>(initialSort);
  const [dir, setDir] = useState<SortDir>(initialDir);
  const col = columns.find((c) => c.key === sortKey);
  const sorted = sortRows(rows, col, dir).slice(0, rowLimit);
  const heatByColumn = useMemo(() => {
    const ranks = new Map<string, Map<T, number>>();
    for (const { key, heat, sortValue, minSample } of columns) {
      if (!heat || !sortValue) continue;
      const eligible: { row: T; value: number }[] = [];
      for (const row of rows) {
        if (minSample && !minSample(row)) continue;
        const value = sortValue(row);
        if (isNum(value)) eligible.push({ row, value });
      }
      if (heat === "percentile") {
        ranks.set(key, new Map(eligible.map(({ row, value }) => [row, value])));
        continue;
      }

      eligible.sort((a, b) => a.value - b.value);
      const columnRanks = new Map<T, number>();
      for (let start = 0; start < eligible.length;) {
        let end = start + 1;
        while (end < eligible.length && eligible[end].value === eligible[start].value) end++;
        const pct = eligible.length === 1 ? 50 : 100 * (start + (end - start - 1) / 2) / (eligible.length - 1);
        const rank = heat === "low" ? 100 - pct : pct;
        for (let i = start; i < end; i++) columnRanks.set(eligible[i].row, rank);
        start = end;
      }
      ranks.set(key, columnRanks);
    }
    return ranks;
  }, [rows, columns]);

  const toggle = (c: Column<T>) => {
    if (!c.sortValue) return;
    if (c.key === sortKey) setDir(dir === "desc" ? "asc" : "desc");
    else {
      setSortKey(c.key);
      setDir("desc");
    }
  };

  return (
    <>
    {(columnPickerId || toolbar) && <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
    {toolbar}
    {columnPickerId && <div ref={picker} className="relative ml-auto w-fit" onKeyDown={e => {
      if (e.key === "Escape") { setPickerOpen(false); picker.current?.querySelector("button")?.focus(); }
    }}>
      <button className="cc-action" aria-controls={menuId} aria-expanded={pickerOpen} onClick={() => setPickerOpen(!pickerOpen)}><Columns3 size={14} />Columns</button>
      {pickerOpen && <div id={menuId} className="absolute right-0 z-10 mt-1 max-h-72 w-48 overflow-y-auto rounded-lg border border-hair bg-white p-2 shadow-lg">
        {columns.map(c => <label key={c.key} className="flex items-center gap-2 rounded px-2 py-1 text-sm hover:bg-chalk">
          <input type="checkbox" className="accent-turf" disabled={c.key === primaryColumn} checked={c.key === primaryColumn || !hidden.includes(c.key)} onChange={() => updateColumns(c.key)} />{c.label || c.key}
        </label>)}
        <button className="mt-1 w-full border-t border-hair pt-2 text-xs font-semibold text-turf" onClick={() => updateColumns()}>Reset columns</button>
      </div>}
    </div>}
    </div>}
    <div className="overflow-auto rounded-xl border border-hair" style={maxHeight ? { maxHeight } : undefined}>
      <table className={cx("score-table tnum w-full border-separate border-spacing-0 text-[13px]", dense && "score-table-dense")}>
        {cohortLabel && <caption className="caption-bottom border-t border-hair bg-chalk px-3 py-1.5 text-left text-xs text-muted">{cohortLabel}</caption>}
        <thead className="sticky top-0 z-[1] bg-[#f1f3ee] shadow-[0_1px_0_#c7d1c9]">
          <tr>
            {visible.map((c) => {
              const active = c.key === sortKey;
              return (
                <th
                  key={c.key}
                  scope="col"
                  className={cx(
                    "whitespace-nowrap border-b border-hair px-3 py-2.5 text-[11px] font-semibold uppercase tracking-wider text-muted",
                    c.align === "right" ? "text-right" : "text-left",
                    c.sortValue && "cursor-pointer select-none hover:text-ink",
                    active && "text-turf",
                    c.className,
                  )}
                  aria-sort={active ? (dir === "asc" ? "ascending" : "descending") : undefined}
                >
                  {c.sortValue ? <button type="button" onClick={() => toggle(c)} className={cx("inline-flex cursor-pointer items-center gap-1", c.align === "right" && "flex-row-reverse")}>
                    {c.label}
                    {active ? dir === "asc" ? <ChevronUp size={12} /> : <ChevronDown size={12} /> : <ArrowUpDown size={11} className="opacity-40" />}
                  </button> : c.label}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {sorted.map((r, i) => (
            <tr
              key={rowKey(r, i)}
              tabIndex={onRowClick ? 0 : undefined}
              onKeyDown={onRowClick ? (event) => {
                if (event.key === "Enter" && event.target === event.currentTarget) onRowClick(r);
              } : undefined}
              onClick={onRowClick ? () => onRowClick(r) : undefined}
              className={cx("bg-white even:bg-chalk/45", highlightRow?.(r) && "favorite-row", onRowClick && "cursor-pointer hover:bg-turf-soft/30")}
            >
              {visible.map((c) => {
                const value = c.render(r);
                const percentile = heatByColumn.get(c.key)?.get(r);
                return (
                  <td key={c.key} className={cx("whitespace-nowrap border-b border-hair/60 px-3", dense ? "py-1.5" : "py-2.5", c.align === "right" ? "num text-right" : "text-left", c.className)}>
                    {c.heat ? <HeatCell value={value} percentile={percentile} align={c.align ?? "left"} className="w-full" /> : value}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div></>
  );
}

export function ChartLegend({ items }: { items: { label: string; color: string; dashed?: boolean }[] }) {
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-ink-soft">
      {items.map((it) => (
        <span key={it.label} className="inline-flex items-center gap-1.5">
          <span className="inline-block h-2.5 w-2.5 rounded-sm" style={it.dashed ? { border: `1.5px dashed ${it.color}` } : { background: it.color }} />
          {it.label}
        </span>
      ))}
    </div>
  );
}
