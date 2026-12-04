import { useId, useState } from "react";
import { Area, Bar, BarChart, CartesianGrid, Cell, ComposedChart, LabelList, Legend, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ArrowLeft, ArrowRight, ChartLine, Crosshair, ListFilter, MapPin, Swords, Timer, Zap } from "lucide-react";
import { stringParams } from "../lib/prefs";
import { AdvancedFields, EMPTY_SPLIT, EraChips, activeFilterCount, bowlingOptions, filtersFromQuery, toApiFilters, useMeta, type SplitFilterState } from "../components/Filters";
import { ImpactCard } from "../components/ImpactCard";
import { BowlerAnalyticsCard } from "../components/BowlerAnalyticsCard";
import { PacingProfileCard } from "../components/PacingProfileCard";
import { PercentileGroup, type PercentileDatum } from "../components/PercentileBar";
import { SaveQuery } from "../components/SaveQuery";
import { ShareCardButton } from "../components/ShareCardButton";
import { AgePhasePill, ArchetypeBadge, AsyncBlock, C, Card, ChartLegend, DataTable, EmptyState, ErrorBanner, Field, FilterChips, FormPill, Pill, SectionTitle, Segmented, Select, Skeleton, SkeletonCard, Sparkline, Stat, ValueTierPill, axisProps, cx, franchiseColor, percentileRank, tooltipProps, type Column } from "../components/ui";
import { api } from "../lib/api";
import { fmtInt, fmtNum, fmtPct, fmtSigned, isNum, shortVenue, ballsToOvers } from "../lib/format";
import { useAsync, type AsyncState } from "../lib/hooks";
import { href, navigate, replaceRoute, type Route } from "../lib/router";
import { average, bowlingSR, economy, forRole, outs, splitMatchups, strikeRate, unwrapSummary } from "../lib/stats";
import type { BattingSummary, BowlingSummary, BowlingTypeSplitRow, GroundSplitRow, InningsSplitRow, MatchupRow, MetaFilters, MoneyballRole, MoneyballTwinsResponse, PeerSplitRates, PhaseSplitRow, PlayerDna6, PlayerProfile, Role, SplitStatRow, TwinPlayer, WarRow } from "../types/api";
import { PHASES } from "../types/api";

const PACE_TYPES = new Set(["Right-arm Pace", "Left-arm Pace"]);

let historicalBoard: Promise<WarRow[]> | undefined;

function historicalWar() {
  historicalBoard ??= api.moneyballWar({ active_since: 2008, sort: "total_war", limit: 400 }).then(result => result.players).catch(error => {
    historicalBoard = undefined;
    throw error;
  });
  return historicalBoard;
}

const analyticsTabs = [
  { value: "career", label: "Career trend" },
  { value: "splits", label: "Splits" },
  { value: "impact", label: "Impact / WPA" },
  { value: "pacing", label: "Pacing & bowling" },
  { value: "matchups", label: "Matchups" },
] as const;
type AnalyticsTab = typeof analyticsTabs[number]["value"];

export default function PlayerDetailView({ playerId, route }: { playerId: string; route: Route }) {
  const meta = useMeta();
  const filters = filtersFromQuery(route.query);
  const apiFilters = toApiFilters(filters);
  const profile = useAsync(signal => api.player(playerId, apiFilters, signal), `player-profile:${playerId}|${JSON.stringify(apiFilters)}`);
  const scouting = useAsync(signal => api.moneyballTwins(playerId, { limit: 3 }, signal), `player-scouting:${playerId}`);
  const squads = useAsync(signal => api.moneyballSquads(signal), "moneyball-squads", !!scouting.data?.target_qualified);
  const [section, setSection] = useState<AnalyticsTab>("career");

  const p = profile.data;
  const target = scouting.data?.target;
  const playerRole = target?.primary_role ?? (p ? careerRole(p) : "Batter");
  const defaultRole: Role = playerRole === "Bowler" ? "bowling" : "batting";
  const roleParam = route.query.get("role");
  const role = roleParam === "batting" || roleParam === "bowling" ? roleParam : defaultRole;
  const controls = { role: roleParam, sort: route.query.get("sort"), min_balls: route.query.get("min_balls"),
    ids: route.query.get("ids"), batter: route.query.get("batter"), bowler: route.query.get("bowler"),
    batter_name: route.query.get("batter_name"), bowler_name: route.query.get("bowler_name") };
  const selection = stringParams({ ...controls, ...apiFilters });
  const setFilters = (value: SplitFilterState) => replaceRoute("players", [playerId], { ...controls, ...toApiFilters(value) });
  const franchise = Object.values(squads.data?.squads ?? {}).find(squad => [...squad.xi_ids, ...squad.reserves].includes(playerId))?.team;
  const twins = scouting.data?.style_twins?.length ? scouting.data.style_twins : scouting.data?.twins ?? [];

  return <div className="space-y-5">
    <a href={href("players", [], selection)} className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-muted hover:text-ink">
      <ArrowLeft size={15} /> All players
    </a>
    {!p && <AsyncBlock state={profile} skeleton={<SkeletonCard height="h-80" />}>{() => null}</AsyncBlock>}
    {p && <>
      <ScoutingHero p={p} scouting={scouting} team={franchise} playerRole={playerRole} role={role} route={route} />
      <PlayerSplitBar role={role} setRole={value => replaceRoute("players", [playerId], { ...selection, role: value })}
        filters={filters} setFilters={setFilters} meta={meta} loading={profile.loading} playerId={playerId} selection={selection} />
      {profile.error != null && <ErrorBanner error={profile.error} onRetry={profile.reload} compact />}
      <div className={cx("transition-opacity", profile.loading && "opacity-60")}>
        <CareerStatStrip p={p} role={role} filtered={activeFilterCount(filters) > 0} />
      </div>
      {scouting.data?.target_qualified && twins.length > 0 && <PlayerTwins twins={twins} playerId={playerId} role={role} />}
      <section aria-label="Player analytics" className={cx("space-y-4 transition-opacity", profile.loading && "opacity-60")}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="font-editorial text-2xl font-semibold">Player analytics</h2>
          <Segmented ariaLabel="Player analytics section" size="sm" value={section} onChange={setSection} options={[...analyticsTabs]} />
        </div>
        {section === "career" && <SeasonSection rows={p.splits?.by_season ?? []} role={role} />}
        {section === "splits" && <div className="space-y-4">
          <div className="grid gap-4 xl:grid-cols-[1.25fr_1fr]">
            <PhaseSection rows={forRole(p.splits?.by_phase, role)} role={role} />
            <InningsSection rows={forRole(p.splits?.by_innings, role)} role={role} />
          </div>
          {role === "batting" && <BowlingTypeSection rows={p.splits?.by_bowling_type ?? []} peers={p.splits?.bowling_category_peers} />}
          <GroundSection rows={forRole(p.splits?.by_ground, role)} role={role} />
        </div>}
        {section === "impact" && <ImpactCard playerId={playerId} role={role} />}
        {section === "pacing" && <AsyncBlock state={profile} skeleton={<SkeletonCard />}>{() => role === "batting"
          ? p.player.total_balls_faced >= 30 ? <PacingProfileCard playerId={playerId} /> : <Card><EmptyState title="Not enough batting data for a pacing profile" /></Card>
          : p.player.total_balls_bowled >= 60 ? <BowlerAnalyticsCard playerId={playerId} /> : <Card><EmptyState title="Not enough bowling data for a spell profile" /></Card>
        }</AsyncBlock>}
        {section === "matchups" && <MatchupSection p={p} role={role} />}
      </section>
    </>}
  </div>;
}

