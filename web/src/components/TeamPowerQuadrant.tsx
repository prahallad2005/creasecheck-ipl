import { useId, useLayoutEffect, useRef, useState, type FocusEvent, type ReactNode } from "react";
import { ReferenceLine, ResponsiveContainer, Scatter, ScatterChart, Tooltip, XAxis, YAxis, useActiveTooltipDataPoints, useIsTooltipActive, usePlotArea, useXAxisScale, useYAxisScale, type ScatterShapeProps } from "recharts";
import { api } from "../lib/api";
import { fmtInt, fmtNum, fmtPct, fmtSigned, isNum } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { usePrefs } from "../lib/prefs";
import { href } from "../lib/router";
import type { TeamPowerTierEra, TeamPowerTierMode, TeamPowerTierPhase, TeamPowerTierRow, TeamPowerTiersResponse } from "../types/api";
import { AsyncBlock, C, Card, EmptyState, Pill, Segmented, Skeleton, axisProps, cx, inputCls, tooltipProps } from "./ui";

export interface TeamPowerQuadrantProps {
  compact?: boolean;
  initialEra?: TeamPowerTierEra;
  initialMode?: TeamPowerTierMode;
  initialSeason?: number;
  initialCycle?: string;
  showTable?: boolean;
  footer?: ReactNode;
  onSelectTeam?: (team: string) => void;
}

const ERAS: { value: TeamPowerTierEra; label: string }[] = [
  { value: "impact_sub", label: "Impact Sub" },
  { value: "all_time", label: "All-Time (20+ matches)" },
];

const MODES: { value: TeamPowerTierMode; label: string }[] = [
  { value: "season", label: "Year-by-Year" },
  { value: "cycle", label: "Auction Cycle" },
  { value: "era", label: "Era" },
];

const PHASES = {
  overall: { bat: "batting_rpo", bowl: "bowling_econ" },
  powerplay: { bat: "powerplay_rpo", bowl: "powerplay_econ" },
  middle: { bat: "middle_rpo", bowl: "middle_econ" },
  death: { bat: "death_rpo", bowl: "death_econ" },
} as const;

type Phase = TeamPowerTierPhase;
const PHASE_OPTIONS: { value: Phase; label: string; compactLabel: string }[] = [
  { value: "overall", label: "Overall", compactLabel: "Overall" },
  { value: "powerplay", label: "Powerplay", compactLabel: "PP" },
  { value: "middle", label: "Middle", compactLabel: "Mid" },
  { value: "death", label: "Death", compactLabel: "Death" },
];

const WINDOW_PICKER = cx(inputCls, "cc-select h-8 w-auto max-w-full pr-8 text-xs font-semibold");
const SEASON_STEP = "h-8 w-8 rounded-md border border-hair text-xs text-ink hover:border-turf focus-visible:outline-turf disabled:opacity-40 disabled:hover:border-hair";

type TeamPoint = { row: TeamPowerTierRow; bat: number; bowl: number };
type Domain = [number, number];
type Position = { x: number; y: number };
type LabelBox = { left: number; top: number; right: number; bottom: number };
type TeamAnchor = { team: string; color: string; anchor: Position };
type Plot = NonNullable<ReturnType<typeof usePlotArea>>;
const MARGIN = { top: 8, right: 10, bottom: 8, left: 2 };
const Y_AXIS_WIDTH = 52;
const X_AXIS_HEIGHT = 43;
const NET_RPO_LINES = [
  { net: -0.5, label: "−0.5" },
  { net: 0, label: "Even" },
  { net: 0.5, label: "+0.5 Net RPO" },
  { net: 1, label: "+1.0" },
];
const CORNERS = [
  { label: "Bowling Fortress", right: false, bottom: false, color: "#5045A1" },
  { label: "Contender", right: true, bottom: false, color: C.turf },
  { label: "Rebuilding", right: false, bottom: true, color: C.crimson },
  { label: "Explosive Batting", right: true, bottom: true, color: C.amber },
];
const GUIDE_LABEL_POSITIONS = [0.2, 0.8, 0.25, 0.75, 0.15, 0.85, 0.3, 0.7, 0.35, 0.65];

