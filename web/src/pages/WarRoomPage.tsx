import { useEffect, useId, useMemo, useRef, useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, ComposedChart, Legend, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ArrowUpRight, History, LoaderCircle, Shield, Sparkles } from "lucide-react";
import { useMeta } from "../components/Filters";
import { ImpactSubSkips } from "../components/ImpactSubSkips";
import { shortFranchise } from "../components/MatchHub";
import { ReadStrip } from "../components/ReadStrip";
import { SearchCombobox, type SearchHit } from "../components/SearchCombobox";
import { ReplayFinish, ScenarioSimulator } from "../components/ScenarioSimulator";
import { C, Card, DataTable, EmptyState, ErrorBanner, Field, PageHeader, Pill, SectionTitle, Segmented, Select, Skeleton, SkeletonRows, axisProps, cx, inputCls, tooltipProps, type Column } from "../components/ui";
import { api } from "../lib/api";
import { cricketScore, fmtCount, fmtInt, fmtNum, fmtPct, fmtProb, fmtSigned, isNum, shortVenue } from "../lib/format";
import { useAsync, useRunner } from "../lib/hooks";
import { usePrefs } from "../lib/prefs";
import { href, navigate, parseHash, replaceRoute, type Route } from "../lib/router";
import type { BowlerRecommendation, DefaultSquad, ImpactSubHistoryRow, ImpactSubResponse, InningsNum, JevChip, JevScenarioResponse, PlayerAwareWinProbRequest, RecommendBowlerRequest, RecommendBowlerResponse, ScenarioOverResponse, SimulationEra, WarRoomState, WinProbRequest } from "../types/api";
import { SQUAD_SEASON_OPTIONS, useSimulatorSquads } from "./SimulatorPage";

type MatchControls = {
  innings: InningsNum;
  overs: string;
  balls: string;
  runs: string;
  wickets: string;
  target: string;
  venue: string;
  battingTeam: string;
  bowlingTeam: string;
  battingSeason: string;
  bowlingSeason: string;
};

const DEFAULT_MATCH: MatchControls = {
  innings: 1, overs: "15", balls: "0", runs: "120", wickets: "3", target: "",
  venue: "Wankhede Stadium, Mumbai", battingTeam: "Royal Challengers Bengaluru", bowlingTeam: "Mumbai Indians",
  battingSeason: "2026", bowlingSeason: "2026",
};
const TACTICAL_PRESETS = [
  { label: "Chase 48 off 24 at Wankhede · Kohli vs MI", venue: DEFAULT_MATCH.venue, innings: 2, over: 16, runs: 152, wickets: 5, target: 200,
    batting_team: "Royal Challengers Bengaluru", bowling_team: "Mumbai Indians", batter: "ba607b88", batter_name: "Virat Kohli",
    partner: "c740ea83", partner_name: "Rajat Patidar",
    candidates: "462411b3:Jasprit Bumrah,a818c1be:Trent Boult,e4a0deae:Mitchell Santner,23eeb873:Deepak Chahar" },
  { label: "MI 2020 chasing 45 off 24 vs CSK 2018", venue: DEFAULT_MATCH.venue, innings: 2, over: 16, runs: 136, wickets: 4, target: 181,
    batting_team: "Mumbai Indians", bowling_team: "Chennai Super Kings", batting_season: "2020", bowling_season: "2018" },
  { label: "Chepauk middle-overs squeeze", venue: "M. A. Chidambaram Stadium, Chennai", innings: 1, over: 10, runs: 84, wickets: 2,
    batting_team: "Royal Challengers Bengaluru", bowling_team: "Chennai Super Kings", batter: "ba607b88", batter_name: "Virat Kohli",
    partner: "c740ea83", partner_name: "Rajat Patidar",
    candidates: "efc04be7:Noor Ahmad,2ed569a0:Rahul Chahar,fcc21ace:Anshul Kamboj,765a4731:Mukesh Choudhary,59559bc2:Jamie Overton" },
  { label: "Chinnaswamy 18th-over defend", venue: "M. Chinnaswamy Stadium, Bengaluru", innings: 2, over: 17, runs: 152, wickets: 4, target: 190,
    batting_team: "Mumbai Indians", bowling_team: "Royal Challengers Bengaluru", batter: "740742ef", batter_name: "Rohit Sharma",
    partner: "271f83cd", partner_name: "Suryakumar Yadav",
    candidates: "03806cf8:Josh Hazlewood,2e81a32d:Bhuvneshwar Kumar,5b8c830e:Krunal Pandya,7210d461:Yash Dayal,9440ef41:Suyash Sharma" },
];
const IMPACT_SUB_PRESETS = [
  { label: "Impact Sub · Early collapse", mode: "impact-sub", side: "batting", venue: DEFAULT_MATCH.venue, innings: 1, over: 5, runs: 35, wickets: 3,
    batting_team: "Mumbai Indians", bowling_team: "Kolkata Knight Riders" },
  { label: "Impact Sub · Defend 175", mode: "impact-sub", side: "bowling", venue: "M. A. Chidambaram Stadium, Chennai", innings: 2, over: 16, runs: 138, wickets: 4, target: 176,
    batting_team: "Royal Challengers Bengaluru", bowling_team: "Chennai Super Kings" },
];

function usePresetRun(armed: boolean, ready: boolean, run: () => void) {
  const started = useRef(false);
  useEffect(() => {
    if (!armed || !ready || started.current) return;
    const timer = window.setTimeout(() => { started.current = true; run(); }, 0);
    return () => window.clearTimeout(timer);
  }, [armed, ready, run]);
}

const pct = (v: number | null | undefined, digits = 0) => fmtProb(v, digits);
const pts = (v: number) => fmtSigned(v * 100, 1, " pp");

function integer(value: unknown, min: number, max: number) {
  if (typeof value !== "number" && (typeof value !== "string" || !/^\d+$/.test(value))) return null;
  const number = Number(value);
  return Number.isInteger(number) && number >= min && number <= max ? number : null;
}

function parseOver(value: unknown) {
  const match = /^(\d{1,2})(?:\.([0-5])0*)?$/.exec(String(value ?? ""));
  if (!match) return null;
  const overs = Number(match[1]);
  const balls = Number(match[2] ?? 0);
  return overs * 6 + balls <= 120 ? { overs: String(overs), balls: String(balls) } : null;
}

function matchControls(query: URLSearchParams): MatchControls {
  const season = (key: string) => SQUAD_SEASON_OPTIONS.find(option => option.value === query.get(key))?.value ?? "2026";
  const phase = query.get("phase")?.toLowerCase();
  const opening = phase === "powerplay" ? { overs: "3", runs: "26", wickets: "0" }
    : phase === "middle" ? { overs: "10", runs: "82", wickets: "2" }
    : phase === "death" ? { overs: "16", runs: "133", wickets: "4" } : {};
  const defaults = { ...DEFAULT_MATCH, ...opening };
  return {
    ...defaults,
    ...(parseOver(query.get("over")) ?? {}),
    innings: query.get("innings") === "2" ? 2 : 1,
    runs: String(integer(query.get("runs"), 0, 400) ?? defaults.runs),
    wickets: String(integer(query.get("wickets"), 0, 10) ?? defaults.wickets),
    target: String(integer(query.get("target"), 1, 400) ?? (query.get("innings") === "2" && query.has("batter") && !query.has("runs") ? 186 : "")),
    venue: query.get("venue") || DEFAULT_MATCH.venue,
    battingTeam: query.get("batting_team") ?? DEFAULT_MATCH.battingTeam,
    bowlingTeam: query.get("bowling_team") ?? DEFAULT_MATCH.bowlingTeam,
    battingSeason: season("batting_season"),
    bowlingSeason: season("bowling_season"),
  };
}

function scoreboard(state: MatchControls): WinProbRequest | null {
  const overs = integer(state.overs, 0, 20);
  const balls = integer(state.balls, 0, 5);
  const runs = integer(state.runs, 0, 400);
  const wickets = integer(state.wickets, 0, 10);
  const target = state.innings === 2 ? integer(state.target, 1, 400) : null;
  if (!state.venue || overs === null || balls === null || overs * 6 + balls > 120 || runs === null || wickets === null || (state.innings === 2 && target === null)) return null;
  return { innings: state.innings, over: overs + balls / 10, runs, wickets, target, venue_canonical: state.venue };
}

