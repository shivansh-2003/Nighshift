"use client";

import { useCallback, useEffect, useState } from "react";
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
