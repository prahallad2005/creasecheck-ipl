import { useRef, useState, type CSSProperties } from "react";
import { ArrowRight, Zap, Gavel, GitCompareArrows, Search, SlidersHorizontal, Trophy } from "lucide-react";
import { isConfidentJevRoute, rememberJevRoute } from "../components/CommandPalette";
import { shortFranchise } from "../components/MatchHub";
import { ReadStrip } from "../components/ReadStrip";
import { TeamPowerQuadrant } from "../components/TeamPowerQuadrant";
import { VerdictBadge } from "../components/Verdict";
import { WinProbWormCard } from "../components/WinProbWormCard";
import { ArchetypeBadge, AsyncBlock, Card, EmptyState, ErrorBanner, FindingCard, SectionTitle, Skeleton, SkeletonRows, Sparkline, ValueTierPill, franchiseColor } from "../components/ui";
import { auctionAvailability, hasIplHistory } from "../lib/roster";
import { api } from "../lib/api";
import { cricketScore, fmtCount, fmtInt, fmtNum, fmtSigned, isNum } from "../lib/format";
import { useAsync, useRunner } from "../lib/hooks";
import { ACTIVE_FRANCHISES, usePrefs } from "../lib/prefs";
import { href, navigate, parseHash } from "../lib/router";
import type { JevRouteResponse, RecentMatch, RecentMatchesResponse } from "../types/api";

const prompts = [
  { label: "Who has the highest strike rate against Bumrah?", directHash: href("fact-check", [], { claim: "Who has the highest strike rate against Bumrah?" }) },
  { label: "Is Kohli slow in the middle overs?", directHash: href("fact-check", [], { claim: "Is Kohli slow in the middle overs?" }) },
  { label: "Who are the best death bowlers since 2023?", directHash: href("statsguru", [], {
    role: "bowling", discipline: "bowling", phase: "Death", season_from: 2023, sort: "economy", order: "asc", min_balls: 60,
  }) },
  { label: "Find cheaper replacements for Jasprit Bumrah", directHash: href("moneyball", [], { tab: "twins", player: "462411b3", twins: "cheaper" }) },
  { label: "CSK vs MI in Chennai", directHash: href("matches", [], {
    team: "Chennai Super Kings", opponent: "Mumbai Indians", ground: "M. A. Chidambaram Stadium, Chennai",
  }) },
];

const workspaces = [
  { label: "Statsguru", icon: SlidersHorizontal, url: href("statsguru") },
  { label: "Player Compare", icon: GitCompareArrows, url: href("compare") },
  { label: "74-Match Season Sim", icon: Trophy, url: href("simulator", [], { mode: "season" }) },
  { label: "IPL Auction Room", icon: Gavel, url: href("moneyball", [], { tab: "auction" }) },
];
const storyLink = "inline-flex items-center gap-1.5 text-xs font-semibold text-turf-strong hover:underline";

