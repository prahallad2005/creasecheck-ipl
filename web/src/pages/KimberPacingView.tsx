import { ScatterCallouts, spotlightPoints } from "../components/ScatterCallouts";
import { useMemo, useState } from "react";
import { CartesianGrid, Cell, ReferenceLine, ResponsiveContainer, Scatter, ScatterChart, Tooltip, XAxis, YAxis, ZAxis } from "recharts";
import { Gauge } from "lucide-react";
import { C, Card, ChartLegend, DataTable, EmptyState, ErrorBanner, Field, PageHeader, SectionTitle, Select, SkeletonRows, axisProps, cx, type Column } from "../components/ui";
import { QUADRANTS, quadrantColor } from "../components/kimber";
import { api } from "../lib/api";
import { fmtInt, fmtNum, fmtPct, fmtSigned, isNum } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { navigate } from "../lib/router";
import type { KimberQuadrant, PacingRow, PacingSort } from "../types/api";

const SORTS: { value: PacingSort; label: string }[] = [
  { value: "true_sr_delta", label: "True SR (vs par)" },
  { value: "true_avg_delta", label: "True Avg (vs par)" },
  { value: "true_boundary_delta", label: "True Boundary %" },
  { value: "true_dot_delta", label: "True Dot % (lowest first)" },
  { value: "nbsr", label: "Non-boundary SR" },
  { value: "sr_b1_10", label: "SR in first 10 balls" },
  { value: "settling_jump_sr", label: "Settling jump" },
];

const MIN_BALLS = [100, 250, 500, 1000, 1500].map((n) => ({ value: String(n), label: `${n}+ balls` }));
const SPOTLIGHT_BATTERS = [
  "virat kohli", "vaibhav suryavanshi", "ms dhoni", "jos buttler", "suryakumar yadav", "ab de villiers", "chris gayle", "andre russell",
];
const DOT_AREA: [number, number] = [28, 220];

