import { createContext, useContext, useEffect, useState, type ReactNode, type Dispatch, type SetStateAction } from "react";
import type { SimulationEra } from "../types/api";

export const ACTIVE_FRANCHISES = [
  "Chennai Super Kings", "Delhi Capitals", "Gujarat Titans", "Kolkata Knight Riders", "Lucknow Super Giants",
  "Mumbai Indians", "Punjab Kings", "Rajasthan Royals", "Royal Challengers Bengaluru", "Sunrisers Hyderabad",
] as const;

export const ERAS: { value: SimulationEra; label: string }[] = [
  { value: "impact_sub", label: "Impact Sub 2023–26" },
  { value: "pre_impact_sub", label: "Pre-Impact 2008–22" },
  { value: "all_time", label: "All-Time" },
];

export function eraRange(era: SimulationEra) {
  if (era === "impact_sub") return { season_from: "2023", season_to: "2026" };
  if (era === "pre_impact_sub") return { season_from: "2008", season_to: "2022" };
  return { season_from: "", season_to: "" };
}

export interface SavedQuery {
  id: string;
  name: string;
  route: string;
  params: Record<string, string>;
  createdAt: number;
}

interface Preferences {
  favoriteTeam: string;
  defaultEra: SimulationEra;
  tableDensity: "comfortable" | "compact";
  savedQueries: SavedQuery[];
  hiddenColumns: Record<string, string[]>;
}

const defaults: Preferences = { favoriteTeam: "", defaultEra: "all_time", tableDensity: "comfortable", savedQueries: [], hiddenColumns: {} };
const storageKey = "creasecheck.preferences.v1";
function load(): Preferences {
  try {
    const value = JSON.parse(localStorage.getItem(storageKey) ?? "null");
    if (!value) return defaults;
    return {
      favoriteTeam: typeof value.favoriteTeam === "string" ? value.favoriteTeam : "",
      defaultEra: ERAS.some(e => e.value === value.defaultEra) ? value.defaultEra : defaults.defaultEra,
      tableDensity: value.tableDensity === "compact" ? "compact" : "comfortable",
      savedQueries: Array.isArray(value.savedQueries) ? value.savedQueries.filter((q: SavedQuery) =>
        q && typeof q.id === "string" && typeof q.name === "string" && /^#\/(players|statsguru)(\/[^?#]+)?$/.test(q.route) && q.params && typeof q.params === "object") : [],
      hiddenColumns: Object.fromEntries(Object.entries(value.hiddenColumns ?? {}).filter(([, keys]) => Array.isArray(keys) && keys.every(k => typeof k === "string"))),
    } as Preferences;
  } catch { return defaults; }
}

const Context = createContext<(Preferences & { setPrefs: Dispatch<SetStateAction<Preferences>> }) | null>(null);
export function PreferencesProvider({ children }: { children: ReactNode }) {
  const [prefs, setPrefs] = useState(load);
  useEffect(() => {
    try { localStorage.setItem(storageKey, JSON.stringify(prefs)); } catch { /* Storage may be unavailable in private browsing. */ }
  }, [prefs]);
  return <Context.Provider value={{ ...prefs, setPrefs }}>{children}</Context.Provider>;
}
export function usePrefs() {
  const value = useContext(Context);
  if (!value) throw new Error("PreferencesProvider is missing");
  return value;
}

export function stringParams(params: object): Record<string, string> {
  return Object.fromEntries(Object.entries(params).filter(([, v]) => v != null && v !== "").map(([k, v]) => [k, String(v)]));
}

export function savedHref(q: SavedQuery) {
  const search = new URLSearchParams(q.params).toString();
  return q.route + (search ? "?" + search : "");
}
