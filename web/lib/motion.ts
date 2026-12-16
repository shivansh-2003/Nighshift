// Motion tokens (docs/design.md §7.1). CSS and Motion share these numbers.
import type { Transition } from "motion/react";

export const duration = { instant: 0.09, fast: 0.16, base: 0.24, slow: 0.4, story: 0.8 } as const;
export const ease = { calm: [0.22, 1, 0.36, 1], exit: [0.4, 0, 1, 1], inOut: [0.65, 0, 0.35, 1] } as const;
export const spring = {
  snappy: { type: "spring", stiffness: 500, damping: 34, mass: 0.8 } satisfies Transition,
  calm: { type: "spring", stiffness: 260, damping: 30 } satisfies Transition,
  soft: { type: "spring", stiffness: 120, damping: 20 } satisfies Transition,
};
export const stagger = { list: 0.04, words: 0.06, steps: 0.12 } as const;

export const fadeRise = {
  initial: { opacity: 0, y: 8 },
  animate: { opacity: 1, y: 0 },
  transition: { duration: duration.base, ease: ease.calm },
};
