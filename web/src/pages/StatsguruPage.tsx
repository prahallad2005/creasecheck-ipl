import { useEffect, useRef, useState } from "react";
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Download, Link2, Play, RotateCcw } from "lucide-react";
import { AdvancedFields, EraChips, bowlingOptions, filtersFromQuery, toApiFilters, useMeta } from "../components/Filters";
import { SaveQuery } from "../components/SaveQuery";
import { SearchCombobox } from "../components/SearchCombobox";
import { AsyncBlock, C, Card, DataTable, EmptyState, Field, PageHeader, SectionTitle, Segmented, Select, SkeletonCard, Stat, axisProps, inputCls, tooltipProps, type Column } from "../components/ui";
import { api, statsguruExportUrl } from "../lib/api";
import { useAsync } from "../lib/hooks";
import { eraRange, savedHref, stringParams, usePrefs } from "../lib/prefs";
import { href, navigate, replaceRoute, type Route } from "../lib/router";
import type { Discipline, StatsguruParams, StatsguruResult, StatsRow } from "../types/api";

const disciplines: { value: Discipline; label: string }[] = [
  { value: "batting", label: "Batting" }, { value: "bowling", label: "Bowling" },
  { value: "partnerships", label: "Partnerships" }, { value: "team", label: "Team Totals" },
];
const playerGroups = ["player", "season", "ground", "opposition", "team", "phase", "over", "bowling_type", "stage", "innings", "match_innings"];
const groups: Record<Discipline, string[]> = {
  batting: playerGroups, bowling: playerGroups,
  partnerships: ["pair", "season", "ground", "opposition", "team", "phase", "match_innings"],
  team: ["team", "season", "ground", "opposition", "phase", "over", "stage", "innings", "match_innings"],
};
const metrics = {
  batting: "matches innings runs balls dismissals not_outs average strike_rate fours sixes fifties hundreds high_score boundary_pct dot_pct",
  bowling: "matches innings balls overs maidens runs_conceded wickets economy average strike_rate three_w four_w best_figures dot_pct boundary_pct",
  partnerships: "innings runs balls run_rate fours sixes fifty_plus hundred_plus highest dot_pct boundary_pct",
  team: "matches innings wins win_pct runs balls wickets avg_total run_rate fours sixes boundary_pct dot_pct highest_total lowest_total",
};
const detailMetrics = {
  batting: "runs balls not_out strike_rate fours sixes dot_pct",
  bowling: "overs balls maidens runs_conceded wickets economy dots fours_conceded sixes_conceded",
};
const labels: Record<string, string> = { match_innings: "Individual innings / spells", pair: "Batting pair", over: "Over (1–20)", stage: "Match stage", player_name: "Player", innings_num: "Innings number", venue_canonical: "Ground", sub_label: "Style", key: "Group order", label: "Group name", three_w: "3+ wickets", four_w: "4+ wickets" };
function label(k: string) { return labels[k] ?? (k[0].toUpperCase() + k.slice(1)).replaceAll("_pct", " %").replaceAll("_", " "); }
function options(keys: string[]) { return keys.map(value => ({ value, label: label(value) })); }
function display(value: StatsRow[string]) {
  if (value == null) return "—";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  return typeof value === "number" ? value.toLocaleString("en-IN", { maximumFractionDigits: 2 }) : value;
}

function queryState(query: URLSearchParams): StatsguruParams & Required<Pick<StatsguruParams, "discipline" | "group_by" | "sort" | "order" | "limit">> {
  const discipline = disciplines.find(d => d.value === query.get("discipline"))?.value ?? "batting";
  const group_by = groups[discipline].find(g => g === query.get("group_by")) ?? groups[discipline][0];
  return {
    ...toApiFilters(filtersFromQuery(query)), discipline, group_by,
    sort: query.get("sort") || (discipline === "bowling" ? "wickets" : "runs"),
    order: query.get("order") === "asc" ? "asc" : "desc",
    limit: Number(query.get("limit") || 100),
    min_innings: Number(query.get("min_innings") || 0), min_balls: Number(query.get("min_balls") || 0),
    player_id: query.get("player_id") || undefined,
  };
}

