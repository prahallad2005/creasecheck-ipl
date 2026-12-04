import { useEffect, useRef, useState } from "react";
import { Activity, Archive, FlaskConical, Gavel, House, Play, ScanSearch, Search, SlidersHorizontal } from "lucide-react";
import { api } from "../lib/api";
import { fmtInt } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { HUBS, href, hubOf, type HubKey, type TabKey } from "../lib/router";
import { CommandPalette } from "./CommandPalette";
import PreferencesDrawer from "./PreferencesDrawer";
import { cx } from "./ui";

const workspaceIcons = { home: House, archive: Archive, lab: FlaskConical, market: Gavel, simulator: Play, desk: ScanSearch } satisfies Record<HubKey, typeof House>;

function CoveragePill() {
  const health = useAsync(api.health, "health");
  useEffect(() => {
    if (!health.error) return;
    const timer = window.setInterval(health.reload, 8000);
    return () => window.clearInterval(timer);
  }, [health.error, health.reload]);

  const manifest = health.data?.manifest;
  const seasons = manifest?.seasons ?? [];
  const years = seasons.length ? `${Math.min(...seasons)}–${Math.max(...seasons)}` : "";
  const live = !health.error && health.data?.database_ready === true && Boolean(manifest);
  const modelsPending = live && !health.data?.models_ready;
  let label = "Checking coverage…";
  let detail: string | undefined;
  if (health.error) label = "API starting…";
  else if (health.data && !health.data.database_ready) label = "Database not built";
  else if (manifest) {
    label = `${fmtInt(manifest.total_matches)} matches${years ? ` · ${years}` : ""}`;
    detail = `${fmtInt(manifest.total_deliveries)} deliveries · ${fmtInt(manifest.total_players)} players · ${fmtInt(manifest.total_grounds)} grounds · Bowling style known for ${manifest.bowling_style_delivery_coverage_pct}% of balls`;
  } else if (health.data) label = "Coverage unavailable";

  const coverage = modelsPending ? `${label} · Models training` : label;
  return (
    <span
      role="status"
      title={detail ? `${coverage} · ${detail}` : coverage}
      className={cx("inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md px-1.5 text-[11px] font-semibold xl:border xl:px-2", live && !modelsPending ? "border-up/20 text-up" : "border-amber/25 text-amber")}
    >
      <span aria-hidden="true" className={cx("size-2 shrink-0 rounded-full", live && !modelsPending ? "bg-up" : "bg-amber", (!health.data || modelsPending) && "motion-safe:animate-pulse")} />
      <span className="sr-only xl:not-sr-only xl:whitespace-nowrap">{coverage}</span>
    </span>
  );
}

function revealCurrent(nav: HTMLElement | null) {
  const current = nav?.querySelector<HTMLElement>("[aria-current]");
  if (!nav || !current) return;
  const viewport = nav.getBoundingClientRect();
  const link = current.getBoundingClientRect();
  const right = viewport.right - 12;
  if (link.left < viewport.left) nav.scrollLeft += link.left - viewport.left;
  else if (link.right > right) nav.scrollLeft += link.right - right;
}

