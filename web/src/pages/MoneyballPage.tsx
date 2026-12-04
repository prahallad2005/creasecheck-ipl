import { ScatterCallouts, spotlightPoints } from "../components/ScatterCallouts";
﻿import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { ArrowRight, Plus, Search, X } from "lucide-react";
import { CartesianGrid, Cell, Line, LineChart, ResponsiveContainer, Scatter, ScatterChart, Tooltip, XAxis, YAxis } from "recharts";
import AuctionRoomView, { PhaseDna, action, cr, handoffXI, phaseLabels, type ValuationLens } from "../components/AuctionRoomView";
import { DRAFTED_ROSTER_KEY } from "../lib/auction";
import { ReadStrip } from "../components/ReadStrip";
import { SearchCombobox } from "../components/SearchCombobox";
import { ShareCardButton } from "../components/ShareCardButton";
import {
  AgePhasePill, ArchetypeBadge, AsyncBlock, C, Card, ChartLegend, DataTable, Delta, EmptyState, ErrorBanner,
  Field, FormPill, HeatCell, PageHeader, Pill, SectionTitle, Segmented, Select, SkeletonCard, SkeletonRows, Sparkline,
  ValueTierPill, axisProps, cx, franchiseColor, inputCls, tooltipProps, type Column,
} from "../components/ui";
import { api } from "../lib/api";
import { fmtCount, fmtNum, fmtPct, fmtProb, fmtSigned, isNum, shortVenue } from "../lib/format";
import { useAsync, useDebounced } from "../lib/hooks";
import { usePrefs } from "../lib/prefs";
import { href, isRouteHash, navigate, parseHash, replaceRoute, useRoute, type Route } from "../lib/router";
import { auctionAvailability, hasIplHistory } from "../lib/roster";
import type {
  DefaultSquad, JevScenarioResponse, MoneyballAvailability, MoneyballRole, RosterEvalResponse, RosterReplacementConstraints, RosterXiPlayer,
  SeasonWarPoint, TwinPlayer, WarRow, MoneyballTwinsResponse,
} from "../types/api";

const STUDIOS = [
  { value: "board", label: "Market Board" },
  { value: "twins", label: "Style Twins & Replacements" },
  { value: "roster", label: "Cap & Roster Builder" },
  { value: "auction", label: "IPL Auction Room" },
] as const;
type Studio = (typeof STUDIOS)[number]["value"];
type QueryPatch = Record<string, string | number | null | undefined>;
type SetQuery = (patch: QueryPatch) => void;
type ValuedPlayer = Pick<RosterXiPlayer, "recent_fair_cr" | "recent_war_per_season"> &
  Partial<Pick<RosterXiPlayer, "win_now_fair_cr" | "projected_3yr_war">> & { win_now_war?: number };
type ScoutedPlayer = (WarRow | RosterXiPlayer) & ValuedPlayer;
const BUMRAH = "462411b3";
const MI = "Mumbai Indians";
const WINS_THRESHOLD = 0.005;
const MARKET_POOL_LIMIT = 1000;

const label = (player: { display_name?: string; full_name: string }) => player.display_name || player.full_name;
const war = (player: ValuedPlayer, lens: ValuationLens) => lens === "3yr" ? player.projected_3yr_war : player.win_now_war ?? player.recent_war_per_season;
const fair = (player: ValuedPlayer, lens: ValuationLens) => lens === "3yr" ? player.recent_fair_cr : player.win_now_fair_cr;
const warLabel = (lens: ValuationLens) => lens === "3yr" ? "Projected 3-year WAR" : "Win-now WAR";
const normalizeWins = (delta: number) => Math.abs(delta) < WINS_THRESHOLD ? 0 : delta;
const history = (points?: SeasonWarPoint[]) => (points ?? []).map(point => ({ label: point.season, value: point.war }));
const range = (lo?: number | null, hi?: number | null, digits = 2) => isNum(lo) && isNum(hi) ? `${fmtNum(lo, digits)}–${fmtNum(hi, digits)}` : null;
const REPLACEMENT_PARAMS = ["max_cr", "remove_player_id", "role", "nationality", "overseas", "specialty", "phase", "strategy"];
const clearReplacement = Object.fromEntries(REPLACEMENT_PARAMS.map(key => [key, null]));
const STUDIO_PARAMS: Record<Studio, string[]> = {
  board: ["player", "player_id", "role", "nationality", "preset", "q", "view", "max_cr", "max_age", "archetype", "page", "curve"],
  twins: ["player", "player_id", "twins", "domestic_only", "max_cr", "sort"],
  roster: ["team", ...REPLACEMENT_PARAMS],
  auction: ["team"],
};

export default function MoneyballPage({ route }: { route?: Route } = {}) {
  const fallback = useRoute();
  const current = route ?? fallback;
  const latestRoute = useRef(current);
  latestRoute.current = current;
  const view = current.query.get("tab") ?? current.query.get("mode");
  const studio: Studio = STUDIOS.find(item => item.value === view)?.value ?? "board";
  const lens: ValuationLens = current.query.get("lens") === "1yr" ? "1yr" : "3yr";
  const player = current.query.get("player") ?? current.query.get("player_id") ?? "";
  const team = current.query.get("team") ?? "";
  const { favoriteTeam } = usePrefs();
  const [stagedPlayer, setStagedPlayer] = useState<TwinPlayer | null>(null);
  const [rosters, setRosters] = useState<RosterBook>(() => {
    try { return JSON.parse(sessionStorage.getItem("creasecheck:roster_book_v1") ?? "{}") as RosterBook; }
    catch { return {}; }
  });
  const draftHandoff = current.query.get("handoff");
  useEffect(() => {
    if (studio !== "roster" || draftHandoff !== "auction") return;
    try {
      const draft = JSON.parse(sessionStorage.getItem(DRAFTED_ROSTER_KEY) ?? "null") as {
        team: string; ids: string[]; prices: DraftPrices; createdAt: number; auctionBalance?: AuctionBalance;
      } | null;
      if (!draft || draft.team !== team || draft.ids.length !== 11 || new Set(draft.ids).size !== 11) return;
      setRosters(book => book[team]?.draftedAt === draft.createdAt ? book : ({
        ...book, [team]: { xi: { ids: draft.ids, impact: null, impactFor: null }, history: [],
          prices: draft.prices, draftedAt: draft.createdAt, auctionBalance: draft.auctionBalance },
      }));
    } catch { /* A stale handoff leaves the selected franchise available. */ }
  }, [studio, draftHandoff, team]);
  useEffect(() => {
    try { sessionStorage.setItem("creasecheck:roster_book_v1", JSON.stringify(rosters)); }
    catch { /* The editor works without browser storage. */ }
  }, [rosters]);
  const board = useAsync(signal => api.moneyballWar({ limit: MARKET_POOL_LIMIT, min_balls: 0 }, signal), "flagship-moneyball-war", studio !== "auction");
  const squads = useAsync(signal => api.moneyballSquads(signal), "moneyball-squads", studio === "board" || studio === "roster");
  const boardPlayers = board.data?.players ?? [];
  const changeQuery: SetQuery = patch => {
    const tab = STUDIOS.find(item => item.value === patch.tab)?.value ?? studio;
    const existing = Object.fromEntries(latestRoute.current.query);
    const shared = tab === studio ? STUDIO_PARAMS[tab] : tab === "roster" || tab === "auction" ? ["team"] : [];
    const preserved = Object.fromEntries(["lens", ...shared].map(key => [key, existing[key]]));
    const next = { ...preserved, ...patch, tab };
    if (tab === studio) replaceRoute("moneyball", [], next);
    else navigate("moneyball", [], next);
  };
  const twins = (id: string, mode?: "cheaper") => changeQuery({ tab: "twins", player: id, player_id: null, ...(mode ? { twins: mode } : {}) });
  const squadsData = squads.data?.squads;
  const selectedSquad = squadsData?.[team] ?? squadsData?.[favoriteTeam] ?? squadsData?.[MI];
  const setTeam = (value: string) => {
    const previous = latestRoute.current.query.get("team") ?? selectedSquad?.team;
    changeQuery({ team: value, ...(value === previous ? {} : clearReplacement) });
  };

  return (
    <div className="min-w-0">
      <PageHeader eyebrow="Market · Moneyball 2.0" title="The IPL front office" compact right={
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className="text-[11px] font-semibold text-muted">Valuation lens</span>
          <Segmented ariaLabel="Valuation lens" size="sm" value={lens} onChange={value => changeQuery({ lens: value })} options={[{ value: "3yr", label: "3-Yr Auction" }, { value: "1yr", label: "Win-Now" }]} />
        </div>
      } />
      <nav aria-label="Moneyball studios" className="mb-4 grid grid-cols-2 items-stretch gap-1 rounded-xl border border-hair bg-paper p-1 md:grid-cols-4">
        {STUDIOS.map(item => <button type="button" key={item.value} aria-current={studio === item.value ? "page" : undefined}
          onClick={() => changeQuery({ tab: item.value })}
          className={cx("min-h-10 rounded-lg px-2 py-1.5 text-xs font-bold transition-colors sm:text-sm", studio === item.value ? "bg-turf-soft text-turf-strong" : "text-ink-soft hover:bg-chalk hover:text-turf-strong")}>
          {item.label}
        </button>)}
      </nav>
      {studio === "board" && <AsyncBlock state={board} skeleton={<SkeletonCard height="h-80" />}>
        {data => <MarketBoard rows={data.players} squads={squadsData} query={current.query} setQuery={changeQuery} lens={lens} player={player} onTwins={twins} />}
      </AsyncBlock>}
      {studio === "twins" && <TwinsStudio players={boardPlayers} player={player || BUMRAH} lens={lens} query={current.query} setQuery={changeQuery} onTarget={twins}
        onRoster={candidate => { setStagedPlayer(candidate); changeQuery({ tab: "roster" }); }} />}
      {studio === "roster" && <AsyncBlock state={squads} skeleton={<SkeletonCard height="h-80" />}>
        {data => selectedSquad ? <RosterStudio squad={selectedSquad} squads={data.squads} market={boardPlayers} onTeam={setTeam} lens={lens}
          query={current.query} setQuery={changeQuery} rosters={rosters} setRosters={setRosters} staged={stagedPlayer}
          onClearStaged={() => setStagedPlayer(null)} /> : <EmptyState title="No franchise squads are available" />}
      </AsyncBlock>}
      {studio === "auction" && <AuctionRoomView team={team} favoriteTeam={favoriteTeam} onTeam={setTeam} lens={lens} />}
    </div>
  );
}

const ROLES: { value: "all" | MoneyballRole; label: string }[] = [
  { value: "all", label: "All" }, { value: "Batter", label: "Batters" },
  { value: "Bowler", label: "Bowlers" }, { value: "All-Rounder", label: "All-Rounders" },
];
const NATIONALITIES = [{ value: "all", label: "All" }, { value: "india", label: "Indian" }, { value: "overseas", label: "Overseas" }];
const PRESETS: { id: string; title: string; match: (row: WarRow, lens: ValuationLens) => boolean }[] = [
  { id: "under-6", title: "Under ₹6 Cr Gems", match: (row, lens) => isNum(fair(row, lens)) && fair(row, lens)! < 6 && (war(row, lens) ?? 0) > 0 },
  { id: "u24", title: "U-24 Risers", match: row => isNum(row.age) && row.age < 24 && (row.age_phase === "Rising" || row.trajectory === "Rising" || row.form_trend === "Hot") },
  { id: "indian-death", title: "Indian Death Bowlers", match: row => !row.is_overseas && row.country === "India" && /death/i.test(`${row.archetype} ${row.specialty}`) && row.primary_role !== "Batter" },
  { id: "overseas-finishers", title: "Overseas Finishers", match: row => row.is_overseas && /finisher|death hitter|death bat/i.test(`${row.archetype} ${row.specialty}`) && row.primary_role !== "Bowler" },
];
const searchText = (row: { full_name: string; display_name?: string; archetype?: string; country?: string }) =>
  `${row.display_name ?? ""} ${row.full_name} ${row.archetype ?? ""} ${row.country ?? ""}`.toLowerCase();
const valueRate = (row: WarRow, lens: ValuationLens) => (war(row, lens) ?? 0) * 10 / (fair(row, lens) || Infinity);
const PAGE_SIZE = 35;

type RankedRow = WarRow & { rank: number; roleRank: number };
type BoardProps = {
  rows: WarRow[]; squads?: Record<string, DefaultSquad>; lens: ValuationLens;
  query: URLSearchParams; setQuery: SetQuery; player: string; onTwins: (id: string, mode?: "cheaper") => void;
};