export default function StatsguruPage({ route }: { route: Route }) {
  const meta = useMeta();
  const { defaultEra, savedQueries } = usePrefs();
  const seeded = route.query.size ? route.query : new URLSearchParams(stringParams(eraRange(defaultEra)));
  const params = queryState(seeded);
  const { discipline, group_by, sort, order } = params;
  const filters = filtersFromQuery(seeded);
  const selection = { ...stringParams(params), ...(route.query.has("player_name") ? { player_name: route.query.get("player_name")! } : {}) };
  const hash = href("statsguru", [], selection);
  useEffect(() => {
    if (window.location.hash.split("?")[0] === "#/statsguru" && !route.query.size) replaceRoute("statsguru", [], selection);
  }, [hash, route.query.size]);
  const update = (patch: Record<string, string | number | undefined>) => replaceRoute("statsguru", [], { ...selection, ...patch });
  const replace = (preset: StatsguruParams) => replaceRoute("statsguru", [], stringParams(queryState(new URLSearchParams(stringParams(preset)))));
  const presets = useAsync(s => api.statsguruPresets(s), "statsguru-presets");
  const immediate = useRef(false);
  const requestKey = JSON.stringify(params);
  const results = useAsync(async signal => {
    if (!immediate.current) await new Promise(resolve => setTimeout(resolve, 280));
    immediate.current = false;
    signal.throwIfAborted();
    return api.statsguruQuery(params, signal);
  }, requestKey);
  const [share, setShare] = useState("");
  useEffect(() => setShare(""), [hash]);
  const sorts = group_by === "match_innings"
    ? [...((discipline === "batting" || discipline === "bowling") ? detailMetrics[discipline] : metrics[discipline]).split(" "), "date", "season", "team", "opposition"]
    : [...metrics[discipline].split(" "), "key", "label"];
  const seasons = (meta?.seasons ?? []).map(String).sort();
  return <div className="space-y-5">
    <PageHeader eyebrow="Player Explorer" title="Statsguru Query Engine" subtitle="Slice 295,732 IPL deliveries any way you want" />
    <section aria-label="Preset queries">
      <h2 className="mb-2 font-editorial text-xl">Preset queries</h2>
      <div className="flex gap-2 overflow-x-auto pb-2">
        {savedQueries.filter(q => q.route === "#/statsguru").map(q => <a className="cc-action shrink-0" key={q.id} href={savedHref(q)}>{q.name}</a>)}
        {presets.data?.map(p => <button key={p.id} title={p.description} className="cc-action shrink-0" onClick={() => replace(p.params)}>{p.title}</button>)}
        {presets.loading && <span className="text-sm text-muted">Loading presets…</span>}
        {!!presets.error && <button className="cc-action" onClick={presets.reload}>Retry presets</button>}
      </div>
    </section>
    <Card>
      <div className="flex flex-wrap items-end gap-3 border-b border-hair pb-4">
        <Field label="Discipline"><Segmented value={discipline} options={disciplines} onChange={d => update({ discipline: d, group_by: groups[d][0], sort: d === "bowling" ? "wickets" : "runs" })} /></Field>
        <Field label="View results by"><Select value={group_by} options={options(groups[discipline])} onChange={g => update({ group_by: g, sort: discipline === "bowling" ? "wickets" : "runs" })} /></Field>
        <Field label="Sort by"><Select value={sort} options={options(sorts.includes(sort) ? sorts : [...sorts, sort])} onChange={sort => update({ sort })} /></Field>
        <Field label="Order"><Segmented value={order} options={[{ value: "desc", label: "Desc" }, { value: "asc", label: "Asc" }]} onChange={order => update({ order })} /></Field>
      </div>
      <div className="mt-4 grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-6">
        <Field label="Player" className="col-span-2"><SearchCombobox placeholder="Search players…" include={["players"]} selectedLabel={selection.player_name || params.player_id}
          onSelect={hit => { if (hit.kind === "player") update({ player_id: hit.player.player_id, player_name: hit.player.full_name }); }}
          onClear={() => update({ player_id: "", player_name: "" })} /></Field>
        <AdvancedFields value={filters} meta={meta} set={(k, v) => update({ [k]: v })} />
        <Field label="Ground"><Select value={filters.ground} placeholder="All grounds" options={meta?.grounds ?? []} onChange={ground => update({ ground })} /></Field>
        <Field label="Innings"><Select value={filters.innings} placeholder="Both" options={["1", "2"]} onChange={innings => update({ innings })} /></Field>
        <Field label="Phase"><Select value={filters.phase} placeholder="All phases" options={meta?.phases ?? ["Powerplay", "Middle", "Death"]} onChange={phase => update({ phase })} /></Field>
        <Field label="Bowling type"><Select value={filters.bowling} placeholder="All bowling" options={bowlingOptions(meta)} onChange={v => update({ bowling_type: v.startsWith("type:") ? v.slice(5) : "", bowling_category: v.startsWith("cat:") ? v.slice(4) : "" })} /></Field>
        {(["season_from", "season_to"] as const).map(k => <Field key={k} label={label(k)}><Select value={filters[k]} options={seasons.filter(y => k === "season_from" ? !filters.season_to || y <= filters.season_to : !filters.season_from || y >= filters.season_from)} placeholder={k === "season_from" ? "First" : "Latest"} onChange={v => update({ [k]: v })} /></Field>)}
        {(["min_balls", "min_innings"] as const).map(k => <Field key={k} label={label(k)}><input className={inputCls + " num"} type="number" min="0" value={params[k] || ""} placeholder="0" onChange={e => update({ [k]: Math.max(0, Math.trunc(Number(e.target.value))) })} /></Field>)}
        <Field label="Limit"><Select value={String(params.limit)} options={["50", "100", "250"]} onChange={limit => update({ limit })} /></Field>
      </div>
      <div className="mt-4"><EraChips value={filters} onChange={update} /></div>
      <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-hair pt-4">
        <button className="cc-action primary" onClick={() => { immediate.current = true; results.reload(); }}><Play size={13} />Run Query</button>
        <button className="cc-action" onClick={() => replace(queryState(new URLSearchParams(stringParams(eraRange(defaultEra)))))}><RotateCcw size={13} />Reset</button>
        <SaveQuery route="#/statsguru" params={selection} label="Save Preset" />
        <button className="cc-action" onClick={async () => {
          const link = new URL(hash, window.location.href).toString();
          try { await navigator.clipboard.writeText(link); setShare("Copied"); } catch { setShare(link); }
        }}><Link2 size={14} />Copy Shareable Link</button>
        <a className="cc-action" href={statsguruExportUrl(params)} download><Download size={14} />Export CSV</a>
        {share && (share === "Copied" ? <span role="status" className="text-xs text-turf">Copied</span> : <input aria-label="Shareable link" className={inputCls} readOnly value={share} onFocus={e => e.target.select()} />)}
      </div>
    </Card>
    <AsyncBlock state={results} skeleton={<SkeletonCard />}>{d => <Results data={d} />}</AsyncBlock>
  </div>;
}

