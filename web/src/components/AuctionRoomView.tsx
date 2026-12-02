import { useEffect, useMemo, useRef, useState } from "react";
import { Check, Gavel } from "lucide-react";
import { api } from "../lib/api";
import { fmtNum, isNum } from "../lib/format";
import { navigate } from "../lib/router";
import type { AuctionFranchisePreset, AuctionLot, AuctionPlayer, AuctionPoolResponse, PlayerDna6 } from "../types/api";
import { ShareCardButton } from "./ShareCardButton";
import { AgePhasePill, ArchetypeBadge, AsyncBlock, Card, Pill, SectionTitle, Segmented, SkeletonCard, cx, franchiseColor, inputCls } from "./ui";

export type ValuationLens = "3yr" | "1yr";
export const action = "cc-action min-h-8 rounded-md focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-turf";
export const phaseLabels = {
  pp_bat: "PP Bat", middle_bat: "Mid Bat", death_bat: "Death Bat",
  pp_bowl: "PP Bowl", middle_spin: "Mid Spin", death_bowl: "Death Bowl",
} satisfies Record<keyof PlayerDna6, string>;
const phaseKeys = Object.keys(phaseLabels) as (keyof PlayerDna6)[];
export const cr = (value?: number | null, digits = 1) => isNum(value) ? `₹${fmtNum(value, digits)} Cr` : "—";
const signedCr = (value: number) => `${value >= 0 ? "+" : "−"}${cr(Math.abs(value))}`;
const priceFor = (player: AuctionPlayer, lens: ValuationLens) => lens === "3yr" ? player.fair_cr : player.win_now_cr;
const warFor = (player: AuctionPlayer, lens: ValuationLens) => lens === "3yr" ? player.projected_3yr_war : player.recent_war;

export function handoffXI(team: string, xi_ids: string[], source: "roster" | "auction", label: string) {
  try {
    sessionStorage.setItem("creasecheck:custom_xi_handoff", JSON.stringify({ team, xi_ids, source, label, created_at: Date.now() }));
  } catch {
    return false;
  }
  navigate("simulator", [], { mode: "season", team, handoff: "custom-xi" });
  return true;
}

export function PhaseDna({ dna, target, night = false }: { dna: PlayerDna6; target?: PlayerDna6; night?: boolean }) {
  return (
    <dl className={cx("grid gap-x-5 gap-y-2", !night && "sm:grid-cols-2")}>
      {phaseKeys.map(key => (
        <div key={key} className="grid grid-cols-[4.6rem_minmax(0,1fr)_2rem] items-center gap-2 text-[11px]">
          <dt className={night ? "text-white/75" : "text-muted"}>{phaseLabels[key]}</dt>
          <dd className={cx("relative h-1.5 rounded-full", night ? "bg-white/15" : "bg-grid")}>
            <span className={cx("block h-full rounded-full", night ? "bg-mint" : "bg-turf")} style={{ width: `${Math.max(0, Math.min(100, dna[key]))}%` }} />
            {target && <span title={`Target ${Math.round(target[key])}/100`} className="absolute top-1/2 size-2 -translate-x-1/2 -translate-y-1/2 rotate-45 border border-white bg-ink" style={{ left: `${Math.max(0, Math.min(100, target[key]))}%` }} />}
          </dd>
          <dd className="num text-right" aria-label={`${Math.round(dna[key])} out of 100${target ? `, target ${Math.round(target[key])}` : ""}`}>{Math.round(dna[key])}</dd>
        </div>
      ))}
    </dl>
  );
}

type Signing = { player: AuctionPlayer; price: number; retained?: boolean };
type Franchise = { preset: AuctionFranchisePreset; purse: number; overseas: number; signings: Signing[] };
type Bid = { bidder: number; price: number };
type Auction = {
  seed: number;
  user: number;
  index: number;
  teams: Franchise[];
  bids: Bid[];
  passed: boolean;
  hammered: boolean;
};

const cents = (price: number) => Math.round(price * 100);
const crores = (price: number) => price / 100;
const leader = (auction: Auction) => auction.bids.at(-1);
const bowlingOvers = (team: Franchise) => team.signings.reduce((sum, row) => sum + row.player.bowling_overs_cap, 0);
const hasKeeper = (team: Franchise) => team.signings.some(row => row.player.is_keeper);

