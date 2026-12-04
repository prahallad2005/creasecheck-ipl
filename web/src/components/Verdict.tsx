import { useEffect, useRef, useState } from "react";
import { ArrowRight, Check, CircleAlert, CircleCheck, CircleQuestionMark, CircleX, Copy, Info, ListOrdered } from "lucide-react";
import { fmtInt, fmtNum, fmtP, fmtSigned, isNum } from "../lib/format";
import { href } from "../lib/router";
import type { Confidence, FactCheckResult, Verdict } from "../types/api";
import { cx } from "./ui";

export const VERDICT_STYLE: Record<Verdict | "ANSWER", { bg: string; text: string; border: string; solid: string; color: string; icon: typeof CircleCheck; blurb: string }> = {
  ANSWER: { bg: "bg-turf-soft", text: "text-turf", border: "border-turf/30", solid: "bg-turf", color: "#0F766E", icon: ListOrdered, blurb: "Ranked results from IPL deliveries." },
  CONFIRMED: { bg: "bg-turf-soft", text: "text-turf", border: "border-turf/30", solid: "bg-turf", color: "#0F766E", icon: CircleCheck, blurb: "The data backs the claim." },
  "PARTIALLY TRUE": { bg: "bg-amber-soft", text: "text-amber", border: "border-amber/30", solid: "bg-amber", color: "#946017", icon: CircleAlert, blurb: "Directionally right, but weaker or narrower than claimed." },
  BUSTED: { bg: "bg-crimson-soft", text: "text-crimson", border: "border-crimson/30", solid: "bg-crimson", color: "#B73832", icon: CircleX, blurb: "The numbers contradict the claim." },
  UNPROVEN: { bg: "bg-slate-100", text: "text-ink-soft", border: "border-slate-300", solid: "bg-ink-soft", color: "#334155", icon: CircleQuestionMark, blurb: "Enough balls to judge, but the gap could be noise either way: not shown, not ruled out." },
  "SMALL SAMPLE": { bg: "bg-slate-100", text: "text-slate-600", border: "border-slate-300", solid: "bg-slate-500", color: "#64748B", icon: Info, blurb: "Too few balls to call it either way." },
};

export function verdictStyle(v: string) {
  return v in VERDICT_STYLE ? VERDICT_STYLE[v as keyof typeof VERDICT_STYLE] : VERDICT_STYLE["SMALL SAMPLE"];
}

export function comparisonCaption(label: string) {
  return `vs ${label.replace(/^against\s+/i, "")}`;
}

export function verdictMetricDigits(label: string | null | undefined) {
  if (/^(?:Runs|Wickets|Sixes|Fours|Boundaries)$/.test(label ?? "")) return 0;
  return /^(?:Bowling Average|Bowling SR|(?:Adjusted )?Economy)$/.test(label ?? "") ? 2 : 1;
}

export function VerdictCompareLink({ result, players = [] }: { result: FactCheckResult; players?: { id: string; name: string }[] }) {
  const e = result.parsed_intent.entities;
  const opponent = e.opponent_player_id ?? e.bowler_id;
  const ids = result.compare_ids ?? [e.player_id, opponent].filter((id): id is string => typeof id === "string");
  const pair = ids.length === 2 ? ids : players.map(player => player.id);
  if (pair.length !== 2) return null;
  const names = new Map(players.map(player => [player.id, player.name]));
  if (typeof e.player_id === "string" && e.player) names.set(e.player_id, String(e.display_name ?? e.player));
  const opponentName = e.opponent_display_name ?? e.bowler_display_name ?? e.opponent ?? e.bowler;
  if (typeof opponent === "string" && typeof opponentName === "string") names.set(opponent, opponentName);
  const [from, to] = Array.isArray(e.seasons) ? e.seasons : [];
  const role = e.role === "bowling" || e.role === "batting" ? e.role : "overall";
  const style = result.parsed_intent.claim_type === "player_comparison" ? e.bowling_type : undefined;
  return <a className="cc-action" href={href("compare", [], {
    ids: pair.join(","), role, phase: e.phase, season_from: from >= 2008 ? from : undefined,
    season_to: to <= 2027 ? to : undefined,
    ground: e.ground, innings: typeof e.delivery_innings === "number" ? e.delivery_innings : e.innings,
    bowling_category: style === "Spin" || style === "Pace" ? style : undefined,
    bowling_type: style && !["Spin", "Pace", "Left-arm Spin"].includes(style) ? style : undefined,
  })}>
    {names.has(pair[0]) && names.has(pair[1]) ? `Compare ${names.get(pair[0])} vs ${names.get(pair[1])}` : "Compare these two"} <ArrowRight size={14} />
  </a>;
}