function careerRole({ player }: PlayerProfile): MoneyballRole {
  const role = player.playing_role ?? "";
  if (/all.?rounder/i.test(role) && player.total_balls_bowled >= 60 && player.total_balls_faced >= 60) return "All-Rounder";
  return /^bowler$/i.test(role) || player.total_balls_bowled > player.total_balls_faced * 1.2 ? "Bowler" : "Batter";
}

function fmtWar(war: number | null | undefined, digits = 1) {
  return fmtNum(isNum(war) && Math.abs(war) < 0.5 * 10 ** -digits ? 0 : war, digits);
}

function ScoutingHero({ p, scouting, team, playerRole, role, route }: {
  p: PlayerProfile; scouting: AsyncState<MoneyballTwinsResponse>; team?: string; playerRole: MoneyballRole; role: Role; route: Route;
}) {
  const [panel, setPanel] = useState<"savant" | "dna">("savant");
  const player = p.player;
  const target = scouting.data?.target;
  const forecast = target && isNum(target.recent_fair_cr) && target.recent_fair_cr > 0 && (scouting.data?.target_qualified || target.annual_forecast?.some(year => year.return_probability > 0)) ? target : null;
  const historical = useAsync(historicalWar, "historical-war", !forecast && !scouting.loading);
  const historicalRow = historical.data?.find(row => row.player_id === player.player_id);
  const careerWar = historicalRow?.total_war;
  const trajectory = (target?.season_war_series?.length ? target.season_war_series : historicalRow?.season_war_series)?.slice(-5) ?? [];
  const name = player.display_name || target?.display_name || player.full_name || player.name;
  const id = player.player_id;
  const q = route.query;
  const comparison = [...new Set([id, ...(q.get("ids")?.split(",") ?? []), q.get("batter"), q.get("bowler")].filter(Boolean))].join(",");
  const rival = comparison.split(",").find(other => other !== id);
  const { faced, bowledTo } = splitMatchups(p.splits?.top_matchups);
  const headToHead = role === "batting" ? faced : bowledTo;
  const opponentId = (row: MatchupRow) => (role === "batting" ? row.bowler_id : row.batter_id) ?? row.opponent_id;
  const opponent = headToHead.find(row => opponentId(row) === rival) ?? headToHead[0];
  const otherName = opponent?.opponent_display_name ?? opponent?.display_name ?? opponent?.opponent_name;
  const otherId = opponent ? opponentId(opponent) : undefined;
  const phase = q.get("phase");
  const matchup = {
    batter: q.get("batter") ?? (role === "batting" ? id : otherId),
    batter_name: q.get("batter_name") ?? (role === "batting" ? name : otherName),
    bowler: q.get("bowler") ?? (role === "bowling" ? id : otherId),
    bowler_name: q.get("bowler_name") ?? (role === "bowling" ? name : otherName),
    phase, innings: q.get("innings"), venue: q.get("ground"),
  };
  const bat = unwrapSummary<BattingSummary>(p.batting_summary).overall;
  const bowl = unwrapSummary<BowlingSummary>(p.bowling_summary).overall;
  const era = player.first_season == null ? "—" : (player.last_season == null || player.first_season === player.last_season)
    ? String(player.first_season) : `${player.first_season}–${player.last_season}`;
  const career = isNum(careerWar) ? { label: "Career WAR", value: fmtWar(careerWar) }
    : { label: "IPL matches", value: fmtInt(player.matches_played) };
  const signature = playerRole === "Bowler"
    ? { label: "Economy / dots", value: `${fmtNum(bowl?.economy, 2)} / ${fmtPct(bowl?.dot_pct, 1)}` }
    : playerRole === "All-Rounder"
      ? { label: "Bat SR / bowl economy", value: `${fmtNum(bat?.strike_rate)} / ${fmtNum(bowl?.economy, 2)}` }
      : { label: "Strike rate / boundaries", value: `${fmtNum(bat?.strike_rate)} / ${fmtPct(bat?.boundary_pct, 1)}` };
  const price = forecast ? {
    label: "Fair auction value",
    value: `₹${fmtNum(forecast.recent_fair_cr, 1)} Cr`,
    sub: isNum(forecast.fair_cr_lo) && isNum(forecast.fair_cr_hi)
      ? `80%: ₹${fmtNum(forecast.fair_cr_lo)}–₹${fmtNum(forecast.fair_cr_hi)} Cr`
      : "3-yr fair value",
  } : { label: "IPL career era", value: era };
  const yearOne = forecast?.annual_forecast?.[0]?.expected_war ?? forecast?.recent_war_per_season;
  const war = forecast ? {
    label: "3-year projected WAR", value: fmtWar(forecast.projected_3yr_war, 2),
    sub: <>
      {isNum(yearOne) && <span className="block">Yr-1: <span className="num">{fmtWar(yearOne, 2)}</span></span>}
      {isNum(forecast.war_lo) && isNum(forecast.war_hi) && <span className="block">
        80% annual avg.: <span className="num whitespace-nowrap">{fmtWar(forecast.war_lo)} to {fmtWar(forecast.war_hi)}</span>
      </span>}
    </>,
  } : { ...career, sub: undefined };
  const roleContext = (playerRole === "Batter" ? player.batting_hand : player.bowling_type) || playerRole;
  const accent = franchiseColor(team);

  return <Card pad={false} className="min-w-0">
    <div className="h-1 rounded-t-xl" style={{ backgroundColor: accent }} aria-hidden="true" />
    <div className="grid gap-5 p-4 sm:p-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]">
      <div className="min-w-0 space-y-4">
        <div>
          <p className="eyebrow">IPL scouting report</p>
          <h1 className="editorial-heading mt-1 text-[clamp(2rem,4vw,3.15rem)]">{name}</h1>
          <div className="mt-2 flex flex-wrap items-center gap-1">
            {player.country && player.country !== "Unknown" && <Pill>{player.country}</Pill>}
            {team && <a href={href("teams", [team])} className="inline-flex items-center gap-1.5 rounded-full border border-hair px-2 py-0.5 text-xs font-semibold text-ink hover:underline">
              <span aria-hidden="true" className="h-2 w-2 shrink-0 rounded-full" style={{ backgroundColor: accent }} />
              {team}
            </a>}
            <Pill>{playerRole}</Pill>
            {target?.is_keeper && <Pill>Wicketkeeper</Pill>}
            <ArchetypeBadge label={target?.archetype} />
            {forecast && <><AgePhasePill phase={forecast.age_phase} /><FormPill form={forecast.form_trend} /><ValueTierPill tier={forecast.value_tier} /></>}
          </div>
        </div>
        <div className="grid grid-cols-2 gap-x-3 gap-y-3 border-y border-hair py-3 xl:grid-cols-3">
          {scouting.loading && !target ? <Skeleton className="h-12" /> : <Stat {...price} accent={forecast ? "turf" : undefined} />}
          {scouting.loading || historical.loading ? <Skeleton className="h-12" /> : <Stat {...war} />}
          <Stat {...signature} sub="IPL career" />
        </div>
        {trajectory.length > 0 && <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 rounded-lg border border-hair bg-chalk/60 px-3 py-2.5">
          <div>
            <p className="text-xs font-semibold text-ink">Recent WAR trajectory</p>
            <p className="num text-[11px] text-muted">{trajectory.length === 1 ? trajectory[0].season : `${trajectory[0].season}–${trajectory.at(-1)!.season}`}</p>
          </div>
          <Sparkline points={trajectory.map(({ season, war }) => ({ label: season, value: war }))} width={132} height={34}
            trend={target?.trajectory ?? historicalRow?.trajectory} metricLabel="Season WAR" />
        </div>}
        <dl className="grid grid-cols-[1fr_auto_1.3fr] gap-x-3 border-b border-hair pb-3 text-xs">
          <div><dt className="font-semibold text-muted">Career span</dt><dd className="num mt-1 font-semibold text-ink">{era}</dd></div>
          <div><dt className="font-semibold text-muted">Matches</dt><dd className="num mt-1 font-semibold text-ink">{fmtInt(player.matches_played)}</dd></div>
          <div><dt className="font-semibold text-muted">Role context</dt><dd className="mt-1 font-semibold text-ink">{roleContext}</dd></div>
        </dl>
      </div>
      <div className="min-w-0 space-y-3">
        <div className="flex flex-wrap gap-1.5 lg:justify-end">
          <ShareCardButton title={name} eyebrow="IPL scouting report" verdict={[team, playerRole, target?.archetype].filter(Boolean).join(" · ")}
            heroStat={price.value} heroLabel={price.label} subStats={[war, signature]} filename={`creasecheck-player-${id}`} />
          <a className="cc-action" href={href("compare", [], {
            ids: comparison, role: q.has("batter") && q.has("bowler") ? "overall" : role,
            phase, season_from: q.get("season_from"), season_to: q.get("season_to"),
          })}>Compare H2H</a>
          <a className="cc-action" href={href("matchup", [], matchup)}>Matchup Lab</a>
          <a className="cc-action" href={href("war-room", [], { ...matchup,
            season_from: q.get("season_from"), season_to: q.get("season_to"),
          })}>Test in War Room</a>
          {playerRole !== "Bowler" && <a className="cc-action" href={href("simulator", [], { mode: "entry", player: id })}>Optimize entry point</a>}
          {scouting.data?.target_qualified && <a className="cc-action" href={href("moneyball", [], { tab: "twins", player: id })}>Find twins</a>}
        </div>
        <div className="min-w-0 rounded-xl border border-hair bg-chalk/60 p-3 sm:p-4">
        <div className="mb-2">
          <Segmented ariaLabel="Player percentile view" size="sm" value={panel} onChange={setPanel} options={[{ value: "savant", label: "Savant percentiles" }, { value: "dna", label: "Phase DNA" }]} />
        </div>
        {panel === "savant" ? <SavantSliders playerId={id} role={role} /> : target?.dna ? <PhaseDna dna={target.dna} />
          : scouting.loading ? <Skeleton className="h-40" /> : <EmptyState title="Phase DNA unavailable for this player" />}
        </div>
      </div>
    </div>
  </Card>;
}

