import { useMemo, useState } from "react";
import { crores, tradedFrom, needs, phaseLabels, projectXI, priceFor, ROLE_COVER, squadRole, type Franchise, type ValuationLens } from "../lib/auction";
import { fmtNum } from "../lib/format";
import type { AuctionPoolResponse } from "../types/api";
import { Card, Pill, SectionTitle, Segmented, franchiseColor } from "./ui";

const VIEWS = [{ value: "roles", label: "Role Depth" }, { value: "xi", label: "Projected XI" }, { value: "buys", label: "New Buys" }] as const;
const ROLES = [
  { code: "WK", label: "Wicketkeepers" }, { code: "BAT", label: "Batters" },
  { code: "AR", label: "All-rounders" }, { code: "BOWL", label: "Bowlers" },
] as const;
const purse = (amount: number) => `₹${fmtNum(crores(amount), 2)} Cr`;
type Signing = Franchise["signings"][number];

function SquadSigning({ signing, lens, position, source }: { signing: Signing; lens: ValuationLens; position?: number; source?: string }) {
  const { player, price, retained } = signing;
  const fair = priceFor(player, lens);
  const paid = crores(price);
  const verdict = paid < fair * 0.9 ? "Steal" : paid > fair * 1.1 ? "Overpay" : "Fair";
  return <li className="flex min-w-0 items-start gap-2 py-1.5 text-xs">
    {position !== undefined && <span className="num w-5 shrink-0 pt-0.5 text-muted">{position}</span>}
    <div className="min-w-0 flex-1">
      <strong className="block break-words text-ink">{player.display_name}</strong>
      {source && <p className="text-muted">Traded in from {source}</p>}
      <div className="mt-0.5 flex flex-wrap gap-1">
        <Pill>{squadRole(player)}</Pill>{player.is_overseas && <Pill>OS</Pill>}
        <Pill>{retained ? "Retention" : "Auction price"} {purse(price)}</Pill>
        <Pill>Model fair value {purse(fair * 100)}</Pill>
        {!retained && <Pill tone={verdict === "Steal" ? "turf" : verdict === "Overpay" ? "crimson" : "slate"}>{verdict}</Pill>}
      </div>
    </div>
  </li>;
}

