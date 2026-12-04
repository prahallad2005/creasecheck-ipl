import { lazy, Suspense, useEffect, useMemo, useRef, useState } from "react";
import { Bar, CartesianGrid, ComposedChart, Line, ReferenceArea, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ArrowUpRight, Flame, History, Trophy, X } from "lucide-react";
import { ImpactCard, RatingBar, fmtWpa } from "../components/ImpactCard";
import { useMeta } from "../components/Filters";
import { C, Card, ChartLegend, DataTable, EmptyState, ErrorBanner, Field, PageHeader, SectionTitle, Segmented, Select, Skeleton, SkeletonRows, axisProps, cx, tooltipProps, type Column } from "../components/ui";
import { api } from "../lib/api";
import { fmtInt, fmtNum, fmtSigned, isNum } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { href, replaceRoute, useRoute, type Route } from "../lib/router";
import type { EraSeason, ImpactBattingRow, ImpactBowlingRow, ImpactRow, ImpactSort, Role } from "../types/api";

/** The Impact Player substitute rule arrived in IPL 2023; everything from then on is shaded. */
const IMPACT_ERA_START = 2023;

const ERA_LINES = [
  { key: "overall_rpo", label: "Overall RPO", color: C.ink },
  { key: "powerplay_rpo", label: "Powerplay RPO", color: C.turf },
  { key: "middle_rpo", label: "Middle RPO", color: C.amber },
  { key: "death_rpo", label: "Death RPO", color: C.crimson },
] as const;

const SORTS: Record<Role, { value: ImpactSort; label: string }[]> = {
  batting: [
    { value: "total_wpa", label: "Total WPA" },
    { value: "clutch_wpa", label: "Clutch WPA" },
    { value: "raa", label: "Runs above average" },
    { value: "true_sr_delta", label: "True SR delta" },
    { value: "impact_rating", label: "Impact rating" },
  ],
  bowling: [
    { value: "total_wpa", label: "Total WPA" },
    { value: "clutch_wpa", label: "Clutch WPA" },
    { value: "raa", label: "Runs above average" },
    { value: "true_econ_delta", label: "True Econ delta" },
    { value: "impact_rating", label: "Impact rating" },
  ],
};

const MIN_BALLS = [100, 250, 500, 1000, 1500, 2000].map((n) => ({ value: String(n), label: `${n}+ balls` }));

const isBat = (r: ImpactRow): r is ImpactBattingRow => "true_sr_delta" in r;

type ImpactView = "mvp" | "wpa" | "pacing" | "bowling" | "left-right";

const KimberPacingView = lazy(() => import("./KimberPacingView"));
const BowlerQuadrantsView = lazy(() => import("./BowlerQuadrantsView"));
const LeftRightView = lazy(() => import("./LeftRightView"));
const MvpRaceView = lazy(() => import("./MvpRaceView"));

export default function ImpactPage({ route }: { route?: Route } = {}) {
  const currentRoute = useRoute();
  const requested = (route ?? currentRoute).query.get("view");
  const view: ImpactView = requested === "wpa" || requested === "pacing" || requested === "bowling" || requested === "left-right" ? requested : "mvp";
  return (
    <div>
      <div className="no-scrollbar mb-4 flex overflow-x-auto">
        <Segmented ariaLabel="Impact analysis view"
          value={view}
          onChange={(view) => replaceRoute("impact", [], { view: view === "mvp" ? undefined : view })}
          options={[
            { value: "mvp", label: <span className="whitespace-nowrap">MVP Race</span> },
            { value: "wpa", label: <span className="whitespace-nowrap">Impact &amp; WPA</span> },
            { value: "pacing", label: <span className="whitespace-nowrap">Batter Kimber Pacing</span> },
            { value: "bowling", label: <span className="whitespace-nowrap">Bowler Kimber Quadrants</span> },
            { value: "left-right", label: <span className="whitespace-nowrap">Left-Right Partnerships</span> },
          ]}
        />
      </div>
      {view === "wpa" ? (
        <ImpactWpaView />
      ) : (
        <Suspense fallback={<Skeleton className="h-[480px] rounded-2xl" />}>
          {view === "mvp" ? <MvpRaceView route={route ?? currentRoute} /> : view === "pacing" ? <KimberPacingView /> : view === "bowling" ? <BowlerQuadrantsView /> : <LeftRightView />}
        </Suspense>
      )}
    </div>
  );
}

