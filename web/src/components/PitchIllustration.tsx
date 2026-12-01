/** A field diagram for the fact-check desk. The infield is two semicircles joined at the wickets. */
export function PitchIllustration() {
  return (
    <svg className="pitch-illustration" viewBox="0 0 450 340" fill="none" aria-hidden="true">
      <defs>
        <pattern id="outfield-stripes" width="48" height="48" patternUnits="userSpaceOnUse" patternTransform="rotate(-24)">
          <rect width="48" height="48" fill="#235c4c" />
          <rect width="24" height="48" fill="#2b6553" />
        </pattern>
        <pattern id="pitch-grid" width="16" height="16" patternUnits="userSpaceOnUse">
          <circle cx="1" cy="1" r=".7" fill="#bfd0b6" opacity=".33" />
        </pattern>
      </defs>
      <rect width="450" height="340" fill="url(#pitch-grid)" />
      <g transform="translate(225 170) rotate(-24)">
        <g stroke="#a2beaa">
          <ellipse rx="188" ry="140" opacity=".25" />
          <ellipse rx="182" ry="134" strokeDasharray="1 4" strokeWidth="5" opacity=".35" />
          <ellipse rx="176" ry="128" opacity=".5" />
          <ellipse rx="168" ry="121" fill="url(#outfield-stripes)" />
          <ellipse rx="163" ry="116" stroke="#d5dfbf" strokeWidth="1.5" />
        </g>
        <rect x="-52" y="-67" width="104" height="134" rx="52" stroke="#d4e1c3" strokeDasharray="3 4" />
        <rect x="-6" y="-20" width="12" height="40" fill="#d5c9a0" />
        <path d="M-10 -14h20 M-10 14h20 M-5 -18v7 M5 -18v7 M-5 18v-7 M5 18v-7" stroke="#f7f4df" />
      </g>
      <g stroke="#c1cdb6" strokeWidth=".8">
        <path d="M143 86 123 54H70" />
        <path d="m282 174 24 26h57" />
        <path d="m229 181 24 67h54" />
      </g>
      <g fill="#ecedd7" fontSize="8.5" fontFamily="JetBrains Mono, monospace" letterSpacing="1">
        <text x="70" y="49">BOUNDARY</text>
        <text x="307" y="195">INFIELD</text>
        <text x="255" y="243">22 YARDS</text>
      </g>
      <g fill="#ede8cb">
        <circle cx="143" cy="86" r="2" /><circle cx="282" cy="174" r="2" /><circle cx="229" cy="181" r="2" />
      </g>
    </svg>
  );
}
