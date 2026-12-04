import { usePrefs } from "../lib/prefs";
import { useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ArrowLeft, ArrowRight, Crown, Search, Shield, Swords, Trophy } from "lucide-react";
import { TeamPowerQuadrant } from "../components/TeamPowerQuadrant";
import { AsyncBlock, C, Card, ChartLegend, DataTable, EmptyState, Field, PageHeader, Pill, SectionTitle, Segmented, Select, Skeleton, SkeletonCard, SkeletonRows, Stat, axisProps, cx, franchiseColor, inputCls, tooltipProps, type Column } from "../components/ui";
import { api } from "../lib/api";
import { fmtInt, fmtNum, fmtPct, fmtSigned, isNum } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { href, navigate, type Route } from "../lib/router";
import { auctionAvailability, hasIplHistory } from "../lib/roster";
import type { HeadToHeadRow, TeamAttackRow, TeamDetail, TeamSummary, TeamTopBatter, TeamTopBowler } from "../types/api";
import { PHASES } from "../types/api";
import { SQUAD_SEASON_OPTIONS, useSimulatorSquads } from "./SimulatorPage";

export default function TeamsPage({ route }: { route: Route }) {
  const team = route.rest[0];
  return team ? <TeamDetailView key={team} name={team} /> : <TeamDirectory />;
}

/** Win % coloured against a coin flip: clearly above 50 reads as strong, clearly below as weak. */
function PctCell({ v, strong = true }: { v: number | null | undefined; strong?: boolean }) {
  if (!isNum(v)) return <>—</>;
  const tone = v >= 55 ? "text-turf" : v <= 45 ? "text-crimson" : "text-ink";
  return <span className={cx(tone, strong && "font-semibold")}>{fmtPct(v, 1)}</span>;
}

function seasonSpan(t: TeamSummary): string {
  if (!isNum(t.first_season) || !isNum(t.last_season)) return `${t.seasons_played} seasons`;
  return t.first_season === t.last_season ? `${t.first_season}` : `${t.first_season}–${t.last_season} · ${t.seasons_played} seasons`;
}

const netRpo = (team: TeamSummary) => isNum(team.batting_rpo) && isNum(team.bowling_econ) ? team.batting_rpo - team.bowling_econ : null;

// ---------------------------------------------------------------- Directory

