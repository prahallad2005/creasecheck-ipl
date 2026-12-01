import { BarChart3 } from "lucide-react";
import { PercentileGroup, type PercentileDatum } from "./PercentileBar";
import { Card, SectionTitle, Skeleton } from "./ui";
import { fmtWpa } from "./ImpactCard";
import { api } from "../lib/api";
import { fmtInt, fmtNum, fmtSigned, isNum } from "../lib/format";
import { useAsync } from "../lib/hooks";
import type { BowlerAnalyticsRow, PacingRow, Role } from "../types/api";

/** The same qualifying bar the pacing leaderboard, bowler quadrants and impact ratings use. */
const QUALIFY_BALLS = 250;

/*
 * Peer pools are the full qualified leaderboards. They don't change within a session and every
 * profile visit needs them, so each is fetched once and shared. A failed fetch clears the slot so
 * the next visit retries.
 */
let batPool: Promise<PacingRow[]> | null = null;
let bowlPool: Promise<BowlerAnalyticsRow[]> | null = null;

function getBatPool(): Promise<PacingRow[]> {
  batPool ??= api
    .pacingLeaderboard({ sort: "true_sr_delta", min_balls: QUALIFY_BALLS, limit: 500 })
    .then((r) => r.players)
    .catch((e: unknown) => {
      batPool = null;
      throw e;
    });
  return batPool;
}

function getBowlPool(): Promise<BowlerAnalyticsRow[]> {
  bowlPool ??= api
    .bowlerQuadrants({ min_balls: QUALIFY_BALLS, limit: 1000 })
    .then((r) => r.bowlers)
    .catch((e: unknown) => {
      bowlPool = null;
      throw e;
    });
  return bowlPool;
}

/**
 * Share of the pool this value beats, 0-100, ties counted half. `lowerIsBetter` flips the
 * comparison so 100 always means best (cheapest economy, fewest dot balls for a batter).
 */
function percentileIn(pool: (number | null | undefined)[], v: number | null | undefined, lowerIsBetter = false): number | null {
  if (!isNum(v)) return null;
  const vals = pool.filter(isNum);
  if (vals.length < 10) return null;
  let beaten = 0;
  for (const x of vals) {
    if (x === v) beaten += 0.5;
    else if (lowerIsBetter ? x > v : x < v) beaten += 1;
  }
  return (beaten / vals.length) * 100;
}

/**
 * Baseball Savant-style percentile profile for a player page: context-adjusted career numbers
 * ranked against every qualified IPL peer. Career-wide, so the split filters above don't move it.
 */
