import { useState } from "react";
import { ArrowUpRight, Trophy } from "lucide-react";
import { PhaseControls, SeasonControls, windowFromQuery, windowLabel, windowParams, type SeasonPreset, type SeasonWindow } from "../components/ImpactFilters";
import { fmtWpa } from "../components/ImpactCard";
import { MobileMvpCard, MvpBreakdown, MvpExplainer, MvpLegend, MvpRolePill } from "../components/MvpBreakdown";
import { SearchCombobox } from "../components/SearchCombobox";
import { AsyncBlock, Card, DataTable, EmptyState, Field, PageHeader, Pill, SectionTitle, Select, SkeletonCard, type Column } from "../components/ui";
import { api } from "../lib/api";
import { fmtInt, fmtNum, fmtSigned } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { href, replaceRoute, type Route } from "../lib/router";
import { PHASES, type MvpParams, type MvpPlayer, type MvpSort, type Phase } from "../types/api";

const presets: SeasonPreset[] = [
  { label: "All-Time Career", window: null },
  ...[2026, 2025, 2024, 2023, 2016].map(year => ({ label: String(year), window: { from: year, to: year } })),
];
const sorts: { value: MvpSort; label: string }[] = [
  { value: "mvp_points", label: "MVP Points" },
  { value: "mvp_per_match", label: "MVP / Match" },
  { value: "total_raa", label: "Total RAA" },
  { value: "total_wpa", label: "Total WPA" },
  { value: "clutch_wpa", label: "Clutch WPA" },
];