function SavantSliders({ playerId, role }: { playerId: string; role: Role }) {
  const batting = useAsync(signal => api.pacingLeaderboard({ min_balls: 250, limit: 500 }, signal), "savant-bat", role === "batting");
  const bowling = useAsync(signal => api.bowlerQuadrants({ min_balls: 250, limit: 1000 }, signal), "savant-bowl", role === "bowling");
  const peers = role === "batting" ? batting.data?.players : bowling.data?.bowlers;
  const player = peers?.find(row => row.player_id === playerId);
  const rank = <T,>(pool: T[], row: T, key: keyof T, label: string, lower = false, signed = true): PercentileDatum => {
    const value = Number.isFinite(row[key]) ? Number(row[key]) : null;
    const displayValue = value !== null && Math.abs(value) < 0.05 ? 0 : value;
    return { key: String(key), label, value: signed ? fmtSigned(displayValue, 1) : fmtNum(displayValue, 1),
      percentile: percentileRank(pool.map(peer => Number.isFinite(peer[key]) ? Number(peer[key]) : null), value, lower) };
  };
  if (!peers) {
    const source = role === "batting" ? batting : bowling;
    return source.loading ? <Skeleton className="h-40" /> : <EmptyState title="Peer rankings unavailable" />;
  }
  if (!player) return <EmptyState title="No qualified career percentile" hint="Savant rankings require 250 IPL balls in the selected discipline." />;
  const rows = "nbsr" in player ? [
    rank(batting.data!.players, player, "true_sr_delta", "True strike rate"),
    rank(batting.data!.players, player, "true_avg_delta", "True average"),
    rank(batting.data!.players, player, "true_boundary_delta", "True boundary %"),
    rank(batting.data!.players, player, "true_dot_delta", "True dot %", true),
    rank(batting.data!.players, player, "nbsr", "Non-boundary SR", false, false),
    rank(batting.data!.players, player, "settling_jump_sr", "Settling jump"),
  ] : [
    rank(bowling.data!.bowlers, player, "true_econ_delta", "True economy", true),
    rank(bowling.data!.bowlers, player, "true_wicket_delta", "True wicket threat"),
    rank(bowling.data!.bowlers, player, "true_dot_delta", "True dot %"),
    rank(bowling.data!.bowlers, player, "partner_wicket_lift", "Partner wicket lift"),
    rank(bowling.data!.bowlers, player, "spell_fade_econ", "Spell durability", true),
    rank(bowling.data!.bowlers, player, "raw_econ", "Career economy", true, false),
  ];
  return <PercentileGroup rows={rows} legend={false} footer={`Career ${role} · ${fmtInt(peers.length)} IPL peers with 250+ balls`} />;
}

