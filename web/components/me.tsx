"use client";

import { createContext, useContext, type ReactNode } from "react";
import type { Profile } from "@/lib/api";
import { useResource } from "@/lib/hooks";

const MeContext = createContext<{ me: Profile; reload: () => Promise<void> } | null>(null);

/** Loads the signed-in traveller once for every page under (app). */
export function MeProvider({ children }: { children: ReactNode }) {
  const { data, reload } = useResource<Profile>("/me/profile");
  if (!data) return <div role="status" className="p-10 text-center text-muted">Loading…</div>;
  return <MeContext.Provider value={{ me: data, reload }}>{children}</MeContext.Provider>;
}

export function useMe() {
  const value = useContext(MeContext);
  if (!value) throw new Error("useMe outside MeProvider");
  return value;
}
