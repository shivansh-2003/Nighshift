"use client";

import Lenis from "lenis";
import { useReducedMotion } from "motion/react";
import { useEffect } from "react";
import { usePrefs } from "@/lib/prefs";

/** Landing page only; off under reduced motion. */
export function SmoothScroll() {
  const system = useReducedMotion();
  const [{ motion }] = usePrefs();
  const reduced = motion === "reduced" || (motion === "system" && system);
  useEffect(() => {
    if (reduced) return;
    const lenis = new Lenis({ autoRaf: true, anchors: true });
    return () => lenis.destroy();
  }, [reduced]);
  return null;
}
