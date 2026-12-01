import { useMemo, useState, type ReactNode } from "react";
import { Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ArrowLeft, ArrowRight, History, MapPin, Search, TrendingUp, Trophy } from "lucide-react";
import { AsyncBlock, C, Card, ChartLegend, DataTable, EmptyState, ErrorBanner, PageHeader, Pill, SectionTitle, Segmented, Skeleton, SkeletonCard, SkeletonRows, Stat, axisProps, cx, inputCls, tooltipProps, type Column } from "../components/ui";
import { ApiError, api } from "../lib/api";
import { fmtInt, fmtNum, fmtPct, fmtSigned, isNum } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { href, navigate, type Route } from "../lib/router";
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
  const [era, setEraState] = useState<GroundEra>(() => parseEra(route.query.get("era")));
  // Keep the era in the URL so a shared link opens on the same era, without a
  // hashchange (which would scroll to the top on every toggle).
  const setEra = (e: GroundEra) => {
    setEraState(e);
    window.history.replaceState(null, "", href("grounds", venue ? [venue] : [], { era: e === "all" ? undefined : e }));
  };
  return venue ? <GroundDetailView key={venue} venue={venue} era={era} setEra={setEra} /> : <GroundDirectory era={era} setEra={setEra} />;
}

function EraToggle({ era, setEra }: { era: GroundEra; setEra: (e: GroundEra) => void }) {
  return <Segmented size="sm" value={era} onChange={setEra} options={ERA_OPTIONS} />;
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
        <span className="flex items-center gap-2.5">
          <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-turf-soft text-turf">
            <MapPin size={13} />
          </span>
          <span>
            <span className="block font-semibold text-ink">{r.venue_canonical.split(",")[0]}</span>
            <span className="block text-[11px] text-muted">{r.city ?? r.venue_canonical.split(",").slice(1).join(",").trim()}</span>
          </span>
        </span>
      ),
    },
    { key: "matches", label: "Matches", align: "right", sortValue: (r) => r.matches, render: (r) => fmtInt(r.matches) },
    { key: "avg1", label: "Avg 1st inns", align: "right", sortValue: (r) => r.avg_first_innings_score, render: (r) => <span className="font-semibold text-ink">{fmtNum(r.avg_first_innings_score, 0)}</span> },
    { key: "rpo", label: "Overall RPO", align: "right", sortValue: (r) => r.overall_rpo, render: (r) => fmtNum(r.overall_rpo, 2) },
    { key: "vsl", label: "vs League", align: "right", sortValue: (r) => r.rpo_vs_league, render: (r) => <RpoVsLeagueBadge v={r.rpo_vs_league} /> },
    { key: "chase", label: "Chase win %", align: "right", sortValue: (r) => r.chase_win_pct, render: (r) => <PctCell v={r.chase_win_pct} /> },
    { key: "toss", label: "Toss → field %", align: "right", sortValue: (r) => r.toss_field_pct, render: (r) => fmtPct(r.toss_field_pct, 0) },
    { key: "pace", label: "Pace econ", align: "right", sortValue: (r) => r.pace_economy, render: (r) => <span style={{ color: C.pace }}>{fmtNum(r.pace_economy, 2)}</span> },
    { key: "spin", label: "Spin econ", align: "right", sortValue: (r) => r.spin_economy, render: (r) => <span style={{ color: C.spin }}>{fmtNum(r.spin_economy, 2)}</span> },
    {
      key: "edge",
      label: "Cheaper",
      align: "right",
      sortValue: (r) => (isNum(r.pace_economy) && isNum(r.spin_economy) ? r.pace_economy - r.spin_economy : null),
      render: (r) =>
        isNum(r.pace_economy) && isNum(r.spin_economy) ? (
          <span className={cx("rounded px-1.5 py-0.5 font-sans text-[11px] font-semibold", r.spin_economy < r.pace_economy ? "bg-amber-soft text-amber" : "bg-turf-soft text-turf")}>
            {r.spin_economy < r.pace_economy ? "Spin" : "Pace"} by {Math.abs(r.pace_economy - r.spin_economy).toFixed(2)}
          </span>
        ) : (
          "—"
        ),
    },
  ];

  return (
    <div>
      <PageHeader
        eyebrow="Grounds"
        title="Venue intelligence"
        subtitle="How each IPL ground plays: par scores, chasing bias, what captains do at the toss, and whether pace or spin goes for less. 'vs League' is the ground's runs per over minus the league's in the same seasons, so a ground isn't flattered by hosting high-scoring years."
      />
      <Card className="mb-4">
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <span className="text-[11px] font-semibold uppercase tracking-wider text-muted">Era</span>
          <EraToggle era={era} setEra={setEra} />
        </div>
        <div className="flex flex-wrap items-end gap-3">
          <label className="relative min-w-[220px] flex-1">
            <Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-muted" />
            <input className={inputCls + " pl-8"} placeholder="Filter grounds or cities…" value={q} onChange={(e) => setQ(e.target.value)} />
          </label>
          <div className="flex items-center gap-2 text-xs text-ink-soft">
            <span className="font-semibold uppercase tracking-wider text-muted">Min matches</span>
            {[1, 10, 25].map((n) => (
              <button key={n} onClick={() => setMinMatches(n)} className={cx("rounded-md border px-2.5 py-1 font-semibold", minMatches === n ? "border-ink bg-ink text-white" : "border-hair bg-white")}>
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
            <DataTable
              rows={rows}
              columns={cols}
              rowKey={(r) => r.venue_canonical}
              initialSort="matches"
              onRowClick={(r) => navigate("grounds", [r.venue_canonical], { era: era === "all" ? undefined : era })}
            />
          );
        }}
      </AsyncBlock>
    </div>
  );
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
        <a href={href("grounds", [], { era: era === "all" ? undefined : era })} className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-muted hover:text-ink">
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
        {(d) => <GroundBody d={d} />}
      </AsyncBlock>
      )}
    </div>
  );
}

