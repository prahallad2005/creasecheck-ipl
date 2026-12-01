import { useMemo } from "react";
import { Area, Bar, BarChart, CartesianGrid, Cell, ComposedChart, LabelList, Legend, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ArrowLeft, Calendar, ChartLine, Crosshair, GitCompareArrows, MapPin, Swords, Timer, Zap } from "lucide-react";
import { stringParams } from "../lib/prefs";
import { filtersFromQuery, SplitFilterBar, activeFilterCount, useMeta, type SplitFilterState, toApiFilters } from "../components/Filters";
import { ImpactCard } from "../components/ImpactCard";
import { BowlerAnalyticsCard } from "../components/BowlerAnalyticsCard";
import { PacingProfileCard } from "../components/PacingProfileCard";
import { SavantProfileCard } from "../components/SavantProfileCard";
import { initials } from "../components/SearchCombobox";
import { C, Card, ChartLegend, DataTable, EmptyState, ErrorBanner, Pill, SectionTitle, Segmented, Skeleton, SkeletonCard, Stat, axisProps, cx, tooltipProps, type Column } from "../components/ui";
import { api } from "../lib/api";
import { fmtInt, fmtNum, fmtPct, isNum, shortVenue, ballsToOvers } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { href, navigate, replaceRoute, type Route } from "../lib/router";
import { average, bowlingSR, economy, forRole, outs, splitMatchups, strikeRate, unwrapSummary } from "../lib/stats";
import type { BattingSummary, BowlingSummary, BowlingTypeSplitRow, GroundSplitRow, InningsSplitRow, MatchupRow, PhaseSplitRow, PlayerProfile, Role, SplitStatRow } from "../types/api";
import { PHASES } from "../types/api";

const PACE_TYPES = new Set(["Right-arm Pace", "Left-arm Pace"]);

export default function PlayerDetailView({ playerId, route }: { playerId: string; route: Route }) {
  const meta = useMeta();
  const filters = filtersFromQuery(route.query);
  const apiFilters = toApiFilters(filters);
  const profile = useAsync((s) => api.player(playerId, apiFilters, s), playerId + JSON.stringify(apiFilters));
  // #/players/{id}?role=bowling (from the bowler quadrant scatter) opens the bowling view directly.
  const roleParam = route.query.get("role");

  const p = profile.data;
  const defaultRole: Role = useMemo(() => {
    if (!p) return "batting";
    const pl = p.player;
    return (pl.total_balls_bowled ?? 0) > (pl.total_balls_faced ?? 0) * 1.2 ? "bowling" : "batting";
  }, [p]);
  const role = roleParam === "batting" || roleParam === "bowling" ? roleParam : defaultRole;
  const controls = { role, sort: route.query.get("sort"), min_balls: route.query.get("min_balls") };
  const selection = stringParams({ ...controls, ...apiFilters });
  const setFilters = (f: SplitFilterState) => replaceRoute("players", [playerId], { ...controls, ...toApiFilters(f) });
  const setRoleOverride = (r: Role) => replaceRoute("players", [playerId], { ...selection, role: r });

  return (
    <div className="space-y-5">
      <a href={href("players", [], selection)} className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-muted hover:text-ink">
        <ArrowLeft size={15} /> All players
      </a>

      {profile.error != null && !p && <ErrorBanner error={profile.error} onRetry={profile.reload} />}
      {!p && !profile.error && <HeaderSkeleton />}

      {p && (
        <>
          <CareerHeader p={p} role={role} />

          <Card>
            <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-3">
                <Segmented
                  value={role}
                  onChange={(r) => setRoleOverride(r)}
                  options={[
                    { value: "batting", label: "Batting" },
                    { value: "bowling", label: "Bowling" },
                  ]}
                />
                <span className="text-xs text-muted">
                  {activeFilterCount(filters) > 0 ? "Splits below reflect your filters." : "Showing the full career. Apply filters to slice every split."}
                </span>
              </div>
              {profile.loading && <span className="text-xs font-semibold text-turf">Updating…</span>}
            </div>
            <SplitFilterBar value={filters} onChange={setFilters} meta={meta} save={{ route: href("players", [playerId]), params: selection }} />
          </Card>

          {profile.error != null && <ErrorBanner error={profile.error} onRetry={profile.reload} compact />}

          <div className={cx("space-y-5 transition-opacity", profile.loading && "opacity-60")}>
            <SummaryStrip p={p} role={role} filtered={activeFilterCount(filters) > 0} />
            <SavantProfileCard playerId={playerId} role={role} />
            <ImpactCard playerId={playerId} role={role} />
            {role === "batting" && <PacingProfileCard playerId={playerId} />}
            {role === "bowling" && <BowlerAnalyticsCard playerId={playerId} />}
            {role === "batting" && <BowlingTypeSection rows={p.splits?.by_bowling_type ?? []} />}
            <div className="grid gap-5 xl:grid-cols-[1.25fr_1fr]">
              <PhaseSection rows={forRole(p.splits?.by_phase, role)} role={role} />
              <InningsSection rows={forRole(p.splits?.by_innings, role)} role={role} />
            </div>
            <GroundSection rows={forRole(p.splits?.by_ground, role)} role={role} />
            <SeasonSection rows={p.splits?.by_season ?? []} role={role} />
            <MatchupSection p={p} role={role} />
          </div>
        </>
      )}
    </div>
  );
}

