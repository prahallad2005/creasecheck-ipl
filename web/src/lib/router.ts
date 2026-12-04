import { useEffect, useState } from "react";

/**
 * Minimal hash router: `#/players/abc123?ground=...`.
 * Hash routing keeps deep links working under `vite preview` and any static host
 * without server rewrites, and avoids a router dependency.
 */
export type TabKey = "home" | "fact-check" | "players" | "statsguru" | "matches" | "compare" | "teams" | "impact" | "war-room" | "matchup" | "grounds" | "win-prob" | "simulator" | "moneyball";

export interface Route {
  tab: TabKey;
  /** Path segments after the tab, decoded. */
  rest: string[];
  query: URLSearchParams;
}

const TABS: readonly string[] = ["home", "fact-check", "players", "statsguru", "matches", "compare", "teams", "impact", "war-room", "matchup", "grounds", "win-prob", "simulator", "moneyball"];

/** Workspaces group existing hash routes for the masthead. */
export type HubKey = "home" | "archive" | "lab" | "market" | "simulator" | "desk";

export interface Hub {
  key: HubKey;
  label: string;
  /** The workspace link opens the first route. */
  routes: { tab: TabKey; label: string }[];
}

export const HUBS: Hub[] = [
  { key: "home", label: "Home", routes: [{ tab: "home", label: "Front Page" }] },
  {
    key: "archive",
    label: "Archive",
    routes: [
      { tab: "players", label: "Players" },
      { tab: "teams", label: "Teams" },
      { tab: "grounds", label: "Grounds" },
      { tab: "matches", label: "Matches" },
      { tab: "statsguru", label: "Query" },
    ],
  },
  {
    key: "lab",
    label: "Lab",
    routes: [
      { tab: "impact", label: "Boards" },
      { tab: "matchup", label: "Matchups" },
      { tab: "compare", label: "Compare" },
      { tab: "war-room", label: "War Room" },
      { tab: "win-prob", label: "Win Prob" },
    ],
  },
  { key: "market", label: "Market", routes: [{ tab: "moneyball", label: "Board" }] },
  { key: "simulator", label: "Simulator", routes: [{ tab: "simulator", label: "Match" }] },
  { key: "desk", label: "Desk", routes: [{ tab: "fact-check", label: "Fact-Checker" }] },
];

export function hubOf(tab: TabKey): Hub {
  return HUBS.find((h) => h.routes.some((r) => r.tab === tab)) ?? HUBS[0];
}

export function isRouteHash(hash: string) {
  const tab = /^#\/([^/?#]+)/.exec(hash)?.[1];
  return !!tab && (tab === "matchups" || tab === "lab" || TABS.includes(tab));
}

export function parseHash(hash: string): Route {
  const raw = hash.replace(/^#\/?/, "");
  const queryStart = raw.indexOf("?");
  const path = queryStart < 0 ? raw : raw.slice(0, queryStart);
  const qs = queryStart < 0 ? "" : raw.slice(queryStart + 1);
  const segs = path.split("/").filter(Boolean).map((segment) => {
    try {
      return decodeURIComponent(segment);
    } catch {
      return segment;
    }
  });
  if (segs[0] === "matchups") segs[0] = "matchup";
  if (segs[0] === "lab") segs[0] = "impact";
  const tab = !segs.length ? "home" : TABS.includes(segs[0]) ? segs[0] as TabKey : "fact-check";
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
