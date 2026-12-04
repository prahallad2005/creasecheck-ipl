import { usePrefs } from "../lib/prefs";
import { useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Bar, BarChart, CartesianGrid, Cell, ComposedChart, DefaultZIndexes, Line, ReferenceLine, ResponsiveContainer, Scatter, ScatterChart, Tooltip, XAxis, YAxis, ZIndexLayer, usePlotArea, useXAxisScale, useYAxisScale } from "recharts";
import { ArrowLeft, ArrowRight, History, MapPin, Search, TrendingUp, Trophy } from "lucide-react";
import { AsyncBlock, C, Card, ChartLegend, DataTable, EmptyState, ErrorBanner, PageHeader, Pill, SectionTitle, Segmented, Skeleton, SkeletonCard, SkeletonRows, Stat, axisProps, cx, inputCls, tooltipProps, type Column } from "../components/ui";
import { ApiError, api } from "../lib/api";
import { fmtInt, fmtNum, fmtPct, fmtSigned, isNum } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { PitchIllustration } from "../components/PitchIllustration";
import { href, navigate, replaceRoute, type Route } from "../lib/router";
import type { GroundDetail, GroundEra, GroundEraBlock, GroundEraComparison, GroundPaceSpin, GroundRow, GroundTopPlayer } from "../types/api";
import { PHASES } from "../types/api";

/** The Impact Player substitute rule arrived in IPL 2023. */
const IMPACT_SUB_START = 2023;

const ERA_OPTIONS: { value: GroundEra; label: string }[] = [
  { value: "all", label: "All-Time 2008–26" },
  { value: "pre_impact", label: "Pre-Impact Sub 2008–22" },
  { value: "impact_sub", label: "Impact Sub Era 2023–26" },
];

function parseEra(v: string | null): GroundEra {
  return v === "pre_impact" || v === "impact_sub" ? v : "all";
}

export default function GroundsPage({ route }: { route: Route }) {
  const venue = route.rest[0];
  const { defaultEra } = usePrefs();
  const fallback = defaultEra === "pre_impact_sub" ? "pre_impact" : defaultEra === "all_time" ? "all" : defaultEra;
  const era = parseEra(route.query.get("era") ?? fallback);
  const setEra = (era: GroundEra) => replaceRoute("grounds", route.rest, { era });
  return venue ? <GroundDetailView key={venue} venue={venue} era={era} setEra={setEra} /> : <GroundDirectory era={era} setEra={setEra} />;
}

function EraToggle({ era, setEra }: { era: GroundEra; setEra: (e: GroundEra) => void }) {
  return <Segmented ariaLabel="Grounds era" size="sm" value={era} onChange={setEra} options={ERA_OPTIONS} />;
}

/** Positive = runs come faster than the league in the same seasons (a batting track). */
function RpoVsLeagueBadge({ v, className }: { v: number | null | undefined; className?: string }) {
  if (!isNum(v)) return <span className="text-muted">—</span>;
  const tone = v >= 0.15 ? "bg-turf-soft text-turf" : v <= -0.15 ? "bg-crimson-soft text-crimson" : "bg-slate-100 text-slate-600";
  return <span className={cx("num inline-block rounded px-1.5 py-0.5 text-[11px] font-semibold", tone, className)}>{fmtSigned(v, 2)}</span>;
}

