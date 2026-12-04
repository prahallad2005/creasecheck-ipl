import type { MvpFormula, MvpPoints, MvpRole } from "../types/api";
import type { ReactNode } from "react";
import { fmtNum, fmtSigned } from "../lib/format";
import { href } from "../lib/router";
import { C, Pill } from "./ui";

const components = [
  { key: "bat_pts", label: "Bat", color: C.turf },
  { key: "bowl_pts", label: "Bowl", color: "#4f46e5" },
  { key: "clutch_pts", label: "Clutch", color: C.amber },
] as const;

export function MvpRolePill({ role }: { role: MvpRole }) {
  return <Pill tone={role === "All-rounder" ? "amber" : "slate"}>{role}</Pill>;
}

export function MobileMvpCard({ player, role, children }: {
  player: MvpPoints & { player_id: string; display_name: string; rank: number };
  role: MvpRole;
  children: ReactNode;
}) {
  return <li className="space-y-2 rounded-lg border border-hair p-3">
    <div className="grid grid-cols-[auto_minmax(0,1fr)_auto] items-start gap-2">
      <span className="num text-xs font-semibold text-muted">#{player.rank}</span>
      <div className="flex min-w-0 flex-wrap items-center gap-1">
        <a className="break-words text-sm font-bold hover:text-turf hover:underline" href={href("players", [player.player_id])}>{player.display_name}</a>
        <MvpRolePill role={role} />
      </div>
      <div className="text-right">
        <strong className="num block text-base leading-none text-turf">{fmtNum(player.mvp_points, 1)}</strong>
        <span className="text-[10px] font-semibold text-muted">MVP Points</span>
      </div>
    </div>
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted">{children}</div>
    <MvpBreakdown points={player} />
  </li>;
}

export function MvpBreakdown({ points, showValues = false }: { points: MvpPoints; showValues?: boolean }) {
  const positive = components.filter(({ key }) => points[key] > 0);
  const negative = components.filter(({ key }) => points[key] < 0);
  const mixed = positive.length > 0 && negative.length > 0;
  const magnitude = (items: typeof positive) => items.reduce((total, { key }) => total + Math.abs(points[key]), 0);
  const scale = Math.max(magnitude(positive), magnitude(negative), 1);
  const label = components.map(({ key, label }) => `${label} ${fmtSigned(points[key], 1)}`).join(", ");
  const segments = (items: typeof positive) => items.map(({ key, color }) =>
    <span key={key} style={{ backgroundColor: color, width: `${100 * Math.abs(points[key]) / scale}%` }} />);
  return (
    <div className="min-w-24" role="img" aria-label={label} title={label}>
      <div className="flex h-2 overflow-hidden rounded-full bg-ink/8">
        {negative.length > 0 && <div className="flex flex-row-reverse opacity-65" style={{ width: mixed ? "50%" : "100%" }}>{segments(negative)}</div>}
        {mixed && <span className="w-px bg-ink" />}
        {positive.length > 0 && <div className="flex" style={{ width: mixed ? "50%" : "100%" }}>{segments(positive)}</div>}
      </div>
      {showValues && <MvpLegend points={points} />}
    </div>
  );
}

export function MvpLegend({ points }: { points?: MvpPoints }) {
  return <div className="flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-muted">
    {components.map(({ key, label, color }) =>
      <span key={key} className="inline-flex items-center gap-1">
        <span className="inline-block size-2 rounded-full" style={{ backgroundColor: color }} />
        {label}{points && <span className="num text-ink">{fmtSigned(points[key], 1)}</span>}
      </span>
    )}
  </div>;
}

export function MvpExplainer({ formula }: { formula: MvpFormula }) {
  return <details className="rounded-lg border border-hair bg-white px-4 py-3">
    <summary className="cursor-pointer text-sm font-semibold text-ink">How CreaseCheck MVP is calculated</summary>
    <p className="mt-2 text-sm font-semibold text-ink">{formula.summary}</p>
    <p className="mt-1 max-w-4xl text-sm leading-relaxed text-muted">{formula.description}</p>
  </details>;
}
