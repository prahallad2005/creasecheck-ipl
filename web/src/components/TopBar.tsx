import { useEffect, useRef, useState } from "react";
import { BookOpen, ListFilter, SlidersHorizontal, Activity, BadgeIndianRupee, Dices, Flame, Gauge, GitCompareArrows, MapPin, Scale, Shield, Swords, Trophy, Users } from "lucide-react";
import { api } from "../lib/api";
import { fmtInt } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { HUBS, href, hubOf, navigate, type HubKey, type TabKey } from "../lib/router";
import PreferencesDrawer from "./PreferencesDrawer";
import { SearchCombobox } from "./SearchCombobox";
import { cx } from "./ui";

type Icon = typeof Scale;

const HUB_ICONS: Record<HubKey, Icon> = {
  "fact-check": Scale,
  players: Users,
  teams: Trophy,
  analytics: Flame,
  moneyball: BadgeIndianRupee,
  simulator: Dices,
  "match-lab": Swords,
};

const ROUTE_ICONS: Partial<Record<TabKey, Icon>> = {
  players: Users,
  compare: GitCompareArrows,
  statsguru: ListFilter,
  matches: BookOpen,
  teams: Trophy,
  grounds: MapPin,
  "war-room": Shield,
  matchup: Swords,
  "win-prob": Gauge,
};

function CoveragePill() {
  // Re-poll health every 8s until the backend answers, so the pill turns live on its own.
  const health = useAsync((s) => api.health(s), "health");
  useEffect(() => {
    if (!health.error) return;
    const t = setInterval(health.reload, 8000);
    return () => clearInterval(t);
  }, [health.error, health.reload]);

  if (health.error) {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-amber/30 bg-amber-soft/70 px-2.5 py-1 text-[11px] font-semibold text-amber">
        <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-amber" /> API starting…
      </span>
    );
  }
  if (health.data && !health.data.database_ready) {
    return (
      <span className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border border-amber/30 bg-amber-soft/70 px-2.5 py-1 text-[11px] font-semibold text-amber" title="The API is up but the DuckDB file isn't built yet. Run the pipeline first.">
        <span className="h-1.5 w-1.5 rounded-full bg-amber" /> Database not built
      </span>
    );
  }
  const m = health.data?.manifest;
  if (!m) return <span className="skeleton inline-block h-6 w-44 rounded-full" />;
  const seasons = m.seasons ?? [];
  const range = seasons.length ? `${Math.min(...seasons)}–${Math.max(...seasons)}` : "";
  return (
    <span className="inline-flex items-center gap-1.5">
      <span
      className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border border-turf/20 bg-turf-soft/50 px-2.5 py-1 text-[11px] font-semibold text-turf"
      title={`${fmtInt(m.total_deliveries)} deliveries · ${fmtInt(m.total_players)} players · ${fmtInt(m.total_grounds)} grounds · bowling style known for ${m.bowling_style_delivery_coverage_pct}% of balls`}
    >
      <span className="h-1.5 w-1.5 rounded-full bg-turf" />
      <span className="num">{fmtInt(m.total_matches)}</span> Matches
      {range && (
        <>
          {" "}· <span className="num">{range}</span>
        </>
      )}
      </span>
      {health.data && !health.data.models_ready && (
        <span
          className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border border-amber/30 bg-amber-soft/70 px-2.5 py-1 text-[11px] font-semibold text-amber"
          title="Some model files are missing. Raw stats work; model-backed panels (matchup, win probability, impact, War Room) show a notice until training finishes."
        >
          <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-amber" /> Models training
        </span>
      )}
    </span>
  );
}