export function SavantProfileCard({ playerId, role }: { playerId: string; role: Role }) {
  const impact = useAsync((s) => api.impactPlayer(playerId, s), `savant-impact-${playerId}`);
  const pacing = useAsync((s) => api.pacingPlayer(playerId, s), `savant-pacing-${playerId}`, role === "batting");
  const bowling = useAsync((s) => api.bowlerProfile(playerId, s), `savant-bowling-${playerId}`, role === "bowling");
  const batPeers = useAsync(() => getBatPool(), "savant-bat-pool", role === "batting");
  const bowlPeers = useAsync(() => getBowlPool(), "savant-bowl-pool", role === "bowling");

  const own = role === "batting" ? pacing : bowling;
  const peers = role === "batting" ? batPeers : bowlPeers;
  const impactBlock = role === "batting" ? impact.data?.batting : impact.data?.bowling;

  // Nothing to rank (never batted/bowled, or the models aren't trained): the card stays out of the way.
  if (!own.data && !own.loading && !impactBlock && !impact.loading) return null;
  if (own.loading || peers.loading || impact.loading) {
    return (
      <Card>
        <Skeleton className="mb-4 h-4 w-56" />
        <div className="space-y-3">
          {Array.from({ length: 6 }, (_, i) => (
            <Skeleton key={i} className="h-5 w-full" />
          ))}
        </div>
      </Card>
    );
  }

  const impactRow: PercentileDatum = {
    key: "impact",
    label: "Impact Rating",
    description:
      "One percentile combining context-adjusted output, runs above average and win probability added. The value shown is career WPA: 1.00 is one whole match won.",
    value: impactBlock ? fmtWpa(impactBlock.total_wpa) : undefined,
    percentile: impactBlock?.impact_rating,
    missing: impactBlock ? `Under ${QUALIFY_BALLS} balls` : "Impact model not available",
  };

  let rows: PercentileDatum[] = [impactRow];
  let balls: number | null = null;
  let poolSize = 0;

  if (role === "batting") {
    const p = pacing.data;
    const pool = batPeers.data ?? [];
    poolSize = pool.length;
    balls = p?.balls ?? null;
    const col = (k: keyof PacingRow) => pool.map((r) => r[k] as number | null);
    rows = [
      impactRow,
      {
        key: "tsr",
        label: "True SR",
        description: "Strike rate minus par: what an average batter would have scored at in the same overs, grounds, seasons and stage of the innings.",
        value: fmtSigned(p?.true_sr_delta, 1),
        percentile: percentileIn(col("true_sr_delta"), p?.true_sr_delta),
      },
      {
        key: "tavg",
        label: "True Average",
        description: "Runs per dismissal minus par. Rewards batters who score without getting out.",
        value: fmtSigned(p?.true_avg_delta, 1),
        percentile: percentileIn(col("true_avg_delta"), p?.true_avg_delta),
      },
      {
        key: "tbnd",
        label: "True Boundary %",
        description: "Share of balls hit for four or six, minus par for the same situations.",
        value: fmtSigned(p?.true_boundary_delta, 1),
        percentile: percentileIn(col("true_boundary_delta"), p?.true_boundary_delta),
      },
      {
        key: "tdot",
        label: "True Dot %",
        description: "Share of balls with no run, minus par. Fewer dots is better, so a low (negative) number ranks high.",
        value: fmtSigned(p?.true_dot_delta, 1),
        percentile: percentileIn(col("true_dot_delta"), p?.true_dot_delta, true),
      },
      {
        key: "nbsr",
        label: "Non-Boundary SR",
        description: "Strike rate off balls that weren't hit for four or six: how well the batter keeps the scoreboard moving between boundaries.",
        value: fmtNum(p?.nbsr, 1),
        percentile: percentileIn(col("nbsr"), p?.nbsr),
      },
    ];
  } else {
    const p = bowling.data;
    const pool = bowlPeers.data ?? [];
    poolSize = pool.length;
    balls = p?.balls ?? null;
    const col = (k: keyof BowlerAnalyticsRow) => pool.map((r) => r[k] as number | null);
    rows = [
      impactRow,
      {
        key: "tecon",
        label: "True Economy",
        description: "Runs per over minus par for the same overs, grounds, seasons and phases. Cheaper is better, so a negative number ranks high.",
        value: fmtSigned(p?.true_econ_delta, 2),
        percentile: percentileIn(col("true_econ_delta"), p?.true_econ_delta, true),
      },
      {
        key: "twkt",
        label: "True Wicket Threat",
        description: "Wickets per four overs minus par.",
        value: fmtSigned(p?.true_wicket_delta, 2),
        percentile: percentileIn(col("true_wicket_delta"), p?.true_wicket_delta),
      },
      {
        key: "tdot",
        label: "True Dot %",
        description: "Share of balls with no run off the bat, minus par. For a bowler more dots is better.",
        value: fmtSigned(p?.true_dot_delta, 1),
        percentile: percentileIn(col("true_dot_delta"), p?.true_dot_delta),
      },
      {
        key: "lift",
        label: "Partner Wicket Lift",
        description: "Extra wickets the bowler at the other end takes in the next over after this bowler's tight overs (6 runs or fewer), per 100 overs. Measures pressure that pays off for a partner.",
        value: fmtSigned(p?.partner_wicket_lift, 1),
        percentile: percentileIn(col("partner_wicket_lift"), p?.partner_wicket_lift),
      },
      {
        key: "fade",
        label: "Spell Durability",
        description: "How much the economy rises from a bowler's first over to their fourth. A smaller rise (or a drop) ranks high.",
        value: fmtSigned(p?.spell_fade_econ, 2),
        percentile: percentileIn(col("spell_fade_econ"), p?.spell_fade_econ, true),
      },
    ];
  }

  const peerWord = role === "batting" ? "batters" : "bowlers";
  const underQualified = isNum(balls) && balls < QUALIFY_BALLS;

  return (
    <Card className="profile-percentiles">
      <SectionTitle
        icon={<BarChart3 size={16} />}
        title="Savant Percentile Profile"
        subtitle={
          <>
            Career {role}, ranked against {poolSize > 0 ? <span className="num">{fmtInt(poolSize)}</span> : "all"} IPL {peerWord} with {fmtInt(QUALIFY_BALLS)}+ balls. Every number is measured against par for the same match situations, and 100 is always best. Split filters don't apply here.
          </>
        }
      />
      <PercentileGroup
        rows={rows}
        valueHeader="Value"
        footer={
          underQualified ? (
            <span className="text-amber">
              Only {fmtInt(balls)} career balls, under the {fmtInt(QUALIFY_BALLS)}-ball qualifying mark. Percentiles are placed among qualified {peerWord}, so read them as rough.
            </span>
          ) : peers.error ? (
            "The peer leaderboard didn't load, so only the Impact Rating is ranked."
          ) : undefined
        }
      />
    </Card>
  );
}