const dnaLabels: Record<keyof PlayerDna6, string> = {
  pp_bat: "Powerplay batting", middle_bat: "Middle batting vs spin", death_bat: "Death batting",
  pp_bowl: "Powerplay bowling", middle_spin: "Middle-overs spin", death_bowl: "Death bowling",
};

function PhaseDna({ dna }: { dna: PlayerDna6 }) {
  return <div className="space-y-2">
    <p className="text-xs text-muted">Moneyball phase scores out of 100. The center line marks 50.</p>
    {(Object.entries(dnaLabels) as [keyof PlayerDna6, string][]).map(([key, label]) => {
      const value = dna[key];
      return <div key={key} className="grid grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)_3ch] items-center gap-2 text-xs">
        <span className="font-medium">{label}</span>
        <div className="relative h-2 rounded-full bg-grid" aria-hidden="true">
          <div className="h-full rounded-full bg-turf" style={{ width: `${Math.max(0, Math.min(100, value))}%` }} />
          <div className="absolute inset-y-0 left-1/2 border-l border-ink/40" />
        </div>
        <strong className="num text-right">{fmtNum(value, 0)}</strong>
      </div>;
    })}
  </div>;
}

function PlayerSplitBar({ role, setRole, filters, setFilters, meta, loading, playerId, selection }: {
  role: Role; setRole: (role: Role) => void; filters: SplitFilterState; setFilters: (filters: SplitFilterState) => void;
  meta: MetaFilters | null; loading: boolean; playerId: string; selection: Record<string, string>;
}) {
  const [expanded, setExpanded] = useState(false);
  const drawerId = useId();
  const seasons = (meta?.seasons ?? []).map(String).sort();
  const bowling = bowlingOptions(meta);
  const set = <K extends keyof SplitFilterState>(key: K, value: SplitFilterState[K]) => setFilters({ ...filters, [key]: value });
  const fieldLabels: Record<keyof SplitFilterState, string> = {
    team: "For team", opposition: "Opposition", ground: "Ground", bowling: "Bowling type", phase: "Phase", innings: "Innings",
    season_from: "From", season_to: "To", stage: "Stage", result: "Result", batter_hand: "Batter hand", over_from: "First over", over_to: "Last over",
  };
  const chips = (Object.keys(fieldLabels) as (keyof SplitFilterState)[]).flatMap(key => filters[key] ? [{
    label: fieldLabels[key], value: key === "bowling" ? bowling.find(option => option.value === filters.bowling)?.label ?? filters.bowling.split(":")[1] : filters[key],
    onClear: () => set(key, ""),
  }] : []);

  return <Card pad={false} className={cx("relative z-10 p-3", !expanded && "sm:sticky sm:top-[calc(var(--header-h,64px)+0.5rem)]")}>
    <div className="flex flex-wrap items-center gap-2">
      <Segmented ariaLabel="Season statistics discipline" size="sm" value={role} onChange={setRole} options={[{ value: "batting", label: "Batting" }, { value: "bowling", label: "Bowling" }]} />
      <button type="button" className="cc-action" aria-controls={drawerId} aria-expanded={expanded} onClick={() => setExpanded(value => !value)}><ListFilter size={14} /> More filters{chips.length > 0 && ` (${chips.length})`}</button>
      {chips.length > 0 && <button type="button" className="cc-action" onClick={() => setFilters(EMPTY_SPLIT)}>Reset</button>}
      {loading && <span className="text-xs text-muted" role="status">Updating splits…</span>}
      {chips.length > 0 && <div className="min-w-0"><FilterChips filters={chips} /></div>}
    </div>
    <div id={drawerId} hidden={!expanded} className="mt-3 space-y-3 border-t border-hair pt-3">
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
        <Field label="Season from"><Select value={filters.season_from} placeholder="First season" options={seasons.filter(year => !filters.season_to || year <= filters.season_to)} onChange={value => set("season_from", value)} /></Field>
        <Field label="Season to"><Select value={filters.season_to} placeholder="Latest season" options={seasons.filter(year => !filters.season_from || year >= filters.season_from)} onChange={value => set("season_to", value)} /></Field>
        <Field label="Ground"><Select value={filters.ground} placeholder="All grounds" options={meta?.grounds ?? []} onChange={value => set("ground", value)} /></Field>
        <Field label="Phase"><Select value={filters.phase} placeholder="All phases" options={meta?.phases ?? PHASES} onChange={value => set("phase", value)} /></Field>
        <Field label="Bowling type"><Select value={filters.bowling} placeholder="All bowling" options={bowling} onChange={value => set("bowling", value)} /></Field>
        <Field label="Innings"><Select value={filters.innings} placeholder="Both innings" options={[{ value: "1", label: "First innings" }, { value: "2", label: "Second innings" }]} onChange={value => set("innings", value === "1" || value === "2" ? value : "")} /></Field>
        <AdvancedFields value={filters} meta={meta} set={set} />
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <EraChips value={filters} onChange={range => setFilters({ ...filters, ...range })} />
        <SaveQuery route={href("players", [playerId])} params={selection} label="Save filter" />
      </div>
    </div>
  </Card>;
}

