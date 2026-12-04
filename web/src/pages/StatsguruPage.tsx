import { useEffect, useId, useRef, useState } from "react";
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Columns3, Download, Link2, ListFilter, RotateCcw, Sparkles } from "lucide-react";
import { AdvancedFields, RESULTS, STAGES, bowlingOptions, filtersFromQuery, toApiFilters, useMeta } from "../components/Filters";
import { ReadStrip } from "../components/ReadStrip";
import { SaveQuery } from "../components/SaveQuery";
import { SearchCombobox } from "../components/SearchCombobox";
import { AsyncBlock, C, Card, DataTable, EmptyState, ErrorBanner, Field, FilterChips, PageHeader, SectionTitle, Segmented, Select, SkeletonCard, Stat, axisProps, cx, inputCls, tooltipProps, type Column } from "../components/ui";
import { api, statsguruExportUrl } from "../lib/api";
import { useAsync, useClickOutside, useRunner } from "../lib/hooks";
import { isNum } from "../lib/format";
import { eraRange, savedHref, stringParams, usePrefs } from "../lib/prefs";
import { href, navigate, replaceRoute, type Route } from "../lib/router";
import type { Discipline, JevStatsguruResponse, StatsguruParams, StatsguruResult, StatsRow } from "../types/api";

const examples = ["Death bowlers with 200+ balls since 2023", "Fastest scoring grounds since 2023", "Batting averages by season for Virat Kohli"];

const disciplines: { value: Discipline; label: string }[] = [
  { value: "batting", label: "Batting" }, { value: "bowling", label: "Bowling" },
  { value: "partnerships", label: "Partnerships" }, { value: "team", label: "Team Totals" },
];
const eras = [
  { label: "All-Time", value: "all", range: eraRange("all_time") },
  { label: "Impact Sub 2023–26", value: "impact", range: eraRange("impact_sub") },
  { label: "Pre-Impact 2008–22", value: "pre-impact", range: eraRange("pre_impact_sub") },
  { label: "2025–26", value: "recent", range: { season_from: "2025", season_to: "2026" } },
];
const isEra = (filters: ReturnType<typeof filtersFromQuery>, range: typeof eras[number]["range"]) =>
  filters.season_from === range.season_from && filters.season_to === range.season_to;
const defaultSort = (discipline: Discipline) => discipline === "bowling" ? "wickets" : "runs";
const queryChip = "inline-flex shrink-0 items-center rounded-full border border-hair bg-white px-2.5 py-1 text-[11px] font-semibold text-ink-soft hover:border-turf hover:text-turf aria-pressed:border-turf/35 aria-pressed:bg-turf-soft aria-pressed:text-turf";
const queryAction = "inline-flex h-9 shrink-0 items-center justify-center gap-1 rounded-md border border-hair bg-white px-2 text-xs font-semibold text-ink-soft hover:border-turf hover:text-turf";
const playerGroups = ["player", "season", "ground", "opposition", "team", "phase", "over", "bowling_type", "stage", "innings", "match_innings"];
const groups: Record<Discipline, string[]> = {
  batting: playerGroups, bowling: playerGroups,
  partnerships: ["pair", "season", "ground", "opposition", "team", "phase", "match_innings"],
  team: ["team", "season", "ground", "opposition", "phase", "over", "stage", "innings", "match_innings"],
};
const metrics = {
  batting: "matches innings runs balls dismissals not_outs average strike_rate fours sixes fifties hundreds high_score boundaries boundary_pct dot_pct",
  bowling: "matches innings balls overs maidens runs_conceded wickets economy average strike_rate three_w four_w best_figures dot_pct boundaries boundary_pct",
  partnerships: "innings runs balls run_rate fours sixes fifty_plus hundred_plus highest dot_pct boundary_pct",
  team: "matches innings wins win_pct runs balls wickets avg_total run_rate fours sixes boundary_pct dot_pct highest_total lowest_total",
};
const detailMetrics = {
  batting: "runs balls not_out strike_rate fours sixes dot_pct",
  bowling: "overs balls maidens runs_conceded wickets economy dots fours_conceded sixes_conceded",
};
const defaultPlayerColumns = {
  batting: ["matches", "innings", "runs", "balls", "average", "strike_rate", "sixes", "boundary_pct", "dot_pct"],
  bowling: ["matches", "overs", "wickets", "average", "economy", "strike_rate", "dot_pct", "boundary_pct"],
};
const labels: Record<string, string> = { match_innings: "Individual innings / spells", pair: "Batting pair", over: "Over (1–20)", stage: "Match stage", player_name: "Player", innings_num: "Innings number", venue_canonical: "Ground", sub_label: "Style", key: "Group order", label: "Group name", three_w: "3+ wickets", four_w: "4+ wickets" };
function label(k: string) { return labels[k] ?? (k[0].toUpperCase() + k.slice(1)).replaceAll("_pct", " %").replaceAll("_", " "); }
function options(keys: string[]) { return keys.map(value => ({ value, label: label(value) })); }
function display(value: StatsRow[string]) {
  if (value == null) return "—";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  return typeof value === "number" ? value.toLocaleString("en-IN", { maximumFractionDigits: 2, signDisplay: "negative" }) : value;
}

