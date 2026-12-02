import { useState } from "react";
import { ArrowRight, Gavel, GitCompareArrows, Search, SlidersHorizontal, Trophy } from "lucide-react";
import { ReadStrip } from "../components/ReadStrip";
import { TeamPowerQuadrant } from "../components/TeamPowerQuadrant";
import { VerdictBadge } from "../components/Verdict";
import { WinProbWormCard } from "../components/WinProbWormCard";
import { ArchetypeBadge, AsyncBlock, Card, EmptyState, ErrorBanner, FindingCard, SectionTitle, Skeleton, SkeletonRows, Sparkline, ValueTierPill } from "../components/ui";
import { api } from "../lib/api";
import { fmtInt, fmtNum, isNum } from "../lib/format";
import { useAsync, useRunner } from "../lib/hooks";
import { href, navigate, parseHash } from "../lib/router";
import type { JevRouteResponse } from "../types/api";

const prompts = [
  "Is Kohli slow in the middle overs?",
  "Who are the best death bowlers since 2023?",
  "Find cheaper replacements for Jasprit Bumrah",
  "CSK vs MI in Chennai",
];

const workspaces = [
  { label: "Statsguru", icon: SlidersHorizontal, url: href("statsguru") },
  { label: "Player Compare", icon: GitCompareArrows, url: href("compare") },
  { label: "74-Match Season Sim", icon: Trophy, url: href("simulator", [], { mode: "season" }) },
  { label: "IPL Auction Room", icon: Gavel, url: href("moneyball", [], { tab: "auction" }) },
];
const storyLink = "inline-flex items-center gap-1.5 text-xs font-semibold text-turf-strong hover:underline";

export default function HomePage() {
  return <div className="space-y-6">
    <CommandHero />
    <DailyMyth />
    <div className="grid items-start gap-5 lg:grid-cols-3">
      <MarketCard />
      <section className="min-w-0 space-y-2">
        <TeamPowerQuadrant compact showTable={false} onSelectTeam={team => navigate("teams", [team])} />
        <a className={storyLink + " px-1"} href={href("teams")}>Explore all 10 franchises <ArrowRight size={14} /></a>
      </section>
      <FeaturedMatch />
    </div>
    <nav aria-label="Quick workspaces" className="grid grid-cols-2 gap-2.5 lg:grid-cols-4">
      {workspaces.map(({ label, icon: Icon, url }) => (
        <a key={label} href={url} className="flex min-w-0 items-center gap-2 rounded-xl border border-hair bg-paper p-3 text-sm font-semibold text-ink hover:border-turf hover:text-turf-strong sm:p-4">
          <Icon size={17} className="shrink-0 text-turf" aria-hidden="true" />
          <span className="flex-1 leading-tight">{label}</span>
          <ArrowRight size={14} className="hidden shrink-0 text-muted sm:block" aria-hidden="true" />
        </a>
      ))}
    </nav>
  </div>;
}

