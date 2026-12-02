import { usePrefs } from "../lib/prefs";
import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { ArrowDown, ArrowUp, ArrowUpRight, Loader2, Play, Sparkles, Trophy } from "lucide-react";
import MatchHub, { HubTabs, shortFranchise } from "../components/MatchHub";
import { ReadStrip } from "../components/ReadStrip";
import { SearchCombobox } from "../components/SearchCombobox";
import { ShareCardButton } from "../components/ShareCardButton";
import { Card, EmptyState, ErrorBanner, Field, Pill, Segmented, Select, Skeleton, cx, franchiseColor, inputCls, sortRows, type Column, type SortDir } from "../components/ui";
import { api } from "../lib/api";
import { fmtInt, fmtNum, fmtProb, fmtSigned, shortVenue } from "../lib/format";
import { useAsync, useRunner } from "../lib/hooks";
import { href, parseHash, useRoute, type Route } from "../lib/router";
import { readCustomXiHandoff, type CustomXiHandoff } from "./SimulatorPage";
import type { DefaultSquad, JevChip, JevScenarioResponse, SeasonDelta, SeasonOverride, SeasonStanding, SeasonBracketProbability, SeasonPlayoffSlot, SeasonSave, SeasonSaveCompletedFixture, SeasonSaveFixture, SimulateSeasonRequest, SimulationEra } from "../types/api";

const ERA_OPTIONS: { value: SimulationEra; label: string }[] = [
  { value: "impact_sub", label: "Impact Sub Era" },
  { value: "pre_impact_sub", label: "Pre-Impact Sub" },
  { value: "all_time", label: "All-Time" },
];

const MI = "Mumbai Indians";
const BUMRAH = "462411b3";


const BASELINE_ERA: SimulationEra = "impact_sub";

function scenarioBody(n: number, era: SimulationEra, override: SeasonOverride | null): SimulateSeasonRequest {
  return { n_seasons: n, era, ...(override ? { overrides: override } : {}) };
}

function scenarioKey(era: SimulationEra, n: number, team: string, remove: string, replacement: string | undefined, xi?: string[]) {
  return JSON.stringify([era, n, team, remove, replacement ?? "", xi ?? []]);
}

type SeasonLens = "save" | "odds";
type SeasonTab = "table" | "playoffs" | "awards" | "fixtures";
const SAVE_KEY = "creasecheck:season_save_v1";
const LENS_KEY = "creasecheck:season_lens";
const SEASON_TABS: { value: SeasonTab; label: string }[] = [
  { value: "table", label: "Table" }, { value: "playoffs", label: "Playoffs" },
  { value: "awards", label: "Awards" }, { value: "fixtures", label: "Fixtures" },
];

function restoreSave(): SeasonSave | null {
  try {
    const save = JSON.parse(localStorage.getItem(SAVE_KEY) ?? "null") as SeasonSave | null;
    if (save?.schema_version === 1 && Number.isInteger(save.seed) && Number.isInteger(save.next_fixture_index)
      && Array.isArray(save.fixtures) && Array.isArray(save.standings) && Array.isArray(save.completed_fixtures)
      && save.awards && save.playoffs && save.player_totals) return save;
  } catch {
    // The season remains playable when browser storage is unavailable.
  }
  return null;
}

export default function SeasonSimulatorView({ route, visible = true }: { route?: Route; visible?: boolean } = {}) {
  const currentRoute = useRoute();
  return <SeasonStudio route={route ?? currentRoute} visible={visible} />;
}

