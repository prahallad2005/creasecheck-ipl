import { useEffect, useState } from "react";

/**
 * Minimal hash router: `#/players/abc123?ground=...`.
 * Hash routing keeps deep links working under `vite preview` and any static host
 * without server rewrites, and avoids a router dependency for eleven tabs.
 */
export type TabKey = "fact-check" | "players" | "statsguru" | "matches" | "compare" | "teams" | "impact" | "war-room" | "matchup" | "grounds" | "win-prob" | "simulator" | "moneyball";

export interface Route {
  tab: TabKey;
  /** Path segments after the tab, decoded. */
  rest: string[];
  query: URLSearchParams;
}

const TABS: TabKey[] = ["fact-check", "players", "statsguru", "matches", "compare", "teams", "impact", "war-room", "matchup", "grounds", "win-prob", "simulator", "moneyball"];

/**
 * The header groups the eleven routes into seven hubs. Hubs are presentation only:
 * every `#/tab` URL stays as it was, so old deep links and bookmarks keep working.
 * A hub with more than one route shows a pill sub-bar for switching between them.
 */
export type HubKey = "fact-check" | "players" | "teams" | "analytics" | "moneyball" | "simulator" | "match-lab";

export interface Hub {
  key: HubKey;
  label: string;
  /** The hub tab links to the first route. */
  routes: { tab: TabKey; label: string }[];
}

export const HUBS: Hub[] = [
  { key: "fact-check", label: "Fact-Checker", routes: [{ tab: "fact-check", label: "Fact-Checker" }] },
  {
    key: "players",
    label: "Players",
    routes: [
      { tab: "players", label: "Player Directory" },
      { tab: "statsguru", label: "Statsguru Query" },
      { tab: "compare", label: "Compare & DNA Studio" },
    ],
  },
  {
    key: "teams",
    label: "Teams & Grounds",
    routes: [
      { tab: "teams", label: "Franchises" },
      { tab: "grounds", label: "Grounds & Pitch Evolution" },
    ],
  },
  { key: "analytics", label: "Analytics", routes: [{ tab: "impact", label: "Analytics" }] },
  { key: "moneyball", label: "Moneyball", routes: [{ tab: "moneyball", label: "Moneyball" }] },
  { key: "simulator", label: "Simulator", routes: [{ tab: "simulator", label: "Simulator" }] },
  {
    key: "match-lab",
    label: "Match Lab",
    routes: [
      { tab: "matches", label: "Match Scorecards" },
      { tab: "war-room", label: "War Room & Impact Sub" },
      { tab: "matchup", label: "Matchup Lab" },
      { tab: "win-prob", label: "Win Probability" },
    ],
  },
];

export function hubOf(tab: TabKey): Hub {
  return HUBS.find((h) => h.routes.some((r) => r.tab === tab)) ?? HUBS[0];
}

export function parseHash(hash: string): Route {
  const raw = hash.replace(/^#\/?/, "");
  const [path, qs = ""] = raw.split("?");
  const segs = path.split("/").filter(Boolean).map((s) => decodeURIComponent(s));
  if (segs[0] === "matchups") segs[0] = "matchup";
  const tab = (TABS as string[]).includes(segs[0] ?? "") ? (segs[0] as TabKey) : "fact-check";
  return { tab, rest: tab === segs[0] ? segs.slice(1) : [], query: new URLSearchParams(qs) };
}

export function href(tab: TabKey, rest: string[] = [], query?: Record<string, string | number | undefined | null>): string {
  const path = [tab === "matchup" ? "matchups" : tab, ...rest.map((s) => encodeURIComponent(s))].join("/");
  const qs = new URLSearchParams();
  if (query) for (const [k, v] of Object.entries(query)) if (v !== undefined && v !== null && v !== "") qs.set(k, String(v));
  const q = qs.toString();
  return `#/${path}${q ? `?${q}` : ""}`;
}

export function navigate(tab: TabKey, rest: string[] = [], query?: Record<string, string | number | undefined | null>) {
  const next = href(tab, rest, query);
  if (window.location.hash !== next) window.location.hash = next;
}

/** Update controls in place while preserving navigation history and scroll position. */
export function replaceRoute(tab: TabKey, rest: string[], params: Record<string, string | number | null | undefined>) {
  const next = href(tab, rest, params);
  if (next === window.location.hash) return;
  window.history.replaceState(null, "", next);
  window.dispatchEvent(new Event("routeupdate"));
}

export function useRoute(): Route {
  const [route, setRoute] = useState(() => parseHash(window.location.hash));
  useEffect(() => {
    const onChange = () => {
      setRoute(parseHash(window.location.hash));
      window.scrollTo({ top: 0 });
    };
    window.addEventListener("hashchange", onChange);
    const update = () => setRoute(parseHash(window.location.hash));
    window.addEventListener("routeupdate", update);
    return () => {
      window.removeEventListener("hashchange", onChange);
      window.removeEventListener("routeupdate", update);
    };
  }, []);
  return route;
}
