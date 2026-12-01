import { useMemo, useState } from "react";
import { CartesianGrid, Cell, ReferenceLine, ResponsiveContainer, Scatter, ScatterChart, Tooltip, XAxis, YAxis, ZAxis } from "recharts";
import { Target } from "lucide-react";
import { BOWLER_QUADRANTS, bowlerQuadrantColor, bowlerQuadrantInfo } from "../components/bowling";
import { C, Card, ChartLegend, DataTable, EmptyState, ErrorBanner, Field, PageHeader, SectionTitle, Segmented, Select, SkeletonRows, axisProps, cx, type Column } from "../components/ui";
import { api } from "../lib/api";
import { fmtInt, fmtNum, fmtPct, fmtSigned, isNum } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { navigate } from "../lib/router";
import type { BowlerAnalyticsRow, BowlerQuadrant, BowlerQuadrantSort } from "../types/api";

type Category = "all" | "Pace" | "Spin";

const SORTS: { value: BowlerQuadrantSort; label: string }[] = [
  { value: "true_econ_delta", label: "True Econ (cheapest first)" },
  { value: "true_wicket_delta", label: "True Wickets / 4 overs" },
  { value: "true_dot_delta", label: "True Dot %" },
  { value: "partner_wicket_lift", label: "Other-end partner lift" },
  { value: "spell_fade_econ", label: "Spell fade (least first)" },
  { value: "balls", label: "Balls bowled" },
];
const SORT_TO_COL: Record<BowlerQuadrantSort, string> = {
  true_econ_delta: "econ",
  true_wicket_delta: "wkt",
  true_dot_delta: "dot",
  partner_wicket_lift: "lift",
  overall_partner_lift: "lift",
  spell_fade_econ: "fade",
  balls: "balls",
  wickets: "balls",
};
/** The API sorts these ascending (lower is better), so the table starts the same way. */
const ASCENDING = new Set<BowlerQuadrantSort>(["true_econ_delta", "spell_fade_econ"]);

const MIN_BALLS = [120, 250, 500, 1000, 1500].map((n) => ({ value: String(n), label: `${n}+ balls` }));

export default function BowlerQuadrantsView() {
  const [quadrant, setQuadrant] = useState<BowlerQuadrant | null>(null);
  const [category, setCategory] = useState<Category>("all");
  const [sort, setSort] = useState<BowlerQuadrantSort>("true_econ_delta");
  const [minBalls, setMinBalls] = useState("250");
  // The scatter always shows the whole field so the quadrants read correctly; the pills filter the table.
  const params = { sort, min_balls: Number(minBalls), limit: 400, bowling_category: category === "all" ? undefined : category };
  const board = useAsync((s) => api.bowlerQuadrants(params, s), JSON.stringify(params));
  const all = board.data?.bowlers ?? [];
  const rows = useMemo(() => (quadrant ? all.filter((r) => r.bowler_quadrant === quadrant) : all), [all, quadrant]);
  const counts = useMemo(() => {
    const m = new Map<BowlerQuadrant, number>();
    for (const r of all) m.set(r.bowler_quadrant, (m.get(r.bowler_quadrant) ?? 0) + 1);
    return m;
  }, [all]);

  return (
    <div>
      <PageHeader
        eyebrow="Bowler Kimber Quadrants"
        title="Cheap, dangerous, or both?"
        subtitle="Each bowler is measured against par: what an average bowler would have conceded and taken bowling the same overs, at the same grounds, in the same seasons, to the same batters' hands. A bowler who goes for 9 an over at the death may still be well under par."
      />

      <Card>
        <SectionTitle
          icon={<Target size={16} />}
          title="Economy vs wicket-taking quadrants"
          subtitle="Right = cheaper than par (runs per over). Up = more wickets than par (per 4 overs). All-Round Elite bowlers do both. Click a dot to open the player."
          right={<ChartLegend items={BOWLER_QUADRANTS.map((q) => ({ label: q.label, color: q.color }))} />}
        />
        <div className="mb-3 flex flex-wrap items-end gap-3">
          <Field label="Bowling type">
            <Segmented size="sm" value={category} onChange={setCategory} options={[{ value: "all", label: "All" }, { value: "Pace", label: "Pace" }, { value: "Spin", label: "Spin" }]} />
          </Field>
          <Field label="Minimum balls" className="w-40">
            <Select value={minBalls} onChange={setMinBalls} options={MIN_BALLS} />
          </Field>
        </div>
        {board.error != null && !board.data ? (
          <ErrorBanner error={board.error} onRetry={board.reload} />
        ) : !board.data ? (
          <div className="h-[420px] animate-pulse rounded-xl bg-chalk" />
        ) : all.length === 0 ? (
          <EmptyState title="No bowlers meet that threshold" hint="Lower the minimum balls." />
        ) : (
          <QuadrantScatter rows={all} highlight={quadrant} />
        )}
      </Card>

      <Card className="mt-6">
        <SectionTitle
          title="Bowler leaderboard"
          subtitle="True = actual minus par. Econ in runs per over (negative is good), Wkts per 4 overs, Dot % in percentage points. Partner lift: extra wickets per 100 overs the bowler at the other end takes after this bowler's tight overs. Spell fade: economy in the 4th over minus the 1st."
        />
        <div className="mb-3 flex flex-wrap gap-1.5">
          <QuadrantPill active={quadrant === null} color={C.ink} label="All" count={all.length} onClick={() => setQuadrant(null)} />
          {BOWLER_QUADRANTS.map((q) => (
            <QuadrantPill key={q.key} active={quadrant === q.key} color={q.color} label={q.label} count={counts.get(q.key) ?? 0} onClick={() => setQuadrant(quadrant === q.key ? null : q.key)} />
          ))}
        </div>
        <div className="mb-4 sm:w-64">
          <Field label="Sort by">
            <Select value={sort} onChange={(v) => setSort(v as BowlerQuadrantSort)} options={SORTS} />
          </Field>
        </div>
        {board.error != null && !board.data ? null : !board.data ? (
          <SkeletonRows rows={10} />
        ) : rows.length === 0 ? (
          <EmptyState title="Nobody in that quadrant" hint="Pick another quadrant or lower the minimum balls." />
        ) : (
          <div className={cx(board.loading && "opacity-60 transition-opacity")}>
            <DataTable
              columnPickerId="bowler-quadrants"
              key={sort}
              rows={rows}
              columns={COLUMNS}
              rowKey={(r) => r.player_id}
              initialSort={SORT_TO_COL[sort]}
              initialDir={ASCENDING.has(sort) ? "asc" : "desc"}
              onRowClick={(r) => navigate("players", [r.player_id], { role: "bowling" })}
              maxHeight="640px"
            />
          </div>
        )}
      </Card>
    </div>
  );
}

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

