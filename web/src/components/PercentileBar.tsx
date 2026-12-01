import type { ReactNode } from "react";
import { Info } from "lucide-react";
import { isNum } from "../lib/format";
import { cx } from "./ui";

/**
 * Savant/FBref-style percentile rows: label, raw value, a 0-100 track and the percentile itself.
 * The number always sits beside the colour, so a reader who can't tell the tiers apart loses nothing.
 */

export interface PercentileTier {
  key: "low" | "mid" | "good" | "elite";
  label: string;
  fill: string;
  text: string;
  pill: string;
}

const TIERS: PercentileTier[] = [
  { key: "low", label: "Below average", fill: "#7e93a1", text: "text-slate-600", pill: "border-slate-200 bg-slate-100" },
  { key: "mid", label: "Around average", fill: "#b69d76", text: "text-[#7A6648]", pill: "border-[#E7DCC8] bg-[#F6F1E7]" },
  { key: "good", label: "Above average", fill: "#419487", text: "text-[#0F766E]", pill: "border-teal-200 bg-teal-50" },
  { key: "elite", label: "Elite", fill: "#11684f", text: "text-white", pill: "border-[#11684f] bg-[#11684f]" },
];

export function percentileTier(p: number): PercentileTier {
  if (p >= 85) return TIERS[3];
  if (p >= 65) return TIERS[2];
  if (p >= 35) return TIERS[1];
  return TIERS[0];
}

function ordinal(n: number): string {
  const v = n % 100;
  if (v >= 11 && v <= 13) return "th";
  return ({ 1: "st", 2: "nd", 3: "rd" } as Record<number, string>)[n % 10] ?? "th";
}

export interface PercentileDatum {
  key: string;
  label: string;
  /** Plain-words explanation, shown on hover/focus of the info mark. */
  description?: string;
  /** Pre-formatted raw value, e.g. "148.2" or "+2.31". */
  value?: ReactNode;
  /** 0-100; null when the player lacks the sample to be ranked on this metric. */
  percentile: number | null | undefined;
  /** Shown in place of the track when there is no percentile. */
  missing?: string;
}

/** The four columns, shared by the header row and every data row so they line up exactly. */
const GRID = "grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1.5 sm:grid-cols-[minmax(128px,190px)_72px_minmax(0,1fr)_52px] sm:gap-x-4";

export function PercentileBar({ label, description, value, percentile, missing, ordinalSuffix = true }: Omit<PercentileDatum, "key"> & { ordinalSuffix?: boolean }) {
  const has = isNum(percentile);
  const p = has ? Math.max(0, Math.min(100, Math.round(percentile))) : 0;
  const tier = has ? percentileTier(p) : null;

  return (
    <div className={cx(GRID, "py-2.5")}>
      <div className="flex min-w-0 items-center gap-1.5">
        <span className="truncate text-[13px] font-semibold text-ink">{label}</span>
        {description && (
          <span className="group relative inline-flex shrink-0" tabIndex={0} aria-label={description}>
            <Info size={12} className="text-muted/70 transition-colors group-hover:text-ink-soft group-focus:text-ink-soft" />
            <span
              role="tooltip"
              className="pointer-events-none absolute bottom-full left-1/2 z-20 mb-2 w-60 -translate-x-1/2 rounded-lg border border-hair bg-paper px-3 py-2 text-[11.5px] font-medium leading-snug text-ink-soft opacity-0 shadow-[0_8px_24px_-12px_rgba(15,23,42,.3)] transition-opacity group-hover:opacity-100 group-focus:opacity-100"
            >
              {description}
            </span>
          </span>
        )}
      </div>

      <div className="num text-right text-[13px] font-semibold text-ink-soft">{value ?? "—"}</div>

      {has ? (
        <div
          className="relative h-[7px] rounded-full bg-[#e6eae4]"
          role="meter"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={p}
          aria-label={`${label}: ${p}${ordinal(p)} percentile`}
        >
          <div className="pct-fill absolute inset-y-0 left-0 rounded-full" style={{ width: `${p}%`, background: tier!.fill }} />
          <span className="absolute top-1/2 z-[1] h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-paper shadow-sm" style={{ left: `${p}%`, background: tier!.fill }} />
          {/* Median and elite reference ticks sit above the fill so they read against any colour. */}
          <span className="absolute -inset-y-[2px] left-1/2 w-px bg-ink/25" aria-hidden />
          <span className="absolute -inset-y-[2px] left-[85%] w-px bg-ink/25" aria-hidden />
        </div>
      ) : (
        <div className="flex h-[10px] items-center rounded-full border border-dashed border-hair px-2 text-[10.5px] leading-none text-muted">
          <span className="truncate">{missing ?? "Not enough balls to rank"}</span>
        </div>
      )}

      <div className="flex justify-end">
        {has ? (
          <span
            className={cx("num inline-flex min-w-[44px] justify-center rounded-full border px-1.5 py-0.5 text-[12px] font-bold leading-tight", tier!.pill, tier!.text)}
            title={`${p}${ordinal(p)} percentile · ${tier!.label}`}
          >
            {p}
            {ordinalSuffix && <span className="text-[9.5px] font-semibold opacity-80">{ordinal(p)}</span>}
          </span>
        ) : (
          <span className="num inline-flex min-w-[44px] justify-center text-[12px] text-muted">—</span>
        )}
      </div>
    </div>
  );
}