function CommandHero() {
  const { data: health } = useAsync(api.health, "health");
  const coverage = health?.manifest;
  const latestSeason = coverage?.seasons.at(-1);
  const askLabel = health?.jev_enabled ? "Ask Jev" : "Ask";
  const [text, setText] = useState("");
  const [submitted, setSubmitted] = useState("");
  const [edits, setEdits] = useState<Record<string, string>>({});
  const command = useRunner<JevRouteResponse>();
  const result = text.trim() === submitted && !command.loading && !command.error ? command.data : null;

  function submit(value: string) {
    const query = value.trim();
    if (!query) return;
    setText(query);
    setSubmitted(query);
    setEdits({});
    command.run(signal => api.jevRoute(query, undefined, signal));
  }

  const alternative = result?.alternatives.find(option => option.value === edits.destination);
  const target = alternative?.target_hash ?? result?.target_hash;
  const route = target ? parseHash(target) : null;
  if (route?.tab === "moneyball" && edits.lens) {
    if (edits.lens === "unspecified") route.query.delete("lens");
    else route.query.set("lens", edits.lens);
  }
  const routeQuery = route ? Object.fromEntries(route.query) : {};
  const targetHash = route && edits.lens && route.tab === "moneyball" ? href(route.tab, route.rest, routeQuery) : target;
  const chips = result?.chips.map(chip => {
    const alternatives = chip.key === "destination" ? chip.alternatives.filter(option => result.alternatives.some(candidate => candidate.value === option.value && candidate.target_hash)) : chip.alternatives;
    const value = edits[chip.key];
    return value ? {
      ...chip, value, confidence: null, uncertain: false,
      alternatives: [
        ...alternatives.filter(option => option.value !== value),
        ...(typeof chip.value === "string" && chip.confidence != null ? [{ value: chip.value, label: chip.value.replaceAll("_", " "), prob: chip.confidence }] : []),
      ],
    } : { ...chip, alternatives };
  }) ?? [];

  return <section className="surface-night rounded-2xl px-4 py-5 sm:px-7 sm:py-6">
    <p className="eyebrow">CreaseCheck · IPL Ball-by-Ball Analytics{latestSeason && ` · Data through IPL ${latestSeason}`}</p>
    <div className="lg:grid lg:grid-cols-[1fr_240px] lg:items-end lg:gap-8">
      <div className="min-w-0">
        <h1 className="mt-2 font-editorial text-[clamp(2rem,5vw,3.25rem)] font-semibold leading-[1.05] tracking-tight">Ask any IPL question. Check the tape.</h1>
        <form className="mt-4 flex w-full flex-wrap items-center gap-1.5 rounded-xl bg-white p-1.5 text-ink sm:flex-nowrap" onSubmit={event => { event.preventDefault(); submit(text); }}>
          <Search size={17} className="ml-2 shrink-0 text-muted" aria-hidden="true" />
          <input aria-label={`${askLabel} an IPL question`} placeholder={`${askLabel} about players, matchups or IPL claims…`} value={text} maxLength={500}
            onChange={event => { setText(event.target.value); setSubmitted(""); }}
            className="min-h-10 min-w-0 flex-1 basis-4/5 rounded-md px-2 text-sm outline-none focus:ring-2 focus:ring-turf sm:basis-auto" />
          <button type="submit" className="cc-action primary min-h-10 w-full justify-center sm:w-auto" disabled={!text.trim() || command.loading}>
            {command.loading ? "Reading…" : askLabel} <ArrowRight size={15} aria-hidden="true" />
          </button>
        </form>
        <div className="mt-3 flex flex-wrap gap-1.5">
          {prompts.map(prompt => <button type="button" key={prompt} onClick={() => submit(prompt)} className="rounded-full border border-white/25 px-2.5 py-1 text-left text-xs text-white/90 hover:border-white/60 hover:bg-white/10">{prompt}</button>)}
        </div>
      </div>
      <div className="hidden border-l border-white/10 pl-6 lg:block">
        {coverage && <p className="mb-2 text-sm font-semibold leading-relaxed text-white/90">
          <span className="whitespace-nowrap">{fmtInt(coverage.total_matches)} matches</span> · <span className="whitespace-nowrap">{fmtInt(coverage.total_deliveries)} deliveries</span> · <span className="whitespace-nowrap">{fmtInt(coverage.total_players)} players</span> · <span className="whitespace-nowrap">{fmtInt(coverage.total_grounds)} grounds</span>
        </p>}
        <p className="text-xs leading-relaxed text-white/70">Deterministic routing · optional Jev AI</p>
      </div>
    </div>
    {command.error != null && text.trim() === submitted && <div className="mt-3 max-w-3xl"><ErrorBanner error={command.error} onRetry={() => submit(text)} compact /></div>}
    {result && <div className="mt-3 max-w-3xl rounded-xl bg-paper p-2 text-ink">
      <ReadStrip decision={result.decision} chips={chips} summary={alternative?.label ?? result.summary}
        onChipSelect={(key, value) => setEdits(current => ({ ...current, [key]: value === result.chips.find(chip => chip.key === key)?.value ? "" : value }))} />
      {targetHash && route && <a className="cc-action primary mt-2" href={targetHash} onClick={() => {
        try {
          window.sessionStorage.setItem("creasecheck.jev.latestRoute", JSON.stringify({
            ...result, chips, destination: alternative?.destination ?? result.destination, summary: alternative?.label ?? result.summary,
            target_hash: targetHash, route_tab: route.tab, route_rest: route.rest, route_query: routeQuery,
          }));
        } catch {
          // The destination still opens through its hash.
        }
      }}>Go <ArrowRight size={14} /></a>}
    </div>}
  </section>;
}