export function TeamPowerQuadrant({
  compact = false,
  initialEra = "impact_sub",
  initialMode = "season",
  initialSeason,
  initialCycle = "2025-2026",
  showTable = false,
  footer,
  onSelectTeam,
}: TeamPowerQuadrantProps) {
  const [era, setEra] = useState(initialEra);
  const [mode, setMode] = useState(initialMode);
  const [seasonOverride, setSeason] = useState(initialSeason);
  const [cycle, setCycle] = useState(initialCycle);
  const [phase, setPhase] = useState<Phase>("overall");
  const [tableExpanded, setTableExpanded] = useState(false);
  const [selectedTeam, setSelectedTeam] = useState<string | null>(null);
  const tableId = useId();
  const { favoriteTeam } = usePrefs();
  const requestKey = mode === "season" ? `season:${seasonOverride ?? "latest"}` : mode === "cycle" ? `cycle:${cycle}` : `era:${era}`;
  const tiers = useAsync(async (signal) => {
    let result: TeamPowerTiersResponse;
    if (mode === "era") {
      result = await api.teamPowerTiers(era, signal);
    } else if (mode === "cycle") {
      result = await api.teamPowerTiers({ cycle }, signal);
    } else {
      result = await api.teamPowerTiers({ season: seasonOverride ?? "latest" }, signal);
    }
    return { key: requestKey, result };
  }, "quadrant:" + requestKey, true, 30 * 60_000);
  const metadata = tiers.data?.result;
  const current = tiers.data?.key === requestKey ? tiers.data.result : null;
  const seasons = metadata?.available_seasons ?? [];
  const cycles = metadata?.cycles ?? [];
  const latest = seasons[0];
  const season = seasonOverride ?? latest;
  const seasonIndex = season === undefined ? -1 : seasons.indexOf(season);
  const older = seasonIndex < 0 ? undefined : seasons[seasonIndex + 1];
  const newer = seasonIndex < 1 ? undefined : seasons[seasonIndex - 1];
  const impactYears = latest && latest > 2023 ? `2023–${String(latest).slice(-2)}` : latest === 2023 ? "2023" : "";
  const eraOptions = ERAS.map((option) => option.value === "impact_sub" && impactYears
    ? { ...option, label: `Impact Sub ${impactYears}` }
    : option);
  const compactModes: typeof MODES = [
    { value: "season", label: season === undefined ? "Season" : `IPL ${season}` },
    { value: "cycle", label: cycles.find((option) => option.key === cycle)?.label.replace(/ (Mega|Inaugural) Cycle$/, " Cycle") ?? "Auction Cycle" },
    { value: "era", label: era === "all_time" ? "All-Time Era" : impactYears ? `${impactYears} Era` : "Impact Sub Era" },
  ];
  const cycleSeasonCount = seasons.filter((year) => current?.season_from !== undefined && current.season_to !== undefined
    && year >= current.season_from && year <= current.season_to).length;
  const windowLabel = current?.window_label ?? eraOptions.find((option) => option.value === current?.era)?.label;
  const tableVisible = showTable || tableExpanded;
  const height = compact ? 260 : 420;

  return (
    <Card className={footer ? "flex min-w-0 flex-col" : undefined}>
      <div className={cx("flex flex-wrap items-center gap-x-4 gap-y-2", compact ? "mb-2" : "mb-3 justify-between")}>
        <div>
          <h3 className={cx("editorial-heading text-ink", compact ? "text-xl" : "text-2xl")}>IPL Team Power Quadrant</h3>
          {!compact && windowLabel && (
            <p className="mt-0.5 text-xs text-muted" aria-live="polite">
              {windowLabel}
              {current?.champion && <> · Champion <strong className="font-semibold text-ink-soft">{current.champion}</strong></>}
              {current?.mode === "cycle" && <> · {cycleSeasonCount} {cycleSeasonCount === 1 ? "season" : "seasons"}</>}
            </p>
          )}
        </div>
        <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
          <Segmented ariaLabel="Team power analysis window" value={mode} options={compact ? compactModes : MODES} onChange={setMode} size="sm" />
          {!compact && mode === "season" && (
            <div className="flex items-center gap-1" role="group" aria-label="Season navigation">
              <button type="button" aria-label="Previous IPL season" className={SEASON_STEP}
                disabled={older === undefined} onClick={() => setSeason(older)}>◀</button>
              <select aria-label="Select IPL season" className={WINDOW_PICKER} value={season ?? ""}
                disabled={!seasons.length} onChange={(event) => setSeason(Number(event.target.value))}>
                {!seasons.length && <option value={season ?? ""}>{season === undefined ? "IPL season" : `IPL ${season}`}</option>}
                {seasons.map((year) => <option key={year} value={year}>IPL {year}</option>)}
              </select>
              <button type="button" aria-label="Next IPL season" className={SEASON_STEP}
                disabled={newer === undefined} onClick={() => setSeason(newer)}>▶</button>
            </div>
          )}
          {!compact && mode === "cycle" && (
            <select aria-label="Select IPL mega auction cycle" className={WINDOW_PICKER} value={cycle}
              disabled={!cycles.length} onChange={(event) => setCycle(event.target.value)}>
              {!cycles.length && <option value={cycle}>IPL mega auction cycle</option>}
              {cycles.map((option) => <option key={option.key} value={option.key}>{option.label}</option>)}
            </select>
          )}
          {!compact && mode === "era" && (
            <Segmented ariaLabel="Team power era" value={era} options={eraOptions} onChange={setEra} size="sm" />
          )}
          <Segmented ariaLabel="Team power phase" value={phase} options={compact ? PHASE_OPTIONS.map(({ value, compactLabel }) => ({ value, label: compactLabel })) : PHASE_OPTIONS}
            onChange={setPhase} size="sm" />
        </div>
      </div>
      <AsyncBlock
        state={{ ...tiers, data: current }}
        skeleton={<Skeleton className={compact ? "h-[260px]" : "h-[420px]"} />}
        isEmpty={(data) => data.teams.length === 0}
        empty={<EmptyState title="No team power data for this window" />}
      >
        {(data) => (
          <>
            <div className={compact ? "min-w-0" : "grid items-start gap-6 lg:grid-cols-[minmax(440px,540px)_minmax(0,1fr)]"}>
              <div className={compact ? "min-w-0" : "mx-auto w-full min-w-0 max-w-[460px]"}>
                <QuadrantChart data={data} phase={phase} height={height} compact={compact} favoriteTeam={favoriteTeam} selectedTeam={selectedTeam} onSelectTeam={onSelectTeam} />
              </div>
              {!compact && (
                <PowerTiersRail rows={data.teams} phase={phase} windowLabel={windowLabel} showYoY={data.mode === "season"}
                  favoriteTeam={favoriteTeam} selectedTeam={selectedTeam} onSelect={setSelectedTeam} />
              )}
            </div>
            <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
              <p className="text-[11px] text-muted">
                {phase !== "overall" && <span className="block">Dashed crosshairs mark overall league rates where visible.</span>}
                Bowling rate = team runs allowed per over (extras included).
              </p>
              {!showTable && (
                <button type="button" className="cc-action" aria-expanded={tableVisible} aria-controls={tableId} onClick={() => setTableExpanded(!tableVisible)}>
                  {tableVisible ? "Hide team table" : "Show team table"}
                </button>
              )}
            </div>
            <div id={tableId} hidden={!tableVisible} className="mt-3 overflow-x-auto">
              {tableVisible && <TeamTable rows={data.teams} phase={phase} favoriteTeam={favoriteTeam} onSelectTeam={onSelectTeam} />}
            </div>
          </>
        )}
      </AsyncBlock>
      {footer && <div className="mt-auto pt-3"><div className="border-t border-hair pt-3">{footer}</div></div>}
    </Card>
  );
}