export default function KimberPacingView() {
  const [quadrant, setQuadrant] = useState<KimberQuadrant | null>(null);
  const [sort, setSort] = useState<PacingSort>("true_sr_delta");
  const [minBalls, setMinBalls] = useState("250");
  const [showAll, setShowAll] = useState(false);
  // The scatter always shows the whole field so the quadrants read correctly; the pills filter the table.
  const params = { sort, min_balls: Number(minBalls), limit: 500 };
  const defaultBoard = minBalls === "250" && sort === "true_sr_delta";
  const board = useAsync((s) => api.pacingLeaderboard(params, s),
    defaultBoard ? "savant-bat" : `savant-bat:${JSON.stringify(params)}`);
  const all = board.data?.players ?? [];
  const rows = useMemo(() => (quadrant ? all.filter((r) => r.kimber_quadrant === quadrant) : all), [all, quadrant]);
  const counts = useMemo(() => {
    const m = new Map<KimberQuadrant, number>();
    for (const r of all) m.set(r.kimber_quadrant, (m.get(r.kimber_quadrant) ?? 0) + 1);
    return m;
  }, [all]);

  return (
    <div>
      <PageHeader
        eyebrow="Kimber Pacing"
        title="How each batter scores, not just how fast"
        subtitle="Cricket analyst Jarrod Kimber’s approach pairs boundary hitting with strike rotation. Par is what an IPL batter would score in the same overs, grounds, seasons and at the same point in their innings."
      />

      <Card>
        <SectionTitle
          icon={<Gauge size={16} />}
          title="Boundary vs dot-ball quadrants"
          subtitle="Right = fewer dot balls than par. Up = more boundaries than par. Elite Destroyers do both. Click a dot to open the player."
          right={<ChartLegend items={QUADRANTS.map((q) => ({ label: q.label, color: q.color }))} />}
        />
        {board.error != null && !board.data ? (
          <ErrorBanner error={board.error} onRetry={board.reload} />
        ) : !board.data ? (
          <div className="h-[420px] animate-pulse rounded-xl bg-chalk" />
        ) : all.length === 0 ? (
          <EmptyState title="No batters meet that threshold" hint="Lower the minimum balls." />
        ) : (
          <QuadrantScatter rows={all} highlight={quadrant} />
        )}
      </Card>

      <Card className="mt-6">
        <SectionTitle title="Pacing leaderboard" subtitle="True numbers show the gap to par. NBSR is runs per 100 balls on deliveries that weren’t hit for a boundary. BPB is balls per boundary." />
        <div className="mb-3 flex flex-wrap gap-1.5">
          <QuadrantPill active={quadrant === null} color={C.ink} label="All" count={all.length} onClick={() => setQuadrant(null)} />
          {QUADRANTS.map((q) => (
            <QuadrantPill key={q.key} active={quadrant === q.key} color={q.color} label={q.label} count={counts.get(q.key) ?? 0} onClick={() => setQuadrant(quadrant === q.key ? null : q.key)} />
          ))}
        </div>
        <div className="mb-4 grid grid-cols-2 gap-3 sm:flex sm:flex-wrap sm:items-end">
          <Field label="Sort by" className="sm:w-60">
            <Select value={sort} onChange={(v) => setSort(v as PacingSort)} options={SORTS} />
          </Field>
          <Field label="Minimum balls" className="sm:w-40">
            <Select value={minBalls} onChange={setMinBalls} options={MIN_BALLS} />
          </Field>
        </div>
        {board.error != null && !board.data ? (
          <ErrorBanner error={board.error} onRetry={board.reload} />
        ) : !board.data ? (
          <SkeletonRows rows={10} />
        ) : rows.length === 0 ? (
          <EmptyState title="Nobody in that quadrant" hint="Pick another quadrant or lower the minimum balls." />
        ) : (
          <div className={cx(board.loading && "opacity-60 transition-opacity")}>
            {rows.length > 50 && <button className="cc-action mb-2" type="button" aria-expanded={showAll}
              onClick={() => setShowAll(value => !value)}>{showAll ? "Show 50" : "Show all"}</button>}
            <DataTable key={sort} rows={rows} rowLimit={showAll ? undefined : 50} columns={COLUMNS} rowKey={(r) => r.player_id} initialSort={sort === "true_dot_delta" ? "dot" : SORT_TO_COL[sort]} initialDir={sort === "true_dot_delta" ? "asc" : "desc"} onRowClick={(r) => navigate("players", [r.player_id])} maxHeight="640px" dense />
          </div>
        )}
      </Card>
    </div>
  );
}

const SORT_TO_COL: Record<PacingSort, string> = {
  true_sr_delta: "sr",
  true_avg_delta: "avg",
  true_boundary_delta: "bnd",
  true_dot_delta: "dot",
  nbsr: "nbsr",
  sr_b1_10: "b110",
  settling_jump_sr: "jump",
};

function QuadrantPill({ active, color, label, count, onClick }: { active: boolean; color: string; label: string; count: number; onClick: () => void }) {
  return (
    <button
      onClick={onClick}
      className={cx(
        "inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-[12px] font-semibold transition-colors",
        active ? "border-ink bg-ink text-white" : "border-hair bg-paper text-ink-soft hover:border-slate-300",
      )}
    >
      <span className="inline-block h-2 w-2 rounded-full" style={{ background: color }} />
      {label}
      <span className={cx("num text-[11px]", active ? "text-white/70" : "text-muted")}>{count}</span>
    </button>
  );
}

const signedTone = (v: number | null | undefined, goodWhen: "up" | "down" = "up") =>
  !isNum(v) || Math.abs(v) < 0.05 ? "text-ink" : (goodWhen === "up" ? v > 0 : v < 0) ? "text-turf" : "text-crimson";

function QuadrantTag({ q }: { q: KimberQuadrant }) {
  const color = quadrantColor(q);
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-[12px] font-semibold" style={{ color }}>
      <span className="inline-block h-2 w-2 rounded-full" style={{ background: color }} />
      {QUADRANTS.find((x) => x.key === q)?.label ?? q}
    </span>
  );
}