function HeaderSkeleton() {
  return (
    <div className="space-y-5">
      <Card>
        <div className="flex items-center gap-4">
          <Skeleton className="h-16 w-16 rounded-full" />
          <div className="flex-1 space-y-2">
            <Skeleton className="h-7 w-64" />
            <Skeleton className="h-4 w-96 max-w-full" />
          </div>
        </div>
        <div className="mt-6 grid grid-cols-2 gap-4 md:grid-cols-6">
          {Array.from({ length: 6 }, (_, i) => (
            <Skeleton key={i} className="h-12" />
          ))}
        </div>
      </Card>
      <SkeletonCard height="h-72" />
    </div>
  );
}

function CareerHeader({ p, role }: { p: PlayerProfile; role: Role }) {
  const pl = p.player;
  const bat = unwrapSummary<BattingSummary>(p.batting_summary).overall;
  const bowl = unwrapSummary<BowlingSummary>(p.bowling_summary).overall;
  const facts = [
    pl.batting_hand && pl.batting_hand !== "Unknown" ? `${pl.batting_hand} bat` : null,
    pl.bowling_type && pl.bowling_type !== "Unknown" ? pl.bowling_type : pl.bowling_style_raw,
    pl.country,
    pl.playing_role,
  ].filter(Boolean);

  return (
    <Card className="profile-header relative overflow-hidden">

      <div className="relative flex flex-wrap items-center gap-4">
        <div className="flex h-16 w-16 shrink-0 items-center justify-center rounded-full border-2 border-[#9db8a5] bg-[#173f36] font-editorial text-2xl font-semibold text-chalk">{initials(pl.full_name || pl.name)}</div>
        <div className="min-w-0 flex-1">
          <h1 className="editorial-heading text-[clamp(2rem,3.5vw,3.1rem)]">{pl.full_name || pl.name}</h1>
          <div className="mt-1 flex flex-wrap items-center gap-1.5">
            {facts.map((f) => (
              <Pill key={String(f)}>{f}</Pill>
            ))}
            {pl.first_season != null && (
              <Pill tone="turf">
                <Calendar size={11} /> {pl.first_season === pl.last_season || pl.last_season == null ? pl.first_season : `${pl.first_season}–${pl.last_season}`}
              </Pill>
            )}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
        <button
          onClick={() => navigate("compare", [], { ids: pl.player_id, role })}
          className="inline-flex items-center gap-2 rounded-lg border border-hair bg-white px-3.5 py-2 text-[13px] font-semibold text-ink hover:border-ink"
        >
          <GitCompareArrows size={15} /> Compare
        </button>
        <button
          onClick={() => navigate("matchup", [], role === "batting" ? { batter: pl.player_id, batter_name: pl.full_name } : { bowler: pl.player_id, bowler_name: pl.full_name })}
          className="inline-flex items-center gap-2 rounded-lg border border-ink bg-ink px-3.5 py-2 text-[13px] font-semibold text-white hover:bg-slate-800"
        >
          <Swords size={15} /> Open in Matchup Lab
        </button>
        </div>
      </div>
      <div className="relative mt-6 grid grid-cols-2 gap-x-6 gap-y-5 border-t border-hair pt-5 sm:grid-cols-3 lg:grid-cols-7">
        <Stat label="Matches" value={fmtInt(pl.matches_played)} />
        <Stat label="Runs" value={fmtInt(bat?.runs ?? pl.total_runs)} sub={`${fmtInt(bat?.balls ?? pl.total_balls_faced)} balls`} />
        <Stat label="Bat Avg" value={fmtNum(bat?.average)} />
        <Stat label="Strike Rate" value={fmtNum(bat?.strike_rate)} accent="turf" />
        <Stat label="Wickets" value={fmtInt(bowl?.wickets ?? pl.total_wickets)} sub={bowl ? `${fmtNum(bowl.overs)} overs` : `${ballsToOvers(pl.total_balls_bowled)} overs`} />
        <Stat label="Economy" value={fmtNum(bowl?.economy, 2)} accent="turf" />
        <Stat label="Bowl Avg" value={fmtNum(bowl?.average)} />
      </div>
    </Card>
  );
}