export default function WarRoomPage({ route }: { route?: Route } = {}) {
  // History replacements save edits in place. A navigation starts a new scenario.
  const [entry, setEntry] = useState(() => route ?? parseHash(window.location.hash));
  const [presetRuns, setPresetRuns] = useState(0);
  useEffect(() => {
    const read = () => setEntry(parseHash(window.location.hash));
    window.addEventListener("hashchange", read);
    return () => window.removeEventListener("hashchange", read);
  }, []);
  const { query } = entry;
  const matchId = query.get("match_id");
  const innings = query.get("innings");
  const over = query.get("over");
  const playerHandoff = !matchId && !!(query.get("batter") || query.get("bowler")) && query.get("simulated") !== "1";
  const latest = SQUAD_SEASON_OPTIONS.find(option => option.value === query.get("season_to"))?.value ?? "2026";
  const battingYear = query.get("batting_season") ?? latest;
  const bowlingYear = query.get("bowling_season") ?? latest;
  const battingClubs = useSimulatorSquads(battingYear, playerHandoff);
  const bowlingClubs = useSimulatorSquads(bowlingYear, playerHandoff && bowlingYear !== battingYear);
  const battingData = battingClubs.data;
  const bowlingData = bowlingYear === battingYear ? battingData : bowlingClubs.data;
  const opened = new URLSearchParams(query);
  if (playerHandoff && battingData && bowlingData) {
    const battingTeams = Object.values(battingData.squads);
    const bowlingTeams = Object.values(bowlingData.squads);
    const clubOf = (squads: DefaultSquad[], id: string | null) => squads.find(squad => squadHas(squad, id))?.team;
    const bowling = query.get("bowling_team") ?? clubOf(bowlingTeams, query.get("bowler")) ?? DEFAULT_MATCH.bowlingTeam;
    const batting = query.get("batting_team") ?? clubOf(battingTeams, query.get("batter")) ?? DEFAULT_MATCH.battingTeam;
    opened.set("bowling_team", bowling);
    opened.set("batting_team", batting === bowling && !query.has("batting_team")
      ? battingTeams.find(squad => squad.team !== bowling)?.team ?? batting : batting);
    opened.set("batting_season", battingYear);
    opened.set("bowling_season", bowlingYear);
  }
  const state = useAsync(signal => api.warRoomState(matchId!, innings!, over!, signal),
    `war-room-state:${matchId}:${innings}:${over}`, !!(matchId && innings && over), 30 * 60_000);
  const recorded = state.data?.match_id === matchId && String(state.data?.innings) === innings && String(state.data?.over) === over ? state.data : null;
  const exitReplay = () => {
    const mode = parseHash(window.location.hash).query.get("mode");
    navigate("war-room", [], { mode });
  };
  return <div className="space-y-3">
    <PageHeader eyebrow="War Room" title="Tactical War Room" subtitle="Set the match state once to check live odds, plan the next over or evaluate an Impact Sub." compact />
    {matchId && !recorded ? <Card>
      {!innings || !over ? <p>Choose a regulation innings and over to replay.</p>
        : state.error != null ? <ErrorBanner error={state.error} onRetry={state.reload} compact />
        : <Skeleton className="h-16 w-full" />}
      <button type="button" className="cc-action mt-2" onClick={exitReplay}>Exit replay</button>
    </Card> : playerHandoff && (!battingData || !bowlingData) && !battingClubs.error && !bowlingClubs.error ? <Skeleton className="h-32 w-full" />
      : <WarRoom key={`${presetRuns}:${query}`} query={opened} recorded={recorded} exitReplay={exitReplay}
      onRepeatPreset={() => setPresetRuns(count => count + 1)} />}
  </div>;
}