function CareerStatStrip({ p, role, filtered }: { p: PlayerProfile; role: Role; filtered: boolean }) {
  const bat = unwrapSummary<BattingSummary>(p.batting_summary);
  const bowl = unwrapSummary<BowlingSummary>(p.bowling_summary);
  const selectedBat = filtered ? bat.filtered : bat.overall;
  const selectedBowl = filtered ? bowl.filtered : bowl.overall;
  const selected = role === "batting" ? selectedBat : selectedBowl;
  if (!selected?.balls) return <Card><EmptyState title={`No ${role} deliveries in this selection`} /></Card>;
  const stats = role === "batting" && selectedBat ? [
    { label: "Innings", value: fmtInt(selectedBat.innings) }, { label: "Runs", value: fmtInt(selectedBat.runs) },
    { label: "Balls faced", value: fmtInt(selectedBat.balls) }, { label: "Average", value: fmtNum(selectedBat.average) },
    { label: filtered ? "Strike rate" : "Fours / sixes", value: filtered ? fmtNum(selectedBat.strike_rate) : `${fmtInt(selectedBat.fours)} / ${fmtInt(selectedBat.sixes)}` },
    { label: "Dot balls", value: fmtPct(selectedBat.dot_pct) },
  ] : selectedBowl ? [
    { label: "Innings", value: fmtInt(selectedBowl.innings) }, { label: "Overs", value: ballsToOvers(selectedBowl.balls) },
    { label: "Wickets", value: fmtInt(selectedBowl.wickets) }, { label: "Average", value: fmtNum(selectedBowl.average) },
    { label: "Balls / wicket", value: fmtNum(selectedBowl.strike_rate) },
    { label: filtered ? "Economy" : "Runs conceded", value: filtered ? fmtNum(selectedBowl.economy, 2) : fmtInt(selectedBowl.runs_conceded) },
  ] : [];
  return <Card pad={false} className="px-3 py-3 sm:px-4">
    <h2 className="mb-2 text-xs font-semibold text-muted">{filtered ? "Selected split" : "IPL career"} · {role}</h2>
    <div className="grid grid-cols-3 gap-3 sm:grid-cols-6">{stats.map(stat => <Stat key={stat.label} {...stat} />)}</div>
    {filtered && selected.balls < 60 && <SmallSampleNote balls={selected.balls} />}
  </Card>;
}

function PlayerTwins({ twins, playerId, role }: { twins: TwinPlayer[]; playerId: string; role: Role }) {
  return <Card>
    <SectionTitle title="Statistical twins" right={<a className="inline-flex items-center gap-1 text-xs font-semibold text-turf hover:underline"
      href={href("moneyball", [], { tab: "twins", player: playerId })}>Explore twins & aggregate bundles <ArrowRight size={14} /></a>} />
    <ul className="grid gap-2 md:grid-cols-3">
      {twins.slice(0, 3).map(twin => <li key={twin.player_id} className="min-w-0 rounded-lg border border-hair bg-chalk/50 p-3">
        <a href={href("players", [twin.player_id])} className="font-semibold text-ink hover:text-turf hover:underline">{twin.display_name || twin.full_name}</a>
        <div className="mt-1 flex flex-wrap items-baseline justify-between gap-1 text-xs text-muted">
          <span className="num">{fmtPct(twin.similarity_pct, 0)} style similarity · ₹{fmtNum(twin.recent_fair_cr, 1)} Cr</span>
          <a href={href("compare", [], { ids: [playerId, twin.player_id].join(","), role })} className="font-semibold text-turf hover:underline" aria-label={`Compare with ${twin.display_name || twin.full_name}`}>Compare H2H</a>
        </div>
      </li>)}
    </ul>
  </Card>;
}

function SmallSampleNote({ balls }: { balls: number }) {
  return (
    <div className="mt-4 rounded-lg border border-amber/30 bg-amber-soft/50 px-3 py-2 text-xs text-ink-soft">
      <span className="font-semibold text-amber">Small sample:</span> only {balls} balls in this split. Treat the rates as indicative, not settled.
    </div>
  );
}

// ---------- Column builders ----------

function batCols<T extends SplitStatRow>(first: Column<T>): Column<T>[] {
  return [
    first,
    { key: "runs", label: "Runs", align: "right", sortValue: (r) => r.runs, render: (r) => <span className="font-semibold text-ink">{fmtInt(r.runs)}</span> },
    { key: "balls", label: "Balls", align: "right", sortValue: (r) => r.balls, render: (r) => fmtInt(r.balls) },
    { key: "outs", label: "Outs", align: "right", sortValue: (r) => outs(r), render: (r) => fmtInt(outs(r)) },
    { key: "avg", label: "Avg", align: "right", sortValue: (r) => average(r), render: (r) => fmtNum(average(r)) },
    { key: "sr", label: "SR", align: "right", sortValue: (r) => strikeRate(r), render: (r) => <span className="font-semibold text-turf">{fmtNum(strikeRate(r))}</span> },
    { key: "bnd", label: "Bdry %", align: "right", sortValue: (r) => r.boundary_pct, render: (r) => fmtPct(r.boundary_pct) },
    { key: "dot", label: "Dot %", align: "right", sortValue: (r) => r.dot_pct, render: (r) => fmtPct(r.dot_pct) },
  ];
}

function bowlCols<T extends SplitStatRow>(first: Column<T>): Column<T>[] {
  return [
    first,
    { key: "overs", label: "Overs", align: "right", sortValue: (r) => r.balls, render: (r) => ballsToOvers(r.balls) },
    { key: "wkts", label: "Wkts", align: "right", sortValue: (r) => outs(r), render: (r) => <span className="font-semibold text-ink">{fmtInt(outs(r))}</span> },
    { key: "runs", label: "Runs", align: "right", sortValue: (r) => r.runs, render: (r) => fmtInt(r.runs) },
    { key: "econ", label: "Econ", align: "right", sortValue: (r) => economy(r), render: (r) => <span className="font-semibold text-turf">{fmtNum(economy(r), 2)}</span> },
    { key: "avg", label: "Avg", align: "right", sortValue: (r) => average(r), render: (r) => fmtNum(average(r)) },
    { key: "bsr", label: "SR", align: "right", sortValue: (r) => bowlingSR(r), render: (r) => fmtNum(bowlingSR(r)) },
    { key: "dot", label: "Dot %", align: "right", sortValue: (r) => r.dot_pct, render: (r) => fmtPct(r.dot_pct) },
  ];
}

// ---------- Sections ----------

