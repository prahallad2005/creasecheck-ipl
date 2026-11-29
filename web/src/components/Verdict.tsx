import { CircleAlert, CircleCheck, CircleQuestionMark, CircleX, Info } from "lucide-react";
import type { Confidence, Verdict } from "../types/api";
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
