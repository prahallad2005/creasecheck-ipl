import { useEffect, useMemo, useRef, useState } from "react";
import { Bar, CartesianGrid, ComposedChart, Legend, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ArrowLeftRight, History, Loader2, Play, TriangleAlert, X } from "lucide-react";
import { useMeta } from "../components/Filters";
import { SearchCombobox, type SearchHit } from "../components/SearchCombobox";
import { C, Card, DataTable, EmptyState, ErrorBanner, Field, Pill, SectionTitle, Segmented, Select, Skeleton, SkeletonRows, axisProps, cx, inputCls, tooltipProps, type Column } from "../components/ui";
import { api } from "../lib/api";
import { fmtInt, fmtNum, fmtPct, fmtProb, isNum, shortVenue } from "../lib/format";
import { useAsync, useRunner } from "../lib/hooks";
import { navigate } from "../lib/router";
import type { DefaultSquad, ImpactSubHistoryRow, ImpactSubRecommendation, ImpactSubRequest, ImpactSubResponse, InningsNum, MoneyballSquadsResponse, WarRow } from "../types/api";

type Side = "batting" | "bowling" | "auto";
const MAX_CANDIDATES = 5;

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
const pts = (v: number) => `${v >= 0 ? "+" : "−"}${Math.abs(v * 100).toFixed(1)} pts`;