function GroundBody({ d }: { d: GroundDetail }) {
  const g = d.ground;
  const [name, ...cityParts] = g.venue_canonical.split(",");
  const chase = g.chase_win_pct;
  const bias = isNum(chase) ? (chase >= 55 ? "Chasing ground" : chase <= 45 ? "Defending ground" : "Balanced") : null;

  const seasons = [...d.season_trend].sort((a, b) => a.season - b.season);
  const hasSecond = seasons.some((s) => isNum(s.avg_second_innings_score));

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
  const psData = [
    { metric: "Economy", Pace: pace?.economy ?? g.pace_economy ?? null, Spin: spin?.economy ?? g.spin_economy ?? null },
    { metric: "Strike rate (balls/wkt)", Pace: pace?.strike_rate ?? g.pace_strike_rate ?? null, Spin: spin?.strike_rate ?? g.spin_strike_rate ?? null },
    ...(isNum(pace?.average) || isNum(spin?.average) ? [{ metric: "Average", Pace: pace?.average ?? null, Spin: spin?.average ?? null }] : []),
  ];

  return (
    <>
      <Card className="relative overflow-hidden">
        <div className="pointer-events-none absolute -right-10 -top-20 h-56 w-56 rounded-full bg-turf-soft opacity-70 blur-2xl" />
        <div className="relative flex flex-wrap items-start justify-between gap-4">
          <div>
            <div className="text-[11px] font-semibold uppercase tracking-[0.16em] text-turf">Ground profile</div>
            <h1 className="mt-1 text-[28px] font-extrabold leading-tight tracking-tight">{name}</h1>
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

      <div className="grid gap-5 lg:grid-cols-2">
        <Card>
          <SectionTitle title="Season scoring trend" subtitle="Average innings totals per season at this ground." />
          {seasons.length === 0 ? (
            <EmptyState title="No season data" />
          ) : (
            <ResponsiveContainer width="100%" height={260}>
              <LineChart data={seasons} margin={{ top: 8, right: 8, bottom: 0, left: 4 }}>
                <CartesianGrid vertical={false} stroke={C.grid} />
                <XAxis dataKey="season" {...axisProps} />
                <YAxis {...axisProps} width="auto" domain={["auto", "auto"]} />
                <Tooltip {...tooltipProps} formatter={(v, n) => [fmtNum(Number(v), 0), n === "avg_first_innings_score" ? "1st innings" : "2nd innings"]} />
                <Legend verticalAlign="top" height={26} iconType="plainline" formatter={(v) => <span className="text-xs text-ink-soft">{v === "avg_first_innings_score" ? "1st innings" : "2nd innings"}</span>} />
                <Line type="monotone" dataKey="avg_first_innings_score" stroke={C.turf} strokeWidth={2.5} dot={{ r: 3, fill: C.turf }} connectNulls isAnimationActive={false} />
                {hasSecond && <Line type="monotone" dataKey="avg_second_innings_score" stroke={C.amber} strokeWidth={2} dot={{ r: 3, fill: C.amber }} connectNulls isAnimationActive={false} />}
              </LineChart>
            </ResponsiveContainer>
          )}
        </Card>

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
      </div>

      <Card>
        <SectionTitle title="Pace vs spin" subtitle="Lower economy and lower balls-per-wicket favour the bowler." right={<ChartLegend items={[{ label: "Pace", color: C.pace }, { label: "Spin", color: C.spin }]} />} />
        <div className="grid gap-5 lg:grid-cols-[320px_1fr]">
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-1">
            <PaceSpinCard label="Pace" color={C.pace} r={pace} economy={pace?.economy ?? g.pace_economy} sr={pace?.strike_rate ?? g.pace_strike_rate} />
            <PaceSpinCard label="Spin" color={C.spin} r={spin} economy={spin?.economy ?? g.spin_economy} sr={spin?.strike_rate ?? g.spin_strike_rate} />
          </div>
          <ResponsiveContainer width="100%" height={240}>
            <BarChart data={psData} margin={{ top: 8, right: 8, bottom: 0, left: 4 }}>
              <CartesianGrid vertical={false} stroke={C.grid} />
              <XAxis dataKey="metric" {...axisProps} tick={{ ...axisProps.tick, fontFamily: "Plus Jakarta Sans", fontSize: 12 }} />
              <YAxis {...axisProps} width="auto" />
              <Tooltip {...tooltipProps} formatter={(v, n) => [fmtNum(Number(v), 2), String(n)]} />
              <Bar dataKey="Pace" fill={C.pace} radius={[5, 5, 0, 0]} isAnimationActive={false} />
              <Bar dataKey="Spin" fill={C.spin} radius={[5, 5, 0, 0]} isAnimationActive={false} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </Card>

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
  const data = seasons.filter((s) => isNum(s.run_rate) || isNum(s.league_rpo));
  const rel = seasons.filter((s) => isNum(s.rpo_vs_league));
  const years = data.map((s) => s.season);
  const showRule = years.length > 0 && Math.min(...years) <= IMPACT_SUB_START && Math.max(...years) >= IMPACT_SUB_START;
  if (data.length === 0) return null;
  return (
    <Card>
      <SectionTitle
        icon={<TrendingUp size={16} />}
        title="Pitch Evolution Studio"
        subtitle="Has the ground changed, or has the whole league? The left chart puts its runs per over beside the league's each season; the right shows the gap."
      />
      <div className="grid gap-5 lg:grid-cols-2">
        <div>
          <div className="mb-2 flex items-center justify-between">
            <span className="text-[12px] font-semibold text-ink-soft">Ground RPO vs season league RPO</span>
            <ChartLegend items={[{ label: "This ground", color: C.turf }, { label: "League", color: C.slate, dashed: true }]} />
          </div>
          <ResponsiveContainer width="100%" height={250}>
            <LineChart data={data} margin={{ top: 18, right: 12, bottom: 0, left: 4 }}>
              <CartesianGrid vertical={false} stroke={C.grid} />
              <XAxis dataKey="season" type="number" domain={["dataMin", "dataMax"]} allowDecimals={false} tickCount={Math.min(data.length, 10)} {...axisProps} />
              <YAxis {...axisProps} width="auto" domain={["auto", "auto"]} />
              <Tooltip {...tooltipProps} labelFormatter={(l) => `Season ${l}`} formatter={(v, n) => [fmtNum(Number(v), 2), n === "run_rate" ? "Ground RPO" : "League RPO"]} />
              {showRule && <ReferenceLine x={IMPACT_SUB_START} stroke={C.amber} strokeDasharray="4 4" label={{ value: "Impact Sub", position: "top", fill: C.amber, fontSize: 11, fontWeight: 600 }} />}
              <Line type="monotone" dataKey="league_rpo" stroke={C.slate} strokeWidth={1.75} strokeDasharray="5 4" dot={false} connectNulls isAnimationActive={false} />
              <Line type="monotone" dataKey="run_rate" stroke={C.turf} strokeWidth={2.5} dot={{ r: 3, fill: C.turf }} connectNulls isAnimationActive={false} />
            </LineChart>
          </ResponsiveContainer>
        </div>
        <div>
          <div className="mb-2 flex items-center justify-between">
            <span className="text-[12px] font-semibold text-ink-soft">Relative Pitch Index (ground − league RPO)</span>
            <ChartLegend items={[{ label: "Batting-friendly", color: C.turf }, { label: "Bowler-friendly", color: C.crimson }]} />
          </div>
          {rel.length === 0 ? (
            <EmptyState title="No league comparison available" />
          ) : (
            <ResponsiveContainer width="100%" height={250}>
              <BarChart data={rel} margin={{ top: 18, right: 12, bottom: 0, left: 4 }}>
                <CartesianGrid vertical={false} stroke={C.grid} />
                <XAxis dataKey="season" {...axisProps} />
                <YAxis {...axisProps} width="auto" tickFormatter={(v) => fmtSigned(Number(v), 1)} />
                <Tooltip {...tooltipProps} labelFormatter={(l) => `Season ${l}`} formatter={(v) => [fmtSigned(Number(v), 2), "vs league RPO"]} />
                <ReferenceLine y={0} stroke={C.baseline} />
                <Bar dataKey="rpo_vs_league" radius={[4, 4, 0, 0]} isAnimationActive={false}>
                  {rel.map((s) => (
                    <Cell key={s.season} fill={(s.rpo_vs_league ?? 0) >= 0 ? C.turf : C.crimson} fillOpacity={s.season >= IMPACT_SUB_START ? 1 : 0.7} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          )}
        </div>
      </div>
    </Card>
  );
}

function PaceSpinCard({ label, color, r, economy, sr }: { label: string; color: string; r?: GroundPaceSpin; economy?: number | null; sr?: number | null }) {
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
          { key: "p", label: "Batter", sortValue: (r) => r.full_name, render: (r) => <span className="font-semibold text-ink">{r.full_name || r.name}</span> },
          { key: "inn", label: "Inns", align: "right", sortValue: (r) => r.innings ?? r.matches, render: (r) => fmtInt(r.innings ?? r.matches) },
          { key: "runs", label: "Runs", align: "right", sortValue: (r) => r.runs, render: (r) => <span className="font-semibold">{fmtInt(r.runs)}</span> },
          { key: "avg", label: "Avg", align: "right", sortValue: (r) => r.average, render: (r) => fmtNum(r.average) },
          { key: "sr", label: "SR", align: "right", sortValue: (r) => r.strike_rate, render: (r) => <span className="text-turf">{fmtNum(r.strike_rate)}</span> },
        ]
      : [
          { key: "p", label: "Bowler", sortValue: (r) => r.full_name, render: (r) => <span className="font-semibold text-ink">{r.full_name || r.name}</span> },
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

