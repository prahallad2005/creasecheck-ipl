import { usePrefs } from "../lib/prefs";
import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { ArrowDown, ArrowUp, ArrowUpRight, Loader2, Play, Sparkles, Trophy } from "lucide-react";
import MatchHub, { HubTabs, shortFranchise } from "../components/MatchHub";
import { ReadStrip } from "../components/ReadStrip";
import { SearchCombobox } from "../components/SearchCombobox";
import { ShareCardButton } from "../components/ShareCardButton";
import { Card, EmptyState, ErrorBanner, Field, Pill, Select, Skeleton, cx, franchiseColor, inputCls, sortRows, type Column, type SortDir } from "../components/ui";
import { api } from "../lib/api";
import { formatInningsScore, fmtCount, fmtInt, fmtNum, fmtProb, fmtSigned, shortVenue } from "../lib/format";
import { useAsync, useRunner } from "../lib/hooks";
import { href, parseHash, useRoute, type Route } from "../lib/router";
import { readCustomXiHandoff, SQUAD_SEASON_OPTIONS, useSimulatorSquads, type CustomXiHandoff } from "./SimulatorPage";
import type { DefaultSquad, JevChip, JevScenarioResponse, SeasonDelta, SeasonOverride, SeasonStanding, SeasonBracketProbability, SeasonPlayoffSlot, SeasonSave, SeasonSaveCompletedFixture, SeasonSaveFixture, SimulateSeasonRequest, SimulationEra } from "../types/api";

const ERA_OPTIONS: { value: SimulationEra; label: string }[] = [
  { value: "impact_sub", label: "Impact Sub Era" },
  { value: "pre_impact_sub", label: "Pre-Impact Sub" },
  { value: "all_time", label: "All-Time" },
];

const MI = "Mumbai Indians";
const BUMRAH = "462411b3";


const IMPACT_SUB_START = 2023;

function scenarioBody(n: number, era: SimulationEra, override: SeasonOverride | null, squadSeason: string): SimulateSeasonRequest {
  return { n_seasons: n, era, squad_season: squadSeason, ...(override ? { overrides: override } : {}) };
}

function scenarioKey(era: SimulationEra, n: number, team: string, remove: string, replacement: string | undefined, xi?: string[]) {
  return JSON.stringify([era, n, team, remove, replacement ?? "", xi ?? []]);
}

function eraForSeason(year: string): SimulationEra {
  return Number(year) < IMPACT_SUB_START ? "pre_impact_sub" : "impact_sub";
}

type SeasonScenario = { team: string; remove: string; replacement: Picked | null; labels: Record<string, string>; text: string };

type SeasonLens = "save" | "odds";
type SeasonTab = "table" | "playoffs" | "awards" | "fixtures";
const LEGACY_SAVE_KEY = "creasecheck:season_save_v1";
const saveKey = (season: string) => `creasecheck:season_save_v2:${season}`;
const LENS_KEY = "creasecheck:season_lens";
const SEASON_TABS: { value: SeasonTab; label: string }[] = [
  { value: "table", label: "Table" }, { value: "playoffs", label: "Playoffs" },
  { value: "awards", label: "Awards" }, { value: "fixtures", label: "Fixtures" },
];

function restoreSave(season: string): SeasonSave | null {
  try {
    const stored = localStorage.getItem(saveKey(season)) ?? (season === "2027" ? localStorage.getItem(LEGACY_SAVE_KEY) : null);
    const save = JSON.parse(stored ?? "null") as SeasonSave | null;
    if (save?.schema_version === 1 && Number.isInteger(save.seed) && Number.isInteger(save.next_fixture_index)
      && String(save.squad_season ?? 2027) === season
      && Array.isArray(save.fixtures) && Array.isArray(save.standings) && Array.isArray(save.completed_fixtures)
      && save.awards && save.playoffs && save.player_totals) return save;
  } catch {
    // The season remains playable when browser storage is unavailable.
  }
  return null;
}

export default function SeasonSimulatorView({ route, visible = true }: { route?: Route; visible?: boolean } = {}) {
  const currentRoute = useRoute();
  const active = route ?? currentRoute;
  const [handoff, setHandoff] = useState(() => readCustomXiHandoff(active));
  const [missingHandoff, setMissingHandoff] = useState(() => !handoff && active.query.get("handoff") === "custom-xi");
  const [scenario, setScenario] = useState<SeasonScenario | null>(null);
  const [squadSeason, setSquadSeason] = useState(() => {
    const years = ["squad_season", "season_from"].map(key => active.query.get(key));
    return years.find(year => SQUAD_SEASON_OPTIONS.some(option => option.value === year)) ?? (handoff ? "2027" : "2026");
  });
  const selectSeason = (year: string, nextScenario: SeasonScenario | null = null) => {
    setScenario(nextScenario);
    setSquadSeason(year);
    const query = Object.fromEntries(parseHash(window.location.hash).query);
    if (nextScenario) {
      delete query.handoff;
      query.team = nextScenario.team;
      query.remove_player_id = nextScenario.remove;
      query.add_player_id = nextScenario.replacement?.id ?? "";
      query.whatif = nextScenario.text;
    }
    window.history.replaceState(null, "", href("simulator", [], { ...query, mode: "season", squad_season: year }));
  };
  return <SeasonStudio key={squadSeason} route={active} visible={visible} squadSeason={squadSeason} onSeason={selectSeason} scenario={scenario}
    handoff={squadSeason === "2027" ? handoff : null} missingHandoff={squadSeason === "2027" && missingHandoff}
    onClearHandoff={() => { setHandoff(null); setMissingHandoff(false); }} />;
}

