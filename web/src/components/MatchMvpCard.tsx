import { useState } from "react";
import { Trophy } from "lucide-react";
import { api } from "../lib/api";
import { fmtNum, fmtSigned } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { href } from "../lib/router";
import type { MatchMvpPlayer, Phase } from "../types/api";
import { fmtWpa } from "./ImpactCard";
import { MobileMvpCard, MvpBreakdown, MvpLegend, MvpRolePill } from "./MvpBreakdown";
import { AsyncBlock, Card, DataTable, EmptyState, Pill, SectionTitle, SkeletonRows, type Column } from "./ui";

const shortPhase: Record<Phase, string> = { Powerplay: "PP", Middle: "Mid", Death: "Death" };
const shownByDefault = 6;

function impactColumns(scored: boolean): Column<MatchMvpPlayer>[] {
  return [
    { key: "rank", label: "Rank", align: "right", render: p => <span className="num text-muted">#{p.rank}</span> },
    { key: "display_name", label: "Player", render: p => <div className="flex flex-wrap items-center gap-1.5">
      <a className="font-bold text-ink hover:text-turf hover:underline" href={href("players", [p.player_id])}>{p.display_name}</a>
      <Pill tone={p.team_won ? "up" : "slate"}>{p.team}</Pill>
      <MvpRolePill role={p.role_in_match} />
    </div> },
    { key: "mvp_points", label: "MVP Points", align: "right", render: p => <strong className="text-turf">{fmtNum(p.mvp_points, 1)}</strong> },
    { key: "score", label: "Match line", render: p => <span className="num whitespace-nowrap">{[p.bat_summary, p.bowl_summary].filter(Boolean).join(" · ")}</span> },
    { key: "total_raa", label: "Total RAA", align: "right", render: p => fmtSigned(p.total_raa, 1) },
    { key: "total_wpa", label: "Match WPA", align: "right", render: p => fmtWpa(scored ? p.total_wpa : null) },
    { key: "clutch_wpa", label: "Clutch WPA", align: "right", render: p => fmtWpa(scored ? p.clutch_wpa : null) },
    { key: "breakdown", label: "Bat / Bowl / Clutch", render: p => <MvpBreakdown points={p} /> },
    { key: "phases", label: "Phase impact", render: p => <div className="flex flex-wrap gap-1">
      {p.phases.map(phase => <span key={phase.phase} className="whitespace-nowrap rounded-md bg-chalk px-1.5 py-0.5 text-[11px]"
        title={`${phase.phase} · RAA ${fmtSigned(phase.raa, 1)}${scored ? ` · WPA ${fmtWpa(phase.wpa)}` : ""}`}>
        {shortPhase[phase.phase]} <strong className="num">{fmtSigned(phase.mvp_points, 1)}</strong>
      </span>)}
    </div> },
  ];
}

export function MatchMvpCard({ matchId, superOver }: { matchId: string; superOver: boolean }) {
  const [showAll, setShowAll] = useState(false);
  const result = useAsync(signal => api.matchImpact(matchId, signal), `match-impact:${matchId}`);
  const visible = (result.data?.players ?? []).slice(0, showAll ? undefined : shownByDefault);
  return <Card>
    <SectionTitle title="Match MVP & Cross-Discipline Impact" right={<MvpLegend />} />
    <AsyncBlock state={result} skeleton={<SkeletonRows rows={6} />}>
      {data => <>
        <div className="mb-4 space-y-2 rounded-lg border border-turf/20 bg-turf-soft/60 p-3">
          <p className="text-sm font-semibold text-ink">{data.headline_insight}</p>
          {data.player_of_match && <Pill tone="amber"><Trophy size={12} /> Official Player of the Match · {data.player_of_match}</Pill>}
          {data.players.length >= 3 && <a className="cc-action" href={href("compare", [], {
            ids: data.players.slice(0, 3).map(player => player.player_id).join(","), role: "overall",
            season_from: data.season, season_to: data.season,
          })}>Compare Top 3 Performers →</a>}
          {!data.wpa_scored && data.players.length > 0 && <p className="text-xs text-muted">WPA is unavailable for this shortened or unfinished match. The rankings use context-adjusted runs above average.</p>}
          {superOver && <p className="text-xs text-muted">Impact covers regulation innings. Super Over figures appear in their own scorecard.</p>}
        </div>
        {data.players.length ? <>
          <ul className="space-y-2 sm:hidden">{visible.map(p => <MobileMvpCard key={p.player_id} player={p} role={p.role_in_match}>
            <span>{p.team}</span>
            {p.bat_summary && <span className="num font-semibold text-ink">{p.bat_summary}</span>}
            {p.bowl_summary && <span className="num font-semibold text-ink">{p.bowl_summary}</span>}
          </MobileMvpCard>)}</ul>
          <div className="hidden sm:block">
            <DataTable columns={impactColumns(data.wpa_scored)} rows={visible} rowKey={p => p.player_id} primaryColumn="display_name" />
          </div>
          {data.players.length > shownByDefault && <button className="cc-action mt-3" type="button" aria-expanded={showAll}
            onClick={() => setShowAll(value => !value)}>{showAll ? "Show top 6" : `Show all players (${data.players.length})`}</button>}
        </> : <EmptyState title="No player impact to rank" />}
      </>}
    </AsyncBlock>
  </Card>;
}