function queryState(query: URLSearchParams): StatsguruParams & Required<Pick<StatsguruParams, "discipline" | "group_by" | "sort" | "order" | "limit">> {
  const discipline = disciplines.find(d => d.value === query.get("discipline"))?.value ?? "batting";
  const group_by = groups[discipline].find(g => g === query.get("group_by")) ?? groups[discipline][0];
  return {
    ...toApiFilters(filtersFromQuery(query)), discipline, group_by,
    sort: query.get("sort") || defaultSort(discipline),
    order: query.get("order") === "asc" ? "asc" : "desc",
    limit: Number(query.get("limit") || 100),
    min_innings: Number(query.get("min_innings") || 0), min_balls: Number(query.get("min_balls") || 0),
    player_id: query.get("player_id") || undefined,
    vs_bowler_id: query.get("vs_bowler_id") || undefined, vs_batter_id: query.get("vs_batter_id") || undefined,
    left_arm_spin: query.get("left_arm_spin") === "1" ? 1 : undefined, decided_only: query.get("decided_only") === "1" ? 1 : undefined,
    min_matches: Number(query.get("min_matches")) || undefined,
  };
}

export default function StatsguruPage({ route }: { route: Route }) {
  const meta = useMeta();
  const { defaultEra, savedQueries } = usePrefs();
  const seeded = route.query.size ? route.query : new URLSearchParams(stringParams(eraRange(defaultEra)));
  const params = queryState(seeded);
  const { discipline, group_by, sort, order } = params;
  const filters = filtersFromQuery(seeded);
  const selection: Record<string, string> = { ...stringParams(params),
    ...(route.query.has("player_name") ? { player_name: route.query.get("player_name")! } : {}),
    ...(route.query.has("vs_name") ? { vs_name: route.query.get("vs_name")! } : {}) };
  const playerId = params.player_id ?? "";
  const playerDetail = useAsync(s => api.player(playerId, {}, s), `statsguru-player:${playerId}`, !!playerId && !selection.player_name);
  const resolvedPlayer = playerDetail.data?.player.player_id === playerId ? playerDetail.data.player : undefined;
  const playerName = selection.player_name || resolvedPlayer?.display_name || resolvedPlayer?.full_name
    || resolvedPlayer?.name || (playerId ? (playerDetail.error ? "Unknown player" : "Loading…") : "");
  const hash = href("statsguru", [], selection);
  useEffect(() => {
    if (window.location.hash.split("?")[0] === "#/statsguru" && !route.query.size) replaceRoute("statsguru", [], selection);
  }, [hash, route.query.size]);
  const update = (patch: Record<string, string | number | undefined>) => replaceRoute("statsguru", [], { ...selection, ...patch });
  const replace = (preset: StatsguruParams) => replaceRoute("statsguru", [], stringParams(queryState(new URLSearchParams(stringParams(preset)))));
  const presets = useAsync(s => api.statsguruPresets(s), "statsguru-presets");
  const requestKey = JSON.stringify(params);
  const results = useAsync(async signal => {
    await new Promise(resolve => setTimeout(resolve, 220));
    signal.throwIfAborted();
    return api.statsguruQuery(params, signal);
  }, requestKey);
  const [share, setShare] = useState("");
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [jevText, setJevText] = useState("");
  const [submittedText, setSubmittedText] = useState("");
  const translationSequence = useRef(0);
  const translation = useRunner<JevStatsguruResponse>();
  const translated = jevText.trim() === submittedText && !translation.loading && !translation.error ? translation.data : null;
  const advancedId = useId();
  useEffect(() => setShare(""), [hash]);
  const sorts = group_by === "match_innings"
    ? [...((discipline === "batting" || discipline === "bowling") ? detailMetrics[discipline] : metrics[discipline]).split(" "), "date", "season", "team", "opposition"]
    : [...metrics[discipline].split(" "), "key", "label"];
  const seasons = (meta?.seasons ?? []).map(String).sort();
  const bowling = bowlingOptions(meta);
  const selectedEra = eras.find(era => isEra(filters, era.range))?.value;
  const singleSeason = filters.season_from && filters.season_from === filters.season_to ? filters.season_from : "";
  const eraOptions = [...eras.map(({ label, value }) => ({ label, value })), ...[...seasons].reverse().map(year => ({ label: `IPL ${year}`, value: year }))];
  if (!selectedEra && !singleSeason) eraOptions.push({ label: "Custom range", value: "custom" });
  if (singleSeason && !seasons.includes(singleSeason)) eraOptions.push({ label: `IPL ${singleSeason}`, value: singleSeason });
  const advanced: { label: string; value: string; patch: Record<string, string | number> }[] = [
    { label: "Sort", value: sort === defaultSort(discipline) ? "" : label(sort), patch: { sort: defaultSort(discipline) } },
    { label: "Order", value: order === "asc" ? "Ascending" : "", patch: { order: "desc" } },
    { label: "For team", value: filters.team, patch: { team: "" } },
    { label: "Opposition", value: filters.opposition, patch: { opposition: "" } },
    { label: "Ground", value: filters.ground, patch: { ground: "" } },
    { label: "Phase", value: filters.phase, patch: { phase: "" } },
    { label: "Bowling type", value: bowling.find(o => o.value === filters.bowling)?.label.replace(/^· /, "") ?? filters.bowling.slice(filters.bowling.indexOf(":") + 1), patch: { bowling_type: "", bowling_category: "" } },
    { label: "Innings", value: filters.innings, patch: { innings: "" } },
    { label: "Match stage", value: STAGES.find(o => o.value === filters.stage)?.label ?? filters.stage, patch: { stage: "" } },
    { label: "Result", value: RESULTS.find(o => o.value === filters.result)?.label ?? filters.result, patch: { result: "" } },
    { label: "Batter hand", value: filters.batter_hand, patch: { batter_hand: "" } },
    { label: "Overs", value: filters.over_from || filters.over_to ? `${filters.over_from || 1}–${filters.over_to || 20}` : "", patch: { over_from: "", over_to: "" } },
    { label: "Seasons", value: !selectedEra && !singleSeason ? `${filters.season_from || "First"}–${filters.season_to || "Latest"}` : "", patch: eraRange("all_time") },
    { label: "Player", value: playerName, patch: { player_id: "", player_name: "" } },
    { label: "Min innings", value: params.min_innings ? String(params.min_innings) : "", patch: { min_innings: 0 } },
    { label: "Versus player", value: selection.vs_name || params.vs_bowler_id || params.vs_batter_id || "", patch: { vs_name: "", vs_bowler_id: "", vs_batter_id: "" } },
    { label: "Bowling group", value: params.left_arm_spin ? "Left-arm spin" : "", patch: { left_arm_spin: "" } },
    { label: "Match result", value: params.decided_only ? "Decided matches" : "", patch: { decided_only: "" } },
    { label: "Min matches", value: params.min_matches ? String(params.min_matches) : "", patch: { min_matches: 0 } },
    { label: "Limit", value: params.limit !== 100 ? String(params.limit) : "", patch: { limit: 100 } },
  ];
  const active = advanced.filter(f => f.value);
  const expanded = advancedOpen;

  const reset = () => {
    setAdvancedOpen(false);
    setSubmittedText("");
    translationSequence.current++;
    replace(queryState(new URLSearchParams(stringParams(eraRange(defaultEra)))));
  };
  const copyShare = async () => {
    const link = new URL(hash, window.location.href).toString();
    try { await navigator.clipboard.writeText(link); setShare("Copied"); } catch { setShare(link); }
  };

  function translate(raw: string) {
    const text = raw.trim();
    if (!text) return;
    setJevText(text);
    setSubmittedText(text);
    const sequence = ++translationSequence.current;
    translation.run(async signal => {
      const response = await api.jevStatsguru(text, params, signal);
      if (!signal.aborted && sequence === translationSequence.current) replace(response.params);
      return response;
    });
  }

  function applyChip(key: string, value: string) {
    const nextDiscipline = key === "discipline" ? disciplines.find(item => item.value === value)?.value : discipline;
    if (!nextDiscipline) return;
    if (key === "discipline") {
      const group = groups[nextDiscipline].includes(group_by) ? group_by : groups[nextDiscipline][0];
      update({ discipline: nextDiscipline, group_by: group, sort: defaultSort(nextDiscipline) });
    } else if (key === "group_by") {
      update({ group_by: value === "player" && discipline === "partnerships" ? "pair" : value, sort: defaultSort(discipline) });
    } else if (key === "sort" && !sorts.includes(value)) {
      const group = groups[discipline][0];
      if (metrics[discipline].split(" ").includes(value)) update({ group_by: group, sort: value });
    } else {
      update({ [key]: value });
    }
  }

  return <div className="space-y-3">
    <PageHeader eyebrow="Player Explorer" title="Statsguru Query Engine" subtitle="Build a custom query from IPL ball-by-ball data." compact />
    <Card pad={false} className="space-y-2.5 p-3 sm:p-4">
      <form className="flex flex-col gap-2 sm:flex-row" onSubmit={event => { event.preventDefault(); translate(jevText); }}>
        <input aria-label="Ask Statsguru in plain English" className={cx(inputCls, "min-w-0 flex-1")} maxLength={500}
          placeholder="Ask in plain English, e.g. ‘Indian death bowlers with min 200 balls since 2023’"
          value={jevText} onChange={event => { setJevText(event.target.value); setSubmittedText(""); }} />
        <button type="submit" className="cc-action primary shrink-0 justify-center" disabled={translation.loading || !jevText.trim()}>
          <Sparkles size={14} />{translation.loading ? "Translating…" : "Translate"}
        </button>
      </form>
      <div className="flex flex-wrap gap-1.5">
        {examples.map(example => <button type="button" className={queryChip} key={example} onClick={() => translate(example)}>{example}</button>)}
      </div>
      {translation.error != null && jevText.trim() === submittedText && <ErrorBanner error={translation.error} onRetry={() => translate(jevText)} compact />}
      {translated && <ReadStrip decision={translated.decision} onChipSelect={applyChip}
        chips={translated.chips.map(chip => {
          const value = selection[chip.key] ?? "";
          const changed = value !== String(chip.value ?? "");
          const choices: Record<string, string[]> = {
            discipline: disciplines.map(item => item.value), group_by: groups[discipline], sort: sorts, order: ["asc", "desc"],
            phase: meta?.phases ?? ["Powerplay", "Middle", "Death"], innings: ["1", "2"],
            team: meta?.teams ?? [], opposition: meta?.teams ?? [], ground: meta?.grounds ?? [],
            bowling_type: meta?.bowling_types ?? [], bowling_category: meta?.bowling_categories ?? [],
            stage: STAGES.map(option => option.value), result: RESULTS.map(option => option.value), batter_hand: meta?.batter_hands ?? [],
            over_from: Array.from({ length: Number(filters.over_to) || 20 }, (_, index) => String(index + 1)),
            over_to: Array.from({ length: 21 - (Number(filters.over_from) || 1) }, (_, index) => String(index + (Number(filters.over_from) || 1))),
            min_balls: ["0", "100", "150", "200", "250", "500"], min_innings: ["0", "5", "10", "20"], limit: ["50", "100", "250"],
            season_from: seasons.filter(year => !filters.season_to || year <= filters.season_to), season_to: seasons.filter(year => !filters.season_from || year >= filters.season_from),
          };
          const candidates = translated.decision.source === "rules" && choices[chip.key]
            ? choices[chip.key].map(option => ({ value: option, label: label(option), prob: 0 })) : chip.alternatives;
          const alternatives = candidates.filter(option => {
            if (option.value === value) return false;
            if (chip.key === "group_by") return groups[discipline].includes(option.value) || (discipline === "partnerships" && option.value === "player");
            if (chip.key === "sort") return sorts.includes(option.value) || metrics[discipline].split(" ").includes(option.value);
            return true;
          });
          return changed ? { ...chip, value: value || null, confidence: null, uncertain: false, alternatives: [
            ...alternatives,
            ...(translated.decision.source === "jev" && typeof chip.value === "string" && chip.confidence != null ? [{ value: chip.value, label: label(chip.value), prob: chip.confidence }] : []),
          ] } : { ...chip, alternatives };
        })}
        summary={<>
          {translated.unresolved.length > 0 && <p>Review these filters below · {translated.unresolved.map(label).join(", ")}</p>}
          {/\b(indian|domestic|overseas|foreign)\b/i.test(submittedText) && <p>Statsguru does not filter players by nationality.</p>}
        </>} />}
    </Card>
    <section aria-label="Preset queries" className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
      <h2 className="text-[11px] font-semibold uppercase tracking-wider text-muted">Preset queries</h2>
      <div className="flex min-w-0 grow basis-full flex-wrap items-center gap-1.5 p-0.5 sm:basis-0">
        {savedQueries.filter(q => q.route === "#/statsguru").map(q => <a className={cx(queryChip, "max-w-full break-words")} key={q.id} href={savedHref(q)}>{q.name}</a>)}
        {presets.data?.map(p => <button key={p.id} title={p.description} className={cx(queryChip, "max-w-full text-left")} onClick={() => replace(p.params)}>{p.title}</button>)}
        {presets.loading && <span className="text-xs text-muted">Loading presets…</span>}
        {!!presets.error && <button className={queryChip} onClick={presets.reload}>Retry presets</button>}
      </div>
    </section>
    <Card pad={false} className="p-2.5 sm:p-3">
      <div className="flex flex-wrap items-end gap-x-2.5 gap-y-2">
        <div className="flex flex-col gap-1">
          <span className="text-[11px] font-semibold uppercase tracking-wider text-muted">Discipline</span>
          <div className="flex min-h-9 items-center">
            <Segmented ariaLabel="Discipline" size="sm" value={discipline} options={disciplines} onChange={d => update({ discipline: d, group_by: groups[d][0], sort: defaultSort(d) })} />
          </div>
        </div>
        <Field label="Group by" className="w-32"><Select value={group_by} options={options(groups[discipline])} onChange={g => update({ group_by: g, sort: defaultSort(discipline) })} /></Field>
        <Field label="Era / Season" className="w-44">
          <Select value={selectedEra || singleSeason || "custom"} options={eraOptions} onChange={value => {
            const era = eras.find(item => item.value === value);
            if (era) update(era.range);
            else if (value !== "custom") update({ season_from: value, season_to: value });
          }} />
        </Field>
        <Field label="Min balls" className="w-24"><input className={cx(inputCls, "num")} type="number" min="0" value={params.min_balls || ""} placeholder="0" onChange={event => update({ min_balls: Math.max(0, Math.trunc(Number(event.target.value))) })} /></Field>
        <div className="flex flex-wrap items-center gap-1.5 xl:ml-auto">
          <button className={queryAction} aria-controls={advancedId} aria-expanded={expanded} title="More filters" onClick={() => setAdvancedOpen(!expanded)}>
            <ListFilter size={14} />More filters{active.length > 0 && ` (${active.length} active)`}
          </button>
          <button className={queryAction} title="Reset query" aria-label="Reset query" onClick={reset}><RotateCcw size={14} />Reset</button>
          <a className={queryAction} title="Export CSV" aria-label="Export CSV" href={statsguruExportUrl(params)} download><Download size={14} />Export CSV</a>
          <SaveQuery route="#/statsguru" params={selection} label="Save view" />
          <button className={queryAction} title="Copy shareable link" aria-label="Copy shareable link" onClick={copyShare}><Link2 size={15} /></button>
        </div>
      </div>
      {share && (share === "Copied" ? <p role="status" className="mt-2 text-xs text-turf">Link copied</p> : <input aria-label="Shareable link" className={cx(inputCls, "mt-2")} readOnly value={share} onFocus={e => e.target.select()} />)}
      {!expanded && active.length > 0 && <div className="mt-2 border-t border-hair pt-2">
        <FilterChips filters={active.map(f => ({ ...f, onClear: () => update(f.patch) }))} />
      </div>}
      <div id={advancedId} hidden={!expanded} className="mt-3 border-t border-hair pt-3">
        <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-6">
          <Field label="Player"><SearchCombobox placeholder="Search players…" include={["players"]} selectedLabel={playerName}
            onSelect={hit => { if (hit.kind === "player") update({ player_id: hit.player.player_id, player_name: hit.player.display_name || hit.player.full_name || hit.player.name }); }}
            onClear={() => update({ player_id: "", player_name: "" })} /></Field>
          <Field label="Sort by"><Select value={sort} options={options(sorts.includes(sort) ? sorts : [...sorts, sort])} onChange={sort => update({ sort })} /></Field>
          <Field label="Order"><Select value={order} options={[{ value: "desc", label: "Descending" }, { value: "asc", label: "Ascending" }]} onChange={order => update({ order })} /></Field>
          <Field label="Ground"><Select value={filters.ground} placeholder="All grounds" options={meta?.grounds ?? []} onChange={ground => update({ ground })} /></Field>
          <Field label="Phase"><Select value={filters.phase} placeholder="All phases" options={meta?.phases ?? ["Powerplay", "Middle", "Death"]} onChange={phase => update({ phase })} /></Field>
          <Field label="Bowling type"><Select value={filters.bowling} placeholder="All bowling" options={bowling} onChange={v => update({ bowling_type: v.startsWith("type:") ? v.slice(5) : "", bowling_category: v.startsWith("cat:") ? v.slice(4) : "" })} /></Field>
          <Field label="Innings"><Select value={filters.innings} placeholder="Both" options={["1", "2"]} onChange={innings => update({ innings })} /></Field>
          <AdvancedFields value={filters} meta={meta} set={(k, v) => update({ [k]: v })} />
          {(["season_from", "season_to"] as const).map(k => <Field key={k} label={label(k)}><Select value={filters[k]} options={seasons.filter(y => k === "season_from" ? !filters.season_to || y <= filters.season_to : !filters.season_from || y >= filters.season_from)} placeholder={k === "season_from" ? "First" : "Latest"} onChange={v => update({ [k]: v })} /></Field>)}
          <Field label="Min innings"><input className={cx(inputCls, "num")} type="number" min="0" value={params.min_innings || ""} placeholder="0" onChange={event => update({ min_innings: Math.max(0, Math.trunc(Number(event.target.value))) })} /></Field>
          <Field label="Limit"><Select value={String(params.limit)} options={[...new Set(["50", "100", "250", String(params.limit)])]} onChange={limit => update({ limit })} /></Field>
        </div>
      </div>
    </Card>
    <AsyncBlock state={results} skeleton={<SkeletonCard />}>{d => <Results data={d} />}</AsyncBlock>
  </div>;
}

