import { useEffect, useMemo, useRef, useState } from "react";
import { Bar, CartesianGrid, ComposedChart, Legend, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ArrowLeftRight, History, Loader2, Play, TriangleAlert, X } from "lucide-react";
import { useMeta } from "../components/Filters";
import { ImpactSubSkips } from "../components/ImpactSubSkips";
import { C, Card, DataTable, EmptyState, ErrorBanner, Field, Pill, SectionTitle, Segmented, Select, Skeleton, SkeletonRows, axisProps, cx, inputCls, tooltipProps, type Column } from "../components/ui";
import { api } from "../lib/api";
import { fmtInt, fmtNum, fmtPct, fmtProb, fmtSigned, isNum, shortVenue } from "../lib/format";
import { useAsync, useRunner } from "../lib/hooks";
import { navigate } from "../lib/router";
import type { DefaultSquad, ImpactSubHistoryRow, ImpactSubRecommendation, ImpactSubRequest, ImpactSubResponse, InningsNum } from "../types/api";

type Side = "batting" | "bowling" | "auto";

interface Preset {
  id: string;
  title: string;
  blurb: string;
  battingTeam: string;
  bowlingTeam: string;
  /** Whose reserves supply the candidates. */
  subsFrom: "batting" | "bowling";
  side: Side;
  innings: InningsNum;
  over: number;
  runs: number;
  wickets: number;
  target: number | null;
}

const PRESETS: Preset[] = [
  {
    id: "collapse",
    title: "Early Collapse 35/3 after 5 overs",
    blurb: "MI lose three in the powerplay at Wankhede against KKR. Which reserve batter steadies the innings?",
    battingTeam: "Mumbai Indians",
    bowlingTeam: "Kolkata Knight Riders",
    subsFrom: "batting",
    side: "batting",
    innings: 1,
    over: 5,
    runs: 35,
    wickets: 3,
    target: null,
  },
  {
    id: "defend",
    title: "Defending 175 at Over 16",
    blurb: "RCB need 38 off 24 at Chepauk, six wickets left. Which CSK reserve bowler closes it out?",
    battingTeam: "Royal Challengers Bengaluru",
    bowlingTeam: "Chennai Super Kings",
    subsFrom: "bowling",
    side: "bowling",
    innings: 2,
    over: 16,
    runs: 138,
    wickets: 4,
    target: 176,
  },
];

const intOr = (s: string) => (s.trim() === "" ? NaN : Number(s));
const pts = (v: number) => fmtSigned(v * 100, 1, " pp");

/** Picks reserves who can fill the role the side needs, best-known first. */
function reserveCandidates(squad: DefaultSquad, side: "batting" | "bowling", exclude: Set<string>): string[] {
  const role = side === "batting" ? "Bowler" : "Batter";
  return (squad.reserve_players ?? []).filter(player => !exclude.has(player.player_id) &&
    (player.role !== role || player.has_ipl_history === false)).map(player => player.player_id);
}

export default function ImpactSubView() {
  return (
    <div className="space-y-6">
      <Recommender />
      <HistoryAudit />
    </div>
  );
}

// ============================================================ Live recommender

