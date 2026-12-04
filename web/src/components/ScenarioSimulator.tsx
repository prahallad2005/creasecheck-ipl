import { Activity, LoaderCircle, RotateCcw } from "lucide-react";
import { Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api } from "../lib/api";
import { cricketScore, fmtNum, fmtProb, fmtSigned, formatInningsScore } from "../lib/format";
import { useRunner } from "../lib/hooks";
import type { ScenarioBall, ScenarioInningsResponse, ScenarioOverResponse, ScenarioRequest } from "../types/api";
import { C, ErrorBanner, Pill, SectionTitle, axisProps, cx, tooltipProps } from "./ui";

type Replay = { key: string } & ({ kind: "over"; result: ScenarioOverResponse } | { kind: "innings"; result: ScenarioInningsResponse });

export function ScenarioSimulator({ request, quotas, bowler, lastBowler, appliedSummary, onApply, onReset, recordedResult, onRestoreRecorded, visible = true }: {
  request: ScenarioRequest | null; quotas: Record<string, number>;
  bowler?: { id: string; label: string }; lastBowler?: string | null;
  appliedSummary?: string | null; onApply: (result: ScenarioOverResponse) => void; onReset?: () => void;
  recordedResult?: string; onRestoreRecorded?: () => void; visible?: boolean;
}) {
  const replay = useRunner<Replay>();
  const key = JSON.stringify([request, quotas, bowler?.id, lastBowler]);
  const current = replay.data?.key === key ? replay.data : null;
  const run = (kind: Replay["kind"]) => {
    if (!request) return;
    if (kind === "over" && bowler) {
      replay.run(async signal => ({ key, kind, result: await api.simulateOver({ ...request, bowler_id: bowler.id }, signal) }));
    } else if (kind === "innings") {
      replay.run(async signal => ({ key, kind, result: await api.simulateInnings({ ...request,
        bowler_quotas: Object.entries(quotas).map(([player_id, overs_left]) => ({ player_id, overs_left })),
        next_bowler_id: bowler?.id, last_bowler_id: lastBowler,
      }, signal) }));
    }
  };

  return <section className="min-w-0 rounded-lg border border-hair bg-chalk/45 p-3">
    <SectionTitle icon={<Activity size={16} />} title="Scenario simulator" />
    <div className="flex flex-wrap items-center gap-2">
      <button type="button" className="cc-action primary whitespace-normal" disabled={!request || !bowler || replay.loading} onClick={() => run("over")}>
        {bowler ? `Simulate over with ${bowler.label}` : "Simulate this over"}
      </button>
      <button type="button" className="cc-action" disabled={!request || replay.loading} onClick={() => run("innings")}>Play out from here</button>
      {onReset && <button type="button" className="cc-action" onClick={onReset}><RotateCcw size={14} /> Reset to scenario start</button>}
    </div>
    {appliedSummary && <p role="status" className="mt-2 text-xs font-semibold text-turf-strong">Applied · {appliedSummary}</p>}
    {!request && !appliedSummary && <p className="mt-2 text-xs text-muted">Set an active innings and choose both batters to simulate.</p>}
    {request && !bowler && <p className="mt-2 text-xs text-muted">Pick the next bowler to simulate this over.</p>}
    {replay.loading && <p role="status" className="mt-3 flex items-center gap-2 text-sm text-muted"><LoaderCircle size={14} className="animate-spin" /> Simulating deliveries…</p>}
    {replay.error != null && <div className="mt-3"><ErrorBanner error={replay.error} compact /></div>}
    {visible && current && !replay.loading && <div className="mt-3 space-y-3 border-t border-hair pt-3">
      {current.kind === "over" ? <OverReplay result={current.result} onApply={() => onApply(current.result)} onRoll={() => run("over")} /> : <>
        {recordedResult && <ReplayFinish summary={current.result.sample_result_summary} recordedResult={recordedResult}
          onReplay={bowler ? () => run("over") : undefined} onRestore={onRestoreRecorded} />}
        <InningsReplay result={current.result} onRoll={() => run("innings")} />
      </>}
    </div>}
  </section>;
}

