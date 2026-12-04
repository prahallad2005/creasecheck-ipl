import { useId, useState } from "react";
import { ERAS, eraRange, stringParams } from "../lib/prefs";
import { ListFilter, RotateCcw, Users } from "lucide-react";
import { AdvancedFields, EMPTY_SPLIT, EraChips, RESULTS, STAGES, bowlingOptions, filtersFromQuery, toApiFilters, useMeta, type SplitFilterState } from "../components/Filters";
import { initials, SearchCombobox } from "../components/SearchCombobox";
import { SaveQuery } from "../components/SaveQuery";
import { AsyncBlock, Card, DataTable, EmptyState, Field, FilterChips, PageHeader, Pill, Segmented, Select, SkeletonRows, franchiseColor, inputCls, type Column } from "../components/ui";
import { api } from "../lib/api";
import { fmtInt, fmtNum, fmtPct } from "../lib/format";
import { useAsync, useDebounced } from "../lib/hooks";
import { navigate, replaceRoute, type Route } from "../lib/router";
import type { BattingSort, BowlingSort, LeaderboardSort, PlayerListRow, Role } from "../types/api";
import PlayerDetailView from "./PlayerDetailView";

/** Mirrors BAT_SORTS / BOWL_SORTS in api/queries.py. */
const SORTS: { batting: { value: BattingSort; label: string }[]; bowling: { value: BowlingSort; label: string }[] } = {
  batting: [
    { value: "runs", label: "Most runs" },
    { value: "strike_rate", label: "Highest strike rate" },
    { value: "average", label: "Highest average" },
    { value: "boundary_pct", label: "Highest boundary %" },
    { value: "dot_pct", label: "Fewest dots" },
    { value: "sixes", label: "Most sixes" },
    { value: "balls", label: "Most balls faced" },
  ],
  bowling: [
    { value: "wickets", label: "Most wickets" },
    { value: "economy", label: "Best economy" },
    { value: "strike_rate", label: "Best strike rate (balls/wkt)" },
    { value: "average", label: "Best average" },
    { value: "dot_pct", label: "Most dots" },
    { value: "boundary_pct", label: "Fewest boundaries" },
    { value: "balls", label: "Most balls bowled" },
  ],
};

export default function PlayersPage({ route }: { route: Route }) {
  const playerId = route.rest[0];
  if (playerId) return <PlayerDetailView key={playerId} playerId={playerId} route={route} />;
  return <Leaderboard route={route} />;
}