function WarRoom({ query, recorded, onRepeatPreset, exitReplay }: {
  query: URLSearchParams; recorded: WarRoomState | null; onRepeatPreset: () => void; exitReplay: () => void;
}) {
  const meta = useMeta();
  const initial = useMemo(() => recorded ? recordedControls(recorded) : matchControls(query), [query, recorded]);
  const [state, setState] = useState(() => {
    if (!recorded || !query.has("live_over")) return initial;
    const continued = new URLSearchParams(query);
    for (const key of ["over", "runs", "wickets", "innings", "target", "venue"]) {
      const value = query.get(`live_${key}`);
      if (value !== null) continued.set(key, value);
    }
    return matchControls(continued);
  });
  const [captain, setCaptain] = useState<CaptainDraft>(() => {
    const saved = readCaptain(query.get("captain"));
    return saved ?? (recorded ? recordedCaptain(recorded) : {});
  });
  const battingSquads = useSimulatorSquads(state.battingSeason);
  const bowlingSquads = useSimulatorSquads(state.bowlingSeason);
  const [scenarioStart, setScenarioStart] = useState<{ match: MatchControls; captain: CaptainDraft } | null>(null);
  const [lastOverStart, setLastOverStart] = useState<{ match: MatchControls; captain: CaptainDraft } | null>(null);
  const [replayVersion, setReplayVersion] = useState(0);
  const [appliedSummary, setAppliedSummary] = useState<string | null>(() => query.get("applied"));
  const [swapSlot, setSwapSlot] = useState<number | null>(null);
  const { defaultEra } = usePrefs();
  const [view, setView] = useState<"bowler" | "impact-sub">(query.get("mode") === "impact-sub" ? "impact-sub" : "bowler");
  const persist = (match: MatchControls, draft: CaptainDraft | null = null, applied: string | null = null, restoring = false) => {
    const params = Object.fromEntries(parseHash(window.location.hash).query);
    const board = { over: `${match.overs}.${match.balls}`, innings: match.innings, runs: match.runs,
      wickets: match.wickets, target: match.target, venue: match.venue };
    const boardParams = recorded ? Object.fromEntries(Object.entries(board).map(([key, value]) => [`live_${key}`, restoring ? null : value])) : board;
    replaceRoute("war-room", [], { ...params, ...boardParams, batting_season: match.battingSeason, bowling_season: match.bowlingSeason,
      batting_team: match.battingTeam, bowling_team: match.bowlingTeam, mode: view === "impact-sub" ? view : null,
      captain: draft ? JSON.stringify(draft) : null, applied });
  };
  const patch = (value: Partial<MatchControls>) => {
    setAppliedSummary(null);
    const next = { ...state, ...value };
    const draft = { ...captain };
    if (next.battingTeam !== state.battingTeam || next.battingSeason !== state.battingSeason) {
      delete draft.striker; delete draft.partner; delete draft.dugout;
    }
    if (next.bowlingTeam !== state.bowlingTeam || next.bowlingSeason !== state.bowlingSeason) {
      delete draft.attack; delete draft.next; delete draft.last;
    }
    setCaptain(draft);
    setState(next);
    persist(next, Object.keys(draft).length ? draft : null);
  };
  const groundOptions = [...new Set([state.venue, ...(meta?.grounds ?? []), DEFAULT_MATCH.venue])].filter(Boolean);
  const battingOptions = Object.keys(battingSquads.data?.squads ?? {}).sort();
  const bowlingOptions = Object.keys(bowlingSquads.data?.squads ?? {}).sort();
  const recordedBatting = !!recorded && state.battingTeam === recorded.batting_team && state.battingSeason === String(recorded.season);
  const recordedBowling = !!recorded && state.bowlingTeam === recorded.bowling_team && state.bowlingSeason === String(recorded.season);
  const battingSquad = battingSquads.data?.squads[state.battingTeam];
  const bowlingSquad = bowlingSquads.data?.squads[state.bowlingTeam];
  const batting = recordedBatting ? replaySquad(recorded, "batting", battingSquad) : battingSquad;
  const bowling = recordedBowling ? replaySquad(recorded, "bowling", bowlingSquad) : bowlingSquad;
  const initialBatting = state.battingTeam === initial.battingTeam && state.battingSeason === initial.battingSeason;
  const initialBowling = state.bowlingTeam === initial.bowlingTeam && state.bowlingSeason === initial.bowlingSeason;
  const simulatedBatting = query.get("simulated") === "1" && initialBatting && Boolean(captain.striker && captain.partner);
  const simulatedBowling = query.get("simulated") === "1" && initialBowling && Boolean(captain.attack?.length);
  const sharedPlayers = state.battingSeason !== state.bowlingSeason || state.battingTeam === state.bowlingTeam || simulatedBatting && simulatedBowling;
  const battingName = state.battingTeam || "Batting side";
  const bowlingName = state.bowlingTeam || "Bowling side";
  const squadsReady = (!state.battingTeam || !!batting || simulatedBatting) && (!state.bowlingTeam || !!bowling || simulatedBowling);
  const live = scoreboard(state);
  const active = live && live.over < 20 && live.wickets < 10 && (live.target === null || live.runs < live.target) ? live : null;
  const wickets = live?.wickets ?? 0;
  const remainingOvers = Math.max(1, 20 - Math.floor(live?.over ?? 0));
  const quotaCap = active ? Math.min(4, remainingOvers) : 0;
  const striker = captain.striker === undefined ? (initialBatting && routePlayer(query, "batter")) || squadPlayer(batting, batting?.batting_order[wickets]) : captain.striker;
  const partner = captain.partner === undefined ? (initialBatting && routePlayer(query, "partner"))
    || squadPlayer(batting, batting?.batting_order.filter(id => id !== striker?.id)[wickets]) : captain.partner;
  const atCrease = new Set([striker?.id, partner?.id]);
  const dugout = (captain.dugout ?? (batting?.batting_order ?? []).filter(id => !atCrease.has(id)).slice(wickets)
    .flatMap(id => squadPlayer(batting, id) ?? [])).filter(player => !atCrease.has(player.id)).slice(0, Math.max(0, 9 - wickets));
  const presetBowlers = initialBowling ? queryBowlers(query) : [];
  const squadBowlers = (bowling?.bowling_options ?? []).flatMap(id => squadPlayer(bowling, id) ?? []);
  const battingIds = new Set([...atCrease, ...dugout.map(player => player.id)]);
  const attack = (captain.attack ?? [...presetBowlers, ...squadBowlers.filter(player => !presetBowlers.some(preset => preset.id === player.id))]
    .filter(player => sharedPlayers || !battingIds.has(player.id)).slice(0, MAX_BOWLERS)
    .map((player, index) => ({ ...player, oversLeft: Math.max(1, Math.ceil((remainingOvers + 3 - index) / 5)) })))
    .filter(player => sharedPlayers || !battingIds.has(player.id));
  const quotas = Object.fromEntries(attack.map(player => [player.id, Math.min(quotaCap, player.oversLeft)]));
  const eligible = attack.filter(player => quotas[player.id] > 0 && player.id !== captain.last);
  const nextBowler = eligible.find(player => player.id === (captain.next ?? (initialBowling ? query.get("bowler") : null)));
  const setDraft = (patch: Partial<CaptainDraft>) => setCaptain(current => ({ ...current, ...patch }));
  const pickBatter = (slot: "striker" | "partner", pick: Picked | null) => {
    const other = slot === "striker" ? "partner" : "striker";
    const previous = slot === "striker" ? striker : partner;
    const otherPick = slot === "striker" ? partner : striker;
    if (pick && pick.id === otherPick?.id) setDraft({ [slot]: pick, [other]: previous, dugout });
    else setDraft({ [slot]: pick, dugout: dugout.flatMap(player => player.id === pick?.id ? previous ?? [] : player) });
  };
  const restrictDugout = (player: Picked) => !atCrease.has(player.id) && (sharedPlayers || !attack.some(bowler => bowler.id === player.id));
  const linkedEra = query.get("era");
  const era = recorded ? (recorded.season >= 2023 ? "impact_sub" : "pre_impact_sub")
    : linkedEra === "all_time" || linkedEra === "pre_impact_sub" || linkedEra === "impact_sub" ? linkedEra : defaultEra;
  const scenario = active && squadsReady && (!recorded || recorded.simulation_supported) && striker && partner && striker.id !== partner.id ? {
    ...active, era, allow_shared_players: sharedPlayers, striker_id: striker.id, non_striker_id: partner.id, next_batter_ids: dugout.map(player => player.id),
  } : null;
  const applyOver = ({ end_state: end, bowler_id: bowler }: ScenarioOverResponse) => {
    const names = [striker, partner, ...dugout];
    const find = (id: string | null) => names.find(player => player?.id === id) ?? null;
    const start = { match: state, captain };
    setScenarioStart(current => current ?? start);
    setLastOverStart(start);
    const match = { ...state, ...parseOver(end.over), runs: String(end.runs), wickets: String(end.wickets) };
    const draft = { striker: find(end.striker_id), partner: find(end.non_striker_id),
      dugout: end.next_batter_ids.flatMap(id => find(id) ?? []),
      attack: attack.map(player => ({ ...player, oversLeft: player.oversLeft - Number(player.id === bowler) })),
      last: bowler };
    setState(match);
    setCaptain(draft);
    setAppliedSummary(end.result_summary);
    setReplayVersion(current => current + 1);
    persist(match, draft, end.result_summary);
  };

  const restore = (match: MatchControls, draft: CaptainDraft, restoring = false) => {
    setState(match);
    setCaptain(draft);
    setScenarioStart(null);
    setLastOverStart(null);
    setAppliedSummary(null);
    setSwapSlot(null);
    setReplayVersion(n => n + 1);
    persist(match, restoring ? null : draft, null, restoring);
  };
  const restoreRecorded = recorded ? () => restore(initial, recordedCaptain(recorded), true) : undefined;
  const modified = recorded && (JSON.stringify(state) !== JSON.stringify(initial)
    || JSON.stringify(captain) !== JSON.stringify(recordedCaptain(recorded)));
  const replayLastOver = lastOverStart ? () => restore(lastOverStart.match, lastOverStart.captain) : restoreRecorded;

  return (
    <div className="space-y-3">
      {recorded && <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-turf/20 bg-turf-soft px-3 py-2 text-sm" role="status">
        <div><strong>Replaying IPL {recorded.season} · {recorded.batting_team} vs {recorded.bowling_team} · Start of Over {recorded.over}</strong>
          <p className="text-xs text-ink-soft">Real result · {recorded.real_result_summary}</p>
          {recorded.simulation_unavailable_reason && <p className="text-xs text-crimson">{recorded.simulation_unavailable_reason}</p>}</div>
        <div className="flex flex-wrap gap-2">
          {modified && <Pill tone="amber">Modified from the real match</Pill>}
          <button type="button" className="cc-action" onClick={restoreRecorded}>Restore recorded state</button>
          <button type="button" className="cc-action" onClick={exitReplay}>Exit replay</button>
        </div>
      </div>}
      {recorded && appliedSummary && !active && <ReplayFinish summary={appliedSummary} recordedResult={recorded.real_result_summary}
        onReplay={replayLastOver} onRestore={restoreRecorded} />}
      <TacticalPrompt state={state} grounds={groundOptions} patch={patch} onRepeatPreset={onRepeatPreset} />
      <Card>
        <div className="grid grid-cols-2 items-end gap-3 sm:grid-cols-4 lg:grid-cols-6">
          <Field label="Innings"><Select value={String(state.innings)} onChange={(value) => patch({ innings: value === "2" ? 2 : 1 })} options={[{ value: "1", label: "1st innings" }, { value: "2", label: "2nd innings" }]} /></Field>
          <NumberControl label="Overs" value={state.overs} max={20} onChange={(overs) => patch({ overs, ...(overs === "20" ? { balls: "0" } : {}) })} />
          <NumberControl label="Balls in over" value={state.balls} max={5} disabled={state.overs === "20"} onChange={(balls) => patch({ balls })} />
          <NumberControl label="Runs" value={state.runs} max={400} onChange={(runs) => patch({ runs })} />
          <NumberControl label="Wickets" value={state.wickets} max={10} onChange={(wickets) => patch({ wickets })} />
          <NumberControl label="Target" value={state.innings === 2 ? state.target : ""} min={1} max={400} disabled={state.innings === 1} onChange={(target) => patch({ target })} />
          <Field label="Venue" className="col-span-2">
            <Select value={state.venue} onChange={(venue) => patch({ venue })} options={groundOptions.map((ground) => ({ value: ground, label: shortVenue(ground) }))} />
          </Field>
          <Field label="Batting Season"><Select value={state.battingSeason} options={SQUAD_SEASON_OPTIONS}
            onChange={battingSeason => patch({ battingSeason })} /></Field>
          <Field label="Batting Team" className="min-w-0">
            <Select value={battingOptions.includes(state.battingTeam) || recordedBatting || simulatedBatting ? state.battingTeam : ""}
              onChange={battingTeam => patch({ battingTeam })} options={(recordedBatting || simulatedBatting) && !battingOptions.includes(state.battingTeam) ? [state.battingTeam, ...battingOptions] : battingOptions}
              placeholder={battingSquads.loading ? "Loading squads…" : "Choose a team"} />
          </Field>
          <Field label="Bowling Season"><Select value={state.bowlingSeason} options={SQUAD_SEASON_OPTIONS}
            onChange={bowlingSeason => patch({ bowlingSeason })} /></Field>
          <Field label="Bowling Team" className="min-w-0">
            <Select value={bowlingOptions.includes(state.bowlingTeam) || recordedBowling || simulatedBowling ? state.bowlingTeam : ""}
              onChange={bowlingTeam => patch({ bowlingTeam })} options={(recordedBowling || simulatedBowling) && !bowlingOptions.includes(state.bowlingTeam) ? [state.bowlingTeam, ...bowlingOptions] : bowlingOptions}
              placeholder={bowlingSquads.loading ? "Loading squads…" : "Choose a team"} />
          </Field>
          <button className="cc-action justify-center" type="button" onClick={() => patch({ battingTeam: state.bowlingTeam,
            bowlingTeam: state.battingTeam, battingSeason: state.bowlingSeason, bowlingSeason: state.battingSeason })}>Swap sides</button>
        </div>
        {battingSquads.error != null && <ErrorBanner error={battingSquads.error} onRetry={battingSquads.reload} compact />}
        {bowlingSquads.error != null && battingSquads.error !== bowlingSquads.error && <ErrorBanner error={bowlingSquads.error} onRetry={bowlingSquads.reload} compact />}
      </Card>
      <LiveOdds match={live} ready={squadsReady} battingName={shortFranchise(battingName) + (battingName === bowlingName ? ` ${state.battingSeason}` : "")}
        bowlingName={shortFranchise(bowlingName) + (battingName === bowlingName ? ` ${state.bowlingSeason}` : "")}
        striker={striker} partner={partner} dugout={dugout} quotas={quotas} nextBowler={nextBowler} />
      <Segmented ariaLabel="War Room view" size="sm" value={view} onChange={next => {
        setView(next);
        replaceRoute("war-room", [], { ...Object.fromEntries(parseHash(window.location.hash).query), mode: next === "impact-sub" ? next : null });
      }} options={[
        { value: "bowler", label: "Next-over bowler" }, { value: "impact-sub", label: "Impact Sub" },
      ]} />
      <div hidden={view !== "bowler"} className="space-y-3">
        <Card>
          <SectionTitle icon={<Shield size={16} />} title="Captain controls" />
          {live && <div className="mb-3 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg bg-chalk px-3 py-2 text-xs" aria-label="Live scoreboard">
            <span className="font-semibold">{battingName}</span>
            <strong className="num text-base">{cricketScore(live.runs, live.wickets)}</strong>
            <span className="num text-muted">{state.overs}.{state.balls} overs</span>
            {live.target !== null && <span className="num text-muted">Target {live.target}</span>}
            {active && live.target !== null && <span className="num font-semibold">
              Need {live.target - live.runs} off {120 - Number(state.overs) * 6 - Number(state.balls)}
            </span>}
          </div>}
          <div className="grid min-w-0 gap-5 lg:grid-cols-2">
            <div className="min-w-0 space-y-3">
              <div className="grid min-w-0 gap-2 sm:grid-cols-2">
                {([['striker', 'Striker', striker], ['partner', 'Non-striker', partner]] as const).map(([slot, label, player]) =>
                  <Field key={slot} label={label}><SearchCombobox include={["players"]} placeholder="Choose a batter" selectedLabel={player?.label}
                    onSelect={hit => pickBatter(slot, pickedPlayer(hit))} onClear={() => pickBatter(slot, null)} /></Field>)}
              </div>
              <div>
                <h3 className="mb-1 text-xs font-bold uppercase tracking-wide text-muted">Next batters in</h3>
                <ol className="divide-y divide-hair">
                  {dugout.map((player, index) => <li key={index} className="flex min-w-0 items-center gap-1 py-1.5">
                    <span className="num w-5 shrink-0 text-xs text-muted">{index + 1}</span>
                    <div className="min-w-0 flex-1">{swapSlot === index ? <SearchCombobox include={["players"]} variant="global" autoFocus
                      placeholder={`Replace ${player.label}`} onSelect={hit => {
                        const pick = pickedPlayer(hit);
                        if (pick && restrictDugout(pick)) {
                          setDraft({ dugout: dugout.map((p, i) => i === index ? pick : p.id === pick.id ? player : p) });
                          setSwapSlot(null);
                        }
                      }} /> : <span className="text-sm font-semibold">{player.label}</span>}</div>
                    <button type="button" className="cc-action px-2" onClick={() => setSwapSlot(swapSlot === index ? null : index)}
                      aria-label={swapSlot === index ? "Cancel replacement" : `Replace ${player.label}`}>{swapSlot === index ? "Cancel" : "Replace"}</button>
                    {[-1, 1].map(direction => <button key={direction} type="button" className="cc-action px-2" disabled={!dugout[index + direction]}
                      aria-label={`Move ${player.label} ${direction < 0 ? "up" : "down"}`} onClick={() => {
                        const next = [...dugout]; [next[index], next[index + direction]] = [next[index + direction], next[index]];
                        setDraft({ dugout: next });
                      }}>{direction < 0 ? "↑" : "↓"}</button>)}
                    <button type="button" className="cc-action px-2" aria-label={`Remove ${player.label}`} onClick={() => {
                      setDraft({ dugout: dugout.filter(p => p.id !== player.id) }); setSwapSlot(null);
                    }}>×</button>
                  </li>)}
                </ol>
                {dugout.length < 9 - wickets && <SearchCombobox include={["players"]} variant="global" placeholder="Add next batter"
                  onSelect={hit => { const pick = pickedPlayer(hit); if (pick && restrictDugout(pick) && !dugout.some(p => p.id === pick.id)) setDraft({ dugout: [...dugout, pick] }); }} />}
              </div>
            </div>
            <div className="order-first min-w-0 space-y-3 lg:order-none">
              <div className="grid min-w-0 gap-2 sm:grid-cols-2">
                <Field label={active && !Number.isInteger(active.over) ? "Bowler for this over" : "Exact next bowler"}><Select value={nextBowler?.id ?? ""}
                  placeholder={eligible.length ? "Choose next bowler" : "No eligible bowler"}
                  options={eligible.map(p => ({ value: p.id, label: p.label }))} onChange={next => setDraft({ next })} /></Field>
                <fieldset disabled={!!recorded}>
                  <Field label="Previous over"><Select value={captain.last ?? ""} options={[{ value: "", label: "None recorded" },
                    ...attack.map(p => ({ value: p.id, label: p.label }))]} onChange={last => setDraft({ last: last || null })} /></Field>
                </fieldset>
              </div>
              <ScenarioSimulator key={replayVersion} request={scenario} quotas={quotas} bowler={nextBowler} lastBowler={captain.last} onApply={applyOver} visible={view === "bowler"}
                appliedSummary={recorded && !active ? null : appliedSummary}
                onReset={scenarioStart ? () => restore(scenarioStart.match, scenarioStart.captain) : undefined}
                recordedResult={recorded?.real_result_summary} onRestoreRecorded={restoreRecorded} />
              <ul className="divide-y divide-hair">
                {attack.map(player => <li key={player.id} className="flex flex-wrap items-center justify-between gap-1 py-1.5 text-sm">
                  <span className="min-w-0 font-semibold">{player.label} {bowling && !squadHas(bowling, player.id) && <Pill>Guest bowler</Pill>} {player.id === captain.last && <Pill>Bowled previous</Pill>}</span>
                  <div className="flex flex-wrap items-center gap-1.5">
                    {quotas[player.id] === 1 && <Pill tone="amber">Last over</Pill>}
                    {[-1, 1].map(change => <button key={change} type="button" className="cc-action px-2" disabled={quotas[player.id] + change < 0 || quotas[player.id] + change > quotaCap}
                      aria-label={`${change < 0 ? "Remove" : "Add"} one over for ${player.label}`} onClick={() => setDraft({ attack: attack.map(p => p.id === player.id ? { ...p, oversLeft: quotas[p.id] + change } : p) })}>
                      {change < 0 ? "−" : "+"}</button>)}
                    <span className="num min-w-[4.5rem] text-center text-xs">{quotas[player.id]} ov left</span>
                    <button type="button" className="cc-action px-2" aria-label={`Remove ${player.label}`} onClick={() => setDraft({ attack: attack.filter(p => p.id !== player.id) })}>×</button>
                  </div>
                </li>)}
              </ul>
              {attack.length < MAX_BOWLERS && <SearchCombobox include={["players"]} variant="global" placeholder="Add a bowler"
                onSelect={hit => { const pick = pickedPlayer(hit); if (pick && !attack.some(p => p.id === pick.id) && (sharedPlayers || !battingIds.has(pick.id))) setDraft({ attack: [...attack, { ...pick, oversLeft: quotaCap }] }); }} />}
            </div>
          </div>
        </Card>
        <BowlerOptimizer key={[state.battingTeam, state.bowlingTeam, state.battingSeason, state.bowlingSeason].join("|")} match={squadsReady ? active : null} query={query} striker={striker} partner={partner}
          quotas={quotas} lastBowler={captain.last} bowlers={eligible} bowlingName={bowlingName} visible={view === "bowler"}
          selected={nextBowler?.id} onPick={next => setDraft({ next })} />
      </div>
      <div hidden={view !== "impact-sub"} className="space-y-3">
        <TacticalPresetLinks presets={IMPACT_SUB_PRESETS} label="Impact Sub presets" onRepeat={onRepeatPreset} />
        <ImpactSubOptimizer key={[state.battingTeam, state.bowlingTeam, state.battingSeason, state.bowlingSeason].join("|")}
          match={active} batting={batting} bowling={bowling} query={query} visible={view === "impact-sub"}
          era={era} sharedPlayers={sharedPlayers} battingSeason={state.battingSeason} bowlingSeason={state.bowlingSeason} />
        {view === "impact-sub" && <HistoryAudit />}
      </div>
    </div>
  );
}