function BowlingTypeSection({ rows, peers }: { rows: BowlingTypeSplitRow[]; peers?: Record<string, PeerSplitRates> }) {
  const data = rows
    .filter((r) => r.bowling_type && r.bowling_type !== "Unknown")
    .map((r) => ({ ...r, sr: strikeRate(r), cat: r.bowling_category || (PACE_TYPES.has(String(r.bowling_type)) ? "Pace" : "Spin") }));
  const cat = (c: string) => data.filter((r) => r.cat === c);
  const agg = (rs: typeof data) => {
    const runs = rs.reduce((a, r) => a + (r.runs ?? 0), 0);
    const balls = rs.reduce((a, r) => a + (r.balls ?? 0), 0);
    const o = rs.reduce((a, r) => a + (outs(r) ?? 0), 0);
    return { runs, balls, outs: o, sr: balls ? (runs / balls) * 100 : null, avg: o ? runs / o : null };
  };
  const pace = agg(cat("Pace"));
  const spin = agg(cat("Spin"));

  return (
    <Card>
      <SectionTitle icon={<Zap size={16} />} title="By bowling type" subtitle="Strike rate against each of the six bowling types, pace in teal and spin in amber." />
      {data.length === 0 ? (
        <EmptyState title="No bowling-type splits for this selection" />
      ) : (
        <div className="grid gap-5 lg:grid-cols-[280px_1fr]">
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-1">
            <TypeSummary label="vs Pace" color={C.pace} a={pace} peers={peers?.Pace} />
            <TypeSummary label="vs Spin" color={C.spin} a={spin} peers={peers?.Spin} />
          </div>
          <div className="min-w-0">
            <ResponsiveContainer width="100%" height={240}>
              <BarChart data={data} margin={{ top: 18, right: 8, bottom: 4, left: -12 }}>
                <CartesianGrid vertical={false} stroke={C.grid} />
                <XAxis dataKey="bowling_type" {...axisProps} tick={{ ...axisProps.tick, fontSize: 10 }} interval="preserveStartEnd" />
                <YAxis {...axisProps} />
                <Tooltip {...tooltipProps} formatter={(v) => [fmtNum(Number(v)), "Strike rate"]} labelFormatter={(l, pl) => `${l} · ${fmtInt(pl?.[0]?.payload?.balls)} balls`} />
                <Bar dataKey="sr" radius={[6, 6, 0, 0]} barSize={36} isAnimationActive={false}>
                  {data.map((r) => (
                    <Cell key={String(r.bowling_type)} fill={r.cat === "Pace" ? C.pace : C.spin} />
                  ))}
                  <LabelList dataKey="sr" position="top" formatter={(v) => fmtNum(Number(v))} style={{ fontSize: 10, fontFamily: "JetBrains Mono", fill: C.inkSoft }} />
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      )}
      {data.length > 0 && (
        <div className="mt-4">
          <DataTable
            rows={data}
            rowKey={(r) => String(r.bowling_type)}
            initialSort="balls"
            dense
            columns={batCols<(typeof data)[number]>({
              key: "type",
              label: "Bowling type",
              sortValue: (r) => String(r.bowling_type),
              render: (r) => (
                <span className="inline-flex flex-wrap items-center gap-2 font-semibold">
                  <span className="h-2 w-2 rounded-full" style={{ background: r.cat === "Pace" ? C.pace : C.spin }} />
                  {r.bowling_type}
                  <PeerDelta rates={r} role="batting" />
                </span>
              ),
            })}
          />
        </div>
      )}
    </Card>
  );
}

function PeerDelta({ rates, role }: { rates?: PeerSplitRates; role: Role }) {
  if (!isNum(rates?.peer_delta)) return null;
  const batting = role === "batting";
  const peer = batting ? rates.peer_sr : rates.peer_econ;
  const digits = batting ? 1 : 2;
  const good = batting ? rates.peer_delta > 0 : rates.peer_delta < 0;
  return <span title={`Peer par ${fmtNum(peer, digits)} across ${fmtInt(rates.peer_covered_balls)} comparable balls`}
    className={cx("inline-flex whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-semibold",
      rates.peer_delta === 0 ? "bg-chalk text-muted" : good ? "bg-turf-soft text-turf-strong" : "bg-crimson-soft text-crimson")}>
    <span className="num mr-1">{fmtSigned(rates.peer_delta, digits, batting ? " SR" : " RPO")}</span> vs peers
  </span>;
}

function TypeSummary({ label, color, a, peers }: { label: string; color: string; a: { runs: number; balls: number; outs: number; sr: number | null; avg: number | null }; peers?: PeerSplitRates }) {
  return (
    <div className="rounded-xl border border-hair p-4" style={{ borderLeft: `4px solid ${color}` }}>
      <div className="text-[11px] font-semibold uppercase tracking-wider text-muted">{label}</div>
      <div className="num mt-1 text-[26px] font-semibold leading-none" style={{ color }}>
        {fmtNum(a.sr)}
      </div>
      <div className="num mt-1.5 text-xs text-muted">
        {fmtInt(a.runs)} runs · {fmtInt(a.balls)} balls · avg {fmtNum(a.avg)}
      </div>
      <div className="mt-2 empty:hidden"><PeerDelta rates={peers} role="batting" /></div>
    </div>
  );
}

function PhaseSection({ rows, role }: { rows: PhaseSplitRow[]; role: Role }) {
  const order = (p: string) => PHASES.indexOf(p as never);
  const data = [...rows].sort((a, b) => order(a.phase) - order(b.phase)).map((r) => ({ ...r, metric: role === "batting" ? strikeRate(r) : economy(r) }));
  const label = role === "batting" ? "Strike rate" : "Economy";
  const colors: Record<string, string> = { Powerplay: "#5EAAA0", Middle: "#0F766E", Death: "#134E4A" };
  return (
    <Card>
      <SectionTitle icon={<Timer size={16} />} title="By phase" subtitle={`${label} in the Powerplay (overs 1–6), Middle (7–15) and Death (16–20).`} />
      {data.length === 0 ? (
        <EmptyState title="No phase splits for this selection" />
      ) : (
        <>
          <ResponsiveContainer width="100%" height={200}>
            <BarChart data={data} layout="vertical" margin={{ top: 0, right: 48, bottom: 0, left: 8 }}>
              <CartesianGrid horizontal={false} stroke={C.grid} />
              <XAxis type="number" {...axisProps} />
              <YAxis type="category" dataKey="phase" width={78} {...axisProps} tick={{ ...axisProps.tick, fontFamily: "Plus Jakarta Sans", fill: C.inkSoft, fontSize: 12 }} />
              <Tooltip {...tooltipProps} formatter={(v) => [fmtNum(Number(v), role === "batting" ? 1 : 2), label]} />
              <Bar dataKey="metric" radius={[0, 6, 6, 0]} barSize={26} isAnimationActive={false}>
                {data.map((r) => (
                  <Cell key={r.phase} fill={colors[r.phase] ?? C.turf} />
                ))}
                <LabelList dataKey="metric" position="right" formatter={(v) => fmtNum(Number(v), role === "batting" ? 1 : 2)} style={{ fontSize: 11, fontFamily: "JetBrains Mono", fill: C.inkSoft }} />
              </Bar>
            </BarChart>
          </ResponsiveContainer>
          <div className="mt-3">
            <DataTable
              rows={data}
              rowKey={(r) => r.phase}
              dense
              columns={(role === "batting" ? batCols : bowlCols)<(typeof data)[number]>({ key: "phase", label: "Phase",
                render: (r) => <span className="inline-flex flex-wrap items-center gap-2 font-semibold">{r.phase}<PeerDelta rates={r} role={role} /></span> })}
            />
          </div>
        </>
      )}
    </Card>
  );
}

