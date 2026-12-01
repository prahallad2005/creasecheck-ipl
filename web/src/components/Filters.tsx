import { useEffect, useId, useState } from "react";
import { ERAS, eraRange } from "../lib/prefs";
import { SaveQuery } from "./SaveQuery";
import { ListFilter, RefreshCw } from "lucide-react";
import { api } from "../lib/api";
import type { MetaFilters, PlayerFilters } from "../types/api";
import { BOWLING_TYPES, PHASES } from "../types/api";
import { Field, Select, inputCls } from "./ui";

// ---------- Shared meta cache ----------

let metaPromise: Promise<MetaFilters> | null = null;

/** `/api/meta/filters` rarely changes, so every page shares one request (retried after a failure). */
export function useMeta(): MetaFilters | null {
  const [meta, setMeta] = useState<MetaFilters | null>(null);
  useEffect(() => {
    let alive = true;
    if (!metaPromise) metaPromise = api.metaFilters();
    metaPromise.then(
      (m) => alive && setMeta(m),
      () => {
        metaPromise = null;
      },
    );
    return () => {
      alive = false;
    };
  }, []);
  return meta;
}

// ---------- Split filters ----------

export interface SplitFilterState {
  ground: string;
  /** "" | "cat:Pace" | "cat:Spin" | "type:<bowling_type>" */
  bowling: string;
  innings: "" | "1" | "2";
  phase: string;
  team: string;
  opposition: string;
  stage: string;
  result: string;
  batter_hand: string;
  over_from: string;
  over_to: string;
  season_from: string;
  season_to: string;
}

export const EMPTY_SPLIT: SplitFilterState = { team: "", opposition: "", stage: "", result: "", batter_hand: "", over_from: "", over_to: "", ground: "", bowling: "", innings: "", phase: "", season_from: "", season_to: "" };

export function toApiFilters(f: SplitFilterState): PlayerFilters {
  return {
    team: f.team || undefined,
    opposition: f.opposition || undefined,
    stage: f.stage || undefined,
    result: f.result || undefined,
    batter_hand: f.batter_hand || undefined,
    over_from: f.over_from ? Number(f.over_from) : undefined,
    over_to: f.over_to ? Number(f.over_to) : undefined,
    ground: f.ground || undefined,
    bowling_category: f.bowling.startsWith("cat:") ? f.bowling.slice(4) : undefined,
    bowling_type: f.bowling.startsWith("type:") ? f.bowling.slice(5) : undefined,
    innings: f.innings ? (Number(f.innings) as 1 | 2) : undefined,
    phase: (f.phase || undefined) as PlayerFilters["phase"],
    season_from: f.season_from ? Number(f.season_from) : undefined,
    season_to: f.season_to ? Number(f.season_to) : undefined,
  };
}

export function filtersFromQuery(q: URLSearchParams): SplitFilterState {
  const state = { ...EMPTY_SPLIT };
  for (const key of Object.keys(state) as (keyof SplitFilterState)[]) {
    if (key !== "innings") state[key] = q.get(key) ?? "";
  }
  const inn = q.get("innings");
  state.innings = inn === "1" || inn === "2" ? inn : "";
  if (q.get("bowling_type")) state.bowling = "type:" + q.get("bowling_type");
  else if (q.get("bowling_category")) state.bowling = "cat:" + q.get("bowling_category");
  return state;
}

export const STAGES = [
  { value: "league", label: "League" }, { value: "playoffs", label: "Playoffs & Finals" }, { value: "final", label: "Final only" },
];
export const RESULTS = [{ value: "won", label: "In wins" }, { value: "lost", label: "In losses" }];
export const OVERS = Array.from({ length: 20 }, (_, i) => String(i + 1));
const advancedKeys = ["team", "opposition", "stage", "result", "batter_hand", "over_from", "over_to"] as const;

export function AdvancedFields({ value, meta, set }: {
  value: SplitFilterState; meta: MetaFilters | null; set: (key: keyof SplitFilterState, v: string) => void;
}) {
  const fields = [
    { key: "team", label: "For team", options: meta?.teams ?? [] },
    { key: "opposition", label: "Opposition", options: meta?.teams ?? [] },
    { key: "stage", label: "Match stage", options: STAGES },
    { key: "result", label: "Result", options: RESULTS },
    { key: "batter_hand", label: "Batter hand", options: meta?.batter_hands ?? ["Right-hand", "Left-hand"] },
    { key: "over_from", label: "From over", options: OVERS.filter(o => !value.over_to || +o <= +value.over_to) },
    { key: "over_to", label: "To over", options: OVERS.filter(o => !value.over_from || +o >= +value.over_from) },
  ] as const;
  return <>{fields.map(f => <Field key={f.key} label={f.label}><Select value={value[f.key]} onChange={v => set(f.key, v)} placeholder="All" options={f.options} /></Field>)}</>;
}