/** Picks reserves who can fill the role the side needs, best-known first. */
function reserveCandidates(squad: DefaultSquad, side: "batting" | "bowling", exclude: Set<string>, war: Map<string, WarRow>): string[] {
  const wanted = (r: WarRow) => (side === "batting" ? r.primary_role !== "Bowler" : r.primary_role !== "Batter");
  return squad.reserves.filter((id) => !exclude.has(id) && war.has(id) && wanted(war.get(id)!)).slice(0, MAX_CANDIDATES);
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
  // Active players give us names and roles for reserves without a lookup per player.
  const war = useAsync((s) => api.moneyballWar({ active_since: 2023, min_balls: 0, limit: 1000 }, s), "impact-sub-war-pool");
  const warMap = useMemo(() => new Map((war.data?.players ?? []).map((r) => [r.player_id, r])), [war.data]);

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
  const [names, setNames] = useState<Record<string, string>>({});
  const [activePreset, setActivePreset] = useState<string | null>(null);
  const res = useRunner<ImpactSubResponse>();

  const sq = squads.data?.squads;
  const teams = useMemo(() => Object.keys(sq ?? {}).sort(), [sq]);
  const batters = sq?.[battingTeam]?.batting_order ?? [];
  const bowlers = sq?.[bowlingTeam]?.bowling_options ?? [];
  const venues = useMemo(() => {
    const list = meta?.grounds ?? [];
    return venue && !list.includes(venue) ? [venue, ...list] : list;
  }, [meta, venue]);

  const nameFor = (id: string) => names[id] ?? warMap.get(id)?.full_name ?? id;
  const rememberSquadNames = (all: MoneyballSquadsResponse["squads"]) =>
    setNames((n) => {
      const next = { ...n };
      for (const s of Object.values(all)) for (const p of s.key_xi) next[p.player_id] = p.full_name;
      return next;
    });

  const overN = intOr(over);
  const runsN = intOr(runs);
  const wktsN = intOr(wickets);
  const targetN = intOr(target);
  const problems: string[] = [];
  if (!battingTeam || !bowlingTeam) problems.push("Pick both teams.");
  else if (battingTeam === bowlingTeam) problems.push("The two teams must differ.");
  if (!venue) problems.push("Pick a venue.");
  if (!Number.isInteger(overN) || overN < 0 || overN > 19) problems.push("Overs completed must be 0–19.");
  if (!Number.isInteger(runsN) || runsN < 0) problems.push("Runs must be 0 or more.");
  if (!Number.isInteger(wktsN) || wktsN < 0 || wktsN > 9) problems.push("Wickets must be 0–9.");
  if (innings === 2) {
    if (!Number.isInteger(targetN) || targetN < 1) problems.push("Second innings needs a target.");
    else if (Number.isInteger(runsN) && runsN >= targetN) problems.push("The target is already reached.");
  }
  if (candidates.length === 0) problems.push("Add at least one candidate sub.");

  const submit = (body: ImpactSubRequest) => res.run((s) => api.recommendImpactSub(body, s));
  const buildRequest = (): ImpactSubRequest => ({
    innings,
    over: overN,
    runs: runsN,
    wickets: wktsN,
    venue_canonical: venue,
    target: innings === 2 ? targetN : null,
    batting_team_batters: batters,
    bowling_team_bowlers: bowlers,
    sub_candidates: candidates,
    side,
    era: "impact_sub",
    n_sims: 600,
    seed: 42,
  });

  const applyPreset = (p: Preset) => {
    if (!sq || !war.data) return;
    const bat = sq[p.battingTeam];
    const bowl = sq[p.bowlingTeam];
    if (!bat || !bowl) return;
    rememberSquadNames(sq);
    const inMatch = new Set([...bat.batting_order, ...bowl.bowling_options]);
    const subs = reserveCandidates(p.subsFrom === "batting" ? bat : bowl, p.side === "bowling" ? "bowling" : "batting", inMatch, warMap);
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
      sub_candidates: subs,
      side: p.side,
      era: "impact_sub",
      n_sims: 600,
      seed: 42,
    });
  };

  // Run the first preset once its inputs have loaded, so the studio opens on a worked example.
  const booted = useRef(false);
  useEffect(() => {
    if (booted.current || !sq || !war.data) return;
    booted.current = true;
    applyPreset(PRESETS[0]);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sq, war.data]);

  const addCandidate = (hit: SearchHit) => {
    if (hit.kind !== "player" || candidates.length >= MAX_CANDIDATES || candidates.includes(hit.player.player_id)) return;
    setNames((n) => ({ ...n, [hit.player.player_id]: hit.player.full_name }));
    setCandidates((c) => [...c, hit.player.player_id]);
    setActivePreset(null);
  };
  const edited = <T,>(set: (v: T) => void) => (v: T) => {
    set(v);
    setActivePreset(null);
  };

  const loadError = squads.error ?? war.error;
  if (loadError && !(squads.data && war.data)) return <ErrorBanner error={loadError} onRetry={() => { squads.reload(); war.reload(); }} />;

  return (
    <>
      <div className="grid gap-3 sm:grid-cols-2">
        {PRESETS.map((p) => (
          <button
            key={p.id}
            onClick={() => applyPreset(p)}
            disabled={!sq || !war.data}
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
        <SectionTitle icon={<ArrowLeftRight size={16} />} title="Match state" subtitle="Each team plays its likely 2026 XI. The batting sub replaces the last man in the order; a bowling sub takes the remaining overs of the weakest scheduled bowler." />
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
            <Segmented size="sm" value={innings} onChange={edited(setInnings)} options={[{ value: 1 as InningsNum, label: "1st" }, { value: 2 as InningsNum, label: "2nd (chase)" }]} />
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
            <Segmented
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
            Candidate subs <span className="num normal-case tracking-normal">({candidates.length}/{MAX_CANDIDATES})</span>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {candidates.map((id) => (
              <span key={id} className="inline-flex items-center gap-1 rounded-full border border-hair bg-chalk py-1 pl-3 pr-1.5 text-[12px] font-semibold text-ink">
                {nameFor(id)}
                {warMap.get(id) && <span className="text-[10px] font-normal text-muted">{warMap.get(id)!.primary_role}</span>}
                <button aria-label={`Remove ${nameFor(id)}`} onClick={() => { setCandidates((c) => c.filter((x) => x !== id)); setActivePreset(null); }} className="rounded-full p-0.5 text-muted hover:bg-white hover:text-crimson">
                  <X size={13} />
                </button>
              </span>
            ))}
          </div>
          <div className="mt-3 flex flex-col gap-3 sm:flex-row sm:items-center">
            <div className={cx("sm:w-80", candidates.length >= MAX_CANDIDATES && "pointer-events-none opacity-50")}>
              <SearchCombobox placeholder={candidates.length >= MAX_CANDIDATES ? "Five candidates is the limit" : "Add a candidate sub…"} include={["players"]} onSelect={addCandidate} />
            </div>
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
          <SubResults d={res.data} nameFor={nameFor} />
        </div>
      )}
    </>
  );
}

