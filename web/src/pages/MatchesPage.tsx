import { useState } from "react";
import { ArrowLeft, ArrowRight, ChartLine, MapPin, Star, Trophy } from "lucide-react";
import { Bar, CartesianGrid, ComposedChart, LabelList, Line, ReferenceDot, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ShareCardButton } from "../components/ShareCardButton";
import { MatchMvpCard } from "../components/MatchMvpCard";
import { WinProbWormCard } from "../components/WinProbWormCard";
import { STAGES, useMeta } from "../components/Filters";
import { AsyncBlock, C, Card, ChartLegend, DataTable, EmptyState, Field, PageHeader, Pill, SectionTitle, Segmented, Select, SkeletonCard, axisProps, cx, inputCls, tooltipProps, type Column } from "../components/ui";
import { api } from "../lib/api";
import { cricketScore, fmtCount, fmtDate, fmtNum } from "../lib/format";
import { useAsync, useDebounced } from "../lib/hooks";
import { usePrefs } from "../lib/prefs";
import { href, replaceRoute, type Route } from "../lib/router";
import type { ArchiveMatch, ArchiveParams, MatchScorecard, ScoreBatter, ScoreBowler, ScoreInnings } from "../types/api";

function score(r: number | null, w: number | null) {
  return r === null ? "—" : w == null ? String(r) : cricketScore(r, w);
}
function result(m: ArchiveMatch) {
  if (m.is_super_over) return m.winner ? `${m.winner} won the Super Over` : "Super Over";
  if (!m.winner) return m.result_type === "tie" ? "Match tied" : m.result_type === "no result" ? "No result" : "Result unavailable";
  if (m.result_margin == null || !m.result_type) return `${m.winner} won`;
  return `${m.winner} won by ${fmtCount(m.result_margin, m.result_type)}`;
}
function Stage({ m }: { m: ArchiveMatch }) {
  return <Pill tone={m.is_playoff ? "amber" : "slate"} className="uppercase tracking-wide">{m.stage}</Pill>;
}

export default function MatchesPage({ route }: { route: Route }) {
  const id = route.rest[0];
  return id ? <Detail key={id} id={id} query={route.query} /> : <Archive route={route} />;
}

const quickFilters = [
  { label: "All Seasons", season: "", stage: "", close: "" },
  { label: "IPL 2026", season: "2026", stage: "", close: "" },
  { label: "IPL 2025", season: "2025", stage: "", close: "" },
  { label: "Playoffs / Finals", season: "", stage: "playoffs", close: "" },
  { label: "Close Finishes", season: "", stage: "", close: "1" },
];

async function closeArchive(params: ArchiveParams & { limit: number; offset: number }, opposition: string, signal: AbortSignal) {
  const { matches } = await api.recentMatches({ limit: 500, season: params.season, close_only: true }, signal);
  const needle = params.search?.trim().toLowerCase();
  const rows = matches.filter(match =>
    (!params.team || [match.team1, match.team2].includes(params.team)) &&
    (!opposition || [match.team1, match.team2].includes(opposition)) &&
    (!params.ground || match.venue_canonical === params.ground) &&
    (!needle || [match.team1, match.team2, match.venue_canonical, match.city, match.player_of_match, match.date].filter(Boolean).join(" ").toLowerCase().includes(needle)),
  );
  return {
    total: rows.length,
    offset: params.offset,
    limit: params.limit,
    matches: rows.slice(params.offset, params.offset + params.limit).map(match => ({
      ...match, stage: match.tag ?? "Close finish", is_playoff: match.is_final,
    })),
  };
}

