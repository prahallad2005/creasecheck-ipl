export const DASH = "—";

export function isNum(v: unknown): v is number {
  return typeof v === "number" && Number.isFinite(v);
}

export function fmtInt(v: number | null | undefined): string {
  return isNum(v) ? Math.round(v).toLocaleString("en-IN") : DASH;
}

export function fmtNum(v: number | null | undefined, digits = 1): string {
  return isNum(v) ? v.toFixed(digits) : DASH;
}

export function fmtPct(v: number | null | undefined, digits = 1): string {
  return isNum(v) ? `${v.toFixed(digits)}%` : DASH;
}

/** For probabilities stored as 0..1. */
export function fmtProb(v: number | null | undefined, digits = 1): string {
  return isNum(v) ? `${(v * 100).toFixed(digits)}%` : DASH;
}

export function fmtSigned(v: number | null | undefined, digits = 1, unit = ""): string {
  if (!isNum(v)) return DASH;
  const s = v.toFixed(digits);
  return `${v > 0 ? "+" : ""}${s}${unit}`;
}

export function fmtP(v: number | null | undefined): string {
  if (!isNum(v)) return DASH;
  if (v < 0.001) return "< 0.001";
  return v.toFixed(3);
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
