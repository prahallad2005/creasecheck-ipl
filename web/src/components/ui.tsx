import { useState, type ReactNode } from "react";
import { ArrowDownRight, ArrowUpDown, ArrowUpRight, ChevronDown, ChevronUp, Minus, RefreshCw, SearchX, ServerCrash, TriangleAlert } from "lucide-react";
import { ApiError } from "../lib/api";
import { isNum } from "../lib/format";

export function cx(...parts: (string | false | null | undefined)[]): string {
  return parts.filter(Boolean).join(" ");
}

// ---------- Chart palette (shared by every Recharts view) ----------

export const C = {
  ink: "#0F172A",
  inkSoft: "#334155",
  muted: "#94A3B8",
  hair: "#E2E8F0",
  grid: "#EDEBE4",
  turf: "#0F766E",
  turfLight: "#5EAAA0",
  crimson: "#DC2626",
  amber: "#D97706",
  slate: "#64748B",
  baseline: "#CBD5E1",
  pace: "#0F766E",
  spin: "#B45309",
};

export const axisProps = {
  stroke: C.muted,
  tick: { fill: "#64748B", fontSize: 11, fontFamily: "JetBrains Mono, monospace" },
  tickLine: false,
  axisLine: { stroke: C.hair },
} as const;

export const tooltipProps = {
  contentStyle: {
    background: "#fff",
    border: `1px solid ${C.hair}`,
    borderRadius: 10,
    boxShadow: "0 8px 24px -12px rgba(15,23,42,.25)",
    fontSize: 12,
    fontFamily: "Plus Jakarta Sans, sans-serif",
  },
  labelStyle: { color: C.ink, fontWeight: 600, marginBottom: 4 },
  itemStyle: { padding: 0, fontVariantNumeric: "tabular-nums" as const },
  cursor: { fill: "rgba(15,23,42,0.04)" },
};

// ---------- Layout ----------

export function Card({ children, className, pad = true }: { children: ReactNode; className?: string; pad?: boolean }) {
  return <div className={cx("rounded-2xl border border-hair/90 bg-paper shadow-[0_1px_2px_rgba(15,23,42,0.04),0_8px_24px_-18px_rgba(15,23,42,0.18)]", pad && "p-5", className)}>{children}</div>;
}

export function SectionTitle({ title, subtitle, icon, right }: { title: string; subtitle?: ReactNode; icon?: ReactNode; right?: ReactNode }) {
  return (
    <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
      <div>
        <h3 className="flex items-center gap-2 text-[15px] font-bold tracking-tight text-ink">
          {icon && <span className="text-turf">{icon}</span>}
          {title}
        </h3>
        {subtitle && <p className="mt-0.5 text-[13px] text-muted">{subtitle}</p>}
      </div>
      {right}
    </div>
  );
}