function Results({ data }: { data: StatsguruResult }) {
  const { favoriteTeam } = usePrefs();
  const { discipline, group_by, rows, summary, chart_hint } = data;
  const identifier = rows[0]?.label != null ? "label" : "player_name";
  const keys = Object.keys(rows[0] ?? {}).filter(k => ![identifier, "key", "match_id"].includes(k) && !k.endsWith("_id"));
  const columns: Column<StatsRow>[] = [identifier, ...keys].map(k => ({
    key: k, label: k === identifier ? (k === "player_name" ? "Player" : label(group_by)) : label(k),
    align: typeof rows[0]?.[k] === "number" ? "right" : "left",
    render: r => k === identifier ? <strong>{display(r[k])}</strong> : k === "season" ? String(r[k] ?? "—") : display(r[k]),
    sortValue: r => typeof r[k] === "boolean" ? Number(r[k]) : r[k] as string | number | null,
  }));
  const open = (r: StatsRow) => {
    if (group_by === "match_innings") navigate("matches", [String(r.match_id)]);
    else if (group_by === "player") navigate("players", [String(r.player_id)], { ...toApiFilters(filtersFromQuery(new URLSearchParams(stringParams(data.filters)))), role: discipline });
  };
  const summaryKeys = ["matches", "innings", "runs", "wickets", "balls", "overs", "average", "avg_total", "strike_rate", "economy", "run_rate", "boundary_pct", "dot_pct"].filter(k => k in summary);
  return <div className="space-y-5">
    <Card><SectionTitle title="All matching deliveries" /><div className="grid grid-cols-3 gap-4 md:grid-cols-6 xl:grid-cols-9">{summaryKeys.map(k => <Stat key={k} label={label(k)} value={display(summary[k])} />)}</div></Card>
    {chart_hint.type !== "none" && rows.length >= 2 && <QueryChart key={discipline + group_by + chart_hint.y_key} data={data} />}
    <Card><SectionTitle title="Query results" subtitle={`Showing ${rows.length.toLocaleString()} of ${data.total_rows.toLocaleString()} matching rows`} />
      {rows.length ? <DataTable key={discipline + group_by + data.sort + data.order} columnPickerId={`statsguru-${discipline}-${group_by}`} rows={rows} columns={columns}
        maxHeight="65vh" rowKey={(r, i) => String(r.key ?? [r.match_id, r.innings, r.player_id, i].join("-"))}
        highlightRow={r => !!favoriteTeam && (r.team === favoriteTeam || r.opposition === favoriteTeam || data.filters.team === favoriteTeam || (["team", "opposition"].includes(group_by) && r.label === favoriteTeam))}
        onRowClick={["player", "match_innings"].includes(group_by) ? open : undefined} /> : <EmptyState title="No rows meet this query" hint="Try a wider season range or a lower minimum sample." />}
    </Card>
  </div>;
}

