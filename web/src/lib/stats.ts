import type { MatchupRow, Role, SplitStatRow, SummaryBlock, TopMatchups } from "../types/api";
import { isNum } from "./format";

type StatLike = Partial<Pick<SplitStatRow, "dismissals_or_wickets" | "wickets" | "dismissals" | "economy" | "strike_rate" | "average" | "runs" | "balls">>;

/** Outs for a row of either role: split rows ship `dismissals_or_wickets`, leaderboard rows `wickets`/`dismissals`. */
export function outs(r: StatLike): number | null {
  const v = r.dismissals_or_wickets ?? r.wickets ?? r.dismissals;
  return isNum(v) ? v : null;
}

/** Economy; computed from runs/balls only when the backend returned null (zero balls). */
export function economy(r: StatLike): number | null {
  if (isNum(r.economy)) return r.economy;
  if (isNum(r.runs) && isNum(r.balls) && r.balls > 0) return (r.runs / r.balls) * 6;
  return null;
}

export function strikeRate(r: StatLike): number | null {
  if (isNum(r.strike_rate)) return r.strike_rate;
  if (isNum(r.runs) && isNum(r.balls) && r.balls > 0) return (r.runs / r.balls) * 100;
  return null;
}

/** Bowling strike rate: balls per wicket. */
export function bowlingSR(r: StatLike): number | null {
  const w = outs(r);
  if (isNum(r.balls) && isNum(w) && w > 0) return r.balls / w;
  return null;
}

export function average(r: StatLike): number | null {
  if (isNum(r.average)) return r.average;
  const w = outs(r);
  if (isNum(r.runs) && isNum(w) && w > 0) return r.runs / w;
  return null;
}

/** Split tables hold both roles' rows, tagged by `role`. */
export function forRole<T extends { role: Role }>(rows: T[] | undefined, role: Role): T[] {
  return (rows ?? []).filter((r) => r.role === role);
}

export function unwrapSummary<T>(s: SummaryBlock<T> | null | undefined): { overall: T | null; filtered: T | null } {
  return { overall: s?.overall ?? null, filtered: s?.filtered ?? null };
}

/** `top_matchups.bowlers_faced` holds the player's batting rows; `batters_bowled_to` their bowling rows. */
export function splitMatchups(tm: TopMatchups | null | undefined): { faced: MatchupRow[]; bowledTo: MatchupRow[] } {
  return { faced: tm?.bowlers_faced ?? [], bowledTo: tm?.batters_bowled_to ?? [] };
}
