import { Bar, BarChart, CartesianGrid, Cell, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Flame, Gauge, Trophy } from "lucide-react";
import { C, Card, EmptyState, ErrorBanner, Pill, SectionTitle, Skeleton, axisProps, cx, tooltipProps } from "./ui";
import { ApiError, api } from "../lib/api";
import { fmtDate, fmtInt, fmtNum, fmtSigned, isNum, shortVenue } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { href } from "../lib/router";
import type { ClutchPerformance, PlayerImpact, Role } from "../types/api";

/**
 * WPA (win probability added) arrives as fractions of a win: a ball that moves
 * the batting side from 40% to 46% adds 0.06. Summed over a career, 1.0 is one
 * whole win created, so totals read as "wins added".
 */
export const fmtWpa = (v: number | null | undefined, digits = 2) => fmtSigned(v, digits);
/** Per-match WPA in percentage points of win probability. */
export const fmtWpaPts = (v: number | null | undefined) => (isNum(v) ? `${fmtSigned(v * 100, 1)} pts` : "—");

/** True SR delta: higher is better. True economy delta: lower is better. */
export function isGoodDelta(role: Role, v: number | null | undefined): boolean | null {
  if (!isNum(v) || Math.abs(v) < 0.005) return null;
  return role === "batting" ? v > 0 : v < 0;
}

export function DeltaPill({ role, value, digits = role === "batting" ? 1 : 2 }: { role: Role; value: number | null | undefined; digits?: number }) {
  const good = isGoodDelta(role, value);
  return (
    <span
      className={cx(
        "num inline-flex min-w-[56px] justify-center rounded-full border px-2 py-0.5 text-[12px] font-semibold",
        good === null ? "border-slate-200 bg-slate-100 text-slate-600" : good ? "border-emerald-200 bg-emerald-50 text-emerald-700" : "border-crimson/20 bg-crimson-soft text-crimson",
      )}
    >
      {fmtSigned(value, digits)}
    </span>
  );
}

/** `impact_rating` is a 0..100 percentile among qualified players; null below the ball threshold. */
export function RatingBar({ value, wide }: { value: number | null | undefined; wide?: boolean }) {
  if (!isNum(value)) return <span className="text-[11px] text-muted">unrated</span>;
  const v = Math.max(0, Math.min(100, value));
  const color = v >= 80 ? "#059669" : v >= 50 ? C.turf : v >= 25 ? C.amber : C.crimson;
  return (
    <span className={cx("inline-flex items-center gap-2", wide ? "w-full" : "w-28")}>
      <span className="h-2 flex-1 overflow-hidden rounded-full bg-slate-200">
        <span className="block h-full rounded-full" style={{ width: `${v}%`, background: color }} />
      </span>
      <span className="num w-7 text-right text-[12px] font-semibold text-ink">{Math.round(v)}</span>
    </span>
  );
}

function Tile({ label, value, sub, tone, help }: { label: string; value: React.ReactNode; sub?: React.ReactNode; tone?: "good" | "bad" | null; help: string }) {
  return (
    <div className="min-w-0 rounded-xl border border-hair bg-chalk/60 p-3.5" title={help}>
      <div className="truncate text-[10px] font-semibold uppercase tracking-wider text-muted">{label}</div>
      <div className={cx("num mt-1 text-[22px] font-semibold leading-none", tone === "good" ? "text-emerald-700" : tone === "bad" ? "text-crimson" : "text-ink")}>{value}</div>
      {sub && <div className="mt-1.5 truncate text-[11px] text-muted">{sub}</div>}
    </div>
  );
}

const tone = (v: number | null | undefined, goodWhenUp = true): "good" | "bad" | null => (!isNum(v) || Math.abs(v) < 0.005 ? null : (v > 0) === goodWhenUp ? "good" : "bad");

/**
 * The "True Impact & Clutch WPA" card. Shows the chosen role's block and the
 * player's top match-winning performances. A 404 means the impact model has no
 * rows for this player (too few balls), which is a quiet state, not an error.
 */