function startAuction(pool: AuctionPoolResponse, team: string, seed: number): Auction {
  return {
    seed, user: pool.franchises.findIndex(row => row.team === team), index: 0, bids: [], passed: false, hammered: false,
    teams: pool.franchises.map(preset => ({
      preset, purse: cents(preset.remaining_purse_cr), overseas: preset.overseas_count,
      signings: preset.retained_core.map(player => ({ player, retained: true, price: cents(player.retention_charge_cr) })),
    })),
  };
}

// Integer prices keep the ladder and reserve exact through every bid.
function nextPrice(pool: AuctionPoolResponse, lot: AuctionLot, current?: Bid) {
  if (!current) return cents(lot.base_price_cr);
  const step = pool.increment_ladder.find(row => row.up_to_cr == null || current.price <= cents(row.up_to_cr));
  return current.price + cents(step?.increment_cr ?? 0.25);
}

function bidBlock(pool: AuctionPoolResponse, auction: Auction, lot: AuctionLot, bidder: number, price: number) {
  const team = auction.teams[bidder];
  if (leader(auction)?.bidder === bidder) return "Your paddle holds the highest bid.";
  if (team.signings.length >= pool.squad_target) return "Your squad is full.";
  if (lot.is_overseas && team.overseas >= pool.overseas_limit) return "Your overseas slots are full.";
  if (price > team.purse) return "Your remaining purse cannot cover this bid.";
  return "";
}

function seededUnit(seed: number, lot: number, team: number) {
  let value = seed ^ Math.imul(lot + 1, 0x9e3779b9) ^ Math.imul(team + 1, 0x85ebca6b);
  value = Math.imul(value ^ (value >>> 16), 0x7feb352d);
  value = Math.imul(value ^ (value >>> 15), 0x846ca68b);
  return ((value ^ (value >>> 16)) >>> 0) / 0x100000000;
}

function needs(preset: AuctionFranchisePreset, signings: Signing[] = []) {
  return phaseKeys.map(key => {
    const cover = signings.filter(row => !row.retained && row.player.dna[key] > 55).length;
    return { key, weight: preset.gap_weights[key] / (1 + 0.28 * cover) };
  }).sort((left, right) => right.weight - left.weight);
}

function maxBid(pool: AuctionPoolResponse, auction: Auction, lot: AuctionLot, bidder: number) {
  const team = auction.teams[bidder];
  const options = needs(team.preset, team.signings);
  const totalDna = options.reduce((sum, row) => sum + Math.max(0, lot.dna[row.key]), 0);
  const fit = options.reduce((sum, row) => sum + (row.weight - 1) * Math.max(0, lot.dna[row.key]), 0) / Math.max(1, totalDna);
  const keeper = lot.is_keeper && !hasKeeper(team);
  const bowling = lot.bowling_overs_cap > 0 && bowlingOvers(team) < 20;
  const noise = 0.88 + seededUnit(auction.seed, auction.index, bidder) * 0.24;
  const slotsAfterSigning = pool.squad_target - team.signings.length - 1;
  const reserve = 50 * slotsAfterSigning;
  const valuation = lot.fair_cr * Math.max(0.55, 0.96 + 0.65 * fit + (keeper ? 0.24 : 0) + (bowling ? 0.12 : 0)) * noise;
  if (bidder !== auction.user) return Math.min(team.purse - reserve, cents(valuation));

  // The auto-draft protects future bowling slots and spreads its budget over a playable XI.
  const xiSlots = Math.max(0, 11 - team.signings.length);
  const oversNeeded = Math.max(0, 20 - bowlingOvers(team));
  if (!bowling && oversNeeded > 4 * slotsAfterSigning) return 0;
  if (!keeper && !hasKeeper(team) && slotsAfterSigning === 0) return 0;
  const budgetPerPlayer = team.purse / Math.max(1, xiSlots);
  const progress = auction.index / pool.lots.length;
  const behindPace = xiSlots > 0 && team.signings.length < 4 + progress * 8;
  const multiplier = keeper ? 2.1 : bowling || behindPace ? 1.68 : xiSlots > 0 ? 1.18 : 0.95;
  const valueLimit = Math.max(cents(lot.base_price_cr), cents(valuation * multiplier));
  return Math.min(team.purse - reserve, budgetPerPlayer * (behindPace || keeper || bowling ? 1.55 : 1.1), valueLimit);
}

