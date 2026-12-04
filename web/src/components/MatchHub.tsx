import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Area, Bar, BarChart, CartesianGrid, ComposedChart, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ArrowUpRight, Loader2, Pause, Play, SkipForward } from "lucide-react";
import { cricketScore, formatInningsScore, fmtInt, fmtNum, fmtPct, fmtProb, fmtSigned, shortVenue } from "../lib/format";
import { href } from "../lib/router";
import type {
  CloseFinishMetric, MatchdayBall, MatchdayOver, MatchdayTurningPoint, OverProgressionPoint, SeasonSaveNoResult,
  SimulateMatchdayResponse, SimulateMatchResponse, SimulationEra, SimulationSide, SimulatorPhase,
} from "../types/api";
import { ShareCardButton } from "./ShareCardButton";
import { C, Card, ChartLegend, EmptyState, Segmented, axisProps, cx, franchiseColor, tooltipProps } from "./ui";

type Lens = "match" | "forecast";
type Tab = "overview" | "stats" | "players" | "detail";

export interface MatchHubProps {
  matchday: SimulateMatchdayResponse | null;
  forecast?: SimulateMatchResponse | null;
  forecastLoading?: boolean;
  initialLens?: Lens;
  onPlayAnother?: () => void;
  onRunForecast?: () => void;
  headerExtra?: ReactNode;
  noResult?: SeasonSaveNoResult;
  squads?: Record<SimulationSide, { team: string; year: string }>;
  visible?: boolean;
}

const SIDES = ["team1", "team2"] as const;
const PHASES: { key: SimulatorPhase; name: string }[] = [
  { key: "powerplay", name: "Powerplay" },
  { key: "middle", name: "Middle" },
  { key: "death", name: "Death" },
];
const ERA: Record<SimulationEra, string> = { impact_sub: "Impact Sub", pre_impact_sub: "Pre-Impact", all_time: "All-Time" };
const ABBREVIATIONS: Record<string, string> = {
  "Chennai Super Kings": "CSK", "Delhi Capitals": "DC", "Delhi Daredevils": "DC",
  "Gujarat Titans": "GT", "Kolkata Knight Riders": "KKR", "Lucknow Super Giants": "LSG",
  "Mumbai Indians": "MI", "Punjab Kings": "PBKS", "Kings XI Punjab": "PBKS", "Rajasthan Royals": "RR",
  "Royal Challengers Bengaluru": "RCB", "Royal Challengers Bangalore": "RCB", "Sunrisers Hyderabad": "SRH",
  "Deccan Chargers": "DEC", "Gujarat Lions": "GL", "Kochi Tuskers Kerala": "KTK",
  "Pune Warriors": "PWI", "Rising Pune Supergiant": "RPS",
};

export function shortFranchise(name: string) {
  return ABBREVIATIONS[name] ?? /^[A-Z]{2,4}\b/.exec(name)?.[0] ?? name;
}

function matchupColors(teams: string[]): [string, string] {
  const [a, b] = teams.map((team) => {
    const color = franchiseColor(shortFranchise(team));
    return color === C.turf ? C.ink : color;
  });
  // Treat similarly colored franchise marks as the same visual group.
  const channels = [1, 3, 5].map((offset) => parseInt(a.slice(offset, offset + 2), 16) - parseInt(b.slice(offset, offset + 2), 16));
  return [a, Math.hypot(...channels) < 82 ? (a === C.ink ? C.inkSoft : "var(--color-ink)") : b];
}

export function HubTabs<T extends string>({ options, value, onChange, label, id }: {
  options: { value: T; label: string }[];
  value: T;
  onChange: (value: T) => void;
  label: string;
  id: string;
}) {
  return (
    <div role="tablist" aria-label={label} className="no-scrollbar flex min-w-0 max-w-full overflow-x-auto">
      {options.map((option, index) => (
        <button key={option.value} type="button" role="tab" id={id + "-" + option.value} aria-selected={value === option.value}
          aria-controls={id + "-panel"} tabIndex={value === option.value ? 0 : -1}
          className={cx("shrink-0 whitespace-nowrap border-b-2 px-2.5 py-2 text-xs font-semibold focus-visible:outline-offset-[-3px] sm:px-3.5 sm:text-sm",
            value === option.value ? "border-ink text-ink" : "border-transparent text-muted hover:text-ink")}
          onClick={() => onChange(option.value)}
          onKeyDown={(event) => {
            const n = options.length;
            const next = { ArrowRight: (index + 1) % n, ArrowLeft: (index + n - 1) % n, Home: 0, End: n - 1 }[event.key];
            if (next === undefined) return;
            event.preventDefault();
            onChange(options[next].value);
            document.getElementById(id + "-" + options[next].value)?.focus();
          }}>
          {option.label}
        </button>
      ))}
    </div>
  );
}

export function RatingChip({ rating, star = false }: { rating: number | null; star?: boolean }) {
  return (
    <span aria-label={rating === null ? "Unrated" : (star ? "Player of the match rating " : "Rating ") + rating.toFixed(1)}
      className={cx("num inline-flex h-[22px] min-w-[34px] items-center justify-center rounded px-0.5 text-[11px]",
        rating === null ? "text-muted" : rating >= 8 ? "bg-up font-bold text-white" : rating >= 7
          ? "bg-turf-soft font-semibold text-turf" : rating >= 6 ? "border border-hair text-ink-soft" : "bg-crimson-soft font-semibold text-crimson")}>
      {star && <span aria-hidden="true" className="mr-0.5 text-[8px]">★</span>}
      {rating === null ? "–" : rating.toFixed(1)}
    </span>
  );
}

type Matchup = { names: [string, string]; labels: string[]; colors: [string, string] };