function TeamDirectory() {
  const { favoriteTeam } = usePrefs();
  const teams = useAsync((s) => api.teams(s), "teams");
  const [q, setQ] = useState("");
  const [showDefunct, setShowDefunct] = useState(false);

  const cols: Column<TeamSummary>[] = [
    {
      key: "team",
      label: "Team",
      sortValue: (r) => r.team,
      render: (r) => (
        <span className="flex items-center gap-2.5">
          <span className="h-8 w-1 shrink-0 rounded-full" style={{ backgroundColor: franchiseColor(r.team) }} aria-hidden="true" />
          <span className="min-w-0">
            <span className="block whitespace-nowrap font-sans font-semibold text-ink">{r.team}</span>
            <span className="block whitespace-nowrap font-sans text-[11px] text-muted">{seasonSpan(r)}</span>
          </span>
        </span>
      ),
    },
    { key: "matches", label: "Matches", align: "right", sortValue: (r) => r.matches, render: (r) => fmtInt(r.matches) },
    { key: "wins", label: "Wins", align: "right", sortValue: (r) => r.wins, render: (r) => fmtInt(r.wins) },
    { key: "win_pct", label: "Win %", align: "right", heat: "high", sortValue: r => r.win_pct, render: r => fmtPct(r.win_pct, 1) },
    {
      key: "titles",
      label: "Titles",
      align: "right",
      sortValue: (r) => r.titles,
      render: (r) =>
        r.titles > 0 ? (
          <span className="inline-flex items-center gap-1 font-semibold text-amber">
            <Crown size={12} /> {r.titles}
          </span>
        ) : (
          <span className="text-muted">0</span>
        ),
    },
    { key: "finals", label: "Finals", align: "right", sortValue: (r) => r.finals, render: (r) => fmtInt(r.finals) },
    { key: "chase", label: "Chase Win %", align: "right", sortValue: (r) => r.chase_win_pct, render: (r) => <PctCell v={r.chase_win_pct} strong={false} /> },
    { key: "defend", label: "Defend Win %", align: "right", sortValue: (r) => r.defend_win_pct, render: (r) => <PctCell v={r.defend_win_pct} strong={false} /> },
    { key: "bat_rpo", label: "Batting RPO", align: "right", heat: "high", sortValue: r => r.batting_rpo, render: r => fmtNum(r.batting_rpo, 2) },
    { key: "bowl_econ", label: "Bowling Econ", align: "right", heat: "low", sortValue: r => r.bowling_econ, render: r => fmtNum(r.bowling_econ, 2) },
    { key: "net_rpo", label: "Net RPO", align: "right", heat: "high", sortValue: netRpo, render: r => fmtSigned(netRpo(r), 2) },
    { key: "pp_rpo", label: "PP RPO", align: "right", sortValue: (r) => r.powerplay_rpo, render: (r) => fmtNum(r.powerplay_rpo, 2) },
    { key: "death_econ", label: "Death Econ", align: "right", sortValue: (r) => r.death_econ, render: (r) => fmtNum(r.death_econ, 2) },
  ];

  return (
    <div className="space-y-5">
      <PageHeader eyebrow="Teams" title="IPL franchises" subtitle="Compare how franchises score, defend and win." compact />
      <TeamPowerQuadrant initialMode="season" onSelectTeam={team => navigate("teams", [team])} />
      <AsyncBlock
        state={teams}
        skeleton={
          <Card>
            <SkeletonRows rows={10} />
          </Card>
        }
        isEmpty={(d) => d.teams.length === 0}
        empty={<EmptyState icon={<Shield size={22} />} title="No teams loaded" hint="The team directory is empty. Has the pipeline run?" />}
      >
        {(d) => {
          const latest = Math.max(...d.teams.map((t) => t.last_season ?? 0));
          const needle = q.trim().toLowerCase();
          const cohort = d.teams.filter(team => showDefunct || team.last_season === latest);
          const rows = cohort.filter(team => !needle || team.team.toLowerCase().includes(needle));
          return <Card>
              <div className="mb-4 grid grid-cols-2 gap-2 md:grid-cols-3 xl:grid-cols-5">
                {rows.map(team => (
                  <a key={team.team} href={href("teams", [team.team])}
                    className="min-w-0 rounded-lg border border-hair bg-paper px-3 py-2.5 text-sm font-semibold text-ink hover:border-turf hover:text-turf"
                    style={{ borderInlineStart: `3px solid ${franchiseColor(team.team)}` }}>
                    {team.team}
                    {favoriteTeam === team.team && <span className="block text-xs text-turf">My team</span>}
                  </a>
                ))}
              </div>
                <div className="mb-4 flex flex-wrap items-center gap-3">
                  <label className="relative min-w-[220px] flex-1">
                    <Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-muted" />
                    <input className={inputCls + " pl-8"} placeholder="Filter teams…" value={q} onChange={(e) => setQ(e.target.value)} />
                  </label>
                  <button type="button" aria-pressed={showDefunct} onClick={() => setShowDefunct(current => !current)}
                    className="rounded-full border border-hair bg-paper px-3 py-1.5 text-xs font-semibold text-ink-soft hover:border-turf aria-pressed:border-turf aria-pressed:bg-turf-soft aria-pressed:text-turf-strong">
                    Show defunct franchises
                  </button>
                </div>
              {rows.length === 0 ? (
                <EmptyState title="No teams match" hint="Clear the filter." />
              ) : (
                <DataTable cohortLabel={showDefunct ? "Matching IPL franchises" : "Matching active IPL franchises"} highlightRow={r => r.team === favoriteTeam} rows={rows} columns={cols} rowKey={(r) => r.team} initialSort="matches" onRowClick={(r) => navigate("teams", [r.team])} />
              )}
          </Card>;
        }}
      </AsyncBlock>
    </div>
  );
}