const COLUMNS: Column<PacingRow>[] = [
  { key: "p", label: "Player", sortValue: (r) => r.display_name || r.full_name || r.name, render: (r) => <span className="font-semibold text-ink">{r.display_name || r.full_name || r.name}</span> },
  { key: "q", label: "Quadrant", sortValue: (r) => r.kimber_quadrant, render: (r) => <QuadrantTag q={r.kimber_quadrant} /> },
  { key: "balls", label: "Balls", align: "right", sortValue: (r) => r.balls, render: (r) => fmtInt(r.balls) },
  { key: "sr", label: "True SR", align: "right", sortValue: (r) => r.true_sr_delta, render: (r) => <span className={cx("font-semibold", signedTone(r.true_sr_delta))}>{fmtSigned(r.true_sr_delta, 1)}</span> },
  { key: "avg", label: "True Avg", align: "right", sortValue: (r) => r.true_avg_delta, render: (r) => <span className={signedTone(r.true_avg_delta)}>{fmtSigned(r.true_avg_delta, 1)}</span> },
  { key: "bnd", label: "True Bnd %", align: "right", sortValue: (r) => r.true_boundary_delta, render: (r) => <span className={signedTone(r.true_boundary_delta)}>{fmtSigned(r.true_boundary_delta, 1)}</span> },
  { key: "dot", label: "True Dot %", align: "right", sortValue: (r) => r.true_dot_delta, render: (r) => <span className={signedTone(r.true_dot_delta, "down")}>{fmtSigned(r.true_dot_delta, 1)}</span> },
  { key: "nbsr", label: "NBSR", align: "right", sortValue: (r) => r.nbsr, render: (r) => fmtNum(r.nbsr, 1) },
  { key: "bpb", label: "BPB", align: "right", sortValue: (r) => r.balls_per_boundary, render: (r) => fmtNum(r.balls_per_boundary, 1) },
  { key: "b110", label: "Balls 1–10 SR", align: "right", sortValue: (r) => r.sr_b1_10, render: (r) => fmtNum(r.sr_b1_10, 1) },
  { key: "jump", label: "Settling Jump", align: "right", sortValue: (r) => r.settling_jump_sr, render: (r) => <span className={signedTone(r.settling_jump_sr)}>{fmtSigned(r.settling_jump_sr, 1)}</span> },
  { key: "entry", label: "Med Entry Ov", align: "right", sortValue: (r) => r.median_entry_over, render: (r) => fmtNum(r.median_entry_over, 1) },
];

