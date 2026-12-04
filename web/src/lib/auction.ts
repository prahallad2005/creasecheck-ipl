import type { AuctionFranchisePreset, AuctionLot, AuctionPlayer, AuctionPoolResponse, PlayerDna6 } from "../types/api";
import { hasIplHistory } from "./roster";

export type ValuationLens = "3yr" | "1yr";
export const phaseLabels = {
  pp_bat: "PP Bat", middle_bat: "Mid Bat", death_bat: "Death Bat",
  pp_bowl: "PP Bowl", middle_spin: "Mid Spin", death_bowl: "Death Bowl",
} satisfies Record<keyof PlayerDna6, string>;
export const phaseKeys = Object.keys(phaseLabels) as (keyof PlayerDna6)[];
export const priceFor = (player: AuctionPlayer, lens: ValuationLens) => lens === "3yr" ? player.fair_cr : player.win_now_cr;
export const warFor = (player: AuctionPlayer, lens: ValuationLens) => lens === "3yr" ? player.projected_3yr_war : player.recent_war;

type Signing = { player: AuctionPlayer; price: number; retained?: boolean; reserve?: boolean };
export type Franchise = { preset: AuctionFranchisePreset; purse: number; overseas: number; signings: Signing[] };
type Bid = { bidder: number; price: number };
export type Auction = {
  seed: number;
  user: number;
  index: number;
  teams: Franchise[];
  bids: Bid[];
  passed: boolean;
  hammered: boolean;
};

export const AUCTION_STATE_KEY = "creasecheck:auction_state_v1";
export const DRAFTED_ROSTER_KEY = "creasecheck:drafted_roster_v1";
export const ROLE_COVER = { WK: 2, BAT: 5, AR: 3, BOWL: 5 };
export function tradedFrom(franchise: AuctionFranchisePreset, playerName: string) {
  return franchise.notable_trades?.map(trade => trade.split(" ← "))
    .find(([name]) => name.toLowerCase() === playerName.toLowerCase())?.[1];
}

export function squadRole(player: AuctionPlayer) {
  const role = player.lineup_role ?? player.primary_role;
  return player.is_keeper ? "WK" : role === "All-Rounder" ? "AR" : role === "Bowler" ? "BOWL" : "BAT";
}

export function auctionPoolVersion(pool: AuctionPoolResponse) {
  const encoded = JSON.stringify(pool);
  let hash = 0;
  for (let i = 0; i < encoded.length; i++) hash = Math.imul(31, hash) + encoded.charCodeAt(i) | 0;
  return `${pool.squad_season}:${encoded.length}:${hash}`;
}

type SavedAuction = Omit<Auction, "teams"> & {
  teams: { purse: number; overseas: number; signings: (Omit<Signing, "player"> & { id: string })[] }[];
};

export function saveAuction(version: string, auction: Auction | null) {
  try {
    if (!auction) {
      sessionStorage.removeItem(AUCTION_STATE_KEY);
      return;
    }
    const state: SavedAuction = { ...auction, teams: auction.teams.map(({ purse, overseas, signings }) => ({
      purse, overseas, signings: signings.map(({ player, ...signing }) => ({ ...signing, id: player.player_id })),
    })) };
    sessionStorage.setItem(AUCTION_STATE_KEY, JSON.stringify({ version, state }));
  } catch { /* The current draft still works without storage. */ }
}

export function restoreAuction(pool: AuctionPoolResponse, version: string): Auction | null {
  try {
    const saved = JSON.parse(sessionStorage.getItem(AUCTION_STATE_KEY) ?? "null") as { version: string; state: SavedAuction } | null;
    if (!saved || saved.version !== version) return null;
    const state = saved.state;
    if (!Number.isInteger(state.index) || state.index < 0 || state.index > pool.lots.length
      || !pool.franchises[state.user] || state.teams.length !== pool.franchises.length
      || state.bids.some(bid => !pool.franchises[bid.bidder] || !Number.isInteger(bid.price))) return null;
    const players = new Map([...pool.lots, ...pool.reserve_lots, ...pool.franchises.flatMap(team => team.retained_core)]
      .map(player => [player.player_id, player]));
    const teams = state.teams.map(({ signings, ...team }, index) => ({
      ...team, preset: pool.franchises[index],
      signings: signings.map(({ id, ...signing }) => {
        const player = players.get(id);
        if (!player || !Number.isInteger(signing.price)) throw new Error("Invalid stored signing");
        return { ...signing, player };
      }),
    }));
    return { ...state, teams };
  } catch { return null; }
}