function QuadrantChart({
  data, phase, height, compact, favoriteTeam, selectedTeam, onSelectTeam,
}: {
  data: TeamPowerTiersResponse;
  phase: Phase;
  height: number;
  compact: boolean;
  favoriteTeam: string;
  selectedTeam: string | null;
  onSelectTeam?: TeamPowerQuadrantProps["onSelectTeam"];
}) {
  const { bat, bowl } = PHASES[phase];
  const points = data.teams.flatMap((row): TeamPoint[] => {
    const x = row[bat];
    const y = row[bowl];
    return isNum(x) && isNum(y) ? [{ row, bat: x, bowl: y }] : [];
  });
  const avgBat = data.league_avg_rpo;
  const avgBowl = data.league_avg_econ;
  if (!points.length) {
    return <EmptyState title="No rates available for this phase" />;
  }

  const minX = Math.min(...points.map((point) => point.bat));
  const maxX = Math.max(...points.map((point) => point.bat));
  const minY = Math.min(...points.map((point) => point.bowl));
  const maxY = Math.max(...points.map((point) => point.bowl));
  const centerX = (minX + maxX) / 2;
  const centerY = (minY + maxY) / 2;
  const halfSpan = Math.max((maxX - minX) / 2, (maxY - minY) / 2, 0.48) + 0.18;
  const xDomain: Domain = [centerX - halfSpan, centerX + halfSpan];
  const yDomain: Domain = [centerY - halfSpan, centerY + halfSpan];

  return (
    <ResponsiveContainer width="100%" height={height}>
      <ScatterChart margin={MARGIN} aria-label="Team power quadrant. Better batting is right and tighter bowling is up.">
        <XAxis {...axisProps} dataKey="bat" type="number" scale="linear" domain={xDomain} allowDataOverflow height={X_AXIS_HEIGHT} tickFormatter={(v: number) => fmtNum(v, 1)}
          label={{ value: "Batting runs per over", position: "insideBottom", fill: C.inkSoft, fontSize: 11 }} />
        <YAxis {...axisProps} dataKey="bowl" type="number" scale="linear" domain={yDomain} allowDataOverflow reversed={true} width={Y_AXIS_WIDTH} tickFormatter={(v: number) => fmtNum(v, 1)}
          label={{ value: "Team runs allowed per over", position: "insideLeft", angle: -90, style: { textAnchor: "middle" }, fill: C.inkSoft, fontSize: 11 }} />
        {isNum(avgBat) && <ReferenceLine x={avgBat} stroke={C.muted} strokeDasharray="4 4" zIndex={100} />}
        {isNum(avgBowl) && <ReferenceLine y={avgBowl} stroke={C.muted} strokeDasharray="4 4" zIndex={100} />}
        <Tooltip shared={false} cursor={false} content={({ active, payload }) => {
          const point = payload?.[0]?.payload as TeamPoint | undefined;
          return active && point ? <TeamTooltip point={point} phase={phase} /> : null;
        }} />
        <QuadrantTeams points={points} xDomain={xDomain} yDomain={yDomain} avgBat={avgBat} avgBowl={avgBowl} compact={compact} favoriteTeam={favoriteTeam} selectedTeam={selectedTeam} onSelectTeam={onSelectTeam} />
      </ScatterChart>
    </ResponsiveContainer>
  );
}