function GroundDirectory({ era, setEra }: { era: GroundEra; setEra: (e: GroundEra) => void }) {
  const grounds = useAsync((s) => api.grounds(era, s), `grounds-${era}`);
  const [q, setQ] = useState("");
  const [minMatches, setMinMatches] = useState(10);

  const cols: Column<GroundRow>[] = [
    {
      key: "venue",
      label: "Ground",
      sortValue: (r) => r.venue_canonical,
      render: (r) => (
        <a className="flex items-center gap-2.5 hover:underline" href={href("grounds", [r.venue_canonical], { era })}
          onClick={event => event.stopPropagation()}>
          <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-turf-soft text-turf">
            <MapPin size={13} />
          </span>
          <span>
            <span className="block font-semibold text-ink">{r.venue_canonical.split(",")[0]}</span>
            <span className="block text-[11px] text-muted">{r.city ?? r.venue_canonical.split(",").slice(1).join(",").trim()}</span>
          </span>
        </a>
      ),
    },
    { key: "matches", label: "Matches", align: "right", sortValue: (r) => r.matches, render: (r) => fmtInt(r.matches) },
    { key: "avg1", label: "Avg 1st inns", align: "right", sortValue: (r) => r.avg_first_innings_score, render: (r) => <span className="font-semibold text-ink">{fmtNum(r.avg_first_innings_score, 0)}</span> },
    { key: "rpo", label: "Overall RPO", align: "right", sortValue: (r) => r.overall_rpo, render: (r) => fmtNum(r.overall_rpo, 2) },
    { key: "vsl", label: "vs League", align: "right", sortValue: (r) => r.rpo_vs_league, render: (r) => <RpoVsLeagueBadge v={r.rpo_vs_league} /> },
    { key: "chase", label: "Chase win %", align: "right", sortValue: (r) => r.chase_win_pct, render: (r) => <PctCell v={r.chase_win_pct} /> },
    { key: "toss", label: "Toss → field %", align: "right", sortValue: (r) => r.toss_field_pct, render: (r) => fmtPct(r.toss_field_pct, 0) },
    { key: "pace", label: "Pace econ (raw)", align: "right", sortValue: (r) => r.pace_economy, render: (r) => <span style={{ color: C.pace }}>{fmtNum(r.pace_economy, 2)}</span> },
    { key: "spin", label: "Spin econ (raw)", align: "right", sortValue: (r) => r.spin_economy, render: (r) => <span style={{ color: C.spin }}>{fmtNum(r.spin_economy, 2)}</span> },
    {
      key: "edge",
      label: "Matched spin vs pace",
      align: "right",
      sortValue: (r) => r.spin_vs_pace_did_rpo,
      render: (r) => <span className="num" title="Change in the spin-minus-pace economy gap compared with other grounds">{fmtSigned(r.spin_vs_pace_did_rpo, 2, " RPO")}</span>,
    },
  ];

  return (
    <div>
      <PageHeader
        eyebrow="Grounds"
        title="Venue intelligence"
        subtitle="See par scores, chasing bias and toss decisions. The matched spin–pace gap shows how spin’s economy relative to pace changes here versus other venues in the same phases and seasons. A negative gap favours spin."
      />
      <Card className="mb-4">
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <span className="text-[11px] font-semibold uppercase tracking-wider text-muted">Era</span>
          <EraToggle era={era} setEra={setEra} />
        </div>
        <div className="flex flex-wrap items-end gap-3">
          <label className="relative min-w-[220px] flex-1">
            <Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-muted" />
            <input aria-label="Filter grounds or cities" className={inputCls + " pl-8"} placeholder="Filter grounds or cities…" value={q} onChange={(e) => setQ(e.target.value)} />
          </label>
          <div className="flex items-center gap-2 text-xs text-ink-soft">
            <span className="font-semibold uppercase tracking-wider text-muted">Min matches</span>
            {[1, 10, 25].map((n) => (
              <button key={n} aria-pressed={minMatches === n} onClick={() => setMinMatches(n)} className={cx("rounded-md border px-2.5 py-1 font-semibold", minMatches === n ? "border-ink bg-ink text-white" : "border-hair bg-white")}>
                {n}+
              </button>
            ))}
          </div>
        </div>
      </Card>
      <AsyncBlock
        state={grounds}
        skeleton={
          <Card>
            <SkeletonRows rows={10} />
          </Card>
        }
        isEmpty={(d) => d.grounds.length === 0}
        empty={<EmptyState icon={<MapPin size={22} />} title="No grounds loaded" hint="The venue directory is empty. Has the pipeline run?" />}
      >
        {(d) => {
          const needle = q.trim().toLowerCase();
          const rows = d.grounds.filter((g) => (g.matches ?? 0) >= minMatches && (!needle || `${g.venue_canonical} ${g.city ?? ""}`.toLowerCase().includes(needle)));
          return rows.length === 0 ? (
            <EmptyState title="No grounds match" hint="Lower the minimum matches or clear the filter." />
          ) : (
            <div className="space-y-4">
              <PitchDnaQuadrant rows={rows} era={era} />
              <DataTable rows={rows} columns={cols} rowKey={row => row.venue_canonical} initialSort="matches"
                onRowClick={row => navigate("grounds", [row.venue_canonical], { era })} />
            </div>
          );
        }}
      </AsyncBlock>
    </div>
  );
}

const PITCH_LABELS: Record<string, string> = {
  "Wankhede Stadium, Mumbai": "Wankhede",
  "Eden Gardens, Kolkata": "Eden Gardens",
  "Arun Jaitley Stadium, Delhi": "Delhi",
  "M. Chinnaswamy Stadium, Bengaluru": "Chinnaswamy",
  "M. A. Chidambaram Stadium, Chennai": "Chepauk",
  "Rajiv Gandhi International Stadium, Hyderabad": "Hyderabad",
  "Sawai Mansingh Stadium, Jaipur": "Jaipur",
  "Narendra Modi Stadium, Ahmedabad": "Ahmedabad",
};

type PitchPoint = { x: number; y: number; r: number; ground: GroundRow };
type PitchLabelBox = { left: number; top: number; right: number; bottom: number };
const PITCH_LABEL_DIRECTIONS = [[1, 0], [-1, 0], [0, -1], [0, 1], [1, -1], [-1, -1], [1, 1], [-1, 1]];
const PITCH_LABEL_OFFSETS = [10, 22, 36];

