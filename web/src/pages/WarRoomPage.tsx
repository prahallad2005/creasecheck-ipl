import { useEffect, useId, useMemo, useRef, useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, ComposedChart, Legend, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ArrowUpRight, History, LoaderCircle, Shield, Sparkles } from "lucide-react";
import { useMeta } from "../components/Filters";
import { ReadStrip } from "../components/ReadStrip";
import { SearchCombobox, type SearchHit } from "../components/SearchCombobox";
import { C, Card, DataTable, EmptyState, ErrorBanner, Field, PageHeader, Pill, SectionTitle, Segmented, Select, Skeleton, SkeletonRows, axisProps, cx, inputCls, tooltipProps, type Column } from "../components/ui";
import { api } from "../lib/api";
import { fmtInt, fmtNum, fmtPct, fmtProb, isNum, shortVenue } from "../lib/format";
import { useAsync, useDebounced, useRunner } from "../lib/hooks";
import { href, replaceRoute, useRoute, type Route } from "../lib/router";
import type { BowlerRecommendation, DefaultSquad, ImpactSubHistoryRow, ImpactSubResponse, InningsNum, JevChip, JevScenarioResponse, RecommendBowlerRequest, RecommendBowlerResponse, WinProbRequest } from "../types/api";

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
};

const DEFAULT_MATCH: MatchControls = {
  innings: 1, overs: "15", balls: "0", runs: "120", wickets: "3", target: "",
  venue: "Wankhede Stadium, Mumbai", battingTeam: "", bowlingTeam: "",
};
const TACTICAL_PRESETS = [
  { label: "Chase 48 off 24 at Wankhede · Kohli vs MI", venue: DEFAULT_MATCH.venue, innings: 2, over: 16, runs: 152, wickets: 5, target: 200,
    batting_team: "Royal Challengers Bengaluru", bowling_team: "Mumbai Indians", batter: "ba607b88", batter_name: "Virat Kohli",
    partner: "b681e71e", partner_name: "Glenn Maxwell",
    candidates: "462411b3:Jasprit Bumrah,a818c1be:Trent Boult,dbe50b21:Hardik Pandya,98ae73b1:Piyush Chawla" },
  { label: "Chepauk middle-overs squeeze", venue: "M. A. Chidambaram Stadium, Chennai", innings: 1, over: 10, runs: 84, wickets: 2,
    batting_team: "Royal Challengers Bengaluru", bowling_team: "Chennai Super Kings", batter: "ba607b88", batter_name: "Virat Kohli",
    partner: "b681e71e", partner_name: "Glenn Maxwell",
    candidates: "fe93fd9d:Ravindra Jadeja,bb351c23:Moeen Ali,23eeb873:Deepak Chahar,64839cb3:Matheesha Pathirana,46a9bea1:Tushar Deshpande" },
  { label: "Chinnaswamy 18th-over defend", venue: "M. Chinnaswamy Stadium, Bengaluru", innings: 2, over: 17, runs: 152, wickets: 4, target: 190,
    batting_team: "Mumbai Indians", bowling_team: "Royal Challengers Bengaluru", batter: "740742ef", batter_name: "Rohit Sharma",
    partner: "271f83cd", partner_name: "Suryakumar Yadav",
    candidates: "2f49c897:Mohammed Siraj,03806cf8:Josh Hazlewood,57ee1fde:Yuzvendra Chahal,f986ca1a:Harshal Patel" },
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
const pts = (v: number) => `${v >= 0 ? "+" : "−"}${(Math.abs(v) * 100).toFixed(1)} pts`;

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
  return {
    ...DEFAULT_MATCH,
    ...(parseOver(query.get("over")) ?? {}),
    innings: query.get("innings") === "2" ? 2 : 1,
    runs: String(integer(query.get("runs"), 0, 400) ?? DEFAULT_MATCH.runs),
    wickets: String(integer(query.get("wickets"), 0, 10) ?? DEFAULT_MATCH.wickets),
    target: String(integer(query.get("target"), 1, 400) ?? (query.has("batter") && !query.has("runs") ? 186 : "")),
    venue: query.get("venue") || DEFAULT_MATCH.venue,
    battingTeam: query.get("batting_team") ?? "",
    bowlingTeam: query.get("bowling_team") ?? "",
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
  const currentRoute = useRoute();
  const active = route ?? currentRoute;
  const [presetRuns, setPresetRuns] = useState(0);
  return <WarRoom key={`${presetRuns}:${active.query}`} query={active.query} onRepeatPreset={() => setPresetRuns(count => count + 1)} />;
}

function WarRoom({ query, onRepeatPreset }: { query: URLSearchParams; onRepeatPreset: () => void }) {
  const meta = useMeta();
  const squads = useAsync((signal) => api.moneyballSquads(signal), "moneyball-squads");
  const [state, setState] = useState(() => matchControls(query));
  const [view, setView] = useState<"bowler" | "impact-sub">(query.get("mode") === "impact-sub" ? "impact-sub" : "bowler");
  const replaying = !query.has("scenario") && ["over", "runs", "wickets", "venue"].every((key) => query.has(key)) && !!parseOver(query.get("over"));
  const patch = (value: Partial<MatchControls>) => setState((current) => ({ ...current, ...value }));
  const groundOptions = [...new Set([state.venue, ...(meta?.grounds ?? []), DEFAULT_MATCH.venue])].filter(Boolean);
  const teamOptions = [...new Set([...Object.keys(squads.data?.squads ?? {}), state.battingTeam, state.bowlingTeam])].filter(Boolean).sort();
  const batting = squads.data?.squads[state.battingTeam];
  const bowling = squads.data?.squads[state.bowlingTeam];
  const live = scoreboard(state);
  const active = live && live.over < 20 && live.wickets < 10 && (live.target === null || live.runs < live.target) ? live : null;

  const resetReplay = () => {
    setState(DEFAULT_MATCH);
    replaceRoute("war-room", [], { mode: view === "impact-sub" ? view : undefined });
  };

  return (
    <div className="space-y-3">
      <PageHeader eyebrow="War Room" title="Tactical War Room" subtitle="Set the match state once to check live odds, plan the next over or evaluate an Impact Sub." compact />
      {replaying && <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-hair bg-turf-soft px-3 py-2 text-sm" role="status">
        <span>Replaying match state from Match Story</span>
        <button type="button" className="cc-action" onClick={resetReplay}>Reset</button>
      </div>}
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
          <Field label="Batting team" className="min-w-0 lg:col-span-2">
            <Select value={state.battingTeam} onChange={(battingTeam) => patch({ battingTeam })} options={teamOptions.filter((team) => team !== state.bowlingTeam)} placeholder="Choose a team" />
          </Field>
          <Field label="Bowling team" className="min-w-0 lg:col-span-2">
            <Select value={state.bowlingTeam} onChange={(bowlingTeam) => patch({ bowlingTeam })} options={teamOptions.filter((team) => team !== state.battingTeam)} placeholder="Choose a team" />
          </Field>
        </div>
        {squads.error != null && <ErrorBanner error={squads.error} onRetry={squads.reload} compact />}
      </Card>
      <LiveOdds match={live} batting={batting} bowling={bowling} wickets={Number(state.wickets)} />
      <Segmented size="sm" value={view} onChange={setView} options={[
        { value: "bowler", label: "Next-over bowler" }, { value: "impact-sub", label: "Impact Sub" },
      ]} />
      <div hidden={view !== "bowler"}>
        <BowlerOptimizer key={state.battingTeam + "|" + state.bowlingTeam} match={active} query={query} batting={batting} bowling={bowling} visible={view === "bowler"} />
      </div>
      <div hidden={view !== "impact-sub"} className="space-y-3">
        <TacticalPresetLinks presets={IMPACT_SUB_PRESETS} label="Impact Sub presets" onRepeat={onRepeatPreset} />
        <ImpactSubOptimizer key={state.battingTeam + "|" + state.bowlingTeam} match={active} batting={batting} bowling={bowling} query={query} visible={view === "impact-sub"} />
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

function LiveOdds({ match, batting, bowling, wickets }: { match: WinProbRequest | null; batting?: DefaultSquad; bowling?: DefaultSquad; wickets: number }) {
  const remainingBatters = batting?.batting_order.slice(wickets);
  const remainingBowlers = bowling?.bowling_options;
  const inputs = useDebounced(JSON.stringify({ match, remainingBatters, remainingBowlers }), 240);
  const key = JSON.stringify({ match, remainingBatters, remainingBowlers });
  const odds = useAsync(async (signal) => {
    const result = remainingBatters?.length || remainingBowlers?.length
      ? await api.winProbPlayerAware({ ...match!, remaining_batter_ids: remainingBatters, remaining_bowler_ids: remainingBowlers }, signal)
      : await api.winProb(match!, signal);
    return { key, result };
  }, inputs, match !== null && inputs === key);
  const result = odds.data?.key === key ? odds.data.result : null;
  const battingName = batting?.team ?? "Batting side";
  const bowlingName = bowling?.team ?? "Bowling side";
  return (
    <Card>
      <SectionTitle title="Live win probability" subtitle={remainingBatters?.length || remainingBowlers?.length ? "Includes player strength from the selected squads." : undefined} />
      {!match ? <p className="text-sm text-muted">Enter a valid match state to calculate live odds.</p>
        : result ? <>
          <div className="mb-2 flex flex-wrap justify-between gap-x-3 gap-y-1 text-sm">
            <span>{battingName} <strong className="num text-turf-strong">{pct(result.batting_win_prob, 1)}</strong></span>
            <span>{bowlingName} <strong className="num text-ink">{pct(result.bowling_win_prob, 1)}</strong></span>
          </div>
          <div className="h-2.5 overflow-hidden rounded-full bg-grid" aria-hidden="true">
            <div className="h-full bg-turf" style={{ width: fmtProb(result.batting_win_prob, 2) }} />
          </div>
        </> : odds.error != null && inputs === key ? <ErrorBanner error={odds.error} onRetry={odds.reload} compact />
          : <Skeleton className="h-8 w-full" />}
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
const MAX_BOWLERS = 6;
const MAX_CANDIDATES = 5;
const pickedPlayer = (hit: SearchHit): Picked | null => hit.kind === "player" ? {
  id: hit.player.player_id, label: hit.player.full_name || hit.player.name,
} : null;

function routePlayer(query: URLSearchParams, key: "batter" | "bowler" | "partner"): Picked | null {
  const id = query.get(key);
  return id ? { id, label: query.get(key + "_name") ?? id } : null;
}

function squadPlayer(squad: DefaultSquad | undefined, id: string | undefined): Picked | null {
  if (!squad || !id) return null;
  return { id, label: squad.key_xi.find((player) => player.player_id === id)?.full_name ?? id };
}

function PlayerChips({ players, onRemove }: { players: Picked[]; onRemove: (id: string) => void }) {
  return (
    <div className="flex flex-wrap gap-1.5">
      {players.map((player) => (
        <span key={player.id} className="inline-flex max-w-full items-center gap-1.5 rounded-full border border-hair bg-chalk px-2 py-1 text-xs font-semibold">
          <span className="truncate">{player.label}</span>
          <button type="button" className="shrink-0 rounded px-1 text-muted hover:text-crimson"
            onClick={() => onRemove(player.id)} aria-label={`Remove ${player.label}`}>×</button>
        </span>
      ))}
    </div>
  );
}

function BowlerOptimizer({ match, query, batting, bowling, visible }: {
  match: WinProbRequest | null; query: URLSearchParams; batting?: DefaultSquad; bowling?: DefaultSquad; visible: boolean;
}) {
  const [strikerPick, setStriker] = useState<Picked | null | undefined>(() => routePlayer(query, "batter") ?? undefined);
  const [nonStrikerPick, setNonStriker] = useState<Picked | null | undefined>(() => routePlayer(query, "partner") ?? undefined);
  const [bowlerPicks, setBowlers] = useState<Picked[] | null>(() => {
    const candidates = query.get("candidates");
    if (candidates) return candidates.split(",").slice(0, MAX_BOWLERS).flatMap((entry) => {
      const [id, label] = entry.split(":");
      return id ? [{ id, label: label || id }] : [];
    });
    const bowler = routePlayer(query, "bowler");
    return bowler ? [bowler] : null;
  });
  const res = useRunner<{ key: string; result: RecommendBowlerResponse }>();
  const striker = strikerPick === undefined ? squadPlayer(batting, batting?.batting_order[match?.wickets ?? 0]) : strikerPick;
  const nonStriker = nonStrikerPick === undefined ? squadPlayer(batting, batting?.batting_order[(match?.wickets ?? 0) + 1]) : nonStrikerPick;
  const bowlers = (bowlerPicks ?? (bowling?.bowling_options ?? []).slice(0, MAX_BOWLERS)
    .flatMap((id) => squadPlayer(bowling, id) ?? [])).filter(({ id }) => id !== striker?.id && id !== nonStriker?.id);
  const request: RecommendBowlerRequest | null = match && striker && bowlers.length > 0 ? {
    ...match, striker_id: striker.id, non_striker_id: nonStriker?.id === striker.id ? null : nonStriker?.id ?? null,
    bowler_ids: bowlers.map(({ id }) => id),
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
        <SectionTitle icon={<Shield size={16} />} title="Next-over bowler" subtitle="Compare up to six bowling options against the batters at the crease." />
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Striker"><SearchCombobox include={["players"]} placeholder="Choose a batter" selectedLabel={striker?.label}
            onSelect={(hit) => setStriker(pickedPlayer(hit))} onClear={() => setStriker(null)} /></Field>
          <Field label="Non-striker (optional)"><SearchCombobox include={["players"]} placeholder="Choose a batter" selectedLabel={nonStriker?.label}
            onSelect={(hit) => setNonStriker(pickedPlayer(hit))} onClear={() => setNonStriker(null)} /></Field>
          <div className="space-y-2 sm:col-span-2">
            <PlayerChips players={bowlers} onRemove={(id) => setBowlers(bowlers.filter((player) => player.id !== id))} />
            {bowlers.length < MAX_BOWLERS && <Field label="Candidate bowlers" className="w-full sm:max-w-xs">
              <SearchCombobox include={["players"]} variant="global" placeholder="Add a bowler"
                onSelect={(hit) => {
                  const player = pickedPlayer(hit);
                  if (player && player.id !== striker?.id && player.id !== nonStriker?.id && !bowlers.some(({ id }) => id === player.id)) setBowlers([...bowlers, player]);
                }} />
            </Field>}
          </div>
        </div>
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-hair pt-3">
          <span className="text-xs text-muted">{!match ? "Enter a match state with play remaining." : !request ? "Choose a striker and a bowler, or try a tactical preset above." : "Uses the shared score and venue."}</span>
          <button type="button" className="cc-action primary" onClick={run} disabled={!request || res.loading}>
            {res.loading ? <LoaderCircle size={14} className="animate-spin" /> : <Shield size={14} />} Recommend a bowler
          </button>
        </div>
      </Card>
      {res.error != null && !res.loading && <ErrorBanner error={res.error} onRetry={request ? run : undefined} />}
      {res.loading && <ResultsSkeleton />}
      {visible && !res.loading && res.data?.key === key && <Results d={res.data.result} />}
      {!res.loading && res.data && res.data.key !== key && <p role="status" className="text-xs text-amber">Match inputs changed. Run again for current recommendations.</p>}
    </div>
  );
}

function ImpactSubOptimizer({ match, batting, bowling, query, visible }: {
  match: WinProbRequest | null; batting?: DefaultSquad; bowling?: DefaultSquad; query: URLSearchParams; visible: boolean;
}) {
  const presetSide = query.get("side");
  const [side, setSide] = useState<"auto" | "batting" | "bowling">(presetSide === "batting" || presetSide === "bowling" ? presetSide : "auto");
  const [candidates, setCandidates] = useState<Picked[] | null>(null);
  const res = useRunner<{ key: string; result: ImpactSubResponse }>();
  const pool = useAsync((signal) => api.moneyballWar({ active_since: 2023, min_balls: 0, limit: 1000 }, signal),
    "impact-sub-war-pool", Boolean(batting && bowling));
  const squadNames = new Map([...(batting?.key_xi ?? []), ...(bowling?.key_xi ?? [])].map((player) => [player.player_id, player.full_name]));
  const poolNames = new Map((pool.data?.players ?? []).map((player) => [player.player_id, player.full_name]));
  const nameFor = (id: string) => squadNames.get(id) ?? poolNames.get(id) ?? candidates?.find((player) => player.id === id)?.label ?? id;
  const onField = new Set([...(batting?.xi_ids ?? []), ...(bowling?.xi_ids ?? [])]);
  const battingReserves = batting?.reserves ?? [];
  const bowlingReserves = bowling?.reserves ?? [];
  const available = side === "batting" ? battingReserves : side === "bowling" ? bowlingReserves : [
    ...battingReserves.slice(0, 3), ...bowlingReserves.slice(0, 3), ...battingReserves.slice(3), ...bowlingReserves.slice(3),
  ];
  const picks = (candidates ?? [...new Set(available)].filter((id) => !onField.has(id)).slice(0, MAX_CANDIDATES).map((id) => ({ id, label: nameFor(id) })))
    .map((player) => ({ ...player, label: nameFor(player.id) }));
  const request = match && batting && bowling && picks.length > 0 ? {
    ...match, side, batting_team_batters: batting.batting_order, bowling_team_bowlers: bowling.bowling_options, sub_candidates: picks.map(({ id }) => id),
  } : null;
  const key = JSON.stringify(request);
  const run = () => {
    if (!request) return;
    res.run(async (signal) => ({ key, result: await api.recommendImpactSub(request, signal) }));
  };
  usePresetRun(visible && query.has("scenario") && query.get("mode") === "impact-sub", !!request, run);
  const result = res.data?.key === key ? res.data.result : null;

  return (
    <div className="space-y-3">
      <Card>
        <SectionTitle title="Impact Sub recommendation" subtitle="Compare reserves against keeping the current XIs at this match state." />
        <div className="space-y-3">
          <Field label="Substitute for"><Segmented size="sm" value={side} onChange={(next) => { setSide(next); setCandidates(null); }} options={[
            { value: "auto", label: "Either side" }, { value: "batting", label: "Batting side" }, { value: "bowling", label: "Bowling side" },
          ]} /></Field>
          <PlayerChips players={picks} onRemove={(id) => setCandidates(picks.filter((player) => player.id !== id))} />
          {picks.length < MAX_CANDIDATES && <Field label="Substitute candidate" className="w-full sm:max-w-xs">
            <SearchCombobox include={["players"]} variant="global" placeholder="Add a reserve"
              onSelect={(hit) => {
                const player = pickedPlayer(hit);
                if (player && !onField.has(player.id) && !picks.some(({ id }) => id === player.id)) setCandidates([...picks, player]);
              }} />
          </Field>}
          {candidates && <button type="button" className="cc-action" onClick={() => setCandidates(null)}>Use squad reserves</button>}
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
        <SectionTitle title={result.recommendations.find((candidate) => candidate.player_id === result.recommended_player_id)?.full_name
          ? `Send on ${nameFor(result.recommended_player_id!)}` : "Keep the current XI"}
          subtitle={`No-sub win probability ${pct(result.no_sub_win_prob, 1)} across ${fmtInt(result.n_sims)} simulations.`} />
        <ul className="divide-y divide-hair">
          {result.recommendations.map((candidate) => (
            <li key={candidate.player_id} className="py-2 text-sm">
              <div className="flex flex-wrap items-baseline justify-between gap-x-3">
                <a className="font-semibold hover:underline" href={href("players", [candidate.player_id])}>{candidate.full_name}</a>
                <span className={cx("num font-semibold", candidate.wp_gain_vs_no_sub >= 0 ? "text-turf-strong" : "text-crimson")}>
                  {pts(candidate.wp_gain_vs_no_sub)} · {pct(candidate.expected_win_prob, 1)} win
                </span>
              </div>
              <p className="text-xs text-muted">{candidate.tactical_rationale} Replaces {nameFor(candidate.replaced_player_id)}.</p>
            </li>
          ))}
          {result.ineligible_candidates.map((candidate) => (
            <li key={candidate.player_id} className="py-2 text-xs text-muted">{nameFor(candidate.player_id)} · {candidate.reason}</li>
          ))}
        </ul>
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

function Results({ d }: { d: RecommendBowlerResponse }) {
  const ms = d.match_state;
  const bowlWp = ms.current_bowling_win_prob;
  const ballsLeft = 120 - Math.floor(ms.over) * 6 - Math.round((ms.over % 1) * 10);
  const situation =
    ms.innings === 2 && isNum(ms.target)
      ? `${ms.runs}/${ms.wickets} after ${ms.over} overs · need ${ms.target - ms.runs} off ${ballsLeft}`
      : `${ms.runs}/${ms.wickets} after ${ms.over} overs · 1st innings`;
  const batters = [d.striker?.full_name, d.non_striker?.full_name].filter(Boolean).join(" & ");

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
          <div className="w-full sm:w-72">
            <div className="flex items-baseline justify-between">
              <span className="text-[11px] font-semibold uppercase tracking-wider text-muted">Bowling side win prob. now</span>
              <span className="num text-[28px] font-extrabold text-turf">{pct(bowlWp, 1)}</span>
            </div>
            <div className="mt-2 flex h-2.5 overflow-hidden rounded-full bg-amber-soft">
              <div className="h-full bg-turf" style={{ width: `${Math.max(0, Math.min(1, bowlWp)) * 100}%` }} />
            </div>
            <div className="mt-1 flex justify-between text-[10px] font-semibold text-muted">
              <span>Bowling {pct(bowlWp)}</span>
              <span>Batting {pct(1 - bowlWp)}</span>
            </div>
          </div>
        </div>
      </Card>

      <div className="grid gap-3 md:grid-cols-2">
        {d.recommendations.map((r) => (
          <BowlerCard key={r.bowler_id} r={r} best={r.rank === 1} worst={r.rank === d.recommendations.length && d.recommendations.length > 2} match={d} />
        ))}
      </div>

      <SwingChart recs={d.recommendations} />
    </div>
  );
}

function BowlerCard({ r, best, worst, match }: { r: BowlerRecommendation; best: boolean; worst: boolean; match: RecommendBowlerResponse }) {
  const up = r.expected_wp_swing >= 0;
  return (
    <div className={cx("flex flex-col rounded-2xl border bg-white p-4 shadow-sm", best ? "border-emerald-300 ring-2 ring-emerald-500/20" : "border-hair")}>
      <div className="flex items-start gap-3">
        <span className={cx("num flex h-9 w-9 shrink-0 items-center justify-center rounded-xl text-[15px] font-extrabold", best ? "bg-emerald-600 text-white" : "bg-chalk text-ink-soft")}>#{r.rank}</span>
        <div className="min-w-0 flex-1">
          <a href={href("players", [r.bowler_id])} className="block truncate text-[15px] font-bold text-ink hover:text-turf hover:underline">
            {r.full_name}
          </a>
          <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
            {r.bowling_type && <Pill>{r.bowling_type}</Pill>}
            {best && <Pill tone="turf">Best option</Pill>}
            {worst && <Pill tone="crimson">Avoid here</Pill>}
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

      <div className="mt-3 grid grid-cols-3 gap-2">
        <Metric label="Exp. runs" value={fmtNum(r.expected_over_runs, 1)} />
        <Metric label="Wicket chance" value={pct(r.expected_wicket_prob)} />
        <Metric label="Bowl WP after" value={pct(r.expected_bowling_win_prob_after, 1)} accent={best} />
      </div>

      <div className="mt-3 flex items-center gap-1.5 text-[12px] text-ink-soft">
        <History size={13} className="shrink-0 text-muted" />
        {r.historical_h2h_balls > 0 ? (
          <span className="num">
            Head-to-head vs these batters: {r.historical_h2h_balls} balls · SR {fmtNum(r.historical_h2h_sr)} · {r.historical_h2h_dismissals} {r.historical_h2h_dismissals === 1 ? "dismissal" : "dismissals"}
          </span>
        ) : (
          <span>No head-to-head history with these batters.</span>
        )}
      </div>
      <p className="mt-2 rounded-lg bg-chalk px-3 py-2 text-[12px] leading-relaxed text-ink-soft">{r.tactical_rationale}</p>
      <a className="mt-3 inline-flex w-fit items-center gap-1 text-xs font-semibold text-turf-strong hover:underline" href={href("matchup", [], {
        batter: match.striker.player_id, batter_name: match.striker.full_name, bowler: r.bowler_id, bowler_name: r.full_name,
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

function SwingChart({ recs }: { recs: BowlerRecommendation[] }) {
  const data = recs.map((r) => ({
    name: r.full_name.split(" ").slice(-1)[0] ?? r.full_name,
    full: r.full_name,
    swing: Number((r.expected_wp_swing * 100).toFixed(2)),
    runs: r.expected_over_runs,
    best: r.rank === 1,
  }));
  const height = Math.max(160, data.length * 44 + 40);
  return (
    <Card>
      <SectionTitle title="Win-probability swing vs expected runs" subtitle="Left: points of bowling-side win probability gained (green) or lost (red) over the over. Right: runs the model expects the over to cost." />
      <div className="grid gap-6 md:grid-cols-2">
        <div className="min-w-0">
          <div className="mb-1 text-xs font-semibold text-ink-soft">ΔWP (pts)</div>
          <ResponsiveContainer width="100%" height={height}>
            <BarChart data={data} layout="vertical" margin={{ top: 4, right: 12, bottom: 0, left: 4 }}>
              <CartesianGrid horizontal={false} stroke={C.grid} />
              <XAxis type="number" {...axisProps} tickFormatter={(v: number) => v.toFixed(1)} />
              <YAxis type="category" dataKey="name" {...axisProps} width={98} tick={{ ...axisProps.tick, fontSize: 11 }} />
              <ReferenceLine x={0} stroke={C.muted} />
              <Tooltip {...tooltipProps} labelFormatter={(_, p) => p?.[0]?.payload?.full ?? ""} formatter={(v) => [`${Number(v) >= 0 ? "+" : ""}${Number(v).toFixed(1)} pts`, "ΔWP"]} />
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
      sortValue: (r) => r.win_pct_without_sub,
      render: (r) => {
        const n = r.matches_2023_26 - r.impact_sub_matches;
        return <span className="text-ink-soft" title={`${n} match${n === 1 ? "" : "es"} without a sub`}>{fmtPct(r.win_pct_without_sub, 0)}<span className="ml-1 text-[10px] text-muted">({fmtInt(n)})</span></span>;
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
              {p.full_name} <span className="num text-muted">×{p.matches}</span>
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
        subtitle="Sub used = share of matches with a substitution. The bars split that share into batter and bowler subs; the line is the win rate in those matches. Win % without a sub rests on very few matches, so read it loosely."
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
