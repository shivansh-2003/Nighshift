"use client";

import { AnimatePresence, m } from "motion/react";
import { Home, Mic, Plus } from "lucide-react";
import Link from "next/link";
import { useState, type FormEvent } from "react";
import { toast } from "sonner";
import { post, type ChangeResult, type Contact, type Journey, type JourneyChange, type JourneyDetail } from "@/lib/api";
import { label } from "@/lib/format";
import { TRAVEL_MODES } from "./JourneyForm";
import { Button, buttonClass, Card, ErrorText, Field, inputClass } from "./ui";

function useAction(onDone: () => void) {
  const [error, setError] = useState<unknown>();
  const [busy, setBusy] = useState(false);
  async function run(action: () => Promise<unknown>) {
    setBusy(true);
    setError(undefined);
    try {
      await action();
      onDone();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }
  return { error, busy, run };
}

export function sendChanges(journey: Journey, changes: JourneyChange[]) {
  return post<ChangeResult>(`/journeys/${journey.id}/changes`, { changes, base_version: journey.version });
}

/** A change that has been applied, with Undo for ten seconds. */
export function appliedToast(message: string, journeyId: string, onDone: () => void) {
  toast(message, {
    duration: 10_000,
    action: {
      label: "Undo",
      onClick: () => {
        post(`/journeys/${journeyId}/revert-last-change`)
          .then(() => { toast("Change undone."); onDone(); })
          .catch((e: Error) => toast.error(e.message));
      },
    },
  });
}

/** Extend 10/20 min, I'm home, speak and cancel: the dashboard card and the journey page share these.
 *  SOS is deliberately separate (SosButton). */
export function QuickActions({ journey, onDone, speakHref }: { journey: Journey; onDone: () => void; speakHref?: string }) {
  const { error, busy, run } = useAction(onDone);
  const extend = (minutes: number) =>
    run(async () => {
      await sendChanges(journey, [{ type: "extend_eta", params: { minutes } }]);
      appliedToast(`Added ${minutes} minutes.`, journey.id, onDone);
    });
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap gap-2">
        {[10, 20].map((n) => (
          <Button key={n} variant="secondary" disabled={busy} onClick={() => extend(n)} aria-label={`+${n} min`}>
            <Plus size={16} aria-hidden="true" />{n} min
          </Button>
        ))}
        {journey.status !== "scheduled" && (
          <Button
            variant="confirm"
            disabled={busy}
            onClick={() =>
              confirm("Just to confirm, you've arrived and NightShift should stop checking in?") &&
              run(async () => {
                await post(`/journeys/${journey.id}/complete`);
                toast("Journey complete.");
              })
            }
          >
            <Home size={18} aria-hidden="true" />I&apos;m home
          </Button>
        )}
        {speakHref && (
          <Link href={speakHref} className={buttonClass("secondary")}>
            <Mic size={18} aria-hidden="true" />Speak a change
          </Link>
        )}
        <Button
          variant="ghost"
          disabled={busy}
          onClick={() => confirm("Cancel this journey? Check-ins stop.") && run(() => post(`/journeys/${journey.id}/cancel`))}
        >
          Cancel journey
        </Button>
      </div>
      <ErrorText error={error} />
    </div>
  );
}

const CHANGE_TYPES = {
  extend_eta: "Give me more time",
  change_destination: "Change destination",
  set_escalation_contact: "Change who to contact",
  pause_checkins: "Don't call me for a while",
  set_checkin_interval: "Change how often you call",
  report_route_change: "Report a route change",
  report_travel_mode: "I'm switching transport",
} as const;