function Archive({ route }: { route: Route }) {
  const meta = useMeta();
  const { favoriteTeam } = usePrefs();
  const q = Object.fromEntries(route.query);
  const update = (patch: Record<string, string | number>) => replaceRoute("matches", [], { ...q, offset: 0, ...patch });
  const search = useDebounced(q.search ?? "");
  const opponent = q.opponent ?? q.opposition ?? "";
  const params = { search, team: q.team, opponent, ground: q.ground, stage: q.stage, season: q.season ? Number(q.season) : undefined,
    season_from: q.season_from ? Number(q.season_from) : undefined, season_to: q.season_to ? Number(q.season_to) : undefined,
    limit: 18, offset: Math.max(0, Number(q.offset) || 0) };
  const range = !q.season && (q.season_from || q.season_to)
    ? q.season_from && q.season_to ? `${q.season_from}–${q.season_to}`
      : q.season_from ? `Since ${q.season_from}` : `Through ${q.season_to}`
    : "";
  const seasonOptions = [...(meta?.seasons ?? [])].sort((a, b) => b - a).map(year => ({ value: String(year), label: String(year) }));
  if (range) seasonOptions.unshift({ value: range, label: range });
  const selectSeason = (season: string) => update({ season, season_from: "", season_to: "" });
  const closeOnly = q.close === "1" && !q.stage;
  const archive = useAsync(signal => closeOnly ? closeArchive(params, opponent, signal)
    : api.matches(params, signal), `match-archive:${JSON.stringify({ ...params, closeOnly })}`);

  return <div className="space-y-5">
    <PageHeader eyebrow="Match archive" title="Match scorecards" subtitle="IPL matches from 2008 to 2026, ball by ball." compact />
    <div className="flex flex-wrap gap-2" role="group" aria-label="Quick match filters">
      {quickFilters.map(({ label, ...filter }) => <button type="button" key={label} onClick={() => update({ ...filter, season_from: "", season_to: "" })}
        aria-pressed={!range && (q.season ?? "") === filter.season && (q.stage ?? "") === filter.stage && (closeOnly ? "1" : "") === filter.close}
        className="rounded-full border border-hair bg-paper px-3 py-1.5 text-xs font-semibold text-ink-soft hover:border-turf aria-pressed:border-turf aria-pressed:bg-turf-soft aria-pressed:text-turf-strong">{label}</button>)}
    </div>
    <Card><div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-[1.4fr_.7fr_1.1fr_1.1fr_1.15fr_1fr]">
      <Field label="Search"><input type="search" className={inputCls} placeholder="Team, ground, award or date…" value={q.search ?? ""} onChange={e => update({ search: e.target.value })} /></Field>
      <Field label="Season"><Select value={q.season || range} options={seasonOptions} placeholder="All seasons" onChange={season => { if (season !== range || !range) selectSeason(season); }} /></Field>
      <Field label="Team"><Select value={q.team ?? ""} options={meta?.teams ?? []} placeholder="All teams" onChange={team => update({ team, ...(team === opponent ? { opponent: "", opposition: "" } : {}) })} /></Field>
      <Field label="Opponent"><Select value={opponent} options={(meta?.teams ?? []).filter(team => team !== q.team)} placeholder="Any opponent" onChange={opponent => update({ opponent, opposition: "" })} /></Field>
      <Field label="Ground"><Select value={q.ground ?? ""} options={meta?.grounds ?? []} placeholder="All grounds" onChange={ground => update({ ground })} /></Field>
      <Field label="Stage"><Select value={q.stage ?? ""} options={STAGES} placeholder="All stages" onChange={stage => update({ stage, close: "" })} /></Field>
    </div>
      <div className="flex flex-wrap gap-2 empty:hidden">
        {q.team && <button type="button" className="cc-action mt-3" aria-label={"Clear team " + q.team} onClick={() => update({ team: "" })}>{q.team} ×</button>}
        {opponent && <button type="button" className="cc-action mt-3" aria-label={"Clear opponent " + opponent} onClick={() => update({ opponent: "", opposition: "" })}>vs {opponent} ×</button>}
        {q.ground && <button type="button" className="cc-action mt-3" aria-label={"Clear ground " + q.ground} onClick={() => update({ ground: "" })}>{q.ground} ×</button>}
        {favoriteTeam && <button className="cc-action mt-3" aria-pressed={q.team === favoriteTeam} onClick={() => update({ team: q.team === favoriteTeam ? "" : favoriteTeam, opponent: "", opposition: "" })}><Star size={13} />My Team · {favoriteTeam}</button>}
      </div></Card>
    <AsyncBlock state={archive} skeleton={<SkeletonCard />}>{d => <>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <span className="text-sm text-muted"><strong className="num text-ink">{fmtCount(d.total, "matches")}</strong>{d.matches.length > 0 && ` · ${d.offset + 1}–${d.offset + d.matches.length}`}</span>
        <div className="flex gap-2"><button className="cc-action" disabled={archive.loading || d.offset <= 0} onClick={() => update({ offset: Math.max(0, d.offset - d.limit) })}><ArrowLeft size={13} />Previous</button>
        <button className="cc-action" disabled={archive.loading || d.offset + d.limit >= d.total} onClick={() => update({ offset: d.offset + d.limit })}>Next<ArrowRight size={13} /></button></div>
      </div>
      {!d.matches.length && <EmptyState title="No matches on this page" hint="Change a filter or return to the previous page." />}
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">{d.matches.map(m => <a key={m.match_id} href={href("matches", [m.match_id], q)}
        className={cx("group flex flex-col rounded-xl border bg-paper p-4 shadow-sm transition hover:border-turf", favoriteTeam && [m.team1, m.team2].includes(favoriteTeam) ? "border-turf" : "border-hair")}>
        <div className="mb-4 flex items-center justify-between"><span className="num text-xs text-muted">{fmtDate(m.date)}</span><Stage m={m} /></div>
        <TeamScores m={m} />
        <div className="my-3 rounded-md bg-turf-soft px-2.5 py-2 text-xs font-semibold text-turf">{result(m)}</div>
        <div className="mt-auto space-y-1 text-xs text-muted"><div><MapPin size={12} className="mr-1 inline" />{m.venue_canonical}</div>
          {m.player_of_match && <div><Trophy size={12} className="mr-1 inline" />Player of the Match · {m.player_of_match}</div>}</div>
      </a>)}</div>
    </>}</AsyncBlock>
  </div>;
}