function MarketBoard({ rows, squads, query, setQuery, lens, player, onTwins }: BoardProps) {
  const role = ROLES.find(item => item.value === query.get("role"))?.value ?? "all";
  const nationality = NATIONALITIES.find(item => item.value === query.get("nationality"))?.value ?? "all";
  const preset = PRESETS.find(item => item.id === query.get("preset"));
  const q = query.get("q") ?? "";
  const scatter = query.get("view") === "scatter";
  const maxCr = query.get("max_cr");
  const maxAge = query.get("max_age");
  const archetype = query.get("archetype");
  const requestedPage = Math.max(0, (Number(query.get("page")) || 1) - 1);
  const [tableSizeClue, setTableSizeClue] = useState(false);
  const sectionRef = useRef<HTMLElement>(null);
  const openPlayer = (id: string) => setQuery({ player: id, player_id: null });
  const changeFilter: SetQuery = patch => setQuery({ page: null, ...patch });
  const byFranchise = useMemo(() => {
    const teams = new Map<string, string>();
    for (const squad of Object.values(squads ?? {})) {
      for (const id of [...squad.xi_ids, ...squad.reserves]) teams.set(id, squad.team);
    }
    return teams;
  }, [squads]);
  const ranked = useMemo(() => {
    const byRole = new Map<MoneyballRole, number>();
    return [...rows].sort((a, b) => (war(b, lens) ?? -Infinity) - (war(a, lens) ?? -Infinity) || label(a).localeCompare(label(b))).map((row, index) => {
      const roleRank = (byRole.get(row.primary_role) ?? 0) + 1;
      byRole.set(row.primary_role, roleRank);
      return { ...row, roleRank, rank: index + 1 };
    });
  }, [rows, lens]);
  const visible = useMemo(() => ranked.filter(row =>
    (role === "all" || row.primary_role === role) &&
    (nationality === "all" || (nationality === "overseas" ? row.is_overseas : row.nationality_known && !row.is_overseas)) &&
    (!preset || preset.match(row, lens)) &&
    (!q.trim() || searchText(row).includes(q.trim().toLowerCase())) &&
    (!maxCr || Number(fair(row, lens)) <= Number(maxCr)) &&
    (!maxAge || (isNum(row.age) && row.age <= Number(maxAge))) &&
    (!archetype || row.archetype?.toLowerCase().includes(archetype.toLowerCase())),
  ), [ranked, role, nationality, preset, lens, q, maxCr, maxAge, archetype]);
  const gems = useMemo(() => {
    const latestSeason = Math.max(0, ...rows.map(row => row.last_season ?? 0));
    const eligible = visible.filter(row =>
      (row.last_season ?? -Infinity) >= latestSeason - 2 &&
      row.recent_balls >= 120 &&
      (fair(row, lens) ?? 0) >= 1 &&
      (war(row, lens) ?? 0) > 0,
    ).sort((a, b) => valueRate(b, lens) - valueRate(a, lens) || label(a).localeCompare(label(b)));
    const bargains = eligible.filter(row => row.value_tier === "High-Value Bargain");
    if (bargains.length >= 5) return bargains.slice(0, 5);
    const alternatives = eligible.filter(row => row.value_tier !== "High-Value Bargain" &&
      (fair(row, lens) ?? Infinity) <= 8.5 && (row.projected_3yr_war ?? 0) >= 0.45);
    return [...bargains, ...alternatives.slice(0, 5 - bargains.length)].sort((a, b) => valueRate(b, lens) - valueRate(a, lens));
  }, [rows, visible, lens]);
  const pageCount = Math.max(1, Math.ceil(visible.length / PAGE_SIZE));
  const page = Math.min(Math.floor(requestedPage), pageCount - 1);

  useEffect(() => {
    const section = sectionRef.current;
    if (!section || scatter) return;
    const update = () => {
      const table = section.querySelector("table")?.parentElement;
      setTableSizeClue(Boolean(table && table.scrollWidth > table.clientWidth));
    };
    const observer = new ResizeObserver(update);
    observer.observe(section);
    update();
    return () => observer.disconnect();
  }, [visible.length, scatter]);

  const columns: Column<RankedRow>[] = [
    { key: "rank", label: "Rank", render: row => <span className="num font-semibold text-muted">#{role === "all" ? row.rank : row.roleRank}</span> },
    { key: "player", label: "Player", render: row => <div className="min-w-32">
      <button type="button" onClick={() => openPlayer(row.player_id)} className="rounded text-left text-sm font-bold text-ink hover:text-turf-strong hover:underline">{label(row)}</button>
      <div className="mt-0.5 flex items-center gap-1.5 text-[11px] text-muted">
        {byFranchise.get(row.player_id) || row.country || "IPL"}{row.is_overseas && <Pill tone="amber">OS</Pill>}
      </div>
    </div> },
    { key: "archetype", label: "Archetype", render: row => <ArchetypeBadge label={row.archetype} /> },
    { key: "age", label: "Age", render: row => <span className="inline-flex items-center gap-1.5"><span className="num">{fmtNum(row.age, 0)}</span><AgePhasePill phase={row.age_phase} /></span> },
    { key: "form", label: "Form", render: row => <FormPill form={row.form_trend} /> },
    { key: "history", label: "WAR history", render: row => <Sparkline points={history(row.season_war_series)} trend={row.trajectory} metricLabel="WAR" /> },
    { key: "war", label: lens === "3yr" ? "Projected WAR" : "Win-now WAR", align: "right", render: row => {
      const yearOneWar = war(row, "1yr");
      const annualAverageRange = range(row.war_lo, row.war_hi);
      return <div>
        <strong>{fmtNum(war(row, lens), 2)}</strong>
        {lens === "3yr" && isNum(yearOneWar) && <span className="block whitespace-nowrap text-[10px] text-muted">Yr-1: {fmtNum(yearOneWar, 2)}</span>}
        {annualAverageRange && <span title="80% range for average annual WAR across three seasons" className="block whitespace-nowrap text-[10px] text-muted">Avg/yr 80%: [{annualAverageRange}]</span>}
      </div>;
    } },
    { key: "fair", label: "Fair value", align: "right", render: row => <strong>{cr(fair(row, lens))}</strong> },
    { key: "tier", label: "Value tier", render: row => <ValueTierPill tier={row.value_tier} /> },
    { key: "twins", label: "Scout", render: row => <button type="button" className={action} onClick={() => onTwins(row.player_id)}>Find Twins <ArrowRight size={12} /></button> },
  ];

  return (
    <section ref={sectionRef} aria-label="Market Board" className="min-w-0 space-y-3">
      <div className="space-y-2 rounded-xl border border-hair bg-paper p-3">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <Segmented ariaLabel="Playing role" size="sm" value={role} options={ROLES} onChange={value => changeFilter({ role: value === "all" ? null : value })} />
          <Segmented ariaLabel="Nationality" size="sm" value={nationality} options={NATIONALITIES} onChange={value => changeFilter({ nationality: value === "all" ? null : value })} />
          <label className="relative min-w-40 flex-1" aria-label="Search Market Board">
            <Search aria-hidden="true" size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-muted" />
            <input className={cx(inputCls, "pl-8")} type="search" placeholder="Search players, archetypes, countries" value={q} onChange={event => changeFilter({ q: event.target.value })} />
          </label>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap gap-1.5" aria-label="Quick filters">
            {PRESETS.map(item => <button className={cx(action, "min-h-7 px-2 text-[11px]")} type="button" key={item.id}
              aria-pressed={preset?.id === item.id} onClick={() => changeFilter({ preset: preset?.id === item.id ? null : item.id })}>
              {item.title}{preset?.id === item.id && <X size={11} />}
            </button>)}
            {(maxCr || maxAge || archetype) && <button type="button" className={action} onClick={() => changeFilter({ max_cr: null, max_age: null, archetype: null })}>
              Clear advanced filters <X size={11} />
            </button>}
          </div>
          <Segmented ariaLabel="Market Board view" size="sm" value={scatter ? "scatter" : "table"} onChange={value => setQuery({ view: value === "scatter" ? value : null })}
            options={[{ value: "table", label: "Table" }, { value: "scatter", label: "Value-vs-Age Scatter" }]} />
        </div>
      </div>
      <HiddenGems rows={gems} lens={lens} onPlayer={openPlayer} />
      {!visible.length ? <EmptyState title="No players match these filters" /> : scatter ? (
        <MarketScatter rows={visible} lens={lens} onPlayer={openPlayer} curve={query.get("curve") === "1"} onCurve={value => setQuery({ curve: value ? "1" : null })} />
      ) : (
        <>
          <div className="flex flex-wrap items-baseline justify-between gap-2 px-1 text-xs text-muted">
            <span className="num">{visible.length} players</span>{tableSizeClue && <span>Scroll the table for valuations and scouting</span>}
          </div>
          <DataTable rows={visible.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE)} columns={columns} rowKey={row => row.player_id} maxHeight="640px" />
          {pageCount > 1 && <div className="flex items-center justify-between gap-2">
            <button type="button" className={action} disabled={page === 0} onClick={() => setQuery({ page: page })}>Previous</button>
            <span className="num text-xs text-muted">Page {page + 1} of {pageCount}</span>
            <button type="button" className={action} disabled={page + 1 >= pageCount} onClick={() => setQuery({ page: page + 2 })}>Next</button>
          </div>}
        </>
      )}
      {player && <ScoutDrawer key={player} id={player} boardRow={rows.find(row => row.player_id === player)} lens={lens} onClose={() => setQuery({ player: null, player_id: null })} onTwins={() => onTwins(player, "cheaper")} />}
    </section>
  );
}

function HiddenGems({ rows, lens, onPlayer }: { rows: WarRow[]; lens: ValuationLens; onPlayer: (id: string) => void }) {
  if (!rows.length) return null;
  return (
    <section aria-label="Hidden gems" className="grid min-w-0 gap-1.5 lg:grid-cols-[6.75rem_minmax(0,1fr)] lg:items-center">
      <div className="flex flex-wrap items-baseline gap-x-2 px-1 lg:block">
        <h3 className="text-xs font-bold text-ink">Hidden gems</h3><p className="text-[11px] text-muted">WAR per ₹10 Cr</p>
      </div>
      <ul className="flex min-w-0 gap-1.5 overflow-x-auto p-0.5 lg:grid lg:grid-cols-5">
        {rows.map(row => <li className="min-w-32 flex-1 lg:min-w-0" key={row.player_id}>
          <button type="button" className="h-full w-full rounded-lg border border-hair bg-paper px-2.5 py-1.5 text-left hover:border-turf" onClick={() => onPlayer(row.player_id)}>
            <strong className="block truncate text-xs text-ink" title={label(row)}>{label(row)}</strong>
            <span className="block text-[11px] text-muted">{row.archetype ?? row.primary_role}</span>
            <span className="num block text-[11px] font-bold text-turf-strong">{cr(fair(row, lens))} · {fmtNum(valueRate(row, lens), 2)}</span>
          </button>
        </li>)}
      </ul>
    </section>
  );
}

const ROLE_COLORS: Record<MoneyballRole, string> = { Batter: C.turf, Bowler: C.pace, "All-Rounder": C.amber };
const CURVES = [
  { key: "batter", label: "Batters", color: C.turf },
  { key: "pace", label: "Pace bowlers", color: C.pace },
  { key: "spin", label: "Spinners", color: C.spin },
] as const;

function MarketScatter({ rows, lens, onPlayer, curve, onCurve }: {
  rows: WarRow[]; lens: ValuationLens; onPlayer: (id: string) => void; curve: boolean; onCurve: (show: boolean) => void;
}) {
  const points = rows.flatMap(row => {
    const value = fair(row, lens);
    return isNum(row.age) && isNum(value) ? [{ age: row.age, value, name: label(row), role: row.primary_role, id: row.player_id }] : [];
  });
  const callouts = spotlightPoints(points,
    ["suryava", "sudharsan", "virat kohli", "klaasen", "bumrah", "jaiswal"], point => point.name,
    point => ({ x: point.age, y: point.value, label: point.name, color: ROLE_COLORS[point.role] }), 6);
  return (
    <Card>
      <SectionTitle title="Value vs age" subtitle="Each dot is a player. Select one to open the scouting report."
        right={<button type="button" className={action} aria-expanded={curve} onClick={() => onCurve(!curve)}>{curve ? "Hide" : "Show"} DARKO aging curves</button>} />
      {points.length > 0 ? <>
        <div className="min-w-0">
          <ResponsiveContainer width="100%" height={310}>
            <ScatterChart margin={{ top: 8, right: 18, bottom: 22, left: 4 }}>
              <CartesianGrid stroke={C.grid} vertical={false} />
              <XAxis {...axisProps} dataKey="age" type="number" name="Age" domain={["dataMin - 1", "dataMax + 1"]} allowDecimals={false} label={{ value: "Age", position: "insideBottom", offset: -12, fontSize: 11 }} />
              <YAxis {...axisProps} dataKey="value" type="number" name="Fair value" width={48} tickFormatter={value => `₹${value}`} />
              <Tooltip {...tooltipProps} content={({ active, payload }) => {
                const datum = payload?.[0]?.payload;
                return active && datum ? <div style={tooltipProps.contentStyle}><strong>{datum.name}</strong><div className="num">Age {datum.age} · {cr(datum.value)}</div></div> : null;
              }} />
              <Scatter data={points} isAnimationActive={false} onClick={point => { if (point.payload?.id) onPlayer(point.payload.id); }}>
                {points.map(point => <Cell key={point.id} fill={ROLE_COLORS[point.role]} opacity={0.78} cursor="pointer" />)}
              </Scatter>
              <ScatterCallouts points={callouts} />
            </ScatterChart>
          </ResponsiveContainer>
        </div>
        <ChartLegend items={Object.entries(ROLE_COLORS).map(([name, color]) => ({ label: name, color }))} />
      </> : <EmptyState title="No players with an age and fair value in this view" />}
      {curve && <AgingCurves />}
    </Card>
  );
}