function ImpactWpaView() {
  const [role, setRole] = useState<Role>("batting");
  const [sort, setSort] = useState<ImpactSort>("total_wpa");
  const [minBalls, setMinBalls] = useState("250");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [selected, setSelected] = useState<ImpactRow | null>(null);
  const opener = useRef<HTMLButtonElement | null>(null);
  const meta = useMeta();
  const closeDrawer = () => {
    setSelected(null);
    requestAnimationFrame(() => opener.current?.focus());
  };
  const seasons = useMemo(() => [...(meta?.seasons ?? [])].sort((a, b) => a - b).map(String), [meta]);

  // Switching role keeps the equivalent sort: SR delta for batters is econ delta for bowlers.
  const changeRole = (r: Role) => {
    setRole(r);
    if (sort === "true_sr_delta" || sort === "true_econ_delta") setSort(r === "batting" ? "true_sr_delta" : "true_econ_delta");
  };
  const changeFrom = (v: string) => {
    setFrom(v);
    if (v && to && Number(v) > Number(to)) setTo(v);
  };
  const changeTo = (v: string) => {
    setTo(v);
    if (v && from && Number(v) < Number(from)) setFrom(v);
  };

  const params = {
    role,
    sort,
    min_balls: Number(minBalls),
    season_from: from ? Number(from) : undefined,
    season_to: to ? Number(to) : undefined,
    limit: 100,
  };
  const board = useAsync((s) => api.impactLeaderboard(params, s), JSON.stringify(params));

  return (
    <div>
      <PageHeader
        eyebrow="Impact & Clutch"
        title="Who actually moves the needle"
        subtitle="Context-adjusted batting and bowling, measured against league averages and in wins added."
        compact
      />

      <EraChart />

      <Card className="mt-4">
        <SectionTitle
          icon={<Trophy size={16} />}
          title="Impact leaderboard"
          subtitle="One extra win equals +1.00 WPA. Clutch WPA counts high-leverage balls."
        />
        <div className="mb-4 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:flex lg:flex-wrap lg:items-end">
          <Field label="Role" className="col-span-2 sm:col-span-1">
            <Segmented ariaLabel="Impact discipline"
              value={role}
              onChange={changeRole}
              options={[
                { value: "batting", label: "Batting" },
                { value: "bowling", label: "Bowling" },
              ]}
            />
          </Field>
          <Field label="Sort by" className="col-span-2 sm:col-span-1 lg:w-52">
            <Select value={sort} onChange={(v) => setSort(v as ImpactSort)} options={SORTS[role]} />
          </Field>
          <Field label="Min balls" className="lg:w-36">
            <Select value={minBalls} onChange={setMinBalls} options={MIN_BALLS} />
          </Field>
          <Field label="From season" className="lg:w-32">
            <Select value={from} onChange={changeFrom} options={seasons} placeholder="First" />
          </Field>
          <Field label="To season" className="lg:w-32">
            <Select value={to} onChange={changeTo} options={seasons} placeholder="Latest" />
          </Field>
        </div>

        {board.error != null ? (
          <ErrorBanner error={board.error} onRetry={board.reload} />
        ) : !board.data ? (
          <SkeletonRows rows={10} />
        ) : board.data.players.length === 0 ? (
          <EmptyState title="Nobody qualifies" hint="Lower the minimum balls or widen the season range." />
        ) : (
          <div className={cx("transition-opacity", board.loading && "opacity-60")}>
            <ImpactTable key={`${board.data.role}-${board.data.sort}`} rows={board.data.players} role={board.data.role} minBalls={board.data.min_balls} onPick={(row, trigger) => {
              opener.current = trigger;
              setSelected(row);
            }} />
            <p className="mt-2 text-[11px] text-muted">
              Showing the top {fmtInt(board.data.players.length)} {board.data.role === "batting" ? "batters" : "bowlers"} with {fmtInt(board.data.min_balls)}+ balls
              {from || to ? ` between ${from || "the first season"} and ${to || "the latest"}` : " across every season"}. Select a player for their impact profile.
            </p>
          </div>
        )}
      </Card>

      {selected && <ImpactDrawer row={selected} role={role} onClose={closeDrawer} />}
    </div>
  );
}

