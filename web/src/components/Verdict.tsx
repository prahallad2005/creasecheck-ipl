import { useEffect, useRef, useState } from "react";
import { Check, CircleAlert, CircleCheck, CircleQuestionMark, CircleX, Copy, Info } from "lucide-react";
import { fmtInt, fmtNum, fmtP, fmtSigned, isNum } from "../lib/format";
import type { Confidence, FactCheckResult, Verdict } from "../types/api";
import { cx } from "./ui";

export const VERDICT_STYLE: Record<Verdict, { bg: string; text: string; border: string; solid: string; color: string; icon: typeof CircleCheck; blurb: string }> = {
  CONFIRMED: { bg: "bg-turf-soft", text: "text-turf", border: "border-turf/30", solid: "bg-turf", color: "#0F766E", icon: CircleCheck, blurb: "The data backs the claim." },
  "PARTIALLY TRUE": { bg: "bg-amber-soft", text: "text-amber", border: "border-amber/30", solid: "bg-amber", color: "#D97706", icon: CircleAlert, blurb: "Directionally right, but weaker or narrower than claimed." },
  BUSTED: { bg: "bg-crimson-soft", text: "text-crimson", border: "border-crimson/30", solid: "bg-crimson", color: "#DC2626", icon: CircleX, blurb: "The numbers contradict the claim." },
  UNPROVEN: { bg: "bg-slate-100", text: "text-ink-soft", border: "border-slate-300", solid: "bg-ink-soft", color: "#334155", icon: CircleQuestionMark, blurb: "Enough balls to judge, but the gap could be noise either way: not shown, not ruled out." },
  "SMALL SAMPLE": { bg: "bg-slate-100", text: "text-slate-600", border: "border-slate-300", solid: "bg-slate-500", color: "#64748B", icon: Info, blurb: "Too few balls to call it either way." },
};

export function verdictStyle(v: string) {
  return v in VERDICT_STYLE ? VERDICT_STYLE[v as Verdict] : VERDICT_STYLE["SMALL SAMPLE"];
}

export function VerdictBadge({ verdict, size = "sm" }: { verdict: Verdict | string; size?: "sm" | "lg" }) {
  const s = verdictStyle(verdict);
  const Icon = s.icon;
  if (size === "lg") {
    return (
      <span className={cx("inline-flex items-center gap-2 rounded-xl px-4 py-2 text-lg font-extrabold tracking-wide text-white shadow-sm", s.solid)}>
        <Icon size={22} strokeWidth={2.5} />
        {verdict}
      </span>
    );
  }
  return (
    <span className={cx("inline-flex items-center gap-1 whitespace-nowrap rounded-md border px-2 py-0.5 text-[10px] font-bold tracking-wider", s.bg, s.text, s.border)}>
      <Icon size={12} strokeWidth={2.5} />
      {verdict}
    </span>
  );
}

export function ConfidencePill({ confidence }: { confidence: Confidence | string }) {
  const bars = confidence === "High" ? 3 : confidence === "Medium" ? 2 : 1;
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full border border-hair bg-white px-2.5 py-1 text-[11px] font-semibold text-ink-soft">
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
 * the verdict, the number behind it against the league, and the significance test.
 */
export function verdictSummary(r: FactCheckResult): string {
  const m = r.primary_metric;
  const st = r.statistics;
  const unit = m?.unit ?? "";
  const line1 = `${r.verdict} (${r.confidence} confidence): "${r.claim}"`;
  const line2 =
    m && isNum(m.actual)
      ? `${m.label}: ${fmtNum(m.actual)}${unit} vs league ${fmtNum(m.baseline)}${unit}${isNum(m.delta) ? ` (${fmtSigned(m.delta, 1)}${unit})` : ""}`
      : r.headline;
  const line3 = st
    ? `p = ${fmtP(st.p_value)}${isNum(st.p_value) ? (st.p_value < 0.05 ? " (significant at 5%)" : " (not significant)") : ""} · n = ${fmtInt(st.sample_size)} ${st.sample_unit} · CreaseCheck`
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
        "inline-flex shrink-0 items-center gap-1.5 rounded-lg border font-semibold transition-colors",
        compact ? "px-2 py-1 text-[11px]" : "px-3 py-1.5 text-[12px]",
        state === "copied" ? "border-turf/40 bg-turf-soft text-turf" : state === "failed" ? "border-crimson/30 bg-crimson-soft text-crimson" : "border-hair bg-white text-ink-soft hover:border-ink hover:text-ink",
        className,
      )}
    >
      {state === "copied" ? <Check size={compact ? 12 : 13} strokeWidth={2.5} /> : <Copy size={compact ? 12 : 13} />}
      {compact && state === "idle" ? <span className="sr-only sm:not-sr-only">{label}</span> : label}
    </button>
  );
}