function Results({ data }: { data: StatsguruResult }) {
  const { favoriteTeam, hiddenColumns } = usePrefs();
  const { discipline, group_by, rows, summary, chart_hint } = data;
  const identifier = rows[0]?.label != null ? "label" : "player_name";
  const keys = Object.keys(rows[0] ?? {}).filter(k => ![identifier, "display_name", "key", "match_id"].includes(k) && !k.endsWith("_id"));
  const rates = ["strike_rate", "average", "economy", "boundary_pct", "win_pct"];
  const cohort = [`IPL ${discipline}`, data.filters.min_balls ? `min ${data.filters.min_balls} balls` : null, data.filters.min_innings ? `min ${data.filters.min_innings} innings` : null, "displayed rows"].filter(Boolean).join(" · ");
  const columns: Column<StatsRow>[] = [identifier, ...keys].map(k => ({
    heat: rates.includes(k) ? k === "economy" || (discipline === "bowling" && k !== "win_pct") ? "low" : "high" : undefined,
    key: k, label: k === identifier ? (k === "player_name" ? "Player" : label(group_by)) : label(k),
    align: rows.some(r => isNum(r[k])) ? "right" : "left",
    render: r => k === identifier ? <strong>{display(r.display_name || r[k])}</strong> : k === "season" ? String(r[k] ?? "—") : display(r[k]),
    sortValue: r => k === identifier && r.display_name ? r.display_name : typeof r[k] === "boolean" ? Number(r[k]) : r[k] as string | number | null,
  }));
  const pickerId = `statsguru-${discipline}-${group_by}`;
  const defaultHidden = group_by === "player" && (discipline === "batting" || discipline === "bowling")
    ? keys.filter(key => !defaultPlayerColumns[discipline].includes(key))
    : null;
  const hidden = hiddenColumns[pickerId] ?? defaultHidden ?? [];
  const visible = defaultHidden ? columns.filter(column => column.key === identifier || !hidden.includes(column.key)) : columns;
  const open = (r: StatsRow) => {
    if (group_by === "match_innings") navigate("matches", [String(r.match_id)]);
    else if (group_by === "player") navigate("players", [String(r.player_id)], { ...toApiFilters(filtersFromQuery(new URLSearchParams(stringParams(data.filters)))), role: discipline });
  };
  const summaryKeys = ["matches", "innings", "runs", "wickets", "balls", "overs", "average", "avg_total", "strike_rate", "economy", "run_rate", "boundary_pct", "dot_pct"].filter(k => k in summary);
  return <div className="space-y-3">
    <Card pad={false} className="p-3">
      <h2 className="mb-2 text-xs font-semibold text-ink-soft">All matching deliveries</h2>
      <div className="grid grid-cols-3 gap-3 md:grid-cols-6 xl:grid-cols-9">{summaryKeys.map(k => <Stat key={k} label={label(k)} value={display(summary[k])} />)}</div>
    </Card>
    <Card pad={false} className="p-3">
      {rows.length ? <DataTable key={discipline + group_by + data.sort + data.order} columnPickerId={defaultHidden ? undefined : pickerId} rows={rows} columns={visible}
        cohortLabel={cohort}
        toolbar={<>
          <div className="flex flex-wrap items-baseline gap-x-2"><h2 className="text-sm font-bold text-ink">Query results</h2><span className="text-xs text-muted">{rows.length.toLocaleString()} of {data.total_rows.toLocaleString()} rows</span></div>
          {defaultHidden && <PlayerColumnPicker id={pickerId} columns={columns} hidden={hidden} defaultHidden={defaultHidden} />}
        </>}
        maxHeight="65vh" rowKey={(r, i) => String(r.key ?? [r.match_id, r.innings, r.player_id, i].join("-"))}
        highlightRow={r => !!favoriteTeam && (r.team === favoriteTeam || r.opposition === favoriteTeam || data.filters.team === favoriteTeam || (["team", "opposition"].includes(group_by) && r.label === favoriteTeam))}
        onRowClick={["player", "match_innings"].includes(group_by) ? open : undefined} /> : <EmptyState title="No rows meet this query" hint="Try a wider season range or a lower minimum sample." />}
    </Card>
    {chart_hint.type !== "none" && rows.length >= 2 && <QueryChart key={discipline + group_by + chart_hint.y_key} data={data} />}
  </div>;
}