export function FranchiseSquadBoard({ team, teams, user, pool, lens, onInspect }: {
  team: Franchise; teams: Franchise[]; user: string; pool: AuctionPoolResponse; lens: ValuationLens; onInspect: (team: string) => void;
}) {
  const [view, setView] = useState<(typeof VIEWS)[number]["value"]>("roles");
  const ordered = [...teams].sort((a, b) => a.preset.short_name.localeCompare(b.preset.short_name));
  const groups = ROLES.map(role => ({ ...role, cover: ROLE_COVER[role.code], players: team.signings.filter(({ player }) => squadRole(player) === role.code) }));
  const priority = needs(team.preset, team.signings).slice(0, 3);
  const xi = useMemo(() => view === "xi" ? projectXI(team, pool.overseas_limit, lens) : [], [view, team, pool.overseas_limit, lens]);
  const signings = new Map(team.signings.map(row => [row.player.player_id, row]));
  const buys = team.signings.filter(row => !row.retained).reverse();
  return <Card className="min-w-0 space-y-3">
    <SectionTitle title="Franchise Squad Board" right={team.preset.team === user ? <Pill tone="turf">My Team</Pill> :
      <button type="button" className="cc-action" onClick={() => onInspect(user)}>Back to My Team</button>} />
    <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-5" role="group" aria-label="Inspect a franchise">
      {ordered.map(franchise => <button key={franchise.preset.team} type="button" aria-pressed={team === franchise}
        aria-label={`${franchise.preset.team}${franchise.preset.team === user ? ", my team" : ""}`}
        onClick={() => onInspect(franchise.preset.team)} style={{ borderTopColor: franchiseColor(franchise.preset.team) }}
        className="min-w-0 rounded-md border border-hair border-t-2 bg-paper px-1 py-1.5 text-center hover:bg-turf-soft aria-pressed:border-turf aria-pressed:bg-turf-soft">
        <span className="block text-xs font-extrabold text-ink">{franchise.preset.short_name}{franchise.preset.team === user && <span aria-hidden="true" className="ml-0.5 text-turf-strong">•</span>}</span>
        <span className="num block text-[10px] text-ink">{purse(franchise.purse)}</span>
        <span className="num block text-[10px] text-muted">{franchise.signings.length}/{pool.squad_target} slots</span>
      </button>)}
    </div>
    <div className="min-w-0 rounded-lg border border-hair border-l-4 bg-chalk px-3 py-2.5" style={{ borderLeftColor: franchiseColor(team.preset.team) }}>
      <h3 className="editorial-heading text-xl">{team.preset.team}</h3>
      <div className="my-2 flex flex-wrap gap-1">
        <Pill tone="turf">{purse(team.purse)} left</Pill><Pill>{team.signings.length}/{pool.squad_target} slots</Pill>
        <Pill>{team.overseas}/{pool.squad_overseas_limit} overseas</Pill>
        {groups.map(group => <Pill key={group.code} tone={group.players.length ? "slate" : "amber"}>{group.code} {group.players.length}</Pill>)}
      </div>
      <div className="flex flex-wrap items-center gap-1"><span className="mr-1 text-xs text-muted">Priority needs</span>
        {priority.map(need => <Pill key={need.key} tone="amber">{phaseLabels[need.key]}</Pill>)}
      </div>
    </div>
    <Segmented ariaLabel="Squad board view" size="sm" value={view} onChange={setView} options={[...VIEWS]} />
    {view === "roles" && <div className="grid min-w-0 gap-2 xl:grid-cols-2">
      {groups.map(({ code, label, players, cover }) => <section key={code} className="min-w-0 rounded-lg border border-hair px-2.5 py-2">
        <h4 className="flex flex-wrap items-center justify-between gap-1 text-xs font-bold">{label}
          <Pill tone={players.length >= cover ? "turf" : "amber"}>{players.length} · {players.length >= cover ? "Covered" : "Light"}</Pill></h4>
        <ul className="mt-1 divide-y divide-hair">{players.map(row => <SquadSigning key={row.player.player_id} signing={row} lens={lens} source={tradedFrom(team.preset, row.player.display_name)} />)}</ul>
        {!players.length && <p className="py-2 text-xs text-muted">No players signed</p>}
      </section>)}
    </div>}
    {view === "xi" && (xi.length ? <>
      <div className="flex flex-wrap gap-1.5"><Pill>{team.signings.length - xi.length} on the bench</Pill>
        <Pill>{xi.filter(player => player.bowling_overs_cap > 0).length} bowling options</Pill>
        <Pill>{xi.filter(player => player.is_overseas).length}/{pool.overseas_limit} overseas</Pill></div>
      <ol className="divide-y divide-hair">{xi.map((player, index) => <SquadSigning key={player.player_id} signing={signings.get(player.player_id)!} position={index + 1} lens={lens} source={tradedFrom(team.preset, player.display_name)} />)}</ol>
    </> : <p className="rounded-lg bg-chalk px-3 py-3 text-sm text-muted">A projected XI needs a keeper, five bowling options covering 20 overs and room within the overseas cap.</p>)}
    {view === "buys" && (buys.length ? <ul className="divide-y divide-hair">{buys.map(row => <SquadSigning key={row.player.player_id} signing={row} lens={lens} source={tradedFrom(team.preset, row.player.display_name)} />)}</ul> :
      <p className="rounded-lg bg-chalk px-3 py-3 text-sm text-muted">{team.preset.short_name} is still waiting for its first buy.</p>)}
  </Card>;
}