export function ImpactCard({ playerId, role, compact }: { playerId: string; role: Role; compact?: boolean }) {
  const res = useAsync((s) => api.impactPlayer(playerId, s), `impact-${playerId}`);
  const notFound = res.error instanceof ApiError && res.error.kind === "not_found";

  return (
    <Card>
      <SectionTitle
        icon={<Flame size={16} />}
        title="True Impact & Clutch WPA"
        subtitle="Context-adjusted output and win probability added (WPA): how much each ball moved the team's chance of winning, weighted to high-pressure moments for Clutch WPA."
      />
      {res.error != null && !notFound && <ErrorBanner error={res.error} onRetry={res.reload} compact />}
      {notFound && <EmptyState icon={<Gauge size={22} />} title="No impact profile yet" hint="This player hasn't faced or bowled enough balls for the impact model to score them." />}
      {!res.error && !res.data && <ImpactSkeleton />}
      {res.data && <ImpactBody d={res.data} role={role} compact={compact} />}
    </Card>
  );
}

function ImpactSkeleton() {
  return (
    <div>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        {Array.from({ length: 4 }, (_, i) => (
          <Skeleton key={i} className="h-20" />
        ))}
      </div>
      <Skeleton className="mt-4 h-40 w-full" />
    </div>
  );
}