// ---------- Era chart ----------

function EraChart() {
  const eras = useAsync((s) => api.impactEras(s), "impact-eras");
  return (
    <Card>
      <SectionTitle
        icon={<History size={16} />}
        title="How T20 scoring changed, 2008 onwards"
        subtitle="Lines show runs per over by phase. Bars show average first-innings totals. Shading marks the Impact Player era."
      />
      {eras.error != null ? (
        <ErrorBanner error={eras.error} onRetry={eras.reload} compact />
      ) : !eras.data ? (
        <Skeleton className="h-[280px] w-full" />
      ) : eras.data.length === 0 ? (
        <EmptyState title="No era data yet" />
      ) : (
        <EraBody rows={eras.data} />
      )}
    </Card>
  );
}

function EraBody({ rows }: { rows: EraSeason[] }) {
  const data = [...rows].sort((a, b) => a.season - b.season);
  const impactSeasons = data.filter((r) => r.season >= IMPACT_ERA_START);
  const before = data.filter((r) => r.season < IMPACT_ERA_START);
  const avg = (xs: EraSeason[], k: keyof EraSeason) => {
    const v = xs.map((x) => x[k]).filter(isNum);
    return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null;
  };
  const shift = (k: keyof EraSeason) => {
    const a = avg(impactSeasons, k);
    const b = avg(before, k);
    return isNum(a) && isNum(b) ? a - b : null;
  };

  return (
    <div>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <ChartLegend
          items={[...ERA_LINES.map((l) => ({ label: l.label, color: l.color })), { label: "Avg 1st-innings score", color: C.baseline }]}
        />
        {impactSeasons.length > 0 && before.length > 0 && (
          <div className="flex flex-wrap gap-2 text-[11px]">
            <ShiftChip label="Overall RPO" v={shift("overall_rpo")} />
            <ShiftChip label="Death RPO" v={shift("death_rpo")} />
            <ShiftChip label="1st-inns score" v={shift("avg_first_innings")} digits={0} />
          </div>
        )}
      </div>
      <ResponsiveContainer width="100%" height={280}>
        <ComposedChart data={data} margin={{ top: 18, right: 8, bottom: 0, left: 4 }}>
          <CartesianGrid vertical={false} stroke={C.grid} />
          <XAxis dataKey="season" {...axisProps} tick={{ ...axisProps.tick, fontSize: 10 }} interval="preserveStartEnd" />
          <YAxis yAxisId="rpo" width="auto" {...axisProps} domain={["dataMin - 0.5", "dataMax + 0.5"]} tickFormatter={(v: number) => fmtNum(v, 0)} />
          <YAxis yAxisId="score" orientation="right" {...axisProps} domain={[100, "dataMax + 10"]} tickFormatter={(v: number) => fmtNum(v, 0)} width={36} />
          {impactSeasons.length > 0 && (
            <ReferenceArea
              yAxisId="rpo"
              x1={impactSeasons[0].season}
              x2={impactSeasons[impactSeasons.length - 1].season}
              fill={C.amber}
              fillOpacity={0.08}
              stroke={C.amber}
              strokeOpacity={0.35}
              strokeDasharray="4 3"
              label={{ value: "Impact era", position: "insideTopRight", fill: C.amber, fontSize: 11, fontWeight: 600 }}
            />
          )}
          <Tooltip
            {...tooltipProps}
            formatter={(v, name) => [name === "Avg 1st-innings score" ? fmtNum(Number(v), 0) : fmtNum(Number(v), 2), String(name)]}
            labelFormatter={(l) => `IPL ${l}${Number(l) >= IMPACT_ERA_START ? " · Impact Player era" : ""}`}
          />
          <Bar yAxisId="score" dataKey="avg_first_innings" name="Avg 1st-innings score" fill={C.baseline} fillOpacity={0.6} radius={[3, 3, 0, 0]} isAnimationActive={false} />
          {ERA_LINES.map((l) => (
            <Line
              key={l.key}
              yAxisId="rpo"
              type="monotone"
              dataKey={l.key}
              name={l.label}
              stroke={l.color}
              strokeWidth={l.key === "overall_rpo" ? 2.5 : 1.75}
              dot={{ r: 2.5, strokeWidth: 0, fill: l.color }}
              activeDot={{ r: 4 }}
              connectNulls
              isAnimationActive={false}
            />
          ))}
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  );
}