export function EraChips({ value, onChange }: {
  value: Pick<SplitFilterState, "season_from" | "season_to">; onChange: (seasons: typeof value) => void;
}) {
  return <div className="flex flex-wrap gap-1.5">{ERAS.map(era => {
    const range = eraRange(era.value);
    return <button key={era.value} className="cc-action" aria-pressed={value.season_from === range.season_from && value.season_to === range.season_to}
      onClick={() => onChange(range)}>{era.label}</button>;
  })}</div>;
}

export function activeFilterCount(f: SplitFilterState): number {
  return Object.values(f).filter(Boolean).length;
}

export function bowlingOptions(meta: MetaFilters | null) {
  const types = (meta?.bowling_types?.length ? meta.bowling_types : BOWLING_TYPES).filter((t) => t !== "Unknown");
  return [
    { value: "cat:Pace", label: "All Pace" },
    { value: "cat:Spin", label: "All Spin" },
    ...types.map((t) => ({ value: `type:${t}`, label: `· ${t}` })),
  ];
}

export function SplitFilterBar({
  value,
  onChange,
  meta,
  showBowling = true,
  extra,
  save,
}: {
  value: SplitFilterState;
  onChange: (v: SplitFilterState) => void;
  meta: MetaFilters | null;
  showBowling?: boolean;
  extra?: React.ReactNode;
  save?: { route: string; params: Record<string, string> };
}) {
  const set = <K extends keyof SplitFilterState>(k: K, v: SplitFilterState[K]) => onChange({ ...value, [k]: v });
  const seasons = meta?.seasons?.length ? [...meta.seasons].sort((a, b) => a - b) : [];
  const seasonOpts = seasons.map((s) => ({ value: String(s), label: String(s) }));
  const n = activeFilterCount(value);
  const advanced = advancedKeys.filter(k => value[k]).length;
  const [expanded, setExpanded] = useState(advanced > 0);
  const section = useId();
  useEffect(() => { if (advanced) setExpanded(true); }, [advanced]);

  return (
    <><div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-[1.6fr_1.2fr_0.9fr_0.9fr_0.75fr_0.75fr_auto] lg:items-end">
      <Field label="Ground">
        <Select value={value.ground} onChange={(v) => set("ground", v)} placeholder="All grounds" options={meta?.grounds ?? []} />
      </Field>
      {showBowling ? (
        <Field label="Bowling type">
          <Select value={value.bowling} onChange={(v) => set("bowling", v)} placeholder="All bowling" options={bowlingOptions(meta)} />
        </Field>
      ) : (
        <div className="hidden lg:block" />
      )}
      <Field label="Innings">
        <Select
          value={value.innings}
          onChange={(v) => set("innings", v as SplitFilterState["innings"])}
          placeholder="All"
          options={[
            { value: "1", label: "1st Innings" },
            { value: "2", label: "2nd Innings" },
          ]}
        />
      </Field>
      <Field label="Phase">
        <Select value={value.phase} onChange={(v) => set("phase", v)} placeholder="All" options={(meta?.phases?.length ? meta.phases : PHASES) as string[]} />
      </Field>
      <Field label="From">
        {seasonOpts.length ? (
          <Select value={value.season_from} onChange={(v) => set("season_from", v)} placeholder="First" options={seasonOpts.filter(o => !value.season_to || o.value <= value.season_to)} />
        ) : (
          <input className={inputCls} inputMode="numeric" placeholder="2008" value={value.season_from} onChange={(e) => set("season_from", e.target.value.replace(/\D/g, "").slice(0, 4))} />
        )}
      </Field>
      <Field label="To">
        {seasonOpts.length ? (
          <Select value={value.season_to} onChange={(v) => set("season_to", v)} placeholder="Latest" options={seasonOpts.filter(o => !value.season_from || o.value >= value.season_from)} />
        ) : (
          <input className={inputCls} inputMode="numeric" placeholder="2026" value={value.season_to} onChange={(e) => set("season_to", e.target.value.replace(/\D/g, "").slice(0, 4))} />
        )}
      </Field>
      <div className="col-span-2 flex items-end gap-2 sm:col-span-3 lg:col-span-1">
        {extra}
        <button
          onClick={() => onChange(EMPTY_SPLIT)}
          disabled={n === 0}
          className="inline-flex h-9 items-center gap-1.5 whitespace-nowrap rounded-lg border border-hair bg-white px-3 text-xs font-semibold text-ink-soft transition hover:text-ink disabled:opacity-40"
        >
          <RefreshCw size={12} /> Reset{n > 0 ? ` (${n})` : ""}
        </button>
      </div>
    </div>
    <div className="mt-3 flex flex-wrap items-center gap-2">
      <button className="cc-action" aria-controls={section} aria-expanded={expanded} onClick={() => setExpanded(!expanded)}><ListFilter size={14} />More filters{advanced > 0 && <span className="num rounded-full bg-turf-soft px-1.5 text-turf">{advanced}</span>}</button>
      {save && <SaveQuery {...save} label="Save filter" />}
    </div>
    {expanded && <div id={section} className="mt-4 space-y-4 border-t border-hair pt-4">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-7"><AdvancedFields value={value} meta={meta} set={set} /></div>
      <EraChips value={value} onChange={range => onChange({ ...value, ...range })} />
    </div>}
    </>
  );
}