function TacticalPresetLinks({ presets, label, onRepeat }: {
  presets: typeof TACTICAL_PRESETS | typeof IMPACT_SUB_PRESETS; label: string; onRepeat: () => void;
}) {
  return <nav aria-label={label} className="flex flex-wrap gap-1.5">
    {presets.map(({ label: scenario, ...params }) => {
      const target = href("war-room", [], { ...params, scenario });
      const current = target === window.location.hash;
      return <a key={scenario} href={target} aria-current={current ? "true" : undefined}
        className="inline-flex max-w-full items-center rounded-full border border-hair bg-chalk px-2.5 py-1 text-xs font-semibold text-ink-soft hover:border-turf hover:text-turf aria-[current=true]:border-turf/35 aria-[current=true]:bg-turf-soft aria-[current=true]:text-turf" onClick={event => {
          if (!current || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
          event.preventDefault();
          onRepeat();
        }}>
        {scenario}
      </a>;
    })}
  </nav>;
}

function NumberControl({ label, value, min = 0, max, disabled, onChange }: {
  label: string; value: string; min?: number; max: number; disabled?: boolean; onChange: (value: string) => void;
}) {
  return <Field label={label}><input className={cx(inputCls, "num")} type="number" inputMode="numeric" min={min} max={max} step={1}
    disabled={disabled} value={value} onChange={(event) => onChange(event.target.value)} /></Field>;
}

function LiveOdds({ match, ready, battingName, bowlingName, striker, partner, dugout, quotas, nextBowler }: {
  match: WinProbRequest | null; ready: boolean; battingName: string; bowlingName: string; striker: Picked | null; partner: Picked | null;
  dugout: Picked[]; quotas: Record<string, number>; nextBowler?: Picked;
}) {
  const players: PlayerAwareWinProbRequest | null = match && (striker || partner || dugout.length || Object.keys(quotas).length) ? {
    ...match, striker_id: striker?.id, non_striker_id: partner?.id, remaining_batter_ids: dugout.map(p => p.id),
    bowler_overs_left: quotas, next_bowler_id: nextBowler?.id,
  } : null;
  const key = JSON.stringify(players ?? match);
  const odds = useAsync(async signal => {
    if (players) {
      const result = await api.winProbPlayerAware(players, signal);
      return { key, baseline: result.context_win_prob, adjusted: result.player_aware_win_prob, delta: result.player_skill_delta,
        bowler: nextBowler?.label };
    }
    const result = await api.winProb(match!, signal);
    return { key, baseline: result.batting_win_prob, adjusted: null, delta: null, bowler: undefined };
  }, key, match !== null && ready);
  const result = odds.data;
  const refreshing = !!result && result.key !== key;
  return (
    <Card>
      <SectionTitle title="Live win probability" />
      {!match ? <p className="text-sm text-muted">Enter a valid match state to calculate live odds.</p>
        : !ready ? <p className="text-sm text-muted">Select both season squads for live odds.</p>
        : odds.error != null ? <ErrorBanner error={odds.error} onRetry={odds.reload} compact />
        : result ? <div aria-busy={refreshing}>
          <div className="mb-2 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-sm">
            <span className="font-semibold">{battingName} <strong className="num">{pct(result.adjusted ?? result.baseline, 1)}</strong></span>
            <span className="text-xs text-muted">{refreshing ? "Updating odds…" : "vs"}</span>
            <span className="font-semibold">{bowlingName} <strong className="num">{pct(1 - (result.adjusted ?? result.baseline), 1)}</strong></span>
          </div>
          <div className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm" aria-live="polite">
            <span>Baseline <strong className="num">{pct(result.baseline, 1)}</strong></span>
            {result.adjusted !== null && <><span>Player-adjusted <strong className="num text-turf-strong">{pct(result.adjusted, 1)}</strong></span>
              {result.delta !== null && <Pill tone={result.delta >= 0 ? "turf" : "crimson"}>
                {pts(result.delta)} vs baseline{result.bowler && ` · ${Number.isInteger(match.over) ? "Next over" : "This over"} vs ${result.bowler}`}
              </Pill>}</>}
          </div>
          <div className="relative h-2.5 rounded-full bg-grid" aria-hidden="true">
            <div className="h-full rounded-full bg-turf transition-[width] duration-300 motion-reduce:transition-none" style={{ width: pct(result.adjusted ?? result.baseline, 2) }} />
            {result.adjusted !== null && <div className="absolute inset-y-0 w-0.5 bg-ink transition-[left] duration-300 motion-reduce:transition-none" style={{ left: pct(result.baseline, 2) }} />}
          </div>
        </div> : <Skeleton className="h-8 w-full" />}
    </Card>
  );
}

type TacticalDraft = JevScenarioResponse["draft"] & Partial<WinProbRequest> & {
  runs_required?: number;
  balls_remaining?: number;
  batting_team?: string;
  bowling_team?: string;
};

function readTacticalState(text: string, response: JevScenarioResponse, current: MatchControls, grounds: string[]) {
  const draft: TacticalDraft = response.draft;
  const change: Partial<MatchControls> = {};
  const chase = /\b(?:chas(?:e|ing)\s+|need\s+)?(\d+)\s+(?:off|from)\s+(\d+)\b/i.exec(text);
  const required = integer(draft.runs_required ?? chase?.[1], 1, 400);
  const remaining = integer(draft.balls_remaining ?? chase?.[2], 0, 120);
  const wickets = integer(draft.wickets ?? /\b(\d+)\s+wickets?\s+down\b/i.exec(text)?.[1], 0, 10);
  const score = /\b(\d{1,3})\s*\/\s*(\d{1,2})\b/.exec(text);
  const runs = integer(draft.runs ?? score?.[1], 0, 400);
  const target = integer(draft.target ?? /\btarget(?:\s+of)?\s+(\d+)\b/i.exec(text)?.[1], 1, 400);
  const overs = parseOver(draft.over ?? /\b(?:after|at)\s+(?:over\s+)?(\d{1,2}(?:\.[0-5])?)(?:\s+overs?\b|\b)/i.exec(text)?.[1]);
  const groundName = /\bat\s+([^,.;]+?)(?=\s+with\b|[,.;]|$)/i.exec(text)?.[1]?.trim().toLowerCase();
  const ground = draft.venue_canonical ?? draft.ground ?? (groundName && grounds.find((venue) => venue.toLowerCase().includes(groundName)));

  if (draft.innings === 1 || draft.innings === 2) change.innings = draft.innings;
  if (ground) change.venue = ground;
  if (runs !== null) change.runs = String(runs);
  if (target !== null) { change.target = String(target); change.innings = 2; }
  if (overs) Object.assign(change, overs);
  if (draft.batting_team) change.battingTeam = draft.batting_team;
  if (draft.bowling_team) change.bowlingTeam = draft.bowling_team;
  const wicketsDown = wickets ?? integer(score?.[2], 0, 10);
  if (wicketsDown !== null) change.wickets = String(wicketsDown);
  if (required !== null) {
    change.innings = 2;
    const start = runs ?? (target !== null ? Math.max(0, target - required) : integer(current.runs, 0, 400) ?? 0);
    change.runs = String(start);
    change.target = String(target ?? start + required);
  }
  if (remaining !== null) {
    const completed = 120 - remaining;
    change.overs = String(Math.floor(completed / 6));
    change.balls = String(completed % 6);
  }
  return change;
}

const STATE_CHIPS = [
  { key: "innings", label: "Innings", min: 1, max: 2 },
  { key: "overs", label: "Overs", min: 0, max: 20 },
  { key: "balls", label: "Balls in over", min: 0, max: 5 },
  { key: "runs", label: "Score", min: 0, max: 400 },
  { key: "wickets", label: "Wickets", min: 0, max: 10 },
  { key: "target", label: "Target", min: 1, max: 400 },
] as const;

function TacticalPrompt({ state, grounds, patch, onRepeatPreset }: {
  state: MatchControls; grounds: string[]; patch: (value: Partial<MatchControls>) => void; onRepeatPreset: () => void;
}) {
  const [prompt, setPrompt] = useState("");
  const fieldId = useId();
  const parser = useRunner<{ response: JevScenarioResponse; change: Partial<MatchControls> }>();
  const parsed = parser.data;
  const chips: JevChip[] = !parsed ? [] : STATE_CHIPS.flatMap(({ key, label, min, max }) => {
    if (!(key in parsed.change)) return [];
    const value = Number(state[key]);
    return [{
      key, label, value, uncertain: false, confidence: null,
      alternatives: [value - 1, value + 1].filter((candidate) => candidate >= min && candidate <= max)
        .map((candidate) => ({ value: String(candidate), label: String(candidate), prob: Number.NaN })),
    }];
  });
  if (parsed?.change.venue) {
    const venueChip = parsed.response.chips.find((chip) => chip.key === "ground" || chip.key === "venue");
    chips.push({
      key: "venue", label: "Venue", value: state.venue, confidence: venueChip?.confidence ?? null, uncertain: venueChip?.uncertain ?? false,
      alternatives: venueChip?.alternatives.length ? venueChip.alternatives : grounds.filter((venue) => venue !== state.venue).slice(0, 6)
        .map((venue) => ({ value: venue, label: shortVenue(venue), prob: Number.NaN })),
    });
  }
  const changeChip = (key: string, value: string) => {
    if (key === "innings") patch({ innings: value === "2" ? 2 : 1 });
    else if (key === "overs") patch({ overs: value, ...(value === "20" ? { balls: "0" } : {}) });
    else if (key !== "balls" || state.overs !== "20") patch({ [key]: value });
  };
  const interpret = () => {
    const text = prompt.trim();
    if (!text) return;
    parser.run(async (signal) => {
      const response = await api.jevScenario(text, { page: "war-room" }, signal);
      const change = readTacticalState(text, response, state, grounds);
      if (!signal.aborted) patch(change);
      return { response, change };
    });
  };
  return (
    <Card className="space-y-2">
      <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => { event.preventDefault(); interpret(); }}>
        <div className="min-w-0 grow basis-48">
          <label htmlFor={fieldId} className="mb-1 block text-xs font-semibold text-ink">Describe the match situation</label>
          <input id={fieldId} className={inputCls} maxLength={1500} placeholder="Chase 48 off 24 at Wankhede, 5 wickets down" value={prompt} onChange={(event) => setPrompt(event.target.value)} />
        </div>
        <button type="submit" disabled={!prompt.trim() || parser.loading} className="cc-action primary h-9">
          {parser.loading ? <LoaderCircle size={14} className="animate-spin" /> : <Sparkles size={14} />} {parser.loading ? "Reading…" : "Read with Jev"}
        </button>
      </form>
      <TacticalPresetLinks presets={TACTICAL_PRESETS} label="Tactical presets" onRepeat={onRepeatPreset} />
      {parser.error != null && <ErrorBanner error={parser.error} onRetry={interpret} compact />}
      {parsed && <ReadStrip decision={parsed.response.decision} chips={chips.length ? chips : parsed.response.chips}
        summary={!Object.keys(parsed.change).length ? "Include a score, an over or a chase equation to fill the match controls." : "Review or edit the match controls below."}
        onChipSelect={changeChip} />}
    </Card>
  );
}