function ShiftChip({ label, v, digits = 2 }: { label: string; v: number | null; digits?: number }) {
  if (!isNum(v)) return null;
  return (
    <span className="inline-flex items-center gap-1 rounded-full border border-amber/30 bg-amber-soft/60 px-2 py-0.5 font-semibold text-amber" title="Impact Player era average minus the average of all earlier seasons">
      {label} <span className="num">{fmtSigned(v, digits)}</span>
    </span>
  );
}

// ---------- Leaderboard ----------

function ImpactTable({ rows, role, minBalls, onPick }: { rows: ImpactRow[]; role: Role; minBalls: number; onPick: (r: ImpactRow, trigger: HTMLButtonElement) => void }) {
  const rank: Column<ImpactRow> = { key: "rank", label: "#", render: (r) => rows.indexOf(r) + 1, className: "w-8 text-muted" };
  const name: Column<ImpactRow> = {
    key: "name",
    label: role === "batting" ? "Batter" : "Bowler",
    sortValue: (r) => r.display_name || r.full_name || r.name,
    render: (r) => (
      <button type="button" className="flex min-w-0 flex-col text-left hover:underline" aria-haspopup="dialog" onClick={(event) => onPick(r, event.currentTarget)}>
        <span className="truncate font-sans font-semibold text-ink">{r.display_name || r.full_name || r.name}</span>
        <span className="truncate font-sans text-[11px] text-muted">{isBat(r) ? (r.batting_hand ?? "") : ((r as ImpactBowlingRow).bowling_type ?? "")}</span>
      </button>
    ),
    className: "min-w-[160px]",
  };
  const tail: Column<ImpactRow>[] = [
    {
      key: "raa",
      label: "RAA",
      align: "right",
      sortValue: (r) => (isBat(r) ? r.batting_raa : (r as ImpactBowlingRow).bowling_raa),
      render: (r) => fmtSigned(isBat(r) ? r.batting_raa : r.bowling_raa),
    },
    { key: "wpa", label: "Total WPA", align: "right", sortValue: (r) => r.total_wpa, render: (r) => fmtWpa(r.total_wpa) },
    { key: "clutch", label: "Clutch WPA", align: "right", sortValue: (r) => r.clutch_wpa, render: (r) => fmtWpa(r.clutch_wpa) },
    { key: "wpa-match", label: "WPA / Match", align: "right", heat: "high", sortValue: (r) => r.wpa_per_match, render: (r) => fmtWpa(r.wpa_per_match) },
    { key: "rating", label: "Impact", sortValue: (r) => r.impact_rating, render: (r) => <RatingBar value={r.impact_rating} />, className: "min-w-[140px]" },
  ];

  const bat: Column<ImpactRow>[] = [
    { key: "balls", label: "Balls", align: "right", sortValue: (r) => r.balls, render: (r) => fmtInt(r.balls) },
    { key: "runs", label: "Runs", align: "right", sortValue: (r) => (r as ImpactBattingRow).runs, render: (r) => fmtInt((r as ImpactBattingRow).runs) },
    { key: "raw", label: "Raw SR", align: "right", sortValue: (r) => (r as ImpactBattingRow).raw_sr, render: (r) => fmtNum((r as ImpactBattingRow).raw_sr) },
    { key: "exp", label: "Exp SR", align: "right", sortValue: (r) => (r as ImpactBattingRow).expected_sr, render: (r) => <span className="text-muted">{fmtNum((r as ImpactBattingRow).expected_sr)}</span> },
    {
      key: "delta",
      label: "True Δ",
      align: "right",
      heat: "high",
      sortValue: (r) => (r as ImpactBattingRow).true_sr_delta,
      render: (r) => fmtSigned((r as ImpactBattingRow).true_sr_delta),
    },
  ];
  const bowl: Column<ImpactRow>[] = [
    { key: "balls", label: "Balls", align: "right", sortValue: (r) => r.balls, render: (r) => fmtInt(r.balls) },
    { key: "wkts", label: "Wkts", align: "right", sortValue: (r) => (r as ImpactBowlingRow).wickets, render: (r) => fmtInt((r as ImpactBowlingRow).wickets) },
    { key: "raw", label: "Raw Econ", align: "right", sortValue: (r) => (r as ImpactBowlingRow).raw_econ, render: (r) => fmtNum((r as ImpactBowlingRow).raw_econ, 2) },
    {
      key: "exp",
      label: "Exp Econ",
      align: "right",
      sortValue: (r) => (r as ImpactBowlingRow).expected_econ,
      render: (r) => <span className="text-muted">{fmtNum((r as ImpactBowlingRow).expected_econ, 2)}</span>,
    },
    {
      key: "delta",
      label: "True Δ",
      align: "right",
      heat: "high",
      // Lower economy than expected is better, so flip the sign for a "best first" descending sort.
      sortValue: (r) => {
        const v = (r as ImpactBowlingRow).true_econ_delta;
        return isNum(v) ? -v : null;
      },
      render: (r) => fmtSigned((r as ImpactBowlingRow).true_econ_delta, 2),
    },
  ];

  return (
    <DataTable
      rows={rows}
      columns={[rank, name, ...(role === "batting" ? bat : bowl), ...tail]}
      rowKey={(r) => r.player_id}
      cohortLabel={`Displayed ${role === "batting" ? "batters" : "bowlers"} with ${fmtInt(minBalls)}+ balls in the selected seasons`}
      maxHeight="640px"
      dense
    />
  );
}