function SeasonStudio({ route, visible, squadSeason, onSeason, scenario, handoff, missingHandoff, onClearHandoff }: {
  route: Route; visible: boolean; squadSeason: string; onSeason: (year: string, scenario?: SeasonScenario) => void;
  scenario: SeasonScenario | null;
  handoff: CustomXiHandoff | null; missingHandoff: boolean; onClearHandoff: () => void;
}) {
  const { favoriteTeam } = usePrefs();
  const squads = useSimulatorSquads(squadSeason);
  const [restored] = useState(() => restoreSave(squadSeason));
  const [lens, setLens] = useState<SeasonLens>(() => {
    if (handoff) return "save";
    if (scenario || route.query.get("whatif")) return "odds";
    try { if (restored && sessionStorage.getItem(LENS_KEY) === "save") return "save"; } catch { /* Storage is optional. */ }
    return "odds";
  });
  const [tab, setTab] = useState<SeasonTab>("table");
  const [focus, setFocus] = useState<string | null>(() => route.query.get("focus"));
  const [era, setEra] = useState<SimulationEra>(() => eraForSeason(squadSeason));
  const [team, setTeam] = useState(() => scenario?.team ?? handoff?.team ?? (route.query.get("handoff") === "custom-xi" ? "" : route.query.get("team") ?? ""));
  const [remove, setRemove] = useState(() => scenario?.remove ?? (handoff ? "" : route.query.get("remove_player_id") ?? ""));
  const [replacement, setReplacement] = useState<Picked | null>(() => {
    const id = route.query.get("add_player_id");
    return scenario ? scenario.replacement : !handoff && id ? { id, name: id } : null;
  });
  const [resolvedNames, setResolvedNames] = useState<Record<string, string>>(() => scenario?.labels ?? {});
  const [selected, setSelected] = useState<{ save: SeasonSave; index: number; from: "Fixtures" | "Playoffs" } | null>(null);
  const [storageError, setStorageError] = useState(false);
  const [confirmReset, setConfirmReset] = useState(false);
  const newSeasonButton = useRef<HTMLButtonElement>(null);
  const openFrom = useRef<HTMLElement | null>(null);
  const retryLive = useRef<(() => void) | undefined>(undefined);
  const tabId = useId();
  const handoffStarted = useRef(false);
  const live = useRunner<SeasonSave>();

  const { teams, nameOf } = useMemo(() => {
    const teams = Object.keys(squads.data?.squads ?? {}).sort();
    const nameOf = new Map<string, string>();
    for (const squad of Object.values(squads.data?.squads ?? {})) {
      for (const player of squad.key_xi) nameOf.set(player.player_id, player.display_name || player.full_name);
    }
    return { teams, nameOf };
  }, [squads.data]);
  const xi = squads.data?.squads[team]?.key_xi ?? [];
  const draft: SeasonOverride | null = handoff ? { team: handoff.team, custom_xi_ids: handoff.xi_ids }
    : team && remove ? { team, remove_player_id: remove, replacement_player_id: replacement?.id ?? null } : null;
  const key = scenarioKey(era, 300, team, remove, replacement?.id, handoff?.xi_ids);
  const [submitted, setSubmitted] = useState(() => ({
    body: scenarioBody(300, era, draft, squadSeason),
    key: scenarioKey(era, 300, draft?.team ?? "", draft?.remove_player_id ?? "", replacement?.id, handoff?.xi_ids),
    handoff, attempt: 0,
  }));
  const sim = useAsync(async (signal) => ({ ...submitted, result: await api.simulateSeason(submitted.body, signal) }),
    submitted.attempt + "|" + submitted.key, lens === "odds");
  const run = (next: SeasonOverride | null = draft, nextKey = key, nextHandoff = handoff, nextEra = era) => setSubmitted((previous) => ({
    body: scenarioBody(300, nextEra, next, squadSeason), key: nextKey, handoff: nextHandoff, attempt: previous.attempt + 1,
  }));

  const clear = () => {
    onClearHandoff();
    setTeam("");
    setRemove("");
    setReplacement(null);
    const query = Object.fromEntries(parseHash(window.location.hash).query);
    for (const name of ["handoff", "team", "remove_player_id", "add_player_id", "whatif"]) delete query[name];
    window.history.replaceState(null, "", href("simulator", [], { ...query, mode: "season" }));
    run(null, scenarioKey(era, 300, "", "", undefined), null);
  };
  const pickTeam = (value: string) => { setTeam(value); setRemove(""); setReplacement(null); };
  const bumrahPreset = () => {
    setTeam(MI);
    setRemove(BUMRAH);
    setReplacement(null);
    run({ team: MI, remove_player_id: BUMRAH }, scenarioKey(era, 300, MI, BUMRAH, undefined));
  };
  const displayed = sim.data?.attempt === submitted.attempt ? sim.data : null;
  const data = displayed?.result;
  const applied = data?.overrides_applied;
  const deltas = data?.baseline_comparison;
  const focusDelta = deltas?.find((delta) => delta.team === applied?.team);
  const shownHandoff = displayed?.handoff;
  const changed = displayed != null && displayed.key !== key;
  const incomplete = !handoff && Boolean(team || remove || replacement) && (!team || !remove);
  const absent = !handoff && !!remove && xi.length > 0 && !xi.some((player) => player.player_id === remove);
  const canRun = !incomplete && !absent && (!draft || teams.includes(draft.team));
  const name = (id: string) => nameOf.get(id) ?? resolvedNames[id] ?? (replacement?.id === id ? replacement.name : id);
  const leader = data?.standings.reduce<SeasonStanding | null>((best, row) => !best || row.title_prob > best.title_prob ? row : best, null);
  const candidate = live.data ?? restored;
  const savedOverride = candidate?.overrides_applied;
  const saveMatchesHandoff = handoff && savedOverride?.team === handoff.team && "custom_xi_ids" in savedOverride
    && savedOverride.custom_xi_ids.join(",") === handoff.xi_ids.join(",");
  const save = !handoff || saveMatchesHandoff ? candidate : null;
  const focusTeams = [...new Set((save?.standings ?? data?.standings ?? []).map((row) => row.team).concat(teams))].sort();
  const preferredFocus = focus ?? save?.user_team ?? handoff?.team ?? favoriteTeam ?? "";
  const focused = focusTeams.includes(preferredFocus) ? preferredFocus : "";
  const savePending = live.loading;
  const latestFixture = save?.completed_fixtures.at(-1);
  const remaining = save?.fixtures.slice(save.next_fixture_index) ?? [];
  const leagueRemaining = remaining.filter(fixture => fixture.stage === "League").length;
  const nextFocused = focused ? remaining.findIndex(fixture => fixture.home === focused || fixture.away === focused) : -1;
  const finalStanding = save?.champion && focused ? save.standings.find(row => row.team === focused) : undefined;
  const changeLens = (next: SeasonLens) => {
    setConfirmReset(false);
    setLens(next);
    if (next === "odds" && tab === "fixtures") setTab("table");
    try { sessionStorage.setItem(LENS_KEY, next); } catch { /* Storage is optional. */ }
  };
  const runLive = (load: (signal: AbortSignal) => Promise<SeasonSave>) => {
    const execute = () => live.run(async (signal) => {
      const next = await load(signal);
      if (!signal.aborted) {
        try {
          localStorage.setItem(saveKey(squadSeason), JSON.stringify(next));
          setStorageError(false);
        } catch { setStorageError(true); }
      }
      return next;
    });
    retryLive.current = execute;
    execute();
  };
  const playSeason = (full = false) => {
    if (!canRun || savePending) return;
    changeLens("save");
    const seed = Math.floor(Math.random() * 2 ** 32);
    runLive(async (signal) => {
      const started = await api.seasonSaveInit({ seed, era, overrides: draft, user_team: focused || null, squad_season: squadSeason }, signal);
      return full ? api.seasonSaveAdvance({ save: started, count: started.fixtures.length }, signal) : started;
    });
  };
  useEffect(() => {
    if (!visible || !handoff || !canRun || save || savePending || handoffStarted.current) return;
    const timer = window.setTimeout(() => {
      handoffStarted.current = true;
      playSeason();
    }, 0);
    return () => window.clearTimeout(timer);
  }, [visible, handoff, canRun, save, savePending, playSeason]);
  const advance = (count: number, untilUserFixture = false) => {
    if (!save || savePending || count <= 0) return;
    setConfirmReset(false);
    runLive((signal) => api.seasonSaveAdvance({ save, count, until_user_fixture: untilUserFixture,
      focus_team: untilUserFixture ? focused : undefined }, signal));
  };
  const openFixture = (index: number, from: "Fixtures" | "Playoffs", element: HTMLElement) => {
    if (!save) return;
    openFrom.current = element;
    setSelected({ save, index, from });
  };
  const closeFixture = () => {
    setSelected(null);
    requestAnimationFrame(() => openFrom.current?.focus());
  };

  return (
    <div className="min-w-0 space-y-3">
      <Card pad={false} className="space-y-2.5 p-2.5 sm:p-3">
        <div className="flex flex-wrap items-end gap-2">
          <Field label="Squad season" className="w-56 max-w-full"><Select value={squadSeason} onChange={onSeason} options={SQUAD_SEASON_OPTIONS} /></Field>
          <div className="flex flex-wrap gap-1" role="group" aria-label="Quick squad seasons">
            {["2026", "2027", "2025", "2024", "2020", "2016"].map(year => <button type="button" key={year}
              aria-pressed={year === squadSeason} onClick={() => onSeason(year)}
              className="rounded-full border border-hair bg-paper px-2.5 py-1 text-xs font-semibold hover:border-ink aria-pressed:border-ink aria-pressed:bg-ink aria-pressed:text-white">
              {year === "2027" ? "2027 Pre-Auction" : year}
            </button>)}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" className={cx("cc-action", lens === "save" && "primary")}
            disabled={savePending || (!save && !canRun)} onClick={() => save ? changeLens("save") : playSeason()}>
            {savePending ? <Loader2 size={14} className="animate-spin" /> : <Play size={14} />}
            {save ? "Resume Interactive Season" : savePending ? "Starting season…" : "Start Interactive Season"}
          </button>
          <button type="button" className={cx("cc-action", lens === "odds" && "primary")} disabled={!canRun || sim.loading}
            onClick={() => { changeLens("odds"); run(); }}>{sim.loading ? "Simulating…" : "Run 300-Season Odds"}</button>
          {data && lens === "odds" && <span className="num text-xs text-muted sm:ml-auto">
            {fmtInt(data.n_seasons)} seasons · {data.league_matches + data.playoff_matches} matches each
          </span>}
        </div>
        {squads.data ? <Pill tone="turf">{squads.data.label} · {squads.data.teams_count} teams</Pill> :
          squads.error != null ? <ErrorBanner error={squads.error} onRetry={squads.reload} compact /> : <Skeleton className="h-5 w-48" />}
        {squadSeason === "2027" && <p className="rounded-lg border border-hair bg-chalk px-2.5 py-2 text-xs text-muted">
          {handoff ? `Simulating your drafted ${handoff.team} IPL 2027 XI` : <>
            Using IPL 2027 pre-auction retained squads. <a className="font-semibold text-turf-strong hover:underline" href={href("moneyball", [], { tab: "auction" })}>Run the Mini-Auction to fill open slots.</a>
          </>}
        </p>}
        {handoff && <CustomXiBanner handoff={handoff} onClear={clear} loading={sim.loading}
          delta={applied && "custom_xi_ids" in applied && shownHandoff === handoff && !changed ? focusDelta : undefined} />}
        {missingHandoff && <p className="text-xs text-amber">No complete custom XI was available in this session.</p>}
        <details className="rounded-lg border border-hair bg-chalk/65 px-2.5 py-2">
          <summary className="cursor-pointer text-sm font-semibold">Scenario &amp; What-If</summary>
          <div className="mt-2 space-y-2.5">
            <Field label="Era" className="max-w-xs"><Select value={era} onChange={(value) => setEra(value as SimulationEra)} options={ERA_OPTIONS} /></Field>
            {!handoff && <>
              <SeasonPrompt team={team} remove={remove} replacement={replacement} teams={teams} xi={xi} name={name}
                initialText={scenario?.text ?? route.query.get("whatif") ?? ""}
                onRead={(next, resolved, year) => {
                  if (year && year !== squadSeason) {
                    onSeason(year, next);
                    return;
                  }
                  setTeam(next.team);
                  setRemove(next.remove);
                  setReplacement(next.replacement);
                  setResolvedNames((previous) => ({ ...previous, ...next.labels }));
                  if (!resolved || (!year && !(next.team && next.remove))) return;
                  onSeason(squadSeason, next);
                  const nextEra = year ? eraForSeason(year) : era;
                  const replacementId = next.replacement?.id;
                  const override = next.team && next.remove
                    ? { team: next.team, remove_player_id: next.remove, replacement_player_id: replacementId ?? null } : null;
                  setEra(nextEra);
                  changeLens("odds");
                  setTab("table");
                  run(override, scenarioKey(nextEra, 300, override?.team ?? "", override?.remove_player_id ?? "", replacementId), null, nextEra);
                }} />
              <div className="grid min-w-0 gap-2 sm:grid-cols-3">
                <Field label="Team"><Select value={team} onChange={pickTeam}
                  options={[...new Set([...teams, ...(team ? [team] : [])])]} placeholder="Choose a franchise" /></Field>
                <Field label="Remove from XI"><Select value={remove} onChange={setRemove}
                  options={[
                    ...xi.map((player) => ({ value: player.player_id, label: (player.display_name || player.full_name) + " · " + player.role })),
                    ...(remove && !xi.some((player) => player.player_id === remove) ? [{ value: remove, label: name(remove) }] : []),
                  ]} placeholder={team ? "Choose from the XI" : "Pick a team first"} /></Field>
                <Field label="Replacement (optional)"><SearchCombobox placeholder="Best reserve if left empty" include={["players"]}
                  selectedLabel={replacement?.name ?? null} onClear={() => setReplacement(null)}
                  onSelect={(hit) => { if (hit.kind === "player") setReplacement({ id: hit.player.player_id, name: hit.player.display_name || hit.player.full_name || hit.player.name }); }} /></Field>
              </div>
              {absent && <p role="status" className="text-xs text-amber">{name(remove)} is outside the current {team} XI.</p>}
            </>}
            <div className="flex flex-wrap items-center gap-2">
              {!handoff && <>
                {squads.data?.squads[MI]?.xi_ids.includes(BUMRAH) && <button type="button" className="cc-action" disabled={sim.loading} onClick={() => { changeLens("odds"); bumrahPreset(); }}>What if MI lose Bumrah?</button>}
                {(team || remove || replacement) && <button type="button" className="cc-action" onClick={clear}>Baseline</button>}
              </>}
            </div>
          </div>
        </details>
      </Card>

      {lens === "save" && <>
        {savePending && <p role="status" className="flex items-center gap-2 text-xs text-muted"><Loader2 size={14} className="animate-spin" /> Simulating fixtures…</p>}
        {live.error != null && <ErrorBanner error={live.error} onRetry={retryLive.current} compact />}
        {storageError && <p role="status" className="text-xs text-amber">Browser storage is unavailable. This season will reset after a refresh.</p>}
        {save && <Card pad={false} className="space-y-2 p-2.5 sm:p-3">
          <div className="flex flex-wrap items-end justify-between gap-2">
            <div>
              <h2 className="font-bold text-ink">{save.champion ? "Season complete · Champion " + shortFranchise(save.champion) + " 🏆"
                : "Played " + save.next_fixture_index + " / " + save.fixtures.length + " · " +
                  (save.fixtures[save.next_fixture_index]?.stage === "League" ? "League stage" : "Playoffs")}</h2>
              <p className="num text-xs text-muted">Seed {save.seed} · {ERA_OPTIONS.find((option) => option.value === save.era)?.label}</p>
            </div>
            <Field label="Team focus" className="w-36">
              <Select value={focused} onChange={setFocus} placeholder="All Teams" options={focusTeams.map((value) => ({ value, label: shortFranchise(value) }))} />
            </Field>
          </div>
          <div className="flex flex-wrap gap-1.5">
            <button type="button" className="cc-action primary" disabled={savePending || save.next_fixture_index >= save.fixtures.length}
              onClick={() => advance(1)}><Play size={13} /> Play Next Match</button>
            <button type="button" className="cc-action" disabled={savePending || save.next_fixture_index >= save.fixtures.length}
              onClick={() => advance(Math.min(5, save.fixtures.length - save.next_fixture_index))}>Sim Round (5)</button>
            {focused && <button type="button" className="cc-action" disabled={savePending || nextFocused <= 0}
              onClick={() => { setTab("fixtures"); advance(nextFocused, true); }}>Sim to my next match</button>}
            {leagueRemaining > 0 ? <button type="button" className="cc-action" disabled={savePending}
              onClick={() => { setTab("playoffs"); advance(leagueRemaining); }}>Sim League Stage</button>
              : <button type="button" className="cc-action" disabled={savePending || !remaining.length}
                onClick={() => { setTab("playoffs"); advance(remaining.length); }}>Sim Playoffs</button>}
            <button ref={newSeasonButton} type="button" className="cc-action" disabled={savePending || !canRun} aria-expanded={confirmReset}
              onClick={() => save.next_fixture_index > 0 ? setConfirmReset(true) : playSeason()}>New Season</button>
          </div>
          {confirmReset && <div role="group" aria-label="Reset current season?" className="flex flex-wrap items-center gap-2 rounded-lg border border-amber/30 bg-amber-soft px-3 py-2 text-sm">
            <strong className="mr-auto">Reset current season?</strong>
            <button type="button" className="cc-action" autoFocus onClick={() => {
              setConfirmReset(false);
              newSeasonButton.current?.focus();
            }}>Cancel</button>
            <button type="button" className="cc-action primary" disabled={savePending || !canRun} onClick={() => playSeason()}>Confirm Reset</button>
          </div>}
        </Card>}
        {save?.champion && <Card className="border-turf/30 bg-turf-soft">
          <h2 className="font-bold text-turf-strong">Your Season Summary</h2>
          <p className="text-sm">{finalStanding && <>{finalStanding.team} finished #{save.standings.indexOf(finalStanding) + 1} in the league
            ({finalStanding.W}W–{finalStanding.L}L, NRR {fmtSigned(finalStanding.NRR, 2)}) · </>}Champion: <strong>{save.champion}</strong></p>
        </Card>}
      </>}

      <div className="flex flex-wrap items-center justify-between gap-1 border-b border-hair">
        <HubTabs id={tabId} label="Season views" value={tab} onChange={setTab}
          options={SEASON_TABS.filter((option) => lens === "save" || option.value !== "fixtures")} />
        {lens === "odds" && leader && data && <div className="pb-1"><ShareCardButton
          title={applied ? applied.team + " · IPL season simulation" : "IPL season title odds"}
          eyebrow={applied ? "Season what-if" : "Season baseline"}
          verdict={`${fmtInt(data.n_seasons)} simulated ${data.league_matches + data.playoff_matches}-match seasons · ${ERA_OPTIONS.find((item) => item.value === data.era)?.label ?? data.era}`}
          heroLabel={(applied?.team ?? leader.team) + " title chance"}
          heroStat={fmtProb(data.standings.find((row) => row.team === applied?.team)?.title_prob ?? leader.title_prob)}
          subStats={[...data.standings].sort((a, b) => b.title_prob - a.title_prob).slice(0, 3).map((row) => ({ label: row.team, value: fmtProb(row.title_prob) }))}
          filename="creasecheck-season-odds" /></div>}
      </div>
      <div id={tabId + "-panel"} role="tabpanel" aria-labelledby={tabId + "-" + tab} tabIndex={0} className="min-w-0 space-y-3">
        {lens === "odds" ? <>
          {sim.error != null && <ErrorBanner error={sim.error} onRetry={sim.reload} compact />}
          {changed && <div role="status" className="rounded-lg border border-amber/30 bg-amber-soft px-3 py-2 text-sm">Scenario inputs changed — run again</div>}
          {tab === "awards" && <StartSeasonAwards resume={!!save} disabled={savePending || (!save && !canRun)}
            onPlay={() => save ? changeLens("save") : playSeason(true)} />}
          {!data && sim.loading && tab !== "awards" && <Card><Skeleton className="h-64" /></Card>}
          {data && tab === "table" && <>
            {applied && "remove_player_id" in applied && focusDelta && <ImpactBanner team={applied.team} removed={applied.removed_player_name || nameOf.get(applied.remove_player_id) || "Selected player"}
              replacement={applied.replacement_player_name || nameOf.get(applied.replacement_player_id) || "Replacement player"} fromReserves={applied.replacement_from_reserves} delta={focusDelta}
              others={(deltas ?? []).filter((row) => row.team !== applied.team)} />}
            {applied && "custom_xi_ids" in applied && shownHandoff && (shownHandoff !== handoff || changed) && focusDelta &&
              <CustomXiBanner handoff={shownHandoff} delta={focusDelta} />}
            <ProjectedTable standings={data.standings} leader={leader} deltas={deltas} focus={applied?.team ?? focused} />
            {data.position_probs && <PositionMatrix standings={data.standings} position={data.position_probs} focus={focused} />}
          </>}
          {data && tab === "playoffs" && <SeasonBracket odds={data.bracket_odds} focus={focused} />}
        </> : save ? <>
          {tab === "table" && <>
            {latestFixture && <button type="button" onClick={event => openFixture(latestFixture.fixture_index, "Fixtures", event.currentTarget)}
              className="surface-night flex w-full flex-wrap items-center justify-between gap-2 px-3 py-2.5 text-left text-sm hover:border-mint">
              <span><span className="mr-2 text-xs font-bold text-mint">LAST MATCH</span><FixtureScore fixture={latestFixture} /></span>
              <span className="inline-flex items-center gap-1 whitespace-nowrap text-xs font-bold text-mint">Open MatchHub <ArrowUpRight size={14} /></span>
            </button>}
            <LiveTable save={save} focus={focused} />
          </>}
          {tab === "playoffs" && <SeasonBracket save={save} focus={focused} onOpen={(index, element) => openFixture(index, "Playoffs", element)} />}
          {tab === "awards" && <SeasonAwards save={save} />}
          {tab === "fixtures" && <SeasonFixtures save={save} focus={focused} onFocus={setFocus}
            onOpen={(index, element) => openFixture(index, "Fixtures", element)} />}
        </> : !savePending && (tab === "awards" ? <StartSeasonAwards disabled={!canRun} onPlay={() => playSeason(true)} />
          : <EmptyState title="Start a playable season" hint="Play fixtures one at a time, simulate a round, or finish the season in one run." />)}
      </div>
      {visible && selected && <FixtureReplay selection={selected} onClose={closeFixture} />}
    </div>
  );
}


