import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Check, Gavel, Pause } from "lucide-react";
import { api } from "../lib/api";
import { fmtNum, isNum } from "../lib/format";
import { navigate } from "../lib/router";
import type { AuctionLot, AuctionPoolResponse, PlayerDna6 } from "../types/api";
import { hasIplHistory, type HistoricalPlayer } from "../lib/roster";
import {
  advance, auctionPoolVersion, bidBlock, crores, DRAFTED_ROSTER_KEY, fillBench, hammer, leader, needs, nextAiBid, nextPrice, phaseKeys, phaseLabels,
  pickXI, priceFor, restoreAuction, saveAuction, settleLot, skipLots, startAuction, warFor, withBid, type Auction, type ValuationLens,
} from "../lib/auction";
import { tradedFrom } from "../lib/auction";
import { FranchiseSquadBoard } from "./FranchiseSquadBoard";
import { ShareCardButton } from "./ShareCardButton";
import { AgePhasePill, ArchetypeBadge, AsyncBlock, Card, Pill, SectionTitle, SkeletonCard, cx, franchiseColor, inputCls } from "./ui";

export { phaseLabels, type ValuationLens } from "../lib/auction";
export const action = "cc-action min-h-8 rounded-md focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-turf";
export const cr = (value?: number | null, digits = 1) => isNum(value) ? `₹${fmtNum(value, digits)} Cr` : "—";
const signedCr = (value: number, digits = 1) => `${value >= 0 ? "+" : "−"}${cr(Math.abs(value), digits)}`;
export function handoffXI(team: string, players: HistoricalPlayer[], source: "roster" | "auction", label: string, mode: "season" | "match" = "season") {
  const xi_ids = players.map(player => player.player_id);
  if (players.length !== 11 || new Set(xi_ids).size !== 11 || !players.every(hasIplHistory)) return false;
  try {
    sessionStorage.setItem("creasecheck:custom_xi_handoff", JSON.stringify({ team, xi_ids, source, label, created_at: Date.now() }));
  } catch {
    return false;
  }
  navigate("simulator", [], { mode: mode === "season" ? mode : undefined, team, handoff: "custom-xi" });
  return true;
}