function AgingCurves() {
  const curves = useAsync(api.moneyballAgeCurves, "moneyball-age-curves");
  return (
    <div className="mt-4 min-w-0 border-t border-hair pt-4">
      <SectionTitle title="DARKO empirical aging curves" subtitle="Modelled IPL output by age and discipline. An index of 1.0 is the reference level." />
      <AsyncBlock state={curves} skeleton={<SkeletonRows rows={4} />}>
        {data => <>
          <ResponsiveContainer width="100%" height={210}>
            <LineChart data={data.ages.map((age, index) => ({ age, batter: data.batter[index], pace: data.pace[index], spin: data.spin[index] }))} margin={{ top: 8, right: 18, left: 5 }}>
              <CartesianGrid stroke={C.grid} vertical={false} />
              <XAxis {...axisProps} dataKey="age" type="number" domain={["dataMin", "dataMax"]} />
              <YAxis {...axisProps} width={48} domain={["auto", "auto"]} tickFormatter={value => fmtNum(value, 2)} />
              <Tooltip {...tooltipProps} labelFormatter={age => `Age ${age}`} formatter={(value, name) => [fmtNum(Number(value), 3), name]} />
              {CURVES.map(item => <Line key={item.key} type="monotone" dataKey={item.key} name={item.label} stroke={item.color} strokeWidth={2} dot={false} isAnimationActive={false} />)}
            </LineChart>
          </ResponsiveContainer>
          <ChartLegend items={CURVES.map(({ key, label: name, color }) => ({ label: data.peak_ages[key] == null ? name : `${name} · peaks at ${fmtNum(data.peak_ages[key], 1)}`, color }))} />
        </>}
      </AsyncBlock>
    </div>
  );
}

function ScoutDrawer({ id, boardRow, lens, onClose, onTwins }: { id: string; boardRow?: WarRow; lens: ValuationLens; onClose: () => void; onTwins: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  const scouting = useAsync(signal => api.moneyballTwins(id, { limit: 1 }, signal), id);
  const row = scouting.data?.target ?? boardRow;

  useEffect(() => {
    const element = dialog.current;
    const previous = document.activeElement;
    if (!element) return;
    element.showModal();
    closeButton.current?.focus();
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      element.close();
      document.body.style.overflow = overflow;
      if (previous instanceof HTMLElement && previous.isConnected) previous.focus({ preventScroll: true });
    };
  }, []);

  return (
    <dialog ref={dialog} aria-labelledby="moneyball-scout-title" onCancel={event => { event.preventDefault(); onClose(); }}
      onClick={event => { if (event.target === event.currentTarget) onClose(); }}
      className="fixed inset-0 m-0 ml-auto h-dvh max-h-none w-full max-w-full overflow-y-auto bg-chalk text-ink shadow-xl backdrop:bg-night/45 sm:w-[34rem]">
      <article className="min-h-full space-y-4 p-4 sm:p-6">
        <header className="flex items-start justify-between gap-2 border-b border-hair pb-4">
          <div className="min-w-0">
            <div className="eyebrow">Player scouting report</div>
            <h2 id="moneyball-scout-title" className="editorial-heading mt-1 break-words text-3xl">{row ? label(row) : "Scouting report"}</h2>
            {row && <>
              <p className="mt-1 text-sm text-muted">{row.country} · {row.primary_role}{isNum(row.age) ? ` · Age ${Math.floor(row.age)}` : ""}</p>
              <PlayerBadges row={row} />
            </>}
          </div>
          <button ref={closeButton} type="button" className={cx(action, "shrink-0")} aria-label="Close scouting report" onClick={onClose}><X size={17} /></button>
        </header>
        {scouting.error != null && <ErrorBanner error={scouting.error} onRetry={scouting.reload} compact />}
        {!row && scouting.loading && <SkeletonRows rows={5} />}
        {row && <>
          <div className="grid grid-cols-2 gap-2">
            <ValueTile title="3-year fair value" value={cr(fair(row, "3yr"))} note={range(row.fair_cr_lo, row.fair_cr_hi) ? `3-Yr Fair 80% range ₹${range(row.fair_cr_lo, row.fair_cr_hi)} Cr` : undefined} active={lens === "3yr"} />
            <ValueTile title="Win-now fair value" value={cr(fair(row, "1yr"))} note={`${fmtNum(war(row, "1yr"), 2)} WAR`} active={lens === "1yr"} />
          </div>
          <Card>
            <SectionTitle title="Seasonal WAR" right={<span className="num text-sm font-bold text-turf-strong">{fmtNum(war(row, "3yr"), 2)} projected over 3 years</span>} />
            {row.season_war_series?.length ? <Sparkline points={history(row.season_war_series)} trend={row.trajectory} height={54} width={220} metricLabel="WAR" /> : <p className="text-xs text-muted">No season-by-season WAR available.</p>}
            {range(row.war_lo, row.war_hi) && <p className="mt-1 text-xs text-muted">80% annual avg. range <span className="num">{range(row.war_lo, row.war_hi)}</span></p>}
          </Card>
          <Card>
            <SectionTitle title="Phase DNA" subtitle="Ratings on a 0–100 scale across six match phases." />
            {scouting.data ? <PhaseDna dna={scouting.data.target.dna} /> : scouting.loading && <SkeletonRows rows={3} />}
          </Card>
          <div className="flex flex-wrap gap-2">
            <a className={cx(action, "primary")} href={href("players", [id])}>Open Full Profile</a>
            <button type="button" className={action} onClick={onTwins}>Find Cheaper Twins</button>
            <a className={action} href={href("compare", [], { ids: id })}>Compare H2H</a>
            <ShareCardButton title={label(row)} eyebrow="Moneyball scouting" verdict={row.archetype}
              heroStat={cr(fair(row, lens))} heroLabel={lens === "3yr" ? "3-year fair value" : "Win-now fair value"}
              subStats={[{ label: warLabel(lens), value: fmtNum(war(row, lens), 2) }, { label: "Role", value: row.primary_role }]} />
          </div>
        </>}
      </article>
    </dialog>
  );
}

function PlayerBadges({ row, showAvailability = false }: { row: ScoutedPlayer; showAvailability?: boolean }) {
  return <div className="mt-2 flex flex-wrap gap-1.5">
    <span title={/defensive strangler/i.test(row.archetype ?? "") ? "Concedes fewer runs than expected. Wicket-taking is measured separately." : undefined}>
      <ArchetypeBadge label={row.archetype} />
    </span>
    <AgePhasePill phase={row.age_phase} />
    <span title={row.form_trend === "Cold" ? "Recent form has cooled relative to the player’s own earlier seasons." : undefined}><FormPill form={row.form_trend} /></span>
    <span title={row.value_tier === "Cornerstone" ? "One of the top long-term franchise investments by projected impact." : undefined}><ValueTierPill tier={row.value_tier} /></span>
    {row.is_overseas && <Pill tone="amber">OS</Pill>}
    {showAvailability && <AcquisitionBadge player={row} />}
    {row.form_trend === "Cold" && row.value_tier === "Cornerstone" && <p className="basis-full text-xs text-muted">Recent form has cooled. The three-year projection still ranks among the top investments.</p>}
  </div>;
}

function ValueTile({ title, value, note, active }: { title: string; value: string; note?: string; active?: boolean }) {
  return <div className={cx("min-w-0 rounded-lg border p-3", active ? "border-turf/35 bg-turf-soft/50" : "border-hair bg-paper")}>
    <p className="text-xs font-semibold text-muted">{title}</p>
    <p className="num mt-0.5 text-lg font-bold text-ink">{value}</p>
    {note && <p className="mt-0.5 text-[11px] text-muted">{note}</p>}
  </div>;
}

const STARS = [
  { title: "Bumrah", match: "bumrah" }, { title: "Klaasen", match: "klaasen" }, { title: "SKY", match: "suryakumar yadav" },
  { title: "Rashid", match: "rashid khan" }, { title: "Narine", match: "narine" }, { title: "Kohli", match: "kohli" },
];

function TwinsStudio({ players, player, lens, query, setQuery, onTarget, onRoster }: {
  players: WarRow[]; player: string; lens: ValuationLens; query: URLSearchParams; setQuery: SetQuery;
  onTarget: (id: string) => void; onRoster: (candidate: TwinPlayer) => void;
}) {
  const sort = query.get("sort") === "price" ? "price" : "match";
  const domestic = query.get("domestic_only") === "true";
  const mode = query.get("twins") === "cheaper" ? "cheaper" : "style";
  const cap = query.get("max_cr") ?? "";
  const debCap = useDebounced(cap, 250);
  const maxCr = debCap.trim() !== "" && Number.isFinite(Number(debCap)) ? Math.max(0, Number(debCap)) : undefined;
  const state = useAsync(signal => api.moneyballTwins(player, { limit: 6, cheaper_only: mode === "cheaper", domestic_only: domestic, max_cr: maxCr }, signal),
    JSON.stringify([player, mode, domestic, maxCr]));
  const current = state.data?.target.player_id === player ? state.data : null;
  const quickPicks = STARS.flatMap(star => {
    const id = star.title === "Bumrah" ? BUMRAH : players.find(row => searchText(row).includes(star.match))?.player_id;
    return id ? [{ title: star.title, id }] : [];
  });

  return (
    <section className="min-w-0 space-y-3" aria-label="Style Twins & Replacements">
      <Card>
        <div className="grid gap-3 lg:grid-cols-[minmax(0,1fr)_auto] lg:items-end">
          <div>
            <div className="mb-2 flex flex-wrap gap-1.5" aria-label="Quick-pick stars">
              {quickPicks.map(item => <button key={item.id} type="button" className={action} aria-pressed={player === item.id} onClick={() => onTarget(item.id)}>{item.title}</button>)}
            </div>
            <div className="max-w-sm">
              <SearchCombobox include={["players"]} placeholder="Search for a target player" variant="global" onSelect={hit => { if (hit.kind === "player") onTarget(hit.player.player_id); }} />
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <Segmented ariaLabel="Replacement mode" size="sm" value={mode} onChange={value => setQuery({ twins: value === "style" ? null : value })}
              options={[{ value: "style", label: "Style Twins" }, { value: "cheaper", label: "Cheaper Replacements" }]} />
            {mode === "cheaper" && <div className="flex flex-col items-start gap-1">
              <Segmented ariaLabel="Sort replacements" size="sm" value={sort} onChange={value => setQuery({ sort: value === "match" ? null : value })}
                options={[{ value: "match", label: "Best match" }, { value: "price", label: "Lowest price" }]} />
              <span className="text-xs text-muted">Best match blends WAR retained, style similarity &amp; savings</span>
            </div>}
            <Field label="Max price (₹ Cr)" className="w-28">
              <input type="number" inputMode="decimal" min="0" step="0.1" value={cap} placeholder="Any" className={cx(inputCls, "num")}
                onChange={event => setQuery({ max_cr: event.target.value })} />
            </Field>
            <label className="inline-flex items-center gap-2 text-sm font-semibold text-ink"><input type="checkbox" className="accent-turf" checked={domestic} onChange={event => setQuery({ domestic_only: event.target.checked ? "true" : null })} /> Domestic Only</label>
          </div>
        </div>
      </Card>
      <AsyncBlock state={{ ...state, data: current }} skeleton={<SkeletonCard height="h-48" />}>
        {data => {
          const target = data.target;
          const price = (candidate: TwinPlayer) => fair(candidate, lens) ?? Infinity;
          const byPrice = mode === "cheaper" ? [...data.cheaper_replacements].sort((a, b) => price(a) - price(b)) : [];
          const lowestPriceId = byPrice[0] && isNum(price(byPrice[0])) ? byPrice[0].player_id : undefined;
          const matches = mode === "style" ? data.style_twins : sort === "price" ? byPrice : data.cheaper_replacements;
          return <div className="min-w-0 space-y-3">
            <Card className="border-t-2 border-t-turf">
              <div className="grid gap-4 lg:grid-cols-[minmax(0,0.92fr)_minmax(0,1fr)]">
                <div className="min-w-0">
                  <div className="eyebrow">Target star · {target.primary_role}</div>
                  <h2 className="editorial-heading mt-1 break-words text-[clamp(1.65rem,4vw,2.65rem)] leading-tight">{label(target)}</h2>
                  <PlayerBadges row={target} showAvailability />
                </div>
                <div className="grid gap-2 sm:grid-cols-3">
                  <ValueTile title={lens === "3yr" ? "3-year fair value" : "Win-now fair value"} value={cr(fair(target, lens))} active />
                  <ValueTile title="3-year WAR" value={fmtNum(war(target, "3yr"), 2)} />
                  <ValueTile title="Win-now WAR" value={fmtNum(war(target, "1yr"), 2)} />
                </div>
              </div>
              <div className="mt-4 border-t border-hair pt-3">
                <h3 className="mb-2 text-xs font-bold text-ink">Phase DNA</h3><PhaseDna dna={target.dna} hideEmptySpin />
              </div>
            </Card>
            {data.target_qualified === false ? <EmptyState title="This player has too little qualifying IPL data" hint="You can inspect their scouting profile. The model needs more evidence to rank comparable players or construct bundles." /> : <>
              <AggregateCard key={`${player}/${domestic}`} data={data} domesticOnly={domestic} />
              <div className="flex flex-wrap items-baseline justify-between gap-2 px-1">
                <h3 className="text-base font-bold text-ink">{mode === "style" ? "Closest style matches" : "Cheaper replacements"}</h3>
                {matches.length > 0 && <span className="text-xs text-muted">Diamond marks {label(target)} on each phase bar</span>}
              </div>
              {matches.length ? <div className="grid min-w-0 gap-3 lg:grid-cols-2">
                {matches.map(candidate => <TwinCard key={candidate.player_id} candidate={candidate} target={target} lens={lens}
                  lowestPrice={candidate.player_id === lowestPriceId} onRoster={() => onRoster(candidate)} />)}
              </div> : <EmptyState title="No matches meet these filters" />}
            </>}
          </div>;
        }}
      </AsyncBlock>
    </section>
  );
}