// ---------------------------------------------------------------- Detail

function TeamDetailView({ name }: { name: string }) {
  const detail = useAsync((s) => api.team(name, s), `team:${name}:2026`);
  return (
    <div className="space-y-5">
      <a href={href("teams")} className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-muted hover:text-ink">
        <ArrowLeft size={15} /> All teams
      </a>
      <AsyncBlock
        state={detail}
        skeleton={
          <div className="space-y-5">
            <Card>
              <Skeleton className="h-8 w-80" />
              <div className="mt-5 grid grid-cols-2 gap-4 md:grid-cols-6">
                {Array.from({ length: 6 }, (_, i) => (
                  <Skeleton key={i} className="h-12" />
                ))}
              </div>
            </Card>
            <div className="grid gap-5 lg:grid-cols-2">
              <SkeletonCard />
              <SkeletonCard />
            </div>
          </div>
        }
      >
        {(d) => <TeamBody d={d} />}
      </AsyncBlock>
    </div>
  );
}

function TeamBody({ d }: { d: TeamDetail }) {
  const t = d.summary;
  const { favoriteTeam } = usePrefs();
  const [phaseView, setPhaseView] = useState<"batting" | "bowling">("batting");
  const [showAllReleases, setShowAllReleases] = useState(false);
  const [squadSeason, setSquadSeason] = useState(t.last_season === 2026 ? "2026" : String(t.last_season ?? 2026));
  const preAuction = squadSeason === "2027";
  const squadRequest = useSimulatorSquads(squadSeason, !preAuction);
  const historical = squadRequest.data?.squads[t.team];
  const trades = d.notable_trades ?? [];
  const releases = d.notable_releases ?? [];

  const phaseData = useMemo(
    () =>
      PHASES.map((ph) => {
        const r = d.phase_profile.find((p) => p.phase === ph);
        return phaseView === "batting" ? { phase: ph, team: r?.batting_rpo ?? null, league: r?.league_batting_rpo ?? null } : { phase: ph, team: r?.bowling_econ ?? null, league: r?.league_bowling_econ ?? null };
      }),
    [d.phase_profile, phaseView],
  );
  const seasons = useMemo(() => [...d.season_trend].sort((a, b) => a.season - b.season), [d.season_trend]);
  const pace = d.bowling_attack.find((r) => r.bowling_category === "Pace");
  const spin = d.bowling_attack.find((r) => r.bowling_category === "Spin");
  const chase = t.chase_win_pct;
  const defend = t.defend_win_pct;
  const lean = isNum(chase) && isNum(defend) ? (chase - defend >= 5 ? "Prefers chasing" : defend - chase >= 5 ? "Prefers defending" : "No chase/defend lean") : null;
  const teamColor = phaseView === "batting" ? C.turf : C.crimson;

  return (
    <>
      <Card className="profile-header relative overflow-hidden">

        <div className="relative flex flex-wrap items-start justify-between gap-4">
          <div>
            <div className="eyebrow">Team profile</div>
            <h1 className="editorial-heading mt-1 text-[clamp(2rem,3.5vw,3.1rem)]">{t.team}</h1>
            <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[13px] text-muted">
              <span className="num">{seasonSpan(t)}</span>
              <span>·</span>
              <span className="num">
                {fmtInt(t.matches)} matches · {fmtInt(t.wins)}W {fmtInt(t.losses)}L{t.ties ? ` ${t.ties}T` : ""}
                {t.no_results ? ` ${t.no_results}NR` : ""}
              </span>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {favoriteTeam === t.team && <Pill tone="turf">My team</Pill>}
            {t.titles > 0 && (
              <Pill tone="amber" className="px-3 py-1 text-xs">
                <Crown size={12} /> {t.titles}× champions
              </Pill>
            )}
            {lean && (
              <Pill tone={lean === "Prefers chasing" ? "turf" : lean === "Prefers defending" ? "crimson" : "slate"} className="px-3 py-1 text-xs">
                {lean}
              </Pill>
            )}
          </div>
        </div>
        <div className="mt-4 flex flex-wrap gap-2">
          <a className="cc-action primary" href={href("moneyball", [], { tab: "roster", team: t.team })}>Audit XI in roster builder <ArrowRight size={14} /></a>
          <a className="cc-action" href={href("moneyball", [], { tab: "auction", team: t.team })}>Draft in auction room <ArrowRight size={14} /></a>
          <a className="cc-action" href={href("simulator", [], { team1: t.team, team1_season: squadSeason, team2_season: squadSeason })}>Simulate {t.team} <ArrowRight size={14} /></a>
          <a className="cc-action" href={href("war-room", [], { batting_team: t.team, batting_season: squadSeason,
            bowling_team: t.team === "Mumbai Indians" ? "Royal Challengers Bengaluru" : "Mumbai Indians",
            bowling_season: squadSeason, venue: historical?.venue_canonical })}>Open in War Room <ArrowRight size={14} /></a>
          <a className="cc-action" href={href("matches", [], { team: t.team })}>Match archive <ArrowRight size={14} /></a>
        </div>
        <div className="relative mt-6 grid grid-cols-2 gap-5 border-t border-hair pt-5 sm:grid-cols-3 lg:grid-cols-6">
          <Stat label="Titles" value={fmtInt(t.titles)} accent={t.titles > 0 ? "amber" : undefined} />
          <Stat label="Finals" value={fmtInt(t.finals)} />
          <Stat label="Super Over wins" value={fmtInt(t.super_over_wins)} sub="tied games won in the eliminator" />
          <Stat label="Win %" value={fmtPct(t.win_pct, 1)} accent={isNum(t.win_pct) ? (t.win_pct >= 55 ? "turf" : t.win_pct <= 45 ? "crimson" : undefined) : undefined} />
          <Stat label="Chase vs defend" value={`${fmtPct(chase, 0)} / ${fmtPct(defend, 0)}`} sub="win % batting 2nd / 1st" />
          <Stat label="Avg 1st innings" value={fmtNum(t.avg_first_innings, 0)} sub="when batting first" />
        </div>
        {isNum(chase) && isNum(defend) && chase + defend > 0 && (
          <div className="relative mt-5">
            <div className="mb-1 flex justify-between text-[11px] font-semibold text-muted">
              <span>Defending: wins {fmtPct(defend, 0)}</span>
              <span>Chasing: wins {fmtPct(chase, 0)}</span>
            </div>
            <div className="flex h-2.5 overflow-hidden rounded-full">
              <div className="h-full bg-crimson/80" style={{ width: `${(defend / (chase + defend)) * 100}%` }} />
              <div className="h-full bg-turf" style={{ width: `${(chase / (chase + defend)) * 100}%` }} />
            </div>
          </div>
        )}
      </Card>

      <Card>
        <SectionTitle title="Squad" right={<Field label="Squad season"><Select value={squadSeason} options={SQUAD_SEASON_OPTIONS} onChange={setSquadSeason} /></Field>} />
        {!preAuction && <AsyncBlock state={squadRequest} skeleton={<SkeletonRows rows={5} />}>
          {() => historical ? <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-3">
            {[...historical.key_xi, ...historical.reserve_players].map(player =>
              <div key={player.player_id} className="rounded-lg border border-hair bg-chalk p-2.5">
                <a className="block text-sm font-bold hover:underline" href={href("players", [player.player_id], {
                  role: player.role === "Bowler" ? "bowling" : "batting", season_from: squadSeason, season_to: squadSeason,
                })}>{player.display_name}</a>
                <p className="mt-1 text-xs text-muted">{player.role}{player.player_id === historical.captain_id && " · Captain"}{player.is_keeper && " · WK"}{player.is_overseas && " · Overseas"}</p>
              </div>)}
          </div> : <EmptyState title={`${t.team} did not play in IPL ${squadSeason}`} />}
        </AsyncBlock>}
        {preAuction && !d.current_squad.length && <EmptyState title={`${t.team} has no IPL 2027 roster`} />}
        {preAuction && d.current_squad.length > 0 && <>
        <SectionTitle title={d.roster_context ? `${d.roster_context} Squad` : `${d.squad_season ?? "Current"} Squad`}
          subtitle={auctionAvailability(d) || `${d.current_squad.length} players`}
          right={d.mentor && <Pill tone="turf">Mentor: {d.mentor}</Pill>} />
        {(trades.length || releases.length) ? <div className="mb-3 grid gap-2 text-xs sm:grid-cols-2">
          {trades.length > 0 && <div className="rounded-lg border border-hair bg-chalk px-2.5 py-2">
            <h3 className="font-semibold">Key Trades</h3>
            <p className="mt-0.5 text-muted">{trades.join(" · ")}</p>
          </div>}
          {releases.length > 0 && <div className="rounded-lg border border-hair bg-chalk px-2.5 py-2">
            <h3 className="font-semibold">Key Releases</h3>
            <p id="team-key-releases" className="mt-0.5 text-muted">{(showAllReleases ? releases : releases.slice(0, 4)).join(" · ")}</p>
            {releases.length > 4 && <button type="button" aria-expanded={showAllReleases} aria-controls="team-key-releases"
              className="mt-1.5 font-semibold text-turf-strong hover:underline" onClick={() => setShowAllReleases(value => !value)}>
              {showAllReleases ? "Show less" : `+${releases.length - 4} more`}
            </button>}
          </div>}
        </div> : null}
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-3">
          {d.current_squad.map(player => {
            const modeled = hasIplHistory(player);
            const name = player.display_name || player.full_name;
            return <div key={player.player_id} className="flex min-w-0 items-start justify-between gap-2 rounded-lg border border-hair bg-chalk p-2.5 hover:border-turf/50">
              <div className="min-w-0">
                {modeled ? <a className="block font-bold text-ink hover:text-turf hover:underline" href={href("players", [player.player_id], { role: player.primary_role === "Bowler" ? "bowling" : "batting" })}>{name}</a>
                  : <strong className="block text-ink">{name}</strong>}
                <div className="mt-1 flex flex-wrap gap-1">
                  <Pill>{player.archetype ?? player.primary_role}</Pill>
                  {(player.captain || player.player_id === d.captain_id) && <Pill tone="turf">Captain</Pill>}
                  {player.is_wicketkeeper && <Pill tone="turf">WK</Pill>}
                  {player.is_overseas && <Pill tone="amber">Overseas</Pill>}
                  {!modeled && <Pill>No IPL appearances · {d.squad_season ?? 2027}</Pill>}
                </div>
              </div>
              <div className="shrink-0 text-right">
                {isNum(player.retention_charge_cr) && <p className="num text-xs">Retention ₹{fmtNum(player.retention_charge_cr)} Cr</p>}
                {modeled && isNum(player.recent_fair_cr) && <a className="num text-xs font-semibold text-turf-strong hover:underline"
                  href={href("moneyball", [], { tab: "board", player: player.player_id })}>Model fair value ₹{fmtNum(player.recent_fair_cr)} Cr</a>}
                {modeled && <p className="num text-[10px] text-muted">{fmtNum(player.projected_3yr_war, 2)} WAR · 3 yr</p>}
              </div>
            </div>;
          })}
        </div>
        </>}
      </Card>

      <div className="grid gap-5 lg:grid-cols-2">
        <Card>
          <SectionTitle
            title="Phase DNA"
            subtitle={phaseView === "batting" ? "Runs per over scored in each phase, against the league average. Higher is better." : "Runs per over conceded in each phase, against the league average. Lower is better."}
            right={
              <Segmented ariaLabel="Team phase metric"
                size="sm"
                value={phaseView}
                onChange={setPhaseView}
                options={[
                  { value: "batting", label: "Batting RPO" },
                  { value: "bowling", label: "Bowling econ" },
                ]}
              />
            }
          />
          <div className="mb-2">
            <ChartLegend items={[{ label: t.team, color: teamColor }, { label: "League average", color: C.baseline }]} />
          </div>
          <ResponsiveContainer width="100%" height={250}>
            <BarChart data={phaseData} margin={{ top: 8, right: 8, bottom: 0, left: -12 }}>
              <CartesianGrid vertical={false} stroke={C.grid} />
              <XAxis dataKey="phase" {...axisProps} tick={{ ...axisProps.tick, fontFamily: "Plus Jakarta Sans", fontSize: 12 }} />
              <YAxis {...axisProps} domain={[0, "auto"]} />
              <Tooltip {...tooltipProps} formatter={(v, n) => [fmtNum(Number(v), 2), n === "team" ? t.team : "League average"]} />
              <Bar dataKey="team" fill={teamColor} radius={[5, 5, 0, 0]} isAnimationActive={false} />
              <Bar dataKey="league" fill={C.baseline} radius={[5, 5, 0, 0]} isAnimationActive={false} />
            </BarChart>
          </ResponsiveContainer>
        </Card>

        <Card>
          <SectionTitle title="Season trajectory" subtitle="Win % each season (left axis), with scoring rate against economy (right axis)." />
          <div className="mb-2">
            <ChartLegend items={[{ label: "Win %", color: C.amber }, { label: "Batting RPO", color: C.turf }, { label: "Bowling econ", color: C.crimson }]} />
          </div>
          {seasons.length === 0 ? (
            <EmptyState title="No season data" />
          ) : (
            <ResponsiveContainer width="100%" height={250}>
              <LineChart data={seasons} margin={{ top: 8, right: 0, bottom: 0, left: -12 }}>
                <CartesianGrid vertical={false} stroke={C.grid} />
                <XAxis dataKey="season" {...axisProps} />
                <YAxis yAxisId="pct" {...axisProps} domain={[0, 100]} tickFormatter={(v: number) => `${v}%`} />
                <YAxis yAxisId="rate" orientation="right" {...axisProps} domain={["auto", "auto"]} />
                <Tooltip
                  {...tooltipProps}
                  formatter={(v, n) => (n === "win_pct" ? [fmtPct(Number(v), 1), "Win %"] : [fmtNum(Number(v), 2), n === "batting_rpo" ? "Batting RPO" : "Bowling econ"])}
                />
                <Line yAxisId="pct" type="monotone" dataKey="win_pct" stroke={C.amber} strokeWidth={2.5} dot={{ r: 3, fill: C.amber }} connectNulls isAnimationActive={false} />
                <Line yAxisId="rate" type="monotone" dataKey="batting_rpo" stroke={C.turf} strokeWidth={2} dot={false} connectNulls isAnimationActive={false} />
                <Line yAxisId="rate" type="monotone" dataKey="bowling_econ" stroke={C.crimson} strokeWidth={2} strokeDasharray="5 3" dot={false} connectNulls isAnimationActive={false} />
              </LineChart>
            </ResponsiveContainer>
          )}
        </Card>
      </div>

      <div className="grid gap-5 lg:grid-cols-[360px_1fr]">
        <Card>
          <SectionTitle title="Pace vs spin attack" subtitle="How the team's own bowlers have gone by bowling type." right={<ChartLegend items={[{ label: "Pace", color: C.pace }, { label: "Spin", color: C.spin }]} />} />
          {d.bowling_attack.length === 0 ? (
            <EmptyState title="No bowling data" />
          ) : (
            <div className="grid gap-3">
              <AttackCard label="Pace" color={C.pace} r={pace} />
              <AttackCard label="Spin" color={C.spin} r={spin} />
              {pace && spin && isNum(pace.economy) && isNum(spin.economy) && (
                <p className="text-xs leading-relaxed text-ink-soft">
                  {spin.economy < pace.economy ? "Spin" : "Pace"} has been the cheaper option by <span className="num font-semibold text-ink">{Math.abs(pace.economy - spin.economy).toFixed(2)}</span> runs an over.
                </p>
              )}
            </div>
          )}
        </Card>
        <HeadToHead team={t.team} rows={d.head_to_head} />
      </div>

      <div className="grid gap-5 lg:grid-cols-2">
        <TopBatters rows={d.top_batters} />
        <TopBowlers rows={d.top_bowlers} />
      </div>
    </>
  );
}

