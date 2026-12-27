"use client";

import { User } from "lucide-react";
import Link from "next/link";
import { useCallback } from "react";
import type { Contact, JourneyDetail, JourneySummary } from "@/lib/api";
import { time } from "@/lib/format";
import { useJourneyStream, useResource } from "@/lib/hooks";
import { QuickActions } from "../JourneyActions";
import { CantBeAlerted } from "../contacts";
import { Card, StatusBadge } from "../ui";
import { CheckInRing } from "./CheckInRing";
import { JourneyThread } from "./JourneyThread";
import { SosButton } from "./SosButton";

/** The dashboard hero: where you're going, when you'll next be checked on, and what you can do. */
export function LiveJourneyCard({ journey: j, contacts, tz, onDone }: { journey: JourneySummary; contacts: Contact[]; tz: string; onDone: () => void }) {
  const { data: detail, reload } = useResource<JourneyDetail>(`/journeys/${j.id}`);
  const refresh = useCallback(() => void reload(), [reload]);
  useJourneyStream(refresh);
  const contact = contacts.find((c) => c.id === j.escalation_contact_id)?.name ?? "—";
  return (
    <Card variant={j.status === "escalated" ? "escalated" : "active"} className="rounded-xl">
      <div className="flex items-start justify-between gap-3">
        <h2 className="text-[28px] font-semibold leading-tight">
          <Link href={`/journeys/${j.id}`} className="hover:underline">On the way to {j.destination_label}</Link>
        </h2>
        <StatusBadge status={j.status} />
      </div>
      <div className="mt-5 flex flex-col items-center gap-6 sm:flex-row">
        <CheckInRing due={j.next_checkin_at} intervalMin={j.checkin_interval_min} tz={tz} warn={j.status === "escalated"} />
        <dl className="grid w-full grid-cols-2 gap-4">
          <div>
            <dt className="text-[13px] text-subtle">Expected arrival</dt>
            <dd className="font-mono text-xl font-medium tabular-nums">{time(j.expected_arrival_at, tz)}</dd>
          </div>
          <div>
            <dt className="text-[13px] text-subtle">Next check-in</dt>
            <dd className="font-mono text-xl font-medium tabular-nums">{time(j.next_checkin_at, tz)}</dd>
          </div>
          <div className="col-span-2">
            <dt className="text-[13px] text-subtle">If you don&apos;t answer</dt>
            <dd className="mt-1 inline-flex items-center gap-2 rounded-full bg-card px-3 py-1.5 font-medium">
              <User size={16} aria-hidden="true" /> {contact}
            </dd>
          </div>
        </dl>
      </div>
      <CantBeAlerted contact={detail?.escalation_contact} />
      {detail && (
        <div className="mt-6">
          <JourneyThread origin={j.origin_label} destination={j.destination_label} checkins={detail.checkins} tz={tz} />
        </div>
      )}
      <div className="mt-6">
        <QuickActions journey={j} onDone={onDone} speakHref={`/journeys/${j.id}?speak=1`} />
      </div>
      <div className="mt-6 border-t border-line pt-4">
        <SosButton journeyId={j.id} onDone={onDone} />
      </div>
    </Card>
  );
}
