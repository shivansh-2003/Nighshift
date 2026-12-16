"use client";

import { m, useInView, useReducedMotion } from "motion/react";
import { Pause, Play } from "lucide-react";
import { useEffect, useRef, useState } from "react";

const WORDS = "Give me 20 more minutes, and if I don't answer, call my sister.".split(" ");
const WORD_MS = 350; // about speech pace
const ETA_AT = 5;
const DONE = WORDS.length;

/** One sentence, two changes: one applies at once, one waits for confirmation. Has a pause control. */
export function SentenceDemo() {
  const ref = useRef<HTMLDivElement>(null);
  const visible = useInView(ref, { amount: 0.4 });
  const reduced = useReducedMotion();
  const [step, setStep] = useState(0);
  const [paused, setPaused] = useState(false);
  useEffect(() => {
    if (!visible || paused || reduced) return;
    const timer = setTimeout(() => setStep((s) => (s >= DONE ? 0 : s + 1)), step >= DONE ? 3000 : WORD_MS);
    return () => clearTimeout(timer);
  }, [step, visible, paused, reduced]);
  const shown = reduced ? DONE : step;
  const eta = shown >= ETA_AT;
  const contact = shown >= DONE;
  return (
    <div ref={ref} className="grid gap-6 lg:grid-cols-2 lg:items-center">
      <div>
        <p className="font-display text-3xl leading-snug" aria-label={WORDS.join(" ")}>
          {WORDS.map((w, i) => (
            <span key={i} aria-hidden="true" className={`transition-opacity ${i < shown ? "opacity-100" : "opacity-20"}`}>{w} </span>
          ))}
        </p>
        {!reduced && (
          <button type="button" onClick={() => setPaused((p) => !p)} className="mt-4 inline-flex min-h-12 items-center gap-2 text-muted hover:text-text">
            {paused ? <Play size={18} aria-hidden="true" /> : <Pause size={18} aria-hidden="true" />}
            {paused ? "Play" : "Pause"} demo
          </button>
        )}
      </div>
      <dl className="elevated space-y-3 rounded-xl bg-surface p-6 ring-1 ring-line">
        <div className="flex items-center justify-between">
          <dt className="text-subtle">Arrive by</dt>
          <dd className="font-mono text-xl">
            <m.span key={String(eta)} className="inline-block" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }}>
              {eta ? "11:00 PM" : "10:40 PM"}
            </m.span>
            {eta && <span className="ml-2 text-sm text-safe">applied</span>}
          </dd>
        </div>
        <div className={`flex items-center justify-between rounded-sm border border-dashed p-2 ${contact ? "border-confirmed" : "border-transparent"}`}>
          <dt className="text-subtle">If you don&apos;t answer</dt>
          <dd className="text-right font-medium">
            {contact ? "Sister" : "Mum"}
            {contact && <span className="block text-sm text-confirmed">needs your confirmation</span>}
          </dd>
        </div>
      </dl>
    </div>
  );
}
