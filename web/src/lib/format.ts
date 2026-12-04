export const DASH = "—";

export function isNum(v: unknown): v is number {
  return typeof v === "number" && Number.isFinite(v);
}

export function fmtInt(v: number | null | undefined): string {
  if (!isNum(v)) return DASH;
  const rounded = Math.round(v);
  return (rounded === 0 ? 0 : rounded).toLocaleString("en-IN");
}

export function fmtCount(count: number, plural: string): string {
  const unit = count !== 1 || plural === "innings" ? plural : plural === "matches" ? "match" : plural.replace(/s$/, "");
  return `${fmtInt(count)} ${unit}`;
}

export function fmtNum(v: number | null | undefined, digits = 1): string {
  if (!isNum(v)) return DASH;
  const fixed = v.toFixed(digits);
  return Number(fixed) === 0 ? fixed.replace(/^-/, "") : fixed;
}

export function fmtPct(v: number | null | undefined, digits = 1): string {
  return isNum(v) ? `${fmtNum(v, digits)}%` : DASH;
}

/** For probabilities stored as 0..1. */
export function fmtProb(v: number | null | undefined, digits = 1): string {
  return isNum(v) ? fmtPct(v * 100, digits) : DASH;
}

export function fmtSigned(v: number | null | undefined, digits = 1, unit = ""): string {
  if (!isNum(v)) return DASH;
  const fixed = fmtNum(v, digits);
  return `${Number(fixed) > 0 ? "+" : ""}${fixed}${unit}`;
}

export function fmtP(v: number | null | undefined): string {
  if (!isNum(v)) return DASH;
  if (v < 0.001) return "< 0.001";
  return fmtNum(v, 3);
}

export function fmtDate(v: string | null | undefined): string {
  if (!v) return DASH;
  const d = new Date(v);
  if (Number.isNaN(d.getTime())) return v;
  return d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}

/** Strip the trailing city from a canonical venue for compact labels. */
export function shortVenue(v: string | null | undefined): string {
  if (!v) return DASH;
  return v.split(",")[0];
}

/** Overs like 3.4 → "3.4"; balls → overs string. */
export function ballsToOvers(balls: number | null | undefined): string {
  if (!isNum(balls)) return DASH;
  return `${Math.floor(balls / 6)}.${balls % 6}`;
}

export function sumBy<T>(rows: T[], f: (r: T) => number | null | undefined): number {
  return rows.reduce((acc, r) => acc + (f(r) ?? 0), 0);
}

export function cricketScore(runs: number, wickets: number): string {
  return wickets === 10 ? runs + " all out" : runs + "/" + wickets;
}

export function formatInningsScore(score: string): string;
export function formatInningsScore(score: string | null | undefined): string | null | undefined;
export function formatInningsScore(score: string | null | undefined) {
  return score?.replace(/^(\d+)\/10\b/, "$1 all out") ?? score;
}