type Picked = { id: string; name: string };

function CustomXiBanner({ handoff, delta, onClear, loading = false }: {
  handoff: CustomXiHandoff; delta?: SeasonDelta; onClear?: () => void; loading?: boolean;
}) {
  const source = handoff.source === "auction" ? "Auction Room" : "Roster Builder";
  const banner = <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border-l-4 bg-chalk/60 px-3 py-2"
    style={{ borderLeftColor: franchiseColor(handoff.team) }}>
    <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-1.5">
          <Pill tone="turf">{onClear ? "Custom XI" : "Displayed custom XI run"}</Pill>
          <h3 className="min-w-0 break-words text-base font-bold">{handoff.label || handoff.team}</h3>
        </div>
      <p className="mt-0.5 text-xs text-muted">{handoff.team} · {source} · {handoff.xi_ids.length} players</p>
    </div>
    {onClear && <button type="button" className="cc-action" onClick={onClear}>Clear Custom XI</button>}
    {loading && !delta && <p className="basis-full text-sm text-muted">Simulating this XI against the baseline.</p>}
    {delta && <div className="basis-full">
      <div className="grid grid-cols-3 gap-2 border-t border-hair pt-2">
        {[
          { label: "Playoff %", value: delta.playoff_prob_delta },
          { label: "Top-2 %", value: delta.top2_prob_delta },
          { label: "Title %", value: delta.title_prob_delta },
        ].map(({ label, value }) => (
          <div key={label} className="min-w-0">
            <div className="text-xs text-muted">{label}</div>
            <div className={cx("num font-semibold sm:text-lg", value > 0 && "text-turf-strong", value < 0 && "text-crimson")}>{fmtSigned(value * 100, 2, " pts")}</div>
          </div>
        ))}
      </div>
      <p className="mt-2 text-xs text-muted">Percentage-point changes against the seeded baseline.</p>
    </div>}
  </div>;
  return onClear ? banner : <Card pad={false}>{banner}</Card>;
}