function SeasonStudio({ route, visible }: { route: Route; visible: boolean }) {
  const { favoriteTeam } = usePrefs();
  const squads = useAsync((signal) => api.moneyballSquads(signal), "moneyball-squads");
  const [handoff, setHandoff] = useState(() => readCustomXiHandoff(route));
  const [missingHandoff, setMissingHandoff] = useState(() => !handoff && route.query.get("handoff") === "custom-xi");
  const [restored] = useState(restoreSave);
  const [lens, setLens] = useState<SeasonLens>(() => {
    if (handoff) return "save";
    try { if (restored && sessionStorage.getItem(LENS_KEY) === "save") return "save"; } catch { /* Storage is optional. */ }
    return "odds";
  });
  const [tab, setTab] = useState<SeasonTab>("table");
  const [focus, setFocus] = useState<string | null>(null);
  const [era, setEra] = useState<SimulationEra>(BASELINE_ERA);
  const [team, setTeam] = useState(() => handoff?.team ?? route.query.get("team") ?? "");
  const [remove, setRemove] = useState(() => handoff ? "" : route.query.get("remove_player_id") ?? "");
  const [replacement, setReplacement] = useState<Picked | null>(null);
  const [resolvedNames, setResolvedNames] = useState<Record<string, string>>({});
  const [selected, setSelected] = useState<{ save: SeasonSave; index: number; from: "Fixtures" | "Playoffs" } | null>(null);
  const [storageError, setStorageError] = useState(false);
  const openFrom = useRef<HTMLElement | null>(null);
  const retryLive = useRef<(() => void) | undefined>(undefined);
  const tabId = useId();
  const live = useRunner<SeasonSave>();

  const { teams, nameOf } = useMemo(() => {
    const teams = Object.keys(squads.data?.squads ?? {}).sort();
    const nameOf = new Map<string, string>();
    for (const squad of Object.values(squads.data?.squads ?? {})) {
      for (const player of squad.key_xi) nameOf.set(player.player_id, player.full_name);
    }
    return { teams, nameOf };
  }, [squads.data]);
  const xi = squads.data?.squads[team]?.key_xi ?? [];
  const draft: SeasonOverride | null = handoff ? { team: handoff.team, custom_xi_ids: handoff.xi_ids }
    : team && remove ? { team, remove_player_id: remove, replacement_player_id: replacement?.id ?? null } : null;
  const key = scenarioKey(era, 300, team, remove, replacement?.id, handoff?.xi_ids);
  const [submitted, setSubmitted] = useState(() => ({
    body: scenarioBody(300, BASELINE_ERA, draft),
    key: scenarioKey(BASELINE_ERA, 300, draft?.team ?? "", draft?.remove_player_id ?? "", undefined, handoff?.xi_ids),
    handoff, attempt: 0,
  }));
  const sim = useAsync(async (signal) => ({ ...submitted, result: await api.simulateSeason(submitted.body, signal) }),
    submitted.attempt + "|" + submitted.key);
  const run = (next: SeasonOverride | null = draft, nextKey = key, nextHandoff = handoff) => setSubmitted((previous) => ({
    body: scenarioBody(300, era, next), key: nextKey, handoff: nextHandoff, attempt: previous.attempt + 1,
  }));

  const clear = () => {
    setHandoff(null);
    setMissingHandoff(false);
    setTeam("");
    setRemove("");
    setReplacement(null);
    const query = Object.fromEntries(parseHash(window.location.hash).query);
    for (const name of ["handoff", "team", "remove_player_id"]) delete query[name];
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
  const data = sim.data?.result;
  const applied = data?.overrides_applied;
  const deltas = data?.baseline_comparison;
  const focusDelta = deltas?.find((delta) => delta.team === applied?.team);
  const shownHandoff = sim.data?.handoff;
  const changed = sim.data != null && sim.data.key !== key;
  const incomplete = !handoff && Boolean(team || remove || replacement) && (!team || !remove);
  const absent = !handoff && !!remove && xi.length > 0 && !xi.some((player) => player.player_id === remove);
  const canRun = !incomplete && !absent;
  const name = (id: string) => nameOf.get(id) ?? resolvedNames[id] ?? (replacement?.id === id ? replacement.name : id);
  const leader = data?.standings.reduce<SeasonStanding | null>((best, row) => !best || row.title_prob > best.title_prob ? row : best, null);
  const candidate = live.data ?? restored;
  const savedOverride = candidate?.overrides_applied;
  const saveMatchesHandoff = handoff && savedOverride?.team === handoff.team && "custom_xi_ids" in savedOverride
    && savedOverride.custom_xi_ids.join(",") === handoff.xi_ids.join(",");
  const save = !handoff || saveMatchesHandoff ? candidate : null;
  const focused = focus ?? save?.user_team ?? handoff?.team ?? favoriteTeam ?? "";
  const focusTeams = [...new Set((save?.standings ?? data?.standings ?? []).map((row) => row.team).concat(teams))].sort();
  const savePending = live.loading;
  const changeLens = (next: SeasonLens) => {
    setLens(next);
    if (next === "odds" && tab === "fixtures") setTab("table");
    try { sessionStorage.setItem(LENS_KEY, next); } catch { /* Storage is optional. */ }
  };
  const runLive = (load: (signal: AbortSignal) => Promise<SeasonSave>) => {
    const execute = () => live.run(async (signal) => {
      const next = await load(signal);
      if (!signal.aborted) {
        try {
          localStorage.setItem(SAVE_KEY, JSON.stringify(next));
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
      const started = await api.seasonSaveInit({ seed, era, overrides: draft, user_team: focused || null }, signal);
      return full ? api.seasonSaveAdvance({ save: started, count: started.fixtures.length }, signal) : started;
    });
  };
  const advance = (count: number) => {
    if (!save || savePending || count <= 0) return;
    runLive((signal) => api.seasonSaveAdvance({ save, count }, signal));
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
        <div className="flex flex-wrap items-center gap-2">
          <div role="group" aria-label="Season lens"><Segmented size="sm" value={lens} onChange={changeLens}
            options={[{ value: "save", label: "One season" }, { value: "odds", label: "300 seasons" }]} /></div>
          {(lens === "odds" || !save) && <button type="button" className="cc-action primary"
            disabled={savePending || (!save && !canRun)} onClick={() => save ? changeLens("save") : playSeason()}>
            {savePending ? <Loader2 size={14} className="animate-spin" /> : <Play size={14} />}
            {save ? "Resume One Season" : handoff ? "Play 74-Match Season with Drafted XI" : "Play One Season"}
          </button>}
          {data && lens === "odds" && <span className="num text-xs text-muted sm:ml-auto">
            {fmtInt(data.n_seasons)} seasons · {data.league_matches + data.playoff_matches} matches each
          </span>}
        </div>
        {handoff && <CustomXiBanner handoff={handoff} onClear={clear} loading={sim.loading}
          delta={applied && "custom_xi_ids" in applied && shownHandoff === handoff && !changed ? focusDelta : undefined} />}
        {missingHandoff && <p className="text-xs text-amber">No complete custom XI was available in this session.</p>}
        <details className="rounded-lg border border-hair bg-chalk/65 px-2.5 py-2">
          <summary className="cursor-pointer text-sm font-semibold">Scenario &amp; What-If</summary>
          <div className="mt-2 space-y-2.5">
            <Field label="Era" className="max-w-xs"><Select value={era} onChange={(value) => setEra(value as SimulationEra)} options={ERA_OPTIONS} /></Field>
            {!handoff && <>
              <SeasonPrompt team={team} remove={remove} replacement={replacement} teams={teams} xi={xi} name={name}
                onRead={(nextTeam, nextRemove, nextReplacement, labels) => {
                  setTeam(nextTeam);
                  setRemove(nextRemove);
                  setReplacement(nextReplacement);
                  if (labels) setResolvedNames((previous) => ({ ...previous, ...labels }));
                }} />
              <div className="grid min-w-0 gap-2 sm:grid-cols-3">
                <Field label="Team"><Select value={team} onChange={pickTeam}
                  options={[...new Set([...teams, ...(team ? [team] : [])])]} placeholder="Choose a franchise" /></Field>
                <Field label="Remove from XI"><Select value={remove} onChange={setRemove}
                  options={[
                    ...xi.map((player) => ({ value: player.player_id, label: player.full_name + " · " + player.role })),
                    ...(remove && !xi.some((player) => player.player_id === remove) ? [{ value: remove, label: name(remove) }] : []),
                  ]} placeholder={team ? "Choose from the XI" : "Pick a team first"} /></Field>
                <Field label="Replacement (optional)"><SearchCombobox placeholder="Best reserve if left empty" include={["players"]}
                  selectedLabel={replacement?.name ?? null} onClear={() => setReplacement(null)}
                  onSelect={(hit) => { if (hit.kind === "player") setReplacement({ id: hit.player.player_id, name: hit.player.full_name || hit.player.name }); }} /></Field>
              </div>
              {squads.error != null && <ErrorBanner error={squads.error} onRetry={squads.reload} compact />}
              {absent && <p role="status" className="text-xs text-amber">{name(remove)} is outside the current {team} XI.</p>}
            </>}
            <div className="flex flex-wrap items-center gap-2">
              <button type="button" className="cc-action" disabled={!canRun || sim.loading}
                onClick={() => { changeLens("odds"); run(); }}>{sim.loading ? "Simulating…" : "Run Season Simulation"}</button>
              {!handoff && <>
                <button type="button" className="cc-action" disabled={sim.loading} onClick={() => { changeLens("odds"); bumrahPreset(); }}>What if MI lose Bumrah?</button>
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
            <button type="button" className="cc-action" disabled={savePending || save.next_fixture_index >= save.fixtures.length}
              onClick={() => advance(save.fixtures.length - save.next_fixture_index)}>Sim Full Season</button>
            <button type="button" className="cc-action" disabled={savePending || !canRun} onClick={() => playSeason()}>New Season</button>
          </div>
        </Card>}
      </>}

      <div className="flex flex-wrap items-center justify-between gap-1 border-b border-hair">
        <HubTabs id={tabId} label="Season views" value={tab} onChange={setTab}
          options={SEASON_TABS.filter((option) => lens === "save" || option.value !== "fixtures")} />
        {lens === "odds" && leader && data && <div className="pb-1"><ShareCardButton
          title={applied ? applied.team + " · IPL season simulation" : "IPL season title odds"}
          eyebrow={applied ? "Season what-if" : "Season baseline"}
          verdict={fmtInt(data.n_seasons) + " simulated 74-match seasons · " + (ERA_OPTIONS.find((item) => item.value === data.era)?.label ?? data.era)}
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
            {applied && "remove_player_id" in applied && focusDelta && <ImpactBanner team={applied.team} removed={name(applied.remove_player_id)}
              replacement={name(applied.replacement_player_id)} fromReserves={applied.replacement_from_reserves} delta={focusDelta}
              others={(deltas ?? []).filter((row) => row.team !== applied.team)} />}
            {applied && "custom_xi_ids" in applied && shownHandoff && (shownHandoff !== handoff || changed) && focusDelta &&
              <CustomXiBanner handoff={shownHandoff} delta={focusDelta} />}
            <ProjectedTable standings={data.standings} deltas={deltas} focus={applied?.team ?? focused} />
            {data.position_probs && <PositionMatrix standings={data.standings} position={data.position_probs} focus={focused} />}
          </>}
          {data && tab === "playoffs" && <SeasonBracket odds={data.bracket_odds} focus={focused} />}
        </> : save ? <>
          {tab === "table" && <LiveTable save={save} focus={focused} />}
          {tab === "playoffs" && <SeasonBracket save={save} focus={focused} onOpen={(index, element) => openFixture(index, "Playoffs", element)} />}
          {tab === "awards" && <SeasonAwards save={save} />}
          {tab === "fixtures" && <SeasonFixtures save={save} focus={focused} onFocus={setFocus}
            onOpen={(index, element) => openFixture(index, "Fixtures", element)} />}
        </> : !savePending && (tab === "awards" ? <StartSeasonAwards disabled={!canRun} onPlay={() => playSeason(true)} />
          : <EmptyState title="Start a playable 74-match season" hint="Play fixtures one at a time, simulate a round, or finish the season in one run." />)}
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

function SeasonPrompt({ team, remove, replacement, teams, xi, name, onRead }: {
  team: string; remove: string; replacement: Picked | null; teams: string[]; xi: DefaultSquad["key_xi"];
  name: (id: string) => string; onRead: (team: string, remove: string, replacement: Picked | null, labels?: Record<string, string>) => void;
}) {
  const [prompt, setPrompt] = useState("");
  const inputId = useId();
  const parser = useRunner<JevScenarioResponse>();
  const result = parser.data;
  const read = () => {
    const text = prompt.trim();
    if (!text) return;
    parser.run(async (signal) => {
      const context = { page: "season" };
      let result = await api.jevScenario(text, context, signal);
      const shorthand = /^(.+?)\s+without\s+(.+?)\s*[?.]?$/i.exec(text);
      if (!result.draft.remove_player_id && shorthand) {
        result = await api.jevScenario(`What if ${shorthand[1]} play without ${shorthand[2]}?`, context, signal);
      }
      const draft = result.draft;
      const removed = draft.remove_player_id ?? (result.action === "season_whatif" ? draft.player_id : undefined);
      const incoming = draft.add_player_id;
      const labels = await Promise.all(
        [removed, incoming].flatMap((id) => id && name(id) === id ? [api.player(id, {}, signal).then(
          ({ player }) => [id, player.full_name || player.name] as const,
          () => [id, id] as const,
        )] : []),
      );
      if (!signal.aborted && (draft.team || removed)) {
        const names = Object.fromEntries(labels);
        onRead(draft.team ?? team, removed ?? "", incoming ? { id: incoming, name: names[incoming] ?? name(incoming) } : null, names);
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
    alternatives: alternatives("remove_player_id", xi.filter((player) => player.player_id !== remove).map((player) => ({ value: player.player_id, label: player.full_name }))),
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
        summary={remove && team ? "Review the change, then run the season simulation." : "Choose a franchise and a player from its XI to complete the scenario."}
        onChipSelect={(key, value) => {
          if (key === "team") onRead(value, "", null);
          if (key === "remove_player_id") onRead(team, value, replacement);
          if (key === "add_player_id") onRead(team, remove, { id: value, name: name(value) });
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
      <h3 className="font-bold">{resume ? "Awards for your saved season" : "Start a playable 74-match season to view fixtures & awards"}</h3>
      <button type="button" disabled={disabled} className="cc-action primary mt-2" onClick={onPlay}>
        <Play size={13} /> {resume ? "View Saved Season Awards" : "Simulate 1 Full 74-Match Season for Cap Races & Awards"}
      </button>
    </Card>
  );
}

function TeamMark({ team }: { team: string }) {
  return <span className="inline-block border-l-[3px] pl-1 text-xs font-bold text-ink" title={team}
    style={{ borderColor: franchiseColor(team) }}>{shortFranchise(team)}</span>;
}

function LiveTable({ save, focus }: { save: SeasonSave; focus: string }) {
  const headings = ["#", "Team", "P", "W", "L", "T", "NR", "Pts", "NRR", "Last 5"];
  const formNames = { W: "Win", L: "Loss", T: "Tie", NR: "No result" };
  return (
    <Card pad={false} className="p-2.5 sm:p-4">
      <h3 className="font-bold">IPL points table</h3>
      <p className="mb-2 text-xs text-muted">Q marks teams qualified for the playoffs. NRR breaks points ties.</p>
      <table aria-label="IPL points table" className="w-full table-fixed border-collapse text-right text-[10px] sm:text-xs">
        <colgroup><col className="w-[5%]" /><col className="w-[16%]" /><col span={5} className="w-[6%]" />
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
              {[row.P, row.W, row.L, row.T, row.NR, row.Pts, fmtSigned(row.NRR, 3)].map((value, j) => (
                <td key={j} className={cx("num px-0.5 sm:px-2", j === 5 && "font-bold")}>{value}</td>
              ))}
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

function ProjectedTable({ standings, deltas, focus }: {
  standings: SeasonStanding[]; deltas?: SeasonDelta[]; focus: string;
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
      <p className="mb-2 text-xs text-muted">Season averages and the share of runs reaching each playoff milestone.</p>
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
  const positions = Array.from({ length: 10 }, (_, i) => i + 1);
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
                  <strong className="num">{i === 0 ? completed?.home_score : completed?.away_score}</strong>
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

function AwardCard({ title, accent, entries }: { title: string; accent: string; entries: AwardEntry[] }) {
  return (
    <Card pad={false} className="p-2.5 sm:p-3">
      <h3 className="mb-2 flex items-center gap-2 font-bold">
        <span aria-hidden="true" className={cx("h-2.5 w-2.5 rounded-full", accent)} />{title}
      </h3>
      {entries.length ? <ol className="divide-y divide-hair border-t border-hair">
        {entries.map((entry) => (
          <li key={entry.key} className="grid grid-cols-[1.65rem_minmax(0,1fr)_auto] items-center gap-1 py-1.5 sm:gap-2">
            <span className="num text-xs text-muted" title={entry.joint ? "Joint leader" : undefined}>{entry.joint && "="}{entry.rank}</span>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-1.5 text-xs"><strong>{entry.player}</strong><TeamMark team={entry.team} /></div>
              <div className="num text-[11px] text-muted">{entry.stats}</div>
            </div>
            {entry.rating != null && <span className="num whitespace-nowrap rounded-full border border-hair bg-chalk px-1.5 py-0.5 text-xs text-ink-soft">
              {fmtNum(entry.rating)} avg
            </span>}
          </li>
        ))}
      </ol> : <p className="text-xs text-muted">No eligible performances yet.</p>}
    </Card>
  );
}

function SeasonAwards({ save }: { save: SeasonSave }) {
  const awards = save.awards;
  return (
    <div className="grid gap-2 lg:grid-cols-2">
      <AwardCard title="Orange Cap · Top 5" accent="bg-amber" entries={awards.orange_cap.slice(0, 5).map((row) => ({
        key: row.team + ":" + row.player_id, rank: row.rank, player: row.full_name, team: row.team, rating: row.avg_rating, joint: row.joint_leader,
        stats: row.runs + " runs · " + row.innings + " inns · SR " + fmtNum(row.sr) + " · " + row.fifties + " 50s",
      }))} />
      <AwardCard title="Purple Cap · Top 5" accent="bg-[#6b3d86]" entries={awards.purple_cap.slice(0, 5).map((row) => ({
        key: row.team + ":" + row.player_id, rank: row.rank, player: row.full_name, team: row.team, rating: row.avg_rating, joint: row.joint_leader,
        stats: row.wickets + " W · " + row.overs + " ov · Econ " + fmtNum(row.econ, 2) + " · Best " + row.best_bowling,
      }))} />
      <AwardCard title="Season MVP · Top 5" accent="bg-up" entries={awards.mvp.slice(0, 5).map((row) => ({
        key: row.team + ":" + row.player_id, rank: row.rank, player: row.full_name, team: row.team, rating: row.avg_rating, joint: row.joint_leader,
        stats: fmtSigned(row.total_wpa, 2) + " WPA · " + row.runs + " runs · " + row.wickets + " W",
      }))} />
      <AwardCard title="Team of the Tournament" accent="bg-ink" entries={awards.team_of_tournament.map((row) => {
        const total = Object.values(save.player_totals).find((player) => player.player_id === row.player_id && player.team === row.team);
        const role = row.is_keeper ? "WK" : /all.round/i.test(row.role) ? "AR" : /bowler/i.test(row.role) ? "BOWL" : "BAT";
        return {
          key: row.player_id, rank: row.batting_position, player: row.full_name, team: row.team, rating: row.avg_rating,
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
  if (fixture.no_result) return <>{shortFranchise(fixture.home)} v {shortFranchise(fixture.away)} · No result</>;
  if (fixture.winner === "tie") return <>{shortFranchise(fixture.home)} {fixture.home_score} · {shortFranchise(fixture.away)} {fixture.away_score} · Tie</>;
  const homeWon = fixture.home === fixture.winner;
  const winningTeam = homeWon ? fixture.home : fixture.away;
  const winner = shortFranchise(winningTeam) + " " + (homeWon ? fixture.home_score : fixture.away_score);
  const loser = shortFranchise(homeWon ? fixture.away : fixture.home) + " " + (homeWon ? fixture.away_score : fixture.home_score);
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
        {replay.data.no_result ? <MatchHub matchday={null} noResult={replay.data} /> : <MatchHub matchday={replay.data} />}
        {!replay.data.no_result && replay.data.playoff_tiebreak && <p className="mt-2 text-xs font-semibold text-ink">
          {replay.data.playoff_tiebreak.winner_name} won the seeded playoff tiebreak after the match finished level.
        </p>}
      </> : <Card>
        {replay.error != null ? <ErrorBanner error={replay.error} onRetry={() => { heading.current?.focus(); replay.reload(); }} compact />
          : <p role="status" className="flex items-center gap-2 text-sm text-muted"><Loader2 size={14} className="animate-spin" /> Loading match replay…</p>}
      </Card>}
    </dialog>
  );
}