const columns: Column<MvpPlayer>[] = [
  { key: "rank", label: "MVP rank", align: "right", render: p => <span className="num text-muted">#{p.rank}</span> },
  { key: "display_name", label: "Player", render: p => <div className="flex flex-wrap items-center gap-1.5">
    <a className="font-bold text-ink hover:text-turf hover:underline" href={href("players", [p.player_id])}>{p.display_name}</a>
    <MvpRolePill role={p.role_tag} />
  </div> },
  { key: "mvp_points", label: "MVP Points", align: "right", render: p => <strong className="text-turf">{fmtNum(p.mvp_points, 1)}</strong> },
  { key: "matches", label: "Matches", align: "right", render: p => fmtInt(p.matches) },
  { key: "workload", label: "Runs / Wkts", align: "right", render: p => `${fmtInt(p.runs)} / ${fmtInt(p.wickets)}` },
  { key: "total_raa", label: "Total RAA", align: "right", render: p => fmtSigned(p.total_raa, 1) },
  { key: "total_wpa", label: "Total WPA", align: "right", render: p => fmtWpa(p.total_wpa) },
  { key: "clutch_wpa", label: "Clutch WPA", align: "right", render: p => fmtWpa(p.clutch_wpa) },
  { key: "breakdown", label: "Bat / Bowl / Clutch", render: p => <MvpBreakdown points={p} /> },
  { key: "mvp_per_match", label: "MVP / Match", align: "right", render: p => fmtNum(p.mvp_per_match, 2) },
];

export default function MvpRaceView({ route }: { route: Route }) {
  const { query } = route;
  const single = query.get("season");
  const window = windowFromQuery(single ? new URLSearchParams({ season_from: single, season_to: single }) : query);
  const phase = PHASES.find(value => value.toLowerCase() === query.get("phase")?.toLowerCase());
  const sort = sorts.find(({ value }) => value === query.get("sort"))?.value ?? "mvp_points";
  const [minimum, setMinimum] = useState("");
  const [player, setPlayer] = useState<{ id: string; name: string } | null>(null);
  const defaultMinimum = window && window.from === window.to ? 5 : 15;
  const seasonParams = (scope: SeasonWindow) => scope && scope.from === scope.to ? { season: scope.from } : windowParams(scope);
  const params = { ...seasonParams(window), phase, sort, min_matches: minimum ? Number(minimum) : undefined };
  const updateFilters = (scope: SeasonWindow, filters: Pick<MvpParams, "phase" | "sort">) =>
    replaceRoute("impact", [], { view: "mvp", ...seasonParams(scope), ...filters });
  const key = `mvp-race:${JSON.stringify(params)}`;
  const race = useAsync(async signal => ({ key, response: await api.mvpLeaderboard(params, signal) }), key, true, 120_000);
  const pinKey = `${key}:${player?.id ?? ""}`;
  const pinned = useAsync(async signal => ({
    key: pinKey,
    row: (await api.mvpLeaderboard({ ...params, limit: 1, player_id: player!.id }, signal)).selected_player,
  }), pinKey, !!player, 120_000);

  return <div className="space-y-4">
    <PageHeader eyebrow="Lab · Boards" title="MVP Race" subtitle="Batting, bowling and clutch impact from runs above average (RAA) and win probability added (WPA)." compact />
    <Card className="space-y-3">
      <SeasonControls window={window} onChange={scope => updateFilters(scope, { phase, sort })} presets={presets} />
      <div className="flex flex-wrap items-end gap-3 border-t border-hair pt-3">
        <PhaseControls phase={phase} onChange={phase => updateFilters(window, { phase, sort })} />
        <Field label="Sort"><Select value={sort} options={sorts} onChange={value => updateFilters(window, { phase, sort: value as MvpSort })} /></Field>
        <Field label="Min matches">
          <Select value={minimum} onChange={setMinimum}
            options={[{ value: "", label: `Auto · ${defaultMinimum}+` }, ...[1, 3, 5, 10, 15, 25, 50, 100].map(n => ({ value: String(n), label: `${n}+` }))]} />
        </Field>
      </div>
    </Card>
    <AsyncBlock state={{ ...race, data: race.data?.key === key ? race.data.response : null }} skeleton={<SkeletonCard height="h-80" />}>
      {result => <div className="space-y-4">
        {result.leader && <Spotlight player={result.leader} window={window} phase={phase} top={result.players.slice(0, 3)}
          matchId={result.spotlight_match_id} finishRuns={result.spotlight_finish_runs} />}
        <Card>
          <SectionTitle title={`${windowLabel(window)} leaderboard`}
            subtitle={`${phase ?? "All phases"} · ${result.min_matches}+ matches · Rank by total MVP points`}
            right={<MvpLegend />} />
          <p className="mb-3 text-xs text-muted">Total RAA accumulates per-ball performance above par. MVP / Match shows average impact per game.</p>
          <Field label="Find any player" className="mb-3 max-w-sm">
            <SearchCombobox include={["players"]} placeholder="Search IPL players" selectedLabel={player?.name}
              onSelect={hit => { if (hit.kind === "player") setPlayer({ id: hit.player.player_id, name: hit.player.display_name || hit.player.full_name || hit.player.name }); }}
              onClear={() => setPlayer(null)} />
          </Field>
          {player && <div className="mb-3 rounded-lg bg-turf-soft/50 p-2" aria-live="polite">
            {pinned.error ? <p className="text-sm text-muted">Player rank is unavailable. <button type="button" className="underline" onClick={pinned.reload}>Retry</button></p>
              : pinned.data?.key !== pinKey ? <p className="text-sm text-muted">Finding {player.name}…</p>
              : pinned.data.row ? <RaceRows rows={[pinned.data.row]} />
              : <p className="text-sm text-muted">{player.name} does not qualify for this season, phase and minimum matches.</p>}
          </div>}
          {result.players.length > 0
            ? <RaceRows rows={result.players} />
            : <EmptyState title="No players qualify" hint="Try a lower minimum or a wider timeframe." />}
        </Card>
        <MvpExplainer formula={result.formula} />
      </div>}
    </AsyncBlock>
  </div>;
}

function RaceRows({ rows }: { rows: MvpPlayer[] }) {
  return <>
    <ul className="space-y-2 sm:hidden">{rows.map(p => <MobileMvpCard key={p.player_id} player={p} role={p.role_tag}>
      <span className="num">{fmtInt(p.runs)} / {fmtInt(p.wickets)} runs / wkts</span>
      <span className="num">{fmtNum(p.mvp_per_match, 2)} MVP / Match</span>
    </MobileMvpCard>)}</ul>
    <div className="hidden sm:block"><DataTable columns={columns} rows={rows} rowKey={p => p.player_id} primaryColumn="display_name" /></div>
  </>;
}

function Spotlight({ player, window, phase, matchId, finishRuns, top }: {
  player: MvpPlayer; window: SeasonWindow; phase?: Phase; matchId: string | null; finishRuns: number | null; top: MvpPlayer[];
}) {
  const badge = player.is_season_mvp ? (phase ? `#1 ${phase} Season MVP` : "#1 Season MVP")
    : phase ? `#1 ${phase} MVP` : "#1 MVP";
  return <Card className="border-t-4 border-t-amber bg-linear-to-r from-amber-soft/45 to-white">
    <div className="flex flex-wrap items-center justify-between gap-4">
      <div>
        <div className="flex flex-wrap items-center gap-2">
          <Pill tone="amber"><Trophy size={12} className="mr-1 inline" />{badge}</Pill>
          <span className="eyebrow">{windowLabel(window)}</span>
        </div>
        <a className="mt-2 block font-editorial text-3xl font-semibold text-ink hover:underline"
          href={href("players", [player.player_id])}>{player.display_name} <ArrowUpRight size={17} className="inline" /></a>
        <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-muted">
          <MvpRolePill role={player.role_tag} />
          <span>{player.matches} matches · {fmtInt(player.runs)} runs · {fmtInt(player.wickets)} wickets</span>
          {top.length >= 2 && <a className="cc-action" href={href("compare", [], {
            ids: top.map(row => row.player_id).join(","), role: "overall", ...windowParams(window), phase,
          })}>Compare Top {top.length} →</a>}
        </div>
      </div>
      <div className="w-full sm:w-64">
        <div className="mb-2 flex items-baseline gap-2">
          <strong className="num text-3xl font-bold text-turf">{fmtNum(player.mvp_points, 1)}</strong>
          <span className="text-xs font-bold text-muted">MVP Points</span>
        </div>
        <MvpBreakdown points={player} showValues />
      </div>
    </div>
    {matchId && <p className="mt-3 border-t border-hair pt-2 text-xs text-ink-soft">
      {finishRuns !== null ? `Scored ${finishRuns} to win off the final ball. ` : ""}
      His {player.runs} runs off {player.bat_balls} balls added {fmtNum(player.bat_wpa * 100, 1)} percentage points of batting win probability in{" "}
      <a className="font-semibold underline" href={href("matches", [matchId])}>one match</a>.
    </p>}
  </Card>;
}
