import { usePlotArea, useXAxisScale, useYAxisScale } from "recharts";
import { C } from "./ui";

interface ScatterDot {
  x: number;
  y: number;
  radius?: number;
}

export interface ScatterCallout extends ScatterDot {
  label: string;
  color: string;
}

const directions = [
  [1, -1], [-1, -1], [1, 1], [-1, 1],
  [0, -1], [0, 1], [1, 0], [-1, 0],
  [2, -1], [-2, -1], [2, 1], [-2, 1],
  [1, -2], [-1, -2], [1, 2], [-1, 2],
] as const;
const gaps = [5, 12, 21, 30, 40, 52, 64, 80, 96];
const labelHeight = 16;
const clamp = (value: number, min: number, max: number) => Math.max(min, Math.min(value, max));

interface Box {
  left: number;
  right: number;
  top: number;
  bottom: number;
}

function nearestPoint(x: number, y: number, box: Box) {
  return { x: clamp(x, box.left, box.right), y: clamp(y, box.top, box.bottom) };
}

export function ScatterCallouts({ points, obstacles }: { points: ScatterCallout[]; obstacles?: ScatterDot[] }) {
  const plot = usePlotArea();
  const xScale = useXAxisScale();
  const yScale = useYAxisScale();
  if (!plot || !xScale || !yScale) return null;

  const scaleDots = <T extends ScatterDot,>(rows: T[]) => rows.flatMap(point => {
    const x = xScale(point.x);
    const y = yScale(point.y);
    return typeof x === "number" && Number.isFinite(x) && typeof y === "number" && Number.isFinite(y)
      ? [{ ...point, x, y, radius: point.radius ?? 9 }] : [];
  });
  const dots = scaleDots(points);
  const blockers = obstacles ? scaleDots(obstacles) : dots;
  const labels: { x: number; y: number; box: Box; label: string; color: string; stem: { x1: number; y1: number; x2: number; y2: number } }[] = [];
  for (const dot of dots) {
    // Monospace text keeps the measured box stable as the chart resizes or fonts load.
    const width = dot.label.length * 6.4 + 4;
    if (width > plot.width || labelHeight > plot.height) continue;
    const halfWidth = width / 2;
    const halfHeight = labelHeight / 2;
    const candidates = gaps.flatMap(gap => directions.map(([dx, dy]) => {
      const offset = (dot.radius + gap) / Math.hypot(dx, dy);
      const x = clamp(dot.x + Math.sign(dx) * halfWidth + dx * offset, plot.x + halfWidth, plot.x + plot.width - halfWidth);
      const y = clamp(dot.y + Math.sign(dy) * halfHeight + dy * offset, plot.y + halfHeight, plot.y + plot.height - halfHeight);
      return { x, y, box: { left: x - halfWidth, right: x + halfWidth, top: y - halfHeight, bottom: y + halfHeight } };
    }));
    const placement = candidates.find(({ box }) => {
      if (labels.some(({ box: other }) => box.left < other.right + 3 && box.right > other.left - 3
        && box.top < other.bottom + 2 && box.bottom > other.top - 2)) return false;
      return blockers.every(({ x, y, radius }) => {
        const clearance = radius + 3;
        const dx = Math.max(box.left - x, 0, x - box.right);
        const dy = Math.max(box.top - y, 0, y - box.bottom);
        return dx * dx + dy * dy >= clearance * clearance;
      });
    });
    if (!placement) continue;
    const edge = nearestPoint(dot.x, dot.y, placement.box);
    const dx = edge.x - dot.x;
    const dy = edge.y - dot.y;
    const start = (dot.radius + 1) / Math.hypot(dx, dy);
    labels.push({ ...placement, label: dot.label, color: dot.color,
      stem: { x1: dot.x + dx * start, y1: dot.y + dy * start, x2: edge.x, y2: edge.y } });
  }

  return <g aria-hidden="true" pointerEvents="none">
    {labels.map(item => <line key={item.label} {...item.stem} stroke={item.color} strokeOpacity={0.65} strokeLinecap="round" />)}
    {labels.map(item => (
      <text key={item.label} x={item.x} y={item.y} textAnchor="middle" dominantBaseline="central" fontFamily="var(--font-mono)"
        fontSize={10} fontWeight={700} fill={C.ink} stroke="white" strokeWidth={3} strokeLinejoin="round" paintOrder="stroke">
        {item.label}
      </text>
    ))}
  </g>;
}

/** Prioritize requested labels, then fill any remaining slots with chart extremes. */
export function spotlightPoints<T>(points: T[], names: string[], nameOf: (point: T) => string, coordinates: (point: T) => ScatterCallout, limit: number) {
  const rows = points.map(point => ({ name: nameOf(point).toLowerCase(), point: coordinates(point) }));
  const named = names.flatMap(name => rows.find(row => row.name.includes(name)) ?? []);
  const frontier = (["x", "y"] as const).flatMap(axis => {
    const ranked = [...rows].sort((a, b) => a.point[axis] - b.point[axis]);
    return [ranked[0], ranked.at(-1)].filter(row => row !== undefined);
  });
  return [...new Set([...named, ...frontier])].slice(0, limit).map(row => row.point);
}