const cents = (price: number) => Math.round(price * 100);
export const crores = (price: number) => price / 100;
const reserveFor = (pool: AuctionPoolResponse, team: Franchise) =>
  cents(pool.reserve_price_cr) * Math.max(0, pool.squad_target - team.signings.length - 1);

export const leader = (auction: Auction) => auction.bids.at(-1);
const bowlingOvers = (team: Franchise) => team.signings.reduce((sum, row) => sum + row.player.bowling_overs_cap, 0);
export const hasKeeper = (team: Franchise) => team.signings.some(row => row.player.is_keeper);

export function startAuction(pool: AuctionPoolResponse, team: string, seed: number): Auction {
  return {
    seed, user: pool.franchises.findIndex(row => row.team === team), index: 0, bids: [], passed: false, hammered: false,
    teams: pool.franchises.map(preset => ({
      preset, purse: cents(preset.purse_remaining_cr ?? preset.remaining_purse_cr), overseas: preset.overseas_count,
      signings: preset.retained_core.map(player => ({ player, retained: true, price: cents(player.retention_charge_cr) })),
    })),
  };
}

// Integer prices keep the ladder and reserve exact through every bid.
export function nextPrice(pool: AuctionPoolResponse, lot: AuctionLot, current?: Bid) {
  if (!current) return cents(lot.base_price_cr);
  const step = pool.increment_ladder.find(row => row.up_to_cr == null || current.price <= cents(row.up_to_cr));
  return current.price + cents(step?.increment_cr ?? 0.25);
}

export function bidBlock(pool: AuctionPoolResponse, auction: Auction, lot: AuctionLot, bidder: number, price: number) {
  const team = auction.teams[bidder];
  if (leader(auction)?.bidder === bidder) return "Your paddle holds the highest bid.";
  if (team.signings.length >= pool.squad_target) return "Your squad is full.";
  if (lot.is_overseas && team.overseas >= pool.squad_overseas_limit) return "Your overseas slots are full.";
  if (price > team.purse) return "Your remaining purse cannot cover this bid.";
  if (price + reserveFor(pool, team) > team.purse) return "Purse reserved for your remaining squad spots.";
  return "";
}

function seededUnit(seed: number, lot: number, team: number) {
  let value = seed ^ Math.imul(lot + 1, 0x9e3779b9) ^ Math.imul(team + 1, 0x85ebca6b);
  value = Math.imul(value ^ (value >>> 16), 0x7feb352d);
  value = Math.imul(value ^ (value >>> 15), 0x846ca68b);
  return ((value ^ (value >>> 16)) >>> 0) / 0x100000000;
}

export function needs(preset: AuctionFranchisePreset, signings: Signing[] = []) {
  return phaseKeys.map(key => {
    const cover = signings.filter(row => !row.retained && row.player.dna[key] > 55).length;
    return { key, weight: preset.gap_weights[key] / (1 + 0.28 * cover) };
  }).sort((left, right) => right.weight - left.weight);
}