function TwinCard({ candidate, target, lens, lowestPrice, onRoster }: {
  candidate: TwinPlayer; target: MoneyballTwinsResponse["target"]; lens: ValuationLens; lowestPrice: boolean; onRoster: () => void;
}) {
  const targetWar = war(target, lens);
  const candidateWar = war(candidate, lens);
  const retained = isNum(targetWar) && targetWar > 0 && isNum(candidateWar) ? 100 * candidateWar / targetWar : null;
  return (
    <Card className="flex min-w-0 flex-col gap-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0"><h4 className="break-words text-lg font-bold tracking-tight">{label(candidate)}</h4><PlayerBadges row={candidate} showAvailability /></div>
        <div className="shrink-0">
          <span className="num block text-sm font-bold text-turf-strong">{cr(fair(candidate, lens))}</span>
          {lowestPrice ? <Pill tone="turf">Lowest price</Pill> : <span className="text-xs text-muted">Fair value</span>}
        </div>
      </div>
      <div className="grid grid-cols-2 gap-2">
        <ValueTile title="Style similarity" value={fmtPct(candidate.similarity_pct, 0)} />
        <ValueTile title="WAR retained" value={fmtPct(retained, 0)} note={lens === "3yr" ? "3-year estimate" : "Win-now estimate"} />
      </div>
      {candidate.below_style_threshold && <div className="self-start"><Pill tone="amber">No close stylistic twin · closest available matches shown</Pill></div>}
      <PhaseDna dna={candidate.dna} target={target.dna} hideEmptySpin />
      <div className="mt-auto flex flex-wrap gap-2 border-t border-hair pt-3">
        <a className={action} href={href("compare", [], { ids: [target.player_id, candidate.player_id].join(",") })}>Compare H2H</a>
        <button type="button" className={action} disabled={!availableIn2027(candidate)} onClick={onRoster}><Plus size={13} />Add to Roster</button>
      </div>
    </Card>
  );
}

function AggregateCard({ data, domesticOnly }: { data: MoneyballTwinsResponse; domesticOnly: boolean }) {
  const [current, setCurrent] = useState(0);
  const [domestic, setDomestic] = useState(false);
  const bundle = domestic ? data.domestic_aggregate_bundle : data.aggregate_bundles[current % Math.max(1, data.aggregate_bundles.length)];
  if (!bundle) return null;
  const targetWar = war(data.target, "1yr");
  const retainedFill = Math.max(0, Math.min(100, bundle.war_retained_pct));
  return (
    <Card className="border-turf/30">
      <SectionTitle title="Recreate him in the aggregate" subtitle="Compare combined annual WAR and 3-year cost across replacement bundles."
        right={<Pill tone="turf">Save {cr(bundle.savings_cr)}</Pill>} />
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <ul className="grid gap-1.5">
          {bundle.players.map(player => <li className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-hair bg-chalk/65 px-3 py-2" key={player.player_id}>
            <div>
              <strong className="block text-sm">{label(player)}</strong>
              <div className="mt-0.5 flex flex-wrap items-center gap-1.5"><span className="text-xs text-muted">{player.archetype}</span><AcquisitionBadge player={player} /></div>
            </div>
            <a className={action} href={href("players", [player.player_id])}>Open Profile</a>
          </li>)}
        </ul>
        <div className="min-w-0 space-y-3">
          <div>
            <div className="flex flex-wrap justify-between gap-1 text-xs text-muted">
              <span>Combined vs target annual WAR</span><strong className="num text-ink">{fmtNum(bundle.combined_war, 2)} / {fmtNum(targetWar, 2)}</strong>
            </div>
            <div className="mt-2 h-2 rounded-full bg-grid" role="meter" aria-label="Share of target annual WAR retained" aria-valuemin={0} aria-valuemax={100} aria-valuenow={retainedFill} aria-valuetext={`${fmtPct(bundle.war_retained_pct, 0)} retained`}>
              <div className="h-full rounded-full bg-turf" style={{ width: `${retainedFill}%` }} />
            </div>
            <p className="num mt-2 text-xs text-muted">{fmtPct(bundle.war_retained_pct, 0)} retained · {cr(bundle.total_cost_cr)} total · {bundle.slots_used} slots</p>
            <p className="mt-1 text-xs text-muted">Combined value estimated at the target player’s full season workload.</p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <a className={cx(action, "primary")} href={href("compare", [], { ids: [data.target.player_id, ...bundle.players.map(player => player.player_id)].join(",") })}>Compare All</a>
            {!domestic && data.aggregate_bundles.length > 1 && <button type="button" className={action} onClick={() => setCurrent(value => (value + 1) % data.aggregate_bundles.length)}>
              Next bundle <span className="num">{current + 1}/{data.aggregate_bundles.length}</span>
            </button>}
            {!domesticOnly && data.domestic_aggregate_bundle && <label className="flex items-center gap-1.5 text-xs font-semibold text-ink">
              <input type="checkbox" className="accent-turf" checked={domestic} onChange={event => setDomestic(event.target.checked)} /> Domestic-only bundle
            </label>}
          </div>
        </div>
      </div>
    </Card>
  );
}

type XI = { ids: string[]; impact: string | null; impactFor: string | null };
type DraftPrices = Record<string, { cr: number; retained: boolean }>;
type AuctionBalance = { purse_remaining_cr: number; slots_remaining: number; overseas_slots_remaining: number; overseas_limit?: number };
type RosterBook = Record<string, { xi: XI; history: XI[]; prices?: DraftPrices; draftedAt?: number; auctionBalance?: AuctionBalance }>;
const startingXI = (squad: DefaultSquad): XI => ({ ids: squad.xi_ids, impact: null, impactFor: null });
type Picker = { kind: "slot"; out: string | null } | { kind: "impact" };
type FulfilledSwap = { outName: string; inName: string; inId: string; deltaWins: number; compare: boolean };
const XI_TARGET = 95;
const SQUAD_CAP = 120;
const SHORT_TEAM: Record<string, string> = {
  "Mumbai Indians": "MI", "Chennai Super Kings": "CSK", "Royal Challengers Bengaluru": "RCB", "Kolkata Knight Riders": "KKR",
  "Sunrisers Hyderabad": "SRH", "Rajasthan Royals": "RR", "Delhi Capitals": "DC", "Punjab Kings": "PBKS",
  "Gujarat Titans": "GT", "Lucknow Super Giants": "LSG",
};
const shortTeam = (team: string) => SHORT_TEAM[team] ?? team;

const availableIn2027 = (player: MoneyballAvailability) =>
  !player.is_retired_2027 && (player.in_2027_auction_pool === true || Boolean(player.retained_2027_team));

function AcquisitionBadge({ player, team }: { player: MoneyballAvailability; team?: string }) {
  if (player.is_retired_2027) return <Pill>Retired</Pill>;
  if (player.in_2027_auction_pool === true) return <Pill tone="turf">2027 Auction Pool</Pill>;
  const retainedTeam = player.retained_2027_team;
  if (!retainedTeam) return <Pill>Not in 2027 pool</Pill>;
  if (retainedTeam === team) return <Pill>Squad reserve · {shortTeam(team)}</Pill>;
  return <Pill tone="amber">Trade target · {shortTeam(retainedTeam)}</Pill>;
}

function AuctionPoolToggle({ checked, onChange }: { checked: boolean; onChange: (checked: boolean) => void }) {
  return <label className="inline-flex items-center gap-1.5 text-xs font-semibold">
    <input type="checkbox" className="accent-turf" checked={checked} onChange={event => onChange(event.target.checked)} /> 2027 Auction Pool only
  </label>;
}
type RosterPlayer = ScoutedPlayer & { bowling_overs_cap?: number; recent_bowling_balls?: number };
const playerOvers = (player: RosterPlayer | undefined) => player?.bowling_overs_cap ?? (isNum(player?.recent_bowling_balls) ? player.recent_bowling_balls >= 24 ? 4 : 0 : undefined);

function replacementConstraints(query: URLSearchParams, lens: ValuationLens): RosterReplacementConstraints | undefined {
  const get = (key: string) => query.get(key)?.trim().toLowerCase();
  const price = get("max_cr");
  const max_cr = price && isNum(Number(price)) && Number(price) >= 0 ? Number(price) : undefined;
  const remove_player_id = query.get("remove_player_id")?.trim() || undefined;
  const region = get("nationality") || get("overseas");
  const nationality = region === "india" || region === "domestic" ? "india"
    : region === "overseas" || region === "1" || region === "true" ? "overseas" : undefined;
  const role = ROLES.find(item => item.value !== "all" && item.value.toLowerCase() === get("role"))?.value;
  const phase = get("specialty") || get("phase");
  const specialty = phase === "death" || phase === "powerplay" || phase === "middle" ? phase : undefined;
  return max_cr != null || remove_player_id || nationality || (role && role !== "all") || specialty
    ? { lens, max_cr, remove_player_id, nationality, role: role === "all" ? undefined : role, specialty }
    : undefined;
}

function describeConstraints(replacement?: RosterReplacementConstraints) {
  const phase = replacement?.specialty === "death" ? "Death" : replacement?.specialty === "middle" ? "Middle Overs"
    : replacement?.specialty === "powerplay" ? "Powerplay" : "";
  return [
    replacement?.max_cr != null ? `≤ ${cr(replacement.max_cr, Number.isInteger(replacement.max_cr * 10) ? 1 : 2)}` : "",
    replacement?.nationality === "overseas" ? "Overseas" : replacement?.nationality === "india" ? "Indian" : "",
    [phase, replacement?.role].filter(Boolean).join(" "),
  ].filter(Boolean);
}

