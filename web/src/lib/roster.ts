import type { FranchiseRosterMetadata } from "../types/api";
import { fmtCount, fmtNum, isNum } from "./format";

export type HistoricalPlayer = { player_id: string; has_ipl_history?: boolean };

export function hasIplHistory(player: HistoricalPlayer) {
  return !player.player_id.startsWith("ipl2027:") && player.has_ipl_history !== false;
}

export function auctionAvailability(roster: Partial<{ [K in "purse_remaining_cr" | "slots_remaining" | "overseas_slots_remaining"]: FranchiseRosterMetadata[K] | null }>) {
  return [
    isNum(roster.purse_remaining_cr) && `₹${fmtNum(roster.purse_remaining_cr, 2)} Cr purse`,
    isNum(roster.slots_remaining) && fmtCount(roster.slots_remaining, "slots"),
    isNum(roster.overseas_slots_remaining) && `${roster.overseas_slots_remaining} OS`,
  ].filter(Boolean).join(" · ");
}