function maxBid(pool: AuctionPoolResponse, auction: Auction, lot: AuctionLot, bidder: number) {
  const team = auction.teams[bidder];
  const role = squadRole(lot);
  const counts = { WK: 0, BAT: 0, AR: 0, BOWL: 0 };
  for (const { player } of team.signings) counts[squadRole(player)]++;
  const missing = (["WK", "AR", "BOWL"] as const).reduce((total, key) => total + Math.max(0, ROLE_COVER[key] - counts[key]), 0);
  const openSlots = pool.squad_target - team.signings.length;
  if (role === "BAT" && (counts.BAT >= 7 || counts.BAT >= ROLE_COVER.BAT && (missing > 0 || openSlots <= 3))) return 0;
  if (bidder === auction.user && role === "BOWL" && counts.BOWL >= 8 && missing > 0) return 0;
  const priority = Math.max(0, ROLE_COVER[role] - counts[role]);
  const options = needs(team.preset, team.signings);
  const totalDna = options.reduce((sum, row) => sum + Math.max(0, lot.dna[row.key]), 0);
  const fit = options.reduce((sum, row) => sum + (row.weight - 1) * Math.max(0, lot.dna[row.key]), 0) / Math.max(1, totalDna);
  const keeper = lot.is_keeper && !hasKeeper(team);
  const bowling = lot.bowling_overs_cap > 0 && bowlingOvers(team) < 20;
  const noise = 0.88 + seededUnit(auction.seed, auction.index, bidder) * 0.24;
  const bidRoom = team.purse - reserveFor(pool, team);
  const rolePremium = role !== "BAT" && priority > 0 ? 0.36 + 0.10 * priority + (role === "AR" ? 0.24 : 0) : 0;
  const valuation = lot.fair_cr * Math.max(0.55, 0.96 + 0.65 * fit + rolePremium + (keeper ? 0.24 : 0) + (bowling ? 0.12 : 0)) * noise;
  if (bidder !== auction.user) return Math.min(bidRoom, cents(valuation));

  // Spread the user's automated bids over the vacancies while allowing a bid at base price.
  const base = cents(lot.base_price_cr);
  const budgetPerPlayer = team.purse / openSlots;
  const valueLimit = Math.max(base, cents(valuation * (rolePremium ? 1.65 : 1.15)));
  return Math.min(bidRoom, Math.max(base, Math.floor(budgetPerPlayer * (rolePremium ? 3.2 : 1.35))), valueLimit);
}

export function nextAiBid(pool: AuctionPoolResponse, auction: Auction, lot: AuctionLot, autoDraft = false): Bid | undefined {
  const price = nextPrice(pool, lot, leader(auction));
  const start = Math.floor(seededUnit(auction.seed, auction.index, auction.bids.length + 20) * auction.teams.length);
  for (let offset = 0; offset < auction.teams.length; offset++) {
    const bidder = (start + offset) % auction.teams.length;
    if (bidder === auction.user && (!autoDraft || auction.passed)) continue;
    if (!bidBlock(pool, auction, lot, bidder, price) && price <= maxBid(pool, auction, lot, bidder)) {
      return { bidder, price };
    }
  }
}

export const withBid = (auction: Auction, bid: Bid): Auction => ({ ...auction, bids: [...auction.bids, bid] });

export function hammer(auction: Auction, lot: AuctionLot): Auction {
  if (auction.hammered) return auction;
  const bid = leader(auction);
  if (!bid) return { ...auction, hammered: true };
  const teams = auction.teams.map((team, index) => index !== bid.bidder ? team : {
    ...team, purse: team.purse - bid.price, overseas: team.overseas + Number(lot.is_overseas),
    signings: [...team.signings, { player: lot, price: bid.price }],
  });
  return { ...auction, teams, hammered: true };
}

export function settleLot(pool: AuctionPoolResponse, auction: Auction, lot: AuctionLot, autoDraft = false) {
  let current = auction;
  if (!current.hammered) {
    for (let bid = nextAiBid(pool, current, lot, autoDraft); bid; bid = nextAiBid(pool, current, lot, autoDraft)) {
      current = withBid(current, bid);
    }
  }
  return hammer(current, lot);
}

export function advance(auction: Auction): Auction {
  return { ...auction, index: auction.index + 1, bids: [], passed: false, hammered: false };
}

export function skipLots(pool: AuctionPoolResponse, auction: Auction, entireDraft: boolean) {
  const currentSet = pool.lots[auction.index]?.set_name;
  let current = auction;
  for (let lot = pool.lots[current.index]; lot && (entireDraft || lot.set_name === currentSet); lot = pool.lots[current.index]) {
    current = advance(settleLot(pool, current, lot, true));
  }
  return current;
}