function TeamScores({ m, innings }: { m: ArchiveMatch; innings?: ScoreInnings[] }) {
  const { favoriteTeam } = usePrefs();
  const teams = [m.innings1_team ?? m.team1, m.innings2_team ?? (m.innings1_team === m.team2 ? m.team1 : m.team2)];
  return <div className="space-y-2">{teams.map((team, index) => {
    const inn = innings?.find(i => i.innings_num === index + 1);
    const total = index === 0 ? score(m.innings1_runs, m.innings1_wickets) : score(m.innings2_runs, m.innings2_wickets);
    return <div key={index} className="flex items-baseline justify-between gap-3">
      <span className={cx("font-editorial font-semibold leading-tight", innings ? "text-xl sm:text-3xl" : "text-lg", team === favoriteTeam && "text-turf")}>
        {team} {team === favoriteTeam && <Star aria-label="Favorite team" size={13} className="inline fill-turf text-turf" />}
      </span><span className="num shrink-0 font-semibold">{inn ? score(inn.runs, inn.wickets) : total}{inn && <span className="ml-2 text-xs font-normal text-muted">({inn.overs} ov)</span>}</span>
    </div>;
  })}</div>;
}

function Detail({ id, query }: { id: string; query: URLSearchParams }) {
  const state = useAsync(s => api.matchScorecard(id, s), `scorecard:${id}`, true, 30 * 60_000);
  return <div className="space-y-4"><div className="flex flex-wrap items-center justify-between gap-2">
    <a className="cc-action" href={href("matches", [], Object.fromEntries(query))}><ArrowLeft size={14} />Back to archive</a>
    <a className="cc-action" href={href("win-prob", [], { match_id: id })}><ChartLine size={14} />Open Win Probability Replay</a>
  </div><AsyncBlock state={{ ...state, data: state.data?.match.match_id === id ? state.data : null }} skeleton={<SkeletonCard />}>{data => {
    const m = data.match;
    return <div className="space-y-5"><Card className="border-t-4 border-t-turf">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2"><h1 className="eyebrow">IPL {m.season} match story</h1><Stage m={m} /><span className="num text-xs text-muted">{fmtDate(m.date)}</span></div>
        <ShareCardButton title={`${m.team1} vs ${m.team2}`} eyebrow={`IPL ${m.season} · Match story`} verdict={m.result_text}
          heroStat={data.innings[0] ? score(data.innings[0].runs, data.innings[0].wickets) : undefined} heroLabel={data.innings[0]?.batting_team}
          subStats={data.innings.slice(1).map(innings => ({ label: innings.batting_team, value: score(innings.runs, innings.wickets) }))}
          footer={`${m.venue_canonical} · ${fmtDate(m.date)}`} filename={`creasecheck-match-${id}`} />
      </div>
      <TeamScores m={m} innings={data.innings} />
      <div className="my-4 rounded-md bg-turf-soft px-3 py-2.5 text-sm font-bold text-turf"><Trophy size={15} className="mr-2 inline" />{m.result_text}</div>
      <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-sm text-ink-soft"><a className="font-semibold text-turf hover:underline" href={href("grounds", [m.venue_canonical])}><MapPin size={13} className="mr-1 inline" />{m.venue_canonical}</a>
        {m.toss_winner && <span>Toss · {m.toss_winner}{m.toss_decision && ` elected to ${m.toss_decision}`}</span>}
        {m.player_of_match && <Pill tone="amber">Player of the Match · {m.player_of_match}</Pill>}</div>
    </Card>
      {data.innings.length > 0 && <OverStudio data={data} matchId={id} />}
      <MatchMvpCard key={id} matchId={id} superOver={data.has_super_over} />
      {data.innings.length > 0 && <InningsCards innings={data.innings} />}
      {data.has_super_over && <Card><SectionTitle title="Super Over" subtitle={m.result_text} />
        {data.super_over_summary?.map(inn => <div key={inn.innings_num} className="flex justify-between border-t border-hair py-2 text-sm"><strong>{inn.batting_team}</strong><span className="num">{score(inn.runs, inn.wickets)} ({inn.overs} ov)</span></div>)}</Card>}
    </div>;
  }}</AsyncBlock></div>;
}