function AttackCard({ label, color, r }: { label: string; color: string; r?: TeamAttackRow }) {
  return (
    <div className="rounded-xl border border-hair p-4" style={{ borderLeft: `4px solid ${color}` }}>
      <div className="flex items-center justify-between">
        <span className="text-[11px] font-semibold uppercase tracking-wider text-muted">{label}</span>
        {isNum(r?.wicket_share) && <span className="num text-[11px] text-muted">{fmtPct(r.wicket_share, 0)} of wickets</span>}
      </div>
      <div className="num mt-1 text-[26px] font-semibold leading-none" style={{ color }}>
        {fmtNum(r?.economy, 2)}
        <span className="ml-1 font-sans text-xs font-medium text-muted">econ</span>
      </div>
      <div className="num mt-1.5 text-xs text-muted">
        {r ? `${fmtNum(r.strike_rate)} balls/wkt · ${fmtInt(r.wickets)} wkts · ${fmtNum(r.overs, 1)} overs` : "No balls bowled"}
      </div>
    </div>
  );
}

function HeadToHead({ team, rows }: { team: string; rows: HeadToHeadRow[] }) {
  const cols: Column<HeadToHeadRow>[] = [
    { key: "opp", label: "Opponent", sortValue: (r) => r.opponent, render: (r) => <span className="whitespace-nowrap font-sans font-semibold text-ink">{r.opponent}</span> },
    { key: "m", label: "Played", align: "right", sortValue: (r) => r.matches, render: (r) => fmtInt(r.matches) },
    { key: "w", label: "Won", align: "right", sortValue: (r) => r.wins, render: (r) => fmtInt(r.wins) },
    { key: "l", label: "Lost", align: "right", sortValue: (r) => r.losses, render: (r) => fmtInt(r.losses) },
    { key: "t", label: "Tied / NR", align: "right", sortValue: (r) => r.ties + r.no_results, render: (r) => (r.ties + r.no_results ? `${r.ties} / ${r.no_results}` : "—") },
    { key: "matches", label: "", render: r => <a onClick={event => event.stopPropagation()}
      className="whitespace-nowrap text-xs font-semibold text-turf-strong hover:underline"
      href={href("matches", [], { team, opponent: r.opponent })}>View H2H matches →</a> },
    {
      key: "pct",
      label: "Win %",
      align: "right",
      sortValue: (r) => r.win_pct,
      render: (r) => (
        <span className="inline-flex items-center justify-end gap-2">
          <span className="hidden h-1.5 w-14 overflow-hidden rounded-full bg-crimson/25 sm:inline-block">
            <span className="block h-full bg-turf" style={{ width: `${r.win_pct ?? 0}%` }} />
          </span>
          <PctCell v={r.win_pct} />
        </span>
      ),
    },
  ];
  return (
    <Card>
      <SectionTitle icon={<Swords size={16} />} title="Head to head" subtitle="Results against every opponent. Click a row to open that team." />
      {rows.length === 0 ? (
        <EmptyState title="No head-to-head records" />
      ) : (
        <DataTable rows={rows} columns={cols} rowKey={(r) => r.opponent} initialSort="m" onRowClick={(r) => navigate("teams", [r.opponent])} maxHeight="360px" dense />
      )}
    </Card>
  );
}