function SubResults({ d, nameFor }: { d: ImpactSubResponse; nameFor: (id: string) => string }) {
  const recs = d.recommendations;
  const bestSide = recs[0]?.side ?? (d.side === "bowling" ? "bowling" : "batting");
  return (
    <div className="space-y-4">
      <Card>
        <div className="grid gap-5 sm:grid-cols-[auto_1fr] sm:items-center">
          <div>
            <div className="text-[11px] font-semibold uppercase tracking-wider text-muted">No-sub win probability</div>
            <div className="num mt-1 text-[34px] font-extrabold leading-none text-ink">{fmtProb(d.no_sub_win_prob)}</div>
            <div className="mt-1 text-[12px] text-muted">for the {bestSide} side, {fmtInt(d.n_sims)} simulations</div>
          </div>
          <div className="text-[13px] leading-relaxed text-ink-soft">
            {d.recommended_player_id ? (
              <>
                Send on <span className="font-bold text-turf">{nameFor(d.recommended_player_id)}</span>: the biggest lift of the candidates, {pts(recs[0].wp_gain_vs_no_sub)} on the win chance.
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
            <SubCard key={r.player_id} r={r} rank={i + 1} best={r.player_id === d.recommended_player_id} replaced={nameFor(r.replaced_player_id)} />
          ))}
        </div>
      )}

      {d.ineligible_candidates.length > 0 && (
        <div className="rounded-xl border border-hair bg-chalk/60 px-4 py-3 text-[12px] text-ink-soft">
          <div className="mb-1 font-semibold text-ink">Not eligible</div>
          {d.ineligible_candidates.map((c) => (
            <div key={c.player_id}>
              <span className="font-semibold">{nameFor(c.player_id)}</span>: {c.reason}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function SubCard({ r, rank, best, replaced }: { r: ImpactSubRecommendation; rank: number; best: boolean; replaced: string }) {
  const up = r.wp_gain_vs_no_sub > 0.0005;
  const down = r.wp_gain_vs_no_sub < -0.0005;
  return (
    <Card className={cx(best && "border-turf ring-1 ring-turf/30")}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <span className="num text-[13px] font-bold text-muted">#{rank}</span>
            <button onClick={() => navigate("players", [r.player_id])} className="truncate text-[15px] font-bold text-ink hover:text-turf">
              {r.full_name}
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
          <div className={cx("num text-[20px] font-extrabold leading-tight", up ? "text-turf" : down ? "text-crimson" : "text-ink")}>{pts(r.wp_gain_vs_no_sub)}</div>
        </div>
      </div>
      <div className="mt-3 grid grid-cols-2 gap-3 border-t border-hair pt-3">
        <div>
          <div className="text-[10px] font-semibold uppercase tracking-wider text-muted">Expected win</div>
          <div className="num text-[16px] font-bold text-ink">{fmtProb(r.expected_win_prob)}</div>
        </div>
        <div>
          <div className="text-[10px] font-semibold uppercase tracking-wider text-muted">{r.side === "batting" ? "Projected runs" : "Projected wickets"}</div>
          <div className="num text-[16px] font-bold text-ink">{fmtNum(r.projected_impact_runs_or_wkts, r.side === "batting" ? 1 : 2)}</div>
        </div>
      </div>
      <p className="mt-3 text-[12px] leading-relaxed text-ink-soft">
        {r.tactical_rationale} <span className="text-muted">Out: {replaced}.</span>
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
      sortValue: (r) => r.win_pct_without_sub,
      render: (r) => {
        const n = r.matches_2023_26 - r.impact_sub_matches;
        return <span className="text-ink-soft" title={`${n} match${n === 1 ? "" : "es"} without a sub`}>{fmtPct(r.win_pct_without_sub, 0)}<span className="ml-1 text-[10px] text-muted">({fmtInt(n)})</span></span>;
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
              {p.full_name} <span className="num text-muted">×{p.matches}</span>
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
        subtitle="Sub used = share of matches with a substitution. The bars split that share into batter and bowler subs; the line is the win rate in those matches. Win % without a sub rests on very few matches, so read it loosely."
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