function Recommender() {
  const meta = useMeta();
  const squads = useAsync((s) => api.moneyballSquads(s), "moneyball-squads");

  const [battingTeam, setBattingTeam] = useState("");
  const [bowlingTeam, setBowlingTeam] = useState("");
  const [venue, setVenue] = useState("");
  const [innings, setInnings] = useState<InningsNum>(1);
  const [over, setOver] = useState("5");
  const [runs, setRuns] = useState("35");
  const [wickets, setWickets] = useState("3");
  const [target, setTarget] = useState("");
  const [side, setSide] = useState<Side>("auto");
  const [candidates, setCandidates] = useState<string[]>([]);
  const [activePreset, setActivePreset] = useState<string | null>(null);
  const res = useRunner<{ result: ImpactSubResponse; battingTeam: string; bowlingTeam: string }>();

  const sq = squads.data?.squads;
  const teams = useMemo(() => Object.keys(sq ?? {}).sort(), [sq]);
  const battingSquad = sq?.[battingTeam];
  const bowlingSquad = sq?.[bowlingTeam];
  const onField = new Set([...(battingSquad?.xi_ids ?? []), ...(bowlingSquad?.xi_ids ?? [])]);
  const battingReserves = side === "bowling" ? [] : battingSquad?.reserve_players ?? [];
  const bowlingReserves = side === "batting" ? [] : bowlingSquad?.reserve_players ?? [];
  const reserveById = new Map([...battingReserves, ...bowlingReserves]
    .filter(player => !onField.has(player.player_id)).map(player => [player.player_id, player]));
  const eligibleCandidates = candidates.filter(id => reserveById.has(id));
  const availableReserves = [...reserveById.values()].filter(player => !eligibleCandidates.includes(player.player_id));
  const venues = useMemo(() => {
    const list = meta?.grounds ?? [];
    return venue && !list.includes(venue) ? [venue, ...list] : list;
  }, [meta, venue]);

  const squadNames = useMemo(() => new Map(Object.values(sq ?? {}).flatMap(squad => [
    ...squad.key_xi.map(player => [player.player_id, player.display_name || player.full_name] as const),
    ...(squad.reserve_players ?? []).map(player => [player.player_id, player.display_name] as const),
  ])), [sq]);
  const nameFor = (id: string) => squadNames.get(id) ?? id;

  const overN = intOr(over);
  const runsN = intOr(runs);
  const wktsN = intOr(wickets);
  const targetN = intOr(target);
  const problems: string[] = [];
  if (!battingSquad || !bowlingSquad) problems.push("Pick both teams.");
  else if (battingTeam === bowlingTeam) problems.push("The two teams must differ.");
  if (!venue) problems.push("Pick a venue.");
  if (!Number.isInteger(overN) || overN < 0 || overN > 19) problems.push("Overs completed must be 0–19.");
  if (!Number.isInteger(runsN) || runsN < 0) problems.push("Runs must be 0 or more.");
  if (!Number.isInteger(wktsN) || wktsN < 0 || wktsN > 9) problems.push("Wickets must be 0–9.");
  if (innings === 2) {
    if (!Number.isInteger(targetN) || targetN < 1) problems.push("Second innings needs a target.");
    else if (Number.isInteger(runsN) && runsN >= targetN) problems.push("The target is already reached.");
  }
  if (eligibleCandidates.length === 0) problems.push("Add at least one candidate sub.");

  const submit = (body: ImpactSubRequest, batting = battingTeam, bowling = bowlingTeam) =>
    res.run(async signal => ({ result: await api.recommendImpactSub(body, signal), battingTeam: batting, bowlingTeam: bowling }));
  const buildRequest = (): ImpactSubRequest => ({
    innings,
    over: overN,
    runs: runsN,
    wickets: wktsN,
    venue_canonical: venue,
    target: innings === 2 ? targetN : null,
    batting_team_batters: battingSquad?.batting_order ?? [],
    bowling_team_bowlers: bowlingSquad?.bowling_options ?? [],
    bowling_team_xi: bowlingSquad?.xi_ids,
    batting_captain_id: battingSquad?.captain_id,
    bowling_captain_id: bowlingSquad?.captain_id,
    batting_sub_candidates: battingReserves.map(player => player.player_id).filter(id => eligibleCandidates.includes(id)),
    bowling_sub_candidates: bowlingReserves.map(player => player.player_id).filter(id => eligibleCandidates.includes(id)),
    side,
    era: "impact_sub",
    n_sims: 600,
    seed: 42,
  });

  const applyPreset = (p: Preset) => {
    if (!sq) return;
    const bat = sq[p.battingTeam];
    const bowl = sq[p.bowlingTeam];
    if (!bat || !bowl) return;
    const inMatch = new Set([...bat.xi_ids, ...bowl.xi_ids]);
    const subs = reserveCandidates(p.subsFrom === "batting" ? bat : bowl, p.side === "bowling" ? "bowling" : "batting", inMatch);
    const homeVenue = p.subsFrom === "batting" ? bat.venue_canonical : bowl.venue_canonical;
    setActivePreset(p.id);
    setBattingTeam(p.battingTeam);
    setBowlingTeam(p.bowlingTeam);
    setVenue(homeVenue);
    setInnings(p.innings);
    setOver(String(p.over));
    setRuns(String(p.runs));
    setWickets(String(p.wickets));
    setTarget(p.target ? String(p.target) : "");
    setSide(p.side);
    setCandidates(subs);
    if (subs.length === 0) return;
    submit({
      innings: p.innings,
      over: p.over,
      runs: p.runs,
      wickets: p.wickets,
      venue_canonical: homeVenue,
      target: p.target,
      batting_team_batters: bat.batting_order,
      bowling_team_bowlers: bowl.bowling_options,
      bowling_team_xi: bowl.xi_ids,
      batting_captain_id: bat.captain_id,
      bowling_captain_id: bowl.captain_id,
      batting_sub_candidates: p.subsFrom === "batting" ? subs : [],
      bowling_sub_candidates: p.subsFrom === "bowling" ? subs : [],
      side: p.side,
      era: "impact_sub",
      n_sims: 600,
      seed: 42,
    }, p.battingTeam, p.bowlingTeam);
  };

  // Run the first preset once its inputs have loaded, so the studio opens on a worked example.
  const booted = useRef(false);
  useEffect(() => {
    if (booted.current || !sq) return;
    booted.current = true;
    applyPreset(PRESETS[0]);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sq]);

  const edited = <T,>(set: (v: T) => void) => (v: T) => {
    set(v);
    setActivePreset(null);
  };

  if (squads.error && !squads.data) return <ErrorBanner error={squads.error} onRetry={squads.reload} />;

  return (
    <>
      <div className="grid gap-3 sm:grid-cols-2">
        {PRESETS.map((p) => (
          <button
            key={p.id}
            onClick={() => applyPreset(p)}
            disabled={!sq}
            className={cx(
              "rounded-2xl border p-4 text-left transition-colors disabled:opacity-50",
              activePreset === p.id ? "border-turf bg-turf-soft/50" : "border-hair bg-paper hover:border-turf/40",
            )}
          >
            <div className="text-[14px] font-bold text-ink">{p.title}</div>
            <div className="mt-1 text-[12px] leading-relaxed text-ink-soft">{p.blurb}</div>
          </button>
        ))}
      </div>

      <Card>
        <SectionTitle icon={<ArrowLeftRight size={16} />} title="Match state" subtitle="A batting reserve slots in by natural batting position. A bowling reserve takes available overs." />
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          <Field label="Batting team" className="col-span-2 md:col-span-1">
            <Select value={battingTeam} onChange={edited(setBattingTeam)} options={teams} placeholder={sq ? "Choose" : "Loading…"} />
          </Field>
          <Field label="Bowling team" className="col-span-2 md:col-span-1">
            <Select value={bowlingTeam} onChange={edited(setBowlingTeam)} options={teams} placeholder={sq ? "Choose" : "Loading…"} />
          </Field>
          <Field label="Venue" className="col-span-2">
            <Select value={venue} onChange={edited(setVenue)} options={venues.map((v) => ({ value: v, label: shortVenue(v) }))} placeholder="Choose a ground" />
          </Field>
          <Field label="Innings">
            <Segmented ariaLabel="Innings" size="sm" value={innings} onChange={edited(setInnings)} options={[{ value: 1 as InningsNum, label: "1st" }, { value: 2 as InningsNum, label: "2nd (chase)" }]} />
          </Field>
          <Field label="Overs completed">
            <input className={inputCls} inputMode="numeric" value={over} onChange={(e) => edited(setOver)(e.target.value)} />
          </Field>
          <Field label="Runs">
            <input className={inputCls} inputMode="numeric" value={runs} onChange={(e) => edited(setRuns)(e.target.value)} />
          </Field>
          <Field label="Wickets">
            <input className={inputCls} inputMode="numeric" value={wickets} onChange={(e) => edited(setWickets)(e.target.value)} />
          </Field>
          {innings === 2 && (
            <Field label="Target">
              <input className={inputCls} inputMode="numeric" value={target} onChange={(e) => edited(setTarget)(e.target.value)} />
            </Field>
          )}
          <Field label="Sub for" className="col-span-2">
            <Segmented ariaLabel="Impact substitute side"
              size="sm"
              value={side}
              onChange={edited(setSide)}
              options={[
                { value: "auto", label: "Best of both" },
                { value: "batting", label: "Batting side" },
                { value: "bowling", label: "Bowling side" },
              ]}
            />
          </Field>
        </div>

        <div className="mt-5">
          <div className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-muted">
            Candidate subs <span className="num normal-case tracking-normal">({eligibleCandidates.length})</span>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {eligibleCandidates.map((id) => (
              <span key={id} className="inline-flex items-center gap-1 rounded-full border border-hair bg-chalk py-1 pl-3 pr-1.5 text-[12px] font-semibold text-ink">
                {nameFor(id)}
                {reserveById.get(id) && <span className="text-[10px] font-normal text-muted" title="Natural batting position">
                  {reserveById.get(id)?.role} · #{reserveById.get(id)?.natural_batting_position}
                </span>}
                <button aria-label={`Remove ${nameFor(id)}`} onClick={() => { setCandidates((c) => c.filter((x) => x !== id)); setActivePreset(null); }} className="rounded-full p-0.5 text-muted hover:bg-white hover:text-crimson">
                  <X size={13} />
                </button>
              </span>
            ))}
          </div>
          <div className="mt-3 flex flex-col gap-3 sm:flex-row sm:items-center">
            {availableReserves.length > 0 && <Field label="Substitute candidate" className="sm:w-80">
              <Select value="" placeholder="Add a reserve…" options={availableReserves.map(player => ({ value: player.player_id, label: player.display_name }))}
                onChange={id => { if (id) edited(setCandidates)([...eligibleCandidates, id]); }} />
            </Field>}
            <button
              onClick={() => submit(buildRequest())}
              disabled={problems.length > 0 || res.loading}
              className="inline-flex h-9 items-center justify-center gap-1.5 rounded-lg bg-ink px-4 text-[13px] font-semibold text-white hover:bg-ink/90 disabled:opacity-40"
            >
              {res.loading ? <Loader2 size={14} className="animate-spin" /> : <Play size={14} />} Rank the subs
            </button>
          </div>
          {problems.length > 0 && !res.loading && (
            <div className="mt-2 flex items-start gap-1.5 text-[12px] text-amber">
              <TriangleAlert size={13} className="mt-0.5 shrink-0" /> {problems[0]}
            </div>
          )}
        </div>
      </Card>

      {res.error != null && <ErrorBanner error={res.error} />}
      {!res.data ? (
        res.loading || !sq ? <Skeleton className="h-56 w-full rounded-2xl" /> : null
      ) : (
        <div className={cx(res.loading && "opacity-60 transition-opacity")}>
          <SubResults d={res.data.result} battingTeam={res.data.battingTeam} bowlingTeam={res.data.bowlingTeam} nameFor={nameFor} />
        </div>
      )}
    </>
  );
}