function SeasonPrompt({ team, remove, replacement, teams, xi, name, initialText, onRead }: {
  team: string; remove: string; replacement: Picked | null; teams: string[]; xi: DefaultSquad["key_xi"];
  name: (id: string) => string; initialText: string; onRead: (scenario: SeasonScenario, resolved: boolean, year?: string) => void;
}) {
  const [prompt, setPrompt] = useState(initialText);
  const inputId = useId();
  const parser = useRunner<JevScenarioResponse>();
  const result = parser.data;
  const read = () => {
    const text = prompt.trim();
    if (!text) return;
    parser.run(async (signal) => {
      const context = { page: "season" };
      const result = await api.jevScenario(text, context, signal);
      const draft = result.draft;
      const resolved = result.status === "resolved";
      const year = resolved ? SQUAD_SEASON_OPTIONS.find(option => option.value === (result.squad_season ?? draft.squad_season))?.value : undefined;
      const removed = draft.remove_player_id ?? (result.action === "season_whatif" ? draft.player_id : undefined);
      const incoming = draft.add_player_id;
      const labels = await Promise.all(
        [removed, incoming].flatMap((id) => id && name(id) === id ? [api.player(id, {}, signal).then(
          ({ player }) => [id, player.display_name || player.full_name || player.name] as const,
          () => [id, id] as const,
        )] : []),
      );
      if (!signal.aborted && (draft.team || removed || year)) {
        const names = Object.fromEntries(labels);
        onRead({ team: draft.team ?? team, remove: removed ?? "", text, labels: names,
          replacement: incoming ? { id: incoming, name: names[incoming] ?? name(incoming) } : null }, resolved, year);
      }
      return result;
    });
  };
  const interpretation = (key: string) => result?.chips.find((chip) => chip.key === key);
  const alternatives = (key: string, values: { value: string; label: string }[]) => {
    const reported = interpretation(key)?.alternatives;
    return reported?.length ? reported : values.map((value) => ({ ...value, prob: Number.NaN }));
  };
  const chips: JevChip[] = result && (team || remove) ? [{
    ...interpretation("team"), key: "team", label: "Team", value: team || null,
    uncertain: !team || Boolean(interpretation("team")?.uncertain), confidence: interpretation("team")?.confidence ?? null,
    alternatives: alternatives("team", teams.filter((value) => value !== team).map((value) => ({ value, label: value }))),
  }, {
    ...interpretation("remove_player_id"), key: "remove_player_id", label: "Remove", value: remove ? name(remove) : null,
    uncertain: !remove || Boolean(interpretation("remove_player_id")?.uncertain), confidence: interpretation("remove_player_id")?.confidence ?? null,
    alternatives: alternatives("remove_player_id", xi.filter((player) => player.player_id !== remove).map((player) => ({ value: player.player_id, label: player.display_name || player.full_name }))),
  }, ...(replacement ? [{
    key: "add_player_id", label: "Replacement", value: replacement.name, uncertain: false, confidence: null,
    alternatives: interpretation("add_player_id")?.alternatives ?? [],
  }] : [])] : result?.chips ?? [];

  return (
    <div className="space-y-2">
      <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => { event.preventDefault(); read(); }}>
        <div className="min-w-0 grow basis-48">
          <label htmlFor={inputId} className="mb-1 block text-xs font-semibold text-ink">Describe a season what-if</label>
          <input id={inputId} className={inputCls} maxLength={1500} placeholder="What if Mumbai Indians lose Jasprit Bumrah?"
            value={prompt} onChange={(event) => setPrompt(event.target.value)} />
        </div>
        <button type="submit" className="cc-action h-9" disabled={!prompt.trim() || parser.loading}>
          {parser.loading ? <Loader2 size={14} className="animate-spin" /> : <Sparkles size={14} />} {parser.loading ? "Reading…" : "Read with Jev"}
        </button>
      </form>
      {parser.error != null && <ErrorBanner error={parser.error} onRetry={read} compact />}
      {result && <ReadStrip decision={result.decision} chips={chips}
        summary={remove && team
          ? result.status === "resolved" ? "The prompt set the scenario inputs." : "Review the change, then run the season simulation."
          : "Choose a franchise and a player from its XI to complete the scenario."}
        onChipSelect={(key, value) => {
          const current = { team, remove, replacement, labels: {}, text: prompt };
          if (key === "team") onRead({ ...current, team: value, remove: "", replacement: null }, false);
          if (key === "remove_player_id") onRead({ ...current, remove: value }, false);
          if (key === "add_player_id") onRead({ ...current, replacement: { id: value, name: name(value) } }, false);
        }} />}
    </div>
  );
}