function nextAiBid(pool: AuctionPoolResponse, auction: Auction, lot: AuctionLot, autoDraft = false): Bid | undefined {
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

const withBid = (auction: Auction, bid: Bid): Auction => ({ ...auction, bids: [...auction.bids, bid] });

function hammer(auction: Auction, lot: AuctionLot): Auction {
  if (auction.hammered) return auction;
  const bid = leader(auction);
  if (!bid) return { ...auction, hammered: true };
  const teams = auction.teams.map((team, index) => index !== bid.bidder ? team : {
    ...team, purse: team.purse - bid.price, overseas: team.overseas + Number(lot.is_overseas),
    signings: [...team.signings, { player: lot, price: bid.price }],
  });
  return { ...auction, teams, hammered: true };
}

function settleLot(pool: AuctionPoolResponse, auction: Auction, lot: AuctionLot, autoDraft = false) {
  let current = auction;
  if (!current.hammered) {
    for (let bid = nextAiBid(pool, current, lot, autoDraft); bid; bid = nextAiBid(pool, current, lot, autoDraft)) {
      current = withBid(current, bid);
    }
  }
  return hammer(current, lot);
}

function advance(auction: Auction): Auction {
  return { ...auction, index: auction.index + 1, bids: [], passed: false, hammered: false };
}

function skipLots(pool: AuctionPoolResponse, auction: Auction, entireDraft: boolean) {
  const currentSet = pool.lots[auction.index]?.set_name;
  let current = auction;
  for (let lot = pool.lots[current.index]; lot && (entireDraft || lot.set_name === currentSet); lot = pool.lots[current.index]) {
    current = advance(settleLot(pool, current, lot, true));
  }
  return current;
}

function pickXI(signings: Signing[], overseasLimit: number, lens: ValuationLens): AuctionPlayer[] {
  let best: Signing[] = [];
  let bestWar = -Infinity;
  const picked: Signing[] = [];
  function consider(index: number, overseas: number, keeper: boolean, overs: number, war: number) {
    if (overseas > overseasLimit) return;
    if (picked.length === 11) {
      if (keeper && overs >= 20 && war > bestWar) {
        best = [...picked];
        bestWar = war;
      }
      return;
    }
    if (signings.length - index < 11 - picked.length) return;
    const signing = signings[index];
    const player = signing.player;
    picked.push(signing);
    consider(index + 1, overseas + Number(player.is_overseas), keeper || player.is_keeper, overs + player.bowling_overs_cap, war + warFor(player, lens));
    picked.pop();
    consider(index + 1, overseas, keeper, overs, war);
  }
  consider(0, 0, false, 0, 0);
  const order = { Batter: 0, "All-Rounder": 1, Bowler: 2 };
  return best.map(row => row.player).sort((a, b) => order[a.primary_role] - order[b.primary_role] || b.dna.pp_bat - a.dna.pp_bat);
}

let poolRequest: Promise<AuctionPoolResponse> | undefined;
function loadPool() {
  poolRequest ??= api.moneyballAuctionPool().catch((error: unknown) => {
    poolRequest = undefined;
    throw error;
  });
  return poolRequest;
}

type RoomProps = { team: string; favoriteTeam: string; onTeam: (team: string) => void; lens: ValuationLens };

export default function AuctionRoomView(props: RoomProps) {
  const [state, setState] = useState<{ data: AuctionPoolResponse | null; error: unknown; loading: boolean }>({ data: null, error: null, loading: true });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let active = true;
    loadPool().then(
      data => { if (active) setState({ data, error: null, loading: false }); },
      error => { if (active) setState({ data: null, error, loading: false }); },
    );
    return () => { active = false; };
  }, [attempt]);
  return <AsyncBlock state={{ ...state, reload: () => {
    setState({ data: null, error: null, loading: true });
    setAttempt(value => value + 1);
  } }} skeleton={<SkeletonCard height="h-80" />}>
    {pool => <AuctionRoom pool={pool} {...props} />}
  </AsyncBlock>;
}

