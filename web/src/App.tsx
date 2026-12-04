import { PreferencesProvider } from "./lib/prefs";
import { lazy, Suspense, useEffect } from "react";
import { SkeletonCard } from "./components/ui";
import { Footer, TopBar } from "./components/TopBar";
import { useRoute } from "./lib/router";

// Each tab is its own chunk, so the first paint only pays for the tab being opened.
const HomePage = lazy(() => import("./pages/HomePage"));
const FactCheckerPage = lazy(() => import("./pages/FactCheckerPage"));
const PlayersPage = lazy(() => import("./pages/PlayersPage"));
const StatsguruPage = lazy(() => import("./pages/StatsguruPage"));
const MatchesPage = lazy(() => import("./pages/MatchesPage"));
const ComparePage = lazy(() => import("./pages/ComparePage"));
const TeamsPage = lazy(() => import("./pages/TeamsPage"));
const ImpactPage = lazy(() => import("./pages/ImpactPage"));
const WarRoomPage = lazy(() => import("./pages/WarRoomPage"));
const MatchupPage = lazy(() => import("./pages/MatchupPage"));
const GroundsPage = lazy(() => import("./pages/GroundsPage"));
const WinProbPage = lazy(() => import("./pages/WinProbPage"));
let simulatorModule: typeof import("./pages/SimulatorPage") | undefined;
const loadSimulator = () => import("./pages/SimulatorPage").then(module => {
  simulatorModule = module;
  return module;
});
const LazySimulatorPage = lazy(loadSimulator);
const MoneyballPage = lazy(() => import("./pages/MoneyballPage"));

export default function App() {
  const route = useRoute();
  const SimulatorPage = simulatorModule?.default ?? LazySimulatorPage;
  useEffect(() => {
    if (route.tab !== "simulator" && !simulatorModule) void loadSimulator().catch(() => undefined);
  }, [route.tab]);
  return (
    <PreferencesProvider><div className="min-h-screen">
      <TopBar tab={route.tab} />
      <main className="mx-auto max-w-[1320px] px-4 pb-10 pt-6 sm:px-6">
        {/* Keyed by tab so each page switch replays the short entrance animation. */}
        <div key={route.tab} className="page-enter">
        <Suspense fallback={<SkeletonCard />}>
          {route.tab === "home" && <HomePage />}
          {route.tab === "fact-check" && <FactCheckerPage route={route} />}
          {route.tab === "players" && <PlayersPage route={route} />}
          {route.tab === "statsguru" && <StatsguruPage route={route} />}
          {route.tab === "matches" && <MatchesPage route={route} />}
          {route.tab === "compare" && <ComparePage route={route} />}
          {route.tab === "teams" && <TeamsPage route={route} />}
          {route.tab === "impact" && <ImpactPage route={route} />}
          {route.tab === "war-room" && <WarRoomPage route={route} />}
          {route.tab === "matchup" && <MatchupPage route={route} />}
          {route.tab === "grounds" && <GroundsPage route={route} />}
          {route.tab === "win-prob" && <WinProbPage route={route} />}
          {/* Keyed by query so a deep link (e.g. "Optimize Entry Point" on a profile) re-seeds the lab. */}
          {route.tab === "simulator" && <SimulatorPage key={route.query.toString()} route={route} />}
          {route.tab === "moneyball" && <MoneyballPage route={route} />}
        </Suspense>
        </div>
      </main>
      <Footer />
    </div></PreferencesProvider>
  );
}