function SummaryStrip({ p, role, filtered }: { p: PlayerProfile; role: Role; filtered: boolean }) {
  if (role === "batting") {
    const { overall, filtered: f } = unwrapSummary<BattingSummary>(p.batting_summary);
    const s = f ?? overall;
    if (!s) return null;
    return (
      <Card>
        <SectionTitle title={filtered ? "Batting in this split" : "Career batting"} subtitle={f && overall ? "Compared with career numbers in grey" : undefined} />
        <div className="grid grid-cols-2 gap-5 sm:grid-cols-4 lg:grid-cols-8">
          <Stat label="Innings" value={fmtInt(s.innings)} sub={f && overall ? `of ${fmtInt(overall.innings)}` : undefined} />
          <Stat label="Runs" value={fmtInt(s.runs)} sub={f && overall ? `of ${fmtInt(overall.runs)}` : undefined} />
          <Stat label="Balls" value={fmtInt(s.balls)} />
          <Stat label="Average" value={fmtNum(s.average)} sub={f && overall ? `career ${fmtNum(overall.average)}` : undefined} />
          <Stat label="Strike Rate" value={fmtNum(s.strike_rate)} accent="turf" sub={f && overall ? `career ${fmtNum(overall.strike_rate)}` : undefined} />
          <Stat label="4s / 6s" value={`${fmtInt(s.fours)} / ${fmtInt(s.sixes)}`} />
          <Stat label="Boundary %" value={fmtPct(s.boundary_pct)} />
          <Stat label="Dot %" value={fmtPct(s.dot_pct)} />
        </div>
        {isNum(s.balls) && s.balls < 60 && <SmallSampleNote balls={s.balls} />}
      </Card>
    );
  }
  const { overall, filtered: f } = unwrapSummary<BowlingSummary>(p.bowling_summary);
  const s = f ?? overall;
  if (!s || !isNum(s.overs) || s.overs === 0) {
    return (
      <Card>
        <EmptyState title="No bowling record" hint="This player hasn't bowled in the IPL for this selection." />
      </Card>
    );
  }
  return (
    <Card>
      <SectionTitle title={filtered ? "Bowling in this split" : "Career bowling"} />
      <div className="grid grid-cols-2 gap-5 sm:grid-cols-4 lg:grid-cols-8">
        <Stat label="Innings" value={fmtInt(s.innings)} />
        <Stat label="Overs" value={fmtNum(s.overs)} />
        <Stat label="Wickets" value={fmtInt(s.wickets)} sub={f && overall ? `of ${fmtInt(overall.wickets)}` : undefined} />
        <Stat label="Runs" value={fmtInt(s.runs_conceded)} />
        <Stat label="Economy" value={fmtNum(s.economy, 2)} accent="turf" sub={f && overall ? `career ${fmtNum(overall.economy, 2)}` : undefined} />
        <Stat label="Average" value={fmtNum(s.average)} />
        <Stat label="Strike Rate" value={fmtNum(s.strike_rate)} sub="balls / wkt" />
        <Stat label="Dot %" value={fmtPct(s.dot_pct)} />
      </div>
    </Card>
  );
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

function BowlingTypeSection({ rows }: { rows: BowlingTypeSplitRow[] }) {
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
            <TypeSummary label="vs Pace" color={C.pace} a={pace} />
            <TypeSummary label="vs Spin" color={C.spin} a={spin} />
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
                <span className="inline-flex items-center gap-2 font-semibold">
                  <span className="h-2 w-2 rounded-full" style={{ background: r.cat === "Pace" ? C.pace : C.spin }} />
                  {r.bowling_type}
                </span>
              ),
            })}
          />
        </div>
      )}
    </Card>
  );
}

