"use client";

import { time } from "@/lib/format";
import { useNow } from "@/lib/hooks";

/** Countdown to the next check-in. Not a live region: screen readers aren't told every second. */
export function CheckInRing({ due, intervalMin, tz, warn }: { due?: string | null; intervalMin: number | null; tz: string; warn?: boolean }) {
  const now = useNow();
  const left = due ? Math.max(0, new Date(due).getTime() - now) : 0;
  const total = (intervalMin ?? 15) * 60_000;
  const fraction = due ? Math.min(1, left / total) : 0;
  const circle = 2 * Math.PI * 52;
  return (
    <div className="relative size-40 shrink-0">
      <svg viewBox="0 0 120 120" className="size-full -rotate-90" aria-hidden="true">
        <circle cx="60" cy="60" r="52" fill="none" stroke="var(--line)" strokeWidth="8" />
        <circle
          cx="60" cy="60" r="52" fill="none" strokeWidth="8" strokeLinecap="round"
          stroke={warn ? "var(--warn)" : "var(--accent)"}
          strokeDasharray={circle}
          strokeDashoffset={circle * (1 - fraction)}
          className="transition-[stroke-dashoffset] duration-1000 ease-linear"
        />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center font-mono tabular-nums">
        <span className="text-2xl font-medium">
          {due ? `${Math.floor(left / 60_000)}:${String(Math.floor(left / 1000) % 60).padStart(2, "0")}` : "—"}
        </span>
        <span className="font-sans text-[13px] text-subtle">{due ? `at ${time(due, tz)}` : "no check-in due"}</span>
      </div>
    </div>
  );
}
