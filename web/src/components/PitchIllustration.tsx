import { useId } from "react";
import { fmtInt, fmtNum, fmtPct, isNum } from "../lib/format";

interface PitchIllustrationProps {
  venueName: string;
  parScore: number | null;
  chaseWinPct: number | null;
  tossFieldPct: number | null;
  /** Pace economy minus spin economy, in runs per over. */
  spinAdvantage: number | null;
  matches: number;
  eraLabel: string;
}

/** Venue data and the field markings share the same broadcast graphic. */
export function PitchIllustration({ venueName, parScore, chaseWinPct, tossFieldPct, spinAdvantage, matches, eraLabel }: PitchIllustrationProps) {
  const id = useId();
  const turf = `hsl(${Math.max(79, Math.min(180, 151 + 1.5 * ((chaseWinPct ?? 50) - 50) - 29 * (spinAdvantage ?? 0)))} 43% 28%)`;
  const strip = `hsl(${Math.max(28, Math.min(55, 49 - 11 * (spinAdvantage ?? 0)))} 53% ${(parScore ?? 0) >= 175 ? 72 : 62}%)`;
  const badges = [
    { x: 13, y: 29, label: "PAR", value: fmtNum(parScore, 0), line: "M111 51h20l20 30" },
    { x: 337, y: 29, label: "CHASE", value: fmtPct(chaseWinPct, 0), line: "M337 51h-20l-20 30" },
    { x: 13, y: 136, label: "FIELD FIRST", value: fmtPct(tossFieldPct, 0), line: "M111 158h20l19-26" },
    { x: 337, y: 136, label: "MATCHES", value: fmtInt(matches), line: "M337 158h-20l-19-26" },
  ];
  const spinLabel = isNum(spinAdvantage) && Math.abs(spinAdvantage) >= 0.01
    ? ` · ${spinAdvantage > 0 ? "SPIN" : "PACE"} EDGE ${fmtNum(Math.abs(spinAdvantage), 2)} RPO` : "";

  return (
    <svg className="block w-full" viewBox="0 0 448 209" role="img" aria-labelledby={id + "-title"}>
      <title id={id + "-title"}>{venueName} · {eraLabel} · {badges.map(badge => `${badge.label} ${badge.value}`).join(" · ")}{spinLabel}</title>
      <defs>
        <pattern id={id + "-turf"} width="22" height="22" patternUnits="userSpaceOnUse" patternTransform="rotate(-25)">
          <rect width="22" height="22" fill={turf} />
          <rect width="11" height="22" fill="#b9ffac" fillOpacity=".09" />
        </pattern>
        <radialGradient id={id + "-glow"}>
          <stop stopColor={turf} />
          <stop offset="1" stopColor="#071815" />
        </radialGradient>
      </defs>
      <rect width="448" height="209" rx="12" fill={`url(#${id}-glow)`} />
      <g transform="translate(224 102) rotate(-13)" fill="none" stroke="#d8f5d5">
        <ellipse rx="147" ry="80" opacity=".23" strokeDasharray="2 4" strokeWidth="5" />
        <ellipse rx="139" ry="73" opacity=".44" />
        <ellipse rx="132" ry="66" fill={`url(#${id}-turf)`} strokeOpacity=".75" />
        <ellipse rx="120" ry="57" opacity=".28" />
        <rect x="-37" y="-32" width="74" height="64" rx="31" strokeDasharray="3 3" opacity=".78" />
        <rect x="-23" y="-6" width="46" height="12" fill={strip} stroke="none" />
        <path d="M-17-9v18m34-18v18m-38-5h8m26 0h8m-42 10h8m26 0h8" stroke="#fff9ee" transform="translate(0 -5)" />
        <circle r="1.4" fill="#fff9ee" stroke="none" />
      </g>
      <g fontFamily="JetBrains Mono, monospace">
        {badges.map(badge => <g key={badge.label}>
          <path d={badge.line} fill="none" stroke="#c3f3cf" strokeOpacity=".7" />
          <rect x={badge.x} y={badge.y} width="98" height="43" rx="7" fill="#081c19" stroke="#76a88b" />
          <text x={badge.x + 9} y={badge.y + 15} fill="#b8efd1" fontSize="10" fontWeight="700">{badge.label}</text>
          <text x={badge.x + 9} y={badge.y + 34} fill="#f5fff8" fontSize="18" fontWeight="700">{badge.value}</text>
        </g>)}
        <text x="224" y="196" textAnchor="middle" fill="#d6f4e1" fontSize="11" letterSpacing=".6">{eraLabel.toUpperCase()}{spinLabel}</text>
      </g>
    </svg>
  );
}
