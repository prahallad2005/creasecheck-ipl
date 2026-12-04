import type { Phase } from "../types/api";
import { PHASES } from "../types/api";
import { Field, Segmented, Select } from "./ui";

const FIRST_SEASON = 2008;
const LAST_SEASON = 2026;
const YEARS = Array.from({ length: LAST_SEASON - FIRST_SEASON + 1 }, (_, i) => String(LAST_SEASON - i));

export type SeasonWindow = { from: number; to: number } | null;
export type SeasonPreset = { label: string; window: SeasonWindow };

export function windowLabel(window: SeasonWindow) {
  if (!window) return `Career ${FIRST_SEASON}–${LAST_SEASON}`;
  return `IPL ${window.from === window.to ? window.from : `${window.from}–${window.to}`}`;
}

export function windowFromQuery(query: URLSearchParams): SeasonWindow {
  const start = query.get("season_from");
  const end = query.get("season_to");
  if (start === null && end === null) return null;
  const from = start && YEARS.includes(start) ? Number(start) : FIRST_SEASON;
  const to = end && YEARS.includes(end) ? Number(end) : LAST_SEASON;
  return from <= to ? { from, to } : null;
}

export function windowParams(window: SeasonWindow) {
  return { season_from: window?.from, season_to: window?.to };
}

const windowKey = (window: SeasonWindow) => window ? `${window.from}:${window.to}` : "";

export function SeasonControls({ window, onChange, presets }: {
  window: SeasonWindow; onChange: (window: SeasonWindow) => void; presets: SeasonPreset[];
}) {
  const from = window?.from ?? FIRST_SEASON;
  const to = window?.to ?? LAST_SEASON;
  const selected = windowKey(window);
  return (
    <div className="flex flex-wrap items-end gap-x-4 gap-y-2">
      <div className="flex flex-wrap gap-1.5" role="group" aria-label="Timeframe presets">
        {presets.map(({ label, window: preset }) => (
          <button type="button" key={label} aria-pressed={selected === windowKey(preset)}
            onClick={() => onChange(preset)}
            className="rounded-full border border-hair px-3 py-1.5 text-xs font-semibold text-ink-soft hover:border-turf aria-pressed:border-turf aria-pressed:bg-turf aria-pressed:text-white">
            {label}
          </button>
        ))}
      </div>
      <Field label="Single season">
        <Select value={window && from === to ? String(from) : ""} placeholder="Any season" options={YEARS}
          onChange={(value) => value && onChange({ from: Number(value), to: Number(value) })} />
      </Field>
      <div className="flex items-end gap-1.5" role="group" aria-label="Custom season range">
        <Field label="From">
          <Select value={String(from)} options={YEARS}
            onChange={(year) => onChange({ from: Number(year), to: Math.max(Number(year), to) })} />
        </Field>
        <span className="pb-2 text-muted" aria-hidden>–</span>
        <Field label="To">
          <Select value={String(to)} options={YEARS}
            onChange={(year) => onChange({ from: Math.min(Number(year), from), to: Number(year) })} />
        </Field>
      </div>
    </div>
  );
}

export function PhaseControls({ phase, onChange }: { phase?: Phase; onChange: (phase?: Phase) => void }) {
  return <Segmented<Phase | ""> ariaLabel="Innings phase" size="sm" value={phase ?? ""}
    onChange={(value) => onChange(value || undefined)}
    options={[{ value: "", label: "All phases" }, ...PHASES.map((value) => ({ value, label: value }))]} />;
}