function RosterStudio({ squad, squads, market, onTeam, lens, query, setQuery, rosters, setRosters, staged, onClearStaged }: {
  squad: DefaultSquad; squads: Record<string, DefaultSquad>; market: WarRow[]; onTeam: (team: string) => void; lens: ValuationLens;
  query: URLSearchParams; setQuery: SetQuery;
  rosters: RosterBook; setRosters: React.Dispatch<React.SetStateAction<RosterBook>>; staged: TwinPlayer | null; onClearStaged: () => void;
}) {
  const team = squad.team;
  const xi = rosters[team]?.xi ?? startingXI(squad);
  const draftPrices = rosters[team]?.prices;
  const auctionBalance = rosters[team]?.auctionBalance;
  const availability = auctionBalance ? [
    `${cr(auctionBalance.purse_remaining_cr, 2)} purse left`,
    `${fmtCount(auctionBalance.slots_remaining, "slots")} open`,
    auctionBalance.overseas_limit == null ? `${auctionBalance.overseas_slots_remaining} overseas slots open`
      : `${auctionBalance.overseas_limit - auctionBalance.overseas_slots_remaining}/${auctionBalance.overseas_limit} overseas`,
  ].join(" · ") : auctionAvailability(squad);
  const [picker, setPicker] = useState<Picker | null>(null);
  const [notice, setNotice] = useState("");
  const [fulfilledSwap, setFulfilledSwap] = useState<FulfilledSwap | null>(null);
  const [handoffError, setHandoffError] = useState(false);
  const [underBudget, setUnderBudget] = useState(false);
  const [auctionPoolOnly, setAuctionPoolOnly] = useState(false);
  const [replacementSubmissions, setReplacementSubmissions] = useState(0);
  const [scenarioReset, setScenarioReset] = useState(0);
  const [expandedUpgradesKey, setExpandedUpgradesKey] = useState<string | null>(null);
  const stagedBanner = useRef<HTMLDivElement>(null);
  const upgradesPanel = useRef<HTMLDivElement>(null);
  const compactFranchise = useRef<HTMLDivElement>(null);
  const desktopFranchise = useRef<HTMLDivElement>(null);
  const scrolledSubmission = useRef(0);
  const pickerTrigger = useRef<HTMLButtonElement>(null);
  const constraintKey = JSON.stringify([team, lens, query.get("team"), ...REPLACEMENT_PARAMS.map(key => query.get(key))]);
  useEffect(() => {
    setPicker(null);
    setNotice("");
    setFulfilledSwap(null);
  }, [constraintKey]);
  useEffect(() => {
    if (!staged) return;
    const frame = requestAnimationFrame(() => stagedBanner.current?.scrollIntoView({
      block: "start", behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth",
    }));
    return () => cancelAnimationFrame(frame);
  }, [staged]);
  const squadPlayers = useMemo(() => new Map([...squad.key_xi, ...squad.reserve_players].map(player => [player.player_id, player])), [squad]);
  const historyFlags = useMemo(() => new Map(market.map(player => [player.player_id, player.has_ipl_history])), [market]);
  const historyFor = (player_id: string) => ({ player_id, has_ipl_history: squadPlayers.get(player_id)?.has_ipl_history ?? historyFlags.get(player_id) });
  const xiPlayers = xi.ids.map(historyFor);
  const hasUnmodeledPlayers = !xiPlayers.every(hasIplHistory) || Boolean(xi.impact && !hasIplHistory(historyFor(xi.impact)));
  const canEvaluate = xi.ids.length >= 7 && !hasUnmodeledPlayers;
  const replacement = replacementConstraints(query, lens);
  const replacementSearch = replacement && fulfilledSwap
    ? fulfilledSwap.compare ? { ...replacement, remove_player_id: fulfilledSwap.inId } : undefined
    : replacement;
  const evalKey = JSON.stringify([team, xi.ids, xi.impact, xi.impactFor, replacementSearch, auctionPoolOnly]);
  const showAllUpgrades = expandedUpgradesKey === evalKey;
  const evaluation = useAsync(async signal => ({ key: evalKey, value: await api.moneyballRosterEval({
    team_name: team, venue_canonical: squad.venue_canonical, xi_ids: xi.ids, cap_cr: SQUAD_CAP,
    impact_sub_id: xi.impact, swap_slot_player_id: xi.impactFor, replacement: replacementSearch,
    limit: replacementSearch || auctionPoolOnly ? MARKET_POOL_LIMIT : 16,
  }, signal) }), evalKey, canEvaluate);
  const assessed = evaluation.data?.key === evalKey ? evaluation.data.value : null;
  const hasReplacementSearch = Boolean(replacementSearch);
  const upgradesReady = Boolean(assessed || evaluation.error) || !canEvaluate;
  useEffect(() => {
    if (!hasReplacementSearch || !upgradesReady || scrolledSubmission.current === replacementSubmissions) return;
    const frame = requestAnimationFrame(() => {
      const panel = upgradesPanel.current;
      const sticky = compactFranchise.current?.offsetHeight ? compactFranchise.current : desktopFranchise.current;
      if (!panel || !sticky) return;
      const headerHeight = parseFloat(getComputedStyle(sticky).top) || 0;
      const stickyOffset = headerHeight + sticky.offsetHeight + 16;
      scrolledSubmission.current = replacementSubmissions;
      window.scrollTo({
        top: panel.getBoundingClientRect().top + window.scrollY - stickyOffset,
        behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth",
      });
    });
    return () => cancelAnimationFrame(frame);
  }, [replacementSubmissions, hasReplacementSearch, upgradesReady]);
  const targetedSlot = replacementSearch ? assessed?.swap_slot_player_id : undefined;
  const catalog = useMemo(() => {
    const map = new Map<string, RosterPlayer>(market.map(row => [row.player_id, row]));
    // Preserve market-only fields and keep the last known details while the XI is recalculated.
    for (const row of evaluation.data?.value.xi_players ?? []) map.set(row.player_id, { ...map.get(row.player_id), ...row });
    const impact = evaluation.data?.value.impact_sub_player;
    if (impact) map.set(impact.player_id, { ...map.get(impact.player_id), ...impact });
    if (staged) map.set(staged.player_id, { ...map.get(staged.player_id), ...staged });
    return map;
  }, [market, evaluation.data, staged]);
  const spend = xi.ids.reduce((sum, id) => sum + (catalog.get(id)?.recent_fair_cr ?? 0), 0);
  const os = xi.ids.filter(id => catalog.get(id)?.is_overseas ?? squadPlayers.get(id)?.is_overseas).length;
  const nameFor = (id: string) => catalog.has(id) ? label(catalog.get(id)!) : squadPlayers.get(id)?.display_name ?? id;
  const impact = xi.impact ? catalog.get(xi.impact) : undefined;
  const overs = xi.ids.map(id => playerOvers(catalog.get(id)));
  const knownStartingOvers = overs.every(isNum) ? overs.reduce((sum, value) => sum + value, 0) : null;
  const draftedCost = draftPrices && xi.ids.every(id => id in draftPrices)
    ? xi.ids.reduce((total, id) => total + draftPrices[id].cr, 0) : null;
  const withinCap = draftedCost === null ? assessed?.validity.cap_compliant : draftedCost <= SQUAD_CAP;
  const canSimulate = !hasUnmodeledPlayers && xi.ids.length === 11 && assessed?.validity.has_keeper && assessed.validity.has_20_overs
    && (knownStartingOvers == null || knownStartingOvers >= 20) && assessed.validity.overseas_compliant && withinCap;

  function commit(target: string, next: XI, previous?: XI) {
    setNotice("");
    setFulfilledSwap(null);
    setRosters(book => {
      const record = book[target];
      const history = record?.history ?? [];
      return {
        ...book,
        [target]: {
          ...record,
          xi: next,
          history: previous && history.at(-1) === previous ? history : [...history, previous ?? record?.xi ?? startingXI(squads[target])],
        },
      };
    });
  }

  function undo() {
    setRosters(book => {
      const record = book[team];
      const last = record?.history.at(-1);
      return last ? { ...book, [team]: { ...record, xi: last, history: record.history.slice(0, -1) } } : book;
    });
    setPicker(null);
    setFulfilledSwap(null);
    setNotice("Last change undone.");
  }

  function pickTeam(next: string) {
    setPicker(null);
    setNotice("");
    setFulfilledSwap(null);
    setHandoffError(false);
    onTeam(next);
  }

  function openPicker(next: Picker, trigger: HTMLButtonElement) {
    pickerTrigger.current = trigger;
    setPicker(next);
  }

  function changePlayer(id: string, out: string | null, checkConstraints = true) {
    if (xi.ids.includes(id) || xi.impact === id || (out ? !xi.ids.includes(out) : xi.ids.length >= 11)) return;
    const candidate = checkConstraints && replacementSearch && out && out === targetedSlot ? assessed?.suggested_swaps.find(row => row.player_id === id) : undefined;
    const ids = out ? xi.ids.map(player => player === out ? id : player) : [...xi.ids, id];
    commit(team, { ...xi, ids, impactFor: xi.impactFor === out && out ? id : xi.impactFor });
    setPicker(null);
    onClearStaged();
    if (out && candidate) {
      setFulfilledSwap({ outName: nameFor(out), inName: label(candidate), inId: id, deltaWins: normalizeWins(candidate.marginal_wins_added), compare: false });
    } else {
      setNotice(out ? `Swapped ${nameFor(out)} for ${nameFor(id)}.` : `Added ${nameFor(id)} to the XI.`);
    }
  }

  function removePlayer(id: string) {
    commit(team, { ...xi, ids: xi.ids.filter(player => player !== id), impactFor: xi.impactFor === id ? null : xi.impactFor });
    setPicker(null);
    setNotice(`Removed ${nameFor(id)}.`);
  }

  function choosePlayer(id: string, checkConstraints: boolean) {
    if (picker?.kind === "impact") {
      const fallback = assessed?.swap_slot_player_id;
      commit(team, { ...xi, impact: id, impactFor: xi.impactFor ?? fallback ?? null });
      setPicker(null);
      setNotice(`Named ${nameFor(id)} as Impact Sub.`);
    } else if (picker) changePlayer(id, picker.out, checkConstraints);
  }

  const selectedPurse = assessed?.xi_spend_cr ?? spend;
  const overseas = assessed?.overseas_count ?? os;
  const budget = assessed?.cap_cr ?? SQUAD_CAP;
  const target = assessed?.xi_cap_target_cr ?? XI_TARGET;
  const projections = assessed?.projection;
  const stagedBlocked = !staged ? "" : staged.player_id === xi.impact ? "Already the Impact Sub"
    : selectedPurse + staged.recent_fair_cr > budget ? "Exceeds the squad cap"
    : staged.is_overseas && overseas + Number(Boolean(impact?.is_overseas)) >= 4 ? "Overseas limit reached" : "";
  const upgrades = (assessed?.suggested_swaps ?? []).filter(row =>
    availableIn2027(row) && (replacementSearch || row.marginal_wins_added > WINS_THRESHOLD)
    && (!underBudget || selectedPurse + row.net_cap_delta_cr <= target + 1e-6)
    && (!auctionPoolOnly || row.in_2027_auction_pool === true))
    .sort((a, b) => b.marginal_wins_added - a.marginal_wins_added);
  const visibleUpgrades = replacementSearch && showAllUpgrades ? upgrades : upgrades.slice(0, 5);
  const retainedBench = [...squad.reserve_players, ...squad.key_xi].filter(player => !xi.ids.includes(player.player_id));
  const constraintLabels = describeConstraints(replacement);
  const clearConstraints = () => {
    setScenarioReset(count => count + 1);
    setQuery(clearReplacement);
  };
  const projectedOptions = assessed?.validity.bowling_options_count;
  const altSpend = lens === "1yr" && xi.ids.every(id => isNum(catalog.get(id)?.win_now_fair_cr))
    ? xi.ids.reduce((sum, id) => sum + (catalog.get(id)?.win_now_fair_cr ?? 0), 0) : null;

  return (
    <section className="min-w-0 space-y-3" aria-label="Cap & Roster Builder">
      <Card ref={compactFranchise} pad={false} className="sticky top-[var(--header-h,52px)] z-20 p-2.5 lg:hidden">
        <div className="flex items-center justify-between gap-2 text-xs">
          <strong style={{ borderLeft: `3px solid ${franchiseColor(team)}` }} className="pl-1.5">{shortTeam(team)} <span className="num">{xi.ids.length}/11</span></strong>
          <span className="num">{cr(selectedPurse)} / ₹{target} Cr</span>
          <span className="num">{overseas}/4 OS</span>
        </div>
        {auctionBalance && <p className="num mt-1 text-xs text-muted">After your auction · {availability}</p>}
      </Card>
      <Card ref={desktopFranchise} pad={false} className="p-3 lg:sticky lg:top-[var(--header-h,52px)] lg:z-20">
        <div className="grid gap-3 lg:grid-cols-[minmax(13rem,0.75fr)_minmax(16rem,1fr)_minmax(0,1.15fr)]">
          <div className="min-w-0 border-l-4 pl-2.5" style={{ borderColor: franchiseColor(team) }}>
            <Field label="Franchise"><Select options={Object.keys(squads).sort()} value={team} onChange={pickTeam} /></Field>
            <p className="mt-1.5 text-xs text-muted">{shortVenue(squad.venue_canonical)}</p>
            <div className="mt-1.5 flex flex-wrap gap-1">
              {auctionBalance ? <Pill tone="turf">After your auction</Pill> : squad.roster_context && <Pill tone="turf">{squad.roster_context}</Pill>}
              {squad.mentor && <Pill>Mentor: {squad.mentor}</Pill>}
            </div>
            <p className="num mt-1 text-xs text-muted">{availability}</p>
          </div>
          <div>
            <div className="flex flex-wrap items-baseline justify-between gap-1.5"><strong className="text-sm">XI market spend</strong><strong className="num text-sm">{cr(selectedPurse)}</strong></div>
            {draftedCost !== null && <p className="num mt-1 text-xs text-muted">Drafted XI paid {cr(draftedCost, 2)}</p>}
            <div aria-hidden="true" className="relative mt-2 h-2 rounded-full bg-grid">
              <span className={cx("block h-full rounded-full", selectedPurse > budget ? "bg-crimson" : selectedPurse > target ? "bg-amber" : "bg-turf")} style={{ width: `${Math.min(100, selectedPurse / budget * 100)}%` }} />
              <span className="absolute top-[-2px] h-3 w-px bg-ink" style={{ left: `${target / budget * 100}%` }} />
            </div>
            <p className="mt-1.5 text-[11px] text-muted"><span className="num">₹{target} Cr</span> XI Target / <span className="num">₹{budget} Cr</span> Builder Cap</p>
            {altSpend != null && <p className="mt-0.5 text-[11px] text-muted"><span className="num">{cr(altSpend)}</span> win-now fair value</p>}
          </div>
          <div className="min-w-0">
            <div aria-label={`${overseas} of 4 overseas slots used`} className="mb-2 flex items-center gap-2 text-xs">
              <span className="num font-bold">{overseas}/4 overseas</span>
              <span aria-hidden="true" className="flex gap-1">{Array.from({ length: 4 }, (_, index) => <span key={index} className={cx("size-2.5 rounded-full border", index < overseas ? "border-turf bg-turf" : "border-hair bg-paper")} />)}</span>
            </div>
            <div className="flex flex-wrap gap-1">
              <Validity label="Keeper" valid={assessed?.validity.has_keeper} detail="The starting XI and any post-sub XI must have a wicketkeeper." />
              <Validity label="20 Overs" valid={assessed ? assessed.validity.has_20_overs && (knownStartingOvers == null || knownStartingOvers >= 20) : undefined} detail={`${projectedOptions ?? "—"} bowling options rated by the model.`} />
              <Validity label="≤4 OS" valid={assessed?.validity.overseas_compliant} detail="The XI and the Impact Sub combination must comply with the overseas limit." />
              <Validity label="Cap" valid={withinCap} detail={`Starting XI ${draftedCost === null ? "model fair value" : "purchase cost"} must fit within ₹${budget} Cr.`} />
            </div>
          </div>
        </div>
        {squad.notable_trades?.length > 0 && <p className="mt-2 text-xs text-muted"><strong className="text-ink">Key Trades</strong> · {squad.notable_trades.join(" · ")}</p>}
        <div className="mt-2 flex flex-wrap items-end justify-between gap-x-4 gap-y-2 border-t border-hair pt-2">
          <div className="flex flex-wrap gap-x-4 gap-y-2">
            <Projection label="Projected wins" value={fmtNum(projections?.projected_wins, 1)} delta={projections?.wins_delta} />
            <Projection label="Playoff chance" value={fmtProb(projections?.playoff_prob, 0)} delta={isNum(projections?.playoff_prob_delta) ? projections.playoff_prob_delta * 100 : null} percent />
            <Projection label="Title chance" value={fmtProb(projections?.title_prob, 0)} delta={isNum(projections?.title_prob_delta) ? projections.title_prob_delta * 100 : null} percent />
            {xi.ids.length < 11 && <Pill tone="amber" className="self-center">Provisional</Pill>}
          </div>
          <div className="flex flex-wrap gap-1.5">
            <button type="button" className={action} disabled={!rosters[team]?.history.length} onClick={undo}>Undo</button>
            <button type="button" className={action} onClick={() => { commit(team, startingXI(squad)); setPicker(null); setNotice("Restored the franchise’s baseline XI."); }}>Reset XI</button>
            <button type="button" className={action} disabled={!canSimulate} onClick={() => setHandoffError(!handoffXI(team, xiPlayers, "roster", `${shortTeam(team)} Roster Builder XI`, "match"))}>Simulate Match →</button>
            <button type="button" className={cx(action, "primary")} disabled={!canSimulate} onClick={() => setHandoffError(!handoffXI(team, xiPlayers, "roster", `${shortTeam(team)} Roster Builder XI`))}>Simulate Season →</button>
          </div>
        </div>
        {handoffError && <p role="alert" className="mt-2 text-xs text-crimson">Session storage is unavailable. Enable it to send your XI to the simulator.</p>}
      </Card>

      <ScenarioBar key={scenarioReset} team={team} squads={squads} rosters={rosters} catalog={catalog} replacementActive={Boolean(replacement)} onReplacement={route => {
        setPicker(null);
        setNotice("");
        setFulfilledSwap(null);
        setQuery({ ...clearReplacement, ...Object.fromEntries(route.query) });
        setReplacementSubmissions(count => count + 1);
      }} onApply={(targetTeam, next, before, message) => {
        commit(targetTeam, next, before); setPicker(null); setNotice(message); if (targetTeam !== team) onTeam(targetTeam);
      }} />
      {fulfilledSwap && <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-900">
        <p role="status"><strong>Constraint fulfilled</strong> · Replaced {fulfilledSwap.outName} with {fulfilledSwap.inName}{" "}
          ({fmtSigned(fulfilledSwap.deltaWins, Math.abs(fulfilledSwap.deltaWins) < 0.05 ? 2 : 1, " wins")})</p>
        <div className="flex flex-wrap gap-1.5">
          <button type="button" className={action} onClick={undo}>Undo swap</button>
          <button type="button" className={action} aria-expanded={fulfilledSwap.compare}
            onClick={() => setFulfilledSwap({ ...fulfilledSwap, compare: !fulfilledSwap.compare })}>
            {fulfilledSwap.compare ? "Hide other options" : "Compare other options"}
          </button>
          <button type="button" className={action} onClick={clearConstraints}>Clear constraints</button>
        </div>
      </div>}
      {notice && <div role="status" className="flex flex-wrap items-center justify-between gap-1 rounded-lg border border-turf/25 bg-turf-soft/60 px-3 py-2 text-sm text-turf-strong">
        <span>{notice}</span>{rosters[team]?.history.length > 0 && <button className={action} type="button" onClick={undo}>Undo</button>}
      </div>}
      {evaluation.error != null && canEvaluate && <ErrorBanner error={evaluation.error} onRetry={evaluation.reload} compact />}
      <div className="grid min-w-0 items-start gap-3 lg:grid-cols-[minmax(0,1.16fr)_minmax(0,0.84fr)]">
        <Card>
          <SectionTitle title="Playing XI" subtitle="Fair value and WAR follow the shared valuation lens." right={<Pill>{xi.ids.length}/11</Pill>} />
          {staged && <div ref={stagedBanner} className="mb-3 flex scroll-mt-[calc(var(--header-h,52px)+3.5rem)] flex-wrap items-center justify-between gap-2 rounded-lg border border-turf/25 bg-turf-soft/55 p-2.5 text-sm lg:scroll-mt-[calc(var(--header-h,52px)+11rem)]">
            <span><strong>{label(staged)}</strong> {xi.ids.includes(staged.player_id) ? "is already in the XI." : xi.ids.length < 11 ? "is ready to add." : "is staged. Choose a player to swap."}</span>
            <div className="flex gap-1.5">
              {xi.ids.length < 11 && !xi.ids.includes(staged.player_id) && <button type="button" className={action} disabled={Boolean(stagedBlocked)} title={stagedBlocked || undefined} onClick={() => changePlayer(staged.player_id, null)}>{stagedBlocked || "Add to XI"}</button>}
              <button type="button" className={action} aria-label="Clear staged player" onClick={onClearStaged}><X size={13} /></button>
            </div>
          </div>}
          <ol className="divide-y divide-hair">
            {xi.ids.map((id, index) => {
              const row = catalog.get(id);
              const rosterPlayer = squadPlayers.get(id);
              const modeled = hasIplHistory(historyFor(id));
              const cap = playerOvers(row) ?? (squad.bowling_options.includes(id) ? 4 : null);
              return <li key={id} className={cx("grid grid-cols-[1.35rem_minmax(0,1fr)] gap-x-2 gap-y-1.5 py-2.5 sm:grid-cols-[1.4rem_minmax(0,1fr)_auto] sm:items-center",
                id === targetedSlot && "rounded-lg bg-turf-soft/60 px-2")}>
                <span className="num pt-0.5 text-xs font-semibold text-muted">{index + 1}</span>
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-1">
                    {modeled ? <a className="break-words text-sm font-bold hover:text-turf-strong hover:underline" href={href("players", [id])}>{nameFor(id)}</a>
                      : <><strong className="break-words text-sm">{nameFor(id)}</strong><Pill>No IPL appearances · {squad.squad_season}</Pill></>}
                    {id === targetedSlot && <Pill tone="turf">Replacement target</Pill>}
                    {(rosterPlayer?.is_overseas ?? row?.is_overseas) && <Pill tone="amber">OS</Pill>}{(rosterPlayer?.is_keeper ?? row?.is_keeper) && <Pill tone="turf">WK</Pill>}
                  </div>
                  <div className="mt-0.5 flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-xs text-muted">
                    <span>{row?.archetype || row?.primary_role || rosterPlayer?.role}</span>
                    {cap != null && cap > 0 && <span className="num">Up to {cap} overs</span>}
                    {draftPrices?.[id] && <span className="num whitespace-nowrap">{draftPrices[id].retained ? "Retention" : "Auction price"} {cr(draftPrices[id].cr, 2)}</span>}
                    {row && <span className="num whitespace-nowrap">Model fair value {cr(fair(row, lens))} · {fmtNum(war(row, lens), 2)} WAR</span>}
                  </div>
                </div>
                <div className="col-start-2 flex flex-wrap gap-1.5 sm:col-start-3">
                  <button type="button" aria-label={`Swap ${nameFor(id)}`} onClick={event => openPicker({ kind: "slot", out: id }, event.currentTarget)} className={action}>Swap</button>
                  <button type="button" aria-label={`Remove ${nameFor(id)}`} onClick={() => removePlayer(id)} className={action}>Remove</button>
                </div>
              </li>;
            })}
          </ol>
          {xi.ids.length < 11 && <button type="button" className={cx(action, "mt-2")} onClick={event => openPicker({ kind: "slot", out: null }, event.currentTarget)}><Plus size={13} /> Add player</button>}
          {retainedBench.length > 0 && <div className="mt-3 border-t border-hair pt-3">
            <h3 className="text-xs font-bold">{squad.squad_season} Retained Bench</h3>
            <ul className="mt-1.5 flex flex-wrap gap-1">
              {retainedBench.map(player => <li key={player.player_id} className="flex items-center gap-1"><Pill>
                {player.display_name}{!hasIplHistory(player) && ` · No IPL appearances · ${squad.squad_season}`}
              </Pill>{player.is_keeper && <Pill tone="turf">WK</Pill>}</li>)}
            </ul>
          </div>}
          <div className="mt-3 rounded-lg border border-dashed border-hair bg-chalk/65 p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div><h3 className="text-sm font-bold">Impact Sub <span className="text-xs font-normal text-muted">· optional</span></h3>
                {xi.impact && <p className="mt-0.5 text-sm">{nameFor(xi.impact)}{impact?.is_overseas && <> <Pill tone="amber">OS</Pill></>}</p>}
              </div>
              <div className="flex flex-wrap gap-1.5"><button type="button" className={action} onClick={event => openPicker({ kind: "impact" }, event.currentTarget)}>{xi.impact ? "Change sub" : "Choose sub"}</button>
                {xi.impact && <button type="button" className={action} onClick={() => commit(team, { ...xi, impact: null, impactFor: null })}>Clear sub</button>}</div>
            </div>
            {xi.impact && xi.ids.length > 0 && <Field label="Replaces" className="mt-2 max-w-56">
              <Select options={xi.ids.map(id => ({ value: id, label: nameFor(id) }))} value={xi.impactFor ?? assessed?.swap_slot_player_id ?? ""} placeholder="Choose XI player"
                onChange={value => commit(team, { ...xi, impactFor: value || null })} />
            </Field>}
          </div>
        </Card>

        <div className="min-w-0 space-y-3">
          {assessed && <PhaseBalance data={assessed} />}
          <div ref={upgradesPanel}>
          <p role="status" aria-live="polite" className="sr-only">
            {replacementSearch && (assessed ? `${upgrades.length} replacement candidates found.`
              : evaluation.error ? "Replacement candidates could not be loaded." : "Finding replacement candidates.")}
          </p>
          {assessed ? <>
            {(!fulfilledSwap || fulfilledSwap.compare) && <Card>
              <SectionTitle title={replacementSearch && !visibleUpgrades.some(row => row.marginal_wins_added > WINS_THRESHOLD)
                ? "Other constrained candidates" : "Top targeted upgrades"} subtitle={assessed.swap_slot_player_id ? `Ranked by projected change in wins for ${nameFor(assessed.swap_slot_player_id)}’s slot.` : "Ranked by projected change in wins for this XI."} right={<div className="flex flex-wrap gap-x-3 gap-y-1">
                <label className="inline-flex items-center gap-1.5 text-xs font-semibold">
                  <input type="checkbox" className="accent-turf" checked={underBudget} onChange={event => setUnderBudget(event.target.checked)} /> Under-budget only
                </label>
                <AuctionPoolToggle checked={auctionPoolOnly} onChange={setAuctionPoolOnly} />
              </div>} />
              {replacementSearch && <div className="mb-2 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-turf/25 bg-turf-soft/60 px-3 py-2 text-sm">
                <p>{targetedSlot ? <>Replacing <strong>{nameFor(targetedSlot)}</strong></> : <strong>Replacement search</strong>}
                  {constraintLabels.length > 0 && <span className="text-ink-soft"> · {constraintLabels.join(" · ")}</span>}
                </p>
                {!fulfilledSwap && <button type="button" className={action} onClick={clearConstraints}>Clear constraints</button>}
              </div>}
              {visibleUpgrades.length > 0 ? <ul id="roster-upgrade-candidates" className="divide-y divide-hair">
                {visibleUpgrades.map(row => {
                  const delta = normalizeWins(row.marginal_wins_added);
                  const deathBowlingFit = replacementSearch?.specialty === "death" && row.primary_role !== "Batter";
                  const reason = delta > WINS_THRESHOLD
                    ? deathBowlingFit ? "Death bowling fit · improves projected wins" : row.fit_reason
                    : delta < 0 ? "Matches constraints · lower projected wins" : "Matches constraints · lateral depth";
                  return <li key={row.player_id} className="flex flex-wrap items-center justify-between gap-2 py-2.5">
                    <div className="min-w-0 basis-44 grow">
                      <div className="flex flex-wrap items-center gap-1.5"><strong className="text-sm">{label(row)}</strong><AcquisitionBadge team={team} player={row} /></div>
                      <p className="mt-0.5 text-xs text-muted">{reason}</p>
                      <p className="num mt-1 text-xs">{cr(fair(row, lens))} · <strong className={delta < 0 ? "text-crimson" : delta > WINS_THRESHOLD ? "text-turf-strong" : "text-ink"}>{fmtSigned(delta, 2)} wins</strong></p>
                      <Pill tone={selectedPurse + row.net_cap_delta_cr <= target + 1e-6 ? "turf" : "amber"} className="num mt-1">
                        {selectedPurse + row.net_cap_delta_cr <= target + 1e-6
                          ? "Within ₹" + target + " Cr target"
                          : "+" + cr(selectedPurse + row.net_cap_delta_cr - target) + " over target"}
                      </Pill>
                    </div>
                    <button type="button" className={action} onClick={() => changePlayer(row.player_id, assessed.swap_slot_player_id)}>{assessed.swap_slot_player_id ? "Swap into XI" : "Add to XI"}</button>
                  </li>;
                })}
              </ul> : replacement ? <EmptyState
                title={!targetedSlot && (replacement.remove_player_id || replacement.nationality || replacement.role || replacement.specialty)
                  ? "No current XI player matches the replacement request" : "No eligible market players meet all active constraints"}
                hint={targetedSlot && replacement.max_cr != null
                  ? <button type="button" className={action} onClick={() => setQuery({ max_cr: null })}>Remove price cap</button>
                  : "Clear the constraints to see the available upgrades."}
              /> : <EmptyState title={auctionPoolOnly ? "No auction-pool upgrades meet the active filters"
                : underBudget ? "No projected upgrades fit the XI budget target" : "No projected upgrades fit this cap and overseas limit"} />}
              {replacementSearch && upgrades.length > 5 && <button type="button" className={cx(action, "mt-2")}
                aria-controls="roster-upgrade-candidates" aria-expanded={showAllUpgrades}
                onClick={() => setExpandedUpgradesKey(showAllUpgrades ? null : evalKey)}>
                {showAllUpgrades ? "Show top 5" : `Show all ${upgrades.length} candidates`}
              </button>}
            </Card>}
          </> : canEvaluate ? <SkeletonCard height="h-52" /> : hasUnmodeledPlayers
            ? <EmptyState title="Use players with IPL history for simulation" hint="Swap or remove players with no IPL appearances to evaluate this lineup." />
            : <EmptyState title="Add at least seven players for a roster evaluation" hint="Phase balance, validity and season projections update as you build your XI." />}
          </div>
        </div>
      </div>

      {picker && <ReplacementPicker key={JSON.stringify([constraintKey, picker])} picker={picker} team={team} squad={squad} xi={xi} catalog={catalog}
        staged={staged} lens={lens} replacement={canEvaluate ? replacement : undefined} trigger={pickerTrigger.current}
        auctionPoolOnly={auctionPoolOnly} onPick={choosePlayer} onClose={() => setPicker(null)} />}
    </section>
  );
}

