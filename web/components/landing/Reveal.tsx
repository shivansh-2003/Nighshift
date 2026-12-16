"use client";

import { m } from "motion/react";
import type { ReactNode } from "react";
import { duration, ease } from "@/lib/motion";

export function Reveal({ children, delay = 0, className }: { children: ReactNode; delay?: number; className?: string }) {
  return (
    <m.div className={className} initial={{ opacity: 0, y: 24 }} whileInView={{ opacity: 1, y: 0 }} viewport={{ once: true, amount: 0.3 }} transition={{ duration: duration.story, ease: ease.calm, delay }}>
      {children}
    </m.div>
  );
}