function AuctionRoom({ pool, team, favoriteTeam, onTeam, lens }: RoomProps & { pool: AuctionPoolResponse }) {
  const [auction, setAuction] = useState<Auction | null>(null);
  const [speed, setSpeed] = useState<"normal" | "fast">("normal");
  const [seed, setSeed] = useState("2026");
  const [scouting, setScouting] = useState(true);
  const sets = useMemo(() => [...new Set(pool.lots.map(row => row.set_name))], [pool]);
  const preset = [team, favoriteTeam, "Mumbai Indians"].map(name => pool.franchises.find(row => row.team === name)).find(Boolean) ?? pool.franchises[0];
  const lot = auction ? pool.lots[auction.index] : undefined;
  const current = auction ? leader(auction) : undefined;
  const next = lot ? nextPrice(pool, lot, current) : 0;
  const blocked = auction && lot
    ? auction.passed ? "You passed on this lot." : bidBlock(pool, auction, lot, auction.user, next)
    : "";
  const ai = useMemo(() => auction && lot && !auction.hammered ? nextAiBid(pool, auction, lot) : undefined, [auction, lot, pool]);

  useEffect(() => {
    if (!auction || !lot || auction.hammered) return;
    if (ai) {
      const timer = window.setTimeout(() => setAuction(active => active === auction ? withBid(active, ai) : active), speed === "fast" ? 270 : 850);
      return () => window.clearTimeout(timer);
    }
    if (blocked) {
      const timer = window.setTimeout(() => setAuction(active => active === auction ? hammer(active, lot) : active), speed === "fast" ? 420 : 1250);
      return () => window.clearTimeout(timer);
    }
  }, [auction, lot, ai, blocked, speed]);

  function bid() {
    setAuction(active => {
      if (!active || active.hammered || active.passed) return active;
      const player = pool.lots[active.index];
      if (!player) return active;
      const price = nextPrice(pool, player, leader(active));
      return bidBlock(pool, active, player, active.user, price) ? active : withBid(active, { bidder: active.user, price });
    });
  }

  function pass() {
    setAuction(active => active && !active.hammered ? { ...active, passed: true } : active);
  }

  function finishLot() {
    setAuction(active => {
      if (!active) return active;
      const player = pool.lots[active.index];
      if (!player) return active;
      return active.hammered ? advance(active) : settleLot(pool, active, player);
    });
  }

  useEffect(() => {
    if (!auction || !lot) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.repeat || event.altKey || event.ctrlKey || event.metaKey) return;
      const target = event.target instanceof HTMLElement ? event.target : null;
      if (target?.closest("input, select, textarea, [contenteditable], dialog")) return;
      if ([" ", "Enter"].includes(event.key) && target?.closest("button, a, summary")) return;
      if (event.key === " " || event.key.toLowerCase() === "b") {
        event.preventDefault();
        bid();
      } else if (event.key.toLowerCase() === "p") {
        event.preventDefault();
        pass();
      } else if (event.key === "Enter") {
        event.preventDefault();
        finishLot();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  if (!preset || !pool.lots.length) return <Card><p>No auction lots are available.</p></Card>;
  if (!auction) {
    const seedNumber = Number(seed);
    const validSeed = seed.trim() !== "" && Number.isInteger(seedNumber) && seedNumber >= 0 && seedNumber <= 0xffffffff;
    return (
      <div className="space-y-4">
        <header className="surface-night rounded-xl px-5 py-6 sm:px-7 sm:py-8">
          <div className="eyebrow mb-2">{pool.lots.length} Curated Lots · {sets.length} Sets · {pool.franchises.length - 1} AI Franchises</div>
          <h2 className="editorial-heading text-3xl sm:text-4xl">IPL Mega Auction Simulator</h2>
          <p className="mt-2 text-sm text-white/75">Choose a franchise and build a {pool.squad_target}-player squad with a {cr(pool.purse_cr, 0)} purse.</p>
        </header>
        <Card>
          <SectionTitle title="Choose your franchise" />
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5">
            {pool.franchises.map(franchise => (
              <button type="button" key={franchise.team} aria-pressed={preset.team === franchise.team} aria-label={franchise.team} onClick={() => onTeam(franchise.team)}
                className={cx("min-w-0 rounded-lg border border-l-4 p-3 text-left transition hover:border-turf", preset.team === franchise.team ? "border-turf bg-turf-soft/45" : "border-hair bg-paper")}
                style={{ borderLeftColor: franchiseColor(franchise.team) }}>
                <span className="flex items-center justify-between gap-1 text-sm font-bold text-ink">{franchise.short_name}{preset.team === franchise.team && <Check className="shrink-0 text-turf" size={15} />}</span>
                <span className="num mt-1 block text-xs font-semibold text-turf-strong">{cr(franchise.remaining_purse_cr)} left</span>
                <span className="num mt-1 block text-[11px] text-muted">{franchise.overseas_count}/{pool.overseas_limit} overseas</span>
              </button>
            ))}
          </div>
          <div className="mt-4 grid gap-4 border-t border-hair pt-4 lg:grid-cols-2">
            <div>
              <h3 className="text-sm font-bold text-ink">{preset.team} retained core</h3>
              <ul className="mt-2 grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
                {preset.retained_core.map(player => <li key={player.player_id} className="flex items-baseline justify-between gap-2"><span>{player.display_name}</span><span className="num shrink-0 text-xs text-muted">{cr(player.retention_charge_cr)}</span></li>)}
              </ul>
              <p className="mt-3 text-xs text-muted">
                Retention charge <strong className="num text-ink">{cr(pool.purse_cr - preset.remaining_purse_cr)}</strong> · Needs {needs(preset).slice(0, 3).map(row => phaseLabels[row.key]).join(" / ")}
              </p>
            </div>
            <div className="flex flex-wrap items-end gap-x-3 gap-y-2 lg:justify-end">
              <label className="min-w-24 max-w-32 flex-1 text-xs font-semibold text-muted">Auction seed
                <input className={cx(inputCls, "num mt-1")} type="number" min={0} max={0xffffffff} step={1} value={seed} onChange={event => setSeed(event.target.value)} />
              </label>
              <button type="button" className={action} onClick={() => setSeed(String(crypto.getRandomValues(new Uint32Array(1))[0]))}>New Auction Seed</button>
              <Segmented size="sm" value={speed} onChange={setSpeed} options={[{ value: "normal", label: "Normal" }, { value: "fast", label: "Fast" }]} />
              <button type="button" className={cx(action, "primary")} disabled={!validSeed} onClick={() => setAuction(startAuction(pool, preset.team, seedNumber))}><Gavel size={15} /> Start Auction</button>
            </div>
          </div>
        </Card>
      </div>
    );
  }

  if (!lot) return <AuctionReport key={auction.seed} auction={auction} pool={pool} lens={lens} onAgain={() => setAuction(null)} />;
  const user = auction.teams[auction.user];
  return (
    <div className="space-y-3">
      <Card className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
        <div>
          <p className="eyebrow">Set {sets.indexOf(lot.set_name) + 1}/{sets.length} · {lot.set_name}</p>
          <h2 className="mt-1 text-lg font-bold">Lot <span className="num">{auction.index + 1} of {pool.lots.length}</span></h2>
        </div>
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-sm">
          <span><strong>{user.preset.short_name}</strong> purse <strong className="num">{cr(crores(user.purse), 2)}</strong></span>
          <span>Squad <strong className="num">{user.signings.length}/{pool.squad_target}</strong></span>
          <span>OS <strong className="num">{user.overseas}/{pool.overseas_limit}</strong></span>
        </div>
        <div className="flex flex-wrap gap-2">
          <button type="button" className={action} title="Auto-bid for your franchise until the next set" onClick={() => setAuction(active => active && skipLots(pool, active, false))}>Fast-Forward Set</button>
          <button type="button" className={action} title="Auto-bid for your franchise through the remaining lots" onClick={() => setAuction(active => active && skipLots(pool, active, true))}>Auto-Complete Draft</button>
        </div>
      </Card>
      <div className="grid min-w-0 items-start gap-3 lg:grid-cols-[minmax(0,1fr)_minmax(280px,0.5fr)]">
        <Spotlight auction={auction} lot={lot} lens={lens} scouting={scouting} onScouting={setScouting}
          next={next} blocked={blocked} finalLot={auction.index + 1 === pool.lots.length} onBid={bid} onPass={pass} onFinish={finishLot} />
        <aside className="min-w-0 space-y-3">
          <SquadCard team={user} pool={pool} />
          <Card>
            <details>
              <summary className="cursor-pointer text-sm font-bold text-ink">Rival purses &amp; needs</summary>
              <ul className="mt-2 divide-y divide-hair">
                {auction.teams.filter((_, index) => index !== auction.user).map(row => (
                  <li key={row.preset.team} className="py-2 text-xs">
                    <div className="flex flex-wrap justify-between gap-x-2 gap-y-0.5">
                      <strong style={{ borderLeft: `3px solid ${franchiseColor(row.preset.team)}` }} className="pl-1.5">{row.preset.short_name}</strong>
                      <span className="num">{cr(crores(row.purse), 2)} · {row.signings.length}/{pool.squad_target} · {row.overseas}/{pool.overseas_limit} OS</span>
                    </div>
                    <div className="mt-0.5 text-muted">Needs {needs(row.preset, row.signings).slice(0, 2).map(need => phaseLabels[need.key]).join(" / ")}</div>
                  </li>
                ))}
              </ul>
            </details>
          </Card>
        </aside>
      </div>
    </div>
  );
}

function Spotlight({ auction, lot, lens, scouting, onScouting, next, blocked, finalLot, onBid, onPass, onFinish }: {
  auction: Auction; lot: AuctionLot; lens: ValuationLens; scouting: boolean; onScouting: (value: boolean) => void;
  next: number; blocked: string; finalLot: boolean; onBid: () => void; onPass: () => void; onFinish: () => void;
}) {
  const current = leader(auction);
  const fair = priceFor(lot, lens);
  const paid = current ? crores(current.price) : null;
  const surplus = paid == null ? null : fair - paid;
  const verdict = paid == null ? "Opening price" : paid < fair * 0.9 ? "Bargain" : paid > fair * 1.1 ? "Overpay" : "Fair";
  const standing = current ? auction.teams[current.bidder].preset : null;
  const stage = useRef<HTMLElement>(null);
  useEffect(() => {
    stage.current?.focus({ preventScroll: true });
  }, [lot.player_id]);
  return (
    <section ref={stage} tabIndex={-1} className="surface-night min-w-0 rounded-xl p-4 outline-none sm:p-6" aria-label="Auction spotlight">
      <div className="grid gap-4 border-b border-white/15 pb-4 sm:grid-cols-[minmax(0,1fr)_minmax(0,0.92fr)]">
        <div>
          <p className="eyebrow">{lot.country} · {lot.primary_role}</p>
          <h3 className="editorial-heading mt-1 break-words text-3xl sm:text-4xl">{lot.display_name}</h3>
          <div className="mt-3 flex flex-wrap gap-1.5">
            <ArchetypeBadge label={lot.archetype} /><AgePhasePill phase={lot.age_phase} />
            {lot.is_overseas && <Pill tone="amber">OS</Pill>}
            {lot.is_keeper && <Pill tone="turf">WK</Pill>}
            {lot.bowling_overs_cap > 0 && <Pill>{lot.bowling_overs_cap} overs</Pill>}
          </div>
          <p className="mt-2 text-xs text-white/75">Base price <strong className="num text-white">{cr(lot.base_price_cr, 2)}</strong></p>
        </div>
        <div className="min-w-0 self-center"><PhaseDna dna={lot.dna} night /></div>
      </div>
      <div className="grid gap-4 py-4 sm:grid-cols-[minmax(0,1fr)_minmax(0,0.85fr)]">
        <div aria-live="polite" aria-atomic="true">
          <p className="eyebrow">{auction.hammered ? current ? "SOLD!" : "UNSOLD" : current ? "Current bid" : "Opening bid"}</p>
          <div className="num mt-1 text-[clamp(1.75rem,6.5vw,3.15rem)] font-bold leading-none">{auction.hammered && paid == null ? "—" : cr(paid ?? lot.base_price_cr, 2)}</div>
          <div className="mt-2 flex flex-wrap items-center gap-2 text-sm text-white/75">
            {standing ? <span className="rounded border border-white/25 bg-white/10 px-2 py-1 text-xs font-bold text-white" style={{ borderLeft: `4px solid ${franchiseColor(standing.team)}` }}>{standing.short_name} {auction.hammered ? "wins" : "leads"}</span> : auction.hammered ? "No opening bid" : "Awaiting the first paddle"}
            {auction.hammered && surplus != null && <span className={cx("num text-xs font-bold", surplus >= 0 ? "text-mint" : "text-[#ffc0a8]")}>{signedCr(surplus)} {Math.abs(surplus) < 0.05 ? "Fair" : surplus > 0 ? "Bargain" : "Overpay"}</span>}
          </div>
        </div>
        <div className="rounded-lg border border-white/15 bg-white/5 p-3">
          <p className="text-[11px] font-bold uppercase tracking-wider text-white/75">Paddles</p>
          <ol className="mt-1 grid gap-1 text-xs">
            {auction.bids.slice(-3).reverse().map((entry, index) => <li className={cx("flex justify-between gap-2", index === 0 ? "font-bold text-mint" : "text-white/80")} key={entry.price}>
              <span>{auction.teams[entry.bidder].preset.short_name} {entry.bidder === auction.user ? "(you)" : index === 0 ? "bids" : "bid"}</span>
              <span className="num">{cr(crores(entry.price), 2)}</span>
            </li>)}
            {auction.bids.length === 0 && <li className="text-white/75">Paddles are down.</li>}
          </ol>
        </div>
      </div>
      <div className="rounded-lg border border-white/15 p-3">
        <label className="inline-flex items-center gap-2 text-xs font-semibold text-white/85">
          <input type="checkbox" className="accent-mint" checked={scouting} onChange={event => onScouting(event.target.checked)} /> Show Scouting Fair Value
        </label>
        {(scouting || auction.hammered) && <>
          <div className="mt-2 flex flex-wrap justify-between gap-1 text-xs">
            <span>{lens === "3yr" ? "3-year" : "Win-now"} fair value <strong className="num">{cr(fair)}</strong> · <span className="num">{fmtNum(warFor(lot, lens), 2)} WAR</span></span>
            <strong className={verdict === "Overpay" ? "text-[#ffc0a8]" : "text-mint"}>{verdict}</strong>
          </div>
          <div className="relative mt-2 h-1.5 rounded-full bg-white/15" aria-hidden="true">
            <div className={cx("h-full rounded-full", verdict === "Overpay" ? "bg-[#ffc0a8]" : "bg-mint")} style={{ width: `${Math.min(100, (paid ?? lot.base_price_cr) / Math.max(0.1, fair * 1.5) * 100)}%` }} />
            <span className="absolute left-2/3 top-[-2px] h-2.5 w-px bg-white" />
          </div>
        </>}
      </div>
      <div className="mt-4 flex flex-wrap items-center gap-2">
        {!auction.hammered && <>
          <button type="button" className="min-h-10 rounded-lg bg-mint px-4 text-sm font-bold text-night enabled:hover:bg-white disabled:opacity-45" disabled={Boolean(blocked)} onClick={onBid} aria-keyshortcuts="Space B">Bid <span className="num">{cr(crores(next), 2)}</span></button>
          <button type="button" className="min-h-10 rounded-lg border border-white/30 px-3 text-sm font-semibold enabled:hover:bg-white/10 disabled:opacity-45" disabled={auction.passed} onClick={onPass} aria-keyshortcuts="P">Pass Lot</button>
        </>}
        <button type="button" onClick={onFinish} aria-keyshortcuts="Enter"
          className={cx("min-h-10 rounded-lg px-3 text-sm font-semibold", auction.hammered ? "bg-mint text-night hover:bg-white" : "border border-white/30 hover:bg-white/10")}>
          {auction.hammered ? finalLot ? "View Draft Report" : "Next Lot" : "Skip to Hammer"}
        </button>
      </div>
      {!auction.hammered && <p className="mt-2 min-h-4 text-xs text-white/75">{blocked || "Space / B to bid · P to pass · Enter for hammer"}</p>}
    </section>
  );
}

function SquadCard({ team, pool }: { team: Franchise; pool: AuctionPoolResponse }) {
  const roles = [{ key: "Batter", label: "BAT" }, { key: "All-Rounder", label: "AR" }, { key: "Bowler", label: "BOWL" }];
  return (
    <Card>
      <SectionTitle title={`${team.preset.short_name} squad`} right={<Pill>{team.signings.length}/{pool.squad_target}</Pill>} />
      <div className="mb-2 flex flex-wrap gap-1.5">
        {roles.map(row => <Pill key={row.key}>{team.signings.filter(signing => signing.player.primary_role === row.key).length} {row.label}</Pill>)}
        <Pill tone={hasKeeper(team) ? "turf" : "amber"}>{hasKeeper(team) ? "WK ✓" : "WK needed"}</Pill>
        <Pill tone="turf">{team.overseas}/{pool.overseas_limit} OS</Pill>
      </div>
      <ul className="max-h-[22rem] divide-y divide-hair overflow-y-auto pr-3">
        {team.signings.map(({ player, price, retained }) => <li key={player.player_id} className="flex justify-between gap-3 py-2 text-xs">
          <div className="min-w-0"><strong className="block break-words">{player.display_name}</strong><span className="text-muted">{retained ? "Retained" : player.primary_role}{player.is_keeper ? " · WK" : ""}{player.is_overseas ? " · OS" : ""}</span></div>
          <span className="num shrink-0">{cr(crores(price), 2)}</span>
        </li>)}
      </ul>
    </Card>
  );
}

function AuctionReport({ auction, pool, lens, onAgain }: { auction: Auction; pool: AuctionPoolResponse; lens: ValuationLens; onAgain: () => void }) {
  const [handoffError, setHandoffError] = useState(false);
  const team = auction.teams[auction.user];
  const xi = useMemo(() => pickXI(team.signings, pool.overseas_limit, lens), [team.signings, pool.overseas_limit, lens]);
  const war = team.signings.reduce((total, row) => total + warFor(row.player, lens), 0);
  const spend = crores(cents(pool.purse_cr) - team.purse);
  const fair = team.signings.reduce((total, row) => total + priceFor(row.player, lens), 0);
  const surplus = fair - spend;
  const signed = team.signings.filter(row => !row.retained).map(row => ({ ...row, surplus: priceFor(row.player, lens) - crores(row.price) })).sort((a, b) => b.surplus - a.surplus);
  const steal = signed[0];
  const overpay = signed.at(-1);
  const grade = xi.length < 11 ? "D" : surplus >= spend * 0.2 ? "A+" : surplus >= 0 ? "A" : surplus >= -spend * 0.15 ? "B" : "C";
  const xiIds = xi.map(player => player.player_id);
  const xiSpend = crores(team.signings.reduce((total, row) => total + (xiIds.includes(row.player.player_id) ? row.price : 0), 0));
  const warLabel = lens === "3yr" ? "Projected 3-year WAR" : "Win-now WAR";
  return (
    <div className="space-y-4">
      <Card>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div><p className="eyebrow">Auction report · Seed {auction.seed}</p><h2 className="editorial-heading mt-1 text-3xl">{team.preset.team}</h2></div>
          <div className="rounded-xl border border-turf/25 bg-turf-soft px-4 py-2 text-center"><span className="block text-[11px] font-semibold text-turf-strong">Draft grade</span><strong className="num text-2xl text-turf-strong">{grade}</strong></div>
        </div>
        <div className="mt-4 grid gap-2 sm:grid-cols-3">
          {[[warLabel, fmtNum(war, 2)], ["Total spend", cr(spend, 2)], ["Net surplus", signedCr(surplus)]].map(([label, value]) => <div key={label} className="rounded-lg border border-hair bg-chalk p-3"><p className="text-xs font-semibold text-muted">{label}</p><strong className="num text-lg">{value}</strong></div>)}
        </div>
        <div className="mt-3 grid gap-2 text-sm sm:grid-cols-2">
          <p><strong>Best value steal</strong><br />{steal && steal.surplus > 0 ? <>{steal.player.display_name} <span className="num text-turf-strong">{signedCr(steal.surplus)}</span></> : <span className="text-muted">No signings below fair value</span>}</p>
          <p><strong>Biggest overpay</strong><br />{overpay && overpay.surplus < 0 ? <>{overpay.player.display_name} <span className="num text-crimson">{signedCr(overpay.surplus)}</span></> : <span className="text-muted">No signings above fair value</span>}</p>
        </div>
      </Card>
      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(280px,0.5fr)]">
        <Card>
          <SectionTitle title="Best drafted XI" subtitle={xi.length === 11 ? `${cr(xiSpend, 2)} paid · wicketkeeper, 20 bowling overs and overseas limit checked` : "No legal XI is available. A full XI needs a wicketkeeper, 20 bowling overs and no more than four overseas players."} />
          {xi.length === 11 && <ol className="mb-4 grid gap-x-4 gap-y-1 sm:grid-cols-2">
            {xi.map((player, index) => <li key={player.player_id} className="flex flex-wrap items-baseline gap-1.5 border-b border-hair py-1.5 text-sm"><span className="num w-5 text-xs text-muted">{index + 1}</span><strong>{player.display_name}</strong>{player.is_keeper && <Pill tone="turf">WK</Pill>}{player.is_overseas && <Pill tone="amber">OS</Pill>}</li>)}
          </ol>}
          <div className="flex flex-wrap gap-2">
            <button type="button" className={cx(action, "primary")} disabled={xi.length !== 11} onClick={() => setHandoffError(!handoffXI(team.preset.team, xiIds, "auction", `Drafted ${team.preset.short_name} XI (${cr(xiSpend)})`))}>Simulate Drafted XI in 74-Match Season</button>
            <ShareCardButton title={`${team.preset.team} auction draft`} eyebrow="IPL Auction Room" verdict={`Draft grade ${grade}`} heroStat={fmtNum(war, 2)} heroLabel={warLabel} subStats={[{ label: "Total spend", value: cr(spend, 2) }, { label: "Net surplus", value: signedCr(surplus) }]} footer={`Auction seed ${auction.seed}`} />
            <button type="button" className={action} onClick={onAgain}>Play Again</button>
          </div>
          {handoffError && <p role="alert" className="mt-2 text-xs text-crimson">Session storage is unavailable. Enable it to send your XI to the simulator.</p>}
        </Card>
        <SquadCard team={team} pool={pool} />
      </div>
    </div>
  );
}