type Picked = { id: string; label: string };
type CaptainDraft = { striker?: Picked | null; partner?: Picked | null; dugout?: Picked[];
  attack?: (Picked & { oversLeft: number })[]; next?: string; last?: string | null };
type TacticalSquad = Pick<DefaultSquad, "team" | "xi_ids" | "batting_order" | "bowling_options" | "reserves" | "reserve_players" | "captain_id">
  & { key_xi: { player_id: string; display_name: string; full_name?: string }[] };
const MAX_BOWLERS = 6;
const pickedPlayer = (hit: SearchHit): Picked | null => hit.kind === "player" ? {
  id: hit.player.player_id, label: hit.player.display_name || hit.player.full_name || hit.player.name,
} : null;

function routePlayer(query: URLSearchParams, key: "batter" | "bowler" | "partner"): Picked | null {
  const id = query.get(key);
  return id ? { id, label: query.get(key + "_name") ?? id } : null;
}

function queryBowlers(query: URLSearchParams): Picked[] {
  const bowler = routePlayer(query, "bowler");
  const picks = (query.get("candidates") ?? "").split(",").flatMap(entry => {
    const [id, label] = entry.split(":");
    return id ? [{ id, label: label || id }] : [];
  });
  return bowler ? [bowler, ...picks.filter(p => p.id !== bowler.id)] : picks;
}

function readCaptain(raw: string | null): CaptainDraft | null {
  if (!raw) return null;
  const picked = (value: unknown): value is Picked => !!value && typeof value === "object" &&
    "id" in value && typeof value.id === "string" && "label" in value && typeof value.label === "string";
  try {
    const value = JSON.parse(raw) as CaptainDraft | null;
    if (value && typeof value === "object" && !Array.isArray(value) &&
      (value.striker == null || picked(value.striker)) && (value.partner == null || picked(value.partner)) &&
      (value.last == null || typeof value.last === "string") && (value.next == null || typeof value.next === "string") &&
      (value.dugout === undefined || (Array.isArray(value.dugout) && value.dugout.every(picked))) &&
      (value.attack === undefined || (Array.isArray(value.attack) && value.attack.every(p => picked(p) && integer(p.oversLeft, 0, 4) !== null)))) return value;
  } catch { return null; }
  return null;
}