function ImpactBanner({ team, removed, replacement, fromReserves, delta, others }: { team: string; removed: string; replacement: string; fromReserves: boolean; delta: SeasonDelta; others: SeasonDelta[] }) {
  const winner = [...others].sort((a, b) => b.title_prob_delta - a.title_prob_delta)[0];
  const cell = (label: string, v: number, pts = true) => (
    <div>
      <div className="text-[10px] font-semibold uppercase tracking-wider text-muted">{label}</div>
      <div className={cx("num mt-1 text-[22px] font-bold leading-none", Math.abs(v) < 0.0005 ? "text-ink" : v < 0 ? "text-crimson" : "text-turf")}>
        {pts ? fmtSigned(v * 100, 1, " pts") : fmtSigned(v, 2)}
      </div>
    </div>
  );
  return (
    <Card className="border-crimson/25 bg-crimson-soft/25">
      <div className="text-[11px] font-semibold uppercase tracking-[0.14em] text-crimson">What-if impact</div>
      <div className="mt-1 text-[15px] font-bold text-ink">
        {team} without {removed}
        <span className="font-normal text-ink-soft">
          {" "}· {replacement} comes in{fromReserves ? " from the reserves" : ""}
        </span>
      </div>
      <div className="mt-4 grid grid-cols-2 gap-4 sm:grid-cols-4">
        {cell("Title chance", delta.title_prob_delta)}
        {cell("Playoff chance", delta.playoff_prob_delta)}
        {cell("Top-2 chance", delta.top2_prob_delta)}
        {cell("Avg wins", delta.avg_wins_delta, false)}
      </div>
      {winner && winner.title_prob_delta > 0.0005 && (
        <div className="mt-3 text-[12px] text-ink-soft">
          Biggest beneficiary: <span className="font-semibold text-ink">{winner.team}</span> ({fmtSigned(winner.title_prob_delta * 100, 1, " pts")} title chance).
        </div>
      )}
      <div className="mt-1 text-[11px] text-muted">Changes are in percentage points against the same seeded baseline season.</div>
    </Card>
  );
}



function StartSeasonAwards({ disabled, onPlay, resume = false }: { disabled: boolean; onPlay: () => void; resume?: boolean }) {
  return (
    <Card>
      <h3 className="font-bold">{resume ? "Awards for your saved season" : "Play a season to see fixtures and awards"}</h3>
      <button type="button" disabled={disabled} className="cc-action primary mt-2" onClick={onPlay}>
        <Play size={13} /> {resume ? "View Saved Season Awards" : "Simulate Full Season"}
      </button>
    </Card>
  );
}

function TeamMark({ team }: { team: string }) {
  return <span className="inline-block border-l-[3px] pl-1 text-xs font-bold text-ink" title={team}
    style={{ borderColor: franchiseColor(team) }}>{shortFranchise(team)}</span>;
}