/** The typed mid-journey change form. Same endpoint and confirmation policy as voice. */
export function ChangeForm({ journey, contacts, onDone }: { journey: Journey; contacts: Contact[]; onDone: () => void }) {
  const [type, setType] = useState<keyof typeof CHANGE_TYPES>("extend_eta");
  const { error, busy, run } = useAction(onDone);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const f = new FormData(event.currentTarget);
    const value = String(f.get("value") ?? "");
    const params = {
      extend_eta: { minutes: Number(value) },
      change_destination: { destination_label: value },
      set_escalation_contact: { contact_id: value },
      pause_checkins: { minutes: Number(value) },
      set_checkin_interval: { minutes: Number(value) },
      report_route_change: { note: value },
      report_travel_mode: { travel_mode: value, note: String(f.get("note") || "") || null },
    }[type];
    void run(async () => {
      const result = await sendChanges(journey, [{ type, params }]);
      if (result.proposal) toast("Confirm the change to apply it.");
      else appliedToast("Change applied.", journey.id, onDone);
    });
  }

  const input = {
    extend_eta: <input name="value" type="number" min={1} max={720} defaultValue={15} required className={inputClass} />,
    pause_checkins: <input name="value" type="number" min={1} max={180} defaultValue={15} required className={inputClass} />,
    set_checkin_interval: <input name="value" type="number" min={5} max={120} defaultValue={journey.checkin_interval_min ?? 15} required className={inputClass} />,
    change_destination: <input name="value" required placeholder="Friend's house" className={inputClass} />,
    report_route_change: <input name="value" required placeholder="Cab took a different road" className={inputClass} />,
    set_escalation_contact: (
      <select name="value" required className={inputClass} defaultValue="">
        <option value="" disabled>Choose a contact</option>
        {contacts.filter((c) => c.id !== journey.escalation_contact_id).map((c) => (
          <option key={c.id} value={c.id}>{c.name}</option>
        ))}
      </select>
    ),
    report_travel_mode: (
      <select name="value" required className={inputClass}>
        {TRAVEL_MODES.map((mode) => (
          <option key={mode} value={mode}>{label(mode)}</option>
        ))}
      </select>
    ),
  }[type];
  const unit = { extend_eta: "Extra minutes", pause_checkins: "For how many minutes", set_checkin_interval: "Every (minutes)" } as Record<string, string>;

  return (
    <Card title="Change this journey">
      <form onSubmit={submit} className="grid gap-3 sm:grid-cols-[1fr_1fr_auto] sm:items-end">
        <Field label="What changed">
          <select value={type} onChange={(e) => setType(e.target.value as keyof typeof CHANGE_TYPES)} className={inputClass}>
            {Object.entries(CHANGE_TYPES).map(([value, text]) => (
              <option key={value} value={value}>{text}</option>
            ))}
          </select>
        </Field>
        <Field label={unit[type] ?? "Details"}>{input}</Field>
        <Button type="submit" disabled={busy}>Apply</Button>
      </form>
      <div className="mt-3"><ErrorText error={error} /></div>
    </Card>
  );
}

/** A held change (contact, destination, pause, ending…) waiting for the traveller's explicit OK. */
export function ProposalBanner({ detail, contacts, onDone }: { detail: JourneyDetail; contacts: Contact[]; onDone: () => void }) {
  const { error, busy, run } = useAction(onDone);
  const proposal = detail.proposal;
  const describe = (c: JourneyChange) => {
    const p = c.params as Record<string, unknown>;
    switch (c.type) {
      case "set_escalation_contact":
        return `If you don't answer, contact ${contacts.find((x) => x.id === p.contact_id)?.name ?? "the new contact"}`;
      case "change_destination":
        return `Destination becomes ${p.destination_label}`;
      case "pause_checkins":
        return `No check-in calls for ${p.minutes} minutes`;
      case "set_checkin_interval":
        return `Check in every ${p.minutes} minutes`;
      case "complete_journey":
        return "You've arrived: stop checking in";
      case "cancel_journey":
        return "Cancel this journey";
      default:
        return label(c.type);
    }
  };
  const base = proposal && `/journeys/${detail.journey.id}/proposals/${proposal.id}`;
  return (
    <AnimatePresence>
      {proposal && (
        <m.div
          key={proposal.id}
          role="region"
          aria-label="Change waiting for you"
          initial={{ opacity: 0, y: -12 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -6 }}
          className="rounded-lg border-2 border-dashed border-confirmed bg-surface p-5"
        >
          <p className="font-semibold text-confirmed">Confirm this change?</p>
          {proposal.utterance && <p className="mt-1 italic text-muted">NightShift heard: “{proposal.utterance}”</p>}
          <ul className="mt-2 list-disc pl-5">
            {proposal.changes.map((c, i) => (
              <li key={i}>{describe(c)}</li>
            ))}
          </ul>
          <p className="mt-2 text-[13px] text-subtle">This request expires after 5 minutes.</p>
          <div className="mt-3 flex gap-2">
            <Button variant="confirm" disabled={busy} onClick={() => run(() => post(`${base}/apply`))}>Confirm</Button>
            <Button variant="ghost" disabled={busy} onClick={() => run(() => post(`${base}/reject`))}>Reject</Button>
          </div>
          <div className="mt-2"><ErrorText error={error} /></div>
        </m.div>
      )}
    </AnimatePresence>
  );
}