const tone = (v: number | null | undefined, goodWhen: "up" | "down" = "up", eps = 0.02) =>
  !isNum(v) || Math.abs(v) < eps ? "text-ink" : (goodWhen === "up" ? v > 0 : v < 0) ? "text-turf" : "text-crimson";

export function BowlerQuadrantTag({ q }: { q: BowlerQuadrant }) {
  const color = bowlerQuadrantColor(q);
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-[12px] font-semibold" style={{ color }}>
      <span className="inline-block h-2 w-2 rounded-full" style={{ background: color }} />
      {bowlerQuadrantInfo(q)?.label ?? q}
    </span>
  );
}

const COLUMNS: Column<BowlerAnalyticsRow>[] = [
  { key: "p", label: "Bowler", sortValue: (r) => r.full_name ?? r.name, render: (r) => <span className="font-semibold text-ink">{r.full_name || r.name}</span> },
  { key: "type", label: "Type", sortValue: (r) => r.bowling_type, render: (r) => <span className="whitespace-nowrap text-ink-soft">{r.bowling_type ?? "—"}</span> },
  { key: "q", label: "Quadrant", sortValue: (r) => r.bowler_quadrant, render: (r) => <BowlerQuadrantTag q={r.bowler_quadrant} /> },
  { key: "balls", label: "Balls", align: "right", sortValue: (r) => r.balls, render: (r) => fmtInt(r.balls) },
  { key: "econ", label: "True Econ", align: "right", sortValue: (r) => r.true_econ_delta, render: (r) => <span className={cx("font-semibold", tone(r.true_econ_delta, "down"))}>{fmtSigned(r.true_econ_delta, 2)}</span> },
  { key: "wkt", label: "True Wkts/4ov", align: "right", sortValue: (r) => r.true_wicket_delta, render: (r) => <span className={tone(r.true_wicket_delta)}>{fmtSigned(r.true_wicket_delta, 2)}</span> },
  { key: "dot", label: "True Dot %", align: "right", sortValue: (r) => r.true_dot_delta, render: (r) => <span className={tone(r.true_dot_delta, "up", 0.1)}>{fmtSigned(r.true_dot_delta, 1)}</span> },
  { key: "lift", label: "Other-End Partner Lift", align: "right", sortValue: (r) => r.partner_wicket_lift, render: (r) => <span className={tone(r.partner_wicket_lift, "up", 0.1)}>{fmtSigned(r.partner_wicket_lift, 1)}</span> },
  { key: "fade", label: "Over 1→4 Spell Fade", align: "right", sortValue: (r) => r.spell_fade_econ, render: (r) => <span className={tone(r.spell_fade_econ, "down", 0.05)}>{fmtSigned(r.spell_fade_econ, 2)}</span> },
  { key: "raw", label: "Econ", align: "right", sortValue: (r) => r.raw_econ, render: (r) => fmtNum(r.raw_econ, 2) },
];

