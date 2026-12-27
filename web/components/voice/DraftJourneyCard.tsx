"use client";

import { useEffect, useRef, useState } from "react";
import type { Contact, Draft } from "@/lib/api";
import { label, time } from "@/lib/format";
import { Button, Card, ErrorText } from "../ui";

/** The draft as it stands (typed or spoken), with what's missing, what defaults will fill, the
 *  check-in times it would get, and the only control that starts a journey. */
export function DraftJourneyCard({
  draft,
  tz,
  contacts,
  pulse = false,
  busy = false,
  error,
  onStart,
  onEdit,
}: {
  draft: Draft;
  tz: string;
  contacts: Contact[];
  pulse?: boolean;
  busy?: boolean;
  error?: unknown;
  onStart: () => void;
  onEdit?: () => void;
}) {
  const j = draft.journey;
  const applied = draft.defaults_applied as Record<string, unknown>;
  const contactName = (id: unknown) => contacts.find((c) => c.id === id)?.name ?? "—";
  const value = (field: keyof typeof j, shown: unknown) => {
    if (j[field] != null || field === "start_at") return { text: shown, usual: false }; // no start = now
    if (field in applied) return { text: field === "escalation_contact_id" ? contactName(applied[field]) : String(applied[field]), usual: true };
    return { text: null, usual: false };
  };

  const changed = useChangedFields(j);
  const contact = contacts.find((c) => c.id === (j.escalation_contact_id ?? applied.escalation_contact_id));
  const cantAlert = contact && !contact.eligible;

  const rows: [string, keyof typeof j, unknown][] = [
    ["From", "origin_label", j.origin_label],
    ["To", "destination_label", j.destination_label],
    ["Leaving", "start_at", j.start_at ? time(j.start_at, tz) : "Now"],
    [
      "Takes",
      j.expected_duration_min != null ? "expected_duration_min" : "expected_arrival_at",
      j.expected_duration_min != null ? `${j.expected_duration_min} min` : j.expected_arrival_at && `Arrive by ${time(j.expected_arrival_at, tz)}`,
    ],
    ["Check in every", "checkin_interval_min", j.checkin_interval_min != null && `${j.checkin_interval_min} min`],
    ["Check-in calls", "checkin_count", j.checkin_count],
    ["Retries per missed call", "retry_attempts", j.retry_attempts],
    ["If I don't answer", "escalation_contact_id", j.escalation_contact_id && contactName(j.escalation_contact_id)],
    ["Share location", "share_location", j.share_location == null ? null : j.share_location ? "Yes" : "No"],
    ["Travelling by", "travel_mode", j.travel_mode && label(j.travel_mode)],
  ];
  const missing = new Set(draft.missing_fields);

  return (
    <Card title="Your journey" variant={pulse ? "confirmed" : "default"} actions={onEdit && <Button variant="secondary" onClick={onEdit}>Edit</Button>}>
      <dl className="space-y-1">
        {rows.map(([name, field, shown]) => {
          const v = value(field, shown || null);
          const isMissing = missing.has(field) || (field === "expected_arrival_at" && missing.has("expected_duration_min"));
          if (!v.text && !isMissing && (field === "travel_mode" || field === "share_location")) return null;
          return (
            <div
              key={name}
              className={`flex min-h-10 items-center justify-between gap-4 rounded-sm px-3 ${isMissing ? "border border-dashed border-night-500" : ""} ${changed.has(field) ? "animate-sweep" : ""}`}
            >
              <dt className="text-sm text-subtle">{name}</dt>
              <dd className={`text-right font-medium ${isMissing ? "text-warn" : ""}`}>
                {isMissing ? "Still needed" : String(v.text ?? "—")}
                {v.usual && <span className="ml-2 rounded-full bg-card px-2 py-0.5 text-xs text-muted">your usual</span>}
              </dd>
            </div>
          );
        })}
      </dl>
      {draft.checkin_preview.length > 0 && (
        <p className="mt-4 text-muted">
          If you start now, NightShift calls you at <strong className="font-mono text-text">{draft.checkin_preview.map((t) => time(t, tz)).join(", ")}</strong>.
        </p>
      )}
      <div className="mt-5 space-y-2">
        <ErrorText error={cantAlert ? `${contact.name} can't be alerted yet. Choose another contact, or invite ${contact.name} in Contacts.` : error} />
        <Button
          size="lg"
          variant={pulse ? "confirm" : "primary"}
          onClick={onStart}
          disabled={busy || cantAlert || draft.missing_fields.length > 0}
          className={`w-full ${pulse ? "animate-ring-pulse shadow-glow-confirmed" : ""}`}
        >
          Start journey
        </Button>
        {pulse && <p className="text-center text-sm text-confirmed">Tap to start. Saying yes isn&apos;t enough.</p>}
      </div>
    </Card>
  );
}

/** Fields that just changed, for a brief highlight as voice fills the draft in. */
function useChangedFields(values: Record<string, unknown>): Set<string> {
  const previous = useRef(values);
  const [changed, setChanged] = useState<Set<string>>(new Set());
  const key = JSON.stringify(values);
  useEffect(() => {
    const now = JSON.parse(key) as Record<string, unknown>;
    const fields = Object.keys(now).filter((k) => k !== "version" && previous.current[k] !== now[k]);
    previous.current = now;
    if (!fields.length) return;
    setChanged(new Set(fields));
    const timer = setTimeout(() => setChanged(new Set()), 1500);
    return () => clearTimeout(timer);
  }, [key]);
  return changed;
}
