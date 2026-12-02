import { usePrefs } from "../lib/prefs";
import { lazy, Suspense, useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { Bar, CartesianGrid, Cell, ComposedChart, ErrorBar, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ChevronDown, Crosshair, Loader2, Play, Sparkles } from "lucide-react";
import MatchHub, { HubTabs, shortFranchise } from "../components/MatchHub";
import { useMeta } from "../components/Filters";
import { SearchCombobox } from "../components/SearchCombobox";
import { C, Card, ChartLegend, DataTable, EmptyState, ErrorBanner, Field, Pill, SectionTitle, Segmented, Select, Skeleton, Stat, axisProps, cx, tooltipProps, franchiseColor, type Column } from "../components/ui";
import { api } from "../lib/api";
import { fmtNum, fmtPct, fmtProb, shortVenue } from "../lib/format";
import { useAsync, useRunner } from "../lib/hooks";
import { href, parseHash, type Route } from "../lib/router";
import type {
  DefaultSquad,
  EntryPointCurvePoint,
  EntryPointResponse,
  InningsNum,
  SimulateMatchdayRequest,
  SimulateMatchdayResponse,
  SimulateMatchResponse,
  SimulationBattingOrder,
  SimulationEra,
  SimulationSide,
  SimulatorPreset,
} from "../types/api";

type Mode = "match" | "entry" | "season";

const SeasonSimulatorView = lazy(() => import("./SeasonSimulatorView"));
const MODE_QUERY: Record<Mode, string | undefined> = { match: undefined, entry: "entry", season: "season" };
const modeFromQuery = (q: string | null): Mode => (q === "entry" || q === "entry-point" ? "entry" : q === "season" ? "season" : "match");

export interface CustomXiHandoff {
  team: string;
  xi_ids: string[];
  source: "roster" | "auction";
  label?: string;
  created_at: number;
}

export const CUSTOM_XI_KEY = "creasecheck:custom_xi_handoff";

export function readCustomXiHandoff(route: Route): CustomXiHandoff | null {
  if (route.query.get("handoff") !== "custom-xi") return null;
  try {
    const handoff = JSON.parse(sessionStorage.getItem(CUSTOM_XI_KEY) ?? "null") as Partial<CustomXiHandoff> | null;
    if (!handoff || typeof handoff.team !== "string" || !handoff.team.trim()) return null;
    if (handoff.source !== "roster" && handoff.source !== "auction") return null;
    if (handoff.label !== undefined && typeof handoff.label !== "string") return null;
    if (typeof handoff.created_at !== "number" || !Number.isFinite(handoff.created_at)) return null;
    const ids = handoff.xi_ids;
    if (!Array.isArray(ids) || ids.length !== 11 || !ids.every((id) => typeof id === "string" && id.trim()) || new Set(ids).size !== 11) return null;
    return { team: handoff.team, xi_ids: ids, source: handoff.source, label: handoff.label, created_at: handoff.created_at };
  } catch {
    return null;
  }
}

const ERA_OPTIONS: { value: SimulationEra; label: string }[] = [
  { value: "impact_sub", label: "Impact Sub Era 2023–26" },
  { value: "pre_impact_sub", label: "Pre-Impact Sub 2008–22" },
  { value: "all_time", label: "All-Time" },
];
const ERA_SHORT: Record<SimulationEra, string> = { impact_sub: "Impact Sub Era", pre_impact_sub: "Pre-Impact Sub", all_time: "All-Time" };
const SEED = 42;
const PRESET_MATCHUPS: Record<string, string> = {
  "mi-2020-csk-2023": "MI 2020 vs CSK 2023",
  "icons-modern": "IPL Icons vs Modern XI",
  "spin-pace": "Spin vs Pace",
  "rcb-kkr-legends": "RCB vs KKR Legends",
};


/** Fixed Cricsheet ids, so the quick picks never depend on how search ranks a surname. */
const QUICK_PICKS = [
  { id: "bbd41817", name: "Andre Russell" },
  { id: "ba607b88", name: "Virat Kohli" },
  { id: "271f83cd", name: "Suryakumar Yadav" },
  { id: "4a8a2e3b", name: "MS Dhoni" },
];

export default function SimulatorPage({ route: initialRoute }: { route: Route }) {
  const [route, setRoute] = useState(initialRoute);
  const [mode, setModeState] = useState<Mode>(modeFromQuery(route.query.get("mode")));
  // Mount each studio the first time it is opened and keep it mounted, so switching back keeps its results.
  const [seen, setSeen] = useState<Set<Mode>>(() => new Set([mode]));
  const setMode = (m: Mode) => {
    setModeState(m);
    setSeen((s) => (s.has(m) ? s : new Set(s).add(m)));
    // replaceState, not a hash change: App keys this page by the query, so a hash change would remount it.
    const next = href("simulator", [], { ...Object.fromEntries(parseHash(window.location.hash).query), mode: MODE_QUERY[m] });
    window.history.replaceState(null, "", next);
    setRoute(parseHash(next));
  };

  return (
    <div className="min-w-0">
      <header className="mb-3 flex flex-wrap items-center justify-between gap-2 border-b border-hair pb-2.5">
        <h1 className="editorial-heading text-2xl leading-tight text-ink sm:text-[1.85rem]">Simulator</h1>
        <div role="group" aria-label="Simulator mode">
          <Segmented size="sm" value={mode} onChange={setMode} options={[
            { value: "match", label: "Match" },
            { value: "entry", label: "Entry point" },
            { value: "season", label: "Season" },
          ]} />
        </div>
      </header>
      {seen.has("match") && (
        <div className={mode === "match" ? undefined : "hidden"}>
          <MatchSimulator route={route} />
        </div>
      )}
      {seen.has("entry") && (
        <div className={mode === "entry" ? undefined : "hidden"}>
          <EntryPointOptimizer initialBatter={route.query.get("player") ?? route.query.get("batter")} visible={mode === "entry"} />
        </div>
      )}
      {seen.has("season") && (
        <div className={mode === "season" ? undefined : "hidden"}>
          <Suspense fallback={<Skeleton className="h-[480px] rounded-2xl" />}>
            <SeasonSimulatorView route={route} visible={mode === "season"} />
          </Suspense>
        </div>
      )}
    </div>
  );
}

// ============================================================ Mode A: match simulator

type XI = Pick<SimulateMatchdayRequest, "team1_name" | "team1_batters" | "team1_bowlers" | "team2_name" | "team2_batters" | "team2_bowlers">;
type Plans = Partial<Record<SimulationSide, string[]>>;
type MatchRun = { body: SimulateMatchdayRequest; key: string; lens: "match" | "forecast" };
type MatchResult<T> = { run: MatchRun; result: T };
const SIDES = ["team1", "team2"] as const;

function squadXI(squad: DefaultSquad) {
  return { name: squad.team, batters: squad.batting_order, bowlers: squad.bowling_options.slice(0, 7) };
}

function matchupBody(xi: XI, venue: string, era: SimulationEra, first: SimulationBattingOrder, plans: Plans): SimulateMatchdayRequest {
  return {
    team1_name: xi.team1_name, team1_batters: xi.team1_batters, team1_bowlers: xi.team1_bowlers,
    team2_name: xi.team2_name, team2_batters: xi.team2_batters, team2_bowlers: xi.team2_bowlers,
    venue_canonical: venue, era, batting_first: first, bowling_plan_ids: Object.keys(plans).length ? plans : null,
  };
}

function MatchSimulator({ route }: { route: Route }) {
  const presets = useAsync((signal) => api.simulatorPresets(signal), "sim-presets");
  const squads = useAsync((signal) => api.moneyballSquads(signal), "moneyball-squads");
  const [handoff] = useState(() => readCustomXiHandoff(route));
  const [customApplied, setCustomApplied] = useState(false);
  const drafted = useAsync(async (signal) => {
    if (!handoff) return null;
    const profiles = await Promise.all(handoff.xi_ids.map((id) => api.player(id, { season_from: 2023 }, signal)));
    const players = profiles.map(({ player, bowling_summary: bowl }) => ({
      id: player.player_id, name: player.full_name || player.name, recent: bowl.filtered?.balls ?? 0, career: bowl.overall?.balls ?? 0,
    })).sort((a, b) => b.recent - a.recent || b.career - a.career);
    const count = Math.min(6, Math.max(5, players.filter((player) => player.recent >= 24).length));
    return { bowlers: players.slice(0, count).map((player) => player.id), names: Object.fromEntries(players.map(({ id, name }) => [id, name])) };
  }, handoff?.xi_ids.join(",") ?? "", Boolean(handoff));
  const meta = useMeta();
  const { defaultEra } = usePrefs();
  const [eraOverride, setEra] = useState<SimulationEra | null>(null);
  const era = eraOverride ?? defaultEra;
  const [presetId, setPresetId] = useState<string | null>(null);
  const [xi, setXi] = useState<XI | null>(null);
  const [venue, setVenue] = useState("");
  const [first, setFirst] = useState<SimulationBattingOrder>("team1");
  const [plans, setPlans] = useState<Plans>({});
  const [automaticPlans, setAutomaticPlans] = useState(() => new Map<string, string[]>());
  const [setupOpen, setSetupOpen] = useState(false);
  const [tacticsOpen, setTacticsOpen] = useState(false);
  const [names, setNames] = useState<Record<string, string>>({});
  const [run, setRun] = useState<MatchRun | null>(null);
  const [hubLens, setHubLens] = useState<{ run: MatchRun; lens: "forecast" } | null>(null);
  const lastSeed = useRef<number | null>(null);
  const setupId = useId();
  const tacticsId = useId();
  const setupButton = useRef<HTMLButtonElement>(null);
  const tacticsButton = useRef<HTMLButtonElement>(null);
  const booted = useRef(false);
  const matchday = useRunner<MatchResult<SimulateMatchdayResponse>>();
  const forecast = useRunner<MatchResult<SimulateMatchResponse>>();
  const startForecast = useCallback((request: MatchRun) => {
    forecast.run(async (signal) => ({ run: request, result: await api.simulateMatch({ ...request.body, n_sims: 2000 }, signal) }));
  }, [forecast.run]);
  const startMatchday = useCallback((request: MatchRun) => {
    matchday.run(async (signal) => ({ run: request, result: await api.simulateMatchday(request.body, signal) }));
  }, [matchday.run]);
  const submit = useCallback((body: SimulateMatchdayRequest, lens: MatchRun["lens"]) => {
    let seed = 1000 + Math.floor(Math.random() * (lastSeed.current === null ? 9000 : 8999));
    if (lastSeed.current !== null && seed >= lastSeed.current) seed++;
    lastSeed.current = seed;
    const next = { body: { ...body, seed }, key: JSON.stringify(body), lens };
    setRun(next);
    if (lens === "match") startMatchday(next);
    startForecast(next);
  }, [startMatchday, startForecast]);
  const applyPreset = useCallback((preset: SimulatorPreset) => {
    booted.current = true;
    setCustomApplied(false);
    setPresetId(preset.id);
    setXi(preset);
    setVenue(preset.venue_canonical);
    setFirst("team1");
    setPlans({});
    submit(matchupBody(preset, preset.venue_canonical, era, "team1", {}), "match");
  }, [era, submit]);

  useEffect(() => {
    if (booted.current) return;
    if (!handoff) {
      const preset = presets.data?.presets[0];
      if (preset) applyPreset(preset);
      return;
    }
    const home = squads.data?.squads[handoff.team];
    const opponents = Object.values(squads.data?.squads ?? {}).filter((squad) => squad.team !== handoff.team);
    const overlap = (squad: DefaultSquad) => squad.xi_ids.filter((id) => handoff.xi_ids.includes(id)).length;
    const away = opponents.sort((a, b) => overlap(a) - overlap(b) || a.team.localeCompare(b.team))[0];
    if (!home || !away || !drafted.data) return;
    const opponent = squadXI(away);
    const custom: XI = {
      team1_name: handoff.team, team1_batters: handoff.xi_ids, team1_bowlers: drafted.data.bowlers,
      team2_name: opponent.name, team2_batters: opponent.batters, team2_bowlers: opponent.bowlers,
    };
    booted.current = true;
    setXi(custom);
    setVenue(home.venue_canonical);
    setNames(drafted.data.names);
    setCustomApplied(true);
    submit(matchupBody(custom, home.venue_canonical, era, "team1", {}), "match");
  }, [applyPreset, drafted.data, era, handoff, presets.data, submit, squads.data]);

  const actual = matchday.data?.run === run ? matchday.data?.result ?? null : null;
  const projected = forecast.data?.run === run ? forecast.data?.result ?? null : null;
  useEffect(() => {
    const entries = [matchday.data, forecast.data].flatMap((response) => response ? SIDES.flatMap((side) => {
      if (response.run.body.bowling_plan_ids?.[side]) return [];
      const bowlers = response.run.body[side === "team1" ? "team1_bowlers" : "team2_bowlers"];
      return [[bowlers.join(","), response.result.resolved_plan_ids[side]] as const];
    }) : []);
    if (entries.length) setAutomaticPlans((previous) => new Map([...previous, ...entries]));
  }, [matchday.data, forecast.data]);
  const knownNames = useMemo(() => {
    const known = { ...names };
    for (const squad of Object.values(squads.data?.squads ?? {})) {
      for (const player of squad.key_xi) known[player.player_id] ??= player.full_name;
    }
    for (const side of SIDES) {
      const card = matchday.data?.result.scorecards[side];
      if (card) for (const player of [...card.batting, ...card.bowling]) known[player.player_id] ??= player.full_name;
      const projection = forecast.data?.result[side];
      if (projection) for (const player of [...projection.batting_projections, ...projection.bowling_projections]) known[player.player_id] ??= player.full_name;
    }
    return known;
  }, [names, squads.data, matchday.data, forecast.data]);

  const venues = useMemo(() => {
    const unique = new Set<string>(meta?.grounds ?? []);
    for (const preset of presets.data?.presets ?? []) unique.add(preset.venue_canonical);
    for (const squad of Object.values(squads.data?.squads ?? {})) unique.add(squad.venue_canonical);
    return [...unique].sort().map((value) => ({ value, label: shortVenue(value) }));
  }, [meta, presets.data, squads.data]);
  const body = xi && venue ? matchupBody(xi, venue, era, first, plans) : null;
  const haveResult = Boolean(actual || projected);
  const canCollapse = Boolean(matchday.data || forecast.data);
  const changed = run && haveResult && run.key !== JSON.stringify(body);
  const handoffError = handoff && !xi && (drafted.error ?? squads.error ?? (squads.data && !squads.data.squads[handoff.team] ? new Error("The custom XI’s franchise has no current squad.") : null));
  const franchises = Object.keys(squads.data?.squads ?? {}).sort();

  const setPlan = (side: SimulationSide, plan: string[] | null) => setPlans((previous) => {
    const next = { ...previous };
    if (plan) next[side] = plan;
    else delete next[side];
    return next;
  });
  const setFranchise = (side: SimulationSide, team: string) => {
    const squad = squads.data?.squads[team];
    if (!xi || !squad) return;
    const next = squadXI(squad);
    setPresetId(null);
    if (side === "team1") setCustomApplied(false);
    setXi({ ...xi, [side + "_name"]: next.name, [side + "_batters"]: next.batters, [side + "_bowlers"]: next.bowlers });
    setPlan(side, null);
  };
  const play = () => {
    if (!body) return;
    setTacticsOpen(false);
    if (window.matchMedia("(max-width: 639px)").matches) setupButton.current?.focus();
    setSetupOpen(false);
    submit(body, "match");
  };
  const runForecast = () => {
    if (!body) return;
    if (actual && run?.key === JSON.stringify(body)) {
      // Keep the completed match and run the comparison against the same setup and seed.
      setHubLens({ run, lens: "forecast" });
      startForecast(run);
    } else submit(body, "forecast");
  };
  const bowlingPlan = (side: SimulationSide) => {
    if (!xi) return { overs: [], provisional: false };
    const bowlers = xi[side === "team1" ? "team1_bowlers" : "team2_bowlers"];
    const assigned = plans[side] ?? automaticPlans.get(bowlers.join(","));
    return {
      overs: assigned ?? Array.from({ length: 20 }, (_, over) => bowlers[over % bowlers.length]),
      provisional: !assigned,
    };
  };
  const firstLabel = xi && (first === "random" ? "50/50 coin flip" : shortFranchise(first === "team1" ? xi.team1_name : xi.team2_name) + " bat first");
  const summaryPlan = bowlingPlan("team1").overs;
  const summaryBowler = summaryPlan[0];
  const summaryName = summaryBowler && knownNames[summaryBowler]?.split(" ").at(-1);
  const summaryOvers = summaryPlan.flatMap((id, i) => id === summaryBowler ? [i + 1] : []);
  const initialLens = hubLens?.run === run ? hubLens?.lens : run?.lens;

  return (
    <div className="min-w-0 space-y-3">
      {customApplied && handoff && <div role="status" className="flex flex-wrap items-center gap-2 rounded-lg border border-hair border-l-4 bg-white px-3 py-2 text-xs" style={{ borderLeftColor: franchiseColor(handoff.team) }}>
        <strong>Custom XI · {handoff.label || handoff.team}</strong>
        <span className="text-muted">{handoff.source === "auction" ? "Auction Room" : "Roster Builder"}</span>
      </div>}
      {handoff && !xi && !handoffError && <p role="status" className="text-sm text-muted">Loading the custom XI for {handoff.team}…</p>}
      {handoffError && <ErrorBanner error={handoffError} onRetry={() => { drafted.reload(); squads.reload(); }} compact />}
      {!handoff && route.query.get("handoff") === "custom-xi" && <p role="status" className="text-sm text-amber">No complete custom XI was available in this session.</p>}
      <Card pad={false} className="p-2.5 sm:p-3">
        {xi && canCollapse && <button ref={setupButton} type="button" aria-expanded={setupOpen} aria-controls={setupId}
          onClick={() => setSetupOpen(!setupOpen)} className="flex w-full min-w-0 items-center justify-between gap-2 text-left text-xs font-semibold sm:hidden">
          <span className="min-w-0 truncate">{shortFranchise(xi.team1_name)} v {shortFranchise(xi.team2_name)} · {shortVenue(venue)}</span>
          <span className="shrink-0">{setupOpen ? "Collapse" : "Edit"}</span>
        </button>}
        <div id={setupId} className={cx("min-w-0 space-y-2", canCollapse && !setupOpen && "hidden sm:block", canCollapse && "max-sm:mt-2")}>
          {presets.error != null && !presets.data ? <ErrorBanner error={presets.error} onRetry={presets.reload} compact /> :
            <div className="flex flex-wrap gap-1.5" role="group" aria-label="Match presets">
              {presets.data?.presets.map((preset) => (
                <button key={preset.id} type="button" title={preset.name} aria-pressed={presetId === preset.id && venue === preset.venue_canonical}
                  onClick={() => applyPreset(preset)} className="rounded-full border border-hair bg-paper px-2.5 py-1 text-xs font-semibold hover:border-ink aria-pressed:border-ink aria-pressed:bg-ink aria-pressed:text-white">
                  {PRESET_MATCHUPS[preset.id] ?? preset.name}
                </button>
              )) ?? <Skeleton className="h-7 w-full max-w-sm rounded-full" />}
            </div>}
          <div className="grid grid-cols-2 items-end gap-2 border-t border-hair pt-2 sm:flex sm:flex-wrap">
            {xi && SIDES.map((side, i) => {
              const name = i === 0 ? xi.team1_name : xi.team2_name;
              const opponent = i === 0 ? xi.team2_name : xi.team1_name;
              return <Field key={side} label={i === 0 ? "Team A" : "Team B"} className="sm:w-36">
                <Select value={name} onChange={(team) => setFranchise(side, team)}
                  options={[...new Set([name, ...franchises])].filter((team) => team !== opponent)
                    .map((team) => ({ value: team, label: team === name ? shortFranchise(team) : team }))} />
              </Field>;
            })}
            <Field label="Venue" className="sm:w-40"><Select value={venue} onChange={setVenue} options={venues} placeholder="Choose a ground" /></Field>
            <Field label="Era" className="sm:w-40"><Select value={era} onChange={(value) => setEra(value as SimulationEra)} options={ERA_OPTIONS} /></Field>
            <div className="col-span-2 flex flex-wrap gap-1.5">
              <button ref={tacticsButton} type="button" className="cc-action h-9" disabled={!xi} aria-expanded={tacticsOpen} aria-controls={tacticsId}
                onClick={() => setTacticsOpen(!tacticsOpen)}>Tactics <ChevronDown size={14} className={cx(tacticsOpen && "rotate-180")} /></button>
              <button type="button" className="cc-action primary h-9" disabled={!body || matchday.loading} onClick={play}>
                {matchday.loading ? <Loader2 size={14} className="animate-spin" /> : <Play size={14} />} {matchday.loading ? "Playing…" : "Play match"}
              </button>
              <button type="button" className="cc-action h-9" disabled={!body || forecast.loading} onClick={runForecast}>
                {forecast.loading && <Loader2 size={14} className="animate-spin" />} {forecast.loading ? "Running sims…" : "Run 2,000 sims"}
              </button>
            </div>
          </div>
          {xi && !tacticsOpen && <button type="button" aria-controls={tacticsId} aria-expanded={false} onClick={() => setTacticsOpen(true)}
            className="text-left text-xs text-muted hover:text-ink">
            {firstLabel}{summaryName && <> · {summaryName} {summaryOvers.join(", ")}</>} · <strong className="text-ink">Edit tactics</strong>
          </button>}
          {xi && <div id={tacticsId} hidden={!tacticsOpen}>
            {tacticsOpen && <TacticsDrawer xi={xi} plans={plans} first={first} setFirst={setFirst} setPlan={setPlan} bowlingPlan={bowlingPlan}
              names={knownNames} onClose={() => { setTacticsOpen(false); tacticsButton.current?.focus(); }}
              onEdit={(side, next, name) => {
                if (side === "team1") setCustomApplied(false);
                setPresetId(null);
                setXi(next);
                if (name) setNames((previous) => ({ ...previous, [name.id]: name.label }));
              }} />}
          </div>}
        </div>
      </Card>
      {changed && <div role="status" className="rounded-lg border border-amber/30 bg-amber-soft px-3 py-2 text-sm text-ink">Inputs changed — run again</div>}
      {run?.lens === "match" && matchday.error != null && <ErrorBanner error={matchday.error} onRetry={() => startMatchday(run)} compact />}
      {run && forecast.error != null && <ErrorBanner error={forecast.error} onRetry={() => startForecast(run)} compact />}
      {run && haveResult && <MatchHub key={run.body.seed + "-" + run.key + "-" + initialLens}
        matchday={actual} forecast={projected} forecastLoading={forecast.loading} initialLens={initialLens}
        onPlayAnother={body && !matchday.loading ? play : undefined} onRunForecast={() => startForecast(run)} />}
      {!haveResult && (matchday.loading || forecast.loading || presets.loading || (handoff && !xi && !handoffError)) &&
        <Card><Skeleton className="mb-2 h-8 w-3/4" /><Skeleton className="h-24 w-full" /></Card>}
    </div>
  );
}



const OVER_GROUPS = [
  { name: "Powerplay", from: 0, to: 6 }, { name: "Middle", from: 6, to: 15 }, { name: "Death", from: 15, to: 20 },
];

function TacticsDrawer({ xi, plans, first, setFirst, setPlan, bowlingPlan, onEdit, onClose, names }: {
  xi: XI; plans: Plans; first: SimulationBattingOrder; setFirst: (value: SimulationBattingOrder) => void;
  setPlan: (side: SimulationSide, plan: string[] | null) => void; bowlingPlan: (side: SimulationSide) => { overs: string[]; provisional: boolean };
  onEdit: (side: SimulationSide, next: XI, name?: { id: string; label: string }) => void; onClose: () => void;
  names: Record<string, string>;
}) {
  const id = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  const swapRef = useRef<HTMLButtonElement | null>(null);
  const overRef = useRef<HTMLButtonElement | null>(null);
  const [side, setSide] = useState<SimulationSide>("team1");
  const [swap, setSwap] = useState<number | null>(null);
  const [over, setOver] = useState<number | null>(null);
  const [warning, setWarning] = useState("");
  const name = (player: string) => names[player] ?? "Player " + player;
  const team1Label = shortFranchise(xi.team1_name);
  const team2Label = shortFranchise(xi.team2_name);
  const batKey = side === "team1" ? "team1_batters" : "team2_batters";
  const bowlKey = side === "team1" ? "team1_bowlers" : "team2_bowlers";
  const batters = xi[batKey];
  const bowlers = xi[bowlKey];
  const { overs: plan, provisional } = bowlingPlan(side);
  useEffect(() => heading.current?.focus(), []);
  const changeSide = (value: SimulationSide) => {
    setSide(value);
    setSwap(null);
    setOver(null);
    setWarning("");
  };
  const move = (from: number, to: number) => {
    const next = [...batters];
    [next[from], next[to]] = [next[to], next[from]];
    setSwap(null);
    onEdit(side, { ...xi, [batKey]: next });
  };
  const replace = (index: number, player: { id: string; label: string }) => {
    if (player.id !== batters[index] && batters.includes(player.id)) {
      setWarning(player.label + " is already in this batting order.");
      return;
    }
    const outgoing = batters[index];
    const next = { ...xi, [batKey]: batters.map((id, slot) => slot === index ? player.id : id) };
    if (bowlers.includes(outgoing) && !bowlers.includes(player.id)) {
      next[bowlKey] = bowlers.map((id) => id === outgoing ? player.id : id);
      if (plans[side]) setPlan(side, plan.map((id) => id === outgoing ? player.id : id));
    }
    onEdit(side, next, player);
    setSwap(null);
    setWarning("");
    swapRef.current?.focus();
  };
  const finishOver = (next: string[]) => {
    setPlan(side, next);
    setOver(null);
    overRef.current?.focus();
  };

  return (
    <section aria-labelledby={id + "-title"} className="mt-2 space-y-3 rounded-lg border border-hair bg-chalk p-2.5 sm:p-3"
      onKeyDown={(event) => {
        if (event.key !== "Escape" || event.target instanceof HTMLInputElement) return;
        if (over !== null) { setOver(null); overRef.current?.focus(); }
        else if (swap !== null) { setSwap(null); swapRef.current?.focus(); }
        else onClose();
      }}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id={id + "-title"} ref={heading} tabIndex={-1} className="font-bold text-ink">Pre-match tactics</h3>
        <button type="button" className="cc-action" onClick={onClose}>Close tactics</button>
      </div>
      <Field label="Toss / batting order" className="max-w-xs">
        <Select value={first} onChange={(value) => setFirst(value as SimulationBattingOrder)} options={[
          { value: "team1", label: team1Label + " bats first" }, { value: "team2", label: team2Label + " bats first" },
          { value: "random", label: "50/50 Coin Flip" },
        ]} />
      </Field>
      <div className="border-b border-hair">
        <HubTabs id={id} label="Tactics team" value={side} onChange={changeSide} options={[
          { value: "team1", label: "Team A · " + team1Label },
          { value: "team2", label: "Team B · " + team2Label },
        ]} />
      </div>
      <div id={id + "-panel"} role="tabpanel" aria-labelledby={id + "-" + side} className="grid min-w-0 gap-3 lg:grid-cols-2">
        <div className="min-w-0">
          <h4 className="mb-1 text-sm font-bold">Batting order</h4>
          <ol className="divide-y divide-hair rounded-md border border-hair bg-paper px-2">
            {batters.map((player, i) => (
              <li key={i} className="py-1">
                <div className="grid grid-cols-[1.45rem_minmax(0,1fr)_auto] items-center gap-1">
                  <span className="num text-xs text-muted">{i + 1}</span><span className="break-words text-xs font-semibold">{name(player)}</span>
                  <div className="flex gap-0.5">
                    <button type="button" className="h-7 w-7 rounded border border-hair hover:border-ink disabled:opacity-35" aria-label={"Move " + name(player) + " up"} disabled={i === 0}
                      onClick={() => move(i, i - 1)}>↑</button>
                    <button type="button" className="h-7 w-7 rounded border border-hair hover:border-ink disabled:opacity-35" aria-label={"Move " + name(player) + " down"} disabled={i === batters.length - 1}
                      onClick={() => move(i, i + 1)}>↓</button>
                    <button type="button" className="h-7 rounded border border-hair px-1.5 text-xs font-semibold hover:border-ink"
                      aria-label={"Swap " + name(player)} aria-expanded={swap === i} onClick={(event) => {
                        swapRef.current = event.currentTarget;
                        setSwap(swap === i ? null : i);
                        setWarning("");
                      }}>Swap</button>
                  </div>
                </div>
                {swap === i && <div className="mt-1 pl-6">
                  <SearchCombobox autoFocus include={["players"]} placeholder="Find a replacement player" onSelect={(hit) => {
                    if (hit.kind === "player") replace(i, { id: hit.player.player_id, label: hit.player.full_name || hit.player.name });
                  }} />
                  {warning && <p role="alert" className="mt-1 text-xs text-crimson">{warning}</p>}
                </div>}
              </li>
            ))}
          </ol>
        </div>
        <div className="min-w-0">
          <div className="mb-1 flex flex-wrap items-center justify-between gap-1">
            <h4 className="text-sm font-bold">20-over bowling plan</h4>
            <button type="button" className="cc-action" disabled={!plans[side]} onClick={() => { setPlan(side, null); setOver(null); }}>Auto plan</button>
          </div>
          {provisional && <p className="mb-1.5 text-xs text-muted">Suggested rotation. Auto plan is calculated when you play.</p>}
          <div className="space-y-2 rounded-md border border-hair bg-paper p-2">
            {OVER_GROUPS.map((group) => (
              <div key={group.name}>
                <h5 className="mb-1 text-xs font-semibold text-ink-soft">{group.name} · {group.from + 1}–{group.to}</h5>
                <div className="grid grid-cols-3 gap-1 sm:grid-cols-5">
                  {plan.slice(group.from, group.to).map((player, offset) => {
                    const index = group.from + offset;
                    return <button key={index} type="button" aria-label={"Over " + (index + 1) + ", " + name(player)}
                      aria-expanded={over === index} onClick={(event) => { overRef.current = event.currentTarget; setOver(over === index ? null : index); }}
                      className="min-w-0 rounded border border-hair bg-chalk px-1 py-1 text-left text-[10px] hover:border-ink aria-expanded:border-ink aria-expanded:bg-ink aria-expanded:text-white">
                      <span className="num font-semibold">{index + 1}</span> <span className="block truncate">{names[player]?.split(" ").at(-1) ?? player}</span>
                    </button>;
                  })}
                </div>
                {over !== null && over >= group.from && over < group.to && <OverEditor plan={plan} over={over} bowlers={bowlers} name={name} onPick={finishOver} />}
              </div>
            ))}
          </div>
        </div>
      </div>
    </section>
  );
}

function OverEditor({ plan, over, bowlers, name, onPick }: {
  plan: string[]; over: number; bowlers: string[]; name: (id: string) => string; onPick: (plan: string[]) => void;
}) {
  const swaps = plan.flatMap((player, index) => {
    if (player === plan[over]) return [];
    const next = [...plan];
    [next[index], next[over]] = [next[over], next[index]];
    return next.some((id, i) => id === next[i - 1]) ? [] : [{ index, next }];
  });
  return (
    <div className="mt-1.5 space-y-1 rounded-md border border-hair bg-chalk p-2">
      <p className="text-xs font-bold">Bowler for over {over + 1}</p>
      <div className="grid gap-1 sm:grid-cols-2">
        {bowlers.map((player) => {
          const count = plan.filter((id) => id === player).length;
          const current = player === plan[over];
          const adjacent = player === plan[over - 1] || player === plan[over + 1];
          return <button key={player} type="button" className="rounded border border-hair px-1.5 py-1 text-left text-xs enabled:hover:border-ink disabled:text-muted"
            disabled={current || count >= 4 || adjacent} onClick={() => onPick(plan.map((id, i) => i === over ? player : id))}>
            <strong>{name(player)}</strong> <span className="num">{count}/4 overs</span>{current ? " · Current" : adjacent ? " · Adjacent" : ""}
          </button>;
        })}
      </div>
      {swaps.length > 0 && <Field label="Or swap with another over">
        <Select value="" placeholder="Choose a legal swap" onChange={(value) => {
          const choice = swaps.find(({ index }) => String(index) === value);
          if (choice) onPick(choice.next);
        }} options={swaps.map(({ index }) => ({ value: String(index), label: (index + 1) + " · " + name(plan[index]) }))} />
      </Field>}
    </div>
  );
}

// ============================================================ Mode B: entry-point optimizer


function EntryPointOptimizer({ initialBatter, visible }: { initialBatter: string | null; visible: boolean }) {
  const meta = useMeta();
  const [batter, setBatterState] = useState<{ id: string; name: string | null } | null>(() => {
    if (!initialBatter) return null;
    return { id: initialBatter, name: QUICK_PICKS.find((q) => q.id === initialBatter)?.name ?? null };
  });
  const [venue, setVenue] = useState("Wankhede Stadium, Mumbai");
  const { defaultEra } = usePrefs();
  const [selectedEra, setEra] = useState<SimulationEra | null>(null);
  const era = selectedEra ?? defaultEra;
  const [innings, setInnings] = useState<InningsNum>(1);
  const opt = useRunner<EntryPointResponse>();

  const venues = useMemo(() => {
    const set = new Set<string>(meta?.grounds ?? []);
    set.add(venue);
    return [...set].sort().map((v) => ({ value: v, label: shortVenue(v) }));
  }, [meta, venue]);

  const runFor = useCallback(
    (id: string, v: string, e: SimulationEra, inn: InningsNum) => opt.run((s) => api.optimizeEntryPoint({ batter_id: id, venue_canonical: v, era: e, innings: inn, n_sims: 1000, seed: SEED }, s)),
    [opt.run],
  );

  const setBatter = (b: { id: string; name: string | null } | null) => {
    setBatterState(b);
    const query = Object.fromEntries(parseHash(window.location.hash).query);
    delete query.player;
    window.history.replaceState(null, "", href("simulator", [], { ...query, mode: MODE_QUERY.entry, batter: b?.id }));
    if (b) runFor(b.id, venue, era, innings);
  };

  // A deep link from a player profile runs straight away.
  const booted = useRef(false);
  useEffect(() => {
    if (!batter || booted.current) return;
    const start = window.setTimeout(() => {
      booted.current = true;
      runFor(batter.id, venue, era, innings);
    }, 0);
    return () => window.clearTimeout(start);
  }, [batter, venue, era, innings, runFor]);

  // Results carry the full name, which fills in the chip for deep-linked ids.
  const d = opt.data;
  useEffect(() => {
    if (d && batter && d.player_id === batter.id && !batter.name) setBatterState({ id: batter.id, name: d.full_name });
  }, [d, batter]);

  return (
    <div className="space-y-5">
      <Card>
        <div className="grid gap-3 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)_minmax(0,1fr)_auto] lg:items-end">
          <Field label="Batter">
            <SearchCombobox
              placeholder="Search any IPL batter…"
              include={["players"]}
              selectedLabel={batter ? (batter.name ?? "Loading…") : null}
              onClear={() => setBatter(null)}
              onSelect={(hit) => hit.kind === "player" && setBatter({ id: hit.player.player_id, name: hit.player.full_name })}
            />
          </Field>
          <Field label="Venue">
            <Select value={venue} onChange={setVenue} options={venues} />
          </Field>
          <Field label="Era">
            <Select value={era} onChange={(v) => setEra(v as SimulationEra)} options={ERA_OPTIONS} />
          </Field>
          <Field label="Innings">
            <Segmented
              value={innings}
              onChange={setInnings}
              options={[
                { value: 1 as InningsNum, label: "Setting" },
                { value: 2 as InningsNum, label: "Chasing" },
              ]}
            />
          </Field>
        </div>
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <span className="text-[11px] font-semibold uppercase tracking-wider text-muted">Try</span>
          {QUICK_PICKS.map((q) => (
            <button
              key={q.id}
              onClick={() => setBatter({ id: q.id, name: q.name })}
              className={cx(
                "rounded-full border px-3 py-1 text-[12px] font-semibold transition-colors",
                batter?.id === q.id ? "border-ink bg-ink text-white" : "border-hair bg-paper text-ink-soft hover:border-slate-300",
              )}
            >
              {q.name}
            </button>
          ))}
          <button
            disabled={!batter || opt.loading}
            onClick={() => batter && runFor(batter.id, venue, era, innings)}
            className="ml-auto inline-flex h-[36px] items-center gap-2 rounded-lg bg-turf px-5 text-[13px] font-bold text-white shadow-sm hover:bg-turf/90 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {opt.loading ? <Loader2 size={15} className="animate-spin" /> : <Play size={15} />}
            {opt.loading ? "Optimizing…" : "Find best entry"}
          </button>
        </div>
      </Card>

      {opt.error != null && <ErrorBanner error={opt.error} onRetry={() => batter && runFor(batter.id, venue, era, innings)} />}

      {d ? (
        <div className={cx("space-y-5 transition-opacity", opt.loading && "opacity-60")}>
          {visible && <EntryResults d={d} />}
        </div>
      ) : opt.loading ? (
        <Card><Skeleton className="mb-2 h-8 w-3/4" /><Skeleton className="h-24 w-full" /></Card>
      ) : (
        !opt.error && (
          <Card>
            <EmptyState icon={<Crosshair size={22} />} title="Pick a batter" hint="The optimizer drops them into a typical innings at every second over from 1 to 17 and measures how many extra runs the team makes." />
          </Card>
        )
      )}
    </div>
  );
}

function EntryResults({ d }: { d: EntryPointResponse }) {
  const curve = [...d.curve].sort((a, b) => a.entry_over - b.entry_over);
  const best = curve.find((c) => c.entry_over === d.optimal_entry_over);
  // ErrorBar wants offsets from the bar top, not absolute bounds.
  const data = curve.map((c) => ({ ...c, err: [c.expected_team_runs_added - c.runs_added_ci[0], c.runs_added_ci[1] - c.expected_team_runs_added] }));
  const cols: Column<EntryPointCurvePoint>[] = [
    { key: "ov", label: "Entry over", sortValue: (r) => r.entry_over, render: (r) => <span className={cx("num font-semibold", r.entry_over === d.optimal_entry_over && "text-turf")}>{r.entry_over}{r.entry_over === d.optimal_entry_over && " ★"}</span> },
    { key: "ph", label: "Phase", sortValue: (r) => r.phase, render: (r) => r.phase },
    { key: "add", label: "Team runs added", align: "right", sortValue: (r) => r.expected_team_runs_added, render: (r) => <span className="font-semibold">{fmtNum(r.expected_team_runs_added, 1)}</span> },
    { key: "runs", label: "Batter runs", align: "right", sortValue: (r) => r.expected_batter_runs, render: (r) => fmtNum(r.expected_batter_runs, 1) },
    { key: "sr", label: "Batter SR", align: "right", sortValue: (r) => r.expected_batter_sr, render: (r) => fmtNum(r.expected_batter_sr, 1) },
    { key: "bnd", label: "Boundary %", align: "right", sortValue: (r) => r.expected_boundary_pct, render: (r) => fmtPct(r.expected_boundary_pct, 1) },
    { key: "out", label: "Dismissal", align: "right", sortValue: (r) => r.dismissal_prob, render: (r) => fmtProb(r.dismissal_prob, 0) },
  ];

  return (
    <>
      <Card className="profile-header relative overflow-hidden">

        <div className="relative grid gap-5 md:grid-cols-[auto_1fr] md:items-center">
          <div className="text-center md:border-r md:border-hair md:pr-8">
            <div className="eyebrow">Best entry</div>
            <div className="num mt-1 text-[56px] font-extrabold leading-none text-ink">
              <span className="text-[22px] font-bold text-muted">Over </span>
              {d.optimal_entry_over}
            </div>
            <Pill tone="turf" className="mt-2">{d.optimal_window_label}</Pill>
          </div>
          <div>
            <div className="flex flex-wrap items-center gap-1.5 text-[12px] text-muted">
              <span className="text-[15px] font-bold text-ink">{d.full_name}</span>· {shortVenue(d.venue_canonical)} · {d.innings === 1 ? "Setting" : "Chasing"} · <Pill>{ERA_SHORT[d.era]}</Pill>
            </div>
            <p className="mt-2 flex gap-2 text-[14px] leading-relaxed text-ink-soft">
              <Sparkles size={16} className="mt-0.5 shrink-0 text-turf" />
              {d.insight}
            </p>
            {best && (
              <div className="mt-3 grid grid-cols-3 gap-4">
                <Stat label="Team runs added" value={fmtNum(best.expected_team_runs_added, 1)} accent="turf" />
                <Stat label="Batter runs" value={fmtNum(best.expected_batter_runs, 1)} sub={`SR ${fmtNum(best.expected_batter_sr, 1)}`} />
                <Stat label="Dismissal" value={fmtProb(best.dismissal_prob, 0)} />
              </div>
            )}
          </div>
        </div>
      </Card>

      <Card>
        <SectionTitle
          title="Team runs added by entry over"
          subtitle="Extra runs the team scores with this batter walking in at that over instead of a league-average batter in the same slot. The whisker is a 95% confidence interval on that average."
          right={<ChartLegend items={[{ label: "Best entry", color: C.turf }, { label: "Other overs", color: C.turfLight }]} />}
        />
        <ResponsiveContainer width="100%" height={280}>
          <ComposedChart data={data} margin={{ top: 12, right: 8, bottom: 0, left: 4 }}>
            <CartesianGrid vertical={false} stroke={C.grid} />
            <XAxis dataKey="entry_over" {...axisProps} tickFormatter={(v) => `Ov ${v}`} />
            <YAxis {...axisProps} width="auto" />
            <ReferenceLine y={0} stroke={C.baseline} />
            <Tooltip
              {...tooltipProps}
              labelFormatter={(l) => `Entering in over ${l}`}
              formatter={(v) => [fmtNum(Number(v), 1), "Team runs added"]}
            />
            <Bar dataKey="expected_team_runs_added" radius={[5, 5, 0, 0]} barSize={36} isAnimationActive={false}>
              {data.map((c) => (
                <Cell key={c.entry_over} fill={c.entry_over === d.optimal_entry_over ? C.turf : C.turfLight} fillOpacity={c.entry_over === d.optimal_entry_over ? 1 : 0.55} />
              ))}
              <ErrorBar dataKey="err" width={6} stroke={C.inkSoft} strokeWidth={1.25} />
            </Bar>
          </ComposedChart>
        </ResponsiveContainer>
      </Card>

      <Card>
        <SectionTitle title="Entry curve in detail" subtitle="Each row is the same batter dropped in at a different over, averaged over the simulations." />
        <DataTable rows={curve} columns={cols} rowKey={(r) => String(r.entry_over)} dense />
      </Card>
    </>
  );
}