function SubResults({ d, nameFor, battingTeam, bowlingTeam }: { d: ImpactSubResponse; nameFor: (id: string) => string; battingTeam: string; bowlingTeam: string }) {
  const recs = d.recommendations;
  const teamFor = (side: "batting" | "bowling") => side === "batting" ? battingTeam : bowlingTeam;
  return (
    <div className="space-y-4">
      <Card>
        <div className="grid gap-5 sm:grid-cols-[auto_1fr] sm:items-center">
          <div>
            <div className="text-[11px] font-semibold uppercase tracking-wider text-muted">Impact Sub · No-sub baseline</div>
            <div className="mt-2 flex flex-wrap gap-2">
              {(["batting", "bowling"] as const).map(side => <Pill key={side} className="num">{teamFor(side)} · {fmtProb(d.no_sub_win_prob_by_side[side], 1)}</Pill>)}
            </div>
            <div className="mt-1 text-xs text-muted">{fmtInt(d.n_sims)} ball simulations from this score</div>
          </div>
          <div className="text-[13px] leading-relaxed text-ink-soft">
            {d.recommended_player_id ? (
              <>
                Send on <span className="font-bold text-turf">{nameFor(d.recommended_player_id)}</span>: the biggest lift of the candidates, {pts(d.delta_wp ?? recs[0].wp_gain_vs_no_sub)} on the win chance.
              </>
            ) : (
              "None of the candidates beats keeping the current XI. Hold the sub for a later moment."
            )}
          </div>
        </div>
      </Card>

      {recs.length === 0 ? (
        <EmptyState title="No candidate could be used here" hint="See the reasons below, or add candidates who fit the side you chose." />
      ) : (
        <div className="grid gap-3 md:grid-cols-2">
          {recs.map((r, i) => (
            <SubCard key={r.player_id} r={r} rank={i + 1} best={r.player_id === d.recommended_player_id} replaced={r.replaced_player_id ? nameFor(r.replaced_player_id) : null} baseline={r.baseline_win_prob ?? d.no_sub_win_prob_by_side[r.side]} team={teamFor(r.side)} />
          ))}
        </div>
      )}

      <ImpactSubSkips candidates={d.ineligible_candidates} nameFor={nameFor} />
    </div>
  );
}

