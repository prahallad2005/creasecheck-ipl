import { useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Users } from "lucide-react";
import { C, Card, ChartLegend, DataTable, EmptyState, ErrorBanner, PageHeader, Pill, SectionTitle, Segmented, SkeletonRows, Stat, axisProps, tooltipProps, type Column } from "../components/ui";
import { api } from "../lib/api";
import { fmtInt, fmtNum, fmtP, fmtPct, fmtSigned, isNum } from "../lib/format";
import { useAsync } from "../lib/hooks";
import type { LeftRightComparison, LeftRightSummary } from "../types/api";

const PHASES = ["Powerplay", "Middle", "Death"];
const BOWLING_TYPES = ["Right-arm Pace", "Left-arm Pace", "Off-spin", "Leg-spin", "Left-arm Orthodox", "Left-arm Wrist-spin"];
const ERAS = ["Pre-Impact Sub", "Impact Sub Era"];

function formatSignificance(value: number | null | undefined) {
  const p = fmtP(value);
  return !isNum(value) ? "p unavailable" : p.startsWith("<") ? "p " + p : "p = " + p;
}

type ChartGroup = "type" | "phase";

interface SliceRow {
  key: string;
  section: string;
  slice: string;
  c: LeftRightComparison;
}

/** Every comparison in the summary, flattened in a stable reading order. */
function flatten(d: LeftRightSummary): SliceRow[] {
  const pick = (section: string, rec: Record<string, LeftRightComparison>, order: string[]) => {
    const keys = [...order.filter((k) => rec[k]), ...Object.keys(rec).filter((k) => !order.includes(k))];
    return keys.map((slice) => ({ key: `${section}-${slice}`, section, slice, c: rec[slice] }));
  };
  return [
    { key: "overall", section: "Overall", slice: "All balls", c: d.overall },
    ...pick("Phase", d.by_phase ?? {}, PHASES),
    ...pick("Bowling style", d.by_bowling_category ?? {}, ["Spin", "Pace"]),
    ...pick("Bowling type", d.by_bowling_type ?? {}, BOWLING_TYPES),
    ...pick("Era", d.by_era ?? {}, ERAS),
  ];
}

const sigTone = (p: number | null | undefined) => (isNum(p) && p < 0.05 ? ("turf" as const) : ("slate" as const));

export default function LeftRightView() {
  const res = useAsync((s) => api.leftRightSummary(s), "left-right");
  const d = res.data;

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Batting Partnerships"
        title="Does a left-right pair really score faster?"
        subtitle="Left-right and same-hand pairs are compared in the same phase, season, striker hand and bowling style. This accounts for who faced the ball and what was bowled."
      />
      {res.error != null && <ErrorBanner error={res.error} onRetry={res.reload} />}
      {!d && !res.error && (
        <Card>
          <SkeletonRows rows={8} />
        </Card>
      )}
      {d && <Body d={d} />}
    </div>
  );
}