function QuadrantScatter({ rows, highlight }: { rows: PacingRow[]; highlight: KimberQuadrant | null }) {
  const points = rows.filter((r) => isNum(r.true_dot_delta) && isNum(r.true_boundary_delta));
  // Symmetric domains keep the zero lines through the middle, so each quadrant gets a fair corner.
  const xMax = Math.ceil(Math.max(2, ...points.map((r) => Math.abs(r.true_dot_delta as number))) + 0.5);
  const yMax = Math.ceil(Math.max(2, ...points.map((r) => Math.abs(r.true_boundary_delta as number))) + 0.5);
  const maxBalls = Math.max(1, ...points.map(row => row.balls));
  const dots = points.map(row => ({
    x: row.true_dot_delta as number,
    y: row.true_boundary_delta as number,
    label: row.display_name || row.full_name || row.name,
    color: quadrantColor(row.kimber_quadrant),
    quadrant: row.kimber_quadrant,
    // Recharts interpolates symbol area on the Z axis. Include half the outline in the radius.
    radius: Math.sqrt((DOT_AREA[0] + (DOT_AREA[1] - DOT_AREA[0]) * row.balls / maxBalls) / Math.PI) + 0.5,
  }));
  const callouts = spotlightPoints(dots.filter(dot => !highlight || dot.quadrant === highlight), SPOTLIGHT_BATTERS, dot => dot.label, dot => dot, 10);
  const corner = "pointer-events-none text-[10px] font-bold uppercase tracking-wide sm:text-[11px]";
  return (
    <div className="quadrant-plot">
      <div className="quadrant-labels">
        <span className={corner} style={{ color: C.amber }}>↖ Power Hitters</span>
        <span className={corner} style={{ color: C.turf }}>Elite Destroyers ↗</span>
      </div>
      <ResponsiveContainer width="100%" height={365}>
        <ScatterChart margin={{ top: 12, right: 15, bottom: 0, left: 0 }}>
          <CartesianGrid stroke={C.grid} />
          <XAxis
            type="number"
            dataKey="true_dot_delta"
            name="True Dot %"
            reversed
            domain={[-xMax, xMax]}
            tickFormatter={(v) => fmtSigned(Number(v), 0)}
            {...axisProps}

          />
          <YAxis
            type="number"
            dataKey="true_boundary_delta"
            name="True Bnd %"
            domain={[-yMax, yMax]}
            tickFormatter={(v) => fmtSigned(Number(v), 0)}
            {...axisProps}
            label={{ value: "True Boundary %", angle: -90, position: "insideLeft", offset: 6, fill: C.slate, fontSize: 11 }}
          />
          <ZAxis type="number" dataKey="balls" scale="linear" domain={[0, maxBalls]} range={DOT_AREA} />
          <ReferenceLine x={0} stroke={C.slate} strokeDasharray="5 4" />
          <ReferenceLine y={0} stroke={C.slate} strokeDasharray="5 4" />
          <Tooltip cursor={{ strokeDasharray: "3 3" }} content={<PacingTip />} />
          <Scatter data={points} isAnimationActive={false} onClick={(p) => p?.payload?.player_id && navigate("players", [(p.payload as PacingRow).player_id])} style={{ cursor: "pointer" }}>
            {points.map((r) => (
              <Cell
                key={r.player_id}
                fill={quadrantColor(r.kimber_quadrant)}
                fillOpacity={highlight && highlight !== r.kimber_quadrant ? 0.12 : 0.78}
                stroke={highlight === r.kimber_quadrant ? C.ink : "#fff"}
                strokeWidth={highlight === r.kimber_quadrant ? 1 : 0.75}
              />
            ))}
          </Scatter>
          <ScatterCallouts points={callouts} obstacles={dots} />
        </ScatterChart>
      </ResponsiveContainer>
      <div className="quadrant-labels">
        <span className={corner} style={{ color: C.crimson }}>↙ Anchors / Below Par</span>
        <span className={corner} style={{ color: "#2563EB" }}>Strike Rotators ↘</span>
      </div>
      <div className="mt-2 text-center text-xs text-muted">← More dots than par · True Dot % · Fewer dots →</div>
    </div>
  );
}

function PacingTip({ active, payload }: { active?: boolean; payload?: { payload: PacingRow }[] }) {
  const r = active ? payload?.[0]?.payload : undefined;
  if (!r) return null;
  const line = (label: string, value: string, sub?: string) => (
    <div className="flex justify-between gap-5">
      <span className="text-muted">{label}</span>
      <span className="num font-semibold text-ink">
        {value}
        {sub && <span className="ml-1 font-normal text-muted">{sub}</span>}
      </span>
    </div>
  );
  return (
    <div className="min-w-[220px] rounded-lg border border-hair bg-paper px-3 py-2.5 text-[12px] shadow-lg">
      <div className="text-[13px] font-bold text-ink">{r.display_name || r.full_name || r.name}</div>
      <div className="mb-1.5 mt-0.5">
        <QuadrantTag q={r.kimber_quadrant} />
        <span className="num ml-2 text-[11px] text-muted">{fmtInt(r.balls)} balls</span>
      </div>
      <div className="space-y-0.5">
        {line("True SR", fmtSigned(r.true_sr_delta, 1), `(${fmtNum(r.raw_sr, 1)})`)}
        {line("True Avg", fmtSigned(r.true_avg_delta, 1), `(${fmtNum(r.raw_avg, 1)})`)}
        {line("True Bnd %", fmtSigned(r.true_boundary_delta, 1), `(${fmtPct(r.raw_boundary_pct, 1)})`)}
        {line("True Dot %", fmtSigned(r.true_dot_delta, 1), `(${fmtPct(r.raw_dot_pct, 1)})`)}
        {line("NBSR", fmtNum(r.nbsr, 1))}
        {line("Balls/Boundary", fmtNum(r.balls_per_boundary, 1))}
      </div>
    </div>
  );
}