function SubCard({ r, rank, best, replaced, baseline, team }: { r: ImpactSubRecommendation; rank: number; best: boolean; replaced: string | null; baseline: number; team: string }) {
  const delta = r.delta_wp ?? r.wp_gain_vs_no_sub;
  const up = delta > 0.0005;
  const down = delta < -0.0005;
  return (
    <Card className={cx(best && "border-turf ring-1 ring-turf/30")}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <span className="num text-[13px] font-bold text-muted">#{rank}</span>
            <button onClick={() => navigate("players", [r.player_id])} className="truncate text-[15px] font-bold text-ink hover:text-turf">
              {r.display_name || r.full_name}
            </button>
          </div>
          <div className="mt-1 flex flex-wrap gap-1.5">
            <Pill tone={r.side === "batting" ? "turf" : "amber"}>{r.side === "batting" ? "Batting sub" : "Bowling sub"}</Pill>
            <Pill>{r.sub_role}</Pill>
            {best && <Pill tone="ink">Recommended</Pill>}
          </div>
        </div>
        <div className="text-right">
          <div className="text-[10px] font-semibold uppercase tracking-wider text-muted">ΔWP gain</div>
          <div className={cx("num text-[20px] font-extrabold leading-tight", up ? "text-turf" : down ? "text-crimson" : "text-ink")}>{pts(delta)}</div>
        </div>
      </div>
      <div className="mt-3 grid grid-cols-2 gap-3 border-t border-hair pt-3">
        <div>
          <div className="text-[10px] font-semibold uppercase tracking-wider text-muted">{team} · Baseline → with sub</div>
          <div className="num text-[16px] font-bold text-ink">{fmtProb(baseline, 1)} → {fmtProb(r.with_sub_win_prob ?? r.expected_win_prob, 1)}</div>
        </div>
        <div>
          <div className="text-[10px] font-semibold uppercase tracking-wider text-muted">{r.side === "batting" ? "Projected runs" : "Projected wickets"}</div>
          <div className="num text-[16px] font-bold text-ink">{fmtNum(r.projected_impact_runs_or_wkts, r.side === "batting" ? 1 : 2)}</div>
        </div>
      </div>
      <p className="mt-3 text-[12px] leading-relaxed text-ink-soft">
        {r.tactical_rationale} {replaced && !r.tactical_rationale.includes(replaced) && <span className="text-muted">Out: {replaced}.</span>}
      </p>
    </Card>
  );
}