function recordedControls(state: WarRoomState): MatchControls {
  return { innings: state.innings, overs: String(state.over_start), balls: "0", runs: String(state.runs),
    wickets: String(state.wickets), target: String(state.target ?? ""), venue: state.venue_canonical,
    battingTeam: state.batting_team, bowlingTeam: state.bowling_team, battingSeason: String(state.season), bowlingSeason: String(state.season) };
}

function recordedCaptain(state: WarRoomState): CaptainDraft {
  const pick = (id: string) => ({ id, label: state.players[id]?.display_name ?? id });
  return { striker: pick(state.striker_id), partner: pick(state.non_striker_id), dugout: state.available_batter_ids.map(pick),
    attack: state.bowlers.map(bowler => ({ ...pick(bowler.player_id), oversLeft: bowler.overs_left })),
    last: state.previous_over_bowler_id, next: state.actual_over_bowler_id };
}

function replaySquad(state: WarRoomState, side: "batting" | "bowling", squad?: DefaultSquad): TacticalSquad {
  const xi = side === "batting" ? state.batting_xi : state.bowling_xi;
  const participants = new Set([...state.batting_match_player_ids, ...state.bowling_xi]);
  const players = [...(squad?.key_xi ?? []), ...(squad?.reserve_players ?? [])];
  const reservePlayers = players.filter(player => !participants.has(player.player_id));
  const bowlers = state.bowlers.map(bowler => bowler.player_id).filter(id => xi.includes(id));
  const attack = [...new Set([...bowlers, ...(squad?.bowling_options ?? []).filter(id => xi.includes(id)), ...xi])];
  return { team: state[`${side}_team`], xi_ids: xi, batting_order: side === "batting" ? xi.slice(0, 11) : xi,
    bowling_options: side === "bowling" ? attack.slice(0, Math.max(5, bowlers.length)) : [],
    key_xi: xi.map(id => ({ player_id: id, display_name: state.players[id]?.display_name ?? id })),
    reserve_players: reservePlayers, reserves: reservePlayers.map(player => player.player_id),
    captain_id: squad?.captain_id && xi.includes(squad.captain_id) ? squad.captain_id : null };
}

function squadPlayer(squad: TacticalSquad | undefined, id: string | undefined): Picked | null {
  if (!squad || !id) return null;
  const player = squad.key_xi.find(candidate => candidate.player_id === id);
  return { id, label: player?.display_name || player?.full_name || id };
}

function squadHas(squad: TacticalSquad, id: string | null) {
  return id !== null && (squad.xi_ids.includes(id) || squad.reserves.includes(id)
    || squad.reserve_players.some(player => player.player_id === id));
}

