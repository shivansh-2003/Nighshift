import { Check, MapPin, PhoneCall, UserRoundCheck } from "lucide-react";
import Link from "next/link";
import { Wordmark } from "@/components/brand";
import { Hero } from "@/components/landing/Hero";
import { Reveal } from "@/components/landing/Reveal";
import { SentenceDemo } from "@/components/landing/SentenceDemo";
import { SmoothScroll } from "@/components/landing/SmoothScroll";
import { Stars } from "@/components/landing/Stars";
import { buttonClass } from "@/components/ui";

const STEPS = [
  [MapPin, "Say where you're going", "One sentence by voice, or a short form. You tap to start."],
  [PhoneCall, "NightShift calls to check on you", "As often as you chose, until you're home."],
  [UserRoundCheck, "Miss a check-in, and your contact is told", "Only the person you picked for this journey."],
] as const;

const NEVER = [
  "Claim help is coming unless it is.",
  "Treat a route change as danger.",
  "Share your location without your say-so.",
  "Make a change you can't undo without asking you first.",
];

const FAQ = [
  ["What if I'm in danger right now?", "Call 112 first. NightShift is not an emergency service."],
  ["Does it work today?", "You can set up, follow and change journeys. The service that places check-in calls and alerts contacts is still being built."],
  ["Can it start a journey just because I said yes?", "No. A journey starts only when you tap Start journey."],
  ["Which languages does it speak?", "English."],
];

export default function Landing() {
  return (
    <div className="overflow-x-clip">
      <SmoothScroll />
      <div className="relative bg-[image:var(--sky)]">
        <Stars />
        <header className="relative mx-auto flex max-w-[1200px] items-center justify-between px-5 py-4">
          <Link href="/"><Wordmark /></Link>
          <nav className="flex items-center gap-1">
            <Link href="/safety" className={buttonClass("ghost")}>Safety</Link>
            <Link href="/sign-in" className={buttonClass("secondary")}>Sign in</Link>
          </nav>
        </header>
        <div className="relative"><Hero /></div>
      </div>

      <main className="mx-auto max-w-[1200px] space-y-32 px-5 py-24">
        <Reveal>
          <p className="mx-auto max-w-3xl text-center font-display text-[clamp(28px,4vw,48px)] leading-tight">
            Sharing your location only helps if someone&apos;s watching. NightShift checks in, so nobody has to.
          </p>
        </Reveal>

        <section aria-labelledby="how">
          <h2 id="how" className="font-display text-[clamp(32px,4.5vw,56px)] leading-tight">How it works</h2>
          <ol className="mt-10 grid gap-4 md:grid-cols-3">
            {STEPS.map(([Icon, title, text], i) => (
              <li key={title}>
                <Reveal delay={i * 0.12} className="elevated h-full rounded-xl bg-surface p-6 ring-1 ring-line">
                  <Icon size={28} strokeWidth={1.75} className="text-accent" aria-hidden="true" />
                  <p className="mt-6 font-mono text-sm text-subtle">Step {i + 1}</p>
                  <h3 className="mt-1 text-xl font-semibold">{title}</h3>
                  <p className="mt-2 text-muted">{text}</p>
                </Reveal>
              </li>
            ))}
          </ol>
        </section>

        <section aria-labelledby="one">
          <h2 id="one" className="mb-10 font-display text-[clamp(32px,4.5vw,56px)] leading-tight">Plans change. Say it once.</h2>
          <SentenceDemo />
        </section>

        <section aria-labelledby="never" className="grid gap-8 md:grid-cols-2">
          <h2 id="never" className="font-display text-[clamp(32px,4.5vw,56px)] leading-tight">What we never do</h2>
          <ul className="space-y-4 text-lg">
            {NEVER.map((n) => (
              <li key={n} className="flex gap-3 border-b border-line pb-4">
                <Check className="shrink-0 text-confirmed" aria-hidden="true" /> {n}
              </li>
            ))}
          </ul>
        </section>

        <section aria-labelledby="faq" className="mx-auto max-w-2xl">
          <h2 id="faq" className="mb-6 font-display text-[clamp(32px,4.5vw,56px)] leading-tight">Questions</h2>
          {FAQ.map(([q, a]) => (
            <details key={q} className="border-b border-line">
              <summary className="min-h-14 cursor-pointer py-4 text-lg font-medium">{q}</summary>
              <p className="pb-4 text-muted">{a}</p>
            </details>
          ))}
        </section>
      </main>

      {/* The sky resolves into dawn behind the final call to action. Fixed colours: it looks the same in both themes. */}
      <section className="bg-[linear-gradient(180deg,transparent_0%,#6b3a55_55%,#f4d58d_130%)] px-5 pt-24 pb-10 text-center">
        <Reveal>
          <p className="font-display text-[clamp(36px,6vw,72px)] leading-tight">Get home. We&apos;ll check in.</p>
          <Link href="/sign-up" className={`${buttonClass("primary", "lg")} mt-8`}>Create your account</Link>
        </Reveal>
        <footer className="mt-24 flex flex-wrap justify-center gap-x-6 gap-y-2 text-sm font-medium text-[#1a0f1f]">
          <Link href="/safety">Safety and privacy</Link>
          <a href="tel:112">In immediate danger? Call 112.</a>
        </footer>
      </section>
    </div>
  );
}