// ============================================================ 2023–26 franchise audit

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

function HistoryAudit() {
  const hist = useAsync((s) => api.impactSubHistory(s), "impact-sub-history");
  const rows = hist.data ?? [];
  const chartRows = useMemo(
    () =>
      [...rows]
        .sort((a, b) => (b.usage_pct ?? 0) - (a.usage_pct ?? 0))
        .map((r) => ({
          team: SHORT[r.team] ?? r.team,
          full: r.team,
          "Batter subs": isNum(r.batter_sub_pct) && isNum(r.usage_pct) ? +((r.batter_sub_pct * r.usage_pct) / 100).toFixed(1) : 0,
          "Bowler subs": isNum(r.bowler_sub_pct) && isNum(r.usage_pct) ? +((r.bowler_sub_pct * r.usage_pct) / 100).toFixed(1) : 0,
          "Win % with sub": r.win_pct_with_sub,
        })),
    [rows],
  );

  const columns: Column<ImpactSubHistoryRow>[] = [
    { key: "team", label: "Team", sortValue: (r) => r.team, render: (r) => <span className="whitespace-nowrap font-semibold text-ink">{r.team}</span> },
    { key: "m", label: "Matches", align: "right", sortValue: (r) => r.matches_2023_26, render: (r) => fmtInt(r.matches_2023_26) },
    { key: "use", label: "Sub used", align: "right", sortValue: (r) => r.usage_pct, render: (r) => <span title={`${r.impact_sub_matches} matches`}>{fmtPct(r.usage_pct, 0)}</span> },
    { key: "bat", label: "Batter %", align: "right", sortValue: (r) => r.batter_sub_pct, render: (r) => fmtPct(r.batter_sub_pct, 0) },
    { key: "bowl", label: "Bowler %", align: "right", sortValue: (r) => r.bowler_sub_pct, render: (r) => fmtPct(r.bowler_sub_pct, 0) },
    { key: "win", label: "Win % with sub", align: "right", sortValue: (r) => r.win_pct_with_sub, className: "bg-turf-soft/40", render: (r) => <span className="font-semibold text-turf">{fmtPct(r.win_pct_with_sub, 1)}</span> },
    {
      key: "wo",
      label: "Win % without",
      align: "right",
      sortValue: (r) => r.win_rate_without_sub,
      render: (r) => {
        const n = r.decided_without_sub_matches;
        if (!isNum(r.win_rate_without_sub)) return <span title="n < 10 decided matches" tabIndex={0}>—</span>;
        return <span className="text-ink-soft" title={`${fmtInt(r.wins_without_sub)} wins in ${fmtInt(n)} decided matches without a sub`}>
          {fmtPct(r.win_rate_without_sub, 0)}{n != null && <span className="ml-1 text-[10px] text-muted">({fmtInt(n)})</span>}
        </span>;
      },
    },
    { key: "runs", label: "Sub runs", align: "right", sortValue: (r) => r.avg_sub_runs, render: (r) => fmtNum(r.avg_sub_runs, 1) },
    { key: "wk", label: "Sub wkts", align: "right", sortValue: (r) => r.avg_sub_wickets, render: (r) => fmtNum(r.avg_sub_wickets, 2) },
    {
      key: "most",
      label: "Most-used subs",
      render: (r) => (
        <span className="text-[12px] text-ink-soft">
          {r.most_used_subs.map((p, i) => (
            <span key={p.player_id} className="whitespace-nowrap">
              {i > 0 && ", "}
              {p.display_name || p.full_name} <span className="num text-muted">×{p.matches}</span>
            </span>
          ))}
        </span>
      ),
    },
  ];

  return (
    <Card>
      <SectionTitle
        icon={<History size={16} />}
        title="How franchises used the Impact Sub, 2023–26"
        subtitle="Sub used = share of matches with a substitution. The bars split that share into batter and bowler subs; the line is the win rate in those matches. Win % without a sub is shown for samples of ten or more decided matches."
      />
      {hist.error != null && !hist.data ? (
        <ErrorBanner error={hist.error} onRetry={hist.reload} />
      ) : !hist.data ? (
        <SkeletonRows rows={8} />
      ) : rows.length === 0 ? (
        <EmptyState title="No Impact Sub history available" />
      ) : (
        <>
          <ResponsiveContainer width="100%" height={300}>
            <ComposedChart data={chartRows} margin={{ top: 8, right: 8, bottom: 0, left: -12 }}>
              <CartesianGrid stroke={C.grid} vertical={false} />
              <XAxis dataKey="team" {...axisProps} interval="preserveStartEnd" />
              <YAxis domain={[0, 100]} tickFormatter={(v) => `${v}%`} {...axisProps} />
              <Tooltip {...tooltipProps} formatter={(v) => `${Number(v).toFixed(1)}%`} labelFormatter={(_, p) => (p?.[0]?.payload as { full?: string } | undefined)?.full ?? ""} />
              <Legend wrapperStyle={{ fontSize: 12 }} />
              <Bar dataKey="Batter subs" stackId="u" fill={C.turf} isAnimationActive={false} />
              <Bar dataKey="Bowler subs" stackId="u" fill={C.spin} radius={[4, 4, 0, 0]} isAnimationActive={false} />
              <Line dataKey="Win % with sub" stroke={C.ink} strokeWidth={2} dot={{ r: 3, fill: C.ink }} isAnimationActive={false} />
            </ComposedChart>
          </ResponsiveContainer>
          <div className="mt-5">
            <DataTable rows={rows} columns={columns} rowKey={(r) => r.team} initialSort="win" initialDir="desc" dense />
          </div>
        </>
      )}
    </Card>
  );
}