export function fillBench(pool: AuctionPoolResponse, auction: Auction): Auction {
  const signed = new Set(auction.teams.flatMap(team => team.signings.map(row => row.player.player_id)));
  const available = [...pool.lots, ...pool.reserve_lots]
    .filter(lot => !signed.has(lot.player_id))
    .map(player => ({ player, price: cents(player.base_price_cr) }))
    .sort((a, b) => Number(a.player.set_name === "Reserve Players") - Number(b.player.set_name === "Reserve Players")
      || a.price - b.price || b.player.projected_3yr_war - a.player.projected_3yr_war);

  const teams = auction.teams.map(team => ({ ...team, signings: [...team.signings] }));
  // Fill one roster spot per club each round so one club cannot exhaust the replacement pool.
  for (let round = 0; round < pool.squad_target; round++) {
    let added = false;
    for (const team of teams) {
      if (team.signings.length >= pool.squad_target) continue;
      const ceiling = team.purse - reserveFor(pool, team);
      const counts = { WK: 0, BAT: 0, AR: 0, BOWL: 0 };
      for (const { player } of team.signings) counts[squadRole(player)]++;
      const eligible = ({ player, price }: Signing) => !signed.has(player.player_id) && price <= ceiling
        && (!player.is_overseas || team.overseas < pool.squad_overseas_limit);
      const chosen = available.find(row => {
        const role = squadRole(row.player);
        return role !== "BAT" && counts[role] < ROLE_COVER[role] && eligible(row);
      }) ?? available.find(row => (counts.BAT < 7 || squadRole(row.player) !== "BAT") && eligible(row))
        ?? available.find(eligible);
      if (!chosen) continue;
      team.purse -= chosen.price;
      team.overseas += Number(chosen.player.is_overseas);
      team.signings.push({ player: chosen.player, price: chosen.price, reserve: true });
      signed.add(chosen.player.player_id);
      added = true;
    }
    if (!added) break;
  }
  return { ...auction, teams };
}

export function projectXI(team: Franchise, overseasLimit: number, lens: ValuationLens): AuctionPlayer[] {
  const players = new Map(team.signings.map(({ player }) => [player.player_id, player]));
  const xi = team.preset.key_xi_ids.flatMap(id => players.get(id) ?? []);
  if (xi.length !== 11) return [];
  const buys = team.signings.filter(row => !row.retained).map(row => row.player)
    .sort((a, b) => warFor(b, lens) - warFor(a, lens));
  for (const buy of buys) {
    const replaceable = xi.map((player, index) => ({ index, value: warFor(player, lens) }))
      .filter(({ index, value }) => {
        if (warFor(buy, lens) <= value) return false;
        const lineup = xi.map((player, slot) => slot === index ? buy : player);
        return lineup.some(player => player.is_keeper)
          && lineup.filter(player => player.is_overseas).length <= overseasLimit
          && lineup.reduce((overs, player) => overs + player.bowling_overs_cap, 0) >= 20;
      }).sort((a, b) => a.value - b.value);
    if (replaceable.length) xi[replaceable[0].index] = buy;
  }
  return xi;
}

export function pickXI(signings: Signing[], overseasLimit: number, lens: ValuationLens, requireIplHistory = true): AuctionPlayer[] {
  const candidates = signings.map(({ player }) => player).filter(player => !requireIplHistory || hasIplHistory(player))
    .sort((a, b) => warFor(b, lens) - warFor(a, lens));
  const cumulativeWar = [0];
  for (const player of candidates) cumulativeWar.push(cumulativeWar.at(-1)! + warFor(player, lens));
  let best: AuctionPlayer[] = [];
  let bestWar = -Infinity;
  const picked: AuctionPlayer[] = [];
  function consider(index: number, overseas: number, keeper: boolean, overs: number, bowlingOptions: number, war: number) {
    if (overseas > overseasLimit) return;
    if (picked.length === 11) {
      if (keeper && overs >= 20 && bowlingOptions >= 5 && war > bestWar) {
        best = [...picked];
        bestWar = war;
      }
      return;
    }
    const remaining = 11 - picked.length;
    if (candidates.length - index < remaining || bowlingOptions + remaining < 5) return;
    // Even an unconstrained choice of the top remaining WAR cannot improve this XI.
    if (war + cumulativeWar[index + remaining] - cumulativeWar[index] < bestWar - 1e-9) return;
    const player = candidates[index];
    picked.push(player);
    consider(index + 1, overseas + Number(player.is_overseas), keeper || player.is_keeper, overs + player.bowling_overs_cap,
      bowlingOptions + Number(player.bowling_overs_cap > 0), war + warFor(player, lens));
    picked.pop();
    consider(index + 1, overseas, keeper, overs, bowlingOptions, war);
  }
  consider(0, 0, false, 0, 0, 0);
  return best.sort((a, b) => Number(a.lineup_role === "Bowler") - Number(b.lineup_role === "Bowler")
    || a.natural_batting_position - b.natural_batting_position || b.recent_batting_war - a.recent_batting_war);
}
