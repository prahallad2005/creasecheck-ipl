import { usePrefs } from "../lib/prefs";
import { useId, useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { HeartCrack, Loader2, Play, RotateCcw, Sparkles, Trophy } from "lucide-react";
import { ReadStrip } from "../components/ReadStrip";
import { SearchCombobox } from "../components/SearchCombobox";
import { ShareCardButton } from "../components/ShareCardButton";
import { C, Card, DataTable, EmptyState, ErrorBanner, Field, Pill, SectionTitle, Segmented, Select, Skeleton, axisProps, cx, franchiseColor, inputCls, tooltipProps, type Column } from "../components/ui";
import { api } from "../lib/api";
import { fmtInt, fmtNum, fmtProb, fmtSigned } from "../lib/format";
import { useAsync, useRunner } from "../lib/hooks";
import { href, parseHash, useRoute, type Route } from "../lib/router";
import { readCustomXiHandoff, type CustomXiHandoff } from "./SimulatorPage";
import type { DefaultSquad, JevChip, JevScenarioResponse, SeasonDelta, SeasonOverride, SeasonStanding, SimulateSeasonRequest, SimulationEra } from "../types/api";

const ERA_OPTIONS: { value: SimulationEra; label: string }[] = [
  { value: "impact_sub", label: "Impact Sub Era" },
  { value: "pre_impact_sub", label: "Pre-Impact Sub" },
  { value: "all_time", label: "All-Time" },
];
const SEASON_OPTIONS = [300, 500, 1000];

const MI = "Mumbai Indians";
const BUMRAH = "462411b3";

/** Short labels keep the bar chart readable on a phone. */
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
const short = (t: string) => SHORT[t] ?? t;

const BASELINE_ERA: SimulationEra = "impact_sub";

function scenarioBody(n: number, era: SimulationEra, override: SeasonOverride | null): SimulateSeasonRequest {
  return { n_seasons: n, era, ...(override ? { overrides: override } : {}) };
}

function scenarioKey(era: SimulationEra, n: number, team: string, remove: string, replacement: string | undefined, xi?: string[]) {
  return JSON.stringify([era, n, team, remove, replacement ?? "", xi ?? []]);
}

export default function SeasonSimulatorView({ route, visible = true }: { route?: Route; visible?: boolean } = {}) {
  const currentRoute = useRoute();
  const active = route ?? currentRoute;
  return <SeasonStudio route={active} visible={visible} />;
}

function SeasonStudio({ route, visible }: { route: Route; visible: boolean }) {
  const squads = useAsync((signal) => api.moneyballSquads(signal), "moneyball-squads");
  const [handoff, setHandoff] = useState(() => readCustomXiHandoff(route));
  const [missingHandoff] = useState(() => !handoff && route.query.get("handoff") === "custom-xi");
  const [era, setEra] = useState<SimulationEra>(BASELINE_ERA);
  const [nSeasons, setNSeasons] = useState(300);
  const [team, setTeam] = useState(() => handoff?.team ?? route.query.get("team") ?? "");
  const [remove, setRemove] = useState(() => handoff ? "" : route.query.get("remove_player_id") ?? "");
  const [replacement, setReplacement] = useState<Picked | null>(null);
  const [resolvedNames, setResolvedNames] = useState<Record<string, string>>({});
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
  const key = scenarioKey(era, nSeasons, team, remove, replacement?.id, handoff?.xi_ids);
  const [submitted, setSubmitted] = useState(() => ({
    body: scenarioBody(300, BASELINE_ERA, draft),
    key: scenarioKey(BASELINE_ERA, 300, draft?.team ?? "", draft?.remove_player_id ?? "", undefined, handoff?.xi_ids),
    handoff, attempt: 0,
  }));
  const sim = useAsync(async (signal) => ({ ...submitted, result: await api.simulateSeason(submitted.body, signal) }),
    `${submitted.attempt}|${submitted.key}`);
  const run = (next: SeasonOverride | null = draft, nextKey = key, nextHandoff = handoff) => setSubmitted((previous) => ({
    body: scenarioBody(nSeasons, era, next), key: nextKey, handoff: nextHandoff, attempt: previous.attempt + 1,
  }));

  const clear = () => {
    setHandoff(null);
    setTeam("");
    setRemove("");
    setReplacement(null);
    const query = Object.fromEntries(parseHash(window.location.hash).query);
    for (const name of ["handoff", "team", "remove_player_id"]) delete query[name];
    window.history.replaceState(null, "", href("simulator", [], { ...query, mode: "season" }));
    run(null, scenarioKey(era, nSeasons, "", "", undefined), null);
  };
  const pickTeam = (team: string) => {
    setTeam(team);
    setRemove("");
    setReplacement(null);
  };
  const bumrahPreset = () => {
    setTeam(MI);
    setRemove(BUMRAH);
    setReplacement(null);
    run({ team: MI, remove_player_id: BUMRAH }, scenarioKey(era, nSeasons, MI, BUMRAH, undefined));
  };

  const data = sim.data?.result;
  const applied = data?.overrides_applied;
  const deltas = data?.baseline_comparison;
  const focusDelta = deltas?.find((delta) => delta.team === applied?.team);
  const shownHandoff = sim.data?.handoff;
  const changed = sim.data != null && sim.data.key !== key;
  const incomplete = !handoff && Boolean(team || remove || replacement) && (!team || !remove);
  const leader = data?.standings.reduce<SeasonStanding | null>((best, row) => !best || row.title_prob > best.title_prob ? row : best, null);
  const absent = !handoff && !!remove && xi.length > 0 && !xi.some((player) => player.player_id === remove);
  const canRun = !incomplete && !absent && !sim.loading;
  const name = (id: string) => nameOf.get(id) ?? resolvedNames[id] ?? (replacement?.id === id ? replacement.name : id);

  return (
    <div className="space-y-3">
      <Card pad={false} className="space-y-2.5 p-3 sm:px-4">
        <div className="flex flex-wrap items-end gap-x-3 gap-y-2 border-b border-hair pb-2.5">
          <h2 className="flex w-full items-center gap-2 self-center text-base font-bold tracking-tight text-ink lg:mr-auto lg:w-auto">
            {handoff ? <Trophy size={16} className="text-turf" /> : <HeartCrack size={16} className="text-turf" />}
            {handoff ? "74-match season bracket" : "What if a player drops out?"}
          </h2>
          <Field label="Era"><Segmented size="sm" value={era} onChange={setEra} options={ERA_OPTIONS} /></Field>
          <Field label="Seasons"><Segmented size="sm" value={nSeasons} onChange={setNSeasons}
            options={SEASON_OPTIONS.map((n) => ({ value: n, label: fmtInt(n) }))} /></Field>
        </div>
        {handoff ? <CustomXiBanner handoff={handoff} onClear={clear} loading={sim.loading} delta={
          applied && "custom_xi_ids" in applied && shownHandoff === handoff && !changed ? focusDelta : undefined
        } /> : <>
          {missingHandoff && <p className="mb-2 text-sm text-amber">No complete custom XI was available in this session.</p>}
          <SeasonPrompt team={team} remove={remove} replacement={replacement} teams={teams} xi={xi} name={name}
            onRead={(nextTeam, nextRemove, nextReplacement, labels) => {
              setTeam(nextTeam);
              setRemove(nextRemove);
              setReplacement(nextReplacement);
              if (labels) setResolvedNames((previous) => ({ ...previous, ...labels }));
            }} />
          <div className="grid min-w-0 gap-x-3 gap-y-2 sm:grid-cols-2 lg:grid-cols-3">
            <Field label="Team"><Select value={team} onChange={pickTeam} options={[...new Set([...teams, ...(team ? [team] : [])])]} placeholder="Choose a franchise" /></Field>
            <Field label="Remove from XI"><Select value={remove} onChange={setRemove}
              options={[
                ...xi.map((player) => ({ value: player.player_id, label: `${player.full_name} · ${player.role}` })),
                ...(remove && !xi.some((player) => player.player_id === remove) ? [{ value: remove, label: name(remove) }] : []),
              ]} placeholder={team ? "Choose from the XI" : "Pick a team first"} /></Field>
            <Field label="Replacement (optional)"><SearchCombobox placeholder="Best reserve if left empty" include={["players"]}
              selectedLabel={replacement?.name ?? null} onClear={() => setReplacement(null)}
              onSelect={(hit) => { if (hit.kind === "player") setReplacement({ id: hit.player.player_id, name: hit.player.full_name || hit.player.name }); }} /></Field>
          </div>
          {squads.error != null && <ErrorBanner error={squads.error} onRetry={squads.reload} compact />}
          {absent && <p role="status" className="mt-2 text-sm text-amber">{name(remove)} is outside the current {team} XI. Choose a player from the XI to run the scenario.</p>}
        </>}
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" className="cc-action primary" disabled={!canRun} onClick={() => run()}>
            {sim.loading ? <Loader2 size={14} className="animate-spin" /> : <Play size={14} />}
            {sim.loading ? "Simulating seasons…" : "Run Season Simulation"}
          </button>
          {!handoff && <>
            <button type="button" className="cc-action" onClick={bumrahPreset} disabled={sim.loading}>What if MI lose Bumrah?</button>
            {(team || remove || replacement) && <button type="button" className="cc-action" onClick={clear}><RotateCcw size={14} /> Baseline</button>}
          </>}
          {data && <span className="num text-xs text-muted sm:ml-auto">{fmtInt(data.n_seasons)} seasons · {fmtInt(data.league_matches + data.playoff_matches)} matches each</span>}
          {leader && data && <ShareCardButton
            title={applied ? `${applied.team} · IPL season simulation` : "IPL season title odds"}
            eyebrow={applied ? "Season what-if" : "Season baseline"}
            verdict={`${fmtInt(data.n_seasons)} simulated 74-match seasons · ${ERA_OPTIONS.find((item) => item.value === data.era)?.label ?? data.era}`}
            heroLabel={applied ? applied.team + " title chance" : leader.team + " title chance"}
            heroStat={fmtProb(data.standings.find((row) => row.team === applied?.team)?.title_prob ?? leader.title_prob)}
            subStats={[...data.standings].sort((a, b) => b.title_prob - a.title_prob).slice(0, 3).map((row) => ({ label: row.team, value: fmtProb(row.title_prob) }))}
            filename="creasecheck-season-odds"
          />}
        </div>
      </Card>
      {sim.error != null && <ErrorBanner error={sim.error} onRetry={sim.reload} />}
      {changed && <div role="status" className="rounded-lg border border-amber/30 bg-amber-soft px-3 py-2 text-sm text-ink">
        Scenario inputs changed — click Run Season Simulation to update
      </div>}
      {!data && sim.loading && <Card><Skeleton className="h-64" /></Card>}
      {data && (
        <div className={cx("space-y-3", sim.loading && "opacity-60 transition-opacity")}>
          {applied && "remove_player_id" in applied && focusDelta && <ImpactBanner
            team={applied.team} removed={name(applied.remove_player_id)} replacement={name(applied.replacement_player_id)}
            fromReserves={applied.replacement_from_reserves} delta={focusDelta}
            others={(deltas ?? []).filter((row) => row.team !== applied.team)}
          />}
          {applied && "custom_xi_ids" in applied && shownHandoff && (shownHandoff !== handoff || changed) && focusDelta && (
            <CustomXiBanner handoff={shownHandoff} delta={focusDelta} />
          )}
          <PointsTable standings={data.standings} deltas={deltas} overridden={applied?.team} />
          {visible && <ProbabilityChart standings={data.standings} />}
        </div>
      )}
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

function ProbabilityChart({ standings }: { standings: SeasonStanding[] }) {
  const rows = [...standings]
    .sort((a, b) => b.title_prob - a.title_prob)
    .map((s) => ({ team: short(s.team), full: s.team, Title: +(s.title_prob * 100).toFixed(1), Playoffs: +(s.playoff_prob * 100).toFixed(1) }));
  return (
    <Card>
      <SectionTitle title="Championship & playoff probability" subtitle="Share of simulated seasons in which each team made the top four, and won the title." />
      <ResponsiveContainer width="100%" height={Math.max(320, rows.length * 38)}>
        <BarChart data={rows} layout="vertical" margin={{ top: 4, right: 24, bottom: 4, left: 0 }} barGap={2}>
          <CartesianGrid stroke={C.grid} horizontal={false} />
          <XAxis type="number" domain={[0, 100]} tickFormatter={(v) => `${v}%`} {...axisProps} />
          <YAxis type="category" dataKey="team" width={52} {...axisProps} />
          <Tooltip {...tooltipProps} formatter={(v) => `${Number(v).toFixed(1)}%`} labelFormatter={(_, p) => (p?.[0]?.payload as { full?: string } | undefined)?.full ?? ""} />
          <Legend wrapperStyle={{ fontSize: 12 }} />
          <Bar dataKey="Playoffs" fill={C.baseline} radius={[0, 4, 4, 0]} barSize={12} isAnimationActive={false} />
          <Bar dataKey="Title" fill={C.turf} radius={[0, 4, 4, 0]} barSize={12} isAnimationActive={false} />
        </BarChart>
      </ResponsiveContainer>
    </Card>
  );
}

function PointsTable({ standings, deltas, overridden }: { standings: SeasonStanding[]; deltas?: SeasonDelta[]; overridden?: string }) {
  const { favoriteTeam } = usePrefs();
  const dmap = useMemo(() => new Map((deltas ?? []).map((d) => [d.team, d])), [deltas]);
  const columns: Column<SeasonStanding>[] = [
    {
      key: "team",
      label: "Team",
      sortValue: (r) => r.team,
      render: (r) => (
        <span className="inline-flex items-center gap-2 whitespace-nowrap font-semibold text-ink">
          <span className="h-4 w-1 rounded-full" style={{ background: franchiseColor(r.team) }} aria-hidden="true" />
          <Pill tone={r.team === favoriteTeam ? "turf" : "slate"} className="num w-11 justify-center">{short(r.team)}</Pill>
          <span className="hidden sm:inline">{r.team}</span>
        </span>
      ),
    },
    { key: "w", label: "Avg Wins", align: "right", sortValue: (r) => r.avg_wins, render: (r) => fmtNum(r.avg_wins, 2) },
    { key: "pts", label: "Avg Pts", align: "right", sortValue: (r) => r.avg_points, render: (r) => <span className="font-semibold text-ink">{fmtNum(r.avg_points, 1)}</span> },
    { key: "nrr", label: "Avg NRR", align: "right", sortValue: (r) => r.avg_nrr, render: (r) => fmtSigned(r.avg_nrr, 3) },
    { key: "po", label: "Top 4 (Playoffs)", align: "right", heat: "high", sortValue: (r) => r.playoff_prob, render: (r) => fmtProb(r.playoff_prob) },
    { key: "t2", label: "Top 2 (Q1)", align: "right", heat: "high", sortValue: (r) => r.top2_prob, render: (r) => fmtProb(r.top2_prob) },
    { key: "f", label: "Final", align: "right", heat: "high", sortValue: (r) => r.final_prob, render: (r) => fmtProb(r.final_prob) },
    { key: "title", label: "Title %", align: "right", heat: "high", sortValue: (r) => r.title_prob, render: (r) => <strong>{fmtProb(r.title_prob)}</strong> },
  ];
  if (overridden) columns.push({
    key: "title-delta", label: "Title Δ", align: "right", className: "sticky right-0 z-[1] border-l border-hair bg-white",
    sortValue: (r) => dmap.get(r.team)?.title_prob_delta,
    render: (r) => {
      const change = dmap.get(r.team)?.title_prob_delta;
      return change === undefined ? "—" : <span className={cx("font-semibold", change > 0 && "text-turf-strong", change < 0 && "text-crimson")}>{fmtSigned(change * 100, 2, " pts")}</span>;
    },
  });
  return (
    <Card pad={false} className="p-3">
      <div className="mb-2">
        <h3 className="text-[17px] font-bold tracking-tight text-ink">Playoff odds and projected standings</h3>
        <p className="text-xs text-muted">Averages across every simulated season. NRR breaks ties on points.</p>
      </div>
      {standings.length === 0 ? (
        <EmptyState title="No standings returned" />
      ) : (
        <DataTable highlightRow={r => r.team === (overridden ?? favoriteTeam)} rows={standings} columns={columns} rowKey={(r) => r.team}
          cohortLabel="Each playoff stage ranks all franchises in the displayed simulation" initialSort="pts" initialDir="desc" dense />
      )}
    </Card>
  );
}