function TypeSummary({ label, color, a }: { label: string; color: string; a: { runs: number; balls: number; outs: number; sr: number | null; avg: number | null } }) {
  return (
    <div className="rounded-xl border border-hair p-4" style={{ borderLeft: `4px solid ${color}` }}>
      <div className="text-[11px] font-semibold uppercase tracking-wider text-muted">{label}</div>
      <div className="num mt-1 text-[26px] font-semibold leading-none" style={{ color }}>
        {fmtNum(a.sr)}
      </div>
      <div className="num mt-1.5 text-xs text-muted">
        {fmtInt(a.runs)} runs · {fmtInt(a.balls)} balls · avg {fmtNum(a.avg)}
      </div>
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
              columns={(role === "batting" ? batCols : bowlCols)<(typeof data)[number]>({ key: "phase", label: "Phase", render: (r) => <span className="font-semibold">{r.phase}</span> })}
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
  const metric = (r?: InningsSplitRow) => (r ? (role === "batting" ? strikeRate(r) : economy(r)) : null);
  const m1 = metric(first);
  const m2 = metric(second);
  const better = isNum(m1) && isNum(m2) ? (role === "batting" ? (m1 >= m2 ? 1 : 2) : m1 <= m2 ? 1 : 2) : null;

  const card = (r: InningsSplitRow | undefined, n: 1 | 2) => (
    <div className={cx("rounded-xl border p-4", better === n ? "border-turf bg-turf-soft/30" : "border-hair")}>
      <div className="flex items-center justify-between">
        <div className="text-[13px] font-bold">{n === 1 ? "1st innings · setting" : "2nd innings · chasing"}</div>
        {better === n && <Pill tone="turf">Stronger</Pill>}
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
      <SectionTitle icon={<Crosshair size={16} />} title="By innings" subtitle="Setting a total versus chasing one." />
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
  const data = [...rows].sort((a, b) => a.season - b.season).map((r) => ({ ...r, main: role === "batting" ? r.runs : r.wickets, rate: role === "batting" ? r.strike_rate : r.economy }));
  const hasData = data.some((d) => isNum(d.main) && d.main > 0);
  const mainLabel = role === "batting" ? "Runs" : "Wickets";
  const rateLabel = role === "batting" ? "Strike rate" : "Economy";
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
            <Tooltip {...tooltipProps} formatter={(v, n) => [fmtNum(Number(v), n === "main" ? 0 : role === "batting" ? 1 : 2), n === "main" ? mainLabel : rateLabel]} />
            <Legend verticalAlign="top" height={28} iconType="plainline" formatter={(v) => <span className="text-xs text-ink-soft">{v === "main" ? mainLabel : rateLabel}</span>} />
            <Area yAxisId="l" type="monotone" dataKey="main" stroke={C.turf} strokeWidth={2} fill="url(#seasonFill)" isAnimationActive={false} />
            <Line yAxisId="r" type="monotone" dataKey="rate" stroke={C.amber} strokeWidth={2} dot={{ r: 3, fill: C.amber }} connectNulls isAnimationActive={false} />
          </ComposedChart>
        </ResponsiveContainer>
      )}
    </Card>
  );
}

function MatchupSection({ p, role }: { p: PlayerProfile; role: Role }) {
  const { faced, bowledTo } = splitMatchups(p.splits?.top_matchups);
  const rows = role === "batting" ? faced : bowledTo;
  const open = (r: MatchupRow) => {
    if (role === "batting") {
      navigate("matchup", [], {
        batter: p.player.player_id,
        batter_name: p.player.full_name,
        bowler: r.bowler_id ?? r.opponent_id,
        bowler_name: r.bowler_name ?? r.opponent_name,
      });
    } else {
      navigate("matchup", [], {
        batter: r.batter_id ?? r.opponent_id,
        batter_name: r.batter_name ?? r.opponent_name,
        bowler: p.player.player_id,
        bowler_name: p.player.full_name,
      });
    }
  };
  const oppName = (r: MatchupRow) => (role === "batting" ? (r.bowler_name ?? r.opponent_name) : (r.batter_name ?? r.opponent_name)) ?? "—";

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