function TopBatters({ rows }: { rows: TeamTopBatter[] }) {
  const cols: Column<TeamTopBatter>[] = [
    { key: "p", label: "Batter", sortValue: (r) => r.display_name || r.full_name, render: (r) => <span className="whitespace-nowrap font-sans font-semibold text-ink">{r.display_name || r.full_name}</span> },
    { key: "inn", label: "Inns", align: "right", sortValue: (r) => r.innings, render: (r) => fmtInt(r.innings) },
    { key: "runs", label: "Runs", align: "right", sortValue: (r) => r.runs, render: (r) => <span className="font-semibold">{fmtInt(r.runs)}</span> },
    { key: "avg", label: "Avg", align: "right", sortValue: (r) => r.average, render: (r) => fmtNum(r.average) },
    { key: "sr", label: "SR", align: "right", sortValue: (r) => r.strike_rate, render: (r) => <span className="text-turf">{fmtNum(r.strike_rate)}</span> },
    { key: "6s", label: "6s", align: "right", sortValue: (r) => r.sixes, render: (r) => fmtInt(r.sixes) },
  ];
  return (
    <Card>
      <SectionTitle icon={<Trophy size={16} />} title="Top batters" subtitle="Most runs for this franchise. Click a player to open their profile." />
      {rows.length === 0 ? (
        <EmptyState title="No batters listed" />
      ) : (
        <DataTable rows={rows} columns={cols} rowKey={(r) => r.player_id} initialSort="runs" onRowClick={(r) => navigate("players", [r.player_id])} dense />
      )}
    </Card>
  );
}

