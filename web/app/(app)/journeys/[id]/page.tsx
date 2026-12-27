"use client";

import { ArrowLeft, Mic, Undo2 } from "lucide-react";
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";
import { CheckInRing } from "@/components/journey/CheckInRing";
import { EventTimeline } from "@/components/journey/EventTimeline";
import { BeadIcon, JourneyThread } from "@/components/journey/JourneyThread";
import { LocationSharing } from "@/components/journey/LocationSharing";
import { SosButton } from "@/components/journey/SosButton";
import { CantBeAlerted } from "@/components/contacts";
import { ChangeForm, ProposalBanner, QuickActions } from "@/components/JourneyActions";
import { useMe } from "@/components/me";
import { Button, Card, ErrorText, Skeleton, StatusBadge } from "@/components/ui";
import { VoicePanel } from "@/components/voice/VoicePanel";
import { post, type Contact, type JourneyDetail } from "@/lib/api";
import { label, time } from "@/lib/format";
import { useJourneyStream, useResource } from "@/lib/hooks";

export default function JourneyPage() {
  const { id } = useParams<{ id: string }>();
  const { me } = useMe();
  const { data: detail, error, reload } = useResource<JourneyDetail>(`/journeys/${id}`);
  const contacts = useResource<Contact[]>("/contacts");
  const [speaking, setSpeaking] = useState(useSearchParams().get("speak") === "1");
  const [undoError, setUndoError] = useState<unknown>();
  useJourneyStream(reload);

  if (error) return <ErrorText error={error} />;
  if (!detail || !contacts.data) return <Skeleton className="h-96" />;
  const j = detail.journey;
  const tz = me.timezone;
  const open = ["scheduled", "active", "escalated"].includes(j.status);

  async function undo() {
    setUndoError(undefined);
    try {
      await post(`/journeys/${j.id}/revert-last-change`);
      toast("Change undone.");
      await reload();
    } catch (e) {
      setUndoError(e);
    }
  }

  const variant = j.status === "active" ? "active" : j.status === "escalated" ? "escalated" : j.status === "completed" ? "confirmed" : "default";

  return (
    <>
      <Link href="/dashboard" className="inline-flex min-h-12 items-center gap-2 text-muted hover:text-text">
        <ArrowLeft size={18} aria-hidden="true" /> Dashboard
      </Link>
      <Card variant={variant} className="rounded-xl">
        <div className="flex items-start justify-between gap-3">
          <h1 className="text-[28px] font-semibold leading-tight">{j.origin_label} → {j.destination_label}</h1>
          <StatusBadge status={j.status} />
        </div>
        <div className="mt-5 flex flex-col items-center gap-6 sm:flex-row">
          {open && <CheckInRing due={detail.next_checkin_at} intervalMin={j.checkin_interval_min} tz={tz} warn={j.status === "escalated"} />}
          <dl className="grid w-full grid-cols-2 gap-4">
            <Stat label="Expected arrival" value={time(j.expected_arrival_at, tz)} />
            <Stat label="Next check-in" value={time(detail.next_checkin_at, tz)} />
            <Stat label="If you don't answer" value={detail.escalation_contact?.name ?? "—"} />
            <Stat label="Calls" value={`${j.checkin_count} every ${j.checkin_interval_min} min, ${j.retry_attempts} retries`} />
          </dl>
        </div>
        <div className="mt-6">
          <JourneyThread origin={j.origin_label} destination={j.destination_label} checkins={detail.checkins} tz={tz} />
        </div>
        {open && <CantBeAlerted contact={detail.escalation_contact} />}
        {j.status === "escalated" && (
          <p className="mt-4 rounded-sm bg-danger/10 px-3 py-2 text-danger">
            This journey was escalated after missed check-ins. You can still mark yourself home or cancel it.
          </p>
        )}
        {j.status === "completed" && <p className="mt-4 text-confirmed">Journey complete.</p>}
        {open && (
          <div className="mt-6 space-y-3">
            <QuickActions journey={j} onDone={reload} />
            <div className="flex flex-wrap gap-2">
              <Button variant="secondary" onClick={() => setSpeaking((s) => !s)}>
                <Mic size={18} aria-hidden="true" />{speaking ? "Hide voice" : "Speak a change"}
              </Button>
              <Button variant="ghost" onClick={undo}>
                <Undo2 size={18} aria-hidden="true" />Undo last change
              </Button>
            </div>
            <ErrorText error={undoError} />
            <div className="border-t border-line pt-4">
              <SosButton journeyId={j.id} onDone={reload} />
            </div>
          </div>
        )}
      </Card>

      {(j.status === "active" || j.status === "escalated") && detail.escalation_contact && (
        <LocationSharing
          journey={j}
          contact={detail.escalation_contact}
          alerted={detail.events.some((e) => e.kind === "help_requested" || e.kind === "escalated")}
          onDone={reload}
        />
      )}
      {open && <ProposalBanner detail={detail} contacts={contacts.data} onDone={reload} />}
      {open && speaking && <VoicePanel purpose="modify_journey" journeyId={j.id} onMessage={() => void reload()} />}
      {open && <ChangeForm journey={j} contacts={contacts.data} onDone={reload} />}

      <Card title="Check-ins">
        <ul className="divide-y divide-line">
          {detail.checkins.map((c) => (
            <li key={c.id} className={`flex items-center gap-3 py-2.5 ${c.status === "superseded" ? "text-subtle line-through" : ""}`}>
              <BeadIcon status={c.status} />
              <span className="flex-1">
                #{c.seq} at <span className="font-mono">{time(c.due_at, tz)}</span>
                {c.attempt > 0 && ` · attempt ${c.attempt + 1}`}
              </span>
              <span className="text-sm capitalize text-muted">{label(c.status)}</span>
            </li>
          ))}
        </ul>
      </Card>

      <Card title="Journey log">
        <EventTimeline events={detail.events} tz={tz} />
      </Card>
    </>
  );
}

function Stat({ label: name, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-[13px] text-subtle">{name}</dt>
      <dd className="font-medium">{value}</dd>
    </div>
  );
}