export function TopBar({ tab }: { tab: TabKey }) {
  const [customizing, setCustomizing] = useState(false);
  const searchRef = useRef<HTMLInputElement>(null);
  const headerRef = useRef<HTMLElement>(null);
  const hub = hubOf(tab);
  const subRoutes = hub.routes.length > 1 ? hub.routes : null;

  // The header grows a row on multi-route hubs and wraps on phones, so its live height is published
  // as --header-h so report links scroll clear of the masthead.
  useEffect(() => {
    const el = headerRef.current;
    if (!el) return;
    const set = () => document.documentElement.style.setProperty("--header-h", `${el.offsetHeight}px`);
    set();
    const ro = new ResizeObserver(set);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const typing = e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement || e.target instanceof HTMLSelectElement;
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        searchRef.current?.focus();
      } else if (e.key === "/" && !typing) {
        e.preventDefault();
        searchRef.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <header ref={headerRef} className="sticky top-0 z-40 border-b border-hair bg-chalk/95 shadow-[0_2px_6px_-4px_#1d352b40] backdrop-blur-xl">
      <div className="relative mx-auto flex max-w-[1320px] flex-wrap items-center gap-x-5 gap-y-2 px-4 py-2.5 sm:px-6 md:py-3.5">
        <a href={href("fact-check")} className="flex shrink-0 items-center gap-2.5">
          <span className="brand-mark flex h-9 w-9 items-center justify-center rounded-md bg-ink">
            <span className="flex -skew-x-6 gap-[3px]">
              <span className="h-4 w-[3px] rounded-sm bg-chalk" />
              <span className="h-4 w-[3px] rounded-sm bg-chalk" />
              <span className="h-4 w-[3px] rounded-sm bg-[#abcf98]" />
            </span>
          </span>
          <span className="text-[23px] font-extrabold tracking-[-.065em] text-ink">
            Crease<span className="text-turf">Check</span>
          </span>
        </a>
        <div className="hidden border-l border-hair pl-5 md:block">
          <CoveragePill />
        </div>
        <div className="min-w-0 flex-1 md:ml-auto md:max-w-[375px]">
          <SearchCombobox
            variant="global"
            inputRef={searchRef}
            placeholder="Search players, teams or grounds…"
            include={["players", "teams", "grounds"]}
            onSelect={(hit) => {
              if (hit.kind === "player") navigate("players", [hit.player.player_id]);
              else if (hit.kind === "team") navigate("teams", [hit.team]);
              else navigate("grounds", [hit.ground.venue_canonical]);
            }}
          />
        </div>
        <button className="cc-action" title="Customize" aria-label="Customize" onClick={() => setCustomizing(true)}><SlidersHorizontal size={15} /><span className="hidden sm:inline">Customize</span></button>
        {customizing && <PreferencesDrawer onClose={() => setCustomizing(false)} />}
      </div>
      {/* Seven hubs fit one row from ~760px up; below that the strip scrolls sideways rather than wrapping. */}
      <nav aria-label="Sections" className="no-scrollbar mx-auto max-w-[1320px] overflow-x-auto border-t border-hair/80 px-1 sm:px-4">
        <ul className="flex min-w-max gap-0.5 sm:gap-2 lg:gap-4">
          {HUBS.map((h) => {
            const Icon = HUB_ICONS[h.key];
            const active = h.key === hub.key;
            return (
              <li key={h.key}>
                <a
                  href={href(h.routes[0].tab)}
                  className={cx(
                    "group relative flex items-center gap-2 whitespace-nowrap px-2.5 py-3 text-[13.5px] font-semibold transition-colors",
                    active ? "text-turf" : "text-ink-soft hover:text-turf",
                  )}
                  aria-current={active ? "page" : undefined}
                >
                  <Icon size={15} className={cx("shrink-0 transition-colors", active ? "text-turf" : "text-muted/80 group-hover:text-ink-soft")} />
                  {h.label}
                  <span className={cx("absolute inset-x-2.5 bottom-0 h-[3px] transition-all", active ? "bg-turf opacity-100" : "bg-hair opacity-0 group-hover:opacity-100")} />
                </a>
              </li>
            );
          })}
          <li className="ml-auto flex items-center pr-2 md:hidden">
            <CoveragePill />
          </li>
        </ul>
      </nav>
      {subRoutes && (
        <div className="border-t border-hair/80 bg-[#f0f3ed]/80">
          <nav aria-label={`${hub.label} views`} className="no-scrollbar mx-auto max-w-[1320px] overflow-x-auto px-4 sm:px-6">
            <ul className="flex min-w-max items-center gap-1.5 py-2">
              {subRoutes.map((r) => {
                const Icon = ROUTE_ICONS[r.tab];
                const active = r.tab === tab;
                return (
                  <li key={r.tab}>
                    <a
                      href={href(r.tab)}
                      aria-current={active ? "page" : undefined}
                      className={cx(
                        "inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-3 py-1 text-[12.5px] font-semibold transition-colors",
                        active ? "border-ink bg-ink text-white shadow-sm" : "border-transparent text-ink-soft hover:border-hair hover:bg-paper hover:text-ink",
                      )}
                    >
                      {Icon && <Icon size={13} className={cx("shrink-0", active ? "text-[#5EEAD4]" : "text-muted")} />}
                      {r.label}
                    </a>
                  </li>
                );
              })}
            </ul>
          </nav>
        </div>
      )}
    </header>
  );
}

export function Footer() {
  return (
    <footer className="mx-auto mt-16 max-w-[1320px] border-t border-hair px-4 py-6 text-xs text-muted sm:px-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="inline-flex items-center gap-1.5">
          <Activity size={13} /> Built on Cricsheet IPL ball-by-ball data. Every number is computed from the unified DuckDB directory.
        </span>
        <span>Claims carry sample sizes and p-values for a reason.</span>
      </div>
    </footer>
  );
}