function ImpactBody({ d, role, compact }: { d: PlayerImpact; role: Role; compact?: boolean }) {
  const bat = d.batting;
  const bowl = d.bowling;
  const block = role === "batting" ? bat : bowl;
  const delta = role === "batting" ? bat?.true_sr_delta : bowl?.true_econ_delta;
  const raa = role === "batting" ? bat?.batting_raa : bowl?.bowling_raa;
  const trend = d.season_trend
    .map((s) => ({ season: s.season, wpa: role === "batting" ? s.batting_wpa : s.bowling_wpa }))
    .filter((s): s is { season: number; wpa: number } => isNum(s.wpa));
  const perfs = [...d.top_clutch_performances].sort((a, b) => Number(b.role === role) - Number(a.role === role) || b.wpa_added - a.wpa_added);

  return (
    <div className="space-y-5">
      {!block ? (
        <div className="rounded-xl border border-dashed border-hair bg-chalk/60 px-4 py-3 text-[13px] text-ink-soft">
          No {role} impact profile: too few {role === "batting" ? "balls faced" : "balls bowled"} to score. {role === "batting" ? (bowl ? "Switch to Bowling to see their impact with the ball." : "") : bat ? "Switch to Batting to see their impact with the bat." : ""}
        </div>
      ) : (
        <>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2 text-[12px] text-ink-soft">
              <Pill tone="ink">{role === "batting" ? "Batting" : "Bowling"}</Pill>
              <span className="num">
                {fmtInt(block.matches)} matches · {fmtInt(block.balls)} balls
                {role === "batting" && bat ? ` · ${fmtInt(bat.runs)} runs` : bowl ? ` · ${fmtInt(bowl.wickets)} wkts` : ""}
              </span>
            </div>
            <div className="flex w-full items-center gap-2 sm:w-64">
              <span className="shrink-0 text-[10px] font-semibold uppercase tracking-wider text-muted">Impact rating</span>
              <RatingBar value={block.impact_rating} wide />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            {role === "batting" ? (
              <Tile
                label="True SR delta"
                value={fmtSigned(delta, 1)}
                tone={tone(delta)}
                sub={`${fmtNum(bat?.raw_sr)} actual vs ${fmtNum(bat?.expected_sr)} expected`}
                help="Strike rate minus what an average batter would score facing the same phases, grounds, seasons and bowling."
              />
            ) : (
              <Tile
                label="True Econ delta"
                value={fmtSigned(delta, 2)}
                tone={tone(delta, false)}
                sub={`${fmtNum(bowl?.raw_econ, 2)} actual vs ${fmtNum(bowl?.expected_econ, 2)} expected`}
                help="Economy minus what an average bowler would concede in the same overs, grounds and seasons. Negative is better."
              />
            )}
            <Tile label="RAA" value={fmtSigned(raa, 1)} tone={tone(raa)} sub="runs above average" help="Runs above average: runs (and wickets valued as runs) gained over a league-average player in the same situations." />
            <Tile label="Total WPA" value={fmtWpa(block.total_wpa)} tone={tone(block.total_wpa)} sub={`wins added · ${fmtWpaPts(block.wpa_per_match)}/match`} help="Win probability added, summed over every ball. 1.00 is one whole win created." />
            <Tile label="Clutch WPA" value={fmtWpa(block.clutch_wpa)} tone={tone(block.clutch_wpa)} sub="high-pressure balls only" help="WPA on balls where the match was finely poised and the result swung most." />
          </div>
        </>
      )}

      <div className={cx("grid gap-5", !compact && trend.length > 1 && "lg:grid-cols-[1fr_1.2fr]")}>
        {!compact && trend.length > 1 && (
          <div className="min-w-0">
            <div className="mb-1 text-xs font-semibold text-ink-soft">{role === "batting" ? "Batting" : "Bowling"} WPA by season</div>
            <ResponsiveContainer width="100%" height={200}>
              <BarChart data={trend} margin={{ top: 8, right: 4, bottom: 0, left: -18 }}>
                <CartesianGrid vertical={false} stroke={C.grid} />
                <XAxis dataKey="season" {...axisProps} tick={{ ...axisProps.tick, fontSize: 10 }} />
                <YAxis {...axisProps} tickFormatter={(v: number) => fmtNum(v, 1)} />
                <ReferenceLine y={0} stroke={C.muted} />
                <Tooltip {...tooltipProps} formatter={(v) => [fmtWpa(Number(v)), "WPA (wins)"]} />
                <Bar dataKey="wpa" radius={[4, 4, 0, 0]} isAnimationActive={false}>
                  {trend.map((t) => (
                    <Cell key={t.season} fill={t.wpa >= 0 ? C.turf : C.crimson} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        )}
        <div className="min-w-0">
          <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-ink-soft">
            <Trophy size={13} className="text-amber" /> Top match-winning performances
          </div>
          {perfs.length === 0 ? (
            <div className="text-[12px] text-muted">No standout performances recorded.</div>
          ) : (
            <ol className="space-y-1.5">
              {perfs.slice(0, compact ? 3 : 5).map((m) => (
                <ClutchRow key={`${m.match_id}-${m.role}`} m={m} />
              ))}
            </ol>
          )}
        </div>
      </div>
    </div>
  );
}

function ClutchRow({ m }: { m: ClutchPerformance }) {
  return (
    <li className="flex items-center gap-3 rounded-lg border border-hair px-3 py-2">
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
          <span className="num truncate text-[13px] font-semibold text-ink">{m.summary}</span>
          <Pill tone={m.team_won ? "turf" : "slate"} className="!py-0 text-[10px]">
            {m.team_won ? "Won" : "Lost"}
          </Pill>
          <span className="text-[10px] font-semibold uppercase tracking-wide text-muted">{m.role}</span>
        </div>
        <div className="mt-0.5 truncate text-[11px] text-muted">
          {fmtDate(m.date)} ·{" "}
          <a href={href("grounds", [m.venue_canonical])} className="hover:text-turf hover:underline">
            {shortVenue(m.venue_canonical)}
          </a>
        </div>
      </div>
      <div className="shrink-0 text-right">
        <div className="num text-[14px] font-bold text-emerald-700">{fmtWpaPts(m.wpa_added)}</div>
        <div className="num text-[10px] text-muted">clutch {fmtWpaPts(m.clutch_wpa)}</div>
      </div>
    </li>
  );
}
