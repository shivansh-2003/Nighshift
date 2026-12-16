"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";
import type { Contact, Defaults, Journey, JourneyDraft } from "@/lib/api";
import { fromLocalInput, label, toLocalInput } from "@/lib/format";
import { Button, Field, inputClass } from "./ui";

export const TRAVEL_MODES = ["cab", "auto", "metro", "bus", "walk", "own_vehicle", "friend", "mixed", "other"];

/** The typed journey form. Starts from an existing draft, else from the traveller's usual settings. */
export function JourneyForm({
  draft,
  defaults,
  contacts,
  missing = [],
  onSubmit,
}: {
  draft?: Journey;
  defaults: Defaults;
  contacts: Contact[];
  missing?: string[];
  onSubmit: (body: JourneyDraft) => Promise<void>;
}) {
  const [leaveLater, setLeaveLater] = useState(Boolean(draft?.start_at));
  const [byArrival, setByArrival] = useState(Boolean(draft?.expected_arrival_at && !draft.expected_duration_min));
  const invalid = (field: string) => missing.includes(field) || undefined;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const f = new FormData(event.currentTarget);
    const n = (k: string) => (f.get(k) ? Number(f.get(k)) : null);
    await onSubmit({
      origin_label: String(f.get("origin_label") || "") || null,
      destination_label: String(f.get("destination_label") || "") || null,
      start_at: leaveLater ? fromLocalInput(String(f.get("start_at"))) : null,
      expected_duration_min: byArrival ? null : n("expected_duration_min"),
      expected_arrival_at: byArrival ? fromLocalInput(String(f.get("expected_arrival_at"))) : null,
      checkin_interval_min: n("checkin_interval_min"),
      checkin_count: n("checkin_count"),
      retry_attempts: n("retry_attempts"),
      escalation_contact_id: String(f.get("escalation_contact_id") || "") || null,
      share_location: f.get("share_location") === "on",
      travel_mode: (String(f.get("travel_mode") || "") || null) as JourneyDraft["travel_mode"],
      instructions: String(f.get("instructions") || "") || null,
    });
  }

  return (
    <form onSubmit={submit} className="elevated grid gap-5 rounded-lg bg-surface p-5 ring-1 ring-line sm:grid-cols-2">
      <Field label="From">
        <input name="origin_label" defaultValue={draft?.origin_label ?? ""} placeholder="Office" required aria-invalid={invalid("origin_label")} className={inputClass} />
      </Field>
      <Field label="To">
        <input name="destination_label" defaultValue={draft?.destination_label ?? ""} placeholder="Home" required aria-invalid={invalid("destination_label")} className={inputClass} />
      </Field>

      <fieldset className="space-y-2 text-sm">
        <legend className="font-medium text-muted">Leaving</legend>
        <label className="mr-4 inline-flex items-center gap-2">
          <input type="radio" checked={!leaveLater} onChange={() => setLeaveLater(false)} /> Now
        </label>
        <label className="inline-flex items-center gap-2">
          <input type="radio" checked={leaveLater} onChange={() => setLeaveLater(true)} /> Later
        </label>
        {leaveLater && <input name="start_at" type="datetime-local" required defaultValue={toLocalInput(draft?.start_at)} className={inputClass} />}
      </fieldset>
      <fieldset className="space-y-2 text-sm">
        <legend className="font-medium text-muted">Expected to take</legend>
        <label className="mr-4 inline-flex items-center gap-2">
          <input type="radio" checked={!byArrival} onChange={() => setByArrival(false)} /> Minutes
        </label>
        <label className="inline-flex items-center gap-2">
          <input type="radio" checked={byArrival} onChange={() => setByArrival(true)} /> Arrive by
        </label>
        {byArrival ? (
          <input name="expected_arrival_at" type="datetime-local" required defaultValue={toLocalInput(draft?.expected_arrival_at)} className={inputClass} />
        ) : (
          <input name="expected_duration_min" type="number" min={5} max={720} required defaultValue={draft?.expected_duration_min ?? ""} placeholder="45" aria-invalid={invalid("expected_duration_min")} className={inputClass} />
        )}
      </fieldset>

      <Field label="Check in every (minutes)">
        <input name="checkin_interval_min" type="number" min={5} max={120} required defaultValue={draft?.checkin_interval_min ?? defaults.checkin_interval_min} className={inputClass} />
      </Field>
      <Field label="Number of check-in calls" hint="Scheduled calls. Retries are separate.">
        <input name="checkin_count" type="number" min={1} max={12} required defaultValue={draft?.checkin_count ?? defaults.checkin_count} className={inputClass} />
      </Field>
      <Field label="Retries if I miss a call">
        <input name="retry_attempts" type="number" min={0} max={5} required defaultValue={draft?.retry_attempts ?? defaults.retry_attempts} className={inputClass} />
      </Field>
      <Field label="If I don't answer, contact">
        {contacts.length ? (
          <select name="escalation_contact_id" required defaultValue={draft?.escalation_contact_id ?? defaults.default_contact_id ?? ""} aria-invalid={invalid("escalation_contact_id")} className={inputClass}>
            <option value="" disabled>
              Choose a contact
            </option>
            {contacts.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
                {c.relationship ? ` (${c.relationship})` : ""}
              </option>
            ))}
          </select>
        ) : (
          <p className="rounded-sm bg-warn/10 px-3 py-2 text-warn">
            You need an emergency contact first. <Link href="/contacts" className="font-medium underline">Add one</Link>
          </p>
        )}
      </Field>
      <Field label="Travelling by (optional)">
        <select name="travel_mode" defaultValue={draft?.travel_mode ?? ""} className={inputClass}>
          <option value="">—</option>
          {TRAVEL_MODES.map((m) => (
            <option key={m} value={m}>
              {label(m)}
            </option>
          ))}
        </select>
      </Field>
      <Field label="Notes (optional)">
        <input name="instructions" defaultValue={draft?.instructions ?? ""} className={inputClass} />
      </Field>
      <label className="inline-flex items-center gap-2 text-sm sm:col-span-2">
        <input type="checkbox" name="share_location" defaultChecked={draft?.share_location ?? defaults.share_location} />
        Share my last known location with my contact if I miss check-ins
      </label>
      <div className="sm:col-span-2">
        <Button type="submit" size="lg" className="w-full" disabled={!contacts.length}>
          Review journey
        </Button>
      </div>
    </form>
  );
}
