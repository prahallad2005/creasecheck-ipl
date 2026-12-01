import { Bar, CartesianGrid, ComposedChart, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ArrowRight, Gauge } from "lucide-react";
import { quadrantInfo } from "./kimber";
import { C, Card, ChartLegend, SectionTitle, Stat, axisProps, cx, tooltipProps } from "./ui";
import { api } from "../lib/api";
import { fmtInt, fmtNum, fmtPct, fmtSigned, isNum } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { href } from "../lib/router";

/** Below this many balls the par comparison is mostly noise, so the card stays hidden. */
const MIN_BALLS = 30;

/**
 * Career innings pacing from /api/pacing/player/{id}: how the batter scores against par
 * and how fast they get going. Hidden on a 404 (never batted) or under MIN_BALLS.
 */
export function PacingProfileCard({ playerId }: { playerId: string }) {
  const res = useAsync((s) => api.pacingPlayer(playerId, s), `pacing-${playerId}`);
  const p = res.data;
  if (!p) {
    // A 404 means no batting record. Other failures stay quiet too: this card is extra, and the profile above still works.
    return res.loading && !res.error ? (
      <Card>
        <div className="h-56 animate-pulse rounded-xl bg-chalk" />
      </Card>
    ) : null;
  }
  if ((p.balls ?? 0) < MIN_BALLS) return null;

  const q = quadrantInfo(p.kimber_quadrant);
  const entry = p.entry_point_profile ?? p;
  const phases = [
    { label: "Powerplay", pct: entry.pct_pp_entries, color: C.turf },
    { label: "Middle", pct: entry.pct_mid_entries, color: C.amber },
    { label: "Death", pct: entry.pct_death_entries, color: C.crimson },
  ];
  const buckets = (p.buckets ?? []).map((b) => ({ ...b, label: `Balls ${b.bucket}` }));
  const tone = (v: number | null | undefined, goodWhen: "up" | "down" = "up") =>
    !isNum(v) || Math.abs(v) < 0.05 ? undefined : (goodWhen === "up" ? v > 0 : v < 0) ? ("turf" as const) : ("crimson" as const);

  return (
    <Card>
      <SectionTitle
        icon={<Gauge size={16} />}
        title="Innings Pacing & Kimber Profile"
        subtitle="Career numbers against par: what an average batter would have done facing the same overs, grounds, seasons and balls into the innings."
        right={
          <a
            href={href("simulator", [], { mode: "entry-point", batter: playerId })}
            className="inline-flex items-center gap-1.5 rounded-lg bg-ink px-3 py-1.5 text-[12px] font-semibold text-white hover:bg-ink-soft"
          >
            Optimize Entry Point <ArrowRight size={13} />
          </a>
        }
      />

      <div className="flex flex-wrap items-center gap-3">
        {q && (
          <span className="inline-flex items-center gap-2 rounded-full border px-3 py-1 text-[13px] font-bold" style={{ color: q.color, borderColor: `${q.color}40`, background: `${q.color}12` }}>
            <span className="inline-block h-2.5 w-2.5 rounded-full" style={{ background: q.color }} />
            {q.label.replace(/s$/, "")}
          </span>
        )}
        {q && <span className="text-[13px] text-ink-soft">{q.blurb}.</span>}
        <span className="num ml-auto text-[12px] text-muted">{fmtInt(p.balls)} balls · {fmtInt(p.innings)} innings</span>
      </div>

      <div className="mt-5 grid grid-cols-2 gap-5 border-t border-hair pt-5 sm:grid-cols-3 lg:grid-cols-6">
        <Stat label="True SR" value={fmtSigned(p.true_sr_delta, 1)} sub={`SR ${fmtNum(p.raw_sr, 1)} vs par ${fmtNum(p.expected_sr, 1)}`} accent={tone(p.true_sr_delta)} />
        <Stat label="True Avg" value={fmtSigned(p.true_avg_delta, 1)} sub={`Avg ${fmtNum(p.raw_avg, 1)}`} accent={tone(p.true_avg_delta)} />
        <Stat label="True Bnd %" value={fmtSigned(p.true_boundary_delta, 1)} sub={`${fmtPct(p.raw_boundary_pct, 1)} of balls`} accent={tone(p.true_boundary_delta)} />
        <Stat label="True Dot %" value={fmtSigned(p.true_dot_delta, 1)} sub={`${fmtPct(p.raw_dot_pct, 1)} of balls`} accent={tone(p.true_dot_delta, "down")} />
        <Stat label="NBSR" value={fmtNum(p.nbsr, 1)} sub="SR off non-boundary balls" />
        <Stat label="Balls / boundary" value={fmtNum(p.balls_per_boundary, 1)} sub={`Median entry over ${fmtNum(entry.median_entry_over, 1)}`} />
      </div>

      <div className="mt-6 grid gap-6 lg:grid-cols-[minmax(0,320px)_1fr]">
        <div>
          <div className="text-[11px] font-semibold uppercase tracking-wider text-muted">Where they come in</div>
          <div className="mt-2 flex h-3 overflow-hidden rounded-full bg-chalk">
            {phases.map((ph) => (isNum(ph.pct) && ph.pct > 0 ? <div key={ph.label} className="h-full" style={{ width: `${ph.pct}%`, background: ph.color }} title={`${ph.label}: ${fmtPct(ph.pct, 0)}`} /> : null))}
          </div>
          <div className="mt-2.5 space-y-1.5">
            {phases.map((ph) => (
              <div key={ph.label} className="flex items-center justify-between text-[13px]">
                <span className="inline-flex items-center gap-2 text-ink-soft">
                  <span className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: ph.color }} />
                  {ph.label} entry
                </span>
                <span className="num font-semibold text-ink">{fmtPct(ph.pct, 0)}</span>
              </div>
            ))}
          </div>
          {isNum(p.settling_jump_sr) && (
            <p className="mt-4 text-[12.5px] leading-relaxed text-ink-soft">
              Settling jump: strike rate after the first 10 balls is{" "}
              <span className={cx("num font-semibold", p.settling_jump_sr >= 0 ? "text-turf" : "text-crimson")}>{fmtSigned(p.settling_jump_sr, 1)}</span> against their first 10 balls (
              <span className="num">{fmtNum(p.sr_b1_10, 1)}</span>).
            </p>
          )}
        </div>

        <div>
          <div className="mb-2 flex items-center justify-between">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-muted">Strike rate by balls faced in the innings</span>
            <ChartLegend items={[{ label: "Actual SR", color: C.turf }, { label: "Par SR", color: C.slate, dashed: true }]} />
          </div>
          {buckets.length === 0 ? (
            <div className="flex h-[200px] items-center justify-center text-sm text-muted">No bucket data.</div>
          ) : (
            <ResponsiveContainer width="100%" height={210}>
              <ComposedChart data={buckets} margin={{ top: 8, right: 8, bottom: 0, left: -12 }}>
                <CartesianGrid vertical={false} stroke={C.grid} />
                <XAxis dataKey="label" {...axisProps} tick={{ ...axisProps.tick, fontFamily: "Plus Jakarta Sans", fontSize: 12 }} />
                <YAxis {...axisProps} />
                <Tooltip
                  {...tooltipProps}
                  formatter={(v, n, item) => {
                    const balls = (item?.payload as { balls?: number } | undefined)?.balls;
                    return [fmtNum(Number(v), 1), n === "sr" ? `Actual SR${isNum(balls) ? ` (${fmtInt(balls)} balls)` : ""}` : "Par SR"];
                  }}
                />
                <Bar dataKey="sr" fill={C.turf} radius={[5, 5, 0, 0]} barSize={44} isAnimationActive={false} />
                <Line type="monotone" dataKey="expected_sr" stroke={C.slate} strokeWidth={2} strokeDasharray="5 4" dot={{ r: 3, fill: C.slate }} isAnimationActive={false} />
              </ComposedChart>
            </ResponsiveContainer>
          )}
        </div>
      </div>
    </Card>
  );
}