function InningsSection({ rows, role }: { rows: InningsSplitRow[]; role: Role }) {
  const first = rows.find((r) => Number(r.innings_num) === 1);
  const second = rows.find((r) => Number(r.innings_num) === 2);
  const card = (r: InningsSplitRow | undefined, n: 1 | 2) => (
    <div className="rounded-xl border border-hair p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="text-[13px] font-bold">{role === "batting" ? (n === 1 ? "Setting a total" : "Chasing") : (n === 1 ? "Bowling first" : "Defending a total")}</div>
        <PeerDelta rates={r} role={role} />
      </div>
      {!r ? (
        <div className="mt-6 text-center text-xs text-muted">No data</div>
      ) : (
        <div className="mt-3 grid grid-cols-2 gap-x-4 gap-y-3">
          {role === "batting" ? (
            <>
              <Stat label="Runs" value={fmtInt(r.runs)} sub={`${fmtInt(r.balls)} balls`} />
              <Stat label="Strike rate" value={fmtNum(strikeRate(r))} accent="turf" />
              <Stat label="Average" value={fmtNum(average(r))} />
              <Stat label="Boundary %" value={fmtPct(r.boundary_pct)} sub={`dot ${fmtPct(r.dot_pct)}`} />
            </>
          ) : (
            <>
              <Stat label="Wickets" value={fmtInt(outs(r))} sub={`${ballsToOvers(r.balls)} overs`} />
              <Stat label="Economy" value={fmtNum(economy(r), 2)} accent="turf" />
              <Stat label="Average" value={fmtNum(average(r))} />
              <Stat label="Dot %" value={fmtPct(r.dot_pct)} sub={`bdry ${fmtPct(r.boundary_pct)}`} />
            </>
          )}
        </div>
      )}
    </div>
  );

  return (
    <Card>
      <SectionTitle icon={<Crosshair size={16} />} title="By innings" subtitle="Peer rates match the innings, phase, batting position and season." />
      {rows.length === 0 ? (
        <EmptyState title="No innings splits for this selection" />
      ) : (
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-1 2xl:grid-cols-2">
          {card(first, 1)}
          {card(second, 2)}
        </div>
      )}
    </Card>
  );
}

function GroundSection({ rows, role }: { rows: GroundSplitRow[]; role: Role }) {
  const top = [...rows]
    .sort((a, b) => (role === "batting" ? (b.runs ?? 0) - (a.runs ?? 0) : (outs(b) ?? 0) - (outs(a) ?? 0)))
    .slice(0, 10)
    .map((r) => ({ ...r, short: shortVenue(r.venue_canonical), main: role === "batting" ? r.runs : outs(r), rate: role === "batting" ? strikeRate(r) : economy(r) }));
  return (
    <Card>
      <SectionTitle
        icon={<MapPin size={16} />}
        title="By ground"
        subtitle={role === "batting" ? "Top 10 venues by runs, with strike rate as the line." : "Top 10 venues by wickets, with economy as the line."}
        right={<ChartLegend items={[{ label: role === "batting" ? "Runs" : "Wickets", color: C.turf }, { label: role === "batting" ? "Strike rate" : "Economy", color: C.amber }]} />}
      />
      {rows.length === 0 ? (
        <EmptyState title="No ground splits for this selection" />
      ) : (
        <>
          <ResponsiveContainer width="100%" height={260}>
            <ComposedChart data={top} margin={{ top: 8, right: 0, bottom: 4, left: -12 }}>
              <CartesianGrid vertical={false} stroke={C.grid} />
              <XAxis dataKey="short" {...axisProps} tick={{ ...axisProps.tick, fontSize: 10, fontFamily: "Plus Jakarta Sans" }} interval="preserveStartEnd" angle={-18} textAnchor="end" height={56} />
              <YAxis yAxisId="l" {...axisProps} />
              <YAxis yAxisId="r" orientation="right" {...axisProps} />
              <Tooltip {...tooltipProps} labelFormatter={(_, pl) => String(pl?.[0]?.payload?.venue_canonical ?? "")} formatter={(v, n) => [fmtNum(Number(v), n === "main" ? 0 : role === "batting" ? 1 : 2), n === "main" ? (role === "batting" ? "Runs" : "Wickets") : role === "batting" ? "Strike rate" : "Economy"]} />
              <Bar yAxisId="l" dataKey="main" fill={C.turf} radius={[5, 5, 0, 0]} barSize={28} isAnimationActive={false} />
              <Line yAxisId="r" dataKey="rate" stroke={C.amber} strokeWidth={2} dot={{ r: 3, fill: C.amber }} isAnimationActive={false} />
            </ComposedChart>
          </ResponsiveContainer>
          <div className="mt-3">
            <DataTable
              rows={rows}
              rowKey={(r) => r.venue_canonical}
              initialSort={role === "batting" ? "runs" : "wkts"}
              maxHeight="380px"
              dense
              columns={[
                ...(role === "batting" ? batCols : bowlCols)<GroundSplitRow>({
                  key: "venue",
                  label: "Ground",
                  sortValue: (r) => r.venue_canonical,
                  render: (r) => (
                    <a href={href("grounds", [r.venue_canonical])} onClick={(e) => e.stopPropagation()} className="font-semibold hover:text-turf hover:underline">
                      {r.venue_canonical}
                    </a>
                  ),
                }).slice(0, 1),
                { key: "m", label: "Mat", align: "right", sortValue: (r) => r.matches ?? r.innings, render: (r) => fmtInt(r.matches ?? r.innings) },
                ...(role === "batting" ? batCols : bowlCols)<GroundSplitRow>({ key: "x", label: "", render: () => null }).slice(1),
              ]}
            />
          </div>
        </>
      )}
    </Card>
  );
}

