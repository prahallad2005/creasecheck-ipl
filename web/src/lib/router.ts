import { useEffect, useState } from "react";

/**
 * Minimal hash router: `#/players/abc123?ground=...`.
 * Hash routing keeps deep links working under `vite preview` and any static host
 * without server rewrites, and avoids a router dependency for ten tabs.
 */
export type TabKey = "fact-check" | "players" | "compare" | "teams" | "impact" | "war-room" | "matchup" | "grounds" | "win-prob" | "simulator" | "moneyball";

export interface Route {
  tab: TabKey;
  /** Path segments after the tab, decoded. */
  rest: string[];
  query: URLSearchParams;
}

const TABS: TabKey[] = ["fact-check", "players", "compare", "teams", "impact", "war-room", "matchup", "grounds", "win-prob", "simulator", "moneyball"];

export function parseHash(hash: string): Route {
  const raw = hash.replace(/^#\/?/, "");
  const [path, qs = ""] = raw.split("?");
  const segs = path.split("/").filter(Boolean).map((s) => decodeURIComponent(s));
  const tab = (TABS as string[]).includes(segs[0] ?? "") ? (segs[0] as TabKey) : "fact-check";
  return { tab, rest: tab === segs[0] ? segs.slice(1) : [], query: new URLSearchParams(qs) };
}

export function href(tab: TabKey, rest: string[] = [], query?: Record<string, string | number | undefined | null>): string {
  const path = [tab, ...rest.map((s) => encodeURIComponent(s))].join("/");
  const qs = new URLSearchParams();
  if (query) for (const [k, v] of Object.entries(query)) if (v !== undefined && v !== null && v !== "") qs.set(k, String(v));
  const q = qs.toString();
  return `#/${path}${q ? `?${q}` : ""}`;
}

export function navigate(tab: TabKey, rest: string[] = [], query?: Record<string, string | number | undefined | null>) {
  const next = href(tab, rest, query);
  if (window.location.hash !== next) window.location.hash = next;
}

export function useRoute(): Route {
  const [route, setRoute] = useState(() => parseHash(window.location.hash));
  useEffect(() => {
    const onChange = () => {
      setRoute(parseHash(window.location.hash));
      window.scrollTo({ top: 0 });
    };
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return route;
}
