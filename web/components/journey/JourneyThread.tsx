import { AlertTriangle, Check, HelpCircle, MapPin, PhoneMissed, PhoneOff, Siren, WifiOff, type LucideIcon } from "lucide-react";
import type { JourneyDetail } from "@/lib/api";
import { label, time } from "@/lib/format";

type CheckIn = JourneyDetail["checkins"][number];

// One bead state per check-in status; outcomes are never merged (build spec §4.1).
const BEAD: Record<string, [string, LucideIcon | null]> = {
  pending: ["border-2 border-night-500 bg-bg", null],
  claimed: ["border-2 border-accent bg-bg", null],
  in_progress: ["bg-accent text-on-accent animate-ring-pulse", null],
  confirmed_safe: ["bg-confirmed text-bg", Check],
  help_requested: ["bg-sos text-white", Siren],
  no_answer: ["bg-warn text-bg animate-shake-twice", PhoneMissed],
  unreachable: ["bg-warn text-bg", WifiOff],
  failed: ["bg-warn text-bg", PhoneOff],
  uncertain: ["bg-warn text-bg", HelpCircle],
  skipped: ["border border-dashed border-night-500 opacity-50", null],
  superseded: ["border border-dashed border-night-500 opacity-50", null],
};

/** Origin → one bead per check-in → destination. Built from check-in statuses, never from GPS. */
export function JourneyThread({ origin, destination, checkins, tz }: { origin: string | null; destination: string | null; checkins: CheckIn[]; tz: string }) {
  const live = checkins.filter((c) => c.status !== "superseded");
  return (
    <div>
      <ol className="flex items-center" aria-label="Check-in timeline">
        <li className="size-3 shrink-0 rounded-full bg-accent" aria-label={`Start: ${origin}`} />
        {live.map((c) => {
          const [style, Icon] = BEAD[c.status] ?? BEAD.pending;
          const text = `Check-in ${c.seq} at ${time(c.due_at, tz)}: ${label(c.status)}`;
          return (
            <li key={c.id} className="flex flex-1 items-center">
              <span className="h-px flex-1 bg-line" />
              <span title={text} aria-label={text} role="img" className={`flex size-6 shrink-0 items-center justify-center rounded-full ${style}`}>
                {Icon && <Icon size={13} aria-hidden="true" />}
              </span>
            </li>
          );
        })}
        <li className="flex flex-1 items-center" aria-label={`Destination: ${destination}`}>
          <span className="h-px flex-1 bg-line" />
          <MapPin size={20} className="shrink-0 text-confirmed" aria-hidden="true" />
        </li>
      </ol>
      <div className="mt-2 flex justify-between gap-4 text-[13px] text-subtle">
        <span className="truncate">{origin}</span>
        <span className="truncate">{destination}</span>
      </div>
    </div>
  );
}

export function BeadIcon({ status }: { status: string }) {
  const [style, Icon] = BEAD[status] ?? BEAD.pending;
  const Fallback = Icon ?? (status === "in_progress" ? AlertTriangle : null);
  return (
    <span aria-hidden="true" className={`flex size-6 shrink-0 items-center justify-center rounded-full ${style}`}>
      {Fallback && <Fallback size={13} />}
    </span>
  );
}