function Body({ d }: { d: LeftRightSummary }) {
  const o = d.overall;
  const spin = d.by_bowling_category?.Spin;
  const pace = d.by_bowling_category?.Pace;
  const sla = d.by_bowling_type?.["Left-arm Orthodox"];
  const pre = d.by_era?.["Pre-Impact Sub"];
  const post = d.by_era?.["Impact Sub Era"];
  const eraShift = isNum(pre?.delta_sr) && isNum(post?.delta_sr) ? post.delta_sr - pre.delta_sr : null;
  const rows = useMemo(() => flatten(d), [d]);

  return (
    <>
      <Card>
        <div className="grid grid-cols-2 gap-5 lg:grid-cols-4">
          <Stat
            label="Left-right vs same-hand SR"
            value={`${fmtNum(o.matched_left_right_sr, 1)} vs ${fmtNum(o.matched_baseline_sr, 1)}`}
            sub={`${fmtSigned(o.delta_sr, 2)} SR · ${formatSignificance(o.p_value)} · ${fmtInt(o.match_clusters)} matches`}
            accent="turf"
          />
          <Stat
            label="Spin surge"
            value={fmtSigned(spin?.delta_sr, 2)}
            sub={`SR edge against spin (${formatSignificance(spin?.p_value)}); against pace ${fmtSigned(pace?.delta_sr, 2)}`}
            accent={sigTone(spin?.p_value) === "turf" ? "turf" : undefined}
          />
          <Stat
            label="Left-arm Orthodox surge"
            value={fmtSigned(sla?.delta_sr, 2)}
            sub={`${fmtNum(sla?.matched_left_right_sr, 1)} vs ${fmtNum(sla?.matched_baseline_sr, 1)} · ${formatSignificance(sla?.p_value)}`}
            accent={sigTone(sla?.p_value) === "turf" ? "turf" : undefined}
          />
          <Stat
            label="Impact Sub era shift"
            value={fmtSigned(eraShift, 2)}
            sub={`Edge ${fmtSigned(pre?.delta_sr, 2)} before 2023, ${fmtSigned(post?.delta_sr, 2)} since. Post-2023 edge vs zero: ${formatSignificance(post?.p_value)}.`}
            accent={isNum(eraShift) ? (eraShift < 0 ? "crimson" : "turf") : undefined}
          />
        </div>
        <p className="mt-4 border-t border-hair pt-3 text-[12px] leading-relaxed text-muted">
          SR is runs per 100 balls off the bat. The edge is the left-right strike rate minus the re-weighted same-hand rate. A p-value under 0.05 means an edge this big would rarely appear by chance if there were no real effect; the pills in the table mark those slices.
        </p>
      </Card>

      <EdgeChart d={d} />

      <Card pad={false} className="overflow-hidden">
        <div className="px-5 pt-5">
          <SectionTitle title="Every slice" subtitle="Strike rates use matched balls. Boundary, dot and dismissal rates use all balls in the split." />
        </div>
        <DataTable rows={rows} columns={COLUMNS} rowKey={(r) => r.key} dense maxHeight="560px" />
      </Card>
    </>
  );
}

function EdgeChart({ d }: { d: LeftRightSummary }) {
  const [group, setGroup] = useState<ChartGroup>("type");
  const data = useMemo(() => {
    const [rec, order] = group === "type" ? [d.by_bowling_type ?? {}, BOWLING_TYPES] : [d.by_phase ?? {}, PHASES];
    return order
      .filter((k) => rec[k])
      .map((k) => ({ label: k, lr: rec[k].matched_left_right_sr, same: rec[k].matched_baseline_sr, delta: rec[k].delta_sr, p: rec[k].p_value, balls: rec[k].left_right.balls }));
  }, [d, group]);

  return (
    <Card>
      <SectionTitle
        icon={<Users size={16} />}
        title="Left-right vs same-hand strike rate"
        subtitle="Compare the strike rates after matching the striker’s hand, bowling style, phase and season."
        right={
          <Segmented ariaLabel="Group partnerships by"
            size="sm"
            value={group}
            onChange={setGroup}
            options={[
              { value: "type", label: "By bowling type" },
              { value: "phase", label: "By phase" },
            ]}
          />
        }
      />
      {data.length === 0 ? (
        <EmptyState title="No slices in the summary" />
      ) : (
        <>
          <ResponsiveContainer width="100%" height={300}>
            <BarChart data={data} margin={{ top: 8, right: 12, bottom: 4, left: -8 }} barGap={2}>
              <CartesianGrid vertical={false} stroke={C.grid} />
              <XAxis dataKey="label" interval="preserveStartEnd" {...axisProps} tick={{ ...axisProps.tick, fontSize: 10 }} />
              <YAxis domain={[(min: number) => Math.floor((min - 10) / 10) * 10, "auto"]} allowDataOverflow {...axisProps} />
              <Tooltip
                {...tooltipProps}
                labelFormatter={(_, pl) => {
                  const r = pl?.[0]?.payload;
                  return r ? `${r.label} · edge ${fmtSigned(r.delta, 2)} SR · ${formatSignificance(r.p)} · ${fmtInt(r.balls)} LR balls` : "";
                }}
                formatter={(v, n) => [fmtNum(Number(v), 1), String(n)]}
              />
              <Bar dataKey="lr" name="Left-right pair SR" fill={C.turf} radius={[4, 4, 0, 0]} maxBarSize={36} isAnimationActive={false} />
              <Bar dataKey="same" name="Same-hand pair SR" fill={C.baseline} radius={[4, 4, 0, 0]} maxBarSize={36} isAnimationActive={false} />
            </BarChart>
          </ResponsiveContainer>
          <div className="mt-1 flex flex-wrap items-center justify-between gap-2">
            <ChartLegend
              items={[
                { label: "Left-right pair SR", color: C.turf },
                { label: "Same-hand pair SR (re-weighted)", color: C.baseline },
              ]}
            />
            <div className="flex flex-wrap gap-1.5 text-[11px]">
              {data.map((r) => (
                <Pill key={r.label} tone={sigTone(r.p)}>
                  {r.label} {fmtSigned(r.delta, 1)}
                </Pill>
              ))}
            </div>
          </div>
        </>
      )}
    </Card>
  );
}

