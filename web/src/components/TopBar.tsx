import { useEffect, useRef } from "react";
import { Activity, BadgeIndianRupee, Dices, Flame, Gauge, GitCompareArrows, MapPin, Scale, Shield, Swords, Trophy, Users } from "lucide-react";
import { api } from "../lib/api";
import { fmtInt } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { href, navigate, type TabKey } from "../lib/router";
import { SearchCombobox } from "./SearchCombobox";
import { cx } from "./ui";

export const TABS: { key: TabKey; label: string; icon: typeof Scale }[] = [
  { key: "fact-check", label: "Fact-Checker", icon: Scale },
  { key: "players", label: "Players", icon: Users },
  { key: "compare", label: "Compare", icon: GitCompareArrows },
  { key: "teams", label: "Teams", icon: Trophy },
  { key: "impact", label: "Impact & Clutch", icon: Flame },
  { key: "war-room", label: "War Room", icon: Shield },
  { key: "matchup", label: "Matchups", icon: Swords },
  { key: "grounds", label: "Grounds", icon: MapPin },
  { key: "win-prob", label: "Win Prob", icon: Gauge },
  { key: "simulator", label: "Simulator", icon: Dices },
  { key: "moneyball", label: "Moneyball", icon: BadgeIndianRupee },
];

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
  const searchRef = useRef<HTMLInputElement>(null);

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
    <header className="sticky top-0 z-40 border-b border-hair bg-chalk/90 backdrop-blur-md">
      <div className="mx-auto flex max-w-[1320px] flex-wrap items-center gap-x-5 gap-y-3 px-4 py-3 sm:px-6">
        <a href={href("fact-check")} className="flex shrink-0 items-center gap-2.5">
          <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-ink">
            <span className="flex gap-[3px]">
              <span className="h-4 w-[3px] rounded-sm bg-chalk" />
              <span className="h-4 w-[3px] rounded-sm bg-chalk" />
              <span className="h-4 w-[3px] rounded-sm bg-[#2DD4BF]" />
            </span>
          </span>
          <span className="text-[17px] font-extrabold tracking-tight text-ink">
            Crease<span className="text-turf">Check</span>
          </span>
        </a>
        <div className="hidden md:block">
          <CoveragePill />
        </div>
        <div className="order-last w-full md:order-none md:ml-auto md:w-[380px] lg:w-[440px]">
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
      </div>
      {/* Ten tabs: on narrow screens the strip scrolls sideways instead of wrapping onto two rows. */}
      <nav className="no-scrollbar mx-auto max-w-[1320px] overflow-x-auto px-1 sm:px-4">
        <ul className="flex min-w-max gap-0 sm:gap-1">
          {TABS.map((t) => {
            const Icon = t.icon;
            const active = t.key === tab;
            return (
              <li key={t.key}>
                <a
                  href={href(t.key)}
                  className={cx(
                    "relative flex items-center gap-1.5 whitespace-nowrap px-2 py-2.5 text-[13px] font-semibold transition-colors xl:px-2.5",
                    active ? "text-ink" : "text-muted hover:text-ink",
                  )}
                  aria-current={active ? "page" : undefined}
                >
                  <Icon size={15} className={cx("shrink-0", active && "text-turf")} />
                  {t.label}
                  {active && <span className="absolute inset-x-2 -bottom-px h-[2px] rounded-full bg-turf" />}
                </a>
              </li>
            );
          })}
          <li className="ml-auto flex items-center pr-2 md:hidden">
            <CoveragePill />
          </li>
        </ul>
      </nav>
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
