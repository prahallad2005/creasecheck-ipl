import { CartesianGrid, ComposedChart, Bar, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ArrowRight, Target } from "lucide-react";
import { bowlerQuadrantInfo } from "./bowling";
import { C, Card, ChartLegend, SectionTitle, Stat, tooltipProps, axisProps } from "./ui";
import { api } from "../lib/api";
import { fmtInt, fmtNum, fmtPct, fmtSigned, isNum } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { href } from "../lib/router";

/** Under 10 overs the par comparison is mostly noise, so the card stays hidden. */
const MIN_BALLS = 60;

/**
 * Career bowling against par from /api/bowling/player/{id}. Hidden on a 404 (never bowled)
 * or under MIN_BALLS, the same way the batting pacing card behaves.
 */
export function BowlerAnalyticsCard({ playerId }: { playerId: string }) {
  const res = useAsync((s) => api.bowlerProfile(playerId, s), `bowling-${playerId}`);
  const p = res.data;
  if (!p) {
    return res.loading && !res.error ? (
      <Card>
        <div className="h-56 animate-pulse rounded-xl bg-chalk" />
      </Card>
    ) : null;
  }
  if ((p.balls ?? 0) < MIN_BALLS) return null;

  const q = bowlerQuadrantInfo(p.bowler_quadrant);
  const spell = (p.spell_overs ?? [])
    .filter((o) => o.bowler_over_num >= 1 && o.bowler_over_num <= 4)
    .sort((a, b) => a.bowler_over_num - b.bowler_over_num)
    .map((o) => ({ ...o, label: `Over ${o.bowler_over_num}` }));
  // Lower economy and a higher wicket rate are good, so the tone flips per stat.
  const tone = (v: number | null | undefined, goodWhen: "up" | "down") =>
    !isNum(v) || Math.abs(v) < 0.05 ? undefined : (goodWhen === "up" ? v > 0 : v < 0) ? ("turf" as const) : ("crimson" as const);

  return (
    <Card>
      <SectionTitle
        icon={<Target size={16} />}
        title="Bowling Kimber Profile"
        subtitle="Career bowling against par: what an average bowler would have conceded and taken in the same overs, grounds, seasons and phases."
        right={
          <a href={href("impact", [], { view: "bowling" })} className="inline-flex items-center gap-1.5 rounded-lg bg-ink px-3 py-1.5 text-[12px] font-semibold text-white hover:bg-ink-soft">
            All quadrants <ArrowRight size={13} />
          </a>
        }
      />

      <div className="flex flex-wrap items-center gap-3">
        {q && (
          <span className="inline-flex items-center gap-2 rounded-full border px-3 py-1 text-[13px] font-bold" style={{ color: q.color, borderColor: `${q.color}40`, background: `${q.color}12` }}>
            <span className="inline-block h-2.5 w-2.5 rounded-full" style={{ background: q.color }} />
            {p.bowler_quadrant}
          </span>
        )}
        {q && <span className="text-[13px] text-ink-soft">{q.blurb}.</span>}
        <span className="num ml-auto text-[12px] text-muted">
          {fmtInt(p.balls)} balls · {fmtInt(p.wickets)} wkts{p.bowling_type ? ` · ${p.bowling_type}` : ""}
        </span>
      </div>

      <div className="mt-5 grid grid-cols-2 gap-5 border-t border-hair pt-5 sm:grid-cols-4">
        <Stat label="True Econ Delta" value={fmtSigned(p.true_econ_delta, 2)} sub={`Econ ${fmtNum(p.raw_econ, 2)} vs par ${fmtNum(p.expected_econ, 2)}`} accent={tone(p.true_econ_delta, "down")} />
        <Stat label="True Wicket Threat" value={fmtSigned(p.true_wicket_delta, 2)} sub="wickets per 4 overs vs par" accent={tone(p.true_wicket_delta, "up")} />
        <Stat label="True Dot %" value={fmtSigned(p.true_dot_delta, 1)} sub={`${fmtPct(p.raw_dot_pct, 1)} of balls`} accent={tone(p.true_dot_delta, "up")} />
        <Stat
          label="Other-End Partner Lift"
          value={fmtSigned(p.partner_wicket_lift, 1)}
          sub={`partner wkts / 100 ov after a tight over (${fmtInt(p.tight_overs_followed)} overs)`}
          accent={tone(p.partner_wicket_lift, "up")}
        />
      </div>

      {spell.length >= 2 && (
        <div className="mt-6">
          <div className="mb-1 flex flex-wrap items-baseline justify-between gap-2">
            <span className="text-sm font-bold">Spell shape, over 1 → 4</span>
            <span className="text-[11px] text-muted">
              Fade {fmtSigned(p.spell_fade_econ, 2)} runs/over from first over to fourth{isNum(p.spell_fade_econ) ? (p.spell_fade_econ > 0 ? " (gets more expensive)" : " (gets tighter)") : ""}
            </span>
          </div>
          <ResponsiveContainer width="100%" height={220}>
            <ComposedChart data={spell} margin={{ top: 8, right: 12, bottom: 4, left: -12 }}>
              <CartesianGrid vertical={false} stroke={C.grid} />
              <XAxis dataKey="label" {...axisProps} />
              <YAxis domain={["dataMin - 1", "dataMax + 1"]} tickFormatter={(v: number) => fmtNum(v, 0)} {...axisProps} />
              <Tooltip
                {...tooltipProps}
                labelFormatter={(_, pl) => {
                  const o = pl?.[0]?.payload;
                  return o ? `${o.label} of spell · ${fmtInt(o.balls)} balls · ${fmtInt(o.wickets)} wkts` : "";
                }}
                formatter={(v, n) => [fmtNum(Number(v), 2), String(n)]}
              />
              <Bar dataKey="economy" name="Actual economy" fill={C.turf} radius={[4, 4, 0, 0]} maxBarSize={44} isAnimationActive={false} />
              <Line dataKey="expected_econ" name="Expected (par) economy" stroke={C.amber} strokeWidth={2} strokeDasharray="5 4" dot={{ r: 3.5, fill: C.amber }} isAnimationActive={false} />
            </ComposedChart>
          </ResponsiveContainer>
          <ChartLegend
            items={[
              { label: "Actual economy", color: C.turf },
              { label: "Expected (par) economy", color: C.amber },
            ]}
          />
        </div>
      )}
    </Card>
  );
}
