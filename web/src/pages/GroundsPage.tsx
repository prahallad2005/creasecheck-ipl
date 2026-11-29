import { useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ArrowLeft, MapPin, Search, Trophy } from "lucide-react";
import { AsyncBlock, C, Card, ChartLegend, DataTable, EmptyState, PageHeader, Pill, SectionTitle, Skeleton, SkeletonCard, SkeletonRows, Stat, axisProps, cx, inputCls, tooltipProps, type Column } from "../components/ui";
import { api } from "../lib/api";
import { fmtInt, fmtNum, fmtPct, isNum } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { href, navigate, type Route } from "../lib/router";
import type { GroundDetail, GroundPaceSpin, GroundRow, GroundTopPlayer } from "../types/api";
import { PHASES } from "../types/api";

export default function GroundsPage({ route }: { route: Route }) {
  const venue = route.rest[0];
  return venue ? <GroundDetailView venue={venue} /> : <GroundDirectory />;
}

function GroundDirectory() {
  const grounds = useAsync((s) => api.grounds(s), "grounds");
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
      <PageHeader eyebrow="Grounds" title="Venue intelligence" subtitle="How each IPL ground plays: par scores, chasing bias, what captains do at the toss, and whether pace or spin goes for less." />
      <Card className="mb-4">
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
            <DataTable rows={rows} columns={cols} rowKey={(r) => r.venue_canonical} initialSort="matches" onRowClick={(r) => navigate("grounds", [r.venue_canonical])} />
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

function GroundDetailView({ venue }: { venue: string }) {
  const detail = useAsync((s) => api.ground(venue, s), venue);
  return (
    <div className="space-y-5">
      <a href={href("grounds")} className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-muted hover:text-ink">
        <ArrowLeft size={15} /> All grounds
      </a>
      <AsyncBlock
        state={detail}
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

      <div className="grid gap-5 lg:grid-cols-2">
        <Card>
          <SectionTitle title="Season scoring trend" subtitle="Average innings totals per season at this ground." />
          {seasons.length === 0 ? (
            <EmptyState title="No season data" />
          ) : (
            <ResponsiveContainer width="100%" height={260}>
              <LineChart data={seasons} margin={{ top: 8, right: 8, bottom: 0, left: -12 }}>
                <CartesianGrid vertical={false} stroke={C.grid} />
                <XAxis dataKey="season" {...axisProps} />
                <YAxis {...axisProps} domain={["auto", "auto"]} />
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
              <BarChart data={phaseData} margin={{ top: 8, right: 8, bottom: 0, left: -12 }}>
                <CartesianGrid vertical={false} stroke={C.grid} />
                <XAxis dataKey="phase" {...axisProps} tick={{ ...axisProps.tick, fontFamily: "Plus Jakarta Sans", fontSize: 12 }} />
                <YAxis {...axisProps} />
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
            <BarChart data={psData} margin={{ top: 8, right: 8, bottom: 0, left: -12 }}>
              <CartesianGrid vertical={false} stroke={C.grid} />
              <XAxis dataKey="metric" {...axisProps} tick={{ ...axisProps.tick, fontFamily: "Plus Jakarta Sans", fontSize: 12 }} />
              <YAxis {...axisProps} />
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