function labelBox(bounds: DOMRect, position: Position, padding: number, angle = 0): LabelBox {
  const cos = Math.cos(angle);
  const sin = Math.sin(angle);
  const corners = [bounds.x, bounds.x + bounds.width].flatMap(x =>
    [bounds.y, bounds.y + bounds.height].map(y => ({
      x: position.x + x * cos - y * sin,
      y: position.y + x * sin + y * cos,
    })),
  );
  return {
    left: Math.min(...corners.map(point => point.x)) - padding,
    top: Math.min(...corners.map(point => point.y)) - padding,
    right: Math.max(...corners.map(point => point.x)) + padding,
    bottom: Math.max(...corners.map(point => point.y)) + padding,
  };
}

function intersects(a: LabelBox, b: LabelBox) {
  return a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
}

function QuadrantGuides({ plot, xScale, yScale, xDomain, yDomain, compact, badges, radius, avgBat, avgBowl }: {
  plot: Plot;
  xScale: NonNullable<ReturnType<typeof useXAxisScale>>;
  yScale: NonNullable<ReturnType<typeof useYAxisScale>>;
  xDomain: Domain;
  yDomain: Domain;
  compact: boolean;
  badges: Position[];
  radius: number;
  avgBat?: number | null;
  avgBowl?: number | null;
}) {
  const textGroup = useRef<SVGGElement>(null);
  const [metrics, setMetrics] = useState<Record<string, DOMRect>>({});
  useLayoutEffect(() => {
    const measure = () => {
      const elements = textGroup.current?.querySelectorAll("text");
      if (!elements) return;
      setMetrics(Object.fromEntries(Array.from(elements, text => [text.textContent, text.getBBox()])));
    };
    measure();
    document.fonts.addEventListener("loadingdone", measure);
    return () => document.fonts.removeEventListener("loadingdone", measure);
  }, [compact]);

  const corners = CORNERS.map(corner => ({
    ...corner,
    x: plot.x + (corner.right ? plot.width - 5 : 5),
    y: plot.y + (corner.bottom ? plot.height - 7 : 13),
  }));
  const obstacles = corners.flatMap(corner => {
    const bounds = metrics[corner.label];
    return bounds ? [labelBox(bounds, corner, 8)] : [];
  });
  const measuredCorners = obstacles.length === corners.length;
  const crossX = isNum(avgBat) ? xScale(avgBat) : null;
  const crossY = isNum(avgBowl) ? yScale(avgBowl) : null;
  const guides = NET_RPO_LINES.map(({ net, label }) => {
    // y = x - net, clipped to the shared plotting rectangle.
    const start = Math.max(xDomain[0], yDomain[0] + net);
    const end = Math.min(xDomain[1], yDomain[1] + net);
    const x1 = xScale(start);
    const y1 = yScale(start - net);
    const x2 = xScale(end);
    const y2 = yScale(end - net);
    if (end <= start || !isNum(x1) || !isNum(y1) || !isNum(x2) || !isNum(y2)) return { label };
    const angle = Math.atan2(y2 - y1, x2 - x1);
    const bounds = metrics[label];
    const line = { x1, y1, x2, y2 };
    if (!measuredCorners || !bounds) return { label, line };

    for (const t of GUIDE_LABEL_POSITIONS) {
      const position = { x: x1 + t * (x2 - x1), y: y1 + t * (y2 - y1) };
      const box = labelBox(bounds, position, 2, angle);
      if (box.left < plot.x || box.right > plot.x + plot.width || box.top < plot.y || box.bottom > plot.y + plot.height) continue;
      if (isNum(crossX) && box.left - 3 <= crossX && box.right + 3 >= crossX) continue;
      if (isNum(crossY) && box.top - 3 <= crossY && box.bottom + 3 >= crossY) continue;
      if (obstacles.some(obstacle => intersects(box, obstacle))) continue;
      const touchesBadge = badges.some(badge => {
        const dx = Math.max(box.left - badge.x, 0, badge.x - box.right);
        const dy = Math.max(box.top - badge.y, 0, badge.y - box.bottom);
        return Math.hypot(dx, dy) <= radius + 1;
      });
      if (touchesBadge) continue;
      obstacles.push(box);
      return { label, line, transform: `translate(${position.x} ${position.y}) rotate(${angle * 180 / Math.PI})` };
    }
    return { label, line };
  });

  return (
    <g aria-hidden="true" pointerEvents="none">
      {guides.map(({ label, line }) => line && <line key={label} {...line} stroke={C.baseline} strokeDasharray="3 4" />)}
      <g ref={textGroup}>
        {guides.map(({ label, transform }) => (
          <text key={label} visibility={transform ? undefined : "hidden"} transform={transform} dy={-4} textAnchor="middle"
            className="font-mono" fontSize={compact ? 8 : 9} fill={C.slate} stroke="white" strokeWidth={3} paintOrder="stroke">
            {label}
          </text>
        ))}
        {corners.map(corner => (
          <text key={corner.label} transform={`translate(${corner.x} ${corner.y})`}
            textAnchor={corner.right ? "end" : "start"} fontSize={compact ? 9 : 11} fontWeight={700} fill={corner.color}
            stroke="white" strokeWidth={3} paintOrder="stroke">
            {corner.label}
          </text>
        ))}
      </g>
    </g>
  );
}