export function VerdictBadge({ verdict, size = "sm" }: { verdict: Verdict | string; size?: "sm" | "lg" }) {
  const s = verdictStyle(verdict);
  const Icon = s.icon;
  if (size === "lg") {
    return (
      <span className={cx("inline-flex items-center gap-2 rounded-md px-3.5 py-2 text-base font-extrabold tracking-wide text-white shadow-sm", s.solid)}>
        <Icon size={22} strokeWidth={2.5} />
        {verdict}
      </span>
    );
  }
  return (
    <span className={cx("inline-flex items-center gap-1 whitespace-nowrap rounded border px-2 py-1 text-[10px] font-bold tracking-wider", s.bg, s.text, s.border)}>
      <Icon size={12} strokeWidth={2.5} />
      {verdict}
    </span>
  );
}

export function ConfidencePill({ confidence }: { confidence: Confidence | string }) {
  const bars = confidence === "High" ? 3 : confidence === "Medium" ? 2 : 1;
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full border border-hair bg-white px-2.5 py-1 text-xs font-semibold text-ink-soft">
      <span className="flex items-end gap-[2px]">
        {[1, 2, 3].map((i) => (
          <span key={i} className={cx("w-[3px] rounded-sm", i <= bars ? "bg-ink" : "bg-slate-200")} style={{ height: 4 + i * 3 }} />
        ))}
      </span>
      {confidence} confidence
    </span>
  );
}

/**
 * Three plain-text lines a producer can paste into a chat or a broadcast script:
 * the verdict, the number behind it, and the sample and significance test.
 */
export function verdictSummary(r: FactCheckResult): string {
  if (r.leaderboard) return [`“${r.claim}”`, r.headline, r.explanation, "CreaseCheck"].join("\n");
  const m = r.primary_metric;
  const st = r.statistics;
  const unit = m?.unit ?? "";
  const digits = verdictMetricDigits(m?.label);
  const line1 = `${r.verdict} (${r.confidence} confidence): "${r.claim}"`;
  const basis = r.comparison_lenses?.find(lens => lens.is_verdict_basis);
  const survival = basis?.secondary;
  const pValue = (value: number | null | undefined) => `p ${isNum(value) && value < 0.001 ? fmtP(value) : `= ${fmtP(value)}`}`;
  if (m && survival && isNum(basis?.secondary_p_value)) {
    const scoring = m.label === "Strike Rate" ? "SR" : m.label;
    const outs = /wicket/i.test(survival.label) ? "balls/wicket" : "balls/out";
    return [line1,
      `${fmtNum(m.actual)} vs ${fmtNum(m.baseline)} ${scoring}, ${pValue(basis?.p_value)}; ${fmtNum(survival.actual)} vs ${fmtNum(survival.baseline)} ${outs}, ${pValue(basis?.secondary_p_value)}`,
      `${fmtInt(basis.sample)} ${basis.sample_unit} · ${basis.label} · CreaseCheck`,
    ].join("\n");
  }
  const line2 =
    m && isNum(m.actual)
      ? `${m.label}: ${fmtNum(m.actual, digits)}${unit}${isNum(m.baseline) ? ` ${comparisonCaption(r.comparator_label ?? "reference")} ${fmtNum(m.baseline, digits)}${unit}` : ""}${isNum(m.delta) ? ` (${fmtSigned(m.delta, digits)}${unit})` : ""}`
      : r.verdict_line || r.headline;
  const line3 = st
    ? `${pValue(st.p_value)}${isNum(st.p_value) ? (st.p_value < 0.05 ? " (significant at 5%)" : " (not significant)") : ""} · n = ${fmtInt(st.sample_size)} ${st.sample_unit} · CreaseCheck`
    : "No significance test: the claim did not match a testable pattern · CreaseCheck";
  return [line1, line2, line3].join("\n");
}

async function writeClipboard(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    // Clipboard API is blocked on plain-http origins other than localhost; fall back to a hidden textarea.
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try {
      ok = document.execCommand("copy");
    } catch {
      ok = false;
    }
    ta.remove();
    return ok;
  }
}

export function CopySummaryButton({ result, compact, className }: { result: FactCheckResult; compact?: boolean; className?: string }) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const copy = async () => {
    const ok = await writeClipboard(verdictSummary(result));
    setState(ok ? "copied" : "failed");
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setState("idle"), 1600);
  };

  const label = state === "copied" ? "Copied" : state === "failed" ? "Copy failed" : "Copy summary";
  return (
    <button
      type="button"
      onClick={(e) => {
        e.stopPropagation();
        void copy();
      }}
      title="Copy a 3-line summary: verdict, numbers, p-value"
      aria-live="polite"
      className={cx(
        "inline-flex shrink-0 items-center gap-1.5 rounded-lg border text-xs font-semibold transition-colors",
        compact ? "px-2 py-1" : "px-3 py-1.5",
        state === "copied" ? "border-turf/40 bg-turf-soft text-turf" : state === "failed" ? "border-crimson/30 bg-crimson-soft text-crimson" : "border-hair bg-white text-ink-soft hover:border-ink hover:text-ink",
        className,
      )}
    >
      {state === "copied" ? <Check size={compact ? 12 : 13} strokeWidth={2.5} /> : <Copy size={compact ? 12 : 13} />}
      {compact && state === "idle" ? <span className="sr-only sm:not-sr-only">{label}</span> : label}
    </button>
  );
}