function SeasonSection({ rows, role }: { rows: PlayerProfile["splits"]["by_season"]; role: Role }) {
  const data = [...rows].sort((a, b) => a.season - b.season).map((r) => ({ ...r,
    main: role === "batting" ? r.runs : r.wickets,
    rate: role === "batting" ? r.strike_rate : r.economy,
    league: role === "batting" ? r.league_sr : r.league_econ,
  }));
  const hasData = data.some((d) => isNum(d.main) && d.main > 0);
  const mainLabel = role === "batting" ? "Runs" : "Wickets";
  const rateLabel = role === "batting" ? "Strike rate" : "Economy";
  const trendLabel = (key: string) => key === "main" ? mainLabel : key === "league" ? "IPL season average" : rateLabel;
  return (
    <Card>
      <SectionTitle icon={<ChartLine size={16} />} title="Season trend" subtitle={`${mainLabel} per season (area) and ${rateLabel.toLowerCase()} (line).`} />
      {!hasData ? (
        <EmptyState title={`No ${role} seasons for this selection`} />
      ) : (
        <ResponsiveContainer width="100%" height={280}>
          <ComposedChart data={data} margin={{ top: 8, right: 0, bottom: 0, left: -12 }}>
            <defs>
              <linearGradient id="seasonFill" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor={C.turf} stopOpacity={0.35} />
                <stop offset="100%" stopColor={C.turf} stopOpacity={0.02} />
              </linearGradient>
            </defs>
            <CartesianGrid vertical={false} stroke={C.grid} />
            <XAxis dataKey="season" {...axisProps} />
            <YAxis yAxisId="l" {...axisProps} />
            <YAxis yAxisId="r" orientation="right" {...axisProps} />
            <Tooltip {...tooltipProps} formatter={(v, n) => [fmtNum(Number(v), n === "main" ? 0 : role === "batting" ? 1 : 2), trendLabel(String(n))]} />
            <Legend verticalAlign="top" height={28} iconType="plainline" formatter={(v) => <span className="text-xs text-ink-soft">{trendLabel(v)}</span>} />
            <Area yAxisId="l" type="monotone" dataKey="main" stroke={C.turf} strokeWidth={2} fill="url(#seasonFill)" isAnimationActive={false} />
            <Line yAxisId="r" type="monotone" dataKey="rate" stroke={C.amber} strokeWidth={2} dot={{ r: 3, fill: C.amber }} connectNulls isAnimationActive={false} />
            {data.some(row => isNum(row.league)) && <Line yAxisId="r" dataKey="league" stroke={C.inkSoft} strokeDasharray="5 4" dot={false} connectNulls isAnimationActive={false} />}
          </ComposedChart>
        </ResponsiveContainer>
      )}
    </Card>
  );
}

function MatchupSection({ p, role }: { p: PlayerProfile; role: Role }) {
  const { faced, bowledTo } = splitMatchups(p.splits?.top_matchups);
  const rows = role === "batting" ? faced : bowledTo;
  const oppName = (r: MatchupRow) => r.opponent_display_name ?? r.display_name ?? r.opponent_name ?? "—";
  const open = (r: MatchupRow) => {
    if (role === "batting") {
      navigate("matchup", [], {
        batter: p.player.player_id,
        batter_name: p.player.display_name || p.player.full_name,
        bowler: r.bowler_id ?? r.opponent_id,
        bowler_name: oppName(r),
      });
    } else {
      navigate("matchup", [], {
        batter: r.batter_id ?? r.opponent_id,
        batter_name: oppName(r),
        bowler: p.player.player_id,
        bowler_name: p.player.display_name || p.player.full_name,
      });
    }
  };

  const cols: Column<MatchupRow>[] = [
    { key: "opp", label: role === "batting" ? "Bowler" : "Batter", sortValue: oppName, render: (r) => <span className="font-semibold">{oppName(r)}</span> },
    {
      key: "type",
      label: role === "batting" ? "Type" : "Hand",
      render: (r) => <span className="text-xs text-muted">{(role === "batting" ? r.bowling_type : r.batting_hand) ?? "—"}</span>,
    },
    { key: "balls", label: "Balls", align: "right", sortValue: (r) => r.balls, render: (r) => fmtInt(r.balls) },
    { key: "runs", label: "Runs", align: "right", sortValue: (r) => r.runs, render: (r) => fmtInt(r.runs) },
    { key: "outs", label: "Outs", align: "right", sortValue: (r) => r.dismissals, render: (r) => <span className={cx((r.dismissals ?? 0) >= 3 && "font-semibold text-crimson")}>{fmtInt(r.dismissals)}</span> },
    { key: "sr", label: "SR", align: "right", sortValue: (r) => strikeRate(r), render: (r) => <span className="font-semibold text-turf">{fmtNum(strikeRate(r))}</span> },
    { key: "dot", label: "Dot %", align: "right", sortValue: (r) => r.dot_pct, render: (r) => fmtPct(r.dot_pct) },
    {
      key: "go",
      label: "",
      align: "right",
      render: (r) => (
        <button
          onClick={(e) => {
            e.stopPropagation();
            open(r);
          }}
          className="inline-flex items-center gap-1 rounded-md border border-hair bg-white px-2 py-1 font-sans text-[11px] font-semibold text-ink hover:border-turf hover:text-turf"
        >
          <Swords size={12} /> Matchup Lab
        </button>
      ),
    },
  ];

  return (
    <Card>
      <SectionTitle icon={<Swords size={16} />} title="Top head-to-head matchups" subtitle={role === "batting" ? "Bowlers faced most often. Open any row in the Matchup Lab for the model's read." : "Batters bowled to most often."} />
      {rows.length === 0 ? <EmptyState title="No head-to-head data for this role" /> : <DataTable rows={rows} columns={cols} rowKey={(r, i) => `${r.bowler_id ?? r.batter_id ?? r.opponent_id}-${i}`} initialSort="balls" onRowClick={open} dense />}
    </Card>
  );
}

