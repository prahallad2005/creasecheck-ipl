import { C } from "./ui";
import type { KimberQuadrant } from "../types/api";

/** Kimber quadrants by boundary % vs par (up) and dot % vs par (fewer = better). Shared by the Impact page and player profiles. */
export const QUADRANTS: { key: KimberQuadrant; label: string; color: string; blurb: string }[] = [
  { key: "Elite Destroyer", label: "Elite Destroyers", color: C.turf, blurb: "More boundaries and fewer dot balls than par" },
  { key: "Power Hitter", label: "Power Hitters", color: C.amber, blurb: "More boundaries than par, but more dot balls too" },
  { key: "Strike Rotator", label: "Strike Rotators", color: "#2563EB", blurb: "Fewer boundaries than par, but rarely stuck on a dot" },
  { key: "Anchor / Accumulator", label: "Anchors", color: C.slate, blurb: "Slower than par, but out less often" },
  { key: "Below Par", label: "Below Par", color: C.crimson, blurb: "Slower than par and out more often" },
];

export const quadrantInfo = (q: KimberQuadrant | null | undefined) => QUADRANTS.find((x) => x.key === q);
export const quadrantColor = (q: KimberQuadrant | null | undefined) => quadrantInfo(q)?.color ?? C.muted;