export function PageHeader({ eyebrow, title, subtitle, right }: { eyebrow: string; title: ReactNode; subtitle?: ReactNode; right?: ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div className="max-w-2xl">
        <div className="mb-1.5 text-[11px] font-semibold uppercase tracking-[0.16em] text-turf">{eyebrow}</div>
        <h1 className="text-[28px] font-extrabold leading-tight tracking-tight text-ink sm:text-[32px]">{title}</h1>
        {subtitle && <p className="mt-2 text-[15px] leading-relaxed text-ink-soft">{subtitle}</p>}
      </div>
      {right}
    </div>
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
}: {
  value: T;
  onChange: (v: T) => void;
  options: { value: T; label: ReactNode }[];
  size?: "sm" | "md";
}) {
  return (
    <div className="inline-flex rounded-lg border border-hair bg-chalk p-0.5" role="radiogroup">
      {options.map((o) => (
        <button
          key={String(o.value)}
          role="radio"
          aria-checked={o.value === value}
          onClick={() => onChange(o.value)}
          className={cx(
            "rounded-md font-semibold transition-colors",
            size === "sm" ? "px-2.5 py-1 text-xs" : "px-3 py-1.5 text-[13px]",
            o.value === value ? "bg-ink text-white shadow-sm" : "text-ink-soft hover:text-ink",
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
  "h-9 w-full min-w-0 rounded-lg border border-hair bg-white px-2.5 text-[13px] text-ink outline-none transition focus:border-turf focus:ring-2 focus:ring-turf/15";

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
    <select value={value} onChange={(e) => onChange(e.target.value)} className={cx(inputCls, "pr-7", className)}>
      {placeholder !== undefined && <option value="">{placeholder}</option>}
      {opts.map((o) => (
        <option key={o.value} value={o.value}>
          {o.label}
        </option>
      ))}
    </select>
  );
}

// ---------- Data display ----------

export function Pill({ children, tone = "slate", className }: { children: ReactNode; tone?: "turf" | "crimson" | "amber" | "slate" | "ink"; className?: string }) {
  const tones = {
    turf: "bg-turf-soft text-turf border-turf/20",
    crimson: "bg-crimson-soft text-crimson border-crimson/20",
    amber: "bg-amber-soft text-amber border-amber/25",
    slate: "bg-slate-100 text-slate-600 border-slate-200",
    ink: "bg-ink text-white border-ink",
  };
  return <span className={cx("inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold", tones[tone], className)}>{children}</span>;
}

export function Stat({ label, value, sub, accent }: { label: string; value: ReactNode; sub?: ReactNode; accent?: "turf" | "crimson" | "amber" }) {
  const color = accent === "turf" ? "text-turf" : accent === "crimson" ? "text-crimson" : accent === "amber" ? "text-amber" : "text-ink";
  return (
    <div className="min-w-0">
      <div className="truncate text-[11px] font-semibold uppercase tracking-wider text-muted">{label}</div>
      <div className={cx("num mt-1 text-[22px] font-semibold leading-none", color)}>{value}</div>
      {sub && <div className="mt-1 truncate text-xs text-muted">{sub}</div>}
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
      {delta > 0 ? "+" : ""}
      {delta.toFixed(digits)}
      {unit}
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
  dense,
}: {
  rows: T[];
  columns: Column<T>[];
  rowKey: (row: T, i: number) => string;
  onRowClick?: (row: T) => void;
  initialSort?: string;
  initialDir?: SortDir;
  maxHeight?: string;
  dense?: boolean;
}) {
  const [sortKey, setSortKey] = useState<string | undefined>(initialSort);
  const [dir, setDir] = useState<SortDir>(initialDir);
  const col = columns.find((c) => c.key === sortKey);
  const sorted = sortRows(rows, col, dir);

  const toggle = (c: Column<T>) => {
    if (!c.sortValue) return;
    if (c.key === sortKey) setDir(dir === "desc" ? "asc" : "desc");
    else {
      setSortKey(c.key);
      setDir("desc");
    }
  };

  return (
    <div className="overflow-auto rounded-xl border border-hair" style={maxHeight ? { maxHeight } : undefined}>
      <table className="tnum w-full border-collapse text-[13px]">
        <thead className="sticky top-0 z-[1] bg-chalk">
          <tr>
            {columns.map((c) => {
              const active = c.key === sortKey;
              return (
                <th
                  key={c.key}
                  onClick={() => toggle(c)}
                  className={cx(
                    "whitespace-nowrap border-b border-hair px-3 py-2.5 text-[11px] font-semibold uppercase tracking-wider text-muted",
                    c.align === "right" ? "text-right" : "text-left",
                    c.sortValue && "cursor-pointer select-none hover:text-ink",
                    active && "text-ink",
                  )}
                  aria-sort={active ? (dir === "asc" ? "ascending" : "descending") : undefined}
                >
                  <span className={cx("inline-flex items-center gap-1", c.align === "right" && "flex-row-reverse")}>
                    {c.label}
                    {c.sortValue && (active ? dir === "asc" ? <ChevronUp size={12} /> : <ChevronDown size={12} /> : <ArrowUpDown size={11} className="opacity-40" />)}
                  </span>
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {sorted.map((r, i) => (
            <tr
              key={rowKey(r, i)}
              onClick={onRowClick ? () => onRowClick(r) : undefined}
              className={cx("border-b border-hair/70 last:border-0 bg-white", onRowClick && "cursor-pointer hover:bg-turf-soft/30")}
            >
              {columns.map((c) => (
                <td key={c.key} className={cx("whitespace-nowrap px-3", dense ? "py-1.5" : "py-2.5", c.align === "right" ? "num text-right" : "text-left", c.className)}>
                  {c.render(r)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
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