function TopBowlers({ rows }: { rows: TeamTopBowler[] }) {
  const cols: Column<TeamTopBowler>[] = [
    {
      key: "p",
      label: "Bowler",
      sortValue: (r) => r.display_name || r.full_name,
      render: (r) => (
        <span className="block font-sans">
          <span className="block whitespace-nowrap font-semibold text-ink">{r.display_name || r.full_name}</span>
          {r.bowling_type && r.bowling_type !== "Unknown" && <span className="block whitespace-nowrap text-[11px] text-muted">{r.bowling_type}</span>}
        </span>
      ),
    },
    { key: "inn", label: "Inns", align: "right", sortValue: (r) => r.innings, render: (r) => fmtInt(r.innings) },
    { key: "w", label: "Wkts", align: "right", sortValue: (r) => r.wickets, render: (r) => <span className="font-semibold">{fmtInt(r.wickets)}</span> },
    { key: "avg", label: "Avg", align: "right", sortValue: (r) => r.average, render: (r) => fmtNum(r.average) },
    { key: "econ", label: "Econ", align: "right", sortValue: (r) => r.economy, render: (r) => <span className="text-turf">{fmtNum(r.economy, 2)}</span> },
    { key: "sr", label: "SR", align: "right", sortValue: (r) => r.strike_rate, render: (r) => fmtNum(r.strike_rate) },
  ];
  return (
    <Card>
      <SectionTitle icon={<Trophy size={16} />} title="Top bowlers" subtitle="Most wickets for this franchise. Click a player to open their profile." />
      {rows.length === 0 ? (
        <EmptyState title="No bowlers listed" />
      ) : (
        <DataTable rows={rows} columns={cols} rowKey={(r) => r.player_id} initialSort="w" onRowClick={(r) => navigate("players", [r.player_id])} dense />
      )}
    </Card>
  );
}