function Validity({ label: title, valid, detail }: { label: string; valid?: boolean; detail: string }) {
  return <span title={detail} className="inline-flex"><Pill tone={valid == null ? "slate" : valid ? "turf" : "crimson"}>
    <span aria-label={valid == null ? "Awaiting evaluation" : valid ? "Passed" : "Needs attention"}>{valid == null ? "·" : valid ? "✓" : "!"}</span> {title}
  </Pill></span>;
}

function Projection({ label: title, value, delta, percent }: { label: string; value: string; delta?: number | null; percent?: boolean }) {
  return <div><p className="text-[11px] font-semibold text-muted">{title}</p>
    <div className="flex flex-wrap items-baseline gap-1"><strong className="num text-sm">{value}</strong>
      {isNum(delta) && <span title="Change vs baseline XI">
        {Math.abs(delta) < 0.05 ? <Pill>Baseline</Pill> : <Delta delta={delta} digits={1} unit={percent ? " pp" : ""} />}
      </span>}
    </div>
  </div>;
}

function PhaseBalance({ data }: { data: RosterEvalResponse }) {
  return (
    <Card>
      <SectionTitle title="Phase balance" subtitle="Percentiles against the current IPL franchise XIs." />
      <dl className="space-y-2">
        {data.balance_matrix.map(row => <div key={row.dimension} className="grid grid-cols-[5rem_minmax(0,1fr)_4.25rem] items-center gap-2">
          <dt className="text-xs font-semibold text-ink-soft">{phaseLabels[row.dimension]}</dt>
          <dd aria-hidden="true" className="h-2 rounded-full bg-grid"><span className={cx("block h-full rounded-full", row.status === "strength" ? "bg-turf" : row.status === "gap" ? "bg-crimson" : "bg-[#90a59c]")} style={{ width: `${Math.max(0, Math.min(100, row.percentile))}%` }} /></dd>
          <dd className="text-right text-xs"><HeatCell className="w-full" value={`${Math.round(row.percentile)} pct`} percentile={row.percentile} /></dd>
        </div>)}
      </dl>
      {data.detected_gaps.length > 0 && <ul className="mt-3 space-y-1 border-t border-hair pt-2">
        {data.detected_gaps.map(row => <li className="flex flex-wrap items-center justify-between gap-1 text-xs" key={row.dimension}>
          <span className="text-ink-soft">{row.gap}</span><span className="num rounded bg-amber-soft px-1.5 py-0.5 text-amber">Severity {fmtNum(row.severity, 2)}</span>
        </li>)}
      </ul>}
    </Card>
  );
}