function PitchLabels({ points }: { points: PitchPoint[] }) {
  const plot = usePlotArea();
  const xScale = useXAxisScale();
  const yScale = useYAxisScale();
  const textGroup = useRef<SVGGElement>(null);
  const [metrics, setMetrics] = useState<Record<string, DOMRect>>({});
  const ranked = useMemo(() => [...points].sort((a, b) => b.ground.matches - a.ground.matches), [points]);
  const ready = Boolean(plot && xScale && yScale);
  useLayoutEffect(() => {
    if (!ready) return;
    const measure = () => {
      const elements = textGroup.current?.querySelectorAll("text");
      if (!elements) return;
      setMetrics(Object.fromEntries(Array.from(elements, text => [text.textContent, text.getBBox()])));
    };
    measure();
    document.fonts.addEventListener("loadingdone", measure);
    return () => document.fonts.removeEventListener("loadingdone", measure);
  }, [ranked, ready]);

  if (!plot || !xScale || !yScale) return null;
  const dots = ranked.flatMap((point, index) => {
    const dotX = xScale(point.x);
    const dotY = yScale(point.y);
    return isNum(dotX) && isNum(dotY) ? [{ ...point, dotX, dotY, index }] : [];
  });
  const obstacles: PitchLabelBox[] = dots.map(({ dotX, dotY, r }) => ({
    left: dotX - r - 4, top: dotY - r - 4, right: dotX + r + 4, bottom: dotY + r + 4,
  }));
  const labels = dots.flatMap(point => {
    const venue = point.ground.venue_canonical;
    if (point.index >= 7 && venue !== "Narendra Modi Stadium, Ahmedabad") return [];
    const name = PITCH_LABELS[venue] ?? point.ground.city ?? venue.split(",")[0];
    const { dotX, dotY, r } = point;
    const bounds = metrics[name];
    const slots = PITCH_LABEL_OFFSETS.flatMap(offset => PITCH_LABEL_DIRECTIONS.map(([dx, dy]) => [dx, dy, r + offset]));
    const slot = bounds && slots.map(([dx, dy, offset]) => {
      const halfWidth = bounds.width / 2;
      const halfHeight = bounds.height / 2;
      const centerX = dotX + dx * (offset + halfWidth);
      const centerY = dotY + dy * (offset + halfHeight);
      return {
        x: centerX - halfWidth - bounds.x,
        y: centerY - halfHeight - bounds.y,
        box: {
          left: centerX - halfWidth - 2, top: centerY - halfHeight - 2,
          right: centerX + halfWidth + 2, bottom: centerY + halfHeight + 2,
        },
      };
    }).find(({ box }) =>
      box.left >= plot.x && box.right <= plot.x + plot.width && box.top >= plot.y && box.bottom <= plot.y + plot.height &&
      obstacles.every(obstacle => box.right <= obstacle.left || box.left >= obstacle.right ||
        box.bottom <= obstacle.top || box.top >= obstacle.bottom),
    );
    if (slot) obstacles.push(slot.box);
    return [{ name, venue, dotX, dotY, slot }];
  });

  return <g aria-hidden="true" pointerEvents="none">
      {labels.map(({ venue, dotX, dotY, slot }) => {
        if (!slot) return null;
        const { left, top, right, bottom } = slot.box;
        const x = Math.max(left, Math.min(right, dotX));
        const y = Math.max(top, Math.min(bottom, dotY));
        return Math.hypot(x - dotX, y - dotY) > 14 ? (
          <line key={venue} x1={dotX} y1={dotY} x2={x} y2={y} stroke={C.slate} strokeOpacity={0.35} />
        ) : null;
      })}
      <g ref={textGroup}>
        {labels.map(({ venue, name, slot }) => (
          <text key={venue} visibility={slot ? undefined : "hidden"} transform={slot && `translate(${slot.x} ${slot.y})`}
            textAnchor="middle" dominantBaseline="central" className="num" fontSize={11} fontWeight={600}
            fill={C.ink} stroke={C.paper} strokeWidth={3} strokeLinejoin="round" paintOrder="stroke">
            {name}
          </text>
        ))}
      </g>
  </g>;
}