export default function MatchHub({
  matchday, forecast, forecastLoading, initialLens, onPlayAnother, onRunForecast, headerExtra, noResult, squads, visible = true,
}: MatchHubProps) {
  const id = useId();
  const [lens, setLens] = useState<Lens>(initialLens ?? (matchday || noResult ? "match" : "forecast"));
  const [tab, setTab] = useState<Tab>("overview");
  const [side, setSide] = useState<SimulationSide>("team1");
  const [jump, setJump] = useState<{ innings: number; over: number } | null>(null);
  const showForecast = !noResult && (matchday ? lens === "forecast" : Boolean(forecast));
  const names: [string, string] | null = matchday ? [matchday.team1_name, matchday.team2_name]
    : forecast ? [forecast.team1.name, forecast.team2.name] : noResult ? [noResult.team1_name, noResult.team2_name] : null;
  if (!names) return null;

  const labels = squads && squads.team1.year !== squads.team2.year
    ? SIDES.map(side => `${shortFranchise(squads[side].team)} '${squads[side].year.slice(-2)}`)
    : names.map(shortFranchise);
  const matchup: Matchup = { names, labels, colors: matchupColors(squads ? SIDES.map(side => squads[side].team) : names) };
  const changeLens = (next: Lens) => {
    setLens(next);
    setJump(null);
    if (next === "forecast" && !forecast && !forecastLoading) onRunForecast?.();
  };
  const jumpTo = (innings: number, over: number) => {
    setJump({ innings, over });
    setTab("detail");
  };
  const tabs: { value: Tab; label: string }[] = [
    { value: "overview", label: "Overview" }, { value: "stats", label: "Stats" }, { value: "players", label: "Players" },
    { value: "detail", label: showForecast ? "Score range" : "Ball by ball" },
  ];
  const active = showForecast ? forecast : matchday;

  return (
    <section className="min-w-0 space-y-3" aria-label="Match hub">
      <MatchHero matchday={showForecast ? null : matchday} noResult={noResult} forecast={forecast} matchup={matchup}
        waiting={showForecast && !forecast} headerExtra={headerExtra} onPlayAnother={onPlayAnother} />
      {!noResult && <>
        <div className="flex min-w-0 flex-wrap items-center justify-between gap-x-2 gap-y-1 border-b border-hair">
          <HubTabs options={tabs} value={tab} onChange={(next) => { setJump(null); setTab(next); }} label="Match hub views" id={id} />
          {matchday && (forecast || onRunForecast) && (
            <div className="pb-1">
              <Segmented ariaLabel="Matchup analysis lens" size="sm" value={lens} onChange={changeLens} options={[
                { value: "match", label: "This match" },
                { value: "forecast", label: (forecast ? fmtInt(forecast.n_sims) : "2,000") + " sims" },
              ]} />
            </div>
          )}
        </div>
        <div id={id + "-panel"} role="tabpanel" aria-labelledby={id + "-" + tab} tabIndex={0} className="min-w-0">
          {!active && <Card>
            <div role="status" className="flex flex-wrap items-center gap-2 text-sm text-muted">
              {forecastLoading ? <><Loader2 size={15} className="animate-spin" /> Running 2,000 simulations…</>
                : <button type="button" onClick={onRunForecast} className="cc-action">Run 2,000 sims</button>}
            </div>
          </Card>}
          {active && tab === "stats" && <MatchStats data={active} matchup={matchup} projected={showForecast} />}
          {active && tab === "players" && <>
            <div className="mb-2">
              <Segmented ariaLabel="Scorecard team" size="sm" value={side} onChange={setSide} options={SIDES.map((value, i) => ({ value, label: matchup.labels[i] }))} />
            </div>
            {showForecast && forecast ? <ExpectedScorecards forecast={forecast} side={side} /> : matchday && <ActualScorecards match={matchday} side={side} />}
          </>}
          {matchday && !showForecast && tab === "overview" && <MatchOverview match={matchday} matchup={matchup} jumpTo={jumpTo} squads={squads} />}
          {matchday && !showForecast && tab === "detail" && <Replay match={matchday} matchup={matchup} jump={jump} />}
          {forecast && showForecast && tab === "overview" && <ForecastOverview forecast={forecast} matchup={matchup} />}
          {visible && forecast && showForecast && tab === "detail" && <ScoreRange forecast={forecast} matchup={matchup} />}
        </div>
      </>}
    </section>
  );
}