// ---------- Drawer ----------

function ImpactDrawer({ row, role, onClose }: { row: ImpactRow; role: Role; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    closeButton.current?.focus();
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      element?.close();
      document.body.style.overflow = previousOverflow;
    };
  }, []);

  return (
    <dialog
      ref={dialog}
      aria-label={`${row.display_name || row.full_name || row.name} impact profile`}
      className="fixed inset-y-0 right-0 left-auto m-0 h-dvh max-h-none w-full max-w-2xl bg-chalk p-0 shadow-2xl backdrop:bg-ink/30"
      onCancel={(event) => { event.preventDefault(); onClose(); }}
      onClick={(event) => { if (event.target === event.currentTarget) onClose(); }}
    >
      <aside className="flex min-h-full flex-col">
        <div className="sticky top-0 z-10 flex items-center justify-between gap-3 border-b border-hair bg-chalk/95 px-4 py-3 backdrop-blur sm:px-5">
          <div className="min-w-0">
            <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-turf">
              <Flame size={12} /> Impact profile
            </div>
            <div className="truncate text-[18px] font-extrabold text-ink">{row.display_name || row.full_name || row.name}</div>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <a
              href={href("players", [row.player_id])}
              onClick={onClose}
              className="inline-flex items-center gap-1 rounded-lg border border-hair bg-white px-2.5 py-1.5 text-[12px] font-semibold text-ink hover:border-turf hover:text-turf"
            >
              Full profile <ArrowUpRight size={13} />
            </a>
            <button ref={closeButton} onClick={onClose} className="rounded-lg p-1.5 text-muted hover:bg-white hover:text-ink" aria-label="Close drawer">
              <X size={18} />
            </button>
          </div>
        </div>
        <div className="p-4 sm:p-5">
          <ImpactCard playerId={row.player_id} role={role} />
        </div>
      </aside>
    </dialog>
  );
}