function PitchDnaQuadrant({ rows, era }: { rows: GroundRow[]; era: GroundEra }) {
  const [mode, setMode] = useState<"scoring" | "economy">("scoring");
  const economy = mode === "economy";
  const xLabel = economy ? "Pace economy" : "Avg first-innings score";
  const yLabel = economy ? "Spin economy" : "Chase win %";
  const maxMatches = Math.max(1, ...rows.map(ground => ground.matches));
  const points: PitchPoint[] = rows.flatMap(ground => {
    const x = economy ? ground.pace_economy : ground.avg_first_innings_score;
    const y = economy ? ground.spin_economy : ground.chase_win_pct;
    return isNum(x) && isNum(y) ? [{ x, y, r: 4.5 + 4 * ground.matches / maxMatches, ground }] : [];
  });
  const economyValues = economy && points.length ? points.flatMap(point => [point.x, point.y]) : [0, 10];
  const rateMin = Math.max(0, Math.floor((Math.min(...economyValues) - 0.2) * 2) / 2);
  const rateMax = Math.ceil((Math.max(...economyValues) + 0.2) * 2) / 2;
  const rates: [number, number] = [rateMin, rateMax];
  const axisX: [number | string, number | string] = economy ? rates : ["dataMin - 8", "dataMax + 8"];
  const chaseValues = points.map(point => point.y);
  const axisY: [number, number] = economy ? rates : [
    Math.max(20, Math.floor((Math.min(50, ...chaseValues) - 8) / 5) * 5),
    Math.min(85, Math.ceil((Math.max(50, ...chaseValues) + 8) / 5) * 5),
  ];
  return <Card className="min-w-0">
    <SectionTitle title="Pitch DNA quadrant" subtitle={economy ? "Below the diagonal, spin concedes fewer runs per over." : "Above the 50% line, chasing sides win more often."}
      right={<Segmented ariaLabel="Venue quadrant metric" size="sm" value={mode} onChange={setMode} options={[{ value: "scoring", label: "Scoring vs chase bias" }, { value: "economy", label: "Pace vs spin economy" }]} />} />
    {points.length ? <div className="min-w-0">
      <div className="flex justify-between px-1 text-xs text-muted"><span>{yLabel}</span><span>Select a venue to open its profile</span></div>
      <ResponsiveContainer width="100%" height={290}>
        <ScatterChart margin={{ top: 10, right: 16, bottom: 5, left: 0 }}>
          <CartesianGrid stroke={C.grid} />
          <XAxis {...axisProps} name={xLabel} dataKey="x" type="number" domain={axisX} tickFormatter={v => fmtNum(Number(v), economy ? 1 : 0)} />
          <YAxis {...axisProps} name={yLabel} dataKey="y" type="number" domain={axisY} width={43} tickFormatter={v => economy ? fmtNum(Number(v), 1) : fmtPct(Number(v), 0)} />
          {economy
            ? <ReferenceLine segment={[{ x: rateMin, y: rateMin }, { x: rateMax, y: rateMax }]} stroke={C.baseline} strokeDasharray="5 4" />
            : <ReferenceLine y={50} stroke={C.baseline} strokeDasharray="5 4" />}
          <Tooltip {...tooltipProps} content={({ active, payload }) => {
            const point = payload?.[0]?.payload as typeof points[number] | undefined;
            if (!active || !point) return null;
            return <div className="rounded-lg border border-hair bg-paper p-3 text-xs shadow-sm">
              <p className="mb-1 font-semibold text-ink">{point.ground.venue_canonical}</p>
              <p>{xLabel} <strong className="num">{fmtNum(point.x, economy ? 2 : 0)}</strong></p>
              <p>{yLabel} <strong className="num">{economy ? fmtNum(point.y, 2) : fmtPct(point.y, 1)}</strong></p>
              <p className="num text-muted">{fmtInt(point.ground.matches)} matches</p>
            </div>;
          }} />
          <Scatter data={points} fill={C.turf} isAnimationActive={false} className="cursor-pointer"
            shape={({ cx, cy, payload }) => <circle cx={cx} cy={cy} r={(payload as PitchPoint).r} fill={C.turf} fillOpacity={0.78} stroke={C.paper} />}
            onClick={point => navigate("grounds", [(point.payload as typeof points[number]).ground.venue_canonical], { era })} />
          <ZIndexLayer zIndex={DefaultZIndexes.scatter + 1}><PitchLabels points={points} /></ZIndexLayer>
        </ScatterChart>
      </ResponsiveContainer>
      <p className="text-center text-xs text-muted">{xLabel}</p>
    </div> : <EmptyState title="No venues have both measures in this selection" />}
  </Card>;
}

function PctCell({ v }: { v: number | null | undefined }) {
  if (!isNum(v)) return <>—</>;
  const tone = v >= 55 ? "text-turf font-semibold" : v <= 45 ? "text-crimson font-semibold" : "text-ink";
  return <span className={tone}>{fmtPct(v, 0)}</span>;
}

