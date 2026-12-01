import { stringParams } from "../lib/prefs";
import { Users } from "lucide-react";
import { filtersFromQuery, SplitFilterBar, toApiFilters, useMeta, type SplitFilterState } from "../components/Filters";
import { initials } from "../components/SearchCombobox";
import { AsyncBlock, Card, DataTable, EmptyState, Field, PageHeader, Segmented, Select, SkeletonRows, inputCls, type Column } from "../components/ui";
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
  const controls = { role, sort, min_balls: minBalls };
  const selection = stringParams({ ...controls, ...toApiFilters(filters) });
  const setFilters = (f: SplitFilterState) => replaceRoute("players", [], { ...controls, ...toApiFilters(f) });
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
    sortValue: (r) => r.full_name ?? r.name,
    render: (r) => (
      <span className="flex items-center gap-2.5">
        <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-slate-100 text-[10px] font-bold text-ink-soft">{initials(r.full_name || r.name || "?")}</span>
        <span className="min-w-0">
          <span className="block font-semibold text-ink">{r.full_name || r.name}</span>
          {(r.batting_hand || r.bowling_type) && (
            <span className="block text-[11px] text-muted">{role === "batting" ? r.batting_hand : r.bowling_type}</span>
          )}
        </span>
      </span>
    ),
  };

  const rank: Column<PlayerListRow> = { key: "rank", label: "#", sortValue: (r) => r.rank, render: (r) => r.rank, className: "w-8 text-muted" };

  const battingCols: Column<PlayerListRow>[] = [
    playerCol,
    { key: "innings", label: "Inns", align: "right", sortValue: (r) => r.innings, render: (r) => fmtInt(r.innings) },
    { key: "runs", label: "Runs", align: "right", sortValue: (r) => r.runs, render: (r) => <span className="font-semibold text-ink">{fmtInt(r.runs)}</span> },
    { key: "balls", label: "Balls", align: "right", sortValue: (r) => r.balls, render: (r) => fmtInt(r.balls) },
    { key: "outs", label: "Outs", align: "right", sortValue: (r) => r.dismissals, render: (r) => fmtInt(r.dismissals) },
    { key: "avg", label: "Avg", align: "right", sortValue: (r) => r.average, render: (r) => fmtNum(r.average) },
    { key: "sr", label: "SR", align: "right", sortValue: (r) => r.strike_rate, render: (r) => <span className="font-semibold text-turf">{fmtNum(r.strike_rate)}</span> },
    { key: "fours", label: "4s", align: "right", sortValue: (r) => r.fours, render: (r) => fmtInt(r.fours) },
    { key: "sixes", label: "6s", align: "right", sortValue: (r) => r.sixes, render: (r) => fmtInt(r.sixes) },
    { key: "bnd", label: "Bdry %", align: "right", sortValue: (r) => r.boundary_pct, render: (r) => fmtPct(r.boundary_pct) },
    { key: "dot", label: "Dot %", align: "right", sortValue: (r) => r.dot_pct, render: (r) => fmtPct(r.dot_pct) },
  ];

  const bowlingCols: Column<PlayerListRow>[] = [
    playerCol,
    { key: "innings", label: "Inns", align: "right", sortValue: (r) => r.innings, render: (r) => fmtInt(r.innings) },
    { key: "overs", label: "Overs", align: "right", sortValue: (r) => r.balls, render: (r) => fmtNum(r.overs, 1) },
    { key: "wkts", label: "Wkts", align: "right", sortValue: (r) => r.wickets, render: (r) => <span className="font-semibold text-ink">{fmtInt(r.wickets)}</span> },
    { key: "runs", label: "Runs", align: "right", sortValue: (r) => r.runs_conceded, render: (r) => fmtInt(r.runs_conceded) },
    { key: "econ", label: "Econ", align: "right", sortValue: (r) => r.economy, render: (r) => <span className="font-semibold text-turf">{fmtNum(r.economy, 2)}</span> },
    { key: "avg", label: "Avg", align: "right", sortValue: (r) => r.average, render: (r) => fmtNum(r.average) },
    { key: "bsr", label: "SR", align: "right", sortValue: (r) => r.strike_rate, render: (r) => fmtNum(r.strike_rate) },
    { key: "dot", label: "Dot %", align: "right", sortValue: (r) => r.dot_pct, render: (r) => fmtPct(r.dot_pct) },
    { key: "bnd", label: "Bdry %", align: "right", sortValue: (r) => r.boundary_pct, render: (r) => fmtPct(r.boundary_pct) },
  ];

  const cols = role === "batting" ? battingCols : bowlingCols;

  return (
    <div>
      <PageHeader
        eyebrow="Player Explorer"
        title="Every IPL player, split every way"
        subtitle="Filter the whole league by ground, bowling type, innings, phase and season. Click a player for their full split profile."
      />

      <Card className="mb-5">
        <div className="mb-4 flex flex-wrap items-end gap-3">
          <Field label="Role">
            <Segmented
              value={role}
              onChange={switchRole}
              options={[
                { value: "batting", label: "Batting" },
                { value: "bowling", label: "Bowling" },
              ]}
            />
          </Field>
          <Field label="Sort" className="w-48">
            <Select value={sort} onChange={(v) => setSort(v as LeaderboardSort)} options={SORTS[role]} />
          </Field>
          <Field label={role === "batting" ? "Min balls faced" : "Min balls bowled"} className="w-36">
            <input className={inputCls + " num"} inputMode="numeric" value={minBalls} onChange={(e) => setMinBalls(e.target.value.replace(/\D/g, "").slice(0, 5))} />
          </Field>
        </div>
        <SplitFilterBar value={filters} onChange={setFilters} meta={meta} save={{ route: "#/players", params: selection }} />
      </Card>

      <AsyncBlock
        state={list}
        skeleton={
          <Card>
            <SkeletonRows rows={12} />
          </Card>
        }
        isEmpty={(d) => d.players.length === 0}
        empty={<EmptyState icon={<Users size={22} />} title="No players meet these filters" hint="Try lowering the minimum balls or widening the season range. Narrow splits often have small samples." />}
      >
        {(d) => (
          <div>
            <div className="mb-2 flex items-center justify-between text-xs text-muted">
              <span>
                Showing <span className="num font-semibold text-ink">{d.players.length}</span> {role === "batting" ? "batters" : "bowlers"}
                {d.total > d.players.length ? <> of <span className="num">{fmtInt(d.total)}</span></> : null}
              </span>
              <span>Click column headers to re-sort · click a row to open the profile</span>
            </div>
            <DataTable
              columnPickerId={`players-${role}`} primaryColumn="name"
              key={role}
              rows={d.players}
              columns={[rank, ...cols]}
              rowKey={(r) => r.player_id}
              onRowClick={open}
              maxHeight="70vh"
            />
          </div>
        )}
      </AsyncBlock>
    </div>
  );
}