function distance(a: Position, b: Position) {
  return Math.hypot(a.x - b.x, a.y - b.y);
}

function placeBadges(anchors: TeamAnchor[], plot: Plot, radius: number) {
  const separation = radius * 2 + 2;
  const anchorClearance = radius + 6;
  const left = plot.x + radius + 1;
  const right = Math.max(left, plot.x + plot.width - radius - 1);
  const top = plot.y + radius + 15;
  const bottom = Math.max(top, plot.y + plot.height - radius - 15);
  const clamp = (x: number, y: number) => ({
    x: Math.max(left, Math.min(right, x)),
    y: Math.max(top, Math.min(bottom, y)),
  });
  const badges = anchors.map(({ anchor }) => clamp(anchor.x, anchor.y - anchorClearance - 3));

  for (let pass = 0; pass < 25; pass += 1) {
    for (let i = 0; i < badges.length; i += 1) {
      const a = badges[i];
      for (let j = i + 1; j < badges.length; j += 1) {
        const b = badges[j];
        const gap = distance(a, b);
        if (gap >= separation + 2) continue;
        const shift = (separation + 2 - gap) / 2;
        const dx = gap === 0 ? shift : shift * (b.x - a.x) / gap;
        const dy = gap === 0 ? 0 : shift * (b.y - a.y) / gap;
        Object.assign(a, clamp(a.x - dx, a.y - dy));
        Object.assign(b, clamp(b.x + dx, b.y + dy));
      }
    }
  }

  const clearsAnchors = (badge: Position) => anchors.every(({ anchor }) => distance(badge, anchor) >= anchorClearance);
  if (badges.every((badge, i) => clearsAnchors(badge) &&
      badges.slice(i + 1).every(other => distance(badge, other) >= separation))) {
    return badges;
  }

  // Use non-overlapping slots when clamping or a dense cluster leaves collisions.
  const slots: Position[] = [];
  const cols = Math.floor((right - left) / separation);
  const rows = Math.floor((bottom - top) / separation);
  for (let row = 0; row <= rows; row += 1) {
    for (let col = 0; col <= cols; col += 1) {
      slots.push({
        x: (left + right) / 2 + (col - cols / 2) * separation,
        y: (top + bottom) / 2 + (row - rows / 2) * separation,
      });
    }
  }
  const openSlots = slots.filter(clearsAnchors);
  const available = openSlots.length >= badges.length ? openSlots : slots;
  return badges.map((badge) => {
    const nearest = available.reduce((best, slot, index) =>
      distance(badge, slot) < distance(badge, available[best]) ? index : best, 0);
    return available.splice(nearest, 1)[0] ?? badge;
  });
}