const COLUMNS: Column<SliceRow>[] = [
  { key: "section", label: "Group", render: (r) => <span className="text-muted">{r.section}</span>, sortValue: (r) => r.section },
  { key: "slice", label: "Slice", render: (r) => <span className="font-semibold text-ink">{r.slice}</span>, sortValue: (r) => r.slice },
  { key: "balls", label: "LR balls", align: "right", render: (r) => fmtInt(r.c.left_right.balls), sortValue: (r) => r.c.left_right.balls },
  { key: "lr", label: "LR SR", align: "right", render: (r) => fmtNum(r.c.matched_left_right_sr, 1), sortValue: (r) => r.c.matched_left_right_sr },
  { key: "same", label: "Same-hand SR", align: "right", render: (r) => fmtNum(r.c.matched_baseline_sr, 1), sortValue: (r) => r.c.matched_baseline_sr },
  {
    key: "delta",
    label: "Edge",
    align: "right",
    render: (r) => <span className={isNum(r.c.delta_sr) && r.c.delta_sr > 0 ? "font-semibold text-turf" : "font-semibold text-crimson"}>{fmtSigned(r.c.delta_sr, 2)}</span>,
    sortValue: (r) => r.c.delta_sr,
  },
  { key: "p", label: "p-value", align: "right", render: (r) => <Pill tone={sigTone(r.c.p_value)}>{fmtP(r.c.p_value)}</Pill>, sortValue: (r) => r.c.p_value },
  { key: "bnd", label: "Bnd % LR / same", align: "right", render: (r) => `${fmtPct(r.c.left_right.boundary_pct, 1)} / ${fmtPct(r.c.same_hand.boundary_pct, 1)}`, sortValue: (r) => r.c.left_right.boundary_pct },
  { key: "dot", label: "Dot % LR / same", align: "right", render: (r) => `${fmtPct(r.c.left_right.dot_pct, 1)} / ${fmtPct(r.c.same_hand.dot_pct, 1)}`, sortValue: (r) => r.c.left_right.dot_pct },
  {
    key: "out",
    label: "Outs / 100 LR / same",
    align: "right",
    render: (r) => `${fmtNum(r.c.left_right.dismissal_rate_per_100, 2)} / ${fmtNum(r.c.same_hand.dismissal_rate_per_100, 2)}`,
    sortValue: (r) => r.c.left_right.dismissal_rate_per_100,
  },
  { key: "ll", label: "LL / RR SR", align: "right", render: (r) => `${fmtNum(r.c.ll.sr, 1)} / ${fmtNum(r.c.rr.sr, 1)}`, sortValue: (r) => r.c.ll.sr },
  { key: "clusters", label: "Matches", align: "right", render: (r) => fmtInt(r.c.match_clusters), sortValue: (r) => r.c.match_clusters },
];