const colors = [C.turf, C.amber];
function OverStudio({ data, matchId }: { data: MatchScorecard; matchId: string }) {
  const [mode, setMode] = useState<"win" | "worm" | "manhattan">("win");
  const worm = mode === "worm";
  const points = data.worm.map(p => {
    const first = data.innings.find(i => i.innings_num === 1)?.overs_summary.find(o => o.over === p.over);
    const second = data.innings.find(i => i.innings_num === 2)?.overs_summary.find(o => o.over === p.over);
    return { ...p, w1: first?.wickets || null, w2: second?.wickets || null };
  });
  return <section className="space-y-3" aria-label="Over studio">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h2 className="font-editorial text-xl font-semibold">Over studio</h2>
      <Segmented ariaLabel="Match list view" size="sm" value={mode} onChange={setMode} options={[
        { value: "win", label: "Win prob & turning points" }, { value: "worm", label: "Run worm" }, { value: "manhattan", label: "Manhattan" },
      ]} />
    </div>
    {mode === "win" ? <WinProbWormCard matchId={matchId} scorecard={data} compact={false} showWarRoomLinks /> : <Card>
    <p className="mb-3 text-xs text-muted">{worm ? "Cumulative runs by over. Dots mark overs with wickets." : "Runs scored in each over. Wicket counts appear above the bars."}</p>
    <ChartLegend items={data.innings.map((inn, i) => ({ label: inn.batting_team, color: colors[i] }))} />
    <ResponsiveContainer width="100%" height={270}><ComposedChart data={points} margin={{ left: -8, right: 12, top: 22 }}>
      <CartesianGrid vertical={false} stroke={C.grid} /><XAxis dataKey="over" {...axisProps} /><YAxis {...axisProps} /><Tooltip {...tooltipProps} labelFormatter={v => `Over ${v}`} />
      {data.innings.map((inn, i) => worm ?
        <Line key={inn.innings_num} dataKey={`inn${inn.innings_num}_runs`} name={inn.batting_team} stroke={colors[i]} strokeWidth={2.5} dot={false} isAnimationActive={false} /> :
        <Bar key={inn.innings_num} dataKey={`inn${inn.innings_num}_over_runs`} name={inn.batting_team} fill={colors[i]} radius={[3, 3, 0, 0]} isAnimationActive={false}>
          <LabelList dataKey={`w${inn.innings_num}`} position="top" formatter={v => v ? `${v}w` : ""} style={{ fill: C.crimson, fontSize: 10, fontWeight: 700 }} />
        </Bar>)}
      {worm && data.innings.flatMap((inn, i) => inn.overs_summary.filter(o => o.wickets).map(o =>
        <ReferenceDot key={`${inn.innings_num}-${o.over}`} x={o.over} y={o.cumulative_runs} r={4} fill={colors[i]} stroke="white" />))}
    </ComposedChart></ResponsiveContainer>
    <div className="mt-3 grid gap-3 sm:grid-cols-3">{["Powerplay", "Middle", "Death"].map(phase => <div key={phase} className="rounded-lg border border-hair bg-chalk p-3">
      <h4 className="mb-2 text-sm font-semibold">{phase}</h4>{data.innings.map((inn, i) => {
        const p = inn.phases.find(p => p.phase === phase);
        return <div key={inn.innings_num} className="mt-1 flex items-baseline justify-between gap-2 text-xs"><span style={{ color: colors[i] }}>Inn {inn.innings_num}</span>
          <span className="num">{p ? `${cricketScore(p.runs, p.wickets)} · ${fmtNum(p.run_rate, 2)} RPO` : "—"}</span></div>;
      })}</div>)}</div>
  </Card>}
  </section>;
}

