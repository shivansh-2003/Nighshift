"use client";

import { m } from "motion/react";
import { Volume2, VolumeX } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { duration, ease, stagger } from "@/lib/motion";
import { CompanionOrb } from "../voice/CompanionOrb";
import { buttonClass } from "../ui";

const HEADLINE = "A safer journey starts with a check-in.";
const SAMPLE = "Hi Asha, it's NightShift. You expected to be home by ten forty. Are you okay?";

export function Hero() {
  const [playing, setPlaying] = useState(false);
  useEffect(() => () => window.speechSynthesis?.cancel(), []);
  function play() {
    const synth = window.speechSynthesis;
    if (!synth) return setPlaying((p) => !p); // no speech support: captions only
    if (playing) {
      synth.cancel();
      return setPlaying(false);
    }
    const utterance = new SpeechSynthesisUtterance(SAMPLE);
    utterance.onend = utterance.onerror = () => setPlaying(false);
    setPlaying(true);
    synth.speak(utterance);
  }
  return (
    <section className="mx-auto grid max-w-[1200px] items-center gap-12 px-5 pt-10 pb-24 lg:grid-cols-[1.2fr_1fr] lg:pt-20">
      <div>
        <h1 className="font-display text-[clamp(44px,5.6vw,72px)] font-medium leading-none tracking-[-0.02em]">
          {HEADLINE.split(" ").map((word, i) => (
            <m.span key={i} className="mr-[0.22em] inline-block" initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: i * stagger.words * 0.6, duration: duration.slow, ease: ease.calm }}>
              {word}
            </m.span>
          ))}
        </h1>
        <p className="mt-6 max-w-xl text-lg leading-7 text-muted">
          Tell NightShift where you&apos;re going. It calls to check on you, and lets your people know if you don&apos;t answer.
        </p>
        <div className="mt-8 flex flex-wrap gap-3">
          <Link href="/sign-up" className={buttonClass("primary", "lg")}>Start a journey</Link>
          <button type="button" onClick={play} className={buttonClass("secondary", "lg")}>
            {playing ? <VolumeX size={20} aria-hidden="true" /> : <Volume2 size={20} aria-hidden="true" />}
            {playing ? "Stop" : "Hear a check-in"}
          </button>
        </div>
        <p aria-live="polite" className="mt-4 min-h-12 max-w-md italic text-confirmed">{playing ? `“${SAMPLE}”` : ""}</p>
        <p className="text-[13px] text-subtle">
          Early build: phone calls and alerts to contacts aren&apos;t live yet. In immediate danger? <a href="tel:112" className="underline">Call 112</a>.
        </p>
      </div>
      <div className="flex flex-col items-center">
        <CompanionOrb state={playing ? "speaking" : "idle"} size={200} />
        <div className="elevated mt-2 w-full max-w-xs rounded-xl bg-surface p-5 shadow-glow" aria-label="Example of a live journey" role="img">
          <p className="text-[13px] text-subtle">On the way to</p>
          <p className="text-[28px] font-semibold">Home</p>
          <div className="mt-3 flex justify-between font-mono text-sm">
            <span>Arrive 10:40 PM</span>
            <span className="text-accent">Check-in 10:15</span>
          </div>
          <div className="mt-4 flex items-center">
            {["bg-confirmed", "bg-confirmed", "bg-accent", "border-2 border-night-500"].map((c, i) => (
              <span key={i} className="flex flex-1 items-center">
                <span className={`size-4 shrink-0 rounded-full ${c}`} />
                <span className="h-px flex-1 bg-line" />
              </span>
            ))}
          </div>
        </div>
      </div>
    </section>
  );
}