function QueryChart({ data }: { data: StatsguruResult }) {
  const hint = data.chart_hint;
  const [metric, setMetric] = useState(hint.y_key);
  const numeric = metrics[data.discipline].split(" ").filter(k => data.rows.some(r => typeof r[k] === "number"));
  const line = hint.type === "line";
  const rows = line ? [...data.rows].sort((a, b) => Number(a.key) - Number(b.key)) : data.rows.slice(0, 12);
  const Chart = line ? LineChart : BarChart;
  return <Card><SectionTitle title={`${label(metric)} by ${label(data.group_by).toLowerCase()}`}
    subtitle={!line && data.rows.length > 12 ? "First 12 groups in query order" : undefined}
    right={<Field label="Chart metric"><Select value={metric} onChange={setMetric} options={options(numeric.includes(metric) ? numeric : [metric, ...numeric])} /></Field>} />
    <ResponsiveContainer width="100%" height={245}><Chart data={rows} margin={{ left: 0, right: 16, bottom: 12 }}>
      <CartesianGrid vertical={false} stroke={C.grid} /><XAxis dataKey={hint.x_key} {...axisProps} tickFormatter={v => String(v).length > 16 ? String(v).slice(0, 14) + "…" : String(v)} /><YAxis {...axisProps} />
      <Tooltip {...tooltipProps} />
      {line ? <Line dataKey={metric} name={label(metric)} stroke={C.turf} strokeWidth={2.5} dot={{ r: 3 }} isAnimationActive={false} /> :
        <Bar dataKey={metric} name={label(metric)} fill={C.turf} radius={[4, 4, 0, 0]} maxBarSize={45} isAnimationActive={false} />}
    </Chart></ResponsiveContainer>
  </Card>;
}