function Leaderboard({ route }: { route: Route }) {
  const meta = useMeta();
  const role: Role = route.query.get("role") === "bowling" ? "bowling" : "batting";
  const sort = SORTS[role].find(s => s.value === route.query.get("sort"))?.value ?? SORTS[role][0].value;
  const minBalls = route.query.get("min_balls") ?? "100";
  const filters = filtersFromQuery(route.query);
  const [splitOpen, setSplitOpen] = useState(false);
  const splitsId = useId();
  const seasons = (meta?.seasons ?? []).map(String).sort();
  const bowling = bowlingOptions(meta);
  const standardEra = ERAS.some(era => {
    const range = eraRange(era.value);
    return filters.season_from === range.season_from && filters.season_to === range.season_to;
  });
  const controls = { role, sort, min_balls: minBalls };
  const selection = stringParams({ ...controls, ...toApiFilters(filters) });
  const setFilters = (f: SplitFilterState) => replaceRoute("players", [], { ...controls, ...toApiFilters(f) });
  const setSplit = <K extends keyof SplitFilterState>(key: K, value: SplitFilterState[K]) =>
    setFilters({ ...filters, [key]: value });
  const splitValues: { label: string; value: string; clear: Partial<SplitFilterState> }[] = [
    { label: "Ground", value: filters.ground, clear: { ground: "" } },
    { label: "Bowling type", value: bowling.find(o => o.value === filters.bowling)?.label.replace(/^· /, "") ?? filters.bowling.slice(filters.bowling.indexOf(":") + 1), clear: { bowling: "" } },
    { label: "Innings", value: filters.innings, clear: { innings: "" } },
    { label: "For team", value: filters.team, clear: { team: "" } },
    { label: "Opposition", value: filters.opposition, clear: { opposition: "" } },
    { label: "Match stage", value: STAGES.find(o => o.value === filters.stage)?.label ?? filters.stage, clear: { stage: "" } },
    { label: "Result", value: RESULTS.find(o => o.value === filters.result)?.label ?? filters.result, clear: { result: "" } },
    { label: "Batter hand", value: filters.batter_hand, clear: { batter_hand: "" } },
    { label: "Overs", value: filters.over_from || filters.over_to ? `${filters.over_from || 1}–${filters.over_to || 20}` : "", clear: { over_from: "", over_to: "" } },
    { label: "Seasons", value: standardEra ? "" : `${filters.season_from || "First"}–${filters.season_to || "Latest"}`, clear: eraRange("all_time") },
  ];
  const activeSplits = splitValues.filter(f => f.value);
  const setSort = (sort: LeaderboardSort) => replaceRoute("players", [], { ...selection, sort });
  const setMinBalls = (min: string) => replaceRoute("players", [], { ...selection, min_balls: Math.min(10000, Number(min) || 0) });
  const debMin = useDebounced(minBalls, 350);

  const params = { role, sort, min_balls: Number(debMin) || 0, limit: 100, ...toApiFilters(filters) };
  const list = useAsync((s) => api.players(params, s), JSON.stringify(params));

  const switchRole = (r: Role) => {
    replaceRoute("players", [], { ...selection, role: r, sort: SORTS[r][0].value });
  };

  const open = (row: PlayerListRow) => navigate("players", [row.player_id], selection);

  const playerCol: Column<PlayerListRow> = {
    key: "name",
    label: "Player",
    sortValue: (r) => r.display_name || r.full_name || r.name,
    render: (r) => {
      const style = role === "batting" ? r.batting_hand : r.bowling_type;
      return (
        <span className="flex items-center gap-2.5">
          <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-slate-100 text-[10px] font-bold text-ink-soft">{initials(r.display_name || r.full_name || r.name || "?")}</span>
          <span className="flex min-w-0 flex-col gap-x-2 xl:flex-row xl:items-baseline">
            <span className="font-semibold text-ink">{r.display_name || r.full_name || r.name}</span>
            {style && style !== "Unknown" && <span className="w-fit"><Pill>{style}</Pill></span>}
          </span>
        </span>
      );
    },
  };

  const rank: Column<PlayerListRow> = { key: "rank", label: "#", sortValue: (r) => r.rank, render: (r) => r.rank, className: "w-8 text-muted" };

  const battingCols: Column<PlayerListRow>[] = [
    playerCol,
    { key: "innings", label: "Inns", align: "right", sortValue: (r) => r.innings, render: (r) => fmtInt(r.innings) },
    { key: "runs", label: "Runs", align: "right", sortValue: (r) => r.runs, render: (r) => <span className="font-semibold text-ink">{fmtInt(r.runs)}</span> },
    { key: "balls", label: "Balls", align: "right", sortValue: (r) => r.balls, render: (r) => fmtInt(r.balls) },
    { key: "outs", label: "Outs", align: "right", sortValue: (r) => r.dismissals, render: (r) => fmtInt(r.dismissals) },
    { key: "avg", label: "Avg", align: "right", heat: "high", sortValue: (r) => r.average, render: (r) => fmtNum(r.average) },
    { key: "sr", label: "SR", align: "right", heat: "high", sortValue: (r) => r.strike_rate, render: (r) => fmtNum(r.strike_rate) },
    { key: "fours", label: "4s", align: "right", sortValue: (r) => r.fours, render: (r) => fmtInt(r.fours) },
    { key: "sixes", label: "6s", align: "right", sortValue: (r) => r.sixes, render: (r) => fmtInt(r.sixes) },
    { key: "bnd", label: "Bdry %", align: "right", heat: "high", sortValue: (r) => r.boundary_pct, render: (r) => fmtPct(r.boundary_pct) },
    { key: "dot", label: "Dot %", align: "right", heat: "low", sortValue: (r) => r.dot_pct, render: (r) => fmtPct(r.dot_pct) },
  ];

  const bowlingCols: Column<PlayerListRow>[] = [
    playerCol,
    { key: "innings", label: "Inns", align: "right", sortValue: (r) => r.innings, render: (r) => fmtInt(r.innings) },
    { key: "overs", label: "Overs", align: "right", sortValue: (r) => r.balls, render: (r) => fmtNum(r.overs, 1) },
    { key: "wkts", label: "Wkts", align: "right", sortValue: (r) => r.wickets, render: (r) => <span className="font-semibold text-ink">{fmtInt(r.wickets)}</span> },
    { key: "runs", label: "Runs", align: "right", sortValue: (r) => r.runs_conceded, render: (r) => fmtInt(r.runs_conceded) },
    { key: "econ", label: "Econ", align: "right", heat: "low", sortValue: (r) => r.economy, render: (r) => fmtNum(r.economy, 2) },
    { key: "avg", label: "Avg", align: "right", heat: "low", sortValue: (r) => r.average, render: (r) => fmtNum(r.average) },
    { key: "bsr", label: "SR", align: "right", heat: "low", sortValue: (r) => r.strike_rate, render: (r) => fmtNum(r.strike_rate) },
    { key: "dot", label: "Dot %", align: "right", heat: "high", sortValue: (r) => r.dot_pct, render: (r) => fmtPct(r.dot_pct) },
    { key: "bnd", label: "Bdry %", align: "right", heat: "low", sortValue: (r) => r.boundary_pct, render: (r) => fmtPct(r.boundary_pct) },
  ];

  const cols = role === "batting" ? battingCols : bowlingCols;

  return (
    <div>
      <PageHeader
        eyebrow="Player Explorer"
        title="Every IPL player, split every way"
        subtitle="Rank the league by batting or bowling splits. Select a player to open their profile."
        compact
      />

      <Card pad={false} className="mb-3 p-2.5 sm:p-3">
        <div className="flex flex-wrap items-end gap-x-3 gap-y-2">
          <div className="flex flex-col gap-1">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-muted">Role</span>
            <div className="flex min-h-9 items-center">
              <Segmented ariaLabel="Player statistics discipline" size="sm" value={role} onChange={switchRole} options={[
                { value: "batting", label: "Batting" },
                { value: "bowling", label: "Bowling" },
              ]} />
            </div>
          </div>
          <Field label="Search player by name" className="w-full sm:w-72 sm:min-w-[260px]">
            <SearchCombobox include={["players"]} placeholder="Search player by name…" onSelect={hit => {
              if (hit.kind === "player") navigate("players", [hit.player.player_id], selection);
            }} />
          </Field>
          <Field label="Sort" className="min-w-0 w-44 max-w-full">
            <Select value={sort} onChange={(v) => setSort(v as LeaderboardSort)} options={SORTS[role]} />
          </Field>
          <Field label="Min balls" className="w-24">
            <input className={inputCls + " num"} inputMode="numeric" value={minBalls} onChange={(e) => setMinBalls(e.target.value.replace(/\D/g, "").slice(0, 5))} />
          </Field>
          <Field label="Phase" className="w-32">
            <Select value={filters.phase} onChange={phase => setSplit("phase", phase)} placeholder="All phases" options={meta?.phases ?? ["Powerplay", "Middle", "Death"]} />
          </Field>
          <div className="flex flex-col gap-1">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-muted">Era</span>
            <div className="flex min-h-9 items-center"><EraChips value={filters} onChange={range => setFilters({ ...filters, ...range })} /></div>
          </div>
          <button className="cc-action h-9" aria-controls={splitsId} aria-expanded={splitOpen} onClick={() => setSplitOpen(!splitOpen)}>
            <ListFilter size={14} /> More splits
            {activeSplits.length > 0 && <span className="num rounded-full bg-turf-soft px-1.5 text-turf">{activeSplits.length}</span>}
          </button>
        </div>
        {!splitOpen && activeSplits.length > 0 && <div className="mt-2 border-t border-hair pt-2">
          <FilterChips filters={activeSplits.map(f => ({ ...f, onClear: () => setFilters({ ...filters, ...f.clear }) }))} />
        </div>}
        <div id={splitsId} hidden={!splitOpen} className="mt-3 border-t border-hair pt-3">
          <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-6">
            <Field label="Ground"><Select value={filters.ground} onChange={v => setSplit("ground", v)} placeholder="All grounds" options={meta?.grounds ?? []} /></Field>
            <Field label="Bowling type"><Select value={filters.bowling} onChange={v => setSplit("bowling", v)} placeholder="All bowling" options={bowling} /></Field>
            <Field label="Innings"><Select value={filters.innings} onChange={v => setSplit("innings", v as SplitFilterState["innings"])} placeholder="Both" options={["1", "2"]} /></Field>
            {(["season_from", "season_to"] as const).map(k => <Field key={k} label={k === "season_from" ? "From season" : "To season"}>
              {seasons.length
                ? <Select value={filters[k]} onChange={v => setSplit(k, v)} placeholder={k === "season_from" ? "First" : "Latest"} options={seasons.filter(y => k === "season_from" ? !filters.season_to || y <= filters.season_to : !filters.season_from || y >= filters.season_from)} />
                : <input className={inputCls} inputMode="numeric" value={filters[k]} placeholder={k === "season_from" ? "2008" : "2026"} onChange={e => setSplit(k, e.target.value.replace(/\D/g, "").slice(0, 4))} />}
            </Field>)}
            <AdvancedFields value={filters} meta={meta} set={setSplit} />
          </div>
          <div className="mt-2.5 flex flex-wrap items-center gap-2">
            <button className="cc-action" disabled={!Object.values(filters).some(Boolean)} onClick={() => setFilters(EMPTY_SPLIT)}><RotateCcw size={13} /> Reset splits</button>
            <SaveQuery route="#/players" params={selection} label="Save filter" />
          </div>
        </div>
      </Card>

      <AsyncBlock
        state={{ ...list, data: list.data?.role === role ? list.data : null }}
        skeleton={
          <Card>
            <SkeletonRows rows={12} />
          </Card>
        }
        isEmpty={(d) => d.players.length === 0}
        empty={<EmptyState icon={<Users size={22} />} title="No players meet these filters" hint="Try lowering the minimum balls or widening the season range. Narrow splits often have small samples." />}
      >
        {(d) => (
          <DataTable
            columnPickerId={`players-${role}`} primaryColumn="name"
            cohortLabel={`Displayed IPL ${role === "batting" ? "batters" : "bowlers"} in the selected splits with ${fmtInt(d.min_balls)}+ balls`}
            toolbar={<div className="flex flex-wrap items-center gap-2 text-xs text-muted"><span>
              Showing <span className="num font-semibold text-ink">{d.players.length}</span> {role === "batting" ? "batters" : "bowlers"}
              {d.total > d.players.length && <> of <span className="num">{fmtInt(d.total)}</span></>}
            </span>{typeof d.filters.team === "string" && <Pill>
              <span className="mr-1.5 h-2 w-2 rounded-full" style={{ background: franchiseColor(d.filters.team) }} aria-hidden="true" />
              {d.filters.team}
            </Pill>}</div>}
            key={role}
            rows={d.players}
            columns={[rank, ...cols]}
            rowKey={(r) => r.player_id}
            onRowClick={open}
            maxHeight="70vh"
          />
        )}
      </AsyncBlock>
    </div>
  );
}
