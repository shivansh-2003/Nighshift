"use client";

import { useCallback, useSyncExternalStore } from "react";

// Per-device appearance and safety-control preferences. Kept in localStorage, not on the account.
export type Prefs = { theme: "night" | "daybreak"; motion: "system" | "reduced" | "full"; sos: "hold" | "tap" };
const DEFAULTS: Prefs = { theme: "night", motion: "system", sos: "hold" };
export const PREFS_KEY = "ns-prefs";

const listeners = new Set<() => void>();
let cache: { raw: string | null; value: Prefs } = { raw: null, value: DEFAULTS };

function read(): Prefs {
  const raw = localStorage.getItem(PREFS_KEY);
  if (raw !== cache.raw) {
    try {
      cache = { raw, value: { ...DEFAULTS, ...JSON.parse(raw ?? "{}") } };
    } catch {
      cache = { raw, value: DEFAULTS };
    }
  }
  return cache.value;
}

export function usePrefs() {
  const prefs = useSyncExternalStore(
    (onChange) => {
      listeners.add(onChange);
      return () => listeners.delete(onChange);
    },
    read,
    () => DEFAULTS,
  );
  const setPrefs = useCallback((patch: Partial<Prefs>) => {
    const next = { ...read(), ...patch };
    localStorage.setItem(PREFS_KEY, JSON.stringify(next));
    document.documentElement.dataset.theme = next.theme;
    document.documentElement.dataset.motion = next.motion;
    listeners.forEach((l) => l());
  }, []);
  return [prefs, setPrefs] as const;
}

/** Runs before first paint so the chosen theme never flashes. */
export const PREFS_SCRIPT = `try{var p=JSON.parse(localStorage.getItem("${PREFS_KEY}")||"{}"),d=document.documentElement;d.dataset.theme=p.theme||"night";d.dataset.motion=p.motion||"system"}catch(e){}`;
