import { useCallback, useEffect, useRef, useState } from "react";

export interface AsyncState<T> {
  data: T | null;
  error: unknown;
  loading: boolean;
  reload: () => void;
}

const sessionCache = new Map<string, { data: unknown; expires: number }>();
const sessionRequests = new Map<string, Promise<unknown>>();
const sessionKeys = new Set(["meta-filters", "featured", "moneyball-squads", "flagship-moneyball-war", "front-page-match"]);
const analyticalKeys = /^(?:scorecard:|match-impact:|match-archive:|team:|compare:|matchup:|savant-bat\b|savant-bowl\b|recent\b|model-metrics$|sim-squads:|war-highlights$|player-profile:|player-scouting:|historical-war$)/;

/**
 * Runs `fn` whenever `key` changes, aborting the previous request.
 * `key` is a serialized form of the inputs, so callers don't juggle dependency arrays.
 * Pass `enabled = false` to hold off (e.g. until a required id is chosen).
 */
export function useAsync<T>(fn: (signal: AbortSignal) => Promise<T>, key: string, enabled = true,
  cacheTtlMs = key === "health" ? 60_000 : sessionKeys.has(key) ? Infinity : analyticalKeys.test(key) ? 15 * 60_000 : 0): AsyncState<T> {
  function readCache() {
    const entry = cacheTtlMs ? sessionCache.get(key) : undefined;
    return entry && entry.expires > Date.now() ? entry.data as T : null;
  }
  const [data, setData] = useState<T | null>(() => enabled ? readCache() : null);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState<boolean>(enabled && data === null);
  const [nonce, setNonce] = useState(0);
  const fnRef = useRef(fn);
  fnRef.current = fn;

  useEffect(() => {
    if (!enabled) {
      setLoading(false);
      return;
    }
    const cached = readCache();
    setError(null);
    if (cached !== null) {
      setData(cached);
      setLoading(false);
      return;
    }
    const ctrl = new AbortController();
    setLoading(true);
    const fetch = fnRef.current;
    let request: Promise<T>;
    if (cacheTtlMs) {
      const running = sessionRequests.get(key) as Promise<T> | undefined;
      request = running ?? Promise.resolve().then(() => fetch(new AbortController().signal)).then(value => {
        const now = Date.now();
        for (const [cachedKey, entry] of sessionCache) {
          if (entry.expires <= now) sessionCache.delete(cachedKey);
        }
        sessionCache.set(key, { data: value, expires: now + cacheTtlMs });
        return value;
      }).finally(() => sessionRequests.delete(key));
      sessionRequests.set(key, request);
    } else {
      request = Promise.resolve().then(() => {
        ctrl.signal.throwIfAborted();
        return fetch(ctrl.signal);
      });
    }
    request.then((d) => {
        if (!ctrl.signal.aborted) {
          setData(d);
          setLoading(false);
        }
      })
      .catch((e: unknown) => {
        if (ctrl.signal.aborted || (e instanceof DOMException && e.name === "AbortError")) return;
        setError(e);
        setLoading(false);
      });
    return () => ctrl.abort();
  }, [key, enabled, nonce, cacheTtlMs]);

  const reload = useCallback(() => {
    if (cacheTtlMs) sessionCache.delete(key);
    setNonce(n => n + 1);
  }, [key, cacheTtlMs]);
  return { data, error, loading, reload };
}

export function useDebounced<T>(value: T, ms = 220): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

export function useClickOutside(ref: React.RefObject<HTMLElement | null>, onOutside: () => void) {
  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) onOutside();
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, [ref, onOutside]);
}

/** Runs one request at a time; a new run aborts the one in flight. */
export function useRunner<T>() {
  const [state, setState] = useState<{ data: T | null; error: unknown; loading: boolean }>({ data: null, error: null, loading: false });
  const ctrl = useRef<AbortController | null>(null);
  useEffect(() => () => ctrl.current?.abort(), []);
  const run = useCallback((fn: (signal: AbortSignal) => Promise<T>) => {
    ctrl.current?.abort();
    const c = new AbortController();
    ctrl.current = c;
    setState((s) => ({ ...s, loading: true, error: null }));
    fn(c.signal).then(
      (data) => !c.signal.aborted && setState({ data, error: null, loading: false }),
      (error) => !c.signal.aborted && setState((s) => ({ data: s.data, error, loading: false })),
    );
  }, []);
  return { ...state, run };
}