function PlayerChips({ players, onRemove }: { players: (Picked & { position?: number; teamCode?: string; key: string })[]; onRemove: (key: string) => void }) {
  return (
    <div className="flex flex-wrap gap-1.5">
      {players.map((player) => (
        <span key={player.key} className="inline-flex max-w-full items-center gap-1.5 rounded-full border border-hair bg-chalk px-2 py-1 text-xs font-semibold">
          {player.teamCode && <Pill tone="turf">{player.teamCode}</Pill>}
          <span className="truncate">{player.label}</span>
          {player.position && <span className="num text-muted" title="Natural batting position">#{player.position}</span>}
          <button type="button" className="shrink-0 rounded px-1 text-muted hover:text-crimson"
            onClick={() => onRemove(player.key)} aria-label={`Remove ${player.label}${player.teamCode ? ` (${player.teamCode})` : ""}`}>×</button>
        </span>
      ))}
    </div>
  );
}

function BowlerOptimizer({ match, query, striker, partner, bowlers, quotas, lastBowler, bowlingName, visible, selected, onPick }: {
  match: WinProbRequest | null; query: URLSearchParams; striker: Picked | null; partner: Picked | null; bowlers: Picked[];
  quotas: Record<string, number>; lastBowler?: string | null; bowlingName: string; visible: boolean; selected?: string; onPick: (id: string) => void;
}) {
  const res = useRunner<{ key: string; result: RecommendBowlerResponse }>();
  const request: RecommendBowlerRequest | null = match && striker && bowlers.length > 0 ? {
    ...match, striker_id: striker.id, non_striker_id: partner?.id === striker.id ? null : partner?.id ?? null,
    bowler_ids: bowlers.map(({ id }) => id), bowler_overs_left: quotas, last_bowler_id: lastBowler,
  } : null;
  const key = JSON.stringify(request);
  const run = () => {
    if (!request) return;
    res.run(async (signal) => ({ key, result: await api.recommendBowler(request, signal) }));
  };
  usePresetRun(visible && query.has("scenario") && query.get("mode") !== "impact-sub", !!request, run);

  return (
    <div className="space-y-3">
      <Card>
        <SectionTitle icon={<Shield size={16} />} title="Next-over bowler" />
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-xs text-muted">{!match ? "Enter a match state with play remaining." : !request ? "Choose a striker and an eligible bowler." : `${bowlers.length} eligible bowling options`}</span>
          <button type="button" className="cc-action primary" onClick={run} disabled={!request || res.loading}>
            {res.loading ? <LoaderCircle size={14} className="animate-spin" /> : <Shield size={14} />} Recommend a bowler
          </button>
        </div>
      </Card>
      {res.error != null && !res.loading && <ErrorBanner error={res.error} onRetry={request ? run : undefined} />}
      {res.loading && <ResultsSkeleton />}
      {visible && !res.loading && res.data?.key === key && <Results d={res.data.result} bowlingName={bowlingName} quotas={quotas} selected={selected} onPick={onPick} />}
      {!res.loading && res.data && res.data.key !== key && <p role="status" className="text-xs text-amber">Match inputs changed. Run again for current recommendations.</p>}
    </div>
  );
}

function ImpactSubOptimizer({ match, batting, bowling, query, visible, era, sharedPlayers, battingSeason, bowlingSeason }: {
  match: WinProbRequest | null; batting?: TacticalSquad; bowling?: TacticalSquad; query: URLSearchParams; visible: boolean;
  era: SimulationEra; sharedPlayers: boolean; battingSeason: string; bowlingSeason: string;
}) {
  const presetSide = query.get("side");
  const [side, setSide] = useState<"auto" | "batting" | "bowling">(presetSide === "batting" || presetSide === "bowling" ? presetSide : "auto");
  const [excluded, setExcluded] = useState<string[]>([]);
  const res = useRunner<{ key: string; result: ImpactSubResponse }>();
  const reserves = [...(batting?.reserve_players ?? []), ...(bowling?.reserve_players ?? [])];
  const reserveById = new Map(reserves.map(player => [player.player_id, player]));
  const squadNames = new Map([...(batting?.key_xi ?? []), ...(bowling?.key_xi ?? [])].map(player => [player.player_id, player.display_name || player.full_name]));
  const nameFor = (id: string) => squadNames.get(id) ?? reserveById.get(id)?.display_name ?? id;
  const onField = new Set([...(batting?.xi_ids ?? []), ...(bowling?.xi_ids ?? [])]);
  const reserveIds = (squad?: TacticalSquad) =>
    (squad?.reserve_players?.map(player => player.player_id) ?? squad?.reserves ?? []).filter(id =>
      sharedPlayers ? !squad?.xi_ids.includes(id) : !onField.has(id));
  const battingReserves = side === "bowling" ? [] : reserveIds(batting);
  const bowlingReserves = side === "batting" ? [] : reserveIds(bowling);
  const candidates = (ids: string[], role: "batting" | "bowling") => ids.filter(id => !excluded.includes(`${role}:${id}`)).slice(0, 15);
  const battingCandidates = candidates(battingReserves, "batting");
  const bowlingCandidates = candidates(bowlingReserves, "bowling");
  const picks = ([ ["batting", batting, battingCandidates, battingSeason], ["bowling", bowling, bowlingCandidates, bowlingSeason] ] as const)
    .flatMap(([role, squad, ids, season]) => ids.map(id => ({ id, key: `${role}:${id}`, label: nameFor(id),
      teamCode: squad && side === "auto" ? shortFranchise(squad.team) + (batting?.team === bowling?.team ? ` ${season}` : "") : undefined,
      position: squad?.reserve_players.find(player => player.player_id === id)?.natural_batting_position })));
  const request = match && batting && bowling && picks.length > 0 ? {
    ...match, side, era, allow_shared_players: sharedPlayers,
    batting_team_batters: batting.batting_order, bowling_team_bowlers: bowling.bowling_options,
    bowling_team_xi: bowling.xi_ids, batting_captain_id: batting.captain_id, bowling_captain_id: bowling.captain_id,
    batting_sub_candidates: battingCandidates,
    bowling_sub_candidates: bowlingCandidates,
  } : null;
  const key = JSON.stringify(request);
  const run = () => {
    if (!request) return;
    res.run(async (signal) => ({ key, result: await api.recommendImpactSub(request, signal) }));
  };
  usePresetRun(visible && query.has("scenario") && query.get("mode") === "impact-sub", !!request, run);
  const result = res.data?.key === key ? res.data.result : null;
  const subTeam = (side: "batting" | "bowling") => (side === "batting" ? batting?.team : bowling?.team) || side + " side";

  return (
    <div className="space-y-3">
      <Card>
        <SectionTitle title="Impact Sub recommendation" subtitle="Compare reserves against keeping the current XIs at this match state." />
        <p className="mb-2 text-xs text-muted">Impact Sub starts from context-only odds. Live odds above also factor in the players at the crease and available bowlers.</p>
        <div className="space-y-3">
          <Field label="Substitute for"><Segmented ariaLabel="Substitute for" size="sm" value={side} onChange={(next) => { setSide(next); setExcluded([]); }} options={[
            { value: "auto", label: "Either side" }, { value: "batting", label: "Batting side" }, { value: "bowling", label: "Bowling side" },
          ]} /></Field>
          <PlayerChips players={picks} onRemove={(id) => setExcluded(ids => [...ids, id])} />
          {excluded.length > 0 && <div className="flex flex-wrap items-end gap-2">
            <Field label="Substitute candidate" className="w-full sm:max-w-xs">
              <Select value="" placeholder="Add a reserve" options={excluded.map(key => ({ value: key, label: nameFor(key.slice(key.indexOf(":") + 1)) }))}
                onChange={id => setExcluded(ids => ids.filter(excludedId => excludedId !== id))} />
            </Field>
            <button type="button" className="cc-action" onClick={() => setExcluded([])}>Use all squad reserves</button>
          </div>}
        </div>
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-hair pt-3">
          <span className="text-xs text-muted">{!batting || !bowling ? "Choose both teams in the shared match controls." : !match ? "Enter a match state with play remaining." : !picks.length ? "Add at least one candidate reserve." : "Uses the selected squads and shared score."}</span>
          <button type="button" className="cc-action primary" onClick={run} disabled={!request || res.loading}>
            {res.loading && <LoaderCircle size={14} className="animate-spin" />} Evaluate Impact Subs
          </button>
        </div>
      </Card>
      {res.error != null && !res.loading && <ErrorBanner error={res.error} onRetry={request ? run : undefined} />}
      {res.loading && <Skeleton className="h-36 w-full" />}
      {!res.loading && res.data && !result && <p role="status" className="text-xs text-amber">Match inputs changed. Run again for current recommendations.</p>}
      {result && !res.loading && <Card>
        <SectionTitle title={result.recommended_player_id ? `Send on ${nameFor(result.recommended_player_id)}` : "Keep the current XI"}
          subtitle={"Live context odds adjusted by " + fmtInt(result.n_sims) + " ball simulations from this score."} />
        <div className="mb-2 flex flex-wrap gap-2">
          {(["batting", "bowling"] as const).map(side => <Pill key={side} className="num">
            {subTeam(side)} · No-sub baseline {pct(result.no_sub_win_prob_by_side[side], 1)}
          </Pill>)}
        </div>
        {result.recommendations.length > 0 && <p className="text-xs font-semibold text-muted sm:text-right">Win odds · Baseline → with sub</p>}
        <ul className="divide-y divide-hair">
          {result.recommendations.map((candidate) => (
            <li key={candidate.player_id} className="py-2 text-sm">
              <div className="flex flex-wrap items-baseline justify-between gap-x-3">
                <a className="font-semibold hover:underline" href={href("players", [candidate.player_id])}>{candidate.display_name || candidate.full_name}</a>
                <span className={cx("num font-semibold", (candidate.delta_wp ?? candidate.wp_gain_vs_no_sub) >= 0 ? "text-turf-strong" : "text-crimson")}>
                  {subTeam(candidate.side)} · {pct(candidate.baseline_win_prob ?? result.no_sub_win_prob_by_side[candidate.side], 1)} → {pct(candidate.with_sub_win_prob ?? candidate.expected_win_prob, 1)} · {pts(candidate.delta_wp ?? candidate.wp_gain_vs_no_sub)}
                </span>
              </div>
              <p className="text-xs text-muted">{candidate.tactical_rationale}</p>
            </li>
          ))}
        </ul>
        <ImpactSubSkips candidates={result.ineligible_candidates} nameFor={nameFor} />
      </Card>}
    </div>
  );
}

function ResultsSkeleton() {
  return (
    <div className="space-y-4">
      <Skeleton className="h-28 w-full" />
      <div className="grid gap-3 md:grid-cols-2">
        {Array.from({ length: 4 }, (_, i) => (
          <Skeleton key={i} className="h-44" />
        ))}
      </div>
    </div>
  );
}

// ---------- Results ----------

function Results({ d, bowlingName, quotas, selected, onPick }: {
  d: RecommendBowlerResponse; bowlingName: string; quotas: Record<string, number>; selected?: string; onPick: (id: string) => void;
}) {
  const ms = d.match_state;
  const bowlWp = ms.current_bowling_win_prob;
  const ballsLeft = 120 - Math.floor(ms.over) * 6 - Math.round((ms.over % 1) * 10);
  const situation =
    ms.innings === 2 && isNum(ms.target)
      ? `${cricketScore(ms.runs, ms.wickets)} after ${ms.over} overs · need ${ms.target - ms.runs} off ${ballsLeft}`
      : `${cricketScore(ms.runs, ms.wickets)} after ${ms.over} overs · 1st innings`;
  const batters = [d.striker?.display_name || d.striker?.full_name, d.non_striker?.display_name || d.non_striker?.full_name].filter(Boolean).join(" & ");

  return (
    <div className="space-y-5">
      <Card className="profile-header relative overflow-hidden">

        <div className="relative flex flex-wrap items-center gap-6">
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <Pill tone="ink">{ms.phase}</Pill>
              <Pill>
                <a href={href("grounds", [ms.venue_canonical])} className="hover:underline">
                  {shortVenue(ms.venue_canonical)}
                </a>
              </Pill>
              <Pill>{ms.balls_in_simulated_over} balls simulated</Pill>
            </div>
            <div className="editorial-heading mt-2 text-[clamp(1.7rem,3vw,2.3rem)] text-ink">{batters || "Batters"}</div>
            <div className="num mt-0.5 text-[13px] text-ink-soft">{situation}</div>
          </div>
          <Pill tone="turf" className="num">{bowlingName} · Context now {pct(bowlWp, 1)}</Pill>
        </div>
      </Card>

      <div className="grid gap-3 md:grid-cols-2">
        {d.recommendations.map((r) => (
          <BowlerCard key={r.bowler_id} r={r} best={r.rank === 1} worst={r.rank === d.recommendations.length && d.recommendations.length > 2}
            match={d} bowlingName={bowlingName} quota={quotas[r.bowler_id]} selected={selected === r.bowler_id} onPick={() => onPick(r.bowler_id)} />
        ))}
      </div>

      <SwingChart recs={d.recommendations} bowlingName={bowlingName} />
    </div>
  );
}

function BowlerCard({ r, best, worst, match, bowlingName, quota, selected, onPick }: {
  r: BowlerRecommendation; best: boolean; worst: boolean; match: RecommendBowlerResponse;
  bowlingName: string; quota: number; selected: boolean; onPick: () => void;
}) {
  const up = r.expected_wp_swing >= 0;
  return (
    <div className={cx("flex flex-col rounded-2xl border bg-white p-4 shadow-sm", best ? "border-emerald-300 ring-2 ring-emerald-500/20" : "border-hair")}>
      <div className="flex items-start gap-3">
        <span className={cx("num flex h-9 w-9 shrink-0 items-center justify-center rounded-xl text-[15px] font-extrabold", best ? "bg-emerald-600 text-white" : "bg-chalk text-ink-soft")}>#{r.rank}</span>
        <div className="min-w-0 flex-1">
          <a href={href("players", [r.bowler_id])} className="block truncate text-[15px] font-bold text-ink hover:text-turf hover:underline">
            {r.display_name || r.full_name}
          </a>
          <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
            {r.bowling_type && <Pill>{r.bowling_type}</Pill>}
            {best && <Pill tone="turf">Best option</Pill>}
            {worst && <Pill tone="crimson">Avoid here</Pill>}
            <Pill tone={quota === 1 ? "amber" : "slate"}>{quota === 1 ? "Last over" : `${quota} ov left`}</Pill>
          </div>
        </div>
        <span
          className={cx(
            "num shrink-0 rounded-full border px-2.5 py-1 text-[12px] font-bold",
            up ? "border-emerald-200 bg-emerald-50 text-emerald-700" : "border-crimson/20 bg-crimson-soft text-crimson",
          )}
          title="Change in the bowling side's win probability over this over"
        >
          ΔWP {pts(r.expected_wp_swing)}
        </span>
      </div>

      <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
        <Metric label="Exp. runs" value={fmtNum(r.expected_over_runs, 1)} />
        <Metric label="Wicket chance · over" value={pct(r.expected_wicket_prob, 1)} />
        {isNum(r.wicket_prob_per_ball) && <Metric label="Wicket chance · ball" value={pct(r.wicket_prob_per_ball, 1)} />}
        <Metric label={bowlingName + " · Projected post-over win %"} value={pct(r.expected_bowling_win_prob_after, 1)} accent={best} />
      </div>

      <div className="mt-3 flex items-center gap-1.5 text-[12px] text-ink-soft">
        <History size={13} className="shrink-0 text-muted" />
        {r.historical_h2h_balls > 0 ? (
          <span className="num">
            Head-to-head vs these batters: {fmtCount(r.historical_h2h_balls, "balls")} · SR {fmtNum(r.historical_h2h_sr)} · {fmtCount(r.historical_h2h_dismissals, "dismissals")}
          </span>
        ) : (
          <span>No head-to-head history with these batters.</span>
        )}
      </div>
      <p className="mt-2 rounded-lg bg-chalk px-3 py-2 text-[12px] leading-relaxed text-ink-soft">{r.tactical_rationale}</p>
      <button type="button" className="cc-action mt-3 w-fit" aria-pressed={selected} onClick={onPick}>{selected ? "Selected to bowl next" : "Bowl next over"}</button>
      <a className="mt-3 inline-flex w-fit items-center gap-1 text-xs font-semibold text-turf-strong hover:underline" href={href("matchup", [], {
        batter: match.striker.player_id, batter_name: match.striker.display_name || match.striker.full_name, bowler: r.bowler_id, bowler_name: r.display_name || r.full_name,
        venue: match.match_state.venue_canonical, phase: match.match_state.phase, innings: match.match_state.innings,
      })}>Compare in Matchup Lab <ArrowUpRight size={13} /></a>
    </div>
  );
}

function Metric({ label, value, accent }: { label: string; value: string; accent?: boolean }) {
  return (
    <div className="rounded-lg border border-hair px-2.5 py-2">
      <div className="text-[10px] font-semibold uppercase tracking-wide text-muted">{label}</div>
      <div className={cx("num mt-0.5 text-[17px] font-semibold", accent ? "text-emerald-700" : "text-ink")}>{value}</div>
    </div>
  );
}

function SwingChart({ recs, bowlingName }: { recs: BowlerRecommendation[]; bowlingName: string }) {
  const data = recs.map((r) => ({
    name: (r.display_name || r.full_name).split(" ").at(-1),
    full: r.display_name || r.full_name,
    swing: Number(fmtNum(r.expected_wp_swing * 100, 2)),
    runs: r.expected_over_runs,
    best: r.rank === 1,
  }));
  const height = Math.max(160, data.length * 44 + 40);
  return (
    <Card>
      <SectionTitle title="Win-probability swing vs expected runs" subtitle={bowlingName + " · Projected next-over swing from the context odds above, and expected runs conceded."} />
      <div className="grid gap-6 md:grid-cols-2">
        <div className="min-w-0">
          <div className="mb-1 text-xs font-semibold text-ink-soft">ΔWP (pp)</div>
          <ResponsiveContainer width="100%" height={height}>
            <BarChart data={data} layout="vertical" margin={{ top: 4, right: 12, bottom: 0, left: 4 }}>
              <CartesianGrid horizontal={false} stroke={C.grid} />
              <XAxis type="number" {...axisProps} tickFormatter={(v: number) => fmtNum(v, 1)} />
              <YAxis type="category" dataKey="name" {...axisProps} width={98} tick={{ ...axisProps.tick, fontSize: 11 }} />
              <ReferenceLine x={0} stroke={C.muted} />
              <Tooltip {...tooltipProps} labelFormatter={(_, p) => p?.[0]?.payload?.full ?? ""} formatter={(v) => [fmtSigned(Number(v), 1, " pp"), "ΔWP"]} />
              <Bar dataKey="swing" radius={4} isAnimationActive={false}>
                {data.map((d) => (
                  <Cell key={d.full} fill={d.swing >= 0 ? (d.best ? "#059669" : C.turf) : C.crimson} />
                ))}
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        </div>
        <div className="min-w-0">
          <div className="mb-1 text-xs font-semibold text-ink-soft">Expected runs this over</div>
          <ResponsiveContainer width="100%" height={height}>
            <BarChart data={data} layout="vertical" margin={{ top: 4, right: 12, bottom: 0, left: 4 }}>
              <CartesianGrid horizontal={false} stroke={C.grid} />
              <XAxis type="number" {...axisProps} domain={[0, "dataMax + 1"]} tickFormatter={(v: number) => v.toFixed(0)} />
              <YAxis type="category" dataKey="name" {...axisProps} width={98} tick={{ ...axisProps.tick, fontSize: 11 }} />
              <Tooltip {...tooltipProps} labelFormatter={(_, p) => p?.[0]?.payload?.full ?? ""} formatter={(v) => [fmtNum(Number(v), 1), "Expected runs"]} />
              <Bar dataKey="runs" radius={4} isAnimationActive={false}>
                {data.map((d) => (
                  <Cell key={d.full} fill={d.best ? "#059669" : C.slate} />
                ))}
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        </div>
      </div>
    </Card>
  );
}

const SHORT: Record<string, string> = {
  "Chennai Super Kings": "CSK",
  "Delhi Capitals": "DC",
  "Gujarat Titans": "GT",
  "Kolkata Knight Riders": "KKR",
  "Lucknow Super Giants": "LSG",
  "Mumbai Indians": "MI",
  "Punjab Kings": "PBKS",
  "Rajasthan Royals": "RR",
  "Royal Challengers Bengaluru": "RCB",
  "Sunrisers Hyderabad": "SRH",
};

function HistoryAudit() {
  const hist = useAsync((s) => api.impactSubHistory(s), "impact-sub-history");
  const rows = hist.data ?? [];
  const chartRows = useMemo(
    () =>
      [...rows]
        .sort((a, b) => (b.usage_pct ?? 0) - (a.usage_pct ?? 0))
        .map((r) => ({
          team: SHORT[r.team] ?? r.team,
          full: r.team,
          "Batter subs": isNum(r.batter_sub_pct) && isNum(r.usage_pct) ? +((r.batter_sub_pct * r.usage_pct) / 100).toFixed(1) : 0,
          "Bowler subs": isNum(r.bowler_sub_pct) && isNum(r.usage_pct) ? +((r.bowler_sub_pct * r.usage_pct) / 100).toFixed(1) : 0,
          "Win % with sub": r.win_pct_with_sub,
        })),
    [rows],
  );

  const columns: Column<ImpactSubHistoryRow>[] = [
    { key: "team", label: "Team", sortValue: (r) => r.team, render: (r) => <span className="whitespace-nowrap font-semibold text-ink">{r.team}</span> },
    { key: "m", label: "Matches", align: "right", sortValue: (r) => r.matches_2023_26, render: (r) => fmtInt(r.matches_2023_26) },
    { key: "use", label: "Sub used", align: "right", sortValue: (r) => r.usage_pct, render: (r) => <span title={`${r.impact_sub_matches} matches`}>{fmtPct(r.usage_pct, 0)}</span> },
    { key: "bat", label: "Batter %", align: "right", sortValue: (r) => r.batter_sub_pct, render: (r) => fmtPct(r.batter_sub_pct, 0) },
    { key: "bowl", label: "Bowler %", align: "right", sortValue: (r) => r.bowler_sub_pct, render: (r) => fmtPct(r.bowler_sub_pct, 0) },
    { key: "win", label: "Win % with sub", align: "right", sortValue: (r) => r.win_pct_with_sub, className: "bg-turf-soft/40", render: (r) => <span className="font-semibold text-turf">{fmtPct(r.win_pct_with_sub, 1)}</span> },
    {
      key: "wo",
      label: "Win % without",
      align: "right",
      sortValue: (r) => r.win_rate_without_sub,
      render: (r) => {
        const n = r.decided_without_sub_matches;
        if (!isNum(r.win_rate_without_sub)) return <span title="n < 10 decided matches" tabIndex={0}>—</span>;
        return <span className="text-ink-soft" title={`${fmtInt(r.wins_without_sub)} wins in ${fmtInt(n)} decided matches without a sub`}>
          {fmtPct(r.win_rate_without_sub, 0)}{n != null && <span className="ml-1 text-[10px] text-muted">({fmtInt(n)})</span>}
        </span>;
      },
    },
    { key: "runs", label: "Sub runs", align: "right", sortValue: (r) => r.avg_sub_runs, render: (r) => fmtNum(r.avg_sub_runs, 1) },
    { key: "wk", label: "Sub wkts", align: "right", sortValue: (r) => r.avg_sub_wickets, render: (r) => fmtNum(r.avg_sub_wickets, 2) },
    {
      key: "most",
      label: "Most-used subs",
      render: (r) => (
        <span className="text-[12px] text-ink-soft">
          {r.most_used_subs.map((p, i) => (
            <span key={p.player_id} className="whitespace-nowrap">
              {i > 0 && ", "}
              {p.display_name || p.full_name} <span className="num text-muted">×{p.matches}</span>
            </span>
          ))}
        </span>
      ),
    },
  ];

  return (
    <Card>
      <SectionTitle
        icon={<History size={16} />}
        title="How franchises used the Impact Sub, 2023–26"
        subtitle="Sub used = share of matches with a substitution. The bars split that share into batter and bowler subs; the line is the win rate in those matches. Win % without a sub is shown for samples of ten or more decided matches."
      />
      {hist.error != null && !hist.data ? (
        <ErrorBanner error={hist.error} onRetry={hist.reload} />
      ) : !hist.data ? (
        <SkeletonRows rows={8} />
      ) : rows.length === 0 ? (
        <EmptyState title="No Impact Sub history available" />
      ) : (
        <>
          <ResponsiveContainer width="100%" height={300}>
            <ComposedChart data={chartRows} margin={{ top: 8, right: 8, bottom: 0, left: -12 }}>
              <CartesianGrid stroke={C.grid} vertical={false} />
              <XAxis dataKey="team" {...axisProps} interval="preserveStartEnd" />
              <YAxis domain={[0, 100]} tickFormatter={(v) => `${v}%`} {...axisProps} />
              <Tooltip {...tooltipProps} formatter={(v) => `${Number(v).toFixed(1)}%`} labelFormatter={(_, p) => (p?.[0]?.payload as { full?: string } | undefined)?.full ?? ""} />
              <Legend wrapperStyle={{ fontSize: 12 }} />
              <Bar dataKey="Batter subs" stackId="u" fill={C.turf} isAnimationActive={false} />
              <Bar dataKey="Bowler subs" stackId="u" fill={C.spin} radius={[4, 4, 0, 0]} isAnimationActive={false} />
              <Line dataKey="Win % with sub" stroke={C.ink} strokeWidth={2} dot={{ r: 3, fill: C.ink }} isAnimationActive={false} />
            </ComposedChart>
          </ResponsiveContainer>
          <div className="mt-5">
            <DataTable rows={rows} columns={columns} rowKey={(r) => r.team} initialSort="win" initialDir="desc" dense />
          </div>
        </>
      )}
    </Card>
  );
}