function DailyMyth() {
  const featured = useAsync(signal => api.featuredClaims(signal), "featured");
  const [offset, setOffset] = useState(0);
  const day = new Date().toISOString().slice(0, 10);
  const dayHash = [...day].reduce((hash, character) => (Math.imul(hash, 31) + character.charCodeAt(0)) >>> 0, 0);
  return <AsyncBlock state={featured} skeleton={<Skeleton className="h-44" />} isEmpty={claims => !claims.length} empty={<Card><EmptyState title="No featured myths available" /></Card>}>
    {claims => {
      const myth = claims[(dayHash + offset) % claims.length];
      const metric = myth.primary_metric;
      return <FindingCard eyebrow={offset % claims.length ? "From the myth board" : "Myth of the day"} headline={myth.claim}
        right={<VerdictBadge verdict={myth.verdict} />}
        sample={myth.statistics ? `${fmtInt(myth.statistics.sample_size)} ${myth.statistics.sample_unit}` : undefined}
        note={claims.length > 1 ? <button className={storyLink} onClick={() => setOffset(current => current + 1)}>Next myth <ArrowRight size={13} /></button> : undefined}
        action={<a className={storyLink} href={href("fact-check", [], { claim: myth.claim })}>Read full investigation <ArrowRight size={14} /></a>}>
        <div className="flex flex-wrap items-baseline gap-x-4 gap-y-2">
          {metric && isNum(metric.actual) && <p className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm font-semibold text-turf-strong">
            <strong className="num text-2xl">{fmtNum(metric.actual)}{metric.unit}</strong><span>{metric.label}</span>
          </p>}
          <p className="min-w-0 text-sm text-ink-soft">{myth.headline}</p>
        </div>
      </FindingCard>;
    }}
  </AsyncBlock>;
}

function MarketCard() {
  const market = useAsync(async signal => {
    const [board, bargains] = await Promise.all([
      api.moneyballWar({ limit: 8, sort: "recent_fair_cr" }, signal),
      api.moneyballWar({ limit: 3, sort: "value_score", tier: "High-Value Bargain" }, signal).catch(() => null),
    ]);
    return [...new Map([...board.players.slice(0, 3), ...(bargains?.players ?? []), ...board.players].map(player => [player.player_id, player])).values()].slice(0, 5);
  }, "front-page-market");
  return <Card className="min-w-0">
    <SectionTitle title="Moneyball movers & hidden gems" subtitle="Three-year auction values and season WAR." />
    <AsyncBlock state={market} skeleton={<SkeletonRows rows={5} />} isEmpty={players => !players.length} empty={<EmptyState title="No valuations available" />}>
      {players => <ul className="divide-y divide-hair">
        {players.map(player => <li key={player.player_id}>
          <a href={href("players", [player.player_id])} className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-2 gap-y-1 rounded py-2.5 text-sm hover:bg-chalk">
            <span className="min-w-0 font-semibold text-ink">{player.display_name || player.full_name}</span>
            <span className="num justify-self-end font-semibold text-turf-strong">₹{fmtNum(player.recent_fair_cr)} Cr</span>
            <span className="flex flex-wrap items-center gap-1"><ArchetypeBadge label={player.archetype} /><ValueTierPill tier={player.value_tier} /></span>
            <Sparkline width={42} height={18} points={(player.season_war_series ?? []).map(point => ({ label: point.season, value: point.war }))} metricLabel="Season WAR" />
          </a>
        </li>)}
      </ul>}
    </AsyncBlock>
    <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-hair pt-3">
      <a className={storyLink} href={href("moneyball")}>Open market board <ArrowRight size={14} /></a>
      <a className={storyLink} href={href("moneyball", [], { tab: "auction" })}>Play auction room <ArrowRight size={14} /></a>
    </div>
  </Card>;
}

function FeaturedMatch() {
  const recent = useAsync(signal => api.recentMatches({ limit: 6, close_only: true }, signal), "front-page-match");
  return <section className="min-w-0 space-y-2" aria-label="Featured match story">
    <AsyncBlock state={recent} skeleton={<Skeleton className="h-72" />} isEmpty={data => !data.matches.length} empty={<Card><EmptyState title="No close finishes available" /></Card>}>
      {data => {
        const match = data.matches[0];
        return <>
          <WinProbWormCard matchId={match.match_id} compact showWarRoomLinks={false} />
          <a className={storyLink + " px-1"} href={href("matches", [match.match_id])}>Open full match story <ArrowRight size={14} /></a>
        </>;
      }}
    </AsyncBlock>
  </section>;
}
