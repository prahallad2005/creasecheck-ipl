import { C } from "./ui";
import type { BowlerQuadrant } from "../types/api";

/**
 * Bowler Kimber quadrants: runs conceded vs par (cheaper is better) against wickets vs par.
 * Shared by the Impact page scatter and the player-profile bowling card so colours match.
 */
export const BOWLER_QUADRANTS: { key: BowlerQuadrant; label: string; color: string; blurb: string }[] = [
  { key: "All-Round Elite", label: "All-Round Elite", color: C.turf, blurb: "Cheaper than par and takes more wickets than par" },
  { key: "Strike Enforcer", label: "Strike Enforcers", color: C.amber, blurb: "Takes wickets, but at a cost in runs" },
  { key: "Defensive Strangler", label: "Defensive Stranglers", color: "#2563EB", blurb: "Keeps it tight without taking extra wickets" },
  { key: "Expensive / Below Par", label: "Expensive / Below Par", color: C.crimson, blurb: "Costs runs and takes fewer wickets than par" },
];

export const bowlerQuadrantInfo = (q: BowlerQuadrant | null | undefined) => BOWLER_QUADRANTS.find((x) => x.key === q);
export const bowlerQuadrantColor = (q: BowlerQuadrant | null | undefined) => bowlerQuadrantInfo(q)?.color ?? C.muted;
