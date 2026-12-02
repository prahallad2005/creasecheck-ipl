import { usePrefs } from "../lib/prefs";
import { lazy, Suspense, useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { Area, Bar, BarChart, CartesianGrid, Cell, ComposedChart, ErrorBar, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ChevronDown, Crosshair, Dices, Trophy, Loader2, Play, Sparkles, Users } from "lucide-react";
import { ShareCardButton } from "../components/ShareCardButton";
import { useMeta } from "../components/Filters";
import { SearchCombobox, type SearchHit } from "../components/SearchCombobox";
import { C, Card, ChartLegend, DataTable, EmptyState, ErrorBanner, Field, PageHeader, Pill, SectionTitle, Segmented, Select, Skeleton, Stat, axisProps, cx, inputCls, tooltipProps, franchiseColor, type Column } from "../components/ui";
import { api } from "../lib/api";
import { fmtInt, fmtNum, fmtPct, fmtProb, fmtSigned, isNum, shortVenue } from "../lib/format";
import { useAsync, useRunner } from "../lib/hooks";
import { href, navigate, parseHash, type Route } from "../lib/router";
import type {
  BattingProjection,
  BowlingProjection,
  DefaultSquad,
  EntryPointCurvePoint,
  EntryPointResponse,
  InningsNum,
  OverProgressionPoint,
  SimulateMatchRequest,
  SimulateMatchResponse,
  SimulationEra,
  SimulatorPreset,
  TeamProjection,
} from "../types/api";

type Mode = "match" | "entry" | "season";

const SeasonSimulatorView = lazy(() => import("./SeasonSimulatorView"));
const MODE_QUERY: Record<Mode, string | undefined> = { match: undefined, entry: "entry-point", season: "season" };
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
const SIM_OPTIONS = [500, 1000, 2000, 3000].map((n) => ({ value: String(n), label: `${fmtInt(n)} sims` }));
const SEED = 42;
const PRESET_MATCHUPS: Record<string, string> = {
  "mi-2020-csk-2023": "MI 2020 vs CSK 2023",
  "icons-modern": "IPL Icons vs Modern XI",
  "spin-pace": "Spin vs Pace",
  "rcb-kkr-legends": "RCB vs KKR Legends",
};

const T1 = C.turf;
const T2 = C.amber;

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
    <div>
      <PageHeader
        eyebrow="Simulator"
        title="Play the match before it's played"
        subtitle="Simulate every ball using IPL batting, bowling and venue data."
        compact
        right={<Segmented
          size="sm"
          value={mode}
          onChange={setMode}
          options={[
            { value: "match", label: <span className="inline-flex items-center gap-1.5 whitespace-nowrap"><Dices size={14} /> 20-Over Match Simulator</span> },
            { value: "entry", label: <span className="inline-flex items-center gap-1.5 whitespace-nowrap"><Crosshair size={14} /> Entry-Point Optimizer</span> },
            { value: "season", label: <span className="inline-flex items-center gap-1.5 whitespace-nowrap"><Trophy size={14} /> 74-Match Season Bracket</span> },
          ]}
        />}
      />
      {seen.has("match") && (
        <div className={mode === "match" ? undefined : "hidden"}>
          <MatchSimulator route={route} visible={mode === "match"} />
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

interface XI {
  team1_name: string;
  team1_batters: (string | null)[];
  team1_bowlers: (string | null)[];
  team2_name: string;
  team2_batters: (string | null)[];
  team2_bowlers: (string | null)[];
}
type ListKey = "team1_batters" | "team1_bowlers" | "team2_batters" | "team2_bowlers";

const xiFromPreset = (p: SimulatorPreset): XI => ({
  team1_name: p.team1_name,
  team1_batters: [...p.team1_batters],
  team1_bowlers: [...p.team1_bowlers],
  team2_name: p.team2_name,
  team2_batters: [...p.team2_batters],
  team2_bowlers: [...p.team2_bowlers],
});

const xiComplete = (x: XI) =>
  !!x.team1_name.trim() && !!x.team2_name.trim() && (["team1_batters", "team1_bowlers", "team2_batters", "team2_bowlers"] as ListKey[]).every((k) => x[k].every(Boolean));

function matchRequest(xi: XI | null, venue: string, era: SimulationEra, nSims: number): SimulateMatchRequest | null {
  if (!xi || !xiComplete(xi) || !venue) return null;
  return {
    team1_name: xi.team1_name.trim(),
    team1_batters: xi.team1_batters as string[],
    team1_bowlers: xi.team1_bowlers as string[],
    team2_name: xi.team2_name.trim(),
    team2_batters: xi.team2_batters as string[],
    team2_bowlers: xi.team2_bowlers as string[],
    venue_canonical: venue,
    era,
    n_sims: nSims,
    seed: SEED,
  };
}

function franchiseXI(squad: DefaultSquad) {
  return { name: squad.team, batters: squad.batting_order, bowlers: squad.bowling_options.slice(0, 7) };
}

function MatchSimulator({ route, visible }: { route: Route; visible: boolean }) {
  const presets = useAsync((s) => api.simulatorPresets(s), "sim-presets");
  const squads = useAsync((signal) => api.moneyballSquads(signal), "moneyball-squads");
  const [handoff] = useState(() => readCustomXiHandoff(route));
  const [customApplied, setCustomApplied] = useState(false);
  const drafted = useAsync(async (signal) => {
    const profiles = await Promise.all(handoff!.xi_ids.map((id) => api.player(id, { season_from: 2023 }, signal)));
    const ranked = profiles.map(({ player, bowling_summary: bowl }) => ({
      id: player.player_id, name: player.full_name || player.name, recent: bowl.filtered?.balls ?? 0, career: bowl.overall?.balls ?? 0,
    })).sort((a, b) => b.recent - a.recent || b.career - a.career);
    const options = Math.min(6, Math.max(5, ranked.filter((player) => player.recent >= 24).length));
    return { bowlers: ranked.slice(0, options).map((player) => player.id), names: Object.fromEntries(ranked.map(({ id, name }) => [id, name])) };
  }, handoff?.xi_ids.join(",") ?? "", Boolean(handoff));
  const meta = useMeta();
  const [presetId, setPresetId] = useState<string | null>(null);
  const [xi, setXi] = useState<XI | null>(null);
  const [venue, setVenue] = useState("");
  const { defaultEra } = usePrefs();
  const [selectedEra, setEra] = useState<SimulationEra | null>(null);
  const era = selectedEra ?? defaultEra;
  const [nSims, setNSims] = useState("2000");
  const [editOpen, setEditOpen] = useState(false);
  const editorId = useId();
  const [names, setNames] = useState<Record<string, string>>({});
  const sim = useRunner<{ key: string; result: SimulateMatchResponse }>();
  const pendingKey = useRef<string | null>(null);
  const booted = useRef(false);
  const currentRequest = matchRequest(xi, venue, era, Number(nSims));

  const runWith = useCallback(
    (x: XI, v: string, e: SimulationEra, n: number) => {
      const body = matchRequest(x, v, e, n);
      if (!body) return;
      const key = JSON.stringify(body);
      pendingKey.current = key;
      sim.run(async (signal) => ({ key, result: await api.simulateMatch(body, signal) }));
    },
    [sim.run],
  );

  const applyPreset = useCallback(
    (p: SimulatorPreset, run: boolean) => {
      const x = xiFromPreset(p);
      booted.current = true;
      setCustomApplied(false);
      setPresetId(p.id);
      setXi(x);
      setVenue(p.venue_canonical);
      if (run) runWith(x, p.venue_canonical, era, Number(nSims));
    },
    [runWith, era, nSims],
  );

  useEffect(() => {
    if (booted.current) return;
    const first = presets.data?.presets[0];
    if (!handoff) {
      if (first) applyPreset(first, true);
      return;
    }
    const home = squads.data?.squads[handoff.team];
    const opponents = Object.values(squads.data?.squads ?? {}).filter((squad) => squad.team !== handoff.team);
    const overlap = (squad: DefaultSquad) => squad.xi_ids.filter((id) => handoff.xi_ids.includes(id)).length;
    const away = opponents.sort((a, b) => overlap(a) - overlap(b) || a.team.localeCompare(b.team))[0];
    if (!home || !away || !drafted.data) return;
    const opponent = franchiseXI(away);
    const custom: XI = {
      team1_name: handoff.team, team1_batters: handoff.xi_ids, team1_bowlers: drafted.data.bowlers,
      team2_name: opponent.name, team2_batters: opponent.batters, team2_bowlers: opponent.bowlers,
    };
    booted.current = true;
    setXi(custom);
    setVenue(home.venue_canonical);
    setNames({ ...drafted.data.names, ...Object.fromEntries(away.key_xi.map((player) => [player.player_id, player.full_name])) });
    setCustomApplied(true);
    runWith(custom, home.venue_canonical, era, Number(nSims));
  }, [applyPreset, drafted.data, era, handoff, nSims, presets.data, runWith, squads.data]);

  // Learn player names from each result: presets list only ids.
  useEffect(() => {
    const d = sim.data?.result;
    if (!d) return;
    setNames((prev) => {
      const next = { ...prev };
      for (const t of [d.team1, d.team2]) for (const r of [...t.batting_projections, ...t.bowling_projections]) next[r.player_id] = r.full_name;
      return next;
    });
  }, [sim.data]);

  const venues = useMemo(() => {
    const set = new Set<string>(meta?.grounds ?? []);
    for (const p of presets.data?.presets ?? []) set.add(p.venue_canonical);
    for (const squad of Object.values(squads.data?.squads ?? {})) set.add(squad.venue_canonical);
    return [...set].sort().map((v) => ({ value: v, label: shortVenue(v) }));
  }, [meta, presets.data, squads.data]);

  const editSlot = (key: ListKey, i: number, id: string | null, name?: string) => {
    if (!xi) return;
    if (id && xi[key].some((x, j) => x === id && j !== i)) return; // already in this list
    if (id && name) setNames((n) => ({ ...n, [id]: name }));
    setPresetId(null);
    if (key.startsWith("team1")) setCustomApplied(false);
    setXi({ ...xi, [key]: xi[key].map((x, j) => (j === i ? id : x)) });
  };

  const runCurrent = () => { if (xi) runWith(xi, venue, era, Number(nSims)); };
  const currentKey = JSON.stringify(currentRequest);
  const changed = sim.data !== null && sim.data.key !== currentKey && (!sim.loading || pendingKey.current !== currentKey);
  const handoffError = handoff && (drafted.error ?? squads.error ?? (squads.data && !squads.data.squads[handoff.team] ? new Error("The custom XI’s franchise has no current squad.") : null));
  const franchiseOptions = Object.keys(squads.data?.squads ?? {}).sort();
  const setFranchise = (slot: "team1" | "team2", team: string) => {
    const squad = squads.data?.squads[team];
    if (!xi || !squad) return;
    const replacement = franchiseXI(squad);
    setPresetId(null);
    if (slot === "team1") setCustomApplied(false);
    setNames((known) => ({ ...known, ...Object.fromEntries(squad.key_xi.map((player) => [player.player_id, player.full_name])) }));
    setXi({ ...xi, [`${slot}_name`]: replacement.name, [`${slot}_batters`]: replacement.batters, [`${slot}_bowlers`]: replacement.bowlers });
  };

  return (
    <div className="space-y-3">
      {customApplied && handoff && <div role="status" className="flex flex-wrap items-center gap-2 rounded-lg border border-hair border-l-4 bg-white px-3 py-2 text-xs" style={{ borderLeftColor: franchiseColor(handoff.team) }}>
        <Pill tone="turf">Custom XI</Pill>
        <strong>{handoff.label || handoff.team}</strong>
        <span className="text-muted">{handoff.team} · {handoff.source === "auction" ? "Auction Room" : "Roster Builder"}</span>
      </div>}
      {handoff && !xi && !handoffError && <p role="status" className="text-sm text-muted">Loading the custom XI for {handoff.team}…</p>}
      {handoffError && <ErrorBanner error={handoffError} onRetry={() => { drafted.reload(); squads.reload(); }} compact />}
      {!handoff && route.query.get("handoff") === "custom-xi" && <p role="status" className="text-sm text-amber">No complete custom XI was available in this session.</p>}
      <Card pad={false} className="p-2.5 sm:p-3">
        {presets.error != null && !presets.data ? (
          <ErrorBanner error={presets.error} onRetry={presets.reload} compact />
        ) : (
          <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1.5">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-muted">Presets</span>
            <div className="flex flex-wrap gap-1.5" role="group" aria-label="Match presets">
              {!presets.data
                ? Array.from({ length: 4 }, (_, i) => <Skeleton key={i} className="h-7 w-40 rounded-full" />)
                : presets.data.presets.map((p) => {
                    const active = presetId === p.id && venue === p.venue_canonical;
                    return (
                      <button
                        key={p.id}
                        title={p.name}
                        aria-pressed={active}
                        onClick={() => applyPreset(p, true)}
                        className={cx(
                          "inline-flex flex-wrap items-baseline gap-x-1.5 rounded-full border px-2.5 py-1 text-left text-[11px] transition-colors",
                          active ? "border-ink bg-ink text-white" : "border-hair bg-paper text-ink hover:border-turf",
                        )}
                      >
                        <span className="font-bold">{PRESET_MATCHUPS[p.id] ?? p.name}</span>
                        <span className={active ? "text-white/80" : "text-muted"}>{shortVenue(p.venue_canonical).replace(/ Stadium$/, "")}</span>
                      </button>
                    );
                  })}
            </div>
          </div>
        )}

          <div className="mt-2 flex flex-wrap items-end gap-x-2.5 gap-y-2 border-t border-hair pt-2">
            {xi && franchiseOptions.length > 0 && (["team1", "team2"] as const).map((slot) => (
              <Field key={slot} label={slot === "team1" ? "Team A" : "Team B"} className="w-48 max-w-full">
                <Select value={xi[`${slot}_name`]} onChange={(team) => setFranchise(slot, team)}
                  options={[...new Set([xi[`${slot}_name`], ...franchiseOptions])].filter((team) => team !== xi[slot === "team1" ? "team2_name" : "team1_name"])} />
              </Field>
            ))}
            <Field label="Venue" className="w-56 max-w-full">
              <Select value={venue} onChange={setVenue} options={venues} placeholder="Choose a ground" />
            </Field>
            <Field label="Era" className="w-52">
              <Select value={era} onChange={(v) => setEra(v as SimulationEra)} options={ERA_OPTIONS} />
            </Field>
            <Field label="Sims" className="w-28">
              <Select value={nSims} onChange={setNSims} options={SIM_OPTIONS} />
            </Field>
            <div className="flex flex-wrap gap-2">
              <button
                disabled={!currentRequest || sim.loading}
                onClick={runCurrent}
                className="cc-action primary h-9"
              >
                {sim.loading ? <Loader2 size={14} className="animate-spin" /> : <Play size={14} />}
                {sim.loading ? "Simulating…" : "Run simulation"}
              </button>
              <button disabled={!xi} aria-controls={editorId} aria-expanded={editOpen} onClick={() => setEditOpen(!editOpen)} className="cc-action h-9">
                <Users size={14} /> Customize XIs
                <ChevronDown size={14} className={cx("transition-transform", editOpen && "rotate-180")} />
              </button>
            </div>
          </div>
      </Card>

      {xi && <div id={editorId} hidden={!editOpen}>
        {editOpen && <Card>
          <div className="grid gap-6 lg:grid-cols-2">
            {(["team1", "team2"] as const).map((t) => (
              <TeamEditor
                key={t}
                color={t === "team1" ? T1 : T2}
                name={xi[`${t}_name`]}
                onName={(v) => { setPresetId(null); if (t === "team1") setCustomApplied(false); setXi({ ...xi, [`${t}_name`]: v }); }}
                batters={xi[`${t}_batters`]}
                bowlers={xi[`${t}_bowlers`]}
                names={names}
                onSlot={(list, i, id, name) => editSlot(`${t}_${list}`, i, id, name)}
                bats={t === "team1" ? "first" : "second"}
              />
            ))}
            {!xiComplete(xi) && <p className="text-[12.5px] font-semibold text-crimson lg:col-span-2">Fill every empty slot before running.</p>}
          </div>
        </Card>}
      </div>}

      {sim.error != null && <ErrorBanner error={sim.error} onRetry={currentRequest ? runCurrent : undefined} />}

      {changed && <div role="status" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber/30 bg-amber-soft px-3 py-2 text-sm text-ink">
        <span>Inputs changed — run simulation again to refresh results</span>
        <button type="button" className="cc-action" onClick={runCurrent} disabled={!currentRequest || sim.loading}>Run Now</button>
      </div>}

      {sim.data ? (
        <div className={cx("space-y-3 transition-opacity", sim.loading && "opacity-60")}>
          {visible && <MatchResults d={sim.data.result} />}
        </div>
      ) : (
        sim.loading || presets.loading || (handoff && !xi && !handoffError) ? <ResultsSkeleton /> : null
      )}
    </div>
  );
}

function TeamEditor({
  color,
  name,
  onName,
  batters,
  bowlers,
  names,
  onSlot,
  bats,
}: {
  color: string;
  name: string;
  onName: (v: string) => void;
  batters: (string | null)[];
  bowlers: (string | null)[];
  names: Record<string, string>;
  onSlot: (list: "batters" | "bowlers", i: number, id: string | null, name?: string) => void;
  bats: "first" | "second";
}) {
  const slot = (list: "batters" | "bowlers", id: string | null, i: number) => (
    <div key={`${list}-${i}`} className="flex items-center gap-2">
      <span className="num w-5 shrink-0 text-right text-[11px] text-muted">{i + 1}</span>
      <div className="min-w-0 flex-1">
        <SearchCombobox
          placeholder={list === "batters" ? "Search a batter…" : "Search a bowler…"}
          include={["players"]}
          selectedLabel={id ? (names[id] ?? id) : null}
          onClear={() => onSlot(list, i, null)}
          onSelect={(hit: SearchHit) => hit.kind === "player" && onSlot(list, i, hit.player.player_id, hit.player.full_name)}
        />
      </div>
    </div>
  );
  return (
    <div>
      <div className="flex items-center gap-2">
        <span className="h-3 w-3 shrink-0 rounded-full" style={{ background: color }} />
        <input value={name} onChange={(e) => onName(e.target.value)} className={cx(inputCls, "font-semibold")} aria-label="Team name" />
        <span className="shrink-0 text-[11px] text-muted">bats {bats}</span>
      </div>
      <div className="mt-3 text-[11px] font-semibold uppercase tracking-wider text-muted">Batting order</div>
      <div className="mt-1.5 space-y-1.5">{batters.map((id, i) => slot("batters", id, i))}</div>
      <div className="mt-4 text-[11px] font-semibold uppercase tracking-wider text-muted">Bowlers</div>
      <div className="mt-1.5 space-y-1.5">{bowlers.map((id, i) => slot("bowlers", id, i))}</div>
    </div>
  );
}

function ResultsSkeleton() {
  return (
    <div className="space-y-5">
      <Card>
        <Skeleton className="h-6 w-64" />
        <Skeleton className="mt-4 h-10" />
      </Card>
      <div className="grid gap-5 lg:grid-cols-2">
        <Skeleton className="h-36" />
        <Skeleton className="h-36" />
      </div>
    </div>
  );
}

function MatchResults({ d }: { d: SimulateMatchResponse }) {
  const t1 = d.team1.win_prob * 100;
  const t2 = d.team2.win_prob * 100;
  const tie = d.tie_prob * 100;
  const fav = t1 === t2 ? null : t1 > t2 ? d.team1 : d.team2;
  const [planOpen, setPlanOpen] = useState(false);

  return (
    <>
      <Card pad={false} className="profile-header relative p-3 sm:px-4">
        <div className="relative flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="eyebrow">Win probability</div>
            <h2 className="editorial-heading mt-1 text-[clamp(1.45rem,2.5vw,2.05rem)]">
              {fav ? (
                <>
                  {fav.name} win <span className="num">{fmtProb(fav.win_prob, 0)}</span> of {fmtInt(d.n_sims)} simulations
                </>
              ) : (
                "Dead even"
              )}
            </h2>
            <div className="mt-1 text-[13px] text-muted">{shortVenue(d.venue_canonical)}</div>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <Pill tone="turf">{ERA_SHORT[d.era]}</Pill>
            <ShareCardButton
              title={`${d.team1.name} vs ${d.team2.name}`}
              eyebrow="Match simulation"
              verdict={`${fmtInt(d.n_sims)} simulations at ${shortVenue(d.venue_canonical)} · ${ERA_SHORT[d.era]}`}
              subStats={[
                { label: d.team1.name, value: fmtProb(d.team1.win_prob) },
                { label: d.team2.name, value: fmtProb(d.team2.win_prob) },
                { label: "Tie", value: fmtProb(d.tie_prob) },
              ]}
              filename="creasecheck-match-odds"
            />
          </div>
        </div>
        <div className="relative mt-3">
          <div className="mb-2 flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 text-[13px] font-bold">
            <span style={{ color: T1 }}>
              {d.team1.name} <span className="num">{fmtPct(t1, 1)}</span>
            </span>
            {tie >= 0.05 && <span className="num text-[12px] font-semibold text-slate-500">Tie {fmtPct(tie, 1)}</span>}
            <span style={{ color: T2 }}>
              <span className="num">{fmtPct(t2, 1)}</span> {d.team2.name}
            </span>
          </div>
          <div className="flex h-3.5 overflow-hidden rounded-full bg-chalk">
            <div className="h-full transition-[width] duration-500" style={{ width: `${t1}%`, background: T1 }} />
            <div className="h-full bg-slate-300 transition-[width] duration-500" style={{ width: `${tie}%` }} />
            <div className="h-full transition-[width] duration-500" style={{ width: `${t2}%`, background: T2 }} />
          </div>
        </div>
      </Card>

      <div className="grid gap-3 lg:grid-cols-2">
        <Card pad={false} className="min-w-0 p-3 sm:px-4">
          <SectionTitle title="Projected score distribution" subtitle="Share of simulations ending in each 20-run band." right={<ChartLegend items={[{ label: d.team1.name, color: T1 }, { label: d.team2.name, color: T2 }]} />} />
          <ResponsiveContainer width="100%" height={218}>
            <BarChart data={d.score_histogram} margin={{ top: 8, right: 8, bottom: 0, left: 4 }} barGap={1}>
              <CartesianGrid vertical={false} stroke={C.grid} />
              <XAxis dataKey="bin_label" {...axisProps} interval="preserveStartEnd" />
              <YAxis {...axisProps} width="auto" tickFormatter={(v) => `${v}%`} />
              <Tooltip {...tooltipProps} labelFormatter={(l) => `${l} runs`} formatter={(v, n) => [fmtPct(Number(v), 1), n === "team1_pct" ? d.team1.name : d.team2.name]} />
              <Bar dataKey="team1_pct" fill={T1} radius={[3, 3, 0, 0]} isAnimationActive={false} />
              <Bar dataKey="team2_pct" fill={T2} radius={[3, 3, 0, 0]} isAnimationActive={false} />
            </BarChart>
          </ResponsiveContainer>
        </Card>
        <ProgressionCard match={d} />
      </div>

      <MatchWinImpact match={d} />

      <div className="grid gap-3 lg:grid-cols-2">
        <TeamKpis t={d.team1} color={T1} bats="Bats first" />
        <TeamKpis t={d.team2} color={T2} bats="Chases" />
      </div>

      <div className="grid gap-5 lg:grid-cols-2">
        <BattingCard t={d.team1} color={T1} />
        <BattingCard t={d.team2} color={T2} />
      </div>
      <div className="grid gap-5 lg:grid-cols-2">
        <BowlingCard t={d.team1} color={T1} />
        <BowlingCard t={d.team2} color={T2} />
      </div>

      <Card pad={false}>
        <button onClick={() => setPlanOpen((o) => !o)} className="flex w-full items-center justify-between px-5 py-3.5 text-left">
          <span className="text-[14px] font-bold text-ink">
            20-over bowling rotation plan <span className="ml-1 text-[12px] font-medium text-muted">who bowls each over</span>
          </span>
          <ChevronDown size={17} className={cx("text-muted transition-transform", planOpen && "rotate-180")} />
        </button>
        {planOpen && (
          <div className="space-y-5 border-t border-hair px-5 py-5">
            {/* team2's attack bowls the first innings at team1, and the other way round. */}
            <RotationRow title={`${d.team2.name} bowling (1st innings)`} plan={d.bowling_plans.team2} color={T2} />
            <RotationRow title={`${d.team1.name} bowling (2nd innings)`} plan={d.bowling_plans.team1} color={T1} />
          </div>
        )}
      </Card>
    </>
  );
}

const SCORE_TEAMS = [{ key: "team1", color: T1 }, { key: "team2", color: T2 }] as const;
type ScoreTeam = typeof SCORE_TEAMS[number]["key"];

function scoreFan(point: OverProgressionPoint, team: ScoreTeam) {
  const low = point[`${team}_p25`];
  const high = point[`${team}_p75`];
  return {
    outer: [point[`${team}_p10`] ?? low, point[`${team}_p90`] ?? high],
    inner: [low, high],
    center: point[`${team}_p50`] ?? point[`${team}_mean`] ?? point[`${team}_avg_runs`],
    hasMedian: isNum(point[`${team}_p50`]),
    hasOuter: isNum(point[`${team}_p10`]) && isNum(point[`${team}_p90`]),
    active: point[`${team}_active_frac`],
  };
}

function ProgressionCard({ match }: { match: SimulateMatchResponse }) {
  const progression = match.over_progression.map((point) => ({
    over: point.over, team1: scoreFan(point, "team1"), team2: scoreFan(point, "team2"),
  }));
  const usesFallback = progression.some((point) => SCORE_TEAMS.some(({ key }) => !point[key].hasMedian || !point[key].hasOuter));
  const range = (values: number[]) => values.map((value) => fmtNum(value, 0)).join("–");

  return (
    <Card pad={false} className="min-w-0 p-3 sm:px-4">
      <SectionTitle title="Over-by-over score fan"
        subtitle={usesFallback ? "Older runs use the middle 50% band and average score where wider percentiles are unavailable." : "Shading shows the middle 80% and middle 50% of scores. The line is the median."}
        right={<ChartLegend items={SCORE_TEAMS.map(({ key, color }) => ({ label: match[key].name, color }))} />} />
      <ResponsiveContainer width="100%" height={235}>
        <ComposedChart data={progression} margin={{ top: 8, right: 10, bottom: 0, left: 4 }}>
          <CartesianGrid vertical={false} stroke={C.grid} />
          <XAxis dataKey="over" {...axisProps} ticks={[1, 5, 10, 15, 20]} />
          <YAxis {...axisProps} width="auto" />
          <Tooltip {...tooltipProps} content={({ active, payload }) => {
            const point = payload?.[0]?.payload as (typeof progression)[number] | undefined;
            if (!active || !point) return null;
            return <div className="rounded-lg border border-hair bg-white p-2.5 text-xs shadow-sm">
              <strong>Over <span className="num">{point.over}</span></strong>
              {SCORE_TEAMS.map(({ key, color }) => {
                const fan = point[key];
                return <div key={key} className="mt-1.5 border-t border-hair pt-1.5">
                  <div className="font-semibold" style={{ color }}>{match[key].name}</div>
                  <div className="num">{fan.hasMedian ? "Median" : "Mean"} {fmtNum(fan.center, 0)} · P25–P75 {range(fan.inner)}</div>
                  {fan.hasOuter && <div className="num">P10–P90 {range(fan.outer)}</div>}
                  {isNum(fan.active) && <div className="num text-muted">{fmtProb(1 - fan.active, 0)} finished before this over</div>}
                </div>;
              })}
            </div>;
          }} />
          {SCORE_TEAMS.map(({ key, color }) => <Area key={key + "-outer"} dataKey={key + ".outer"} stroke="none" fill={color} fillOpacity={0.09} isAnimationActive={false} />)}
          {SCORE_TEAMS.map(({ key, color }) => <Area key={key + "-inner"} dataKey={key + ".inner"} stroke="none" fill={color} fillOpacity={0.19} isAnimationActive={false} />)}
          {SCORE_TEAMS.map(({ key, color }) => <Line key={key} type="linear" dataKey={key + ".center"} stroke={color} strokeWidth={2.5} dot={false} isAnimationActive={false} />)}
        </ComposedChart>
      </ResponsiveContainer>
    </Card>
  );
}

function MatchWinImpact({ match }: { match: SimulateMatchResponse }) {
  // With tied games scored as half a win, the linear slope per standard deviation
  // of a player's output is the API correlation times the result's standard deviation.
  const meanResult = match.team1.win_prob + 0.5 * match.tie_prob;
  const resultSpread = Math.sqrt(Math.max(0, match.team1.win_prob + 0.25 * match.tie_prob - meanResult ** 2));
  const players = (match.player_win_impact ?? []).filter((player) => isNum(player.win_correlation))
    .map((player) => ({ ...player, points: player.win_correlation * resultSpread * 100 }))
    .sort((a, b) => Math.abs(b.points) - Math.abs(a.points)).slice(0, 6);
  const scale = Math.max(1, ...players.map((player) => Math.abs(player.points)));
  if (!players.length) return null;
  return (
    <Card>
      <SectionTitle title="Player win contribution" subtitle="Estimated win-probability change per standard deviation of a player’s runs or wickets. The centre line marks zero, and ties count as half a win." />
      <ol className="space-y-2.5">
        {players.map((player) => (
          <li key={`${player.team}-${player.player_id}-${player.role}`} className="grid grid-cols-[minmax(0,1fr)_minmax(3rem,1fr)_9ch] items-center gap-2 text-xs sm:gap-4">
            <div className="min-w-0">
              <a className="font-semibold hover:underline" href={href("players", [player.player_id])}>{player.full_name}</a>
              <div className="text-muted">{match[player.team].name} · {player.role}</div>
            </div>
            <div className="relative h-2 rounded-full bg-grid" aria-hidden="true">
              <span className="absolute inset-y-0 left-1/2 w-px bg-muted/50" />
              <span className={cx("absolute inset-y-0 rounded-full", player.points < 0 ? "right-1/2 bg-crimson" : "left-1/2 bg-turf")}
                style={{ width: `${Math.abs(player.points) / scale * 50}%` }} />
            </div>
            <span className="num text-right font-semibold" title={`Win correlation ${fmtSigned(player.win_correlation, 2)}`}>{fmtSigned(player.points, 1, " pts")}</span>
          </li>
        ))}
      </ol>
    </Card>
  );
}

function TeamKpis({ t, color, bats }: { t: TeamProjection; color: string; bats: string }) {
  return (
    <Card>
      <div className="flex items-center justify-between">
        <span className="inline-flex items-center gap-2 text-[15px] font-bold text-ink">
          <span className="h-3 w-3 rounded-full" style={{ background: color }} />
          {t.name}
        </span>
        <span className="text-[11px] font-semibold uppercase tracking-wider text-muted">{bats}</span>
      </div>
      <div className="mt-4 grid grid-cols-2 gap-4 sm:grid-cols-4">
        <Stat label="Avg score" value={fmtNum(t.avg_score, 0)} />
        <Stat label="Median" value={fmtNum(t.median_score, 0)} />
        <Stat label="P10–P90" value={`${fmtNum(t.p10_score, 0)}–${fmtNum(t.p90_score, 0)}`} sub="8 in 10 sims land here" />
        <Stat label="Avg wickets" value={fmtNum(t.avg_wickets, 1)} />
      </div>
    </Card>
  );
}

const BAT_COLS: Column<BattingProjection>[] = [
  { key: "p", label: "Batter", render: (r) => <span className="font-semibold text-ink">{r.full_name}</span> },
  { key: "runs", label: "Runs", align: "right", sortValue: (r) => r.avg_runs, render: (r) => <span className="font-semibold">{fmtNum(r.avg_runs, 1)}</span> },
  { key: "balls", label: "Balls", align: "right", sortValue: (r) => r.avg_balls, render: (r) => fmtNum(r.avg_balls, 1) },
  { key: "sr", label: "SR", align: "right", sortValue: (r) => r.projected_sr, render: (r) => <span className="text-turf">{fmtNum(r.projected_sr, 1)}</span> },
  { key: "p30", label: "30+", align: "right", sortValue: (r) => r.prob_30_plus, render: (r) => fmtProb(r.prob_30_plus, 0) },
  { key: "p50", label: "50+", align: "right", sortValue: (r) => r.prob_50_plus, render: (r) => fmtProb(r.prob_50_plus, 0) },
];

const BOWL_COLS: Column<BowlingProjection>[] = [
  { key: "p", label: "Bowler", render: (r) => <span className="font-semibold text-ink">{r.full_name}</span> },
  { key: "ov", label: "Overs", align: "right", sortValue: (r) => r.overs, render: (r) => fmtNum(r.overs, 1) },
  { key: "runs", label: "Runs", align: "right", sortValue: (r) => r.avg_runs, render: (r) => fmtNum(r.avg_runs, 1) },
  { key: "w", label: "Wkts", align: "right", sortValue: (r) => r.avg_wickets, render: (r) => <span className="font-semibold">{fmtNum(r.avg_wickets, 2)}</span> },
  { key: "econ", label: "Econ", align: "right", sortValue: (r) => r.projected_econ, render: (r) => <span className="text-turf">{fmtNum(r.projected_econ, 2)}</span> },
];

const Dot = ({ color }: { color: string }) => <span className="inline-block h-2.5 w-2.5 rounded-full" style={{ background: color }} />;

function BattingCard({ t, color }: { t: TeamProjection; color: string }) {
  return (
    <Card>
      <SectionTitle icon={<Dot color={color} />} title={`${t.name} batting`} subtitle="Averages per simulation, in batting order. 30+ and 50+ are the share of simulations where they get there." />
      <DataTable rows={t.batting_projections} columns={BAT_COLS} rowKey={(r) => r.player_id} onRowClick={(r) => navigate("players", [r.player_id])} dense />
    </Card>
  );
}

function BowlingCard({ t, color }: { t: TeamProjection; color: string }) {
  return (
    <Card>
      <SectionTitle icon={<Dot color={color} />} title={`${t.name} bowling`} subtitle="Averages per simulation." />
      <DataTable rows={t.bowling_projections} columns={BOWL_COLS} rowKey={(r) => r.player_id} onRowClick={(r) => navigate("players", [r.player_id])} dense />
    </Card>
  );
}

const lastName = (n: string) => n.split(" ").slice(-1)[0] ?? n;

function RotationRow({ title, plan, color }: { title: string; plan: string[]; color: string }) {
  const bowlers = [...new Set(plan)];
  const shade = (name: string) => 0.25 + (0.75 * (bowlers.indexOf(name) + 1)) / Math.max(bowlers.length, 1);
  return (
    <div>
      <div className="mb-2 text-[12px] font-semibold text-ink-soft">{title}</div>
      <div className="grid grid-cols-5 gap-1.5 sm:grid-cols-10 xl:grid-cols-20">
        {plan.map((b, i) => (
          <div key={i} className="rounded-md border border-hair px-1 py-1.5 text-center" title={`Over ${i + 1}: ${b}`}>
            <div className="num text-[10px] text-muted">{i + 1}</div>
            <div className="mx-auto mt-1 h-1.5 w-6 rounded-full" style={{ background: color, opacity: shade(b) }} />
            <div className="mt-1 truncate text-[11px] font-semibold text-ink">{lastName(b)}</div>
          </div>
        ))}
      </div>
      <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-[11.5px] text-muted">
        {bowlers.map((b) => (
          <span key={b}>
            {b} <span className="num font-semibold text-ink-soft">×{plan.filter((x) => x === b).length}</span>
          </span>
        ))}
      </div>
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
    window.history.replaceState(null, "", href("simulator", [], { ...query, mode: "entry-point", batter: b?.id }));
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
        <ResultsSkeleton />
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