export function TopBar({ tab }: { tab: TabKey }) {
  const [customizing, setCustomizing] = useState(false);
  const [searching, setSearching] = useState(false);
  const headerRef = useRef<HTMLElement>(null);
  const workspaceRef = useRef<HTMLElement>(null);
  const viewsRef = useRef<HTMLElement>(null);
  const hub = hubOf(tab);
  const subRoutes = hub.key === "archive" || hub.key === "lab" ? hub.routes : null;

  useEffect(() => {
    const header = headerRef.current;
    if (!header) return;
    const update = () => document.documentElement.style.setProperty("--header-h", `${header.offsetHeight}px`);
    update();
    const observer = new ResizeObserver(update);
    observer.observe(header);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    revealCurrent(workspaceRef.current);
    revealCurrent(viewsRef.current);
  }, [tab]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.isComposing || customizing) return;
      const shortcut = (event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k";
      const editable = event.target instanceof HTMLElement && (
        event.target.isContentEditable || Boolean(event.target.closest("input, textarea, select, [role='textbox']"))
      );
      const slash = event.key === "/" && !editable && !event.ctrlKey && !event.metaKey && !event.altKey;
      if (!shortcut && (!slash || searching)) return;
      event.preventDefault();
      setSearching(true);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [customizing, searching]);

  return (
    <header ref={headerRef} className="sticky top-0 z-40 bg-chalk shadow-[0_2px_6px_-4px_#10242140]">
      <div className="h-[52px] border-b border-hair">
        <div className="mx-auto flex h-full max-w-[1320px] items-center gap-2 px-3 sm:gap-4 sm:px-6">
          <a href={href("home")} aria-label="CreaseCheck home" className="flex shrink-0 items-center gap-2">
            <span aria-hidden="true" className="brand-mark flex size-8 items-center justify-center rounded-md bg-night">
              <span className="flex -skew-x-6 gap-[3px]">
                <span className="h-4 w-[3px] rounded-sm bg-chalk" />
                <span className="h-4 w-[3px] rounded-sm bg-chalk" />
                <span className="h-4 w-[3px] rounded-sm bg-mint" />
              </span>
            </span>
            <span aria-hidden="true" className="text-lg font-extrabold tracking-[-.065em] text-ink sm:text-xl">
              Crease<span className="text-turf">Check</span>
            </span>
          </a>
          <div className="hidden h-full min-w-0 flex-1 md:block">
            <nav ref={workspaceRef} aria-label="Desktop workspaces" className="no-scrollbar h-full overflow-x-auto">
              <ul className="flex h-full min-w-max items-stretch gap-0.5 lg:gap-2">
                {HUBS.map(workspace => {
                  const active = workspace.key === hub.key;
                  const landing = workspace.routes[0].tab;
                  return (
                    <li key={workspace.key} className="flex">
                      <a
                        href={href(landing)}
                        aria-current={active ? (tab === landing ? "page" : "location") : undefined}
                        className={cx("relative flex items-center whitespace-nowrap px-2 text-xs font-semibold hover:text-turf focus-visible:outline-offset-[-3px] sm:px-3 lg:text-sm", active ? "text-turf-strong after:absolute after:inset-x-2 after:bottom-0 after:h-0.5 after:bg-turf sm:after:inset-x-3" : "text-ink-soft")}
                      >
                        {workspace.label}
                      </a>
                    </li>
                  );
                })}
              </ul>
            </nav>
          </div>
          <div className="ml-auto flex shrink-0 items-center gap-1 sm:gap-2">
            <button
              type="button"
              className="flex h-8 items-center gap-2 rounded-md border border-hair bg-paper px-2 text-xs font-semibold text-ink-soft hover:border-turf hover:text-turf"
              aria-label="Ask or Search"
              aria-haspopup="dialog"
              aria-keyshortcuts="Control+k Meta+k /"
              title="Ask or Search (Ctrl+K or /)"
              onClick={() => setSearching(true)}
            >
              <Search size={15} aria-hidden="true" />
              <span className="hidden whitespace-nowrap lg:inline">Ask or Search…</span>
              <kbd aria-hidden="true" className="num hidden rounded border border-hair bg-chalk px-1 text-[10px] text-muted lg:inline">Ctrl+K</kbd>
            </button>
            <CoveragePill />
            <button type="button" className="flex size-8 items-center justify-center rounded-md border border-hair bg-paper text-ink-soft hover:border-turf hover:text-turf" title="Customize" aria-label="Customize" aria-haspopup="dialog" onClick={() => setCustomizing(true)}>
              <SlidersHorizontal size={15} aria-hidden="true" />
            </button>
          </div>
        </div>
      </div>
      <nav aria-label="Mobile workspaces" className="grid grid-cols-6 border-b border-hair bg-paper md:hidden">
        {HUBS.map(workspace => {
          const active = workspace.key === hub.key;
          const landing = workspace.routes[0].tab;
          const Icon = workspaceIcons[workspace.key];
          return <a key={workspace.key} href={href(landing)} aria-current={active ? tab === landing ? "page" : "location" : undefined}
            className={cx("flex min-w-0 flex-col items-center justify-center gap-0.5 border-b-2 py-1.5 text-[10px] font-bold leading-tight", active ? "border-turf bg-turf-soft text-turf-strong" : "border-transparent text-ink-soft hover:bg-chalk")}>
            <Icon size={16} aria-hidden="true" />{workspace.label}
          </a>;
        })}
      </nav>
      {subRoutes && (
        <div className="h-9 border-b border-hair bg-grid">
          <div className="relative mx-auto h-full max-w-[1320px] after:pointer-events-none after:absolute after:inset-y-0 after:right-0 after:w-6 after:bg-linear-to-l after:from-grid sm:after:hidden">
            <nav ref={viewsRef} aria-label={`${hub.label} views`} className="no-scrollbar h-full overflow-x-auto px-3 sm:px-6">
              <ul className="flex h-full min-w-max items-center gap-1 pr-6 sm:pr-0">
                {subRoutes.map(route => (
                  <li key={route.tab}>
                    <a
                      href={href(route.tab)}
                      aria-current={tab === route.tab ? "page" : undefined}
                      className={cx("inline-flex h-6 items-center whitespace-nowrap rounded-md px-2.5 text-xs font-semibold", tab === route.tab ? "bg-night text-chalk" : "text-ink-soft hover:bg-paper hover:text-turf")}
                    >
                      {route.label}
                    </a>
                  </li>
                ))}
              </ul>
            </nav>
          </div>
        </div>
      )}
      {searching && <CommandPalette onClose={() => setSearching(false)} />}
      {customizing && <PreferencesDrawer onClose={() => setCustomizing(false)} />}
    </header>
  );
}

export function Footer() {
  return (
    <footer className="mx-auto mt-16 max-w-[1320px] border-t border-hair px-4 py-6 text-xs text-muted sm:px-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="inline-flex items-center gap-1.5">
          <Activity size={13} /> Built on Cricsheet IPL ball-by-ball data. Every number is computed from the unified DuckDB directory.
        </span>
        <span>Claims carry sample sizes and p-values for a reason.</span>
      </div>
    </footer>
  );
}