function ReplacementPicker({ picker, team, squad, xi, catalog, staged, lens, replacement, trigger, auctionPoolOnly, onPick, onClose }: {
  picker: Picker; team: string; squad: DefaultSquad; xi: XI; catalog: Map<string, RosterPlayer>;
  staged: TwinPlayer | null; lens: ValuationLens; replacement?: RosterReplacementConstraints;
  trigger: HTMLButtonElement | null; auctionPoolOnly: boolean;
  onPick: (id: string, checkConstraints: boolean) => void; onClose: () => void;
}) {
  const [q, setQ] = useState("");
  const [showAllPlayers, setShowAllPlayers] = useState(false);
  const [poolOnly, setPoolOnly] = useState(auctionPoolOnly);
  const dialog = useRef<HTMLDialogElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const out = picker.kind === "slot" ? picker.out : null;
  const remaining = xi.ids.filter(id => id !== out);
  const eligible = picker.kind === "impact" ? xi.ids : remaining;
  const overseas = eligible.filter(id => catalog.get(id)?.is_overseas).length;
  const reservedOverseas = picker.kind === "slot" && xi.impact && catalog.get(xi.impact)?.is_overseas ? 1 : 0;
  const openOs = Math.max(0, 4 - overseas - reservedOverseas);
  const budget = SQUAD_CAP - remaining.reduce((total, id) => total + (catalog.get(id)?.recent_fair_cr ?? 0), 0);
  const constraintLabels = describeConstraints(replacement);
  const hasConstraints = Boolean(out && constraintLabels.length);
  const filtered = hasConstraints && !showAllPlayers;
  const constrained = useAsync(signal => api.moneyballRosterEval({
    team_name: team, venue_canonical: squad.venue_canonical, xi_ids: xi.ids, cap_cr: SQUAD_CAP,
    impact_sub_id: xi.impact, swap_slot_player_id: xi.impactFor,
    replacement: { ...replacement, lens, remove_player_id: out ?? undefined }, limit: MARKET_POOL_LIMIT,
  }, signal), JSON.stringify([team, xi, replacement, out]), filtered);
  const canLoadGaps = !filtered && picker.kind === "slot" && remaining.length >= 7
    && remaining.every(player_id => hasIplHistory(catalog.get(player_id) ?? { player_id }));
  const gaps = useAsync(signal => api.moneyballSquadGaps({
    team_name: team, current_xi_ids: remaining, venue_canonical: squad.venue_canonical,
    budget_cr: Math.max(0, budget), max_overseas_add: openOs, limit: 8,
  }, signal), JSON.stringify([team, remaining, budget, openOs]), canLoadGaps);
  const recommendations = filtered ? constrained.data?.suggested_swaps : gaps.data?.recommendations;
  const fits = new Map((recommendations ?? []).map((row, index) => [row.player_id, { reason: row.fit_reason, rank: index }]));
  const pool = filtered ? constrained.data?.suggested_swaps ?? [] : [...catalog.values()].filter(row =>
    !xi.ids.includes(row.player_id) && row.player_id !== xi.impact
    && (!row.is_overseas || openOs > 0)
    && (picker.kind === "impact" || row.recent_fair_cr <= budget + 1e-6));
  const needle = q.trim().toLowerCase();
  const options = pool.filter(row => hasIplHistory(row) && availableIn2027(row) && (!poolOnly || row.in_2027_auction_pool === true)
    && (!needle || [label(row), row.archetype, row.country].some(value => value?.toLowerCase().includes(needle))))
    .sort((a, b) => Number(b.player_id === staged?.player_id) - Number(a.player_id === staged?.player_id)
      || (fits.get(a.player_id)?.rank ?? 999) - (fits.get(b.player_id)?.rank ?? 999)
      || (war(b, lens) ?? 0) - (war(a, lens) ?? 0));

  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    element.showModal();
    search.current?.focus();
    return () => {
      element.close();
      if (trigger?.isConnected) trigger.focus({ preventScroll: true });
    };
  }, [trigger]);

  return (
    <dialog ref={dialog} aria-labelledby="moneyball-replacement-title" onCancel={event => { event.preventDefault(); onClose(); }}
      onKeyDown={event => {
        if (event.key !== "Escape") return;
        event.preventDefault();
        event.stopPropagation();
        onClose();
      }}
      onClick={event => { if (event.target === event.currentTarget) onClose(); }}
      className="fixed inset-0 m-auto max-h-[90dvh] w-[calc(100%-1.5rem)] max-w-xl overflow-y-auto rounded-xl border border-hair bg-paper text-ink shadow-xl backdrop:bg-night/45">
      <div className="p-4 sm:p-5">
        <div className="sticky top-0 z-10 space-y-2 border-b border-hair bg-paper pb-3">
          <div className="flex items-start justify-between gap-2">
            <div><p className="eyebrow">Roster shortlist</p><h2 id="moneyball-replacement-title" className="editorial-heading text-2xl">{picker.kind === "impact" ? "Choose Impact Sub" : out ? `Replace ${catalog.has(out) ? label(catalog.get(out)!) : "XI player"}` : "Add to the XI"}</h2></div>
            <button type="button" aria-label="Close replacement picker" className={cx(action, "shrink-0")} onClick={onClose}><X size={17} /></button>
          </div>
          <p className="text-xs text-muted">{picker.kind === "slot" && <><span className="num">{cr(Math.max(0, budget))}</span> 3-year cap room · </>}<span className="num">{openOs}</span> overseas slots available</p>
          {hasConstraints && <div className="flex flex-wrap items-center gap-2">
            {filtered && <Pill tone="turf">Filtered · {constraintLabels.join(" · ")}</Pill>}
            <button type="button" className={action} onClick={() => setShowAllPlayers(!showAllPlayers)}>
              {filtered ? "Show all players" : "Apply active constraints"}
            </button>
          </div>}
          <input ref={search} type="search" className={inputCls} aria-label="Search available players" placeholder="Search available players" value={q} onChange={event => setQ(event.target.value)} />
          <AuctionPoolToggle checked={poolOnly} onChange={setPoolOnly} />
        </div>
        {!filtered && gaps.error != null && <div className="mt-2"><ErrorBanner error={gaps.error} onRetry={gaps.reload} compact /></div>}
        {filtered && constrained.error != null ? <div className="mt-2"><ErrorBanner error={constrained.error} onRetry={constrained.reload} compact /></div>
          : filtered && constrained.loading && !constrained.data ? <p role="status" className="py-3 text-sm text-muted">Finding matching players…</p>
          : options.length ? <ul className="divide-y divide-hair">
          {(filtered ? options : options.slice(0, 24)).map(row => {
            const fit = fits.get(row.player_id);
            return <li key={row.player_id} className="flex flex-wrap items-center justify-between gap-2 py-2.5">
              <div className="min-w-0 grow basis-40">
                <div className="flex flex-wrap items-center gap-1"><strong className="text-sm">{label(row)}</strong>{row.player_id === staged?.player_id && <Pill tone="turf">Staged</Pill>}{row.is_overseas && <Pill tone="amber">OS</Pill>}{row.is_keeper && <Pill>WK</Pill>}<AcquisitionBadge team={team} player={row} /></div>
                <p className="mt-1 text-xs text-muted">{[row.archetype ?? row.primary_role, row.country].filter(Boolean).join(" · ")}</p>
                {fit && <p className="text-xs text-muted">{fit.reason}</p>}
                <p className="num mt-0.5 text-xs">{cr(fair(row, lens))} · {fmtNum(war(row, lens), 2)} WAR</p>
              </div>
              <button type="button" className={action} onClick={() => onPick(row.player_id, !showAllPlayers)}>{picker.kind === "slot" && out ? "Swap in" : "Select"}</button>
            </li>;
          })}
        </ul> : <div className="pt-3"><EmptyState title={filtered ? "No players match the active constraints" : "No matching players fit the cap and overseas slots"} /></div>}
      </div>
    </dialog>
  );
}