export function PercentileLegend({ className }: { className?: string }) {
  return (
    <div className={cx("flex flex-wrap items-center gap-x-3.5 gap-y-1 text-[11px] text-muted", className)}>
      {TIERS.map((t, i) => (
        <span key={t.key} className="inline-flex items-center gap-1.5">
          <span className="inline-block h-2 w-3.5 rounded-full" style={{ background: t.fill }} />
          {t.label} <span className="num">{["0–34", "35–64", "65–84", "85+"][i]}</span>
        </span>
      ))}
      <span className="inline-flex items-center gap-1.5">
        <span className="inline-block h-3 w-px bg-ink/30" /> ticks at 50th (median) and 85th (elite)
      </span>
    </div>
  );
}

export function PercentileGroup({
  rows,
  title,
  valueHeader = "Value",
  peerHeader = "Percentile vs peers",
  footer,
  legend = true,
  className,
}: {
  rows: PercentileDatum[];
  title?: ReactNode;
  valueHeader?: string;
  peerHeader?: string;
  footer?: ReactNode;
  legend?: boolean;
  className?: string;
}) {
  return (
    <div className={className}>
      {title && <div className="mb-1 text-[12px] font-bold uppercase tracking-wider text-ink-soft">{title}</div>}
      <div className={cx(GRID, "hidden border-b border-hair pb-1.5 text-[10.5px] font-semibold uppercase tracking-wider text-muted sm:grid")}>
        <span>Metric</span>
        <span className="text-right">{valueHeader}</span>
        <span className="relative pb-4">
          {peerHeader}
          <span className="num absolute bottom-0 left-1/2 -translate-x-1/2 font-medium normal-case tracking-normal text-muted/80 max-lg:hidden">50</span>
          <span className="num absolute bottom-0 left-[85%] -translate-x-1/2 font-medium normal-case tracking-normal text-muted/80 max-lg:hidden">85</span>
        </span>
        <span className="text-right">Pctl</span>
      </div>
      <div className="divide-y divide-hair/60">
        {rows.map(({ key, ...r }) => (
          <PercentileBar key={key} {...r} />
        ))}
      </div>
      {(legend || footer) && (
        <div className="mt-3 space-y-1.5 border-t border-hair pt-3">
          {legend && <PercentileLegend />}
          {footer && <div className="text-[11.5px] leading-relaxed text-muted">{footer}</div>}
        </div>
      )}
    </div>
  );
}