export function PhaseDna({ dna, target, night = false, hideEmptySpin = false }: { dna: PlayerDna6; target?: PlayerDna6; night?: boolean; hideEmptySpin?: boolean }) {
  return (
    <dl className={cx("grid gap-x-5 gap-y-2", !night && "sm:grid-cols-2")}>
      {phaseKeys.filter(key => !(hideEmptySpin && key === "middle_spin" && !dna.middle_spin)).map(key => (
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

const AUCTION_SPEEDS = [{ value: "normal", label: "Normal" }, { value: "fast", label: "Fast" }, { value: "pause", label: "Pause" }] as const;
type AuctionSpeed = (typeof AUCTION_SPEEDS)[number]["value"];
const speedOptions = [...AUCTION_SPEEDS];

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
  const version = useMemo(() => auctionPoolVersion(pool), [pool]);
  const [savedAuction, setAuction] = useState(() => restoreAuction(pool, version));
  const savedTeam = savedAuction?.teams[savedAuction.user].preset.team;
  const auction = !team || team === savedTeam ? savedAuction : null;
  const [inspected, setInspected] = useState<string | null>(null);
  const board = useRef<HTMLDivElement>(null);
  const [speed, setSpeed] = useState<AuctionSpeed>("normal");
  const clockRef = useRef<{ auction: Auction; elapsed: number } | null>(null);
  const [clock, setClock] = useState<{ auction: Auction; progress: number } | null>(null);
  const [seed, setSeed] = useState(String(pool.squad_season));
  const [scouting, setScouting] = useState(true);
  const sets = useMemo(() => [...new Set(pool.lots.map(row => row.set_name))], [pool]);
  const preset = [team, favoriteTeam, "Mumbai Indians"].map(name => pool.franchises.find(row => row.team === name)).find(Boolean) ?? pool.franchises[0];
  const lot = auction ? pool.lots[auction.index] : undefined;
  const current = auction ? leader(auction) : undefined;
  const next = lot ? nextPrice(pool, lot, current) : 0;
  const blocked = auction && lot
    ? speed === "pause" ? "Paused. Select Normal or Fast to bid." : auction.passed ? "You passed on this lot." : bidBlock(pool, auction, lot, auction.user, next)
    : "";
  const ai = useMemo(() => auction && lot && !auction.hammered ? nextAiBid(pool, auction, lot) : undefined, [auction, lot, pool]);

  const finished = useMemo(() => auction && !lot ? fillBench(pool, auction) : null, [auction, lot, pool]);
  useEffect(() => saveAuction(version, finished ?? savedAuction), [version, finished, savedAuction]);

  useEffect(() => {
    if (!auction || !lot || auction.hammered || speed === "pause") return;
    const timing = clockRef.current?.auction === auction ? clockRef.current : { auction, elapsed: 0 };
    clockRef.current = timing;
    const duration = ai ? (speed === "fast" ? 250 : 780) : (speed === "fast" ? 1550 : 4500);
    const started = performance.now();
    const initial = timing.elapsed;
    const elapsed = () => Math.min(1, initial + (performance.now() - started) / duration);
    const deliver = () => {
      setAuction(active => active === auction ? ai ? withBid(active, ai) : hammer(active, lot) : active);
    };
    const deadline = window.setTimeout(deliver, (1 - initial) * duration);
    const ticker = ai ? null : window.setInterval(() => setClock({ auction, progress: elapsed() }), 50);
    return () => {
      timing.elapsed = elapsed();
      window.clearTimeout(deadline);
      if (ticker !== null) window.clearInterval(ticker);
    };
  }, [auction, lot, ai, speed]);

  function bid() {
    if (speed === "pause") return;
    setAuction(active => {
      if (!active || active.hammered || active.passed) return active;
      const player = pool.lots[active.index];
      if (!player) return active;
      const price = nextPrice(pool, player, leader(active));
      return bidBlock(pool, active, player, active.user, price) ? active : withBid(active, { bidder: active.user, price });
    });
  }

  function pass() {
    if (speed === "pause") return;
    setAuction(active => active && !active.hammered ? { ...active, passed: true } : active);
  }

  function finishLot() {
    if (speed === "pause" && !auction?.hammered) return;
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

  if (!preset || (!pool.lots.length && !pool.reserve_lots.length)) return <Card><p>No auction lots are available.</p></Card>;
  if (!auction) {
    const seedNumber = Number(seed);
    const validSeed = seed.trim() !== "" && Number.isInteger(seedNumber) && seedNumber >= 0 && seedNumber <= 0xffffffff;
    const retentionCharge = preset.retained_core.reduce((total, player) => total + player.retention_charge_cr, 0);
    const capAdjustment = Math.round((pool.purse_cr - retentionCharge - preset.remaining_purse_cr) * 100) / 100;
    return (
      <div className="space-y-4">
        <header className="surface-night rounded-xl px-5 py-6 sm:px-7 sm:py-8">
          <div className="eyebrow mb-2">{pool.lots.length} Curated Lots · {sets.length} Sets · {pool.franchises.length - 1} AI Franchises</div>
          <h2 className="editorial-heading text-3xl sm:text-4xl">{pool.roster_context}</h2>
          <p className="mt-2 text-sm text-white/75">{pool.squad_target}-player squad · max {pool.squad_overseas_limit} OS · Best XI ≤ {pool.overseas_limit} OS</p>
        </header>
        <Card>
          <SectionTitle title="Choose your franchise" />
          {savedTeam && <button type="button" className={cx(action, "mb-3")} onClick={() => onTeam(savedTeam)}>Resume your {savedTeam} draft</button>}
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5">
            {pool.franchises.map(franchise => (
              <button type="button" key={franchise.team} aria-pressed={preset.team === franchise.team} onClick={() => onTeam(franchise.team)}
                className={cx("min-w-0 rounded-lg border border-l-4 p-3 text-left transition hover:border-turf", preset.team === franchise.team ? "border-turf bg-turf-soft/45" : "border-hair bg-paper")}
                style={{ borderLeftColor: franchiseColor(franchise.team) }}>
                <span className="flex items-center justify-between gap-1 text-sm font-bold text-ink"><span aria-hidden="true">{franchise.short_name}</span><span className="sr-only">{franchise.team}</span>{preset.team === franchise.team && <Check aria-hidden="true" className="shrink-0 text-turf" size={15} />}</span>
                <span className="num mt-1 block text-xs font-semibold text-turf-strong">{cr(franchise.purse_remaining_cr, 2)} left</span>
                <span className="num mt-1 block text-[11px] text-muted">{franchise.retained_count} retained · {franchise.slots_remaining} open</span>
                <span className="num block text-[11px] text-muted">{franchise.overseas_slots_remaining} overseas {franchise.overseas_slots_remaining === 1 ? "slot" : "slots"} open</span>
              </button>
            ))}
          </div>
          <div className="mt-4 grid gap-4 border-t border-hair pt-4 lg:grid-cols-2">
            <div>
              <h3 className="text-sm font-bold text-ink">{preset.team} retained core</h3>
              <ul className="mt-2 grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
                {preset.retained_core.map(player => {
                  const source = tradedFrom(preset, player.display_name);
                  return <li key={player.player_id} className="flex items-baseline justify-between gap-2">
                    <span>{player.display_name}{source && <small className="block text-muted">Traded in from {source}</small>}</span>
                    <span className="num shrink-0 text-xs text-muted">{cr(player.retention_charge_cr)}</span>
                  </li>;
                })}
              </ul>
              <p className="mt-3 text-xs text-muted">
                Retention charge <strong className="num text-ink">{cr(retentionCharge, 2)}</strong>
                {capAdjustment > 0.01 && <> · Cap adj. <strong className="num text-ink">{cr(capAdjustment, 2)}</strong></>}
                {" · "}Purse remaining <strong className="num text-ink">{cr(preset.remaining_purse_cr, 2)}</strong>
              </p>
              <p className="mt-1 text-xs text-muted">Needs {needs(preset).slice(0, 3).map(row => phaseLabels[row.key]).join(" / ")}</p>
            </div>
            <div className="flex flex-wrap items-end gap-x-3 gap-y-2 lg:justify-end">
              <label className="min-w-24 max-w-32 flex-1 text-xs font-semibold text-muted">Auction seed
                <input className={cx(inputCls, "num mt-1")} type="number" min={0} max={0xffffffff} step={1} value={seed} onChange={event => setSeed(event.target.value)} />
              </label>
              <button type="button" className={action} onClick={() => setSeed(String(crypto.getRandomValues(new Uint32Array(1))[0]))}>New Auction Seed</button>
              <div role="group" aria-label="Auction speed" className="flex flex-wrap gap-1">
                {speedOptions.map(option => <button key={option.value} type="button" className={cx(action, speed === option.value && "primary")}
                  aria-pressed={speed === option.value} onClick={() => setSpeed(option.value)}>{option.label}</button>)}
              </div>
              <button type="button" className={cx(action, "primary")} disabled={!validSeed} onClick={() => {
                if (team !== preset.team) onTeam(preset.team);
                setInspected(null);
                setAuction(startAuction(pool, preset.team, seedNumber));
              }}><Gavel size={15} /> Start Auction</button>
            </div>
          </div>
        </Card>
      </div>
    );
  }

  if (finished) return <AuctionReport key={finished.seed} auction={finished} pool={pool} lens={lens} onAgain={() => setAuction(null)} />;
  if (!lot) return null;
  const user = auction.teams[auction.user];
  const franchise = auction.teams.find(row => row.preset.team === inspected) ?? user;
  return (
    <div className={cx("space-y-3", !auction.hammered && "pb-24 sm:pb-0")}>
      <Card className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
        <div>
          <p className="eyebrow">Set {sets.indexOf(lot.set_name) + 1}/{sets.length} · {lot.set_name}</p>
          <h2 className="mt-1 text-lg font-bold">Lot <span className="num">{auction.index + 1} of {pool.lots.length}</span></h2>
        </div>
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-sm">
          <span><strong>{user.preset.short_name}</strong> purse <strong className="num">{cr(crores(user.purse), 2)}</strong></span>
          <span>Squad <strong className="num">{user.signings.length}/{pool.squad_target}</strong></span>
          <span>OS <strong className="num">{user.overseas}/{pool.squad_overseas_limit}</strong></span>
        </div>
        <div className="flex flex-wrap gap-2">
          <div role="group" aria-label="Auction speed" className="flex flex-wrap gap-1">
                {speedOptions.map(option => <button key={option.value} type="button" className={cx(action, speed === option.value && "primary")}
                  aria-pressed={speed === option.value} onClick={() => setSpeed(option.value)}>{option.label}</button>)}
              </div>
          <button type="button" className={action} disabled={speed === "pause"} title="Auto-bid for your franchise until the next set" onClick={() => setAuction(active => active && skipLots(pool, active, false))}>Auto-bid Set</button>
          <button type="button" className={action} disabled={speed === "pause"} title="Auto-bid for your franchise through the remaining lots" onClick={() => setAuction(active => active && skipLots(pool, active, true))}>Auto-Complete Draft</button>
          <button type="button" className={action} onClick={() => { saveAuction(version, null); setAuction(null); }}>Reset Auction</button>
        </div>
        <p className="basis-full text-xs text-muted">Auto-bidding lets the AI bid for your franchise too.</p>
      </Card>
      <div className="grid min-w-0 items-start gap-3 lg:grid-cols-[minmax(0,1.1fr)_minmax(0,0.9fr)]">
        <Spotlight auction={auction} lot={lot} lens={lens} scouting={scouting} onScouting={setScouting}
          next={next} blocked={blocked} progress={clock?.auction === auction ? clock.progress : 0} paused={speed === "pause"} bidding={Boolean(ai)} finalLot={auction.index + 1 === pool.lots.length} onBid={bid} onPass={pass} onFinish={finishLot} />
        <aside className="min-w-0 space-y-3">
          <div ref={board} className="min-w-0 scroll-mt-20">
            <FranchiseSquadBoard team={franchise} teams={auction.teams} user={user.preset.team} pool={pool} lens={lens} onInspect={setInspected} />
          </div>
          <Card>
            <details>
              <summary className="cursor-pointer text-sm font-bold text-ink">Rival purses &amp; needs</summary>
              <ul className="mt-2 divide-y divide-hair">
                {auction.teams.filter((_, index) => index !== auction.user).map(row => (
                  <li key={row.preset.team}>
                    <button type="button" className="block w-full rounded px-2 py-2 text-left text-xs hover:bg-turf-soft" aria-pressed={franchise === row}
                      onClick={() => { setInspected(row.preset.team); board.current?.scrollIntoView({ block: "nearest" }); }}>
                    <span className="flex flex-wrap justify-between gap-x-2 gap-y-0.5">
                      <strong style={{ borderLeft: `3px solid ${franchiseColor(row.preset.team)}` }} className="pl-1.5">{row.preset.short_name}</strong>
                      <span className="num">{cr(crores(row.purse), 2)} · {row.signings.length}/{pool.squad_target} · {row.overseas}/{pool.squad_overseas_limit} OS</span>
                    </span>
                    <span className="mt-0.5 block text-muted">Needs {needs(row.preset, row.signings).slice(0, 2).map(need => phaseLabels[need.key]).join(" / ")}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </details>
          </Card>
        </aside>
      </div>
      {!auction.hammered && typeof document !== "undefined" && createPortal(
        <div className="fixed inset-x-0 bottom-0 z-40 grid grid-cols-2 gap-2 border-t border-white/20 bg-night px-3 pt-2 pb-[max(0.5rem,env(safe-area-inset-bottom))] text-white shadow-lg sm:hidden" aria-label="Live auction actions">
          <button type="button" className="min-h-11 rounded-lg bg-mint px-3 text-sm font-bold text-night disabled:opacity-45"
            disabled={Boolean(blocked)} onClick={bid}>Bid <span className="num">{cr(crores(next), 2)}</span></button>
          <button type="button" className="min-h-11 rounded-lg border border-white/30 px-3 text-sm font-semibold disabled:opacity-45"
            disabled={speed === "pause" || auction.passed} onClick={pass}>Pass Lot</button>
          {blocked && <p className="col-span-2 text-xs text-white/80">{blocked}</p>}
        </div>,
        document.body,
      )}
    </div>
  );
}

function Spotlight({ auction, lot, lens, scouting, onScouting, next, blocked, progress, paused, bidding, finalLot, onBid, onPass, onFinish }: {
  auction: Auction; lot: AuctionLot; lens: ValuationLens; scouting: boolean; onScouting: (value: boolean) => void;
  next: number; blocked: string; progress: number; paused: boolean; bidding: boolean; finalLot: boolean; onBid: () => void; onPass: () => void; onFinish: () => void;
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
        <div className="min-w-0 self-center"><PhaseDna dna={lot.dna} night hideEmptySpin /></div>
      </div>
      <div className="grid gap-4 py-4 sm:grid-cols-[minmax(0,1fr)_minmax(0,0.85fr)]">
        <div aria-live="polite" aria-atomic="true">
          <p className="eyebrow">{auction.hammered ? current ? "SOLD!" : "UNSOLD" : current ? "Current bid" : "Opening bid"}</p>
          <div className="num mt-1 text-[clamp(1.75rem,6.5vw,3.15rem)] font-bold leading-none">{auction.hammered && paid == null ? "—" : cr(paid ?? lot.base_price_cr, 2)}</div>
          <div className="mt-2 flex flex-wrap items-center gap-2 text-sm text-white/75">
            {standing ? <span className="rounded border border-white/25 bg-white/10 px-2 py-1 text-xs font-bold text-white" style={{ borderLeft: `4px solid ${franchiseColor(standing.team)}` }}>{standing.short_name} {auction.hammered ? "wins" : "leads"}</span> : auction.hammered ? "No opening bid" : "Awaiting the first paddle"}
            {auction.hammered && surplus != null && <span className={cx("num text-xs font-bold", surplus >= 0 ? "text-mint" : "text-[#ffc0a8]")}>{signedCr(Math.abs(surplus))} {Math.abs(surplus) < 0.05 ? "Fair" : surplus > 0 ? "Bargain" : "Overpay"}</span>}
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
      <HammerClock progress={auction.hammered ? 1 : progress} finished={auction.hammered} paused={paused} bidding={bidding} />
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
          <button type="button" className="hidden min-h-10 rounded-lg bg-mint px-4 text-sm font-bold text-night enabled:hover:bg-white disabled:opacity-45 sm:inline-block" disabled={Boolean(blocked)} onClick={onBid} aria-keyshortcuts="Space B">Bid <span className="num">{cr(crores(next), 2)}</span></button>
          <button type="button" className="hidden min-h-10 rounded-lg border border-white/30 px-3 text-sm font-semibold enabled:hover:bg-white/10 disabled:opacity-45 sm:inline-block" disabled={paused || auction.passed} onClick={onPass} aria-keyshortcuts="P">Pass Lot</button>
        </>}
        <button type="button" onClick={onFinish} disabled={paused && !auction.hammered} aria-keyshortcuts="Enter"
          className={cx("min-h-10 rounded-lg px-3 text-sm font-semibold", auction.hammered ? "bg-mint text-night hover:bg-white" : "border border-white/30 hover:bg-white/10")}>
          {auction.hammered ? finalLot ? "View Draft Report" : "Next Lot" : "Skip to Hammer"}
        </button>
      </div>
      {!auction.hammered && <p className="mt-2 hidden min-h-4 text-xs text-white/75 sm:block">{blocked || "Space / B to bid · P to pass · Enter for hammer"}</p>}
    </section>
  );
}

function HammerClock({ progress, finished, paused, bidding }: { progress: number; finished: boolean; paused: boolean; bidding: boolean }) {
  const steps = ["Going once", "Going twice", "Hammer"];
  const phase = finished ? 2 : progress >= 0.5 ? 1 : 0;
  const liveStatus = finished ? "Hammer" : paused ? "Paused" : bidding ? "Bidding live" : steps[phase];
  return <div className="mb-3 rounded-lg border border-mint/25 bg-white/5 px-3 py-2.5">
    <div className="mb-1.5 flex items-center justify-between gap-1.5">
      <span className="text-[10px] font-bold uppercase tracking-wider text-white/75">Auction clock</span>
      <span className="inline-flex items-center gap-1 text-xs font-bold text-mint" role="status">
        {paused && !finished && <Pause size={12} aria-hidden="true" />}{liveStatus}
      </span>
    </div>
    <div aria-hidden="true" className="relative h-2 overflow-hidden rounded-full bg-white/15">
      <div className="hammer-progress h-full origin-left rounded-full" style={{ transform: "scaleX(" + progress + ")" }} />
      <div className="absolute inset-y-0 left-1/2 border-l border-night/90" />
    </div>
    <ol className="mt-1.5 flex justify-between gap-1 text-[10px] font-semibold text-white/65">
      {steps.map((step, index) => <li key={step} className={cx((finished || (!bidding && index === phase)) && "text-mint")}>{step}</li>)}
    </ol>
  </div>;
}

function AuctionReport({ auction, pool, lens, onAgain }: { auction: Auction; pool: AuctionPoolResponse; lens: ValuationLens; onAgain: () => void }) {
  const [handoffError, setHandoffError] = useState(false);
  const [inspected, setInspected] = useState<string | null>(null);
  const team = auction.teams[auction.user];
  const xi = useMemo(() => pickXI(team.signings, pool.overseas_limit, lens), [team.signings, pool.overseas_limit, lens]);
  const war = team.signings.reduce((total, row) => total + warFor(row.player, lens), 0);
  const spend = crores(team.signings.reduce((total, row) => total + row.price, 0));
  const fair = team.signings.reduce((total, row) => total + priceFor(row.player, lens), 0);
  const surplus = fair - spend;
  const signed = team.signings.filter(row => !row.retained).map(row => ({ ...row, surplus: priceFor(row.player, lens) - crores(row.price) })).sort((a, b) => b.surplus - a.surplus);
  const steal = Math.round((signed[0]?.surplus ?? 0) * 100) > 5 ? signed[0] : undefined;
  const closest = signed.reduce<typeof signed[number] | undefined>((best, row) =>
    !best || Math.abs(row.surplus) < Math.abs(best.surplus) ? row : best, undefined);
  const valuePick = steal ?? closest;
  const overpay = signed.at(-1);
  const grade = xi.length < 11 ? "D" : surplus >= spend * 0.2 ? "A+" : surplus >= 0 ? "A" : surplus >= -spend * 0.15 ? "B" : "C";
  const xiSpend = crores(team.signings.reduce((total, row) => total + (xi.includes(row.player) ? row.price : 0), 0));
  const keeper = xi.find(player => player.is_keeper);
  const xiBowlers = xi.filter(player => player.bowling_overs_cap > 0).length;
  const xiOverseas = xi.filter(player => player.is_overseas).length;
  const warLabel = lens === "3yr" ? "Projected 3-year WAR" : "Win-now WAR";
  const editDraft = () => {
    try {
      const prices = Object.fromEntries(team.signings.map(row => [row.player.player_id, { cr: crores(row.price), retained: Boolean(row.retained) }]));
      sessionStorage.setItem(DRAFTED_ROSTER_KEY, JSON.stringify({ team: team.preset.team, ids: xi.map(player => player.player_id),
        prices, createdAt: Date.now(), auctionBalance: {
          purse_remaining_cr: crores(team.purse), slots_remaining: pool.squad_target - team.signings.length,
          overseas_slots_remaining: pool.squad_overseas_limit - team.overseas, overseas_limit: pool.squad_overseas_limit,
        } }));
      navigate("moneyball", [], { tab: "roster", team: team.preset.team, handoff: "auction" });
    } catch { setHandoffError(true); }
  };
  return (
    <div className="space-y-4">
      <Card>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div><p className="eyebrow">{pool.roster_context} · Seed {auction.seed}</p><h2 className="editorial-heading mt-1 text-3xl">{team.preset.team}</h2></div>
          <div className="rounded-xl border border-turf/25 bg-turf-soft px-4 py-2 text-center"><span className="block text-[11px] font-semibold text-turf-strong">Draft grade</span><strong className="num text-2xl text-turf-strong">{grade}</strong></div>
        </div>
        <div className="mt-4 grid gap-2 sm:grid-cols-4">
          {[[warLabel, fmtNum(war, 2)], ["Total spend", cr(spend, 2)], ["Net surplus", signedCr(surplus)], ["Purse left", cr(crores(team.purse), 2)]].map(([label, value]) => <div key={label} className="rounded-lg border border-hair bg-chalk p-3"><p className="text-xs font-semibold text-muted">{label}</p><strong className="num text-lg">{value}</strong></div>)}
        </div>
        <div className="mt-3 grid gap-2 text-sm sm:grid-cols-2">
          <p><strong>{steal ? "Best value steal" : "Closest to fair value"}</strong><br />{valuePick
            ? <>{valuePick.player.display_name} <span className="num">{signedCr(valuePick.surplus, 2)}</span></>
            : <span className="text-muted">No auction purchases</span>}</p>
          <p><strong>Biggest overpay</strong><br />{overpay && overpay.surplus < 0 ? <>{overpay.player.display_name} <span className="num text-crimson">{signedCr(-overpay.surplus, 2)}</span></> : <span className="text-muted">No signings above fair value</span>}</p>
        </div>
      </Card>
      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(280px,0.5fr)]">
        <Card>
          <SectionTitle title="Best drafted XI" subtitle={xi.length === 11
            ? `${cr(xiSpend, 2)} paid · 1 WK · ${xiBowlers} bowling options · ${xiOverseas}/${pool.overseas_limit} OS`
            : `A simulator XI needs 11 players with IPL history, a wicketkeeper, 20 bowling overs and at most ${pool.overseas_limit} overseas players.`} />
          {xi.length === 11 && <ol className="mb-4 grid gap-x-4 gap-y-1 sm:grid-cols-2">
            {xi.map((player, index) => <li key={player.player_id} className="flex flex-wrap items-baseline gap-1.5 border-b border-hair py-1.5 text-sm"><span className="num w-5 text-xs text-muted">{index + 1}</span><strong>{player.display_name}</strong>{player === keeper && <Pill tone="turf">WK</Pill>}{player.is_overseas && <Pill tone="amber">OS</Pill>}</li>)}
          </ol>}
          <div className="flex flex-wrap gap-2">
            <button type="button" className={cx(action, "primary")} disabled={xi.length !== 11} onClick={() => setHandoffError(!handoffXI(team.preset.team, xi, "auction", `Drafted ${team.preset.short_name} XI (${cr(xiSpend)})`))}>Simulate Season →</button>
            <button type="button" className={action} disabled={xi.length !== 11} onClick={() => setHandoffError(!handoffXI(team.preset.team, xi, "auction", `Drafted ${team.preset.short_name} XI`, "match"))}>Simulate a Match →</button>
            <button type="button" className={action} disabled={xi.length !== 11} onClick={editDraft}>Edit Drafted XI in Roster Builder →</button>
            <ShareCardButton title={`${team.preset.team} auction draft`} eyebrow={pool.roster_context} verdict={`Draft grade ${grade}`} heroStat={fmtNum(war, 2)} heroLabel={warLabel} subStats={[{ label: "Total spend", value: cr(spend, 2) }, { label: "Net surplus", value: signedCr(surplus) }]} footer={`Auction seed ${auction.seed}`} />
            <button type="button" className={action} onClick={onAgain}>Play Again</button>
          </div>
          {handoffError && <p role="alert" className="mt-2 text-xs text-crimson">Session storage is unavailable. Enable it to send your XI to the simulator.</p>}
        </Card>
        <FranchiseSquadBoard team={auction.teams.find(row => row.preset.team === inspected) ?? team}
          teams={auction.teams} user={team.preset.team} pool={pool} lens={lens} onInspect={setInspected} />
      </div>
    </div>
  );
}