function QuadrantTeams({ points, xDomain, yDomain, avgBat, avgBowl, compact, favoriteTeam, selectedTeam, onSelectTeam }: {
  points: TeamPoint[];
  xDomain: Domain;
  yDomain: Domain;
  avgBat?: number | null;
  avgBowl?: number | null;
  compact: boolean;
  favoriteTeam: string;
  selectedTeam: string | null;
  onSelectTeam?: TeamPowerQuadrantProps["onSelectTeam"];
}) {
  const plot = usePlotArea();
  const xScale = useXAxisScale();
  const yScale = useYAxisScale();
  const activePoint = useActiveTooltipDataPoints()?.[0] as TeamPoint | undefined;
  const activeTeam = useIsTooltipActive() ? activePoint?.row.team : undefined;
  if (!plot || !xScale || !yScale) return null;

  const radius = compact ? 11 : 14;
  const anchors = points.flatMap(({ row, bat, bowl }): TeamAnchor[] => {
    const x = xScale(bat);
    const y = yScale(bowl);
    return isNum(x) && isNum(y) ? [{ team: row.team, color: row.color, anchor: { x, y } }] : [];
  });
  const badges = placeBadges(anchors, plot, radius);
  const badgeByTeam = new Map(anchors.map(({ team }, index) => [team, badges[index]]));
  const renderBadge = ({ payload }: ScatterShapeProps) => {
    const point = payload as TeamPoint | undefined;
    const badge = point && badgeByTeam.get(point.row.team);
    return <>{point && badge && <TeamBadge position={badge} row={point.row} radius={radius}
      favorite={point.row.team === favoriteTeam} active={point.row.team === activeTeam || point.row.team === selectedTeam} onSelectTeam={onSelectTeam} />}</>;
  };

  return (
    <>
      <QuadrantGuides plot={plot} xScale={xScale} yScale={yScale} xDomain={xDomain} yDomain={yDomain} compact={compact} badges={badges} radius={radius} avgBat={avgBat} avgBowl={avgBowl} />
      <g aria-hidden="true" pointerEvents="none">
        {anchors.map(({ team, color, anchor }, index) => {
          const badge = badges[index];
          const selected = team === selectedTeam;
          const gap = Math.min(Infinity, ...anchors.filter(other => other.team !== team).map(other => distance(other.anchor, anchor)));
          const dotRadius = Math.min(4, gap / 2 - 0.75);
          return <g key={team}>
            {distance(anchor, badge) > 4 && <line x1={anchor.x} y1={anchor.y} x2={badge.x} y2={badge.y}
              stroke={color} strokeOpacity={selected ? 0.9 : 0.5} strokeWidth={selected ? 1.4 : 1} />}
            {dotRadius >= 0.75 && <circle cx={anchor.x} cy={anchor.y} r={dotRadius} fill={color} stroke={selected ? C.ink : "white"} strokeWidth={1} />}
          </g>;
        })}
      </g>
      {/* Keep focused badges mounted in place while the tooltip moves between points. */}
      <Scatter data={points} isAnimationActive={false} shape={renderBadge} />
    </>
  );
}