function playerName<T extends { player_id: string; display_name: string; full_name: string }>(role: "batting" | "bowling"): Column<T> {
  return { key: "player", label: role === "batting" ? "Batter" : "Bowler", render: p => <a className="font-semibold text-turf hover:underline" href={href("players", [p.player_id], { role })}>{p.display_name || p.full_name}</a> };
}
function statColumns<T>(fields: [keyof T & string, string][]): Column<T>[] {
  return fields.map(([key, label]) => ({ key, label, align: "right", render: row => String(row[key] ?? "—") }));
}
const batting: Column<ScoreBatter>[] = [playerName("batting"),
  { key: "dismissal", label: "Dismissal", render: r => <span className={r.not_out ? "text-turf" : "text-muted"}>{r.dismissal_text}</span> },
  ...statColumns<ScoreBatter>([["runs", "R"], ["balls", "B"], ["fours", "4s"], ["sixes", "6s"], ["strike_rate", "SR"], ["dot_pct", "Dot %"]])];
const bowling: Column<ScoreBowler>[] = [playerName("bowling"),
  ...statColumns<ScoreBowler>([["overs", "O"], ["maidens", "M"], ["runs", "R"], ["wickets", "W"], ["economy", "Econ"], ["dots", "Dots"], ["fours", "4s"], ["sixes", "6s"], ["wides", "WD"], ["noballs", "NB"]])];

function InningsCards({ innings }: { innings: ScoreInnings[] }) {
  const [number, setNumber] = useState(innings[0].innings_num);
  const inn = innings.find(i => i.innings_num === number) ?? innings[0];
  const e = inn.extras;
  return <Card><SectionTitle title="Innings scorecards" right={<Segmented ariaLabel="Scorecard innings" value={number} onChange={setNumber} options={innings.map(i => ({ value: i.innings_num, label: `${i.innings_num === 1 ? "1st" : "2nd"} · ${i.batting_team}` }))} />} />
    <h3 className="mb-3 font-editorial text-xl">{inn.batting_team} batting</h3>
    <DataTable rows={inn.batting} columns={batting} rowKey={p => p.player_id} />
    <div className="my-3 divide-y divide-hair rounded-lg border border-hair bg-chalk px-3 text-sm">
      <div className="flex items-center justify-between gap-3 py-2"><strong>Extras</strong><span className="num text-right">{e.total} (w {e.wides}, nb {e.noballs}, b {e.byes}, lb {e.legbyes}, p {e.penalty}{e.unclassified ? `, other ${e.unclassified}` : ""})</span></div>
      <div className="flex items-center justify-between gap-3 py-2"><strong>Total</strong><strong className="num">{score(inn.runs, inn.wickets)} · {inn.overs} ov · RR {fmtNum(inn.run_rate, 2)}</strong></div>
    </div>
    <h4 className="mt-5 font-semibold">Fall of wickets</h4><div className="mt-2 flex min-w-0 flex-wrap gap-2 pb-2">
      {inn.fall_of_wickets.length ? inn.fall_of_wickets.map(w => <span key={w.wicket_num} className="max-w-full rounded-md border border-hair px-2.5 py-1.5 text-xs">
        <strong className="num">{w.wicket_num}-{w.score}</strong> ({w.batter_name}, {w.over} ov)</span>) : <span className="text-sm text-muted">No wickets fell.</span>}
    </div>
    <h3 className="mb-3 mt-6 font-editorial text-xl">{inn.bowling_team} bowling</h3>
    <DataTable rows={inn.bowling} columns={bowling} rowKey={p => p.player_id} />
    <h3 className="mb-1 mt-6 font-editorial text-xl">Partnerships</h3>
    <p className="mb-3 text-xs text-muted">The pale segment shows the score at the start of each stand. The dark segment shows the runs added.</p>
    <div className="space-y-3">{inn.partnerships.map(p => <div key={p.wicket_num}>
      <div className="mb-1 flex items-baseline justify-between gap-3 text-xs"><span><strong>{p.wicket_num}.</strong> {p.batter1_name} &amp; {p.batter2_name}</span><strong className="num shrink-0">{p.runs} ({fmtCount(p.balls, "balls")})</strong></div>
      <div className="flex h-2 overflow-hidden rounded-full bg-chalk ring-1 ring-hair" title={`${p.start_score} to ${p.end_score}`}>
        <span className="bg-turf/25" style={{ width: `${100 * p.start_score / Math.max(1, inn.runs)}%` }} />
        <span className="bg-turf" style={{ width: `${100 * p.runs / Math.max(1, inn.runs)}%` }} />
      </div>
    </div>)}</div>
  </Card>;
}