export default function HomePage() {
  const recent = useAsync(signal => api.recentMatches({ limit: 6, close_only: true }, signal), "front-page-match");
  return <div className="space-y-6">
    <CommandHero match={recent.data?.matches[0]} />
    <FavoriteFranchise />
    <DailyMyth />
    <div className="grid gap-5 lg:grid-cols-3">
      <MarketCard />
      <TeamPowerQuadrant compact showTable={false} onSelectTeam={team => navigate("teams", [team])}
        footer={<a className={storyLink} href={href("teams")}>Explore all 10 franchises <ArrowRight size={14} /></a>} />
      <FeaturedMatch recent={recent} />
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

function CommandHero({ match }: { match?: RecentMatch }) {
  const { data: health } = useAsync(api.health, "health");
  const coverage = health?.manifest;
  const latestSeason = coverage?.seasons.at(-1);
  const askLabel = health?.jev_enabled ? "Ask Jev" : "Ask";
  const [text, setText] = useState("");
  const [submitted, setSubmitted] = useState("");
  const [edits, setEdits] = useState<Record<string, string>>({});
  const latestText = useRef("");
  const command = useRunner<JevRouteResponse>();
  const result = text.trim() === submitted && !command.loading && !command.error && command.data && !isConfidentJevRoute(command.data) ? command.data : null;

  function submit(value: string) {
    const query = value.trim();
    if (!query) return;
    setText(query);
    setSubmitted(query);
    setEdits({});
    latestText.current = query;
    command.run(async signal => {
      const response = await api.jevRoute(query, undefined, signal);
      if (!signal.aborted && latestText.current.trim() === query && isConfidentJevRoute(response)) {
        rememberJevRoute(response);
        window.location.hash = response.target_hash;
      }
      return response;
    });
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

  return <section className="surface-night command-hero rounded-2xl px-4 pb-10 pt-9 sm:px-8 sm:pb-12 sm:pt-10">
    <div className="hero-floodlights" aria-hidden="true" />
    <p className="eyebrow max-sm:text-[9px]">CreaseCheck · IPL Ball-by-Ball Analytics{latestSeason && ` · Data through IPL ${latestSeason}`}</p>
    <div className="lg:grid lg:grid-cols-[minmax(0,1fr)_240px] lg:items-end lg:gap-8">
      <div className="min-w-0">
        <h1 className="mt-2 font-editorial text-[clamp(2.1rem,5vw,4.1rem)] font-semibold leading-[1.05] tracking-tight">Ask any IPL question. Check the tape.</h1>
        <form className="relative mt-4 flex w-full items-center gap-1 rounded-xl bg-white p-1.5 text-ink max-sm:grid max-sm:grid-cols-[minmax(0,1fr)]" onSubmit={event => { event.preventDefault(); submit(text); }}>
          <Search size={17} className="ml-2 shrink-0 text-muted max-sm:pointer-events-none max-sm:absolute max-sm:left-1.5 max-sm:top-[18px]" aria-hidden="true" />
          <input aria-label={`${askLabel} an IPL question`} placeholder={`${askLabel} about players, matchups or IPL claims…`} value={text} maxLength={500}
            onChange={event => { latestText.current = event.target.value; setText(event.target.value); setSubmitted(""); }}
            className="min-h-10 min-w-0 flex-1 rounded-md px-2 text-sm outline-none placeholder:text-[#46535a] focus:ring-2 focus:ring-turf max-sm:pl-8" />
          <button type="submit" className="cc-action primary min-h-10 shrink-0 justify-center whitespace-nowrap" disabled={!text.trim() || command.loading}>
            {command.loading ? "Reading…" : askLabel} <ArrowRight size={15} aria-hidden="true" />
          </button>
        </form>
        {match && <ThrillerPill key={match.match_id} match={match} />}
        <div className="mt-3 flex flex-wrap gap-2">
          {prompts.map(({ label, directHash }) => <a key={label} href={directHash} className="hero-prompt">{label}</a>)}
        </div>
      </div>
      <div className="mt-4 lg:mt-0 lg:border-l lg:border-white/10 lg:pl-6">
        {coverage && <dl className="hero-archive grid grid-cols-4 gap-2 text-white lg:grid-cols-2">
          {[
            [coverage.total_matches, "Matches"], [coverage.total_deliveries, "Deliveries"],
            [coverage.total_players, "Players"], [coverage.total_grounds, "Grounds"],
          ].map(([count, label]) => <div key={label} className="hero-stat"><dt>{label}</dt><dd className="num">{fmtInt(Number(count))}</dd></div>)}
        </dl>}
      </div>
    </div>
    {command.error != null && text.trim() === submitted && <div className="mt-3 max-w-3xl"><ErrorBanner error={command.error} onRetry={() => submit(text)} compact /></div>}
    {result && <div className="mt-3 max-w-3xl rounded-xl bg-paper p-2 text-ink">
      <ReadStrip decision={result.decision} chips={chips} summary={alternative?.label ?? result.summary}
        onChipSelect={(key, value) => setEdits(current => ({ ...current, [key]: value === result.chips.find(chip => chip.key === key)?.value ? "" : value }))} />
      {targetHash && route && <a className="cc-action primary mt-2" href={targetHash} onClick={() => {
        rememberJevRoute({
          ...result, chips, destination: alternative?.destination ?? result.destination, summary: alternative?.label ?? result.summary,
          target_hash: targetHash, route_tab: route.tab, route_rest: route.rest, route_query: routeQuery,
        });
      }}>Go <ArrowRight size={14} /></a>}
    </div>}
  </section>;
}

function ThrillerPill({ match }: { match: RecentMatch }) {
  const curve = useAsync(signal => api.winCurve(match.match_id, signal), "win-curve:" + match.match_id, true, 30 * 60_000);
  const first = shortFranchise(match.innings1_team ?? match.team1);
  const second = shortFranchise(match.innings2_team ?? match.team2);
  const winner = match.winner ? shortFranchise(match.winner) : null;
  const balls = curve.data?.super_over_summary?.match(/ in (\d+) balls?$/)?.[1];
  const score = match.innings1_runs != null && match.innings2_runs != null
    ? `${first} ${cricketScore(match.innings1_runs, match.innings1_wickets ?? 0)} ${match.is_super_over ? "tied" : "·"} ${second} ${cricketScore(match.innings2_runs, match.innings2_wickets ?? 0)}`
    : `${first} vs ${second}`;
  const finish = winner ? `${winner} won${balls ? " in " + fmtCount(Number(balls), "balls") : ""}` : "";
  const lead = `${match.is_super_over ? "Super Over" : "Thriller"} · ${score}`;
  const label = finish ? `${lead} · ${finish}` : lead;
  return <a href={href("win-prob", [], { match_id: match.match_id })} title={label} className="hero-thriller mt-3 min-h-11">
    <Zap size={12} aria-hidden="true" className="shrink-0 text-mint" />
    <span className="min-w-0 whitespace-normal text-left leading-snug">{lead}{finish && <> · <span className="inline-block max-w-full">{finish}</span></>}</span>
    <ArrowRight size={12} aria-hidden="true" className="shrink-0" />
  </a>;
}

function FavoriteFranchise() {
  const { favoriteTeam } = usePrefs();
  const active = ACTIVE_FRANCHISES.some(team => team === favoriteTeam);
  const tiers = useAsync(async signal => ({ key: "season:2026", result: await api.teamPowerTiers({ season: 2026 }, signal) }),
    "quadrant:season:2026", active, 30 * 60_000);
  const detail = useAsync(signal => api.team(favoriteTeam!, signal), `team:${favoriteTeam}:2026`, active);
  if (!favoriteTeam) return null;
  const row = tiers.data?.result.teams.find(team => team.team === favoriteTeam);
  const squad = detail.data?.summary.team === favoriteTeam ? detail.data : null;
  const star = squad?.current_squad.filter(player => hasIplHistory(player) && isNum(player.recent_fair_cr) && player.squad_status !== "Reserve")
    .sort((a, b) => (b.projected_3yr_war ?? -Infinity) - (a.projected_3yr_war ?? -Infinity) || (b.recent_fair_cr ?? 0) - (a.recent_fair_cr ?? 0))[0];
  return <section className="franchise-pulse rounded-2xl px-4 py-4 sm:px-6" style={{ "--franchise": row?.color ?? franchiseColor(favoriteTeam) } as CSSProperties}>
    <div className="grid gap-4 lg:grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)_minmax(0,1fr)] lg:items-center">
      <div className="flex min-w-0 items-center gap-3">
        <span className="franchise-pulse-mark num" aria-hidden="true">{row?.short_name ?? shortFranchise(favoriteTeam)}</span>
        <div>
          <p className="eyebrow text-mint">Your Franchise Tonight</p>
          <h2 className="font-editorial text-2xl font-semibold leading-tight">{favoriteTeam}</h2>
          {squad?.roster_context && <p className="mt-1 text-xs text-emerald-50/80"><strong>{squad.roster_context}</strong><br />
            <span className="num">{auctionAvailability(squad)}</span>{squad.mentor && <><br />Mentor: {squad.mentor}</>}</p>}
        </div>
      </div>
      {row && <div className="franchise-pulse-panel">
        <p className="text-xs font-semibold text-mint">IPL {tiers.data?.result.season} form · Power Quadrant · {row.tier}</p>
        <p className="num mt-0.5 text-lg font-bold">{fmtSigned(row.net_rpo, 2)} Net RPO</p>
        <p className="num text-xs text-emerald-50/80">{fmtNum(row.batting_rpo, 2)} Batting RPO · {fmtNum(row.bowling_econ, 2)} Bowling RPO</p>
      </div>}
      {star && <a href={href("players", [star.player_id])} className="franchise-pulse-panel block hover:bg-white/15">
        <p className="text-xs font-semibold text-mint">IPL {squad?.squad_season} Squad · Moneyball Star</p>
        <p className="mt-0.5 flex items-center gap-2 font-bold">{star.display_name || star.full_name}<ArrowRight size={14} aria-hidden="true" /></p>
        <p className="text-xs text-emerald-50/80">{star.archetype ?? star.primary_role} · <strong className="num">₹{fmtNum(star.recent_fair_cr)} Cr</strong> fair value</p>
      </a>}
    </div>
    <nav aria-label="Favorite franchise shortcuts" className="mt-4 flex flex-wrap gap-x-5 gap-y-2 border-t border-white/20 pt-3">
      <a href={href("teams", [favoriteTeam])}>Franchise Hub <ArrowRight size={13} /></a>
      {active && <>
        <a href={href("moneyball", [], { tab: "roster", team: favoriteTeam })}>Roster Builder <ArrowRight size={13} /></a>
        <a href={href("simulator", [], { mode: "season", focus: favoriteTeam })}>Season Sim <ArrowRight size={13} /></a>
      </>}
      <a href={href("matchup")}>Matchup Lab <ArrowRight size={13} /></a>
    </nav>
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
        sample={myth.statistics}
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
  const market = useAsync(api.moneyballHighlights, "war-highlights");
  return <Card className="flex min-w-0 flex-col">
    <SectionTitle title="Moneyball movers & hidden gems" subtitle="Three-year auction values and season WAR." />
    <AsyncBlock state={market} skeleton={<SkeletonRows rows={5} />} isEmpty={board => !board.top_war.length && !board.bargains.length} empty={<EmptyState title="No valuations available" />}>
      {({ top_war, bargains }) => {
        const picks = [...new Map([...top_war.slice(0, 3), ...bargains, ...top_war].map(player => [player.player_id, player])).values()].slice(0, 5);
        return <ul className="divide-y divide-hair">
        {picks.map(player => <li key={player.player_id}>
          <a href={href("players", [player.player_id])} className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-2 gap-y-1 rounded py-2.5 text-sm hover:bg-chalk">
            <span className="min-w-0 font-semibold text-ink">{player.display_name || player.full_name}</span>
            <span className="num justify-self-end font-semibold text-turf-strong">₹{fmtNum(player.recent_fair_cr)} Cr</span>
            <span className="flex flex-wrap items-center gap-1"><ArchetypeBadge label={player.archetype} /><ValueTierPill tier={player.value_tier} /></span>
            <Sparkline width={42} height={18} points={(player.season_war_series ?? []).map(point => ({ label: point.season, value: point.war }))} metricLabel="Season WAR" />
          </a>
        </li>)}
      </ul>;
      }}
    </AsyncBlock>
    <div className="mt-auto pt-3"><div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-hair pt-3">
      <a className={storyLink} href={href("moneyball")}>Open market board <ArrowRight size={14} /></a>
      <a className={storyLink} href={href("moneyball", [], { tab: "auction" })}>Play auction room <ArrowRight size={14} /></a>
    </div></div>
  </Card>;
}

function FeaturedMatch({ recent }: { recent: ReturnType<typeof useAsync<RecentMatchesResponse>> }) {
  return <section className="grid min-w-0" aria-label="Featured match story">
    <AsyncBlock state={recent} skeleton={<Skeleton className="h-72" />} isEmpty={data => !data.matches.length} empty={<Card><EmptyState title="No close finishes available" /></Card>}>
      {data => {
        const match = data.matches[0];
        return <WinProbWormCard matchId={match.match_id} compact showWarRoomLinks={false}
          footer={<a className={storyLink} href={href("matches", [match.match_id])}>Open full match story <ArrowRight size={14} /></a>} />;
      }}
    </AsyncBlock>
  </section>;
}
