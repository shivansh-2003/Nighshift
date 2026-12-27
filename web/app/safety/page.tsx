import type { Metadata } from "next";
import Link from "next/link";
import { Wordmark } from "@/components/brand";
import { Card } from "@/components/ui";

export const metadata: Metadata = { title: "Safety and privacy · NightShift" };

const SECTIONS = [
  ["In an emergency", "Call 112. NightShift is not an emergency service and never claims that help has been sent."],
  ["What works today", "You can save contacts, set up journeys, follow them and change them. Placing check-in calls and alerting contacts is still being built."],
  ["Starting and changing", "A journey starts only when you tap Start journey. Changes to who is contacted, where you're going or how often you're called wait for your confirmation."],
  ["Location", "Sharing your last known location is your choice, per journey and per contact. A contact sees it only during an alert. Only the latest position is kept, and it's deleted a day after the journey ends."],
  ["Voice", "When you use voice, your speech is processed by third-party speech and AI services. Every voice action also has a typed way to do it."],
];

export default function Safety() {
  return (
    <main className="mx-auto max-w-[720px] space-y-6 px-5 py-8">
      <Link href="/"><Wordmark /></Link>
      <h1 className="font-display text-[clamp(32px,4.5vw,56px)] leading-tight">Safety and privacy</h1>
      {SECTIONS.map(([title, text]) => (
        <Card key={title} title={title}><p className="text-muted">{text}</p></Card>
      ))}
    </main>
  );
}