function LiveTable({ save, focus }: { save: SeasonSave; focus: string }) {
  const hasHistoricalTies = save.standings.some(row => row.T > 0);
  const leader = save.standings[0];
  const headings = ["#", "Team", "P", "W", "L", ...(hasHistoricalTies ? ["T"] : []), "NR", "Pts", "NRR", "Last 5"];
  const formNames = { W: "Win", L: "Loss", T: "Tie", NR: "No result" };
  return (
    <Card pad={false} className="p-2.5 sm:p-4">
      <h3 className="font-bold">IPL points table</h3>
      {leader?.P > 0 && <p className="text-sm text-ink-soft"><strong>{shortFranchise(leader.team)}</strong> sit first with {leader.Pts} points from {leader.P} matches.</p>}
      <p className="mb-2 text-xs text-muted">Q marks teams qualified for the playoffs. NRR breaks points ties.</p>
      <table aria-label="IPL points table" className="w-full table-fixed border-collapse text-right text-[10px] sm:text-xs">
        <colgroup><col className="w-[5%]" /><col className="w-[16%]" /><col span={hasHistoricalTies ? 5 : 4} className={hasHistoricalTies ? "w-[6%]" : "w-[7.5%]"} />
          <col className="w-[9%]" /><col className="w-[16%]" /><col className="w-[24%]" /></colgroup>
        <thead><tr className="border-b border-hair bg-chalk text-muted">
          {headings.map((label) => <th key={label} scope="col" className={cx("px-0.5 py-1.5 sm:px-2", (label === "Team" || label === "Last 5") && "text-left")}>{label}</th>)}
        </tr></thead>
        <tbody className="divide-y divide-hair">
          {save.standings.map((row, i) => (
            <tr key={row.team} className={cx(row.team === focus && "bg-chalk font-semibold", i === 4 && "border-t-2 border-t-ink/30")}>
              <td className="num px-0.5 py-1.5 text-muted sm:px-2">{i + 1}</td>
              <th scope="row" className="px-0.5 text-left sm:px-2"><span className="flex flex-wrap items-center gap-x-1">
                <TeamMark team={row.team} />
                {row.qualified && <span title="Qualified for playoffs" className="rounded border border-hair bg-paper px-0.5 text-[9px] font-bold leading-tight">Q</span>}
              </span></th>
              {[row.P, row.W, row.L, ...(hasHistoricalTies ? [row.T] : []), row.NR].map((value, j) => (
                <td key={j} className="num px-0.5 sm:px-2">{value}</td>
              ))}
              <td className="num px-0.5 font-bold sm:px-2">{row.Pts}</td>
              <td className="num px-0.5 sm:px-2">{fmtSigned(row.NRR, 3)}</td>
              <td className="px-0.5 py-1.5 sm:px-2">
                <div className="flex flex-wrap justify-start gap-px sm:gap-1">
                  {row.form.length ? row.form.map((form, j) => (
                    <span key={j} title={formNames[form]} aria-label={formNames[form]} className={cx(
                      "num inline-flex h-3.5 min-w-3.5 items-center justify-center rounded-full px-px text-[8px] font-bold sm:h-5 sm:min-w-5 sm:text-[10px]",
                      form === "W" ? "bg-up-soft text-up" : form === "L" ? "bg-crimson-soft text-crimson" : "bg-chalk text-muted")}>{form}</span>
                  )) : <span className="text-muted">–</span>}
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  );
}

const heat = (probability: number | undefined) => probability && probability > 0
  ? "color-mix(in srgb, var(--color-ink) " + Math.min(23, probability * 34) + "%, var(--color-paper))" : undefined;

function ProjectedTable({ standings, leader, deltas, focus }: {
  standings: SeasonStanding[]; leader: SeasonStanding | null | undefined; deltas?: SeasonDelta[]; focus: string;
}) {
  const [sort, setSort] = useState<{ key: string; direction: SortDir }>({ key: "avg_points", direction: "desc" });
  const changeFor = (row: SeasonStanding) => deltas?.find((delta) => delta.team === row.team)?.title_prob_delta;
  const columns: Column<SeasonStanding>[] = [
    { key: "team", label: "Team", sortValue: (row) => row.team, render: (row) => <TeamMark team={row.team} /> },
    { key: "avg_wins", label: "Avg Wins", sortValue: (row) => row.avg_wins, render: (row) => fmtNum(row.avg_wins) },
    { key: "avg_points", label: "Avg Pts", sortValue: (row) => row.avg_points, render: (row) => fmtNum(row.avg_points) },
    { key: "avg_nrr", label: "Avg NRR", sortValue: (row) => row.avg_nrr, render: (row) => fmtSigned(row.avg_nrr, 2) },
    { key: "playoff_prob", label: "Top 4", heat: "high", sortValue: (row) => row.playoff_prob, render: (row) => fmtProb(row.playoff_prob) },
    { key: "top2_prob", label: "Top 2", heat: "high", sortValue: (row) => row.top2_prob, render: (row) => fmtProb(row.top2_prob) },
    { key: "final_prob", label: "Final", heat: "high", sortValue: (row) => row.final_prob, render: (row) => fmtProb(row.final_prob) },
    { key: "title_prob", label: "Title %", heat: "high", sortValue: (row) => row.title_prob, render: (row) => <strong>{fmtProb(row.title_prob)}</strong> },
  ];
  const includeDelta = Boolean(deltas?.length);
  if (includeDelta) columns.push({
    key: "title_delta", label: "Title Δ", sortValue: changeFor,
    render: (row) => {
      const change = changeFor(row);
      return change === undefined ? "–" : <strong className={cx(change > 0 && "text-up", change < 0 && "text-crimson")}>
        {fmtSigned(change * 100, 1)}</strong>;
    },
  });
  const sortedColumn = columns.find((column) => column.key === sort.key) ?? columns[2];
  const direction = sortedColumn.key === sort.key ? sort.direction : "desc";
  const rows = sortRows([...standings].sort((a, b) => b.avg_nrr - a.avg_nrr), sortedColumn, direction);
  const SortIcon = direction === "asc" ? ArrowUp : ArrowDown;
  return (
    <Card pad={false} className="p-2.5 sm:p-4">
      <h3 className="font-bold">Playoff odds and projected standings</h3>
      {leader && <p className="mb-2 text-sm text-ink-soft">
        <strong>{shortFranchise(leader.team)}</strong> have the highest title chance at <strong>{fmtProb(leader.title_prob)}</strong>,
        with a {fmtProb(leader.playoff_prob)} chance to reach the playoffs.
      </p>}
      {rows.length ? (
        <table aria-label="Projected standings and playoff odds" className="w-full table-fixed border-collapse text-right text-[9px] leading-snug sm:text-xs">
          <thead><tr className="border-b border-hair bg-chalk text-muted">
            {columns.map((column, i) => {
              const sorted = sortedColumn.key === column.key;
              return <th scope="col" key={column.key} className={cx("px-0.5 py-1.5 sm:px-2", i === 0 && "w-[13%] text-left")}
                aria-sort={sorted ? direction === "asc" ? "ascending" : "descending" : undefined}>
                <button type="button" className={cx("max-w-full hover:text-ink", sorted && "text-ink underline underline-offset-2")}
                  onClick={() => setSort({ key: column.key, direction: sorted && direction === "desc" ? "asc" : "desc" })}>
                  {column.label}{sorted && <SortIcon size={11} aria-hidden="true" className="ml-0.5 hidden sm:inline" />}
                </button>
              </th>;
            })}
          </tr></thead>
          <tbody className="divide-y divide-hair">
            {rows.map((row) => (
              <tr key={row.team} className={row.team === focus ? "bg-chalk font-semibold" : undefined}>
                <th scope="row" className="px-0.5 py-1.5 text-left sm:px-2">{columns[0].render(row)}</th>
                {columns.slice(1).map((column) => {
                  const value = column.heat ? column.sortValue?.(row) : undefined;
                  return <td key={column.key} className="num px-0.5 sm:px-2" style={{ backgroundColor: typeof value === "number" ? heat(value) : undefined }}>
                    {column.render(row)}
                  </td>;
                })}
              </tr>
            ))}
          </tbody>
        </table>
      ) : <EmptyState title="No standings returned" />}
      {includeDelta && <p className="mt-2 text-xs text-muted">Title Δ is the percentage-point change from the seeded baseline.</p>}
    </Card>
  );
}

function PositionMatrix({ standings, position, focus }: { standings: SeasonStanding[]; position: Record<string, number[]>; focus: string }) {
  const positions = Array.from({ length: standings.length || 10 }, (_, i) => i + 1);
  return (
    <Card pad={false} className="p-2.5 sm:p-4">
      <h3 className="font-bold">Finishing position</h3>
      <p className="mb-2 text-xs text-muted">Chance of each league-stage position, rounded to whole percentages.</p>
      <table aria-label="Finishing position probabilities" className="w-full table-fixed border-separate border-spacing-px text-center text-[9px] sm:text-xs">
        <thead><tr className="text-muted">
          <th scope="col" className="w-[13%] py-1 text-left">Team</th>
          {positions.map((place) => <th scope="col" key={place} className="num font-semibold">{place}</th>)}
        </tr></thead>
        <tbody>
          {[...standings].sort((a, b) => b.avg_points - a.avg_points).map((row) => (
            <tr key={row.team} className={row.team === focus ? "bg-chalk font-bold" : undefined}>
              <th scope="row" className="py-1 text-left"><TeamMark team={row.team} /></th>
              {positions.map((place) => {
                const value = position[row.team]?.[place - 1];
                return <td key={place} title={row.team + " · Position " + place + " · " + fmtProb(value)} className="num rounded-xs py-1.5"
                  style={{ backgroundColor: heat(value) }}>{fmtProb(value, 0)}</td>;
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  );
}

const PLAYOFFS: { slot: SeasonPlayoffSlot; name: string; entrants: [string, string] }[] = [
  { slot: "q1", name: "Qualifier 1", entrants: ["#1", "#2"] },
  { slot: "eliminator", name: "Eliminator", entrants: ["#3", "#4"] },
  { slot: "q2", name: "Qualifier 2", entrants: ["Loser Q1", "Winner Eliminator"] },
  { slot: "final", name: "Final", entrants: ["Winner Q1", "Winner Q2"] },
];

function OddsList({ rows, focus }: { rows: SeasonBracketProbability[]; focus: string }) {
  return <ol className="space-y-1">
    {rows.slice(0, 3).map(({ team, prob }) => <li key={team} className={cx("flex items-center justify-between gap-2 rounded px-1.5 py-0.5 text-xs",
      team === focus && "bg-chalk font-bold")}><TeamMark team={team} /><span className="num">{fmtProb(prob)}</span></li>)}
  </ol>;
}

function SeasonBracket({ save, odds, focus, onOpen }: {
  save?: SeasonSave;
  odds?: Record<SeasonPlayoffSlot | "champion", SeasonBracketProbability[]>;
  focus: string;
  onOpen?: (index: number, element: HTMLElement) => void;
}) {
  if (!save && !odds) return <EmptyState title="Playoff projections are unavailable" />;
  return (
    <div className="space-y-2">
      {save?.champion && <Card className="flex flex-wrap items-center gap-2">
        <Trophy size={18} /><strong>Champion</strong><TeamMark team={save.champion} />
      </Card>}
      <div className="grid gap-2 sm:grid-cols-2">
        {PLAYOFFS.map(({ slot, name, entrants }) => {
          const game = save?.playoffs[slot];
          const completed = save?.completed_fixtures.find((row) => row.fixture_index === game?.fixture_index);
          const sides = [game?.home, game?.away];
          return (
            <Card key={slot} className={cx("space-y-2", focus && sides.includes(focus) && "border-ink/45")}>
              <h3 className="font-bold">{name}</h3>
              {odds ? <>
                <p className="text-xs text-muted">{entrants.join(" v ")}</p>
                <OddsList rows={odds[slot] ?? []} focus={focus} />
              </> : <>
                {sides.map((team, i) => <div key={i} className={cx("flex items-center justify-between gap-2 rounded border border-hair px-2 py-1.5 text-xs",
                  team && team === focus && "bg-chalk font-bold")}>
                  {team ? <TeamMark team={team} /> : <span className="text-muted">{entrants[i]}</span>}
                  <strong className="num">{formatInningsScore(i === 0 ? completed?.home_score : completed?.away_score)}</strong>
                </div>)}
                {completed && <>
                  <p className="text-xs text-ink-soft">{completed.margin_text}</p>
                  <button type="button" className="cc-action" onClick={(event) => onOpen?.(completed.fixture_index, event.currentTarget)}>
                    View MatchHub <ArrowUpRight size={13} />
                  </button>
                </>}
              </>}
            </Card>
          );
        })}
      </div>
      {odds && <Card className="space-y-1.5">
        <h3 className="flex items-center gap-2 font-bold"><Trophy size={17} /> Champion odds</h3>
        <OddsList rows={odds.champion ?? []} focus={focus} />
      </Card>}
    </div>
  );
}

type AwardEntry = { key: string; rank: number; player: string; team: string; rating: number | null; stats: ReactNode; joint?: boolean };

function AwardCard({ title, accent, entries, highlightLeader = true }: { title: string; accent: string; entries: AwardEntry[]; highlightLeader?: boolean }) {
  return (
    <Card pad={false} className="overflow-hidden">
      <header className="season-award-header flex items-center gap-3 px-3.5 py-3 sm:px-4" style={{ borderTopColor: accent }}>
        <Trophy size={19} className="shrink-0 text-[#fff0bd]" aria-hidden="true" />
        <h3 className="font-editorial text-xl font-semibold">{title}</h3>
      </header>
      {entries.length ? <ol className="divide-y divide-hair">
        {entries.map(entry => {
          const leader = highlightLeader && entry.rank === 1;
          return <li key={entry.key} className={cx("grid grid-cols-[1.65rem_minmax(0,1fr)_auto] items-center gap-2 px-3 py-2 sm:px-4", leader && "bg-amber-soft/65")}>
            <span className={cx("num text-center text-xs font-semibold text-muted", leader && "rounded-full bg-ink py-1 text-white")}
              title={entry.joint ? "Joint leader" : undefined}>{entry.joint && "="}{entry.rank}</span>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-1.5 text-sm"><strong>{entry.player}</strong><TeamMark team={entry.team} /></div>
              <div className="num mt-0.5 text-[11px] text-ink-soft">{entry.stats}</div>
            </div>
            {entry.rating != null && <div className="rounded-md border border-hair bg-paper px-1.5 py-0.5 text-right">
              <div className="text-[9px] font-semibold text-muted">Match Rating</div>
              <strong className="num block text-xs text-ink">{fmtNum(entry.rating)}</strong>
            </div>}
          </li>;
        })}
      </ol> : <p className="px-4 py-3 text-xs text-muted">No eligible performances yet.</p>}
    </Card>
  );
}

function SeasonAwards({ save }: { save: SeasonSave }) {
  const awards = save.awards;
  return (
    <div className="grid items-start gap-3 lg:grid-cols-2">
      <AwardCard title="Orange Cap · Top 5" accent="#f3ab45" entries={awards.orange_cap.slice(0, 5).map((row) => ({
        key: row.team + ":" + row.player_id, rank: row.rank, player: row.display_name || row.full_name, team: row.team, rating: row.avg_match_rating ?? row.avg_rating, joint: row.joint_leader,
        stats: row.runs + " runs · " + row.innings + " inns · SR " + fmtNum(row.sr) + " · " + fmtCount(row.fifties, "50s"),
      }))} />
      <AwardCard title="Purple Cap · Top 5" accent="#b788ef" entries={awards.purple_cap.slice(0, 5).map((row) => ({
        key: row.team + ":" + row.player_id, rank: row.rank, player: row.display_name || row.full_name, team: row.team, rating: row.avg_match_rating ?? row.avg_rating, joint: row.joint_leader,
        stats: row.wickets + " W · " + row.overs + " ov · Econ " + fmtNum(row.economy ?? row.econ, 2) + (row.bowling_avg != null ? " · Bowling Avg " + fmtNum(row.bowling_avg) : "") + " · Best " + row.best_bowling,
      }))} />
      <AwardCard title="Season MVP · Top 5" accent="#7ae4b3" entries={awards.mvp.slice(0, 5).map((row) => ({
        key: row.team + ":" + row.player_id, rank: row.rank, player: row.display_name || row.full_name, team: row.team, rating: row.avg_match_rating ?? row.avg_rating, joint: row.joint_leader,
        stats: [
          row.mvp_score == null ? fmtSigned(row.total_wpa, 2) + " WPA" : "MVP Score " + fmtNum(row.mvp_score, 2),
          row.bowling_runs_saved == null ? null : "Runs Saved " + fmtSigned(row.bowling_runs_saved, 1),
          row.economy == null ? null : "Econ " + fmtNum(row.economy, 2),
          row.runs + " runs", row.wickets + " W",
        ].filter(Boolean).join(" · "),
      }))} />
      <AwardCard title="Team of the Tournament" accent="#9dc6e9" highlightLeader={false} entries={awards.team_of_tournament.map((row) => {
        const total = Object.values(save.player_totals).find((player) => player.player_id === row.player_id && player.team === row.team);
        const role = row.is_keeper ? "WK" : /all.round/i.test(row.role) ? "AR" : /bowler/i.test(row.role) ? "BOWL" : "BAT";
        return {
          key: row.player_id, rank: row.batting_position, player: row.display_name || row.full_name, team: row.team, rating: row.avg_match_rating ?? row.avg_rating,
          stats: <span className="inline-flex flex-wrap items-center gap-1">
            {[role, ...(row.is_overseas ? ["OS"] : [])].map((label) => <span key={label}
              className="rounded border border-hair bg-chalk px-1 text-[9px] font-semibold text-ink-soft">{label}</span>)}
            <span>{total?.runs ?? 0} runs · {total?.wickets ?? 0} W</span>
          </span>,
        };
      })} />
    </div>
  );
}

function FixtureTeams({ home, away }: { home: string | null; away: string | null }) {
  return <span className="inline-flex flex-wrap items-center gap-1">
    {home ? <TeamMark team={home} /> : <span className="text-muted">TBD</span>}
    <span className="text-muted">v</span>
    {away ? <TeamMark team={away} /> : <span className="text-muted">TBD</span>}
  </span>;
}

function FixtureScore({ fixture }: { fixture: SeasonSaveCompletedFixture }) {
  if (fixture.no_result) return <>{shortFranchise(fixture.home)} v {shortFranchise(fixture.away)} · <abbr title="No result">NR</abbr></>;
  if (fixture.winner === "tie") return <>{shortFranchise(fixture.home)} {formatInningsScore(fixture.home_score)} · {shortFranchise(fixture.away)} {formatInningsScore(fixture.away_score)} · Tie</>;
  const homeWon = fixture.home === fixture.winner;
  const winningTeam = homeWon ? fixture.home : fixture.away;
  const winner = shortFranchise(winningTeam) + " " + (formatInningsScore(homeWon ? fixture.home_score : fixture.away_score) ?? "");
  const loser = shortFranchise(homeWon ? fixture.away : fixture.home) + " " + (formatInningsScore(homeWon ? fixture.away_score : fixture.home_score) ?? "");
  const margin = fixture.margin_text.replace(winningTeam + " won ", "");
  return fixture.tiebreak ? <>{winner} · {loser} · {fixture.margin_text}</> : <>{winner} beat {loser} {margin}</>;
}

function SeasonFixtures({ save, focus, onFocus, onOpen }: {
  save: SeasonSave; focus: string; onFocus: (team: string) => void; onOpen: (index: number, element: HTMLElement) => void;
}) {
  const [status, setStatus] = useState<"upcoming" | "completed" | null>(null);
  const filter = status ?? (save.completed_fixtures.length ? "completed" : "upcoming");
  const matchesTeam = (fixture: SeasonSaveFixture) => !focus || fixture.home === focus || fixture.away === focus;
  const upcoming = save.fixtures.slice(save.next_fixture_index).filter(matchesTeam);
  const completed = save.completed_fixtures.filter(matchesTeam);
  const buttonClass = "rounded-full border border-hair px-2 py-1 text-xs font-semibold hover:border-ink aria-pressed:border-ink aria-pressed:bg-ink aria-pressed:text-white";
  return (
    <Card pad={false} className="space-y-2 p-2.5 sm:p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div role="group" aria-label="Filter fixtures by team" className="flex flex-wrap gap-1">
          {["", ...save.standings.map((row) => row.team).sort()].map((team) => (
            <button type="button" key={team} className={buttonClass} title={team || undefined} aria-pressed={focus === team}
              onClick={() => onFocus(team)}>{team ? shortFranchise(team) : "All"}</button>
          ))}
        </div>
        <div role="group" aria-label="Fixture status" className="flex flex-wrap gap-1">
          <button type="button" className={buttonClass} aria-pressed={filter === "upcoming"} onClick={() => setStatus("upcoming")}>Upcoming</button>
          <button type="button" className={buttonClass} aria-pressed={filter === "completed"} onClick={() => setStatus("completed")}>Completed</button>
        </div>
      </div>
      <ul className="divide-y divide-hair border-t border-hair">
        {filter === "completed" ? completed.map((fixture) => <li key={fixture.fixture_index}>
          <button type="button" className={cx("flex w-full min-w-0 items-center justify-between gap-2 py-2 text-left hover:bg-chalk",
            focus && "px-1.5")} style={focus ? { borderLeft: "3px solid " + franchiseColor(focus) } : undefined}
            onClick={(event) => onOpen(fixture.fixture_index, event.currentTarget)}>
            <span className="min-w-0">
              <span className="block text-[11px] text-muted">
                <span className="num">Match #{fixture.fixture_index + 1}</span> · {fixture.stage} · {shortVenue(fixture.venue)}
              </span>
              <strong className="tnum block text-sm"><FixtureScore fixture={fixture} /></strong>
              {fixture.motm_name && <span className="text-xs text-muted">★ {fixture.motm_name} <span className="num">{fmtNum(fixture.motm_rating)}</span></span>}
            </span>
            <ArrowUpRight size={15} className="shrink-0" />
          </button>
        </li>) : upcoming.map((fixture) => <li key={fixture.fixture_index} className={cx("py-2", focus && "px-1.5")}
          style={focus ? { borderLeft: "3px solid " + franchiseColor(focus) } : undefined}>
          <span className="block text-[11px] text-muted">
            <span className="num">Match #{fixture.fixture_index + 1}</span> · {fixture.stage} · {shortVenue(fixture.venue_canonical)}
          </span>
          <FixtureTeams home={fixture.home} away={fixture.away} />
        </li>)}
      </ul>
      {(filter === "completed" ? completed : upcoming).length === 0 &&
        <p className="px-1.5 py-2 text-sm text-muted">No {filter} fixtures{focus ? " for " + shortFranchise(focus) : ""}.</p>}
    </Card>
  );
}

function FixtureReplay({ selection, onClose }: {
  selection: { save: SeasonSave; index: number; from: "Fixtures" | "Playoffs" }; onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const id = useId();
  const replay = useAsync((signal) => api.seasonSaveFixture({ save: selection.save, fixture_index: selection.index }, signal),
    selection.save.seed + "-" + selection.index);
  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    element.showModal();
    heading.current?.focus();
    return () => element.close();
  }, []);
  return (
    <dialog ref={dialog} aria-labelledby={id} onCancel={(event) => { event.preventDefault(); onClose(); }}
      className="fixed inset-0 m-auto max-h-[94dvh] w-[calc(100%_-_1rem)] max-w-5xl overflow-y-auto overscroll-contain rounded-xl border border-hair bg-chalk p-2.5 text-ink shadow-xl backdrop:bg-night/45 sm:p-4">
      <header className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <h2 ref={heading} id={id} tabIndex={-1} className="text-sm font-bold">Fixture replay for match {selection.index + 1}</h2>
        <button type="button" className="cc-action" onClick={onClose}>← Back to {selection.from}</button>
      </header>
      {replay.data ? <>
        {replay.data.no_result ? <MatchHub matchday={null} noResult={replay.data} /> : <MatchHub matchday={replay.data} squads={{
          team1: { team: replay.data.team1_name, year: String(selection.save.squad_season ?? 2026) },
          team2: { team: replay.data.team2_name, year: String(selection.save.squad_season ?? 2026) },
        }} />}
        {!replay.data.no_result && replay.data.playoff_tiebreak && <p className="mt-2 text-xs font-semibold text-ink">
          {replay.data.playoff_tiebreak.winner_name} won the {replay.data.playoff_tiebreak.method === "strength_weighted_super_over"
            ? "strength-weighted Super Over" : "seeded playoff tiebreak"} after the match finished level.
        </p>}
      </> : <Card>
        {replay.error != null ? <ErrorBanner error={replay.error} onRetry={() => { heading.current?.focus(); replay.reload(); }} compact />
          : <p role="status" className="flex items-center gap-2 text-sm text-muted"><Loader2 size={14} className="animate-spin" /> Loading match replay…</p>}
      </Card>}
    </dialog>
  );
}