function MatchHero({ matchday, noResult, forecast, matchup, waiting, onPlayAnother, headerExtra }: {
  matchday: SimulateMatchdayResponse | null;
  noResult?: SeasonSaveNoResult;
  forecast?: SimulateMatchResponse | null;
  matchup: Matchup;
  waiting: boolean;
  onPlayAnother?: () => void;
  headerExtra?: ReactNode;
}) {
  const { names, labels, colors } = matchup;
  const winner = matchday?.result.winner;
  const winningIndex = winner === "team2" ? 1 : 0;
  const resultScores = [formatInningsScore(matchday?.result.team1_score_str), formatInningsScore(matchday?.result.team2_score_str)];
  const favorite = forecast && (forecast.team1.win_prob === forecast.team2.win_prob ? null
    : forecast.team1.win_prob > forecast.team2.win_prob ? "team1" : "team2");
  const favIndex = favorite === "team2" ? 1 : 0;
  const forecastHeadline = forecast && (favorite
    ? labels[favIndex] + " win " + fmtProb(forecast[favorite].win_prob, 0) + " of " + fmtInt(forecast.n_sims) + " simulations"
    : labels.join(" and ") + " each win " + fmtProb(forecast.team1.win_prob) + " of " + fmtInt(forecast.n_sims) + " simulations");
  const headline = matchday
    ? winner === "tie" ? labels.join(" and ") + " tie" : matchday.result.margin_type === "super_over"
      ? labels[winningIndex] + " won the Super Over against " + labels[1 - winningIndex]
      : labels[winningIndex] + " " + resultScores[winningIndex] + " beat " +
      labels[1 - winningIndex] + " " + resultScores[1 - winningIndex] + " " + matchday.result.margin_text.replace(names[winningIndex] + " won ", "")
    : noResult ? labels.join(" v ") + " · No result" : waiting ? labels.join(" v ") + " · Match forecast" : forecastHeadline;
  const context = matchday ?? noResult ?? forecast;
  const star = matchday?.player_of_the_match;
  const contextLine = forecast && winner && winner !== "tie"
    ? (forecast[winner].win_prob <= 0.35 ? "Upset · " + labels[winningIndex] + " win this only " + fmtProb(forecast[winner].win_prob, 0) + " of the time"
      : labels[winningIndex] + " win this in " + fmtProb(forecast[winner].win_prob, 0) + " of " + fmtInt(forecast.n_sims) + " simulations")
    : forecast && winner === "tie" ? "A tie occurs in " + fmtProb(forecast.tie_prob) + " of simulations" : null;
  const orderSplits = !matchday && !noResult && !waiting ? forecast?.order_splits : undefined;

  return (
    <Card pad={false} className="overflow-hidden">
      <div className="grid h-1 grid-cols-2" aria-hidden="true">
        {colors.map((color, i) => <span key={i} style={{ backgroundColor: color }} />)}
      </div>
      <div className="p-3.5 sm:p-5">
        <div className="flex flex-wrap items-start justify-between gap-2.5">
          <div className="min-w-0 flex-1 basis-56">
            <div className="mb-2 flex flex-wrap gap-1.5">
              {labels.map((label, i) => <span key={i} title={names[i]} style={{ borderLeftColor: colors[i] }}
                className="rounded border border-hair border-l-[3px] bg-chalk px-2 py-0.5 text-xs font-bold">{label}</span>)}
            </div>
            <h2 className="editorial-heading tnum break-words text-[clamp(1.4rem,3vw,2.35rem)] leading-tight text-ink">{headline}</h2>
            {context && <p className="mt-1 text-xs text-muted">
              {(matchday || noResult) && <>Match #{(matchday ?? noResult)?.match_number} · </>}
              {context.venue_canonical && <>{shortVenue(context.venue_canonical)} · </>}{ERA[context.era]}
              {matchday && matchday.seed !== matchday.match_number && <> · Seed {matchday.seed}</>}
              {matchday && winner === "tie" && <> · {resultScores.join(" / ")}</>}
            </p>}
            {star && <p className="mt-2 flex flex-wrap items-center gap-x-1.5 gap-y-1 text-xs text-ink-soft">
              <strong>★ {star.display_name || star.full_name}</strong> <RatingChip rating={star.rating} /> <span>({star.summary_line})</span>
            </p>}
            {contextLine && <p className="mt-1 text-xs font-semibold text-ink-soft">{contextLine}</p>}
            {noResult && <p className="mt-2 text-sm text-muted">This fixture was washed out.</p>}
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            {headerExtra}
            {onPlayAnother && <button type="button" onClick={onPlayAnother} className="cc-action"><Play size={13} /> Play another</button>}
            {headline && !waiting && !noResult && <ShareCardButton title={headline}
              eyebrow={matchday ? "Matchday" : "Match forecast"} verdict={(context?.venue_canonical ?? "") + " · " + (context ? ERA[context.era] : "")}
              heroLabel={star?.display_name || star?.full_name || (favorite ? labels[favIndex] + " win probability" : "Tie probability")}
              heroStat={star ? fmtNum(star.rating) : favorite && forecast ? fmtProb(forecast[favorite].win_prob) : fmtProb(forecast?.tie_prob)}
              subStats={labels.map((label, i) => ({ label, value: resultScores[i] ?? fmtProb(forecast?.[SIDES[i]].win_prob) }))}
              filename={"creasecheck-match-" + context?.seed + (matchday ? "" : "-forecast")} />}
          </div>
        </div>
        {!matchday && !noResult && !waiting && forecast && (
          <div className="mt-4 space-y-2">
            <WinBar forecast={forecast} matchup={matchup} />
            {orderSplits && <p className="text-xs leading-relaxed text-muted">
              When batting first, {labels[0]} win {fmtProb(orderSplits.team1_bat_first_win_prob)} ({fmtInt(orderSplits.n_team1_bat_first)} sims)
              {" and "}{labels[1]} win {fmtProb(orderSplits.team2_bat_first_win_prob)} ({fmtInt(orderSplits.n_team2_bat_first)} sims).
            </p>}
          </div>
        )}
      </div>
    </Card>
  );
}

function WinBar({ forecast, matchup }: { forecast: SimulateMatchResponse; matchup: Matchup }) {
  const [a, b] = matchup.labels;
  const parts = [
    { label: a, value: forecast.team1.win_prob, color: matchup.colors[0] },
    { label: "Tie", value: forecast.tie_prob, color: C.baseline },
    { label: b, value: forecast.team2.win_prob, color: matchup.colors[1] },
  ];
  return (
    <div className="space-y-1.5">
      <div className="flex h-2 overflow-hidden rounded-full bg-chalk" aria-hidden="true">
        {parts.map(({ label, color, value }) => <span key={label} style={{ width: value * 100 + "%", backgroundColor: color }} />)}
      </div>
      <div className="grid grid-cols-[1fr_auto_1fr] gap-1.5 text-xs">
        {parts.map(({ label, value }, i) => (
          <span key={label} className={cx("text-ink-soft", i === 2 && "text-right")}>{label} <strong className="num text-ink">{fmtProb(value)}</strong></span>
        ))}
      </div>
    </div>
  );
}

function turningPointLink(match: SimulateMatchdayResponse, point: MatchdayTurningPoint, squads?: MatchHubProps["squads"]) {
  const batting = point.batting_team;
  const bowling = batting === "team1" ? "team2" : "team1";
  const target = point.innings === 2 ? match.scorecards[match.batting_first_team].total_runs + 1 : undefined;
  const completed = point.over >= 20 || point.wickets_after >= 10 || target !== undefined && point.score_after >= target;
  const over = completed ? point.over - 1 : point.over;
  const wickets = completed ? point.wickets_after - point.wickets : point.wickets_after;
  const at = (n: number) => match.overs.find(row => row.innings === point.innings && row.over === n);
  const dismissed = new Set(match.overs.filter(row => row.innings === point.innings && row.over <= over)
    .flatMap(row => row.balls.map(ball => ball.dismissed_player_id)));
  const pick = (player: { player_id: string; full_name: string; display_name?: string }) =>
    ({ id: player.player_id, label: player.display_name || player.full_name });
  const available = match.scorecards[batting].batting.filter(player => !dismissed.has(player.player_id)).map(pick);
  const next = at(over + 1)?.balls[0];
  const striker = available.find(player => player.id === next?.batter_id) ?? available[0];
  const others = available.filter(player => player.id !== striker?.id);
  const partner = others.find(player => player.id === next?.partner_id) ?? others[0];
  const dugout = others.filter(player => player.id !== partner?.id);
  const plan = match.resolved_plan_ids[bowling];
  const attack = match.scorecards[bowling].bowling.map(player => ({
    ...pick(player), oversLeft: Math.max(0, 4 - plan.slice(0, over).filter(id => id === player.player_id).length),
  }));
  return href("war-room", [], {
    batting_team: squads?.[batting].team ?? match[`${batting}_name`],
    bowling_team: squads?.[bowling].team ?? match[`${bowling}_name`],
    batting_season: squads?.[batting].year, bowling_season: squads?.[bowling].year,
    venue: match.venue_canonical, era: match.era, innings: point.innings, over, wickets,
    runs: completed ? point.score_after - point.runs : point.score_after, target, simulated: 1,
    captain: JSON.stringify({ striker, partner, dugout, attack, last: plan[over - 1], next: plan[over] }),
  });
}

function MatchOverview({ match, matchup, jumpTo, squads }: {
  match: SimulateMatchdayResponse; matchup: Matchup; jumpTo: (innings: number, over: number) => void;
  squads?: MatchHubProps["squads"];
}) {
  const potm = match.player_of_the_match;
  const scale = Math.max(0.01, ...match.momentum.map(point => Math.abs(point.team1_wp_swing)));
  const batting = match.scorecards[potm.team].batting.find((row) => row.player_id === potm.player_id && row.did_bat);
  const bowling = match.scorecards[potm.team].bowling.find((row) => row.player_id === potm.player_id && row.deliveries_bowled > 0);
  return (
    <div className="space-y-3">
      <Card>
        <h3 className="font-bold text-ink">Match momentum</h3>
        <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted">
          <span><strong className="text-ink">{matchup.labels[0]}</strong> gains above</span>
          <span><strong className="text-ink">{matchup.labels[1]}</strong> gains below</span>
          <span><span className="text-crimson" aria-hidden="true">●</span> Wicket</span>
        </div>
        <div className="relative mt-2 flex h-24 gap-2 rounded-lg border border-hair bg-gradient-to-b from-turf-soft/60 via-white to-grid/70 px-1.5 sm:h-32 sm:gap-4">
          {[1, 2].map((innings) => (
            <div key={innings} aria-label={"Innings " + innings} className="relative grid min-w-0 flex-1 auto-cols-fr grid-flow-col gap-px sm:gap-0.5">
              <div className="absolute inset-x-0 top-1/2 border-t border-hair" aria-hidden="true" />
              {match.momentum.filter((point) => point.innings === innings).map((point) => {
                const swing = point.team1_wp_swing;
                const label = "Innings " + innings + ", over " + point.over + " · " + matchup.labels[0] + " " + fmtSigned(swing * 100, 1, " pp") +
                  " · " + point.wickets + " wickets";
                return (
                  <button key={point.over} type="button" title={label} aria-label={label} onClick={() => jumpTo(innings, point.over)}
                    className="relative min-w-0 rounded-sm hover:bg-chalk focus-visible:z-10 focus-visible:outline-2 focus-visible:outline-ink">
                    <span aria-hidden="true" className={cx("absolute inset-x-0 rounded-xs", swing >= 0 ? "bottom-1/2" : "top-1/2")}
                      style={{ height: Math.abs(swing) / scale * 46 + "%", backgroundColor: matchup.colors[swing >= 0 ? 0 : 1] }} />
                    {point.wickets > 0 && <span aria-hidden="true" className="absolute left-1/2 top-1/2 h-1.5 w-1.5 -translate-1/2 rounded-full bg-crimson ring-1 ring-white" />}
                  </button>
                );
              })}
            </div>
          ))}
        </div>
        <div className="mt-1 grid grid-cols-2 text-xs text-muted">
          <span>Innings 1 · {matchup.labels[SIDES.indexOf(match.batting_first_team)]}</span>
          <span className="text-right">Innings 2 · {matchup.labels[1 - SIDES.indexOf(match.batting_first_team)]}</span>
        </div>
        <h4 className="mb-2 mt-4 text-sm font-bold">Turning points</h4>
        <div className="grid gap-2 sm:grid-cols-3">
          {match.turning_points.slice(0, 3).map((point, i) => (
            <div key={point.innings + "-" + point.over} className="min-w-0 rounded-lg border border-hair bg-chalk/70 p-2.5">
              <button type="button" onClick={() => jumpTo(point.innings, point.over)} className="w-full text-left hover:underline">
              <span className="num flex items-start justify-between gap-1 text-[11px] font-semibold text-muted">
                #{i + 1} · Inn {point.innings} Over {point.over} · {fmtSigned(Math.abs(point.team1_wp_swing) * 100, 1, " pp")}
                <ArrowUpRight size={13} className="shrink-0" />
              </span>
              <strong className="mt-1 block text-sm text-ink">{point.headline}</strong>
              <span className="mt-0.5 block text-xs text-muted">{point.bowler_name} · {point.note}</span>
              </button>
              <a href={turningPointLink(match, point, squads)} className="mt-2 block text-xs font-bold text-turf-strong hover:underline">Take over in War Room →</a>
            </div>
          ))}
        </div>
      </Card>
      <Card className="border-up/25">
        <h3 className="text-xs font-semibold text-muted">Player of the match</h3>
        <div className="mt-1 flex flex-wrap items-center gap-2"><strong className="text-lg text-ink">{potm.display_name || potm.full_name}</strong><RatingChip rating={potm.rating} star /></div>
        <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-sm text-ink-soft">
          {batting && <span><strong className="num">{batting.runs}{!batting.out && "*"} ({batting.balls})</strong> · {batting.fours} fours, {batting.sixes} sixes · SR {fmtNum(batting.sr)}</span>}
          {bowling && <span><strong className="num">{bowling.wickets}/{bowling.runs}</strong> off {bowling.overs_str} · Econ {fmtNum(bowling.econ, 2)} · {bowling.dots} dots</span>}
          <span className="num font-semibold">{fmtSigned(potm.wpa, 2)} WPA</span>
        </div>
        {potm.tied_with.length > 0 && <p className="mt-2 text-xs text-muted">Tied with {potm.tied_with.map((player) => player.display_name || player.full_name).join(", ")}.</p>}
      </Card>
    </div>
  );
}

function ForecastOverview({ forecast, matchup }: { forecast: SimulateMatchResponse; matchup: Matchup }) {
  const margins: { key: CloseFinishMetric; label: string }[] = [
    { key: "narrow_defense_pct", label: "Narrow defense" }, { key: "narrow_chase_pct", label: "Narrow chase" },
    { key: "blowout_pct", label: "Blowout" }, { key: "tie_pct", label: "Tie" },
  ];
  const players = (forecast.player_win_impact ?? []).filter(player => player.win_correlation !== 0)
    .sort((a, b) => Math.abs(b.win_correlation) - Math.abs(a.win_correlation)).slice(0, 8);
  const max = Math.max(0.01, ...players.map((player) => Math.abs(player.win_correlation)));
  return (
    <div className="space-y-3">
      <Card className="space-y-3">
        <h3 className="font-bold">Finish margins</h3>
        <div className="grid grid-cols-2 gap-2 border-t border-hair pt-3 sm:grid-cols-4">
          {margins.map(({ key, label }) => (
            <div key={key} className="min-w-0 rounded-lg bg-chalk p-2">
              <div className="text-xs font-semibold text-ink-soft">{label}</div>
              <strong className="num text-lg">{fmtPct(forecast.close_finishes[key])}</strong>
              <p className="mt-0.5 text-[11px] leading-snug text-muted">{forecast.close_finishes.definitions[key]}</p>
            </div>
          ))}
        </div>
      </Card>
      <Card>
        <h3 className="font-bold">Who stood out in wins and losses</h3>
        <p className="mt-0.5 text-xs text-muted">Players whose runs or wickets tracked most closely with their team's simulated results.</p>
        {players.length ? <div className="mt-3 grid gap-3 sm:grid-cols-2">
          {([["More output in wins", true], ["More output in losses", false]] as const).map(([title, wins]) => {
            const group = players.filter(player => (player.win_correlation > 0) === wins);
            if (!group.length) return null;
            return <section key={title} className="space-y-1.5">
              <h4 className="text-xs font-bold text-ink-soft">{title}</h4>
              <ul className="space-y-1.5">{group.map(player => {
                const i = SIDES.indexOf(player.team);
                return <li key={`${player.player_id}-${player.team}-${player.role}`} className="grid min-w-0 grid-cols-[minmax(0,2fr)_minmax(0,1fr)] items-center gap-2 text-xs">
                  <span><strong>{player.display_name || player.full_name}</strong> <span className="text-muted">· {matchup.labels[i]} · {player.role === "batting" ? "runs" : "wickets"}</span></span>
                  <span aria-hidden="true" className="h-1.5 rounded-full bg-chalk"><span className="block h-full rounded-full" style={{
                    width: Math.abs(player.win_correlation) / max * 100 + "%", backgroundColor: matchup.colors[i],
                  }} /></span>
                </li>;
              })}</ul>
            </section>;
          })}
        </div> : <p className="mt-2 text-sm text-muted">Player output was similar across simulated results.</p>}
      </Card>
      <Card className="flex flex-wrap items-center gap-x-4 gap-y-1.5">
        <h3 className="text-sm font-bold">Phase edge</h3>
        {PHASES.map(({ key, name }) => {
          const phase = forecast.phase_stats[key];
          const edge = phase.team1.avg_runs - phase.team2.avg_runs;
          return <span key={key} className="text-xs text-muted">{name} <strong className="num text-ink">
            {edge === 0 ? "Even" : matchup.labels[edge > 0 ? 0 : 1] + " +" + fmtNum(Math.abs(edge))}</strong></span>;
        })}
        <span className="text-xs text-muted">Average runs per phase</span>
      </Card>
    </div>
  );
}

function MatchStats({ data, matchup, projected }: {
  data: SimulateMatchdayResponse | SimulateMatchResponse; matchup: Matchup; projected: boolean;
}) {
  const stat = data.team_stats;
  const metrics = [
    { group: "Scoring", rows: [
      { label: "Score", a: stat.team1.avg_score, b: stat.team2.avg_score },
      { label: "Run rate", a: stat.team1.avg_run_rate, b: stat.team2.avg_run_rate, decimals: 2 },
      { label: "Fours", a: stat.team1.avg_fours, b: stat.team2.avg_fours },
      { label: "Sixes", a: stat.team1.avg_sixes, b: stat.team2.avg_sixes },
    ] },
    { group: "Control", rows: [
      { label: "Dot ball %", a: stat.team1.dot_pct, b: stat.team2.dot_pct, decimals: 1, percent: true, lower: true },
      { label: "Wickets lost", a: stat.team1.avg_wickets, b: stat.team2.avg_wickets, lower: true },
      { label: "Extras", a: stat.team1.avg_extras, b: stat.team2.avg_extras },
    ] },
    { group: "Phases", rows: PHASES.map(({ key, name }) => ({
      label: name + " RPO", a: data.phase_stats[key].team1.rpo, b: data.phase_stats[key].team2.rpo, decimals: 2,
    })) },
  ];
  const targetLimited = SIDES.flatMap((side, i) => stat[side].target_limited ? [matchup.labels[i]] : []);
  return (
    <div className="space-y-3">
      <Card>
        <h3 className="mb-2 font-bold">Phase dominance</h3>
        <div className="grid grid-cols-3 gap-1.5 sm:gap-2">
          {PHASES.map(({ key, name }) => {
            const p = data.phase_stats[key];
            return (
              <div key={key} className="min-w-0 rounded-md border border-hair p-1.5 sm:p-3">
                <h4 className="text-xs font-bold sm:text-sm">{name}</h4>
                {SIDES.map((side, i) => (
                  <div key={side} className="mt-1 text-[10px] leading-snug sm:text-xs">
                    <strong className="block border-l-[3px] pl-1" style={{ borderColor: matchup.colors[i] }}>{matchup.labels[i]}</strong>
                    <span className="num text-ink-soft">{fmtNum(p[side].avg_runs, projected ? 1 : 0)} runs · {fmtNum(p[side].rpo, 2)} RPO</span>
                  </div>
                ))}
                {projected && <p className="num mt-1.5 border-t border-hair pt-1 text-[10px] text-muted sm:text-xs">
                  {p.eligible_sims ? <>{fmtPct(p.team1_outscored_pct, 0)} / {fmtPct(p.team2_outscored_pct, 0)} outscored · {fmtInt(p.eligible_sims)} sims</>
                    : "No shared completed phases"}
                </p>}
              </div>
            );
          })}
        </div>
        {projected && <p className="mt-2 text-xs text-muted">Outscored percentages compare only simulations where both teams completed the phase.</p>}
      </Card>
      <Card>
        <div className="flex justify-between gap-2 text-xs font-bold">
          {matchup.labels.map((label, i) => <span key={i} className="border-l-[3px] pl-1.5" style={{ borderColor: matchup.colors[i] }}>{label}</span>)}
        </div>
        {metrics.map(({ group, rows }) => (
          <div key={group} className="mt-2.5 border-t border-hair pt-2">
            <h4 className="text-xs font-semibold text-muted">{group}</h4>
            {rows.map((row) => <SplitRow key={row.label} {...row} colors={matchup.colors} decimals={row.decimals ?? (projected ? 1 : 0)} />)}
          </div>
        ))}
        {projected && targetLimited.length > 0 && <p className="mt-2 text-xs text-muted">{targetLimited.join(" and ")} chase scores are target-limited. Scoring stops when the target is reached.</p>}
      </Card>
    </div>
  );
}

function SplitRow({ label, a, b, colors, decimals, percent, lower }: {
  label: string; a: number | null; b: number | null; colors: [string, string]; decimals: number; percent?: boolean; lower?: boolean;
}) {
  const max = Math.max(a ?? 0, b ?? 0, 1);
  const leader = a != null && b != null && a !== b ? (lower ? a < b : a > b) ? 0 : 1 : -1;
  const format = percent ? fmtPct : fmtNum;
  return (
    <div className="grid h-9 grid-cols-[3rem_minmax(0,1fr)_3rem] items-center gap-2 text-xs sm:grid-cols-[4rem_minmax(0,1fr)_4rem] sm:gap-4">
      <span className={cx("num text-right text-ink-soft", leader === 0 && "font-bold text-ink")}>{format(a, decimals)}</span>
      <div>
        <div className="text-center text-[11px] text-ink-soft">{label}</div>
        <div className="mt-0.5 grid grid-cols-2 gap-px" aria-hidden="true">
          {[a, b].map((v, i) => <div key={i} className={cx("h-1.5 bg-chalk", i === 0 && "flex justify-end")}>
            <div className="h-full rounded-sm" style={{ width: (v ?? 0) / max * 100 + "%", backgroundColor: colors[i], opacity: leader === -1 || leader === i ? 1 : 0.35 }} />
          </div>)}
        </div>
      </div>
      <span className={cx("num text-ink-soft", leader === 1 && "font-bold text-ink")}>{format(b, decimals)}</span>
    </div>
  );
}



function ScorecardTable({ title, columns, rows }: {
  title: string; columns: string[]; rows: { key: string; cells: ReactNode[] }[];
}) {
  return (
    <Card pad={false} className="p-2.5 sm:p-3">
      <h3 className="mb-2 text-sm font-bold">{title}</h3>
      {rows.length > 0 ? <table aria-label={title} className="w-full border-collapse text-[10px] leading-snug sm:text-xs">
        <thead>
          <tr className="border-b border-hair bg-chalk">
            {columns.map((column, i) => <th scope="col" key={column}
              className={cx("px-0.5 py-1.5 font-semibold text-muted sm:px-2", i === 0 ? "w-[29%] text-left" : "text-right")}>{column}</th>)}
          </tr>
        </thead>
        <tbody className="divide-y divide-hair">
          {rows.map(({ key, cells }) => <tr key={key}>
            {cells.map((cell, i) => i === 0
              ? <th scope="row" key={i} className="break-words px-0.5 py-1.5 text-left font-semibold text-ink sm:px-2">{cell}</th>
              : <td key={i} className="num px-0.5 py-1.5 text-right text-ink-soft sm:px-2">{cell}</td>)}
          </tr>)}
        </tbody>
      </table> : <p className="pb-2 text-xs text-muted">No players recorded.</p>}
    </Card>
  );
}

function ActualScorecards({ match, side }: { match: SimulateMatchdayResponse; side: SimulationSide }) {
  const scorecard = match.scorecards[side];
  const star = match.player_of_the_match;
  const rating = (row: { player_id: string; rating: number | null }) =>
    <RatingChip rating={row.rating} star={row.player_id === star.player_id && side === star.team} />;
  return (
    <div className="space-y-3">
      <ScorecardTable title="Batting scorecard" columns={["Batter", "R (B)", "4s/6s", "SR", "WPA", "Rating"]}
        rows={scorecard.batting.map((row) => ({ key: row.player_id, cells: [
          <>{row.display_name || row.full_name}<span className="block font-normal text-muted">{row.did_bat ? row.dismissal_text : "Did not bat"}</span></>,
          row.did_bat ? <span className="whitespace-nowrap">{row.runs}{!row.out && "*"} ({row.balls})</span> : "–",
          row.did_bat ? row.fours + "/" + row.sixes : "–", fmtNum(row.sr), fmtSigned(row.batting_wpa, 2), rating(row),
        ] }))} />
      <p className="num px-1 text-xs text-muted">Total <strong className="text-ink">{cricketScore(scorecard.total_runs, scorecard.wickets)} ({scorecard.overs_str})</strong> · {scorecard.extras} extras</p>
      <ScorecardTable title="Bowling scorecard" columns={["Bowler", "O–M–R–W", "Econ", "Dots", "WPA", "Rating"]}
        rows={scorecard.bowling.map((row) => ({ key: row.player_id, cells: [
          row.display_name || row.full_name, <span className="whitespace-nowrap">{row.overs_str}–{row.maidens}–{row.runs}–{row.wickets}</span>,
          fmtNum(row.econ, 2), row.dots, fmtSigned(row.bowling_wpa, 2), rating(row),
        ] }))} />
    </div>
  );
}

function ExpectedScorecards({ forecast, side }: { forecast: SimulateMatchResponse; side: SimulationSide }) {
  const team = forecast[side];
  return (
    <div className="space-y-3">
      <ScorecardTable title="Expected batting" columns={["Batter", "Avg R (B)", "SR", "Bdry %", "30+ / 50+", "Out %"]}
        rows={team.batting_projections.map((row) => ({ key: row.player_id, cells: [
          row.display_name || row.full_name, <span className="whitespace-nowrap">{fmtNum(row.avg_runs)} ({fmtNum(row.avg_balls)})</span>,
          fmtNum(row.projected_sr), fmtPct(row.boundary_pct, 0), fmtProb(row.prob_30_plus, 0) + " / " + fmtProb(row.prob_50_plus, 0),
          fmtProb(row.dismissal_prob, 0),
        ] }))} />
      <ScorecardTable title="Expected bowling" columns={["Bowler", "Overs", "Avg W", "Econ", "Dot %", "2+ / 3+ W"]}
        rows={team.bowling_projections.map((row) => ({ key: row.player_id, cells: [
          row.display_name || row.full_name, fmtNum(row.overs, 2), fmtNum(row.avg_wickets, 2), fmtNum(row.projected_econ, 2), fmtPct(row.dot_pct, 0),
          fmtProb(row.p_2plus_wickets, 0) + " / " + fmtProb(row.p_3plus_wickets, 0),
        ] }))} />
    </div>
  );
}

const overKey = ({ innings, over }: { innings: number; over: number }) => innings + "-" + over;
const chipColors: Partial<Record<MatchdayBall["outcome_chip"], string>> = {
  "4": "bg-turf-soft text-turf-strong", "6": "bg-turf text-white", W: "bg-crimson-soft text-crimson",
  Wd: "bg-amber-soft text-amber", Nb: "bg-amber-soft text-amber",
};

function Replay({ match, matchup, jump }: {
  match: SimulateMatchdayResponse; matchup: Matchup; jump: { innings: number; over: number } | null;
}) {
  const { overs } = match;
  const [visible, setVisible] = useState(() => window.matchMedia("(prefers-reduced-motion: reduce)").matches ? overs.length : 1);
  const [playing, setPlaying] = useState(false);
  const [fast, setFast] = useState(false);
  const [highlighted, setHighlighted] = useState<string | null>(null);
  const overElements = useRef(new Map<string, HTMLElement>());
  const firstHeader = useRef<HTMLDivElement>(null);
  const [seek, setSeek] = useState<{ key: string } | null>(null);
  const atEnd = visible >= overs.length;

  useEffect(() => {
    if (!jump) return;
    const key = overKey(jump);
    const target = overs.findIndex((over) => overKey(over) === key);
    if (target < 0) return;
    setPlaying(false);
    setVisible((count) => Math.max(count, target + 1));
    setHighlighted(key);
    setSeek({ key });
  }, [jump, overs]);

  useEffect(() => {
    if (!seek) return;
    const element = overElements.current.get(seek.key);
    element?.focus({ preventScroll: true });
    element?.scrollIntoView({ block: "start", inline: "nearest" });
  }, [seek]);

  useEffect(() => {
    if (!playing || atEnd) return;
    const timer = window.setTimeout(() => {
      setVisible(visible + 1);
      if (visible + 1 >= overs.length) setPlaying(false);
    }, fast ? 350 : 1100);
    return () => window.clearTimeout(timer);
  }, [playing, atEnd, fast, visible, overs.length]);

  const last = overs[visible - 1];
  const show = (innings: number) => {
    const index = overs.findIndex((over) => over.innings === innings);
    if (index < 0) return;
    const key = overKey(overs[index]);
    setPlaying(false);
    setVisible((count) => Math.max(count, index + 1));
    setHighlighted(key);
    setSeek({ key });
  };
  const playOrPause = () => {
    if (atEnd) {
      setVisible(1);
      setHighlighted(null);
    }
    setPlaying(!playing);
  };
  const skip = () => {
    setPlaying(false);
    setVisible(overs.length);
    setHighlighted(null);
  };

  return (
    <div className="space-y-2">
      <div ref={firstHeader} className="sticky top-0 z-10 space-y-1.5 rounded-lg border border-hair bg-paper px-2.5 py-2 shadow-sm sm:px-3">
        <p className="num text-xs font-bold text-ink sm:text-sm">
          {atEnd
            ? matchup.labels[0] + " " + formatInningsScore(match.result.team1_score_str) + " · " + matchup.labels[1] + " " + formatInningsScore(match.result.team2_score_str)
            : last && replayScore(last, overs.slice(0, visible), match, matchup)}
        </p>
        <div className="flex flex-wrap items-center gap-1">
          <button type="button" className="cc-action" onClick={playOrPause}>
            {playing ? <Pause size={13} /> : <Play size={13} />}{playing ? "Pause" : atEnd ? "Replay" : "Play"}
          </button>
          <button type="button" className="cc-action" aria-pressed={fast} aria-label="Fast playback" onClick={() => setFast(!fast)}>{fast ? "Fast" : "1×"}</button>
          <button type="button" className="cc-action" onClick={skip} disabled={atEnd}><SkipForward size={13} /> Skip to Result</button>
          {[1, 2].map((innings) => (
            <button key={innings} type="button" className="rounded-full border border-hair px-2 py-1 text-xs font-semibold hover:border-ink"
              onClick={() => show(innings)}>Innings {innings}</button>
          ))}
        </div>
      </div>
      {overs.slice(0, visible).map((over) => {
        const key = overKey(over);
        return (
          <article key={key} tabIndex={-1} aria-label={"Innings " + over.innings + ", over " + over.over}
            ref={(element) => { if (element) overElements.current.set(key, element); else overElements.current.delete(key); }}
            style={{ scrollMarginTop: (firstHeader.current?.offsetHeight ?? 110) + 8 }}
            className={cx("rounded-lg border bg-paper p-2.5 outline-offset-2 sm:p-3", key === highlighted ? "border-ink ring-1 ring-ink" : "border-hair")}>
            <h3 className="text-sm font-bold">
              Over <span className="num">{over.over}</span> · {over.bowler_name} <span className="num font-normal text-ink-soft">
                · {over.runs} runs{over.wickets > 0 && " · " + over.wickets + " W"} · {matchup.labels[SIDES.indexOf(over.batting_team)]} {formatInningsScore(over.score_str)}
              </span>
            </h3>
            <div className="my-1.5 flex flex-wrap gap-1" aria-hidden="true">
              {over.balls.map((ball, i) => <BallChip key={i} ball={ball} />)}
            </div>
            <ol className="space-y-1 text-xs text-ink-soft">
              {over.balls.map((ball, i) => {
                const prefix = ball.ball_label + " ";
                const commentary = ball.commentary.startsWith(prefix) ? ball.commentary.slice(prefix.length) : ball.commentary;
                return <li key={i} className="grid grid-cols-[2.1rem_minmax(0,1fr)] items-baseline gap-2">
                  <span className="num text-muted">{ball.ball_label}</span><span>{commentary}</span>
                </li>;
              })}
            </ol>
          </article>
        );
      })}
    </div>
  );
}

function replayScore(last: MatchdayOver, log: MatchdayOver[], match: SimulateMatchdayResponse, matchup: Matchup) {
  const balls = log.filter((over) => over.innings === last.innings).reduce((total, over) => total + over.balls.filter((ball) => ball.legal).length, 0);
  const played = matchup.labels[SIDES.indexOf(last.batting_team)] + " " + formatInningsScore(last.score_str) + " (" + Math.floor(balls / 6) + "." + balls % 6 + ")";
  if (last.innings === 1) return played;
  const remaining = match.scorecards[match.batting_first_team].total_runs + 1 - Number(last.score_str.split("/")[0]);
  return played + " · Need " + remaining + " off " + (120 - balls);
}

function BallChip({ ball }: { ball: MatchdayBall }) {
  return <span className={cx("num inline-flex h-6 min-w-6 items-center justify-center rounded px-1 text-[11px] font-bold",
    chipColors[ball.outcome_chip] ?? "bg-chalk text-ink-soft")}>{ball.outcome_chip}</span>;
}

function scoreFan(point: OverProgressionPoint, side: SimulationSide) {
  const low = point[side === "team1" ? "team1_p25" : "team2_p25"];
  const high = point[side === "team1" ? "team1_p75" : "team2_p75"];
  const p10 = point[side === "team1" ? "team1_p10" : "team2_p10"];
  const p90 = point[side === "team1" ? "team1_p90" : "team2_p90"];
  const median = point[side === "team1" ? "team1_p50" : "team2_p50"];
  return {
    outer: p10 != null && p90 != null ? [p10, p90] : undefined,
    inner: [low, high],
    center: median ?? point[side === "team1" ? "team1_avg_runs" : "team2_avg_runs"],
    active: point[side === "team1" ? "team1_active_frac" : "team2_active_frac"],
    hasMedian: median != null,
  };
}

function ScoreRange({ forecast, matchup }: { forecast: SimulateMatchResponse; matchup: Matchup }) {
  const items = matchup.labels.map((label, i) => ({ label, color: matchup.colors[i] }));
  const progression = forecast.over_progression.map((point) => ({ over: point.over, team1: scoreFan(point, "team1"), team2: scoreFan(point, "team2") }));
  const hasFallback = progression.some((point) => SIDES.some((side) => !point[side].outer || !point[side].hasMedian));
  const range = (values: number[]) => values.map((value) => fmtNum(value, 0)).join("–");

  if (!forecast.score_histogram.length && !progression.length) return <EmptyState title="No score distributions available" />;
  return (
    <div className="grid min-w-0 gap-3 lg:grid-cols-2">
      <Card>
        <h3 className="font-bold">Projected score distribution</h3>
        <p className="mb-2 text-xs text-muted">Share of simulations in each innings total range.</p>
        <ChartLegend items={items} />
        <ResponsiveContainer width="100%" height={225} minWidth={0}>
          <BarChart data={forecast.score_histogram} margin={{ top: 8, right: 4, bottom: 2, left: 0 }}>
            <CartesianGrid vertical={false} stroke={C.grid} />
            <XAxis dataKey="bin_start" {...axisProps} />
            <YAxis {...axisProps} width={38} tickFormatter={(value) => value + "%"} />
            <Tooltip {...tooltipProps} content={({ active, payload }) => {
              const bin = payload?.[0]?.payload as SimulateMatchResponse["score_histogram"][number] | undefined;
              if (!active || !bin) return null;
              return <div className="rounded border border-hair bg-white p-2 text-xs">
                <strong>{bin.bin_label} runs</strong>
                <div>{matchup.labels[0]} <span className="num">{fmtPct(bin.team1_pct)}</span></div>
                <div>{matchup.labels[1]} <span className="num">{fmtPct(bin.team2_pct)}</span></div>
              </div>;
            }} />
            {SIDES.map((side, i) => <Bar key={side} dataKey={side + "_pct"} name={matchup.labels[i]} fill={matchup.colors[i]} isAnimationActive={false} />)}
          </BarChart>
        </ResponsiveContainer>
      </Card>
      <Card>
        <h3 className="font-bold">Over-by-over score fan</h3>
        <p className="mb-2 text-xs text-muted">{hasFallback ? "Older projections show P25–P75 and the mean where wider percentiles are unavailable."
          : "P10–P90 is the lighter band, P25–P75 the darker band, and P50 the median line."}</p>
        <ChartLegend items={items} />
        <ResponsiveContainer width="100%" height={225} minWidth={0}>
          <ComposedChart data={progression} margin={{ top: 8, right: 8, bottom: 2, left: 0 }}>
            <CartesianGrid vertical={false} stroke={C.grid} />
            <XAxis dataKey="over" {...axisProps} ticks={[1, 5, 10, 15, 20]} />
            <YAxis {...axisProps} width={38} />
            <Tooltip {...tooltipProps} content={({ active, payload }) => {
              const point = payload?.[0]?.payload as (typeof progression)[number] | undefined;
              if (!active || !point) return null;
              return <div className="rounded border border-hair bg-white p-2 text-xs">
                <strong>Over {point.over}</strong>
                {SIDES.map((side, i) => {
                  const fan = point[side];
                  return <div key={side} className="mt-1 border-t border-hair pt-1">
                    <strong>{matchup.labels[i]}</strong>
                    <div className="num">{fan.hasMedian ? "P50" : "Mean"} {fmtNum(fan.center, 0)} · P25–P75 {range(fan.inner)}</div>
                    {fan.outer && <div className="num">P10–P90 {range(fan.outer)}</div>}
                    {fan.active !== undefined && <div className="num text-muted">{fmtProb(1 - fan.active, 0)} finished before this over</div>}
                  </div>;
                })}
              </div>;
            }} />
            {SIDES.map((side, i) => <Area key={side + "-outer"} dataKey={side + ".outer"} fill={matchup.colors[i]} fillOpacity={0.13} stroke="none" isAnimationActive={false} />)}
            {SIDES.map((side, i) => <Area key={side + "-inner"} dataKey={side + ".inner"} fill={matchup.colors[i]} fillOpacity={0.25} stroke="none" isAnimationActive={false} />)}
            {SIDES.map((side, i) => <Line key={side} dataKey={side + ".center"} stroke={matchup.colors[i]} strokeWidth={2.5} dot={false} isAnimationActive={false} />)}
          </ComposedChart>
        </ResponsiveContainer>
      </Card>
    </div>
  );
}
