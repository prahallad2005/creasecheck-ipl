import { useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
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
  season_from: string;
  season_to: string;
}

export const EMPTY_SPLIT: SplitFilterState = { ground: "", bowling: "", innings: "", phase: "", season_from: "", season_to: "" };

export function toApiFilters(f: SplitFilterState): PlayerFilters {
  return {
    ground: f.ground || undefined,
    bowling_category: f.bowling.startsWith("cat:") ? f.bowling.slice(4) : undefined,
    bowling_type: f.bowling.startsWith("type:") ? f.bowling.slice(5) : undefined,
    innings: f.innings ? (Number(f.innings) as 1 | 2) : undefined,
    phase: (f.phase || undefined) as PlayerFilters["phase"],
    season_from: f.season_from ? Number(f.season_from) : undefined,
    season_to: f.season_to ? Number(f.season_to) : undefined,
  };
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
}: {
  value: SplitFilterState;
  onChange: (v: SplitFilterState) => void;
  meta: MetaFilters | null;
  showBowling?: boolean;
  extra?: React.ReactNode;
}) {
  const set = <K extends keyof SplitFilterState>(k: K, v: SplitFilterState[K]) => onChange({ ...value, [k]: v });
  const seasons = meta?.seasons?.length ? [...meta.seasons].sort((a, b) => a - b) : [];
  const seasonOpts = seasons.map((s) => ({ value: String(s), label: String(s) }));
  const n = activeFilterCount(value);

  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-[1.6fr_1.2fr_0.9fr_0.9fr_0.75fr_0.75fr_auto] lg:items-end">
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
          <Select value={value.season_from} onChange={(v) => set("season_from", v)} placeholder="First" options={seasonOpts} />
        ) : (
          <input className={inputCls} inputMode="numeric" placeholder="2008" value={value.season_from} onChange={(e) => set("season_from", e.target.value.replace(/\D/g, "").slice(0, 4))} />
        )}
      </Field>
      <Field label="To">
        {seasonOpts.length ? (
          <Select value={value.season_to} onChange={(v) => set("season_to", v)} placeholder="Latest" options={seasonOpts} />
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
  );
}