function TeamBadge({
  position: { x, y }, row, radius, favorite, active, onSelectTeam,
}: {
  position: Position;
  row: TeamPowerTierRow;
  radius: number;
  favorite: boolean;
  active: boolean;
  onSelectTeam?: TeamPowerQuadrantProps["onSelectTeam"];
}) {
  const label = favorite ? `${row.team}, favorite team` : row.team;
  // Reserve Recharts' keyboard tooltip handling for focus on the chart surface.
  const keepBadgeFocus = (event: FocusEvent) => event.stopPropagation();
  const badge = (
    <g aria-hidden="true">
      <circle cx={x} cy={y} r={radius - 1} fill={row.short_name === "CSK" ? "#f5c400" : row.color} stroke={active ? C.ink : favorite ? C.turf : "white"} strokeWidth={active || favorite ? 2 : 1.25}
        className="group-focus-visible/team-badge:stroke-ink group-focus-visible/team-badge:stroke-2" />
      <text x={x} y={y} dy="0.34em" textAnchor="middle" fill={row.short_name === "CSK" ? "#102421" : "white"} fontWeight={800}
        fontSize={row.short_name.length > 3 ? 8 : 9} stroke={row.short_name === "CSK" ? "none" : "#0f172a"} strokeWidth={0.9} paintOrder="stroke">
        {row.short_name}
      </text>
    </g>
  );
  if (!onSelectTeam) {
    return <a href={href("teams", [row.team])} aria-label={label} className="group/team-badge cursor-pointer"
      onFocus={keepBadgeFocus} onKeyDown={(event) => {
        if (event.key === "Enter") event.stopPropagation();
      }}>{badge}</a>;
  }
  return (
    <g role="button" tabIndex={0} aria-label={label} className="group/team-badge cursor-pointer" onFocus={keepBadgeFocus}
      onClick={() => onSelectTeam(row.team)}
      onKeyDown={(event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          event.stopPropagation();
          onSelectTeam(row.team);
        }
      }}>
      {badge}
    </g>
  );
}

function TeamTooltip({ point: { row, bat, bowl }, phase }: { point: TeamPoint; phase: Phase }) {
  return (
    <div style={tooltipProps.contentStyle}>
      <div className="font-bold text-ink">{row.team}</div>
      <div className="mb-2 text-muted">{phase === "overall" ? "Tier" : "Overall tier"} · {row.tier}</div>
      <dl className="grid grid-cols-[1fr_auto] gap-x-4 gap-y-0.5">
        <dt>Matches</dt><dd className="num text-right">{fmtInt(row.matches)}</dd>
        <dt>Win %</dt><dd className="num text-right">{fmtPct(row.win_pct)}</dd>
        <dt>Bat RPO</dt><dd className="num text-right">{fmtNum(bat, 2)}</dd>
        <dt>Runs Allowed/Ov</dt><dd className="num text-right">{fmtNum(bowl, 2)}</dd>
        <dt>Net RPO</dt><dd className="num text-right">{fmtSigned(phase === "overall" ? row.net_rpo : bat - bowl, 2)}</dd>
      </dl>
      <dl className="mt-2 grid grid-cols-[1fr_auto] gap-x-4 gap-y-0.5 border-t border-hair pt-2">
        <dt className="text-muted">Phase</dt><dd className="text-right text-muted">Bat / Allowed</dd>
        <dt>PP</dt><dd className="num text-right">{fmtNum(row.powerplay_rpo, 2)} / {fmtNum(row.powerplay_econ, 2)}</dd>
        <dt>Mid</dt><dd className="num text-right">{fmtNum(row.middle_rpo, 2)} / {fmtNum(row.middle_econ, 2)}</dd>
        <dt>Death</dt><dd className="num text-right">{fmtNum(row.death_rpo, 2)} / {fmtNum(row.death_econ, 2)}</dd>
      </dl>
    </div>
  );
}

