"use client";

import { LazyMotion, MotionConfig, domAnimation } from "motion/react";
import { useEffect, type ReactNode } from "react";
import { Toaster } from "sonner";
import { duration, ease } from "@/lib/motion";
import { usePrefs } from "@/lib/prefs";

export function Providers({ children }: { children: ReactNode }) {
  const [prefs] = usePrefs();
  useEffect(() => {
    const sync = () => document.documentElement.toggleAttribute("data-hidden", document.hidden);
    document.addEventListener("visibilitychange", sync);
    return () => document.removeEventListener("visibilitychange", sync);
  }, []);
  const reducedMotion = prefs.motion === "system" ? "user" : prefs.motion === "reduced" ? "always" : "never";
  return (
    <LazyMotion features={domAnimation} strict>
      <MotionConfig reducedMotion={reducedMotion} transition={{ duration: duration.base, ease: ease.calm }}>
        {children}
        <Toaster
          position="top-center"
          theme={prefs.theme === "night" ? "dark" : "light"}
          toastOptions={{
            style: { background: "var(--card)", color: "var(--text)", border: "1px solid var(--line)", borderRadius: 16 },
            actionButtonStyle: { background: "var(--accent)", color: "var(--on-accent)", height: 36, padding: "0 14px" },
          }}
        />
      </MotionConfig>
    </LazyMotion>
  );
}