function PlayerColumnPicker({ id, columns, hidden, defaultHidden }: {
  id: string; columns: Column<StatsRow>[]; hidden: string[]; defaultHidden: string[];
}) {
  const { setPrefs } = usePrefs();
  const [open, setOpen] = useState(false);
  const picker = useRef<HTMLDivElement>(null);
  const menuId = useId();
  useClickOutside(picker, () => setOpen(false));

  function updateColumns(key?: string) {
    setPrefs(prefs => {
      const current = prefs.hiddenColumns[id] ?? defaultHidden;
      const next = key === undefined ? defaultHidden : current.includes(key) ? current.filter(column => column !== key) : [...current, key];
      return { ...prefs, hiddenColumns: { ...prefs.hiddenColumns, [id]: next } };
    });
  }

  return <div ref={picker} className="relative ml-auto" onKeyDown={event => {
    if (event.key === "Escape" && open) {
      setOpen(false);
      picker.current?.querySelector("button")?.focus();
    }
  }}>
    <button type="button" className="cc-action" aria-controls={menuId} aria-expanded={open} onClick={() => setOpen(!open)}><Columns3 size={14} />Columns</button>
    {open && <div id={menuId} className="absolute right-0 z-10 mt-1 max-h-72 w-48 overflow-y-auto rounded-lg border border-hair bg-white p-2 shadow-lg">
      {columns.map(({ key, label }, index) => <label key={key} className="flex items-center gap-2 rounded px-2 py-1 text-sm hover:bg-chalk">
        <input type="checkbox" className="accent-turf" disabled={index === 0} checked={index === 0 || !hidden.includes(key)} onChange={() => updateColumns(key)} />{label}
      </label>)}
      <button type="button" className="mt-1 w-full border-t border-hair pt-2 text-xs font-semibold text-turf" onClick={() => updateColumns()}>Reset columns</button>
    </div>}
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
      <CartesianGrid vertical={false} stroke={C.grid} /><XAxis dataKey={hint.x_key === "label" || hint.x_key === "player_name" ? (row: StatsRow) => row.display_name || row[hint.x_key] : hint.x_key} {...axisProps} tickFormatter={v => String(v).length > 16 ? String(v).slice(0, 14) + "…" : String(v)} /><YAxis {...axisProps} />
      <Tooltip {...tooltipProps} />
      {line ? <Line dataKey={metric} name={label(metric)} stroke={C.turf} strokeWidth={2.5} dot={{ r: 3 }} isAnimationActive={false} /> :
        <Bar dataKey={metric} name={label(metric)} fill={C.turf} radius={[4, 4, 0, 0]} maxBarSize={45} isAnimationActive={false} />}
    </Chart></ResponsiveContainer>
  </Card>;
}