export function ReplayFinish({ summary, recordedResult, onReplay, onRestore }: {
  summary: string; recordedResult: string; onReplay?: () => void; onRestore?: () => void;
}) {
  const outcome = summary.replace(/^Chase lost by /, "You defended it by ").replace(/^Chase won by /, "You chased it down by ");
  return <section className="rounded-xl border border-turf/25 bg-turf-soft p-4" aria-label="Your Result vs Real Match">
    <p className="eyebrow mb-1">Your Result vs Real Match</p>
    <h3 className="font-editorial text-xl font-semibold text-ink">{formatInningsScore(outcome)}</h3>
    <p className="mt-1 text-sm text-ink-soft">Real match · {recordedResult}</p>
    <div className="mt-3 flex flex-wrap gap-2">
      {onReplay && <button type="button" className="cc-action primary" onClick={onReplay}>Replay this over</button>}
      {onRestore && <button type="button" className="cc-action" onClick={onRestore}>Restore recorded state</button>}
    </div>
  </section>;
}

function BallChips({ balls }: { balls: ScenarioBall[] }) {
  return <ol aria-label="Delivery outcomes" className="flex flex-wrap gap-1.5">
    {balls.map((ball, index) => <li key={index} title={`${ball.ball_label} · ${ball.commentary}`} aria-label={`${ball.ball_label} ${ball.commentary}`}
      className={cx("num grid h-8 min-w-8 place-items-center rounded-md border px-1 text-xs font-extrabold",
        ball.is_wicket ? "border-crimson/20 bg-crimson-soft text-crimson" : ["4", "6"].includes(ball.outcome) ? "border-turf/20 bg-turf-soft text-turf-strong" : "border-hair bg-chalk text-ink")}>
      {ball.outcome === "0" && ball.runs > 0 ? `${ball.runs} ex` : ball.outcome}
    </li>)}
  </ol>;
}

function Stats({ values }: { values: [string, string][] }) {
  return <dl className="grid grid-cols-2 gap-2 sm:grid-cols-4">
    {values.map(([label, value]) => <div key={label} className="min-w-0 rounded-lg border border-hair bg-paper p-2.5">
      <dt className="text-[11px] font-semibold text-muted">{label}</dt>
      <dd className="num mt-0.5 text-lg font-extrabold text-ink">{value}</dd>
    </div>)}
  </dl>;
}