function PowerTiersRail({ rows, phase, windowLabel, showYoY, favoriteTeam, selectedTeam, onSelect }: {
  rows: TeamPowerTierRow[];
  phase: Phase;
  windowLabel?: string;
  showYoY: boolean;
  favoriteTeam: string;
  selectedTeam: string | null;
  onSelect: (team: string) => void;
}) {
  const { bat, bowl } = PHASES[phase];
  const columns = cx("grid items-center gap-x-1.5 sm:gap-x-2", showYoY
    ? "grid-cols-[minmax(0,1fr)_2.5rem_3.25rem_3rem_2.75rem] sm:grid-cols-[minmax(0,1fr)_3rem_3.75rem_3.5rem_3.25rem]"
    : "grid-cols-[minmax(0,1fr)_3rem_3.75rem_3.5rem]");
  const ranked = rows.map((team) => {
    const batRate = team[bat];
    const bowlRate = team[bowl];
    const net = phase === "overall" ? team.net_rpo : isNum(batRate) && isNum(bowlRate) ? batRate - bowlRate : null;
    const delta = team.yoy_delta_by_phase?.[phase] ?? (phase === "overall" ? team.yoy_net_rpo_delta : null);
    return { team, batRate, bowlRate, net, delta };
  }).sort((a, b) => (b.net ?? -Infinity) - (a.net ?? -Infinity) || a.team.team.localeCompare(b.team.team));

  return (
    <section className="min-w-0">
      <h4 className="editorial-heading mb-2 text-lg text-ink">
        Power Tiers Ranking{windowLabel && <span className="ml-1 font-sans text-xs font-medium text-muted"> · {windowLabel}</span>}
      </h4>
      <div className={cx(columns, "border-x border-l-[4px] border-transparent px-2 pb-1.5 text-right text-[10px] font-semibold text-muted")} aria-hidden="true">
        <span className="text-left">Team</span><span>Bat RPO</span><span>Bowl Econ</span><span>Net RPO</span>
        {showYoY && <span>YoY Δ</span>}
      </div>
      <ol className="divide-y divide-hair overflow-hidden rounded-lg border border-hair">
        {ranked.map(({ team, batRate, bowlRate, net, delta }) => (
          <li key={team.team}>
            <button type="button" aria-pressed={team.team === selectedTeam} onClick={() => onSelect(team.team)}
              className={cx(columns, "w-full border-l-[3px] px-2 py-1 text-right text-xs hover:bg-chalk focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-turf aria-pressed:bg-turf-soft",
                team.team === favoriteTeam && "bg-turf-soft/40")}
              style={{ borderLeftColor: team.color }}>
              <span className="flex min-w-0 items-baseline gap-1 text-left sm:gap-2">
                <strong className="hidden w-9 shrink-0 text-ink sm:inline">{team.short_name}</strong>
                <span className="flex min-w-0 flex-wrap items-center gap-x-1.5">
                  <span className="min-w-0 wrap-anywhere text-ink-soft">{team.team}</span>
                  {team.is_champion && <Pill tone="amber" className="px-1.5 py-0 text-[9px]">Champion</Pill>}
                </span>
              </span>
              <span className="num"><span className="sr-only">Batting RPO </span>{fmtNum(batRate, 2)}</span>
              <span className="num"><span className="sr-only">Bowling economy </span>{fmtNum(bowlRate, 2)}</span>
              <Pill tone={net == null || net === 0 ? "slate" : net > 0 ? "turf" : "crimson"} className="num justify-end px-1.5">
                <span className="sr-only">Net RPO </span>{fmtSigned(net, 2)}
              </Pill>
              {showYoY && (
                <span className={cx("num", delta != null && delta >= 0.005 ? "text-turf-strong" : delta != null && delta <= -0.005 ? "text-crimson" : "text-muted")}>
                  <span className="sr-only">Net RPO change from previous season </span>{fmtSigned(delta, 2)}
                </span>
              )}
            </button>
          </li>
        ))}
      </ol>
    </section>
  );
}

function TeamTable({ rows, phase, favoriteTeam, onSelectTeam }: {
  rows: TeamPowerTierRow[];
  phase: Phase;
  favoriteTeam: string;
  onSelectTeam?: TeamPowerQuadrantProps["onSelectTeam"];
}) {
  const { bat, bowl } = PHASES[phase];
  return (
    <table className="w-full text-left text-xs">
      <caption className="sr-only">Team power rates · {PHASE_OPTIONS.find((option) => option.value === phase)?.label}</caption>
      <thead className="border-b border-hair text-muted">
        <tr>
          <th scope="col" className="py-2 pr-3">Team</th>
          <th scope="col" className="py-2 pr-3">Overall tier</th>
          <th scope="col" className="py-2 pr-3 text-right">Bat RPO</th>
          <th scope="col" className="py-2 pr-3 text-right">Allowed/Ov</th>
          <th scope="col" className="py-2 text-right">Net RPO</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => {
          const batRate = row[bat];
          const bowlRate = row[bowl];
          const net = phase === "overall" ? row.net_rpo : isNum(batRate) && isNum(bowlRate) ? batRate - bowlRate : null;
          const actionClass = "text-left font-bold text-ink underline decoration-hair underline-offset-2 hover:text-turf";
          return (
            <tr key={row.team} className={cx("border-b border-hair/70 last:border-0", row.team === favoriteTeam && "bg-turf-soft/50")}>
              <th scope="row" className="py-2 pr-3">
                {onSelectTeam
                  ? <button type="button" onClick={() => onSelectTeam(row.team)} className={actionClass}>{row.team}</button>
                  : <a href={href("teams", [row.team])} className={actionClass}>{row.team}</a>}
                {row.team === favoriteTeam && <span className="sr-only"> (favorite team)</span>}
              </th>
              <td className="py-2 pr-3 text-ink-soft">{row.tier}</td>
              <td className="num py-2 pr-3 text-right">{fmtNum(batRate, 2)}</td>
              <td className="num py-2 pr-3 text-right">{fmtNum(bowlRate, 2)}</td>
              <td className="num py-2 text-right">{fmtSigned(net, 2)}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
