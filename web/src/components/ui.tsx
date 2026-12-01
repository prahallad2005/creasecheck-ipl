import { usePrefs } from "../lib/prefs";
import { useClickOutside } from "../lib/hooks";
import { useId, useRef, useState, type ReactNode } from "react";
import { Columns3, ArrowDownRight, ArrowUpDown, ArrowUpRight, ChevronDown, ChevronUp, Minus, RefreshCw, SearchX, ServerCrash, TriangleAlert } from "lucide-react";
import { ApiError } from "../lib/api";
import { isNum } from "../lib/format";

export function cx(...parts: (string | false | null | undefined)[]): string {
  return parts.filter(Boolean).join(" ");
}

// ---------- Chart palette (shared by every Recharts view) ----------

export const C = {
  ink: "#0F172A",
  inkSoft: "#334155",
  muted: "#758484",
  hair: "#D8DED8",
  grid: "#E7EBE5",
  turf: "#0F766E",
  turfLight: "#75A99D",
  crimson: "#B73832",
  amber: "#A06A23",
  slate: "#58676B",
  baseline: "#AFC0BB",
  pace: "#0F766E",
  spin: "#B45309",
};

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

export function Card({ children, className, pad = true }: { children: ReactNode; className?: string; pad?: boolean }) {
  return <div className={cx("min-w-0 rounded-xl border border-hair bg-paper shadow-[0_2px_5px_-3px_#273d3526]", pad && "p-4 sm:p-5", className)}>{children}</div>;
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

export function PageHeader({ eyebrow, title, subtitle, right }: { eyebrow: string; title: ReactNode; subtitle?: ReactNode; right?: ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4 border-b border-hair pb-5">
      <div className="max-w-3xl">
        <div className="eyebrow mb-2">{eyebrow}</div>
        <h1 className="editorial-heading text-[clamp(2rem,4.2vw,3.3rem)] text-ink">{title}</h1>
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
    <div className="inline-flex max-w-full flex-wrap gap-0.5 rounded-lg border border-hair bg-chalk p-0.5" role="radiogroup">
      {options.map((o) => (
        <button
          key={String(o.value)}
          role="radio"
          aria-checked={o.value === value}
          onClick={() => onChange(o.value)}
          className={cx(
            "rounded-md font-semibold transition-colors",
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

// ---------- Data display ----------

export function Pill({ children, tone = "slate", className }: { children: ReactNode; tone?: "turf" | "crimson" | "amber" | "slate" | "ink"; className?: string }) {
  const tones = {
    turf: "bg-turf-soft text-turf border-turf/20",
    crimson: "bg-crimson-soft text-crimson border-crimson/20",
    amber: "bg-amber-soft text-amber border-amber/25",
    slate: "bg-[#f3f5f1] text-ink-soft border-hair",
    ink: "bg-ink text-white border-ink",
  };
  return <span className={cx("inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold", tones[tone], className)}>{children}</span>;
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
  dense: densityOverride,
  columnPickerId,
  primaryColumn = columns[0]?.key,
  highlightRow,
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
  primaryColumn?: string;
  highlightRow?: (row: T) => boolean;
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
    <>
    {columnPickerId && <div ref={picker} className="relative mb-2 w-fit ml-auto" onKeyDown={e => {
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
    <div className="overflow-auto rounded-xl border border-hair" style={maxHeight ? { maxHeight } : undefined}>
      <table className={cx("score-table tnum w-full border-separate border-spacing-0 text-[13px]", dense && "score-table-dense")}>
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
              {visible.map((c) => (
                <td key={c.key} className={cx("whitespace-nowrap border-b border-hair/60 px-3", dense ? "py-1.5" : "py-2.5", c.align === "right" ? "num text-right" : "text-left", c.className)}>
                  {c.render(r)}
                </td>
              ))}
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
