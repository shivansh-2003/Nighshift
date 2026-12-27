"use client";

import { useCallback, useEffect, useState, useSyncExternalStore } from "react";
import { get } from "./api";

/** GET a resource; `reload()` re-fetches. REST is the source of truth for every screen. */
export function useResource<T>(path: string | null) {
  const [data, setData] = useState<T | undefined>();
  const [error, setError] = useState<Error | undefined>();
  const reload = useCallback(async () => {
    if (!path) return;
    try {
      setData(await get<T>(path));
      setError(undefined);
    } catch (e) {
      setError(e as Error);
    }
  }, [path]);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- fetching on mount is the point
    void reload();
  }, [reload]);
  return { data, error, reload, setData };
}

const listeners = new Set<() => void>();
let source: EventSource | null = null;

/** Calls `onChange` whenever any of the user's journeys change (another tab, voice, the calling service).
 *  All subscribers share one connection. */
export function useJourneyStream(onChange: () => void) {
  useEffect(() => {
    listeners.add(onChange);
    if (!source) {
      source = new EventSource("/api/v1/journeys/stream");
      // Re-fetch on every (re)connect too: a change can land before the stream is listening.
      source.onopen = source.onmessage = () => listeners.forEach((l) => l());
    } else {
      onChange();
    }
    return () => {
      listeners.delete(onChange);
      if (!listeners.size) {
        source?.close();
        source = null;
      }
    };
  }, [onChange]);
}

/** The current time, ticking once a second. */
export function useNow(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  return now;
}

/** Calls `fn` now, every `ms`, and as soon as the page is looked at again (browsers slow down hidden pages). */
export function usePolling(fn: () => Promise<void>, ms: number, on = true) {
  useEffect(() => {
    if (!on) return;
    const visible = () => { if (!document.hidden) void fn(); };
    void fn();
    const timer = setInterval(fn, ms);
    document.addEventListener("visibilitychange", visible);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", visible);
    };
  }, [fn, ms, on]);
}

// Another link opened in the same tab changes only the #. Start over, so nothing from the first one stays on screen.
const onHashChange = () => {
  const restart = () => window.location.reload();
  window.addEventListener("hashchange", restart);
  return () => window.removeEventListener("hashchange", restart);
};

/** The secret after the # of a contact's link, which browsers never send to a server. Undefined until the page loads. */
export function useLinkToken(): string | undefined {
  return useSyncExternalStore<string | undefined>(onHashChange, () => window.location.hash.slice(1), () => undefined);
}
