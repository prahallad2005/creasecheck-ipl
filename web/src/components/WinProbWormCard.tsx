import { ArrowRight } from "lucide-react";
import { useId, useMemo, useRef, useState, type ReactNode, type Ref } from "react";
import { Area, CartesianGrid, ComposedChart, ReferenceDot, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis, usePlotArea, useXAxisScale, useYAxisScale } from "recharts";
import { api } from "../lib/api";
import { cricketScore, fmtCount, fmtNum, fmtPct, fmtSigned, isNum } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { href } from "../lib/router";
import type { MatchScorecard, WinCurve, WinCurvePoint } from "../types/api";
import { AsyncBlock, C, Card, EmptyState, Field, Select, Skeleton, axisProps, cx, tooltipProps } from "./ui";

export interface WinProbWormCardProps {
  matchId: string;
  scorecard?: MatchScorecard;
  compact?: boolean;
  showWarRoomLinks?: boolean;
  footer?: ReactNode;
}

type WormPoint = WinCurvePoint & { x: number; probability: number };
type TurningPoint = WormPoint & { swing: number; rank: number };
const INNINGS_2_START = 21;
const INNINGS_BREAK = 20.5;
const WICKET_MATCHUP = /^WICKET: (.+) \([^)]*, b (.+)\)$/;
const WICKET_BATTER = /^WICKET: (.+) \(/;

export function WinProbWormCard({ matchId, scorecard, compact = false, showWarRoomLinks = true, footer }: WinProbWormCardProps) {
  const curve = useAsync((signal) => api.winCurve(matchId, signal), "win-curve:" + matchId, !!matchId, 30 * 60_000);
  return (
    <Card className={footer ? "flex min-w-0 flex-col" : undefined}>
      {!matchId ? <EmptyState title="Choose a match to see its win probability" /> : (
        <AsyncBlock
          state={{ ...curve, data: curve.data?.match_id === matchId ? curve.data : null }}
          skeleton={<div className="space-y-3"><Skeleton className="h-6 w-2/3" /><Skeleton className={compact ? "h-[200px]" : "h-[300px]"} /></div>}
          isEmpty={(data) => !data.points.some((point) => isNum(point.team1_win_prob))}
          empty={<EmptyState title="No win-probability curve available for this match" />}
        >
          {(data) => <>
            <MatchStory key={data.match_id} curve={data} scorecard={scorecard} compact={compact} showWarRoomLinks={showWarRoomLinks} />
            {footer && <div className="mt-auto pt-3"><div className="border-t border-hair pt-3">{footer}</div></div>}
          </>}
        </AsyncBlock>
      )}
    </Card>
  );
}

function chartOver(over: number) {
  const whole = Math.floor(over);
  return whole + Math.round((over - whole) * 10) / 6;
}

function buildWorm(points: WinCurvePoint[], reverse: boolean) {
  const ordered = points
    .filter((point) => isNum(point.team1_win_prob))
    .sort((a, b) => a.innings - b.innings || a.over - b.over)
    .map((point): WormPoint => ({
      ...point,
      x: (point.innings === 2 ? INNINGS_2_START : 0) + chartOver(point.over),
      probability: (reverse ? 1 - point.team1_win_prob : point.team1_win_prob) * 100,
    }));

  const turns = ordered
    .flatMap((point, index) => {
      const previous = ordered[index - 1];
      // The innings change resets the model context and is not a delivery.
      if (!previous || point.innings !== previous.innings) return [];
      const swing = Math.round((point.probability - previous.probability) * 100) / 100;
      return swing === 0 ? [] : [{ ...point, swing }];
    })
    .sort((a, b) => Math.abs(b.swing) - Math.abs(a.swing))
    .slice(0, 3)
    .map((point, index): TurningPoint => ({ ...point, rank: index + 1 }));
  const first = ordered.filter((point) => point.innings === 1);
  const second = ordered.filter((point) => point.innings === 2);
  const bothInnings = first.length > 0 && second.length > 0;
  const data = bothInnings ? [...first, { x: INNINGS_BREAK, probability: null }, ...second] : ordered;
  const ballByBall = ordered.some((point) => !Number.isInteger(point.over));

  return { data, turns, bothInnings, ballByBall, hasFirstInnings: first.length > 0 };
}

function storyHeadline(curve: WinCurve, team: string, biggest?: TurningPoint) {
  if (curve.super_over) {
    return curve.super_over_summary?.replace(/\b(\d+) balls?$/, (_, count) => fmtCount(Number(count), "balls"))
      || (curve.winner ? "Level after regulation · " + curve.winner + " won the Super Over" : "Level after regulation · Super Over");
  }
  if (!biggest) return curve.winner ? `${curve.winner} won` : `${curve.team1} vs ${curve.team2}`;
  const possessive = team.endsWith("s") ? `${team}’` : `${team}’s`;
  const swing = biggest.swing;
  return `${possessive} win probability ${swing > 0 ? "rose" : "fell"} ${fmtNum(Math.abs(swing))} pp at over ${biggest.over}`;
}

function InningsAxisLabels() {
  const plot = usePlotArea();
  if (!plot) return null;
  return (
    <g fill={C.muted} fontSize={10} fontWeight={600} textAnchor="middle">
      <text x={plot.x + plot.width / 4} y={plot.y + plot.height + 31}>1st Inn</text>
      <text x={plot.x + 3 * plot.width / 4} y={plot.y + plot.height + 31}>2nd Inn</text>
    </g>
  );
}

function PlotBounds({ region }: { region: Ref<SVGRectElement> }) {
  const plot = usePlotArea();
  return plot && <rect ref={region} x={plot.x} y={plot.y} width={plot.width} height={plot.height}
    fill="none" pointerEvents="none" aria-hidden="true" />;
}

function TurningPointMarkers({ turns, compact, activeRank, onToggle }: {
  turns: TurningPoint[];
  compact: boolean;
  activeRank: number | null;
  onToggle: (rank: number) => void;
}) {
  const plot = usePlotArea();
  const xScale = useXAxisScale();
  const yScale = useYAxisScale();
  if (!plot || !xScale || !yScale) return null;

  const placed: { x: number; y: number; radius: number }[] = [];
  return turns.map(point => {
    const x = xScale(point.x);
    const y = yScale(point.probability);
    if (!isNum(x) || !isNum(y)) return null;
    const radius = compact ? (activeRank === point.rank ? 10 : 8) : (activeRank === point.rank ? 12 : 9);
    const blockers = placed.flatMap(mark => {
      const gap = radius + mark.radius + 3; // Two 1px stroke edges, plus 1px of clearance.
      const dx = Math.abs(x - mark.x);
      if (dx >= gap) return [];
      const dy = Math.sqrt(gap * gap - dx * dx);
      return [{ top: mark.y - dy, bottom: mark.y + dy }];
    });
    const candidates = [y, ...blockers.flatMap(({ top, bottom }) => [top, bottom])]
      .sort((a, b) => Math.abs(a - y) - Math.abs(b - y));
    const badgeY = candidates.find(candidate =>
      candidate >= plot.y && candidate <= plot.y + plot.height &&
      blockers.every(({ top, bottom }) => candidate <= top || candidate >= bottom),
    ) ?? y;
    placed.push({ x, y: badgeY, radius });

    const offset = badgeY - y;
    return <ReferenceDot key={point.rank} x={point.x} y={point.probability}
      shape={() => <g className="cursor-pointer" onClick={event => { event.stopPropagation(); onToggle(point.rank); }}>
        {offset !== 0 && <line x1={x} y1={y} x2={x} y2={badgeY} stroke={C.slate} strokeOpacity={0.55} />}
        <circle cx={x} cy={badgeY} r={radius} fill={point.swing > 0 ? C.turf : C.crimson} stroke="white" strokeWidth={2} />
        <text x={x} y={badgeY} dy="0.35em" textAnchor="middle" fill="white" fontSize={10} fontWeight={800}>{point.rank}</text>
      </g>}
    />;
  });
}

const replayOver = (over: number) => Math.max(1, Math.ceil(over));
const pickerKey = (innings: number, over: number) => `${innings}:${over}`;

function MatchStory({ curve, scorecard, compact, showWarRoomLinks }: { curve: WinCurve; scorecard?: MatchScorecard; compact: boolean; showWarRoomLinks: boolean }) {
  const fillId = useId();
  const chartId = useId();
  const [activeRank, setActiveRank] = useState<number | null>(null);
  const [selectedOver, setSelectedOver] = useState("");
  const plotRegion = useRef<SVGRectElement>(null);
  const reverse = curve.winner === curve.team2;
  const chartTeam = reverse ? curve.team2 : curve.team1;
  const { data, turns, bothInnings, ballByBall, hasFirstInnings } = useMemo(() => buildWorm(curve.points, reverse), [curve.points, reverse]);
  const visibleTurns = compact ? turns.slice(0, 2) : turns;
  const needsOverBowlers = visibleTurns.some((point) => !point.key_events.some((event) => WICKET_MATCHUP.test(event)));
  const fetched = useAsync((signal) => api.matchScorecard(curve.match_id, signal), `scorecard:${curve.match_id}`,
    !scorecard && (showWarRoomLinks || needsOverBowlers), 30 * 60_000);
  const card = scorecard ?? fetched.data;
  const inningsData = card?.match.match_id === curve.match_id ? card.innings : [];
  const choices = new Map<string, { innings: number; over: number; team: string; runs?: number; wickets?: number }>();
  for (const innings of inningsData) for (const over of innings.overs_summary) {
    choices.set(pickerKey(innings.innings_num, over.over), { innings: innings.innings_num, over: over.over,
      team: innings.batting_team, runs: over.runs_before, wickets: over.wickets_before });
  }
  for (const point of curve.points) {
    const over = replayOver(point.over);
    const key = pickerKey(point.innings, over);
    if (!choices.has(key)) choices.set(key, { innings: point.innings, over, team: point.team });
  }
  const selection = choices.get(selectedOver);
  const replayHref = (innings: number, over: number) => href("war-room", [], { match_id: curve.match_id, innings, over });
  const ticks = compact ? [0, 10, 20] : [0, 5, 10, 15, 20];
  const chaseTicks = ticks.map((tick) => tick + INNINGS_2_START);
  const chartTicks = bothInnings ? [...ticks, ...chaseTicks.filter((tick) => tick !== INNINGS_2_START)] : hasFirstInnings ? ticks : chaseTicks;
  const chartDomain = bothInnings ? [0, INNINGS_2_START + 20] : hasFirstInnings ? [0, 20] : [INNINGS_2_START, INNINGS_2_START + 20];
  const toggleRank = (rank: number) => {
    setActiveRank((current) => current === rank ? null : rank);
    const point = visibleTurns.find(turn => turn.rank === rank);
    if (point) setSelectedOver(pickerKey(point.innings, replayOver(point.over)));
  };

  return (
    <>
      <div className="eyebrow mb-1">Match Story</div>
      <h3 className={cx("editorial-heading max-w-[38ch] text-ink", compact ? "text-xl" : "text-[clamp(1.5rem,3vw,2.1rem)]")}>
        {storyHeadline(curve, chartTeam, turns[0])}
      </h3>
      <p className="mt-1 text-xs text-muted">{chartTeam} win probability · {ballByBall ? "Ball by ball" : "Over by over"}</p>
      {showWarRoomLinks && <p className="mt-1 text-xs text-muted">Click any over on the curve to take over in War Room</p>}
      <div id={chartId} className="mt-3">
        <ResponsiveContainer width="100%" height={compact ? 200 : 300}>
          <ComposedChart data={data} margin={{ top: 22, right: 16, bottom: 8, left: 0 }} aria-label={`${chartTeam} win probability by over`}
            className={showWarRoomLinks ? "cursor-pointer" : undefined} onClick={showWarRoomLinks ? (event, pointer) => {
              const plot = plotRegion.current?.getBoundingClientRect();
              const left = plot && plot.width > 0 ? (pointer.clientX - plot.left) / plot.width : null;
              const x = left !== null && left >= 0 && left <= 1
                ? chartDomain[0] + left * (chartDomain[1] - chartDomain[0]) : Number(event.activeLabel);
              if (!Number.isFinite(x)) return;
              const point = data.reduce<(typeof data)[number] | undefined>((closest, entry) =>
                !closest || Math.abs(entry.x - x) < Math.abs(closest.x - x) ? entry : closest, undefined);
              if (point && "innings" in point) {
                setSelectedOver(pickerKey(point.innings, replayOver(point.over)));
                setActiveRank(null);
              }
            } : undefined}>
            <defs>
              <linearGradient id={fillId} x1="0" x2="0" y1="0" y2="1">
                <stop offset="0%" stopColor={C.turf} stopOpacity={0.25} />
                <stop offset="100%" stopColor={C.turf} stopOpacity={0.08} />
              </linearGradient>
            </defs>
            <CartesianGrid vertical={false} stroke={C.grid} />
            {showWarRoomLinks && <PlotBounds region={plotRegion} />}
            <XAxis {...axisProps} type="number" dataKey="x" domain={chartDomain} ticks={chartTicks} height={bothInnings ? 38 : undefined}
              tickFormatter={(value: number) => String(value >= INNINGS_2_START ? value - INNINGS_2_START : value)} />
            {bothInnings && <InningsAxisLabels />}
            <YAxis {...axisProps} width={45} domain={[0, 100]} ticks={[0, 25, 50, 75, 100]}
              tickFormatter={(value: number) => fmtPct(value, 0)} />
            <Tooltip {...tooltipProps} content={({ active, payload }) => {
              const point = payload?.[0]?.payload as WormPoint | undefined;
              return active && point ? (
                <div style={tooltipProps.contentStyle}>
                  <div className="font-bold text-ink">Inn {point.innings} · {point.over}</div>
                  <div className="text-muted">{point.team} {cricketScore(point.runs, point.wickets)}</div>
                  <div className="num font-semibold text-turf">{fmtPct(point.probability)}</div>
                  {point.key_events.length > 0 && <div className="mt-1 text-ink-soft">{point.key_events.join(" · ")}</div>}
                </div>
              ) : null;
            }} />
            <ReferenceLine y={50} stroke={C.muted} strokeDasharray="4 4" />
            {bothInnings && (
              <ReferenceLine x={INNINGS_BREAK} stroke={C.ink} strokeOpacity={0.4}
                label={{ value: "Innings break", position: "insideTopRight", fontSize: 10, fill: C.inkSoft }} />
            )}
            {selection && <ReferenceLine x={(selection.innings === 2 ? INNINGS_2_START : 0) + selection.over - 1}
              stroke={C.turf} strokeDasharray="3 3" />}
            <Area dataKey="probability" baseValue={50} stroke={C.ink} strokeWidth={2} fill={`url(#${fillId})`}
              isAnimationActive={false} />
            <TurningPointMarkers turns={visibleTurns} compact={compact} activeRank={activeRank} onToggle={toggleRank} />
          </ComposedChart>
        </ResponsiveContainer>
      </div>
      {showWarRoomLinks && <div className="mt-2 flex flex-wrap items-end gap-x-4 gap-y-2 rounded-lg border border-hair bg-chalk/60 p-2.5">
        <Field label="Over to replay" className="min-w-40">
          <Select value={selectedOver} onChange={value => { setSelectedOver(value); setActiveRank(null); }} placeholder="Choose an over"
            options={[...choices].sort(([, a], [, b]) => a.innings - b.innings || a.over - b.over)
              .map(([value, { innings, over }]) => ({ value, label: `Inn ${innings} · Over ${over}` }))} />
        </Field>
        {selection && <div className="min-w-0 flex-1 text-sm" aria-live="polite">
          <p className="font-semibold">Inn {selection.innings} · Before Over {selection.over} · {selection.team}
            {isNum(selection.runs) && isNum(selection.wickets) && ` ${cricketScore(selection.runs, selection.wickets)}`}</p>
          <a className="inline-flex items-center gap-1 text-xs font-bold text-turf hover:underline" href={replayHref(selection.innings, selection.over)}>
            Take over from Over {selection.over} in War Room <ArrowRight size={13} aria-hidden="true" />
          </a>
        </div>}
      </div>}
      {visibleTurns.length > 0 && (
        <div className="mt-3 border-t border-hair pt-3">
          <h4 className="mb-2 text-xs font-bold text-ink">Top {visibleTurns.length} Turning {visibleTurns.length === 1 ? "Point" : "Points"}</h4>
          <ol className={cx("grid gap-2", compact ? "sm:grid-cols-2" : "sm:grid-cols-2 lg:grid-cols-3")}>
            {visibleTurns.map((point) => {
              const innings = inningsData.find((entry) => entry.innings_num === point.innings);
              const overBowler = innings?.overs_summary.find((entry) => entry.over === Math.ceil(point.over))?.bowler_name;
              const matchup = point.key_events.map((event) => event.match(WICKET_MATCHUP)).find(Boolean);
              const dismissed = point.key_events.map((event) => event.match(WICKET_BATTER)?.[1]).find(Boolean);
              return (
                <li key={point.rank} className={cx("min-w-0 rounded-lg border bg-chalk/60", activeRank === point.rank ? "border-turf" : "border-hair")}>
                  <button type="button" aria-controls={chartId} aria-pressed={activeRank === point.rank}
                    className="block w-full rounded-lg px-3 py-2.5 text-left hover:bg-turf-soft/30"
                    onClick={() => toggleRank(point.rank)}>
                    <span className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1">
                      <span className="num text-[11px] font-semibold text-ink">#{point.rank} · Inn {point.innings} · {point.over}</span>
                      <span className={cx("num text-sm font-bold", point.swing > 0 ? "text-turf" : "text-crimson")} aria-label={`${fmtSigned(point.swing, 1, " pp")} swing for ${chartTeam}`}>
                        {fmtSigned(point.swing, 1, " pp")}
                      </span>
                    </span>
                    <span className="mt-1 block text-xs font-semibold text-ink-soft">{point.team} <span className="num">{cricketScore(point.runs, point.wickets)}</span></span>
                    <span className="mt-1 block text-[11px] text-muted">
                      {matchup ? `${matchup[1]} vs ${matchup[2]}` : (
                        <>
                          {dismissed && <span className="block">{dismissed} dismissed</span>}
                          {overBowler && <span className="block">Over bowler · {overBowler}</span>}
                          {!dismissed && !overBowler && (point.key_events.join(" · ") || "Matchup unavailable")}
                        </>
                      )}
                    </span>
                  </button>
                  {showWarRoomLinks && (
                    <a className="mx-3 mb-2.5 inline-flex min-h-11 items-center gap-1 text-[11px] font-bold text-turf hover:underline"
                      href={replayHref(point.innings, replayOver(point.over))}>
                      Replay Over {replayOver(point.over)} in War Room <ArrowRight size={13} aria-hidden="true" />
                    </a>
                  )}
                </li>
              );
            })}
          </ol>
        </div>
      )}
    </>
  );
}
