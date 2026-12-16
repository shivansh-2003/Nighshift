"use client";

import { m } from "motion/react";
import { MessageSquareQuote } from "lucide-react";
import type { JourneyDetail } from "@/lib/api";
import { dateTime, time } from "@/lib/format";
import { stagger } from "@/lib/motion";

// How sure we are is shown by icon and text style, not colour alone (design.md §3.3).
const PROVENANCE: Record<string, { name: string; text: string; dot: React.ReactNode }> = {
  user_confirmed: { name: "You confirmed", text: "", dot: <span className="size-2.5 rounded-full bg-text" /> },
  system_generated: { name: "NightShift", text: "text-muted", dot: <span className="size-2 bg-subtle" /> },
  user_reported: { name: "You reported", text: "italic", dot: <MessageSquareQuote size={16} className="text-accent" /> },
  estimated_or_unavailable: { name: "Estimated", text: "italic text-muted", dot: <span className="size-3 rounded-full border border-dashed border-subtle" /> },
};

const ACTOR: Record<string, string> = {
  traveller_web: "Web",
  traveller_voice_web: "Voice",
  traveller_voice_call: "Call",
  system: "System",
  calling_service: "Call",
};

export function EventTimeline({ events, tz }: { events: JourneyDetail["events"]; tz: string }) {
  return (
    <ol className="relative">
      {[...events].reverse().map((e, i) => {
        const p = PROVENANCE[e.provenance] ?? PROVENANCE.system_generated;
        return (
          <m.li
            key={e.id}
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ delay: Math.min(i, 8) * stagger.list }}
            className="relative flex gap-3 pb-5 last:pb-0"
          >
            <span className="absolute top-5 bottom-0 left-[9px] w-px bg-line" />
            <span className="mt-1 flex size-5 shrink-0 items-center justify-center" aria-hidden="true">{p.dot}</span>
            <div className="min-w-0">
              <p className={p.text}>{e.summary}</p>
              <p className="text-[13px] text-subtle">
                <time dateTime={e.occurred_at} title={dateTime(e.occurred_at, tz)}>{time(e.occurred_at, tz)}</time>
                {" · "}{p.name}{" · "}{ACTOR[e.actor] ?? e.actor}
              </p>
            </div>
          </m.li>
        );
      })}
    </ol>
  );
}
