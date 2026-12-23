import { useCallback, useEffect, useState, useSyncExternalStore } from "react";

/** Loads data for a page; `reload` re-runs it. Stale responses from earlier runs are dropped. */
const lastLoaded = new Map<string, unknown>();

/** `cacheKey`: show what was loaded last time at once, and refresh it behind. */
export function useResource<T>(load: () => Promise<T>, deps: unknown[], cacheKey?: string) {
  const [state, setState] = useState<{ data: T | null; error: unknown; loading: boolean }>({
    data: cacheKey ? ((lastLoaded.get(cacheKey) as T | undefined) ?? null) : null,
    error: null,
    loading: true,
  });
  const [version, setVersion] = useState(0);
  useEffect(() => {
    let live = true;
    setState((s) => ({ ...s, loading: true, error: null }));
    load().then(
      (data) => {
        if (cacheKey) lastLoaded.set(cacheKey, data);
        if (live) setState({ data, error: null, loading: false });
      },
      (error) => live && setState((s) => ({ data: s.data, error, loading: false })),
    );
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, version]);
  const reload = useCallback(() => setVersion((v) => v + 1), []);
  return { ...state, reload };
}

const subscribe = (callback: () => void) => {
  window.addEventListener("hashchange", callback);
  return () => window.removeEventListener("hashchange", callback);
};

/** Hash routes: "#/review", "#/conversations/<id>". Returns the path without "#". */
export function useRoute(): string {
  return useSyncExternalStore(subscribe, () => location.hash.slice(1) || "/");
}

export const navigate = (path: string) => {
  location.hash = path;
};