function GroundDetailView({ venue, era, setEra }: { venue: string; era: GroundEra; setEra: (e: GroundEra) => void }) {
  const detail = useAsync((s) => api.ground(venue, era, s), `${venue}|${era}`);
  // A ground with no matches in the chosen era answers 404; offer the way back instead of a dead end.
  const emptyEra = detail.error instanceof ApiError && detail.error.kind === "not_found" && era !== "all";
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <a href={href("grounds", [], { era })} className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-muted hover:text-ink">
          <ArrowLeft size={15} /> All grounds
        </a>
        <EraToggle era={era} setEra={setEra} />
      </div>
      {emptyEra ? (
        <EmptyState
          icon={<History size={22} />}
          title="No IPL matches here in this era"
          hint={
            <button onClick={() => setEra("all")} className="mt-1 font-semibold text-turf hover:underline">
              Show all-time instead
            </button>
          }
        />
      ) : detail.error != null && !detail.data ? (
        <ErrorBanner error={detail.error} onRetry={detail.reload} />
      ) : (
      <AsyncBlock
        state={{ ...detail, error: null }}
        skeleton={
          <div className="space-y-5">
            <Card>
              <Skeleton className="h-8 w-80" />
              <div className="mt-5 grid grid-cols-2 gap-4 md:grid-cols-5">
                {Array.from({ length: 5 }, (_, i) => (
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
        {(d) => <GroundBody d={d} era={era} />}
      </AsyncBlock>
      )}
    </div>
  );
}

function GroundBody({ d, era }: { d: GroundDetail; era: GroundEra }) {
  const g = d.ground;
  const [name, ...cityParts] = g.venue_canonical.split(",");
  const chase = g.chase_win_pct;
  const bias = isNum(chase) ? (chase >= 55 ? "Chasing ground" : chase <= 45 ? "Defending ground" : "Balanced") : null;

  const seasons = [...d.season_trend].sort((a, b) => a.season - b.season);

  const phaseData = useMemo(() => {
    const byInn = d.phase_scoring.some((p) => isNum(p.innings));
    return PHASES.map((ph) => {
      const rows = d.phase_scoring.filter((p) => p.phase === ph);
      if (!byInn) return { phase: ph, all: rows[0]?.run_rate ?? null };
      return { phase: ph, inn1: rows.find((r) => Number(r.innings) === 1)?.run_rate ?? null, inn2: rows.find((r) => Number(r.innings) === 2)?.run_rate ?? null };
    }).filter((r) => Object.values(r).some((v) => isNum(v)));
  }, [d.phase_scoring]);
  const phaseByInn = phaseData.some((r) => "inn1" in r);

  const pace = d.pace_vs_spin.find((r) => r.bowling_category === "Pace");
  const spin = d.pace_vs_spin.find((r) => r.bowling_category === "Spin");
  const paceEconomy = pace?.economy ?? g.pace_economy;
  const spinEconomy = spin?.economy ?? g.spin_economy;
  const economyMax = Math.max(10, Math.ceil(Math.max(paceEconomy ?? 0, spinEconomy ?? 0)));
  const before = d.era_comparison?.pre_impact?.chase_win_pct;
  const after = d.era_comparison?.impact_sub?.chase_win_pct;
  const tossField = g.toss_field_pct;

  return (
    <>
      <Card className="profile-header relative overflow-hidden">
        <div className="grid items-center gap-4 sm:grid-cols-[minmax(0,1fr)_minmax(270px,43%)]">
        <div className="relative flex flex-wrap items-start justify-between gap-4">
          <div>
            <div className="eyebrow">Ground profile</div>
            <h1 className="editorial-heading mt-1 text-[clamp(2rem,3.5vw,3.1rem)]">{name}</h1>
            <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[13px] text-muted">
              <MapPin size={13} /> {g.city ?? cityParts.join(",").trim()}
              {isNum(g.first_season) && isNum(g.last_season) && (
                <Pill className="ml-1">
                  {g.first_season}–{g.last_season}
                </Pill>
              )}
            </div>
          </div>
          {bias && <Pill tone={bias === "Chasing ground" ? "turf" : bias === "Defending ground" ? "crimson" : "slate"} className="px-3 py-1 text-xs">{bias}</Pill>}
        </div>
        <div className="mx-auto w-full max-w-md overflow-hidden rounded-xl">
          <PitchIllustration venueName={name} parScore={g.avg_first_innings_score ?? g.avg_first_innings} chaseWinPct={chase}
            tossFieldPct={tossField} spinAdvantage={isNum(g.spin_vs_pace_did_rpo) ? -g.spin_vs_pace_did_rpo : null}
            matches={g.matches} eraLabel={ERA_OPTIONS.find(option => option.value === era)?.label ?? "All seasons"} />
        </div>
        </div>
        <div className="mt-4 flex flex-wrap gap-2">
          <a className="cc-action" href={href("matches", [], { ground: g.venue_canonical,
            season_from: era === "impact_sub" ? IMPACT_SUB_START : undefined, season_to: era === "pre_impact" ? IMPACT_SUB_START - 1 : undefined,
          })}>Matches at this ground →</a>
          <a className="cc-action" href={href("simulator", [], { venue: g.venue_canonical, era: era === "all" ? "all_time" : era === "pre_impact" ? "pre_impact_sub" : era })}>Simulate at this ground →</a>
          <a className="cc-action" href={href("war-room", [], { venue: g.venue_canonical, era: era === "all" ? "all_time" : era === "pre_impact" ? "pre_impact_sub" : era })}>Open in War Room →</a>
        </div>
        {(isNum(before) && isNum(after) || isNum(tossField)) && <div className="mt-4 grid gap-2 text-sm sm:grid-cols-2">
          {isNum(before) && isNum(after) && <p className="rounded-lg border border-turf/20 bg-turf-soft/60 px-3 py-2 font-semibold text-turf-strong">
            Chase wins <strong className="num">{fmtPct(before, 0)} → {fmtPct(after, 0)}</strong> across the Impact Sub rule change
          </p>}
          {isNum(tossField) && <p className="rounded-lg border border-hair bg-chalk px-3 py-2 font-semibold text-ink-soft">
            <strong className="num">{fmtPct(tossField, 0)}</strong> of toss winners chose to field
          </p>}
        </div>}
        <div className="relative mt-6 grid grid-cols-2 gap-5 border-t border-hair pt-5 sm:grid-cols-3 lg:grid-cols-6">
          <Stat label="Matches" value={fmtInt(g.matches)} />
          <Stat label="Avg 1st innings" value={fmtNum(g.avg_first_innings_score, 0)} sub="par-ish total" />
          <Stat label="Chase win %" value={fmtPct(chase, 0)} accent={isNum(chase) ? (chase >= 55 ? "turf" : chase <= 45 ? "crimson" : undefined) : undefined} />
          <Stat label="Toss → field" value={fmtPct(g.toss_field_pct, 0)} sub="of toss winners" />
          <Stat label="Pace economy" value={fmtNum(pace?.economy ?? g.pace_economy, 2)} />
          <Stat label="Spin economy" value={fmtNum(spin?.economy ?? g.spin_economy, 2)} />
        </div>
        {isNum(chase) && (
          <div className="relative mt-5">
            <div className="mb-1 flex justify-between text-[11px] font-semibold text-muted">
              <span>Defending side wins {fmtPct(100 - chase, 0)}</span>
              <span>Chasing side wins {fmtPct(chase, 0)}</span>
            </div>
            <div className="flex h-2.5 overflow-hidden rounded-full">
              <div className="h-full bg-crimson/80" style={{ width: `${100 - chase}%` }} />
              <div className="h-full bg-turf" style={{ width: `${chase}%` }} />
            </div>
          </div>
        )}
      </Card>

      {d.era_comparison && (d.era_comparison.pre_impact || d.era_comparison.impact_sub) && <EraComparisonCard c={d.era_comparison} />}

      <PitchEvolutionStudio seasons={seasons} />

      <div className="grid items-start gap-5 lg:grid-cols-2">
        <Card>
          <SectionTitle
            title="Phase-wise run rate"
            subtitle="Runs per over in each phase."
            right={phaseByInn ? <ChartLegend items={[{ label: "1st innings", color: C.turf }, { label: "2nd innings", color: C.amber }]} /> : undefined}
          />
          {phaseData.length === 0 ? (
            <EmptyState title="No phase data" />
          ) : (
            <ResponsiveContainer width="100%" height={260}>
              <BarChart data={phaseData} margin={{ top: 8, right: 8, bottom: 0, left: 4 }}>
                <CartesianGrid vertical={false} stroke={C.grid} />
                <XAxis dataKey="phase" {...axisProps} tick={{ ...axisProps.tick, fontFamily: "Plus Jakarta Sans", fontSize: 12 }} />
                <YAxis {...axisProps} width="auto" />
                <Tooltip {...tooltipProps} formatter={(v, n) => [fmtNum(Number(v), 2), n === "inn1" ? "1st innings" : n === "inn2" ? "2nd innings" : "Run rate"]} />
                {phaseByInn ? (
                  <>
                    <Bar dataKey="inn1" fill={C.turf} radius={[5, 5, 0, 0]} isAnimationActive={false} />
                    <Bar dataKey="inn2" fill={C.amber} radius={[5, 5, 0, 0]} isAnimationActive={false} />
                  </>
                ) : (
                  <Bar dataKey="all" fill={C.turf} radius={[5, 5, 0, 0]} barSize={48} isAnimationActive={false} />
                )}
              </BarChart>
            </ResponsiveContainer>
          )}
        </Card>
        <Card>
          <SectionTitle title="Pace vs spin" subtitle="Raw economy reflects which overs each style bowled." />
          <div className="mb-3 rounded-lg border border-hair bg-chalk p-3 text-sm text-ink-soft">
            <strong className="text-ink">Matched spin–pace gap <span className="num">{fmtSigned(g.spin_vs_pace_did_rpo, 2, " RPO")}</span></strong>
            <p className="mt-1 text-xs text-muted">Change in the spin-minus-pace gap compared with other venues in the same phases and seasons. A negative gap favours spin.</p>
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <PaceSpinCard label="Pace" color={C.pace} r={pace} economy={paceEconomy} sr={pace?.strike_rate ?? g.pace_strike_rate} scaleMax={economyMax} />
            <PaceSpinCard label="Spin" color={C.spin} r={spin} economy={spinEconomy} sr={spin?.strike_rate ?? g.spin_strike_rate} scaleMax={economyMax} />
          </div>
        </Card>
      </div>

      <div className="grid gap-5 lg:grid-cols-2">
        <TopPlayers title="Top batters here" rows={d.top_batters} kind="bat" />
        <TopPlayers title="Top bowlers here" rows={d.top_bowlers} kind="bowl" />
      </div>
    </>
  );
}

function EraBlockCol({ title, b, tone }: { title: string; b: GroundEraBlock | null; tone: "slate" | "turf" }) {
  return (
    <div className={cx("rounded-xl border p-4", tone === "turf" ? "border-turf/25 bg-turf-soft/40" : "border-hair bg-chalk")}>
      <div className="flex items-center justify-between">
        <span className={cx("text-[11px] font-semibold uppercase tracking-wider", tone === "turf" ? "text-turf" : "text-muted")}>{title}</span>
        {b && <span className="num text-[11px] text-muted">{b.seasons} · {fmtInt(b.matches)} matches</span>}
      </div>
      {!b ? (
        <div className="mt-3 text-sm text-muted">No matches in this era.</div>
      ) : (
        <div className="mt-3 grid grid-cols-2 gap-x-4 gap-y-3 sm:grid-cols-3">
          <MiniStat label="Ground RPO" value={fmtNum(b.overall_rpo, 2)} />
          <MiniStat label="League RPO" value={fmtNum(b.league_rpo, 2)} />
          <MiniStat label="vs League" value={<RpoVsLeagueBadge v={b.rpo_vs_league} className="text-[13px]" />} />
          <MiniStat label="Avg 1st inns" value={fmtNum(b.avg_first_innings, 0)} />
          <MiniStat label="Chase win %" value={fmtPct(b.chase_win_pct, 0)} />
          <MiniStat label="Pace / spin econ" value={`${fmtNum(b.pace_econ, 2)} / ${fmtNum(b.spin_econ, 2)}`} />
        </div>
      )}
    </div>
  );
}

function MiniStat({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div>
      <div className="text-[10.5px] font-semibold uppercase tracking-wider text-muted">{label}</div>
      <div className="num mt-0.5 text-[17px] font-semibold text-ink">{value}</div>
    </div>
  );
}

function EraComparisonCard({ c }: { c: GroundEraComparison }) {
  const rel = c.relative_pitch_shift;
  const verdict = !isNum(rel)
    ? null
    : rel >= 0.15
      ? "Plays flatter than the rest of the league did after the rule change"
      : rel <= -0.15
        ? "Held back relative to the league after the rule change"
        : "Moved in step with the league";
  return (
    <Card>
      <SectionTitle
        icon={<History size={16} />}
        title="Pre-Impact vs Impact Sub era"
        subtitle="Raw shift is how much faster runs come here now. Relative shift strips out the league-wide jump, so it shows whether the ground itself changed."
      />
      <div className="grid gap-4 lg:grid-cols-[1fr_auto_1fr]">
        <EraBlockCol title="Pre-Impact Sub" b={c.pre_impact} tone="slate" />
        <div className="flex flex-row items-center justify-center gap-6 lg:flex-col lg:gap-4 lg:px-2">
          <div className="text-center">
            <div className="text-[10.5px] font-semibold uppercase tracking-wider text-muted">Raw RPO shift</div>
            <div className={cx("num mt-0.5 text-2xl font-bold", isNum(c.rpo_shift) && c.rpo_shift > 0 ? "text-amber" : "text-ink")}>{fmtSigned(c.rpo_shift, 2)}</div>
          </div>
          <ArrowRight size={18} className="hidden text-muted lg:block lg:rotate-0" />
          <div className="text-center">
            <div className="text-[10.5px] font-semibold uppercase tracking-wider text-muted">Relative pitch shift</div>
            <div className={cx("num mt-0.5 text-2xl font-bold", !isNum(rel) ? "text-ink" : rel >= 0.15 ? "text-turf" : rel <= -0.15 ? "text-crimson" : "text-ink")}>{fmtSigned(rel, 2)}</div>
          </div>
        </div>
        <EraBlockCol title="Impact Sub Era" b={c.impact_sub} tone="turf" />
      </div>
      {verdict && <p className="mt-4 text-[13px] text-ink-soft">{verdict}.</p>}
    </Card>
  );
}

function PitchEvolutionStudio({ seasons }: { seasons: GroundDetail["season_trend"] }) {
  const [view, setView] = useState<"rate" | "relative" | "totals">("rate");
  const relative = view === "relative";
  const totals = view === "totals";
  const data = seasons.filter(season => relative ? isNum(season.rpo_vs_league) : totals
    ? isNum(season.avg_first_innings_score) || isNum(season.avg_second_innings_score)
    : isNum(season.run_rate) || isNum(season.league_rpo));
  const showRule = data.length > 1 && data[0].season <= IMPACT_SUB_START && data[data.length - 1].season >= IMPACT_SUB_START;
  const secondInnings = totals && data.some(season => isNum(season.avg_second_innings_score));
  const lines = totals ? [
    { key: "avg_first_innings_score", label: "First innings", color: C.turf },
    ...(secondInnings ? [{ key: "avg_second_innings_score", label: "Second innings", color: C.amber }] : []),
  ] : [{ key: "run_rate", label: "This ground", color: C.turf }, { key: "league_rpo", label: "League", color: C.slate, dashed: true }];
  return <Card className="min-w-0">
    <SectionTitle icon={<TrendingUp size={16} />} title="Pitch evolution studio"
      subtitle={relative ? "Ground runs per over minus the league rate for the same season." : totals ? "Average innings totals at this ground in each season." : "Ground runs per over compared with the IPL rate in each season."}
      right={<Segmented ariaLabel="Venue chart view" size="sm" value={view} onChange={setView} options={[
        { value: "rate", label: "Ground vs league" }, { value: "relative", label: "Relative RPO" }, { value: "totals", label: "Innings totals" },
      ]} />} />
    {data.length ? <>
      <ChartLegend items={relative ? [{ label: "Above league RPO", color: C.turf }, { label: "Below league RPO", color: C.crimson }] : lines} />
      <ResponsiveContainer width="100%" height={250}>
        <ComposedChart key={view} data={data} margin={{ top: 20, right: 12, bottom: 0, left: 4 }}>
          <CartesianGrid vertical={false} stroke={C.grid} />
          <XAxis dataKey="season" {...axisProps} />
          <YAxis {...axisProps} width="auto" domain={["auto", "auto"]} tickFormatter={value => relative ? fmtSigned(Number(value), 1) : String(value)} />
          <Tooltip {...tooltipProps} labelFormatter={value => `Season ${value}`}
            formatter={(value, name) => [relative ? fmtSigned(Number(value), 2) : fmtNum(Number(value), totals ? 0 : 2), String(name)]} />
          {showRule && <ReferenceLine x={IMPACT_SUB_START} stroke={C.amber} strokeDasharray="4 4" label={{ value: "Impact Sub", position: "top", fill: C.amber, fontSize: 11 }} />}
          {relative ? <><ReferenceLine y={0} stroke={C.baseline} />
            <Bar name="vs league RPO" dataKey="rpo_vs_league" radius={[3, 3, 0, 0]} isAnimationActive={false}>
              {data.map(season => <Cell key={season.season} fill={(season.rpo_vs_league ?? 0) >= 0 ? C.turf : C.crimson} />)}
            </Bar>
          </> : lines.map(line => <Line key={line.key} name={line.label} dataKey={line.key} stroke={line.color}
            strokeWidth={line.dashed ? 1.75 : 2.5} strokeDasharray={line.dashed ? "5 4" : undefined}
            dot={line.dashed ? false : { r: 3, fill: line.color }} connectNulls isAnimationActive={false} />)}
        </ComposedChart>
      </ResponsiveContainer>
    </> : <EmptyState title="No season data for this view" />}
  </Card>;
}

function PaceSpinCard({ label, color, r, economy, sr, scaleMax }: { label: string; color: string; r?: GroundPaceSpin; economy?: number | null; sr?: number | null; scaleMax: number }) {
  return (
    <div className="rounded-xl border border-hair p-4" style={{ borderLeft: `4px solid ${color}` }}>
      <div className="flex items-center justify-between">
        <span className="text-[11px] font-semibold uppercase tracking-wider text-muted">{label}</span>
        {isNum(r?.share_of_overs_pct) && <span className="num text-[11px] text-muted">{fmtPct(r.share_of_overs_pct, 0)} of overs</span>}
      </div>
      <div className="num mt-1 text-[26px] font-semibold leading-none" style={{ color }}>
        {fmtNum(economy, 2)}
        <span className="ml-1 font-sans text-xs font-medium text-muted">econ</span>
      </div>
      {isNum(economy) && <div className="mt-3 h-2 overflow-hidden rounded-full bg-grid" aria-hidden="true"><div className="h-full rounded-full" style={{ width: `${100 * economy / scaleMax}%`, background: color }} /></div>}
      <div className="num mt-1.5 text-xs text-muted">
        {fmtNum(sr)} balls/wkt{isNum(r?.wickets) ? ` · ${fmtInt(r.wickets)} wkts` : ""}
        {isNum(r?.dot_pct) ? ` · dot ${fmtPct(r.dot_pct, 0)}` : ""}
      </div>
    </div>
  );
}

function TopPlayers({ title, rows, kind }: { title: string; rows: GroundTopPlayer[]; kind: "bat" | "bowl" }) {
  const cols: Column<GroundTopPlayer>[] =
    kind === "bat"
      ? [
          { key: "p", label: "Batter", sortValue: (r) => r.display_name || r.full_name || r.name, render: (r) => <span className="font-semibold text-ink">{r.display_name || r.full_name || r.name}</span> },
          { key: "inn", label: "Inns", align: "right", sortValue: (r) => r.innings ?? r.matches, render: (r) => fmtInt(r.innings ?? r.matches) },
          { key: "runs", label: "Runs", align: "right", sortValue: (r) => r.runs, render: (r) => <span className="font-semibold">{fmtInt(r.runs)}</span> },
          { key: "avg", label: "Avg", align: "right", sortValue: (r) => r.average, render: (r) => fmtNum(r.average) },
          { key: "sr", label: "SR", align: "right", sortValue: (r) => r.strike_rate, render: (r) => <span className="text-turf">{fmtNum(r.strike_rate)}</span> },
        ]
      : [
          { key: "p", label: "Bowler", sortValue: (r) => r.display_name || r.full_name || r.name, render: (r) => <span className="font-semibold text-ink">{r.display_name || r.full_name || r.name}</span> },
          { key: "inn", label: "Inns", align: "right", sortValue: (r) => r.innings ?? r.matches, render: (r) => fmtInt(r.innings ?? r.matches) },
          { key: "w", label: "Wkts", align: "right", sortValue: (r) => r.wickets, render: (r) => <span className="font-semibold">{fmtInt(r.wickets)}</span> },
          { key: "avg", label: "Avg", align: "right", sortValue: (r) => r.average, render: (r) => fmtNum(r.average) },
          { key: "econ", label: "Econ", align: "right", sortValue: (r) => r.economy, render: (r) => <span className="text-turf">{fmtNum(r.economy, 2)}</span> },
        ];
  return (
    <Card>
      <SectionTitle icon={<Trophy size={16} />} title={title} subtitle="Click a player to open their profile." />
      {rows.length === 0 ? (
        <EmptyState title="No players listed" />
      ) : (
        <DataTable rows={rows} columns={cols} rowKey={(r) => r.player_id} initialSort={kind === "bat" ? "runs" : "w"} onRowClick={(r) => navigate("players", [r.player_id])} dense />
      )}
    </Card>
  );
}