function QuadrantScatter({ rows, highlight }: { rows: BowlerAnalyticsRow[]; highlight: BowlerQuadrant | null }) {
  const points = rows.filter((r) => isNum(r.true_econ_delta) && isNum(r.true_wicket_delta));
  // Symmetric domains keep the zero lines through the middle, so each quadrant gets a fair corner.
  const xMax = Math.ceil((Math.max(0.5, ...points.map((r) => Math.abs(r.true_econ_delta as number))) + 0.1) * 2) / 2;
  const yMax = Math.ceil((Math.max(0.2, ...points.map((r) => Math.abs(r.true_wicket_delta as number))) + 0.05) * 10) / 10;
  const corner = "pointer-events-none text-[10px] font-bold uppercase tracking-wide sm:text-[11px]";
  return (
    <div className="quadrant-plot">
      <div className="quadrant-labels">
        <span className={corner} style={{ color: C.amber }}>↖ Strike Enforcers</span>
        <span className={corner} style={{ color: C.turf }}>All-Round Elite ↗</span>
      </div>
      <ResponsiveContainer width="100%" height={365}>
        <ScatterChart margin={{ top: 12, right: 15, bottom: 0, left: 0 }}>
          <CartesianGrid stroke={C.grid} />
          <XAxis
            type="number"
            dataKey="true_econ_delta"
            name="True Econ"
            reversed
            domain={[-xMax, xMax]}
            tickFormatter={(v) => fmtSigned(Number(v), 1)}
            {...axisProps}

          />
          <YAxis
            type="number"
            dataKey="true_wicket_delta"
            name="True Wkts/4ov"
            domain={[-yMax, yMax]}
            tickFormatter={(v) => fmtSigned(Number(v), 1)}
            {...axisProps}
            label={{ value: "True Wickets / 4 overs", angle: -90, position: "insideLeft", offset: 6, fill: C.slate, fontSize: 11 }}
          />
          <ZAxis type="number" dataKey="balls" range={[28, 220]} />
          <ReferenceLine x={0} stroke={C.slate} strokeDasharray="5 4" />
          <ReferenceLine y={0} stroke={C.slate} strokeDasharray="5 4" />
          <Tooltip cursor={{ strokeDasharray: "3 3" }} content={<BowlerTip />} />
          <Scatter
            data={points}
            isAnimationActive={false}
            onClick={(p) => p?.payload?.player_id && navigate("players", [(p.payload as BowlerAnalyticsRow).player_id], { role: "bowling" })}
            style={{ cursor: "pointer" }}
          >
            {points.map((r) => (
              <Cell
                key={r.player_id}
                fill={bowlerQuadrantColor(r.bowler_quadrant)}
                fillOpacity={highlight && highlight !== r.bowler_quadrant ? 0.12 : 0.78}
                stroke={highlight === r.bowler_quadrant ? C.ink : "#fff"}
                strokeWidth={highlight === r.bowler_quadrant ? 1 : 0.75}
              />
            ))}
          </Scatter>
        </ScatterChart>
      </ResponsiveContainer>
      <div className="quadrant-labels">
        <span className={corner} style={{ color: C.crimson }}>↙ Expensive</span>
        <span className={corner} style={{ color: "#2563EB" }}>Defensive Stranglers ↘</span>
      </div>
      <div className="mt-2 text-center text-xs text-muted">← Dearer than par · True Economy · Cheaper than par →</div>
    </div>
  );
}

function BowlerTip({ active, payload }: { active?: boolean; payload?: { payload: BowlerAnalyticsRow }[] }) {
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
    <div className="min-w-[230px] rounded-lg border border-hair bg-paper px-3 py-2.5 text-[12px] shadow-lg">
      <div className="text-[13px] font-bold text-ink">{r.full_name || r.name}</div>
      <div className="mb-1.5 mt-0.5">
        <BowlerQuadrantTag q={r.bowler_quadrant} />
        <span className="num ml-2 text-[11px] text-muted">
          {r.bowling_type} · {fmtInt(r.balls)} balls
        </span>
      </div>
      <div className="space-y-0.5">
        {line("True Econ", fmtSigned(r.true_econ_delta, 2), `(${fmtNum(r.raw_econ, 2)})`)}
        {line("True Wkts/4ov", fmtSigned(r.true_wicket_delta, 2), `(${fmtNum(r.wicket_rate_per_24, 2)})`)}
        {line("True Dot %", fmtSigned(r.true_dot_delta, 1), `(${fmtPct(r.raw_dot_pct, 1)})`)}
        {line("Partner lift", fmtSigned(r.partner_wicket_lift, 1))}
        {line("Spell fade", fmtSigned(r.spell_fade_econ, 2))}
      </div>
    </div>
  );
}