type ScenarioEdit = { team: string; add?: string; remove?: string };
type ScenarioRead = {
  response: JevScenarioResponse; edit: ScenarioEdit; local: boolean; dirty: boolean;
  applied?: { team: string; before: XI; after: XI };
  replacementSearch?: boolean;
  message?: string;
};

const normalizeName = (value: string) => value.normalize("NFKD").replace(/[^a-z0-9]+/gi, " ").trim().toLowerCase();

function matchPlayer(fragment: string, catalog: Map<string, RosterPlayer>) {
  const term = normalizeName(fragment);
  if (!term) return undefined;
  if (catalog.has(fragment)) return fragment;
  const rows = [...catalog.values()];
  const names = (row: RosterPlayer) => [row.full_name, row.display_name, row.short_name].filter((name): name is string => Boolean(name)).map(normalizeName);
  const exact = rows.filter(row => names(row).includes(term));
  if (exact.length === 1) return exact[0].player_id;
  const partial = rows.filter(row => names(row).some(name => ` ${name} `.includes(` ${term} `)));
  return partial.length === 1 ? partial[0].player_id : undefined;
}

function matchTeam(fragment: string, squads: Record<string, DefaultSquad>) {
  const term = normalizeName(fragment);
  return Object.keys(squads).find(team => normalizeName(team) === term || normalizeName(shortTeam(team)) === term);
}

function explicitScenario(text: string, team: string, squads: Record<string, DefaultSquad>, catalog: Map<string, RosterPlayer>): ScenarioEdit | null {
  const input = text.trim().replace(/[.!?]+$/, "");
  const without = /^(?:what if\s+)?(.+?)\s+without\s+(.+)$/i.exec(input);
  const add = /^(?:add|sign)\s+(.+?)(?:\s+to\s+(.+?))?(?:\s+for\s+(.+))?$/i.exec(input);
  const replace = /^(?:replace|swap)\s+(.+?)\s+(?:with|for)\s+(.+?)(?:\s+(?:in|at|for)\s+(.+))?$/i.exec(input);
  const remove = /^(?:remove|drop)\s+(.+?)(?:\s+from\s+(.+))?$/i.exec(input);
  const parts = without ? { team: without[1], remove: without[2] }
    : add ? { team: add[2], add: add[1], remove: add[3] }
    : replace ? { team: replace[3], add: replace[2], remove: replace[1] }
    : remove ? { team: remove[2], remove: remove[1] } : null;
  if (!parts) return null;
  const target = parts.team ? matchTeam(parts.team, squads) : team;
  const incoming = parts.add ? matchPlayer(parts.add, catalog) : undefined;
  const outgoing = parts.remove ? matchPlayer(parts.remove, catalog) : undefined;
  if (!target || (parts.add && !incoming) || (parts.remove && !outgoing)) return null;
  return { team: target, add: incoming, remove: outgoing };
}

function ScenarioBar({ team, squads, rosters, catalog, replacementActive, onApply, onReplacement }: {
  team: string; squads: Record<string, DefaultSquad>; rosters: RosterBook; catalog: Map<string, RosterPlayer>;
  replacementActive: boolean;
  onReplacement: (route: Route) => void;
  onApply: (team: string, xi: XI, before: XI | undefined, message: string) => void;
}) {
  const [text, setText] = useState("");
  const [reading, setReading] = useState(false);
  const [read, setRead] = useState<ScenarioRead | null>(null);
  const [error, setError] = useState<unknown>(null);
  const abort = useRef<AbortController | null>(null);
  const latestRosters = useRef(rosters);
  latestRosters.current = rosters;
  useEffect(() => () => abort.current?.abort(), []);
  useEffect(() => {
    if (!replacementActive) setRead(current => current?.replacementSearch ? null : current);
  }, [replacementActive]);

  const name = (id: string) => {
    const player = catalog.get(id);
    return player ? label(player) : Object.values(squads).flatMap(squad => squad.key_xi).find(row => row.player_id === id)?.full_name ?? id;
  };

  function apply(draft: ScenarioRead) {
    const { edit } = draft;
    if (!squads[edit.team]) {
      setRead({ ...draft, message: "Choose an IPL franchise for this scenario." });
      return;
    }
    if (!edit.add && !edit.remove) {
      setRead({ ...draft, message: "Choose a player to add, remove or swap." });
      return;
    }
    const existing = latestRosters.current[edit.team]?.xi ?? startingXI(squads[edit.team]);
    const revised = draft.applied?.team === edit.team && existing === draft.applied.after ? draft.applied.before : undefined;
    const base = revised ?? existing;
    if (edit.remove && !base.ids.includes(edit.remove)) {
      setRead({ ...draft, message: `${name(edit.remove)} is outside ${shortTeam(edit.team)}’s current XI. Choose another outgoing player to apply this scenario.` });
      return;
    }
    if (edit.add && base.ids.includes(edit.add)) {
      setRead({ ...draft, message: `${name(edit.add)} is already in this XI.` });
      return;
    }
    if (edit.add && !edit.remove && base.ids.length >= 11) {
      setRead({ ...draft, message: "The XI is full. Choose an outgoing player to make this a swap." });
      return;
    }
    const ids = edit.remove
      ? edit.add ? base.ids.map(id => id === edit.remove ? edit.add! : id) : base.ids.filter(id => id !== edit.remove)
      : [...base.ids, edit.add!];
    const next: XI = { ids, impact: base.impact === edit.add ? null : base.impact, impactFor: base.impactFor === edit.remove ? edit.add ?? null : base.impactFor };
    if (!next.impact) next.impactFor = null;
    const message = edit.add && edit.remove ? `Swapped ${name(edit.remove)} for ${name(edit.add)}.`
      : edit.add ? `Added ${name(edit.add)} to the XI.` : `Removed ${name(edit.remove!)} from the XI.`;
    onApply(edit.team, next, revised, message);
    setRead({ ...draft, dirty: false, message: "Applied to the live XI.", applied: { team: edit.team, before: base, after: next } });
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const input = text.trim();
    if (!input || reading) return;
    abort.current?.abort();
    const controller = new AbortController();
    abort.current = controller;
    setReading(true);
    setError(null);
    setRead(null);
    try {
      const xiIds = latestRosters.current[team]?.xi.ids ?? squads[team].xi_ids;
      const response = await api.jevScenario(input, { team, page: "roster", xi_ids: xiIds }, controller.signal);
      if (controller.signal.aborted) return;
      const { draft } = response;
      if (response.status === "resolved" && response.action === "find_twins" && isRouteHash(response.target_hash)) {
        window.location.hash = response.target_hash;
        return;
      }
      if (response.status === "resolved" && response.action === "roster_swap" && !draft.add_player_id &&
          (draft.max_cr != null || draft.role || draft.nationality || draft.phase || /\b(?:replace|replacements?|swap)\b/i.test(input))) {
        setRead({
          response, edit: { team: draft.team ?? team, remove: draft.remove_player_id }, local: false, dirty: false,
          replacementSearch: true, message: "Updated the replacement search.",
        });
        onReplacement(parseHash(response.target_hash));
        return;
      }
      const rosterAction = response.action === "roster_swap" || response.action === "season_whatif";
      const resolved = response.status === "resolved" && rosterAction && Boolean(draft.add_player_id || draft.remove_player_id);
      const local = resolved ? null : explicitScenario(input, team, squads, catalog);
      const edit = local ?? { team: draft.team ?? team, add: draft.add_player_id, remove: draft.remove_player_id };
      const result: ScenarioRead = { response, edit, local: Boolean(local), dirty: false };
      if (resolved || local) apply(result);
      else setRead({ ...result, message: response.status === "clarify" ? "Check the scenario details before applying." : "Enter a roster change, such as “MI without Bumrah”." });
    } catch (problem) {
      if (!controller.signal.aborted) setError(problem);
    } finally {
      if (!controller.signal.aborted) setReading(false);
    }
  }

  const chips = read?.replacementSearch ? read.response.chips.map(chip => chip.key === "remove_player_id" && read.edit.remove
    ? { ...chip, label: "Replacing", value: name(read.edit.remove) }
    : chip.key === "action" ? { ...chip, value: "Find replacements" } : chip)
    : read ? scenarioChips(read, squads, latestRosters.current, catalog, name) : [];
  return (
    <Card>
      <SectionTitle title="Jev front-office scenario" subtitle="Describe a player change in plain English." />
      <form onSubmit={submit} className="flex flex-wrap gap-2">
        <input type="text" className={cx(inputCls, "basis-52 grow")} style={{ width: "auto" }} value={text} onChange={event => setText(event.target.value)}
          placeholder="MI without Bumrah" aria-label="Describe a roster scenario" />
        <button type="submit" className={cx(action, "primary")} disabled={reading || !text.trim()}>{reading ? "Reading…" : "Run Scenario"}</button>
      </form>
      {error != null && <div className="mt-2"><ErrorBanner error={error} compact /></div>}
      {read && (!read.replacementSearch || replacementActive) && <div className="mt-3 space-y-2">
        <ReadStrip decision={read.local ? { ...read.response.decision, source: "rules", reason: "Matched an explicit roster command against available IPL players and franchises." } : read.response.decision}
          chips={chips} summary={read.message} onChipSelect={read.replacementSearch ? undefined : (key, value) => {
            const edit = { ...read.edit };
            if (key === "team") edit.team = value;
            if (key === "remove") edit.remove = value || undefined;
            if (key === "add") edit.add = value || undefined;
            if (key === "action") {
              if (value === "remove") delete edit.add;
              if (value === "add") delete edit.remove;
            }
            setRead({ ...read, edit, message: "Review the edited scenario.", dirty: true });
          }} />
        {!read.replacementSearch && (read.dirty || (!read.applied && (read.edit.add || read.edit.remove))) && <button type="button" className={action} onClick={() => apply(read)}>Apply edited scenario</button>}
      </div>}
    </Card>
  );
}

function scenarioChips(read: ScenarioRead, squads: Record<string, DefaultSquad>, rosters: RosterBook, catalog: Map<string, RosterPlayer>, name: (id: string) => string) {
  const { edit } = read;
  const actions = [
    { value: "add", label: "Add player", prob: NaN },
    { value: "remove", label: "Remove player", prob: NaN },
    { value: "swap", label: "Swap players", prob: NaN },
  ];
  const actionName = edit.remove && edit.add ? "Swap players" : edit.remove ? "Remove player" : edit.add ? "Add player" : read.response.action;
  const live = squads[edit.team] ? rosters[edit.team]?.xi ?? startingXI(squads[edit.team]) : undefined;
  const playerOption = (id: string) => ({ value: id, label: name(id), prob: NaN });
  const original = (key: string) => read.local ? undefined : read.response.chips.find(chip => chip.key === key);
  const originalAction = original("action");
  const removeOptions = (live?.ids ?? []).filter(id => id !== edit.remove).map(playerOption);
  const addOptions = [...catalog.values()].filter(row => !live?.ids.includes(row.player_id) && row.player_id !== edit.add)
    .sort((a, b) => (b.projected_3yr_war ?? 0) - (a.projected_3yr_war ?? 0)).slice(0, 8).map(row => playerOption(row.player_id));
  return [
    { key: "action", label: "Action", value: actionName, confidence: originalAction?.confidence ?? null, uncertain: originalAction?.uncertain ?? false, alternatives: actions.filter(item => item.label !== actionName) },
    { key: "team", label: "Team", value: edit.team, confidence: null, uncertain: !squads[edit.team], alternatives: Object.keys(squads).filter(value => value !== edit.team).map(value => ({ value, label: value, prob: NaN })) },
    { key: "remove", label: "Out", value: edit.remove ? name(edit.remove) : null, confidence: null, uncertain: false, alternatives: [...removeOptions, ...(edit.remove ? [{ value: "", label: "No outgoing player", prob: NaN }] : [])] },
    { key: "add", label: "In", value: edit.add ? name(edit.add) : null, confidence: null, uncertain: false, alternatives: [...addOptions, ...(edit.add ? [{ value: "", label: "No incoming player", prob: NaN }] : [])] },
  ];
}
