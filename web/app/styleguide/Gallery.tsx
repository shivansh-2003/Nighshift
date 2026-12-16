"use client";

import { JourneyThread } from "@/components/journey/JourneyThread";
import { Button, Card, ErrorText, Field, inputClass, Skeleton, StatusBadge, type ButtonVariant } from "@/components/ui";
import { CompanionOrb, type OrbState } from "@/components/voice/CompanionOrb";
import { usePrefs } from "@/lib/prefs";

const COLOURS = ["bg", "surface", "card", "line", "text", "muted", "subtle", "accent", "confirmed", "safe", "warn", "info", "danger", "sos"];
const BEADS = ["confirmed_safe", "in_progress", "pending", "no_answer", "unreachable", "failed", "uncertain", "skipped"] as const;

export function Gallery() {
  const [{ theme }, setPrefs] = usePrefs();
  return (
    <main className="mx-auto max-w-[720px] space-y-6 p-5">
      <Button variant="secondary" onClick={() => setPrefs({ theme: theme === "night" ? "daybreak" : "night" })}>Theme: {theme}</Button>
      <Card title="Colours">
        <div className="grid grid-cols-4 gap-3 text-xs">
          {COLOURS.map((c) => (
            <div key={c}><div className="h-12 rounded-sm ring-1 ring-line" style={{ background: `var(--${c})` }} />{c}</div>
          ))}
        </div>
      </Card>
      <Card title="Buttons">
        <div className="flex flex-wrap gap-2">
          {(["primary", "secondary", "ghost", "confirm", "danger"] as ButtonVariant[]).map((v) => <Button key={v} variant={v}>{v}</Button>)}
          <Button disabled>disabled</Button>
        </div>
      </Card>
      <Card title="Statuses">
        <div className="flex flex-wrap gap-2">
          {["draft", "scheduled", "active", "escalated", "completed", "cancelled"].map((s) => <StatusBadge key={s} status={s} />)}
        </div>
      </Card>
      <Card title="Inputs">
        <Field label="Label" hint="A hint"><input className={inputClass} placeholder="Placeholder" /></Field>
        <div className="mt-3"><ErrorText error="Something went wrong." /></div>
        <Skeleton className="mt-3 h-10" />
      </Card>
      <Card title="Check-in beads">
        <JourneyThread origin="Office" destination="Home" tz="Asia/Kolkata" checkins={BEADS.map((status, i) => ({ id: status, seq: i + 1, status, attempt: 0, due_at: "2026-12-16T16:00:00Z", outcome_at: null }))} />
      </Card>
      <Card title="Orb">
        <div className="flex flex-wrap gap-4">
          {(["idle", "connecting", "listening", "thinking", "speaking", "error"] as OrbState[]).map((s) => (
            <figure key={s} className="text-center text-sm"><CompanionOrb state={s} size={96} />{s}</figure>
          ))}
        </div>
      </Card>
    </main>
  );
}