function OverReplay({ result, onApply, onRoll }: { result: ScenarioOverResponse; onApply: () => void; onRoll: () => void }) {
  const { balls, distribution: d, end_state: end } = result;
  const start = result.batting_win_prob_before;
  const delta = 100 * ((balls.at(-1)?.batting_win_prob_after ?? start) - start);
  const series = [{ ball_label: "Start", batting_win_prob_after: start }, ...balls];
  return <>
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h3 className="text-sm font-bold">{formatInningsScore(end.result_summary)}</h3><Pill>{result.n_sims.toLocaleString()} simulations</Pill>
    </div>
    <BallChips balls={balls} />
    <div className="rounded-lg border border-hair p-2.5">
      <div className="flex flex-wrap items-center justify-between gap-1 px-1">
        <p className="text-xs font-semibold text-muted">Batting win probability by delivery</p>
        <Pill tone={delta > 0 ? "turf" : delta < 0 ? "crimson" : "slate"}>{fmtSigned(delta, 1, " pp")} for the over</Pill>
      </div>
      <div className="mt-1 h-28 min-w-0">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={series} margin={{ top: 8, bottom: 8, right: 12 }}>
            <XAxis dataKey="ball_label" hide />
            <YAxis {...axisProps} width={42} domain={[0, 1]} ticks={[0, 0.5, 1]} tickFormatter={value => fmtProb(value, 0)} />
            <Tooltip {...tooltipProps} formatter={value => [fmtProb(Number(value), 1), "Batting win probability"]} />
            <Line type="linear" dataKey="batting_win_prob_after" stroke={C.turf} strokeWidth={2} dot={{ r: 3 }} isAnimationActive={false} />
          </LineChart>
        </ResponsiveContainer>
      </div>
    </div>
    <Stats values={[["Median runs", fmtNum(d.median_runs, 0)], ["Wicket chance", fmtProb(d.wicket_prob, 1)],
      ["Boundary rate", fmtProb(d.boundary_pct, 1)], ["Mean post-over win", fmtProb(d.mean_batting_wp_after, 1)]]} />
    <details className="rounded-lg border border-hair px-3 py-2 text-sm">
      <summary className="cursor-pointer font-semibold">Deliveries and forecast range</summary>
      <p className="mt-2 text-xs text-muted">10th–90th percentile · {fmtNum(d.p10_runs, 0)}–{fmtNum(d.p90_runs, 0)} runs · {fmtProb(d.p10_batting_wp_after, 1)}–{fmtProb(d.p90_batting_wp_after, 1)} batting win probability</p>
      <DeliveryLog balls={balls} />
    </details>
    <div className="flex flex-wrap gap-2">
      <button type="button" className="cc-action" onClick={onRoll}><RotateCcw size={14} /> Re-roll over</button>
      <button type="button" className="cc-action primary" onClick={onApply}>{end.innings_complete ? "Apply final score" : "Apply & advance to next over"}</button>
    </div>
  </>;
}

function DeliveryLog({ balls }: { balls: ScenarioBall[] }) {
  return <ol className="mt-2 divide-y divide-hair text-xs">
    {balls.map((ball, index) => <li key={index} className="grid grid-cols-[2rem_minmax(0,1fr)_auto] gap-2 py-1.5">
      <span className="num text-muted">{ball.ball_label}</span><span>{ball.commentary}</span>
      <strong className="num">{cricketScore(ball.score_after, ball.wickets_after)}</strong>
    </li>)}
  </ol>;
}

function InningsReplay({ result: d, onRoll }: { result: ScenarioInningsResponse; onRoll: () => void }) {
  return <>
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h3 className="text-sm font-bold">Sample · {formatInningsScore(d.sample_result_summary)}</h3><Pill>{d.n_sims.toLocaleString()} simulations</Pill>
    </div>
    <Stats values={[
      [d.chase_win_prob === null ? "Mean score" : "Chase win probability", d.chase_win_prob === null ? fmtNum(d.mean_score, 1) : fmtProb(d.chase_win_prob, 1)],
      ["Median score", fmtNum(d.median_score, 0)], ["10th–90th percentile", `${fmtNum(d.p10_score, 0)}–${fmtNum(d.p90_score, 0)}`],
      ["All-out chance", fmtProb(d.all_out_prob, 1)],
    ]} />
    {d.quota_note && <p className="rounded-lg bg-amber-soft px-3 py-2 text-xs">{d.quota_note}</p>}
    <div className="divide-y divide-hair rounded-lg border border-hair">
      {d.sample_overs.map(over => <details key={over.over_num} className="px-3 py-2">
        <summary className="cursor-pointer text-sm font-semibold">
          <span className="ml-1">Over {over.over_num} · {over.bowler_name}</span>
          <span className="num ml-2 text-xs text-muted">{over.runs} runs · {over.wickets} W · {over.score_after} total · {fmtProb(over.batting_wp_after, 1)} win</span>
        </summary>
        <div className="pt-2"><BallChips balls={over.balls} /><DeliveryLog balls={over.balls} /></div>
      </details>)}
    </div>
    <button type="button" className="cc-action" onClick={onRoll}><RotateCcw size={14} /> Re-roll simulation</button>
  </>;
}
